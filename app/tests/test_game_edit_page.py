"""Unit test for the game edit page (Web/templates/game_edit.html) when some seats have no turn
order, as in an unfinished game (Tududi 482). No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import re
import unittest

from starlette.requests import Request

from Web.routers.home import templates


def seat(detail_id, turn_order):
    return {"gameDetailId": detail_id, "turnOrder": turn_order, "playerId": detail_id, "deckId": detail_id,
            "playerName": f"P{detail_id}", "displayName": f"P{detail_id}", "deckName": f"D{detail_id}"}


def render(players):
    request = Request({"type": "http", "method": "GET", "path": "/games/1/edit", "headers": [], "query_string": b"",
                       "server": ("test", 80), "scheme": "http", "root_path": "", "state": {}})
    return templates.env.get_template("game_edit.html").render(
        request=request, game_id=1, game={"gameId": 1, "gameFormatId": 1, "winningDeckId": None, "players": players},
        all_players=[], all_decks=[], formats=[], elimination_methods=[])


class GameEditPage(unittest.TestCase):
    def test_seats_without_a_turn_order(self):
        html = render([seat(11, 0), seat(12, None), seat(13, None)])
        self.assertEqual(re.findall(r'data-detail-id="(\d+)"', html), ["11", "12", "13"])
        self.assertEqual(re.findall(r'id="turn-\d+" value="(\d+)"', html), ["1", "2", "3"])

    def test_turn_order_is_kept(self):
        html = render([seat(12, 1), seat(11, 2)])
        self.assertEqual(re.findall(r'data-detail-id="(\d+)"', html), ["12", "11"])


if __name__ == "__main__":
    unittest.main()
