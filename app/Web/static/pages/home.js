/* Moved from templates/home.html, where it ran inline (Tududi 434). */
function toggleCard(scene) {
    scene.querySelector('.flip-card').classList.toggle('flipped');
}

// Hide initials on player Planeswalker cards once their art loads
document.querySelectorAll('.pw-card[data-name]').forEach(card => {
    const art = card.querySelector('.pw-art');
    const initials = card.querySelector('.pw-initials');
    if (art && art.style.backgroundImage) {
        const match = art.style.backgroundImage.match(/url\(['"]?([^'"]+)['"]?\)/);
        if (match) {
            const img = new Image();
            img.onload = () => { if (initials) initials.style.display = 'none'; };
            img.src = match[1];
        }
    }
});

// Hide art placeholders for decks that have images
document.querySelectorAll('.v3-art').forEach(wrap => {
    const bg = wrap.style.backgroundImage;
    const match = bg && bg.match(/url\(['"]?([^'"]+)['"]?\)/);
    if (!match) return;
    const img = new Image();
    img.onload = () => {
        const placeholder = wrap.querySelector('.deck-card-placeholder');
        if (placeholder) placeholder.style.display = 'none';
    };
    img.src = match[1];
});
