/* Moved from templates/deck_detail.html, where it ran inline (Tududi 434). */
function applyDeckEditControls() {
  const token = localStorage.getItem("authToken");
  const authed = token && !isTokenExpired(token);
  const myPlayerId = parseInt(localStorage.getItem("authPlayerId") || "0", 10);
  const editsAll = can("decks", "edit");
  document.querySelectorAll("[data-edit-control]").forEach(el => {
    const ownerPlayerId = parseInt(el.dataset.ownerPlayerId || "0", 10);
    el.style.display = (authed && (editsAll || (myPlayerId && myPlayerId === ownerPlayerId))) ? "" : "none";
  });
}
document.addEventListener("DOMContentLoaded", applyDeckEditControls);
document.addEventListener("authChanged", applyDeckEditControls);

// Sync now: the server answers {status, message}; a sync that changed the list reloads the page.
async function syncDeckNow(btn) {
  const original = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Syncing…";
  try {
    const res = await fetch(`/api/archidekt/decks/${btn.dataset.deckId}/sync`, { method: "POST", headers: authHeaders() });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.detail || "Couldn't sync this deck");
    const changed = ["imported", "updated", "read", "unreadable"].includes(body.status) || body.visibility;
    const good = ["imported", "updated", "read", "unchanged"].includes(body.status);
    toast(body.message || "Synced", good ? "success" : "error");
    if (changed) { setTimeout(() => location.reload(), 1200); return; }
    if (body.status === "unchanged") {
      const checked = document.getElementById("dlxChecked");
      if (checked) checked.textContent = "checked just now";
    }
  } catch (err) {
    toast(err.message || "Couldn't sync this deck", "error");
  }
  btn.disabled = false;
  btn.textContent = original;
}

  // ── Win-Rate Trajectory & Chronicle renderer ────────────────────────────
  (function () {
      const el = document.getElementById('cx-traj-data');
      const svg = document.getElementById('cx-traj');
      if (!el || !svg) return;
      let data; try { data = JSON.parse(el.textContent); } catch (e) { return; }
      const T = data.t || {}, C = data.c || [];
      const months = T.months || [], gm = T.games || [], wn = T.wins || [], roll = T.rolling || [];
      if (months.length < 2) return;

      const W = 1100, H = 280, L = 52, R = 72, TP = 44, BP = 34;
      const fw = W - L - R, fh = H - TP - BP, N = months.length;
      const fx = i => L + (i / (N - 1)) * fw;
      const fy = r => TP + fh - r * fh;
      const NS = 'http://www.w3.org/2000/svg';
      const add = (tag, attrs, txt) => {
          const n = document.createElementNS(NS, tag);
          for (const k in attrs) n.setAttribute(k, attrs[k]);
          if (txt != null) n.textContent = txt;
          svg.appendChild(n); return n;
      };

      add('rect', { x: L, y: fy(1), width: fw, height: fy(0.5) - fy(1), fill: 'rgba(255,215,0,0.025)' });
      add('rect', { x: L, y: fy(0.25), width: fw, height: fy(0) - fy(0.25), fill: 'rgba(255,87,34,0.03)' });
      [[1, ''], [0.5, ''], [0.25, 'PAR'], [0, '']].forEach(([v, lab]) => {
          add('line', { x1: L, x2: W - R, y1: fy(v), y2: fy(v),
              stroke: v === 0.25 ? 'rgba(255,87,34,0.4)' : (v === 0 || v === 1) ? 'var(--border)' : 'var(--border-muted)',
              'stroke-width': v === 0.25 ? 1 : 0.8,
              'stroke-dasharray': v === 0.25 ? '4 4' : (v === 0 || v === 1) ? 'none' : '2 4' });
          add('text', { x: L - 8, y: fy(v) + 4, 'font-size': 10, 'font-family': 'Inter, sans-serif', fill: 'var(--text-muted)', 'text-anchor': 'end' }, Math.round(v * 100) + '%');
          if (lab) add('text', { x: W - R + 8, y: fy(v) + 4, 'font-size': 9, 'font-family': 'Inter, sans-serif', fill: 'rgba(255,87,34,0.7)', 'text-anchor': 'start', 'letter-spacing': 0.8 }, lab);
      });

      gm.forEach((g, i) => {
          const mr = g > 0 ? wn[i] / g : 0, bw = fw / N;
          add('rect', { x: fx(i) - bw / 2 + 1.5, y: fy(mr), width: bw - 3, height: mr * fh, fill: 'rgba(255,215,0,0.2)' });
      });

      let path = roll.map((r, i) => (i ? 'L' : 'M') + fx(i).toFixed(1) + ' ' + fy(r).toFixed(1)).join(' ');
      add('path', { d: path + ` L${fx(N - 1).toFixed(1)} ${fy(0).toFixed(1)} L${fx(0).toFixed(1)} ${fy(0).toFixed(1)} Z`, fill: 'var(--gold)', opacity: 0.08 });
      add('path', { d: path, fill: 'none', stroke: 'var(--gold)', 'stroke-width': 2.4, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' });
      roll.forEach((r, i) => add('circle', { cx: fx(i), cy: fy(r), r: 1.8, fill: 'var(--gold)', opacity: 0.8 }));

      C.forEach((m, i) => {
          const idx = Math.max(0, Math.min(N - 1, m.monthIdx || 0));
          const x = fx(idx), y = fy(roll[idx] || 0), hot = !!m.hot;
          add('line', { x1: x, x2: x, y1: TP - 10, y2: y - 4, stroke: hot ? 'var(--gold)' : 'var(--text-subtle)', 'stroke-width': 1, 'stroke-dasharray': '2 3' });
          add('circle', { cx: x, cy: y, r: 3.4, fill: hot ? 'var(--gold)' : 'var(--text-muted)', stroke: 'var(--bg)', 'stroke-width': 1.5 });
          add('circle', { cx: x, cy: TP - 14, r: 8.5, fill: hot ? 'var(--gold)' : 'var(--surface-4)', stroke: hot ? 'var(--gold)' : 'var(--border-strong)', 'stroke-width': 1 });
          add('text', { x: x, y: TP - 14 + 3.4, 'font-size': 10, 'font-family': 'Inter, sans-serif', 'font-weight': 700, fill: hot ? '#000000' : 'var(--text)', 'text-anchor': 'middle' }, i + 1);
      });

      add('circle', { cx: fx(N - 1), cy: fy(roll[N - 1] || 0), r: 6, fill: 'var(--gold)' });
      add('text', { x: fx(N - 1) + 12, y: fy(roll[N - 1] || 0) + 4, 'font-size': 11, 'font-family': 'Inter, sans-serif', fill: 'var(--gold)', 'font-weight': 700 }, Math.round((roll[N - 1] || 0) * 100) + '%');
      months.forEach((mo, i) => {
          if (!(i % 4 === 0 || i === N - 1)) return;
          add('line', { x1: fx(i), x2: fx(i), y1: H - BP, y2: H - BP + 4, stroke: 'var(--border)' });
          add('text', { x: fx(i), y: H - BP + 17, 'font-size': 9.5, 'font-family': 'Inter, sans-serif', fill: 'var(--text-muted)', 'text-anchor': 'middle', 'font-weight': (i === 0 || i === N - 1) ? 700 : 400 }, mo);
      });

      const chron = document.getElementById('cx-chron');
      if (chron) chron.innerHTML = C.map((m, i) => {
          const hot = !!m.hot;
          return `<div style="display:flex;gap:9px;align-items:flex-start;">
              <span style="flex-shrink:0;width:17px;height:17px;border-radius:50%;background:${hot ? 'var(--gold)' : 'var(--surface-4)'};border:1px solid ${hot ? 'var(--gold)' : 'var(--border-strong)'};display:flex;align-items:center;justify-content:center;font-family:'Inter', sans-serif;font-size:9.5px;font-weight:700;color:${hot ? '#000000' : 'var(--text)'};">${i + 1}</span>
              <div style="min-width:0;"><div style="font-family:'Inter', sans-serif;font-size:9px;color:var(--gold);font-weight:700;">${m.date}</div>
              <div style="font-size:10.5px;color:var(--text-muted);line-height:1.4;margin-top:1px;">${m.text}</div></div></div>`;
      }).join('');
  })();

/* The portrait takes the art's own shape once it loads */
function markArtLoaded(img) {
    img.parentNode.classList.add("cx-art--img");
}
