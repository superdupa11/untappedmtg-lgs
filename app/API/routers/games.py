import asyncio
from datetime import timedelta
from fastapi import APIRouter, BackgroundTasks, Depends, Query
from fastapi.exceptions import HTTPException
from API.handlers.logs import Logging
import API.handlers.db as db
import API.handlers.sql_handler as sql
import API.handlers.repo.games as games_repo
from API.classes.c_game import CorrectionKey, Game, GameDetails, claim_game_seat, correction_key, is_from_recorder, refuse_if_finished, seat_position
from API.classes.c_auth import get_current_active_user, require_access, UserDB
from API.classes.c_player import compose_display_name
from API.routers.decks import commander_art_url
from API.models.game_model import GamePatch, GameCreate, GamePlayerAdd, GameImport
from API.classes.c_game_turn import PostGameTurn


logger = Logging()
router = APIRouter(prefix="/api/games", tags=['Games'], dependencies=[Depends(get_current_active_user)])


def mark_winners(players: list[dict], winning_deck_id: int | None) -> None:
    """Sets `won` on each of a game's player rows: the winning deck, plus every deck on its team
    in a team game. Same rule as the GameWinners view the stats count from."""
    winner_team = next((p.get('team') for p in players if p.get('deckId') == winning_deck_id), None)
    for p in players:
        p['won'] = winning_deck_id is not None and (
            p.get('deckId') == winning_deck_id or (bool(winner_team) and p.get('team') == winner_team))


