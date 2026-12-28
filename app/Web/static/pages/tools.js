/* Moved from templates/tools.html, where it ran inline (Tududi 434). */
/* ---- Tabs ---- */
function showToolsTab(name, btn) {
    document.querySelectorAll('[id^="toolsTab-"]').forEach(el => el.style.display = "none");
    document.querySelectorAll(".tl-tab-btn").forEach(b => b.classList.remove("active"));
    document.getElementById("toolsTab-" + name).style.display = "";
    btn.classList.add("active");
}

/* ---- Simple boolean toggles (.toggle-track buttons) ---- */
function tlToggle(el) {
    el.classList.toggle("on");
}
function tlToggleOn(id) {
    return document.getElementById(id).classList.contains("on");
}

/* ---- Single deck export ---- */
function extractArchidektId(input) {
    const match = String(input || '').match(/(\d+)(?!.*\d)/);
    return match ? parseInt(match[1], 10) : null;
}
function downloadSingleExport() {
    const raw = document.getElementById('tlExportId').value.trim();
    const id = extractArchidektId(raw);
    if (!id) { toast('Enter a valid Archidekt deck ID or URL', 'error'); return; }
    const params = new URLSearchParams({
        include_sideboard: tlToggleOn('tlExportSideboardToggle'),
        include_maybeboard: tlToggleOn('tlExportMaybeboardToggle'),
        csv_file_export: true,
    });
    window.location.href = `/api/archidekt/${id}/export?${params.toString()}`;
}

/* ---- Bulk export ---- */
function togglePlayerOption(el) {
    el.classList.toggle('selected');
}
function filterPlayerPicker() {
    const term = document.getElementById('tlPlayerSearch').value.trim().toLowerCase();
    const rows = document.querySelectorAll('#tlPlayerList .tl-picker-option');
    let visibleCount = 0;
    rows.forEach(el => {
        const match = !term || el.dataset.playerName.includes(term);
        el.style.display = match ? '' : 'none';
        if (match) visibleCount++;
    });
    document.getElementById('tlPlayerNoMatch').style.display = visibleCount ? 'none' : 'block';
}
async function downloadBulkExport() {
    const ids = Array.from(document.querySelectorAll('#tlPlayerList .tl-picker-option.selected'))
        .map(el => parseInt(el.dataset.playerId, 10));
    if (!ids.length) { toast('Select at least one player', 'error'); return; }
    const delay = parseInt(document.getElementById('tlBulkDelay').value, 10) || 0;
    const params = new URLSearchParams({
        include_sideboard: tlToggleOn('tlBulkSideboardToggle'),
        include_maybeboard: tlToggleOn('tlBulkMaybeboardToggle'),
        archidekt_query_delay: delay,
    });
    const btn = document.getElementById('tlBulkExportBtn');
    const original = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Exporting…';
    try {
        const res = await fetch(`/api/archidekt/export-all?${params.toString()}`, {
            method: 'POST',
            headers: authHeaders(),
            body: JSON.stringify(ids),
        });
        if (!res.ok) throw new Error('Export failed');
        const blob = await res.blob();
        const disposition = res.headers.get('content-disposition') || '';
        const nameMatch = disposition.match(/filename="?([^"]+)"?/);
        const filename = nameMatch ? nameMatch[1] : 'archidekt-export.csv';
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
    } catch (err) {
        toast(err.message || 'Failed to export', 'error');
    } finally {
        btn.disabled = false;
        btn.textContent = original;
    }
}

/* ---- Refresh my linked decks ---- */
async function refreshMyDecks() {
    const btn = document.getElementById('tlSyncMineBtn');
    const playerId = localStorage.getItem('authPlayerId');
    if (!playerId) { toast('No player linked to your account', 'error'); return; }
    const original = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Starting…';
    try {
        const res = await fetch(`/api/archidekt/sync?player_id=${playerId}`, { method: 'POST', headers: authHeaders() });
        if (!res.ok) throw new Error('Failed to start refresh');
        toast('Started Archidekt refresh in background', 'success');
    } catch (err) {
        toast(err.message || 'Failed to start refresh', 'error');
    } finally {
        btn.disabled = false;
        btn.textContent = original;
    }
}

/* ==================================================================
   Print Cards sub-tab (merged from the former standalone /print-cards page)
   ================================================================== */
