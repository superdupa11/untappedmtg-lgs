/* Moved from templates/layout.html, where it ran inline (Tududi 434). */
/* ---- Auth ---- */
function openLogin() {
    showLogin();
    document.getElementById("loginModal").classList.add("open");
    setTimeout(() => document.getElementById("loginUsername").focus(), 100);
}

function closeLogin() {
    document.getElementById("loginModal").classList.remove("open");
    document.getElementById("loginView").style.display = "";
    document.getElementById("registerView").style.display = "none";
    document.getElementById("verifyView").style.display = "none";
    document.getElementById("loginError").style.display = "none";
    document.getElementById("registerError").style.display = "none";
    document.getElementById("verifyError").style.display = "none";
}

function showLogin() {
    document.getElementById("registerView").style.display = "none";
    document.getElementById("loginView").style.display = "";
    document.getElementById("loginError").style.display = "none";
    setTimeout(() => document.getElementById("loginUsername").focus(), 50);
}

let _pendingEmail = "";

function showRegister() {
    document.getElementById("loginView").style.display = "none";
    document.getElementById("verifyView").style.display = "none";
    document.getElementById("registerView").style.display = "";
    document.getElementById("registerError").style.display = "none";
    document.getElementById("registerForm").reset();
    const fn = document.getElementById("regFriendlyName");
    fn.readOnly = false;
    fn.style.opacity = "";
    loadUnlinkedPlayersForRegister();
    setTimeout(() => document.getElementById("regUsername").focus(), 50);
}

async function loadUnlinkedPlayersForRegister() {
    const select = document.getElementById("regExistingPlayer");
    select.innerHTML = '<option value="">— Create new player —</option>';
    try {
        const res = await fetch("/api/auth/unlinked-players");
        const players = await res.json();
        players.forEach(p => {
            const opt = document.createElement("option");
            opt.value = p.playerId;
            opt.textContent = p.playerName;
            select.appendChild(opt);
        });
    } catch { /* silent — "Create new" remains the only option */ }
}

function handleExistingPlayerChange() {
    const select = document.getElementById("regExistingPlayer");
    const fn = document.getElementById("regFriendlyName");
    if (select.value) {
        fn.value = select.options[select.selectedIndex].textContent;
        fn.readOnly = true;
        fn.style.opacity = "0.6";
    } else {
        fn.value = "";
        fn.readOnly = false;
        fn.style.opacity = "";
    }
}

function showVerify(email) {
    _pendingEmail = email;
    document.getElementById("loginView").style.display = "none";
    document.getElementById("registerView").style.display = "none";
    document.getElementById("verifyView").style.display = "";
    document.getElementById("verifyEmailDisplay").textContent = email;
    document.getElementById("verifyError").style.display = "none";
    document.getElementById("verifyCode").value = "";
    setTimeout(() => document.getElementById("verifyCode").focus(), 50);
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
        // The response also set an httponly session cookie (see /api/token) so
        // server-rendered pages recognize the login — reload so any page that was showing
        // a "sign in required" state (or otherwise depends on being logged in) picks it up.
        // The flag asks the reloaded page to offer any deck drafts from Central.
        try { sessionStorage.setItem("checkDraftOffers", "1"); } catch (e) {}
        window.location.reload();
    } catch (err) {
        errEl.textContent = err.message;
        errEl.style.display = "block";
    } finally {
        btn.textContent = "Sign In";
        btn.disabled = false;
    }
}

async function handleRegister(e) {
    e.preventDefault();
    const btn = document.getElementById("registerSubmit");
    const errEl = document.getElementById("registerError");
    const password = document.getElementById("regPassword").value;
    const confirm = document.getElementById("regPasswordConfirm").value;

    errEl.style.display = "none";
    if (password !== confirm) {
        errEl.textContent = "Passwords do not match";
        errEl.style.display = "block";
        return;
    }

    btn.textContent = "Sending code…";
    btn.disabled = true;

    const email = document.getElementById("regEmail").value.trim();
    try {
        const res = await fetch("/api/auth/register", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                username: document.getElementById("regUsername").value.trim(),
                friendly_name: document.getElementById("regFriendlyName").value.trim(),
                email,
                password,
                existing_player_id: document.getElementById("regExistingPlayer").value
                    ? parseInt(document.getElementById("regExistingPlayer").value) : null,
            }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Registration failed");
        showVerify(email);
    } catch (err) {
        errEl.textContent = err.message;
        errEl.style.display = "block";
    } finally {
        btn.textContent = "Create Account";
        btn.disabled = false;
    }
}

