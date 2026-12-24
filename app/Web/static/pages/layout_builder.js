/* Moved from templates/layout_builder.html, where it ran inline (Tududi 434). */
'use strict';
/* ================================================================
   LAYOUT BUILDER — Vanilla JS
   ================================================================ */

// ── Devices ────────────────────────────────────────────────────
// Every layout is laid out twice, in points with the device lying flat in landscape: for the iPad
// (ComponentsJson) and for the iPhone 17 (PhoneComponentsJson, Tududi 463/464). safe is what iOS
// keeps clear in landscape on the iPhone: the Dynamic Island at one short end (either one, since
// the phone can lie either way round) and the home indicator along the bottom. The iPhone 17
// simulator (iOS 26.5) reports 62 pt left and right, 0 top and 20 bottom in landscape.
const DEVICES = {
  ipad: {
    key:'ipad', label:'iPad', w:1180, h:820, safe:null, center:[590,410], dup:40,
    player:[520,346], star:200, image:[280,200],
    shapes:{ rect:[360,240], ellipse:[320,320], line:[420,6] },
  },
  iphone: {
    key:'iphone', label:'iPhone 17', w:874, h:402, safe:{l:62,r:62,t:0,b:20}, center:[437,191], dup:20,
    player:[368,184], star:120, image:[140,100],
    shapes:{ rect:[180,120], ellipse:[160,160], line:[210,4] },
  },
};
const otherDeviceKey = () => S.device === 'ipad' ? 'iphone' : 'ipad';
// The canvas being edited. setDevice() changes all of these.
let DEV = DEVICES.ipad, CW = DEV.w, CH = DEV.h;

// The smallest player card Upkeep's compact card is built for (Upkeep Tududi 468:
// kCompactCardMinWidth/Height in lib/players/ui/compact_card.dart). Smaller cards get a warning;
// the app lays them out at this size and shrinks them.
const CARD_MIN_W = 180, CARD_MIN_H = 180;
const isSmallCard = c => c.type === 'player' && (c.w < CARD_MIN_W || c.h < CARD_MIN_H);

// ── Constants ──────────────────────────────────────────────────
const MTG_COLORS = [
  { key:'W', label:'White',     h:46,  sat:0.6,  light:1.15 },
  { key:'U', label:'Blue',      h:208, sat:1,    light:1    },
  { key:'B', label:'Black',     h:265, sat:0.35, light:0.45 },
  { key:'R', label:'Red',       h:355, sat:1,    light:1    },
  { key:'G', label:'Green',     h:140, sat:0.95, light:0.95 },
  { key:'C', label:'Colorless', h:220, sat:0.08, light:1.05 },
];
const mtgColor = key => MTG_COLORS.find(m => m.key === key) || MTG_COLORS[1];
const SHAPE_FILLS = ['#d4af37','#7c3aed','#5a9bd4','#5fb87a','#e8e0d4','#12101c'];
const HANDLES = [['nw',0,0],['n',.5,0],['ne',1,0],['e',1,.5],['se',1,1],['s',.5,1],['sw',0,1],['w',0,.5]];
const MIN_SZ = 90;
const isLine = c => c && c.type === 'shape' && c.shape === 'line';
const minW = c => isLine(c) ? 1 : 40;
const minH = c => isLine(c) ? 2 : 90;
// v2 holds both devices' versions. A v1 draft (iPad only) is read once as the iPad version.
const LS_WORK = 'lb_work_v2', LS_WORK_V1 = 'lb_work_v1', LS_SAVED = 'lb_saved_v1';
const EDGE_THRESH = 14;
let SNAP_X = [0, CW/2, CW];
let SNAP_Y = [0, CH/2, CH];

// The safe area's edges on the current canvas (the whole canvas on the iPad).
function safeRect(D = DEV) {
  const s = D.safe || {l:0, r:0, t:0, b:0};
  return { l: s.l, t: s.t, r: D.w - s.r, b: D.h - s.b };
}
// A player card moved (and shrunk, if it's bigger than the safe area) out of the iPhone's
// kept-clear edges. Anything else is returned as it is.
function keepInSafe(c, D = DEV) {
  if (!c || c.type !== 'player' || !D.safe) return c;
  const R = safeRect(D), b = aabb(c);
  const width = Math.min(b.width, R.r - R.l), height = Math.min(b.height, R.b - R.t);
  const left = clamp(b.left, R.l, R.r - width), top = clamp(b.top, R.t, R.b - height);
  if (width === b.width && height === b.height && left === b.left && top === b.top) return c;
  return fromAabb(c, { left, top, width, height });
}

// ── UID ────────────────────────────────────────────────────────
let _uid = 100;
const uid = p => `${p}_${++_uid}`;
// Moves the counter past the ids in loaded components, so new ones don't reuse them.
function bumpUid(...lists) {
  for (const list of lists) for (const c of (list || [])) {
    const m = /_(\d+)$/.exec(c && c.id || '');
    if (m) _uid = Math.max(_uid, parseInt(m[1], 10));
  }
}

// ── State ──────────────────────────────────────────────────────
const S = {
  name: '4-Player Commander',
  templateKey: 'four_corner_ffa',
  playerCount: 4,
  defaultStartingLife: 40,
  device: 'ipad',
  // Each device's version of the layout. iphone is null until it's laid out.
  layouts: { ipad: [], iphone: null },
  selectedIds: [],
  snapOn: true,
  showGrid: true,
  gridSize: 20,
  showBezel: true,
  unit: 'px',
};
// The version being edited. Everything that edits the canvas goes through this, and render()
// then carries seat changes across to the other version (syncSeats).
Object.defineProperty(S, 'components', {
  get() { return S.layouts[S.device] || []; },
  set(v) { S.layouts[S.device] = v; },
});
const hasLayout = () => S.layouts[S.device] != null;
let savedLayouts = [];
let _apiLayouts = [];

// ── Selection helpers ──────────────────────────────────────────
const primarySel = () => S.selectedIds[0] ?? null;
const isSel = id => S.selectedIds.includes(id);

// ── Edge/center snap helpers ───────────────────────────────────
function edgeSnapX(left, w) {
  for (const e of SNAP_X) {
    if (Math.abs(left - e) <= EDGE_THRESH) return e;
    if (Math.abs(left + w - e) <= EDGE_THRESH) return e - w;
    if (Math.abs(left + w/2 - e) <= EDGE_THRESH) return e - w/2;
  }
  return left;
}
function edgeSnapY(top, h) {
  for (const e of SNAP_Y) {
    if (Math.abs(top - e) <= EDGE_THRESH) return e;
    if (Math.abs(top + h - e) <= EDGE_THRESH) return e - h;
    if (Math.abs(top + h/2 - e) <= EDGE_THRESH) return e - h/2;
  }
  return top;
}