const BASIC_LANDS = new Set([
    'plains', 'island', 'swamp', 'mountain', 'forest', 'wastes',
    'snow-covered plains', 'snow-covered island', 'snow-covered swamp',
    'snow-covered mountain', 'snow-covered forest',
]);
const SECTION_HEADER_RE = /^(commander|deck|main\s*deck|mainboard|sideboard|maybeboard|companion|tokens?)s?:?$/i;

const MM_PER_IN = 25.4;
const MM_TO_PX = 96 / MM_PER_IN;
const PREVIEW_ROW_GAP_PX = 44; // extra vertical breathing room between preview rows, on top of the print spacing

const CARD_W_IN = 2.5, CARD_H_IN = 3.5;
const PAGE_W_IN = 8.5, PAGE_H_IN = 11;
const MIN_MARGIN_IN = 0.25;
const CONCURRENCY = 5;

let entries = [];
let pcOptions = { spacingMm: 0, blackCorners: false, excludeBasics: false, duplex: false };

/* ---- Options persistence ---- */
function loadOptions() {
    try {
        Object.assign(pcOptions, JSON.parse(localStorage.getItem('printCardsOptions') || '{}'));
    } catch { /* ignore malformed storage */ }
    document.getElementById('pcSpacing').value = pcOptions.spacingMm;
    document.getElementById('pcBlackCorners').checked = pcOptions.blackCorners;
    document.getElementById('pcExcludeBasics').checked = pcOptions.excludeBasics;
    document.getElementById('pcDuplex').checked = pcOptions.duplex;
    applyGutter();
}
function saveOptions() {
    localStorage.setItem('printCardsOptions', JSON.stringify(pcOptions));
}
function adjustSpacing(delta) {
    const input = document.getElementById('pcSpacing');
    input.value = Math.max(0, (parseFloat(input.value) || 0) + delta);
    onSpacingChange();
}
function onSpacingChange() {
    const input = document.getElementById('pcSpacing');
    let mm = Math.round((parseFloat(input.value) || 0) * 2) / 2;
    if (mm < 0) mm = 0;
    input.value = mm;
    pcOptions.spacingMm = mm;
    saveOptions();
    applyGutter();
}
function applyGutter() {
    const px = pcOptions.spacingMm * MM_TO_PX;
    const grid = document.getElementById('pcGrid');
    grid.style.columnGap = px + 'px';
    grid.style.rowGap = (px + PREVIEW_ROW_GAP_PX) + 'px';
}
function onBlackCornersChange() {
    pcOptions.blackCorners = document.getElementById('pcBlackCorners').checked;
    saveOptions();
    entries.forEach((entry, idx) => { if (entry.prints) updateCellImage(idx); });
}
function onExcludeBasicsChange() {
    pcOptions.excludeBasics = document.getElementById('pcExcludeBasics').checked;
    saveOptions();
    applyBasicLandFilter();
}
function onDuplexChange() {
    pcOptions.duplex = document.getElementById('pcDuplex').checked;
    saveOptions();
}

