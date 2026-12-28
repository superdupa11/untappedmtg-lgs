/* RSVPs without an account, on an upcoming event's page (event_detail.html). This sits where event_rsvp.js
   offers to sign in, so it only shows to someone who isn't. The server knows which guest this phone is from
   a cookie that scripts can't read. */
const guestBox = document.querySelector("[data-guest-url]");
let guestAnswer = null;

async function askGuest(body) {
    const res = await fetch(guestBox.dataset.guestUrl, body
        ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
    if (res.status === 429) throw new Error("Too many RSVPs at once. Try again in a minute.");
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "That didn't save. Try again.");
    return data;
}

async function loadGuest() {
    try {
        guestAnswer = await askGuest();
    } catch (err) {
        return;  // signing in is still offered
    }
    const button = guestBox.querySelector("[data-guest-button]");
    const mine = guestAnswer.name && guestAnswer.going !== true && guestAnswer.state !== "soldOut";
    guestBox.querySelector("[data-guest-note]").textContent = mine ? `${guestAnswer.text} RSVP'd as ${guestAnswer.name}.` : guestAnswer.text;
    guestBox.querySelector("[data-guest-sign-in]").hidden = mine;
    button.hidden = !guestAnswer.button;
    button.textContent = guestAnswer.going === true ? `${guestAnswer.button} as a guest` : guestAnswer.button;
}

function guestAction() {
    if (guestAnswer.going) {
        document.getElementById("guestName").value = guestAnswer.name || "";
        document.getElementById("guestModal").classList.add("open");
        document.getElementById("guestName").focus();
    } else if (confirm(guestAnswer.confirm)) {
        askGuest({ going: false }).then(() => location.reload(), err => { toast(err.message, "error"); loadGuest(); });
    }
}

function closeGuest() {
    document.getElementById("guestModal").classList.remove("open");
    document.getElementById("guestError").textContent = "";
}

async function saveGuest(e) {
    e.preventDefault();
    const submit = document.getElementById("guestSubmit");
    submit.disabled = true;
    try {
        await askGuest({ going: true, name: document.getElementById("guestName").value });
        location.reload();  // the counts on the page changed too
    } catch (err) {
        document.getElementById("guestError").textContent = err.message;
        submit.disabled = false;
    }
}

if (guestBox) loadGuest();
