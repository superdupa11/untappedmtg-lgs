/* Admin → Server Settings (admin_settings.html): its sections, and config.ini's server, SQL, logging,
   email, notification and secret key settings. Central's part of Connections is admin_central.js. */

/* ── Sections: the chip in the address (#database), or the first one ── */
function showSettingsPanel() {
    const panels = [...document.querySelectorAll("[data-panel]")];
    const wanted = location.hash.slice(1);
    const current = panels.some(p => p.dataset.panel === wanted) ? wanted : panels[0].dataset.panel;
    panels.forEach(p => { p.hidden = p.dataset.panel !== current; });
    document.querySelectorAll("[data-panel-link]").forEach(a => {
        const here = a.dataset.panelLink === current;
        a.classList.toggle("active", here);
        if (here) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current");
    });
}
window.addEventListener("hashchange", showSettingsPanel);
showSettingsPanel();

// The server never sends a password or key back, only whether one is saved.
function savedSecret(id, isSet) {
    if (isSet) document.getElementById(id).placeholder = canSpec("admin") ? "Set. Type a new one to replace it" : "Set";
}

async function loadSettings() {
    try {
        const data = await adminConfig();
        const srv = data["Server-Info"] || {};
        const sqlInfo = data["SQL-Info"] || {};
        document.getElementById("sql-server").value = sqlInfo.server || "";
        document.getElementById("sql-database").value = sqlInfo.database || "";
        document.getElementById("sql-username").value = sqlInfo.username || "";
        document.getElementById("sql-password").value = "";
        savedSecret("sql-password", sqlInfo.password_set);

        document.getElementById("srv-host").value = srv.host || "";
        document.getElementById("srv-port").value = srv.port || "";
        document.getElementById("srv-site-url").value = srv.site_url || "";
        document.getElementById("srv-site-wifi").value = srv.site_wifi || "";
        document.getElementById("srv-ntfy").value = srv.ntfy_url || "";
        if (!can("settings", "edit") && srv.ntfy_url_set) document.getElementById("srv-ntfy").placeholder = "Set";
        document.getElementById("srv-secret").value = "";
        savedSecret("srv-secret", srv.secret_key_set);
        setToggle("srv-reload", isOn(srv.uvicorn_reload));

        const level = (srv.log_level || "info").toLowerCase();
        const levelSel = document.getElementById("log-level");
        if ([...levelSel.options].some(o => o.value === level)) levelSel.value = level;
    } catch (err) {
        toast(err.message, "error");
    }
}

function saveSqlConfig() {
    saveSettings("/api/admin/config/sql", {
        server: document.getElementById("sql-server").value.trim(),
        database: document.getElementById("sql-database").value.trim(),
        username: document.getElementById("sql-username").value.trim(),
        password: document.getElementById("sql-password").value || undefined,  // empty keeps the saved one
    }, "sql-status", "Saved", "SQL settings saved");
}

function saveServerConfig() {
    const payload = {
        host: document.getElementById("srv-host").value.trim(),
        port: parseInt(document.getElementById("srv-port").value, 10) || null,
        uvicorn_reload: document.getElementById("srv-reload").checked,
    };
    if (!payload.port) delete payload.port;
    saveSettings("/api/admin/config/server", payload, "srv-status",
        "Saved. The port and auto reload change when the server restarts.", "Server settings saved");
}

function saveSiteConfig() {
    saveSettings("/api/admin/config/server", {
        site_url: document.getElementById("srv-site-url").value.trim(),
        site_wifi: document.getElementById("srv-site-wifi").value.trim(),
    }, "site-status", "Saved", "QR code settings saved");
}

function saveNotificationConfig() {
    saveSettings("/api/admin/config/server", {
        ntfy_url: document.getElementById("srv-ntfy").value.trim(),
    }, "ntfy-status", "Saved", "Notification settings saved");
}

function saveLoggingConfig() {
    saveSettings("/api/admin/config/server", {
        log_level: document.getElementById("log-level").value,
    }, "log-status", "Saved", "Logging settings saved");
}

