"""Unit tests for the games step of the Central sync (API/handlers/central_sync.py _sync_games): games
past the per-run cap, or rejected by Central, are kept in last_sync.json and sent the next run.
No database and no Central: the dirty query, the payloads and POST /api/sync/games are faked.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import json
import os
import tempfile
import unittest
from unittest import mock

import API.handlers.central_sync as cs


class FakeResponse:
    def __init__(self, status_code, body=None, text=None):
        self.status_code = status_code
        self._body = body
        self.text = text if text is not None else json.dumps(body)

    def json(self):
        if self._body is None:
            raise ValueError("no JSON")
        return self._body


class FakeCentral:
    """Stores what it's sent. `reject` names game IDs it fails, the way Central's endpoint keeps
    going and reports {"detail": {"synced": n, "failed": [uuids]}} with a 500."""

    def __init__(self):
        self.stored = []
        self.posts = []
        self.reject = set()
        self.broken = False

    async def post(self, path, payload, **_):
        assert path == "/api/sync/games"
        ids = [int(g["gameUuid"].split("-")[1]) for g in payload["games"]]
        self.posts.append(ids)
        if self.broken:
            return FakeResponse(502, text="Bad Gateway")
        failed = [i for i in ids if i in self.reject]
        self.stored += [i for i in ids if i not in self.reject]
        if failed:
            return FakeResponse(500, {"detail": {"synced": len(ids) - len(failed), "failed": [f"game-{i}" for i in failed]}})
        return FakeResponse(200, {"synced": len(ids)})


class SyncGamesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.central = FakeCentral()
        self.dirty = []
        self.unsyncable = set()

        async def dirty_game_ids(_watermark):
            return list(self.dirty)

        async def fetch_game_payload(game_id):
            if game_id in self.unsyncable:
                return None
            ts = "2026-11-01T10:00:00.000"
            return {"gameUuid": f"game-{game_id}", "createDate": ts, "updateDate": ts,
                    "details": [], "turns": [], "damageStats": []}

        for target, value in (
            ("WATERMARK_DIR", self.dir.name),
            ("WATERMARK_FILE", os.path.join(self.dir.name, "last_sync.json")),
            ("GAMES_BATCH_SIZE", 2),
            ("GAMES_MAX_BATCHES_PER_RUN", 2),
            ("_dirty_game_ids", dirty_game_ids),
            ("_fetch_game_payload", fetch_game_payload),
            ("_post", self.central.post),
        ):
            patcher = mock.patch.object(cs, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.dir.cleanup)

    def pending(self):
        return cs._read_watermarks().get(cs.GAMES_PENDING_KEY)

    async def test_games_past_the_cap_go_next_run(self):
        self.dirty = [1, 2, 3, 4, 5, 6, 7]
        self.assertTrue(await cs._sync_games(cs.EPOCH))
        self.assertEqual(self.central.stored, [1, 2, 3, 4])
        self.assertEqual(self.pending(), [5, 6, 7])

        # Central's watermark now sits past 5-7 (older timestamps than 1-4), so they aren't dirty.
        self.dirty = []
        self.assertTrue(await cs._sync_games("2026-11-02T00:00:00.000"))
        self.assertEqual(self.central.stored, [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(self.pending(), [])

    async def test_leftovers_go_before_new_games_without_repeats(self):
        self.dirty = [1, 2, 3, 4, 5, 6]
        await cs._sync_games(cs.EPOCH)
        self.dirty = [6, 8]
        await cs._sync_games(cs.EPOCH)
        self.assertEqual(self.central.posts[2:], [[5, 6], [8]])
        self.assertEqual(self.pending(), [])

    async def test_a_game_central_rejects_is_kept(self):
        self.dirty = [1, 2, 3, 4, 5]
        self.central.reject = {2}
        self.assertFalse(await cs._sync_games(cs.EPOCH))
        # Game 1 went in, game 2 didn't, and the run stopped there.
        self.assertEqual(self.central.stored, [1])
        self.assertEqual(self.pending(), [2, 3, 4, 5])

        self.central.reject = set()
        self.dirty = []
        self.assertTrue(await cs._sync_games(cs.EPOCH))
        self.assertEqual(self.central.posts[1:], [[2, 3], [4, 5]])
        self.assertEqual(self.pending(), [])

    async def test_an_unreadable_failure_keeps_the_whole_batch(self):
        self.dirty = [1, 2, 3]
        self.central.broken = True
        self.assertFalse(await cs._sync_games(cs.EPOCH))
        self.assertEqual(self.pending(), [1, 2, 3])

    async def test_a_game_that_is_no_longer_syncable_is_dropped(self):
        self.dirty = [1, 2, 3, 4, 5]
        await cs._sync_games(cs.EPOCH)
        self.assertEqual(self.pending(), [5])
        self.unsyncable = {5}
        self.dirty = []
        self.assertTrue(await cs._sync_games(cs.EPOCH))
        self.assertEqual(self.pending(), [])

    async def test_nothing_pending_leaves_the_file_alone(self):
        self.dirty = [1]
        await cs._sync_games(cs.EPOCH)
        self.assertIsNone(self.pending())
        self.assertFalse(os.path.exists(cs.WATERMARK_FILE))


if __name__ == "__main__":
    unittest.main()
