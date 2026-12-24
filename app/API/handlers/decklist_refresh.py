"""Sync now for this store's decks (Archidekt source phase 3): the deck page's Sync now, Sync My
Decks (POST /api/archidekt/sync) and POST /api/archidekt/{id}/decks/{deck_id}/update.

A deck's cards are edited on Archidekt. With Central sync on, Central is the one that reads
Archidekt: this sends the decks changed here up first (so a link just added counts), asks Central
to read the decks now (central_sync.refresh_decklists), then pulls the lists that changed, as the
scheduled run would. This store reads Archidekt itself (routers/archidekt.pull_deck), as it always
has, only for a deck with no list from Central, and only when Central sync is off, Central's lists
are off (it answers enabled: false), Central doesn't have the deck yet, or Central can't be reached.
A deck whose list came from Central is never read from Archidekt here: an older Archidekt read
would replace the list Central keeps in step, so with Central sync off it stays as Central last
sent it.

Who may press Sync now is decided by the callers: a deck's owner or the Admin role."""
import asyncio

import API.handlers.central_sync as central_sync
import API.handlers.sql_handler as sql
from API.handlers.logs import Logging

logger = Logging()

# Central's answer for decks it didn't reach this time, which Sync My Decks asks again once.
RETRY_STATUSES = ("limited", "later")
RETRY_AFTER_SECONDS = 60

_MESSAGES = {
    "imported": "Read its cards from Archidekt.",
    "unchanged": "Already up to date with Archidekt.",
    "read": "Read its cards from Archidekt.",
    "unlinked": "This deck isn't linked to an Archidekt deck. Add its Archidekt link on Edit.",
    "missing": "UntappedMTG Central doesn't have this deck yet. Try again after the next sync.",
    "unreachable": "Couldn't reach UntappedMTG Central. Try again shortly.",
    "central-off": "This deck's list comes from UntappedMTG Central, and this store's Central sync is off.",
    "central-lists-off": "This deck's list comes from UntappedMTG Central, which isn't sending lists right now.",
    "from-central": "This deck's list comes from UntappedMTG Central, so Archidekt wasn't read here.",
}


def linked(archidekt_id) -> bool:
    """An Archidekt deck ID as Decks.ArchidektID holds one: 0 and 1 mean none."""
    try:
        return int(archidekt_id) > 1
    except (TypeError, ValueError):
        return False


def message_for(result: dict) -> str:
    """What a store's player is told about one deck's sync."""
    status = result.get("status")
    if status == "updated":
        n = result.get("changes") or 0
        return f"Updated from Archidekt: {n} change{'' if n == 1 else 's'}."
    if status == "unreadable":
        return ("Archidekt won't share this deck: it's private or was deleted there. Make it public or "
                "unlisted on Archidekt, then press Sync now again.")
    if status in _MESSAGES:
        return _MESSAGES[status]
    return (result.get("message") or "Couldn't sync this deck. Try again later.").rstrip(". ") + "."


def own_reads(decks: list[dict], answer: dict | None) -> tuple[list[dict], dict[int, dict]]:
    """Given Central's answer to a refresh (None: unreachable; enabled false: its lists are off),
    which decks this store reads from Archidekt itself, and the results for the rest. A deck with a
    list from Central is never read here."""
    own, results = [], {}
    for d in decks:
        r = None if answer is None or not answer.get("enabled") else answer["results"].get(d["deckUuid"])
        if r is not None and r.get("status") != "missing":
            results[d["deckId"]] = r
        elif not d["hasList"]:
            own.append(d)
        elif answer is None:
            results[d["deckId"]] = {"status": "unreachable"}
        elif not answer.get("enabled"):
            results[d["deckId"]] = {"status": "central-lists-off"}
        else:
            results[d["deckId"]] = {"status": "missing"}
    return own, results


async def _decks(deck_ids) -> list[dict]:
    ids = [int(i) for i in deck_ids]
    if not ids:
        return []
    return await sql.select(
        "SELECT d.DeckID, d.DeckUUID, d.ArchidektID, d.Name, "
        "CASE WHEN cl.DeckID IS NULL THEN 0 ELSE 1 END AS HasList "
        f"FROM Decks d LEFT JOIN CentralDecklists cl ON cl.DeckID = d.DeckID WHERE d.DeckID IN ({','.join('?' for _ in ids)}) "
        "ORDER BY d.DeckID",
        headers=["deckId", "deckUuid", "archidektId", "name", "hasList"], params=tuple(ids))


