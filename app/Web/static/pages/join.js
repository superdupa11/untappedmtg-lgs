/* Moved from templates/join.html, where it ran inline (Tududi 434). */
const SESSION_ID = pageData("join-data").sessionId;
const DEVICE_TOKEN_KEY = 'deviceAuthToken';
const DEVICE_PLAYER_KEY = 'devicePlayerId';

let selectedDeckId = null;
let currentPlayerId = null;
let currentToken = null;
let sessionGameFormatId = null;
let sessionGameFormatCode = null;

function show(stepId, subtitle) {
    document.querySelectorAll('.join-step').forEach(s => s.classList.remove('active'));
    document.getElementById(stepId).classList.add('active');
    if (subtitle !== undefined) document.getElementById('joinSubtitle').textContent = subtitle;
}

function showError(msg) {
    document.getElementById('errorMsg').textContent = msg;
    show('stepError', 'Something went wrong');
}

function _usernameFromToken(token) {
    try { return JSON.parse(atob(token.split('.')[1])).sub || null; }
    catch { return null; }
}

async function init() {
    if (!SESSION_ID) { showError('No session ID provided.'); return; }

    let session;
    try {
        const r = await fetch(`/api/device/session/${SESSION_ID}`);
        if (r.status === 404) { showError('Session not found.'); return; }
        if (r.status === 410) { showError('Session has expired. Return to the iPad and start a new session.'); return; }
        if (!r.ok) { showError('Unable to verify session.'); return; }
        session = await r.json();
    } catch {
        showError('Unable to reach server.');
        return;
    }

    if (session.status === 'confirmed') { showDone(session.playerName, session.deckName); return; }
    if (session.status !== 'pending') { showError('This session is no longer active.'); return; }

    sessionGameFormatId = session.gameFormatId || null;
    sessionGameFormatCode = session.gameFormatCode || null;

    // Try any stored token — let the server validate
    const candidates = [
        localStorage.getItem(DEVICE_TOKEN_KEY),
        localStorage.getItem('authToken'),
    ].filter(Boolean);

    for (const token of candidates) {
        try {
            const r = await fetch('/api/device/token', {
                method: 'POST',
                headers: { 'Authorization': `Bearer ${token}` },
            });
            if (!r.ok) continue;
            const data = await r.json();
            currentToken = data.access_token;
            currentPlayerId = data.player_id || null;
            localStorage.setItem(DEVICE_TOKEN_KEY, currentToken);
            if (currentPlayerId) localStorage.setItem(DEVICE_PLAYER_KEY, String(currentPlayerId));
            // Sync the long-lived device token to authToken so the nav stays logged in
            localStorage.setItem('authToken', currentToken);
            const tokenUsername = _usernameFromToken(currentToken);
            if (tokenUsername) localStorage.setItem('authUser', tokenUsername);
            if (currentPlayerId) localStorage.setItem('authPlayerId', String(currentPlayerId));
            if (typeof refreshAuthUI === 'function') refreshAuthUI();
            currentPlayerId ? await loadDecks() : await loadClaim();
            return;
        } catch { continue; }
    }

    // Fallback: the browser already has an active session — skip re-login
    const fallbackToken = localStorage.getItem('authToken');
    if (fallbackToken && !isTokenExpired(fallbackToken)) {
        currentToken = fallbackToken;
        const storedPlayerId = localStorage.getItem('authPlayerId');
        currentPlayerId = storedPlayerId ? parseInt(storedPlayerId, 10) : null;
        currentPlayerId ? await loadDecks() : await loadClaim();
        return;
    }

    // Pre-fill username if we know who they are
    const knownUser = localStorage.getItem('authUser');
    if (knownUser) document.getElementById('joinUsername').value = knownUser;

    show('stepLogin', 'Sign in to select your deck');
}

