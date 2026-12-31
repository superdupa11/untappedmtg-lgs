"""Unit tests: once a game has a result, only a role that edits games can change it, or the device that
recorded it (Tududi 534), and the tablet's calls still work while it's being played (Tududi 493). No
database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import BackgroundTasks, HTTPException

import API.classes.c_game as c_game
import API.routers.device_auth as device_auth
import API.routers.game_turns as game_turns
import API.routers.games as games
from API.classes.c_auth import UserDB
from API.classes.c_game_turn import GameTurnLog
from API.models.game_model import GamePatch, GamePlayerAdd

PLAYER = UserDB(username="p", id=2, role_id=2, player_id=5)
TURNS = GameTurnLog(turns=[{"deck_id": 11, "turn_number": 1, "player_states": []}])
STAFF = UserDB(username="s", id=3, role_id=3, player_id=6, levels={"games": "edit"})
WINNER, FORMAT = 11, 1


class FinishedGames(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        rows = [{"GameID": 1, "GameNotes": None, "GameTime": None, "WinningDeckId": WINNER, "GameFormatId": FORMAT,
                 "gameId": 1, "deckId": WINNER, "turnId": 9, "gameDetailId": 4, "playerId": 5, "turnOrder": 1, "poisonCounters": 0,
                 "lifeTotal": 1, "team": None, "sessionId": "x", "status": "pending", "positionId": 1, "deckName": "D", "playerName": "P"}]
        self.finished = AsyncMock(return_value=True)
        self.writes = AsyncMock(return_value=True)
        repo = c_game.games_repo
        for target, name, mock in (
                (games.sql, "select", AsyncMock(return_value=rows)), (repo, "is_finished", self.finished),
                (repo, "patch_game", self.writes), (repo, "patch_game_details", self.writes),
                (repo, "claim_game_seat", self.writes), (repo, "delete_game_turn", self.writes),
                (repo, "replace_game_turns", self.writes), (c_game, "SECRET_KEY", "x" * 32),
                (device_auth.users_repo, "confirm_device_session", AsyncMock(return_value=True))):
            patcher = patch.object(target, name, new=mock)
            patcher.start()
            self.addCleanup(patcher.stop)

    def finish(self, user, **changes):
        body = {"winningDeckId": WINNER, "gameFormatID": FORMAT, "gameCompleted": "true", "gameTime": "01:02:03", **changes}
        return games.patch_game_record(1, GamePatch(**body), BackgroundTasks(), user)

    def changes(self, user):
        return {
            "game": lambda: self.finish(user, winningDeckId=12),
            "format": lambda: self.finish(user, gameFormatID=2),
            "notes": lambda: games.patch_game_record(1, GamePatch(gameNotes="x"), BackgroundTasks(), user),
            "seat": lambda: games.patch_game_details_record(4, games.GameDetails(lifeTotal=3), BackgroundTasks(), user),
            "new seat": lambda: games.register_game_player(1, GamePlayerAdd(player_id=5, deck_id=11, position_id=1), user),
            "turn": lambda: game_turns.delete_game_turn(9, user),
            "all turns": lambda: game_turns.replace_game_turns(1, TURNS, user),
            "join by QR code": lambda: device_auth.confirm_session("x", device_auth.ConfirmSession(deck_id=11), user),
        }

    async def test_a_player_cannot_change_a_finished_game(self):
        for name, call in self.changes(PLAYER).items():
            with self.subTest(name), self.assertRaises(HTTPException) as caught:
                await call()
            self.assertEqual(caught.exception.status_code, 403, name)
        self.writes.assert_not_awaited()

    async def test_a_player_can_while_it_is_played_and_staff_always_can(self):
        for user, finished in ((PLAYER, False), (STAFF, True)):
            self.finished.return_value = finished
            for name, call in self.changes(user).items():
                if name == "game":  # deck 12 isn't in the game, for anyone
                    continue
                with self.subTest(name, user=user.username):
                    self.writes.reset_mock()
                    await call()
                    self.writes.assert_awaited()

    def corrections(self, key):
        return {
            "game": lambda: games.patch_game_record(1, GamePatch(winningDeckId=WINNER), BackgroundTasks(), PLAYER, key),
            "seat": lambda: games.patch_game_details_record(4, games.GameDetails(lifeTotal=3), BackgroundTasks(), PLAYER, key),
            "new seat": lambda: games.register_game_player(1, GamePlayerAdd(player_id=5, deck_id=11, position_id=1), PLAYER, key),
            "turns": lambda: game_turns.replace_game_turns(1, TURNS, PLAYER, key),
        }

    async def test_the_device_that_recorded_it_can_correct_it(self):
        for name, call in self.corrections(c_game.correction_key(1)).items():
            with self.subTest(name):
                self.writes.reset_mock()
                await call()
                self.writes.assert_awaited()

    async def test_the_same_winner_again_counts_when_it_was_played_on(self):
        body = GamePatch(winningDeckId=WINNER, gameFormatID=FORMAT, gameCompleted="true", gameTime="02:00:00")
        await games.patch_game_record(1, body, BackgroundTasks(), PLAYER, c_game.correction_key(1))
        self.writes.assert_awaited()

    async def test_only_with_the_key_to_that_game(self):
        self.writes.reset_mock()
        for key in (c_game.correction_key(2), "", "é", "1"):
            for name, call in self.corrections(key).items():
                with self.subTest(name, key=key), self.assertRaises(HTTPException) as caught:
                    await call()
                self.assertEqual(caught.exception.status_code, 403, name)
        self.writes.assert_not_awaited()

    async def test_a_resent_result_is_answered_and_changes_nothing(self):
        self.assertIn("already finished", (await self.finish(PLAYER, gameTime="02:00:00"))["results"])
        self.writes.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
