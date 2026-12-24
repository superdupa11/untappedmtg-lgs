"""Card lists from UntappedMTG Central (decklists phase 6).

Players keep their decks' card lists on Central. central_sync._sync_decklists() pulls the lists of
this store's decks from Central's GET /api/sync/decklists, private ones included, and apply() keeps
each one here:

- the whole list, as Central sent it, in CentralDecklists (one row per deck). A row means the deck's
  cards came from Central, so the Archidekt pull (routers/archidekt.py) leaves that deck alone, even
  after Central sync is turned off: an older Archidekt list never replaces a newer Central one;
- the commander and main deck in DeckCards, one row per card name, as the Archidekt pull writes them,
  so image warming works unchanged;
- the list's legality on Decks (LegalityStatus, IllegalCardsJson), as checked by Central's format
  rules, so the game-start page's warning uses them.

Who sees a list here: anyone, for a public list; for a private one, only the deck's owner and the
Admin role ("for tournament reasons"), checked on the server by can_see(). Game stats stay public
either way.
"""
import json
import re
from datetime import datetime, timezone

import API.handlers.db as db
import API.handlers.sql_handler as sql
from API.handlers.logs import Logging

logger = Logging()

BOARD_LABELS = {"commander": "Commander", "main": "Main deck", "sideboard": "Sideboard", "maybeboard": "Maybeboard"}
DECK_BOARDS = ("commander", "main")
# Central's finishes, in the words DeckCards.Finish has always used.
_FINISHES = {"nonfoil": "normal", "foil": "foil", "etched": "etched"}
# Central's legality status as Decks.LegalityStatus has always held it.
_DECK_STATUS = {"legal": "legal", "issues": "illegal", "unknown": "unknown"}

_DECK_CARDS_INSERT = ("INSERT INTO DeckCards (DeckID, CardName, Quantity, IsCommander, UpdateDate, ScryfallID, SetCode, "
                      "Finish, ArchidektColorTag) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")


# ── Turning Central's list into this store's rows (pure) ──────────────────────────────────────────

def tag_text(tags: list[dict], name: str | None) -> str | None:
    """A tag as Archidekt writes it ("Have,#37d67a"), which DeckCards.ArchidektColorTag and the
    players' hidden tags already use."""
    if not name:
        return None
    color = next((t.get("color") for t in tags or [] if t.get("name") == name), None)
    return f"{name},{color}" if color else name


def deck_card_rows(deck_id: int, entry: dict, now: datetime) -> list[tuple]:
    """DeckCards rows for the list's commander and main deck, one per card name: copies added up,
    a commander if any copy is on the Commander board, and the first copy's printing, finish and
    tag. A card on "any printing" has no ScryfallID or SetCode."""
    totals: dict[str, dict] = {}
    for card in entry.get("cards") or []:
        if card.get("board") not in DECK_BOARDS:
            continue
        row = totals.setdefault(card["name"], {
            "quantity": 0, "commander": False, "scryfallId": card.get("scryfallId"),
            "setCode": (card.get("setCode") or "").upper() or None,
            "finish": _FINISHES.get(card.get("finish"), "normal"),
            "tag": tag_text(entry.get("tags"), card.get("tag")),
        })
        row["quantity"] += card.get("quantity") or 0
        row["commander"] = row["commander"] or card["board"] == "commander"
    return [(deck_id, name, r["quantity"], r["commander"], now, r["scryfallId"], r["setCode"], r["finish"], r["tag"])
            for name, r in totals.items()]


def illegal_card_names(legality: dict | None) -> list[str]:
    seen: list[str] = []
    for issue in (legality or {}).get("issues") or []:
        for name in issue.get("cards") or []:
            if name not in seen:
                seen.append(name)
    return seen


def deck_legality(legality: dict | None) -> tuple[str, str]:
    """(LegalityStatus, IllegalCardsJson) for Decks, as validate_and_cache_legality writes them."""
    status = _DECK_STATUS.get((legality or {}).get("status"), "unknown")
    names = illegal_card_names(legality)
    return status, json.dumps(names) if status == "illegal" else ""


