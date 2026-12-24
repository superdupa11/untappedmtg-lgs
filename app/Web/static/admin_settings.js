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

async function loadSettings() {
    try {
        const data = await adminConfig();
        const srv = data["Server-Info"] || {};
        const sqlInfo = data["SQL-Info"] || {};
        document.getElementById("sql-server").value = sqlInfo.server || "";
        document.getElementById("sql-database").value = sqlInfo.database || "";
        document.getElementById("sql-username").value = sqlInfo.username || "";
        document.getElementById("sql-password").value = sqlInfo.password || "";

        document.getElementById("srv-host").value = srv.host || "";
        document.getElementById("srv-port").value = srv.port || "";
        document.getElementById("srv-ntfy").value = srv.ntfy_url || "";
        document.getElementById("srv-secret").value = srv.secret_key || "";
        setToggle("srv-reload", isOn(srv.uvicorn_reload));

        const level = (srv.log_level || "info").toLowerCase();
        const levelSel = document.getElementById("log-level");
        if ([...levelSel.options].some(o => o.value === level)) levelSel.value = level;
        document.getElementById("log-directory").value = srv.log_directory || "";
    } catch (err) {
        toast(err.message, "error");
    }
}

function saveSqlConfig() {
    saveSettings("/api/admin/config/sql", {
        server: document.getElementById("sql-server").value.trim(),
        database: document.getElementById("sql-database").value.trim(),
        username: document.getElementById("sql-username").value.trim(),
        password: document.getElementById("sql-password").value,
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

function saveNotificationConfig() {
    saveSettings("/api/admin/config/server", {
        ntfy_url: document.getElementById("srv-ntfy").value.trim(),
    }, "ntfy-status", "Saved", "Notification settings saved");
}

function saveLoggingConfig() {
    saveSettings("/api/admin/config/server", {
        log_level: document.getElementById("log-level").value,
        log_directory: document.getElementById("log-directory").value.trim(),
    }, "log-status", "Saved", "Logging settings saved");
}

function saveSecretKey() {
    const key = document.getElementById("srv-secret").value.trim();
    if (!key) { toast("The secret key can't be empty", "error"); return; }
    if (!confirm("Changing the secret key signs everyone out at once. Continue?")) return;
    saveSettings("/api/admin/config/server", { secret_key: key }, "secret-status",
        "Saved. Everyone is signed out.", "Secret key updated");
}

onAdminReady(loadSettings);
