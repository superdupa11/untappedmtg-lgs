/* Moved from templates/player_edit.html, where it ran inline (Tududi 434). */
const PLAYER = pageData("player-edit-data");
const SAVED_CARD = PLAYER.favoriteCard;
let favoriteCard = {
    name: SAVED_CARD.name,
    scryfallId: SAVED_CARD.scryfallId,
    focusX: SAVED_CARD.focusX ?? 50,
    focusY: SAVED_CARD.focusY ?? 50,
    artist: SAVED_CARD.artist,
    setCode: SAVED_CARD.setCode,
    face: SAVED_CARD.face || 'front',
};
let favCardSearchTimer = null;

function debouncedFavCardSearch() {
    clearTimeout(favCardSearchTimer);
    const q = document.getElementById('favCardQuery').value.trim();
    if (q.length < 2) {
        document.getElementById('favCardDropdown').style.display = 'none';
        document.getElementById('favCardError').style.display = 'none';
        return;
    }
    favCardSearchTimer = setTimeout(searchFavCard, 350);
}

async function searchFavCard() {
    const q = document.getElementById('favCardQuery').value.trim();
    if (!q) return;
    const errEl = document.getElementById('favCardError');
    const dropdown = document.getElementById('favCardDropdown');
    errEl.style.display = 'none';
    try {
        const res = await fetch(`https://api.scryfall.com/cards/search?q=name:*${encodeURIComponent(q)}*&order=name&unique=cards`);
        if (!res.ok) {
            dropdown.style.display = 'none';
            errEl.textContent = 'No cards found';
            errEl.style.display = 'block';
            return;
        }
        const data = await res.json();
        const cards = (data.data || []).slice(0, 12);
        if (cards.length === 0) {
            dropdown.style.display = 'none';
            errEl.textContent = 'No cards found';
            errEl.style.display = 'block';
            return;
        }
        dropdown.innerHTML = cards.map((c, i) =>
            `<div data-idx="${i}" data-on-click="selectFavCard" data-args='[${i}]' style="padding:10px 14px;cursor:pointer;font-size:14px;border-bottom:1px solid var(--border);" class="hover-tint">
                <span style="font-weight:500;">${c.name}</span>
                <span style="color:var(--text-secondary);font-size:12px;margin-left:8px;">${c.type_line || ''}</span>
            </div>`
        ).join('');
        dropdown._cards = cards;
        const rect = document.getElementById('favCardQuery').getBoundingClientRect();
        dropdown.style.top = (rect.bottom + 4) + 'px';
        dropdown.style.left = rect.left + 'px';
        dropdown.style.width = rect.width + 'px';
        dropdown.style.display = 'block';
    } catch (err) {
        dropdown.style.display = 'none';
        errEl.textContent = 'Search failed — check your connection';
        errEl.style.display = 'block';
    }
}

function selectFavCard(idx) {
    const dropdown = document.getElementById('favCardDropdown');
    const card = dropdown._cards[idx];
    dropdown.style.display = 'none';
    document.getElementById('favCardQuery').value = card.name;
    favoriteCard = { name: card.name, scryfallId: card.id, focusX: 50, focusY: 50, artist: card.artist || null, setCode: card.set || null, face: 'front' };
    document.getElementById('favCardName').textContent = card.name;
    document.getElementById('favCardPreview').style.display = 'flex';
    loadFavArtPrints(card);
}

async function loadFavArtPrints(card, preselectId) {
    const wrap = document.getElementById('favArtSelectorWrap');
    const grid = document.getElementById('favArtSelector');
    const loading = document.getElementById('favArtLoading');
    wrap.style.display = 'block';
    grid.innerHTML = '';
    loading.style.display = 'block';
    try {
        const res = await fetch(card.prints_search_uri + '&order=released');
        const data = await res.json();
        loading.style.display = 'none';
        const prints = artOptions(data.data || []);
        if (prints.length === 0) {
            wrap.style.display = 'none';
            applyFavArt(card.id);
            return;
        }
        grid.innerHTML = prints.map((p, i) =>
            `<div id="favArt_${i}" data-on-click="selectFavArt" data-args='[${i}]' title="${p.set_name} (${p.released_at ? p.released_at.slice(0,4) : ''})${p._face === 'back' ? ' — back' : ''}${p.artist ? ` · Art by ${escapeArtist(p.artist)}` : ''}"
                style="cursor:pointer;border-radius:6px;overflow:hidden;border:2px solid transparent;flex-shrink:0;transition:border-color .15s,transform .15s;" class="hover-grow">
                <img src="/api/scryfall-cache/image/${p.id}?size=art_crop&face=${p._face}" style="width:72px;height:52px;object-fit:cover;display:block;">
            </div>`
        ).join('');
        grid._prints = prints;
        const idx = preselectId ? prints.findIndex(p => p.id === preselectId && p._face === (favoriteCard.face || 'front')) : -1;
        selectFavArt(idx >= 0 ? idx : 0, !preselectId);
    } catch {
        loading.textContent = 'Could not load artwork';
    }
}

