/* Moved from templates/event_new.html, where it ran inline (Tududi 434). */
// Two-Headed Giant runs best of 1 and 1v1 drafts best of 3, so the format sets the default.
function formatChanged() {
    const opt = document.getElementById("evFormat").selectedOptions[0];
    document.getElementById("evBestOf").value = opt && opt.dataset.teams === "1" ? "1" : "3";
}
(function () {
    const sel = document.getElementById("evFormat");
    if (!sel) return;
    const twoHg = [...sel.options].find(o => /two.?headed/i.test(o.textContent));
    if (twoHg) sel.value = twoHg.value;
    formatChanged();
})();

async function createEvent(e) {
    e.preventDefault();
    const btn = document.getElementById("evCreateBtn");
    btn.disabled = true;
    try {
        const res = await fetch("/api/events", {
            method: "POST", headers: authHeaders(),
            body: JSON.stringify({
                name: document.getElementById("evName").value.trim(),
                startDate: document.getElementById("evDate").value,
                startTime: document.getElementById("evTime").value || null,
                gameFormatId: Number(document.getElementById("evFormat").value),
                bestOf: Number(document.getElementById("evBestOf").value),
                capacity: Number(document.getElementById("evCapacity").value) || null,
                rsvpMode: document.getElementById("evRsvp").value || null,
                weekly: document.getElementById("evRepeats").value === "weekly",
                ...pairingValues("ev"),
                ...limitedValues("ev"),
            }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Couldn't create the event");
        location.href = `/events/${data.tournamentId}/manage?created=1`;
    } catch (err) {
        toast(err.message, "error");
        btn.disabled = false;
    }
}
