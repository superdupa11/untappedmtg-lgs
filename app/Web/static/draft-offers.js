/* Deck drafts from UntappedMTG Central: after a player logs in, list the decks they drafted on
   Central and import only the ones they tick (API/handlers/draft_import.py). Shared by
   layout.html (a modal after signing in, and the "Import Decks from Central" menu item) and join.html
   (a panel on the Decks step). Nothing here imports anything without the player's pick: drafts
   come up in batches of up to 25, and after each import (or "Don't offer") the next batch shows.
   The first time at this store, the player confirms their email first: Central emails a code, and
   until it's typed in here Central says only whether any drafts are waiting. */
const DraftOffers = (() => {
    const STYLE = `
        .dro-head { font-size: 13px; color: var(--text-muted); margin-bottom: 12px; line-height: 1.5; }
        .dro-list { display: flex; flex-direction: column; gap: 8px; max-height: 50vh; overflow-y: auto; margin-bottom: 12px; }
        .dro-row { display: flex; gap: 10px; align-items: center; padding: 8px; border: 1px solid var(--border); border-radius: var(--radius-input, 8px); cursor: pointer; text-align: left; }
        .dro-row.off { opacity: 0.6; }
        .dro-row input { flex-shrink: 0; width: 18px; height: 18px; accent-color: var(--gold); }
        .dro-art { width: 64px; aspect-ratio: 626 / 457; object-fit: cover; background: #000; border-radius: 4px; flex-shrink: 0; }
        .dro-info { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
        .dro-name { font-weight: 700; font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .dro-sub { font-size: 12px; color: var(--text-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .dro-why { font-size: 11px; color: var(--warning, #e0a800); }
        .dro-actions { display: flex; flex-wrap: wrap; gap: 8px; }
        .dro-actions button { flex: 1 1 auto; }
        .dro-hint { font-size: 11px; color: var(--text-subtle, var(--text-muted)); margin-top: 8px; }
        .dro-fmts { margin-bottom: 12px; }
        .dro-fmts .chip.unplayed:not(.on) { opacity: 0.6; }
        .dro-code { margin-bottom: 12px; }
        .dro-code input { letter-spacing: 0.3em; text-align: center; font-size: 22px; font-family: var(--font-mono); }
        .dro-hide { display: none !important; }`;

    const WHY = {
        format_unavailable: "This store doesn't play that format",
        name_taken: "You already have a deck with this name here",
    };
    const SKIPPED = {
        already_imported: "already imported", name_taken: "you already have a deck with that name",
        format_unavailable: "format not played here",
        dismissed: "hidden at this store", not_found: "no longer on Central", invalid: "couldn't be read",
        error: "couldn't be saved",
    };
    const EMPTY = {
        disabled: "Importing decks from UntappedMTG Central is turned off at this store.",
        no_player: "Your login isn't linked to a player here yet.",
        no_email: "Confirm your email on your Edit Player page to receive decks from UntappedMTG Central.",
        not_synced: "This store hasn't shared your profile with UntappedMTG Central yet. Try again in about 15 minutes.",
        not_confirmed: "Confirm your email to see your decks from UntappedMTG Central here.",
        unreachable: "Couldn't reach UntappedMTG Central right now. Try again in a bit.",
    };

    function esc(s) {
        return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    }

    function injectStyle() {
        if (document.getElementById("draftOffersStyle")) return;
        const el = document.createElement("style");
        el.id = "draftOffersStyle";
        el.textContent = STYLE;
        document.head.appendChild(el);
    }

    /* Worth opening when something can be imported, or when rows that can't be are holding back
       more drafts behind them (only 25 show at a time), so the player can hide those, or when
       drafts are waiting behind the one-time email confirmation. */
    function worthShowing(data) {
        if (data && data.reason === "not_confirmed") return !!data.draftsWaiting;
        if (!data || !data.offers || !data.offers.length) return false;
        return data.available > 0 || data.total > data.offers.length;
    }

    // `format` (a game format code) asks Central for that format's newest 25 rather than everyone's.
    async function fetchOffers(token, format) {
        const query = format ? `?gameFormatCode=${encodeURIComponent(format)}` : "";
        try {
            const res = await fetch(`/api/central/deck-drafts/offers${query}`, { headers: { "Authorization": `Bearer ${token}` } });
            return res.ok ? await res.json() : null;
        } catch { return null; }
    }

    async function post(token, path, body) {
        const res = await fetch(`/api/central/deck-drafts/${path}`, {
            method: "POST",
            headers: { "Authorization": `Bearer ${token}`, "Content-Type": "application/json" },
            body: JSON.stringify(body),
        });
        let data = {};
        try { data = await res.json(); } catch {}
        if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Something went wrong");
        return data;
    }

    function summary(result) {
        const n = result.imported.length;
        const parts = [];
        if (n) parts.push(`Imported ${n} deck${n === 1 ? "" : "s"}`);
        for (const s of result.skipped || []) {
            parts.push(`${s.name ? `"${s.name}"` : "A deck"}: ${SKIPPED[s.reason] || "skipped"}`);
        }
        return parts.join(" · ") || "Nothing was imported";
    }

    /* The one-time email confirmation: "Email me a code", then the code box. Once confirmed, the
       picker renders in its place. */
    function renderConfirm(container, data, opts) {
        const to = data.email ? `<strong>${esc(data.email)}</strong>` : "your email";
        container.innerHTML = `
            <div class="dro-head">${data.draftsWaiting
                ? "You have decks on UntappedMTG Central waiting for you."
                : "No decks from UntappedMTG Central are waiting for you yet."}
                Before this store can show them, confirm it's you: we'll email a code to ${to}.
                You only need to do this once here.</div>
            <div class="dro-code dro-hide">
                <input class="form-input" type="text" inputmode="numeric" autocomplete="one-time-code"
                    maxlength="6" placeholder="000000" aria-label="Code from the email">
            </div>
            <div class="dro-actions">
                <button type="button" class="btn btn-primary" data-act="send">Email me a code</button>
                <button type="button" class="btn btn-primary dro-hide" data-act="confirm" disabled>Confirm</button>
                <button type="button" class="btn btn-secondary" data-act="later">Not now</button>
            </div>
            <div class="dro-hint dro-hide">Didn't get it? Check your spam folder, or
                <a href="#" data-act="resend" style="color:var(--gold);">send a new code</a>.</div>`;

        const codeBox = container.querySelector(".dro-code");
        const input = codeBox.querySelector("input");
        const sendBtn = container.querySelector('[data-act="send"]');
        const confirmBtn = container.querySelector('[data-act="confirm"]');
        const hint = container.querySelector(".dro-hint");
        const showPicker = async () => render(container, await fetchOffers(opts.token), opts);
        let sending = false;
        const send = async () => {
            if (sending) return;
            sending = true;
            sendBtn.disabled = true;
            sendBtn.textContent = "Sending…";
            try {
                const result = await post(opts.token, "send-code", {});
                if (result.confirmed) { await showPicker(); return; }
                toast(`Code sent to ${result.email || "your email"}`, "success");
                container.querySelector(".dro-head").innerHTML = `We emailed a 6-digit code to ${
                    result.email ? `<strong>${esc(result.email)}</strong>` : "you"}. Enter it here to see your decks.
                    You only need to do this once at this store.`;
                [codeBox, confirmBtn, hint].forEach(el => el.classList.remove("dro-hide"));
                sendBtn.classList.add("dro-hide");
                input.value = "";
                confirmBtn.disabled = true;
                input.focus();
            } catch (err) {
                toast(err.message, "error");
            } finally {
                sending = false;
                sendBtn.disabled = false;
                sendBtn.textContent = "Email me a code";
            }
        };
        const checkCode = async () => {
            if (input.value.length !== 6 || confirmBtn.disabled) return;
            confirmBtn.disabled = true;
            confirmBtn.textContent = "Checking…";
            try {
                await post(opts.token, "confirm", { code: input.value });
                toast("Email confirmed", "success");
                await showPicker();
            } catch (err) {
                toast(err.message, "error");
                confirmBtn.disabled = false;
                confirmBtn.textContent = "Confirm";
                input.select();
            }
        };
        sendBtn.addEventListener("click", send);
        container.querySelector('[data-act="resend"]').addEventListener("click", e => { e.preventDefault(); send(); });
        input.addEventListener("input", () => {
            input.value = input.value.replace(/\D/g, "").slice(0, 6);
            confirmBtn.disabled = input.value.length !== 6;
        });
        input.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); checkCode(); } });
        confirmBtn.addEventListener("click", checkCode);
        container.querySelector('[data-act="later"]').addEventListener("click", () => opts.onClose && opts.onClose());
    }

    /* Renders the picker into `container`. opts: { token, onImported(result, more), onClose() }.
       `more` is true when another batch is waiting; it's already rendered into `container`. */
    function render(container, data, opts) {
        injectStyle();
        if (data && data.reason === "not_confirmed") {
            renderConfirm(container, data, opts);
            return;
        }
        if (!data || !data.offers || !data.offers.length) {
            const msg = data && data.reason ? EMPTY[data.reason] : (data ? "No decks from UntappedMTG Central waiting for you." : EMPTY.unreachable);
            container.innerHTML = `<div class="dro-head">${esc(msg || "No decks from UntappedMTG Central waiting for you.")}</div>`;
            return;
        }
        const limit = Math.max(1, data.maxPerImport || 1);
        const formats = data.formats || [];
        const current = data.gameFormatCode || null;
        const fmtLabel = f => f.name || f.code;
        const currentFmt = current && formats.find(f => f.code.toLowerCase() === current.toLowerCase());
        const more = data.total > data.offers.length
            ? ` Showing ${data.offers.length} at a time, newest first; the rest come up after these.` : "";
        // Format chips once there's more than one format to pick from (or a filter to clear).
        const allCount = formats.reduce((n, f) => n + f.count, 0);
        const chips = formats.length > 1 || current ? `<div class="chips dro-fmts">
                <button type="button" class="chip${current ? "" : " on"}" data-fmt="">All · ${allCount || data.total}</button>
                ${formats.map(f => `<button type="button" class="chip${f.playedHere ? "" : " unplayed"}${
                    current && f.code.toLowerCase() === current.toLowerCase() ? " on" : ""}" data-fmt="${esc(f.code)}"${
                    f.playedHere ? "" : ` title="This store doesn't play this format"`}>${esc(fmtLabel(f))} · ${f.count}</button>`).join("")}
            </div>` : "";
        const fmtWord = current ? `${esc(currentFmt ? fmtLabel(currentFmt) : current)} ` : "";
        container.innerHTML = `
            <div class="dro-head">You have ${data.total} ${fmtWord}deck${data.total === 1 ? "" : "s"} on UntappedMTG Central
                that ${data.total === 1 ? "isn't" : "aren't"} here yet. Tick the ones you want.${more}</div>
            ${chips}
            <div class="dro-list">${data.offers.map(o => {
                const art = o.commanderScryfallId
                    ? `<img class="dro-art" src="/api/scryfall-cache/image/${esc(o.commanderScryfallId)}?size=art_crop&face=${o.commanderImageFace === "back" ? "back" : "front"}" alt="" loading="lazy">`
                    : `<span class="dro-art"></span>`;
                const cmdr = [o.commanderName, o.commander2Name].filter(Boolean).join(" + ");
                return `<label class="dro-row${o.importable ? "" : " off"}">
                    <input type="checkbox" value="${esc(o.draftUuid)}" data-importable="${o.importable ? 1 : 0}">
                    ${art}
                    <span class="dro-info">
                        <span class="dro-name">${esc(o.name)}</span>
                        <span class="dro-sub">${esc(o.gameFormatName || o.gameFormatCode || "")}${cmdr ? " · " + esc(cmdr) : ""}</span>
                        ${o.importable ? "" : `<span class="dro-why">${esc(WHY[o.reason] || "Can't be imported here")}</span>`}
                    </span>
                </label>`;
            }).join("")}</div>
            <div class="dro-actions">
                <button type="button" class="btn btn-secondary" data-act="all">Select all</button>
                <button type="button" class="btn btn-primary" data-act="import" disabled>Import selected</button>
                <button type="button" class="btn btn-secondary" data-act="later">Not now</button>
                <button type="button" class="btn btn-secondary" data-act="dismiss" disabled>Don't offer these here</button>
            </div>
            <div class="dro-hint">You can import up to ${limit} at a time. Imported decks are yours to edit here like any other deck.${
                data.offers.some(o => !o.importable) ? " Decks that can't be imported here can still be ticked and hidden with \"Don't offer these here\"." : ""}</div>`;

        // Every row can be ticked (to hide it with "Don't offer"), but only importable rows are
        // imported, and only those count toward the per-import cap. Select all ticks importable
        // rows only, so it can't lead to hiding decks the player could have imported.
        const boxes = [...container.querySelectorAll(".dro-list input")];
        const importable = boxes.filter(b => b.dataset.importable === "1");
        const importBtn = container.querySelector('[data-act="import"]');
        const dismissBtn = container.querySelector('[data-act="dismiss"]');
        const allBtn = container.querySelector('[data-act="all"]');
        const picked = () => boxes.filter(b => b.checked).map(b => b.value);
        const pickedImportable = () => importable.filter(b => b.checked).map(b => b.value);
        const fullCount = () => Math.min(limit, importable.length);
        const sync = () => {
            const n = pickedImportable().length, all = picked().length;
            importable.forEach(b => { if (!b.checked) b.disabled = n >= limit; });
            importBtn.disabled = n === 0 || n > limit;
            dismissBtn.disabled = all === 0;
            importBtn.textContent = n ? `Import ${n}` : "Import selected";
            allBtn.disabled = !importable.length;
            allBtn.textContent = n && n === fullCount() ? "Clear" : "Select all";
        };
        boxes.forEach(b => b.addEventListener("change", sync));
        allBtn.addEventListener("click", () => {
            if (pickedImportable().length === fullCount()) boxes.forEach(b => { b.checked = false; });
            else importable.forEach((b, i) => { b.checked = i < limit; });
            sync();
        });
        sync();

        container.querySelectorAll(".dro-fmts .chip").forEach(chip => chip.addEventListener("click", async () => {
            if (chip.classList.contains("on")) return;
            container.querySelectorAll(".dro-fmts .chip").forEach(c => { c.disabled = true; });
            const next = await fetchOffers(opts.token, chip.dataset.fmt || null);
            if (next) { render(container, next, opts); return; }
            toast(EMPTY.unreachable, "error");
            container.querySelectorAll(".dro-fmts .chip").forEach(c => { c.disabled = false; });
        }));

        // After an import or dismiss, show the next batch in place if there is one: the same format
        // while it has drafts left, then everything else.
        const finish = async (result) => {
            let next = await fetchOffers(opts.token, current);
            if (current && !(next && next.offers && next.offers.length)) next = await fetchOffers(opts.token);
            const moreWaiting = worthShowing(next);
            if (moreWaiting) render(container, next, opts);
            opts.onImported && opts.onImported(result, moreWaiting);
        };

        container.querySelector('[data-act="later"]').addEventListener("click", () => opts.onClose && opts.onClose());
        importBtn.addEventListener("click", async () => {
            importBtn.disabled = dismissBtn.disabled = true;
            importBtn.textContent = "Importing…";
            try {
                const result = await post(opts.token, "import", { draftUuids: pickedImportable() });
                toast(summary(result), result.imported.length ? "success" : "error");
                await finish(result);
            } catch (err) {
                toast(err.message, "error");
                sync();
            }
        });
        dismissBtn.addEventListener("click", async () => {
            importBtn.disabled = dismissBtn.disabled = true;
            try {
                await post(opts.token, "dismiss", { draftUuids: picked() });
                toast("Those decks won't be offered here again.", "success");
                await finish({ imported: [], skipped: [] });
            } catch (err) {
                toast(err.message, "error");
                sync();
            }
        });
    }

    return { fetchOffers, render, worthShowing };
})();
