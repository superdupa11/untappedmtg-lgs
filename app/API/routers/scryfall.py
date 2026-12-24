import asyncio
import json
import os
import re
import time
from datetime import datetime, timedelta
from fastapi import APIRouter, BackgroundTasks, Depends, Query
from fastapi.responses import FileResponse
from API.handlers.logs import Logging
from fastapi.exceptions import HTTPException
import requests
from API.handlers.background_tasks import scryfall_win_condition_updates
from API.classes.c_auth import get_current_active_user
from API.classes.c_scryfall import ScryfallInfo, ScryfallAddByOracleId, ScryfallAddByName, trim_print
from API.handlers.files import atomic_write
from API.handlers.scryfall_images import (
    IMAGE_CACHE_HEADERS,
    IMAGE_SIZE_EXT,
    cache_path_for,
)
import API.handlers.sql_handler as sql
import API.handlers.repo.lookups as lookups



logger = Logging()
router = APIRouter(prefix="/api/scryfall", tags=['Scryfall'], dependencies=[Depends(get_current_active_user)])
public_router = APIRouter(prefix="/api/scryfall-cache", tags=['Scryfall'])
BASE_URL = "https://api.scryfall.com"
VERSION = 1.0
HEADERS = {"User-Agent": f"MTGStatsTrackerApp/{VERSION}", "Accept": "application/json"}
PRINT_CACHE_TTL = timedelta(days=7)

_SCRYFALL_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)

# Every call this router makes (/cards/search, /cards/named) falls under Scryfall's
# stricter 2/second tier (https://scryfall.com/docs/api/rate-limits). A 429 locks this
# app's IP out of the API for 30s, so we throttle proactively and, if one slips through
# anyway, back off for that full lockout before a single retry rather than hammering it.
SCRYFALL_MIN_INTERVAL = 0.5
SCRYFALL_429_LOCKOUT = 30
SCRYFALL_REQUEST_TIMEOUT = 15
_scryfall_lock = asyncio.Lock()
_scryfall_last_call = 0.0

# Per (id, face, size) in-flight de-duplication: without this, N simultaneous requests for the
# same not-yet-cached image each independently call Scryfall and download the image, instead of
# one fetch serving all N. Locks are created lazily and never evicted — the key space is bounded
# by distinct (id, face, size) combos ever requested, not by request volume.
_image_fetch_locks: dict[str, asyncio.Lock] = {}

# Short-lived negative cache for "no such image" misses (unknown ScryfallID, or a real card with
# no image at that face/size) so a page that keeps asking for one doesn't re-hit Scryfall's API
# on every view. Not persisted - a process restart just re-learns it on the next request.
_NEGATIVE_CACHE_TTL = timedelta(hours=1)
_negative_cache: dict[str, datetime] = {}


def _get_image_fetch_lock(key: str) -> asyncio.Lock:
    # No cross-coroutine yield between the dict lookup/insert and returning, so this can't race
    # under asyncio's single-threaded cooperative scheduling.
    lock = _image_fetch_locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _image_fetch_locks[key] = lock
    return lock