@router.get("")
async def games_list(page: int = 1, page_size: int = 50, search: str = "", completed: bool = None,
                     player_id: list[int] = Query(default=[]), date_days: int = None, outcome: str = None,
                     game_format_id: int = None, deck_id: list[int] = Query(default=[])):
    logger.info("/games")
    page = page - 1
    # This function is also called directly as a plain Python coroutine (not over HTTP) by
    # Web/routers/home.py — in that path FastAPI never runs, so a `Query(default=[])`
    # parameter falls back to the literal Query sentinel object (truthy, not iterable)
    # instead of an actual empty list. Normalize explicitly rather than relying on the
    # declared default.
    if not isinstance(player_id, list):
        player_id = []
    if not isinstance(deck_id, list):
        deck_id = []
    try:
        filters = []
        params = []
        if search:
            filters.append("""g.GameID IN (
                SELECT gd.GameID FROM GameDetails gd
                JOIN Decks d ON d.DeckID = gd.DeckID
                JOIN Players p ON p.PlayerID = gd.PlayerID
                WHERE p.PlayerName LIKE ? OR d.Name LIKE ?
            )""")
            like = f"%{search}%"
            params.extend([like, like])
        # player_id/deck_id are multi-select (chip picker on the Web UI) — ANY selected
        # value matches (OR semantics), mirroring untappedmtg-central's list_games().
        if player_id:
            placeholders = ",".join("?" for _ in player_id)
            filters.append(f"g.GameID IN (SELECT gd.GameID FROM GameDetails gd WHERE gd.PlayerID IN ({placeholders}))")
            params.extend(player_id)
        if deck_id:
            placeholders = ",".join("?" for _ in deck_id)
            filters.append(f"g.GameID IN (SELECT gd.GameID FROM GameDetails gd WHERE gd.DeckID IN ({placeholders}))")
            params.extend(deck_id)
        if completed is True:
            filters.append("(g.WinningDeckID IS NOT NULL OR g.GameCompleted IS NOT NULL)")
        elif completed is False:
            filters.append("(g.WinningDeckID IS NULL AND g.GameCompleted IS NULL)")
        if date_days:
            filters.append(f"g.CreateDate >= {db.ts_add('day', -int(date_days))}")
        # Wins come from GameWinners, so a team win counts for every deck on the winning team.
        if outcome == "win":
            if deck_id:
                placeholders = ",".join("?" for _ in deck_id)
                filters.append(f"g.GameID IN (SELECT gw.GameID FROM GameWinners gw WHERE gw.DeckID IN ({placeholders}))")
                params.extend(deck_id)
            elif player_id:
                placeholders = ",".join("?" for _ in player_id)
                filters.append(f"g.GameID IN (SELECT gw.GameID FROM GameWinners gw WHERE gw.PlayerID IN ({placeholders}))")
                params.extend(player_id)
            else:
                filters.append("g.WinningDeckID IS NOT NULL")
        elif outcome == "loss":
            if deck_id:
                placeholders = ",".join("?" for _ in deck_id)
                filters.append(f"g.WinningDeckID IS NOT NULL AND g.GameID NOT IN (SELECT gw.GameID FROM GameWinners gw WHERE gw.DeckID IN ({placeholders}))")
                params.extend(deck_id)
            elif player_id:
                placeholders = ",".join("?" for _ in player_id)
                filters.append(f"g.WinningDeckID IS NOT NULL AND g.GameID NOT IN (SELECT gw.GameID FROM GameWinners gw WHERE gw.PlayerID IN ({placeholders}))")
                params.extend(player_id)
            else:
                filters.append("g.WinningDeckID IS NOT NULL")
        if game_format_id:
            filters.append("g.GameFormatID = ?")
            params.append(game_format_id)
        where = ("\n            WHERE " + "\n            AND ".join(filters)) if filters else ""
        sql_query = f"""
            SELECT g.GameID, gf.GameFormatID, gf.GameFormatName, RTRIM(gf.GameFormatCode), g.WinningDeckID, g.CreateDate, g.GameTime, g.GameCompleted
            FROM Games g
            JOIN GameFormats gf ON gf.GameFormatID = g.GameFormatID{where}
            ORDER BY g.CreateDate DESC, g.GameID DESC"""
        if page_size > 0:
            sql_query += '\nOFFSET ? ROWS FETCH NEXT ? ROWS ONLY'
            params.extend([page_size * page, page_size])
        games: list[dict] = await sql.select(
            sql_query,
            headers=['gameId', 'gameFormatId', 'gameFormatName', 'gameFormatCode', 'winningDeckId', 'createDate', 'gameTime', 'gameCompleted'],
            params=tuple(params) if params else None)

        if not games:
            return {"count": 0, "games": []}

        for game in games:
            game['createDate'] = game['createDate'].strftime('%m-%d-%Y') if game['createDate'] else None
            if game.get('gameTime') is not None:
                try:
                    split = str(game['gameTime']).split(':')
                    game['gameTime'] = f"{split[0]}h {split[1]}m"
                except (TypeError, ValueError):
                    pass

        game_ids = [g['gameId'] for g in games]
        detail_query = f"""
            SELECT gd.ID, gd.GameID, gd.PlayerID, p.PlayerName, gd.DeckID, d.Name, gd.TurnOrder, gd.PoisonCounters, gd.LifeTotal, em.EliminationMethod, sc.CardName, p.RealName, u.Username, ci.IdentityCode, gd.Team
            FROM GameDetails gd
            JOIN Decks d ON d.DeckID = gd.DeckID
            JOIN Players p ON p.PlayerID = gd.PlayerID
            LEFT JOIN ColorIdentities ci ON ci.IdentityID = d.ColorIdentityID
            LEFT JOIN APIUsers u ON u.PlayerID = p.PlayerID
            LEFT JOIN EliminationMethods em ON em.EliminationMethodID = gd.EliminationMethodID
            LEFT JOIN EliminationMethodCards emc ON emc.EliminationMethodCardID = gd.EliminationMethodCardID
            LEFT JOIN ScryfallCards sc ON sc.ScryfallOracleID = emc.ScryfallOracleID
            WHERE gd.GameID IN ({','.join('?' for _ in game_ids)})
            ORDER BY gd.TurnOrder, p.PlayerName, d.Name, gd.ID"""
        game_details: list[dict] = await sql.select(
            detail_query,
            headers=['gameDetailId', 'gameId', 'playerId', 'playerName', 'deckId', 'deckName', 'turnOrder', 'poisonCounters', 'lifeTotal', 'eliminationMethod', 'eliminationCardName', 'realName', 'username', 'identityCode', 'team'],
            params=tuple(game_ids))

        detail_by_game: dict[int, list] = {}
        for gd in game_details:
            detail_by_game.setdefault(gd['gameId'], []).append({
                'gameDetailId': gd['gameDetailId'],
                'playerId': gd['playerId'],
                'playerName': gd['playerName'],
                'displayName': compose_display_name(gd['realName'], gd['username'], gd['playerName']),
                'deckId': gd['deckId'],
                'deckName': gd['deckName'],
                'turnOrder': gd['turnOrder'],
                'poisonCounters': gd['poisonCounters'],
                'lifeTotal': gd['lifeTotal'],
                'eliminationMethod': gd['eliminationMethod'],
                'eliminationCardName': gd['eliminationCardName'],
                # Same key as game_by_id's seats: drives the battle card's identity ring and seat chips.
                'commanderColors': list(gd['identityCode']) if gd['identityCode'] else [],
                'team': gd['team'],
            })

        for game in games:
            players = detail_by_game.get(game['gameId'], [])
            mark_winners(players, game['winningDeckId'])
            game['players'] = sorted(players, key=lambda p: (p.get('turnOrder') is None, p.get('turnOrder') or 0))

    except Exception as exc:
        raise HTTPException(400, f"/games - {exc}")
    return {"count": len(games), "games": games}


