/* Moved from templates/deck_edit.html, where it ran inline (Tududi 434). */
const DECK = pageData("deck-edit-data");
const COLOR_IDENTITIES = DECK.colorIdentities;
let hasExistingPartner = DECK.hasPartner;

// A card-art <img> now points at this app's own /api/scryfall-cache/image proxy
// (same-origin) — its first request for a given print+face+size still has to fetch+cache
// from Scryfall live (up to ~20s) and can occasionally fail if that live lookup hiccups.
// Retry a couple times with backoff instead of leaving the <img> permanently broken until
// the user manually refreshes the page.
function retryImgLoad(img) {
    const src = img.getAttribute("src");
    if (!src) return;
    // Counted per picture, so picking another print gets its own retries.
    if (img.dataset.retrySrc !== src) {
        img.dataset.retrySrc = src;
        img.dataset.retries = "0";
    }
    const retries = parseInt(img.dataset.retries, 10);
    if (retries >= 3) return;
    img.dataset.retries = retries + 1;
    img.removeAttribute("src");
    // Another print may have been picked while this waited: leave that one alone.
    setTimeout(() => { if (!img.hasAttribute("src")) img.src = src; }, 600 * (retries + 1));
}

// Routed through this app's local disk cache instead of hitting Scryfall's CDN directly
// from the browser, so a given print+face+size is only ever fetched from Scryfall once,
// server-side, ever (see get_cached_image() in routers/scryfall.py). Mirrors tools.html's
// pickImageUrl() helper.
function scryfallCacheUrl(scryfallId, size, face = "front") {
    return `/api/scryfall-cache/image/${encodeURIComponent(scryfallId)}?face=${face}&size=${size}`;
}

let scryfallCard = { 1: null, 2: null };
let searchTimer = { 1: null, 2: null };
// Keeps the Color Identity dropdown on both commanders' colors (commander-colors.js).
const colors = commanderColors({
    identities: COLOR_IDENTITIES,
    select: document.getElementById("colorIdentityId"),
    note: document.getElementById("colorIdentityNote"),
    saved: {
        1: { scryfallId: DECK.scryfallId1 },
        2: hasExistingPartner ? { scryfallId: DECK.scryfallId2 } : null,
    },
});
// Each slot's art as saved, shown until a print is picked in that slot's search box.
let currentArt = { 1: DECK.artUrl1, 2: DECK.artUrl2 };
const currentArtist = { 1: DECK.artist1, 2: DECK.artist2 };

// Commander art only ever comes from a Scryfall print picked in the search box - there's no
// free-form image URL, so a deck's art is always a real Magic card. This is the print Save
// records for a slot, or null to leave that slot's art as it is.
function pendingArt(slot) {
    const card = scryfallCard[slot];
    if (!card) return null;
    const print = card._selectedPrint;
    const imageUrl = print?.image_uris?.normal || card.image_uris?.normal || card.card_faces?.[0]?.image_uris?.normal;
    if (!imageUrl) return null;
    return {
        imageUrl,
        name: card.name,
        artist: print?.artist || card.artist || "",
        setCode: print?.set || card.set || "",
        previewUrl: scryfallCacheUrl(print?.id || card.id, "art_crop", print?._face || "front"),
    };
}

function showArtPreview(slot) {
    const art = pendingArt(slot);
    const src = art ? art.previewUrl : currentArt[slot];
    const img = document.getElementById(`artPreview${slot}`);
    if (src) {
        img.src = src;
        img.style.display = "";
    } else {
        img.removeAttribute("src");
        img.style.display = "none";
    }
    document.getElementById(`artPreviewNote${slot}`).textContent = art ? "Saves with this deck"
        : src ? "Current art — pick a card and print above to change it" : "No art set — pick a card and print above";
    document.getElementById(`artPreviewCredit${slot}`).innerHTML = src ? artistName(art ? art.artist : currentArtist[slot]) : "";
}

function debouncedSearch(slot) {
    clearTimeout(searchTimer[slot]);
    const q = document.getElementById(`scryfallQuery${slot}`).value.trim();
    const dropdown = document.getElementById(`scryfallDropdown${slot}`);
    document.getElementById(`scryfallClearBtn${slot}`).style.display = q.length ? "block" : "none";
    if (q.length < 2) {
        dropdown.style.display = "none";
        document.getElementById(`scryfallError${slot}`).style.display = "none";
        document.getElementById(`scryfallResult${slot}`).style.display = "none";
        return;
    }
    searchTimer[slot] = setTimeout(() => searchScryfall(slot), 350);
}

