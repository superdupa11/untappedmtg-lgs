/* Admin → Formats (admin_formats.html): the game formats the tablet offers, the seat layouts
   they're played on, and the format editor. */

let _formats = [];
let _layouts = [];
let _editingId = null;
let _showActiveOnly = true;
// Extra layouts ticked in the format editor: gameLayoutId → starting life override (null = format's).
let _fmtExtraLayouts = new Map();

/* ── Lists ── */
async function loadFormats() {
    try {
        const res = await fetch("/api/gameFormats", { headers: authHeaders() });
        if (!res.ok) throw new Error("Failed to load formats");
        _formats = await res.json();
        applyFilter();
        // Layouts load in parallel; their In use badges depend on the formats.
        if (_layouts.length) renderLayoutsList();
    } catch (err) {
        document.getElementById("adminSubtitle").textContent = "";
        toast(err.message, "error");
    }
}

async function loadLayoutsList() {
    try {
        const res = await fetch("/api/gameLayouts", { headers: authHeaders() });
        if (!res.ok) throw new Error("Failed to load layouts");
        _layouts = await res.json();
        renderLayoutsList();
        // Formats load in parallel; their layout chips depend on the layouts.
        if (_formats.length) applyFilter();
    } catch (err) {
        toast(err.message, "error");
    }
}

function setActiveFilter(activeOnly) {
    _showActiveOnly = activeOnly;
    document.querySelectorAll("#formatFilter .admin-chip").forEach(b => {
        const on = (b.dataset.activeOnly === "1") === activeOnly;
        b.classList.toggle("active", on);
        b.setAttribute("aria-pressed", on);
    });
    applyFilter();
}

function applyFilter() {
    const visible = _showActiveOnly ? _formats.filter(f => f.active) : _formats;
    renderFormatsTable(visible);
    document.getElementById("adminSubtitle").textContent = _showActiveOnly
        ? `${visible.length} active, served to the tablet`
        : `${plural(visible.length, "format")}, inactive ones too`;
}

function renderFormatsTable(formats) {
    document.getElementById("formatsEmpty").style.display = formats.length ? "none" : "";
    document.getElementById("formatsEmptyText").textContent = _showActiveOnly && _formats.length
        ? "No active formats. Pick All to see the inactive ones."
        : "No formats yet. Add one with New Format.";
    document.getElementById("formatsTableBody").innerHTML = formats.map(f => {
        const layout = _layouts.find(l => l.gameLayoutId === f.gameLayoutId);
        const badges = [
            f.commanderDamage
                ? `<span class="badge badge-success">CMD${f.maxCommanderDamage ? " ≤" + f.maxCommanderDamage : ""}</span>`
                : '<span class="badge badge-muted">No CMD</span>',
            f.hasPoisonCounters
                ? `<span class="badge badge-success">Poison${f.maxPoisonCounters ? " ≤" + f.maxPoisonCounters : ""}</span>`
                : '<span class="badge badge-muted">No Poison</span>',
            layout && layout.defaultHasTeams ? `<span class="badge badge-success">Teams${layout.sharedTeamResources ? " (Shared)" : ""}</span>` : "",
        ].join("");
        const extras = (f.layouts || []).filter(l => !l.isDefault);
        const extrasNote = extras.length
            ? ` <span class="text-muted text-xs" title="${escHtml(extras.map(l => l.layoutName).join(", "))}">+${extras.length} more</span>`
            : "";
        const seatCounts = [...new Set((f.layouts || []).map(l => l.playerCount))].sort((a, b) => a - b);
        return `
        <tr>
            <td class="col-strong cell-title">${escHtml(f.gameFormatName)}<div class="cell-sub">${escHtml(f.gameFormatCode)}</div></td>
            <td data-label="Layout"><span class="layout-chip">${layout ? escHtml(layout.layoutKey) : "—"}</span>${extrasNote}</td>
            <td data-label="Players">${seatCounts.length ? seatCounts.join(", ") : "—"}</td>
            <td data-label="Starting life">${f.startingLife}</td>
            <td><div class="feature-badges">${badges}</div></td>
            <td class="cell-badge">${f.active ? '<span class="badge badge-success">Active</span>' : '<span class="badge badge-muted">Inactive</span>'}</td>
            ${can("formats", "edit") ? `<td class="cell-actions">
                <button class="btn btn-secondary btn-sm" data-on-click="openEditModal" data-args='[${f.gameFormatId}]'>Edit</button>
                <button class="btn btn-danger btn-sm" data-on-click="deleteFormat" data-args='[${f.gameFormatId}]'>Delete</button>
            </td>` : ""}
        </tr>`;
    }).join("");
}