## Helper Functions
async def scryfall_get(url: str, params: dict = None) -> requests.Response:
    global _scryfall_last_call
    async with _scryfall_lock:
        wait = SCRYFALL_MIN_INTERVAL - (time.monotonic() - _scryfall_last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        response = await asyncio.to_thread(requests.get, url, params=params, headers=HEADERS, timeout=SCRYFALL_REQUEST_TIMEOUT)
        _scryfall_last_call = time.monotonic()
        if response.status_code == 429:
            logger.error(f"Scryfall rate-limited (429) on {url}; backing off {SCRYFALL_429_LOCKOUT}s and retrying once")
            await asyncio.sleep(SCRYFALL_429_LOCKOUT)
            response = await asyncio.to_thread(requests.get, url, params=params, headers=HEADERS, timeout=SCRYFALL_REQUEST_TIMEOUT)
            _scryfall_last_call = time.monotonic()
    return response


async def _select_print_cache_row(key: str) -> dict | None:
    """ScryfallPrintCache row for a lowercased card name. The bulk cache files double-faced,
    split, and adventure cards under their full "front // back" name, while decklists often list
    only the front face (e.g. "Delver of Secrets") - so with no exact row, fall back to that
    "<name> // " prefix. More than one prefix match is ambiguous and counts as a miss."""
    headers = ["printsJson", "typeLine", "updatedDate"]
    rows = await lookups.select_print_cache(key)
    if rows:
        return rows[0]
    like_key = re.sub(r"([\\%_\[])", r"\\\1", key)
    rows = await sql.select(
        "SELECT CardName, PrintsJson, TypeLine, UpdatedDate FROM ScryfallPrintCache WHERE CardName LIKE ? ESCAPE '\\' "
        "ORDER BY CardName OFFSET 0 ROWS FETCH NEXT 5 ROWS ONLY",
        headers=["cardName", *headers], params=(f"{like_key} // %",),
    )
    # Art Series cards are named "X // X" (e.g. "delver of secrets // delver of secrets") and sit
    # next to most real double-faced cards - never what a decklist's front-face name means.
    rows = [row for row in rows if len(set(row["cardName"].split(" // "))) > 1]
    return rows[0] if len(rows) == 1 else None


async def _cdn_url_from_print_cache(card_name: str, scryfall_id: str, face: str, size: str) -> str | None:
    """CDN URL for one print's image, read from the card's ScryfallPrintCache row (trim_print()
    keeps the png and large URLs for every print) instead of asking Scryfall's API for the card.
    None when the card or print isn't cached, so the caller falls back to the API lookup."""
    row = await _select_print_cache_row(card_name.strip().lower())
    if not row:
        return None
    for card in json.loads(row["printsJson"]):
        if card.get("id") != scryfall_id:
            continue
        # Same face logic as get_cached_image()'s API path below.
        image_url = None
        if "imageUris" in card:
            if face == "front":
                image_url = card["imageUris"].get(size)
        elif "cardFaces" in card:
            faces = card["cardFaces"]
            face_index = 0 if face == "front" else 1
            if face_index < len(faces):
                image_url = (faces[face_index].get("imageUris") or {}).get(size)
        return image_url if image_url and image_url.startswith("https://cards.scryfall.io/") else None
    return None


async def fetch_all_scryfall_pages(url: str) -> list[dict]:
    cards = []
    while url:
        response = await scryfall_get(url)
        if response.status_code != 200:
            raise LookupError(url, response.status_code, response.text)
        data = response.json()
        cards.extend(data.get('data', []))
        url = data.get('next_page') if data.get('has_more') else None
    return cards


##  Routers
@router.get("/{card_name}")
async def search_scryfall_by_name(card_name: str):
    logger.info(f"GET /scryfall/{card_name}")
    response = await scryfall_get(f'{BASE_URL}/cards/search?q="{card_name}"')
    if response.status_code == 200:
        data:dict = response.json().get('data',[])[0]
        return ScryfallInfo(
            id=data.get('id'),
            name=data.get('name'),
            colors=data.get('colors'),
            colorIdentity=data.get('color_identity'),
            manaCost=data.get('mana_cost'),
            cmc=data.get('cmc')
        )
    if response.status_code == 429:
        raise HTTPException(503, "Scryfall is rate-limiting requests right now — try again shortly")
    raise HTTPException(404, f"CardName='{card_name}' not found via Scryfall")


@router.get("/{oracle_tag}")
async def search_scryfall_by_oracle_tag(oracle_tag:str):
    logger.info(f"GET /scryfall/{oracle_tag}")
    url = f'{BASE_URL}/cards/search?q=otag:{oracle_tag}'
    return await fetch_all_scryfall_pages(url)


@router.post("/card/by-oracle-id")
async def add_scryfall_card_by_oracle_id(request: ScryfallAddByOracleId):
    logger.info(f"POST /scryfall/card/by-oracle-id | oracleId={request.oracleId}")
    response = await scryfall_get(f'{BASE_URL}/cards/search', params={'q': f'oracleid:{request.oracleId}', 'unique': 'cards'})
    if response.status_code == 429:
        raise HTTPException(503, "Scryfall is rate-limiting requests right now — try again shortly")
    if response.status_code != 200:
        raise HTTPException(404, f"OracleID='{request.oracleId}' not found via Scryfall")
    data: dict = response.json().get('data', [])[0]
    oracle_id = data.get('oracle_id')
    await lookups.insert_scryfall_card(oracle_id, str(data.get('name', '')))
    return {"oracleId": oracle_id, "cardName": data.get('name')}


@router.post("/card/by-name")
async def add_scryfall_card_by_name(request: ScryfallAddByName):
    logger.info(f"POST /scryfall/card/by-name | cardName={request.cardName}")
    response = await scryfall_get(f'{BASE_URL}/cards/named', params={'exact': request.cardName})
    if response.status_code == 429:
        raise HTTPException(503, "Scryfall is rate-limiting requests right now — try again shortly")
    if response.status_code != 200:
        raise HTTPException(404, f"CardName='{request.cardName}' not found via Scryfall")
    data: dict = response.json()
    oracle_id = data.get('oracle_id')
    await lookups.insert_scryfall_card(oracle_id, str(data.get('name', '')))
    return {"oracleId": oracle_id, "cardName": data.get('name')}


@router.post("/update-win-con-cards")
async def check_new_cards_with_wincons(btasks: BackgroundTasks):
    logger.info("/scryfall/background-tasks/update-win-con-cards")
    btasks.add_task(func=scryfall_win_condition_updates)
    return {"message": "Started Scryfall Win Con Card Updates"}


@public_router.get("/prints")
async def get_cached_prints(card_name: str = Query(...)):
    logger.info(f"GET /scryfall-cache/prints?card_name={card_name}")
    key = card_name.strip().lower()
    if not key:
        raise HTTPException(404, "card_name is required")

    row = await _select_print_cache_row(key)
    if row:
        cached_prints = json.loads(row["printsJson"])
        is_fresh = datetime.now() - row["updatedDate"] < PRINT_CACHE_TTL
        # Rows written before `finishes`/`promoTypes` were added to trim_print() are
        # structurally stale even if within the TTL window - treat them as a cache miss so they
        # self-heal via a live refetch the moment anyone actually looks at that card, instead of
        # silently serving wrong finish options until the next full bulk refresh.
        has_current_fields = bool(cached_prints) and "finishes" in cached_prints[0]
        if is_fresh and has_current_fields:
            return cached_prints

    response = await scryfall_get(
        f"{BASE_URL}/cards/search",
        params={"q": f'!"{card_name}" game:paper include:extras', "unique": "prints", "order": "released", "dir": "desc"},
    )
    if response.status_code == 429:
        raise HTTPException(503, f"Scryfall is rate-limiting requests right now — try again shortly")
    if response.status_code != 200:
        raise HTTPException(404, f"CardName='{card_name}' not found via Scryfall")

    results = response.json().get("data", [])
    prints = [trim_print(card) for card in results]
    if not prints:
        raise HTTPException(404, f"CardName='{card_name}' not found via Scryfall")
    # Type line is card-level (same treatment as the bulk pipeline's cache) - most recent
    # printing (results[0], since the search above orders by released desc) is canonical.
    type_line = results[0].get("type_line") or ""

    await lookups.upsert_print_cache(key, json.dumps(prints), type_line)
    return prints


# X-Cache says whether an image came straight off the disk cache (HIT) or waited on a download
# from Scryfall (MISS), so a slow image can be told apart in the browser's DevTools Network panel.
_HIT_HEADERS = {**IMAGE_CACHE_HEADERS, "X-Cache": "HIT"}
_MISS_HEADERS = {**IMAGE_CACHE_HEADERS, "X-Cache": "MISS"}


@public_router.get("/image/{scryfall_id}")
async def get_cached_image(scryfall_id: str, face: str = Query("front"), size: str = Query("png"),
                           name: str | None = Query(None)):
    """Local-disk-first image proxy: serves from the on-disk cache if already fetched (normally by
    the periodic warm in scryfall_images.py), otherwise finds the image's CDN URL, downloads the
    image, caches it to disk, and serves it — so a given print+face+size is ever fetched from
    Scryfall at most once total across all users, not once per page view. In-flight
    de-duplication (below) collapses concurrent misses for the same key into that one fetch
    instead of one per request.

    `name` (the card name) is optional: with it, a png/large miss reads the CDN URL from the
    card's ScryfallPrintCache row; without it, or if that row has no match, the miss looks the
    card up via Scryfall's (throttled) API instead."""
    if not _SCRYFALL_ID_RE.match(scryfall_id):
        raise HTTPException(400, "scryfall_id must be a valid Scryfall UUID")
    if size not in IMAGE_SIZE_EXT:
        raise HTTPException(400, "size must be 'png', 'large', 'normal', 'small', or 'art_crop'")
    if face not in ("front", "back"):
        raise HTTPException(400, "face must be 'front' or 'back'")

    ext, media_type = IMAGE_SIZE_EXT[size]
    # size is in the filename, not just the extension - "large"/"normal"/"small"/"art_crop" all
    # share the .jpg extension, and without this they'd collide on the same cache_path and
    # silently serve each other's image.
    cache_path = cache_path_for(scryfall_id, face, size)
    if os.path.exists(cache_path):
        return FileResponse(cache_path, media_type=media_type, headers=_HIT_HEADERS)

    key = f"{scryfall_id}/{face}/{size}"
    negative_expiry = _negative_cache.get(key)
    if negative_expiry and datetime.now() < negative_expiry:
        raise HTTPException(404, f"No '{size}' image for ScryfallID='{scryfall_id}' face='{face}'")

    async with _get_image_fetch_lock(key):
        # Re-check now that we hold the lock: another request for this same key may have
        # completed the fetch (or hit the negative cache) while we were waiting on it. Still a
        # MISS - this request waited out that download.
        if os.path.exists(cache_path):
            return FileResponse(cache_path, media_type=media_type, headers=_MISS_HEADERS)
        negative_expiry = _negative_cache.get(key)
        if negative_expiry and datetime.now() < negative_expiry:
            raise HTTPException(404, f"No '{size}' image for ScryfallID='{scryfall_id}' face='{face}'")

        # The API call below shares scryfall_get()'s 2/second lock with every other Scryfall lookup,
        # so a page of misses (a whole deck in Print Cards) queued behind it one at a time. The
        # print cache already holds the png/large CDN URL, and the CDN (cards.scryfall.io) isn't
        # under the API's rate limit - so when the caller names the card, skip the API entirely.
        image_url = None
        if name and size in ("png", "large"):
            image_url = await _cdn_url_from_print_cache(name, scryfall_id, face, size)
        logger.info(f"GET /scryfall-cache/image/{scryfall_id} | face={face} size={size} "
                    f"(cache miss{', URL from print cache' if image_url else ''})")

        if not image_url:
            response = await scryfall_get(f"{BASE_URL}/cards/{scryfall_id}")
            if response.status_code == 429:
                raise HTTPException(503, "Scryfall is rate-limiting requests right now — try again shortly")
            if response.status_code != 200:
                _negative_cache[key] = datetime.now() + _NEGATIVE_CACHE_TTL
                raise HTTPException(404, f"ScryfallID='{scryfall_id}' not found via Scryfall")
            card = response.json()

            # Mirrors trim_print()'s image-location logic: a single image_uris for normal cards, or
            # per-face image_uris (front/back) for transform/modal-DFC cards.
            if "image_uris" in card:
                if face == "front":
                    image_url = card["image_uris"].get(size)
            elif "card_faces" in card:
                faces = card["card_faces"]
                face_index = 0 if face == "front" else 1
                if face_index < len(faces):
                    image_url = (faces[face_index].get("image_uris") or {}).get(size)
            if not image_url:
                _negative_cache[key] = datetime.now() + _NEGATIVE_CACHE_TTL
                raise HTTPException(404, f"No '{size}' image for ScryfallID='{scryfall_id}' face='{face}'")

        img_response = await asyncio.to_thread(requests.get, image_url, headers=HEADERS, timeout=20)
        if img_response.status_code != 200:
            raise HTTPException(502, "Failed to download image from Scryfall")

        # Atomic, so two concurrent cache-miss requests for the same image can't interleave into a
        # corrupt file.
        await asyncio.to_thread(atomic_write, cache_path, img_response.content)
        return FileResponse(cache_path, media_type=media_type, headers=_MISS_HEADERS)