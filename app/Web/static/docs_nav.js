function toggleMobile() {
    const open = document.getElementById("mobileNav").classList.toggle("open");
    document.querySelector(".hamburger").setAttribute("aria-expanded", open);
}
function openLogin() {
    document.getElementById("loginModal").classList.add("open");
    setTimeout(() => document.getElementById("loginUsername").focus(), 100);
}
function closeLogin() {
    document.getElementById("loginModal").classList.remove("open");
    document.getElementById("loginError").style.display = "none";
}
async function handleLogin(e) {
    e.preventDefault();
    const btn = document.getElementById("loginSubmit");
    const errEl = document.getElementById("loginError");
    btn.textContent = "Signing in…";
    btn.disabled = true;
    errEl.style.display = "none";
    const body = new URLSearchParams();
    body.append("username", document.getElementById("loginUsername").value);
    body.append("password", document.getElementById("loginPassword").value);
    try {
        const res = await fetch("/api/token", { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Login failed");
        localStorage.setItem("authToken", data.access_token);
        localStorage.setItem("authUser", document.getElementById("loginUsername").value);
        if (data.player_id != null) localStorage.setItem("authPlayerId", String(data.player_id));
        else localStorage.removeItem("authPlayerId");
        if (data.role_id != null) localStorage.setItem("authRoleId", String(data.role_id));
        else localStorage.removeItem("authRoleId");
    localStorage.removeItem("authStaff");
        closeLogin();
        refreshAuthUI();
        swaggerAuthorize(data.access_token);
        toast("Signed in successfully", "success");
    } catch (err) {
        errEl.textContent = err.message;
        errEl.style.display = "block";
    } finally {
        btn.textContent = "Sign In";
        btn.disabled = false;
    }
}
async function logout() {
    localStorage.removeItem("authToken");
    localStorage.removeItem("authUser");
    localStorage.removeItem("authPlayerId");
    localStorage.removeItem("authRoleId");
    localStorage.removeItem("authStaff");
    // The session cookie is httponly — only the server can clear it, JS has no access to it.
    try { await fetch("/api/logout", { method: "POST" }); } catch (e) { /* best-effort */ }
    refreshAuthUI();
    if (window.ui) { try { window.ui.authActions.logout(["OAuth2PasswordBearer"]); } catch(_) {} }
    toast("Signed out", "success");
}
function swaggerAuthorize(token) {
    if (!window.ui) return;
    try { window.ui.preauthorizeApiKey("OAuth2PasswordBearer", token); } catch(_) {}
}
function isTokenExpired(token) {
    try {
        const payload = JSON.parse(atob(token.split('.')[1]));
        return payload.exp * 1000 < Date.now();
    } catch { return true; }
}
function toggleUserMenu(e) {
    e.stopPropagation();
    document.getElementById("navUserMenu").classList.toggle("open");
}
document.addEventListener("click", () => {
    const menu = document.getElementById("navUserMenu");
    if (menu) menu.classList.remove("open");
});
function refreshAuthUI() {
    const container = document.getElementById("navAuth");
    let token = localStorage.getItem("authToken");
    if (token && isTokenExpired(token)) {
        localStorage.removeItem("authToken");
        localStorage.removeItem("authUser");
        localStorage.removeItem("authPlayerId");
        localStorage.removeItem("authRoleId");
    localStorage.removeItem("authStaff");
        token = null;
    }
    // layout.html keeps this in step with the role; an Admin who signs in here has just the role ID.
    const isStaff = token && (localStorage.getItem("authStaff") || localStorage.getItem("authRoleId") === "1");
    document.querySelectorAll("[data-auth-only]").forEach(el => {
        el.style.display = token ? "" : "none";
    });
    document.querySelectorAll("[data-staff-only]").forEach(el => {
        el.style.display = isStaff ? "" : "none";
    });
    const user = localStorage.getItem("authUser") || "User";
    const playerId = localStorage.getItem("authPlayerId");
    if (token) {
        const initials = user.slice(0, 2).toUpperCase();
        const editItem = playerId
            ? `<a class="nav-user-menu-item" href="/players/${playerId}/edit">Edit Profile</a>`
            : '';
        container.innerHTML = `
            <div class="nav-user-wrap">
                <div class="nav-user-chip" data-on-click="toggleUserMenu" data-args='["$event"]' title="Account menu">
                    <div class="nav-user-avatar">${initials}</div>
                    <span class="nav-user-name">${user}</span>
                </div>
                <div class="nav-user-menu" id="navUserMenu">
                    ${editItem}
                    <button class="nav-user-menu-item danger" data-on-click="logout">Log Out</button>
                </div>
            </div>`;
    } else {
        container.innerHTML = `<button class="nav-login-btn" data-on-click="openLogin">Login</button>`;
    }
}
function toast(msg, type = "success") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    document.getElementById("toastContainer").appendChild(el);
    setTimeout(() => el.remove(), 3500);
}
document.addEventListener("DOMContentLoaded", () => {
    refreshAuthUI();
    const t = localStorage.getItem("authToken");
    if (t && !isTokenExpired(t)) setTimeout(() => swaggerAuthorize(t), 300);
});
