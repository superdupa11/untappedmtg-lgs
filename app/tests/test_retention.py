"""Unit tests for player retention (API/handlers/retention.py, Tududi 452): new and returning
players per month, last month's players who came back, and who hasn't played in 30+ days.
No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from datetime import date, datetime

import API.handlers.retention as ret

TODAY = date(2026, 12, 5)


def seat(player, game, day):
    return {"playerId": player, "gameId": game, "played": datetime.combine(day, datetime.min.time())}


PLAYERS = {1: {"name": "Ann", "active": True}, 2: {"name": "Bo", "active": True},
           3: {"name": "Cy", "active": False}, 4: {"name": "Di", "active": True}}

SEATS = [
    # Ann: a regular since September, last played two days ago.
    seat(1, 10, date(2026, 9, 12)), seat(1, 11, date(2026, 10, 3)), seat(1, 12, date(2026, 11, 7)),
    seat(1, 13, date(2026, 12, 3)),
    # Bo: played September and October, then stopped (54 days ago).
    seat(2, 10, date(2026, 9, 12)), seat(2, 11, date(2026, 10, 12)),
    # Bo sat in game 11 with two decks: one game.
    seat(2, 11, date(2026, 10, 12)),
    # Cy (inactive): one game in 2025.
    seat(3, 1, date(2025, 3, 1)),
    # Di: new in November.
    seat(4, 12, date(2026, 11, 7)),
]


class MonthTests(unittest.TestCase):
    def test_last_months(self):
        keys = ret.last_months(date(2026, 2, 10), 4)
        self.assertEqual(keys, ["2025-11", "2025-12", "2026-01", "2026-02"])
        self.assertEqual(ret.previous_key("2026-01"), "2025-12")
        self.assertEqual(ret.month_label("2026-11"), "Nov 2026")


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.r = ret.retention(SEATS, PLAYERS, TODAY)
        self.months = {m["key"]: m for m in self.r["months"]}

    def test_twelve_months_newest_last(self):
        self.assertEqual(len(self.r["months"]), 12)
        self.assertEqual(self.r["months"][-1]["key"], "2026-12")
        self.assertEqual(self.r["months"][0]["key"], "2026-01")

    def test_new_and_returning(self):
        sep, oct_, nov, dec = (self.months[k] for k in ("2026-09", "2026-10", "2026-11", "2026-12"))
        self.assertEqual((sep["players"], sep["new"], sep["returning"]), (2, 2, 0))
        self.assertEqual((oct_["players"], oct_["new"], oct_["returning"]), (2, 0, 2))
        self.assertEqual((nov["players"], nov["new"], nov["returning"]), (2, 1, 1))
        self.assertEqual((dec["players"], dec["new"], dec["returning"]), (1, 0, 1))

    def test_back_from_last_month(self):
        self.assertEqual((self.months["2026-10"]["kept"], self.months["2026-10"]["lastMonth"]), (2, 2))
        self.assertEqual((self.months["2026-11"]["kept"], self.months["2026-11"]["lastMonth"]), (1, 2))  # Bo didn't
        self.assertEqual((self.months["2026-09"]["kept"], self.months["2026-09"]["lastMonth"]), (0, 0))

    def test_lapsed(self):
        lapsed = {r["name"]: r for r in self.r["lapsed"]}
        self.assertNotIn("Ann", lapsed)                 # played two days ago
        self.assertEqual(lapsed["Bo"]["daysSince"], 54)
        self.assertEqual(lapsed["Bo"]["games"], 2)      # game 11 once, though two decks
        self.assertEqual(lapsed["Bo"]["lastPlayed"], date(2026, 10, 12))
        self.assertEqual(lapsed["Bo"]["firstPlayed"], date(2026, 9, 12))
        self.assertNotIn("Di", lapsed)                  # 28 days: not yet
        self.assertFalse(lapsed["Cy"]["active"])        # listed, the page hides inactive players
        # Most recently missed first.
        self.assertEqual([r["name"] for r in self.r["lapsed"]], ["Bo", "Cy"])
        self.assertEqual(self.r["players"], 4)

    def test_a_player_without_a_row_still_has_a_name(self):
        r = ret.retention([seat(99, 1, date(2026, 1, 1))], {}, TODAY)
        self.assertEqual(r["lapsed"][0]["name"], "Player 99")

    def test_names_are_what_staff_see_elsewhere(self):
        self.assertEqual(ret.name_of("Ann Smith", "ann", "Annie"), "Ann Smith (ann)")
        self.assertEqual(ret.name_of(None, None, "Annie"), "Annie")


if __name__ == "__main__":
    unittest.main()
