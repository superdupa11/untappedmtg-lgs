"""Importing deck drafts from UntappedMTG Central. A player drafts decks on Central (Central's
docs/permissions.md, "Deck drafts"); after they log in here they're shown those drafts and pick
which ones to import. Nothing is imported without that pick. Central shows this store any of them
only once the player has typed in a code it emails them, confirming the email on file here is
theirs (once per store, and again if that email changes).

Guards against a flood of decks, whatever the cause (a retry loop, a crash between steps, a bug
on either side):
- the player picks every batch by hand, and a batch holds at most 25 (max_draft_imports_per_login
  can lower it), on top of Central's own cap. There's no daily cap: more than 25 just means
  another batch;
- every deck is created under the DeckUUID Central minted for it, checked here first and backed
  by the UQ_Decks_DeckUUID index, so a retried or concurrent import can't make it twice;
- only the drafts the player picked are processed, whatever Central sends back, and everything
  from Central is validated before it touches the DB; an existing deck is never changed;
- [Central-Sync] import_drafts_enabled = false turns the whole thing off.
"""
import asyncio
import re
from typing import Optional

from fastapi import BackgroundTasks, HTTPException
from pydantic import BaseModel, ValidationError

import API.handlers.accounts as accounts
import API.handlers.central_sync as central_sync
import API.handlers.sql_handler as sql
from API.classes.c_auth import UserDB
from API.classes.c_deck import Deck
from API.handlers.colors import color_identity_code
from API.handlers.logs import Logging
from API.routers.decks import SCRYFALL_IMAGE_URL_PATTERN, save_commander_image


logger = Logging()

CREATOR_ID = "Central-Draft"
MAX_OFFERS = 25
NAME_MAX = 255
DESCRIPTION_MAX = 255
FORMAT_CODE_MAX = 10
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_COLORS_RE = re.compile(r"^[WUBRGC]{0,6}$")

# One import at a time per player. The app runs as a single process, so an in-memory lock covers
# two tabs or devices importing at once; the DeckUUID index covers anything that slips past it.
_import_locks: dict[int, asyncio.Lock] = {}


class ClaimedCommander(BaseModel):
    name: Optional[str] = None
    imageUrl: Optional[str] = None
    scryfallId: Optional[str] = None
    artist: Optional[str] = None
    setCode: Optional[str] = None


class ClaimedDraft(BaseModel):
    draftUuid: str
    deckUuid: str
    name: str
    description: Optional[str] = None
    gameFormatCode: str
    colorIdentityCode: Optional[str] = None
    archidektId: Optional[int] = None
    cmc: Optional[float] = None
    manaCost: Optional[str] = None
    commander: Optional[ClaimedCommander] = None
    commander2: Optional[ClaimedCommander] = None


def _utf16_len(text: str) -> int:
    """nvarchar lengths count UTF-16 code units: an emoji takes two."""
    return len(text.encode("utf-16-le")) // 2


def _fits(text: Optional[str], limit: int) -> Optional[str]:
    text = (text or "").strip()
    return text if text and _utf16_len(text) <= limit else None


def _is_uuid(value) -> bool:
    return isinstance(value, str) and bool(_UUID_RE.match(value))


def _clean_commander(c: Optional[ClaimedCommander]) -> Optional[dict]:
    """A commander whose image isn't on Scryfall's CDN is dropped: that URL names the print the
    deck's art comes from."""
    if c is None or not c.imageUrl or not SCRYFALL_IMAGE_URL_PATTERN.match(c.imageUrl):
        return None
    return {"name": _fits(c.name, 255), "imageUrl": c.imageUrl, "artist": _fits(c.artist, 255),
            "setCode": _fits(c.setCode, 10)}


