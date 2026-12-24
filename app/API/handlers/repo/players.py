"""Players."""
import API.handlers.sql_handler as sql
from API.handlers.repo.common import PATCH_UPDATOR, STATS_CREATOR, as_bool, as_float2, as_int, clip, patch


async def insert_player(player_name: str, player_uuid: str, real_name: str = None,
                        favorite_card_name: str = None, favorite_card_scryfall_id: str = None) -> bool:
    """MTG_Stats_Insert_Player. RealName defaults to the PlayerName."""
    name = clip(255)(player_name)
    return await sql.execute_ok(
        "INSERT INTO Players (PlayerName, Active, CreateDate, CreatorID, UpdateDate, UpdatorID, FavoriteCardName, "
        "FavoriteCardScryfallID, RealName, PlayerUUID) "
        "VALUES (?, ?, CURRENT_TIMESTAMP, ?, CURRENT_TIMESTAMP, ?, ?, ?, ?, ?)",
        (name, True, STATS_CREATOR, STATS_CREATOR, clip(255)(favorite_card_name), clip(36)(favorite_card_scryfall_id),
         clip(255)(real_name) if real_name is not None else name, player_uuid))


PATCH_COLUMNS = {
    'playername': ('PlayerName', clip(255)),
    'active': ('Active', as_bool),
    'favoritecardname': ('FavoriteCardName', clip(255)),
    'favoritecardscryfallid': ('FavoriteCardScryfallID', clip(36)),
    'favoritecoloridentityid': ('FavoriteColorIdentityID', as_int),
    'realname': ('RealName', clip(255)),
    'favoritecardartfocusx': ('FavoriteCardArtFocusX', as_float2),
    'favoritecardartfocusy': ('FavoriteCardArtFocusY', as_float2),
    'favoritecardartist': ('FavoriteCardArtist', clip(255)),
    'favoritecardsetcode': ('FavoriteCardSetCode', clip(10)),
    'favoritecardface': ('FavoriteCardFace', clip(5)),
    'optionalemails': ('OptionalEmails', as_bool),
}


async def patch_player(player_id: int, changes: dict, updator: str = None) -> bool:
    """MTG_Stats_Patch_Player. `changes` uses the API's field names; None values are left alone."""
    return await patch('Players', 'PlayerID', player_id, changes, PATCH_COLUMNS,
                       stamp={'UpdateDate': None, 'UpdatorID': updator or PATCH_UPDATOR})


async def delete_player(player_id: int) -> bool:
    """MTG_Stats_Delete_Player."""
    return await sql.execute_ok("DELETE FROM Players WHERE PlayerID = ?", (player_id,))