async function handleVerify(e) {
    e.preventDefault();
    const btn = document.getElementById("verifySubmit");
    const errEl = document.getElementById("verifyError");

    btn.textContent = "Verifying…";
    btn.disabled = true;
    errEl.style.display = "none";

    try {
        const res = await fetch("/api/auth/register/verify", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                email: _pendingEmail,
                code: document.getElementById("verifyCode").value.trim(),
            }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Verification failed");
        closeLogin();
        toast("Account created! You can now sign in.", "success");
    } catch (err) {
        errEl.textContent = err.message;
        errEl.style.display = "block";
    } finally {
        btn.textContent = "Verify Email";
        btn.disabled = false;
    }
}

async function logout() {
    localStorage.removeItem("authToken");
    localStorage.removeItem("authUser");
    localStorage.removeItem("authPlayerId");
    localStorage.removeItem("authRoleId");
    localStorage.removeItem("deviceAuthToken");
    localStorage.removeItem("devicePlayerId");
    // The session cookie is httponly — only the server can clear it, JS has no access to it.
    try { await fetch("/api/logout", { method: "POST" }); } catch (e) { /* best-effort */ }
    window.location.reload();
}

function isTokenExpired(token) {
    try {
        const payload = JSON.parse(atob(token.split('.')[1]));
        return payload.exp * 1000 < Date.now();
    } catch { return true; }
}

