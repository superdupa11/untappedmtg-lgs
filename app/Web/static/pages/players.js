/* Moved from templates/players.html, where it ran inline (Tududi 434). */
function initPlayerCardEffects() {
    document.querySelectorAll('.pw-card').forEach(card => {
        const art = card.querySelector('.pw-art');
        const initials = card.querySelector('.pw-initials');
        if (art) {
            const bg = art.style.backgroundImage;
            if (bg) {
                const match = bg.match(/url\(['"]?([^'"]+)['"]?\)/);
                if (match) {
                    const img = new Image();
                    img.onload = () => { if (initials) initials.style.display = 'none'; };
                    img.src = match[1];
                }
            }
        }
    });
}
document.addEventListener("DOMContentLoaded", initPlayerCardEffects);

/* ── Dynamic filtering (no full page reload — see dynamicFilterFetch in layout.js) ──
   Filter groups are chip buttons (see chipToggle/chipSelectOne/chipGroupValues in
   mobile-shell.js) instead of checkboxes/selects — the same markup serves both the
   mobile drawer and the desktop sidebar (mountFilterPanel() reparents the one DOM node
   between them). */
const PLAYER_SWAP_SELECTORS = ['#playerResultsArea', '#playersResultsCount', '#playerFstrip', '#playerApplyBtn'];

function applyPlayerFilters() {
    const params = new URLSearchParams();
    if (chipGroupValues('playerStatusChips').includes('inactive')) params.set('all', '1');
    const search = document.getElementById('playerSearch').value.trim();
    if (search) params.set('search', search);
    chipGroupValues('playerColorChips').forEach(v => params.append('color', v));
    const sort = chipGroupValues('playerSortChips')[0] || 'name';
    if (sort !== 'name') params.set('sort', sort);

    const qs = params.toString();
    dynamicFilterFetch('/players' + (qs ? '?' + qs : ''), PLAYER_SWAP_SELECTORS, initPlayerCardEffects);
}

function clearPlayerFilters() {
    chipSelectOne(document.querySelector('#playerStatusChips [data-value="active"]'));
    chipSelectOne(document.querySelector('#playerSortChips [data-value="name"]'));
    document.getElementById('playerSearch').value = '';
    applyPlayerFilters();
}
window.clearPageFilters = clearPlayerFilters;

let _playerSearchDebounce = null;
function onPlayerSearchInput() {
    clearTimeout(_playerSearchDebounce);
    _playerSearchDebounce = setTimeout(applyPlayerFilters, 350);
}

document.addEventListener('DOMContentLoaded', () => {
    bindDynamicPagination(PLAYER_SWAP_SELECTORS, initPlayerCardEffects);
});

function openCreatePlayer() {
    document.getElementById("createPlayerModal").classList.add("open");
    setTimeout(() => document.getElementById("newPlayerName").focus(), 100);
}

function closeCreatePlayer() {
    document.getElementById("createPlayerModal").classList.remove("open");
    clearNewFavCard();
}

let newFavoriteCard = { name: null, scryfallId: null, artist: null, setCode: null };
let newFavCardSearchTimer = null;

function debouncedNewFavCardSearch() {
    clearTimeout(newFavCardSearchTimer);
    const q = document.getElementById("newFavCardQuery").value.trim();
    if (q.length < 2) {
        document.getElementById("newFavCardDropdown").style.display = "none";
        return;
    }
    newFavCardSearchTimer = setTimeout(searchNewFavCard, 350);
}

async function searchNewFavCard() {
    const q = document.getElementById("newFavCardQuery").value.trim();
    if (!q) return;
    const dropdown = document.getElementById("newFavCardDropdown");
    try {
        const res = await fetch(`https://api.scryfall.com/cards/search?q=name:*${encodeURIComponent(q)}*&order=name&unique=cards`);
        if (!res.ok) { dropdown.style.display = "none"; return; }
        const data = await res.json();
        const cards = (data.data || []).slice(0, 12);
        if (cards.length === 0) { dropdown.style.display = "none"; return; }
        dropdown.innerHTML = "";
        cards.forEach(c => {
            const el = document.createElement("div");
            el.textContent = c.name;
            el.style.cssText = "padding:10px 14px;cursor:pointer;font-size:14px;border-bottom:1px solid var(--border);";
            el.addEventListener("mouseenter", () => el.style.background = "var(--surface-3)");
            el.addEventListener("mouseleave", () => el.style.background = "");
            el.addEventListener("mousedown", e => {
                e.preventDefault();
                selectNewFavCard(c);
                dropdown.style.display = "none";
            });
            dropdown.appendChild(el);
        });
        const rect = document.getElementById("newFavCardQuery").getBoundingClientRect();
        dropdown.style.top = (rect.bottom + 4) + "px";
        dropdown.style.left = rect.left + "px";
        dropdown.style.width = rect.width + "px";
        dropdown.style.display = "block";
    } catch {
        dropdown.style.display = "none";
    }
}

