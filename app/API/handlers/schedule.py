"""When a job that runs at a set time of day is due: the Archidekt sync, the Scryfall bulk refresh and
the index rebuild. Each job's cron checks every 15 minutes.

A job is due once its latest slot has passed and its last run started before that slot. Slots fall at
the job's time of day and every frequency_hours after it. These jobs used to count frequency_hours from
when the last run finished. Every run then missed its slot's tick and ran on the next one, so each job
started 15 minutes later every day.
"""
from datetime import datetime, timedelta

# Slots are counted from this day at the job's time of day, so a frequency that doesn't divide a day
# still lands on the same times run after run. 2001-01-01 was a Monday, so a weekly job runs on Mondays.
SLOT_EPOCH = datetime(2001, 1, 1)


def _hour_minute(time_of_day: str) -> tuple[int, int]:
    hour, minute = (int(p) for p in str(time_of_day).split(":"))
    return hour, minute


def latest_slot(now: datetime, frequency_hours: int, time_of_day: str) -> datetime:
    hour, minute = _hour_minute(time_of_day)
    first = SLOT_EPOCH.replace(hour=hour, minute=minute)
    period = timedelta(hours=max(1, int(frequency_hours)))
    return first + (now - first) // period * period


def is_due(status: dict | None, frequency_hours: int, time_of_day: str, now: datetime | None = None) -> bool:
    """`status` is the job's last-run file: startedAt, or only completedAt in files written before
    startedAt was recorded. None means the job has never run."""
    now = now or datetime.now()
    if status is None:
        # Never run: fire on the first tick at or after the time of day.
        return (now.hour, now.minute) >= _hour_minute(time_of_day)
    last_started = datetime.fromisoformat(status.get("startedAt") or status["completedAt"])
    return last_started < latest_slot(now, frequency_hours, time_of_day)
