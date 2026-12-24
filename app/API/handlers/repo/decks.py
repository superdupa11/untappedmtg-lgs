"""Decks."""
import API.handlers.sql_handler as sql
from API.handlers.repo.common import PATCH_UPDATOR, STATS_CREATOR, as_float2, as_int, clip, patch


async def insert_deck(name: str, description: str, game_format_id: int, archidekt_id: int, owner_id: int,
                      deck_uuid: str, creator: str = None) -> int | None:
    """MTG_Stats_Insert_Deck. Returns the new DeckID."""
    creator = clip(50)(creator) or STATS_CREATOR
    return await sql.insert_returning_id(
        'Decks', {'Name': clip(255)(name), 'Description': clip(255)(description), 'GameFormatID': as_int(game_format_id),
                  'Active': 1, 'ArchidektID': as_int(archidekt_id), 'OwnerID': as_int(owner_id),
                  'CreatorID': creator, 'UpdatorID': creator, 'DeckUUID': deck_uuid},
        'DeckID', now_columns=['CreateDate', 'UpdateDate'])


PATCH_COLUMNS = {
    'description': ('Description', clip(255)),
    'archidektid': ('ArchidektID', as_int),
    'name': ('Name', clip(255)),
    'ownerid': ('OwnerID', as_int),
    'active': ('Active', as_int),
    'cost': ('Cost', as_int),
    'gameformatid': ('GameFormatID', as_int),
    'coloridentityid': ('ColorIdentityID', as_int),
    'manacost': ('ManaCost', clip(50)),
    'cmc': ('CMC', as_float2),
    'commanderimageurl': ('CommanderImageURL', clip(500)),
    'commanderimagescryfallid': ('CommanderImageScryfallID', clip(36)),
    'commanderartist': ('CommanderArtist', clip(255)),
    'commandersetcode': ('CommanderSetCode', clip(10)),
    'commander2name': ('Commander2Name', clip(255)),
    'commander2imageurl': ('Commander2ImageURL', clip(500)),
    'commander2imagescryfallid': ('Commander2ImageScryfallID', clip(36)),
    'commander2artist': ('Commander2Artist', clip(255)),
    'commander2setcode': ('Commander2SetCode', clip(10)),
    'legalitystatus': ('LegalityStatus', clip(20)),
    'illegalcardsjson': ('IllegalCardsJson', lambda v: None if v is None else str(v)),
}


async def patch_deck(deck_id: int, changes: dict, updator: str = None) -> bool:
    """MTG_Stats_Patch_Deck. `changes` uses the API's field names; None values are left alone. A new
    name also goes to Central, in place of the one an event gave the deck (CentralName)."""
    name = next((v for k, v in changes.items() if k.lower() == 'name'), None)
    if name is not None and not await sql.execute_ok(
            "UPDATE Decks SET CentralName = NULL WHERE DeckID = ? AND CentralName IS NOT NULL AND Name <> ?", (deck_id, clip(255)(name))):
        return False
    return await patch('Decks', 'DeckID', deck_id, changes, PATCH_COLUMNS,
                       stamp={'UpdateDate': None, 'UpdatorID': updator or PATCH_UPDATOR})


async def clear_commander_slot(deck_id: int, slot: int, updator: str = None) -> bool:
    """Nulls one commander's art, artist and set (and the second commander's name)."""
    prefix = "Commander" if slot == 1 else "Commander2"
    name_col = f", {prefix}Name = NULL" if slot == 2 else ""
    return await sql.execute_ok(
        f"UPDATE Decks SET {prefix}ImageURL = NULL, {prefix}ImageScryfallID = NULL, {prefix}Artist = NULL, "
        f"{prefix}SetCode = NULL{name_col}, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE DeckID = ?",
        (clip(50)(updator) or PATCH_UPDATOR, deck_id))


async def delete_deck(deck_id: int) -> bool:
    """MTG_Stats_Delete_Deck."""
    return await sql.execute_ok("DELETE FROM Decks WHERE DeckID = ?", (deck_id,))


async def merge_deck(source_deck_id: int, target_deck_id: int, updator: str = None) -> bool:
    """MTG_Stats_Merge_Deck: moves the source deck's games, turns, damage, event entries and
    sessions to the target deck, records the source in MergedDecks (Central learns of the merge
    from there), and deletes it. Refused when the two decks share a game."""
    updator = clip(50)(updator) or 'MTG-MERGE-API'
    if source_deck_id == target_deck_id:
        sql.logger.error("Merge Deck | SourceDeckID and TargetDeckID must be different")
        return False
    found = {r['deckId'] for r in await sql.select(
        "SELECT DeckID FROM Decks WHERE DeckID IN (?, ?)", headers=['deckId'], params=(source_deck_id, target_deck_id))}
    if source_deck_id not in found or target_deck_id not in found:
        sql.logger.error(f"Merge Deck | DeckID not found | Source={source_deck_id} Target={target_deck_id}")
        return False
    shared = await sql.select(
        "SELECT s.GameID FROM GameDetails s JOIN GameDetails t ON t.GameID = s.GameID AND t.DeckID = ? WHERE s.DeckID = ?",
        headers=['gameId'], params=(target_deck_id, source_deck_id))
    if shared:
        sql.logger.error("Merge Deck | SourceDeckID and TargetDeckID both appear in the same GameID(s); "
                         "resolve manually before merging")
        return False
    src, tgt = (source_deck_id,), (target_deck_id, source_deck_id)
    return await sql.exec_transaction([
        ("INSERT INTO MergedDecks (SourceDeckID, SourceDeckUUID, SourceDeckName, TargetDeckID) "
         "SELECT DeckID, DeckUUID, Name, ? FROM Decks WHERE DeckID = ?", tgt),
        ("UPDATE GameDetails SET DeckID = ? WHERE DeckID = ?", tgt),
        ("UPDATE GameDamageStats SET DealingDeckID = ? WHERE DealingDeckID = ?", tgt),
        ("UPDATE GameDamageStats SET DamagedDeckID = ? WHERE DamagedDeckID = ?", tgt),
        ("UPDATE GameTurnDamage SET SourceDeckID = ? WHERE SourceDeckID = ?", tgt),
        ("UPDATE GameTurnDamage SET TargetDeckID = ? WHERE TargetDeckID = ?", tgt),
        ("UPDATE GameTurnPlayerStates SET DeckID = ? WHERE DeckID = ?", tgt),
        ("UPDATE GameTurns SET DeckID = ? WHERE DeckID = ?", tgt),
        ("UPDATE Games SET WinningDeckID = ? WHERE WinningDeckID = ?", tgt),
        ("UPDATE Teams SET DeckID = ? WHERE DeckID = ?", tgt),
        ("UPDATE TournamentStandings SET DeckID = ? WHERE DeckID = ?", tgt),
        ("UPDATE DeviceAuthSessions SET DeckID = ? WHERE DeckID = ?", tgt),
        ("UPDATE Tournaments SET UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE TournamentID IN ("
         "SELECT te.TournamentID FROM TournamentEntrants te "
         "JOIN TournamentEntrantPlayers tep ON tep.EntrantID = te.EntrantID WHERE tep.DeckID = ?)", (updator, source_deck_id)),
        ("UPDATE TournamentEntrantPlayers SET DeckID = ?, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE DeckID = ?",
         (target_deck_id, updator, source_deck_id)),
        ("UPDATE Decks SET UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE DeckID = ?", (updator, target_deck_id)),
        ("DELETE FROM Decks WHERE DeckID = ?", src),
    ])
