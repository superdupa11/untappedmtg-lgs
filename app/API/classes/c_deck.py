import json
import uuid
import API.handlers.sql_handler as sql
import API.handlers.repo.decks as decks_repo
import API.handlers.repo.reports as reports


class Deck():
    def __init__(self, deck_id:int = 0, description:str = '', archidekt_id:int = 1, game_format_id:int = 1, name:str = '', owner_id:int = 1, active:int = 1) -> None:
        self.deck_id = deck_id
        self.description = description
        self.archidekt_id = archidekt_id
        self.game_format_id = game_format_id
        self.name = name
        self.owner_id = owner_id
        self.active = active
        self.color_identity:list[str] = None
        self.mana_cost:str = None
        self.cmc:float = None


    def __dict__(self) -> dict:
        return {"description": self.description
                ,"archidekt_id": self.archidekt_id
                ,"game_format_id": self.game_format_id
                ,"name": self.name
                ,"owner_id": self.owner_id
                ,"active": self.active
                ,"color_identity": self.color_identity
                ,"mana_cost": self.mana_cost
                ,"cmc": self.cmc}

    async def create_deck(self, deck_uuid: str = None, creator_id: str = None):
        """deck_uuid/creator_id are for a deck imported from a Central draft: it keeps the UUID
        Central minted (so a retried import can't make a second deck) and is stamped with its
        source."""
        deck_uuid = str(uuid.UUID(deck_uuid)) if deck_uuid else str(uuid.uuid4())
        deck_id = await decks_repo.insert_deck(self.name, self.description, self.game_format_id, self.archidekt_id,
                                               self.owner_id, deck_uuid, creator_id)
        if deck_id is None:
            return False
        self.deck_id = deck_id
        return True

    async def delete_deck(self, deck_id: int):
        return await decks_repo.delete_deck(deck_id)


    async def patch_deck(self, deck_id: int, update_dict: dict, updator_id: str = None):
        """updator_id: who made the change (c_auth.updator_id); None stamps 'MTG-PATCH-API'."""
        return await decks_repo.patch_deck(deck_id, update_dict, updator_id)


    async def clear_commander_slot(self, deck_id: int, slot: int = 2, updator_id: str = None):
        """Nulls out one commander's portrait/name columns. Unlike patch_deck (where a None value
        means "leave unchanged"), this explicitly clears the columns."""
        return await decks_repo.clear_commander_slot(deck_id, slot, updator_id)


    async def validate_and_cache_legality(self, deck_id: int) -> dict:
        """Check DeckCards against the deck's format's Scryfall legality data and cache the
        result on Decks so pages don't recompute it on every load. Called at Archidekt-sync
        time only. Formats with no ScryfallFormatCode mapping can't be checked -> 'unknown'."""
        format_rows = await sql.select(
            """SELECT gf.ScryfallFormatCode FROM Decks d
                JOIN GameFormats gf ON gf.GameFormatID = d.GameFormatID
                WHERE d.DeckID = ?""",
            headers=['scryfallFormatCode'], params=(deck_id,))
        format_code = format_rows[0]['scryfallFormatCode'] if format_rows else None
        if not format_code:
            await self.patch_deck(deck_id, {"legalityStatus": "unknown", "illegalCardsJson": ""})
            return {"legalityStatus": "unknown", "illegalCards": []}

        card_rows = await sql.select(
            """SELECT dc.CardName, spc.LegalitiesJson FROM DeckCards dc
                LEFT JOIN ScryfallPrintCache spc ON LOWER(spc.CardName) = LOWER(dc.CardName)
                WHERE dc.DeckID = ?
                ORDER BY dc.DeckCardID""",
            headers=['cardName', 'legalitiesJson'], params=(deck_id,))

        illegal_cards = []
        for row in card_rows:
            if not row['legalitiesJson']:
                # Not in the Scryfall cache yet (e.g. bulk data hasn't refreshed since this card
                # was printed) -- can't judge it, so don't fail the deck over it.
                continue
            legalities = json.loads(row['legalitiesJson'])
            if legalities.get(format_code) != 'legal':
                illegal_cards.append(row['cardName'])

        if illegal_cards:
            status, illegal_json = "illegal", json.dumps(illegal_cards)
        else:
            status, illegal_json = "legal", ""
        await self.patch_deck(deck_id, {"legalityStatus": status, "illegalCardsJson": illegal_json})
        return {"legalityStatus": status, "illegalCards": illegal_cards}


    async def merge_deck(self, source_deck_id: int, target_deck_id: int, updator_id: str = None):
        return await decks_repo.merge_deck(source_deck_id, target_deck_id, updator_id)


    async def get_deck_stats(self, deck_id):
        response = {}
        stat_headers = ['winCount', 'gamesPlayed', 'winRate', 'timePlayedMinutes']
        all_time = [dict(zip(stat_headers, r)) for r in await reports.deck_stats(deck_id)]
        response['allTime'] = all_time[0] if all_time else {'winCount': 0, 'gamesPlayed': 0, 'winRate': '0.00%', 'timePlayedMinutes': 0}
        response['allTime'] = {k:v for k, v in sorted(response['allTime'].items(), key=lambda item: item[0])}
        recent = [dict(zip(stat_headers, r)) for r in await reports.deck_stats(deck_id, previous_days=30)]
        response['recentGames'] = recent[0] if recent else {'winCount': 0, 'gamesPlayed': 0, 'winRate': '0.00%', 'timePlayedMinutes': 0}
        response['recentGames'] = {k:v for k, v in sorted(response['recentGames'].items(), key=lambda item: item[0])}
        return response


class DamageStats():
    def __init__(self, game_id:int, damaged_deck_id:int, dealing_deck_id:int, commander_damage:int
                ,player_effect_damage:int, player_life_lost:int):
        self.game_id = game_id
        self.damaged_deck_id = damaged_deck_id
        self.dealing_deck_id = dealing_deck_id
        self.commander_damage = commander_damage
        self.player_effect_damage = player_effect_damage
        self.player_life_lost = player_life_lost