@router.get("/count")
async def games_count(search: str = "", completed: bool = None,
                      player_id: list[int] = Query(default=[]), date_days: int = None, outcome: str = None,
                      game_format_id: int = None, deck_id: list[int] = Query(default=[])):
    logger.info("/games/count")
    # See matching comment in games_list() above — normalize for the direct-call path.
    if not isinstance(player_id, list):
        player_id = []
    if not isinstance(deck_id, list):
        deck_id = []
    try:
        filters = []
        params = []
        if search:
            filters.append("""g.GameID IN (
                SELECT gd.GameID FROM GameDetails gd
                JOIN Decks d ON d.DeckID = gd.DeckID
                JOIN Players p ON p.PlayerID = gd.PlayerID
                WHERE p.PlayerName LIKE ? OR d.Name LIKE ?
            )""")
            like = f"%{search}%"
            params.extend([like, like])
        if player_id:
            placeholders = ",".join("?" for _ in player_id)
            filters.append(f"g.GameID IN (SELECT gd.GameID FROM GameDetails gd WHERE gd.PlayerID IN ({placeholders}))")
            params.extend(player_id)
        if deck_id:
            placeholders = ",".join("?" for _ in deck_id)
            filters.append(f"g.GameID IN (SELECT gd.GameID FROM GameDetails gd WHERE gd.DeckID IN ({placeholders}))")
            params.extend(deck_id)
        if completed is True:
            filters.append("(g.WinningDeckID IS NOT NULL OR g.GameCompleted IS NOT NULL)")
        elif completed is False:
            filters.append("(g.WinningDeckID IS NULL AND g.GameCompleted IS NULL)")
        if date_days:
            filters.append(f"g.CreateDate >= {db.ts_add('day', -int(date_days))}")
        # Wins come from GameWinners, so a team win counts for every deck on the winning team.
        if outcome == "win":
            if deck_id:
                placeholders = ",".join("?" for _ in deck_id)
                filters.append(f"g.GameID IN (SELECT gw.GameID FROM GameWinners gw WHERE gw.DeckID IN ({placeholders}))")
                params.extend(deck_id)
            elif player_id:
                placeholders = ",".join("?" for _ in player_id)
                filters.append(f"g.GameID IN (SELECT gw.GameID FROM GameWinners gw WHERE gw.PlayerID IN ({placeholders}))")
                params.extend(player_id)
            else:
                filters.append("g.WinningDeckID IS NOT NULL")
        elif outcome == "loss":
            if deck_id:
                placeholders = ",".join("?" for _ in deck_id)
                filters.append(f"g.WinningDeckID IS NOT NULL AND g.GameID NOT IN (SELECT gw.GameID FROM GameWinners gw WHERE gw.DeckID IN ({placeholders}))")
                params.extend(deck_id)
            elif player_id:
                placeholders = ",".join("?" for _ in player_id)
                filters.append(f"g.WinningDeckID IS NOT NULL AND g.GameID NOT IN (SELECT gw.GameID FROM GameWinners gw WHERE gw.PlayerID IN ({placeholders}))")
                params.extend(player_id)
            else:
                filters.append("g.WinningDeckID IS NOT NULL")
        if game_format_id:
            filters.append("g.GameFormatID = ?")
            params.append(game_format_id)
        where = ("\n            WHERE " + "\n            AND ".join(filters)) if filters else ""
        sql_query = f"""
            SELECT COUNT(g.GameID)
            FROM Games g{where}"""
        result = await sql.select(sql_query, headers=['count'], params=tuple(params) if params else None)
        return result[0] if result else {"count": 0}
    except Exception as exc:
        raise HTTPException(400, f"/games/count - {exc}")


