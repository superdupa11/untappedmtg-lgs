"""The leaderboards and the player/deck stat reports (MTG_Stats_Leaderboard_* and
MTG_Stats_Report_*). Each returns rows as tuples in the procedure's column order, so callers keep
naming the columns with their own headers.

Ties used to come out in whatever order SQL Server's plan produced. Each ranking now ends in a
unique key (the player or deck ID), so the order is the same on every run.
Win rates are formatted in Python the way SQL Server's FORMAT(…, 'P0'/'P') did (repo.common.percent)."""
from datetime import time

import API.handlers.db as db
import API.handlers.sql_handler as sql
from API.handlers.repo.common import percent

TOP = "OFFSET 0 ROWS FETCH NEXT 50 ROWS ONLY"


async def _rows(query: str, params: tuple = None) -> list[tuple]:
    async with db.transaction() as crsr:
        await crsr.execute(query, params)
        return [tuple(r) for r in await crsr.fetchall()]


# ── Player leaderboards: (PlayerID, PlayerName, value…, FavoriteCardName, FavoriteCardScryfallID) ──

_PLAYER = "p.PlayerID, p.PlayerName, {value}, p.FavoriteCardName, p.FavoriteCardScryfallID"


async def player_commander_damage(dealt: bool) -> list[tuple]:
    """MTG_Stats_Leaderboard_Player_CommanderDamage_Dealt / _Received."""
    side = 'DealingDeckID' if dealt else 'DamagedDeckID'
    return await _rows(f"""
        WITH CommanderDamage AS (
            SELECT gd.PlayerID, SUM(gds.CommanderDamage) AS SumCommanderDamage
            FROM GameDamageStats gds
            JOIN GameDetails gd ON gd.DeckID = gds.{side} AND gd.GameID = gds.GameID
            GROUP BY gd.PlayerID
            HAVING SUM(gds.CommanderDamage) > 0
        )
        SELECT {_PLAYER.format(value='cd.SumCommanderDamage')}
        FROM Players p
        JOIN CommanderDamage cd ON cd.PlayerID = p.PlayerID
        WHERE p.Active = ?
        ORDER BY cd.SumCommanderDamage DESC, p.PlayerID
        {TOP}""", (True,))


async def player_ending_life_total() -> list[tuple]:
    """MTG_Stats_Leaderboard_Player_Ending_Life_Total."""
    return await _rows(f"""
        WITH LifeTotal AS (
            SELECT d.OwnerID AS PlayerID, MAX(gtps.LifeTotal) AS HighestLifeTotal
            FROM GameTurnPlayerStates gtps
            JOIN Decks d ON d.DeckID = gtps.DeckID
            GROUP BY d.OwnerID
            HAVING MAX(gtps.LifeTotal) >= 0
        )
        SELECT {_PLAYER.format(value='lt.HighestLifeTotal')}
        FROM Players p
        JOIN LifeTotal lt ON lt.PlayerID = p.PlayerID
        WHERE p.Active = ?
        ORDER BY lt.HighestLifeTotal DESC, p.PlayerID
        {TOP}""", (True,))


async def player_games_played() -> list[tuple]:
    """MTG_Stats_Leaderboard_Player_Games_Played."""
    return await _rows(f"""
        WITH GamesCount AS (
            SELECT gd.PlayerID, COUNT(DISTINCT gd.GameID) AS GamesPlayed
            FROM GameDetails gd
            GROUP BY gd.PlayerID
            HAVING COUNT(gd.GameID) > 0
        )
        SELECT {_PLAYER.format(value='gc.GamesPlayed')}
        FROM Players p
        JOIN GamesCount gc ON gc.PlayerID = p.PlayerID
        WHERE p.Active = ?
        ORDER BY gc.GamesPlayed DESC, p.PlayerID
        {TOP}""", (True,))


async def player_most_wins() -> list[tuple]:
    """MTG_Stats_Leaderboard_Player_Most_Wins."""
    return await _rows(f"""
        WITH GamesCount AS (
            SELECT gw.PlayerID, COUNT(gw.GameID) AS WinCount
            FROM GameWinners gw
            GROUP BY gw.PlayerID
            HAVING COUNT(gw.GameID) > 0
        )
        SELECT {_PLAYER.format(value='gc.WinCount')}
        FROM Players p
        JOIN GamesCount gc ON gc.PlayerID = p.PlayerID
        WHERE p.Active = ?
        ORDER BY gc.WinCount DESC, p.PlayerID
        {TOP}""", (True,))


