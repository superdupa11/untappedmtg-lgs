/* Moved from templates/deck_leaderboard.html, where it ran inline (Tududi 434). */
// Drawer "Clear" — reset to the default board view.
window.clearPageFilters = () => { location.href = '/deck-leaderboard?cat=mostWins&active=true'; };

function navToCategory(cat) {
    const active = pageData("deck-leaderboard-data").activeOnly;
    window.location.href = `/deck-leaderboard?cat=${cat}&active=${active}`;
}