function renderLayoutsList() {
    document.getElementById("layoutsEmpty").style.display = _layouts.length ? "none" : "";
    const usedLayoutIds = new Set(_formats.flatMap(f => [f.gameLayoutId, ...(f.layouts || []).map(l => l.gameLayoutId)]));
    document.getElementById("layoutsTableBody").innerHTML = _layouts.map(l => {
        const inUse = usedLayoutIds.has(l.gameLayoutId);
        return `
        <tr>
            <td class="col-strong cell-title">${escHtml(l.layoutName)}<div class="cell-sub">${escHtml(l.layoutKey)}</div></td>
            <td data-label="Players">${l.defaultPlayerCount}</td>
            <td>${inUse ? '<span class="badge badge-success" title="Used by one or more formats">In use</span>' : '<span class="badge badge-muted">Unused</span>'}</td>
            <td class="cell-end" style="text-align:right;">
                ${can("formats", "edit") ? `<button class="btn btn-danger btn-sm" ${inUse ? 'disabled title="Take it off the formats using it first"' : ""} data-on-click="deleteLayout" data-args='[${l.gameLayoutId}]'>Delete</button>` : ""}
            </td>
        </tr>`;
    }).join("");
}

async function deleteLayout(id) {
    const layout = _layouts.find(l => l.gameLayoutId === id);
    if (!layout || !confirm(`Delete layout "${layout.layoutName}"? This can't be undone.`)) return;
    try {
        const res = await fetch(`/api/gameLayouts/${id}`, { method: "DELETE", headers: authHeaders() });
        if (!res.ok) throw new Error(await apiError(res, "Delete failed"));
        toast(`"${layout.layoutName}" deleted`, "success");
        await loadLayoutsList();
    } catch (err) {
        toast(err.message, "error");
    }
}

async function deleteFormat(id) {
    const f = _formats.find(x => x.gameFormatId === id);
    if (!f || !confirm(`Delete "${f.gameFormatName}"? This can't be undone.`)) return;
    try {
        const res = await fetch(`/api/gameFormats/${id}`, { method: "DELETE", headers: authHeaders() });
        if (!res.ok) throw new Error(await apiError(res, `Error ${res.status}`));
        await loadFormats();
        await loadLayoutsList();
        toast(`"${f.gameFormatName}" deleted`, "success");
    } catch (err) {
        toast(err.message, "error");
    }
}

/* ── Format editor ── */
async function loadLayoutOptions(selectedLayoutId = null) {
    try {
        const res = await fetch("/api/gameLayouts", { headers: authHeaders() });
        if (!res.ok) return;
        _layouts = await res.json();
        const sel = document.getElementById("f-layout");
        if (!_layouts.length) {
            sel.innerHTML = '<option value="">No layouts available</option>';
            return;
        }
        sel.innerHTML = _layouts.map(l =>
            `<option value="${l.gameLayoutId}">${escHtml(l.layoutKey)} — ${escHtml(l.layoutName)}</option>`).join("");
        if (selectedLayoutId) sel.value = selectedLayoutId;
        onLayoutChange();
    } catch {}
}

function onLayoutChange() {
    const id = document.getElementById("f-layout").value;
    const layout = _layouts.find(l => l.gameLayoutId == id);
    document.getElementById("layout-info").textContent = layout
        ? `${layout.defaultPlayerCount} players · Teams: ${layout.defaultHasTeams ? "Yes" : "No"}${layout.defaultHasTeams ? ` (Shared resources: ${layout.sharedTeamResources ? "Yes" : "No"})` : ""}`
        : "";
    renderExtraLayouts();
}

