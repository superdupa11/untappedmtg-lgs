/* Moved from templates/player_detail.html, where it ran inline (Tududi 434). */
const PLAYER_PAGE = pageData("player-page-data");

/* ── Real route payload, serialized for client-side rendering ── */
const MOST_PLAYED = PLAYER_PAGE.mostPlayed;
const PILOT_NAME = PLAYER_PAGE.pilotName;
const DECK_COLOR_NAMES = PLAYER_PAGE.deckColorNames;
const PAR = 0.25;

const ORDER = ["W","U","B","R","G"];
const CNAME = { W:"White", U:"Blue", B:"Black", R:"Red", G:"Green" };
const pct = n => (n * 100).toFixed(0) + "%";
const firstName = name => (name || "").split(",")[0];
const colorsOf = d => colorChars(d.colorIdentity);
const winLabel = d => d.winPercentage != null ? d.winPercentage : pct((d.totalCount || 0) ? (d.gamesWon || 0) / d.totalCount : 0);

function manaPipHTML(code, extraClass) {
    const cls = extraClass ? `mana-pip ${extraClass} ${code}` : `mana-pip ${code}`;
    if (["W","U","B","R","G"].includes(code)) {
        return `<span class="${cls}"><svg class="mana-pip-icon"><use href="#mtg-mana-${code.toLowerCase()}"></use></svg></span>`;
    }
    return `<span class="${cls}">${code}</span>`;
}

function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str == null ? '' : str;
    return div.innerHTML;
}

/* ── BATTLE CARD FLIP (Recent Games grid) ── */
function toggleCard(scene) {
    const card = scene.querySelector('.flip-card');
    card.classList.toggle('flipped');
}

const RG_PAGE_SIZE = 6;
window.loadMoreRecentGames = function () {
    const hidden = document.querySelectorAll('#rgGrid .rg-item.rg-hidden');
    Array.from(hidden).slice(0, RG_PAGE_SIZE).forEach(el => el.classList.remove('rg-hidden'));
    const remaining = document.querySelectorAll('#rgGrid .rg-item.rg-hidden').length;
    const btn = document.getElementById('rgMoreBtn');
    if (remaining > 0) {
        btn.textContent = `View More (${remaining} more)`;
    } else {
        btn.style.display = 'none';
    }
};

