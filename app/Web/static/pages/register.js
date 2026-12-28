/* The Register page: the form, then whatever the server says is next (API/routers/auth.py's register):
   a code emailed to the address, waiting for staff to approve the account, or signing in (layout.js's
   dialog). Signing in reloads the page, and the server sends anyone signed in back to the page
   they came from (home.py's register_page). */
const REGISTER_STEPS = ["registerView", "verifyView", "waitView", "doneView"];
let _pendingEmail = "";

function showRegisterStep(step, focusId) {
    REGISTER_STEPS.forEach(id => { document.getElementById(id).hidden = id !== step; });
    if (focusId) document.getElementById(focusId).focus();
}

function showRegisterError(id, message) {
    const el = document.getElementById(id);
    el.textContent = message;
    el.hidden = !message;
}

async function loadUnlinkedPlayers() {
    try {
        const res = await fetch("/api/auth/unlinked-players");
        const select = document.getElementById("regExistingPlayer");
        const players = await res.json();
        players.forEach(p => select.add(new Option(p.playerName, p.playerId)));
        // Setting up a site, there's only a choice if it already has players.
        const group = document.getElementById("regExistingGroup");
        if (group) group.hidden = !players.length;
    } catch { /* "Create new player" remains the only option */ }
}

function handleExistingPlayerChange() {
    const select = document.getElementById("regExistingPlayer");
    const name = document.getElementById("regFriendlyName");
    name.value = select.value ? select.options[select.selectedIndex].textContent : "";
    name.readOnly = !!select.value;
    name.style.opacity = select.value ? "0.6" : "";
}

/* Posts a step's form, with its button off and saying `busy` until the answer is in. Returns the
   answer, or null with the reason shown above the button. */
async function postRegisterStep(url, body, buttonId, busy, errorId) {
    const btn = document.getElementById(buttonId);
    const label = btn.textContent;
    btn.textContent = busy;
    btn.disabled = true;
    showRegisterError(errorId, "");
    try {
        const res = await fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Something in the form isn't valid");
        return data;
    } catch (err) {
        showRegisterError(errorId, err.message);
        return null;
    } finally {
        btn.textContent = label;
        btn.disabled = false;
    }
}

function accountMade(message) {
    toast(message, "success");
    showRegisterStep("doneView");
    document.getElementById("loginUsername").value = document.getElementById("regUsername").value.trim();
    openLogin();
}

async function handleRegister(e) {
    e.preventDefault();
    const value = id => document.getElementById(id)?.value ?? "";
    if (value("regPassword") !== value("regPasswordConfirm")) {
        showRegisterError("registerError", "Passwords do not match");
        return;
    }
    const email = value("regEmail").trim();
    const answer = await postRegisterStep("/api/auth/register", {
        setup_code: value("regSetupCode").trim() || null,
        username: value("regUsername").trim(),
        friendly_name: value("regFriendlyName").trim(),
        email,
        password: value("regPassword"),
        existing_player_id: value("regExistingPlayer") ? parseInt(value("regExistingPlayer")) : null,
    }, "registerSubmit", "One moment…", "registerError");
    if (!answer) return;
    if (answer.next === "signin") {
        // A new site has nothing to come back to: its admin starts on the admin pages.
        history.replaceState(null, "", "/register?redirect=%2Fadmin");
        accountMade("Your site is set up! You can now sign in.");
        return;
    }
    if (answer.next === "approval") {
        document.getElementById("waitUsername").textContent = value("regUsername").trim();
        showRegisterStep("waitView");
        window.scrollTo(0, 0);
        return;
    }
    _pendingEmail = email;
    document.getElementById("verifyEmailDisplay").textContent = email;
    document.getElementById("verifyCode").value = "";
    showRegisterError("verifyError", "");
    showRegisterStep("verifyView", "verifyCode");
}

async function handleVerify(e) {
    e.preventDefault();
    const made = await postRegisterStep("/api/auth/register/verify", {
        email: _pendingEmail,
        code: document.getElementById("verifyCode").value.trim(),
    }, "verifySubmit", "Verifying…", "verifyError");
    if (made) accountMade("Account created! You can now sign in.");
}

// The dialog's Register link opens this page, so here it only has to get out of the way.
document.getElementById("registerLink").addEventListener("click", e => {
    e.preventDefault();
    closeLogin();
});

loadUnlinkedPlayers();
