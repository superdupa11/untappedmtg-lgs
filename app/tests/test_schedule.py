"""Unit tests for API/handlers/schedule.py, which decides when the Archidekt sync, the Scryfall bulk
refresh and the index rebuild are due. Their crons check every 15 minutes; a job should run on the
first tick of each slot and not again until the next slot. No database: times are passed in.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from datetime import datetime
from unittest import mock

import API.handlers.archidekt_sync as archidekt_sync
import API.handlers.index_maintenance as index_maintenance
import API.handlers.schedule as schedule


def ran(started: str) -> dict:
    return {"startedAt": started, "completedAt": started}


class IsDueTest(unittest.TestCase):
    def due(self, status, now, frequency_hours=24, time_of_day="04:00"):
        return schedule.is_due(status, frequency_hours, time_of_day, now=datetime.fromisoformat(now))

    def test_daily_job_runs_on_its_slot_every_day(self):
        # The old check counted 24 hours from the finish, so this tick was a few seconds short.
        yesterday = {"startedAt": "2026-11-20T04:00:01", "completedAt": "2026-11-20T04:00:12"}
        self.assertTrue(self.due(yesterday, "2026-11-21T04:00:01"))

    def test_not_due_again_until_the_next_slot(self):
        today = ran("2026-11-21T04:00:01")
        self.assertFalse(self.due(today, "2026-11-21T04:15:01"))
        self.assertFalse(self.due(today, "2026-11-22T03:45:01"))
        self.assertTrue(self.due(today, "2026-11-22T04:00:01"))

    def test_file_from_before_startedAt_was_recorded_returns_to_the_slot(self):
        # Prod's Archidekt last_sync.json on 2026-11-21, after a month of drifting to 04:30.
        drifted = {"completedAt": "2026-11-21T04:30:12.776843", "deckCount": 0}
        self.assertFalse(self.due(drifted, "2026-11-22T03:45:01"))
        self.assertTrue(self.due(drifted, "2026-11-22T04:00:01"))

    def test_missed_slots_run_once_then_go_back_to_the_slot(self):
        down_for_days = ran("2026-11-18T04:00:01")
        self.assertTrue(self.due(down_for_days, "2026-11-21T09:00:01"))
        caught_up = ran("2026-11-21T09:00:01")
        self.assertFalse(self.due(caught_up, "2026-11-21T09:15:01"))
        self.assertTrue(self.due(caught_up, "2026-11-22T04:00:01"))

    def test_manual_run_after_the_slot_waits_for_the_next_one(self):
        self.assertFalse(self.due(ran("2026-11-21T10:00:00"), "2026-11-21T10:15:01"))

    def test_never_run_waits_for_the_time_of_day(self):
        self.assertFalse(self.due(None, "2026-11-21T03:45:01"))
        self.assertTrue(self.due(None, "2026-11-21T04:00:01"))

    def test_six_hour_job_runs_at_its_time_of_day_and_every_six_hours_after(self):
        at_ten = ran("2026-11-21T10:00:01")
        self.assertFalse(self.due(at_ten, "2026-11-21T15:45:01", frequency_hours=6))
        self.assertTrue(self.due(at_ten, "2026-11-21T16:00:01", frequency_hours=6))

    def test_move_from_utc_to_chicago_neither_repeats_nor_skips_a_day(self):
        # Tududi 433: the last run was stamped 08:30 UTC (02:30 CST). On Chicago time, with the job
        # set back to 02:30, it isn't due again that day and runs on the next day's slot.
        stamped_in_utc = ran("2026-12-05T08:30:01")
        self.assertFalse(self.due(stamped_in_utc, "2026-12-05T12:45:01", time_of_day="02:30"))
        self.assertFalse(self.due(stamped_in_utc, "2026-12-06T02:15:01", time_of_day="02:30"))
        self.assertTrue(self.due(stamped_in_utc, "2026-12-06T02:30:01", time_of_day="02:30"))

    def test_fall_dst_change_does_not_run_a_job_twice(self):
        # 01:30 happens twice on the first Sunday of November; the second one isn't a new slot.
        self.assertFalse(self.due(ran("2026-11-01T01:30:01"), "2026-11-01T01:30:01", time_of_day="01:30"))

    def test_weekly_job_runs_on_mondays(self):
        last_monday = ran("2026-11-16T02:30:01")
        self.assertFalse(self.due(last_monday, "2026-11-22T02:30:01", frequency_hours=168, time_of_day="02:30"))
        self.assertTrue(self.due(last_monday, "2026-11-23T02:30:01", frequency_hours=168, time_of_day="02:30"))


class JobSwitchTest(unittest.TestCase):
    def test_turned_off_jobs_are_never_due(self):
        with mock.patch.object(archidekt_sync, "_sync_settings", return_value=(False, 24, "04:00", 5, True)), \
                mock.patch.object(archidekt_sync, "get_last_sync_status", return_value=None):
            self.assertFalse(archidekt_sync.is_due_for_scheduled_sync())
        with mock.patch.object(index_maintenance, "_rebuild_settings", return_value=(False, 24, "02:30")), \
                mock.patch.object(index_maintenance, "get_last_rebuild_status", return_value=None):
            self.assertFalse(index_maintenance.is_due_for_scheduled_rebuild())


if __name__ == "__main__":
    unittest.main()