function selectFavArt(idx, resetFocus = true) {
    const grid = document.getElementById('favArtSelector');
    const print = grid._prints[idx];
    grid.querySelectorAll('[id^="favArt_"]').forEach(el => el.style.borderColor = 'transparent');
    document.getElementById(`favArt_${idx}`).style.borderColor = 'var(--gold-edge)';
    favoriteCard.scryfallId = print.id;
    favoriteCard.artist = print.artist || null;
    favoriteCard.setCode = print.set || null;
    favoriteCard.face = print._face;
    if (resetFocus) { favoriteCard.focusX = 50; favoriteCard.focusY = 50; }
    applyFavArt(print.id, print._face);
}

// One art option per print, except reversible cards (e.g. Secret Lair double-sided reprints),
// whose two faces are the same card with different illustrations - those get a tile per face.
// Each option has the chosen face's image_uris/artist flattened onto it, so the save path can
// read selectedPrint.image_uris/artist without caring which face was picked. Transform/MDFC
// backs are a different card, so those only offer the front face.
function artOptions(prints) {
    const options = [];
    for (const p of prints) {
        const faces = p.card_faces || [];
        if (p.image_uris?.art_crop) {
            options.push({ ...p, _face: "front" });
        } else if (faces[0]?.image_uris?.art_crop) {
            const faceCount = p.layout === "reversible_card" ? Math.min(faces.length, 2) : 1;
            for (let f = 0; f < faceCount; f++) {
                if (!faces[f]?.image_uris?.art_crop) continue;
                options.push({ ...p, image_uris: faces[f].image_uris, artist: faces[f].artist || p.artist,
                               _face: f === 0 ? "front" : "back" });
            }
        }
    }
    return options;
}

// Uses the same art_crop image (/api/scryfall-cache/image/{id}?size=art_crop) that the
// avatar/Planeswalker art actually render with, so the clicked focal point lines up with
// what players will actually see - just the illustration, not the full card+text.
function applyFavArt(scryfallId, face = 'front') {
    document.getElementById('favFocusWrap').style.display = scryfallId ? 'block' : 'none';
    if (!scryfallId) return;
    document.getElementById('favFocusImg').src = `/api/scryfall-cache/image/${scryfallId}?size=art_crop&face=${face}`;
    document.getElementById('favArtCredit').innerHTML = artistName(favoriteCard.artist);
    updateFavFocusPreview();
}

function setFavCardFocus(e) {
    const wrap = document.getElementById('favFocusImgWrap');
    const rect = wrap.getBoundingClientRect();
    favoriteCard.focusX = Math.min(100, Math.max(0, Math.round(((e.clientX - rect.left) / rect.width) * 1000) / 10));
    favoriteCard.focusY = Math.min(100, Math.max(0, Math.round(((e.clientY - rect.top) / rect.height) * 1000) / 10));
    updateFavFocusPreview();
}

function updateFavFocusPreview() {
    const pos = `${favoriteCard.focusX}% ${favoriteCard.focusY}%`;
    document.getElementById('favFocusMarker').style.left = favoriteCard.focusX + '%';
    document.getElementById('favFocusMarker').style.top = favoriteCard.focusY + '%';
    const imgUrl = document.getElementById('favFocusImg').src;
    document.getElementById('favAvatarPreview').style.backgroundImage = `url('${imgUrl}')`;
    document.getElementById('favAvatarPreview').style.backgroundPosition = pos;
    document.getElementById('favPwPreview').style.backgroundImage = `url('${imgUrl}')`;
    document.getElementById('favPwPreview').style.backgroundPosition = pos;
}