def color_inputs(entry: dict) -> tuple[list[list[str]], list[list[str]]]:
    """What deck_color_identity.pick_color_identity takes: each commander's color identity, and
    the mana each land in the deck makes."""
    cards = [c for c in entry.get("cards") or [] if c.get("board") in DECK_BOARDS]
    commanders = [list(c.get("colorIdentity") or "") for c in cards if c["board"] == "commander"]
    lands = [list(c.get("producedMana") or "") for c in cards if c.get("type") == "Land"]
    return commanders, lands


def deck_cost(entry: dict) -> int | None:
    price = (entry.get("totals") or {}).get("priceUsd")
    return int(round(price)) if isinstance(price, (int, float)) else None


def can_see(visibility: str | None, owner_id: int | None, viewer) -> bool:
    """A public list is for everyone. A private one is for the deck's owner and the Admin role
    only. `viewer` is the signed-in UserDB, or None for a guest."""
    if visibility != "private":
        return True
    if viewer is None:
        return False
    from API.classes.c_auth import ROLE_ADMIN
    return viewer.role_id == ROLE_ADMIN or (viewer.player_id is not None and viewer.player_id == owner_id)


def status_for_format(entry: dict | None, format_code: str | None, deck_format_code: str | None) -> dict:
    """The list's legality for an event's format: {"status": legal | issues | unknown | none, "label",
    "issueCount"}. In the deck's own format it's the list's own result; in another it's that
    format's row of Central's "legal in" check, Brawl by the list's own pick when it made one."""
    legality = (entry or {}).get("legality")
    if not entry or not entry.get("hasList", True):
        return {"status": "none", "label": "No list", "issueCount": 0}
    if not legality:
        return {"status": "unknown", "label": "Not checked yet", "issueCount": 0}
    code = (format_code or "").strip().upper()
    own = {(deck_format_code or "").strip().upper(), (legality.get("formatCode") or "").upper()} - {""}
    if code and code in own:
        count = len(legality.get("issues") or [])
        status = legality.get("status") or "unknown"
        return {"status": status, "label": _label(status, count), "issueCount": count}
    rows = [f for f in legality.get("legalIn") or [] if (f.get("code") or "").upper() == code]
    if not rows:
        return {"status": "unknown", "label": "No rules for this format", "issueCount": 0}
    picked = next((f for f in rows if f.get("variant") and f.get("variant") == entry.get("brawlVariant")), rows[0])
    count = picked.get("issueCount") or 0
    status = picked.get("status") or "unknown"
    return {"status": status, "label": _label(status, count), "issueCount": count}


def _label(status: str, count: int) -> str:
    if status == "legal":
        return "Legal"
    if status == "issues":
        return f"{count} issue{'s' if count != 1 else ''}"
    return "Can't check"


def _local_date(iso: str | None) -> str | None:
    try:
        when = datetime.fromisoformat(iso).astimezone()
    except (TypeError, ValueError):
        return None
    return f"{when:%b} {when.day}, {when.year}"


def ago(iso: str | None, now: datetime | None = None) -> str | None:
    """"3 hours ago", as Central's list pages say it (decklist_view.js ago)."""
    try:
        when = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.astimezone()
    now = now or datetime.now(timezone.utc)
    seconds = max(0.0, (now - when).total_seconds())
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{round(seconds / 60)} minutes ago"
    if seconds < 86400 * 1.5:
        hours = round(seconds / 3600)
        return f"{hours} hour{'' if hours == 1 else 's'} ago"
    if seconds < 86400 * 45:
        return f"{round(seconds / 86400)} days ago"
    return _local_date(iso)


_HEX = re.compile(r"^#[0-9a-fA-F]{3,8}$")


def _color(value) -> str | None:
    """A tag's color goes into a style attribute, so only a hex color is let through."""
    return value if isinstance(value, str) and _HEX.match(value) else None


def _group_key(card: dict) -> str:
    """Cards group by their first category, as on Archidekt and Central; a card with none by its
    type."""
    categories = card.get("categories") or []
    return categories[0] if categories else (card.get("type") or "Other")


