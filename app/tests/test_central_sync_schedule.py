"""Unit tests for is_due_for_scheduled_sync (API/handlers/central_sync.py): the 15-minute cron tick
must start a sync even when it lands a moment short of the interval since the last run's stamp.
No database and no Central: the settings and last_sync.json are faked.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from datetime import datetime, timedelta
from unittest import mock

import API.handlers.central_sync as cs


class ScheduledSyncDueTest(unittest.TestCase):
    def check(self, since_last_run, frequency=15, enabled=True):
        settings = {"enabled": enabled, "api_key": "key", "sync_frequency_minutes": frequency}
        watermarks = {} if since_last_run is None else {"_last_run": (datetime.now() - since_last_run).isoformat()}
        with mock.patch.object(cs, "_settings", return_value=settings), \
                mock.patch.object(cs, "_read_watermarks", return_value=watermarks):
            return cs.is_due_for_scheduled_sync()

    def test_never_run_is_due(self):
        self.assertTrue(self.check(None))

    def test_tick_just_short_of_the_interval_is_due(self):
        # A run's stamp lands a moment after its tick, so the next tick can come just under 15
        # minutes later. Prod skipped every such tick on 2026-11-19 (syncs at 12:15, 12:45, 13:15).
        self.assertTrue(self.check(timedelta(minutes=14, seconds=59, milliseconds=600)))

    def test_tick_right_after_a_manual_sync_is_not_due(self):
        self.assertFalse(self.check(timedelta(minutes=2)))

    def test_thirty_minute_setting_skips_one_tick_and_runs_on_the_next(self):
        self.assertFalse(self.check(timedelta(minutes=15), frequency=30))
        self.assertTrue(self.check(timedelta(minutes=29, seconds=59), frequency=30))

    def test_turned_off_is_never_due(self):
        self.assertFalse(self.check(None, enabled=False))
        self.assertFalse(self.check(timedelta(hours=5), enabled=False))

    def test_stamp_in_the_future_is_due(self):
        # The clock went back: an hour at the fall DST change, six when the container moved from
        # UTC to Chicago (Tududi 433). Waiting for it to catch up would stop the syncs that long.
        self.assertTrue(self.check(timedelta(minutes=-50)))
        self.assertTrue(self.check(timedelta(hours=-6)))


if __name__ == "__main__":
    unittest.main()
