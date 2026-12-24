"""Games: the game row, its seats (GameDetails), turns, damage, and leaderboard snapshots."""
import API.handlers.db as db
import API.handlers.sql_handler as sql
from API.handlers.repo.common import PATCH_UPDATOR, STATS_CREATOR, as_int, as_time, clip, patch


async def insert_game(game_format_id: int, game_uuid: str, winning_deck_id: int = None, game_time=None,
                      game_notes: str = None) -> int | None:
    """MTG_Stats_Insert_Game. Returns the new GameID."""
    return await sql.insert_returning_id(
        'Games', {'GameNotes': clip(255)(game_notes), 'GameFormatID': game_format_id, 'GameTime': as_time(game_time),
                  'WinningDeckID': winning_deck_id, 'CreatorID': STATS_CREATOR, 'UpdatorID': STATS_CREATOR,
                  'GameUUID': game_uuid},
        'GameID', now_columns=['CreateDate', 'UpdateDate'])


PATCH_COLUMNS = {
    'gamenotes': ('GameNotes', clip(255)),
    'gametime': ('GameTime', as_time),
    'winningdeckid': ('WinningDeckID', as_int),
    'gameformatid': ('GameFormatID', as_int),
}


async def patch_game(game_id: int, changes: dict, completed: bool = False, updator: str = None) -> bool:
    """MTG_Stats_Patch_Game. `completed` stamps GameCompleted with the database's clock, the same
    clock CreateDate comes from."""
    stamp = {'UpdateDate': None, 'UpdatorID': clip(50)(updator) or PATCH_UPDATOR}
    if completed:
        stamp['GameCompleted'] = None
    return await patch('Games', 'GameID', game_id, changes, PATCH_COLUMNS, stamp=stamp)


async def is_finished(game_id: int) -> bool:
    """Whether the game has a result: a winner, or completed without one."""
    return bool(await sql.select("SELECT g.GameID FROM Games g WHERE g.GameID = ? "
                                 "AND (g.WinningDeckID IS NOT NULL OR g.GameCompleted IS NOT NULL)",
                                 headers=['gameId'], params=(game_id,)))


async def set_game_dates(game_id: int, created, completed, updator: str) -> bool:
    """Backdates an imported game to when it was played."""
    return await sql.execute_ok("UPDATE Games SET CreateDate = ?, GameCompleted = ?, UpdatorID = ? WHERE GameID = ?",
                                (created, completed, updator, game_id))


async def delete_game(game_id: int, deleted_by: str = None, reason: str = None) -> bool:
    """MTG_Stats_Delete_Game: records the game in DeletedGames (Central learns of the delete from
    there), touches any event it counted toward, and removes it with every row that hangs off it."""
    g = (game_id,)
    turns = "SELECT GamePlayerTurnID FROM GameTurns WHERE GameID = ?"
    return await sql.exec_transaction([
        ("INSERT INTO DeletedGames (GameID, GameUUID, GameCreateDate, GameCompleted, WinningDeckID, DeletedBy, DeleteReason) "
         "SELECT GameID, GameUUID, CreateDate, GameCompleted, WinningDeckID, ?, ? FROM Games WHERE GameID = ?",
         (clip(50)(deleted_by), clip(50)(reason), game_id)),
        ("UPDATE Tournaments SET UpdateDate = CURRENT_TIMESTAMP, UpdatorID = 'MTG-DELETE-GAME' "
         "WHERE TournamentID IN (SELECT TournamentID FROM TournamentGames WHERE GameID = ?)", g),
        ("DELETE FROM TournamentGames WHERE GameID = ?", g),
        (f"DELETE FROM GameTurnDamage WHERE GamePlayerTurnID IN ({turns})", g),
        (f"DELETE FROM GameTurnPlayerStates WHERE GamePlayerTurnID IN ({turns})", g),
        ("DELETE FROM GameTurns WHERE GameID = ?", g),
        ("DELETE FROM GameDetails WHERE GameID = ?", g),
        ("DELETE FROM GameDamageStats WHERE GameID = ?", g),
        ("DELETE FROM PlayerLeaderboardSnapshots WHERE GameID = ?", g),
        ("DELETE FROM Games WHERE GameID = ?", g),
    ])


# ── Seats (GameDetails) ──────────────────────────────────────────────

