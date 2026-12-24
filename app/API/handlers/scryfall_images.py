import asyncio
import json
import os
import sys
from datetime import datetime

import requests

import API.handlers.scryfall_bulk as scryfall_bulk
import API.handlers.sql_handler as sql
from API.handlers.config import APP_FILES_DIR
from API.handlers.files import atomic_write
from API.handlers.logs import Logging

logger = Logging()

# Same "App_Files/<X>/" runtime-data convention as ScryfallBulkData (each gets its own
# .gitignore). Print art at a given ID+face+size never changes, so a
# cache hit is a plain disk read and never touches Scryfall again — see get_cached_image() in
# routers/scryfall.py, the on-demand counterpart to the warm() path here.
IMAGE_CACHE_DIR = str(APP_FILES_DIR / "ScryfallImageCache")
LAST_WARM_FILE = f"{IMAGE_CACHE_DIR}/last_warm.json"
IMAGE_CACHE_HEADERS = {"Cache-Control": "public, max-age=31536000, immutable"}
IMAGE_SIZE_EXT = {
    "png": (".png", "image/png"),
    "large": (".jpg", "image/jpeg"),
    "normal": (".jpg", "image/jpeg"),
    "small": (".jpg", "image/jpeg"),
    "art_crop": (".jpg", "image/jpeg"),
}

# Bounded concurrency for the warm's image downloads - these hit cards.scryfall.io (the CDN),
# not api.scryfall.com, so they deliberately do NOT go through scryfall.py's scryfall_get()/its
# 0.5s-interval lock, which exists only for Scryfall's stricter API rate-limit tier.
WARM_DOWNLOAD_CONCURRENCY = 8
WARM_DOWNLOAD_TIMEOUT = 20

_warm_lock = asyncio.Lock()


def cache_path_for(scryfall_id: str, face: str, size: str) -> str:
    ext, _ = IMAGE_SIZE_EXT[size]
    return f"{IMAGE_CACHE_DIR}/{scryfall_id}/{face}_{size}{ext}"


def get_last_warm_status() -> dict | None:
    if not os.path.exists(LAST_WARM_FILE):
        return None
    with open(LAST_WARM_FILE, "r") as f:
        return json.load(f)


def _write_last_warm(status: dict) -> None:
    os.makedirs(IMAGE_CACHE_DIR, exist_ok=True)
    with open(LAST_WARM_FILE, "w") as f:
        json.dump(status, f)


async def _scope_id_sizes() -> dict[str, set[str]]:
    """Maps ScryfallID -> the image size(s) that ID's pages actually request, scoped to what the
    player/deck pages show rather than mirroring the whole Scryfall image library (~30k+ prints)
    onto this app's image-cache volume. Per-source queries swallow errors so one missing table
    can't break the whole warm."""
    id_sizes: dict[str, set[str]] = {}

    async def add(size: str, query: str):
        try:
            rows = await sql.select(query, headers=["ScryfallID"])
        except Exception as exc:
            logger.debug(f"Scryfall image warm: skipping scope query ({exc})")
            return
        for row in rows:
            scryfall_id = row["ScryfallID"]
            if scryfall_id:
                id_sizes.setdefault(scryfall_id, set()).add(size)

    await add("art_crop", "SELECT DISTINCT FavoriteCardScryfallID AS ScryfallID FROM Players WHERE FavoriteCardScryfallID IS NOT NULL")
    # Every page shows a deck's commander as its print's art_crop through this cache
    # (commander_art_url() in routers/decks.py), as do the deck-builder picker and draft offers.
    await add("art_crop", "SELECT DISTINCT CommanderImageScryfallID AS ScryfallID FROM Decks WHERE CommanderImageScryfallID IS NOT NULL")
    await add("art_crop", "SELECT DISTINCT Commander2ImageScryfallID AS ScryfallID FROM Decks WHERE Commander2ImageScryfallID IS NOT NULL")
    await add("art_crop", "SELECT DISTINCT ScryfallID FROM DeckCards WHERE ScryfallID IS NOT NULL")
    return id_sizes


