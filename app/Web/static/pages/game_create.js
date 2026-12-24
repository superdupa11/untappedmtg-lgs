/* Moved from templates/game_create.html, where it ran inline (Tududi 434). */
let ALL_PLAYERS = [];
let DECKS_BY_PLAYER = {};
let slotCount = 0;
// Slot element ids only ever count up, so removing a slot and adding another never reuses an id.
let nextSlotId = 0;
const DEFAULT_MAX_PLAYERS = 4;

document.addEventListener("DOMContentLoaded", async () => {
    const token = localStorage.getItem("authToken");
    if (!token || isTokenExpired(token)) {
        window.location.href = "/games";
        return;
    }
    await loadPlayers();
    await loadDecksForFormat();
    addPlayerSlot();
    addPlayerSlot();
});

async function loadPlayers() {
    try {
        const res = await fetch("/api/players?active=true", { headers: authHeaders() });
        ALL_PLAYERS = res.ok ? await res.json() : [];
    } catch (err) {
        toast("Failed to load players", "error");
    }
}

async function loadDecksForFormat() {
    const gameFormatId = parseInt(document.getElementById("gameFormatId").value) || 0;
    try {
        const res = await fetch(`/api/decks?active=true&game_format_id=${gameFormatId}`, { headers: authHeaders() });
        const decks = res.ok ? await res.json() : [];
        DECKS_BY_PLAYER = {};
        decks.forEach(d => {
            if (!DECKS_BY_PLAYER[d.ownerId]) DECKS_BY_PLAYER[d.ownerId] = [];
            DECKS_BY_PLAYER[d.ownerId].push(d);
        });
    } catch (err) {
        toast("Failed to load decks", "error");
    }
}

// Deck eligibility depends on the chosen format, so re-fetch and refresh every already-picked
// player's deck dropdown whenever the format changes.
async function onFormatChange() {
    await loadDecksForFormat();
    document.querySelectorAll(".player-select").forEach(sel => {
        const n = sel.id.split("-")[1];
        if (sel.value) onPlayerChange(n);
    });
    syncPlayerLimit();
}

// The most seats any of the selected format's layouts has (Commander's 6-player FFA, a duel
// format's 2), so the form allows the same pod sizes the tablet offers.
function maxPlayers() {
    const opt = document.getElementById("gameFormatId").selectedOptions[0];
    return parseInt(opt?.dataset.maxPlayers) || DEFAULT_MAX_PLAYERS;
}

function addPlayerSlot() {
    const max = maxPlayers();
    if (slotCount >= max) { toast(`Maximum ${max} players for this format`, "error"); return; }
    slotCount++;
    const n = ++nextSlotId;
    const slot = document.createElement("div");
    slot.className = "player-slot";
    slot.id = `slot-${n}`;
    slot.innerHTML = `
        <div class="player-slot-header">
            <span class="player-slot-label">Player ${slotCount}</span>
            ${slotCount > 2 ? `<button type="button" class="btn btn-icon delete btn-sm" data-on-click="removeSlot" data-args='[${n}]'>✕</button>` : ''}
        </div>
        <div class="form-grid">
            <div class="form-group">
                <label class="form-label">Player</label>
                <select class="form-select player-select" id="player-${n}" data-on-change="onPlayerChange" data-args='[${n}]' required>
                    <option value="">— select player —</option>
                    ${ALL_PLAYERS.map(p => `<option value="${p.playerId}">${p.displayName || p.playerName}</option>`).join("")}
                </select>
            </div>
            <div class="form-group">
                <label class="form-label">Deck</label>
                <select class="form-select deck-select" id="deck-${n}" required>
                    <option value="">— select player first —</option>
                </select>
            </div>
            <div class="form-group">
                <label class="form-label">Turn Order</label>
                <input class="form-input turn-input" type="number" id="turn-${n}" value="${slotCount}" min="1" required>
            </div>
            <div class="form-group">
                <label class="form-label">Ending Life Total</label>
                <input class="form-input" type="number" id="life-${n}" value="40" required>
            </div>
            <div class="form-group">
                <label class="form-label">Poison Counters</label>
                <input class="form-input" type="number" id="poison-${n}" value="0" min="0">
            </div>
            <div class="form-group">
                <label class="form-label">Team</label>
                <select class="form-select" id="team-${n}">
                    <option value="">None</option>
                    <option value="A">Team A</option>
                    <option value="B">Team B</option>
                    <option value="C">Team C</option>
                </select>
            </div>
        </div>`;
    document.getElementById("playerSlots").appendChild(slot);
    syncPlayerLimit();
}

