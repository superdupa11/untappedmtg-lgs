/* Moved from templates/game_formats.html, where it ran inline (Tududi 434). */
let _formats = [];
let _layouts = [];
let _editingId = null;
let _showActiveOnly = true;

/* ── GameLayoutID → defaults (populated from API) — player count / teams / shared
   resources are sourced from the selected layout, not edited on the format itself ── */
let LAYOUT_DEFAULTS = {};

async function loadLayouts() {
    try {
        const res = await fetch("/api/gameLayouts", { headers: authHeaders() });
        if (!res.ok) throw new Error("Failed to load layouts");
        _layouts = await res.json();
        LAYOUT_DEFAULTS = {};
        _layouts.forEach(l => {
            LAYOUT_DEFAULTS[l.gameLayoutId] = {
                players: l.defaultPlayerCount,
                life: l.defaultStartingLife,
                teams: !!l.defaultHasTeams,
                sharedTeam: !!l.sharedTeamResources,
            };
        });
        const sel = document.getElementById("f-layout");
        sel.innerHTML = _layouts.map(l =>
            `<option value="${l.gameLayoutId}">${escHtml(l.layoutKey)} — ${escHtml(l.layoutName)}</option>`
        ).join("");
        onLayoutChange();
    } catch (err) {
        const sel = document.getElementById("f-layout");
        sel.innerHTML = `<option value="">Error loading layouts</option>`;
    }
}

function onLayoutChange() {
    const id = document.getElementById("f-layout").value;
    const d = LAYOUT_DEFAULTS[id] || {};
    const info = document.getElementById("layout-info");
    info.textContent = d.players != null
        ? `${d.players} players · Teams: ${d.teams ? "Yes" : "No"}${d.teams ? ` (Shared resources: ${d.sharedTeam ? "Yes" : "No"})` : ""}`
        : "";
}

function updateToggleLabel(cbId, lblId) {
    const cb = document.getElementById(cbId);
    const lbl = document.getElementById(lblId);
    lbl.textContent = cb.checked ? "Yes" : "No";
    lbl.className = cb.checked ? "toggle-label on" : "toggle-label";
}

function showConditional(cbId, fieldId) {
    document.getElementById(fieldId).style.visibility =
        document.getElementById(cbId).checked ? "visible" : "hidden";
}

/* ── Active filter (page level) ── */
function toggleActiveFilter() {
    _showActiveOnly = !_showActiveOnly;
    const btn = document.getElementById("activeFilterBtn");
    btn.classList.toggle("on", _showActiveOnly);
    applyFilter();
}

function applyFilter() {
    const visible = _showActiveOnly ? _formats.filter(f => f.active) : _formats;
    renderTable(visible);
    const subtitle = document.getElementById("pageSubtitle");
    subtitle.textContent = _showActiveOnly
        ? `${visible.length} active format${visible.length !== 1 ? 's' : ''}`
        : `${visible.length} format${visible.length !== 1 ? 's' : ''} (including inactive)`;
}

/* ── Load & render ── */
async function loadFormats() {
    try {
        const res = await fetch("/api/gameFormats", { headers: authHeaders() });
        if (!res.ok) throw new Error("Failed to load formats");
        _formats = await res.json();
        // seed filter button state
        document.getElementById("activeFilterBtn").classList.toggle("on", _showActiveOnly);
        applyFilter();
    } catch (err) {
        document.getElementById("formatsWrap").innerHTML =
            `<div style="color:var(--danger);font-size:14px;">Error: ${escHtml(err.message)}</div>`;
    }
}

function renderTable(formats) {
    const wrap = document.getElementById("formatsWrap");
    if (!formats.length) {
        wrap.innerHTML = `<div style="color:var(--text-muted);font-size:14px;padding:20px 0;text-align:center;">No formats to show. ${_showActiveOnly ? 'Toggle <strong>Active Only</strong> off to see inactive formats, or' : 'Click'} <strong>+ New Format</strong> to create one.</div>`;
        return;
    }

    const rows = formats.map(f => {
        const layout = _layouts.find(l => l.gameLayoutId === f.gameLayoutId);
        const cmdBadge = f.commanderDamage
            ? `<span class="feat-badge feat-on">CMD${f.maxCommanderDamage ? ' ≤'+f.maxCommanderDamage : ''}</span>`
            : `<span class="feat-badge feat-off">No CMD</span>`;
        const poisonBadge = f.hasPoisonCounters
            ? `<span class="feat-badge feat-on">Poison${f.maxPoisonCounters ? ' ≤'+f.maxPoisonCounters : ''}</span>`
            : `<span class="feat-badge feat-off">No Poison</span>`;
        const teamsBadge = layout && layout.defaultHasTeams
            ? `<span class="feat-badge feat-on">Teams${layout.sharedTeamResources ? ' (Shared)' : ''}</span>`
            : '';
        return `
        <tr>
            <td>
                <div class="fmt-name">${escHtml(f.gameFormatName)}</div>
                <div class="fmt-code">${escHtml(f.gameFormatCode)}</div>
            </td>
            <td><span class="layout-chip">${layout ? escHtml(layout.layoutKey) : '—'}</span></td>
            <td style="text-align:center;">${layout ? layout.defaultPlayerCount : '—'}</td>
            <td style="text-align:center;">${f.startingLife}</td>
            <td>
                <div class="feature-badges">
                    ${cmdBadge}
                    ${poisonBadge}
                    ${teamsBadge}
                </div>
            </td>
            <td>
                <div class="action-cell">
                    <button class="btn-icon edit" data-on-click="openEditModal" data-args='[${f.gameFormatId}]' title="Edit">✏️</button>
                    <button class="btn-icon delete" data-name="${escHtml(f.gameFormatName)}" data-on-click="deleteFormat" data-args='[${f.gameFormatId}, "$data.name"]' title="Delete">🗑️</button>
                </div>
            </td>
        </tr>`;
    }).join("");

    wrap.innerHTML = `
        <table class="fmt-table">
            <thead>
                <tr>
                    <th>Name / Code</th>
                    <th>Layout</th>
                    <th style="text-align:center;">Players</th>
                    <th style="text-align:center;">Start Life</th>
                    <th>Features</th>
                    <th>Actions</th>
                </tr>
            </thead>
            <tbody>${rows}</tbody>
        </table>`;
}

