/* Moved from templates/game_detail.html, where it ran inline (Tududi 434). */
/* One solid chart color per player: the first color of their deck's identity that no
   earlier seat has taken, else a free seat color — so two decks sharing a lead color stay
   distinguishable. Keyed by deckId. */
function gdPlayerColors(players) {
    const sorted = [...players].sort((a, b) => (a.turnOrder ?? 9999) - (b.turnOrder ?? 9999));
    const used = new Set(), out = {};
    sorted.forEach(p => {
        const mine = colorChars(p.commanderColors);
        const c = mine.find(x => !used.has(x)) || ["U", "R", "G", "B", "W", "C"].find(x => !used.has(x)) || mine[0] || "C";
        used.add(c);
        out[String(p.deckId)] = SEAT_COLORS[c];
    });
    return out;
}
/* Chart.js draws on a canvas, where var() doesn't resolve — read the theme tokens. */
function gdChartTheme() {
    const css = getComputedStyle(document.documentElement);
    const v = name => css.getPropertyValue(name).trim();
    const font = { family: "'Inter', sans-serif", size: 11 };
    return {
        gridColor: v('--border-muted'),
        tickColor: v('--text-muted'),
        surface: v('--surface'),
        legendLabels: { color: v('--text-muted'), font, boxWidth: 14, padding: 16 },
        tooltipBase: {
            backgroundColor: v('--surface'),
            titleColor: v('--gold'),
            bodyColor: v('--text'),
            footerColor: v('--gold'),
            borderColor: v('--border'),
            borderWidth: 1,
            titleFont: font,
            bodyFont: font,
        },
    };
}
// Shared look for every Chart.js chart on this page (Life Trajectory, Damage Tempo, …).
const GD_CHART_THEME = gdChartTheme();

// Light/dark toggle (layout.js setTheme): re-read the tokens and repaint every chart.
document.addEventListener('themechange', () => {
    if (typeof Chart === 'undefined') return;
    const t = gdChartTheme();
    Object.values(Chart.instances).forEach(ch => {
        const o = ch.options;
        if (o.plugins && o.plugins.legend && o.plugins.legend.labels) o.plugins.legend.labels.color = t.tickColor;
        if (o.plugins && o.plugins.tooltip) {
            const tt = o.plugins.tooltip, b = t.tooltipBase;
            tt.backgroundColor = b.backgroundColor; tt.titleColor = b.titleColor; tt.bodyColor = b.bodyColor;
            tt.footerColor = b.footerColor; tt.borderColor = b.borderColor;
        }
        Object.values(o.scales || {}).forEach(sc => {
            if (sc.grid && sc.grid.display !== false) sc.grid.color = t.gridColor;
            if (sc.ticks && typeof sc.ticks.color !== 'function') sc.ticks.color = t.tickColor;
            if (sc.title) sc.title.color = t.tickColor;
        });
        ch.data.datasets.forEach(ds => { if (ds._gapBorder) ds.borderColor = t.surface; });
        ch.update('none');
    });
});