function removeSlot(n) {
    document.getElementById(`slot-${n}`).remove();
    slotCount = document.querySelectorAll(".player-slot").length;
    rebuildWinnerSelect();
    syncPlayerLimit();
}

// Turn order also allows up to the slot count, so too many slots after a format change is
// reported by submitGame rather than as a turn-order error.
function syncPlayerLimit() {
    const max = maxPlayers();
    document.getElementById("addSlotBtn").disabled = slotCount >= max;
    document.querySelectorAll(".turn-input").forEach(el => el.max = Math.max(max, slotCount));
}

function onPlayerChange(n) {
    const playerId = parseInt(document.getElementById(`player-${n}`).value);
    const deckSel = document.getElementById(`deck-${n}`);
    const decks = DECKS_BY_PLAYER[playerId] || [];
    deckSel.innerHTML = decks.length
        ? `<option value="">— select deck —</option>` + decks.map(d =>
            `<option value="${d.deckId}">${d.name}${d.legalityStatus === 'illegal' ? ' ⚠ illegal for format' : ''}</option>`
          ).join("")
        : `<option value="">No decks for this format</option>`;
    deckSel.addEventListener("change", rebuildWinnerSelect);
    rebuildWinnerSelect();
}

function rebuildWinnerSelect() {
    const sel = document.getElementById("winningDeckId");
    const slots = document.querySelectorAll(".player-slot");
    const opts = ['<option value="">— select winner —</option>'];
    slots.forEach(slot => {
        const id = slot.id.split("-")[1];
        const deckEl = document.getElementById(`deck-${id}`);
        const playerEl = document.getElementById(`player-${id}`);
        if (deckEl && deckEl.value && playerEl && playerEl.value) {
            const deckName = deckEl.options[deckEl.selectedIndex]?.text || "Deck";
            const playerName = playerEl.options[playerEl.selectedIndex]?.text || "Player";
            opts.push(`<option value="${deckEl.value}">${playerName} — ${deckName}</option>`);
        }
    });
    sel.innerHTML = opts.join("");
}

document.querySelectorAll(".deck-select").forEach(el => el.addEventListener("change", rebuildWinnerSelect));

async function submitGame(e) {
    e.preventDefault();
    const slots = document.querySelectorAll(".player-slot");
    if (slots.length < 2) { toast("Add at least 2 players", "error"); return; }
    const max = maxPlayers();
    if (slots.length > max) { toast(`This format allows at most ${max} players. Remove a player or pick another format.`, "error"); return; }

    const winningDeckId = parseInt(document.getElementById("winningDeckId").value);
    if (!winningDeckId) { toast("Select a winning deck", "error"); return; }

    const gameFormatId = parseInt(document.getElementById("gameFormatId").value);
    const gameTime = parseInt(document.getElementById("gameTime").value) || null;

    // Keyed by seat (position_id), one entry per player in the game.
    const commanderDamage = Object.fromEntries([...slots].map((_, idx) => [`player${idx + 1}`, 0]));
    const players = [];
    let valid = true;
    slots.forEach((slot, idx) => {
        const id = slot.id.split("-")[1];
        const playerId = parseInt(document.getElementById(`player-${id}`).value);
        const deckId = parseInt(document.getElementById(`deck-${id}`).value);
        const turnOrder = parseInt(document.getElementById(`turn-${id}`).value);
        const lifeTotal = parseInt(document.getElementById(`life-${id}`).value);
        const poisonCounters = parseInt(document.getElementById(`poison-${id}`).value) || 0;
        const team = document.getElementById(`team-${id}`).value || null;
        if (!playerId || !deckId) { valid = false; }
        players.push({
            player_id: playerId,
            position_id: idx + 1,
            deck_id: deckId,
            turn_order: turnOrder,
            poison_counters: poisonCounters,
            life_total: lifeTotal,
            commander_damage_received: { ...commanderDamage },
            team: team
        });
    });

    if (!valid) { toast("Fill in all player and deck fields", "error"); return; }

    const payload = { players, winning_deck_id: winningDeckId, game_format_id: gameFormatId };
    if (gameTime) payload.game_time = gameTime;

    try {
        const res = await fetch("/api/games", {
            method: "POST",
            headers: authHeaders(),
            body: JSON.stringify(payload)
        });

        if (res.status === 201 || res.ok) {
            toast("Game logged!", "success");
            setTimeout(() => window.location.href = "/games", 900);
        } else if (res.status === 401) {
            toast("Please sign in first", "error");
        } else {
            const data = await res.json().catch(() => ({}));
            throw new Error(data.detail || `Error ${res.status}`);
        }
    } catch (err) {
        toast(err.message || "Failed to submit game", "error");
    }
}