/* ---- Parsing ---- */
// One decklist line, or null when it isn't a card. `bullet`, `card` and `foil` are the line's own
// text without its printing, which is what setLinePrint() puts back together.
function parseDecklistLine(raw) {
    let line = raw.trim();
    if (!line || line.startsWith('#') || line.startsWith('//')) return null;
    const bullet = (line.match(/^[-*]\s+/) || [''])[0];
    line = line.slice(bullet.length).trim();
    if (SECTION_HEADER_RE.test(line)) return null;

    // Strip common export noise: foil flags, then a trailing {SET NUM} hint — e.g.
    // "Sol Ring {LTC 284}" — captured (not just discarded) so it can be used to pick
    // that exact printing below.
    const foil = /\s*\*F\*\s*$/i.test(line);
    line = line.replace(/\s*\*F\*\s*$/i, '').trim();
    let setCode = null, collectorNumber = null;
    const setMatch = line.match(/\s*\{\s*([A-Za-z0-9]{2,6})(?:\s+#?([^\s{}]+))?\s*\}\s*$/i);
    if (setMatch) {
        setCode = setMatch[1].toLowerCase();
        collectorNumber = setMatch[2] || null;
        line = line.slice(0, setMatch.index).trim();
    }
    // Tolerate (but don't use for selection) plain export noise like "(M11) 146" or "[LTC] 35"
    // from pasted Moxfield/Archidekt-style decklists, so the card name still resolves cleanly.
    line = line.replace(/\s*[([][A-Za-z0-9]{2,6}[)\]](\s*#?\d+[a-z]?★?)?\s*$/i, '').trim();
    if (!line) return null;

    let qty = 1, name = null, m;
    if ((m = line.match(/^(\d+)\s*[xX]?\s+(.+)$/))) {
        qty = parseInt(m[1], 10); name = m[2].trim();
    } else if ((m = line.match(/^(.+?)\s+[xX](\d+)$/))) {
        name = m[1].trim(); qty = parseInt(m[2], 10);
    } else if ((m = line.match(/^(.+?)\s+(\d+)$/))) {
        name = m[1].trim(); qty = parseInt(m[2], 10);
    } else {
        name = line;
    }
    if (!name || !qty) return null;
    return { name, qty, setCode, collectorNumber, bullet, card: line, foil };
}

function parseDecklist(text) {
    const counts = new Map();
    for (const raw of text.split(/\r?\n/)) {
        const line = parseDecklistLine(raw);
        if (!line) continue;
        const { name, qty, setCode, collectorNumber } = line;
        const key = name.toLowerCase();
        if (counts.has(key)) counts.get(key).qty += qty;
        else counts.set(key, { name, qty, setCode, collectorNumber });
    }
    return Array.from(counts.values());
}

// The decklist with every line for this card set to `print` ({SET NUM}). The rest stays as typed.
function setLinePrint(text, cardName, print) {
    const hint = `{${print.set.toUpperCase()}${print.collectorNumber ? ' ' + print.collectorNumber : ''}}`;
    return text.split(/\r?\n/).map(raw => {
        const line = parseDecklistLine(raw);
        if (!line || line.name.toLowerCase() !== cardName.toLowerCase()) return raw;
        return `${line.bullet}${line.card} ${hint}${line.foil ? ' *F*' : ''}`;
    }).join('\n');
}

/* ---- Loading / fetching ---- */
document.getElementById('pcLoadForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const parsed = parseDecklist(document.getElementById('pcDecklistInput').value);
    if (!parsed.length) { toast('No cards found in that list', 'error'); return; }
    document.getElementById('pcLoadBtn').disabled = true;
    document.getElementById('pcPrintBtn').disabled = true;
    document.getElementById('pcNotFoundList').style.display = 'none';
    document.getElementById('pcEmptyState').style.display = 'none';
    await loadCards(parsed);
    document.getElementById('pcLoadBtn').disabled = false;
});

async function loadCards(parsedList) {
    entries = parsedList.map(p => ({
        name: p.name, qty: p.qty, setCode: p.setCode || null, collectorNumber: p.collectorNumber || null,
        prints: null, selectedIndex: 0, notFound: false, rateLimited: false, previewBack: false,
    }));
    renderGrid();
    updateProgress(0, entries.length);

    let next = 0, done = 0;
    async function worker() {
        while (next < entries.length) {
            const idx = next++;
            const entry = entries[idx];
            try {
                const res = await fetch(`/api/scryfall-cache/prints?card_name=${encodeURIComponent(entry.name)}`);
                if (res.status === 503) { entry.rateLimited = true; }
                else if (!res.ok) { entry.notFound = true; }
                else {
                    entry.prints = await res.json();
                    if (entry.setCode) entry.selectedIndex = findPrintIndex(entry.prints, entry.setCode, entry.collectorNumber);
                }
            } catch {
                entry.notFound = true;
            }
            done++;
            updateProgress(done, entries.length);
            renderCell(idx);
        }
    }
    await Promise.all(Array.from({ length: Math.min(CONCURRENCY, entries.length) }, worker));
    finalizeLoad();
}

// Picks the print matching a decklist's trailing set code, preferring an exact
// set+collector-number match and falling back to set-only; -1 keeps the default (most recent).
function findPrintIndex(prints, setCode, collectorNumber) {
    if (collectorNumber) {
        const exact = prints.findIndex(p => (p.set || '').toLowerCase() === setCode
            && (p.collectorNumber || '').toLowerCase() === collectorNumber.toLowerCase());
        if (exact >= 0) return exact;
    }
    const bySet = prints.findIndex(p => (p.set || '').toLowerCase() === setCode);
    return bySet >= 0 ? bySet : 0;
}

function updateProgress(done, total) {
    const el = document.getElementById('pcLoadProgress');
    el.style.display = 'block';
    el.textContent = `Loading ${done}/${total}…`;
}

function finalizeLoad() {
    document.getElementById('pcLoadProgress').style.display = 'none';
    const notFound = entries.filter(e => e.notFound);
    const rateLimited = entries.filter(e => e.rateLimited);
    const notFoundEl = document.getElementById('pcNotFoundList');
    const messages = [];
    if (notFound.length) messages.push('Not found on Scryfall: ' + notFound.map(e => e.name).join(', '));
    if (rateLimited.length) messages.push('Rate-limited by Scryfall, reload to retry: ' + rateLimited.map(e => e.name).join(', '));
    if (messages.length) {
        notFoundEl.innerHTML = messages.map(escapeHtml).join('<br>');
        notFoundEl.style.display = 'block';
    }
    document.getElementById('pcPrintBtn').disabled = !entries.some(e => !e.notFound && !e.rateLimited);
}

/* ---- Grid rendering ---- */
function renderGrid() {
    const grid = document.getElementById('pcGrid');
    grid.innerHTML = '';
    entries.forEach((entry, idx) => {
        const cell = document.createElement('div');
        cell.className = 'pc-cell';
        cell.id = `pc-cell-${idx}`;
        cell.innerHTML = `
            <div class="pc-img-wrap"><div class="pc-spinner"></div></div>
            <div class="pc-name-row">
                <span class="pc-qty" title="Click to edit quantity" data-on-click="editQty" data-args='[${idx}]'>×${entry.qty}</span>
                <span class="pc-name" title="${escapeHtml(entry.name)}">${escapeHtml(entry.name)}</span>
            </div>
            <select class="form-select pc-version" id="pc-version-${idx}" disabled data-on-change="onVersionChange" data-args='[${idx}]'></select>
        `;
        grid.appendChild(cell);
    });
    applyBasicLandFilter();
}

function applyBasicLandFilter() {
    entries.forEach((entry, idx) => {
        const cell = document.getElementById(`pc-cell-${idx}`);
        if (!cell) return;
        const isBasic = BASIC_LANDS.has(entry.name.toLowerCase());
        cell.classList.toggle('pc-hidden', isBasic && pcOptions.excludeBasics);
    });
}

function renderCell(idx) {
    const entry = entries[idx];
    const cell = document.getElementById(`pc-cell-${idx}`);
    if (entry.rateLimited) {
        cell.classList.add('pc-notfound');
        cell.querySelector('.pc-img-wrap').innerHTML = '<div class="pc-notfound-text">Rate-limited, try reloading</div>';
        return;
    }
    if (entry.notFound) {
        cell.classList.add('pc-notfound');
        cell.querySelector('.pc-img-wrap').innerHTML = '<div class="pc-notfound-text">Not found</div>';
        return;
    }
    updateCellImage(idx);
    buildVersionOptions(idx);
}

// Scryfall's "png" rendition has transparent corners (needed so the black-corners
// canvas trick / CSS background can show through); its "large" JPEG doesn't, but is
// ~10x smaller — prefer it whenever we don't need that transparency. Routed through the
// local disk cache (/api/scryfall-cache/image) instead of Scryfall's CDN directly, so a
// given print+face+size is only ever fetched from Scryfall once, server-side, ever. The card
// name lets a cache miss read the CDN URL from the print cache instead of waiting its turn in
// the server's 2/second Scryfall API queue.
function pickImageUrl(printId, face, blackCorners, name) {
    const size = blackCorners ? 'png' : 'large';
    return `/api/scryfall-cache/image/${encodeURIComponent(printId)}?face=${face}&size=${size}&name=${encodeURIComponent(name)}`;
}

function updateCellImage(idx) {
    const entry = entries[idx];
    const print = entry.prints[entry.selectedIndex];
    const isDFC = !!print.cardFaces;
    const showBack = entry.previewBack && isDFC;
    const src = pickImageUrl(print.id, showBack ? 'back' : 'front', pcOptions.blackCorners, entry.name);

    const wrap = document.querySelector(`#pc-cell-${idx} .pc-img-wrap`);
    wrap.classList.toggle('pc-black-corners', pcOptions.blackCorners);
    wrap.innerHTML = `<img src="${src}" alt="${escapeHtml(entry.name)}">` +
        (isDFC ? `<button type="button" class="pc-flip-btn" data-on-click="flipPreview" data-args='[${idx}]' title="Preview other face">⇄</button>` : '');
}

function buildVersionOptions(idx) {
    const entry = entries[idx];
    const select = document.getElementById(`pc-version-${idx}`);
    select.innerHTML = entry.prints.map((p, i) => {
        const year = p.releasedAt ? ` · ${p.releasedAt.slice(0, 4)}` : '';
        return `<option value="${i}">${escapeHtml(p.setName || '')} (${(p.set || '').toUpperCase()}) #${escapeHtml(p.collectorNumber || '')}${year}</option>`;
    }).join('');
    select.value = entry.selectedIndex;
    select.disabled = false;
}

function onVersionChange(idx) {
    const entry = entries[idx];
    entry.selectedIndex = parseInt(document.getElementById(`pc-version-${idx}`).value, 10);
    entry.previewBack = false;
    updateCellImage(idx);
    // Keep the text in step, so loading or copying the list again keeps this version.
    const print = entry.prints[entry.selectedIndex];
    const input = document.getElementById('pcDecklistInput');
    if (print.set) input.value = setLinePrint(input.value, entry.name, print);
}

function flipPreview(idx) {
    entries[idx].previewBack = !entries[idx].previewBack;
    updateCellImage(idx);
}

function editQty(idx) {
    const entry = entries[idx];
    const val = prompt(`Quantity for ${entry.name}:`, entry.qty);
    if (val === null) return;
    const n = parseInt(val, 10);
    if (!Number.isNaN(n) && n > 0) {
        entry.qty = n;
        document.querySelector(`#pc-cell-${idx} .pc-qty`).textContent = '×' + n;
    }
}

function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str ?? '';
    return div.innerHTML;
}

/* ---- PDF generation ---- */
function computeGrid(gutterIn) {
    const cols = Math.max(1, Math.floor((PAGE_W_IN - 2 * MIN_MARGIN_IN + gutterIn) / (CARD_W_IN + gutterIn)));
    const rows = Math.max(1, Math.floor((PAGE_H_IN - 2 * MIN_MARGIN_IN + gutterIn) / (CARD_H_IN + gutterIn)));
    const usedW = cols * CARD_W_IN + (cols - 1) * gutterIn;
    const usedH = rows * CARD_H_IN + (rows - 1) * gutterIn;
    return { cols, rows, gutterIn, marginX: (PAGE_W_IN - usedW) / 2, marginY: (PAGE_H_IN - usedH) / 2 };
}

function buildPrintQueue() {
    const queue = [];
    entries.forEach(entry => {
        if (!entry.prints) return;
        if (pcOptions.excludeBasics && BASIC_LANDS.has(entry.name.toLowerCase())) return;
        const print = entry.prints[entry.selectedIndex];
        const isDFC = !!print.cardFaces;
        const front = pickImageUrl(print.id, 'front', pcOptions.blackCorners, entry.name);
        const back = isDFC ? pickImageUrl(print.id, 'back', pcOptions.blackCorners, entry.name) : null;
        for (let i = 0; i < entry.qty; i++) {
            if (isDFC && !pcOptions.duplex) {
                queue.push({ front, back: null });
                queue.push({ front: back, back: null });
            } else {
                queue.push({ front, back });
            }
        }
    });
    return queue;
}

const _imagePromiseCache = new Map();
function loadImage(url) {
    if (!_imagePromiseCache.has(url)) {
        _imagePromiseCache.set(url, new Promise((resolve, reject) => {
            const img = new Image();
            img.crossOrigin = 'anonymous';
            img.onload = () => resolve(img);
            img.onerror = reject;
            img.src = url;
        }));
    }
    return _imagePromiseCache.get(url);
}

const _renderedImageCache = new Map();
async function renderCardImage(url, blackCorners) {
    const key = url + '|' + blackCorners;
    if (_renderedImageCache.has(key)) return _renderedImageCache.get(key);
    const img = await loadImage(url);
    let result = img;
    if (blackCorners) {
        const canvas = document.createElement('canvas');
        canvas.width = img.naturalWidth;
        canvas.height = img.naturalHeight;
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = '#000';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(img, 0, 0);
        // Corners are now solid black (opaque), so the transparency that required
        // PNG is gone — re-encode as JPEG for the same size win as the non-black-corners path.
        result = canvas.toDataURL('image/jpeg', 0.92);
    }
    _renderedImageCache.set(key, result);
    return result;
}

async function buildPdf() {
    const queue = buildPrintQueue();
    if (!queue.length) { toast('No cards to print', 'error'); return; }

    const btn = document.getElementById('pcPrintBtn');
    const originalLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Building PDF…';

    try {
        const { jsPDF } = window.jspdf;
        const doc = new jsPDF({ unit: 'in', format: 'letter' });
        const grid = computeGrid(pcOptions.spacingMm / MM_PER_IN);
        const perPage = grid.cols * grid.rows;
        let firstPage = true;

        for (let pageStart = 0; pageStart < queue.length; pageStart += perPage) {
            const pageItems = queue.slice(pageStart, pageStart + perPage);
            if (!firstPage) doc.addPage(); else firstPage = false;

            for (let i = 0; i < pageItems.length; i++) {
                const item = pageItems[i];
                if (!item.front) continue;
                const col = i % grid.cols, row = Math.floor(i / grid.cols);
                const x = grid.marginX + col * (CARD_W_IN + grid.gutterIn);
                const y = grid.marginY + row * (CARD_H_IN + grid.gutterIn);
                const rendered = await renderCardImage(item.front, pcOptions.blackCorners);
                doc.addImage(rendered, 'JPEG', x, y, CARD_W_IN, CARD_H_IN);
            }

            if (pcOptions.duplex && pageItems.some(it => it.back)) {
                doc.addPage();
                for (let i = 0; i < pageItems.length; i++) {
                    const item = pageItems[i];
                    if (!item.back) continue;
                    const col = i % grid.cols, row = Math.floor(i / grid.cols);
                    const mirroredCol = grid.cols - 1 - col;
                    const x = grid.marginX + mirroredCol * (CARD_W_IN + grid.gutterIn);
                    const y = grid.marginY + row * (CARD_H_IN + grid.gutterIn);
                    const rendered = await renderCardImage(item.back, pcOptions.blackCorners);
                    doc.addImage(rendered, 'JPEG', x, y, CARD_W_IN, CARD_H_IN);
                }
            }
        }
        doc.save('proxy-cards.pdf');
    } catch (err) {
        console.error(err);
        toast('Failed to build PDF: ' + err.message, 'error');
    } finally {
        btn.disabled = false;
        btn.textContent = originalLabel;
    }
}

/* ---- Archidekt import ---- */
let archCards = [];        // merged Card[] across all successfully loaded decks
let archLoadedDecks = [];  // [{ archidektId, name }] successfully loaded, for the summary text
let archSelected = { tags: new Set(), categories: new Set() };
const ARCH_CONCURRENCY = 3;

function toggleArchDeckOption(el) {
    el.classList.toggle('selected');
    renderArchSelectedChips();
}

// "Filtering by Player and/or deck" — each whitespace-separated term must appear
// somewhere in the combined "deck name + owner name" string, in any order, so a
// search for either field alone (or both together) narrows the list correctly.
function filterArchDeckPicker() {
    const terms = document.getElementById('pcArchDeckSearch').value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const rows = document.querySelectorAll('#pcArchDeckList .pc-arch-picker-option');
    let visibleCount = 0;
    rows.forEach(el => {
        const match = !terms.length || terms.every(t => el.dataset.deckSearch.includes(t));
        el.style.display = match ? '' : 'none';
        if (match) visibleCount++;
    });
    document.getElementById('pcArchDeckNoMatch').style.display = visibleCount ? 'none' : 'block';
}

function renderArchSelectedChips() {
    const container = document.getElementById('pcArchSelectedChips');
    if (!container) return;
    const selected = Array.from(document.querySelectorAll('#pcArchDeckList .pc-arch-picker-option.selected'));
    if (!selected.length) {
        container.style.display = 'none';
        container.innerHTML = '';
        return;
    }
    container.style.display = 'flex';
    container.innerHTML = selected.map(el => {
        const archidektId = el.dataset.archidektId;
        const artUrl = el.dataset.artUrl;
        const name = el.querySelector('.pc-arch-picker-name').textContent;
        return `
            <div class="pc-arch-chip" data-archidekt-id="${archidektId}">
                ${artUrl ? `<img class="pc-arch-chip-img"${artTitle(el.dataset.artist)} src="${escapeHtml(artUrl)}" alt="" data-remove-on-error>` : ''}
                <span class="pc-arch-chip-name" title="${escapeHtml(name)}">${escapeHtml(name)}</span>
                <button type="button" class="pc-arch-chip-remove" data-on-click="removeArchDeckChip" data-args='["$el"]' title="Remove">×</button>
            </div>`;
    }).join('');
}

function removeArchDeckChip(btn) {
    const archidektId = btn.closest('.pc-arch-chip').dataset.archidektId;
    const option = document.querySelector(`#pcArchDeckList .pc-arch-picker-option[data-archidekt-id="${archidektId}"]`);
    if (option) option.classList.remove('selected');
    renderArchSelectedChips();
}

async function loadSelectedArchidektDecks() {
    const options = Array.from(document.querySelectorAll('#pcArchDeckList .pc-arch-picker-option.selected'));
    if (!options.length) { toast('Select at least one deck to import', 'error'); return; }

    const targets = options.map(el => ({
        archidektId: parseInt(el.dataset.archidektId, 10),
        name: el.querySelector('.pc-arch-picker-name').textContent,
    }));
    await loadArchidektTargets(targets);
}

async function loadArchidektTargets(targets) {
    const loadBtn = document.getElementById('pcArchLoadDecksBtn');
    const loadingEl = document.getElementById('pcArchLoading');
    document.getElementById('pcArchFilters').style.display = 'none';
    if (loadBtn) { loadBtn.disabled = true; loadBtn.textContent = 'Loading…'; }
    loadingEl.style.display = 'block';
    loadingEl.textContent = `Loading ${targets.length} deck${targets.length > 1 ? 's' : ''}…`;

    const merged = [];
    const loaded = [];
    const failed = [];
    let next = 0;
    async function worker() {
        while (next < targets.length) {
            const target = targets[next++];
            try {
                const res = await fetch(`/api/archidekt/${target.archidektId}`, { headers: authHeaders() });
                if (!res.ok) throw new Error('request failed');
                const data = await res.json();
                if (!data || !Array.isArray(data.cards)) throw new Error('malformed response');
                merged.push(...data.cards);
                loaded.push(target);
            } catch {
                failed.push(target.name);
            }
        }
    }
    await Promise.all(Array.from({ length: Math.min(ARCH_CONCURRENCY, targets.length) }, worker));

    loadingEl.style.display = 'none';
    if (loadBtn) { loadBtn.disabled = false; loadBtn.textContent = 'Load Selected Decks'; }

    if (failed.length) toast('Could not load: ' + failed.join(', '), 'error');
    if (!merged.length) return;

    archCards = merged;
    archLoadedDecks = loaded;
    renderArchidektFilters();
}

function splitColorTag(colorTag) {
    if (!colorTag) return { name: 'No tag', hex: '#666' };
    const idx = colorTag.indexOf(',');
    const name = idx === -1 ? colorTag : colorTag.slice(0, idx);
    const hex = idx === -1 ? '#666' : colorTag.slice(idx + 1);
    return { name: name || 'No tag', hex: hex || '#666' };
}

const ARCH_TOGGLE_CATEGORIES = ['Sideboard', 'Maybeboard'];

function renderArchidektFilters() {
    const tagMap = new Map(); // name -> { hex, count }
    const categoryCounts = new Map();
    for (const card of archCards) {
        const { name, hex } = splitColorTag(card.colorTag);
        const t = tagMap.get(name) || { hex, count: 0 };
        t.count++;
        tagMap.set(name, t);
        for (const cat of (card.category || [])) {
            categoryCounts.set(cat, (categoryCounts.get(cat) || 0) + 1);
        }
    }

    const tagItems = Array.from(tagMap.entries())
        .map(([name, t]) => ({ value: name, label: `${name} (${t.count})`, hex: t.hex }))
        .sort((a, b) => (a.value === 'No tag') ? -1 : (b.value === 'No tag') ? 1 : a.value.localeCompare(b.value));

    const categoryItems = Array.from(categoryCounts.entries())
        .filter(([name]) => !ARCH_TOGGLE_CATEGORIES.includes(name))
        .map(([name, count]) => ({ value: name, label: `${name} (${count})` }))
        .sort((a, b) => (a.value === 'Commander') ? -1 : (b.value === 'Commander') ? 1 : a.value.localeCompare(b.value));

    archSelected.tags = new Set(tagItems.map(t => t.value));
    archSelected.categories = new Set(categoryItems.map(c => c.value));

    renderArchPickerList('pcArchTagList', 'tag', tagItems);
    renderArchPickerList('pcArchCategoryList', 'category', categoryItems);

    document.getElementById('pcArchSideboardToggle').style.display = categoryCounts.has('Sideboard') ? 'flex' : 'none';
    document.getElementById('pcArchMaybeboardToggle').style.display = categoryCounts.has('Maybeboard') ? 'flex' : 'none';

    document.getElementById('pcArchFilters').style.display = 'block';
}

// Click-to-toggle multiselect list — same interaction pattern as join.html's player-picker.
function renderArchPickerList(containerId, group, items) {
    const list = document.getElementById(containerId);
    const selected = group === 'tag' ? archSelected.tags : archSelected.categories;
    if (!items.length) {
        list.innerHTML = '<div class="pc-arch-picker-empty">None found</div>';
        return;
    }
    list.innerHTML = '';
    items.forEach(item => {
        const el = document.createElement('div');
        el.className = 'pc-arch-picker-option' + (selected.has(item.value) ? ' selected' : '');
        el.dataset.archValue = item.value;
        el.innerHTML = `
            <div class="pc-arch-picker-check"></div>
            ${item.hex ? `<span class="pc-arch-picker-swatch" style="background:${escapeHtml(item.hex)};"></span>` : ''}
            <span class="pc-arch-picker-name">${escapeHtml(item.label)}</span>`;
        el.addEventListener('click', () => {
            if (selected.has(item.value)) { selected.delete(item.value); el.classList.remove('selected'); }
            else { selected.add(item.value); el.classList.add('selected'); }
        });
        list.appendChild(el);
    });
}

function setArchPicker(group, checked) {
    const selected = group === 'tag' ? archSelected.tags : archSelected.categories;
    const containerId = group === 'tag' ? 'pcArchTagList' : 'pcArchCategoryList';
    document.querySelectorAll(`#${containerId} .pc-arch-picker-option`).forEach(el => {
        if (checked) selected.add(el.dataset.archValue);
        else selected.delete(el.dataset.archValue);
        el.classList.toggle('selected', checked);
    });
}

function printFromArchidekt() {
    const includeSetCode = document.getElementById('pcArchIncludeSetCode').checked;
    const includeSideboard = document.getElementById('pcArchIncludeSideboard').checked;
    const includeMaybeboard = document.getElementById('pcArchIncludeMaybeboard').checked;
    const lines = [];
    for (const card of archCards) {
        const { name: tagName } = splitColorTag(card.colorTag);
        if (!archSelected.tags.has(tagName)) continue;
        const categories = card.category || [];
        const pickableCats = categories.filter(cat => !ARCH_TOGGLE_CATEGORIES.includes(cat));
        if (pickableCats.length && !pickableCats.some(cat => archSelected.categories.has(cat))) continue;
        if (!includeSideboard && categories.includes('Sideboard')) continue;
        if (!includeMaybeboard && categories.includes('Maybeboard')) continue;
        let line = `${card.quantity}x ${card.name}`;
        if (includeSetCode) {
            const setCode = (card.set && card.set.editioncode || '').toUpperCase();
            if (setCode && card.collectorId) line += ` {${setCode} ${card.collectorId}}`;
        }
        lines.push(line);
    }
    if (!lines.length) { toast('No cards match the selected tags/categories', 'error'); return; }

    document.getElementById('pcDecklistInput').value = lines.join('\n');
    collapseArchidektImport();
    document.getElementById('pcLoadForm').requestSubmit();
}

function archidektSummaryText() {
    if (!archLoadedDecks.length) return 'Import from Archidekt';
    if (archLoadedDecks.length === 1) return `Imported from Archidekt: ${archLoadedDecks[0].name}`;
    return `Imported from ${archLoadedDecks.length} Archidekt decks`;
}

function collapseArchidektImport() {
    document.getElementById('pcArchExpanded').style.display = 'none';
    document.getElementById('pcArchCollapsedSummary').textContent = archidektSummaryText();
    document.getElementById('pcArchCollapsed').style.display = 'flex';
}

function expandArchidektImport() {
    document.getElementById('pcArchExpanded').style.display = 'block';
    document.getElementById('pcArchCollapsed').style.display = 'none';
}

document.addEventListener('DOMContentLoaded', () => {
    loadOptions();
    const requestedTab = new URLSearchParams(window.location.search).get('tab');
    if (requestedTab) {
        const btn = document.querySelector(`.tl-tab-btn[data-tab="${requestedTab}"]`);
        if (btn) showToolsTab(requestedTab, btn);
    }
});