async def player_poison_counters() -> list[tuple]:
    """MTG_Stats_Leaderboard_Player_Poison_Counters."""
    return await _rows(f"""
        WITH PoisonCounters AS (
            SELECT gd.PlayerID, SUM(gd.PoisonCounters) AS SumPoisonCounters
            FROM GameDetails gd
            GROUP BY gd.PlayerID
            HAVING SUM(gd.PoisonCounters) > 0
        )
        SELECT {_PLAYER.format(value='pc.SumPoisonCounters')}
        FROM Players p
        JOIN PoisonCounters pc ON pc.PlayerID = p.PlayerID
        WHERE p.Active = ?
        ORDER BY pc.SumPoisonCounters DESC, p.PlayerID
        {TOP}""", (True,))


async def player_win_rate() -> list[tuple]:
    """MTG_Stats_Leaderboard_Player_Win_Rate: (PlayerID, PlayerName, WinCount, GamesCount, WinRate,
    FavoriteCardName, FavoriteCardScryfallID)."""
    rows = await _rows(f"""
        WITH WinsCount AS (
            SELECT gw.PlayerID, COUNT(gw.GameID) AS WinCount
            FROM GameWinners gw
            GROUP BY gw.PlayerID
            HAVING COUNT(gw.GameID) > 0
        ),
        GamesCount AS (
            SELECT gd.PlayerID, COUNT(gd.GameID) AS GamesCount
            FROM GameDetails gd
            GROUP BY gd.PlayerID
            HAVING COUNT(gd.GameID) > 0
        )
        SELECT p.PlayerID, p.PlayerName, wc.WinCount, gc.GamesCount, p.FavoriteCardName, p.FavoriteCardScryfallID
        FROM Players p
        JOIN GamesCount gc ON gc.PlayerID = p.PlayerID
        JOIN WinsCount wc ON wc.PlayerID = p.PlayerID
        WHERE p.Active = ?
        ORDER BY CAST(wc.WinCount AS FLOAT) / gc.GamesCount DESC, p.PlayerID
        {TOP}""", (True,))
    return [(pid, name, wins, games, percent(wins, games) or percent(0, 1), card, scryfall)
            for pid, name, wins, games, card, scryfall in rows]


# ── Deck leaderboards: (DeckID, Name, value…) ───────────────────────────

async def deck_commander_damage(dealt: bool) -> list[tuple]:
    """MTG_Stats_Leaderboard_Deck_CommanderDamage_Dealt / _Received."""
    side = 'DealingDeckID' if dealt else 'DamagedDeckID'
    return await _rows(f"""
        WITH CommanderDamage AS (
            SELECT gds.{side} AS DeckID, SUM(gds.CommanderDamage) AS SumCommanderDamage
            FROM GameDamageStats gds
            GROUP BY gds.{side}
            HAVING SUM(gds.CommanderDamage) > 0
        )
        SELECT d.DeckID, d.Name, cd.SumCommanderDamage
        FROM Decks d
        JOIN CommanderDamage cd ON cd.DeckID = d.DeckID
        WHERE d.Active = 1
        ORDER BY cd.SumCommanderDamage DESC, d.DeckID
        {TOP}""")


async def deck_ending_life_total() -> list[tuple]:
    """MTG_Stats_Leaderboard_Deck_Ending_Life_Total."""
    return await _rows(f"""
        WITH LifeTotal AS (
            SELECT gtps.DeckID, MAX(gtps.LifeTotal) AS HighestLifeTotal
            FROM GameTurnPlayerStates gtps
            GROUP BY gtps.DeckID
            HAVING MAX(gtps.LifeTotal) >= 0
        )
        SELECT d.DeckID, d.Name, lt.HighestLifeTotal
        FROM Decks d
        JOIN LifeTotal lt ON lt.DeckID = d.DeckID
        WHERE d.Active = 1
        ORDER BY lt.HighestLifeTotal DESC, d.DeckID
        {TOP}""")


