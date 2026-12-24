/* Admin → Server Settings → Connections (admin_settings.html): Central Sync, and this store's
   record and location on Central. */

async function loadCentralConfig() {
    try {
        const data = await adminConfig();
        const central = data["Central-Sync"] || {};
        setToggle("central-enabled", isOn(central.enabled));
        document.getElementById("central-url").value = central.central_url || "";
        document.getElementById("central-frequency").value = String(central.sync_frequency_minutes || 15);
    } catch (err) {
        toast(err.message, "error");
    }
}

async function loadCentralSyncStatus() {
    const meta = document.getElementById("central-meta");
    try {
        const res = await fetch("/api/admin/central-sync/status", { headers: authHeaders() });
        if (!res.ok) throw new Error("Failed to load status");
        const data = await res.json();
        const fields = {
            "central-instance-name": data.instanceName, "central-contact-email": data.contactEmail,
            "central-storefront-url": data.storefrontUrl, "central-address": data.address, "central-city": data.city,
            "central-state": data.state, "central-zip": data.zip, "central-country": data.country,
        };
        Object.entries(fields).forEach(([id, value]) => { if (value) document.getElementById(id).value = value; });
        document.getElementById("central-register-btn").hidden = data.registered;
        document.getElementById("central-update-btn").hidden = !data.registered;

        let line;
        if (!data.registered) line = "Not registered with Central yet";
        else if (data.pendingApproval) line = "Waiting for Central to approve this store";
        else if (data.lastRunAt) line = `Last synced ${shortDateTime(data.lastRunAt)}`;
        else line = "Registered, never synced yet";
        const failing = data.registered && !data.pendingApproval ? data.failing : [];
        if (failing.length) {
            line += `. Failed: ${failing.map(f => `${f.label} (since ${shortDateTime(f.since)})`).join(", ")}`;
        }
        meta.textContent = line;
        setNote("central-sync-status", line, data.pendingApproval || failing.length ? "var(--warning)" : "");
    } catch {
        meta.textContent = "";
    }
}

function saveCentralSyncConfig() {
    saveSettings("/api/admin/config/central-sync", {
        enabled: document.getElementById("central-enabled").checked,
        central_url: canSpec("admin") ? document.getElementById("central-url").value.trim() : undefined,
        sync_frequency_minutes: parseInt(document.getElementById("central-frequency").value, 10),
    }, "central-status", "Saved", "Central Sync settings saved");
}

/* ── Store record ── */
function storeIdentity() {
    const instanceName = document.getElementById("central-instance-name").value.trim();
    const contactEmail = document.getElementById("central-contact-email").value.trim();
    if (!instanceName) { toast("Enter the store's name first", "error"); return null; }
    if (!contactEmail) { toast("Enter a contact email first", "error"); return null; }
    return { instanceName, contactEmail };
}

async function registerWithCentral() {
    const identity = storeIdentity();
    if (!identity) return;
    try {
        const res = await fetch("/api/admin/central-sync/register", {
            method: "POST", headers: authHeaders(), body: JSON.stringify(identity),
        });
        const data = await res.json();
        if (res.status === 409) {
            setNote("central-register-status", "Already approved: using the stored connection");
            toast(data.detail || "An approved connection already exists for this store", "error");
            return;
        }
        if (!res.ok) throw new Error(data.detail || "Registration failed");
        setNote("central-register-status", data.message || `Registered as ${data.lgsId}, waiting for approval`);
        toast("Registration sent. Central's admin has to approve it.", "success");
        loadCentralSyncStatus();
    } catch (err) {
        toast(err.message, "error");
    }
}

async function updateCentralRegistration() {
    const identity = storeIdentity();
    if (!identity) return;
    const storefrontUrl = document.getElementById("central-storefront-url").value.trim();
    try {
        const res = await fetch("/api/admin/central-sync/registration", {
            method: "PUT", headers: authHeaders(), body: JSON.stringify({ ...identity, storefrontUrl: storefrontUrl || null }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Update failed");
        setStatus("central-register-status", true, "Central's record updated");
        toast("Store record updated on Central", "success");
    } catch (err) {
        toast(err.message, "error");
    }
}

async function updateCentralLocation() {
    const value = id => document.getElementById(id).value.trim() || null;
    const body = {
        address: value("central-address"), city: value("central-city"), state: value("central-state"),
        zip: value("central-zip"), country: value("central-country"),
    };
    if (!Object.values(body).some(Boolean)) { toast("Enter at least one part of the address", "error"); return; }
    try {
        const res = await fetch("/api/admin/central-sync/location", {
            method: "PUT", headers: authHeaders(), body: JSON.stringify(body),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Update failed");
        setNote("central-location-status", data.geocoded ? "Saved, and found on the map" : "Saved, but it couldn't be found on the map: check the address",
                data.geocoded ? "" : "var(--warning)");
        toast(data.geocoded ? "Store location updated on Central" : "Saved, but the address wasn't found, so near-me search won't find this store yet",
              data.geocoded ? "success" : "error");
    } catch (err) {
        toast(err.message, "error");
    }
}

/* ── Sync now: everything new, or only the players ticked ── */
let syncScope = "all";
let syncPlayersLoaded = false;

function setSyncScope(scope) {
    syncScope = scope;
    [["sync-scope-all-btn", "all"], ["sync-scope-players-btn", "players"]].forEach(([id, key]) => {
        const btn = document.getElementById(id);
        btn.classList.toggle("active", scope === key);
        btn.setAttribute("aria-pressed", scope === key);
    });
    document.getElementById("sync-player-picker").hidden = scope !== "players";
    if (scope === "players") loadSyncPlayerList();
}

async function loadSyncPlayerList() {
    if (syncPlayersLoaded) return;
    const listEl = document.getElementById("sync-player-list");
    try {
        const res = await fetch("/api/players", { headers: authHeaders() });
        if (!res.ok) throw new Error("Failed to load players");
        const players = await res.json();
        listEl.innerHTML = players.length
            ? players.map(p => `
                <label class="player-picker-row">
                    <input type="checkbox" class="sync-player-checkbox" value="${p.playerId}">
                    <span>${escHtml(p.displayName || p.playerName)}${p.active ? "" : ' <span class="text-muted">(inactive)</span>'}</span>
                </label>`).join("")
            : '<div class="player-picker-empty">No players yet</div>';
        syncPlayersLoaded = true;
    } catch {
        listEl.innerHTML = '<div class="player-picker-empty">Couldn\'t load the players</div>';
    }
}

function selectAllSyncPlayers(select) {
    document.querySelectorAll(".sync-player-checkbox").forEach(cb => { cb.checked = select; });
}

function syncCentralNow() {
    let body = {};
    if (syncScope === "players") {
        const playerIds = [...document.querySelectorAll(".sync-player-checkbox:checked")].map(cb => parseInt(cb.value, 10));
        if (!playerIds.length) { toast("Pick at least one player, or sync everything new", "error"); return; }
        body = { playerIds };
    }
    startJob("/api/admin/central-sync/sync-now", "central-sync-status", "Central Sync started", body);
}

onAdminReady(() => {
    loadCentralConfig();
    loadCentralSyncStatus();
});
