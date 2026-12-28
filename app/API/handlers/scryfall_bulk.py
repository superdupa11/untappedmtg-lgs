import asyncio
import json
import os
import sys
import zlib
from datetime import datetime

import requests

import API.handlers.config as cf
import API.handlers.schedule as schedule
import API.handlers.sql_handler as sql
from API.classes.c_scryfall import trim_print
from API.handlers.logs import Logging

logger = Logging()

BULK_DATA_DIR = str(cf.APP_FILES_DIR / "ScryfallBulkData")
# JSON Lines, one card object per line (see iter_bulk_cards()).
BULK_DATA_FILE = f"{BULK_DATA_DIR}/default-cards.jsonl"
# The single JSON array Scryfall served until late July 2026, deleted by the first refresh that
# replaces it.
LEGACY_BULK_DATA_FILE = f"{BULK_DATA_DIR}/default-cards.json"
LAST_REFRESH_FILE = f"{BULK_DATA_DIR}/last_refresh.json"
SCRYFALL_BULK_DATA_URL = "https://api.scryfall.com/bulk-data"
# Scryfall wants every request to name the app that sends it (https://scryfall.com/docs/api).
HEADERS = {"User-Agent": "UntappedMTG-LGS/1.0", "Accept": "application/json"}

DEFAULT_REFRESH_FREQUENCY_HOURS = 24
DEFAULT_REFRESH_TIME = "04:00"

# Sanity floor for a fresh bulk file before it's allowed to replace the cache - Scryfall has
# ~38k distinct paper+digital card names, so anything well below that means a bad/partial file.
MIN_CARD_NAMES = 20000
# ...and a new refresh may not shrink the name count by more than this vs. the last good one.
MIN_CARD_NAMES_RATIO_VS_LAST = 0.9


def bulk_data_file_exists() -> bool:
    return os.path.exists(BULK_DATA_FILE)


def iter_bulk_cards(path: str = BULK_DATA_FILE):
    """Every card object in a bulk-data file, one per line, streamed so the ~600MB file is never
    held in memory at once."""
    with open(path, "rb") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def get_last_refresh_status() -> dict | None:
    if not os.path.exists(LAST_REFRESH_FILE):
        return None
    with open(LAST_REFRESH_FILE, "r") as f:
        return json.load(f)


def _write_last_refresh(started: datetime, card_count: int) -> None:
    os.makedirs(BULK_DATA_DIR, exist_ok=True)
    with open(LAST_REFRESH_FILE, "w") as f:
        json.dump({"startedAt": started.isoformat(), "completedAt": datetime.now().isoformat(),
                   "cardCount": card_count}, f)


def _refresh_settings() -> tuple[int, str]:
    try:
        settings = cf.load_config("Scryfall-Settings")
    except Exception:
        return DEFAULT_REFRESH_FREQUENCY_HOURS, DEFAULT_REFRESH_TIME
    return (
        settings.get("bulk_refresh_frequency_hours", DEFAULT_REFRESH_FREQUENCY_HOURS),
        settings.get("bulk_refresh_time", DEFAULT_REFRESH_TIME),
    )


def is_due_for_scheduled_refresh() -> bool:
    # A store that has never refreshed (and whose startup-on-missing-file check didn't cover it,
    # e.g. it failed) refreshes on the first tick at or after the time of day.
    frequency_hours, refresh_time = _refresh_settings()
    return schedule.is_due(get_last_refresh_status(), frequency_hours, refresh_time)


def _download_and_build_rows() -> list[tuple]:
    """Synchronous, CPU/IO-bound pipeline (network download + streaming parse). Run via
    asyncio.to_thread() so it doesn't block the event loop for the whole ~minute-plus duration —
    a plain `await`-free async function calling this directly would freeze every other request
    on the single-worker event loop for as long as the download+parse takes."""
    os.makedirs(BULK_DATA_DIR, exist_ok=True)

    logger.info("Scryfall bulk refresh: fetching bulk-data index")
    index_response = requests.get(SCRYFALL_BULK_DATA_URL, headers=HEADERS, timeout=30)
    index_response.raise_for_status()
    bulk_items = index_response.json().get("data", [])
    default_cards = next((item for item in bulk_items if item.get("type") == "default_cards"), None)
    if not default_cards:
        raise LookupError("Scryfall bulk-data index did not include a 'default_cards' entry")
    # Scryfall's bulk files are gzipped JSON Lines. The plain JSON array this used to read
    # (`download_uri`) disappeared in late July 2026, and every refresh failed on it after that.
    download_uri = default_cards.get("jsonl_download_uri")
    if not download_uri:
        raise LookupError("Scryfall's 'default_cards' bulk entry has no 'jsonl_download_uri'")

    # Download to a temp file and only swap it over BULK_DATA_FILE once it has fully parsed and
    # passed the sanity check below - the image warmer reads BULK_DATA_FILE independently, so a
    # dropped connection mid-download must never leave a truncated file in its place. The temp
    # name is per process: the web app's startup refresh and the cron's can overlap.
    temp_file = f"{BULK_DATA_FILE}.download-{os.getpid()}"
    try:
        rows = _download_and_parse(download_uri, temp_file)
        _check_card_name_count(len(rows))
    except BaseException:
        try:
            os.remove(temp_file)
        except OSError:
            pass
        raise
    os.replace(temp_file, BULK_DATA_FILE)
    if os.path.exists(LEGACY_BULK_DATA_FILE):
        os.remove(LEGACY_BULK_DATA_FILE)
    return rows