function selectNewFavCard(card) {
    newFavoriteCard = { name: card.name, scryfallId: card.id, artist: card.artist || null, setCode: card.set || null };
    document.getElementById("newFavCardQuery").value = card.name;
    // Served through this app's own image proxy - the CSP's img-src doesn't allow Scryfall's CDN.
    const hasArt = card.image_uris?.art_crop || card.card_faces?.[0]?.image_uris?.art_crop;
    document.getElementById("newFavCardImg").src = hasArt ? `/api/scryfall-cache/image/${card.id}?size=art_crop&face=front` : "";
    document.getElementById("newFavCardImg").title = card.artist ? `Art by ${card.artist}` : "";
    document.getElementById("newFavCardName").textContent = card.name;
    document.getElementById("newFavCardPreview").style.display = "flex";
}

function clearNewFavCard() {
    newFavoriteCard = { name: null, scryfallId: null, artist: null, setCode: null };
    document.getElementById("newFavCardQuery").value = "";
    document.getElementById("newFavCardPreview").style.display = "none";
    document.getElementById("newFavCardDropdown").style.display = "none";
}

document.addEventListener("click", e => {
    if (!e.target.closest("#newFavCardQuery") && !e.target.closest("#newFavCardDropdown")) {
        document.getElementById("newFavCardDropdown").style.display = "none";
    }
});

async function submitCreatePlayer(e) {
    e.preventDefault();
    const name = document.getElementById("newPlayerName").value.trim();
    if (!name) return;
    const activeVal = document.querySelector('input[name="newActive"]:checked').value === 'true';
    const colorRaw = document.getElementById("newFavoriteColorIdentityId").value;
    const payload = { playerName: name, active: activeVal };
    if (newFavoriteCard.name) payload.favoriteCardName = newFavoriteCard.name;
    if (newFavoriteCard.scryfallId) payload.favoriteCardScryfallId = newFavoriteCard.scryfallId;
    if (newFavoriteCard.artist) payload.favoriteCardArtist = newFavoriteCard.artist;
    if (newFavoriteCard.setCode) payload.favoriteCardSetCode = newFavoriteCard.setCode;
    if (colorRaw) payload.favoriteColorIdentityId = parseInt(colorRaw, 10);
    try {
        const res = await fetch("/api/players", {
            method: "POST",
            headers: authHeaders(),
            body: JSON.stringify(payload)
        });
        if (!res.ok) {
            if (res.status === 401) { toast("Please sign in first", "error"); return; }
            throw new Error("Request failed");
        }
        toast(`${name} added!`, "success");
        closeCreatePlayer();
        setTimeout(() => location.reload(), 800);
    } catch (err) {
        toast(err.message || "Failed to add player", "error");
    }
}

async function deactivatePlayer(btn) {
    const id = btn.dataset.id;
    const name = btn.dataset.name;
    if (!confirm(`Mark "${name}" as inactive?`)) return;
    try {
        const res = await fetch(`/api/players/${id}`, {
            method: "PATCH",
            headers: authHeaders(),
            body: JSON.stringify({ active: false })
        });
        if (!res.ok) {
            if (res.status === 401) { toast("Please sign in first", "error"); return; }
            throw new Error("Update failed");
        }
        toast(`${name} marked inactive`, "success");
        setTimeout(() => location.reload(), 800);
    } catch (err) {
        toast(err.message || "Failed to update player", "error");
    }
}

/* Filter chips, and the filter strip's ✕ buttons, which act on the chip they stand for */
function pickPlayerChip(el) { chipSelectOne(el); applyPlayerFilters(); }
function pickPlayerValue(groupId, value) { pickPlayerChip(chipByValue(groupId, value)); }
function togglePlayerChip(el) { chipToggle(el); applyPlayerFilters(); }
function togglePlayerValue(groupId, value) { togglePlayerChip(chipByValue(groupId, value)); }
function sortPlayersByElo() {
    pickPlayerValue("playerSortChips", "elo");
    closeShell();
}
function clearPlayerSearch() {
    document.getElementById("playerSearch").value = "";
    applyPlayerFilters();
}