/* ── Modal Active toggle (edit only) ── */
function onActiveToggle() {
    const cb = document.getElementById("f-active");
    cb.checked = !cb.checked;
    syncActiveToggleUI();
}

function syncActiveToggleUI() {
    const cb = document.getElementById("f-active");
    const wrap = document.getElementById("activeToggleWrap");
    wrap.classList.toggle("on", cb.checked);
    document.getElementById("f-active-lbl").textContent = cb.checked ? "Active" : "Inactive";
}

/* ── Modal open/close ── */
function openCreateModal() {
    _editingId = null;
    document.getElementById("modalTitle").textContent = "New Game Format";
    document.getElementById("modalSaveBtn").textContent = "Create Format";
    document.getElementById("activeToggleWrap").classList.remove("visible");
    resetForm();
    onLayoutChange();
    document.getElementById("formatModal").classList.add("open");
    document.getElementById("f-name").focus();
}

function openEditModal(id) {
    const f = _formats.find(x => x.gameFormatId === id);
    if (!f) return;
    _editingId = id;
    document.getElementById("modalTitle").textContent = "Edit Format";
    document.getElementById("modalSaveBtn").textContent = "Save Changes";

    document.getElementById("f-name").value     = f.gameFormatName || "";
    document.getElementById("f-code").value     = f.gameFormatCode || "";
    document.getElementById("f-scryfall").value = f.scryfallFormatCode || "";
    document.getElementById("f-layout").value   = f.gameLayoutId || "";
    onLayoutChange();
    document.getElementById("f-life").value    = f.startingLife || "";
    document.getElementById("f-rules").value   = f.rulesDescription || "";

    const cmddmg = !!f.commanderDamage;
    document.getElementById("f-cmddmg").checked = cmddmg;
    updateToggleLabel("f-cmddmg", "f-cmddmg-lbl");
    document.getElementById("cond-maxcmd").style.visibility = cmddmg ? "visible" : "hidden";
    document.getElementById("f-maxcmd").value = f.maxCommanderDamage || "";

    const poison = !!f.hasPoisonCounters;
    document.getElementById("f-poison").checked = poison;
    updateToggleLabel("f-poison", "f-poison-lbl");
    document.getElementById("cond-maxpoison").style.visibility = poison ? "visible" : "hidden";
    document.getElementById("f-maxpoison").value = f.maxPoisonCounters || "";

    // Active toggle — show and sync
    document.getElementById("f-active").checked = !!f.active;
    document.getElementById("activeToggleWrap").classList.add("visible");
    syncActiveToggleUI();

    clearModalStatus();
    document.getElementById("formatModal").classList.add("open");
    document.getElementById("f-name").focus();
}

function closeModal() {
    document.getElementById("formatModal").classList.remove("open");
    _editingId = null;
}

function closeModalOutside(e) {
    if (e.target === document.getElementById("formatModal")) closeModal();
}

function resetForm() {
    ["f-name","f-code","f-scryfall","f-life","f-rules","f-maxcmd","f-maxpoison"].forEach(id => {
        document.getElementById(id).value = "";
    });
    ["f-cmddmg","f-poison"].forEach(id => {
        document.getElementById(id).checked = false;
    });
    updateToggleLabel("f-cmddmg", "f-cmddmg-lbl");
    updateToggleLabel("f-poison",  "f-poison-lbl");
    document.getElementById("cond-maxcmd").style.visibility    = "hidden";
    document.getElementById("cond-maxpoison").style.visibility = "hidden";
    const sel = document.getElementById("f-layout");
    if (sel.options.length > 0) sel.selectedIndex = 0;
    clearModalStatus();
}

function clearModalStatus() {
    const err = document.getElementById("modalError");
    err.textContent = "";
    err.style.display = "none";
    document.getElementById("modalStatus").textContent = "";
}

function setModalError(msg) {
    const err = document.getElementById("modalError");
    err.textContent = msg;
    err.style.display = "block";
}

