/* Admin → Server Maintenance (admin_maintenance.html): Scryfall data and image caches, Archidekt sync,
   and the database statistics. Each card's schedule saves to config.ini; its Now buttons start the job
   in the background (admin.js's startJob). */

async function loadMaintenanceConfig() {
    try {
        const data = await adminConfig();
        const scry = data["Scryfall-Settings"] || {};
        document.getElementById("scry-frequency").value = String(scry.bulk_refresh_frequency_hours || 24);
        document.getElementById("scry-time").value = scry.bulk_refresh_time || "04:00";

        const archidekt = data["Archidekt-Settings"] || {};
        setToggle("archidekt-enabled", isOn(archidekt.enabled));
        setToggle("archidekt-active-only", archidekt.active_decks_only !== false && archidekt.active_decks_only !== "false");
        document.getElementById("archidekt-frequency").value = String(archidekt.refresh_frequency_hours || 24);
        document.getElementById("archidekt-time").value = archidekt.refresh_time || "05:00";

        const idx = data["Index-Maintenance"] || {};
        setToggle("idxmaint-enabled", isOn(idx.enabled));
        document.getElementById("idxmaint-frequency").value = String(idx.rebuild_frequency_hours || 168);
        document.getElementById("idxmaint-time").value = idx.rebuild_time || "02:30";
    } catch (err) {
        toast(err.message, "error");
    }
}

// What a job last did, beside its Now button.
async function loadJobStatus(url, statusId, describe) {
    try {
        const res = await fetch(url, { headers: authHeaders() });
        if (!res.ok) return;
        setNote(statusId, describe(await res.json()));
    } catch {}
}

const when = iso => new Date(iso).toLocaleString();

function loadJobStatuses() {
    loadJobStatus("/api/admin/scryfall/bulk-refresh-status", "scry-refresh-status", d => d.completedAt
        ? `Last refreshed ${when(d.completedAt)}: ${d.cardCount} cards`
        : "Never refreshed yet");
    loadJobStatus("/api/admin/scryfall/image-warm-status", "scry-warm-status", d => d.completedAt
        ? `Last warmed ${when(d.completedAt)}: ${d.downloaded} downloaded, ${d.skipped} skipped, ${d.failed} failed`
        : "Never warmed yet");
    loadJobStatus("/api/admin/scryfall/broad-art-warm-status", "scry-broad-warm-status", d => d.completedAt
        ? `Last run ${when(d.completedAt)}: ${d.downloaded} downloaded, ${d.skipped} skipped, ${d.failed} failed`
        : "Never run yet (it also runs every 15 minutes on its own)");
    loadJobStatus("/api/admin/archidekt/sync-status", "archidekt-sync-status", d => d.completedAt
        ? `Last synced ${when(d.completedAt)}: ${plural(d.deckCount, "deck")}`
        : "Never synced yet");
    loadJobStatus("/api/admin/index-maintenance/status", "idxmaint-rebuild-status", d => {
        if (!d.completedAt) return "Never refreshed yet";
        const failed = (d.failedTables || []).length;
        return `Last refreshed ${when(d.completedAt)}: ${plural(d.tableCount, "table")}${failed ? `, ${failed} failed` : ""}`;
    });
}

function saveScryfallConfig() {
    saveSettings("/api/admin/config/scryfall", {
        bulk_refresh_frequency_hours: parseInt(document.getElementById("scry-frequency").value, 10),
        bulk_refresh_time: document.getElementById("scry-time").value || "04:00",
    }, "scry-status", "Saved. It takes effect on the next check.", "Scryfall refresh schedule saved");
}

function saveArchidektConfig() {
    saveSettings("/api/admin/config/archidekt", {
        enabled: document.getElementById("archidekt-enabled").checked,
        refresh_frequency_hours: parseInt(document.getElementById("archidekt-frequency").value, 10),
        refresh_time: document.getElementById("archidekt-time").value || "05:00",
        active_decks_only: document.getElementById("archidekt-active-only").checked,
    }, "archidekt-status", "Saved. It takes effect on the next check.", "Archidekt sync schedule saved");
}

function saveIndexMaintenanceConfig() {
    saveSettings("/api/admin/config/index-maintenance", {
        enabled: document.getElementById("idxmaint-enabled").checked,
        rebuild_frequency_hours: parseInt(document.getElementById("idxmaint-frequency").value, 10),
        rebuild_time: document.getElementById("idxmaint-time").value || "02:30",
    }, "idxmaint-status", "Saved. It takes effect on the next check.", "Statistics refresh schedule saved");
}

onAdminReady(() => {
    loadMaintenanceConfig();
    loadJobStatuses();
});
