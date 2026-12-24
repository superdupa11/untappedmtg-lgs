import asyncio
import os
from datetime import datetime
from typing import Optional
from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import FileResponse
from API.handlers.config import APP_FILES_DIR
from API.handlers.logs import Logging
from fastapi.exceptions import HTTPException
import API.handlers.sql_handler as sql
import requests
from API.classes.c_auth import get_current_active_user, UserDB
from API.classes.c_deck import Deck
from API.classes.c_archidekt_decks import get_deck_objects, in_deck_rule, ArchidektDeck
import API.handlers.decklist_refresh as decklist_refresh
from API.handlers.deck_color_identity import color_identities, pick_color_identity
from API.handlers.central_decklists import deck_ids_with_lists
from API.classes.c_archidekt_decks import Card
from .decks import get_decks


## TODO implement report export email service for longer running reports like GET /archidekt/decks/export


ARCHIDEKT_EXPORT_DIR = str(APP_FILES_DIR / "Exports" / "Archidekt_Export")

logger = Logging()
router = APIRouter(prefix="/api/archidekt", tags=['Archidekt'])

# Same value as ARCH_CONCURRENCY in tools.html's client-side Archidekt import - both fetch
# individual decks from https://archidekt.com/api/decks/{id}/, and this level of concurrency is
# confirmed to not trigger rate-limiting there for realistic (single-digit to low-dozens) batch
# sizes. Archidekt has no official rate-limit docs (it's an undocumented beta API) - developers
# have informally cited figures ranging from ~40 to ~80 requests/minute on their own forum, so
# _fetch_archidekt_deck() below reacts to an actual 429 rather than this constant trying to
# calculate a precise safe ceiling for a number Archidekt itself hasn't committed to.
ARCHIDEKT_EXPORT_CONCURRENCY = 3
ARCHIDEKT_429_BACKOFF = 30


async def _fetch_archidekt_deck(archidekt_id: int, timeout: int = 5) -> dict:
    """Fetches https://archidekt.com/api/decks/{id}/, backing off once on a 429 instead of
    treating it as "deck not found" - mirrors scryfall_get()'s reactive backoff-and-retry in
    routers/scryfall.py. Without this, a rate-limited deck during a concurrent bulk export would
    silently vanish from the CSV (a KeyError on the 429 body's missing 'cards' field gets caught
    upstream and logged as a generic failure) instead of retrying."""
    response = await asyncio.to_thread(requests.get, f'https://archidekt.com/api/decks/{archidekt_id}/', timeout=timeout)
    if response.status_code == 429:
        logger.error(f"Archidekt rate-limited (429) on deck {archidekt_id}; backing off {ARCHIDEKT_429_BACKOFF}s and retrying once")
        await asyncio.sleep(ARCHIDEKT_429_BACKOFF)
        response = await asyncio.to_thread(requests.get, f'https://archidekt.com/api/decks/{archidekt_id}/', timeout=timeout)
        if response.status_code == 429:
            raise HTTPException(503, "Archidekt is rate-limiting requests right now — try again shortly")
    return response.json()


def _mainboard_cards(a_deck: ArchidektDeck) -> list[Card]:
    """a_deck's cards that Archidekt counts in the deck (in_deck_rule: the commander and main
    deck, by each card's first category), excluding Tokens."""
    in_deck = in_deck_rule(a_deck.categories)
    return [card for card in a_deck.cards if "Token" not in card.types and in_deck(card.categories)]


@router.get("/{archidekt_id}")
async def get_archidekt_info(archidekt_id: int):
    logger.info(f"GET /archidekt/{archidekt_id}")

    if archidekt_id == 1:
        raise HTTPException(404, "ArchidektID not set!")
    deck = await _fetch_archidekt_deck(archidekt_id)
    a_deck = get_deck_objects(deck)
    return a_deck.export_dict()


