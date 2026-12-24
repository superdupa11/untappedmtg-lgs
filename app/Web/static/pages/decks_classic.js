/* Moved from templates/decks_classic.html, where it ran inline (Tududi 434). */
const PAGE_SIZE = 25;
let visibleCount = PAGE_SIZE;
let currentFilter = '';

// Hide art placeholders for decks that have images
document.querySelectorAll('.classic-deck-art').forEach(wrap => {
    const bg = wrap.style.backgroundImage;
    const match = bg && bg.match(/url\(['"]?([^'"]+)['"]?\)/);
    if (!match) return;
    const img = new Image();
    img.onload = () => {
        const ph = wrap.querySelector('.classic-deck-art-placeholder');
        if (ph) ph.style.display = 'none';
    };
    img.src = match[1];
});

function applyView() {
    const term = currentFilter;
    const cards = Array.from(document.querySelectorAll('#deckGrid .classic-deck-card'));
    const matched = cards.filter(c => !term || (c.dataset.owner || '').includes(term));
    const unmatched = cards.filter(c => term && !(c.dataset.owner || '').includes(term));

    unmatched.forEach(c => c.style.display = 'none');
    const limit = term ? Infinity : visibleCount;
    matched.forEach((c, i) => { c.style.display = i < limit ? '' : 'none'; });

    document.getElementById('noResults').style.display = matched.length === 0 ? '' : 'none';

    const n = matched.length;
    document.getElementById('deckSubtitle').textContent =
        `${n} deck${n !== 1 ? 's' : ''}${term ? ` matching "${term}"` : ''}`;

    const wrap = document.getElementById('viewMoreWrap');
    const remaining = matched.length - Math.min(visibleCount, matched.length);
    if (!term && matched.length > visibleCount) {
        wrap.style.display = '';
        document.getElementById('viewMoreBtn').textContent = `View More (${remaining} remaining)`;
        document.getElementById('deckCount').textContent = `Showing ${Math.min(visibleCount, matched.length)} of ${matched.length} decks`;
    } else {
        wrap.style.display = 'none';
    }
}

function showMore() { visibleCount += PAGE_SIZE; applyView(); }
function filterDecks(query) { currentFilter = query.trim().toLowerCase(); visibleCount = PAGE_SIZE; applyView(); }

applyView();