function clearFavCard() {
    favoriteCard = { name: null, scryfallId: null, focusX: 50, focusY: 50, artist: null, setCode: null };
    document.getElementById('favCardQuery').value = '';
    document.getElementById('favCardPreview').style.display = 'none';
    document.getElementById('favArtSelectorWrap').style.display = 'none';
    document.getElementById('favFocusWrap').style.display = 'none';
}

document.addEventListener('click', (e) => {
    if (!e.target.closest('#favCardQuery') && !e.target.closest('#favCardDropdown')) {
        document.getElementById('favCardDropdown').style.display = 'none';
    }
});

async function submitEdit(e) {
    e.preventDefault();
    const name = document.getElementById('playerName').value.trim();
    const activeVal = document.querySelector('input[name="active"]:checked').value === 'true';

    const usernameEl = document.getElementById('usernameField');
    const errEl = document.getElementById('usernameError');
    if (errEl) errEl.style.display = 'none';
    if (usernameEl) {
        const newUsername = usernameEl.value.trim();
        if (newUsername && newUsername !== usernameEl.defaultValue) {
            try {
                const res = await fetch('/api/users/me', {
                    method: 'PATCH',
                    headers: authHeaders(),
                    body: JSON.stringify({ username: newUsername }),
                });
                if (!res.ok) {
                    const data = await res.json().catch(() => ({}));
                    errEl.textContent = data.detail || 'Failed to update display name';
                    errEl.style.display = 'block';
                    return;
                }
                // Saved: a retry after a later error shouldn't send it again.
                usernameEl.defaultValue = newUsername;
                localStorage.setItem('authUser', newUsername);
            } catch {
                errEl.textContent = 'Failed to update display name';
                errEl.style.display = 'block';
                return;
            }
        }
    }

    const payload = { playerName: name, active: activeVal, realName: document.getElementById('realName').value.trim() };
    if (favoriteCard.name) payload.favoriteCardName = favoriteCard.name;
    if (favoriteCard.scryfallId) payload.favoriteCardScryfallId = favoriteCard.scryfallId;
    if (favoriteCard.scryfallId) {
        payload.favoriteCardArtFocusX = favoriteCard.focusX;
        payload.favoriteCardArtFocusY = favoriteCard.focusY;
        payload.favoriteCardArtist = favoriteCard.artist || '';
        payload.favoriteCardSetCode = favoriteCard.setCode || '';
        // Always sent - the PATCH proc treats NULL as "no change", so omitting it would leave
        // a previous 'back' in place after switching to a front-face print.
        payload.favoriteCardFace = favoriteCard.face || 'front';
    }
    const colorRaw = document.getElementById('favoriteColorIdentityId').value;
    if (colorRaw) payload.favoriteColorIdentityId = parseInt(colorRaw, 10);

    try {
        const res = await fetch(`/api/players/${PLAYER.playerId}`, {
            method: 'PATCH',
            headers: authHeaders(),
            body: JSON.stringify(payload)
        });
        if (!res.ok) {
            if (res.status === 401) { toast('Please sign in first', 'error'); return; }
            throw new Error('Update failed');
        }
        toast('Player updated', 'success');
        setTimeout(() => window.location.href = `/players/${PLAYER.playerId}`, 800);
    } catch (err) {
        toast(err.message || 'Failed to update player', 'error');
    }
}

