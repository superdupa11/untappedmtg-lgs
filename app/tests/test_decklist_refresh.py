"""Unit tests for Sync now (Archidekt source phase 3, API/handlers/decklist_refresh.py): which decks
this store reads from Archidekt itself once Central has answered, and what players are told. No
database or network.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest

import API.handlers.decklist_refresh as refresh


def deck(deck_id, has_list, archidekt_id=100):
    return {"deckId": deck_id, "deckUuid": f"u{deck_id}", "archidektId": archidekt_id, "name": f"Deck {deck_id}",
            "hasList": has_list}


class OwnReads(unittest.TestCase):
    DECKS = [deck(1, True), deck(2, False), deck(3, False), deck(4, True)]

    def test_central_answered(self):
        answer = {"enabled": True, "results": {
            "u1": {"deckUuid": "u1", "status": "updated", "changes": 2},
            "u2": {"deckUuid": "u2", "status": "imported"},
            "u3": {"deckUuid": "u3", "status": "missing"},
            "u4": {"deckUuid": "u4", "status": "missing"}}}
        own, results = refresh.own_reads(self.DECKS, answer)
        # Only a deck Central doesn't have, with no list from it, is read here.
        self.assertEqual([d["deckId"] for d in own], [3])
        self.assertEqual({k: v["status"] for k, v in results.items()}, {1: "updated", 2: "imported", 4: "missing"})

    def test_central_lists_off(self):
        own, results = refresh.own_reads(self.DECKS, {"enabled": False, "results": {}})
        self.assertEqual([d["deckId"] for d in own], [2, 3])
        self.assertEqual({k: v["status"] for k, v in results.items()}, {1: "central-lists-off", 4: "central-lists-off"})

    def test_central_unreachable(self):
        own, results = refresh.own_reads(self.DECKS, None)
        self.assertEqual([d["deckId"] for d in own], [2, 3])
        self.assertEqual({k: v["status"] for k, v in results.items()}, {1: "unreachable", 4: "unreachable"})


class Messages(unittest.TestCase):
    def test_messages(self):
        self.assertEqual(refresh.message_for({"status": "updated", "changes": 1}), "Updated from Archidekt: 1 change.")
        self.assertEqual(refresh.message_for({"status": "updated", "changes": 4}), "Updated from Archidekt: 4 changes.")
        self.assertIn("private", refresh.message_for({"status": "unreadable"}))
        self.assertEqual(refresh.message_for({"status": "recent", "message": "Read less than a minute ago."}),
                         "Read less than a minute ago.")
        self.assertEqual(refresh.message_for({"status": "failed"}), "Couldn't sync this deck. Try again later.")

    def test_linked(self):
        self.assertEqual([refresh.linked(x) for x in (None, 0, 1, "1", 2, "21182820", "x")],
                         [False, False, False, False, True, True, False])


if __name__ == "__main__":
    unittest.main()