async def sync_deck_cards(deck_id: int, a_deck: ArchidektDeck) -> bool:
    """Persist a_deck's mainboard (the cards Archidekt counts in the deck, excluding Tokens)
    into DeckCards, aggregated by name since the same card can appear under multiple prints/foils.
    This and handlers/central_decklists.py (a deck whose list is kept on UntappedMTG Central, which
    this then leaves alone) are the only places a deck's card list is stored locally -- everywhere
    else it's parsed transiently from the live Archidekt response and discarded.

    Each aggregated row also captures the *first-encountered* printing (ScryfallID/SetCode/Finish)
    for that name. A card rarely appears twice under different prints in the same decklist (most
    formats are 1-of), so "first encountered" is an acceptable approximation rather than tracking
    every printing per name. Finish is 'foil' or 'normal'.

    Also captures the card's Archidekt color tag (the "label" field, e.g. "Have,#37d67a") - a
    player-defined colored tag they can assign per card in Archidekt."""
    card_totals: dict[str, dict] = {}
    for card in _mainboard_cards(a_deck):
        entry = card_totals.setdefault(card.name, {
            "quantity": 0, "isCommander": False,
            "scryfallId": card.scryfallId,
            "setCode": str(card.set.get("editioncode", "")).upper() or None,
            "finish": "foil" if card.foil else "normal",
            "colorTag": card.colorTag or None,
        })
        entry["quantity"] += card.quantity
        if "Commander" in card.categories:
            entry["isCommander"] = True

    now = datetime.now()
    rows = [
        (deck_id, name, info["quantity"], info["isCommander"], now,
         info["scryfallId"], info["setCode"], info["finish"], info["colorTag"])
        for name, info in card_totals.items()
    ]
    return await sql.replace_deck_cards(deck_id, rows)


async def _missing_color_identity_id(deck: dict, a_deck: ArchidektDeck) -> int | None:
    """IdentityID for a deck saved without a color identity, picked from its Archidekt list by
    handlers/deck_color_identity.py's rule: its Commander-category cards, else a color term in its
    name, else its lands. None when none of those gives one."""
    cards = _mainboard_cards(a_deck)
    commanders = [card.colorIdentity for card in cards if "Commander" in card.categories]
    if deck["commanderScryfallId"] and not commanders:
        # A commander deck whose list doesn't mark its commander. Its lands can be narrower than
        # the commander's identity, so this is left for the owner to pick on the deck page.
        return None
    identity_ids, codes_by_name = await color_identities()
    code, source = pick_color_identity(deck["name"], commanders,
                                       [card.producedMana for card in cards if "Land" in card.types], codes_by_name)
    if not code:
        return None
    logger.info(f"Archidekt sync: DeckID={deck['deckId']} had no color identity; set {code} from its {source}")
    return identity_ids[code]


async def _deck_to_sync(deck_id: int, user: UserDB) -> dict:
    """The deck, if `user` may sync it: its owner, or a role that edits decks."""
    rows = await sql.select("SELECT d.DeckID, d.OwnerID FROM Decks d WHERE d.DeckID = ?",
                            headers=["deckId", "ownerId"], params=(deck_id,))
    if not rows:
        raise HTTPException(404, "DeckID not found!")
    if not user.can("decks", "edit") and (user.player_id is None or user.player_id != rows[0]["ownerId"]):
        raise HTTPException(403, "You can only sync your own decks")
    return rows[0]


@router.post("/decks/{deck_id}/sync")
async def sync_deck_now(deck_id: int, current_user: UserDB = Depends(get_current_active_user)):
    """The deck page's Sync now (Archidekt source phase 3), for the deck's owner and the Admin
    role: through UntappedMTG Central when this store syncs with it, else from Archidekt directly
    (handlers/decklist_refresh.py). Answers {status, message, via, ...}."""
    await _deck_to_sync(deck_id, current_user)
    logger.info(f"POST /archidekt/decks/{deck_id}/sync | user={current_user.username}")
    result = (await decklist_refresh.sync_decks([deck_id])).get(deck_id)
    if result is None:
        raise HTTPException(404, "DeckID not found!")
    return result


