/* The RSVP strip on an upcoming event's page (macros/event.html's rsvp_strip). Shared with the other
   app byte for byte, like the macro: change both. The page itself is the same for everyone, so this
   asks the server about the signed-in player. The server decides everything it says
   (event_view.py's rsvp_answer). */
let rsvpAnswer = null;

function rsvpHeaders() {
    return (window.authHeaders || window.centralAuthHeaders)();
}

function showRsvp(answer) {
    const strip = document.querySelector("[data-rsvp-url]");
    const button = strip.querySelector("[data-rsvp-button]");
    rsvpAnswer = answer;
    strip.querySelector("[data-rsvp-note]").textContent = answer.text;
    strip.querySelector("[data-rsvp-sign-in]").hidden = answer.state !== "signedOut";
    button.hidden = !answer.button;
    button.disabled = false;
    button.textContent = answer.button || "";
    button.classList.toggle("btn-primary", answer.going === true);
    button.classList.toggle("btn-secondary", answer.going !== true);
}

async function askRsvp(body) {
    const url = document.querySelector("[data-rsvp-url]").dataset.rsvpUrl;
    if (!rsvpHeaders().Authorization) return { state: "signedOut", text: "" };
    const res = await fetch(url, { method: body ? "POST" : "GET", headers: rsvpHeaders(), body: body && JSON.stringify(body) });
    if (res.status === 401) return { state: "signedOut", text: "" };
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That didn't save. Try again.");
    return data;
}

async function loadRsvp() {
    try {
        showRsvp(await askRsvp());
    } catch (err) {
        showRsvp({ state: "error", text: "Couldn't check your RSVP. Reload the page to try again." });
    }
}

async function saveRsvp() {
    if (rsvpAnswer.confirm && !confirm(rsvpAnswer.confirm)) return;
    document.querySelector("[data-rsvp-button]").disabled = true;
    try {
        const answer = await askRsvp({ going: rsvpAnswer.going });
        if (answer.state !== "signedOut") { location.reload(); return; }  // the counts on the page changed too
        showRsvp(answer);
    } catch (err) {
        toast(err.message, "error");
        loadRsvp();  // such as the last spot going to someone else
    }
}

// Both apps' sign-in helpers load after this script.
document.addEventListener("DOMContentLoaded", () => {
    if (document.querySelector("[data-rsvp-url]")) loadRsvp();
});
