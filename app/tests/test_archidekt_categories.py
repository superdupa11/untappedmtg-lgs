"""Unit tests for which Archidekt cards count in a deck (API/classes/c_archidekt_decks.py
in_deck_rule), the rule DeckCards and a deck's Archidekt cost use. No database, no network.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest

from API.classes.c_archidekt_decks import get_deck_objects, in_deck_rule

# The categories Archidekt gives a new Commander deck, plus two of a player's own.
CATEGORIES = [
    {"name": "Commander", "isPremier": True, "includedInDeck": True},
    {"name": "Creature", "isPremier": False, "includedInDeck": True},
    {"name": "Ramp", "isPremier": False, "includedInDeck": True},
    {"name": "Sideboard", "isPremier": False, "includedInDeck": True},
    {"name": "Maybeboard", "isPremier": False, "includedInDeck": False},
    {"name": "Considering", "isPremier": False, "includedInDeck": False},
]


def entry(name, categories, quantity=1, price=1.0, types=("Creature",)):
    return {
        "card": {"id": 1, "uid": f"s-{name}", "edition": {"editioncode": "cmm"}, "rarity": "rare",
                 "prices": {"tcg": price, "tcgfoil": price * 2}, "collectorNumber": "1",
                 "oracleCard": {"name": name, "types": list(types), "colorIdentity": ["Green"], "manaProduction": {}}},
        "modifier": "Normal", "quantity": quantity, "label": ",#656565", "categories": categories,
    }


class InDeckRuleTest(unittest.TestCase):
    def setUp(self):
        self.in_deck = in_deck_rule(CATEGORIES)

    def test_first_category_decides(self):
        self.assertTrue(self.in_deck(["Creature", "Maybeboard"]))
        self.assertFalse(self.in_deck(["Maybeboard", "Creature"]))
        self.assertFalse(self.in_deck(["Considering", "Ramp"]))

    def test_commander_counts(self):
        self.assertTrue(self.in_deck(["Commander"]))
        self.assertTrue(self.in_deck(["Commander", "Creature"]))

    def test_sideboard_is_out_by_name_though_flagged_included(self):
        self.assertFalse(self.in_deck(["Sideboard"]))
        self.assertFalse(self.in_deck(["Sideboard", "Creature"]))
        self.assertFalse(in_deck_rule([{"name": "sideboard", "includedInDeck": True}])(["sideboard"]))

    def test_no_category_counts(self):
        self.assertTrue(self.in_deck([]))

    def test_a_category_missing_from_the_deck_counts(self):
        self.assertTrue(self.in_deck(["Lands"]))

    def test_premier_needs_the_flag_not_the_name(self):
        rule = in_deck_rule([{"name": "Commander", "isPremier": False, "includedInDeck": False}])
        self.assertFalse(rule(["Commander"]))


class DeckCostTest(unittest.TestCase):
    def test_cost_counts_only_cards_in_the_deck(self):
        deck = get_deck_objects({"id": 7, "name": "Smoke", "categories": CATEGORIES, "cards": [
            entry("Commander Card", ["Commander"], price=5.0),
            entry("Main Card", ["Creature"], quantity=2, price=1.25),
            entry("Maybe Card", ["Maybeboard", "Creature"], price=100.0),
            entry("Side Card", ["Sideboard", "Creature"], price=50.0),
        ]})
        self.assertEqual(deck.cost, 7.5)


if __name__ == "__main__":
    unittest.main()