@router.post("/{archidekt_id}/decks/{deck_id}/update")
async def post_archidekt_info(archidekt_id: int, deck_id: int, current_user: UserDB = Depends(get_current_active_user)):
    """The deck's Sync now, as POST /decks/{deck_id}/sync: the deck's own Archidekt link is read
    (through Central when this store syncs with it), whatever `archidekt_id` says. Kept for older
    callers; it used to read `archidekt_id` straight from Archidekt, and skip a deck whose list
    comes from Central."""
    logger.info(f"POST /archidekt/{archidekt_id}/decks/{deck_id}/update")
    if archidekt_id == 1:
        raise HTTPException(404, "ArchidektID not set!")
    return await sync_deck_now(deck_id, current_user)


async def pull_deck(archidekt_id: int, deck_id: int):
    """This store's own read of a deck from Archidekt: its cost, an empty color identity, its card
    list (DeckCards) and legality. For decks with no list from UntappedMTG Central only
    (handlers/decklist_refresh.py decides): a Central list is kept in step by Central, and an
    Archidekt read here would leave DeckCards and that list disagreeing."""
    if archidekt_id == 1:
        raise HTTPException(404, "ArchidektID not set!")

    rows = await sql.select(
        "SELECT d.DeckID, d.Name, d.ColorIdentityID, d.CommanderImageScryfallID FROM Decks d WHERE d.DeckID = ?",
        headers=['deckId', 'name', 'colorIdentityId', 'commanderScryfallId'], params=(int(deck_id),))
    if not rows:
        raise HTTPException(404, "DeckID not found!")
    if deck_id in await deck_ids_with_lists():
        return {"message": "This deck's card list comes from UntappedMTG Central, so Archidekt wasn't read here.",
                "skipped": True}

    deck = await _fetch_archidekt_deck(archidekt_id)
    try:
        deck['cards']
    except KeyError as exc:
        raise HTTPException(404, "Archidekt DeckID not found or Deck sharing is not public!")

    a_deck = get_deck_objects(deck)
    deck = Deck()
    # Description is deliberately left alone - it's the owner's own text (or one carried over
    # from a Central deck draft), and this re-runs on every Archidekt sync (scheduled and "Sync
    # My Decks"), so writing Archidekt's deck name into it would wipe any hand-written description.
    patch_dict = {
        "cost": a_deck.cost
    }
    # Only an empty color identity is filled, so one picked on the create or deck page stays put.
    if rows[0]['colorIdentityId'] is None and (color_identity_id := await _missing_color_identity_id(rows[0], a_deck)):
        patch_dict["colorIdentityID"] = color_identity_id
    if not await deck.patch_deck(deck_id, patch_dict):
        raise HTTPException(500, "Error occured with the update")

    await sync_deck_cards(deck_id, a_deck)
    await deck.validate_and_cache_legality(deck_id)
    return {"message": "Archidekt info updated!"}


