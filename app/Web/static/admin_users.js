/* Admin → Users (admin_users.html): everyone who can sign in here, their players and their roles.
   Only an Admin changes a role, or anything about an Admin's account. */

/* ── People waiting for an account (API/handlers/accounts.py) ── */
let waiting = [];

async function loadWaiting() {
    const card = document.getElementById("waitingCard");
    try {
        const res = await fetch("/api/admin/account-requests", { headers: authHeaders() });
        if (!res.ok) throw new Error(await apiError(res, "Failed to load who's waiting"));
        waiting = await res.json();
        card.hidden = !waiting.length;
        document.getElementById("waitingMeta").textContent = `${waiting.length} ${waiting.length === 1 ? "person" : "people"}`;
        document.getElementById("waitingBody").innerHTML = waiting.map(w => `
            <tr>
                <td class="col-strong cell-title">${escHtml(w.username)}</td>
                <td class="text-muted">${escHtml(w.email)}</td>
                <td class="text-muted" data-label="Player:">${w.playerName ? `Says they're ${escHtml(w.playerName)}` : `New: ${escHtml(w.friendlyName)}`}</td>
                <td class="text-muted" data-label="Asked:">${shortDateTime(w.createDate)}</td>
                ${can("users", "edit") ? `<td class="cell-actions" style="white-space:nowrap;">
                    <button class="btn btn-primary btn-sm" data-on-click="answerRequest" data-args='["$el", ${w.requestId}, true]'>Approve</button>
                    <button class="btn btn-secondary btn-sm" style="margin-left:6px;" data-on-click="answerRequest" data-args='["$el", ${w.requestId}, false]'>Decline</button></td>` : ""}
            </tr>`).join("");
    } catch (err) {
        toast(err.message, "error");
    }
}

async function answerRequest(btn, requestId, approve) {
    const { username } = waiting.find(w => w.requestId === requestId);
    if (!approve && !confirm(`Decline ${username}? Their request is deleted. They can register again.`)) return;
    btn.disabled = true;
    try {
        const res = await fetch(`/api/admin/account-requests/${requestId}${approve ? "/approve" : ""}`,
            { method: approve ? "POST" : "DELETE", headers: authHeaders() });
        if (!res.ok) throw new Error(await apiError(res, "That didn't work"));
        toast(approve ? `${username} can sign in now` : `${username} was declined`, "success");
    } catch (err) {
        toast(err.message, "error");
    }
    loadWaiting();
    if (approve) loadUsers();
}

let users = [];
let editingUser = null;

async function loadUsers() {
    try {
        const [rolesRes, usersRes] = await Promise.all([
            fetch("/api/admin/roles", { headers: authHeaders() }),
            fetch("/api/admin/users", { headers: authHeaders() }),
        ]);
        const roles = rolesRes.ok ? await rolesRes.json() : [];
        if (!usersRes.ok) throw new Error(await apiError(usersRes, "Failed to load users"));
        users = await usersRes.json();
        const active = users.filter(u => u.active).length;
        document.getElementById("adminSubtitle").textContent =
            `${plural(users.length, "user")}${active < users.length ? `, ${active} active` : ""}`;
        document.getElementById("usersEmpty").style.display = users.length ? "none" : "";
        const me = localStorage.getItem("authUser") || "";
        document.getElementById("usersTableBody").innerHTML = users.map(u => {
            const isSelf = u.username === me;
            const options = roles.map(r =>
                `<option value="${r.roleId}"${r.roleId === u.roleId ? " selected" : ""}>${escHtml(r.roleName)}</option>`).join("");
            const role = !canSpec("admin")
                ? escHtml(u.roleName)
                : isSelf
                ? `<select class="form-select" disabled title="You can't change your own role" aria-label="Role">${options}</select>
                   <span class="admin-status">That's you</span>`
                : `<select class="form-select" aria-label="Role for ${escHtml(u.username)}" data-on-change="changeRole" data-args='["$el", ${u.userId}]'>${options}</select>
                   <span class="admin-status" id="rs-${u.userId}"></span>`;
            const player = u.playerName ? escHtml(u.displayName || u.playerName) : "";
            return `
            <tr>
                <td class="col-strong cell-title">${escHtml(u.username)}</td>
                <td class="text-muted">${escHtml(u.email || "")}${u.email && !u.emailVerified ? ' <span class="badge badge-muted" title="No code has proved this address, so it isn\'t sent to Central">Not confirmed</span>' : ""}</td>
                <td class="text-muted"${player ? ' data-label="Player:"' : ""}>${player}</td>
                <td class="cell-badge">${u.active ? '<span class="badge badge-success">Active</span>' : '<span class="badge badge-muted">Inactive</span>'}</td>
                <td class="user-role" data-label="Role">${role}</td>
                ${can("users", "edit") ? `<td class="cell-actions">${canSpec("admin") || u.roleId !== 1
                    ? `<button class="btn btn-secondary btn-sm" data-on-click="openUser" data-args='[${u.userId}]'>Edit</button>` : ""}</td>` : ""}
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

/* ── Account editor: its player, and whether it can sign in ── */
async function openUser(userId) {
    editingUser = users.find(u => u.userId === userId);
    const isSelf = editingUser.username === localStorage.getItem("authUser");
    document.getElementById("userTitle").textContent = editingUser.username;
    document.getElementById("userError").textContent = "";
    setToggle("user-active", editingUser.active);
    document.getElementById("user-active").disabled = isSelf;  // the server refuses turning yourself off
    const select = document.getElementById("user-player");
    const mine = editingUser.playerId
        ? `<option value="${editingUser.playerId}" selected>${escHtml(editingUser.displayName || editingUser.playerName)}</option>` : "";
    select.innerHTML = `<option value="">No player</option>${mine}`;
    document.getElementById("userModal").classList.add("open");
    try {
        const res = await fetch("/api/auth/unlinked-players", { headers: authHeaders() });
        if (!res.ok) throw new Error();
        const free = await res.json();
        select.insertAdjacentHTML("beforeend", free.map(p => `<option value="${p.playerId}">${escHtml(p.playerName)}</option>`).join(""));
    } catch {
        document.getElementById("userError").textContent = "Couldn't load the other players";
    }
}

function closeUser() {
    document.getElementById("userModal").classList.remove("open");
    editingUser = null;
}

async function saveUser() {
    const playerId = parseInt(document.getElementById("user-player").value, 10) || null;
    const active = document.getElementById("user-active").checked;
    const body = {};
    if (playerId !== (editingUser.playerId || null)) body.playerId = playerId;
    if (active !== !!editingUser.active) body.active = active;
    if (!Object.keys(body).length) { closeUser(); return; }
    const btn = document.getElementById("userSaveBtn");
    btn.disabled = true;
    try {
        const res = await fetch(`/api/users/${editingUser.userId}`, { method: "PATCH", headers: authHeaders(), body: JSON.stringify(body) });
        if (!res.ok) throw new Error(await apiError(res, "Save failed"));
        closeUser();
        toast("Account saved", "success");
        loadUsers();
    } catch (err) {
        document.getElementById("userError").textContent = err.message;
    } finally {
        btn.disabled = false;
    }
}

document.addEventListener("keydown", e => { if (e.key === "Escape" && editingUser) closeUser(); });

onAdminReady(loadWaiting);
onAdminReady(loadUsers);
