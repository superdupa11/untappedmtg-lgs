/* Admin → Users (admin_users.html): everyone who can sign in here, and their roles. */

async function loadUsers() {
    try {
        const [rolesRes, usersRes] = await Promise.all([
            fetch("/api/admin/roles", { headers: authHeaders() }),
            fetch("/api/admin/users", { headers: authHeaders() }),
        ]);
        const roles = rolesRes.ok ? await rolesRes.json() : [];
        if (!usersRes.ok) throw new Error(await apiError(usersRes, "Failed to load users"));
        const users = await usersRes.json();
        const active = users.filter(u => u.active).length;
        document.getElementById("adminSubtitle").textContent =
            `${plural(users.length, "user")}${active < users.length ? `, ${active} active` : ""}`;
        document.getElementById("usersEmpty").style.display = users.length ? "none" : "";
        const me = localStorage.getItem("authUser") || "";
        document.getElementById("usersTableBody").innerHTML = users.map(u => {
            const isSelf = u.username === me;
            const options = roles.map(r =>
                `<option value="${r.roleId}"${r.roleId === u.roleId ? " selected" : ""}>${escHtml(r.roleName)}</option>`).join("");
            const role = isSelf
                ? `<select class="form-select" disabled title="You can't change your own role" aria-label="Role">${options}</select>
                   <span class="admin-status">That's you</span>`
                : `<select class="form-select" aria-label="Role for ${escHtml(u.username)}" onchange="changeRole(this, ${u.userId})">${options}</select>
                   <span class="admin-status" id="rs-${u.userId}"></span>`;
            const player = u.playerName ? escHtml(u.displayName || u.playerName) : "";
            return `
            <tr>
                <td class="col-strong cell-title">${escHtml(u.username)}</td>
                <td class="text-muted">${escHtml(u.email || "")}</td>
                <td class="text-muted"${player ? ' data-label="Player:"' : ""}>${player}</td>
                <td class="cell-badge">${u.active ? '<span class="badge badge-success">Active</span>' : '<span class="badge badge-muted">Inactive</span>'}</td>
                <td class="user-role" data-label="Role">${role}</td>
            </tr>`;
        }).join("");
    } catch (err) {
        document.getElementById("adminSubtitle").textContent = "";
        toast(err.message, "error");
    }
}

async function changeRole(select, userId) {
    setNote(`rs-${userId}`, "Saving…");
    try {
        const res = await fetch(`/api/admin/users/${userId}/role`, {
            method: "PATCH", headers: authHeaders(), body: JSON.stringify({ role_id: parseInt(select.value, 10) }),
        });
        if (!res.ok) throw new Error(await apiError(res, "Save failed"));
        setStatus(`rs-${userId}`, true, "Saved");
    } catch (err) {
        setStatus(`rs-${userId}`, false, err.message);
    }
}

onAdminReady(loadUsers);
