/* Admin → Roles (admin_roles.html): create, change, copy and delete custom roles. */

const LEVEL_NAMES = { hidden: "Hidden", view: "View", edit: "Edit" };
let areas = [];
let roles = [];
let editingRoleId = null;  // null for a new one

const lowestLevel = area => area.levels[0].level;
const levelIn = (role, area) => role.levels[area.key] || lowestLevel(area);

function accessSummary(role) {
    if (role.roleId === 1) return "Everything";
    if (role.builtIn) return "Only their own profile and decks";
    const given = areas.filter(a => levelIn(role, a) !== lowestLevel(a));
    if (!given.length) return '<span class="text-muted">Nothing yet, same as a player</span>';
    return `<div class="feature-badges">${given.map(a =>
        `<span class="badge ${levelIn(role, a) === "edit" ? "badge-success" : "badge-muted"}">${escHtml(a.name)}: ${LEVEL_NAMES[levelIn(role, a)]}</span>`).join("")}</div>`;
}

async function loadRoles() {
    try {
        const res = await fetch("/api/admin/roles/details", { headers: authHeaders() });
        if (!res.ok) throw new Error(await apiError(res, "Couldn't load the roles"));
        ({ areas, roles } = await res.json());
        document.getElementById("rolesTableBody").innerHTML = roles.map(r => `
        <tr>
            <td class="col-strong cell-title">${escHtml(r.roleName)}${r.description ? `<div class="role-note">${escHtml(r.description)}</div>` : ""}</td>
            <td>${accessSummary(r)}</td>
            <td data-label="Accounts:">${r.userCount}</td>
            <td class="cell-actions">${r.builtIn ? '<span class="admin-status">Built in</span>' : `
                <button class="btn btn-secondary btn-sm" data-on-click="openRole" data-args='[${r.roleId}]'>Edit</button>
                <button class="btn btn-secondary btn-sm" data-on-click="openRole" data-args='[${r.roleId}, true]'>Copy</button>
                <button class="btn btn-danger btn-sm" ${r.userCount ? 'disabled title="Give its accounts another role first"' : ""} data-on-click="deleteRole" data-args='[${r.roleId}]'>Delete</button>`}</td>
        </tr>`).join("");
    } catch (err) {
        toast(err.message, "error");
    }
}

/* ── Editor ── */
function openRole(roleId = null, copy = false) {
    const role = roles.find(r => r.roleId === roleId);
    editingRoleId = copy ? null : roleId;
    document.getElementById("roleTitle").textContent = editingRoleId ? "Edit Role" : copy ? `Copy of ${role.roleName}` : "New Role";
    document.getElementById("role-name").value = !role ? "" : copy ? `${role.roleName} copy`.slice(0, 50) : role.roleName;
    document.getElementById("role-description").value = role?.description || "";
    document.getElementById("roleError").textContent = "";
    let group = "";
    document.getElementById("roleAreas").innerHTML = areas.map(a => {
        const now = role ? levelIn(role, a) : lowestLevel(a);
        const heading = a.group !== group ? `<h3 class="admin-group-title role-group">${escHtml(group = a.group)}</h3>` : "";
        const choices = a.levels.map(l => `
            <label class="role-level"><input type="radio" name="area-${a.key}" value="${l.level}" data-does="${escHtml(l.does)}"
                data-on-change="showDoes" data-args='["${a.key}", "$el"]'${l.level === now ? " checked" : ""}><span>${LEVEL_NAMES[l.level]}</span></label>`).join("");
        return `${heading}
        <div class="role-area" role="radiogroup" aria-label="${escHtml(a.name)}">
            <div class="role-area-text"><b>${escHtml(a.name)}</b><span id="does-${a.key}">${escHtml(a.levels.find(l => l.level === now).does)}</span></div>
            <div class="role-levels">${choices}</div>
        </div>`;
    }).join("");
    document.getElementById("roleModal").classList.add("open");
    document.getElementById("role-name").focus();
}

function showDoes(area, radio) {
    document.getElementById(`does-${area}`).textContent = radio.dataset.does;
}

function closeRole() {
    document.getElementById("roleModal").classList.remove("open");
}

async function saveRole() {
    const levels = Object.fromEntries(areas.map(a => [a.key, document.querySelector(`input[name="area-${a.key}"]:checked`).value]));
    const body = {
        name: document.getElementById("role-name").value.trim(),
        description: document.getElementById("role-description").value.trim() || null,
        levels,
    };
    const error = document.getElementById("roleError");
    error.textContent = body.name ? "" : "Give the role a name";
    if (!body.name) return;
    const btn = document.getElementById("roleSaveBtn");
    btn.disabled = true;
    try {
        const res = await fetch(`/api/admin/roles${editingRoleId ? `/${editingRoleId}` : ""}`, {
            method: editingRoleId ? "PUT" : "POST", headers: authHeaders(), body: JSON.stringify(body),
        });
        if (!res.ok) throw new Error(await apiError(res, "Save failed"));
        closeRole();
        toast(`"${body.name}" saved`, "success");
        loadRoles();
    } catch (err) {
        error.textContent = err.message;
    } finally {
        btn.disabled = false;
    }
}

async function deleteRole(roleId) {
    const role = roles.find(r => r.roleId === roleId);
    if (!confirm(`Delete the role "${role.roleName}"? This can't be undone.`)) return;
    try {
        const res = await fetch(`/api/admin/roles/${roleId}`, { method: "DELETE", headers: authHeaders() });
        if (!res.ok) throw new Error(await apiError(res, "Delete failed"));
        toast(`"${role.roleName}" deleted`, "success");
    } catch (err) {
        toast(err.message, "error");
    }
    loadRoles();
}

document.addEventListener("keydown", e => { if (e.key === "Escape") closeRole(); });

onAdminReady(loadRoles);
