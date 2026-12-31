"""Unit tests: correcting a game that was already submitted (Tududi 534). No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import contextlib
import unittest
from unittest.mock import AsyncMock, patch

import API.handlers.repo.common as common
import API.handlers.repo.games as games_repo
from API.classes.c_game import GameDetails
from API.classes.c_game_turn import PatchGameTurn


class ClearElimination(unittest.IsolatedAsyncioTestCase):
    async def update(self, **sent):
        with patch.object(common.sql, "execute_ok", AsyncMock(return_value=True)) as execute:
            self.assertTrue(await GameDetails(**sent).patch_game_details(5))
        return execute.await_args.args

    async def test_null_clears_how_a_seat_was_eliminated(self):
        query, params = await self.update(lifeTotal=12, eliminationMethodId=None, eliminationMethodCardId=None)
        self.assertIn("EliminationMethodID = NULL, EliminationMethodCardID = NULL", query)
        self.assertEqual(params, (12, common.PATCH_UPDATOR, 5))

    async def test_a_method_without_a_card_clears_the_old_card(self):
        query, params = await self.update(eliminationMethodId=3, eliminationMethodCardId=None)
        self.assertIn("EliminationMethodID = ?, EliminationMethodCardID = NULL", query)
        self.assertEqual(params[0], 3)

    async def test_left_out_keeps_it(self):
        query, _ = await self.update(lifeTotal=12)
        self.assertNotIn("Elimination", query)

    async def test_null_clears_nothing_else(self):
        query, _ = await self.update(lifeTotal=None, deckId=None, team=None, turnOrder=2)
        self.assertEqual(query.count("NULL"), 0)
        self.assertNotIn("LifeTotal", query)


class FakeCursor:
    """Answers the SELECTs of a deck change in turn, and keeps every statement."""

    def __init__(self, *answers):
        self.answers, self.run = list(answers), []

    async def execute(self, query, params=None):
        self.run.append((query, params))

    async def fetchone(self):
        return self.answers.pop(0)

    async def fetchall(self):
        return self.answers.pop(0)

    def writes(self):
        return [" ".join(q.split()[:4]) for q, _ in self.run if q.startswith("UPDATE")]


class CorrectDeck(unittest.IsolatedAsyncioTestCase):
    async def change(self, cursor, **sent):
        @contextlib.asynccontextmanager
        async def transaction():
            yield cursor
        with patch.object(games_repo.db, "transaction", transaction, create=True):
            return await GameDetails(**sent).patch_game_details(5)

    async def test_the_seats_turns_move_with_it(self):
        cursor = FakeCursor((9, 100), None, [(50,), (51,)])  # the seat; nobody else on either deck; its turns
        self.assertTrue(await self.change(cursor, deckId=200))
        self.assertEqual(cursor.writes(), [
            "UPDATE GameDetails SET DeckID", "UPDATE GameTurns SET DeckID", "UPDATE GameTurnPlayerStates SET DeckID",
            "UPDATE GameTurnDamage SET SourceDeckID", "UPDATE GameTurnDamage SET TargetDeckID",
            "UPDATE GameDamageStats SET DealingDeckID", "UPDATE Games SET WinningDeckID"])
        self.assertIn((200, 100, 50, 51), [p for _, p in cursor.run])

    async def test_nothing_moves_when_another_seat_has_either_deck(self):
        cursor = FakeCursor((9, 100), (1,))
        self.assertTrue(await self.change(cursor, deckId=200))
        self.assertEqual(cursor.writes(), ["UPDATE GameDetails SET DeckID"])

    async def test_the_same_deck_again_moves_nothing(self):
        cursor = FakeCursor((9, 200))
        self.assertTrue(await self.change(cursor, deckId=200, lifeTotal=3))
        self.assertEqual(cursor.writes(), ["UPDATE GameDetails SET DeckID"])


class ReplaceTurn(unittest.IsolatedAsyncioTestCase):
    async def test_replaces_the_turn_in_one_transaction(self):
        turn = PatchGameTurn(deck_id=2, player_states=[{"deck_id": 1, "life_total": 0, "is_eliminated": True},
                                                       {"deck_id": 2, "life_total": 9, "poison_counters": 1}],
                             damage_events=[{"source_deck_id": 2, "target_deck_id": 1, "damage_type_id": 7,
                                             "cumulative_damage": 40}])
        with patch.object(games_repo.sql, "exec_transaction", AsyncMock(return_value=True)) as run:
            self.assertTrue(await turn.replace_turn(50))
        run.assert_awaited_once()
        statements = run.await_args.args[0]
        self.assertEqual([" ".join(q.split()[:3]) for q, _ in statements],
                         ["UPDATE GameTurns SET", "DELETE FROM GameTurnDamage", "DELETE FROM GameTurnPlayerStates",
                          "INSERT INTO GameTurnPlayerStates", "INSERT INTO GameTurnPlayerStates",
                          "INSERT INTO GameTurnDamage"])
        who = (games_repo.STATS_CREATOR,) * 2
        self.assertEqual([p for _, p in statements],
                         [(2, 50), (50,), (50,), (50, 1, 0, 0, True, *who), (50, 2, 9, 1, None, *who),
                          (50, 2, 1, 40, *who, 7)])


if __name__ == "__main__":
    unittest.main()
