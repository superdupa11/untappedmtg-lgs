/* Moved from templates/game_edit.html, where it ran inline (Tududi 434). */
const GAME = pageData("game-edit-data");
const ALL_PLAYERS = GAME.allPlayers;
const ALL_DECKS   = GAME.allDecks;

/* ── Generic search widget factory ───────────────── */
function makeSearchWidget({ inputId, hiddenId, dropdownId, items, getLabel, getSecondary, getItemId, onSelect }) {
    const searchEl   = document.getElementById(inputId);
    const hiddenEl   = document.getElementById(hiddenId);
    const dropdownEl = document.getElementById(dropdownId);
    if (!searchEl) return;

    function renderDropdown(term) {
        const lc = (term || '').toLowerCase();
        const matches = items.filter(item => {
            if (!lc) return true;
            return getLabel(item).toLowerCase().includes(lc) ||
                   (getSecondary(item) || '').toLowerCase().includes(lc);
        }).slice(0, 25);

        if (!matches.length) {
            dropdownEl.innerHTML = '<div class="search-empty">No results found</div>';
        } else {
            dropdownEl.innerHTML = matches.map(item => {
                const sec = getSecondary(item);
                return `<div class="search-item" data-id="${getItemId(item)}">
                    <span class="search-item-primary">${getLabel(item)}</span>
                    ${sec ? `<span class="search-item-secondary">${sec}</span>` : ''}
                </div>`;
            }).join('');
            dropdownEl.querySelectorAll('.search-item').forEach(el => {
                el.addEventListener('mousedown', e => {
                    e.preventDefault();
                    const id   = el.dataset.id;
                    const item = items.find(i => String(getItemId(i)) === String(id));
                    hiddenEl.value  = id;
                    searchEl.value  = item ? getLabel(item) : el.querySelector('.search-item-primary').textContent;
                    dropdownEl.style.display = 'none';
                    if (onSelect) onSelect(id, item);
                });
            });
        }
        dropdownEl.style.display = 'block';
    }

    searchEl.addEventListener('focus', () => renderDropdown(searchEl.value));
    searchEl.addEventListener('input', () => { hiddenEl.value = ''; renderDropdown(searchEl.value); });
    searchEl.addEventListener('blur',  () => { setTimeout(() => { dropdownEl.style.display = 'none'; }, 160); });
    searchEl.addEventListener('keydown', e => { if (e.key === 'Escape') { dropdownEl.style.display = 'none'; searchEl.blur(); } });

    return { prefill(id) {
        if (!id) return;
        const item = items.find(i => String(getItemId(i)) === String(id));
        if (item) {
            hiddenEl.value = id;
            searchEl.value = getLabel(item);
        }
    }};
}

/* ── Per-slot initialisation ──────────────────────── */
function initSlot(n, playerId, deckId) {
    // Player search — "RealName (apiUsername)" / "PlayerName"
    const playerWidget = makeSearchWidget({
        inputId:    `player-search-${n}`,
        hiddenId:   `player-${n}`,
        dropdownId: `player-dropdown-${n}`,
        items:      ALL_PLAYERS,
        getItemId:  p => p.playerId,
        getLabel:   p => p.displayName || p.playerName,
        getSecondary: p => p.apiUsername || '',
        onSelect:   () => updateWinnerSelect(),
    });
    playerWidget.prefill(playerId);

    // Deck search — "DeckName — OwnerName"
    const deckWidget = makeSearchWidget({
        inputId:    `deck-search-${n}`,
        hiddenId:   `deck-${n}`,
        dropdownId: `deck-dropdown-${n}`,
        items:      ALL_DECKS,
        getItemId:  d => d.deckId,
        getLabel:   d => d.name,
        getSecondary: d => d.ownerDisplayName || d.ownerName || '',
        onSelect:   () => updateWinnerSelect(),
    });
    deckWidget.prefill(deckId);
}

/* ── Winning-deck select sync ─────────────────────── */
function updateWinnerSelect() {
    const sel = document.getElementById("winningDeckId");
    if (!sel) return;
    const currentWinner = sel.value;
    const slots = document.querySelectorAll(".player-slot");
    const opts  = ['<option value="">— select winner —</option>'];
    slots.forEach(slot => {
        const n        = slot.id.split("-")[1];
        const deckId   = document.getElementById(`deck-${n}`)?.value;
        const playerId = document.getElementById(`player-${n}`)?.value;
        if (!deckId || !playerId) return;
        const deck   = ALL_DECKS.find(d => String(d.deckId) === String(deckId));
        const player = ALL_PLAYERS.find(p => String(p.playerId) === String(playerId));
        const label  = `${player?.displayName || player?.playerName || 'Player'} — ${deck?.name || 'Deck'}`;
        opts.push(`<option value="${deckId}"${deckId == currentWinner ? ' selected' : ''}>${label}</option>`);
    });
    sel.innerHTML = opts.join("");
}

