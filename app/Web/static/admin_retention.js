/* Admin → Retention (admin_retention.html, Tududi 452): new and returning players per month, and
   the players who haven't played in 30 or 60 days. From GET /api/admin/retention. */

let retention = null;
let lapsedDays = 30;
let lapsedMin = 1;

// "Nov 3, 2025": dates come as YYYY-MM-DD, the store's own days, so read them without a zone shift.
function dayText(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    return new Date(y, m - 1, d).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

function renderMonths() {
    const rows = [...retention.months].reverse();  // newest first
    const most = Math.max(1, ...rows.map(r => r.players));
    document.getElementById("monthsBody").innerHTML = rows.map(r => {
        const kept = r.lastMonth ? `${r.kept} of ${r.lastMonth} <span class="text-muted">(${Math.round(r.kept / r.lastMonth * 100)}%)</span>` : '<span class="text-muted">—</span>';
        const newW = (r.new / most * 100).toFixed(1), retW = (r.returning / most * 100).toFixed(1);
        return `<tr title="${escHtml(r.label)}: ${plural(r.players, "player")}, ${r.new} new">
            <td class="col-strong ret-month">${escHtml(r.label)}</td>
            <td class="ret-num"><b>${r.players}</b></td>
            <td class="ret-bar-cell"><div class="ret-bar"><i class="new" style="width:${newW}%"></i><i class="returning" style="width:${retW}%"></i></div></td>
            <td class="ret-num">${r.new}</td>
            <td class="ret-num ret-hide-sm">${r.returning}</td>
            <td class="ret-num">${kept}</td>
        </tr>`;
    }).join("");
    const total = retention.months.reduce((n, r) => n + r.new, 0);
    document.getElementById("monthsMeta").textContent = `${plural(total, "new player")} in the last ${retention.months.length} months`;
}

function renderLapsed() {
    document.querySelectorAll("[data-days]").forEach(b => b.classList.toggle("on", +b.dataset.days === lapsedDays));
    document.querySelectorAll("[data-min]").forEach(b => b.classList.toggle("on", +b.dataset.min === lapsedMin));
    const rows = retention.lapsed.filter(r => r.active && r.daysSince >= lapsedDays && r.games >= lapsedMin);
    document.getElementById("lapsedBody").innerHTML = rows.map(r => `<tr>
            <td class="col-strong"><a href="/players/${r.playerId}">${escHtml(r.name)}</a></td>
            <td>${dayText(r.lastPlayed)} <div class="text-muted text-xs">${plural(r.daysSince, "day")} ago</div></td>
            <td class="ret-num">${r.games}</td>
            <td class="ret-hide-sm text-muted">${dayText(r.firstPlayed)}</td>
        </tr>`).join("");
    document.getElementById("lapsedEmpty").hidden = rows.length > 0;
    document.getElementById("lapsedMeta").textContent = plural(rows.length, "player");
}

function setLapsedDays(days) {
    lapsedDays = days;
    renderLapsed();
}

function setLapsedMin(min) {
    lapsedMin = min;
    renderLapsed();
}

async function loadRetention() {
    try {
        const res = await fetch("/api/admin/retention", { headers: authHeaders(), cache: "no-store" });
        if (!res.ok) throw new Error(await apiError(res, "Couldn't load retention"));
        retention = await res.json();
    } catch (err) {
        document.getElementById("adminSubtitle").textContent = err.message;
        return;
    }
    document.getElementById("adminSubtitle").textContent =
        `${plural(retention.players, "player")} have finished a game here. As of ${dayText(retention.today)}.`;
    renderMonths();
    renderLapsed();
}

onAdminReady(loadRetention);