@router.post("")
async def create_game(body: GameCreate, background_tasks: BackgroundTasks):
    """Starts a game, or saves one that's finished already when it comes with a winner. Only one that's
    still to be played comes with a correctionKey."""
    game_time_str = f"{body.game_time // 60:02d}:{body.game_time % 60:02d}" if body.game_time else None
    game = Game(players=body.players, game_format_id=body.game_format_id, winning_deck_id=body.winning_deck_id, game_time=game_time_str)
    try:
        await game.data_validation_checks()
        if await game.create_game():
            if game.players:
                await game.create_game_details()
                await game.create_game_damage_stats()
            created = {"gameId": game.game_id, "gameDetails": game.game_details, "message": f"GameID={game.game_id} successfully created!"}
            if body.winning_deck_id is None:
                return {**created, "correctionKey": correction_key(game.game_id)}
            from API.handlers.background_tasks import tournament_game_changed
            background_tasks.add_task(tournament_game_changed, game.game_id)
            return created
    except Exception as exc:
        raise HTTPException(400, f"{exc}")


@router.post("/import")
async def import_game(body: GameImport, background_tasks: BackgroundTasks):
    """Uploads a complete game played offline on a device (details, turns, winner) in one call.
    game_uuid is generated on the device, so a retried upload returns the existing game
    instead of creating a duplicate. That answer has no correctionKey, since a game's UUID isn't
    secret."""
    logger.info(f"POST /games/import - GameUUID={body.game_uuid} GameFormatID={body.game_format_id} Turns={len(body.turns)}")
    existing = await sql.select("SELECT GameID FROM Games WHERE GameUUID = ? ORDER BY GameID OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY",
                                headers=['gameId'], params=(body.game_uuid,))
    if existing:
        return {"gameId": existing[0]['gameId'], "duplicate": True, "message": f"GameUUID={body.game_uuid} already imported"}

    game = Game(players=body.players, game_format_id=body.game_format_id, winning_deck_id=body.winning_deck_id,
                game_time=body.game_time, game_uuid=body.game_uuid)
    try:
        await game.data_validation_checks()
        await game.create_game()
    except Exception as exc:
        raise HTTPException(400, f"{exc}")

    try:
        await game.create_game_details()
        await game.create_game_damage_stats()
        for t in body.turns:
            turn = PostGameTurn(game_id=game.game_id, deck_id=t.deck_id, turn_number=t.turn_number,
                                game_turn_time=t.game_turn_time, player_states=t.player_states,
                                damage_events=t.damage_events)
            turn_id = await turn.create_turn()
            if not turn_id:
                raise SystemError(f"Failed to insert turn {t.turn_number}")
            await turn.create_player_states(turn_id)
            await turn.create_damage_events(turn_id)

        # Backdate to when the game was actually played rather than when it was uploaded.
        played_at = body.played_at.astimezone().replace(tzinfo=None) if body.played_at.tzinfo else body.played_at
        completed_at = played_at
        if body.game_time:
            h, m, s = (int(float(x)) for x in (["0"] * 3 + body.game_time.split(':'))[-3:])
            completed_at = played_at + timedelta(hours=h, minutes=m, seconds=s)
        if not await games_repo.set_game_dates(game.game_id, played_at.replace(microsecond=0),
                                               completed_at.replace(microsecond=0), 'MTG-IMPORT-API'):
            raise SystemError("Failed to set game dates")
    except Exception as exc:
        logger.error(f"POST /games/import - rolling back GameID={game.game_id}: {exc}")
        await games_repo.delete_game(game.game_id, 'MTG-IMPORT-API', 'Import rollback')
        raise HTTPException(400, f"Import failed: {exc}")

    from API.handlers.background_tasks import update_player_elo, sync_damage_stats, record_leaderboard_snapshots, tournament_game_changed
    background_tasks.add_task(update_player_elo, body.game_format_id)
    background_tasks.add_task(sync_damage_stats, game.game_id)
    background_tasks.add_task(record_leaderboard_snapshots, game.game_id)
    background_tasks.add_task(tournament_game_changed, game.game_id)
    return {"gameId": game.game_id, "duplicate": False, "message": f"GameID={game.game_id} imported",
            "correctionKey": correction_key(game.game_id)}


@router.delete("/unfinished", dependencies=[Depends(require_access("games", "edit"))])
async def delete_unfinished_games(days_old: int = Query(default=7, ge=1, description="Delete unfinished games older than this many days")):
    logger.info(f"DELETE /games/unfinished - days_old={days_old}")
    try:
        sql_query = f"""
            SELECT g.GameID
            FROM Games g
            WHERE g.WinningDeckID IS NULL
              AND g.GameCompleted IS NULL
              AND g.CreateDate < {db.ts_add('day', -int(days_old))}
            ORDER BY g.GameID"""
        games = await sql.select(sql_query, headers=['gameId'])
        if not games:
            return {"deleted": 0, "message": f"No unfinished games older than {days_old} day(s) found."}
        deleted_ids = []
        for game in games:
            game_id = game['gameId']
            if await games_repo.delete_game(game_id, 'MTG-CLEANUP-API', 'Unfinished cleanup'):
                deleted_ids.append(game_id)
        return {"deleted": len(deleted_ids), "deletedGameIds": deleted_ids, "message": f"Deleted {len(deleted_ids)} unfinished game(s) older than {days_old} day(s)."}
    except Exception as exc:
        raise HTTPException(400, f"/games/unfinished - {exc}")