async function submitLogin(e) {
    e.preventDefault();
    const btn = document.getElementById('loginBtn');
    const errEl = document.getElementById('loginError');
    btn.textContent = 'Signing in…';
    btn.disabled = true;
    errEl.style.display = 'none';

    const formBody = new URLSearchParams();
    formBody.append('username', document.getElementById('joinUsername').value);
    formBody.append('password', document.getElementById('joinPassword').value);

    try {
        const r = await fetch('/api/token', {
            method: 'POST',
            headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
            body: formBody,
        });
        const data = await r.json();
        if (!r.ok) throw new Error(data.detail || 'Login failed');

        // Exchange for a long-lived device token
        const dr = await fetch('/api/device/token', {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${data.access_token}` },
        });
        const ddata = await dr.json();
        if (!dr.ok) throw new Error(ddata.detail || 'Failed to get device token');

        currentToken = ddata.access_token;
        currentPlayerId = ddata.player_id || null;
        localStorage.setItem(DEVICE_TOKEN_KEY, currentToken);
        if (currentPlayerId) localStorage.setItem(DEVICE_PLAYER_KEY, String(currentPlayerId));

        // Sync the long-lived device token to authToken so the nav doesn't expire in 60 min
        localStorage.setItem('authToken', ddata.access_token);
        localStorage.setItem('authUser', document.getElementById('joinUsername').value);
        if (ddata.player_id) localStorage.setItem('authPlayerId', String(ddata.player_id));
        if (typeof refreshAuthUI === 'function') refreshAuthUI();

        currentPlayerId ? await loadDecks() : await loadClaim();
    } catch (err) {
        errEl.textContent = err.message;
        errEl.style.display = 'block';
    } finally {
        btn.textContent = 'Sign In';
        btn.disabled = false;
    }
}

// --- Claim flow (accounts not yet linked to a player) ---

let selectedClaimId = null;

async function loadClaim() {
    show('stepClaim', 'Which player are you?');
    const grid = document.getElementById('claimGrid');
    const errEl = document.getElementById('claimError');
    grid.innerHTML = '<div class="spinner"></div>';

    try {
        const r = await fetch('/api/device/players/unclaimed', {
            headers: { 'Authorization': `Bearer ${currentToken}` },
        });
        if (!r.ok) throw new Error('Could not load players');
        const players = await r.json();

        if (!players || players.length === 0) {
            grid.innerHTML = '<div style="text-align:center;color:var(--text-muted);padding:20px;">No unclaimed player profiles found. Ask an admin to create one.</div>';
            return;
        }

        grid.innerHTML = '';
        players.forEach(p => {
            const initials = p.playerName.slice(0, 2).toUpperCase();
            const el = document.createElement('div');
            el.className = 'deck-option';
            el.innerHTML = `
                <div class="deck-thumb" style="font-size:16px;font-weight:700;color:var(--accent);">${escHtml(initials)}</div>
                <div class="deck-info">
                    <div class="deck-name">${escHtml(p.playerName)}</div>
                </div>`;
            el.addEventListener('click', () => {
                document.querySelectorAll('#claimGrid .deck-option').forEach(d => d.classList.remove('selected'));
                el.classList.add('selected');
                selectedClaimId = p.playerId;
                document.getElementById('claimBtn').disabled = false;
            });
            grid.appendChild(el);
        });
    } catch (err) {
        errEl.textContent = err.message;
        errEl.style.display = 'block';
        grid.innerHTML = '';
    }
}

async function claimPlayer() {
    const btn = document.getElementById('claimBtn');
    const errEl = document.getElementById('claimError');
    btn.textContent = 'Claiming…';
    btn.disabled = true;
    errEl.style.display = 'none';

    try {
        const r = await fetch(`/api/device/claim/${selectedClaimId}`, {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${currentToken}` },
        });
        const data = await r.json();
        if (!r.ok) throw new Error(data.detail || 'Claim failed');

        currentPlayerId = data.playerId;
        localStorage.setItem(DEVICE_PLAYER_KEY, String(currentPlayerId));
        localStorage.setItem('authPlayerId', String(currentPlayerId));
        if (typeof refreshAuthUI === 'function') refreshAuthUI();

        await loadDecks();
    } catch (err) {
        errEl.textContent = err.message;
        errEl.style.display = 'block';
        btn.textContent = 'Claim Profile';
        btn.disabled = false;
    }
}