function renderExtraLayouts() {
    const wrap = document.getElementById("f-extra-layouts");
    const defaultId = parseInt(document.getElementById("f-layout").value, 10) || null;
    _fmtExtraLayouts.delete(defaultId);
    const others = _layouts
        .filter(l => l.gameLayoutId !== defaultId)
        .sort((a, b) => a.defaultPlayerCount - b.defaultPlayerCount || a.layoutName.localeCompare(b.layoutName));
    if (!others.length) {
        wrap.innerHTML = '<div class="admin-note">No other layouts saved yet.</div>';
        return;
    }
    const lifePlaceholder = document.getElementById("f-life").value || "Life";
    wrap.innerHTML = others.map(l => {
        const on = _fmtExtraLayouts.has(l.gameLayoutId);
        const life = on ? (_fmtExtraLayouts.get(l.gameLayoutId) ?? "") : "";
        const teams = l.defaultHasTeams ? ` · Teams${l.sharedTeamResources ? " (shared)" : ""}` : "";
        return `
        <div class="fmt-extra-row">
            <label>
                <input type="checkbox" ${on ? "checked" : ""} data-on-change="toggleExtraLayout" data-args='[${l.gameLayoutId}, "$checked"]'>
                <span>${escHtml(l.layoutName)}</span>
                <span class="fmt-extra-meta">${l.defaultPlayerCount} players${teams}</span>
            </label>
            <input class="form-input fmt-extra-life" type="number" min="1" placeholder="${escHtml(lifePlaceholder)}"
                   title="Starting life on this layout (blank = the format's)" aria-label="Starting life on ${escHtml(l.layoutName)}"
                   value="${life}" ${on ? "" : "disabled"} data-on-input="setExtraLayoutLife" data-args='[${l.gameLayoutId}, "$value"]'>
        </div>`;
    }).join("");
}

function toggleExtraLayout(id, on) {
    if (on) _fmtExtraLayouts.set(id, null);
    else _fmtExtraLayouts.delete(id);
    renderExtraLayouts();
}

function setExtraLayoutLife(id, value) {
    const life = parseInt(value, 10);
    _fmtExtraLayouts.set(id, life > 0 ? life : null);
}

function showConditional(cbId, fieldId) {
    document.getElementById(fieldId).style.visibility = document.getElementById(cbId).checked ? "visible" : "hidden";
}

function syncRuleToggle(cb, fieldId) {
    syncToggle(cb);
    showConditional(cb.id, fieldId);
}

function setRuleToggle(cbId, fieldId, on) {
    setToggle(cbId, on);
    showConditional(cbId, fieldId);
}

function openFormatModal() {
    document.getElementById("modalError").textContent = "";
    document.getElementById("formatModal").classList.add("open");
    document.getElementById("f-name").focus();
}

function openCreateModal() {
    _editingId = null;
    document.getElementById("modalTitle").textContent = "New Game Format";
    document.getElementById("modalSaveBtn").textContent = "Create Format";
    document.getElementById("activeToggleWrap").hidden = true;
    ["f-name", "f-code", "f-scryfall", "f-life", "f-rules", "f-maxcmd", "f-maxpoison"].forEach(id => {
        document.getElementById(id).value = "";
    });
    setRuleToggle("f-cmddmg", "cond-maxcmd", false);
    setRuleToggle("f-poison", "cond-maxpoison", false);
    setToggle("f-active", true);
    _fmtExtraLayouts = new Map();
    document.getElementById("f-extra-layouts").innerHTML = "";
    openFormatModal();
    loadLayoutOptions(null);
}

function openEditModal(id) {
    const f = _formats.find(x => x.gameFormatId === id);
    if (!f) return;
    _editingId = id;
    document.getElementById("modalTitle").textContent = "Edit Format";
    document.getElementById("modalSaveBtn").textContent = "Save Changes";
    document.getElementById("f-name").value = f.gameFormatName || "";
    document.getElementById("f-code").value = f.gameFormatCode || "";
    document.getElementById("f-scryfall").value = f.scryfallFormatCode || "";
    document.getElementById("f-life").value = f.startingLife || "";
    document.getElementById("f-rules").value = f.rulesDescription || "";
    _fmtExtraLayouts = new Map((f.layouts || []).filter(l => !l.isDefault).map(l => [l.gameLayoutId, l.startingLifeOverride]));
    document.getElementById("f-extra-layouts").innerHTML = "";
    setRuleToggle("f-cmddmg", "cond-maxcmd", !!f.commanderDamage);
    document.getElementById("f-maxcmd").value = f.maxCommanderDamage || "";
    setRuleToggle("f-poison", "cond-maxpoison", !!f.hasPoisonCounters);
    document.getElementById("f-maxpoison").value = f.maxPoisonCounters || "";
    setToggle("f-active", !!f.active);
    document.getElementById("activeToggleWrap").hidden = false;
    openFormatModal();
    loadLayoutOptions(f.gameLayoutId || null);
}

