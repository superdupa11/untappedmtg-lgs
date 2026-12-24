from typing import Callable

from pydantic import BaseModel

# Archidekt spells out a card's color identity ("Blue"); the rest of the app uses letters.
_COLOR_LETTERS = {"White": "W", "Blue": "U", "Black": "B", "Red": "R", "Green": "G"}


class Card(BaseModel):
    id: int
    scryfallId: str
    name: str
    foil: bool
    quantity: int
    categories: list[str]
    types: list[str]
    colorTag: str
    set: dict
    rarity: str
    price: float
    collectorId: str
    # Color letters (WUBRG) for the card's color identity, and the mana it makes (WUBRGC). The
    # sync uses these to fill a deck's missing color identity without asking Scryfall.
    colorIdentity: list[str] = []
    producedMana: list[str] = []

    def export_dict(self):
        return {
            "id": self.id,
            "scryfallId": self.scryfallId,
            "name": self.name,
            "foil": self.foil,
            "quantity": self.quantity,
            "category": self.categories,
            "types": self.types,
            "colorTag": self.colorTag,
            "set": self.set,
            "rarity": self.rarity,
            "price": self.price,
            "collectorId": self.collectorId
        }


class ArchidektDeck(BaseModel):
    id: int
    name: str
    categories: list[dict]
    cards: list[Card]
    cost: float

    def export_dict(self):
        cards_list: list[dict] = []
        for card in self.cards:
            cards_list.append(card.export_dict())
        return {
            "id": self.id,
            "name": self.name,
            "cost": self.cost,
            "cards": cards_list,
            "categories": self.categories,
        }


def in_deck_rule(archidekt_categories: list[dict]) -> Callable[[list[str]], bool]:
    """A test of whether Archidekt counts a card in the deck, given the card's categories. As on
    Archidekt's own site (its deck page code, checked 2026-11-06) and in UntappedMTG Central's
    import (deck_sources/archidekt.py _board), the card's first category decides: the premier one
    (Commander) counts; one named Sideboard doesn't, though Archidekt creates it with
    includedInDeck true; any other counts if its includedInDeck flag is set. A card with no
    category counts.

    Counting a card when any of its categories counted put a Maybeboard card also tagged Creature
    in the deck: 109 cards instead of 100 for Archidekt deck 3583134, and 108 for deck 23474312,
    whose Sideboard category is flagged included."""
    premier = {c["name"] for c in archidekt_categories if c.get("isPremier")}
    out_of_deck = {c["name"] for c in archidekt_categories if not c.get("includedInDeck")}

    def counts(card_categories: list[str]) -> bool:
        if not card_categories:
            return True
        primary = card_categories[0]
        if primary in premier:
            return True
        return primary.casefold() != "sideboard" and primary not in out_of_deck

    return counts


def get_deck_objects(archidekt_response:dict) -> ArchidektDeck:
    deck = archidekt_response
    # Create Card Object
    a_cards:list[Card] = []
    for card in deck['cards']:      
        foil = False
        store = "tcg"
        if card['modifier'] == 'Foil':
            store = "tcgfoil"
            foil = True
        oracle = card['card']['oracleCard']
        a_cards.append(Card(
            id=card['card']['id'],
            scryfallId=card['card']['uid'],
            name=oracle['name'],
            foil=foil,
            quantity=card['quantity'],
            colorTag=card['label'],
            categories=card['categories'],
            types=oracle['types'],
            set=card['card']['edition'],
            rarity=card['card']['rarity'],
            price=card['card']['prices'][store],
            collectorId=card['card']['collectorNumber'],
            colorIdentity=[_COLOR_LETTERS[c] for c in oracle.get('colorIdentity') or [] if c in _COLOR_LETTERS],
            # manaProduction maps every letter to an amount, null for the ones the card doesn't make.
            producedMana=[m for m, amount in (oracle.get('manaProduction') or {}).items() if amount],
        ))

    # Sum the cost of the cards Archidekt counts in the deck
    in_deck = in_deck_rule(deck['categories'])
    deck_cost = sum(card.price * card.quantity for card in a_cards if in_deck(card.categories))

    # Create Archidekt Object
    a_deck = ArchidektDeck(
        id=deck['id'],
        name=deck['name'],
        categories=deck['categories'],
        cards=a_cards,
        cost=round(deck_cost,2)
    )
    return a_deck