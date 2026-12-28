/* Moved from templates/event_manage.html, where it ran inline (Tududi 434). evApi() and dropEntrant() are in
   event_match.js, which the live page uses too. */
const TOURNAMENT_ID = pageData("event-manage-data").tournamentId;

// The New Event page adds ?created=1. It goes, so the reload after the first change doesn't say it again.
if (location.search) history.replaceState(null, "", location.pathname + location.hash);

function addEntrant(e) {
    e.preventDefault();
    const players = [...document.querySelectorAll("[data-entrant-player]")].map(s => ({ playerId: Number(s.value) }));
    if (new Set(players.map(p => p.playerId)).size !== players.length) { toast("Pick different players", "error"); return; }
    const nameEl = document.getElementById("entName");
    evApi("POST", `/api/events/${TOURNAMENT_ID}/entrants`, { name: nameEl ? nameEl.value.trim() : null, players });
}

function enterRsvp(playerId) {
    evApi("POST", `/api/events/${TOURNAMENT_ID}/rsvps/enter`, { playerIds: [playerId] });
}

function removeRsvp(btn, playerId) {
    evApi("DELETE", `/api/events/${TOURNAMENT_ID}/rsvps/${playerId}`, null, `Take ${btn.dataset.name} off the RSVP list?`);
}

// A guest RSVP'd without an account. Checking them in says which player they are, or makes a new one.
let guestId = null;

function openGuest(btn, id) {
    guestId = id;
    document.getElementById("guestMenuTitle").textContent = btn.dataset.name;
    const player = document.getElementById("guestPlayer");
    player.value = btn.dataset.likely || player.options[0].value;
    const name = document.getElementById("guestNew");
    if (name) name.value = btn.dataset.name;
    guestPlayerChanged();
    document.getElementById("guestMenu").classList.add("open");
    player.focus();
}

function closeGuestMenu() {
    document.getElementById("guestMenu").classList.remove("open");
}

function guestPlayerChanged() {
    const isNew = document.getElementById("guestPlayer").value === "new";
    const group = document.getElementById("guestNewGroup");
    if (group) group.hidden = !isNew;
    if (group) document.getElementById("guestNew").required = isNew;
}

function matchGuest(e) {
    e.preventDefault();
    const player = document.getElementById("guestPlayer").value;
    evApi("POST", `/api/events/${TOURNAMENT_ID}/guests/${guestId}/check-in`,
        player === "new" ? { newPlayer: document.getElementById("guestNew").value } : { playerId: Number(player) });
}

function removeGuest(btn, id) {
    evApi("DELETE", `/api/events/${TOURNAMENT_ID}/guests/${id}`, null, `Take ${btn.dataset.name} off the RSVP list?`);
}

function removeEntrant(btn, id) {
    evApi("DELETE", `/api/events/entrants/${id}`, null, `Remove ${btn.dataset.name} from the event?`);
}

function renameEntrant(btn, id) {
    const current = btn.dataset.name;
    const name = prompt("Team name", current);
    if (name && name.trim() && name.trim() !== current) evApi("PATCH", `/api/events/entrants/${id}`, { name: name.trim() });
}

function saveSettings(e, draft) {
    e.preventDefault();
    const body = { name: document.getElementById("setName").value.trim(), startDate: document.getElementById("setDate").value,
                   startTime: document.getElementById("setTime").value || null };
    if (draft) {
        body.gameFormatId = Number(document.getElementById("setFormat").value);
        body.bestOf = Number(document.getElementById("setBestOf").value);
        body.capacity = Number(document.getElementById("setCapacity").value) || null;
        body.rsvpMode = document.getElementById("setRsvp").value || null;
        body.laterDates = document.getElementById("setApplies")?.value === "later";
        Object.assign(body, pairingValues("set"));
        Object.assign(body, limitedValues("set"));
    }
    evApi("PATCH", `/api/events/${TOURNAMENT_ID}`, body);
}

function moveTie(btn, offset) {
    const li = btn.closest("li");
    const other = offset < 0 ? li.previousElementSibling : li.nextElementSibling;
    if (other) offset < 0 ? li.parentNode.insertBefore(li, other) : li.parentNode.insertBefore(other, li);
}

function saveTie(btn) {
    const tie = btn.closest(".rm-tie");
    const ids = [...tie.querySelectorAll("li")].map(li => Number(li.dataset.entrant));
    evApi("POST", `/api/events/${TOURNAMENT_ID}/ties`, { entrantIds: ids });
}

function attachGame(gameId) {
    const matchId = document.getElementById(`fit${gameId}`).value;
    evApi("POST", `/api/events/matches/${matchId}/games`, { gameId });
}

async function deleteEvent() {
    if (!confirm("Delete this event? This can't be undone.")) return;
    try {
        const res = await fetch(`/api/events/${TOURNAMENT_ID}`, { method: "DELETE", headers: authHeaders() });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't delete it");
        location.href = "/events";
    } catch (err) { toast(err.message, "error"); }
}

function saveRounds(e) {
    e.preventDefault();
    evApi("PATCH", `/api/events/${TOURNAMENT_ID}`, { roundCount: Number(document.getElementById("liveRounds").value) });
}
