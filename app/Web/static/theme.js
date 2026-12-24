/* Moved from templates/layout.html, where it ran inline (Tududi 434). */
/* Theme before first paint (no dark→light flash): the saved choice, else the OS
   preference, else dark. setTheme() in layout.js keeps this in sync afterwards.
   The layout builder has no switch of its own; it follows the choice made on the main pages. */
(function () {
    var t = null;
    try { t = localStorage.getItem("lgsTheme"); } catch (e) {}
    if (t !== "light" && t !== "dark") {
        t = window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
    }
    document.documentElement.setAttribute("data-theme", t);
    if (t === "light") document.querySelector('meta[name="theme-color"]').setAttribute("content", "#f7f5ef");
})();
