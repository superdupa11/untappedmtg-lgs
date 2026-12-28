/* Admin → Server Settings (admin_settings.html): its sections, and config.ini's server, SQL, logging,
   notification and secret key settings. Central's part of Connections is admin_central.js. */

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

onAdminReady(loadSettings);