function clearScryfall(slot) {
    clearTimeout(searchTimer[slot]);
    scryfallCard[slot] = null;
    colors.unpick(slot);
    document.getElementById(`scryfallQuery${slot}`).value = "";
    document.getElementById(`scryfallClearBtn${slot}`).style.display = "none";
    document.getElementById(`scryfallDropdown${slot}`).style.display = "none";
    document.getElementById(`scryfallError${slot}`).style.display = "none";
    document.getElementById(`scryfallResult${slot}`).style.display = "none";
    document.getElementById(`artSelectorWrap${slot}`).style.display = "none";
    document.getElementById(`artSelector${slot}`).innerHTML = "";
    showArtPreview(slot);
}

async function searchScryfall(slot) {
    const q = document.getElementById(`scryfallQuery${slot}`).value.trim();
    if (!q) return;
    const errEl = document.getElementById(`scryfallError${slot}`);
    const dropdown = document.getElementById(`scryfallDropdown${slot}`);
    errEl.style.display = "none";

    try {
        const res = await fetch(`https://api.scryfall.com/cards/search?q=name:*${encodeURIComponent(q)}*&order=name&unique=cards`);
        if (!res.ok) {
            dropdown.style.display = "none";
            errEl.textContent = "No cards found";
            errEl.style.display = "block";
            return;
        }
        const data = await res.json();
        const cards = (data.data || []).slice(0, 12);
        if (cards.length === 0) {
            dropdown.style.display = "none";
            errEl.textContent = "No cards found";
            errEl.style.display = "block";
            return;
        }
        dropdown.innerHTML = cards.map((c, i) =>
            `<div data-idx="${i}" data-on-click="selectCard" data-args='[${slot}, ${i}]' style="padding:10px 14px;cursor:pointer;font-size:14px;border-bottom:1px solid var(--border);transition:background .12s;" class="hover-tint"
               >
                <span style="font-weight:500;">${c.name}</span>
                <span style="color:var(--text-secondary);font-size:12px;margin-left:8px;">${c.type_line || ""}</span>
            </div>`
        ).join("");
        dropdown._cards = cards;
        const rect = document.getElementById(`scryfallQuery${slot}`).getBoundingClientRect();
        dropdown.style.top = (rect.bottom + 4) + "px";
        dropdown.style.left = rect.left + "px";
        dropdown.style.width = rect.width + "px";
        dropdown.style.display = "block";
    } catch (err) {
        dropdown.style.display = "none";
        errEl.textContent = "Search failed — check your connection";
        errEl.style.display = "block";
    }
}

async function selectCard(slot, idx) {
    const dropdown = document.getElementById(`scryfallDropdown${slot}`);
    const card = dropdown._cards[idx];
    dropdown.style.display = "none";
    document.getElementById(`scryfallQuery${slot}`).value = card.name;
    scryfallCard[slot] = card;
    colors.pick(slot, card.color_identity);

    document.getElementById(`scryfallCardName${slot}`).textContent = card.name;
    document.getElementById(`scryfallType${slot}`).textContent = card.type_line || "";
    document.getElementById(`scryfallMana${slot}`).textContent = card.mana_cost || "—";
    document.getElementById(`scryfallCmc${slot}`).textContent = card.cmc ?? "—";

    document.getElementById(`scryfallImg${slot}`).src = scryfallCacheUrl(card.id, "art_crop");
    document.getElementById(`scryfallArtist${slot}`).innerHTML = artistName(card.artist);
    document.getElementById(`scryfallResult${slot}`).style.display = "block";
    showArtPreview(slot);

    await loadArtPrints(slot, card);
}