def list_view(entry: dict) -> dict:
    """The list as the deck page shows it: each board with cards, the main deck grouped by
    category (lands last), and the legality's issues."""
    boards = []
    cards = entry.get("cards") or []
    colors = {t.get("name"): _color(t.get("color")) for t in entry.get("tags") or []}
    for board, label in BOARD_LABELS.items():
        rows = [c for c in cards if c.get("board") == board]
        if not rows:
            continue
        groups: dict[str, list[dict]] = {}
        for c in rows:
            groups.setdefault(_group_key(c) if board == "main" else label, []).append(c)
        boards.append({
            "key": board, "label": label, "count": sum(c.get("quantity") or 0 for c in rows),
            "groups": [{"name": name, "count": sum(c.get("quantity") or 0 for c in group),
                        "cards": [{"quantity": c.get("quantity"), "name": c["name"], "tag": c.get("tag"),
                                   "tagColor": colors.get(c.get("tag")), "foil": c.get("finish") in ("foil", "etched")}
                                  for c in sorted(group, key=lambda c: c["name"].casefold())]}
                       for name, group in sorted(groups.items(), key=lambda g: (g[0] == "Land", g[0].casefold()))],
        })
    legality = entry.get("legality") or {}
    return {
        "boards": boards, "totals": entry.get("totals") or {}, "versionName": entry.get("versionName"),
        "visibility": entry.get("visibility"), "updated": _local_date(entry.get("updatedAt")),
        "decklistUuid": entry.get("decklistUuid"),
        # When Central last read it from Archidekt, and why it can't while it can't (Archidekt
        # source phase 3). A list from a Central before then has neither.
        "checked": ago(entry.get("lastCheckedAt")),
        "checkError": (entry.get("checkError") or "").rstrip(". ") or None,
        "checkErrorSince": _local_date(entry.get("checkErrorSince")),
        "legality": {"status": legality.get("status"), "format": legality.get("format"),
                     "message": legality.get("message"), "issues": legality.get("issues") or [],
                     "unknownCards": legality.get("unknownCards") or [],
                     "gameChangers": legality.get("gameChangers")} if legality else None,
    }


# ── Reading and writing ──────────────────────────────────────────────────────────────────────────

async def apply(entry: dict) -> str | None:
    """Keeps one list Central sent. Returns what happened: "kept", "removed" (a list never saved,
    so as if there were none), "same" (sent again; already kept) or "missing" (a deck this store no
    longer has). None on a database error, so the caller stops and asks Central for the same lists
    next time."""
    deck_uuid = entry.get("deckUuid")
    rows = await sql.select(
        "SELECT d.DeckID, d.Name, d.ColorIdentityID, d.CommanderImageScryfallID, cl.CentralChangedAt "
        "FROM Decks d LEFT JOIN CentralDecklists cl ON cl.DeckID = d.DeckID WHERE d.DeckUUID = ?",
        headers=["deckId", "name", "colorIdentityId", "commanderScryfallId", "changedAt"], params=(deck_uuid,))
    if not rows:
        logger.info(f"Central-Sync: decklist for DeckUUID={deck_uuid}, which this store doesn't have; skipped")
        return "missing"
    deck = rows[0]
    deck_id = deck["deckId"]
    if not entry.get("hasList"):
        # Started on Central but never saved: as if there were no list, so Archidekt fills the deck again.
        if deck["changedAt"] is None:
            return "same"
        ok = await sql.exec_transaction([("DELETE FROM CentralDecklists WHERE DeckID = ?", (deck_id,))])
        return "removed" if ok else None
    if deck["changedAt"] == entry.get("changedAt"):
        return "same"  # sent again: Central repeats the last couple of minutes' changes

    status, illegal_json = deck_legality(entry.get("legality"))
    statements = [("DELETE FROM DeckCards WHERE DeckID = ?", (deck_id,))]
    statements += [(_DECK_CARDS_INSERT, row) for row in deck_card_rows(deck_id, entry, datetime.now())]
    statements += [
        ("DELETE FROM CentralDecklists WHERE DeckID = ?", (deck_id,)),
        ("INSERT INTO CentralDecklists (DeckID, DecklistUUID, Visibility, Version, LegalityStatus, ListJson, "
         "CentralChangedAt, ReceivedAt) VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
         (deck_id, entry.get("decklistUuid"), entry.get("visibility") or "public", entry.get("version") or 0,
          (entry.get("legality") or {}).get("status"), json.dumps(entry, separators=(",", ":")),
          entry.get("changedAt"))),
        # Derived values only, so UpdateDate stays: nothing here needs to go back up to Central.
        ("UPDATE Decks SET LegalityStatus = ?, IllegalCardsJson = ?, Cost = ? WHERE DeckID = ?",
         (status, illegal_json, deck_cost(entry), deck_id)),
    ]
    if not await sql.exec_transaction(statements):
        logger.error(f"Central-Sync: couldn't keep the decklist for DeckID={deck_id}")
        return None
    if deck["colorIdentityId"] is None:
        await _fill_color_identity(deck, entry)
    return "kept"


