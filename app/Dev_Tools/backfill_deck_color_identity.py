"""One-time backfill: color identity, mana cost and CMC for decks whose create-time PATCH was lost.

Until the 2026-09-06 QUOTED_IDENTIFIER fix, MTG_Stats_Patch_Deck failed silently, so decks created
in that window never got the ColorIdentityID/ManaCost/CMC the create page PATCHes right after the
POST. A deck with no ColorIdentityID reaches Upkeep with an empty colorIdentity, which colors its
player grey. Each deck with no color identity gets one by API/handlers/deck_color_identity.py's
rule, the same one the Archidekt sync now applies, from, in order:
  - its commander (and Partner): the union of their Scryfall color identities. ManaCost and CMC
    are filled from the primary commander where those are empty too.
  - a color term in its name, for formats with no commander ("Izzet Spells" -> UR).
  - its land base: the colors its DeckCards lands make, per Scryfall.
Writes go through MTG_Stats_Patch_Deck, which bumps UpdateDate so the normal Central delta sync
picks them up.

Dry run by default. Run from the repo root:
    .venv/bin/python app/Dev_Tools/backfill_deck_color_identity.py
    .venv/bin/python app/Dev_Tools/backfill_deck_color_identity.py --apply
"""
import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import requests

import API.handlers.sql_handler as sql
from API.classes.c_deck import Deck
from API.handlers.colors import color_identity_name
from API.handlers.deck_color_identity import color_identities, pick_color_identity
from API.routers.scryfall import BASE_URL, HEADERS

COLLECTION_BATCH = 75  # Scryfall's limit on identifiers per /cards/collection request


def _fetch_cards(scryfall_ids: list[str]) -> dict[str, dict]:
    cards = {}
    for i in range(0, len(scryfall_ids), COLLECTION_BATCH):
        batch = scryfall_ids[i:i + COLLECTION_BATCH]
        response = requests.post(f"{BASE_URL}/cards/collection", headers=HEADERS, timeout=30,
                                 json={"identifiers": [{"id": sid} for sid in batch]})
        response.raise_for_status()
        cards.update({card["id"].lower(): card for card in response.json().get("data", [])})
    return cards


def _mana_cost(card: dict) -> str | None:
    """Double-faced cards carry their mana cost on the front face, not the card itself."""
    return card.get("mana_cost") or (card.get("card_faces") or [{}])[0].get("mana_cost") or None


async def main(args):
    await sql.init_pool()
    try:
        decks = await sql.select(
            """SELECT d.DeckID, d.Name, d.Active, d.CommanderImageScryfallID, d.Commander2ImageScryfallID,
                      d.ManaCost, d.CMC
               FROM Decks d
               WHERE d.ColorIdentityID IS NULL
               ORDER BY d.DeckID""",
            headers=["deckId", "name", "active", "scryfallId", "scryfallId2", "manaCost", "cmc"],
        )
        deck_cards = await sql.select(
            """SELECT dc.DeckID, dc.ScryfallID
               FROM DeckCards dc JOIN Decks d ON d.DeckID = dc.DeckID
               WHERE d.ColorIdentityID IS NULL AND d.CommanderImageScryfallID IS NULL AND dc.ScryfallID IS NOT NULL""",
            headers=["deckId", "scryfallId"],
        )
        identity_ids, codes_by_name = await color_identities()
        print(f"{len(decks)} deck(s) with no color identity | {'APPLY' if args.apply else 'DRY RUN'}\n")

        scryfall_ids = sorted({sid.lower() for d in decks for sid in (d["scryfallId"], d["scryfallId2"]) if sid}
                              | {c["scryfallId"].lower() for c in deck_cards})
        cards = await asyncio.to_thread(_fetch_cards, scryfall_ids) if scryfall_ids else {}
        land_mana: dict[int, list[list[str]]] = {}
        for c in deck_cards:
            card = cards.get(c["scryfallId"].lower())
            if card and "Land" in card.get("type_line", ""):
                land_mana.setdefault(c["deckId"], []).append(card.get("produced_mana", []))

        counts: dict[str, int] = {}
        for deck in decks:
            label = f"deck {deck['deckId']:>5} {'active  ' if deck['active'] else 'inactive'} | {deck['name']}"
            update = {}
            commanders = []
            if deck["scryfallId"]:
                slot_cards = [cards.get(sid.lower()) for sid in (deck["scryfallId"], deck["scryfallId2"]) if sid]
                if all(slot_cards):
                    commanders = [card.get("color_identity", []) for card in slot_cards]
                    primary = slot_cards[0]
                    if not deck["manaCost"] and _mana_cost(primary):
                        update["manaCost"] = _mana_cost(primary)
                    if deck["cmc"] is None and primary.get("cmc") is not None:
                        update["cmc"] = float(primary["cmc"])
            if deck["scryfallId"] and not commanders:
                # Scryfall doesn't know the commander. Its lands aren't a stand-in for it.
                code = None
            else:
                code, source = pick_color_identity(deck["name"], commanders, land_mana.get(deck["deckId"], []),
                                                   codes_by_name)

            if not code:
                status = "NO_SOURCE"
                counts[status] = counts.get(status, 0) + 1
                print(f"[{status:<9}] {label}")
                continue

            update["colorIdentityID"] = identity_ids[code]
            applied = args.apply and await Deck(deck["deckId"]).patch_deck(deck["deckId"], update)
            status = "WRITTEN" if applied else ("FAILED" if args.apply else "READY")
            counts[status] = counts.get(status, 0) + 1
            print(f"[{status:<9}] {label} -> {code} ({color_identity_name(code)}) from {source}"
                  + (f" | mana {update.get('manaCost', '-')} | cmc {update.get('cmc', '-')}" if source == "commander" else ""))

        print(f"\nSummary: {counts}")
    finally:
        await sql.close_pool()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="Write the color identities to the DB (default: dry run)")
    asyncio.run(main(parser.parse_args()))