async function loadArtPrints(slot, card) {
    const wrap = document.getElementById(`artSelectorWrap${slot}`);
    const grid = document.getElementById(`artSelector${slot}`);
    const loading = document.getElementById(`artLoading${slot}`);
    wrap.style.display = "block";
    grid.innerHTML = "";
    loading.style.display = "block";

    try {
        const res = await fetch(card.prints_search_uri + "&order=released");
        const data = await res.json();
        // Removed or changed while this loaded: selectArt() would bring the old card back.
        if (scryfallCard[slot]?.id !== card.id) return;
        loading.style.display = "none";
        const prints = artOptions(data.data || []);
        if (prints.length === 0) { wrap.style.display = "none"; return; }

        grid.innerHTML = prints.map((p, i) =>
            `<div id="art${slot}_${i}" data-on-click="selectArt" data-args='[${slot}, ${i}]' title="${p.set_name} (${p.released_at?.slice(0,4) || ''})${p._face === 'back' ? ' — back' : ''}${p.artist ? ` · Art by ${escapeArtist(p.artist)}` : ''}"
                style="cursor:pointer;border-radius:6px;overflow:hidden;border:2px solid transparent;flex-shrink:0;transition:border-color .15s,transform .15s;" class="hover-grow">
                <img src="${scryfallCacheUrl(p.id, 'art_crop', p._face)}" data-on-error="retryImgLoad" style="width:72px;height:52px;object-fit:cover;display:block;">
            </div>`
        ).join("");
        grid._prints = prints;
        selectArt(slot, 0);
    } catch {
        loading.textContent = "Could not load prints";
    }
}

function selectArt(slot, idx) {
    const grid = document.getElementById(`artSelector${slot}`);
    const print = grid._prints[idx];
    grid.querySelectorAll(`[id^='art${slot}_']`).forEach(el => el.style.borderColor = "transparent");
    document.getElementById(`art${slot}_${idx}`).style.borderColor = "var(--gold-edge)";
    document.getElementById(`scryfallImg${slot}`).src = scryfallCacheUrl(print.id, "art_crop", print._face);
    document.getElementById(`scryfallArtist${slot}`).innerHTML = artistName(print.artist);
    scryfallCard[slot] = { ...scryfallCard[slot], _selectedPrint: print };
    showArtPreview(slot);
}

// One art option per print, except reversible cards (e.g. Secret Lair double-sided reprints),
// whose two faces are the same card with different illustrations - those get a tile per face.
// Each option has the chosen face's image_uris/artist flattened onto it, so pendingArt() can
// read selectedPrint.image_uris/artist without caring which face was picked. Transform/MDFC
// backs are a different card, so those only offer the front face.
function artOptions(prints) {
    const options = [];
    for (const p of prints) {
        const faces = p.card_faces || [];
        if (p.image_uris?.art_crop) {
            options.push({ ...p, _face: "front" });
        } else if (faces[0]?.image_uris?.art_crop) {
            const faceCount = p.layout === "reversible_card" ? Math.min(faces.length, 2) : 1;
            for (let f = 0; f < faceCount; f++) {
                if (!faces[f]?.image_uris?.art_crop) continue;
                options.push({ ...p, image_uris: faces[f].image_uris, artist: faces[f].artist || p.artist,
                               _face: f === 0 ? "front" : "back" });
            }
        }
    }
    return options;
}

document.addEventListener("click", (e) => {
    [1, 2].forEach(slot => {
        const dropdown = document.getElementById(`scryfallDropdown${slot}`);
        if (dropdown && !e.target.closest(`#scryfallQuery${slot}`) && !e.target.closest(`#scryfallDropdown${slot}`)) {
            dropdown.style.display = "none";
        }
    });
});

function autofillFromScryfall(slot) {
    const card = scryfallCard[slot];
    if (!card) return;
    colors.pick(slot, card.color_identity);
    if (slot === 1) {
        document.getElementById("manaCost").value = card.mana_cost || "";
        document.getElementById("cmc").value = card.cmc != null ? card.cmc : "";
    }
}

function togglePartnerSection() {
    document.getElementById("partnerSection").style.display = "block";
    document.getElementById("partnerToggleBtn").style.display = "none";
}

async function removePartnerSection() {
    if (hasExistingPartner) {
        try {
            const res = await fetch(`/api/decks/${DECK.deckId}/commander-image?slot=2`, {
                method: 'DELETE', headers: authHeaders()
            });
            if (!res.ok) { toast('Failed to remove partner commander', 'error'); return; }
            hasExistingPartner = false;
            currentArt[2] = null;
            toast('Partner commander removed', 'success');
            // The partner is already gone from the deck, so its colors go now too, not on Save.
            const colorIdentityId = await colors.removeSavedPartner();
            if (colorIdentityId !== null) {
                const colorRes = await fetch(`/api/decks/${DECK.deckId}`, {
                    method: 'PATCH', headers: authHeaders(), body: JSON.stringify({ colorIdentityId })
                }).catch(() => null);
                if (!colorRes?.ok) toast("The partner's colors are still on the deck. Save to update them.", 'error');
            }
        } catch {
            toast('Failed to remove partner commander', 'error');
            return;
        }
    }
    clearScryfall(2);
    document.getElementById("partnerSection").style.display = "none";
    document.getElementById("partnerToggleBtn").style.display = "";
}

