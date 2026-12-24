/* Moved from templates/games.html, where it ran inline (Tududi 434). */
const FILTERS = pageData("games-filter-data");

/* ── BATTLE CARD FLIP ── */
function toggleCard(scene) {
    const card = scene.querySelector('.flip-card');
    card.classList.toggle('flipped');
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
        applyGameFilters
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
        applyGameFilters
    );
});

/* Result (Wins/Losses) only means anything relative to a selected Player or Deck chip —
   or to "Mine" — with none of them it degenerates into "games with any winner", identical for
   both options — so hide it, and reset it to "All", whenever nothing is chosen. */
function updateResultVisibility() {
    const group = document.getElementById('resultFilterGroup');
    const hasSelection = (mine && MINE_AVAILABLE) || selectedPlayers.length > 0 || selectedDecks.length > 0;
    group.style.display = hasSelection ? '' : 'none';
    if (!hasSelection) chipSelectOne(document.querySelector('#gameOutcomeChips [data-value=""]'));
}

function removeSelectedPlayer(id) {
    document.querySelector(`#playerChips .filter-chip[data-id="${id}"] .filter-chip-remove`)?.click();
}
function removeSelectedDeck(id) {
    document.querySelector(`#deckChips .filter-chip[data-id="${id}"] .filter-chip-remove`)?.click();
}

let mine = FILTERS.mine;
const MINE_AVAILABLE = FILTERS.mineAvailable;  // signed in, with a player
window.onMineToggled = function (next) {
    mine = next;
    applyGameFilters();
};

const GAME_SWAP_SELECTORS = ['#gameResultsArea', '#gamesResultsCount', '#gameFstrip', '#gameMobileList', '#gameMobilePagination', '#gameApplyBtn'];

/* ── Dynamic filtering (no full page reload — see dynamicFilterFetch in layout.js) ──
   Filter groups are chip buttons (see chipToggle/chipSelectOne/chipGroupValues in
   mobile-shell.js) instead of selects — the same markup serves both the mobile drawer and
   the desktop sidebar (mountFilterPanel() reparents the one DOM node between them). */
function applyGameFilters() {
    updateResultVisibility();

    const params = new URLSearchParams();
    selectedPlayers.forEach(p => params.append('player_id', p.id));
    selectedDecks.forEach(d => params.append('deck_id', d.id));

    const format = chipGroupValues('gameFormatChips')[0];
    if (format) params.set('game_format_id', format);
    const dateDays = chipGroupValues('gameDateChips')[0];
    if (dateDays) params.set('date_days', dateDays);
    const outcome = chipGroupValues('gameOutcomeChips')[0];
    if (outcome) params.set('outcome', outcome);
    params.set('mine', mine ? '1' : '0');

    const qs = params.toString();
    dynamicFilterFetch('/games' + (qs ? '?' + qs : ''), GAME_SWAP_SELECTORS);
}

function clearGameFilters() {
    selectedPlayers.length = 0;
    selectedDecks.length = 0;
    document.getElementById('playerChips').innerHTML = '';
    document.getElementById('deckChips').innerHTML = '';
    document.getElementById('filterPlayer').value = '';
    document.getElementById('filterDeck').value = '';
    chipSelectOne(document.querySelector('#gameFormatChips [data-value=""]'));
    chipSelectOne(document.querySelector('#gameDateChips [data-value=""]'));
    chipSelectOne(document.querySelector('#gameOutcomeChips [data-value=""]'));
    applyGameFilters();
}
window.clearPageFilters = clearGameFilters;

document.addEventListener('DOMContentLoaded', () => {
    bindDynamicPagination(GAME_SWAP_SELECTORS);
});

/* Filter chips, and the filter strip's ✕ buttons, which act on the chip they stand for */
function pickGameChip(el) { chipSelectOne(el); applyGameFilters(); }
function pickGameValue(groupId, value) { pickGameChip(chipByValue(groupId, value)); }