async def _read_own(deck: dict) -> dict:
    """This store reads one deck from Archidekt itself, as it did before Central kept lists."""
    from fastapi.exceptions import HTTPException
    from API.routers.archidekt import pull_deck
    if not linked(deck["archidektId"]):
        return {"status": "unlinked"}
    try:
        done = await pull_deck(int(deck["archidektId"]), deck["deckId"])
        # Its list arrived from Central since this started, so pull_deck left it alone.
        return {"status": "from-central" if (done or {}).get("skipped") else "read"}
    except HTTPException as exc:
        if exc.status_code == 404:
            return {"status": "unreadable"}
        return {"status": "failed", "message": str(exc.detail)}
    except Exception as exc:
        logger.error(f"Decklist refresh: reading DeckID={deck['deckId']} from Archidekt failed: {exc}")
        return {"status": "failed"}


async def _refresh(deck_uuids: list[str], retry: bool) -> dict | None:
    answer = await central_sync.refresh_decklists(deck_uuids)
    if not retry or not answer or not answer.get("enabled"):
        return answer
    again = [u for u, r in answer["results"].items() if r.get("status") in RETRY_STATUSES]
    if again:
        await asyncio.sleep(RETRY_AFTER_SECONDS)
        second = await central_sync.refresh_decklists(again)
        if second and second.get("enabled"):
            answer["results"].update(second["results"])
    return answer


async def sync_decks(deck_ids: list[int], *, pace: float = 0) -> dict[int, dict]:
    """Sync now for these decks. Returns {deckId: {status, message, via, ...}}, Central's result
    for each deck it read, else this store's own. `pace` (Sync My Decks) waits that long between
    this store's own Archidekt reads, and asks Central once more for decks it didn't reach."""
    decks = [d for d in await _decks(deck_ids) if d["deckUuid"]]
    answer = None
    if central_sync.central_sync_on():
        try:
            reached = True
            if not await central_sync.push_deck_changes():
                logger.error("Decklist refresh: couldn't send this store's deck changes to Central first")
        except Exception as exc:
            # Central can't be reached: don't wait on it a second time for the refresh.
            logger.error(f"Decklist refresh: couldn't reach Central: {exc}")
            reached = False
        answer = await _refresh([d["deckUuid"] for d in decks], retry=pace > 0) if reached else None
        if answer and answer.get("enabled"):
            await central_sync._run_step("decklists", central_sync._sync_decklists())
        own, results = own_reads(decks, answer)
        for r in results.values():
            r.setdefault("via", "central")
    else:
        own = [d for d in decks if not d["hasList"]]
        results = {d["deckId"]: {"status": "central-off", "via": "store"} for d in decks if d["hasList"]}
    for i, d in enumerate(own):
        if pace and i:
            await asyncio.sleep(pace)
        results[d["deckId"]] = {**await _read_own(d), "via": "archidekt"}
    for r in results.values():
        r["message"] = message_for(r)
    counts: dict[str, int] = {}
    for r in results.values():
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    logger.info(f"Decklist refresh: {len(results)} deck(s): {counts}")
    return results


async def sync_player_decks(owner_id: int, active_only: bool, delay: float) -> dict[int, dict]:
    """Sync My Decks: every deck of one player that's linked to Archidekt or has a list from Central."""
    query = ("SELECT d.DeckID FROM Decks d WHERE d.OwnerID = ? "
             "AND (d.ArchidektID NOT IN (0, 1) OR EXISTS (SELECT 1 FROM CentralDecklists cl WHERE cl.DeckID = d.DeckID))")
    if active_only:
        query += " AND d.Active = 1"
    rows = await sql.select(query, headers=["deckId"], params=(owner_id,))
    return await sync_decks([r["deckId"] for r in rows], pace=max(1.0, float(delay or 0)))


async def sync_all(delay: float, active_only: bool) -> int | None:
    """Admin's refresh of every deck: the newest lists from Central, then this store's own
    Archidekt read of every deck without one (background_tasks.archidekt_updates). Central checks
    every list once a day itself, so this doesn't ask it to read them all again."""
    from API.handlers.background_tasks import archidekt_updates
    if central_sync.central_sync_on():
        await central_sync._run_step("decklists", central_sync._sync_decklists())
    return await archidekt_updates(delay=delay, active=active_only)