async function loadClaimCard() {
    const token = localStorage.getItem("authToken");
    if (!token || isTokenExpired(token)) return;

    const myPlayerId = parseInt(localStorage.getItem("authPlayerId") || "0", 10);
    if (myPlayerId) {
        let playerName = `Player #${myPlayerId}`;
        try {
            const res = await fetch(`/api/players/${myPlayerId}`, { headers: authHeaders() });
            if (res.ok) playerName = (await res.json()).playerName;
        } catch { /* fall back to the placeholder name above */ }
        document.getElementById("linkedPlayerName").textContent = playerName;
        document.getElementById("linkedPlayerView").style.display = "";
        document.getElementById("claimPlayerView").style.display = "none";
        document.getElementById("linkPlayerCard").style.display = "";
        return;
    }

    try {
        const res = await fetch("/api/auth/unlinked-players");
        const players = await res.json();
        if (!players.length) return;

        const select = document.getElementById("claimPlayerSelect");
        select.innerHTML = '<option value="">— Select a player —</option>';
        players.forEach(p => {
            const opt = document.createElement("option");
            opt.value = p.playerId;
            opt.textContent = p.playerName;
            if (p.playerId === PLAYER.playerId) opt.selected = true;
            select.appendChild(opt);
        });

        document.getElementById("linkedPlayerView").style.display = "none";
        document.getElementById("claimPlayerView").style.display = "";
        document.getElementById("linkPlayerCard").style.display = "";
    } catch { /* silent */ }
}

async function claimPlayer() {
    const playerId = parseInt(document.getElementById("claimPlayerSelect").value);
    if (!playerId) { toast("Please select a player", "error"); return; }
    try {
        const res = await fetch("/api/auth/claim-player", {
            method: "POST",
            headers: authHeaders(),
            body: JSON.stringify({ player_id: playerId }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Failed to link player");
        localStorage.setItem("authPlayerId", String(playerId));
        toast("Player linked to your account!", "success");
        setTimeout(() => window.location.href = `/players/${playerId}/edit`, 900);
    } catch (err) {
        toast(err.message, "error");
    }
}

async function unlinkPlayer() {
    if (!confirm("Unlink your account from this player? You can link to a different player afterward.")) return;
    try {
        const res = await fetch("/api/auth/unlink-player", {
            method: "POST",
            headers: authHeaders(),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Failed to unlink player");
        localStorage.removeItem("authPlayerId");
        toast("Account unlinked", "success");
        loadClaimCard();
    } catch (err) {
        toast(err.message, "error");
    }
}

function checkEditAccess() {
    const token = localStorage.getItem("authToken");
    if (!token || isTokenExpired(token)) {
        window.location.href = `/players/${PLAYER.playerId}`;
        return;
    }
    const myPlayerId = parseInt(localStorage.getItem("authPlayerId") || "0", 10);
    if (!can("players", "edit") && myPlayerId !== PLAYER.playerId) {
        window.location.href = `/players/${PLAYER.playerId}`;
    }
}
async function loadExistingFavCardArt() {
    if (!favoriteCard.scryfallId) return;
    try {
        const res = await fetch(`https://api.scryfall.com/cards/${favoriteCard.scryfallId}`);
        if (!res.ok) return;
        const card = await res.json();
        await loadFavArtPrints(card, favoriteCard.scryfallId);
    } catch { /* preview image is cosmetic only */ }
}

/* ── Confirming an email the account was made without a code for (API/handlers/accounts.py) ── */
function emailNote(message, color) {
    const note = document.getElementById("emailNote");
    note.textContent = message;
    note.style.color = `var(--${color})`;
    note.hidden = false;
}

async function postEmailStep(path, body, btnId) {
    const btn = document.getElementById(btnId);
    btn.disabled = true;
    try {
        const res = await fetch(`/api/auth/email/${path}`, { method: "POST", headers: authHeaders(), body: JSON.stringify(body) });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || data.error || "That didn't work. Try again in a bit.");
        return data;
    } catch (err) {
        emailNote(err.message, "danger");
        return null;
    } finally {
        btn.disabled = false;
    }
}

async function sendEmailCode() {
    const sent = await postEmailStep("send-code", { email: document.getElementById("emailField").value.trim() }, "emailSendBtn");
    if (!sent) return;
    emailNote(`We sent a 6-digit code to ${sent.email}. It expires in 15 minutes.`, "text-muted");
    document.getElementById("emailCodeRow").hidden = false;
    document.getElementById("emailCode").focus();
}

async function confirmEmail() {
    const done = await postEmailStep("confirm", { code: document.getElementById("emailCode").value.trim() }, "emailConfirmBtn");
    if (!done) return;
    document.getElementById("emailGroup").remove();
    toast("Email confirmed", "success");
}

document.addEventListener("DOMContentLoaded", () => { checkEditAccess(); loadClaimCard(); loadExistingFavCardArt(); });
