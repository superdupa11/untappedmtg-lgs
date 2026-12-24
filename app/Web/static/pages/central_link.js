/* Moved from templates/central_link.html, where it ran inline (Tududi 434). */
document.addEventListener('DOMContentLoaded', () => {
    const token = new URLSearchParams(window.location.hash.slice(1)).get('token');
    history.replaceState(null, '', window.location.pathname);
    document.getElementById(token ? 'tokenPanel' : 'noToken').style.display = '';
    document.getElementById('tokenBox').value = token || '';
});

function copyToken() {
    const box = document.getElementById('tokenBox');
    box.select();
    if (navigator.clipboard) { navigator.clipboard.writeText(box.value); } else { document.execCommand('copy'); }
    document.getElementById('copyStatus').textContent = 'Copied!';
}

function selectToken(box) {
    box.select();
}