async def insert_game_details(game_id: int, deck_id: int, player_id: int, turn_order: int = None,
                              poison_counters: int = None, life_total: int = None, elimination_method_id: int = None,
                              elimination_method_card_id: int = None, team: str = None,
                              position_id: int = None) -> int | None:
    """MTG_Stats_Insert_GameDetails. Returns the new row's ID."""
    return await sql.insert_returning_id(
        'GameDetails', {'GameID': game_id, 'DeckID': deck_id, 'PlayerID': player_id, 'TurnOrder': turn_order,
                        'PoisonCounters': poison_counters, 'LifeTotal': life_total,
                        'EliminationMethodID': elimination_method_id, 'EliminationMethodCardID': elimination_method_card_id,
                        'Team': clip(1)(team), 'PositionID': position_id,
                        'CreatorID': STATS_CREATOR, 'UpdatorID': STATS_CREATOR},
        'ID', now_columns=['CreateDate', 'UpdateDate'])


DETAIL_COLUMNS = {
    'deckid': ('DeckID', as_int),
    'playerid': ('PlayerID', as_int),
    'turnorder': ('TurnOrder', as_int),
    'poisoncounters': ('PoisonCounters', as_int),
    'lifetotal': ('LifeTotal', as_int),
    'eliminationmethodid': ('EliminationMethodID', as_int),
    'eliminationmethodcardid': ('EliminationMethodCardID', as_int),
    'team': ('Team', clip(1)),
}


async def patch_game_details(game_detail_id: int, changes: dict) -> bool:
    """MTG_Stats_Patch_GameDetails."""
    return await patch('GameDetails', 'ID', game_detail_id, changes, DETAIL_COLUMNS,
                       stamp={'UpdateDate': None, 'UpdatorID': PATCH_UPDATOR})


async def claim_game_seat(game_id: int, position_id: int, player_id: int, deck_id: int,
                          turn_order: int = None, team: str = None) -> int | None:
    """MTG_Stats_Claim_GameSeat: the seat's row is updated if it has one and added if not, under a
    lock on that seat, so a request sent twice still leaves one row. Returns the row's ID."""
    team = clip(1)(team)
    try:
        async with db.transaction() as crsr:
            await crsr.execute(db.lock_sql(), (f"game-seat:{game_id}:{position_id}",))
            await crsr.execute(
                "SELECT ID FROM GameDetails WHERE GameID = ? AND PositionID = ? ORDER BY ID "
                "OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY", (game_id, position_id))
            row = await crsr.fetchone()
            if row is None:
                await crsr.execute(
                    db.insert_returning_id_sql('GameDetails', ['GameID', 'DeckID', 'PlayerID', 'TurnOrder', 'Team',
                                                               'PositionID', 'CreatorID', 'UpdatorID'], 'ID',
                                               now_columns=['CreateDate', 'UpdateDate']),
                    (game_id, deck_id, player_id, turn_order, team, position_id, STATS_CREATOR, STATS_CREATOR))
                row = await crsr.fetchone()
            else:
                await crsr.execute(
                    "UPDATE GameDetails SET DeckID = ?, PlayerID = ?, TurnOrder = COALESCE(?, TurnOrder), "
                    "Team = COALESCE(?, Team), UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE ID = ?",
                    (deck_id, player_id, turn_order, team, PATCH_UPDATOR, row[0]))
        return int(row[0])
    except Exception as exc:
        sql.logger.error(f"Claim GameSeat | GameID={game_id} PositionID={position_id} | Message: {exc}")
        return None


# ── Turns and damage ─────────────────────────────────────────────────

async def insert_game_turn(game_id: int, deck_id: int, turn_number: int, game_turn_time=None) -> int | None:
    """MTG_Stats_Insert_GameTurn. Returns the new GamePlayerTurnID."""
    return await sql.insert_returning_id(
        'GameTurns', {'GameID': game_id, 'DeckID': deck_id, 'TurnNumber': turn_number,
                      'GameTurnTime': as_time(game_turn_time)}, 'GamePlayerTurnID')