def _card_faces(card: dict) -> list[tuple[str, dict]]:
    """Returns [(face_name, image_uris_dict), ...] for one bulk-JSON card object - a single
    ("front", ...) entry for a normal card, or up to two (front/back) entries for a
    transform/modal-DFC card. Mirrors get_cached_image()'s per-face image_uris resolution in
    routers/scryfall.py; factored out here since both _resolve_missing_downloads (below) and
    _resolve_broad_art_candidates need identical DFC handling."""
    if "image_uris" in card:
        return [("front", card["image_uris"])]
    if "card_faces" in card:
        return [
            ("front" if i == 0 else "back", face.get("image_uris") or {})
            for i, face in enumerate(card["card_faces"][:2])
        ]
    return []


def _resolve_missing_downloads(id_sizes: dict[str, set[str]]) -> tuple[list[tuple[str, str]], int]:
    """Single streaming pass over the bulk-data file scryfall_bulk.py already downloads,
    resolving each (id, face, size) in id_sizes to a CDN image URL - skipping anything already on
    disk so a re-run with nothing new is near-free. Returns (to_download, skipped_count)
    where to_download is a list of (image_url, cache_path) pairs.

    Mirrors trim_print()'s/get_cached_image()'s image-location logic: a single image_uris for
    normal cards, or per-face image_uris (front/back) for transform/modal-DFC cards. Reads the
    raw bulk file rather than ScryfallPrintCache because trim_print() only stores png/large -
    art_crop (needed for Players and deck commanders) isn't in the trimmed cache."""
    to_download: list[tuple[str, str]] = []
    skipped = 0
    if not os.path.exists(scryfall_bulk.BULK_DATA_FILE):
        logger.info("Scryfall image warm: bulk-data file not present yet, skipping warm")
        return to_download, skipped

    for card in scryfall_bulk.iter_bulk_cards():
        sizes = id_sizes.get(card.get("id"))
        if not sizes:
            continue
        for face_name, image_uris in _card_faces(card):
            for size in sizes:
                url = image_uris.get(size)
                if not url:
                    continue
                cache_path = cache_path_for(card["id"], face_name, size)
                if os.path.exists(cache_path):
                    skipped += 1
                    continue
                to_download.append((url, cache_path))
    return to_download, skipped


async def _download_one(sem: asyncio.Semaphore, url: str, cache_path: str) -> bool:
    async with sem:
        try:
            response = await asyncio.to_thread(requests.get, url, headers=scryfall_bulk.HEADERS, timeout=WARM_DOWNLOAD_TIMEOUT)
        except Exception as exc:
            logger.error(f"Scryfall image warm: failed to download {url}: {exc}")
            return False
        if response.status_code != 200:
            logger.error(f"Scryfall image warm: {response.status_code} downloading {url}")
            return False
        # Atomic, so the on-demand route in routers/scryfall.py fetching the same image can't
        # interleave with this write into a corrupt file.
        await asyncio.to_thread(atomic_write, cache_path, response.content)
        return True


