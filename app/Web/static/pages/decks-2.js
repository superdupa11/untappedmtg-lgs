/* Moved from templates/decks.html, where it ran inline (Tududi 434). */
const FILTERS = pageData("decks-filter-data");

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

function initDeckImageFallback() {
document.querySelectorAll('.v3-art').forEach(wrap => {
    const bg = wrap.style.backgroundImage;
    const match = bg && bg.match(/url\(['"]?([^'"]+)['"]?\)/);
    if (!match) return;
    const img = new Image();
    img.onload = () => {
        const ph = wrap.querySelector('.deck-card-placeholder');
        if (ph) ph.style.display = 'none';
    };
    img.src = match[1];
});
}
document.addEventListener("DOMContentLoaded", initDeckImageFallback);

function flipDeckCard(e, btn) {
    e.preventDefault();
    e.stopPropagation();
    btn.closest('.v3-art-flip, .art-flip')?.classList.toggle('flipped');
}

/* ── Player/Deck chip multi-select (see makeChipAutocomplete in layout.js) ── */
const PLAYERS = FILTERS.allPlayers;
const DECKS   = FILTERS.allDecks;

let selectedPlayers = FILTERS.filterPlayers.map(p => ({ id: p.id, label: p.label }));
let selectedDecks   = FILTERS.filterDecks.map(d => ({ id: d.id, label: d.label }));

/* Deferred to DOMContentLoaded: makeChipAutocomplete() lives in layout.js, which
   layout.html loads after this page's own content block — calling it at top level
   here would throw ReferenceError since this script runs before that one exists. */
document.addEventListener('DOMContentLoaded', () => {
    makeChipAutocomplete(
        document.getElementById('filterPlayer'),
        document.getElementById('playerDropdown'),
        document.getElementById('playerChips'),
        PLAYERS,
        p => p.displayName || p.playerName,
        null,
        p => p.playerId,
        selectedPlayers,
        applyDeckFilters
    );

    makeChipAutocomplete(
        document.getElementById('filterDeck'),
        document.getElementById('deckDropdown'),
        document.getElementById('deckChips'),
        DECKS,
        d => d.name,
        d => d.ownerDisplayName || d.ownerName || '',
        d => d.deckId,
        selectedDecks,
        applyDeckFilters
    );
});

/* ── Dynamic filtering (no full page reload — see dynamicFilterFetch in layout.js) ──
   Filter groups are chip buttons (see chipToggle/chipSelectOne/chipGroupValues in
   mobile-shell.js) instead of checkboxes/selects — the same markup serves both the mobile
   drawer and the desktop sidebar (mountFilterPanel() reparents the one DOM node between
   them), so there's only ever one selection to read. */
const DECK_SWAP_SELECTORS = ['#deckResultsArea', '#decksResultsCount', '#deckFstrip', '#deckApplyBtn'];

function removeSelectedPlayer(id) {
    document.querySelector(`#playerChips .filter-chip[data-id="${id}"] .filter-chip-remove`)?.click();
}
function removeSelectedDeck(id) {
    document.querySelector(`#deckChips .filter-chip[data-id="${id}"] .filter-chip-remove`)?.click();
}

let mine = FILTERS.mine;
window.onMineToggled = function (next) {
    mine = next;
    applyDeckFilters();
};

function applyDeckFilters() {
    const params = new URLSearchParams();
    if (chipGroupValues('deckStatusChips').includes('inactive')) params.set('all', '1');
    selectedPlayers.forEach(p => params.append('player_id', p.id));
    selectedDecks.forEach(d => params.append('deck_id', d.id));
    chipGroupValues('deckFormatChips').forEach(v => params.append('format_id', v));
    chipGroupValues('deckColorChips').forEach(v => params.append('color', v));
    const sort = chipGroupValues('deckSortChips')[0] || 'name';
    if (sort !== 'name') params.set('sort', sort);
    params.set('mine', mine ? '1' : '0');

    const qs = params.toString();
    dynamicFilterFetch('/decks' + (qs ? '?' + qs : ''), DECK_SWAP_SELECTORS, () => {
        applyDeckEditControls();
        initDeckImageFallback();
    });
}

function clearDeckFilters() {
    chipSelectOne(document.querySelector('#deckStatusChips [data-value="active"]'));
    chipSelectOne(document.querySelector('#deckSortChips [data-value="name"]'));
    selectedPlayers.length = 0;
    selectedDecks.length = 0;
    document.getElementById('playerChips').innerHTML = '';
    document.getElementById('deckChips').innerHTML = '';
    document.getElementById('filterPlayer').value = '';
    document.getElementById('filterDeck').value = '';
    applyDeckFilters();
}
window.clearPageFilters = clearDeckFilters;

document.addEventListener('DOMContentLoaded', () => {
    bindDynamicPagination(DECK_SWAP_SELECTORS, () => {
        applyDeckEditControls();
        initDeckImageFallback();
    });
});

/* Filter chips, and the filter strip's ✕ buttons, which act on the chip they stand for */
function pickDeckChip(el) { chipSelectOne(el); applyDeckFilters(); }
function pickDeckValue(groupId, value) { pickDeckChip(chipByValue(groupId, value)); }
function toggleDeckChip(el) { chipToggle(el); applyDeckFilters(); }
function toggleDeckValue(groupId, value) { toggleDeckChip(chipByValue(groupId, value)); }
function sortDecksByWinRate() {
    pickDeckValue("deckSortChips", "winrate");
    closeShell();
}