@router.post("/elo/recalculate", dependencies=[Depends(require_access("games", "edit"))])
async def recalculate_elo(player_id: int):
    logger.info(f"POST /games/elo/recalculate - PlayerID={player_id}")
    from API.handlers.elo import recalculate_and_persist_elo, NEW_PLAYER_THRESHOLD
    results = await recalculate_and_persist_elo()
    player = next((r for r in results if r['playerId'] == player_id), None)
    if player is None:
        raise HTTPException(404, f"PlayerID={player_id} has no completed games to calculate ELO from")
    if player['gamesPlayed'] < NEW_PLAYER_THRESHOLD:
        return {
            "message": f"PlayerID={player_id} has only played {player['gamesPlayed']} game(s). "
                       f"ELO is not set until {NEW_PLAYER_THRESHOLD} games have been completed.",
            "gamesPlayed": player['gamesPlayed'],
            "gamesRequired": NEW_PLAYER_THRESHOLD,
        }
    return player


@router.get("/{game_id}")
async def game_by_id(game_id: int):
    game_query = """
        SELECT g.GameID, gf.GameFormatID, gf.GameFormatName, gf.StartingLife, gf.MaxCommanderDamage, gf.MaxPoisonCounters, g.WinningDeckID, g.GameTime,
               g.CreateDate, g.GameCompleted
        FROM Games g
        JOIN GameFormats gf ON gf.GameFormatID = g.GameFormatID
        WHERE g.GameID = ?"""

    players_query = """
        SELECT gd.Id, d.DeckID, d.Description, d.Name, p.PlayerID, p.PlayerName, d.ArchidektID,
               gd.TurnOrder, gd.PoisonCounters, gd.LifeTotal, gd.Team,
               gd.EliminationMethodID, em.EliminationMethod, sc.CardName, ci.IdentityCode,
               d.Commander2Name, d.Commander2ImageURL, p.RealName, u.Username, d.CommanderArtist, d.CommanderSetCode,
               d.CommanderImageURL, d.CommanderImageScryfallID, d.Commander2ImageScryfallID,
               d.Commander2Artist, d.Commander2SetCode
        FROM GameDetails gd
        JOIN Decks d ON d.DeckID = gd.DeckID
        JOIN Players p ON p.PlayerID = gd.PlayerID
        LEFT JOIN APIUsers u ON u.PlayerID = p.PlayerID
        LEFT JOIN EliminationMethods em ON em.EliminationMethodID = gd.EliminationMethodID
        LEFT JOIN EliminationMethodCards emc ON emc.EliminationMethodCardID = gd.EliminationMethodCardID
        LEFT JOIN ScryfallCards sc ON sc.ScryfallOracleID = emc.ScryfallOracleID
        LEFT JOIN ColorIdentities ci ON ci.IdentityID = d.ColorIdentityID
        WHERE gd.GameID = ?
        ORDER BY gd.TurnOrder, p.PlayerName, d.Name, gd.ID"""

    damage_query = """
        SELECT ds.DealingDeckID, ds.DamagedDeckID, ds.CommanderDamage, ds.CombatDamage, ds.PoisonDamage
        FROM GameDamageStats ds
        WHERE ds.GameID = ?
        ORDER BY ds.DealingDeckID, ds.DamagedDeckID"""

    game_result, players, damage_rows = await asyncio.gather(
        sql.select(game_query, headers=['gameId', 'gameFormatId', 'gameFormatName', 'startingLife', 'maxCommanderDamage', 'maxPoisonCounters', 'winningDeckId', 'gameTime', 'createDate', 'gameCompleted'],
                   params=(game_id,)),
        sql.select(players_query, headers=['gameDetailId', 'deckId', 'description', 'deckName', 'playerId', 'playerName', 'archideckId', 'turnOrder', 'poisonCounters', 'lifeTotal', 'team', 'eliminationMethodId', 'eliminationMethod', 'eliminationCardName', 'identityCode', 'commander2Name', 'commander2ImageUrl', 'realName', 'username', 'commanderArtist', 'commanderSetCode',
                                   'commanderImageUrl', 'commanderImageScryfallId', 'commander2ImageScryfallId',
                                   'commander2Artist', 'commander2SetCode'], params=(game_id,)),
        sql.select(damage_query, headers=['dealingDeckId', 'damagedDeckId', 'commanderDamage', 'combatDamage', 'poisonDamage'], params=(game_id,)),
    )

    if not game_result:
        raise HTTPException(404, f'/games/game_id - GameID={game_id} Not Found')

    game_dict = game_result[0]
    game_dict['createDate'] = game_dict['createDate'].strftime('%m-%d-%Y') if game_dict['createDate'] else None

    # Build per-deck lookups from the raw pair rows. damageDealt/damageTaken/biggestHit
    # are combined across all damage types; commanderDamage/combatDamage/poisonDamage stay
    # split out per-type for their respective matrices.
    dealt_by_deck: dict[int, list] = {}
    commander_by_deck: dict[int, list] = {}
    combat_by_deck: dict[int, list] = {}
    poison_by_deck: dict[int, list] = {}
    taken_by_deck: dict[int, int] = {}
    life_taken_by_deck: dict[int, int] = {}
    for row in damage_rows:
        dealing = row['dealingDeckId']
        damaged = row['damagedDeckId']
        cmd = row['commanderDamage'] or 0
        combat = row['combatDamage'] or 0
        poison = row['poisonDamage'] or 0
        dealt_by_deck.setdefault(dealing, []).append({'targetDeckId': damaged, 'damage': cmd + combat + poison})
        commander_by_deck.setdefault(dealing, []).append({'targetDeckId': damaged, 'damage': cmd})
        combat_by_deck.setdefault(dealing, []).append({'targetDeckId': damaged, 'damage': combat})
        poison_by_deck.setdefault(dealing, []).append({'targetDeckId': damaged, 'damage': poison})
        taken_by_deck[damaged] = taken_by_deck.get(damaged, 0) + cmd + combat + poison
        # Poison counters don't reduce life total, so they're excluded here -
        # this is the portion of damage taken that actually shows up in lifeTotal.
        life_taken_by_deck[damaged] = life_taken_by_deck.get(damaged, 0) + cmd + combat

    mark_winners(players, game_dict['winningDeckId'])
    details = []
    for p in sorted(players, key=lambda x: (x.get('turnOrder') is None, x.get('turnOrder') or 0)):
        deck_id = p['deckId']
        pairs = dealt_by_deck.get(deck_id, [])
        identity = p.get('identityCode')
        details.append({
            'gameDetailId': p['gameDetailId'],
            'deck': {
                'deckId': deck_id,
                'description': p['description'],
                'deckName': p['deckName'],
                'archidektId': p['archideckId'],
                'commanderColors': list(identity) if identity else [],
                'commander2Name': p['commander2Name'] if p['commander2ImageUrl'] else None,
                'hasCommander2': bool(p['commander2ImageUrl']),
                'commanderArtist': p['commanderArtist'],
                'commanderSetCode': p['commanderSetCode'],
                'commander2Artist': p['commander2Artist'],
                'commander2SetCode': p['commander2SetCode'],
                'commanderArtUrl': commander_art_url(p['commanderImageScryfallId'], p['commanderImageUrl']),
                'commander2ArtUrl': commander_art_url(p['commander2ImageScryfallId'], p['commander2ImageUrl']),
            },
            'player': {
                'playerId': p['playerId'],
                'playerName': p['playerName'],
                'displayName': compose_display_name(p['realName'], p['username'], p['playerName']),
            },
            'game': {
                'turnOrder': p['turnOrder'],
                'poisonCounters': p['poisonCounters'],
                'lifeTotal': p['lifeTotal'],
                'team': p['team'],
                'won': p['won'],
                'eliminationMethodId': p['eliminationMethodId'],
                'eliminationMethod': p['eliminationMethod'],
                'eliminationCardName': p['eliminationCardName'],
                'damageDealt': sum(r['damage'] for r in pairs),
                'biggestHit': max((r['damage'] for r in pairs), default=0),
                'damageTaken': taken_by_deck.get(deck_id, 0),
                'lifeDamageTaken': life_taken_by_deck.get(deck_id, 0),
                'commanderDamage': commander_by_deck.get(deck_id, []),
                'combatDamage': combat_by_deck.get(deck_id, []),
                'poisonDamage': poison_by_deck.get(deck_id, []),
            },
        })

    game_dict['gameDetails'] = details
    return game_dict


