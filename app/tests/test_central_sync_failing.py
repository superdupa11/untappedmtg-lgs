"""Unit tests for the failing-step record (API/handlers/central_sync.py), which the admin shows when
a Central sync step keeps failing, and which each run reports to Central. No database and no Central:
last_sync.json is a dict here.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from datetime import datetime
from unittest import mock

import API.handlers.central_sync as cs


class FailingStepsTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stored = {}
        self.post = mock.AsyncMock(return_value=mock.Mock(status_code=200))
        for name, fake in (("_read_watermarks", lambda: dict(self.stored)),
                           ("_write_watermark", self.stored.__setitem__), ("_post", self.post)):
            patcher = mock.patch.object(cs, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def run_with(self, outcome):
        with mock.patch.object(cs, "_run_steps", mock.AsyncMock(side_effect=[outcome])):
            return await cs.run_sync_now()

    async def test_all_fine_records_nothing(self):
        await self.run_with({"games": True, "decklists": True})
        self.assertEqual(self.stored, {})

    async def test_repeat_failure_keeps_its_first_time_and_warns_on_the_second(self):
        await self.run_with({"games": True, "decklists": False})
        first = cs.failing_steps()[0]
        self.assertEqual((first["step"], first["runs"]), ("decklists", 1))
        self.assertEqual(cs.failing_steps(cs.FAILING_RUNS_BEFORE_WARNING), [])
        await self.run_with({"games": True, "decklists": False})
        [warned] = cs.failing_steps(cs.FAILING_RUNS_BEFORE_WARNING)
        self.assertEqual((warned["since"], warned["runs"]), (first["since"], 2))

    async def test_success_clears_only_that_step(self):
        await self.run_with({"games": False, "decklists": False})
        await self.run_with({"games": True, "decklists": False})
        self.assertEqual([s["step"] for s in cs.failing_steps()], ["decklists"])

    async def test_unreachable_central_is_recorded_and_still_raises(self):
        await self.run_with({"decklists": False})
        with self.assertRaises(ConnectionError):
            await self.run_with(ConnectionError("down"))
        self.assertEqual({s["step"]: s["runs"] for s in cs.failing_steps()}, {"decklists": 1, "connection": 1})
        await self.run_with({"decklists": True})
        self.assertEqual(cs.failing_steps(), [])

    def reported(self):
        path, body = self.post.call_args.args
        self.assertEqual(path, "/api/sync/status")
        return body["failing"]

    async def test_a_clean_run_reports_no_failures(self):
        await self.run_with({"games": True, "decklists": True})
        self.assertEqual(self.reported(), [])

    async def test_a_failing_step_is_reported_with_its_first_time_and_offset(self):
        for _ in range(2):
            await self.run_with({"games": True, "decklists": False})
        [step] = self.reported()
        self.assertEqual((step["step"], step["runs"]), ("decklists", 2))
        since = datetime.fromisoformat(step["since"])
        self.assertIsNotNone(since.tzinfo)
        self.assertEqual(since, datetime.fromisoformat(cs.failing_steps()[0]["since"]).astimezone())

    async def test_reporting_never_changes_the_run(self):
        self.post.side_effect = ConnectionError("down")
        self.assertEqual(await self.run_with({"games": True}), {"games": True})
        self.post.side_effect = None
        self.post.return_value = mock.Mock(status_code=404)
        self.assertEqual(await self.run_with({"games": True}), {"games": True})

    async def test_every_step_has_a_label(self):
        ok = mock.AsyncMock(return_value=True)
        marks = mock.AsyncMock(return_value=dict.fromkeys(("players", "decks", "games", "tournaments"), cs.EPOCH))
        steps = ("_apply_pending_edits", "pull_rsvps", "_sync_players", "_sync_decks", "_sync_games", "_sync_tournaments",
                 "_sync_deleted_games", "_sync_merged_decks", "_sync_decklists", "_sync_revoked_tokens")
        with mock.patch.multiple(cs, _fetch_central_watermarks=marks, **dict.fromkeys(steps, ok)):
            results = await cs.run_sync_now()
        self.assertEqual(set(results) | {"connection"}, set(cs.STEP_LABELS))


if __name__ == "__main__":
    unittest.main()