(function renderVault() {
    if (!Array.isArray(MOST_PLAYED) || MOST_PLAYED.length === 0) return;

    const hasColors = MOST_PLAYED.some(d => colorsOf(d).length > 0);

    /* ── Color aggregation from most_played ── */
    const colorRows = ORDER.map(code => {
        let g = 0, w = 0;
        MOST_PLAYED.forEach(d => {
            if (colorsOf(d).includes(code)) { g += (d.totalCount || 0); w += (d.gamesWon || 0); }
        });
        return { code, name: CNAME[code], g, w, rate: g ? w / g : 0 };
    }).filter(r => r.g > 0);

    if (colorRows.length) {
        document.getElementById("colorCard").style.display = "";
        const colorTotal = colorRows.reduce((s, r) => s + r.g, 0);
        // Bars in seat colors; the plot leaves headroom for the % label above each bar.
        const PLOT = 140;
        document.getElementById("colorChart").innerHTML =
            `<div class="color-par" style="bottom:${PAR * PLOT}px;"></div>` +
            `<span class="color-par-label" style="bottom:${PAR * PLOT + 2}px;">PAR</span>` +
            colorRows.map(c => {
                const above = c.rate > PAR;
                return `<div class="color-bar-col">
                    <span class="color-bar-val">${pct(c.rate)}</span>
                    <div class="color-bar" style="height:${Math.max(c.rate * PLOT, 3)}px;background:${SEAT_COLORS[c.code]};opacity:${above ? 1 : 0.55};"></div>
                </div>`;
            }).join("");

        document.getElementById("colorChartLegend").innerHTML = colorRows.map(c => `
            <div>
                ${manaPipHTML(c.code, 'lg')}
                <span>${c.g} games</span>
            </div>`).join("");

        document.getElementById("colorDist").innerHTML = colorRows.map(c => {
            const share = c.g / colorTotal;
            return `<div class="dist-row">
                ${manaPipHTML(c.code)}
                <span style="color:var(--text-2);">${c.name}</span>
                <div class="dist-track"><div style="position:absolute;inset:0;width:${(share * 100).toFixed(0)}%;background:${SEAT_COLORS[c.code]};box-shadow:inset 0 0 0 1px rgba(0,0,0,0.35);"></div></div>
                <span class="mono" style="text-align:right;color:var(--text-muted);">${(share * 100).toFixed(0)}%</span>
            </div>`;
        }).join("");

        /* derived read-out */
        const strongest = [...colorRows].sort((a, b) => b.rate - a.rate)[0];
        const weakest   = [...colorRows].sort((a, b) => a.rate - b.rate)[0];
        const piloted   = [...colorRows].sort((a, b) => b.g - a.g)[0];
        const reads = [];
        reads.push(`Strongest in <span style="color:var(--gold);">${strongest.name} (${strongest.code})</span> at <span class="mono" style="color:var(--gold);">${(strongest.rate * 100).toFixed(1)}%</span> over ${strongest.g} games.`);
        if (weakest.code !== strongest.code)
            reads.push(`Weakest in <span style="color:var(--gold);">${weakest.name} (${weakest.code})</span> at <span class="mono" style="color:var(--gold);">${(weakest.rate * 100).toFixed(1)}%</span> over ${weakest.g} games.`);
        reads.push(`${piloted.name} is the most-piloted identity — ${piloted.g} games across the vault.`);
        document.getElementById("colorRead").innerHTML = reads.map(r => `<li>${r}</li>`).join("");
    }

    /* ── Deck grid: each piloted deck as a Creature deck card, ringed in its color identity ── */
    const artImg = d => `<span class="v3-initials u-outline">${escapeHtml((d.deckName || "??").slice(0, 2).toUpperCase())}</span>` +
        (d.commanderArtUrl ? `<img class="v3-art-img" src="${d.commanderArtUrl}" alt="" loading="lazy" style="position:absolute;inset:0;" data-remove-on-error>` : "");
    const partnerOverlay = d => d.hasCommander2
        ? `<button type="button" class="cmdr-partner-badge" title="${escapeHtml(d.commander2Name || 'Partner commander')}" aria-label="Show partner commander: ${escapeHtml(d.commander2Name || 'partner commander')}">⚭</button>
           <div class="cmdr-partner-overlay"${d.commander2ArtUrl ? ` style="background-image:url('${d.commander2ArtUrl}');"` : ""}></div>`
        : "";
    document.getElementById("deckGrid").innerHTML = MOST_PLAYED.map(d => `
        <a class="deck-card-v3 id-ring" href="/decks/${d.deckId}" style="--ring: ${identityRing(d.colorIdentity)}">
            <div class="id-ring__inner">
                <div class="v3-foil-header">
                    <div class="v3-deck-name" title="${escapeHtml(d.deckName)}">${escapeHtml(d.deckName)}</div>
                    ${colorDots(d.colorIdentity)}
                </div>
                <div class="v3-art">${artImg(d)}${partnerOverlay(d)}</div>
                ${artCredit(d.commanderArtist, 'v3-art-credit', d.hasCommander2, d.commander2Artist)}
                <div class="v3-body">
                    <div class="v3-type-row"><span class="v3-type">${escapeHtml(d.gameFormatCode || 'Deck')}</span></div>
                    <p class="v3-flavor${d.description ? '' : ' v3-flavor--empty'}">${d.description ? escapeHtml(d.description) : 'No description provided.'}</p>
                    <div class="v3-stat-row">
                        <div class="v3-stat-box"><div class="v3-stat-val">${escapeHtml(winLabel(d))}</div><div class="v3-stat-lbl">Win Rate</div></div>
                        <div class="v3-stat-box"><div class="v3-stat-val">${d.gamesWon || 0}</div><div class="v3-stat-lbl">Wins</div></div>
                        <div class="v3-stat-box"><div class="v3-stat-val">${d.totalCount || 0}</div><div class="v3-stat-lbl">Games</div></div>
                    </div>
                </div>
                <div class="v3-footer">
                    <span class="v3-owner">✦ ${escapeHtml(PILOT_NAME)}</span>
                    <span class="v3-instance">${escapeHtml(DECK_COLOR_NAMES[d.deckId] || '')}</span>
                </div>
            </div>
        </a>`).join("");

    /* Phones get the creature card from the /decks mobile grid. */
    document.getElementById("deckGridMobile").innerHTML = MOST_PLAYED.map(d => `
        <a class="dcard-m id-ring" href="/decks/${d.deckId}" style="--ring: ${identityRing(d.colorIdentity)}">
            <div class="id-ring__inner">
                <div class="dcard-m-head"><div class="dcard-m-n">${escapeHtml(d.deckName)}</div>${colorDots(d.colorIdentity, 10)}</div>
                <div class="dcard-m-art">${d.commanderArtUrl ? `<img src="${d.commanderArtUrl}" alt="" loading="lazy" data-remove-on-error>` : ""}</div>
                ${artCredit(d.commanderArtist, 'dcard-m-credit')}
                <div class="dcard-m-o">${escapeHtml(PILOT_NAME)}${d.gameFormatCode ? ' · ' + escapeHtml(d.gameFormatCode) : ''}</div>
                <div class="dcard-m-text">
                    <p class="dcard-m-desc${d.description ? '' : ' dcard-m-desc--empty'}">${d.description ? escapeHtml(d.description) : 'No description provided.'}</p>
                    <div class="dcard-m-stats">
                        <div class="dcard-m-stat dcard-m-stat--wr"><b>${escapeHtml(winLabel(d))}</b><span>Win %</span></div>
                        <div class="dcard-m-stat"><b>${d.gamesWon || 0}</b><span>Wins</span></div>
                        <div class="dcard-m-stat"><b>${d.totalCount || 0}</b><span>Games</span></div>
                    </div>
                </div>
            </div>
        </a>`).join("");

    /* ── Banner: best deck by win rate ── */
    const byRate = [...MOST_PLAYED].filter(d => (d.totalCount || 0) > 0)
        .sort((a, b) => (b.gamesWon / b.totalCount) - (a.gamesWon / a.totalCount));
    if (byRate.length) {
        const best = byRate[0];
        document.getElementById("vbBestName").textContent = firstName(best.deckName).toUpperCase();
        document.getElementById("vbBestRate").textContent = winLabel(best);
        document.getElementById("vbBest").style.display = "";
    }

    /* ── Pilot habits / deck records ── */
    const row = (label, val, cls) =>
        `<div class="pd-row"><span class="pd-row-label">${label}</span><span class="pd-row-val ${cls || ''}">${val}</span></div>`;

    const totalDeckGames = MOST_PLAYED.reduce((s, d) => s + (d.totalCount || 0), 0);
    let habitsHtml = row("Commanders piloted", MOST_PLAYED.length);
    if (hasColors) {
        const counts = { 1: 0, 2: 0, 3: 0, p4: 0 };
        MOST_PLAYED.forEach(d => {
            const n = colorsOf(d).length;
            if (n <= 1) counts[1]++; else if (n === 2) counts[2]++; else if (n === 3) counts[3]++; else counts.p4++;
        });
        habitsHtml +=
            row("Mono-color decks", counts[1]) +
            row("Two-color decks", counts[2]) +
            row("Three-color decks", counts[3]) +
            row("Four+ color decks", counts.p4);
    }
    habitsHtml += row("Avg games / deck", (totalDeckGames / MOST_PLAYED.length).toFixed(1));
    document.getElementById("habits").innerHTML = habitsHtml;

    const byGames = [...MOST_PLAYED].sort((a, b) => (b.totalCount || 0) - (a.totalCount || 0));
    const byWins  = [...MOST_PLAYED].sort((a, b) => (b.gamesWon || 0) - (a.gamesWon || 0));
    const recHtml = [];
    if (byRate.length) {
        const best = byRate[0], low = byRate[byRate.length - 1];
        recHtml.push(row("Highest win rate", `${escapeHtml(best.deckName)} · ${escapeHtml(winLabel(best))}`, "good"));
        recHtml.push(row("Most games piloted", `${escapeHtml(byGames[0].deckName)} · ${byGames[0].totalCount || 0}`));
        recHtml.push(row("Most wins", `${escapeHtml(byWins[0].deckName)} · ${byWins[0].gamesWon || 0}`));
        if (byRate.length > 1)
            recHtml.push(row("Lowest win rate", `${escapeHtml(low.deckName)} · ${escapeHtml(winLabel(low))}`));
    }
    document.getElementById("records").innerHTML = recHtml.join("");
})();

/* ── Edit-control visibility (admin / owner) ── */
function applyPlayerEditControls() {
    const token = localStorage.getItem("authToken");
    const authed = token && !isTokenExpired(token);
    const myPlayerId = parseInt(localStorage.getItem("authPlayerId") || "0", 10);
    const editsAll = can("players", "edit");
    document.querySelectorAll("[data-edit-control]").forEach(el => {
        const ownerPlayerId = parseInt(el.dataset.ownerPlayerId || "0", 10);
        el.style.display = (authed && (editsAll || (myPlayerId && myPlayerId === ownerPlayerId))) ? "" : "none";
    });
}
document.addEventListener("DOMContentLoaded", applyPlayerEditControls);
document.addEventListener("authChanged", applyPlayerEditControls);
