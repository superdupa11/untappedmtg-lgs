"""The "Mine" toggle on /games and /decks, and half mana on a deck."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from API.routers.decks import PatchDeck
from Web.routers import home

ME, OTHER = 7, 9


class MineFilterTests(unittest.IsolatedAsyncioTestCase):
    async def _context(self, page, mine, player_id):
        """The template context `page` renders with, for a signed-in player ME."""
        request = SimpleNamespace(query_params={"mine": mine}, cookies={})
        players = [{"playerId": ME, "playerName": "Me"}, {"playerId": OTHER, "playerName": "Other"}]
        with patch.object(home, "get_players", AsyncMock(return_value=players)), \
                patch.object(home, "get_decks", AsyncMock(return_value=[])), \
                patch.object(home, "get_formats", AsyncMock(return_value=[])), \
                patch.object(home, "games_list", AsyncMock(return_value={"games": []})) as games_list, \
                patch.object(home, "games_count", AsyncMock(return_value={"count": 0})), \
                patch.object(home, "get_deck_commander_art_map", AsyncMock(return_value={})), \
                patch.object(home, "get_deck_commander2_map", AsyncMock(return_value={})), \
                patch.object(home.templates, "TemplateResponse") as render:
            await page(request, page=1, player_id=player_id, deck_id=[],
                       current_user=SimpleNamespace(player_id=ME), **self.EXTRA[page])
        self.games_list = games_list
        return render.call_args.args[2]

    EXTRA = {home.games: {}, home.decks: {"format_id": [], "color": []}}

    async def test_mine_is_not_also_a_player_chip(self):
        # As a chip it stayed selected after Mine was turned off, so nothing changed.
        for page in self.EXTRA:
            with self.subTest(page=page.__name__):
                context = await self._context(page, "1", [])
                self.assertEqual(context["filter_players"], [])
                self.assertEqual(context["filter_mine"]["id"], ME)

    async def test_mine_still_filters_and_other_players_stay_chips(self):
        context = await self._context(home.games, "1", [OTHER])
        self.assertEqual([p["id"] for p in context["filter_players"]], [OTHER])
        self.assertEqual(self.games_list.call_args.kwargs["player_id"], [OTHER, ME])

    async def test_picking_yourself_as_a_player_works_without_mine(self):
        context = await self._context(home.games, "0", [ME])
        self.assertEqual([p["id"] for p in context["filter_players"]], [ME])
        self.assertIsNone(context["filter_mine"])


class HalfManaTests(unittest.TestCase):
    def test_a_deck_can_have_half_mana(self):
        self.assertEqual(PatchDeck(cmc=0.5).cmc, 0.5)


if __name__ == "__main__":
    unittest.main()