// --- Deck selection ---

let allDecks = [];
let allPlayers = [];
let selectedPlayerIds = new Set();
let isSpinning = false;
let _slotActiveCard = null;
const _prefetchedDeckIds = new Set();

async function loadDecks() {
    show('stepDecks', 'Choose your deck');
    const grid = document.getElementById('deckGrid');
    const errEl = document.getElementById('deckError');
    grid.innerHTML = '<div class="spinner"></div>';
    document.getElementById('deckSearch').value = '';
    document.getElementById('myDecksToggle').classList.add('on');
    switchMode('pick');
    loadDraftOffersPanel();

    const formatParam = sessionGameFormatId ? `&game_format_id=${sessionGameFormatId}` : '';
    const badge = document.getElementById('formatBadge');
    if (sessionGameFormatCode) {
        badge.textContent = `Format: ${sessionGameFormatCode}`;
        badge.style.display = '';
    }

    try {
        const [decksRes, playersRes, artRes] = await Promise.all([
            fetch(`/api/decks?active=true${formatParam}`, { headers: { 'Authorization': `Bearer ${currentToken}` } }),
            fetch(`/api/players?active=true`, { headers: { 'Authorization': `Bearer ${currentToken}` } }),
            fetch(`/api/decks/commander-art-map`, { headers: { 'Authorization': `Bearer ${currentToken}` } }),
        ]);
        if (!decksRes.ok) throw new Error('Could not load decks');
        allDecks = await decksRes.json();
        if (playersRes.ok) allPlayers = await playersRes.json();
        // Commander art is its own lookup (get_deck_commander_art_map() in routers/decks.py) -
        // without it the decks still list, just with placeholder art.
        if (artRes.ok) {
            const artMap = await artRes.json();
            allDecks.forEach(d => Object.assign(d, artMap[d.deckId]));
        }
        renderPlayerPicker();
        filterDecks();
    } catch (err) {
        errEl.textContent = err.message;
        errEl.style.display = 'block';
        grid.innerHTML = '';
    }
}

/* Deck drafts from UntappedMTG Central (static/draft-offers.js): shown above the deck list only when
   DraftOffers.worthShowing() says so, and never awaited, so a slow Central can't hold up joining a game. */
async function loadDraftOffersPanel() {
    const panel = document.getElementById('draftOffersPanel');
    panel.style.display = 'none';
    if (typeof DraftOffers === 'undefined' || !currentToken) return;
    const token = currentToken;
    const data = await DraftOffers.fetchOffers(token);
    if (token !== currentToken || !DraftOffers.worthShowing(data)) return;
    DraftOffers.render(panel, data, {
        token,
        onClose: () => { panel.style.display = 'none'; },
        // loadDecks() re-renders this panel too, so it picks up the next batch after an import.
        onImported: (result, more) => {
            if (result.imported.length) loadDecks();
            else if (!more) panel.style.display = 'none';
        },
    });
    panel.style.display = '';
}

function filterDecks() {
    const query = document.getElementById('deckSearch').value.trim().toLowerCase();
    const myOnly = document.getElementById('myDecksToggle').classList.contains('on');
    let filtered = allDecks;
    if (myOnly) filtered = filtered.filter(d => d.ownerId === currentPlayerId);
    if (query) filtered = filtered.filter(d => d.name.toLowerCase().includes(query) || (d.ownerDisplayName || d.ownerName || '').toLowerCase().includes(query));
    renderDecks(filtered);
}