def _check_card_name_count(card_count: int) -> None:
    """Refuse a bulk file that would shrink the cache to a suspicious size - a valid-but-partial
    response from Scryfall would otherwise silently wipe most of ScryfallPrintCache."""
    if card_count < MIN_CARD_NAMES:
        raise ValueError(f"Scryfall bulk file only produced {card_count} card names "
                         f"(minimum {MIN_CARD_NAMES}) - keeping the existing cache")
    last_count = (get_last_refresh_status() or {}).get("cardCount") or 0
    if card_count < last_count * MIN_CARD_NAMES_RATIO_VS_LAST:
        raise ValueError(f"Scryfall bulk file produced {card_count} card names vs. {last_count} "
                         f"last refresh - keeping the existing cache")


def _download_and_parse(download_uri: str, temp_file: str) -> list[tuple]:
    logger.info(f"Scryfall bulk refresh: downloading {download_uri}")
    # Served as application/gzip with no Content-Encoding, so requests hands back the gzip bytes
    # as-is. Unpacking them as they arrive means this parse and every image warm read plain lines,
    # rather than decompressing the whole file on each pass.
    gunzip = zlib.decompressobj(16 + zlib.MAX_WBITS)
    with requests.get(download_uri, headers=HEADERS, stream=True, timeout=300) as dl:
        dl.raise_for_status()
        with open(temp_file, "wb") as f:
            for chunk in dl.iter_content(chunk_size=1024 * 1024):
                f.write(gunzip.decompress(chunk))
            f.write(gunzip.flush())
    # One card per line means a cut-off download would still parse, just short - so check the
    # gzip stream actually reached its end.
    if not gunzip.eof:
        raise IOError("Scryfall bulk download ended before the end of the file")

    logger.info("Scryfall bulk refresh: parsing + grouping prints")
    # Each print is held as its trim_print() JSON, not as a dict, and only the newest print's
    # legalities are kept: as Python objects, ~110k prints took ~750MB, which with the app itself
    # went past the container's 1GB limit and got it OOM-killed.
    prints_by_name: dict[str, list[tuple[str, str]]] = {}
    # Legalities and type line are effectively per-card, not per-print -- the most recent print's
    # (the first one seen, on a tie) is canonical.
    newest_by_name: dict[str, tuple[str, str, str]] = {}
    now = datetime.now()
    for card in iter_bulk_cards(temp_file):
        name = (card.get("name") or "").strip()
        if not name:
            continue
        faces = card.get("card_faces") or []
        # Reversible cards (e.g. Secret Lair double-sided reprints) are named "X // X" by
        # Scryfall (or "X // Y // X" for an adventure/omen card), which would file them under a
        # name no deck/lookup ever uses - de-dupe the parts so they group with the regular
        # printings instead. They also carry no top-level type line.
        if card.get("layout") == "reversible_card":
            name = " // ".join(dict.fromkeys(part.strip() for part in name.split(" // ")))
        type_line = card.get("type_line") or (faces[0].get("type_line") if faces else "") or ""
        released_at = card.get("released_at") or ""
        prints_by_name.setdefault(name, []).append((released_at, json.dumps(trim_print(card))))
        if name not in newest_by_name or released_at > newest_by_name[name][0]:
            newest_by_name[name] = (released_at, json.dumps(card.get("legalities") or {}), type_line)

    rows = []
    for name, prints in prints_by_name.items():
        prints.sort(key=lambda p: p[0], reverse=True)
        # Same text json.dumps() gives the whole list: its items joined by ", ".
        prints_json = "[" + ", ".join(trimmed for _, trimmed in prints) + "]"
        _, legalities_json, type_line = newest_by_name[name]
        rows.append((name.lower(), prints_json, legalities_json, type_line, now))
    return rows


async def refresh_bulk_data() -> dict:
    started = datetime.now()
    rows = await asyncio.to_thread(_download_and_build_rows)

    logger.info(f"Scryfall bulk refresh: writing {len(rows)} card names to ScryfallPrintCache")
    if not await sql.replace_scryfall_print_cache(rows):
        raise RuntimeError("Failed to write Scryfall bulk data to ScryfallPrintCache")

    _write_last_refresh(started, len(rows))
    logger.info(f"Scryfall bulk refresh complete: {len(rows)} card names")

    # A failed warm must not fail the print-cache refresh that already committed above - swallow
    # and log so this cron tick still reports success even if the image warm errors out.
    try:
        import API.handlers.scryfall_images as scryfall_images
        await scryfall_images.warm_image_cache()
    except Exception as exc:
        logger.error(f"Scryfall bulk refresh: image cache warm failed: {exc}")

    return {"cardCount": len(rows), "completedAt": datetime.now().isoformat()}


async def _run_cron_check() -> None:
    await sql.init_pool()
    try:
        if is_due_for_scheduled_refresh():
            logger.info("Scryfall bulk refresh: due, starting refresh")
            await refresh_bulk_data()
        else:
            logger.debug("Scryfall bulk refresh: not due yet")
    except Exception as exc:
        logger.error(f"Scryfall bulk refresh (cron): {exc}")
    finally:
        await sql.close_pool()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "go-cron":
        asyncio.run(_run_cron_check())
