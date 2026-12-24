/* Moved from templates/game_detail.html, where it ran inline (Tududi 434). */
(function() {
    const data = pageData("game-damage-type-data");
    const damageByType = data.damageByType;
    const turnLabels = data.turnLabels;
    const TYPE_COLORS = { 'Combat': '#d95926', 'Commander': '#9085e9', 'Poison': '#199e70' };
    const FALLBACK_COLORS = ['#c98500', '#d55181', '#e66767'];
    let fallbackIdx = 0;
    const surfaceGap = GD_CHART_THEME.surface;

    const datasets = damageByType.series.map(s => {
        const color = TYPE_COLORS[s.name] || FALLBACK_COLORS[fallbackIdx++ % FALLBACK_COLORS.length];
        return {
            label: s.name,
            data: s.values,
            backgroundColor: color,
            borderColor: surfaceGap,
            _gapBorder: true,
            borderWidth: 2,
            borderRadius: 3,
            stack: 'damage',
        };
    });

    const { gridColor, tickColor } = GD_CHART_THEME;

    new Chart(document.getElementById('damageByTypeChart'), {
        type: 'bar',
        data: { labels: turnLabels, datasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: 'index', intersect: false },
            plugins: {
                legend: { labels: GD_CHART_THEME.legendLabels },
                tooltip: {
                    ...GD_CHART_THEME.tooltipBase,
                    filter: item => item.raw > 0,
                    callbacks: {
                        footer: items => {
                            const total = items.reduce((sum, item) => sum + (item.raw || 0), 0);
                            return `Total: ${total}`;
                        }
                    },
                    footerFont: { family: "'Inter', sans-serif", size: 10 },
                }
            },
            scales: {
                x: {
                    stacked: true,
                    ticks: { color: tickColor, font: { family: "'Inter', sans-serif", size: 9 }, maxRotation: 45 },
                    grid: { display: false },
                },
                y: {
                    stacked: true,
                    ticks: { color: tickColor, font: { family: "'Inter', sans-serif", size: 10 } },
                    grid: { color: gridColor },
                    title: { display: true, text: 'Damage Dealt', color: tickColor, font: { family: "'Inter', sans-serif", size: 10 } },
                }
            }
        }
    });
})();
