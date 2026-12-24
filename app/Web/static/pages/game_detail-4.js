/* Moved from templates/game_detail.html, where it ran inline (Tududi 434). */
(function() {
    const _tdPlayers = pageData("game-turn-damage-data").players;
    const deckColor = gdPlayerColors(_tdPlayers);
    const deckAbbr = {};
    _tdPlayers.forEach(p => {
        deckAbbr[String(p.deckId)] = (p.deckName || p.displayName || p.playerName || '').replace(/^the\s+/i, '').replace(/[^A-Za-z0-9\s]/g, '').slice(0, 4).trim().toUpperCase();
    });

    document.querySelectorAll('.turn-bar').forEach(bar => {
        const elim  = bar.dataset.elim === 'true';
        const color = elim ? 'var(--danger)' : (deckColor[bar.dataset.deck] || 'var(--gold)');
        const inner = bar.querySelector('div');
        if (inner) inner.style.background = color;
        bar.dataset.abbr = deckAbbr[bar.dataset.deck] || '—';
    });

    // Y axis: round the scale up to a "nice" step so ticks land on whole values,
    // then rescale every bar against that max so bars line up with the gridlines.
    const durations = [...document.querySelectorAll('.turn-bar')].map(b => parseFloat(b.dataset.duration) || 0);
    const maxDur = Math.max(0, ...durations);
    if (maxDur > 0) {
        const step = [0.5, 1, 2, 5, 10, 15, 20, 30, 60].find(s => maxDur / s <= 5) || Math.ceil(maxDur / 5);
        const niceMax = Math.ceil(maxDur / step) * step;
        document.querySelectorAll('.turn-bar').forEach(bar => {
            const inner = bar.querySelector('div');
            if (inner) inner.style.height = ((parseFloat(bar.dataset.duration) || 0) / niceMax * 100) + '%';
        });
        const yAxis = document.getElementById('turnDurationYAxis');
        const barsEl = document.querySelector('.gd-td-bars');
        for (let v = 0; v <= niceMax + 1e-9; v += step) {
            const pct = (v / niceMax) * 100;
            if (yAxis) {
                const t = document.createElement('span');
                t.className = 'gd-td-ytick';
                t.style.bottom = pct + '%';
                t.textContent = step < 1 ? v.toFixed(1) : String(Math.round(v));
                yAxis.appendChild(t);
            }
            if (barsEl && v > 0) {
                const g = document.createElement('div');
                g.className = 'gd-td-gridline';
                g.style.bottom = pct + '%';
                barsEl.appendChild(g);
            }
        }
    }

    const xAxis = document.getElementById('turnDurationXAxis');
    if (xAxis) {
        document.querySelectorAll('.turn-bar').forEach(bar => {
            const lbl = document.createElement('div');
            lbl.style.cssText = 'flex:1;min-width:0;text-align:center;overflow:hidden;line-height:1.3;';
            lbl.innerHTML = `<div style="font-family:'Inter', sans-serif;font-size:8px;font-weight:700;color:var(--gold);">T${bar.dataset.turn}</div><div style="font-family:'Inter', sans-serif;font-size:7px;color:var(--text-muted);">${bar.dataset.abbr || ''}</div>`;
            xAxis.appendChild(lbl);
        });
    }

    const tip = document.createElement('div');
    tip.style.cssText = 'position:fixed;display:none;pointer-events:none;z-index:200;background:var(--surface);color:var(--text);border:1px solid var(--border);border-radius:8px;box-shadow:var(--elev-sm);padding:5px 10px;font-family:"Inter",sans-serif;font-size:11px;white-space:nowrap;';
    document.body.appendChild(tip);

    document.querySelectorAll('.turn-bar').forEach(bar => {
        bar.addEventListener('mouseenter', () => {
            const abbr = bar.dataset.abbr || '—';
            const dur  = bar.dataset.duration;
            tip.innerHTML = `<span style="color:var(--gold);font-weight:700;">T${bar.dataset.turn}</span><span style="color:var(--text-muted);margin:0 5px;">·</span><span>${abbr}</span><span style="color:var(--text-muted);margin:0 5px;">·</span><span style="color:var(--gold);">${dur}m</span>`;
            tip.style.display = 'block';
        });
        bar.addEventListener('mousemove', e => {
            tip.style.left = (e.clientX + 14) + 'px';
            tip.style.top  = (e.clientY - 36) + 'px';
        });
        bar.addEventListener('mouseleave', () => { tip.style.display = 'none'; });
    });

    const legend = document.getElementById('turnDurationLegend');
    if (legend) {
        // Deck/player names are free-text and untrusted — build real nodes with textContent
        // (not innerHTML/template-string interpolation) so a malicious name can't inject markup.
        [..._tdPlayers].sort((a, b) => a.turnOrder - b.turnOrder).forEach(p => {
            const c     = deckColor[String(p.deckId)];
            const name  = p.deckName || p.displayName || p.playerName || '';
            const s     = document.createElement('span');
            s.style.cssText = 'display:flex;align-items:center;gap:5px;';
            const swatch = document.createElement('span');
            swatch.style.cssText = `width:10px;height:10px;background:${c};border-radius:50%;box-shadow:0 0 0 1.5px #000;flex-shrink:0;display:inline-block;`;
            const label = document.createElement('span');
            label.style.cssText = "font-family:'Inter', sans-serif;font-size:11px;color:var(--text-muted);";
            label.textContent = name;
            s.appendChild(swatch);
            s.appendChild(label);
            legend.appendChild(s);
        });
    }
})();
