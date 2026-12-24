"""Game formats, game layouts, and the extra layouts a format can be played on."""
import API.handlers.sql_handler as sql
from API.handlers.repo.common import PATCH_UPDATOR, STATS_CREATOR, as_bool, as_int, clip, patch


async def insert_game_format(name: str, code: str, game_layout_id: int, starting_life: int, commander_damage: bool,
                             rules_description: str = None, max_commander_damage: int = None,
                             has_poison_counters: bool = False, max_poison_counters: int = None,
                             scryfall_format_code: str = None) -> int | None:
    """MTG_Stats_Insert_GameFormat. Returns the new GameFormatID."""
    return await sql.insert_returning_id(
        'GameFormats', {'GameFormatName': clip(255)(name), 'GameFormatCode': clip(10)(code),
                        'RulesDescription': clip(255)(rules_description), 'StartingLife': starting_life,
                        'CommanderDamage': as_bool(commander_damage), 'MaxCommanderDamage': max_commander_damage,
                        'HasPoisonCounters': as_bool(has_poison_counters), 'MaxPoisonCounters': max_poison_counters,
                        'Active': 1, 'CreatorID': STATS_CREATOR, 'UpdatorID': STATS_CREATOR,
                        'GameLayoutID': game_layout_id, 'ScryfallFormatCode': clip(30)(scryfall_format_code)},
        'GameFormatID', now_columns=['CreateDate', 'UpdateDate'])


PATCH_COLUMNS = {
    'gameformatname': ('GameFormatName', clip(255)),
    'gameformatcode': ('GameFormatCode', clip(10)),
    'rulesdescription': ('RulesDescription', clip(255)),
    'startinglife': ('StartingLife', as_int),
    'commanderdamage': ('CommanderDamage', as_bool),
    'maxcommanderdamage': ('MaxCommanderDamage', as_int),
    'haspoisoncounters': ('HasPoisonCounters', as_bool),
    'maxpoisoncounters': ('MaxPoisonCounters', as_int),
    # An int column the procedure took as BIT, so any non-zero value stored 1.
    'active': ('Active', lambda v: None if v is None else int(bool(v))),
    'gamelayoutid': ('GameLayoutID', as_int),
    'scryfallformatcode': ('ScryfallFormatCode', clip(30)),
}


async def patch_game_format(game_format_id: int, changes: dict, updator: str = None) -> bool:
    """MTG_Stats_Patch_GameFormat."""
    return await patch('GameFormats', 'GameFormatID', game_format_id, changes, PATCH_COLUMNS,
                       stamp={'UpdateDate': None, 'UpdatorID': updator or PATCH_UPDATOR})


async def delete_game_format(game_format_id: int) -> bool:
    """MTG_Stats_Delete_GameFormat."""
    return await sql.exec_transaction([
        ("DELETE FROM GameFormatLayouts WHERE GameFormatID = ?", (game_format_id,)),
        ("DELETE FROM GameFormats WHERE GameFormatID = ?", (game_format_id,)),
    ])


async def set_game_format_layouts(game_format_id: int, layouts: list[dict]) -> bool:
    """MTG_Stats_Set_GameFormatLayouts: replaces the format's extra layouts. `layouts` are
    {'gameLayoutId', 'startingLife'} dicts; the format's own default layout and entries without a
    layout are skipped."""
    rows = await sql.select("SELECT GameLayoutID FROM GameFormats WHERE GameFormatID = ?",
                            headers=['gameLayoutId'], params=(game_format_id,))
    statements = [("DELETE FROM GameFormatLayouts WHERE GameFormatID = ?", (game_format_id,))]
    if rows:
        default_layout = rows[0]['gameLayoutId']
        for layout in layouts or []:
            layout_id = layout.get('gameLayoutId')
            if layout_id is None or layout_id == default_layout:
                continue
            statements.append(("INSERT INTO GameFormatLayouts (GameFormatID, GameLayoutID, StartingLife) VALUES (?, ?, ?)",
                               (game_format_id, int(layout_id), as_int(layout.get('startingLife')))))
    return await sql.exec_transaction(statements)


async def insert_game_layout(layout_key: str, layout_name: str, default_player_count: int, default_starting_life: int,
                             default_has_teams: bool = False, components_json: str = None,
                             shared_team_resources: bool = False, phone_components_json: str = None) -> int | None:
    """MTG_Stats_Insert_GameLayout. Returns the new GameLayoutID."""
    return await sql.insert_returning_id(
        'GameLayouts', {'LayoutKey': clip(50)(layout_key), 'LayoutName': clip(100)(layout_name),
                        'DefaultPlayerCount': default_player_count, 'DefaultStartingLife': default_starting_life,
                        'DefaultHasTeams': as_bool(default_has_teams), 'ComponentsJson': components_json,
                        'SharedTeamResources': as_bool(shared_team_resources), 'PhoneComponentsJson': phone_components_json},
        'GameLayoutID')


async def update_game_layout(game_layout_id: int, layout_key: str, layout_name: str, default_player_count: int,
                             default_starting_life: int, default_has_teams: bool = False, components_json: str = None,
                             shared_team_resources: bool = False, phone_components_json: str = None,
                             set_phone_components: bool = False) -> bool:
    """MTG_Stats_Update_GameLayout: every field is replaced; the phone version only when
    set_phone_components."""
    phone = ", PhoneComponentsJson = ?" if set_phone_components else ""
    params = [clip(50)(layout_key), clip(100)(layout_name), default_player_count, default_starting_life,
              as_bool(default_has_teams), components_json, as_bool(shared_team_resources)]
    if set_phone_components:
        params.append(phone_components_json)
    return await sql.execute_ok(
        "UPDATE GameLayouts SET LayoutKey = ?, LayoutName = ?, DefaultPlayerCount = ?, DefaultStartingLife = ?, "
        f"DefaultHasTeams = ?, ComponentsJson = ?, SharedTeamResources = ?{phone} WHERE GameLayoutID = ?",
        (*params, game_layout_id))


async def delete_game_layout(game_layout_id: int) -> bool:
    """MTG_Stats_Delete_GameLayout."""
    return await sql.execute_ok("DELETE FROM GameLayouts WHERE GameLayoutID = ?", (game_layout_id,))