function refreshAuthUI() {
    const container = document.getElementById("navAuth");
    let token = localStorage.getItem("authToken");
    if (token && isTokenExpired(token)) {
        localStorage.removeItem("authToken");
        localStorage.removeItem("authUser");
        localStorage.removeItem("authPlayerId");
        localStorage.removeItem("authRoleId");
        token = null;
    }
    const isAdmin = !!token && canSpec("admin");
    try { localStorage.setItem("authStaff", token && canSpec("staff") ? "1" : ""); } catch (e) {}  // for /docs (docs_nav.js)
    document.querySelectorAll("[data-auth-only]").forEach(el => {
        el.style.display = token ? "" : "none";
    });
    document.querySelectorAll("[data-can]").forEach(el => {
        el.style.display = token && canSpec(el.dataset.can) ? "" : "none";
    });
    document.dispatchEvent(new CustomEvent("authChanged", { detail: { authenticated: !!token, isAdmin } }));
    const user = localStorage.getItem("authUser") || "User";
    const playerId = localStorage.getItem("authPlayerId");
    if (token) {
        const initials = user.slice(0, 2).toUpperCase();
        const editItem = playerId
            ? `<a class="nav-user-menu-item" href="/players/${playerId}/edit">Edit Profile</a>
               <button class="nav-user-menu-item" data-on-click="openDraftOffers" data-args='[false]'>Import Decks from Central</button>`
            : '';
        container.innerHTML = `
            <div class="nav-user-wrap">
                <div class="nav-user-chip" data-on-click="toggleUserMenu" data-args='["$event"]' title="Account menu">
                    <span class="nav-user-ring id-ring id-ring--round" id="navUserRing"><span class="nav-user-avatar id-ring__inner" id="navUserAvatar">${initials}</span></span>
                    <span class="nav-user-name">${user}</span>
                </div>
                <div class="nav-user-menu" id="navUserMenu">
                    ${editItem}
                    <button class="nav-user-menu-item danger" data-on-click="logout">Log Out</button>
                </div>
            </div>`;
        if (playerId) loadNavAvatarArt(playerId);

        const mheadAvatar = document.getElementById("mheadAvatar");
        if (mheadAvatar) mheadAvatar.textContent = initials;
        const drawerAccount = document.getElementById("drawerAccount");
        if (drawerAccount) {
            drawerAccount.innerHTML = `
                <div class="dhero-ring id-ring id-ring--round"><div class="avatar id-ring__inner" id="drawerAvatar">${initials}</div></div>
                <div><div class="nm">${user}</div><div class="rl"><span id="drawerRole"></span> · <span class="store-name"></span></div></div>`;
            document.getElementById("drawerRole").textContent = ACCESS?.roleName || "Player";
            document.querySelectorAll(".store-name").forEach(el => { el.textContent = document.getElementById("mheadBrand")?.textContent || ""; });
        }
        const editProfile = document.getElementById("drawerEditProfile");
        if (editProfile) {
            editProfile.style.display = playerId ? "" : "none";
            if (playerId) editProfile.href = `/players/${playerId}/edit`;
        }
        const draftsItem = document.getElementById("drawerDeckDrafts");
        if (draftsItem) draftsItem.style.display = playerId ? "" : "none";

        // Restore the bar's "Mine" slot in case it was showing the signed-out Sign In
        // affordance a moment ago (e.g. this page loaded logged out, then the user signed
        // in without navigating away — rare since login reloads, but keeps this honest).
        document.querySelectorAll("[data-mine] .qab-label").forEach(el => { el.textContent = "Mine"; });
        document.querySelectorAll("[data-mine]").forEach(el => { el.setAttribute("aria-label", "Only my stuff"); });
    } else {
        container.innerHTML = `<button class="nav-login-btn" data-on-click="openLogin">Login</button>`;

        const mheadAvatar = document.getElementById("mheadAvatar");
        if (mheadAvatar) mheadAvatar.innerHTML = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="3.4"/><path d="M5 20c0-3.6 3.1-5.5 7-5.5s7 1.9 7 5.5"/></svg>`;
        const drawerAccount = document.getElementById("drawerAccount");
        if (drawerAccount) drawerAccount.innerHTML = `<a class="btn btn-primary" href="#" data-on-click="openLogin" data-prevent style="font-size:12px;padding:8px 14px;">Sign In</a>`;

        // Guests can use every page in this app without an account — the "Mine" slot is the
        // one exception (there's no "yours" to scope to when signed out), so relabel it as
        // a sign-in prompt instead of leaving up a toggle that would quietly do nothing.
        // toggleMine() (mobile-shell.js) enforces the actual behavior; this just keeps the
        // label from lying about what tapping it does.
        document.querySelectorAll("[data-mine]").forEach(el => {
            el.classList.remove("mine-on");
            el.setAttribute("aria-label", "Sign in");
            el.removeAttribute("aria-pressed");
            const label = el.querySelector(".qab-label");
            if (label) label.textContent = "Sign In";
        });
    }
}

// Best-effort upgrade from initials to the player's Profile Card art, and the account
// avatars' identity ring to their favorite colors — fetched separately (not baked into the
// token) so both stay current without re-login.
async function loadNavAvatarArt(playerId) {
    try {
        const res = await fetch(`/api/players/${playerId}`, { headers: authHeaders() });
        if (!res.ok) return;
        const player = await res.json();
        const ring = identityRing(player.favoriteColorIdentity);
        document.querySelectorAll("#navUserRing, .mhead-ring, .dhero-ring").forEach(el => el.style.setProperty("--ring", ring));
        if (!player.favoriteCardScryfallId) return;
        const x = player.favoriteCardArtFocusX ?? 50;
        const y = player.favoriteCardArtFocusY ?? 50;
        const el = document.getElementById("navUserAvatar");
        if (el) {
            el.innerHTML = `<img class="nav-user-avatar-img"${artTitle(player.favoriteCardArtist)} src="/api/scryfall-cache/image/${player.favoriteCardScryfallId}?size=art_crop&face=${player.favoriteCardFace === 'back' ? 'back' : 'front'}" style="object-position:${x}% ${y}%;" alt="">`;
        }
    } catch { /* initials fallback is fine */ }
}

function toggleUserMenu(e) {
    e.stopPropagation();
    document.getElementById("navUserMenu").classList.toggle("open");
}

document.addEventListener("click", () => {
    const menu = document.getElementById("navUserMenu");
    if (menu) menu.classList.remove("open");
});

async function deleteGame(id, event) {
    event.stopPropagation();
    if (!confirm('Delete game #' + id + '? This cannot be undone.')) return;
    try {
        const res = await fetch('/api/games/' + id, { method: 'DELETE', headers: authHeaders() });
        if (!res.ok) {
            if (res.status === 401) { toast('Please sign in first', 'error'); return; }
            if (res.status === 403) { toast("Your role doesn't allow this", 'error'); return; }
            throw new Error('Delete failed');
        }
        toast('Game #' + id + ' deleted', 'success');
        setTimeout(function() { location.reload(); }, 800);
    } catch (err) {
        toast(err.message || 'Failed to delete', 'error');
    }
}

async function deleteDeck(id, name, event) {
    if (event) { event.preventDefault(); event.stopPropagation(); }
    if (!confirm(`Delete deck "${name}"? This cannot be undone.`)) return;
    try {
        const res = await fetch('/api/decks/' + id, { method: 'DELETE', headers: authHeaders() });
        if (!res.ok) {
            if (res.status === 401) { toast('Please sign in first', 'error'); return; }
            if (res.status === 403) { toast("Your role doesn't allow this", 'error'); return; }
            throw new Error('Delete failed');
        }
        toast(`"${name}" deleted`, 'success');
        setTimeout(function() { window.location.href = '/decks'; }, 800);
    } catch (err) {
        toast(err.message || 'Failed to delete', 'error');
    }
}

function authHeaders() {
    const token = localStorage.getItem("authToken");
    return token ? { "Authorization": `Bearer ${token}`, "Content-Type": "application/json" } : { "Content-Type": "application/json" };
}

/* ---- Dynamic filtering ----
   Server-rendered list pages (games/decks/players) stay Jinja-only for their card
   markup — no JS re-implementation of it — but apply filter changes without a full
   page navigation: fetch the same URL, lift the swapSelectors' matching elements out
   of the returned document, and drop them in place of the current ones. Auth-gated
   controls ([data-auth-only]/[data-can]) and any page-specific post-render
   hooks need to be re-applied afterward since the swapped-in nodes are fresh DOM.

   _dynamicFilterFetchSeq guards against out-of-order responses: two filter changes
   fired in quick succession (e.g. add a Player chip, then immediately pick "Wins")
   start two overlapping requests, and the slower one — often the earlier, simpler
   query — can resolve *after* the newer one and silently overwrite its results with
   stale data. Each call captures the sequence number at request time and only
   applies its response if it's still the most recent call by the time it resolves. */
let _dynamicFilterFetchSeq = 0;
async function dynamicFilterFetch(url, swapSelectors, onSwapped) {
    const seq = ++_dynamicFilterFetchSeq;
    try {
        const res = await fetch(url, { headers: { "X-Requested-With": "fetch" } });
        if (seq !== _dynamicFilterFetchSeq) return false;
        if (!res.ok) return false;
        const doc = new DOMParser().parseFromString(await res.text(), "text/html");
        swapSelectors.forEach(sel => {
            const newEl = doc.querySelector(sel);
            const oldEl = document.querySelector(sel);
            if (newEl && oldEl) oldEl.replaceWith(newEl);
        });
        window.history.replaceState(null, "", url);
        refreshAuthUI();
        if (onSwapped) onSwapped();
        return true;
    } catch (err) {
        console.error("dynamicFilterFetch failed", err);
        return false;
    }
}

/* Delegated from document (not the pagination element itself) so it keeps working
   after dynamicFilterFetch replaces the pagination nodes with fresh ones — no rebind
   needed per page load or per swap. Call once per page, anywhere in its own script. */
function bindDynamicPagination(swapSelectors, onSwapped) {
    document.addEventListener("click", e => {
        const link = e.target.closest("[data-page-link]");
        if (!link) return;
        e.preventDefault();
        dynamicFilterFetch(link.href, swapSelectors, onSwapped);
    });
}

/* ---- Chip multi-select autocomplete ----
   Generic "type to search, pick from a dropdown, selections become removable chips"
   widget shared by any filter sidebar with a Player/Deck-style picker (games.html,
   decks.html). `selected` is an array of {id, label} owned and initialized by the
   caller (hydrated from the server-rendered filter state on full page load) — this
   function mutates it in place, so the caller's own filter-apply code always reads
   the live selection straight off that array. The filter sidebar itself is never
   swapped by dynamicFilterFetch, so `selected` and its rendered chips survive AJAX
   filter/pagination updates untouched; only a full navigation re-hydrates them. */
function makeChipAutocomplete(inputEl, dropdownEl, chipsEl, items, labelFn, subFn, idFn, selected, onChange) {
    let activeIdx = -1;

    function isSelected(item) {
        return selected.some(s => s.id === idFn(item));
    }

    function getMatches(q) {
        const lower = (q || "").toLowerCase();
        return items
            .filter(item => !isSelected(item) && (!lower || labelFn(item).toLowerCase().includes(lower)))
            .slice(0, 10);
    }

    function renderChips() {
        chipsEl.innerHTML = "";
        selected.forEach(s => {
            const chip = document.createElement("span");
            chip.className = "filter-chip";
            chip.dataset.id = s.id;
            chip.innerHTML = `<span class="filter-chip-label"></span><button type="button" class="filter-chip-remove" aria-label="Remove">×</button>`;
            chip.querySelector(".filter-chip-label").textContent = s.label;
            chip.querySelector(".filter-chip-remove").addEventListener("click", () => {
                const idx = selected.findIndex(x => x.id === s.id);
                if (idx >= 0) selected.splice(idx, 1);
                renderChips();
                onChange();
            });
            chipsEl.appendChild(chip);
        });
    }

    function renderDropdown(matches) {
        activeIdx = -1;
        dropdownEl.innerHTML = "";
        if (!matches.length) { dropdownEl.classList.remove("open"); return; }
        matches.forEach(item => {
            const div = document.createElement("div");
            div.className = "ac-item";
            const label = document.createElement("div");
            label.textContent = labelFn(item);
            div.appendChild(label);
            if (subFn) {
                const sub = document.createElement("div");
                sub.className = "ac-item-sub";
                sub.textContent = subFn(item);
                div.appendChild(sub);
            }
            div.addEventListener("mousedown", e => {
                e.preventDefault();
                pick(item);
            });
            dropdownEl.appendChild(div);
        });
        dropdownEl.classList.add("open");
    }

    function pick(item) {
        selected.push({ id: idFn(item), label: labelFn(item) });
        inputEl.value = "";
        dropdownEl.classList.remove("open");
        renderChips();
        onChange();
    }

    function setActive(idx) {
        const rows = dropdownEl.querySelectorAll(".ac-item");
        rows.forEach(el => el.classList.remove("active"));
        activeIdx = Math.max(-1, Math.min(idx, rows.length - 1));
        if (activeIdx >= 0) rows[activeIdx].classList.add("active");
    }

    inputEl.addEventListener("input", () => renderDropdown(getMatches(inputEl.value)));
    inputEl.addEventListener("focus", () => renderDropdown(getMatches(inputEl.value)));
    inputEl.addEventListener("blur", () => setTimeout(() => dropdownEl.classList.remove("open"), 150));
    inputEl.addEventListener("keydown", e => {
        const rows = dropdownEl.querySelectorAll(".ac-item");
        if (e.key === "ArrowDown") { e.preventDefault(); setActive(activeIdx + 1); }
        if (e.key === "ArrowUp")   { e.preventDefault(); setActive(activeIdx - 1); }
        if (e.key === "Escape")    { dropdownEl.classList.remove("open"); }
        if (e.key === "Enter" && activeIdx >= 0) {
            e.preventDefault();
            rows[activeIdx].dispatchEvent(new MouseEvent("mousedown"));
        }
        if (e.key === "Backspace" && !inputEl.value && selected.length) {
            selected.pop();
            renderChips();
            onChange();
        }
    });

    renderChips();
}

/* ---- Toast ---- */
/* ---- Light / dark theme. The <head> script already applied the starting theme;
   this keeps the nav button, the drawer switch, <meta theme-color> and localStorage in
   step, and fires "themechange" so canvas charts (which can't read CSS vars) redraw. ---- */
const THEME_ICONS = {
    sun:  '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
    moon: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/></svg>',
};
function currentTheme() {
    return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
}
function syncThemeControls() {
    const light = currentTheme() === "light";
    const btn = document.getElementById("themeBtn");
    if (btn) {
        btn.innerHTML = light ? THEME_ICONS.moon : THEME_ICONS.sun;
        const label = light ? "Switch to dark mode" : "Switch to light mode";
        btn.setAttribute("aria-label", label);
        btn.title = label;
    }
    const sw = document.getElementById("swTheme");
    if (sw) { sw.classList.toggle("on", light); sw.setAttribute("aria-checked", light ? "true" : "false"); }
}
function setTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    try { localStorage.setItem("lgsTheme", theme); } catch (e) {}
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", theme === "light" ? "#f7f5ef" : "#000000");
    syncThemeControls();
    document.dispatchEvent(new CustomEvent("themechange", { detail: { theme } }));
}
function toggleTheme() { setTheme(currentTheme() === "light" ? "dark" : "light"); }
document.addEventListener("DOMContentLoaded", syncThemeControls);

function toast(msg, type = "success") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    document.getElementById("toastContainer").appendChild(el);
    setTimeout(() => el.remove(), 3500);
}

/* ---- Deck drafts from UntappedMTG Central — offered once right after signing in (only if
   there's something importable, or un-importable drafts holding others back: see
   DraftOffers.worthShowing), or on demand from the account menu. /join has its own
   panel on its Decks step instead. ---- */
async function openDraftOffers(auto) {
    const token = localStorage.getItem("authToken");
    if (!token || typeof DraftOffers === "undefined") return;
    const data = await DraftOffers.fetchOffers(token);
    if (auto && !DraftOffers.worthShowing(data)) return;
    const body = document.getElementById("draftOffersBody");
    let importedAny = false;
    const done = () => {
        closeDraftOffers();
        // Reload after the toast has been seen, so the decks list shows the new decks.
        if (importedAny && window.location.pathname.startsWith("/decks")) {
            setTimeout(() => window.location.reload(), 1200);
        }
    };
    DraftOffers.render(body, data, {
        token,
        onClose: done,
        // With another batch waiting, the modal stays open on it.
        onImported: (result, more) => {
            if (result.imported.length) importedAny = true;
            if (!more) done();
        },
    });
    document.getElementById("draftOffersModal").classList.add("open");
}

function closeDraftOffers() {
    document.getElementById("draftOffersModal").classList.remove("open");
}

/* ---- Active nav link ---- */
document.addEventListener("DOMContentLoaded", () => {
    refreshAuthUI();
    let checkDrafts = null;
    try {
        checkDrafts = sessionStorage.getItem("checkDraftOffers");
        sessionStorage.removeItem("checkDraftOffers");
    } catch (e) {}
    if (checkDrafts && localStorage.getItem("authToken") && localStorage.getItem("authPlayerId")
            && !window.location.pathname.startsWith("/join")) {
        openDraftOffers(true);
    }
    const path = window.location.pathname;
    const isActiveHref = href => href === path || (path.startsWith(href) && href !== "/home");
    document.querySelectorAll(".nav-link").forEach(a => {
        if (isActiveHref(a.getAttribute("href"))) a.classList.add("active");
    });
    document.querySelectorAll("#drawerNavSec .ditem").forEach(a => {
        if (isActiveHref(a.getAttribute("href"))) a.classList.add("on");
    });
});

/* ---- Partner-commander badge: hover (desktop) or tap (touch) reveals the second
   commander's art on top of the first. Delegated so it works on any .cmdr-partner-badge
   injected anywhere on the page, including content added after load (e.g. player_detail.html's
   JS-rendered deck tiles). ---- */
document.addEventListener("mouseover", (e) => {
    const badge = e.target.closest(".cmdr-partner-badge");
    if (badge) badge.parentElement.querySelector(".cmdr-partner-overlay")?.classList.add("revealed");
});
document.addEventListener("mouseout", (e) => {
    const badge = e.target.closest(".cmdr-partner-badge");
    if (badge && !badge.parentElement.classList.contains("cmdr-partner-pinned")) {
        badge.parentElement.querySelector(".cmdr-partner-overlay")?.classList.remove("revealed");
    }
});
document.addEventListener("click", (e) => {
    const badge = e.target.closest(".cmdr-partner-badge");
    if (!badge) {
        document.querySelectorAll(".cmdr-partner-pinned").forEach((el) => {
            el.classList.remove("cmdr-partner-pinned");
            el.querySelector(".cmdr-partner-overlay")?.classList.remove("revealed");
        });
        return;
    }
    e.preventDefault();
    e.stopPropagation();
    const parent = badge.parentElement;
    const pinned = parent.classList.toggle("cmdr-partner-pinned");
    parent.querySelector(".cmdr-partner-overlay")?.classList.toggle("revealed", pinned);
});

/* ---- Small click handlers named by data-on-click (see actions.js) ---- */
function openInNewTab(el) {
    window.open(el.dataset.href, "_blank");
}

function openDraftOffersFromDrawer() {
    closeShell();
    openDraftOffers(false);
}

function editMyProfile() {
    const playerId = localStorage.getItem("authPlayerId");
    closeShell();
    if (playerId) location.href = `/players/${playerId}/edit`;
    else openLogin();
}