function saveSecretKey() {
    const key = document.getElementById("srv-secret").value.trim();
    if (!key) { toast("Type the new secret key first", "error"); return; }
    if (!confirm("Changing the secret key signs everyone out when the server restarts. Continue?")) return;
    saveSettings("/api/admin/config/server", { secret_key: key }, "secret-status",
        "Saved. Everyone is signed out when the server restarts.", "Secret key updated");
}

/* ── Email (API/handlers/mail.py) ── */
let workingMailMethod = "";  // the one emails go out with now, if any

function showMailMethod() {
    const method = document.getElementById("mail-method").value;
    document.querySelectorAll("[data-mail]").forEach(el => { el.hidden = !el.dataset.mail.split(" ").includes(method); });
    document.getElementById("mail-from").placeholder = method === "mailtrap" ? "hello@mystore.com" : "mystore@gmail.com";
    // The steps are open until that way of sending works.
    document.querySelectorAll(".admin-steps[data-mail]").forEach(el => { el.open = method !== workingMailMethod; });
}

async function loadMail() {
    try {
        const res = await fetch("/api/admin/config/mail", { headers: authHeaders() });
        if (!res.ok) throw new Error(await apiError(res, "Couldn't load the email settings"));
        const saved = await res.json();
        document.getElementById("mail-method").value = saved.method;
        document.getElementById("smtp-host").value = saved.smtp_host;
        document.getElementById("smtp-port").value = saved.smtp_port;
        document.getElementById("smtp-username").value = saved.smtp_username;
        document.getElementById("mail-from").value = saved.method === "off" ? "" : saved.from_address;
        document.getElementById("mail-from-name").value = saved.method === "off" ? "" : saved.from_name;
        document.getElementById("smtp-password").value = "";
        document.getElementById("mailtrap-key").value = "";
        savedSecret("smtp-password", saved.smtp_password_set);
        savedSecret("mailtrap-key", saved.mailtrap_key_set);
        showMailState(saved.set_up);
        // A value in .env wins over what's saved here, so saving would seem to do nothing.
        const env = document.getElementById("mail-env");
        env.hidden = !saved.set_in_env.length;
        env.textContent = `The server's .env file sets ${saved.set_in_env.map(f => `SERVER_INFO_${f.toUpperCase()}`).join(", ")}, which wins over what you save here.`;
        workingMailMethod = saved.set_up ? saved.method : "";
        showMailMethod();
    } catch (err) {
        toast(err.message, "error");
    }
}

function showMailState(setUp) {
    document.getElementById("mail-meta").textContent = setUp ? "On" : "Off";
    document.getElementById("mail-test-row").hidden = !(setUp && canSpec("admin"));
}

async function saveMailConfig() {
    const value = id => document.getElementById(id).value.trim();
    const saved = await saveSettings("/api/admin/config/mail", {
        mail_method: value("mail-method"),
        smtp_host: value("smtp-host"),
        smtp_port: parseInt(value("smtp-port"), 10) || 587,
        smtp_username: value("smtp-username"),
        smtp_password: document.getElementById("smtp-password").value || undefined,  // empty keeps the saved one
        mailtrap_key: value("mailtrap-key") || undefined,
        mail_from: value("mail-from"),
        mail_from_name: value("mail-from-name"),
    }, "mail-status", "Saved", "Email settings saved");
    if (saved) loadMail();
}

async function sendTestEmail() {
    const btn = document.getElementById("mail-test-btn");
    btn.disabled = true;
    setNote("mail-test-status", "Sending…");
    try {
        const res = await fetch("/api/admin/mail/test", {
            method: "POST", headers: authHeaders(), body: JSON.stringify({ to: document.getElementById("mail-test-to").value.trim() }),
        });
        if (!res.ok) throw new Error(await apiError(res, "Couldn't send the test"));
        setNote("mail-test-status", "Sent. Check that inbox, and its spam folder.", "var(--success)");
    } catch (err) {
        setNote("mail-test-status", err.message, "var(--danger)");
    } finally {
        btn.disabled = false;
    }
}

onAdminReady(loadSettings);
onAdminReady(loadMail);
