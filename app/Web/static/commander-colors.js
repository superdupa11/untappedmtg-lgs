// Keeps a deck form's Color Identity dropdown on the combined colors of its commander (slot 1) and
// partner (slot 2). Used by decks_create.html and deck_edit.html.
//
// The dropdown changes only when a commander is picked, changed or removed, so a color identity
// chosen by hand stays until then.
function commanderColors({ identities, select, note, saved = {}, lookup = scryfallColors }) {
    // Commanders already on the deck: { scryfallId } per slot, or null for an empty one. A
    // commander saved without a Scryfall ID has colors nobody can look up, which isn't the same
    // as having none.
    const savedCards = { 1: saved[1] || null, 2: saved[2] || null };
    const picked = { 1: null, 2: null };
    const lookups = {};
    let savedValue = select.value;
    let latest = 0;             // the newest update; an older one that finishes late is ignored
    let working = Promise.resolve(true);

    function savedColors(slot) {
        const card = savedCards[slot];
        if (!card) return Promise.resolve([]);
        if (!card.scryfallId) return Promise.reject(new Error("No Scryfall ID"));
        const id = card.scryfallId;
        if (!lookups[id]) {
            lookups[id] = lookup(id);
            lookups[id].catch(() => { delete lookups[id]; });  // so the next change tries again
        }
        return lookups[id];
    }

    function identityFor(colorLists) {
        const key = code => [...new Set(code)].sort().join("");
        const code = key(colorLists.flat()) || "C";  // colorless is its own identity
        const match = identities.find(ci => key(ci.identityCode) === code);
        return match ? match.identityId : null;
    }

    function showNote(failed) {
        note.textContent = failed ? "Couldn't look up both commanders' colors. Check this is right before saving." : "";
        note.style.display = failed ? "block" : "none";
    }

    async function update() {
        const mine = ++latest;
        if (!picked[1] && !picked[2]) {
            select.value = savedValue;
            showNote(false);
            return true;
        }
        let id = null;
        try {
            id = identityFor(await Promise.all([1, 2].map(slot => picked[slot] || savedColors(slot))));
        } catch { /* one is unknown: leave the dropdown alone rather than save half the colors */ }
        if (mine !== latest) return true;
        if (id !== null) select.value = id;
        showNote(id === null);
        return id !== null;
    }

    // Chosen by hand: drop any lookup still running, and don't hold up Save for one that failed.
    select.addEventListener("change", () => {
        latest++;
        working = Promise.resolve(true);
        showNote(false);
    });
    // Look these up now, so the first change doesn't wait on Scryfall.
    [1, 2].forEach(slot => savedColors(slot).catch(() => {}));

    return {
        pick(slot, colors) {
            picked[slot] = colors || [];
            return working = update();
        },
        // Drops a pick that hasn't been saved. The slot goes back to the commander saved there.
        unpick(slot) {
            if (!picked[slot]) return working;
            picked[slot] = null;
            return working = update();
        },
        // The partner saved on the deck was just removed from it. Resolves to the identity of the
        // commander left on the deck, for the caller to save, or null if it can't be looked up.
        async removeSavedPartner() {
            savedCards[2] = null;
            picked[2] = null;
            let id = null;
            try {
                id = identityFor([await savedColors(1)]);
            } catch { /* reported below */ }
            if (id !== null) savedValue = id;
            await (working = update());
            if (id === null && !picked[1]) showNote(true);
            return id;
        },
        // Waits for a color lookup still running. False if it failed, so Save can stop once and
        // let the note be read.
        async settle() {
            const ok = await working;
            working = Promise.resolve(true);
            return ok;
        },
    };
}

async function scryfallColors(scryfallId) {
    const res = await fetch(`https://api.scryfall.com/cards/${encodeURIComponent(scryfallId)}`,
                            { signal: AbortSignal.timeout(10000) });
    if (!res.ok) throw new Error(`Scryfall ${res.status}`);
    const card = await res.json();
    if (!Array.isArray(card.color_identity)) throw new Error("No color identity");
    return card.color_identity;
}
