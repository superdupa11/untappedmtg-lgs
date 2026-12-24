/* ══════════════════════════════════════════════════════════════════════════
   Mobile shell — hide-on-scroll header, floating quick-action bar, two-panel
   drawer (nav + filters), search/more bottom sheets, "Mine" toggle.
   See design_handoff_mobile_shell/ for the design spec this implements.

   Shared across every page via layout.html; pages themselves only render
   their own bar/drawer-filter/more-sheet *content* via Jinja blocks
   (quick_actions / filters / more_actions) — this file is just the
   open/close/scroll mechanics plus the couple of behaviors (Mine, search)
   that need to run the same way everywhere.
   ══════════════════════════════════════════════════════════════════════════ */

/* ---- Drawer ---- */
function openDrawer(panel) {
    setDrawerPanel(panel || 1);
    document.getElementById("drawer").classList.add("on");
    document.getElementById("scrim").classList.add("on");
    document.body.classList.add("shell-locked");
}

function setDrawerPanel(panel) {
    document.getElementById("drawer").classList.toggle("p2", panel === 2);
}

/* ---- Bottom sheets (search / more) ---- */
function openSheet(id) {
    closeShell();
    const sheet = document.getElementById(id);
    sheet.classList.add("on");
    document.getElementById("scrim").classList.add("on");
    document.body.classList.add("shell-locked");
    if (id === "searchSheet") {
        setTimeout(() => document.getElementById("mshellSearchInput")?.focus(), 260);
    }
}

function closeShell() {
    document.getElementById("drawer")?.classList.remove("on");
    document.querySelectorAll(".sheet").forEach(s => s.classList.remove("on"));
    document.getElementById("scrim")?.classList.remove("on");
    document.body.classList.remove("shell-locked");
}

document.addEventListener("keydown", e => {
    if (e.key === "Escape") closeShell();
});

/* ---- Filter panel: one DOM node, two homes ----
   The filter groups a page defines (via the `filters` block in layout.html)
   live inside #filterPanelMount, nested in the drawer's second panel. On a
   wide-enough viewport that same node is the desktop sidebar instead — pages
   that have one drop a `#filterPanelDesktopSlot` element where their old
   `.filter-panel` sidebar used to sit. Reparenting (not duplicating) it keeps
   makeChipAutocomplete's single-selection-array contract intact. */
function mountFilterPanel() {
    const mount = document.getElementById("filterPanelMount");
    const desktopSlot = document.getElementById("filterPanelDesktopSlot");
    if (!mount || !desktopSlot) return;
    const target = window.matchMedia("(min-width: 769px)").matches ? desktopSlot : mount;
    const source = target === desktopSlot ? mount : desktopSlot;
    while (source.firstChild) target.appendChild(source.firstChild);
}

function clearFilterPanel() {
    document.querySelectorAll("#filterPanelMount .chip.on, #filterPanelDesktopSlot .chip.on").forEach(c => c.classList.remove("on"));
    document.querySelectorAll("#filterPanelMount .mchip.on, #filterPanelDesktopSlot .mchip.on").forEach(c => c.classList.remove("on"));
    if (typeof window.clearPageFilters === "function") window.clearPageFilters();
}

/* ---- Chip groups (Sort / Format / Status / mana-color pickers) ----
   Multi-select toggle (Format, Status, color-identity circles) vs. single-
   select (Sort) — both just flip `.on` classes; the page's own apply
   function reads the result via chipGroupValues(). */
function chipToggle(el) {
    el.classList.toggle("on");
}

function chipSelectOne(el) {
    Array.from(el.parentElement.children).forEach(c => c.classList.remove("on"));
    el.classList.add("on");
}

function chipGroupValues(containerId) {
    return Array.from(document.querySelectorAll(`#${containerId} .chip.on, #${containerId} .mchip.on`))
        .map(el => el.dataset.value);
}

// The chip in a group that carries this value, for the filter strip's ✕ buttons.
function chipByValue(containerId, value) {
    return document.querySelector(`#${containerId} [data-value="${value}"]`);
}

/* ---- "Mine" toggle ----
   Persisted as a plain cookie (see _resolve_mine_state in Web/routers/home.py)
   so it survives a plain drawer-nav click between Decks and Games, not just
   an in-page AJAX refetch. Toggling here only flips the cookie + this
   button's own visual state; a page that actually filters a list (Decks,
   Games) hooks in via window.onMineToggled to re-run its own apply function
   with &mine= appended. */
