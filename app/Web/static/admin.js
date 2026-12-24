/* Shared helpers for the /admin pages (admin_base.html), kept out of layout.html so pages nobody
   but staff open don't load them. The server only sends an admin page to an admin's cookie; the
   API calls carry the bearer token layout.html's sign-in keeps in localStorage, so a page waits
   for that, then runs what it handed to onAdminReady().

   layout.html's script runs after the page's own, so nothing here touches its helpers
   (authHeaders, toast, openLogin) until DOMContentLoaded. */

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function escHtml(str) {
    return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

// "Jul 18, 8:15 AM": short enough for a card on a phone.
const shortDateTime = iso => new Date(iso).toLocaleString(undefined,
    { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

// config.ini values come back as JSON, so a switch may be true or "true".
const isOn = v => v === true || v === "true";

/* ── Forms ── */
function setStatus(id, ok, msg) {
    const el = document.getElementById(id);
    el.textContent = msg;
    el.style.color = ok ? "var(--success)" : "var(--danger)";
    setTimeout(() => { el.textContent = ""; el.style.color = ""; }, 3500);
}

// A status line that stays: what a job last did, or that it started.
function setNote(id, msg, color = "") {
    const el = document.getElementById(id);
    el.textContent = msg;
    el.style.color = color;
}

// macros/admin.html's toggle(): its label says what the switch is set to.
function syncToggle(cb) {
    const label = document.getElementById(`${cb.id}-label`);
    if (!label) return;
    label.textContent = cb.checked ? cb.dataset.on : cb.dataset.off;
    label.classList.toggle("on", cb.checked);
}

function setToggle(id, on) {
    const cb = document.getElementById(id);
    cb.checked = !!on;
    syncToggle(cb);
}

// macros/admin.html's secret()
function toggleVis(inputId, btn) {
    const el = document.getElementById(inputId);
    const show = el.type === "password";
    el.type = show ? "text" : "password";
    btn.style.opacity = show ? "1" : "";
}

// macros/admin.html's info_btn(): the "i" beside a setting shows or hides what it does.
function toggleInfo(btn) {
    const text = document.getElementById(btn.getAttribute("aria-controls"));
    text.hidden = !text.hidden;
    btn.setAttribute("aria-expanded", String(!text.hidden));
}

async function apiError(res, fallback) {
    try { return (await res.json()).detail || fallback; } catch { return fallback; }
}

// PUT a settings section, with a status beside its button and a toast.
async function saveSettings(url, payload, statusId, savedNote, toastText) {
    try {
        const res = await fetch(url, { method: "PUT", headers: authHeaders(), body: JSON.stringify(payload) });
        if (!res.ok) throw new Error(await apiError(res, "Save failed"));
        setStatus(statusId, true, savedNote);
        toast(toastText, "success");
        return true;
    } catch (err) {
        setStatus(statusId, false, err.message);
        toast(err.message, "error");
        return false;
    }
}

// POST that starts a background job, then says so in its status line.
async function startJob(url, statusId, toastText, body) {
    try {
        const res = await fetch(url, { method: "POST", headers: authHeaders(), body: body ? JSON.stringify(body) : undefined });
        if (!res.ok) throw new Error(await apiError(res, "Couldn't start it"));
        setNote(statusId, "Started in the background…");
        toast(toastText, "success");
    } catch (err) {
        toast(err.message, "error");
    }
}

/* ── Shared data, fetched once per page ── */

// config.ini, section by section ("Server-Info", "Central-Sync", …).
let adminConfigPromise = null;
function adminConfig() {
    adminConfigPromise ??= fetch("/api/admin/config", { headers: authHeaders() }).then(async res => {
        if (!res.ok) throw new Error(await apiError(res, "Couldn't load the settings"));
        return res.json();
    });
    return adminConfigPromise;
}

// What's waiting on staff (Admin home's "Needs you"). null when it couldn't be loaded.
let adminSummaryPromise = null;
function adminSummary() {
    adminSummaryPromise ??= fetch("/api/admin/summary", { headers: authHeaders() })
        .then(res => (res.ok ? res.json() : null))
        .catch(() => null);
    return adminSummaryPromise;
}

/* ── View only: fields a role can't change ──
   A container's data-fields says who can change what's in it, like data-can ("maintenance:edit",
   "admin"); for anyone else its fields are turned off. Its buttons carry data-can and aren't shown. */
function lockFields() {
    document.querySelectorAll("[data-fields]").forEach(box => {
        if (canSpec(box.dataset.fields)) return;
        box.querySelectorAll("input, select, textarea").forEach(el => { el.disabled = true; });
        box.querySelectorAll(".toggle-vis-btn").forEach(el => { el.hidden = true; });
    });
}

/* ── Start-up ── */
const adminReadyFns = [];
let adminStarted = false;

function onAdminReady(fn) {
    adminReadyFns.push(fn);
}

function showAdminGate(signedIn) {
    document.getElementById("adminContent").hidden = !signedIn;
    document.getElementById("authGate").hidden = signedIn;
    if (!signedIn) document.getElementById("adminSubtitle").textContent = "";
}

async function startAdmin() {
    // The summary doubles as the sign-in check: a token from before a secret key change, or of
    // a role with no admin pages, gets a 401 or 403 here.
    let res = null;
    try { res = await fetch("/api/admin/summary", { headers: authHeaders() }); } catch {}
    if (res && (res.status === 401 || res.status === 403)) {
        adminStarted = false;
        showAdminGate(false);
        return;
    }
    const summary = res && res.ok ? await res.json().catch(() => null) : null;
    adminSummaryPromise = Promise.resolve(summary);
    showAdminGate(true);
    lockFields();
    adminReadyFns.forEach(fn => fn());
}

// layout.html sends authChanged on load and after every sign-in or sign-out.
document.addEventListener("authChanged", e => {
    if (!e.detail.authenticated) {
        adminStarted = false;
        showAdminGate(false);
        return;
    }
    if (adminStarted) return;
    adminStarted = true;
    startAdmin();
});
