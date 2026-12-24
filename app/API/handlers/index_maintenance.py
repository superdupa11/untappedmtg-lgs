import asyncio
import json
import os
import sys
from datetime import datetime

import API.handlers.config as cf
import API.handlers.db as db
import API.handlers.schedule as schedule
import API.handlers.sql_handler as sql
from API.handlers.logs import Logging

logger = Logging()

STATE_DIR = str(cf.APP_FILES_DIR / "IndexMaintenance")
LAST_REBUILD_FILE = f"{STATE_DIR}/last_rebuild.json"

DEFAULT_REBUILD_FREQUENCY_HOURS = 168  # weekly
DEFAULT_REBUILD_TIME = "02:30"


def get_last_rebuild_status() -> dict | None:
    if not os.path.exists(LAST_REBUILD_FILE):
        return None
    with open(LAST_REBUILD_FILE, "r") as f:
        return json.load(f)


def _write_last_rebuild(started: datetime, rebuilt: list[str], failed: list[str]) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(LAST_REBUILD_FILE, "w") as f:
        json.dump({
            "startedAt": started.isoformat(),
            "completedAt": datetime.now().isoformat(),
            "tableCount": len(rebuilt),
            "failedTables": failed,
        }, f)


def _rebuild_settings() -> tuple[bool, int, str]:
    try:
        settings = cf.load_config("Index-Maintenance")
    except Exception:
        settings = {}
    return (
        settings.get("enabled", False),
        settings.get("rebuild_frequency_hours", DEFAULT_REBUILD_FREQUENCY_HOURS),
        settings.get("rebuild_time", DEFAULT_REBUILD_TIME),
    )


def is_due_for_scheduled_rebuild() -> bool:
    enabled, frequency_hours, rebuild_time = _rebuild_settings()
    return bool(enabled) and schedule.is_due(get_last_rebuild_status(), frequency_hours, rebuild_time)


async def rebuild_all_indexes() -> dict:
    """Routine index and statistics upkeep on every table, through the database backend
    (db.maintain): an ANALYZE per table. One statement per table, so a single bad table can't abort the run."""
    started = datetime.now()
    rebuilt, failed = await db.maintain()
    _write_last_rebuild(started, rebuilt, failed)
    logger.info(f"Index maintenance complete: {len(rebuilt)} table(s) done, {len(failed)} failed")
    return {"tableCount": len(rebuilt), "failedTables": failed, "completedAt": datetime.now().isoformat()}


async def _run_cron_check() -> None:
    await sql.init_pool()
    try:
        if is_due_for_scheduled_rebuild():
            logger.info("Index maintenance: due, starting rebuild")
            await rebuild_all_indexes()
        else:
            logger.debug("Index maintenance: not due yet")
    except Exception as exc:
        logger.error(f"Index maintenance (cron): {exc}")
    finally:
        await sql.close_pool()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "go-cron":
        asyncio.run(_run_cron_check())
