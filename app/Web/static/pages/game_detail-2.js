/* Moved from templates/game_detail.html, where it ran inline (Tududi 434). */
(function() {
    const data = pageData("game-life-data");
    const lifeByTurn = data.lifeByTurn;
    const turnLabels = data.turnLabels;
    const turnActiveDeckIds = data.turnActiveDeckIds;
    const players = data.players;
    const winningDeckId = data.winningDeckId;

    const deckPosColor = gdPlayerColors(players);

    const playerMap = {};
    const deckMap = {};
    players.forEach(p => {
        playerMap[String(p.playerId)] = p;
        deckMap[String(p.deckId)] = p;
    });

    const deckColors = {};
    players.forEach(p => { deckColors[p.deckId] = deckPosColor[p.deckId]; });

    const datasets = Object.entries(lifeByTurn)
        .sort(([pidA], [pidB]) => {
            const a = playerMap[pidA] || deckMap[pidA] || {};
            const b = playerMap[pidB] || deckMap[pidB] || {};
            return (a.turnOrder || 0) - (b.turnOrder || 0);
        })
        .map(([pid, lifes]) => {
            const p = playerMap[pid] || deckMap[pid] || {};
            const color = deckPosColor[p.deckId] || SEAT_COLORS.C;
            const elimIdx = (p.eliminatedTurn != null) ? p.eliminatedTurn : null;

            const data = lifes.map((val, idx) =>
                (elimIdx !== null && idx > elimIdx) ? null : val
            );
            const pRadius = data.map((_, idx) =>
                (elimIdx !== null && idx === elimIdx) ? 7 : 3
            );

            return {
                label: p.deckName || p.displayName || p.playerName || `Player ${pid}`,
                data,
                borderColor: color,
                backgroundColor: color + '12',
                borderWidth: 2,
                tension: 0.3,
                pointRadius: pRadius,
                pointHoverRadius: pRadius.map(r => r + 2),
                pointStyle: data.map((_, idx) =>
                    (elimIdx !== null && idx === elimIdx) ? 'line' : 'circle'
                ),
                pointRotation: data.map((_, idx) =>
                    (elimIdx !== null && idx === elimIdx) ? 90 : 0
                ),
                pointBackgroundColor: data.map(() => color),
                pointBorderColor: data.map(() => color),
                pointBorderWidth: data.map((_, idx) =>
                    (elimIdx !== null && idx === elimIdx) ? 2.5 : 1
                ),
                spanGaps: true,
                _elimIdx: elimIdx,
            };
        });

    const { gridColor, tickColor } = GD_CHART_THEME;

    new Chart(document.getElementById('lifeTrajChart'), {
        type: 'line',
        data: { labels: turnLabels, datasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: 'index', intersect: false },
            plugins: {
                legend: { align: 'start', labels: GD_CHART_THEME.legendLabels },
                tooltip: {
                    ...GD_CHART_THEME.tooltipBase,
                    filter: item => item.raw !== null,
                    callbacks: {
                        label: function(context) {
                            const ds = context.dataset;
                            const idx = context.dataIndex;
                            const suffix = (ds._elimIdx !== null && idx === ds._elimIdx) ? ' — eliminated' : '';
                            return `${ds.label}: ${context.raw}${suffix}`;
                        }
                    }
                }
            },
            scales: {
                x: {
                    ticks: {
                        color: (ctx) => deckColors[turnActiveDeckIds[ctx.index]] || tickColor,
                        font: { family: "'Inter', sans-serif", size: 9 },
                        maxRotation: 45,
                    },
                    grid: { color: gridColor },
                },
                y: {
                    ticks: { color: tickColor, font: { family: "'Inter', sans-serif", size: 10 } },
                    grid: { color: gridColor },
                    title: { display: true, text: 'Life Total', color: tickColor, font: { family: "'Inter', sans-serif", size: 10 } },
                }
            }
        }
    });
})();