async def warm_image_cache() -> dict:
    """Pre-warms IMAGE_CACHE_DIR for every ScryfallID the site actually shows, so the store page
    (and player/deck art) become a pure disk-read path instead of an on-demand Scryfall API call
    per cache miss. Guarded by _warm_lock so two warms can't run concurrently within this process
    (e.g. a manual admin trigger racing the scheduled one) - this does not extend across the
    separate `go-cron` process crontab.txt also runs scryfall_bulk on, which is an existing
    limitation of that cron script (it has no cross-process guard either)."""
    if _warm_lock.locked():
        logger.info("Scryfall image warm: a run is already in progress, skipping")
        return {"skipped": True}

    async with _warm_lock:
        started_at = datetime.now()
        id_sizes = await _scope_id_sizes()
        to_download, skipped = await asyncio.to_thread(_resolve_missing_downloads, id_sizes)
        total = len(to_download)
        logger.info(f"Scryfall image warm: {total} image(s) to download, {skipped} already cached")

        sem = asyncio.Semaphore(WARM_DOWNLOAD_CONCURRENCY)
        progress_interval = max(total // 10, 50)

        async def run_one(index: int, url: str, cache_path: str) -> bool:
            ok = await _download_one(sem, url, cache_path)
            if index % progress_interval == 0:
                logger.info(f"Scryfall image warm: {index}/{total} processed")
            return ok

        results = await asyncio.gather(*(
            run_one(i, url, cache_path) for i, (url, cache_path) in enumerate(to_download, start=1)
        ))
        downloaded = sum(1 for ok in results if ok)
        failed = total - downloaded

        status = {
            "startedAt": started_at.isoformat(),
            "completedAt": datetime.now().isoformat(),
            "scopeSize": len(id_sizes),
            "downloaded": downloaded,
            "skipped": skipped,
            "failed": failed,
        }
        _write_last_warm(status)
        logger.info(f"Scryfall image warm complete: downloaded={downloaded} skipped={skipped} failed={failed}")
        return status


# ---------------------------------------------------------------------------------------------
# Broad opportunistic art-crop pre-warm: unlike warm_image_cache() above (scoped to exactly what
# this LGS's own DB references), this gradually downloads art_crop for a wide slice of Scryfall's
# whole illustrated-card library, so a *fresh* commander search in decks_create.html/deck_edit.html
# (a card nobody has added to a Deck yet) is increasingly likely to already be
# on disk too. Scryfall's own rate-limit docs (scryfall.com/docs/api/rate-limits) state: "The
# direct file origins located at *.scryfall.io do not have rate limits" - only api.scryfall.com
# (the JSON API, never touched here) has hard per-endpoint limits. So WARM_BROAD_ART_BATCH_SIZE is
# sized for our own resource pacing, not Scryfall compliance - don't shrink it out of rate-limit
# caution that doesn't apply to this path.
# ---------------------------------------------------------------------------------------------

LAST_BROAD_WARM_FILE = f"{IMAGE_CACHE_DIR}/last_broad_warm.json"

# 5000 candidates/tick * 96 ticks/day (crontab.txt's */15 * * * *) comfortably covers Scryfall's
# ~54,785 distinct illustration_ids (deduped by _resolve_broad_art_candidates()) in ~11 ticks -
# well under 3 hours from a cold cache, not days - since the CDN has no rate limit to pace around
# (see module note above). Each tick's download work (limit / WARM_DOWNLOAD_CONCURRENCY=8 batches
# of ~72.5KB art_crop JPEGs, ~0.4-0.55s/image cold) can run close to or over the 15-minute tick
# budget on the first couple of cold-cache ticks - that's fine, _broad_warm_lock just makes the
# next tick wait rather than overlap. Steady-state disk footprint once fully warmed: ~54,785 *
# 72.5KB =~ 3.9GB. Hardcoded (not config.ini-driven) to match WARM_DOWNLOAD_CONCURRENCY's style.
WARM_BROAD_ART_BATCH_SIZE = 5000

_broad_warm_lock = asyncio.Lock()


def get_last_broad_warm_status() -> dict | None:
    if not os.path.exists(LAST_BROAD_WARM_FILE):
        return None
    with open(LAST_BROAD_WARM_FILE, "r") as f:
        return json.load(f)


def _write_last_broad_warm(status: dict) -> None:
    os.makedirs(IMAGE_CACHE_DIR, exist_ok=True)
    with open(LAST_BROAD_WARM_FILE, "w") as f:
        json.dump(status, f)


def _resolve_broad_art_candidates(limit: int) -> tuple[list[tuple[str, str]], int]:
    """Single streaming pass over the same bulk-data file _resolve_missing_downloads() reads,
    deduping by illustration_id (Scryfall's own "same piece of art" key - falls back to the
    print's own id for the rare card lacking one, e.g. some Art Series/token entries) so a
    reprint sharing art with an earlier printing is only ever downloaded once, under whichever
    print id is encountered first. Front face's art_crop only - this warm exists to make the
    decks_create/deck_edit art-print picker instant, which only ever shows front-face art_crop
    thumbnails (loadArtPrints()). Stops as soon as `limit` not-yet-cached candidates are
    collected, so one cron tick's work stays bounded - skip-if-on-disk is itself the
    resume/checkpoint mechanism, same as _resolve_missing_downloads() above; there is no
    persisted cursor. Because dedup keeps only the first-seen print per illustration_id, this
    warms one representative print per unique artwork, not literally every print of every card
    (mirrors Scryfall's own unique_artwork semantics) - a user picking a different reprint of the
    same art in the UI can still be a cache miss, which just falls through to the existing
    on-demand proxy path (get_cached_image() in routers/scryfall.py) unchanged, not a regression.
    Returns (to_download, skipped_count)."""
    to_download: list[tuple[str, str]] = []
    seen_illustrations: set[str] = set()
    skipped = 0
    if not os.path.exists(scryfall_bulk.BULK_DATA_FILE):
        logger.info("Scryfall broad art warm: bulk-data file not present yet, skipping")
        return to_download, skipped

    for card in scryfall_bulk.iter_bulk_cards():
        if len(to_download) >= limit:
            break
        illustration_id = card.get("illustration_id") or card.get("id")
        if not illustration_id or illustration_id in seen_illustrations:
            continue
        seen_illustrations.add(illustration_id)
        faces = _card_faces(card)
        if not faces:
            continue
        face_name, image_uris = faces[0]
        url = image_uris.get("art_crop")
        if not url:
            continue
        cache_path = cache_path_for(card["id"], face_name, "art_crop")
        if os.path.exists(cache_path):
            skipped += 1
            continue
        to_download.append((url, cache_path))
    return to_download, skipped


async def warm_broad_art_cache(limit: int = WARM_BROAD_ART_BATCH_SIZE) -> dict:
    """Gradually pre-warms art_crop for a broad slice of Scryfall's whole illustrated-card
    library (see module note above). Capped to `limit` not-yet-cached illustrations per call,
    intended to run every 15 minutes via crontab.txt like this app's other periodic jobs. Uses
    _broad_warm_lock, deliberately separate from warm_image_cache()'s _warm_lock: this is a slow,
    low-priority trickle that runs far more often (every tick) than the narrow warm (daily
    bulk-refresh + occasional admin trigger) - sharing one lock would let a broad run in progress
    cause the small, latency-sensitive narrow warm to silently no-op via its own "skip if locked"
    check, which today only ever races two rare/fast triggers against each other. No is-due gate:
    unlike bulk_refresh/index_maintenance/archidekt_sync's periodic-refresh jobs (which gate on
    elapsed-time-since-last-run because redoing the same work sooner has a cost), this is a
    monotonic backfill with no staleness concept - a cached art_crop never goes stale (see
    IMAGE_CACHE_DIR's docstring at the top of this file) - so running unconditionally every tick
    and relying on the skip-if-cached check to taper work toward zero is simpler and correct. Note
    the *download* cost tapers to zero once caught up, but the full bulk-file scan in
    _resolve_broad_art_candidates() does not - every tick still pays for one linear pass over the
    whole bulk file to confirm nothing's missing, a fixed per-tick cost forever (same order of
    magnitude as the narrow warm's one daily scan)."""
    if _broad_warm_lock.locked():
        logger.info("Scryfall broad art warm: a run is already in progress, skipping")
        return {"skipped": True}

    async with _broad_warm_lock:
        started_at = datetime.now()
        to_download, skipped = await asyncio.to_thread(_resolve_broad_art_candidates, limit)
        total = len(to_download)
        logger.info(f"Scryfall broad art warm: {total} image(s) to download, {skipped} already cached")

        sem = asyncio.Semaphore(WARM_DOWNLOAD_CONCURRENCY)
        results = await asyncio.gather(*(
            _download_one(sem, url, cache_path) for url, cache_path in to_download
        ))
        downloaded = sum(1 for ok in results if ok)
        failed = total - downloaded

        status = {
            "startedAt": started_at.isoformat(),
            "completedAt": datetime.now().isoformat(),
            "downloaded": downloaded,
            "skipped": skipped,
            "failed": failed,
        }
        _write_last_broad_warm(status)
        logger.info(f"Scryfall broad art warm complete: downloaded={downloaded} skipped={skipped} failed={failed}")
        return status


async def _run_cron_check() -> None:
    await sql.init_pool()
    try:
        await warm_broad_art_cache()
    except Exception as exc:
        logger.error(f"Scryfall broad art warm (cron): {exc}")
    finally:
        await sql.close_pool()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "go-cron":
        asyncio.run(_run_cron_check())
