/* Moved from templates/decks.html, where it ran inline (Tududi 434). */
/* Back from a deck's page, every card is its own view-transition layer, painted over the one
   shrinking back into the grid. Lift that deck's layer on top (deck_detail.html does the same on
   the way in). Needs the Navigation API to know the deck; without it the card still morphs. */
addEventListener('pagereveal', e => {
    const from = e.viewTransition && window.navigation?.activation?.from?.url;
    const deck = from && new URL(from).pathname.match(/^\/decks\/(\d+)$/);
    if (!deck) return;
    const style = document.createElement('style');
    style.textContent = `::view-transition-group(deck-${deck[1]}) { z-index: 1; }`;
    document.head.append(style);
});