// ── Geometry ───────────────────────────────────────────────────
function aabb(c) {
  const sw = c.rot === 90 || c.rot === 270;
  const bw = sw ? c.h : c.w, bh = sw ? c.w : c.h;
  return { left: c.cx - bw/2, top: c.cy - bh/2, width: bw, height: bh };
}
function fromAabb(c, b) {
  const sw = c.rot === 90 || c.rot === 270;
  return { ...c, cx: b.left+b.width/2, cy: b.top+b.height/2,
    w: sw ? b.height : b.width, h: sw ? b.width : b.height };
}
const snapV = (v, g, on) => on ? Math.round(v/g)*g : Math.round(v);
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
function slugify(n) {
  return (n||'').toLowerCase().replace(/['"]/g,'').replace(/[^a-z0-9]+/g,'_').replace(/^_+|_+$/g,'').slice(0,32)||'custom_layout';
}

// ── Factories ──────────────────────────────────────────────────
const nextSeat = () => { const used = new Set(S.components.filter(c=>c.type==='player').map(c=>c.seat)); let n=1; while(used.has(n))n++; return n; };
// New components start in the middle of the canvas being edited (D), at that device's size.
function mkStar(o={},D=DEV) { const [cx,cy]=D.center; return {id:uid('star'),type:'star',cx,cy,w:D.star,h:D.star,rot:0,preview:'collapsed',...o}; }
function mkPlayer(seat,o={},D=DEV) { const [cx,cy]=D.center, [w,h]=D.player; return {id:uid('p'),type:'player',seat,name:`Player ${seat}`,color:MTG_COLORS[(seat-1)%MTG_COLORS.length].key,team:null,startingLife:null,cx,cy,w,h,rot:0,...o}; }
function mkShape(shape,o={},D=DEV) {
  const [cx,cy]=D.center, [w,h]=D.shapes[shape]||D.shapes.rect;
  return {id:uid('sh'),type:'shape',shape,rot:0,fill:shape==='line'?'#d4af37':'#7c3aed',opacity:shape==='line'?.6:.18,radius:16,stroke:false,strokeColor:'#d4af37',cx,cy,w,h,...o};
}
function mkImage(o={},D=DEV) { const [cx,cy]=D.center, [w,h]=D.image; return {id:uid('img'),type:'image',label:'Logo',src:null,fit:'contain',cx,cy,w,h,rot:0,...o}; }

// ── Seats shared by both versions ──────────────────────────────
// A seat's number and details are the same on the iPad and the iPhone (the API refuses a layout
// where they differ). Position, size, rotation, the star, shapes and images are per device.
const SEAT_DETAILS = ['name','color','team','startingLife'];
const seatDetails = p => Object.fromEntries(SEAT_DETAILS.map(k => [k, p[k] ?? null]));

// Pairs each player card in `from` with the card for the same seat in `to` (the first one not
// already taken, so a seat used twice in a draft still pairs up). Returns a Map from `to`'s card
// to `from`'s, and `from`'s cards with no partner.
function pairSeats(from, to) {
  const pairs = new Map(), missing = [];
  for (const p of from) {
    if (p.type !== 'player') continue;
    const m = to.find(o => o.type === 'player' && !pairs.has(o) && o.seat === p.seat);
    if (m) pairs.set(m, p); else missing.push(p);
  }
  return { pairs, missing };
}

// `list` with each seat's details taken from the same seat in `source`.
function adoptSeatDetails(list, source) {
  if (!source) return list;
  const { pairs } = pairSeats(source, list);
  return list.map(c => pairs.has(c) ? { ...c, ...seatDetails(pairs.get(c)) } : c);
}

// Brings the other device's version in line with the seats on the one being edited: same seat
// details, a card added for each new seat and removed for each seat that's gone. Its layout
// (and the star, shapes and images) is left alone.
function syncSeats() {
  const cur = S.layouts[S.device], od = otherDeviceKey(), other = S.layouts[od];
  if (!cur || !other) return;
  const { pairs, missing } = pairSeats(cur, other);
  let next = other.filter(o => o.type !== 'player' || pairs.has(o)).map(o => {
    const p = pairs.get(o);
    if (!p || SEAT_DETAILS.every(k => (o[k] ?? null) === (p[k] ?? null))) return o;
    return { ...o, ...seatDetails(p) };
  });
  if (missing.length) {
    const D = DEVICES[od];
    const added = missing.map(p => keepInSafe(mkPlayer(p.seat, seatDetails(p), D), D));
    const starAt = next.findIndex(c => c.type === 'star');
    next = starAt < 0 ? [...next, ...added] : [...next.slice(0, starAt), ...added, ...next.slice(starAt)];
  }
  const changed = next.length !== other.length || next.some((c, i) => c !== other[i]);
  if (changed) S.layouts[od] = next;
  // Past a phone's seats, the iPhone version goes (Save then clears it on the server too).
  if (!phoneAllowed()) S.layouts.iphone = null;
}

// A seat renumbered on the card being edited is renumbered on the other device too, so its
// card there keeps its place rather than being swapped for a new one.
function renumberSeatOnOtherDevice(card, seat) {
  const other = S.layouts[otherDeviceKey()];
  if (!other) return;
  const nth = S.components.filter(c => c.type === 'player' && c.seat === card.seat).indexOf(card);
  const match = other.filter(c => c.type === 'player' && c.seat === card.seat)[nth];
  if (match) S.layouts[otherDeviceKey()] = other.map(c => c === match ? { ...c, seat } : c);
}

// ── Templates ──────────────────────────────────────────────────
// iPad templates
const IPAD = DEVICES.ipad;
const ipadP = (seat, o) => mkPlayer(seat, o, IPAD);
const TEMPLATES = {
  blank:             { playerCount:0, build:()=>[mkStar({},IPAD)] },
  two_player_duel:   { playerCount:2, build:()=>[ipadP(1,{cx:590,cy:628,w:940,h:300,rot:0}),ipadP(2,{cx:590,cy:192,w:940,h:300,rot:180}),mkStar({},IPAD)] },
  three_player_wedge:{ playerCount:3, build:()=>[ipadP(1,{cx:590,cy:628,w:940,h:300,rot:0}),ipadP(2,{cx:300,cy:200,w:520,h:300,rot:180}),ipadP(3,{cx:880,cy:200,w:520,h:300,rot:180}),mkStar({},IPAD)] },
  four_corner_ffa:   { playerCount:4, build:()=>[ipadP(1,{cx:300,cy:612,w:520,h:346,rot:0}),ipadP(2,{cx:880,cy:612,w:520,h:346,rot:0}),ipadP(3,{cx:300,cy:208,w:520,h:346,rot:180}),ipadP(4,{cx:880,cy:208,w:520,h:346,rot:180}),mkStar({},IPAD)] },
  two_team_four:     { playerCount:4, build:()=>[ipadP(1,{cx:190,cy:205,w:360,h:320,rot:90,team:'A',color:'U'}),ipadP(2,{cx:190,cy:615,w:360,h:320,rot:90,team:'A',color:'U'}),ipadP(3,{cx:990,cy:205,w:360,h:320,rot:270,team:'B',color:'R'}),ipadP(4,{cx:990,cy:615,w:360,h:320,rot:270,team:'B',color:'R'}),mkStar({},IPAD)] },
  five_player_ffa:   { playerCount:5, build:()=>[ipadP(1,{cx:300,cy:635,w:520,h:300,rot:0}),ipadP(2,{cx:880,cy:635,w:520,h:300,rot:0}),ipadP(3,{cx:197,cy:185,w:360,h:300,rot:180}),ipadP(4,{cx:590,cy:185,w:360,h:300,rot:180}),ipadP(5,{cx:983,cy:185,w:360,h:300,rot:180}),mkStar({},IPAD)] },
  // Seat 6 would default to Colorless, which has no land art on the tablet.
  six_player_ffa:    { playerCount:6, build:()=>[ipadP(1,{cx:197,cy:635,w:360,h:300,rot:0}),ipadP(2,{cx:590,cy:635,w:360,h:300,rot:0}),ipadP(3,{cx:983,cy:635,w:360,h:300,rot:0}),ipadP(4,{cx:197,cy:185,w:360,h:300,rot:180}),ipadP(5,{cx:590,cy:185,w:360,h:300,rot:180}),ipadP(6,{cx:983,cy:185,w:360,h:300,rot:180,color:'W'}),mkStar({},IPAD)] },
};

// A phone plays up to 4 players, so a layout with more seats has no iPhone
// version. Bigger games are left to syncing several devices as one game (Upkeep Tududi 473).
const PHONE_MAX_SEATS = 4;
const seatCount = list => (list || []).filter(c => c.type === 'player').length;
const phoneAllowed = () => seatCount(S.layouts.ipad) <= PHONE_MAX_SEATS;

// iPhone templates, built for the layout's seats. Cards stay inside the safe area
// (x 62–812, y 0–382) with a 4 pt margin: rows along the top and bottom edges facing each other,
// the extra player of an odd count on top as on the iPad, and a 4-player 2-team layout on the
// short ends. Rows are 184 pt tall, so two of them fill the height. The migration
// 2026-12-06_stock_layout_phone_versions.sql writes these same arrangements into the stock
// layouts, so a change here needs a new migration to match.
const PHONE = DEVICES.iphone;
const PHONE_BOX = { l: 66, r: 808, t: 4, b: 378 }, PHONE_GAP = 6, PHONE_ROW_H = 184;
const PHONE_TOP_CY = PHONE_BOX.t + PHONE_ROW_H/2, PHONE_BOTTOM_CY = PHONE_BOX.b - PHONE_ROW_H/2;
function phoneRow(seats, cy, rot) {
  const n = seats.length, span = PHONE_BOX.r - PHONE_BOX.l;
  const w = Math.floor((span - PHONE_GAP*(n-1)) / n);
  const start = (PHONE_BOX.l + PHONE_BOX.r)/2 - (n*w + PHONE_GAP*(n-1))/2;
  return seats.map((seat, i) => mkPlayer(seat, { cx: Math.round(start + w/2 + i*(w+PHONE_GAP)), cy, w, h: PHONE_ROW_H, rot }, PHONE));
}
function phoneTemplate(players) {
  const star = mkStar({}, PHONE);
  if (!players.length) return [star];
  const teams = [...new Set(players.map(p => p.team).filter(Boolean))];
  const onEnds = players.every(p => p.rot === 90 || p.rot === 270);
  if (players.length === 4 && teams.length === 2 && players.filter(p => p.team === teams[0]).length === 2 && onEnds) {
    // 2-team with the teams on the iPad's short ends: each team on one short end, its two players
    // one above the other. Teams along the long sides get the rows below, as on the iPad.
    const W = 300, side = (team, cx, rot) => players.filter(p => p.team === team).sort((a,b) => a.seat - b.seat)
      .map((p, i) => mkPlayer(p.seat, { cx, cy: i ? PHONE_BOTTOM_CY : PHONE_TOP_CY, w: PHONE_ROW_H, h: W, rot }, PHONE));
    const sorted = [...teams].sort();
    return [...side(sorted[0], PHONE_BOX.l + W/2, 90), ...side(sorted[1], PHONE_BOX.r - W/2, 270), star];
  }
  const seats = players.map(p => p.seat).sort((a,b) => a - b);
  const bottom = seats.length < 2 ? seats.length : Math.floor(seats.length/2);
  return [...phoneRow(seats.slice(0, bottom), PHONE_BOTTOM_CY, 0), ...phoneRow(seats.slice(bottom), PHONE_TOP_CY, 180), star];
}
// The iPhone version for an iPad version: the template for its seats, with its seat details.
// None for a layout with more seats than a phone plays.
const phoneLayoutFor = ipad => seatCount(ipad) > PHONE_MAX_SEATS ? null
  : adoptSeatDetails(phoneTemplate(ipad.filter(c => c.type === 'player')), ipad);

// ── Persistence ────────────────────────────────────────────────
function saveWork() {
  try {
    localStorage.setItem(LS_WORK, JSON.stringify({name:S.name,templateKey:S.templateKey,playerCount:S.playerCount,defaultStartingLife:S.defaultStartingLife,device:S.device,ipad:S.layouts.ipad,iphone:S.layouts.iphone}));
    localStorage.removeItem(LS_WORK_V1);
  } catch(e){}
}
function loadWork() {
  try {
    const r = localStorage.getItem(LS_WORK);
    if (r) return JSON.parse(r);
    const v1 = localStorage.getItem(LS_WORK_V1);
    if (!v1) return null;
    const old = JSON.parse(v1);
    return { ...old, device: 'ipad', ipad: old.components, iphone: null };
  } catch(e){ return null; }
}
function loadSaved() { try { const r=localStorage.getItem(LS_SAVED); return r?JSON.parse(r):[]; } catch(e){ return []; } }
function persistSaved() { try { localStorage.setItem(LS_SAVED, JSON.stringify(savedLayouts)); } catch(e){} }

// ── Scale ──────────────────────────────────────────────────────
function getScale() {
  const wrap = document.getElementById('lb-canvas-wrap');
  if (!wrap) return .5;
  const r = wrap.getBoundingClientRect();
  const bezel = S.showBezel ? 22 : 6;
  const aw = r.width - bezel*2 - 24, ah = r.height - bezel*2 - 24;
  return Math.max(.1, Math.min(aw/CW, ah/CH));
}

// ── SVG icons ──────────────────────────────────────────────────
function svgPlayer(sm) {
  const s=sm?18:30;
  return `<svg width="${s}" height="${(s*.72).toFixed(0)}" viewBox="0 0 30 22" fill="none"><rect x="1" y="1" width="28" height="20" rx="3" stroke="currentColor" stroke-width="1.5"/><text x="15" y="15" text-anchor="middle" font-size="9" font-family="monospace" font-weight="700" fill="currentColor">40</text></svg>`;
}
function svgStar(sm) {
  const s=sm?18:28;
  return `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2l2.6 6.3L21 9l-5 4.2L17.6 20 12 16.4 6.4 20 8 13.2 3 9l6.4-.7z"/></svg>`;
}
function svgRect(sm) {
  const s=sm?18:26;
  return `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="currentColor"><rect x="4" y="6" width="16" height="12" rx="2"/></svg>`;
}
function svgEllipse(sm) {
  const s=sm?18:26;
  return `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="currentColor"><circle cx="12" cy="12" r="9"/></svg>`;
}
function svgLine(sm) {
  const s=sm?18:26;
  return `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><line x1="4" y1="12" x2="20" y2="12"/></svg>`;
}
function svgImage(sm) {
  const s=sm?18:26;
  return `<svg width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="M21 16l-5-5L6 21"/></svg>`;
}
function svgStarOutline(sz) {
  return `<svg width="${sz}" height="${sz}" viewBox="0 0 24 24" fill="none" stroke="rgba(243,236,221,0.9)" stroke-width="1.4" stroke-linejoin="round" stroke-linecap="round"><path d="M12 2.6l2.7 6.5 7 .5-5.4 4.5 1.8 6.8L12 17.7 5.9 21.4l1.8-6.8L2.3 9.6l7-.5z"/></svg>`;
}
function svgStarFilled(sz) {
  return `<svg width="${sz}" height="${sz}" viewBox="0 0 24 24" fill="#f3ecdd" stroke="#f3ecdd" stroke-width="1"><path d="M12 2.6l2.7 6.5 7 .5-5.4 4.5 1.8 6.8L12 17.7 5.9 21.4l1.8-6.8L2.3 9.6l7-.5z"/></svg>`;
}

// Align/distribute icons
function svgAlignL()  { return `<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor"><rect x="1" y="2" width="1.5" height="12" rx=".5"/><rect x="3.5" y="4" width="8" height="3" rx="1"/><rect x="3.5" y="9" width="11" height="3" rx="1"/></svg>`; }
function svgAlignCH() { return `<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor"><rect x="7.25" y="1" width="1.5" height="14" rx=".5"/><rect x="2" y="4" width="12" height="3" rx="1"/><rect x="4" y="9" width="8" height="3" rx="1"/></svg>`; }
function svgAlignR()  { return `<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor"><rect x="13.5" y="2" width="1.5" height="12" rx=".5"/><rect x="4.5" y="4" width="9" height="3" rx="1"/><rect x="1.5" y="9" width="12" height="3" rx="1"/></svg>`; }
function svgAlignT()  { return `<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor"><rect x="2" y="1" width="12" height="1.5" rx=".5"/><rect x="4" y="3.5" width="3" height="8" rx="1"/><rect x="9" y="3.5" width="3" height="11" rx="1"/></svg>`; }
function svgAlignCV() { return `<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor"><rect x="1" y="7.25" width="14" height="1.5" rx=".5"/><rect x="4" y="2" width="3" height="12" rx="1"/><rect x="9" y="4" width="3" height="8" rx="1"/></svg>`; }
function svgAlignB()  { return `<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor"><rect x="2" y="13.5" width="12" height="1.5" rx=".5"/><rect x="4" y="4.5" width="3" height="9" rx="1"/><rect x="9" y="1.5" width="3" height="12" rx="1"/></svg>`; }
function svgDistH()   { return `<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor"><rect x="1" y="2" width="1.5" height="12" rx=".5"/><rect x="13.5" y="2" width="1.5" height="12" rx=".5"/><rect x="5" y="5" width="6" height="6" rx="1"/></svg>`; }
function svgDistV()   { return `<svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor"><rect x="2" y="1" width="12" height="1.5" rx=".5"/><rect x="2" y="13.5" width="12" height="1.5" rx=".5"/><rect x="5" y="5" width="6" height="6" rx="1"/></svg>`; }

function compIcon(c, sm) {
  if (c.type==='star') return svgStar(sm);
  if (c.type==='shape') { if(c.shape==='ellipse')return svgEllipse(sm); if(c.shape==='line')return svgLine(sm); return svgRect(sm); }
  if (c.type==='image') return svgImage(sm);
  return svgPlayer(sm);
}
function compName(c) {
  if (c.type==='star') return 'Star Menu';
  if (c.type==='shape') { return c.shape==='ellipse'?'Ellipse':c.shape==='line'?'Divider':'Rectangle'; }
  if (c.type==='image') return c.label||'Image';
  return c.name;
}

// ── Component HTML visuals ────────────────────────────────────
function hsl(h,s,l,a) { return a!=null?`hsl(${h} ${s}% ${l}% / ${a})`:`hsl(${h} ${s}% ${l}%)`; }
const cl = (v,lo,hi) => Math.max(lo,Math.min(hi,v));

function playerCardHTML(c) {
  const mc=mtgColor(c.color), h=mc.h, w=c.w, ht=c.h, S2=Math.min(w,ht);
  const hh=(s,l,a)=>hsl(h,cl(s*mc.sat,0,100),cl(l*mc.light,0,100),a);
  const lifeFs=cl(ht*.5,36,210), opFs=cl(S2*.2,22,76), pad=cl(S2*.06,10,30), badge=cl(S2*.13,18,40);
  const stroke=cl(S2*.012,1.5,5);
  const badgeHTML = `<span style="width:${badge}px;height:${badge}px;border-radius:50%;flex-shrink:0;background:radial-gradient(circle at 35% 30%,${hh(70,62)},${hh(60,32)});border:1.5px solid rgba(255,255,255,.4);display:flex;align-items:center;justify-content:center;font-family:'Cinzel',serif;font-weight:700;color:#fff;font-size:${(badge*.52).toFixed(1)}px;text-shadow:0 1px 2px rgba(0,0,0,.6);">${c.seat}</span>${c.team?`<span style="font-family:'Inter',sans-serif;font-size:${(badge*.42).toFixed(1)}px;font-weight:700;letter-spacing:.08em;color:rgba(255,255,255,.7);text-shadow:0 1px 3px rgba(0,0,0,.7);">${c.team}</span>`:''}`;
  return `<div style="position:absolute;inset:0;overflow:hidden;border-radius:${cl(S2*.05,8,18)}px;border:1px solid rgba(0,0,0,.55);background:radial-gradient(120% 80% at 50% 115%,${hh(58,32)},transparent 70%),radial-gradient(90% 60% at 50% -10%,${hh(45,40,.7)},transparent 60%),linear-gradient(165deg,${hh(48,34)},${hh(44,16)} 58%,${hh(40,9)});box-shadow:inset 0 0 60px rgba(0,0,0,.45);">
  <div style="position:absolute;inset:0;background:repeating-linear-gradient(115deg,rgba(255,255,255,.025) 0 2px,transparent 2px 9px);"></div>
  <div style="position:absolute;inset:0;background:linear-gradient(180deg,rgba(255,255,255,.10),transparent 30%,rgba(0,0,0,.35));"></div>
  <div style="position:absolute;top:${pad*.7}px;left:${pad*.7}px;display:flex;align-items:center;gap:${badge*.32}px;opacity:.92;">${badgeHTML}</div>
  <span style="position:absolute;left:${pad}px;top:50%;transform:translateY(-50%);font-family:'Inter',sans-serif;font-weight:400;font-size:${opFs}px;line-height:1;color:rgba(255,255,255,.85);text-shadow:0 2px 6px rgba(0,0,0,.6);">&#8722;</span>
  <span style="position:absolute;right:${pad}px;top:50%;transform:translateY(-50%);font-family:'Inter',sans-serif;font-weight:400;font-size:${opFs}px;line-height:1;color:rgba(255,255,255,.85);text-shadow:0 2px 6px rgba(0,0,0,.6);">+</span>
  <div style="position:absolute;inset:0;display:flex;align-items:center;justify-content:center;">
    <span style="font-family:'Inter',sans-serif;font-weight:800;font-size:${lifeFs}px;line-height:1;letter-spacing:-.04em;color:rgba(255,255,255,.82);-webkit-text-stroke:${stroke}px rgba(0,0,0,.4);text-shadow:0 3px 16px rgba(0,0,0,.45);">${c.startingLife ?? S.defaultStartingLife}</span>
  </div>
</div>`;
}

function goldRingStyle(S2) {
  return `border-radius:50%;background:radial-gradient(circle at 50% 38%,#16121f,#050308 75%);box-shadow:0 0 0 ${cl(S2*.018,2,4)}px #d4af37,0 0 0 ${cl(S2*.045,4,8)}px #0b0916,0 0 0 ${cl(S2*.06,5,11)}px rgba(212,175,55,.65),0 6px 26px rgba(0,0,0,.6),0 0 30px rgba(212,175,55,.35);`;
}

function starMenuHTML(c) {
  const S2=Math.min(c.w,c.h), exp=c.preview==='expanded', D=S2*(exp?.96:.74);
  const cx2=c.w/2, cy2=c.h/2;
  if (!exp) {
    const starSz=D*.42, cFs=cl(D*.15,11,30), R=D*.3;
    const diags=[-45,-135,45,135].map(deg=>{
      const r=deg*Math.PI/180;
      return `<span style="position:absolute;left:50%;top:50%;transform:translate(calc(-50% + ${(Math.cos(r)*R).toFixed(1)}px),calc(-50% + ${(Math.sin(r)*R).toFixed(1)}px));font-family:'JetBrains Mono',monospace;font-weight:700;font-size:${cFs.toFixed(1)}px;color:rgba(232,224,212,.85);">0</span>`;
    }).join('');
    return `<div style="position:absolute;left:${cx2}px;top:${cy2}px;width:${D}px;height:${D}px;transform:translate(-50%,-50%);${goldRingStyle(S2)}">
  <div style="position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);">${svgStarOutline(starSz)}</div>
  ${diags}
</div>`;
  }
  const starSz=D*.2, R=D*.32, icoFs=cl(D*.1,14,34), lblFs=cl(D*.045,8,15);
  const ACTS=[{g:'&#9858;',l:'Roll D20',a:-90},{g:'&#8635;',l:'Restart',a:0},{g:'&#9208;',l:'Pause',a:90},{g:'&#9881;',l:'Settings',a:180}];
  const acts=ACTS.map(s=>{
    const r=s.a*Math.PI/180, x=Math.cos(r)*R, y=Math.sin(r)*R;
    return `<div style="position:absolute;left:50%;top:50%;transform:translate(calc(-50% + ${x.toFixed(1)}px),calc(-50% + ${y.toFixed(1)}px));display:flex;flex-direction:column;align-items:center;gap:${(lblFs*.25).toFixed(1)}px;">
  <span style="color:#e8e0d4;font-size:${icoFs.toFixed(1)}px;line-height:1;">${s.g}</span>
  <span style="color:rgba(232,224,212,.7);font-size:${lblFs.toFixed(1)}px;font-weight:600;font-family:'Inter',sans-serif;white-space:nowrap;">${s.l}</span>
</div>`;
  }).join('');
  return `<div style="position:absolute;left:${cx2}px;top:${cy2}px;width:${D}px;height:${D}px;transform:translate(-50%,-50%);${goldRingStyle(S2)}">
  <div style="position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);">${svgStarFilled(starSz)}</div>
  ${acts}
</div>`;
}

function shapeHTML(c) {
  const br = c.shape==='ellipse'?'50%':c.shape==='line'?'99px':`${cl(c.radius??16,0,Math.min(c.w,c.h)/2)}px`;
  return `<div style="position:absolute;inset:0;background:${c.fill};opacity:${c.opacity??0.18};border-radius:${br};border:${c.stroke?`2px solid ${c.strokeColor||'#d4af37'}`:'none'};"></div>`;
}

function imageHTML(c) {
  if (c.src) {
    return `<div style="position:absolute;inset:0;overflow:hidden;border-radius:10px;"><img src="${escH(c.src)}" alt="${escH(c.label||'image')}" style="width:100%;height:100%;object-fit:${c.fit||'contain'};display:block;"></div>`;
  }
  const S2=Math.min(c.w,c.h), icoSz=cl(S2*.3,28,70), titleFs=cl(S2*.085,11,22), hintFs=cl(S2*.05,9,13), gap=cl(S2*.06,6,14);
  return `<div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:${gap}px;border-radius:10px;border:1.5px dashed rgba(212,175,55,.45);background:rgba(212,175,55,.05);color:rgba(212,175,55,.8);">
  <svg width="${icoSz}" height="${icoSz}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.6"/><path d="M21 16l-5-5L7 20"/></svg>
  <span style="font-family:'Cinzel',serif;font-weight:700;font-size:${titleFs}px;">${escH(c.label||'Logo')}</span>
  <span style="font-family:'Inter',sans-serif;font-size:${hintFs}px;color:rgba(232,224,212,.45);">Add image in panel</span>
</div>`;
}

function compHTML(c) {
  if (c.type==='player') return playerCardHTML(c);
  if (c.type==='star')   return starMenuHTML(c);
  if (c.type==='shape')  return shapeHTML(c);
  return imageHTML(c);
}

// ── DOM refs ───────────────────────────────────────────────────
const $ = id => document.getElementById(id);

// ── Scale & layout ─────────────────────────────────────────────
// The iPhone 17's screen corners are about 55 pt round; the iPad's are drawn as before.
const PHONE_CORNER = 55;

function applyShell() {
  const scale = getScale();
  const bezel = S.showBezel ? 22 : 6;
  const sw = CW*scale, sh = CH*scale;
  const bezelEl = $('lb-bezel'), screen = $('lb-screen'), stage = $('lb-stage');
  const phone = DEV.key === 'iphone';
  bezelEl.className = S.showBezel ? 'with-bezel' : 'no-bezel';
  // The iPad's camera sits in the bezel; the iPhone's Dynamic Island is drawn on its screen.
  $('lb-camera').style.display = S.showBezel && !phone ? '' : 'none';
  bezelEl.style.borderRadius = phone && S.showBezel ? (PHONE_CORNER*scale + bezel) + 'px' : '';
  screen.style.borderRadius = phone ? (PHONE_CORNER*scale) + 'px' : '';
  screen.style.width  = sw + 'px';
  screen.style.height = sh + 'px';
  stage.style.width  = CW + 'px';
  stage.style.height = CH + 'px';
  stage.style.transform = `scale(${scale})`;
  if (S.showGrid) {
    const g = S.gridSize * scale;
    stage.style.backgroundImage = `linear-gradient(rgba(255,215,0,.12) 1px,transparent 1px),linear-gradient(90deg,rgba(255,215,0,.12) 1px,transparent 1px)`;
    stage.style.backgroundSize  = `${g}px ${g}px,${g}px ${g}px`;
  } else {
    stage.style.backgroundImage = 'none';
  }
}

// ── Device switch ──────────────────────────────────────────────
function setDevice(key) {
  S.device = key;
  DEV = DEVICES[key]; CW = DEV.w; CH = DEV.h;
  const R = safeRect();
  // Snap to the edges, the centre lines and, on the iPhone, the safe area's edges.
  SNAP_X = [...new Set([0, R.l, CW/2, R.r, CW])];
  SNAP_Y = [...new Set([0, R.t, CH/2, R.b, CH])];
  S.selectedIds = [];
  renderDeviceChrome();
}

// What sits on the device's screen but isn't part of the layout: the iPhone's kept-clear bands,
// its Dynamic Island (drawn at the left end) and its home indicator.
function renderDeviceChrome() {
  const stage = $('lb-stage');
  stage.querySelectorAll('.lb-band,.lb-island,.lb-homebar').forEach(el => el.remove());
  const box = (cls, l, t, w, h) => { const d = document.createElement('div'); d.className = cls; d.style.cssText = `left:${l}px;top:${t}px;width:${w}px;height:${h}px;`; stage.appendChild(d); };
  if (DEV.safe) {
    const s = DEV.safe;
    if (s.l) box('lb-band', 0, 0, s.l, CH);
    if (s.r) box('lb-band', CW - s.r, 0, s.r, CH);
    if (s.t) box('lb-band', s.l, 0, CW - s.l - s.r, s.t);
    if (s.b) box('lb-band', s.l, CH - s.b, CW - s.l - s.r, s.b);
    box('lb-island', 11, CH/2 - 63, 37, 126);
    box('lb-homebar', CW/2 - 67, CH - 13, 134, 5);
  }
  $('lb-device-seg').querySelectorAll('[data-device]').forEach(b => b.classList.toggle('on', b.dataset.device === S.device));
  $('lb-safe-hint').style.display = DEV.safe ? '' : 'none';
  renderDeviceStatus();
}

// The subtitle names the device being edited and says if its version hasn't been laid out yet.
// An empty iPhone version offers its template; nothing can be dragged onto it until then.
function renderDeviceStatus() {
  const empty = !hasLayout();
  $('lb-subtitle').innerHTML = `${DEV.label} &middot; ${CW} &times; ${CH}${DEV.key === 'iphone' ? ' &middot; landscape' : ''}${empty ? ' &middot; not laid out yet' : ''}`;
  $('lb-empty').classList.toggle('show', empty);
  if (empty) {
    const n = seatCount(S.layouts.ipad), allowed = phoneAllowed();
    $('lb-empty-title').textContent = allowed ? 'No iPhone layout yet' : 'iPad only';
    $('lb-empty-text').textContent = allowed
      ? `This layout has only been laid out for the iPad. Start from the ${n}-player template, then move the cards into place. Seats, names, colors and teams come from the iPad layout.`
      : `Phones play up to ${PHONE_MAX_SEATS} players, so this ${n}-player layout has no iPhone version. Games this size will be able to spread across several synced devices (planned).`;
    $('lb-empty-start').style.display = allowed ? '' : 'none';
  }
  // The star tile is also disabled once the star is placed (syncStarTile).
  document.querySelectorAll('[data-spawn]:not([data-spawn="star"])').forEach(t => t.classList.toggle('disabled', empty));
  // The phone takes no more player cards than it plays.
  if (S.device === 'iphone' && !empty && seatCount(S.layouts.iphone) >= PHONE_MAX_SEATS)
    $('tile-player').classList.add('disabled');
}

function startPhoneLayout() {
  if (!phoneAllowed()) return;
  S.layouts.iphone = phoneLayoutFor(S.layouts.ipad);
  render();
}

// ── Render canvas components ───────────────────────────────────
function renderComponents() {
  const stage = $('lb-stage');
  // Remove old component divs (keep crosshairs)
  stage.querySelectorAll('.lb-comp').forEach(el => el.remove());
  S.components.forEach((c, i) => {
    const b = aabb(c);
    const div = document.createElement('div');
    div.className = 'lb-comp' + (c.locked ? ' locked' : '');
    div.dataset.id = c.id;
    div.dataset.type = c.type;
    if (c.type==='shape') div.dataset.shape = c.shape;
    div.style.cssText = `left:${c.cx}px;top:${c.cy}px;width:${c.w}px;height:${c.h}px;transform:translate(-50%,-50%) rotate(${c.rot}deg);z-index:${i+1};cursor:${c.locked?'default':'move'};`;
    const inner = document.createElement('div');
    inner.className = 'lb-comp-inner';
    if (c.type==='star') inner.style.borderRadius='50%';
    else if (c.type==='shape'&&c.shape==='ellipse') inner.style.borderRadius='50%';
    else inner.style.borderRadius='14px';
    inner.innerHTML = compHTML(c);
    div.appendChild(inner);
    if (isSmallCard(c)) {
      const warn = document.createElement('div');
      warn.className = 'lb-small-card';
      warn.innerHTML = `<span class="lb-small-tag">Under ${CARD_MIN_W} &times; ${CARD_MIN_H}</span>`;
      div.appendChild(warn);
    }
    stage.appendChild(div);
  });
}

// ── Selection overlay ──────────────────────────────────────────
function renderOverlay() {
  const ov = $('lb-sel-ov');
  ov.querySelectorAll('.lb-handle').forEach(h=>h.remove());
  const selected = S.components.filter(c => isSel(c.id));
  if (!selected.length) { ov.style.display='none'; return; }
  const scale = getScale();

  if (selected.length === 1) {
    const c = selected[0], b = aabb(c);
    ov.style.display = 'block'; // '' would fall back to the stylesheet's display:none
    ov.style.left   = (b.left  * scale) + 'px';
    ov.style.top    = (b.top   * scale) + 'px';
    ov.style.width  = (b.width * scale) + 'px';
    ov.style.height = (b.height* scale) + 'px';
    const border = $('lb-sel-border');
    border.className = c.locked ? 'lb-sel-dashed' : 'lb-sel-solid';
    const badge = $('lb-sel-badge');
    badge.className = c.locked ? 'locked' : '';
    const nm = c.type==='star'?'STAR MENU':c.type==='shape'?'SHAPE':c.type==='image'?(c.label||'IMAGE').toUpperCase():c.name;
    badge.textContent = (c.locked?'🔒 ':'')+nm+' · '+c.rot+'°';
    if (!c.locked) {
      HANDLES.forEach(([dir,fx,fy]) => {
        const h = document.createElement('div');
        h.className='lb-handle'; h.dataset.dir=dir;
        h.style.left=(fx*100)+'%'; h.style.top=(fy*100)+'%';
        h.style.cursor=resizeCursor(dir);
        ov.appendChild(h);
      });
    }
  } else {
    const boxes = selected.map(c => aabb(c));
    const left   = Math.min(...boxes.map(b => b.left));
    const top    = Math.min(...boxes.map(b => b.top));
    const right  = Math.max(...boxes.map(b => b.left + b.width));
    const bottom = Math.max(...boxes.map(b => b.top  + b.height));
    ov.style.display = 'block';
    ov.style.left   = (left            * scale) + 'px';
    ov.style.top    = (top             * scale) + 'px';
    ov.style.width  = ((right - left)  * scale) + 'px';
    ov.style.height = ((bottom - top)  * scale) + 'px';
    $('lb-sel-border').className = 'lb-sel-dashed';
    const badge = $('lb-sel-badge');
    badge.className = '';
    badge.textContent = `${selected.length} items`;
  }
}

function resizeCursor(dir) {
  return ({n:'ns',s:'ns',e:'ew',w:'ew',ne:'nesw',sw:'nesw',nw:'nwse',se:'nwse'}[dir])+'-resize';
}

// ── Layers ─────────────────────────────────────────────────────
function renderLayers() {
  const list = $('lb-layers');
  if (S.components.length===0) { list.innerHTML='<div style="font-size:12px;color:var(--text-subtle);padding:12px 0;text-align:center;">Canvas is empty</div>'; return; }
  const rows = [...S.components].reverse(); // front first
  list.innerHTML = rows.map((c,di)=>{
    const sel = isSel(c.id);
    return `<div class="lb-layer-wrap" data-dispidx="${di}" data-id="${c.id}">
  <div class="lb-layer-row${sel?' sel':''}${c.locked?' locked':''}" data-id="${c.id}">
    <span class="lb-grip" data-grip="${c.id}" title="Drag to reorder">&#10783;</span>
    <span class="lb-layer-icon" style="color:${c.locked?'var(--text-subtle)':'var(--gold)'};">${compIcon(c,true)}</span>
    <span class="lb-layer-name${sel?' sel':''}">${escH(compName(c))}</span>
    <button class="lb-layer-btn" title="${c.locked?'Unlock':'Lock'}" data-on-click="toggleLock" data-args='["${c.id}"]' data-stop-propagation style="color:${c.locked?'var(--gold)':'var(--text-subtle)'};">${c.locked?'🔒':'🔓'}</button>
    <button class="lb-layer-btn" title="Delete" data-on-click="deleteComp" data-args='["${c.id}"]' data-stop-propagation style="color:var(--text-subtle);">&#x2715;</button>
  </div>
</div>`;
  }).join('');
  // click to select
  list.querySelectorAll('.lb-layer-row').forEach(row=>{
    row.addEventListener('click', e=>{
      // The lock and delete buttons run from document (actions.js), so this sees their click first.
      if (e.target.closest('.lb-layer-btn')) return;
      const id=row.dataset.id, c=S.components.find(x=>x.id===id);
      if (!c) return;
      if (e.shiftKey) {
        S.selectedIds = isSel(id) ? S.selectedIds.filter(x=>x!==id) : [...S.selectedIds, id];
      } else {
        S.selectedIds = [id];
      }
      render();
    });
  });
  // drag to reorder
  setupLayerDrag();
}

// ── Layer drag-reorder ─────────────────────────────────────────
function setupLayerDrag() {
  const list = $('lb-layers');
  let dragId=null, dragRef={};
  list.querySelectorAll('[data-grip]').forEach(grip=>{
    grip.addEventListener('pointerdown', e=>{
      e.preventDefault(); e.stopPropagation();
      dragId=e.currentTarget.dataset.grip;
      dragRef={};
      const onMove=ev=>{
        const wrapEls=[...list.querySelectorAll('.lb-layer-wrap')];
        let overDisp=wrapEls.length-1;
        for(let k=0;k<wrapEls.length;k++){
          const r=wrapEls[k].getBoundingClientRect();
          if(ev.clientY<r.top+r.height/2){overDisp=k;break;}
        }
        wrapEls.forEach((w,i)=>w.classList.toggle('drop-above',i===overDisp&&dragId!==w.dataset.id));
        dragRef.overDisp=overDisp;
        // dim dragged
        list.querySelectorAll('.lb-layer-row').forEach(r=>r.classList.toggle('dragging',r.dataset.id===dragId));
      };
      const onUp=()=>{
        window.removeEventListener('pointermove',onMove);
        window.removeEventListener('pointerup',onUp);
        list.querySelectorAll('.lb-layer-wrap').forEach(w=>w.classList.remove('drop-above'));
        list.querySelectorAll('.lb-layer-row').forEach(r=>r.classList.remove('dragging'));
        if(dragRef.overDisp!=null){
          const toArr=S.components.length-1-dragRef.overDisp;
          reorderComp(dragId, toArr);
        }
        dragId=null;
      };
      window.addEventListener('pointermove',onMove);
      window.addEventListener('pointerup',onUp);
    });
  });
}

// ── Inspector ──────────────────────────────────────────────────
function renderMultiInspector() {
  const n = S.selectedIds.length;
  $('lb-inspector').innerHTML = `
<div class="lb-plbl" style="margin-bottom:4px;">${n} Items Selected</div>
<div class="lb-hint" style="margin-bottom:16px;">Shift-click to add or remove items from the selection.</div>
<div class="lb-subh" style="margin-bottom:10px;">Align</div>
<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:6px;margin-bottom:16px;">
  <button class="lb-btn lb-btn-secondary" data-on-click="alignSelected" data-args='["left"]'   title="Align left edges"         style="padding:8px 0;">${svgAlignL()}</button>
  <button class="lb-btn lb-btn-secondary" data-on-click="alignSelected" data-args='["cx"]'     title="Center horizontally"      style="padding:8px 0;">${svgAlignCH()}</button>
  <button class="lb-btn lb-btn-secondary" data-on-click="alignSelected" data-args='["right"]'  title="Align right edges"        style="padding:8px 0;">${svgAlignR()}</button>
  <button class="lb-btn lb-btn-secondary" data-on-click="alignSelected" data-args='["top"]'    title="Align top edges"          style="padding:8px 0;">${svgAlignT()}</button>
  <button class="lb-btn lb-btn-secondary" data-on-click="alignSelected" data-args='["cy"]'     title="Center vertically"        style="padding:8px 0;">${svgAlignCV()}</button>
  <button class="lb-btn lb-btn-secondary" data-on-click="alignSelected" data-args='["bottom"]' title="Align bottom edges"       style="padding:8px 0;">${svgAlignB()}</button>
</div>
<div class="lb-subh" style="margin-bottom:10px;">Distribute</div>
<div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-bottom:20px;">
  <button class="lb-btn lb-btn-secondary" data-on-click="alignSelected" data-args='["dist-h"]' title="Distribute horizontally" style="gap:6px;">${svgDistH()} H-Space</button>
  <button class="lb-btn lb-btn-secondary" data-on-click="alignSelected" data-args='["dist-v"]' title="Distribute vertically"   style="gap:6px;">${svgDistV()} V-Space</button>
</div>
<button class="lb-btn lb-btn-danger" style="width:100%;padding:9px 0;" data-on-click="deleteSelected">Delete ${n} Items</button>`;
}

function renderInspector() {
  const insp=$('lb-inspector');
  if (S.selectedIds.length > 1) { renderMultiInspector(); return; }
  const c=S.components.find(x=>x.id===primarySel());
  if(!c){insp.innerHTML='<div class="lb-insp-empty">Select a component on the<br>screen to edit its properties</div>';return;}
  const b=aabb(c);
  const toDispX=v=>S.unit==='pct'?+(v/CW*100).toFixed(1):Math.round(v);
  const toDispY=v=>S.unit==='pct'?+(v/CH*100).toFixed(1):Math.round(v);
  const toDx=v=>S.unit==='pct'?v/100*CW:v;
  const toDy=v=>S.unit==='pct'?v/100*CH:v;
  const uLabel=S.unit==='pct'?'%':'';

  let html=`<div class="lb-insp-header">
  <div class="lb-plbl" style="margin-bottom:0;">${escH(compName(c))}</div>
  <div class="lb-icon-btn-row">
    <button class="lb-icon-btn" title="${c.locked?'Unlock':'Lock'}" data-on-click="toggleLockInInspector" data-args='["${c.id}"]'>${c.locked?'🔒':'🔓'}</button>
    <button class="lb-icon-btn" title="Duplicate" data-on-click="duplicateComp" data-args='["${c.id}"]'>&#10697;</button>
    <button class="lb-icon-btn danger" title="Delete" data-on-click="deleteComp" data-args='["${c.id}"]'>&#128465;</button>
  </div>
</div>`;
  if (c.locked) html += `<div style="font-size:11px;color:var(--text-muted);text-align:center;padding:4px 0 10px;letter-spacing:.04em;">LOCKED — unlock to edit</div>`;
  const fieldWrapOpen  = c.locked ? `<div style="opacity:.4;pointer-events:none;user-select:none;">` : ``;
  const fieldWrapClose = c.locked ? `</div>` : ``;

  // Type-specific fields (wrapped in grayed-out div when locked)
  html += fieldWrapOpen;
  if(c.type==='player'){
    html+=`<div class="lb-field"><div class="lb-field-lbl">NAME</div>
  <input class="lb-input" id="f-name" value="${escH(c.name)}"></div>
<div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;">
  <div class="lb-field"><div class="lb-field-lbl">SEAT</div>
    <select class="lb-input lb-select" id="f-seat">${Array.from({length:Math.max(S.playerCount,c.seat)},(_,i)=>`<option value="${i+1}"${c.seat===i+1?' selected':''}>Seat ${i+1}</option>`).join('')}</select>
  </div>
  <div class="lb-field"><div class="lb-field-lbl">TEAM</div>
    <select class="lb-input lb-select" id="f-team">
      <option value=""${!c.team?' selected':''}>None</option>
      <option value="A"${c.team==='A'?' selected':''}>Team A</option>
      <option value="B"${c.team==='B'?' selected':''}>Team B</option>
      <option value="C"${c.team==='C'?' selected':''}>Team C</option>
    </select>
  </div>
</div>
<div class="lb-field"><div class="lb-field-lbl">STARTING LIFE</div>
  <input type="number" class="lb-input lb-numfield" id="f-starting-life" placeholder="${S.defaultStartingLife} (default)" value="${c.startingLife ?? ''}" min="1">
  <div class="lb-hint" style="margin-top:0;">Leave blank to inherit the layout default. Override for asymmetric formats (e.g. Archenemy).</div>
</div>
<div class="lb-field"><div class="lb-field-lbl">COLOR IDENTITY</div>
  <div class="lb-swatch-row">${MTG_COLORS.map(m=>`<div class="lb-hue-sw${c.color===m.key?' on':''}" data-color="${m.key}" style="background:radial-gradient(circle at 35% 30%,hsl(${m.h} ${cl(65*m.sat,0,100)}% ${cl(55*m.light,0,100)}%),hsl(${m.h} ${cl(60*m.sat,0,100)}% ${cl(32*m.light,0,100)}%));" title="${m.label}"></div>`).join('')}</div>
</div>
${S.layouts[otherDeviceKey()] ? `<div class="lb-hint" style="margin-top:0;">Seat, name, team, starting life and color are shared with the ${DEVICES[otherDeviceKey()].label} layout. Position, size and rotation are this device's own.</div>` : ''}
${isSmallCard(c) ? `<div class="lb-warn">This card is under ${CARD_MIN_W} &times; ${CARD_MIN_H}, the smallest the phone's compact player card is planned to fit. Its life total and buttons may not fit on the phone.</div>` : ''}`;
  }

  if(c.type==='star'){
    html+=`<div class="lb-field"><div class="lb-field-lbl">PREVIEW</div>
  <div class="lb-seg" style="margin-top:4px;">
    <button class="lb-seg-btn${c.preview==='collapsed'?' on':''}" data-prev="collapsed">Collapsed</button>
    <button class="lb-seg-btn${c.preview==='expanded'?' on':''}" data-prev="expanded">Expanded</button>
  </div>
  <div class="lb-hint">Collapsed is the resting puck. Expanded shows the radial menu.</div>
</div>`;
  }

  if(c.type==='shape'){
    html+=`<div class="lb-field"><div class="lb-field-lbl">SHAPE</div>
  <div class="lb-seg" style="margin-top:4px;">
    <button class="lb-seg-btn${c.shape==='rect'?' on':''}" data-shape="rect">Rect</button>
    <button class="lb-seg-btn${c.shape==='ellipse'?' on':''}" data-shape="ellipse">Ellipse</button>
    <button class="lb-seg-btn${c.shape==='line'?' on':''}" data-shape="line">Line</button>
  </div>
</div>
<div class="lb-field"><div class="lb-field-lbl">FILL</div>
  <div class="lb-swatch-row">${SHAPE_FILLS.map(col=>`<div class="lb-fill-sw${c.fill===col?' on':''}" data-fill="${col}" style="background:${col};" title="${col}"></div>`).join('')}</div>
</div>
<div class="lb-field"><div class="lb-field-lbl">OPACITY &middot; ${Math.round((c.opacity??0.18)*100)}%</div>
  <input type="range" class="lb-range" id="f-opacity" min="0" max="1" step="0.01" value="${c.opacity??0.18}" style="accent-color:var(--gold);">
</div>
${c.shape==='rect'?`<div class="lb-field"><div class="lb-field-lbl">CORNER RADIUS &middot; ${Math.round(c.radius??16)}px</div>
  <input type="range" class="lb-range" id="f-radius" min="0" max="80" step="1" value="${c.radius??16}" style="accent-color:var(--gold);">
</div>`:''}
${c.shape!=='line'?`<div style="margin-top:4px;">${togHTML('f-border',!!c.stroke,'Border')}</div>`:''}`;
  }

  if(c.type==='image'){
    html+=`<div class="lb-field"><div class="lb-field-lbl">LABEL</div>
  <input class="lb-input" id="f-img-label" value="${escH(c.label||'')}">
</div>
<div class="lb-field"><div class="lb-field-lbl">IMAGE</div>
  <div style="display:flex;gap:8px;margin-top:4px;">
    <button class="lb-btn lb-btn-secondary" data-on-click="pickImageFile" style="flex:1;">${c.src?'Replace…':'Upload image'}</button>
    ${c.src?`<button class="lb-btn lb-btn-danger" data-on-click="updateComp" data-args='["${c.id}", {"src": null}]'>Clear</button>`:''}
  </div>
  <input type="file" id="f-img-file" accept="image/*" style="display:none;">
</div>
<div class="lb-field"><div class="lb-field-lbl">IMAGE URL</div>
  <input class="lb-input" id="f-img-url" placeholder="https://…" value="${c.src&&!c.src.startsWith('data:')?escH(c.src):''}">
</div>
<div class="lb-field"><div class="lb-field-lbl">FIT</div>
  <div class="lb-seg" style="margin-top:4px;">
    <button class="lb-seg-btn${(c.fit||'contain')==='contain'?' on':''}" data-fit="contain">Contain</button>
    <button class="lb-seg-btn${c.fit==='cover'?' on':''}" data-fit="cover">Cover</button>
    <button class="lb-seg-btn${c.fit==='fill'?' on':''}" data-fit="fill">Fill</button>
  </div>
</div>`;
  }

  // Transform
  html+=`<div>
  <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;">
    <div class="lb-subh" style="margin-bottom:0;">Transform</div>
    <div class="lb-seg">
      <button class="lb-seg-btn${S.unit==='px'?' on':''}" id="unit-px">px</button>
      <button class="lb-seg-btn${S.unit==='pct'?' on':''}" id="unit-pct">%</button>
    </div>
  </div>
  <div class="lb-num-grid">
    <div class="lb-field"><div class="lb-field-lbl">X${uLabel}</div><input type="number" class="lb-input lb-numfield" id="f-x" value="${toDispX(b.left)}"  step="${S.unit==='pct'?.1:1}"></div>
    <div class="lb-field"><div class="lb-field-lbl">Y${uLabel}</div><input type="number" class="lb-input lb-numfield" id="f-y" value="${toDispY(b.top)}"   step="${S.unit==='pct'?.1:1}"></div>
    <div class="lb-field"><div class="lb-field-lbl">W${uLabel}</div><input type="number" class="lb-input lb-numfield" id="f-w" value="${toDispX(b.width)}" step="${S.unit==='pct'?.1:1}"></div>
    <div class="lb-field"><div class="lb-field-lbl">H${uLabel}</div><input type="number" class="lb-input lb-numfield" id="f-h" value="${toDispY(b.height)}" step="${S.unit==='pct'?.1:1}"></div>
  </div>
  <div class="lb-hint">${S.unit==='pct'?`Values are % of the ${CW} &times; ${CH} screen.`:`Values are in logical points (${DEV.label} ${CW} &times; ${CH}).`}</div>
</div>`;

  // Rotation
  html+=`<div>
  <div class="lb-subh" style="margin-bottom:10px;">Rotation</div>
  <div class="lb-rot-row">${[0,90,180,270].map(r=>`<button class="lb-rot-btn${c.rot===r?' on':''}" data-rot="${r}">${r}&deg;</button>`).join('')}</div>
  <div class="lb-hint">${c.type==='player'?'Rotate so the card faces the seated player. 180° suits opposite; 90°/270° the sides.':'Rotate in 90° steps. Width/height swap at 90°/270°.'}</div>
</div>`;

  html += fieldWrapClose;
  insp.innerHTML=html;
  if (!c.locked) wireInspector(c, b, toDx, toDy);
}

function togHTML(id,on,label){
  return `<button class="lb-tog" id="${id}"><span class="lb-tog-lbl${on?' on':''}">${label}</span><span class="lb-tog-track${on?' on':''}"><span class="lb-tog-thumb${on?' on':''}"></span></span></button>`;
}

function wireInspector(c, b, toDx, toDy) {
  const p=(id,fn)=>{const el=$( id);if(el)el.addEventListener(fn?'change':'input',fn||(e=>{}));};

  // Player fields
  const fName=$('f-name');
  if(fName)fName.addEventListener('input',e=>updateComp(c.id,{name:e.target.value}));
  const fSeat=$('f-seat');
  if(fSeat)fSeat.addEventListener('change',e=>{
    const seat=parseInt(e.target.value,10);
    renumberSeatOnOtherDevice(c,seat);
    updateComp(c.id,{seat});
  });
  const fTeam=$('f-team');
  if(fTeam)fTeam.addEventListener('change',e=>updateComp(c.id,{team:e.target.value||null}));
  const fLife=$('f-starting-life');
  if(fLife)fLife.addEventListener('change',e=>{
    const v=e.target.value.trim();
    updateComp(c.id,{startingLife:v===''?null:parseInt(v,10)});
  });
  document.querySelectorAll('.lb-hue-sw').forEach(sw=>sw.addEventListener('click',()=>updateComp(c.id,{color:sw.dataset.color})));

  // Star preview
  document.querySelectorAll('[data-prev]').forEach(btn=>btn.addEventListener('click',()=>updateComp(c.id,{preview:btn.dataset.prev})));

  // Shape fields
  document.querySelectorAll('[data-shape]').forEach(btn=>btn.addEventListener('click',()=>updateComp(c.id,{shape:btn.dataset.shape})));
  document.querySelectorAll('.lb-fill-sw').forEach(sw=>sw.addEventListener('click',()=>updateComp(c.id,{fill:sw.dataset.fill})));
  const fOp=$('f-opacity');
  if(fOp)fOp.addEventListener('input',e=>updateComp(c.id,{opacity:parseFloat(e.target.value)},true));
  const fRad=$('f-radius');
  if(fRad)fRad.addEventListener('input',e=>updateComp(c.id,{radius:parseInt(e.target.value,10)},true));
  const fBorder=$('f-border');
  if(fBorder)fBorder.addEventListener('click',()=>updateComp(c.id,{stroke:!c.stroke}));

  // Image fields
  const fIL=$('f-img-label');
  if(fIL)fIL.addEventListener('input',e=>updateComp(c.id,{label:e.target.value},true));
  const fIU=$('f-img-url');
  if(fIU)fIU.addEventListener('change',e=>updateComp(c.id,{src:e.target.value||null}));
  const fIF=$('f-img-file');
  if(fIF)fIF.addEventListener('change',e=>{
    const f=e.target.files&&e.target.files[0];if(!f)return;
    const r=new FileReader();r.onload=()=>updateComp(c.id,{src:r.result});r.readAsDataURL(f);
  });
  document.querySelectorAll('[data-fit]').forEach(btn=>btn.addEventListener('click',()=>updateComp(c.id,{fit:btn.dataset.fit})));

  // Unit toggle
  const uPx=$('unit-px'), uPct=$('unit-pct');
  if(uPx)uPx.addEventListener('click',()=>{S.unit='px';renderInspector();});
  if(uPct)uPct.addEventListener('click',()=>{S.unit='pct';renderInspector();});

  // Transform numeric fields
  const updateBox=()=>{
    const x=parseFloat($('f-x').value)||0, y=parseFloat($('f-y').value)||0;
    const w=parseFloat($('f-w').value)||0, h=parseFloat($('f-h').value)||0;
    const nb={left:toDx(x),top:toDy(y),width:Math.max(minW(c),toDx(w)),height:Math.max(minH(c),toDy(h))};
    const nc=keepInSafe(fromAabb(c,nb));
    S.components=S.components.map(x=>x.id===c.id?nc:x);
    render();
  };
  ['f-x','f-y','f-w','f-h'].forEach(id=>{const el=$(id);if(el)el.addEventListener('change',updateBox);});

  // Rotation buttons
  document.querySelectorAll('[data-rot]').forEach(btn=>btn.addEventListener('click',()=>updateComp(c.id,{rot:parseInt(btn.dataset.rot,10)})));
}

// ── State mutations ────────────────────────────────────────────
function updateComp(id, patch, skipRender) {
  S.components=S.components.map(c=>c.id===id?keepInSafe({...c,...patch}):c);
  if(!skipRender)render();
}
function deleteComp(id) {
  S.components=S.components.filter(c=>c.id!==id);
  S.selectedIds=S.selectedIds.filter(x=>x!==id);
  render();
}
function toggleLock(id) {
  S.components=S.components.map(c=>c.id===id?{...c,locked:!c.locked}:c);
  render();
}
function duplicateComp(id) {
  const src=S.components.find(c=>c.id===id);if(!src)return;
  const seat=src.type==='player'?nextSeat():src.seat;
  const copy=keepInSafe({...src,id:uid(src.type),cx:clamp(src.cx+DEV.dup,0,CW),cy:clamp(src.cy+DEV.dup,0,CH),seat,name:src.type==='player'?`Player ${seat}`:src.name});
  S.components=[...S.components,copy];
  S.selectedIds=[copy.id];
  render();
}
function reorderComp(id, toIdx) {
  const from=S.components.findIndex(c=>c.id===id);if(from<0)return;
  const arr=S.components.slice();
  const [item]=arr.splice(from,1);
  arr.splice(clamp(toIdx,0,arr.length),0,item);
  S.components=arr;
  render();
}
function addComp(type, center) {
  if(!hasLayout())return;
  const hasStar=S.components.some(c=>c.type==='star');
  if(type==='star'&&hasStar)return;
  const pos=center?{cx:center.x,cy:center.y}:{};
  let c;
  if(type==='star') c=mkStar(pos);
  else if(type==='image') c=mkImage(pos);
  else if(type&&type.startsWith('shape:')){ c=mkShape(type.split(':')[1],pos); S.components=[c,...S.components]; S.selectedIds=[c.id]; render(); return; }
  else c=keepInSafe(mkPlayer(nextSeat(),pos));
  S.components=[...S.components,c];
  S.selectedIds=[c.id];
  render();
}

// ── Align & Distribute ─────────────────────────────────────────
function alignSelected(type) {
  const sel = S.components.filter(c => isSel(c.id) && !c.locked);
  if (sel.length < 2) return;
  const boxes = sel.map(c => ({c, b: aabb(c)}));
  let updated = [];
  if (type === 'left') {
    const v = Math.min(...boxes.map(x => x.b.left));
    updated = boxes.map(x => fromAabb(x.c, {...x.b, left: v}));
  } else if (type === 'right') {
    const v = Math.max(...boxes.map(x => x.b.left + x.b.width));
    updated = boxes.map(x => fromAabb(x.c, {...x.b, left: v - x.b.width}));
  } else if (type === 'top') {
    const v = Math.min(...boxes.map(x => x.b.top));
    updated = boxes.map(x => fromAabb(x.c, {...x.b, top: v}));
  } else if (type === 'bottom') {
    const v = Math.max(...boxes.map(x => x.b.top + x.b.height));
    updated = boxes.map(x => fromAabb(x.c, {...x.b, top: v - x.b.height}));
  } else if (type === 'cx') {
    const v = boxes.reduce((s, x) => s + x.b.left + x.b.width/2, 0) / boxes.length;
    updated = boxes.map(x => fromAabb(x.c, {...x.b, left: v - x.b.width/2}));
  } else if (type === 'cy') {
    const v = boxes.reduce((s, x) => s + x.b.top + x.b.height/2, 0) / boxes.length;
    updated = boxes.map(x => fromAabb(x.c, {...x.b, top: v - x.b.height/2}));
  } else if (type === 'dist-h') {
    const sorted = [...boxes].sort((a, b) => a.b.left - b.b.left);
    const span = (sorted.at(-1).b.left + sorted.at(-1).b.width) - sorted[0].b.left;
    const totalW = sorted.reduce((s, x) => s + x.b.width, 0);
    const gap = (span - totalW) / (sorted.length - 1);
    let x = sorted[0].b.left;
    updated = sorted.map(item => { const nc = fromAabb(item.c, {...item.b, left: x}); x += item.b.width + gap; return nc; });
  } else if (type === 'dist-v') {
    const sorted = [...boxes].sort((a, b) => a.b.top - b.b.top);
    const span = (sorted.at(-1).b.top + sorted.at(-1).b.height) - sorted[0].b.top;
    const totalH = sorted.reduce((s, x) => s + x.b.height, 0);
    const gap = (span - totalH) / (sorted.length - 1);
    let y = sorted[0].b.top;
    updated = sorted.map(item => { const nc = fromAabb(item.c, {...item.b, top: y}); y += item.b.height + gap; return nc; });
  }
  const idMap = Object.fromEntries(updated.map(c => [c.id, keepInSafe(c)]));
  S.components = S.components.map(c => idMap[c.id] ?? c);
  render();
}

function deleteSelected() {
  S.components = S.components.filter(c => !isSel(c.id));
  S.selectedIds = [];
  render();
}

// ── Full render ────────────────────────────────────────────────
function render() {
  syncSeats();
  applyShell();
  renderComponents();
  renderOverlay();
  renderLayers();
  renderInspector();
  renderDeviceStatus();
  saveWork();
}

// ── Canvas pointer events ──────────────────────────────────────
let _session=null;

function canvasPointerSetup() {
  const screen=$('lb-screen');

  screen.addEventListener('pointerdown', e=>{
    if(e.target===screen||e.target===$('lb-stage')||e.target.classList.contains('lb-ch-v')||e.target.classList.contains('lb-ch-h')){
      S.selectedIds=[]; render(); return;
    }
    // Resize handle
    if(e.target.classList.contains('lb-handle')){
      const dir=e.target.dataset.dir;
      const c=S.components.find(x=>x.id===primarySel());
      if(!c||c.locked)return;
      e.stopPropagation(); e.preventDefault();
      const scale=getScale();
      _session={kind:'resize',id:c.id,dir,sx:e.clientX,sy:e.clientY,start:c,startBox:aabb(c),scale};
      window.addEventListener('pointermove',onWindowMove);
      window.addEventListener('pointerup',onWindowUp);
      return;
    }
    // Component click
    const compEl=e.target.closest('.lb-comp');
    if(compEl){
      const id=compEl.dataset.id;
      const c=S.components.find(x=>x.id===id);
      if(c&&c.locked){S.selectedIds=[id];render();return;}
      if(c){
        e.stopPropagation();
        if(e.shiftKey){
          // Toggle membership, no move session
          S.selectedIds=isSel(id)?S.selectedIds.filter(x=>x!==id):[...S.selectedIds,id];
          render(); return;
        }
        if(!isSel(id)) S.selectedIds=[id];
        const scale=getScale();
        const startAll=S.selectedIds.map(sid=>S.components.find(x=>x.id===sid)).filter(Boolean).map(x=>({...x}));
        _session={kind:'move',id,sx:e.clientX,sy:e.clientY,start:{...c},startAll,isMulti:startAll.length>1,scale};
        compEl.setPointerCapture(e.pointerId);
        render();
      }
    }
  });

  screen.addEventListener('pointermove', e=>{
    if(!_session||_session.kind!=='move')return;
    const s=_session;
    // Require 5px of movement before dragging starts (prevents accidental drags on click)
    if(!s.dragging){
      if(Math.hypot(e.clientX-s.sx, e.clientY-s.sy) < 5) return;
      s.dragging=true;
    }
    const dx=(e.clientX-s.sx)/s.scale, dy=(e.clientY-s.sy)/s.scale;
    const stage=$('lb-stage');
    if(s.isMulti){
      S.components=S.components.map(c=>{
        const orig=s.startAll.find(x=>x.id===c.id); if(!orig)return c;
        const b=aabb(orig);
        const nx=clamp(b.left+dx+b.width/2,0,CW), ny=clamp(b.top+dy+b.height/2,0,CH);
        const moved=keepInSafe({...c,cx:nx,cy:ny});
        const div=stage.querySelector(`[data-id="${c.id}"]`);
        if(div){div.style.left=moved.cx+'px';div.style.top=moved.cy+'px';}
        return moved;
      });
    } else {
      const b=aabb(s.start);
      let nL=snapV(b.left+dx,S.gridSize,S.snapOn); let nT=snapV(b.top+dy,S.gridSize,S.snapOn);
      nL=edgeSnapX(nL,b.width); nT=edgeSnapY(nT,b.height);
      if(s.start.type==='player'&&DEV.safe){const R=safeRect();nL=clamp(nL,R.l,R.r-b.width);nT=clamp(nT,R.t,R.b-b.height);}
      const nx=clamp(nL+b.width/2,0,CW), ny=clamp(nT+b.height/2,0,CH);
      const c=S.components.find(x=>x.id===s.id);if(!c)return;
      S.components=S.components.map(x=>x.id===s.id?{...c,cx:nx,cy:ny}:x);
      const div=stage.querySelector(`[data-id="${s.id}"]`);
      if(div){div.style.left=nx+'px';div.style.top=ny+'px';}
    }
    renderOverlay();
  });

  screen.addEventListener('pointerup', e=>{
    if(_session&&_session.kind==='move'){_session=null;render();}
  });

  window.addEventListener('pointermove', onWindowMove);
  window.addEventListener('pointerup', onWindowUp);
}

function onWindowMove(e){
  if(!_session||_session.kind!=='resize')return;
  const s=_session, dx=(e.clientX-s.sx)/s.scale, dy=(e.clientY-s.sy)/s.scale;
  const {left,top,width,height}=s.startBox;
  let nL=left,nT=top,nR=left+width,nB=top+height;
  const dir=s.dir;
  if(dir.includes('w')){nL=snapV(left+dx,S.gridSize,S.snapOn); for(const e of SNAP_X){if(Math.abs(nL-e)<=EDGE_THRESH){nL=e;break;}}}
  if(dir.includes('e')){nR=snapV(left+width+dx,S.gridSize,S.snapOn); for(const e of SNAP_X){if(Math.abs(nR-e)<=EDGE_THRESH){nR=e;break;}}}
  if(dir.includes('n')){nT=snapV(top+dy,S.gridSize,S.snapOn); for(const e of SNAP_Y){if(Math.abs(nT-e)<=EDGE_THRESH){nT=e;break;}}}
  if(dir.includes('s')){nB=snapV(top+height+dy,S.gridSize,S.snapOn); for(const e of SNAP_Y){if(Math.abs(nB-e)<=EDGE_THRESH){nB=e;break;}}}
  if(s.start.type==='player'&&DEV.safe){const R=safeRect();nL=Math.max(nL,R.l);nR=Math.min(nR,R.r);nT=Math.max(nT,R.t);nB=Math.min(nB,R.b);}
  const mw=minW(s.start), mh=minH(s.start);
  if(nR-nL<mw){if(dir.includes('w'))nL=nR-mw;else nR=nL+mw;}
  if(nB-nT<mh){if(dir.includes('n'))nT=nB-mh;else nB=nT+mh;}
  const nb={left:nL,top:nT,width:nR-nL,height:nB-nT};
  const nc=fromAabb(s.start,nb);
  S.components=S.components.map(x=>x.id===s.id?nc:x);
  // Fast update
  const div=$('lb-stage').querySelector(`[data-id="${s.id}"]`);
  if(div){div.style.left=nc.cx+'px';div.style.top=nc.cy+'px';div.style.width=nc.w+'px';div.style.height=nc.h+'px';}
  renderOverlay();
}
function onWindowUp(e){
  if(!_session||_session.kind!=='resize')return;
  _session=null; render();
}

// ── Palette spawn-drag ─────────────────────────────────────────
function setupSpawnDrag() {
  const ghost=$('lb-ghost'), ghostIcon=$('lb-ghost-icon'), ghostLbl=$('lb-ghost-lbl');
  let spn=null;
  const META={
    player:{icon:()=>svgPlayer(true),label:'Player Card'},
    star:{icon:()=>svgStar(true),label:'Star Menu'},
    'shape:rect':{icon:()=>svgRect(true),label:'Rectangle'},
    'shape:ellipse':{icon:()=>svgEllipse(true),label:'Ellipse'},
    'shape:line':{icon:()=>svgLine(true),label:'Divider'},
    image:{icon:()=>svgImage(true),label:'Image / Logo'},
  };
  document.querySelectorAll('[data-spawn]').forEach(tile=>{
    tile.addEventListener('pointerdown', e=>{
      const type=tile.dataset.spawn;
      if(!hasLayout()||(type==='star'&&S.components.some(c=>c.type==='star')))return;
      e.preventDefault();
      spn={type,sx:e.clientX,sy:e.clientY,moved:false};
      const m=META[type];
      ghostIcon.innerHTML=m.icon();
      ghostLbl.textContent=m.label;
      ghost.style.left=e.clientX+'px'; ghost.style.top=e.clientY+'px';
      ghost.classList.add('show');
      window.addEventListener('pointermove',onSpawnMove);
      window.addEventListener('pointerup',onSpawnUp);
    });
  });
  function onSpawnMove(e){
    if(!spn)return;
    if(Math.abs(e.clientX-spn.sx)>5||Math.abs(e.clientY-spn.sy)>5)spn.moved=true;
    ghost.style.left=e.clientX+'px'; ghost.style.top=e.clientY+'px';
  }
  function onSpawnUp(e){
    window.removeEventListener('pointermove',onSpawnMove);
    window.removeEventListener('pointerup',onSpawnUp);
    ghost.classList.remove('show');
    if(!spn)return;
    const type=spn.type, moved=spn.moved; spn=null;
    const screen=$('lb-screen');
    const sr=screen.getBoundingClientRect(), scale=getScale();
    const inside=e.clientX>=sr.left&&e.clientX<=sr.right&&e.clientY>=sr.top&&e.clientY<=sr.bottom;
    if(inside){
      const lx=clamp((e.clientX-sr.left)/scale,0,CW);
      const ly=clamp((e.clientY-sr.top)/scale,0,CH);
      addComp(type,{x:lx,y:ly});
    } else if(!moved){
      addComp(type,null); // tap = center
    }
  }
}

// ── Toolbar ────────────────────────────────────────────────────
function setupToolbar() {
  // Device switch
  $('lb-device-seg').querySelectorAll('[data-device]').forEach(btn=>{
    btn.addEventListener('click',()=>{ if(btn.dataset.device!==S.device){ setDevice(btn.dataset.device); render(); } });
  });
  $('lb-empty-start').addEventListener('click', startPhoneLayout);
  // Player count segmented
  $('lb-players-seg').querySelectorAll('[data-v]').forEach(btn=>{
    btn.addEventListener('click',()=>{
      S.playerCount=parseInt(btn.dataset.v,10);
      $('lb-players-seg').querySelectorAll('[data-v]').forEach(b=>b.classList.toggle('on',b===btn));
    });
  });
  // Toggles
  setupToggle('lb-snap-tog','snap-lbl',()=>{ S.snapOn=!S.snapOn; return S.snapOn; });
  setupToggle('lb-grid-tog','grid-lbl',()=>{ S.showGrid=!S.showGrid; applyShell(); return S.showGrid; });
  setupToggle('lb-bezel-tog','bezel-lbl',()=>{ S.showBezel=!S.showBezel; applyShell(); return S.showBezel; });
  // Grid size
  $('lb-grid-sz').addEventListener('change',e=>{ S.gridSize=parseInt(e.target.value,10); if(S.showGrid)applyShell(); });
  // Name input
  $('lb-name').addEventListener('input',e=>{ S.name=e.target.value; saveWork(); });
  // Template select
  $('lb-tpl-sel').addEventListener('change',e=>{
    const key=e.target.value; if(!key)return;
    e.target.value='';
    const tpl=TEMPLATES[key];
    if(tpl){
      // A template fills in both devices' versions.
      const ipad=tpl.build();
      S.templateKey=key; S.layouts={ipad, iphone:phoneLayoutFor(ipad)}; S.defaultStartingLife=40;
      if(tpl.playerCount){
        S.playerCount=tpl.playerCount;
        $('lb-players-seg').querySelectorAll('[data-v]').forEach(b=>b.classList.toggle('on',parseInt(b.dataset.v,10)===tpl.playerCount));
      }
      S.selectedIds=[]; render(); return;
    }
    // Saved API layout
    const saved=_apiLayouts.find(l=>l.layoutKey===key);
    if(!saved)return;
    let comps=[], phone=null;
    try{ comps=JSON.parse(saved.componentsJson||'[]'); }catch(x){}
    try{ phone=saved.phoneComponentsJson?JSON.parse(saved.phoneComponentsJson):null; }catch(x){}
    S.templateKey=key; S.layouts={ipad:comps, iphone:Array.isArray(phone)?phone:null};
    bumpUid(S.layouts.ipad, S.layouts.iphone);
    S.name=saved.layoutName||S.name;
    S.defaultStartingLife=saved.defaultStartingLife||40;
    $('lb-name').value=S.name;
    const pc=saved.defaultPlayerCount;
    if(pc){ S.playerCount=pc; $('lb-players-seg').querySelectorAll('[data-v]').forEach(b=>b.classList.toggle('on',parseInt(b.dataset.v,10)===pc)); }
    S.selectedIds=[]; render();
  });
  // Reset button
  $('lb-reset-btn').addEventListener('click', resetLayout);
  // Save button
  $('lb-save-btn').addEventListener('click',openSaveModal);
}

function setupToggle(btnId, lblId, toggleFn) {
  $(btnId).addEventListener('click',()=>{
    const on=toggleFn();
    const lbl=$(lblId), track=$(btnId).querySelector('.lb-tog-track'), thumb=$(btnId).querySelector('.lb-tog-thumb');
    lbl.classList.toggle('on',on); track.classList.toggle('on',on); thumb.classList.toggle('on',on);
  });
}

// ── Fetch saved layouts into template dropdown ─────────────────
async function fetchAndAppendSavedLayouts() {
  try {
    const token=localStorage.getItem('authToken');
    const res=await fetch('/api/gameLayouts',{headers:token?{Authorization:`Bearer ${token}`}:{}});
    if(!res.ok)return;
    _apiLayouts=await res.json();
    if(!_apiLayouts.length)return;
    const sel=$('lb-tpl-sel');
    const sep=document.createElement('option');
    sep.disabled=true; sep.textContent='─── Saved Layouts ───';
    sel.appendChild(sep);
    _apiLayouts.forEach(l=>{
      const opt=document.createElement('option');
      opt.value=l.layoutKey; opt.textContent=l.layoutName;
      sel.appendChild(opt);
    });
  } catch(x){}
}

// ── Reset ──────────────────────────────────────────────────────
const TPL_LABELS = {
  four_corner_ffa:    '4-Player FFA',
  two_player_duel:    '2-Player Duel',
  three_player_wedge: '3-Player Wedge',
  two_team_four:      '2-Team (4 Players)',
  five_player_ffa:    '5-Player FFA',
  six_player_ffa:     '6-Player FFA',
  blank:              'Blank Canvas',
};

function resetLayout() {
  // On the iPhone, Reset only puts its version back to the template for the layout's seats.
  if (S.device === 'iphone') {
    if (!hasLayout()) return;
    if (!confirm('Reset the iPhone layout to its template? Your iPhone changes will be lost. The iPad layout stays as it is.')) return;
    S.layouts.iphone = phoneLayoutFor(S.layouts.ipad);
    S.selectedIds = [];
    render();
    return;
  }
  const tpl = TEMPLATES[S.templateKey];
  const label = TPL_LABELS[S.templateKey] || S.templateKey || 'stock';
  const msg = tpl
    ? `Reset the iPad and iPhone layouts to the "${label}" template? All unsaved changes will be lost.`
    : 'Clear the canvas? All components will be removed, and the iPhone layout too.';
  if (!confirm(msg)) return;
  if (tpl) {
    const ipad = tpl.build();
    S.layouts = { ipad, iphone: phoneLayoutFor(ipad) };
    if (tpl.playerCount) {
      S.playerCount = tpl.playerCount;
      $('lb-players-seg').querySelectorAll('[data-v]').forEach(b =>
        b.classList.toggle('on', parseInt(b.dataset.v, 10) === S.playerCount)
      );
    }
  } else {
    S.layouts = { ipad: [mkStar({}, IPAD)], iphone: null };
  }
  S.selectedIds = [];
  render();
}

// ── Save modal ─────────────────────────────────────────────────
function findExistingLayout(name) {
  const key = slugify(name);
  return _apiLayouts.find(l => l.layoutKey === key) || null;
}

function openSaveModal() {
  // Seats are the same on both devices, so they're counted on the iPad version.
  const ipad=S.layouts.ipad;
  const hasTeams=ipad.some(c=>c.team!=null);
  const players=ipad.filter(c=>c.type==='player').length;
  const hasStar=ipad.some(c=>c.type==='star');
  const existing=findExistingLayout(S.name);
  const defaultLife = S.defaultStartingLife || 40;
  const defaultShared = existing ? !!existing.sharedTeamResources : false;
  renderSaveForm(S.name, hasTeams, players, hasStar, null, existing, defaultLife, defaultShared);
  $('lb-modal-ov').classList.add('open');
}
function closeSaveModal() { $('lb-modal-ov').classList.remove('open'); }

function renderSaveForm(name, hasTeams, players, hasStar, err, existing, defaultLife, defaultShared) {
  const key=slugify(name);
  const isUpdate = !!existing;
  $('lb-modal-box').innerHTML=`
<div class="lb-modal-title">${isUpdate ? 'Update Game Layout' : 'Save Game Layout'}</div>
<div class="lb-modal-desc">${isUpdate ? `<strong style="color:var(--gold);">${escH(existing.layoutName)}</strong> already exists. Update it or save a copy with a new name.` : 'Saved layouts can be selected as a Layout Key when creating a Game Format.'}</div>
<div class="lb-field" style="margin-bottom:16px;">
  <div class="lb-field-lbl">LAYOUT NAME</div>
  <input class="lb-input" id="sm-name" value="${escH(name)}" placeholder="Layout name&hellip;" style="font-family: var(--font-ui); font-weight: 800; letter-spacing: var(--track-head); text-transform: uppercase;font-size:15px;" autofocus>
</div>
<div class="lb-field" style="margin-bottom:16px;">
  <div class="lb-field-lbl">STARTING LIFE (default)</div>
  <input type="number" class="lb-input lb-numfield" id="sm-life" value="${defaultLife}" min="1" style="width:120px;">
</div>
${hasTeams ? `<div class="lb-field" style="margin-bottom:16px;">
  <label style="display:flex;align-items:center;gap:8px;cursor:pointer;">
    <input type="checkbox" id="sm-shared" ${defaultShared?'checked':''}>
    <span class="lb-field-lbl" style="margin:0;">SHARED TEAM RESOURCES (default)</span>
  </label>
</div>` : ''}
<div class="lb-modal-summary">
  <div class="lb-mrow"><span class="lb-mrow-k">Layout Key</span><span class="lb-mrow-v" style="font-family: var(--font-ui); font-variant-numeric: tabular-nums;color:var(--gold);" id="sm-key-display">${escH(key)}</span></div>
  <div class="lb-mrow"><span class="lb-mrow-k">Player count</span><span class="lb-mrow-v">${S.playerCount}</span></div>
  <div class="lb-mrow"><span class="lb-mrow-k">Player cards</span><span class="lb-mrow-v">${players}</span></div>
  <div class="lb-mrow"><span class="lb-mrow-k">Star menu</span><span class="lb-mrow-v">${hasStar?'Yes':'—'}</span></div>
  <div class="lb-mrow"><span class="lb-mrow-k">iPhone layout</span><span class="lb-mrow-v">${!phoneAllowed()?`None (phones play up to ${PHONE_MAX_SEATS})`:S.layouts.iphone?'Yes':'Not laid out yet'}</span></div>
  ${S.layouts.iphone&&S.layouts.iphone.some(isSmallCard) ? `<div class="lb-mrow"><span class="lb-mrow-k">iPhone cards under ${CARD_MIN_W} &times; ${CARD_MIN_H}</span><span class="lb-mrow-v" style="color:var(--danger);">${S.layouts.iphone.filter(isSmallCard).length}</span></div>` : ''}
  <div class="lb-mrow"><span class="lb-mrow-k">Has teams</span><span class="lb-mrow-v">${hasTeams?'Yes':'—'}</span></div>
  ${hasTeams ? `<div class="lb-mrow"><span class="lb-mrow-k">Shared resources</span><span class="lb-mrow-v" id="sm-shared-display">${defaultShared?'Yes':'—'}</span></div>` : ''}
</div>
${err?`<div class="lb-modal-err" style="display:block;">${escH(err)}</div>`:'<div class="lb-modal-err" id="sm-err"></div>'}
<div class="lb-modal-btns">
  <button class="lb-btn lb-btn-primary" id="sm-confirm" style="flex:1;padding:11px 0;">${isUpdate ? 'Update Layout' : 'Save Layout'}</button>
  ${isUpdate ? `<button class="lb-btn lb-btn-secondary" id="sm-saveas" style="padding:11px 14px;">Save As New</button>` : ''}
  <button class="lb-btn lb-btn-secondary" data-on-click="closeSaveModal" style="padding:11px 18px;">Cancel</button>
</div>`;

  const nameEl=$('sm-name');
  nameEl.addEventListener('input',()=>{
    const newKey=slugify(nameEl.value);
    $('sm-key-display').textContent=newKey;
    const match=_apiLayouts.find(l=>l.layoutKey===newKey)||null;
    const confirmBtn=$('sm-confirm');
    if(match){ confirmBtn.textContent='Update Layout'; confirmBtn.dataset.updateId=match.gameLayoutId; }
    else { confirmBtn.textContent='Save Layout'; delete confirmBtn.dataset.updateId; }
  });

  async function doSave(forceCreate) {
    const lname=$('sm-name').value.trim();
    if(!lname)return;
    const llife=parseInt($('sm-life').value,10)||40;
    const lkey=slugify(lname);
    const lHasTeams=S.layouts.ipad.some(c=>c.team!=null);
    const sharedEl=$('sm-shared');
    const lShared=lHasTeams && sharedEl ? sharedEl.checked : false;
    const confirmBtn=$('sm-confirm'); confirmBtn.disabled=true;
    const saveAsBtn=$('sm-saveas'); if(saveAsBtn)saveAsBtn.disabled=true;
    const errEl=$('sm-err'); errEl.style.display='none';
    const token=localStorage.getItem('authToken');
    const params=new URLSearchParams({layout_key:lkey,layout_name:lname,default_player_count:S.playerCount||4,default_starting_life:llife,default_has_teams:lHasTeams,default_shared_team_resources:lShared});
    const updateId=!forceCreate&&confirmBtn.dataset.updateId ? parseInt(confirmBtn.dataset.updateId,10) : (!forceCreate&&existing?existing.gameLayoutId:null);
    // The iPhone version goes along when it's been laid out. Left out, the server keeps the one
    // it has (Tududi 463). A layout with more seats than a phone plays clears it.
    const phone=!phoneAllowed() ? {phoneComponents:null} : S.layouts.iphone ? {phoneComponents:S.layouts.iphone} : {};
    const body=JSON.stringify({components:S.layouts.ipad, ...phone});
    try {
      let res;
      if(updateId){
        confirmBtn.textContent='Updating…';
        res=await fetch(`/api/gameLayouts/${updateId}?${params}`,{method:'PATCH',headers:{'Content-Type':'application/json',...(token?{Authorization:`Bearer ${token}`}:{})},body});
      } else {
        confirmBtn.textContent='Saving…';
        res=await fetch(`/api/gameLayouts/create?${params}`,{method:'POST',headers:{'Content-Type':'application/json',...(token?{Authorization:`Bearer ${token}`}:{})},body});
      }
      if(!res.ok){const d=await res.json().catch(()=>({}));throw new Error(d.detail||`Server error ${res.status}`);}
      // update local _apiLayouts cache
      if(updateId){
        const idx=_apiLayouts.findIndex(l=>l.gameLayoutId===updateId);
        if(idx>=0)_apiLayouts[idx]={..._apiLayouts[idx],layoutKey:lkey,layoutName:lname,defaultPlayerCount:S.playerCount||4,defaultStartingLife:llife,defaultHasTeams:lHasTeams,sharedTeamResources:lShared,componentsJson:JSON.stringify(S.layouts.ipad),...(!phoneAllowed()?{phoneComponentsJson:null}:S.layouts.iphone?{phoneComponentsJson:JSON.stringify(S.layouts.iphone)}:{})};
      } else {
        const data=await res.clone().json().catch(()=>({}));
        _apiLayouts.push({gameLayoutId:data.gameLayoutId,layoutKey:lkey,layoutName:lname,defaultPlayerCount:S.playerCount||4,defaultStartingLife:llife,defaultHasTeams:lHasTeams,sharedTeamResources:lShared,componentsJson:JSON.stringify(S.layouts.ipad),phoneComponentsJson:S.layouts.iphone?JSON.stringify(S.layouts.iphone):null});
      }
      const entry={key:lkey,name:lname,playerCount:S.playerCount,components:S.layouts.ipad,phoneComponents:S.layouts.iphone,savedAt:Date.now()};
      savedLayouts=[...savedLayouts.filter(l=>l.key!==lkey),entry];
      persistSaved();
      S.name=lname; $('lb-name').value=lname;
      S.defaultStartingLife=llife;
      renderSaveSuccess(lname, lkey);
    } catch(e){
      errEl.textContent=e.message||'Save failed'; errEl.style.display='block';
      confirmBtn.disabled=false;
      confirmBtn.textContent=updateId?'Update Layout':'Save Layout';
      if(saveAsBtn){saveAsBtn.disabled=false;}
    }
  }

  $('sm-confirm').addEventListener('click',()=>doSave(false));
  const saveAsBtn=$('sm-saveas');
  if(saveAsBtn) saveAsBtn.addEventListener('click',()=>doSave(true));
}

function renderSaveSuccess(layoutName, key) {
  $('lb-modal-box').innerHTML=`
<div style="text-align:center;padding:8px 0;">
  <div style="font-size:40px;margin-bottom:12px;">&#10022;</div>
  <div style="font-family: var(--font-ui); font-weight: 800; letter-spacing: var(--track-head); text-transform: uppercase;font-size:20px;color:var(--gold);margin-bottom:8px;">Layout Saved</div>
  <div style="font-size:13.5px;color:var(--text-muted);line-height:1.6;margin-bottom:18px;">
    <strong style="color:var(--text);">${escH(layoutName)}</strong> is now available in the
    Game Format form under <em>Layout Key</em>.
  </div>
  <div style="display:inline-flex;align-items:center;gap:8px;padding:8px 14px;border-radius:8px;background:var(--gold-glow);border:1px solid var(--border);font-family: var(--font-ui); font-variant-numeric: tabular-nums;font-size:13px;color:var(--gold);margin-bottom:22px;">
    <span style="opacity:.6;">layoutKey:</span> ${escH(key)}
  </div>
  <div><button class="lb-btn lb-btn-primary" data-on-click="closeSaveModal" style="padding:10px 24px;">Done</button></div>
</div>`;
}

// ── Helpers ────────────────────────────────────────────────────
function escH(s) {
  return String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// ── Auth ───────────────────────────────────────────────────────
function editsFormats() {
  const token=localStorage.getItem('authToken');
  if(!token)return false;
  try{const p=JSON.parse(atob(token.split('.')[1]));if(p.exp*1000<Date.now())return false;}catch{return false;}
  return true;  // the server only sends this page to a role that edits formats
}

// ── Init ───────────────────────────────────────────────────────
function init() {
  if(!editsFormats()){
    $('lb-auth-gate').classList.add('show');
    return;
  }
  savedLayouts=loadSaved();
  const saved=loadWork();
  if(saved&&Array.isArray(saved.ipad)){
    S.name=saved.name??S.name;
    S.templateKey=saved.templateKey??S.templateKey;
    S.playerCount=saved.playerCount??S.playerCount;
    S.defaultStartingLife=saved.defaultStartingLife??S.defaultStartingLife;
    S.layouts={ipad:saved.ipad, iphone:Array.isArray(saved.iphone)?saved.iphone:null};
    bumpUid(S.layouts.ipad, S.layouts.iphone);
  } else {
    const ipad=TEMPLATES.four_corner_ffa.build();
    S.layouts={ipad, iphone:phoneLayoutFor(ipad)};
  }
  setDevice(saved&&saved.device==='iphone'?'iphone':'ipad');
  // Init palette icons
  $('icon-player').innerHTML=svgPlayer(false);
  $('icon-star').innerHTML=svgStar(false);
  $('icon-rect').innerHTML=svgRect(false);
  $('icon-ellipse').innerHTML=svgEllipse(false);
  $('icon-line').innerHTML=svgLine(false);
  $('icon-image').innerHTML=svgImage(false);

  $('lb-name').value=S.name;
  // Sync players seg
  $('lb-players-seg').querySelectorAll('[data-v]').forEach(b=>b.classList.toggle('on',parseInt(b.dataset.v,10)===S.playerCount));

  $('lb-shell').style.display='';
  fetchAndAppendSavedLayouts();
  setupToolbar();
  setupSpawnDrag();
  canvasPointerSetup();

  // Star tile disabled state
  function syncStarTile(){
    const has=S.components.some(c=>c.type==='star');
    $('tile-star').classList.toggle('disabled',has||!hasLayout());
    $('star-sub').textContent=has?'Added':'Drag onto screen';
  }
  const _render=render;
  render=function(){_render();syncStarTile();};

  new ResizeObserver(()=>applyShell()).observe($('lb-canvas-wrap'));
  render();
}

document.addEventListener('DOMContentLoaded', init);

// ── Click handlers named by data-on-click (see actions.js) ─────
function goBack(e) {
  if (history.length>1) { e.preventDefault(); history.back(); }
}
function pickImageFile() { $('f-img-file').click(); }
function toggleLockInInspector(id) { toggleLock(id); renderInspector(); }