@router.get("/{archidekt_id}/export")
async def get_archidekt_export(archidekt_id: int, include_sideboard:bool=False, include_maybeboard:bool=False, csv_file_export:bool=True):
    logger.info(f"GET /archidekt/{archidekt_id}/export")
    if archidekt_id == 1:
        raise HTTPException(404, "ArchidektID not set!")
    deck = await _fetch_archidekt_deck(archidekt_id)
    try:
        deck['cards']
    except KeyError as exc:
        raise HTTPException(404, "Archidekt DeckID not found or Deck sharing is not public!")
    a_deck = get_deck_objects(deck)
    deck = Deck()
    cards = []
    for card in a_deck.cards.copy():
        if card.colorTag != "Have,#37d67a":
            continue
        if "Token" in card.types:
            continue
        if not include_maybeboard and "Maybeboard" in card.categories:
            continue
        if not include_sideboard and "Sideboard" in card.categories:
            continue
        cards.append(card)
    a_deck.cards = cards
    if csv_file_export:
        os.makedirs(ARCHIDEKT_EXPORT_DIR, exist_ok=True)
        with open(f'{ARCHIDEKT_EXPORT_DIR}/Archidekt Export - ArchidektID {archidekt_id}.csv','w+') as file:
            csv_rows = []
            for card in a_deck.cards:
                if card.foil:
                    foil = 'foil'
                else:
                    foil = 'normal'
                csv_rows.append(f""""{card.name}",{str(card.set.get('editioncode','')).upper()},{card.set.get('editionname','')},{card.collectorId},{foil},{card.rarity},{card.quantity},,{card.scryfallId},,FALSE,FALSE,near_mint,en,USD""")
            sorted_rows = sorted(csv_rows, key=lambda c: str(c).split(',')[0])
            sorted_rows.insert(0, 'Name,Set code, Set name, Collector number, Foil, Rarity, Quantity, ManaBox ID, Scryfall ID, Purchase price, Misprint, Altered, Condition, Language, Purchase price currency')
            for row in sorted_rows:
                file.write(f"{row}\n")
        return FileResponse(f'{ARCHIDEKT_EXPORT_DIR}/Archidekt Export - ArchidektID {archidekt_id}.csv', media_type="text/plain", filename=f'Archidekt Export - ArchidektID {archidekt_id}.csv')
    else:
        return a_deck.__dict__


@router.post("/sync")
async def update_decks(btasks: BackgroundTasks, current_user: UserDB = Depends(get_current_active_user),
                        archidekt_query_delay:int = 5, active_decks_only:bool = True, player_id: Optional[int] = None):
    """Sync My Decks, in the background. Players can only sync their own linked decks -
    `player_id` is forced to their own PlayerID regardless of what's passed, so only staff can
    trigger a full every-player sweep (player_id omitted) or target someone else's decks. One
    player's decks go through UntappedMTG Central when this store syncs with it
    (decklist_refresh.sync_player_decks); the full sweep pulls Central's lists and reads the rest
    from Archidekt (decklist_refresh.sync_all)."""
    # Server Maintenance has a button for the full sweep.
    if not (current_user.can("decks", "edit") or current_user.can("maintenance", "edit")):
        player_id = current_user.player_id
        if player_id is None:
            raise HTTPException(403, "Your account isn't linked to a player")
    logger.info(f"/archidekt/sync | player_id={player_id}")
    if player_id is None:
        btasks.add_task(decklist_refresh.sync_all, delay=archidekt_query_delay, active_only=active_decks_only)
    else:
        btasks.add_task(decklist_refresh.sync_player_decks, owner_id=player_id, active_only=active_decks_only,
                        delay=archidekt_query_delay)
    return {"message": "Started Archidekt updates background task"}


@router.get("/{archidekt_id}/missing-cards")
async def get_missing_cards(archidekt_id:int, include_sideboard:bool=False, include_maybeboard:bool=False):
    logger.info(f"GET /archidekt/{archidekt_id}/missing-cards")
    if archidekt_id == 1:
        raise HTTPException(404, "ArchidektID not set!")
    deck = await _fetch_archidekt_deck(archidekt_id)
    try:
        cards:list[Card] = get_deck_objects(deck).cards
    except KeyError as exc:
        raise HTTPException(404, "Archidekt DeckID not found or Deck sharing is not public!")
    missing_cards = []
    for card in cards:
        if card.colorTag == "Have,#37d67a":
            continue
        if "Token" in card.types:
            continue
        if not include_maybeboard and "Maybeboard" in card.categories:
            continue
        if not include_sideboard and "Sideboard" in card.categories:
            continue
        missing_cards.append(card)
    return sorted(missing_cards, key=lambda c: (c.types[0], c.name))


