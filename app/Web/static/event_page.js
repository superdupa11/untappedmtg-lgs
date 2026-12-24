/* The event page's swipe rows and live polling (macros/event.html's page_script, which says what
   they do). Shared with untappedmtg-lgs byte for byte, like the macro: change both. The poll
   interval in seconds is the script tag's data-every. */
(function () {
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const rows = () => Array.from(document.querySelectorAll("#eventBody .ev-swipe"));
    const tabsFor = row => { const t = row.previousElementSibling; return t && t.classList.contains("ev-tabs") ? t : null; };
    const startOf = row => Number(row.dataset.start) || 0;
    const columns = row => Array.from(row.children);
    const padLeft = row => parseFloat(getComputedStyle(row).paddingLeft) || 0;
    // The current round: the first column that's at least half in view from the left edge. On a phone
    // that's the one on screen; on a wider screen showing several, the leftmost.
    function columnAt(row) {
        const cols = columns(row), at = row.scrollLeft + padLeft(row);
        const i = cols.findIndex(c => c.offsetLeft + c.offsetWidth / 2 >= at);
        return i < 0 ? cols.length - 1 : i;
    }
    function markTab(row) {
        const bar = tabsFor(row);
        if (!bar) return;
        const on = row.scrollWidth > row.clientWidth + 2;
        bar.classList.toggle("ev-tabs--on", on);
        if (!on) return;
        const i = columnAt(row), tabs = Array.from(bar.children);
        tabs.forEach((t, j) => t.setAttribute("aria-current", j === i ? "true" : "false"));
        if (tabs[i] && bar.scrollWidth > bar.clientWidth) bar.scrollLeft = tabs[i].offsetLeft - (bar.clientWidth - tabs[i].offsetWidth) / 2;
    }
    // Where the row stops with column i at its left edge (the end of the row clamps it).
    function leftFor(row, i) {
        const col = columns(row)[i];
        return col ? Math.min(Math.max(0, col.offsetLeft - padLeft(row)), row.scrollWidth - row.clientWidth) : 0;
    }
    function scrollToColumn(row, i, smooth) {
        row.scrollTo({ left: leftFor(row, i), behavior: smooth && !reduceMotion.matches ? "smooth" : "auto" });
    }
    function openRows() { rows().forEach(row => { scrollToColumn(row, startOf(row), false); markTab(row); }); }
    document.addEventListener("click", e => {
        const tab = e.target.closest(".ev-tab");
        const row = tab && tab.parentElement.nextElementSibling;
        if (row && row.classList.contains("ev-swipe")) scrollToColumn(row, Number(tab.dataset.col), true);
    });
    let ticking = false;
    document.addEventListener("scroll", e => {
        const row = e.target;
        if (ticking || !(row instanceof Element) || !row.classList.contains("ev-swipe")) return;
        ticking = true;
        requestAnimationFrame(() => { ticking = false; markTab(row); });
    }, { capture: true, passive: true });
    window.addEventListener("resize", () => rows().forEach(markTab));
    openRows();

    const every = Number(document.currentScript.dataset.every) * 1000;
    let timer = null;
    async function refresh() {
        const current = document.getElementById("eventBody");
        if (!current || current.dataset.status !== "Live") return;
        if (document.hidden) { timer = setTimeout(refresh, every); return; }
        try {
            const res = await fetch(location.pathname + "?fragment=1", { headers: { "X-Requested-With": "fetch" } });
            if (res.ok) {
                const doc = new DOMParser().parseFromString(await res.text(), "text/html");
                const next = doc.getElementById("eventBody");
                if (next) {
                    const kept = {};
                    rows().forEach(row => { kept[row.dataset.key] = { left: row.scrollLeft, moved: Math.abs(row.scrollLeft - leftFor(row, startOf(row))) > 4 }; });
                    current.replaceWith(next);
                    rows().forEach(row => {
                        const k = kept[row.dataset.key];
                        if (k && k.moved) row.scrollLeft = k.left; else scrollToColumn(row, startOf(row), false);
                        markTab(row);
                    });
                }
            }
        } catch (e) { /* try again next tick */ }
        const now = document.getElementById("eventBody");
        if (now && now.dataset.status === "Live") timer = setTimeout(refresh, every);
    }
    timer = setTimeout(refresh, every);
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) { clearTimeout(timer); refresh(); }
    });
})();