function checkEditAccess() {
    const token = localStorage.getItem("authToken");
    if (!token || isTokenExpired(token)) {
        window.location.href = `/decks/${DECK.deckId}`;
        return;
    }
    const myPlayerId = parseInt(localStorage.getItem("authPlayerId") || "0", 10);
    if (!can("decks", "edit") && myPlayerId !== DECK.ownerId) {
        window.location.href = `/decks/${DECK.deckId}`;
    }
}
document.addEventListener("DOMContentLoaded", checkEditAccess);
document.addEventListener("DOMContentLoaded", () => { showArtPreview(1); showArtPreview(2); });

async function submitEdit(e) {
    e.preventDefault();
    const btn = document.getElementById('saveBtn');
    const errEl = document.getElementById('formError');
    btn.textContent = 'Saving…';
    btn.disabled = true;
    errEl.style.display = 'none';

    if (!await colors.settle()) {
        errEl.textContent = "Couldn't look up both commanders' colors. Check the Color Identity, then save again.";
        errEl.style.display = 'block';
        btn.textContent = 'Save Changes';
        btn.disabled = false;
        return;
    }

    const payload = {
        name: document.getElementById('name').value.trim(),
        description: document.getElementById('description').value.trim(),
        gameFormatId: parseInt(document.getElementById('gameFormatId').value),
        ownerId: String(document.getElementById('ownerId').value),
        active: document.querySelector('input[name="active"]:checked').value === 'true',
    };

    const archidektRaw = document.getElementById('archidektId').value;
    if (archidektRaw) payload.archidektId = String(archidektRaw);

    const costRaw = document.getElementById('cost').value;
    if (costRaw) payload.cost = parseFloat(costRaw);

    const colorIdentityRaw = document.getElementById('colorIdentityId').value;
    if (colorIdentityRaw) payload.colorIdentityId = parseInt(colorIdentityRaw);

    const manaCostRaw = document.getElementById('manaCost').value.trim();
    if (manaCostRaw) payload.manaCost = manaCostRaw;

    const cmcRaw = document.getElementById('cmc').value;
    if (cmcRaw !== '') payload.cmc = parseFloat(cmcRaw);

    try {
        const res = await fetch(`/api/decks/${DECK.deckId}`, {
            method: 'PATCH',
            headers: authHeaders(),
            body: JSON.stringify(payload)
        });
        if (!res.ok) {
            if (res.status === 401) { toast('Please sign in first', 'error'); return; }
            const data = await res.json();
            throw new Error(data.detail || 'Update failed');
        }

        // A slot's art is only sent once a card is picked in its search box (pendingArt()) -
        // the partner commander's name comes from that pick too.
        const failedArt = [];
        for (const slot of [1, 2]) {
            const art = pendingArt(slot);
            if (!art) continue;
            let imgUrl = `/api/decks/${DECK.deckId}/commander-image?image_url=${encodeURIComponent(art.imageUrl)}`;
            if (slot === 2) imgUrl += `&slot=2&name=${encodeURIComponent(art.name)}`;
            if (art.artist) imgUrl += `&artist=${encodeURIComponent(art.artist)}`;
            if (art.setCode) imgUrl += `&set_code=${encodeURIComponent(art.setCode)}`;
            const imgRes = await fetch(imgUrl, { method: 'POST', headers: authHeaders() });
            if (!imgRes.ok) failedArt.push(slot === 1 ? 'commander' : 'partner commander');
        }
        // Stay on the page, so the pick isn't lost and Save can be tried again.
        if (failedArt.length) {
            throw new Error(`The deck's details were saved, but the ${failedArt.join(' and ')} wasn't. Try saving again.`);
        }

        toast('Deck updated', 'success');
        setTimeout(() => window.location.href = `/decks/${DECK.deckId}`, 800);
    } catch (err) {
        errEl.textContent = err.message || 'Failed to update deck';
        errEl.style.display = 'block';
        btn.textContent = 'Save Changes';
        btn.disabled = false;
    }
}