/* ── Bootstrap on load ───────────────────────────── */
document.addEventListener("DOMContentLoaded", () => {
    const token  = localStorage.getItem("authToken");
    if (!token || isTokenExpired(token) || !can("games", "edit")) {
        window.location.href = `/games/${GAME.gameId}`;
        return;
    }

    (GAME.slots || []).forEach((p, i) => { initSlot(i + 1, p.playerId, p.deckId); });
});

/* ── Submit ───────────────────────────────────────── */
async function submitEdit(e) {
    e.preventDefault();
    if (!GAME.slots) return;  // no such game, so no form
    const gameId       = GAME.gameId;
    const gameFormatId = parseInt(document.getElementById("gameFormatId").value);
    const gameTimeVal  = parseInt(document.getElementById("gameTime").value) || null;
    const winnerVal    = document.getElementById("winningDeckId").value;
    const winningDeckId = winnerVal ? parseInt(winnerVal) : null;

    // Validate all player + deck slots are filled
    const slots = document.querySelectorAll(".player-slot");
    for (const slot of slots) {
        const n = slot.id.split("-")[1];
        if (!document.getElementById(`player-${n}`)?.value) {
            toast(`Player ${n}: select a player before saving`, "error");
            document.getElementById(`player-search-${n}`)?.focus();
            return;
        }
        if (!document.getElementById(`deck-${n}`)?.value) {
            toast(`Player ${n}: select a deck before saving`, "error");
            document.getElementById(`deck-search-${n}`)?.focus();
            return;
        }
    }

    // 1 — PATCH game-level fields
    const gamePayload = { gameFormatID: gameFormatId };
    if (winningDeckId) gamePayload.winningDeckId = winningDeckId;
    if (gameTimeVal) {
        const h = String(Math.floor(gameTimeVal / 60)).padStart(2, '0');
        const m = String(gameTimeVal % 60).padStart(2, '0');
        gamePayload.gameTime = `${h}:${m}`;
    }

    try {
        const gameRes = await fetch(`/api/games/${gameId}`, {
            method: "PATCH",
            headers: authHeaders(),
            body: JSON.stringify(gamePayload)
        });
        if (!gameRes.ok) {
            if (gameRes.status === 403) { toast("Your role doesn't allow this", "error"); return; }
            const data = await gameRes.json().catch(() => ({}));
            throw new Error(data.detail || `Error ${gameRes.status}`);
        }
    } catch (err) {
        toast(err.message || "Failed to update game settings", "error");
        return;
    }

    // 2 — PATCH each player's game detail record
    let allOk = true;
    for (const slot of slots) {
        const n          = slot.id.split("-")[1];
        const detailId   = slot.dataset.detailId;
        const playerId   = parseInt(document.getElementById(`player-${n}`).value) || null;
        const deckId     = parseInt(document.getElementById(`deck-${n}`).value) || null;
        const turnOrder  = parseInt(document.getElementById(`turn-${n}`).value) || null;
        const lifeInput  = document.getElementById(`life-${n}`).value;
        const lifeTotal  = lifeInput !== '' ? parseInt(lifeInput) : null;
        const poisonCounters = parseInt(document.getElementById(`poison-${n}`).value) || 0;
        const elimVal    = document.getElementById(`elim-${n}`).value;
        const elimMethodId = elimVal ? parseInt(elimVal) : null;
        // '' clears the team: the patch proc keeps the old Team when it gets NULL.
        const team       = document.getElementById(`team-${n}`).value;

        const detailPayload = { poisonCounters, team };
        if (playerId)        detailPayload.playerId    = playerId;
        if (deckId)          detailPayload.deckId      = deckId;
        if (turnOrder)       detailPayload.turnOrder   = turnOrder;
        if (lifeTotal !== null) detailPayload.lifeTotal = lifeTotal;
        if (elimMethodId)    detailPayload.eliminationMethodId = elimMethodId;

        try {
            const res = await fetch(`/api/games/details/${detailId}`, {
                method: "PATCH",
                headers: authHeaders(),
                body: JSON.stringify(detailPayload)
            });
            if (!res.ok) {
                const data = await res.json().catch(() => ({}));
                toast(`Player ${n}: ${data.detail || res.status}`, "error");
                allOk = false;
            }
        } catch (err) {
            toast(err.message || `Failed to update player ${n}`, "error");
            allOk = false;
        }
    }

    if (allOk) {
        toast("Game updated!", "success");
        setTimeout(() => window.location.href = `/games/${gameId}`, 900);
    }
}
