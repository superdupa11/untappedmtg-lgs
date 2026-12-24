/* The pairings page (event_pairings.html): fetches itself again every 15 seconds and swaps in its
   content, so a screen left open follows the event from before it starts to its last round. A round
   picked by its tab (?round=) stays picked. */
(function () {
    const every = 15000;
    let timer = null;
    const running = () => {
        const body = document.getElementById("pairingsBody");
        return body && body.dataset.status !== "Complete";
    };
    async function refresh() {
        if (!running()) return;
        if (!document.hidden) {
            try {
                const params = new URLSearchParams(location.search);
                params.set("fragment", "1");
                const res = await fetch(`${location.pathname}?${params}`, { headers: { "X-Requested-With": "fetch" } });
                if (res.ok) {
                    const doc = new DOMParser().parseFromString(await res.text(), "text/html");
                    const next = doc.getElementById("pairingsBody");
                    if (next) document.getElementById("pairingsBody").replaceWith(next);
                }
            } catch (e) { /* try again next tick */ }
        }
        if (running()) timer = setTimeout(refresh, every);
    }
    timer = setTimeout(refresh, every);
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) { clearTimeout(timer); refresh(); }
    });
})();