@router.delete("/{game_id}")
async def delete_game(game_id: int, background_tasks: BackgroundTasks, admin: UserDB = Depends(require_access("games", "edit"))):
    logger.info(f"DELETE /games/{game_id}")
    try:
        game = await sql.select("SELECT g.GameID FROM Games g WHERE g.GameID = ?", headers=['GameID'], params=(game_id,))
        if len(game) == 0:
            raise HTTPException(404, f'/games/game_id - GameID={game_id} Not Found')
        from API.handlers.tournaments import tournament_for_game
        tournament_id = await tournament_for_game(game_id)
        if await games_repo.delete_game(game_id, admin.username, 'Admin delete'):
            if tournament_id is not None:
                from API.handlers.background_tasks import recompute_tournament
                background_tasks.add_task(recompute_tournament, tournament_id)
            return {"result": f"GameID={game_id} deleted successfully!"}
        raise HTTPException(500, f"Unable to delete GameID={game_id}")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, f"/games/{game_id} - {exc}")


@router.patch("/{game_id}")
async def patch_game_record(game_id: int, update_game: GamePatch, background_tasks: BackgroundTasks,
                            current_user: UserDB = Depends(get_current_active_user), key: CorrectionKey = None):
    """Finishes a game (the tablet's last call), or changes one: any signed-in account while it's
    being played, and only a role that edits games or the device that recorded it once it has a
    result."""
    update_dict = {k: v for k, v in update_game.model_dump().items() if v is not None}
    logger.info(f"PATCH /games/{game_id} - UpdateDict={update_dict}")
    # GameTime has a header now: without one, every later column was named after the one before
    # it, so 'GameFormatId' held the winning deck's ID and a finished game recalculated ELO for the
    # wrong format.
    games = await sql.select("""
        SELECT g.GameID, g.GameNotes, g.GameTime, g.WinningDeckId, g.GameFormatId
        FROM Games g
        WHERE g.GameID = ?""", headers=['GameID', 'GameNotes', 'GameTime', 'WinningDeckId', 'GameFormatId'], params=(game_id,))
    if len(games) == 0:
        raise HTTPException(404, f"GameID={game_id} Not Found", headers=None)
    # A tablet that never heard back sends the same result again (with a longer game time). It gets
    # its answer, and nothing changes. With the game's key it's changed: it may have been played on.
    resent = (update_dict.get('gameCompleted') and update_dict.get('winningDeckId') == games[0]['WinningDeckId']
              and update_dict.get('gameFormatID', games[0]['GameFormatId']) == games[0]['GameFormatId']
              and 'gameNotes' not in update_dict)
    if (resent and not current_user.can("games", "edit") and not is_from_recorder(game_id, key)
            and await games_repo.is_finished(game_id)):
        return {"results": f"GameID={game_id} was already finished with this result", "reference": games, "updates": {}}
    await refuse_if_finished(game_id, current_user, key)
    if 'gameFormatID' in update_dict:
        formats = await sql.select("""
            SELECT gf.GameFormatID
            FROM GameFormats gf
            WHERE gf.GameFormatID = ?""",
            headers=['gameFormatId'], params=(update_dict['gameFormatID'],))
        if not formats:
            raise HTTPException(404, f"GameFormatID={update_dict['gameFormatID']} Not Found")
    if 'winningDeckId' in update_dict:
        game_details = await sql.select("""
            SELECT DISTINCT gd.GameID, gd.DeckID
            FROM GameDetails gd
            WHERE gd.GameID = ?
            ORDER BY gd.DeckID""",
            headers=['gameId', 'deckId'], params=(game_id,))
        decks_ids = [detail['deckId'] for detail in game_details]
        from API.handlers.background_tasks import send_ntfy_notification
        background_tasks.add_task(send_ntfy_notification, f"GameID={game_id} successfully finished!")
        if decks_ids and update_dict['winningDeckId'] not in decks_ids:
            raise HTTPException(404, f"WinningDeckID={update_dict['winningDeckId']} is not one of the decks recorded for GameID={game_id} | RecordedDeckIds={decks_ids}")

    game = Game()
    if await game.patch_game(game_id, update_dict):
        if 'gameCompleted' in update_dict or 'winningDeckId' in update_dict:
            from API.handlers.background_tasks import update_player_elo, sync_damage_stats, record_leaderboard_snapshots, tournament_game_changed
            game_format_id = games[0].get('GameFormatId') or 1
            background_tasks.add_task(update_player_elo, game_format_id)
            background_tasks.add_task(sync_damage_stats, game_id)
            background_tasks.add_task(record_leaderboard_snapshots, game_id)
            background_tasks.add_task(tournament_game_changed, game_id)
        return {"results": f"GameID={game_id} updated successfully", "reference": games, "updates": update_dict}