@router.post("/export-all")
async def get_archidekt_export_all(deck_owner_ids:list[int], include_sideboard:bool=False, include_maybeboard:bool=False, archidekt_query_delay:int=0):
    logger.info("POST /archidekt/export-all")
    owner_ids_str = ', '.join(str(do) for do in deck_owner_ids)

    targets: list[tuple[int, int]] = []  # (archidektId, deckId)
    for do in deck_owner_ids:
        decks:list[dict] = await get_decks(active=True, owner_id=do)
        for d in decks:
            archidekt_id = d.get('archidektId', 1)
            if archidekt_id == 1:
                logger.error(f"ArchidektId not set for DeckID={d.get('deckId')}")
                continue
            targets.append((archidekt_id, d.get('deckId')))

    # Fetch decks with bounded concurrency instead of one at a time with a fixed sleep between
    # each - the old sequential approach took ~18s for 12 decks; measured against Archidekt's
    # real API, ARCHIDEKT_EXPORT_CONCURRENCY-at-a-time takes ~1.5s for the same 12, with no
    # rate-limiting observed for that batch size. Mirrors ARCH_CONCURRENCY in tools.html's
    # Archidekt import flow, which already solves this same problem for loading decks into the
    # print-proxy list. A very large export (tens of decks in one call, informally near
    # Archidekt's own ~40-80/min figures) can still trip their limiter - _fetch_archidekt_deck()
    # backs off and retries a 429 rather than silently dropping that deck from the CSV, and
    # `archidekt_query_delay` (default 0, exposed as "Extra delay per deck" on /tools) lets an
    # admin proactively slow down a known-large export instead of relying on the reactive backoff.
    sem = asyncio.Semaphore(ARCHIDEKT_EXPORT_CONCURRENCY)

    async def fetch_one(archidekt_id: int, deck_id: int) -> list[Card] | None:
        async with sem:
            if archidekt_query_delay:
                await asyncio.sleep(archidekt_query_delay)
            try:
                response = await get_archidekt_export(archidekt_id, include_sideboard, include_maybeboard, False)
                return response.get('cards')
            except Exception as exc:
                logger.error(f"Archidekt export-all: failed to export DeckID={deck_id} ArchidektID={archidekt_id}: {exc}")
                return None

    results = await asyncio.gather(*(fetch_one(a_id, d_id) for a_id, d_id in targets))
    deck_lists = [deck_list for deck_list in results if deck_list]
    os.makedirs(ARCHIDEKT_EXPORT_DIR, exist_ok=True)
    with open(f'{ARCHIDEKT_EXPORT_DIR}/Archidekt Export - OwnerIDs {owner_ids_str}.csv','w+') as file:
        csv_rows = []
        for deck_list in deck_lists:
            for card in deck_list:
                if card.foil:
                    foil = 'foil'
                else:
                    foil = 'normal'
                csv_rows.append(f""""{card.name}",{str(card.set.get('editioncode','')).upper()},"{card.set.get('editionname','')}",{card.collectorId},{foil},{card.rarity},{card.quantity},,{card.scryfallId},,FALSE,FALSE,near_mint,en,USD""")
        sorted_rows = sorted(csv_rows, key=lambda c: str(c).split(',')[0])
        sorted_rows.insert(0, 'Name,Set code, Set name, Collector number, Foil, Rarity, Quantity, ManaBox ID, Scryfall ID, Purchase price, Misprint, Altered, Condition, Language, Purchase price currency')
        for row in sorted_rows:
            file.write(f"{row}\n")
    return FileResponse(f'{ARCHIDEKT_EXPORT_DIR}/Archidekt Export - OwnerIDs {owner_ids_str}.csv', media_type="text/plain", filename=f'Archidekt Export - OwnerIDs {owner_ids_str}.csv')