function renderDecks(decks) {
    const grid = document.getElementById('deckGrid');
    if (!decks || decks.length === 0) {
        grid.innerHTML = '<div style="text-align:center;color:var(--text-muted);padding:20px;grid-column:1/-1;">No decks match your search.</div>';
        selectedDeckId = null;
        document.getElementById('confirmBtn').disabled = true;
        return;
    }
    grid.innerHTML = '';
    decks.forEach(deck => {
        const colors = deck.colorIdentity ? Array.from(deck.colorIdentity) : [];
        const pips = colors.map(c => `<span class="pip pip-${c}"></span>`).join('');
        const el = document.createElement('div');
        el.className = 'deck-option';
        if (deck.deckId === selectedDeckId) el.classList.add('selected');
        el.innerHTML = `
            <div class="deck-pic">
                <div class="deck-thumb">
                    ${deckArtImg(deck)}
                </div>
                <div class="deck-overlay">
                    <div class="deck-name">${escHtml(deck.name)}</div>
                    <div class="deck-footer">
                        <div class="deck-owner">${escHtml(deck.ownerDisplayName || deck.ownerName || '')}</div>
                        <div class="color-pips">${pips}</div>
                    </div>
                </div>
            </div>
            ${deckArtCredit(deck)}`;
        el.addEventListener('click', () => {
            document.querySelectorAll('#deckGrid .deck-option').forEach(d => d.classList.remove('selected'));
            el.classList.add('selected');
            selectedDeckId = deck.deckId;
            document.getElementById('confirmBtn').disabled = false;
        });
        grid.appendChild(el);
    });
}

