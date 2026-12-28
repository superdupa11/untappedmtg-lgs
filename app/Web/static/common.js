/* Moved from templates/layout.html, where it ran inline (Tududi 434). The sprite's URL, with its
   cache-busting version, comes from this script tag's data-sprite. */

/* What a page's script needs from the server: a <script type="application/json" id="…"> block
   filled with tojson just before the script. The CSP doesn't block it, since it never runs. */
function pageData(id) {
    return JSON.parse(document.getElementById(id).textContent);
}

/* What the signed-in user's role allows (API/handlers/permissions.py), as of this page
   load; null for a guest. It only decides what a page shows: the server checks for itself. */
const ACCESS = pageData("access-data");
const ACCESS_ORDER = ["hidden", "view", "edit"];
function can(area, level) {
    return !!ACCESS && ACCESS_ORDER.indexOf(ACCESS.areas[area]) >= ACCESS_ORDER.indexOf(level);
}
// An element's data-can: "events:edit", "admin" (the Admin role only) or "staff" (any admin page).
function canSpec(spec) {
    if (spec === "admin" || spec === "staff") return !!ACCESS && ACCESS[spec];
    return can(...spec.split(":"));
}

/* Inject the WUBRG mana-symbol sprite defs once so <use href="#mtg-mana-*">
   chips anywhere on the page can resolve them. */
fetch(document.currentScript.dataset.sprite)
    .then(r => r.text())
    .then(svg => document.body.insertAdjacentHTML('afterbegin', svg))
    .catch(() => {});

/* Identity rings and color dots for client-rendered rows — the JS copy of
   macros/components.html's seat_hex/identity_ring/color_dots. Keep the two in sync. */
const SEAT_COLORS = { W: "#f2f0e8", U: "#2196f3", B: "#4a4a4a", R: "#f44336", G: "#4caf50", C: "#9e9e9e" };
function colorChars(code) {
    const order = "WUBRGC";
    const text = Array.isArray(code) ? code.join("") : String(code || "");
    return [...new Set(text.toUpperCase())].filter(c => order.includes(c))
        .sort((a, b) => order.indexOf(a) - order.indexOf(b));
}
function identityRing(code) {
    const cs = colorChars(code);
    if (!cs.length) return "var(--border)";
    if (cs.length === 1) return SEAT_COLORS[cs[0]];
    const arc = 360 / cs.length;
    return `conic-gradient(${cs.map((c, i) => `${SEAT_COLORS[c]} ${arc * i}deg ${arc * (i + 1)}deg`).join(", ")})`;
}
function colorDots(code, size = 10) {
    const cs = colorChars(code);
    if (!cs.length) return "";
    return `<span class="cdots" style="--cdot:${size}px">${cs.map(c => `<span class="cdot" style="background:${SEAT_COLORS[c]}"></span>`).join("")}</span>`;
}

/* Artist credits for client-rendered card art: the JS copy of macros/components.html's brush_icon,
   art_credit and art_title. Keep the two in sync. */
const BRUSH_ICON = `<svg class="brush-icon" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M1 1c3.4 0 6.6 1.5 7.2 4.4L5.4 8.2C2.5 7.6 1 4.4 1 1z"/><path d="M8.9 6.1l1.6 1.6-2.8 2.8-1.6-1.6z"/><path d="M11.2 8.4l3.5 4.7a1.15 1.15 0 0 1-1.6 1.6l-4.7-3.5z"/></svg>`;
function escapeArtist(artist) {
    return String(artist).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
}
// A brush and the artist's name, or nothing when there's no artist.
function artistName(artist) {
    return artist ? BRUSH_ICON + escapeArtist(artist) : "";
}
// A boxed row under an art window. With a partner commander it swaps along with the art.
function artCredit(artist, cssClass, hasPartner = false, partnerArtist = null) {
    if (!artist && !partnerArtist) return "";
    const partner = hasPartner ? `<span class="cmdr-caption-partner">${artistName(partnerArtist)}</span>` : "";
    return `<div class="art-credit ${cssClass}"><span class="cmdr-caption-primary">${artistName(artist)}</span>${partner}</div>`;
}
// The tooltip on art too small for a caption: a title attribute, or nothing when there's no artist.
function artTitle(artist) {
    return artist ? ` title="Art by ${escapeArtist(artist)}"` : "";
}

/* Registering from "/sw.js" (not "/static/sw.js") gives it root scope, so the
   "Install app" prompt is offered on every page, not just /static/*. */
if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
}

/* Image load and error handlers, which actions.js leaves out because those events don't bubble:

     <img data-remove-on-error>          removed if it fails to load
     <img data-on-error="retryImgLoad">  retryImgLoad(img) when it fails
     <img data-on-load="markArtLoaded">  markArtLoaded(img) when it loads

   This runs before any of the page's images are parsed, so none can load or fail unheard. One can
   still do so before the page's own script has defined its function; that call waits for it. */
["load", "error"].forEach(type => document.addEventListener(type, event => {
    const img = event.target;
    if (!(img instanceof HTMLImageElement)) return;
    if (type === "error" && img.hasAttribute("data-remove-on-error")) { img.remove(); return; }
    const name = img.getAttribute("data-on-" + type);
    if (!name) return;
    if (typeof window[name] === "function") window[name](img);
    else document.addEventListener("DOMContentLoaded", () => window[name](img), { once: true });
}, true));
