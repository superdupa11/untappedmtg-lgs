/* Moved from templates/game_detail.html, where it ran inline (Tududi 434). */
/* Per-player accent = that player's deck identity ring, keyed by turn-order position
   (the same position every [data-turnorder] element on this page carries). */
const GD_SEAT = pageData("game-seat-data");
document.querySelectorAll('[data-turnorder]').forEach(el => {
    const ring = GD_SEAT.rings[el.dataset.turnorder];
    if (ring) el.style.setProperty('--seat-ring', ring);
    const bar = GD_SEAT.bars[el.dataset.turnorder];
    if (bar) el.style.setProperty('--seat-bar', bar);
});


/* Hide winner's deck-art layer if image fails to load */
document.querySelectorAll('.gd-winner-art-img').forEach(el => {
    const m = (el.style.backgroundImage || '').match(/url\(['"]?([^'"]+)['"]?\)/);
    if (!m) return;
    const img = new Image();
    img.onerror = () => { el.style.display = 'none'; };
    img.src = m[1];
});

/* Column header tooltips — appended to body so overflow:hidden on the card won't clip */
(function() {
    const tip = document.createElement('div');
    tip.style.cssText = 'position:fixed;display:none;pointer-events:none;z-index:9999;background:var(--surface);border:1px solid var(--border);border-radius:8px;box-shadow:var(--elev-sm);padding:5px 10px;font-family:"Inter",sans-serif;font-size:10px;color:var(--text);white-space:normal;max-width:260px;line-height:1.5;';
    document.body.appendChild(tip);

    document.querySelectorAll('[data-tip]').forEach(th => {
        th.addEventListener('mouseenter', () => {
            tip.textContent = th.dataset.tip;
            tip.style.display = 'block';
        });
        th.addEventListener('mousemove', e => {
            const t = tip;
            let x = e.clientX + 12;
            let y = e.clientY - t.offsetHeight - 10;
            if (x + t.offsetWidth > window.innerWidth - 8) x = e.clientX - t.offsetWidth - 12;
            if (y < 8) y = e.clientY + 20;
            t.style.left = x + 'px';
            t.style.top  = y + 'px';
        });
        th.addEventListener('mouseleave', () => { tip.style.display = 'none'; });
    });
})();