function toggleMine() {
    // Guests aren't required to sign in anywhere else in this app — this is the one bar slot
    // that's meaningless without an account (there's no "yours" to scope to), so for a signed-
    // out visitor it doubles as a sign-in prompt instead of silently toggling a cookie that
    // would never actually filter anything. See refreshAuthUI() in layout.js for the label
    // swap ("Mine" <-> "Sign In") that keeps this affordance honest at rest, not just on click.
    const token = localStorage.getItem("authToken");
    const authed = token && typeof isTokenExpired === "function" && !isTokenExpired(token);
    if (!authed) {
        if (typeof openLogin === "function") openLogin();
        return;
    }

    const btn = document.querySelector('[data-mine]');
    if (!btn) return;
    const next = !btn.classList.contains("mine-on");
    document.cookie = `mine=${next ? "1" : "0"}; path=/; max-age=31536000; samesite=lax`;
    document.querySelectorAll('[data-mine]').forEach(b => {
        b.classList.toggle("mine-on", next);
        b.setAttribute("aria-pressed", String(next));
    });
    if (typeof window.onMineToggled === "function") window.onMineToggled(next);
    bumpToast(next ? "Showing only your stuff" : "Showing everyone");
}

function bumpToast(msg) {
    if (typeof toast === "function") toast(msg, "success");
}

function toastAndClose(msg) {
    bumpToast(msg);
    closeShell();
}

/* ---- Header: hide on scroll, brand → page-name title crossfade ---- */
(function () {
    let lastY = 0;
    window.addEventListener("scroll", () => {
        const head = document.getElementById("mhead");
        if (!head) return;
        const y = window.scrollY;
        head.classList.toggle("scrolled", y > 56);
        const hideEnabled = document.getElementById("swHide")?.classList.contains("on") ?? true;
        if (hideEnabled && y > 60 && y > lastY) head.classList.add("hidden");
        else head.classList.remove("hidden");
        lastY = y;
    }, { passive: true });
})();

/* ---- Search sheet ----
   Empty query shows a small localStorage-backed "Recent" list (pushed to by
   any element carrying data-recent, plus the search results themselves);
   a non-empty query hits /api/search. */
const RECENT_KEY = "mshellRecent";

function pushRecent(entry) {
    try {
        let recent = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
        recent = recent.filter(r => r.url !== entry.url);
        recent.unshift(entry);
        localStorage.setItem(RECENT_KEY, JSON.stringify(recent.slice(0, 8)));
    } catch { /* localStorage unavailable — recent list just stays empty */ }
}

function getRecent() {
    try { return JSON.parse(localStorage.getItem(RECENT_KEY) || "[]"); } catch { return []; }
}

const SEARCH_TYPE_ICON = {
    deck: '<rect x="4" y="3" width="12" height="16" rx="2"/><path d="M8 21h10a2 2 0 0 0 2-2V8"/>',
    player: '<circle cx="12" cy="8" r="3.4"/><path d="M5 20c0-3.6 3.1-5.5 7-5.5s7 1.9 7 5.5"/>',
    game: '<rect x="3" y="6" width="18" height="12" rx="2"/><path d="M8 12h.01M16 10h.01M16 14h.01"/>',
};

function renderSearchRows(items) {
    const list = document.getElementById("searchResults");
    if (!list) return;
    list.innerHTML = items.map(item => `
        <button class="mitem" data-recent='${JSON.stringify({ type: item.type, label: item.label, url: item.url }).replace(/'/g, "&#39;")}' data-href="${item.url}" data-on-click="goToHref" data-args='["$el"]'>
            <svg viewBox="0 0 24 24">${SEARCH_TYPE_ICON[item.type] || SEARCH_TYPE_ICON.deck}</svg>${item.label}
        </button>`).join("");
}

let _searchSeq = 0;
async function runSearch(q) {
    const hint = document.getElementById("searchHint");
    if (!q) {
        hint.textContent = "Recent";
        renderSearchRows(getRecent());
        return;
    }
    hint.textContent = "Results";
    const seq = ++_searchSeq;
    const mine = document.cookie.includes("mine=1") ? "1" : "0";
    try {
        const res = await fetch(`/api/search?q=${encodeURIComponent(q)}&mine=${mine}`);
        if (seq !== _searchSeq || !res.ok) return;
        const data = await res.json();
        renderSearchRows(data.results || []);
    } catch { /* leave prior results on screen */ }
}

document.addEventListener("DOMContentLoaded", () => {
    mountFilterPanel();
    window.matchMedia("(min-width: 769px)").addEventListener("change", mountFilterPanel);

    const input = document.getElementById("mshellSearchInput");
    if (input) {
        let debounce;
        input.addEventListener("input", () => {
            clearTimeout(debounce);
            debounce = setTimeout(() => runSearch(input.value.trim()), 200);
        });
    }
    renderSearchRows(getRecent());

    // Track "recently visited" for the search sheet's empty-query state — any
    // element (mobile row/deck cards, search result rows) carrying data-recent.
    document.addEventListener("click", e => {
        const el = e.target.closest("[data-recent]");
        if (!el) return;
        try { pushRecent(JSON.parse(el.dataset.recent)); } catch { /* malformed — skip */ }
    });
});
