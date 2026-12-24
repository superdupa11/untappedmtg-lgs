"""Unit tests: only Commander games change Players.ELO (Tududi 133), and report pages don't skip
rows (Tududi 134). No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from unittest.mock import AsyncMock, patch

import API.handlers.elo as elo
from API.handlers.background_tasks import update_player_elo
from API.handlers.repo.reports import _offset


class SavedElo(unittest.IsolatedAsyncioTestCase):
    async def run_for(self, format_id):
        rating = [{"playerId": 7, "elo": 1100, "gamesPlayed": elo.NEW_PLAYER_THRESHOLD}]
        with patch.object(elo, "calculate_elo", AsyncMock(return_value=rating)) as calculate, \
                patch.object(elo.sql, "execute_ok", AsyncMock(return_value=True)) as save:
            await update_player_elo(format_id)
        return calculate, save

    async def test_commander_game_saves(self):
        calculate, save = await self.run_for(1)
        calculate.assert_awaited_once_with(1)
        self.assertEqual(save.await_args.args[1], (1100, 7))

    async def test_other_format_saves_nothing(self):
        _, save = await self.run_for(3)
        save.assert_not_awaited()


class Paging(unittest.TestCase):
    def test_pages_follow_on(self):
        self.assertEqual([_offset(page, 20) for page in (1, 2, 3)], [0, 20, 40])