/* ── Collect form values ── */
function formValues() {
    return {
        name:       document.getElementById("f-name").value.trim(),
        code:       document.getElementById("f-code").value.trim(),
        scryfall:   document.getElementById("f-scryfall").value.trim() || null,
        gameLayoutId: parseInt(document.getElementById("f-layout").value, 10) || null,
        life:       parseInt(document.getElementById("f-life").value, 10),
        cmddmg:     document.getElementById("f-cmddmg").checked,
        maxcmd:     parseInt(document.getElementById("f-maxcmd").value, 10) || null,
        poison:     document.getElementById("f-poison").checked,
        maxpoison:  parseInt(document.getElementById("f-maxpoison").value, 10) || null,
        rules:      document.getElementById("f-rules").value.trim() || null,
        active:     document.getElementById("f-active").checked,
    };
}

function validateForm(v) {
    if (!v.name)              return "Format Name is required.";
    if (!v.code)              return "Format Code is required.";
    if (!v.gameLayoutId)      return "Layout is required.";
    if (!v.life    || v.life   < 1) return "Starting Life must be at least 1.";
    return null;
}

/* ── Save (create or patch) ── */
async function saveFormat() {
    clearModalStatus();
    const v = formValues();
    const err = validateForm(v);
    if (err) { setModalError(err); return; }

    const btn = document.getElementById("modalSaveBtn");
    btn.disabled = true;
    btn.textContent = "Saving…";

    try {
        if (_editingId) {
            await patchFormat(_editingId, v);
        } else {
            await createFormat(v);
        }
        closeModal();
        await loadFormats();
        toast(_editingId ? "Format updated" : "Format created", "success");
    } catch (e) {
        setModalError(e.message || "Save failed");
    } finally {
        btn.disabled = false;
        btn.textContent = _editingId ? "Save Changes" : "Create Format";
    }
}

async function createFormat(v) {
    const params = new URLSearchParams({
        format_name:         v.name,
        format_code:         v.code,
        game_layout_id:      v.gameLayoutId,
        starting_life:       v.life,
        commander_damage:    v.cmddmg,
        has_poison_counters: v.poison,
    });
    if (v.rules)     params.set("rules_description",     v.rules);
    if (v.maxcmd)    params.set("max_commander_damage",  v.maxcmd);
    if (v.maxpoison) params.set("max_poison_counters",   v.maxpoison);
    if (v.scryfall)  params.set("scryfall_format_code",  v.scryfall);

    const res = await fetch(`/api/gameFormats/create?${params}`, {
        method: "POST",
        headers: authHeaders(),
    });
    if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || `Error ${res.status}`);
    }
}

async function patchFormat(id, v) {
    const body = {
        gameFormatName:    v.name,
        gameFormatCode:    v.code,
        gameLayoutId:      v.gameLayoutId,
        startingLife:      v.life,
        commanderDamage:   v.cmddmg   ? 1 : 0,
        hasPoisonCounters: v.poison   ? 1 : 0,
        active:            v.active   ? 1 : 0,
    };
    if (v.rules !== null)    body.rulesDescription   = v.rules;
    if (v.maxcmd !== null)   body.maxCommanderDamage = v.maxcmd;
    if (v.maxpoison !== null) body.maxPoisonCounters = v.maxpoison;
    if (v.scryfall !== null) body.scryfallFormatCode = v.scryfall;

    const res = await fetch(`/api/gameFormats/${id}`, {
        method: "PATCH",
        headers: authHeaders(),
        body: JSON.stringify(body),
    });
    if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || `Error ${res.status}`);
    }
}

/* ── Delete ── */
async function deleteFormat(id, name) {
    if (!confirm(`Delete "${name}"? This cannot be undone.`)) return;
    try {
        const res = await fetch(`/api/gameFormats/${id}`, {
            method: "DELETE",
            headers: authHeaders(),
        });
        if (!res.ok) {
            const data = await res.json().catch(() => ({}));
            throw new Error(data.detail || `Error ${res.status}`);
        }
        await loadFormats();
        toast(`"${name}" deleted`, "success");
    } catch (err) {
        toast(err.message, "error");
    }
}

/* ── Helpers ── */
function escHtml(str) {
    return String(str ?? "")
        .replace(/&/g,"&amp;").replace(/</g,"&lt;")
        .replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}

/* ── Auth ── */
function editsFormats() {
    const token = localStorage.getItem("authToken");
    return token && !isTokenExpired(token) && can("formats", "edit");
}

function showPage() {
    document.getElementById("authGate").style.display   = "none";
    document.getElementById("pageContent").style.display = "";
    loadLayouts();
    loadFormats();
}

function showGate() {
    document.getElementById("pageContent").style.display = "none";
    document.getElementById("authGate").style.display   = "";
}

document.addEventListener("DOMContentLoaded", () => {
    if (editsFormats()) showPage(); else showGate();
});

document.addEventListener("authChanged", () => {
    if (editsFormats()) showPage(); else showGate();
});

function onRuleToggle(cbId, fieldId) {
    updateToggleLabel(cbId, `${cbId}-lbl`);
    showConditional(cbId, fieldId);
}