@router.post("/{game_id}/players")
async def register_game_player(game_id: int, body: GamePlayerAdd, current_user: UserDB = Depends(get_current_active_user),
                               key: CorrectionKey = None):
    """Gives a seat on the tablet its GameDetails row, or hands back the row it already has.
    With position_id, only that seat's own row is reused (claim_game_seat). Without it (tablet
    builds from before seats were keyed), a row in the game with the requested deck is reused. That
    can't tell a resent request from a second seat that starts on the same deck, which is how games
    9967 and 9968 each lost a seat (Tududi 175)."""
    position_id = seat_position(body.position_id)
    logger.info(f"POST /games/{game_id}/players - PlayerID={body.player_id}, DeckID={body.deck_id}, PositionID={position_id}")
    game = await sql.select(
        "SELECT g.GameID FROM Games g WHERE g.GameID = ?",
        headers=['gameId'], params=(game_id,)
    )
    if not game:
        raise HTTPException(404, f"GameID={game_id} Not Found")
    await refuse_if_finished(game_id, current_user, key)
    if position_id is not None:
        detail_id = await claim_game_seat(game_id, position_id, body.player_id, body.deck_id,
                                          turn_order=body.turn_order, team=body.team)
        if detail_id is None:
            raise HTTPException(500, f"Failed to register PlayerID={body.player_id} for GameID={game_id}")
        return {"gameDetailId": detail_id}
    # Rows with a position belong to a keyed seat, so a keyless request never takes one over.
    existing = await sql.select(
        "SELECT ID FROM GameDetails WHERE GameID = ? AND DeckID = ? AND PositionID IS NULL ORDER BY ID",
        headers=['id'], params=(game_id, body.deck_id)
    )
    if existing:
        detail_id = existing[0]['id']
        if not await games_repo.patch_game_details(detail_id, {'deckId': body.deck_id, 'team': body.team}):
            raise HTTPException(500, "Failed to update player deck for game")
        return {"gameDetailId": detail_id}
    detail_id = await games_repo.insert_game_details(game_id, body.deck_id, body.player_id, turn_order=body.turn_order,
                                                     team=body.team)
    if detail_id is None:
        raise HTTPException(500, f"Failed to register PlayerID={body.player_id} for GameID={game_id}")
    return {"gameDetailId": detail_id}