async def insert_turn_player_state(turn_id: int, deck_id: int, life_total: int, poison_counters: int = 0,
                                   is_eliminated: bool = None) -> bool:
    """MTG_Stats_Insert_GameTurnPlayerState."""
    return await sql.execute_ok(
        "INSERT INTO GameTurnPlayerStates (GamePlayerTurnID, DeckID, LifeTotal, PoisonCounters, IsEliminated, "
        "CreateDate, CreatorID, UpdateDate, UpdatorID) VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?, CURRENT_TIMESTAMP, ?)",
        (turn_id, deck_id, life_total, poison_counters, None if is_eliminated is None else bool(is_eliminated),
         STATS_CREATOR, STATS_CREATOR))


async def insert_turn_damage(turn_id: int, source_deck_id: int, target_deck_id: int, cumulative_damage: int,
                             damage_type_id: int) -> bool:
    """MTG_Stats_Insert_GameTurnDamage."""
    return await sql.execute_ok(
        "INSERT INTO GameTurnDamage (GamePlayerTurnID, SourceDeckID, TargetDeckID, CumulativeDamage, CreateDate, "
        "CreatorID, UpdateDate, UpdatorID, DamageTypeID) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, ?, CURRENT_TIMESTAMP, ?, ?)",
        (turn_id, source_deck_id, target_deck_id, cumulative_damage, STATS_CREATOR, STATS_CREATOR, damage_type_id))


async def delete_game_turn(turn_id: int) -> bool:
    """MTG_Stats_Delete_GameTurn."""
    t = (turn_id,)
    return await sql.exec_transaction([
        ("DELETE FROM GameTurnDamage WHERE GamePlayerTurnID = ?", t),
        ("DELETE FROM GameTurnPlayerStates WHERE GamePlayerTurnID = ?", t),
        ("DELETE FROM GameTurns WHERE GamePlayerTurnID = ?", t),
    ])


async def insert_game_damage_stats(game_id: int, damaged_deck_id: int, dealing_deck_id: int, commander_damage: int = 0,
                                   combat_damage: int = 0, poison_damage: int = 0) -> bool:
    """MTG_Stats_Insert_GameDamageStats."""
    return await sql.execute_ok(
        "INSERT INTO GameDamageStats (GameID, DamagedDeckID, DealingDeckID, CommanderDamage, CreateDate, CreatorID, "
        "UpdateDate, UpdatorID, CombatDamage, PoisonDamage) "
        "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, ?, CURRENT_TIMESTAMP, ?, ?, ?)",
        (game_id, damaged_deck_id, dealing_deck_id, commander_damage, STATS_CREATOR, STATS_CREATOR,
         combat_damage, poison_damage))


# ── Leaderboard snapshots ────────────────────────────────────────────

async def insert_leaderboard_snapshot(game_id: int, player_id: int, games_played: int, wins: int, win_rate,
                                      current_streak: int) -> bool:
    """MTG_Stats_Insert_PlayerLeaderboardSnapshot: one per player per game; a second is ignored."""
    try:
        async with db.transaction() as crsr:
            await crsr.execute("SELECT 1 FROM PlayerLeaderboardSnapshots WHERE GameID = ? AND PlayerID = ?",
                               (game_id, player_id))
            if await crsr.fetchone() is None:
                await crsr.execute(
                    "INSERT INTO PlayerLeaderboardSnapshots (GameID, PlayerID, GamesPlayed, Wins, WinRate, CurrentStreak, "
                    "CreateDate, CreatorID) VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?)",
                    (game_id, player_id, games_played, wins, None if win_rate is None else round(float(win_rate), 2),
                     current_streak, STATS_CREATOR))
        return True
    except Exception as exc:
        sql.logger.error(f"Insert PlayerLeaderboardSnapshot | GameID={game_id} PlayerID={player_id} | Message: {exc}")
        return False


async def latest_leaderboard_snapshots() -> list[dict]:
    """MTG_Stats_Select_PlayerLeaderboardSnapshots_Latest: each player's most recent snapshot."""
    return await sql.select("""
        SELECT s.PlayerID, s.GamesPlayed, s.Wins, s.WinRate, s.CurrentStreak
        FROM PlayerLeaderboardSnapshots s
        JOIN (
            SELECT PlayerID, MAX(SnapshotID) AS LatestSnapshotID
            FROM PlayerLeaderboardSnapshots
            GROUP BY PlayerID
        ) latest ON latest.PlayerID = s.PlayerID AND latest.LatestSnapshotID = s.SnapshotID
        ORDER BY s.PlayerID""", headers=['playerId', 'gamesPlayed', 'wins', 'winRate', 'currentStreak'])