function closeModal() {
    document.getElementById("formatModal").classList.remove("open");
    _editingId = null;
}

function closeModalOutside(e) {
    if (e.target === document.getElementById("formatModal")) closeModal();
}

function fmtFormValues() {
    const gameLayoutId = parseInt(document.getElementById("f-layout").value, 10) || null;
    return {
        name: document.getElementById("f-name").value.trim(),
        code: document.getElementById("f-code").value.trim(),
        scryfall: document.getElementById("f-scryfall").value.trim() || null,
        gameLayoutId,
        layouts: [..._fmtExtraLayouts]
            .filter(([id]) => id !== gameLayoutId)
            .map(([id, life]) => ({ gameLayoutId: id, startingLife: life })),
        life: parseInt(document.getElementById("f-life").value, 10),
        cmddmg: document.getElementById("f-cmddmg").checked,
        maxcmd: parseInt(document.getElementById("f-maxcmd").value, 10) || null,
        poison: document.getElementById("f-poison").checked,
        maxpoison: parseInt(document.getElementById("f-maxpoison").value, 10) || null,
        rules: document.getElementById("f-rules").value.trim() || null,
        active: document.getElementById("f-active").checked,
    };
}

function validateFmtForm(v) {
    if (!v.name) return "Format Name is required.";
    if (!v.code) return "Format Code is required.";
    if (!v.gameLayoutId) return "Layout is required.";
    if (!v.life || v.life < 1) return "Starting Life must be at least 1.";
    return null;
}

async function saveFormat() {
    const errEl = document.getElementById("modalError");
    errEl.textContent = "";
    const v = fmtFormValues();
    const invalid = validateFmtForm(v);
    if (invalid) { errEl.textContent = invalid; return; }
    const editing = _editingId;
    const btn = document.getElementById("modalSaveBtn");
    btn.disabled = true;
    btn.textContent = "Saving…";
    try {
        if (editing) await patchFormat(editing, v);
        else await createFormat(v);
        closeModal();
        await loadFormats();
        await loadLayoutsList();
        toast(editing ? "Format updated" : "Format created", "success");
    } catch (e) {
        errEl.textContent = e.message || "Save failed";
    } finally {
        btn.disabled = false;
        btn.textContent = editing ? "Save Changes" : "Create Format";
    }
}

async function createFormat(v) {
    const params = new URLSearchParams({
        format_name: v.name,
        format_code: v.code,
        game_layout_id: v.gameLayoutId,
        starting_life: v.life,
        commander_damage: v.cmddmg,
        has_poison_counters: v.poison,
    });
    if (v.rules) params.set("rules_description", v.rules);
    if (v.maxcmd) params.set("max_commander_damage", v.maxcmd);
    if (v.maxpoison) params.set("max_poison_counters", v.maxpoison);
    if (v.scryfall) params.set("scryfall_format_code", v.scryfall);
    const res = await fetch(`/api/gameFormats/create?${params}`, {
        method: "POST", headers: authHeaders(), body: JSON.stringify({ layouts: v.layouts }),
    });
    if (!res.ok) throw new Error(await apiError(res, `Error ${res.status}`));
}

async function patchFormat(id, v) {
    const body = {
        gameFormatName: v.name,
        gameFormatCode: v.code,
        gameLayoutId: v.gameLayoutId,
        startingLife: v.life,
        commanderDamage: v.cmddmg ? 1 : 0,
        hasPoisonCounters: v.poison ? 1 : 0,
        active: v.active ? 1 : 0,
        layouts: v.layouts,
    };
    if (v.rules !== null) body.rulesDescription = v.rules;
    if (v.maxcmd !== null) body.maxCommanderDamage = v.maxcmd;
    if (v.maxpoison !== null) body.maxPoisonCounters = v.maxpoison;
    if (v.scryfall !== null) body.scryfallFormatCode = v.scryfall;
    const res = await fetch(`/api/gameFormats/${id}`, {
        method: "PATCH", headers: authHeaders(), body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(await apiError(res, `Error ${res.status}`));
}

document.querySelectorAll("#formatFilter .admin-chip").forEach(b => {
    b.addEventListener("click", () => setActiveFilter(b.dataset.activeOnly === "1"));
});
document.addEventListener("keydown", e => {
    if (e.key === "Escape" && document.getElementById("formatModal").classList.contains("open")) closeModal();
});

onAdminReady(() => {
    loadFormats();
    loadLayoutsList();
});