def _clean_draft(item) -> dict:
    """Validates one claimed draft from Central. Raises ValueError if it can't be imported as sent."""
    try:
        draft = ClaimedDraft.model_validate(item)
    except ValidationError as exc:
        raise ValueError(f"malformed draft: {exc.errors()[:1]}")
    if not _is_uuid(draft.draftUuid) or not _is_uuid(draft.deckUuid):
        raise ValueError("bad UUID")
    name = _fits(draft.name, NAME_MAX)
    code = (draft.gameFormatCode or "").strip()
    if not name or not code or len(code) > FORMAT_CODE_MAX:
        raise ValueError("bad name or format")
    description = (draft.description or "").strip()
    colors = (draft.colorIdentityCode or "").strip().upper()
    archidekt_id = draft.archidektId if draft.archidektId and 2 <= draft.archidektId <= 2_147_483_647 else 1
    return {
        "draftUuid": draft.draftUuid.lower(),
        "deckUuid": draft.deckUuid.lower(),
        "name": name,
        "description": description if _utf16_len(description) <= DESCRIPTION_MAX else "",
        "gameFormatCode": code,
        "colorIdentityCode": colors if colors and _COLORS_RE.match(colors) else None,
        "archidektId": archidekt_id,
        "cmc": draft.cmc if draft.cmc is not None and 0 <= draft.cmc <= 100 else None,
        "manaCost": _fits(draft.manaCost, 50),
        "commander": _clean_commander(draft.commander),
        "commander2": _clean_commander(draft.commander2),
    }


async def _player_uuid(user: UserDB) -> Optional[str]:
    if not user.player_id:
        return None
    rows = await sql.select("SELECT PlayerUUID FROM Players WHERE PlayerID = ?", headers=["playerUuid"],
                            params=(user.player_id,))
    return rows[0]["playerUuid"] if rows and rows[0]["playerUuid"] else None


async def _active_formats() -> dict[str, dict]:
    rows = await sql.select(
        "SELECT GameFormatID, RTRIM(GameFormatCode), GameFormatName FROM GameFormats "
        "WHERE Active = 1 AND GameFormatCode IS NOT NULL",
        headers=["id", "code", "name"])
    return {r["code"].strip().lower(): r for r in rows if r["code"]}


async def _owned_deck_keys(player_id: int) -> set[tuple[str, int]]:
    """(name, format) of the player's active decks. A draft matching one is skipped: it would be a
    duplicate here, and Central would flag it as one."""
    rows = await sql.select("SELECT Name, GameFormatID FROM Decks WHERE OwnerID = ? AND Active = 1",
                            headers=["name", "gameFormatId"], params=(player_id,))
    return {((r["name"] or "").strip().lower(), r["gameFormatId"]) for r in rows}


async def _existing_deck_uuids(deck_uuids: list[str]) -> set[str]:
    if not deck_uuids:
        return set()
    placeholders = ",".join("?" for _ in deck_uuids)
    rows = await sql.select(f"SELECT DeckUUID FROM Decks WHERE DeckUUID IN ({placeholders})",
                            headers=["deckUuid"], params=tuple(deck_uuids))
    return {r["deckUuid"].lower() for r in rows if r["deckUuid"]}


async def _color_identity_ids() -> dict[str, int]:
    """ColorIdentities stores codes in color-pie order ('GW'); Central sends WUBRG order ('WG'),
    so both sides are matched as normalized color sets."""
    rows = await sql.select("SELECT IdentityID, IdentityCode FROM ColorIdentities",
                            headers=["id", "code"])
    return {color_identity_code(r["code"]): r["id"] for r in rows if color_identity_code(r["code"])}


def _not_available(reason: str, settings: dict) -> dict:
    return {"enabled": settings["enabled"], "reason": reason, "total": 0, "available": 0, "offers": [],
            "formats": [], "gameFormatCode": None, "maxPerImport": settings["max_per_login"]}


def _masked_email(email: Optional[str]) -> Optional[str]:
    """Where the code goes, without spelling the whole address out on a screen others can see."""
    local, _, domain = (email or "").strip().partition("@")
    return f"{local[:1]}•••@{domain}" if local and domain else None


def _central_detail(body: dict, fallback: str) -> str:
    detail = body.get("detail")
    return detail[:200] if isinstance(detail, str) and detail.strip() else fallback