async def deck_games_played() -> list[tuple]:
    """MTG_Stats_Leaderboard_Deck_Games_Played."""
    return await _rows(f"""
        WITH GamesCount AS (
            SELECT gd.DeckID, COUNT(gd.GameID) AS GamesPlayed
            FROM GameDetails gd
            GROUP BY gd.DeckID
            HAVING COUNT(gd.GameID) > 0
        )
        SELECT d.DeckID, d.Name, gc.GamesPlayed
        FROM Decks d
        JOIN GamesCount gc ON gc.DeckID = d.DeckID
        WHERE d.Active = 1
        ORDER BY gc.GamesPlayed DESC, d.DeckID
        {TOP}""")


async def deck_most_wins() -> list[tuple]:
    """MTG_Stats_Leaderboard_Deck_Most_Wins."""
    return await _rows(f"""
        WITH GamesCount AS (
            SELECT gw.DeckID, COUNT(gw.GameID) AS WinCount
            FROM GameWinners gw
            GROUP BY gw.DeckID
            HAVING COUNT(gw.GameID) > 0
        )
        SELECT d.DeckID, d.Name, gc.WinCount
        FROM Decks d
        JOIN GamesCount gc ON gc.DeckID = d.DeckID
        WHERE d.Active = 1
        ORDER BY gc.WinCount DESC, d.DeckID
        {TOP}""")


async def deck_win_rate() -> list[tuple]:
    """MTG_Stats_Leaderboard_Deck_Win_Rate: (DeckID, Name, WinCount, GamesCount, WinRate), decks
    with more than one game."""
    rows = await _rows(f"""
        WITH WinsCount AS (
            SELECT gw.DeckID, COUNT(gw.GameID) AS WinCount
            FROM GameWinners gw
            GROUP BY gw.DeckID
            HAVING COUNT(gw.GameID) > 0
        ),
        GamesCount AS (
            SELECT gd.DeckID, COUNT(gd.GameID) AS GamesCount
            FROM GameDetails gd
            GROUP BY gd.DeckID
            HAVING COUNT(gd.GameID) > 0
        )
        SELECT d.DeckID, d.Name, wc.WinCount, gc.GamesCount
        FROM Decks d
        JOIN GamesCount gc ON gc.DeckID = d.DeckID
        JOIN WinsCount wc ON wc.DeckID = d.DeckID
        WHERE d.Active = 1
          AND gc.GamesCount > 1
        ORDER BY CAST(wc.WinCount AS FLOAT) / gc.GamesCount DESC, d.DeckID
        {TOP}""")
    return [(deck_id, name, wins, games, percent(wins, games) or percent(0, 1)) for deck_id, name, wins, games in rows]


# ── Player and deck stats ────────────────────────────────────────────

def _minutes(game_time: time | None, default: time | None) -> int | None:
    t = game_time if game_time is not None else default
    return None if t is None else t.hour * 60 + t.minute


async def _stats(entity: str, entity_id: int, previous_days: int) -> list[tuple]:
    """MTG_Stats_Report_Player_Stats / MTG_Stats_Report_Deck_Stats: one row of (WinCount,
    GamesCount, WinRate, TimePlayedMinutes), or none when the player or deck doesn't exist.
    Over a window (previous_days > 0) only games created in it count, and a game with no recorded
    time adds nothing; all time, such a game counts as an hour. Deck wins and games over all time
    count rows rather than distinct games, as the procedure did."""
    table, key = ('Players', 'PlayerID') if entity == 'player' else ('Decks', 'DeckID')
    exists = await _rows(f"SELECT {key} FROM {table} WHERE {key} = ?", (entity_id,))
    if not exists:
        return []
    window = previous_days and previous_days > 0
    # Only the windowed counts join Games (for CreateDate); all time counts every row, as before.
    games_join = " JOIN Games g ON g.GameID = {alias}.GameID" if window else ""
    since = f" AND g.CreateDate >= {db.ts_add('day', -int(previous_days))}" if window else ""
    distinct = 'DISTINCT ' if entity == 'player' or window else ''
    wins = await _rows(f"""
        SELECT COUNT({distinct}gw.GameID) FROM GameWinners gw{games_join.format(alias='gw')}
        WHERE gw.{key} = ?{since}""", (entity_id,))
    games = await _rows(f"""
        SELECT COUNT({distinct}gd.GameID) FROM GameDetails gd{games_join.format(alias='gd')}
        WHERE gd.{key} = ?{since}""", (entity_id,))
    times = await _rows(f"""
        SELECT g.GameTime FROM Games g
        WHERE g.GameID IN (SELECT gd.GameID FROM GameDetails gd WHERE gd.{key} = ?){since}""", (entity_id,))
    win_count, game_count = wins[0][0] or 0, games[0][0] or 0
    minutes = [m for (t,) in times if (m := _minutes(t, None if window else time(1, 0))) is not None]
    win_rate = (percent(win_count, game_count, 2) if win_count else None) or percent(0, 1, 2)
    return [(win_count, game_count, win_rate, sum(minutes))]


