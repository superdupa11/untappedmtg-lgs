"""Unit tests for card lists from UntappedMTG Central (decklists phase 6,
API/handlers/central_decklists.py): DeckCards rows, the legality flag, who sees a private list, an
event format's check, and the deck page's view. No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import json
import unittest
from datetime import datetime

import API.handlers.central_decklists as cl
from API.classes.c_auth import ROLE_ADMIN, ROLE_PLAYER, UserDB

NOW = datetime(2026, 11, 6, 14, 0)


def card(name, board="main", quantity=1, **extra):
    return {"name": name, "quantity": quantity, "board": board, "categories": extra.pop("categories", []),
            "tag": None, "finish": "nonfoil", "scryfallId": f"s-{name}", "setCode": "cmm", "type": "Creature",
            "manaValue": 2.0, "colorIdentity": "G", **extra}


def entry(cards, **extra):
    return {"deckUuid": "deck-1", "decklistUuid": "list-1", "changedAt": "2026-11-06T20:00:00.000+00:00",
            "hasList": True, "visibility": "public", "brawlVariant": None, "version": 4, "revision": 3,
            "versionName": "v1.2", "updatedAt": "2026-11-06T19:00:00.000+00:00",
            "tags": [{"name": "Have", "color": "#37d67a"}, {"name": "Bad", "color": "red;background:url(x)"}],
            "totals": {"deckSize": 100, "priceUsd": 312.6}, "cards": cards, "legality": None, **extra}


LEGALITY = {
    "status": "issues", "format": "Commander", "formatCode": "CMDR", "formatVariant": None, "message": None,
    "issues": [{"code": "banned", "message": "Banned in Commander.", "cards": ["Mana Crypt", "Jeweled Lotus"]},
               {"code": "copies", "message": "Only one copy.", "cards": ["Mana Crypt"]}],
    "unknownCards": [], "gameChangers": None,
    "legalIn": [{"code": "CMDR", "variant": None, "name": "Commander", "status": "issues", "issueCount": 2},
                {"code": "BRAWL", "variant": "brawl", "name": "Brawl", "status": "issues", "issueCount": 3},
                {"code": "BRAWL", "variant": "standardbrawl", "name": "Standard Brawl", "status": "legal",
                 "issueCount": 0},
                {"code": "LEG", "variant": None, "name": "Legacy", "status": "legal", "issueCount": 0}],
}


class DeckCards(unittest.TestCase):
    def test_commander_and_main_only_added_up_by_name(self):
        rows = cl.deck_card_rows(7, entry([
            card("Krenko, Mob Boss", board="commander", tag="Have"),
            card("Goblin Guide", quantity=2, finish="foil"),
            card("Goblin Guide", quantity=1, scryfallId="s-other", finish="nonfoil"),
            card("Lightning Bolt", board="sideboard"),
            card("Shock", board="maybeboard"),
        ]), NOW)
        by_name = {r[1]: r for r in rows}
        self.assertEqual(sorted(by_name), ["Goblin Guide", "Krenko, Mob Boss"])
        krenko = by_name["Krenko, Mob Boss"]
        self.assertEqual(krenko, (7, "Krenko, Mob Boss", 1, True, NOW, "s-Krenko, Mob Boss", "CMM", "normal",
                                  "Have,#37d67a"))
        guide = by_name["Goblin Guide"]
        self.assertEqual((guide[2], guide[3], guide[5], guide[7]), (3, False, "s-Goblin Guide", "foil"))

    def test_any_printing_and_unknown_tag(self):
        rows = cl.deck_card_rows(7, entry([card("Sol Ring", scryfallId=None, setCode=None, finish="etched", tag="Gone")]),
                                 NOW)
        self.assertEqual(rows[0][5:], (None, None, "etched", "Gone"))

    def test_tag_text(self):
        tags = [{"name": "Have", "color": "#37d67a"}]
        self.assertEqual(cl.tag_text(tags, "Have"), "Have,#37d67a")
        self.assertIsNone(cl.tag_text(tags, None))


class LegalityFlag(unittest.TestCase):
    def test_deck_flag(self):
        status, names = cl.deck_legality(LEGALITY)
        self.assertEqual(status, "illegal")
        self.assertEqual(json.loads(names), ["Mana Crypt", "Jeweled Lotus"])
        self.assertEqual(cl.deck_legality({"status": "legal", "issues": []}), ("legal", ""))
        self.assertEqual(cl.deck_legality(None), ("unknown", ""))

    def test_event_format(self):
        e = entry([], legality=LEGALITY)
        self.assertEqual(cl.status_for_format(e, "CMDR", "CMDR")["label"], "2 issues")
        self.assertEqual(cl.status_for_format(e, "LEG", "CMDR"), {"status": "legal", "label": "Legal", "issueCount": 0})
        # A store's own format reads by its rules format, which Central names.
        self.assertEqual(cl.status_for_format(e, "CMDR", "HOUSE")["status"], "issues")
        self.assertEqual(cl.status_for_format(e, "HOUSE", "HOUSE")["status"], "issues")
        self.assertEqual(cl.status_for_format(e, "PAU", "CMDR")["status"], "unknown")
        self.assertEqual(cl.status_for_format({**e, "brawlVariant": "standardbrawl"}, "BRAWL", "CMDR")["status"], "legal")
        self.assertEqual(cl.status_for_format(e, "BRAWL", "CMDR")["status"], "issues")  # no pick: the first
        self.assertEqual(cl.status_for_format(None, "CMDR", "CMDR")["status"], "none")
        self.assertEqual(cl.status_for_format(entry([]), "CMDR", "CMDR")["status"], "unknown")


class WhoSees(unittest.TestCase):
    def test_private_list(self):
        owner = UserDB(username="a", role_id=ROLE_PLAYER, player_id=5)
        other = UserDB(username="b", role_id=ROLE_PLAYER, player_id=6)
        admin = UserDB(username="c", role_id=ROLE_ADMIN)
        staff = UserDB(username="d", role_id=3, levels={"decks": "view"})
        self.assertTrue(cl.can_see("private", 5, owner))
        self.assertTrue(cl.can_see("private", 5, admin))
        self.assertTrue(cl.can_see("private", 5, staff))
        self.assertFalse(cl.can_see("private", 5, UserDB(username="f", role_id=3, levels={"games": "edit"})))
        self.assertFalse(cl.can_see("private", 5, other))
        self.assertFalse(cl.can_see("private", 5, None))
        self.assertFalse(cl.can_see("private", None, UserDB(username="e", role_id=ROLE_PLAYER)))
        self.assertTrue(cl.can_see("public", 5, None))


class Colors(unittest.TestCase):
    def test_inputs(self):
        commanders, lands = cl.color_inputs(entry([
            card("Tymna", board="commander", colorIdentity="WB"), card("Thrasios", board="commander", colorIdentity="UG"),
            card("Command Tower", type="Land", producedMana="WUBRG", colorIdentity=""),
            card("Swamp", board="sideboard", type="Land", producedMana="B")]))
        self.assertEqual(commanders, [["W", "B"], ["U", "G"]])
        self.assertEqual(lands, [list("WUBRG")])
        self.assertEqual(cl.deck_cost(entry([])), 313)
        self.assertIsNone(cl.deck_cost({"totals": {}}))


class View(unittest.TestCase):
    def test_boards_and_groups(self):
        view = cl.list_view(entry([
            card("Krenko, Mob Boss", board="commander"),
            card("Mountain", quantity=30, type="Land"),
            card("Goblin Guide", categories=["Aggro", "Creature"], tag="Have"),
            card("Beetleback Chief", categories=["Aggro"], tag="Bad"),
            card("Skullclamp", type="Artifact"),
            card("Shock", board="sideboard"),
        ], legality=LEGALITY))
        self.assertEqual([b["key"] for b in view["boards"]], ["commander", "main", "sideboard"])
        main = view["boards"][1]
        self.assertEqual(main["count"], 33)
        self.assertEqual([g["name"] for g in main["groups"]], ["Aggro", "Artifact", "Land"])
        aggro = main["groups"][0]["cards"]
        self.assertEqual([c["name"] for c in aggro], ["Beetleback Chief", "Goblin Guide"])
        self.assertEqual(aggro[1]["tagColor"], "#37d67a")
        self.assertIsNone(aggro[0]["tagColor"])  # not a hex color, so not let into the page's style
        self.assertEqual(view["legality"]["issues"][0]["cards"], ["Mana Crypt", "Jeweled Lotus"])
        self.assertEqual(view["versionName"], "v1.2")
        self.assertTrue(view["updated"].endswith("2026"))


if __name__ == "__main__":
    unittest.main()


class Checks(unittest.TestCase):
    """Central's last read of a list from Archidekt (Archidekt source phase 3)."""

    def test_ago(self):
        from datetime import timezone
        now = datetime(2026, 11, 15, 18, 0, tzinfo=timezone.utc)
        self.assertEqual(cl.ago("2026-11-15T17:59:30.000+00:00", now), "just now")
        self.assertEqual(cl.ago("2026-11-15T17:40:00.000+00:00", now), "20 minutes ago")
        self.assertEqual(cl.ago("2026-11-15T17:00:00.000+00:00", now), "1 hour ago")
        self.assertEqual(cl.ago("2026-11-15T05:00:00.000+00:00", now), "13 hours ago")
        self.assertEqual(cl.ago("2026-11-12T18:00:00.000+00:00", now), "3 days ago")
        self.assertIsNone(cl.ago(None, now))
        self.assertIsNone(cl.ago("not a time", now))
        self.assertIn("2026", cl.ago("2026-08-01T18:00:00.000+00:00", now))  # long ago: a date

    def test_view_without_and_with_an_error(self):
        view = cl.list_view(entry([card("Llanowar Elves")]))
        self.assertEqual((view["checked"], view["checkError"], view["checkErrorSince"]), (None, None, None))
        broken = cl.list_view(entry([card("Llanowar Elves")], lastCheckedAt="2026-11-15T11:00:00.000+00:00",
                                    checkError="Archidekt deck 9 wasn't found, or it's private.",
                                    checkErrorSince="2026-11-14T11:00:00.000+00:00"))
        self.assertEqual(broken["checkError"], "Archidekt deck 9 wasn't found, or it's private")
        self.assertIn("Nov", broken["checkErrorSince"])
        self.assertTrue(broken["checked"])

    def test_with_check_sets_and_clears(self):
        kept = json.dumps(entry([card("Lim-D\u00fbl's Vault")], checkError="old", checkErrorSince="then"))
        fine = json.loads(cl.with_check(kept, {"lastCheckedAt": "t", "checkError": None, "checkErrorSince": None}))
        self.assertEqual(fine, entry([card("Lim-D\u00fbl's Vault")], lastCheckedAt="t"))
        failing = json.loads(cl.with_check(json.dumps(fine), {"lastCheckedAt": "t2", "checkError": "gone",
                                                              "checkErrorSince": "s"}))
        self.assertEqual(failing, {**fine, "lastCheckedAt": "t2", "checkError": "gone", "checkErrorSince": "s"})
