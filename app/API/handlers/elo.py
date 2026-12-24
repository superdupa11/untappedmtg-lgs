import asyncio
import API.handlers.sql_handler as sql
from collections import defaultdict


BASE_RATING = 1000.0
K_NEW = 40
K_ESTABLISHED = 20
NEW_PLAYER_THRESHOLD = 20
COMMANDER_FORMAT_ID = 1


def _expected(rating_a: float, rating_b: float) -> float:
    return 1.0 / (1.0 + 10 ** ((rating_b - rating_a) / 400.0))


def _k_factor(games_played: int) -> int:
    return K_NEW if games_played < NEW_PLAYER_THRESHOLD else K_ESTABLISHED


def _apply_pairwise(ratings: dict, games_played: dict, winner_id: int, loser_id: int):
    ra, rb = ratings[winner_id], ratings[loser_id]
    ea = _expected(ra, rb)
    eb = _expected(rb, ra)
    ka = _k_factor(games_played[winner_id])
    kb = _k_factor(games_played[loser_id])
    ratings[winner_id] += ka * (1.0 - ea)
    ratings[loser_id] += kb * (0.0 - eb)


async def calculate_elo(game_format_id: int = 1) -> list[dict]:
    game_rows, elim_rows, player_names = await asyncio.gather(
        sql.select(
            """
            SELECT g.GameID, g.GameCompleted, gd.PlayerID, gd.DeckID,
                CASE WHEN gw.DeckID IS NULL THEN 0 ELSE 1 END AS Won
            FROM Games g
            JOIN GameDetails gd ON gd.GameID = g.GameID
            LEFT JOIN GameWinners gw ON gw.GameID = gd.GameID AND gw.DeckID = gd.DeckID AND gw.PlayerID = gd.PlayerID
            WHERE g.GameFormatID = ?
                AND g.GameCompleted IS NOT NULL
                AND g.WinningDeckID IS NOT NULL
            ORDER BY g.GameCompleted ASC, g.GameID ASC, gd.ID ASC
            """,
            headers=['gameId', 'gameCompleted', 'playerId', 'deckId', 'won'], params=(game_format_id,)
        ),
        sql.select(
            """
            WITH FirstElimination AS (
                SELECT
                    gt.GameID,
                    gtps.DeckID AS VictimDeckID,
                    MIN(gt.TurnNumber) AS FirstEliminatedTurn
                FROM GameTurnPlayerStates gtps
                JOIN GameTurns gt ON gt.GamePlayerTurnID = gtps.GamePlayerTurnID
                WHERE gtps.IsEliminated = ?
                GROUP BY gt.GameID, gtps.DeckID
            )
            SELECT
                fe.GameID,
                active_turn.DeckID AS KillerDeckID,
                fe.VictimDeckID
            FROM FirstElimination fe
            JOIN GameTurns active_turn
                ON active_turn.GameID = fe.GameID
                AND active_turn.TurnNumber = fe.FirstEliminatedTurn
            JOIN Games g ON g.GameID = fe.GameID
            WHERE g.GameFormatID = ?
                AND g.GameCompleted IS NOT NULL
                AND active_turn.DeckID <> fe.VictimDeckID
            ORDER BY fe.GameID, fe.FirstEliminatedTurn, fe.VictimDeckID, active_turn.GamePlayerTurnID
            """,
            headers=['gameId', 'killerDeckId', 'victimDeckId'], params=(True, game_format_id)
        ),
        sql.select(
            "SELECT PlayerID, PlayerName FROM Players ORDER BY PlayerID",
            headers=['playerId', 'playerName']
        ),
    )

    # Group game rows by game ID, preserving chronological order
    games: dict[int, list[dict]] = {}
    for row in game_rows:
        games.setdefault(row['gameId'], []).append(row)

    # Group eliminations by game ID
    eliminations: dict[int, list[dict]] = defaultdict(list)
    for row in elim_rows:
        eliminations[row['gameId']].append(row)

    name_map = {p['playerId']: p['playerName'] for p in player_names}
    ratings: dict[int, float] = defaultdict(lambda: BASE_RATING)
    games_played: dict[int, int] = defaultdict(int)

    for game_id, players in games.items():
        deck_to_player = {p['deckId']: p['playerId'] for p in players}
        # The winning deck, plus its teammates in a team game (the GameWinners view).
        winner_ids = {p['playerId'] for p in players if p['won']}

        if not winner_ids:
            continue

        player_ids = [p['playerId'] for p in players]

        # Initialize ratings for any new players before any calculation this game
        for pid in player_ids:
            _ = ratings[pid]

        # Each winner beats every player who didn't win (pairwise)
        for winner_id in winner_ids:
            for pid in player_ids:
                if pid not in winner_ids:
                    _apply_pairwise(ratings, games_played, winner_id, pid)

        # Elimination credit: non-winner killers get pairwise credit vs their victims.
        # Winners' kills are already covered by the win-vs-all loop above.
        for elim in eliminations.get(game_id, []):
            killer_pid = deck_to_player.get(elim['killerDeckId'])
            victim_pid = deck_to_player.get(elim['victimDeckId'])
            if killer_pid is None or victim_pid is None:
                continue
            if killer_pid in winner_ids:
                continue
            _apply_pairwise(ratings, games_played, killer_pid, victim_pid)

        for pid in player_ids:
            games_played[pid] += 1

    return sorted(
        [
            {
                'playerId': pid,
                'playerName': name_map.get(pid, f'Player {pid}'),
                'elo': round(ratings[pid]),
                'gamesPlayed': games_played[pid],
            }
            for pid in ratings
        ],
        key=lambda x: x['elo'],
        reverse=True
    )


async def recalculate_and_persist_elo() -> list[dict]:
    """Players.ELO is the player's Commander rating, so only Commander games are ever saved to it
    (Tududi 133)."""
    results = await calculate_elo(COMMANDER_FORMAT_ID)
    eligible = [p for p in results if p['gamesPlayed'] >= NEW_PLAYER_THRESHOLD]
    await asyncio.gather(*[
        sql.execute_ok("UPDATE Players SET ELO = ? WHERE PlayerID = ?", (int(player['elo']), player['playerId']))
        for player in eligible
    ])
    return results