async def player_stats(player_id: int, previous_days: int = 0) -> list[tuple]:
    return await _stats('player', player_id, previous_days)


async def deck_stats(deck_id: int, previous_days: int = 0) -> list[tuple]:
    return await _stats('deck', deck_id, previous_days)


def _offset(page: int, page_size: int) -> int:
    return (page - 1) * page_size


async def player_most_played(player_id: int, page: int = 1, page_size: int = 50) -> list[tuple]:
    """MTG_Stats_Report_Player_Most_Played: the player's decks by games played, as (DeckID, Name,
    TotalCount, GamesWon, WinPercentage)."""
    rows = await _rows("""
        WITH GamesWon AS (
            SELECT gd.DeckID, COUNT(gw.GameID) AS GamesWon
            FROM GameDetails gd
            LEFT JOIN GameWinners gw ON gw.GameID = gd.GameID AND gw.DeckID = gd.DeckID AND gw.PlayerID = gd.PlayerID
            WHERE gd.PlayerID = ?
            GROUP BY gd.DeckID
        ),
        TotalGames AS (
            SELECT gd.DeckID, COUNT(gd.GameID) AS TotalCount
            FROM GameDetails gd
            WHERE gd.PlayerID = ?
            GROUP BY gd.DeckID
        )
        SELECT d.DeckID, d.Name, tg.TotalCount, gw.GamesWon
        FROM Decks d
        JOIN GamesWon gw ON gw.DeckID = d.DeckID
        JOIN TotalGames tg ON tg.DeckID = d.DeckID
        WHERE EXISTS (SELECT 1 FROM Players p WHERE p.PlayerID = ?)
        ORDER BY tg.TotalCount DESC, d.DeckID
        OFFSET ? ROWS FETCH NEXT ? ROWS ONLY""", (player_id, player_id, player_id, _offset(page, page_size), page_size))
    return [(deck_id, name, total, won, percent(won, total, 2)) for deck_id, name, total, won in rows]


async def deck_matchups(deck_id: int, page: int = 1, page_size: int = 50) -> list[tuple]:
    """MTG_Stats_Report_Deck_Matchups: the decks this deck has played against (teammates left
    out), by games together, as (DeckID, Name, TotalCount, GamesWon, WinPercentage)."""
    rows = await _rows("""
        WITH IncludedGames AS (
            SELECT gd.GameID, COUNT(gd.GameID) AS TotalCount, COALESCE(MAX(gd.Team), '') AS Team
            FROM GameDetails gd
            WHERE gd.DeckID = ?
            GROUP BY gd.GameID
        ),
        GamesWon AS (
            SELECT gw.GameID, COUNT(gw.GameID) AS GamesWon
            FROM GameWinners gw
            WHERE gw.DeckID = ?
            GROUP BY gw.GameID
        )
        SELECT d.DeckID, d.Name,
               SUM(COALESCE(ig.TotalCount, 0)) AS TotalCount,
               SUM(COALESCE(gw.GamesWon, 0)) AS GamesWon
        FROM GameDetails gd
        JOIN IncludedGames ig ON ig.GameID = gd.GameID
        JOIN Decks d ON d.DeckID = gd.DeckID
        LEFT JOIN GamesWon gw ON gw.GameID = gd.GameID
        WHERE d.DeckID <> ?
          AND NOT (ig.Team <> '' AND COALESCE(gd.Team, '') = ig.Team)
        GROUP BY d.DeckID, d.Name
        ORDER BY SUM(COALESCE(ig.TotalCount, 0)) DESC, d.DeckID
        OFFSET ? ROWS FETCH NEXT ? ROWS ONLY""", (deck_id, deck_id, deck_id, _offset(page, page_size), page_size))
    # SUM of counts is numeric on Postgres (int on SQL Server): back to int, so pages divide the same way.
    return [(d, name, int(total), int(won), percent(won, total, 2)) for d, name, total, won in rows]