@router.patch("/details/{game_detail_id}")
async def patch_game_details_record(game_detail_id: int, game_details_update: GameDetails, background_tasks: BackgroundTasks,
                                    current_user: UserDB = Depends(get_current_active_user), key: CorrectionKey = None):
    logger.info(f"PATCH /games/details/{game_detail_id} - UpdateDict={game_details_update.__dict__}")
    game_details = await sql.select("""
        SELECT gd.ID, gd.PlayerID, gd.DeckID, gd.TurnOrder, gd.PoisonCounters, gd.LifeTotal, gd.Team, gd.GameID
        FROM GameDetails gd
        WHERE gd.ID = ?""",
        headers=['gameDetailId', 'playerId', 'deckId', 'turnOrder', 'poisonCounters', 'lifeTotal', 'team', 'gameId'],
        params=(game_detail_id,))
    if len(game_details) == 0:
        raise HTTPException(404, f"GameDetailID={game_detail_id} Not Found", headers=None)
    await refuse_if_finished(game_details[0]['gameId'], current_user, key)
    game_details_dict = {
        "GameDetailID": game_details[0]['gameDetailId'],
        "PlayerID": game_details[0]['playerId'],
        "DeckID": game_details[0]['deckId'],
        "TurnOrder": game_details[0]['turnOrder'],
        "PoisonCounters": game_details[0]['poisonCounters'],
        "LifeTotal": game_details[0]['lifeTotal'],
        "Team": game_details[0]['team'],
    }
    if await game_details_update.patch_game_details(game_detail_id):
        # A seat's player, team or life can decide whether a game fits an event match, and its margin.
        from API.handlers.background_tasks import tournament_game_changed
        background_tasks.add_task(tournament_game_changed, game_details[0]['gameId'])
        return {"results": f"GameDetailID={game_detail_id} updated successfully", "reference": game_details_dict, "updates": game_details_update.__dict__}