async function confirmDeck() {
    const isRandMode = document.getElementById('modeRand').style.display !== 'none';
    const btn = document.getElementById(isRandMode ? 'confirmRandBtn' : 'confirmBtn');
    const errEl = document.getElementById('deckError');
    btn.textContent = 'Confirming…';
    btn.disabled = true;
    errEl.style.display = 'none';

    try {
        const r = await fetch(`/api/device/session/${SESSION_ID}/confirm`, {
            method: 'POST',
            headers: {
                'Authorization': `Bearer ${currentToken}`,
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({ deck_id: selectedDeckId }),
        });
        const data = await r.json();
        if (!r.ok) throw new Error(data.detail || 'Confirmation failed');
        showDone(data.playerName, data.deckName);
    } catch (err) {
        errEl.textContent = err.message;
        errEl.style.display = 'block';
        btn.textContent = 'Confirm Deck';
        btn.disabled = false;
    }
}

function showDone(playerName, deckName) {
    document.getElementById('donePlayerName').textContent = playerName || '';
    document.getElementById('doneDeckName').textContent = deckName ? `Playing: ${deckName}` : '';
    show('stepDone', "You're in!");
}

function escHtml(str) {
    return String(str).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

const DECK_ART_PLACEHOLDER = `
        <div class="deck-card-placeholder">
            <svg viewBox="0 0 160 100" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
                <rect x="6" y="6" width="148" height="88" rx="3" fill="none" stroke="currentColor" stroke-width="7"/>
                <circle cx="120" cy="30" r="60" fill="currentColor"/>
                <polygon points="14,88 62,36 110,88" fill="currentColor"/>
                <polygon points="70,88 108,50 146,88" fill="currentColor"/>
            </svg>
            <span>Image Not Set</span>
        </div>`;

// A deck's commander art, or the placeholder when it has none or the image fails to load.
function deckArtImg(deck) {
    return deck.commanderArtUrl
        ? `<img src="${deck.commanderArtUrl}" data-on-error="deckImgFallback" alt="">`
        : DECK_ART_PLACEHOLDER;
}

// Who drew it, in a row below the picture.
function deckArtCredit(deck) {
    return deck.commanderArtUrl ? artCredit(deck.commanderArtist, "deck-artist") : "";
}

function deckImgFallback(img) {
    img.closest(".deck-option, .slot-card").querySelector(".deck-artist")?.remove();
    img.parentElement.innerHTML = DECK_ART_PLACEHOLDER;
}

// --- Randomizer ---

function switchMode(mode, animate = true) {
    const pick = document.getElementById('modePick');
    const rand = document.getElementById('modeRand');
    const leaving = mode === 'pick' ? rand : pick;
    const entering = mode === 'pick' ? pick : rand;

    document.getElementById('tabPick').classList.toggle('active', mode === 'pick');
    document.getElementById('tabRand').classList.toggle('active', mode === 'rand');
    if (mode === 'rand') {
        selectedDeckId = null;
        document.getElementById('confirmBtn').disabled = true;
    }

    // Skip animation if the target panel is already visible
    if (entering.style.display !== 'none' && entering.style.display !== '') {
        return;
    }
    if (!animate || leaving.style.display === 'none') {
        leaving.style.display = 'none';
        entering.style.display = '';
        entering.style.opacity = '';
        return;
    }

    const dur = 160;
    leaving.style.transition = `opacity ${dur}ms ease`;
    leaving.style.opacity = '0';

    setTimeout(() => {
        leaving.style.display = 'none';
        leaving.style.transition = '';
        leaving.style.opacity = '';
        entering.style.opacity = '0';
        entering.style.display = '';
        entering.offsetHeight; // force reflow
        entering.style.transition = `opacity ${dur}ms ease`;
        entering.style.opacity = '1';
        setTimeout(() => { entering.style.transition = ''; }, dur + 20);
    }, dur);
}

function renderPlayerPicker() {
    selectedPlayerIds = new Set();
    if (currentPlayerId) selectedPlayerIds.add(currentPlayerId);
    document.getElementById('playerPickerSearch').value = '';
    _renderPlayerList(allPlayers);
    updateRandPool();
}

function filterPlayerList() {
    const query = document.getElementById('playerPickerSearch').value.trim().toLowerCase();
    const filtered = query
        ? allPlayers.filter(p => (p.displayName || p.playerName).toLowerCase().includes(query))
        : allPlayers;
    _renderPlayerList(filtered);
}

function _renderPlayerList(players) {
    const list = document.getElementById('playerPickerList');
    list.innerHTML = '';

    if (!players || players.length === 0) {
        list.innerHTML = '<div class="player-picker-empty">No players found</div>';
        return;
    }

    const sorted = [...players].sort((a, b) => {
        const aS = selectedPlayerIds.has(a.playerId);
        const bS = selectedPlayerIds.has(b.playerId);
        if (aS !== bS) return aS ? -1 : 1;
        return (a.displayName || a.playerName).localeCompare(b.displayName || b.playerName);
    });

    sorted.forEach(p => {
        const sel = selectedPlayerIds.has(p.playerId);
        const el = document.createElement('div');
        el.className = 'player-picker-option' + (sel ? ' selected' : '');
        el.innerHTML = `
            <div class="player-picker-check"></div>
            <span class="player-picker-name">${escHtml(p.displayName || p.playerName)}</span>`;
        el.addEventListener('click', () => {
            if (selectedPlayerIds.has(p.playerId)) {
                selectedPlayerIds.delete(p.playerId);
                el.classList.remove('selected');
            } else {
                selectedPlayerIds.add(p.playerId);
                el.classList.add('selected');
            }
            updateRandPool();
        });
        list.appendChild(el);
    });
}

function clearAllPlayers() {
    selectedPlayerIds.clear();
    document.querySelectorAll('#playerPickerList .player-picker-option').forEach(el => {
        el.classList.remove('selected');
        el.querySelector('.player-picker-check').textContent = '';
    });
    updateRandPool();
}

function getRandPool() {
    if (selectedPlayerIds.size === 0) return [];
    return allDecks.filter(d => selectedPlayerIds.has(d.ownerId));
}

function updateRandPool() {
    const pool = getRandPool();
    const countEl = document.getElementById('randPoolCount');
    const spinBtn = document.getElementById('spinBtn');
    if (selectedPlayerIds.size === 0) {
        countEl.textContent = 'Select players to build the deck pool';
    } else {
        countEl.textContent = `${pool.length} deck${pool.length !== 1 ? 's' : ''} in pool`;
    }
    spinBtn.disabled = pool.length === 0 || isSpinning;
    pool.forEach(deck => {
        if (_prefetchedDeckIds.has(deck.deckId) || !deck.commanderArtUrl) return;
        _prefetchedDeckIds.add(deck.deckId);
        const img = new Image();
        img.src = deck.commanderArtUrl;
    });
}

function showSlotDeck(deck, durMs) {
    const stage = document.getElementById('slotStage');
    const fadeDur = Math.min(Math.round(durMs * 0.65), 160);
    const colors = deck.colorIdentity ? Array.from(deck.colorIdentity) : [];
    const pips = colors.map(c => `<span class="pip pip-${c}"></span>`).join('');

    const card = document.createElement('div');
    card.className = 'slot-card';
    card.style.transition = `opacity ${fadeDur}ms ease`;
    card.innerHTML = `
        <div class="deck-pic">
            <div class="slot-card-img">
                ${deckArtImg(deck)}
            </div>
            <div class="deck-overlay">
                <div class="deck-name">${escHtml(deck.name)}</div>
                <div class="deck-footer">
                    <div class="deck-owner">${escHtml(deck.ownerDisplayName || deck.ownerName || '')}</div>
                    <div class="color-pips">${pips}</div>
                </div>
            </div>
        </div>
        ${deckArtCredit(deck)}`;

    // Fade out the outgoing card and remove it after the transition
    if (_slotActiveCard) {
        const old = _slotActiveCard;
        old.style.transition = `opacity ${fadeDur}ms ease`;
        old.style.opacity = '0';
        setTimeout(() => old.remove(), fadeDur + 20);
    }

    stage.appendChild(card);
    // Force reflow so the browser registers opacity:0 before we transition to 1
    card.offsetHeight;
    card.style.opacity = '1';
    _slotActiveCard = card;
}

function spinReel() {
    const pool = getRandPool();
    if (!pool.length || isSpinning) return;

    isSpinning = true;
    const spinBtn = document.getElementById('spinBtn');
    const confirmRandBtn = document.getElementById('confirmRandBtn');
    const machine = document.getElementById('slotMachine');
    const stage = document.getElementById('slotStage');

    spinBtn.disabled = true;
    spinBtn.textContent = 'Spinning…';
    confirmRandBtn.style.display = 'none';
    machine.classList.remove('winner');
    machine.classList.add('spinning');
    stage.innerHTML = '';
    _slotActiveCard = null;
    selectedDeckId = null;

    const winner = pool[Math.floor(Math.random() * pool.length)];
    const totalTicks = 20 + Math.floor(Math.random() * 5);
    let tick = 0;
    let lastDeckId = null;

    function nextTick() {
        tick++;
        const progress = tick / totalTicks;
        // starts ~60ms, eases to ~550ms
        const delay = Math.round(60 + Math.pow(progress, 2.2) * 490);
        let deck;
        if (tick === totalTicks) {
            deck = winner;
        } else {
            const candidates = pool.length > 1 ? pool.filter(d => d.deckId !== lastDeckId) : pool;
            deck = candidates[Math.floor(Math.random() * candidates.length)];
        }
        lastDeckId = deck.deckId;
        showSlotDeck(deck, Math.min(delay, 220));

        if (tick < totalTicks) {
            setTimeout(nextTick, delay);
        } else {
            isSpinning = false;
            selectedDeckId = winner.deckId;
            machine.classList.remove('spinning');
            machine.classList.add('winner');
            confirmRandBtn.style.display = '';
            spinBtn.disabled = false;
            spinBtn.textContent = 'Spin Again';
        }
    }

    nextTick();
}

document.addEventListener('DOMContentLoaded', init);

document.addEventListener('authChanged', async (e) => {
    if (!e.detail.authenticated) return;
    const loginStep = document.getElementById('stepLogin');
    if (!loginStep || !loginStep.classList.contains('active')) return;

    const token = localStorage.getItem('authToken');
    if (!token) return;

    try {
        const dr = await fetch('/api/device/token', {
            method: 'POST',
            headers: { 'Authorization': `Bearer ${token}` },
        });
        if (!dr.ok) return;
        const ddata = await dr.json();
        currentToken = ddata.access_token;
        currentPlayerId = ddata.player_id || null;
        localStorage.setItem(DEVICE_TOKEN_KEY, currentToken);
        if (currentPlayerId) localStorage.setItem(DEVICE_PLAYER_KEY, String(currentPlayerId));
        currentPlayerId ? await loadDecks() : await loadClaim();
    } catch { /* ignore */ }
});

function toggleMyDecks(el) {
    el.classList.toggle('on');
    filterDecks();
}
