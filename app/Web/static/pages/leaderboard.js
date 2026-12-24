/* Moved from templates/leaderboard.html, where it ran inline (Tududi 434). */
const LB = pageData("leaderboard-data");

// Drawer "Clear" — reset to the default board view.
window.clearPageFilters = () => { location.href = '/leaderboard?cat=overview&sub=mostWins&active=true'; };

function navToCategory(cat) {
    const active = LB.activeOnly;
    if (cat === 'overview') {
        window.location.href = `/leaderboard?cat=overview&sub=${LB.currentSub}&active=${active}`;
    } else {
        window.location.href = `/leaderboard?cat=${cat}&active=${active}`;
    }
}

/* A row's recent form is the row below it */
function toggleRecentForm(btn) {
    const open = btn.classList.toggle("open");
    btn.closest("tr").nextElementSibling.style.display = open ? "" : "none";
}
