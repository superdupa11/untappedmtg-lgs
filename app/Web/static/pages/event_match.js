/* The matchup menu on an event's staff page and live page (macros/event_match.html), and the calls
   both pages' buttons make. */
async function evApi(method, url, body, confirmText) {
    if (confirmText && !confirm(confirmText)) return false;
    try {
        const res = await fetch(url, { method, headers: authHeaders(), body: body ? JSON.stringify(body) : undefined });
        const data = await res.json().catch(() => ({}));
        if (res.status === 401) throw new Error("Sign in again to make changes.");
        if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That didn't save. Try again.");
        location.reload();
        return true;
    } catch (err) {
        toast(err.message, "error");
        return false;
    }
}

function dropEntrant(btn, id, swiss) {
    evApi("POST", `/api/events/entrants/${id}/drop`, { dropped: true }, `Drop ${btn.dataset.name}? ` + (swiss
        ? "They keep their results but aren't paired again, and a match they haven't finished goes to their opponent."
        : "They keep the results they have. Every match they haven't finished is a loss, and their opponent gets the win."));
}

let matchOpener = null;

async function openMatch(matchId) {
    const menu = document.getElementById("matchMenu");
    try {
        const res = await fetch(`/events/${menu.dataset.event}/matches/${matchId}`, { headers: { "X-Requested-With": "fetch" } });
        const html = await res.text();
        if (res.status === 404) throw new Error("That match has changed. Reload the page.");
        if (!res.ok || !html.includes('id="mmTitle"')) throw new Error("Sign in again to change matches.");
        matchOpener = document.activeElement;
        document.getElementById("matchMenuBody").innerHTML = html;
        menu.classList.add("open");
        menu.querySelector(".modal-close").focus();
    } catch (err) {
        toast(err.message, "error");
    }
}

function closeMatch() {
    document.getElementById("matchMenu").classList.remove("open");
    if (matchOpener && matchOpener.isConnected) matchOpener.focus();
    matchOpener = null;
}

function pickResult() {
    document.getElementById("mmSave").disabled = false;
}

function saveResult(e, matchId) {
    e.preventDefault();
    const [entrant1Wins, entrant2Wins] = new FormData(e.target).get("result").split("-").map(Number);
    evApi("POST", `/api/events/matches/${matchId}/result`, { entrant1Wins, entrant2Wins });
}

(function () {
    const LINK = 'a[href*="#match-"]';
    const idOf = hash => Number((/^#match-(\d+)$/.exec(hash) || [])[1]) || null;
    document.addEventListener("click", e => {
        if (!(e.target instanceof Element) || e.metaKey || e.ctrlKey || e.shiftKey) return;
        // On a live page card everything but the footer's other links opens it, the players' names too.
        const inCard = !e.target.closest(".ev-foot a") && e.target.closest(".ev-match");
        const link = e.target.closest(LINK) || (inCard && inCard.querySelector(LINK));
        if (!link) return;
        e.preventDefault();
        openMatch(idOf(link.hash));
    });
    document.addEventListener("keydown", e => {
        const menu = document.getElementById("matchMenu");
        if (!menu.classList.contains("open")) return;
        if (e.key === "Escape") closeMatch();
        if (e.key !== "Tab") return;
        // Keep Tab inside the menu while it's open.
        const stops = Array.from(menu.querySelectorAll("a[href], button:not(:disabled), input"));
        const edge = e.shiftKey ? stops[0] : stops[stops.length - 1];
        if (document.activeElement === edge) { e.preventDefault(); (e.shiftKey ? stops[stops.length - 1] : stops[0]).focus(); }
    });
    // A link here from another tab opens its match. The hash goes, so a reload after saving doesn't reopen it.
    const asked = idOf(location.hash);
    if (asked) { history.replaceState(null, "", location.pathname + location.search); openMatch(asked); }
})();