async def get_offers(user: UserDB, background: BackgroundTasks, game_format_code: Optional[str] = None) -> dict:
    """The drafts this player could import here, optionally one format only (Central filters before
    it picks the newest 25, so a filter reaches drafts past the first batch). Each offer is
    importable, or carries the reason it isn't (format_unavailable, name_taken). `formats` counts
    every format waiting, for the filter. `reason` at the top level explains an empty list
    (disabled, no_player, no_email, not_synced, not_confirmed, unreachable). With not_confirmed,
    `draftsWaiting` says whether confirming would show any."""
    game_format_code = (game_format_code or "").strip()[:FORMAT_CODE_MAX] or None
    settings = central_sync.draft_import_settings()
    if not settings["enabled"]:
        return _not_available("disabled", settings)
    player_uuid = await _player_uuid(user)
    if not player_uuid:
        return _not_available("no_player", settings)
    if not await accounts.verified_email(user.id):
        return _not_available("no_email", settings)

    data = await central_sync.fetch_draft_offers(player_uuid, game_format_code=game_format_code)
    if data is None:
        return _not_available("unreachable", settings)
    if not data.get("enabled"):
        return _not_available("disabled", settings)
    if not data.get("hasEmail"):
        # Central doesn't know this player (or their email) yet: it arrives with the next sync.
        return _not_available("not_synced", settings)
    if data.get("confirmed") is False:
        # Until the player confirms their email here, Central says only whether drafts are waiting.
        out = _not_available("not_confirmed", settings)
        out.update({"draftsWaiting": bool(data.get("draftsWaiting")), "email": _masked_email(user.email)})
        return out

    offers, seen = [], set()
    for o in data.get("offers") or []:
        if not isinstance(o, dict) or not _is_uuid(o.get("draftUuid")) or o["draftUuid"] in seen:
            continue
        seen.add(o["draftUuid"])
        # Filtered here too, in case Central predates the format filter and ignored it.
        if game_format_code and str(o.get("gameFormatCode") or "").strip().lower() != game_format_code.lower():
            continue
        offers.append(o)
        if len(offers) >= MAX_OFFERS:
            break

    # A draft claimed earlier whose deck already exists here was imported, but Central never got
    # the confirmation (e.g. the server went down between the two). Confirm it now and hide it.
    claimed = [o["claimedDeckUuid"].lower() for o in offers if _is_uuid(o.get("claimedDeckUuid"))]
    already_here = await _existing_deck_uuids(claimed)
    if already_here:
        background.add_task(central_sync.ack_draft_imports, player_uuid, sorted(already_here))
        offers = [o for o in offers if (o.get("claimedDeckUuid") or "").lower() not in already_here]

    formats = await _active_formats()
    owned = await _owned_deck_keys(user.player_id)
    # Central names every standard format, including ones this store doesn't play.
    central_names = {str(c.get("gameFormatCode") or "").strip().lower(): c["name"].strip()[:100]
                     for c in data.get("formatCounts") or []
                     if isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"].strip()}
    out = []
    for o in offers:
        fmt = formats.get(str(o.get("gameFormatCode") or "").strip().lower())
        name = str(o.get("name") or "")[:NAME_MAX]
        reason = None
        if fmt is None:
            reason = "format_unavailable"
        elif (name.strip().lower(), fmt["id"]) in owned:
            reason = "name_taken"
        scryfall_id = o.get("commanderScryfallId")
        out.append({
            "draftUuid": o["draftUuid"],
            "name": name,
            "gameFormatCode": o.get("gameFormatCode"),
            "gameFormatName": fmt["name"] if fmt else central_names.get(str(o.get("gameFormatCode") or "").strip().lower()),
            "colorIdentityCode": color_identity_code(o.get("colorIdentityCode")),
            "commanderName": o.get("commanderName"),
            "commander2Name": o.get("commander2Name"),
            "commanderScryfallId": scryfall_id if _is_uuid(scryfall_id) else None,
            "commanderImageFace": "back" if o.get("commanderImageFace") == "back" else "front",
            "importable": reason is None,
            "reason": reason,
        })

    counts = data.get("formatCounts")
    if not isinstance(counts, list):  # an older Central: count what it sent
        counts = [{"gameFormatCode": code, "count": sum(1 for o in out if o["gameFormatCode"] == code)}
                  for code in dict.fromkeys(o["gameFormatCode"] for o in out)]
    format_list = []
    for c in counts:
        code = str(c.get("gameFormatCode") or "").strip()[:FORMAT_CODE_MAX] if isinstance(c, dict) else ""
        count = c.get("count") if isinstance(c, dict) else None
        if not code or not isinstance(count, int) or count <= 0:
            continue
        fmt = formats.get(code.lower())
        format_list.append({"code": code, "name": fmt["name"] if fmt else central_names.get(code.lower()),
                            "count": count, "playedHere": fmt is not None})
    total = int(data.get("total") or len(out))
    if game_format_code and not isinstance(data.get("formatCounts"), list):
        total = len(out)
    return {
        "enabled": True,
        "reason": None,
        "total": total,
        "available": sum(1 for o in out if o["importable"]),
        "offers": out,
        "formats": format_list,
        "gameFormatCode": game_format_code,
        "maxPerImport": settings["max_per_login"],
    }


async def _code_player_uuid(user: UserDB) -> str:
    settings = central_sync.draft_import_settings()
    if not settings["enabled"]:
        raise HTTPException(503, "Importing decks from UntappedMTG Central is turned off at this store")
    player_uuid = await _player_uuid(user)
    if not player_uuid:
        raise HTTPException(422, "Your login isn't linked to a player here yet")
    if not await accounts.verified_email(user.id):
        raise HTTPException(422, "Confirm your email on your Edit Player page to receive decks from UntappedMTG Central")
    return player_uuid


_NOT_SYNCED = "This store hasn't shared your profile with UntappedMTG Central yet. Try again in about 15 minutes."


async def send_code(user: UserDB) -> dict:
    """Has Central email the player a code that confirms the email on file here is theirs."""
    result = await central_sync.send_draft_code(await _code_player_uuid(user))
    if result is None:
        raise HTTPException(503, "Couldn't reach UntappedMTG Central. Try again in a bit.")
    status, body = result
    if status == 404:
        raise HTTPException(422, _NOT_SYNCED)
    if status in (429, 503):
        raise HTTPException(status, _central_detail(body, "Couldn't send a code right now. Try again in a bit."))
    if status >= 400:
        raise HTTPException(502, "UntappedMTG Central couldn't send a code right now. Try again in a bit.")
    return {"sent": bool(body.get("sent")), "confirmed": bool(body.get("confirmed")),
            "expiresInMinutes": body.get("expiresInMinutes"), "email": _masked_email(user.email)}


async def confirm_code(user: UserDB, code: str) -> dict:
    code = "".join(ch for ch in code or "" if ch.isdigit())
    if len(code) != 6:
        raise HTTPException(422, "Enter the 6-digit code from the email")
    result = await central_sync.confirm_draft_code(await _code_player_uuid(user), code)
    if result is None:
        raise HTTPException(503, "Couldn't reach UntappedMTG Central. Try again in a bit.")
    status, _ = result
    if status == 400:
        raise HTTPException(422, "That code is wrong or has expired. Check it, or send a new one.")
    if status == 404:
        raise HTTPException(422, _NOT_SYNCED)
    if status >= 400:
        raise HTTPException(502, "UntappedMTG Central couldn't check the code right now. Try again in a bit.")
    logger.info(f"Draft import: PlayerID={user.player_id} confirmed their email with Central")
    return {"confirmed": True}


def _requested(draft_uuids: list[str]) -> list[str]:
    requested = list(dict.fromkeys(u.lower() for u in draft_uuids if _is_uuid(u)))
    if not requested:
        raise HTTPException(422, "Pick at least one deck")
    return requested


async def import_drafts(user: UserDB, draft_uuids: list[str], background: BackgroundTasks) -> dict:
    settings = central_sync.draft_import_settings()
    if not settings["enabled"]:
        raise HTTPException(503, "Importing decks from UntappedMTG Central is turned off at this store")
    requested = _requested(draft_uuids)
    if len(requested) > settings["max_per_login"]:
        raise HTTPException(422, f"You can import up to {settings['max_per_login']} decks at a time")
    player_uuid = await _player_uuid(user)
    if not player_uuid:
        raise HTTPException(422, "Your login isn't linked to a player here yet")

    lock = _import_locks.setdefault(user.player_id, asyncio.Lock())
    if lock.locked():
        raise HTTPException(409, "An import is already running for you. Give it a moment.")
    async with lock:
        imported, skipped = [], []
        result = await central_sync.claim_draft_imports(player_uuid, requested)
        if result is None:
            raise HTTPException(503, "Couldn't reach UntappedMTG Central. Nothing was imported; try again in a bit.")

        # Only what was asked for, once each, however much Central sent back.
        wanted, claimed = set(requested), []
        for item in result.get("claimed") or []:
            uuid_ = item.get("draftUuid") if isinstance(item, dict) else None
            if isinstance(uuid_, str) and uuid_.lower() in wanted:
                wanted.discard(uuid_.lower())
                claimed.append(item)
        for r in result.get("rejected") or []:
            if isinstance(r, dict) and _is_uuid(r.get("draftUuid")) and r["draftUuid"].lower() in set(requested):
                skipped.append({"draftUuid": r["draftUuid"].lower(), "reason": str(r.get("reason") or "rejected")[:30]})

        formats = await _active_formats()
        owned = await _owned_deck_keys(user.player_id)
        color_ids = await _color_identity_ids()
        to_ack = []
        for item in claimed:
            try:
                d = _clean_draft(item)
            except ValueError as exc:
                logger.error(f"Draft import: skipped an invalid draft from Central ({exc})")
                skipped.append({"draftUuid": str(item.get("draftUuid"))[:36], "reason": "invalid"})
                continue

            if await _existing_deck_uuids([d["deckUuid"]]):
                to_ack.append(d["deckUuid"])
                skipped.append({"draftUuid": d["draftUuid"], "name": d["name"], "reason": "already_imported"})
                continue
            fmt = formats.get(d["gameFormatCode"].lower())
            if fmt is None:
                skipped.append({"draftUuid": d["draftUuid"], "name": d["name"], "reason": "format_unavailable"})
                continue
            if (d["name"].lower(), fmt["id"]) in owned:
                skipped.append({"draftUuid": d["draftUuid"], "name": d["name"], "reason": "name_taken"})
                continue

            deck = Deck(name=d["name"], description=d["description"], game_format_id=fmt["id"],
                        archidekt_id=d["archidektId"], owner_id=user.player_id, active=1)
            if not await deck.create_deck(d["deckUuid"], CREATOR_ID):
                if await _existing_deck_uuids([d["deckUuid"]]):
                    # Lost a race with another import of the same draft: the index stopped the duplicate.
                    to_ack.append(d["deckUuid"])
                    skipped.append({"draftUuid": d["draftUuid"], "name": d["name"], "reason": "already_imported"})
                else:
                    skipped.append({"draftUuid": d["draftUuid"], "name": d["name"], "reason": "error"})
                continue
            owned.add((d["name"].lower(), fmt["id"]))
            to_ack.append(d["deckUuid"])

            patch = {}
            color_id = color_ids.get(color_identity_code(d["colorIdentityCode"]))
            if color_id:
                patch["colorIdentityID"] = color_id
            if d["cmc"] is not None:
                patch["cmc"] = float(d["cmc"])
            if d["manaCost"]:
                patch["manaCost"] = d["manaCost"]
            if patch:
                await deck.patch_deck(deck.deck_id, patch)
            for slot, c in ((1, d["commander"]), (2, d["commander2"])):
                if c:
                    background.add_task(save_commander_image, deck.deck_id, c["imageUrl"],
                                        c["artist"], c["setCode"], slot, c["name"] if slot == 2 else None)
            imported.append({"draftUuid": d["draftUuid"], "deckId": deck.deck_id, "name": d["name"]})

        if to_ack and not await central_sync.ack_draft_imports(player_uuid, to_ack):
            # Harmless: the next offers call (or Central seeing the deck in the next sync) confirms it.
            logger.error(f"Draft import: couldn't confirm {len(to_ack)} import(s) to Central for PlayerID={user.player_id}")
        logger.info(f"Draft import: PlayerID={user.player_id} imported {len(imported)}, skipped {len(skipped)}")
        return {"imported": imported, "skipped": skipped}


async def dismiss_drafts(user: UserDB, draft_uuids: list[str]) -> dict:
    settings = central_sync.draft_import_settings()
    if not settings["enabled"]:
        raise HTTPException(503, "Importing decks from UntappedMTG Central is turned off at this store")
    requested = _requested(draft_uuids)[:MAX_OFFERS]
    player_uuid = await _player_uuid(user)
    if not player_uuid:
        raise HTTPException(422, "Your login isn't linked to a player here yet")
    if not await central_sync.dismiss_drafts(player_uuid, requested):
        raise HTTPException(503, "Couldn't reach UntappedMTG Central. Try again in a bit.")
    return {"dismissed": len(requested)}
