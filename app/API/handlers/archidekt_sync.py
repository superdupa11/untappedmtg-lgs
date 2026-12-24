import asyncio
import json
import os
import sys
from datetime import datetime

import API.handlers.config as cf
import API.handlers.schedule as schedule
import API.handlers.sql_handler as sql
from API.handlers.background_tasks import archidekt_updates
from API.handlers.logs import Logging

logger = Logging()

SYNC_STATE_DIR = str(cf.APP_FILES_DIR / "ArchidektSync")
LAST_SYNC_FILE = f"{SYNC_STATE_DIR}/last_sync.json"

DEFAULT_REFRESH_FREQUENCY_HOURS = 24
DEFAULT_REFRESH_TIME = "05:00"
DEFAULT_QUERY_DELAY_SECONDS = 5
DEFAULT_ACTIVE_DECKS_ONLY = True


def get_last_sync_status() -> dict | None:
    if not os.path.exists(LAST_SYNC_FILE):
        return None
    with open(LAST_SYNC_FILE, "r") as f:
        return json.load(f)


def _write_last_sync(started: datetime, deck_count: int) -> None:
    os.makedirs(SYNC_STATE_DIR, exist_ok=True)
    with open(LAST_SYNC_FILE, "w") as f:
        json.dump({"startedAt": started.isoformat(), "completedAt": datetime.now().isoformat(),
                   "deckCount": deck_count}, f)


def _sync_settings() -> tuple[bool, int, str, int, bool]:
    try:
        settings = cf.load_config("Archidekt-Settings")
    except Exception:
        settings = {}
    return (
        settings.get("enabled", False),
        settings.get("refresh_frequency_hours", DEFAULT_REFRESH_FREQUENCY_HOURS),
        settings.get("refresh_time", DEFAULT_REFRESH_TIME),
        settings.get("query_delay_seconds", DEFAULT_QUERY_DELAY_SECONDS),
        settings.get("active_decks_only", DEFAULT_ACTIVE_DECKS_ONLY),
    )


def is_due_for_scheduled_sync() -> bool:
    enabled, frequency_hours, refresh_time, _, _ = _sync_settings()
    return bool(enabled) and schedule.is_due(get_last_sync_status(), frequency_hours, refresh_time)


async def run_archidekt_sync() -> dict:
    started = datetime.now()
    _, _, _, query_delay_seconds, active_decks_only = _sync_settings()
    logger.info(f"Archidekt sync: starting (active_only={active_decks_only})")
    deck_count = await archidekt_updates(delay=query_delay_seconds, active=active_decks_only) or 0
    _write_last_sync(started, deck_count)
    logger.info(f"Archidekt sync complete: {deck_count} decks")
    return {"deckCount": deck_count, "completedAt": datetime.now().isoformat()}


async def _run_cron_check() -> None:
    await sql.init_pool()
    try:
        if is_due_for_scheduled_sync():
            logger.info("Archidekt sync: due, starting sync")
            await run_archidekt_sync()
        else:
            logger.debug("Archidekt sync: not due yet")
    except Exception as exc:
        logger.error(f"Archidekt sync (cron): {exc}")
    finally:
        await sql.close_pool()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "go-cron":
        asyncio.run(_run_cron_check())
