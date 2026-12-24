import re
import unittest
from datetime import datetime

from Web.routers import home

ROW = home.templates.env.get_template("macros/game_row.html").module.render


def seat(player, deck, order=1, **extra):
    return {"playerId": player, "playerName": f"P{player}", "displayName": f"Player {player}", "deckId": deck,
            "deckName": f"Deck {deck}", "turnOrder": order, "lifeTotal": None, "eliminationMethod": None,
            "eliminationCardName": None, "commanderColors": ["G"], "won": False, **extra}


def text(players, winning_deck_id=1, viewer=None, **game):
    html = ROW({"gameId": 7, "winningDeckId": winning_deck_id, "createDate": "12-02-2020", "gameTime": "00h 42m",
                "gameFormatCode": "CMDR", "players": players, **game}, viewer)
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


class GameRow(unittest.TestCase):
    def test_every_seat_shows_its_deck_and_ending(self):
        out = text([seat(1, 1, won=True, lifeTotal=12), seat(2, 2, 2, eliminationMethod="Combat Damage", lifeTotal=0),
                    seat(3, 3, 3, eliminationMethod="Card", eliminationCardName="Maze's End"), seat(4, 4, 4, lifeTotal=9)])
        for part in ("★ Player 1 Dec 2, 2020 Deck 1 #7 · CMDR · 42m", "Deck 1 12 life", "Deck 2 Combat Damage",
                     "Deck 3 Maze&#39;s End", "Deck 4 9 life"):
            self.assertIn(part, out)

    def test_a_winners_unrecorded_life_reads_won(self):
        for life in (None, 0):
            self.assertIn("Deck 1 Won", text([seat(1, 1, won=True, lifeTotal=life)]))

    def test_a_teammate_of_the_winning_deck_won(self):
        players = [seat(1, 1, won=True), seat(2, 2, 2, won=True), seat(3, 3, 3)]
        self.assertIn("★ Player 1 &amp; Player 2", text(players))
        self.assertIn(" WIN ", text(players, viewer=2))
        self.assertIn(" LOSS ", text(players, viewer=3))
        for viewer in (None, 9):
            self.assertNotRegex(text(players, viewer=viewer), r"\b(WIN|LOSS)\b")

    def test_no_winner_and_missing_details(self):
        out = text([seat(1, 1, None)], winning_deck_id=None, viewer=1, createDate=None, gameTime=None)
        self.assertIn("No winner #7 · CMDR", out)
        self.assertNotRegex(out, r"None|\bLOSS\b")

    def test_short_date_and_time(self):
        self.assertEqual(home.short_date(f"01-09-{datetime.now().year}"), "Jan 9")
        self.assertEqual([home.short_time(t) for t in ("01h 05m", "00h 42m", "00h 05m", "odd")], ["1h 05m", "42m", "5m", "odd"])


if __name__ == "__main__":
    unittest.main()