_CHECK_KEYS = ("lastCheckedAt", "checkError", "checkErrorSince")


def with_check(list_json: str, check: dict) -> str:
    """A kept list (ListJson) with one row of Central's checks feed in it. A None removes the key,
    so the list reads as Central's lists feed would send it."""
    entry = json.loads(list_json)
    for key in _CHECK_KEYS:
        if check.get(key) is None:
            entry.pop(key, None)
        else:
            entry[key] = check[key]
    return json.dumps(entry, separators=(",", ":"))


async def apply_checks(checks: list[dict]) -> int | None:
    """Keeps Central's last check of each list (GET /api/sync/decklists/checks) inside the list
    this store has (ListJson), for a deck whose list is still that one; rows for other decks
    change nothing. All of them or none. Returns how many rows came, or None on a database error,
    so the caller asks for the same rows again."""
    if not checks:
        return 0
    try:
        async with db.transaction() as crsr:
            for check in checks:
                await crsr.execute(
                    "SELECT cl.DeckID, cl.ListJson, cl.CentralChangedAt FROM CentralDecklists cl "
                    "JOIN Decks d ON d.DeckID = cl.DeckID WHERE d.DeckUUID = ? AND cl.DecklistUUID = ?",
                    (check.get("deckUuid"), check.get("decklistUuid")))
                for deck_id, list_json, changed_at in await crsr.fetchall():
                    # CentralChangedAt: a newer list kept since the read above isn't overwritten.
                    await crsr.execute(
                        "UPDATE CentralDecklists SET ListJson = ? WHERE DeckID = ? AND CentralChangedAt = ?",
                        (with_check(list_json, check), deck_id, changed_at))
    except Exception as exc:
        logger.error(f"Central-Sync: couldn't keep the decklist checks: {exc}")
        return None
    return len(checks)


async def _fill_color_identity(deck: dict, entry: dict) -> None:
    """A deck saved without colors gets them from its list, by the rule the Archidekt pull uses."""
    from API.classes.c_deck import Deck
    from API.handlers.deck_color_identity import color_identities, pick_color_identity
    commanders, lands = color_inputs(entry)
    if deck["commanderScryfallId"] and not commanders:
        return
    identity_ids, codes_by_name = await color_identities()
    code, source = pick_color_identity(deck["name"], commanders, lands, codes_by_name)
    if code and code in identity_ids and await Deck().patch_deck(deck["deckId"], {"colorIdentityID": identity_ids[code]}):
        logger.info(f"Central-Sync: DeckID={deck['deckId']} had no color identity; set {code} from its Central list's {source}")


async def for_deck(deck_id: int) -> dict | None:
    """The list Central last sent for a deck, or None."""
    found = await for_decks([deck_id])
    return found.get(deck_id)


async def for_decks(deck_ids) -> dict[int, dict]:
    ids = [int(i) for i in deck_ids if i is not None]
    if not ids:
        return {}
    rows = await sql.select(f"SELECT DeckID, ListJson FROM CentralDecklists WHERE DeckID IN ({','.join('?' for _ in ids)}) "
                            "ORDER BY DeckID", headers=["deckId", "listJson"], params=tuple(ids))
    return {r["deckId"]: json.loads(r["listJson"]) for r in rows}


async def deck_ids_with_lists() -> set[int]:
    """Decks whose cards came from Central. Before the migration has run there are none."""
    try:
        rows = await sql.select("SELECT DeckID FROM CentralDecklists", headers=["deckId"])
    except Exception as exc:
        logger.error(f"Central decklists: couldn't read CentralDecklists: {exc}")
        return set()
    return {r["deckId"] for r in rows}
