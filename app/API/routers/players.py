import asyncio
import os
from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import FileResponse
from fastapi.exceptions import HTTPException
from .decks import get_decks
from .archidekt import get_missing_cards, Card
from API.classes.c_player import Player, SubmitPlayer, PatchPlayer, compose_display_name
import API.handlers.sql_handler as sql
import API.handlers.repo.games as games_repo
import API.handlers.repo.reports as reports
from API.handlers.config import APP_FILES_DIR
from API.handlers.logs import Logging
from time import sleep
from API.classes.c_auth import get_current_active_user, require_access, UserDB, updator_id


MISSING_CARDS_DIR = str(APP_FILES_DIR / "Exports" / "Missing_Cards")
TCGPLAYER_EXPORT_DIR = str(APP_FILES_DIR / "Exports" / "TCGPlayer_Export")

logger = Logging()
router = APIRouter(prefix="/api/players", tags=['Players'], dependencies=[Depends(get_current_active_user)])


def _mdy(value) -> str | None:
    """A date as MM-dd-yyyy, the format the pages show (SQL Server's FORMAT(..., 'MM-dd-yyyy') did this)."""
    return value.strftime('%m-%d-%Y') if value else None


def _normalize_player_row(player: dict) -> None:
    """In place: DECIMAL(5,2) columns come back as decimal.Decimal, which neither Jinja's
    |tojson filter nor a plain requests.post(json=...) call can serialize (unlike FastAPI's own
    JSON responses, which handle Decimal fine via jsonable_encoder) - normalize to float/None here
    so every consumer of get_players()/get_players_by_id() is safe regardless of how it's used."""
    for key in ('favoriteCardArtFocusX', 'favoriteCardArtFocusY'):
        if player.get(key) is not None:
            player[key] = float(player[key])


@router.get("")
async def get_players(active:bool = False):
    logger.info("/players")
    parameters = []
    query = """
        SELECT DISTINCT p.PlayerID, p.PlayerName, p.Active, p.FavoriteCardName, p.FavoriteCardScryfallID, p.FavoriteColorIdentityID, COALESCE(ci.IdentityCode,''),
            (SELECT MAX(g.CreateDate)
             FROM GameDetails gd JOIN Games g ON g.GameID = gd.GameID
             WHERE gd.PlayerID = p.PlayerID) AS LastGameDate,
            p.ELO, p.RealName, p.FavoriteCardArtFocusX, p.FavoriteCardArtFocusY, u.Username, p.FavoriteCardFace
        FROM Players p
        LEFT JOIN ColorIdentities ci ON ci.IdentityID = p.FavoriteColorIdentityID
        LEFT JOIN APIUsers u ON u.PlayerID = p.PlayerID
        """
    params = ()
    if active:
        query += "WHERE p.Active = ?\n"
        params = (True,)
    query += 'ORDER BY p.PlayerName, p.PlayerID'
    players = await sql.select(query, headers=['playerId','playerName','active','favoriteCardName','favoriteCardScryfallId','favoriteColorIdentityId','favoriteColorIdentity','lastGameDate','elo','realName','favoriteCardArtFocusX','favoriteCardArtFocusY','username','favoriteCardFace'],
                               params=params)
    for player in players:
        player['lastGameDate'] = _mdy(player['lastGameDate'])
        if player.get('favoriteColorIdentity'):
            player['favoriteColorIdentity'] = list(player.get('favoriteColorIdentity'))
        player['displayName'] = compose_display_name(player['realName'], player['username'], player['playerName'])
        _normalize_player_row(player)
    return players


@router.patch("/{player_id}")
async def patch_player_record(player_id: int, update_player: PatchPlayer, current_user: UserDB = Depends(get_current_active_user)):
    if not current_user.can("players", "edit") and current_user.player_id != player_id:
        raise HTTPException(status_code=403, detail="You can only edit your own player record")
    logger.info("/players/patch")
    player_dict = await sql.select("""
        SELECT p.PlayerID, p.PlayerName, p.Active, p.FavoriteCardName, p.FavoriteCardScryfallID, p.FavoriteColorIdentityID
        FROM Players p
        WHERE p.PlayerID = ?""",
        headers=['playerId','playerName','active','favoriteCardName','favoriteCardScryfallId','favoriteColorIdentityID'],
        params=(player_id,))
    player = Player()
    update_dict = {k: v for k, v in update_player.model_dump().items() if v is not None}
    logger.info(f"/players/create | {update_dict}")
    if await player.patch_player(player_id, update_dict, updator_id(current_user)):
        return {"results": f"playerID={player_id} updated successfully", "reference": player_dict, "updates": update_dict}


@router.get("/elo")
async def get_player_elo_ratings():
    logger.info("/players/elo")
    from API.handlers.elo import calculate_elo, NEW_PLAYER_THRESHOLD
    results = await calculate_elo(game_format_id=1)
    return [p for p in results if p['gamesPlayed'] >= NEW_PLAYER_THRESHOLD]


async def _player_completed_game_history() -> dict[int, list[dict]]:
    """Every completed game, grouped by PlayerID and ordered chronologically. Shared by the
    Overview leaderboard (uses the full list per player) and the leaderboard-snapshot
    background task (uses everything before a given GameID as that player's "prior" state)."""
    rows = await sql.select(
        """
        SELECT g.GameID, g.CreateDate, gd.PlayerID,
            CASE WHEN gw.DeckID IS NULL THEN 0 ELSE 1 END AS Won
        FROM Games g
        JOIN GameDetails gd ON gd.GameID = g.GameID
        LEFT JOIN GameWinners gw ON gw.GameID = gd.GameID AND gw.DeckID = gd.DeckID AND gw.PlayerID = gd.PlayerID
        WHERE g.GameCompleted IS NOT NULL AND g.WinningDeckID IS NOT NULL
        ORDER BY g.CreateDate ASC, g.GameID ASC, gd.ID ASC
        """,
        headers=['gameId', 'createDate', 'playerId', 'won'])
    history: dict[int, list[dict]] = {}
    for row in rows:
        history.setdefault(row['playerId'], []).append({
            'gameId': row['gameId'],
            'createDate': row['createDate'],
            'won': bool(row['won']),
        })
    return history


def _cumulative_leaderboard_stats(entries: list[dict]) -> dict:
    games_played = len(entries)
    wins = sum(1 for e in entries if e['won'])
    win_rate = round((wins / games_played) * 100, 1) if games_played else 0.0
    streak = 0
    for e in reversed(entries):
        if not e['won']:
            break
        streak += 1
    return {'gamesPlayed': games_played, 'wins': wins, 'winRate': win_rate, 'currentStreak': streak}


@router.get("/overview-leaderboard")
async def get_players_overview_leaderboard():
    """Merged Wins/Win Rate/Games Played/Win Streak view for the /leaderboard Overview tab -
    every player's current cumulative stats plus their prior stats (as of their own most
    recent leaderboard snapshot) so the Web layer can rank+diff for the movement badge."""
    logger.info("/players/overview-leaderboard")
    history, snapshots, player_rows = await asyncio.gather(
        _player_completed_game_history(),
        games_repo.latest_leaderboard_snapshots(),
        sql.select("SELECT PlayerID, PlayerName FROM Players ORDER BY PlayerID", headers=['playerId', 'playerName']),
    )
    snapshot_by_player = {s['playerId']: s for s in snapshots}

    results = []
    for p in player_rows:
        entries = history.get(p['playerId'])
        if not entries:
            continue
        current = _cumulative_leaderboard_stats(entries)
        prior_snapshot = snapshot_by_player.get(p['playerId'])
        last5 = [
            {'result': 'W' if e['won'] else 'L', 'timestamp': e['createDate'].isoformat()}
            for e in reversed(entries[-5:])
        ]
        results.append({
            'playerId': p['playerId'],
            'playerName': p['playerName'],
            'wins': current['wins'],
            'winRate': current['winRate'],
            'gamesPlayed': current['gamesPlayed'],
            'currentStreak': current['currentStreak'],
            'priorWins': prior_snapshot['wins'] if prior_snapshot else current['wins'],
            'priorWinRate': float(prior_snapshot['winRate']) if prior_snapshot else current['winRate'],
            'priorGamesPlayed': prior_snapshot['gamesPlayed'] if prior_snapshot else current['gamesPlayed'],
            'priorCurrentStreak': prior_snapshot['currentStreak'] if prior_snapshot else current['currentStreak'],
            'last5Games': last5,
        })
    return results


@router.get("/leaderboard-stats")
async def get_players_leaderboard():
    logger.info("/players/leaderboard-stats")
    def named(headers):
        return lambda rows: [dict(zip(headers, r)) for r in rows]
    card = ['favoriteCardName', 'favoriteCardScryfallId']
    (cd_dealt, cd_received, games_played, most_wins, win_rate, poison_counters, ending_life_total) = await asyncio.gather(
        reports.player_commander_damage(dealt=True), reports.player_commander_damage(dealt=False),
        reports.player_games_played(), reports.player_most_wins(), reports.player_win_rate(),
        reports.player_poison_counters(), reports.player_ending_life_total(),
    )
    cd_dealt = named(['playerId', 'playerName', 'damageDealt', *card])(cd_dealt)
    cd_received = named(['playerId', 'playerName', 'damageReceived', *card])(cd_received)
    games_played = named(['playerId', 'playerName', 'gamesCount', *card])(games_played)
    most_wins = named(['playerId', 'playerName', 'winCount', *card])(most_wins)
    win_rate = named(['playerId', 'playerName', 'winCount', 'gamesCount', 'winRate', *card])(win_rate)
    poison_counters = named(['playerId', 'playerName', 'totalPoisonCounters', *card])(poison_counters)
    ending_life_total = named(['playerId', 'playerName', 'highestLifeTotal', *card])(ending_life_total)
    return {"commanderDamageDealt": cd_dealt, "commanderDamageReceived": cd_received, "gamesPlayed": games_played, "mostWins": most_wins, "winRate": win_rate, "poisonCounters": poison_counters, "endingLifeTotal": ending_life_total}


@router.get("/favorite-card-art-map")
async def get_player_favorite_card_art_map():
    """Isolated lookup for favorite-card art credit (artist/set code), kept out of the main
    get_players() list query -- that one is called from a large number of Web routes, some of
    which may run against a DB that hasn't had this migration applied yet, and a bad column
    reference there would take down every page that lists players. See
    decks.get_deck_commander2_map's docstring for the same reasoning applied to decks. Callers
    merge this in by playerId only where they actually render the Planeswalker card's art credit."""
    rows = await sql.select(
        """SELECT PlayerID, FavoriteCardArtist, FavoriteCardSetCode
           FROM Players
           WHERE FavoriteCardScryfallID IS NOT NULL
           ORDER BY PlayerID""",
        headers=['playerId', 'favoriteCardArtist', 'favoriteCardSetCode']
    )
    return {row['playerId']: {'favoriteCardArtist': row['favoriteCardArtist'], 'favoriteCardSetCode': row['favoriteCardSetCode']} for row in rows}


@router.get("/{player_id}")
async def get_players_by_id(player_id:int):
    logger.info(f"/players/{player_id}")
    player = await sql.select("""
        SELECT DISTINCT p.PlayerID, p.PlayerName, p.Active, p.FavoriteCardName, p.FavoriteCardScryfallID, p.FavoriteColorIdentityID, COALESCE(ci.IdentityCode,''),
            (SELECT MAX(g.CreateDate)
             FROM GameDetails gd JOIN Games g ON g.GameID = gd.GameID
             WHERE gd.PlayerID = p.PlayerID) AS LastGameDate,
            p.ELO, p.RealName, p.FavoriteCardArtFocusX, p.FavoriteCardArtFocusY, u.Username, p.FavoriteCardArtist, p.FavoriteCardSetCode, p.FavoriteCardFace
        FROM Players p
        LEFT JOIN ColorIdentities ci ON ci.IdentityID = p.FavoriteColorIdentityID
        LEFT JOIN APIUsers u ON u.PlayerID = p.PlayerID
        WHERE p.PlayerID = ?
        ORDER BY p.PlayerName, p.PlayerID""",
        headers=['playerId','playerName','active','favoriteCardName','favoriteCardScryfallId','favoriteColorIdentityId','favoriteColorIdentity','lastGameDate','elo','realName','favoriteCardArtFocusX','favoriteCardArtFocusY','username','favoriteCardArtist','favoriteCardSetCode','favoriteCardFace'],
        params=(player_id,))
    if not player:
        raise HTTPException(404, f'/players/player_id - PlayerID={player_id} Not Found')
    result = player[0]
    result['lastGameDate'] = _mdy(result['lastGameDate'])
    if result.get('favoriteColorIdentity'):
        result['favoriteColorIdentity'] = list(result.get('favoriteColorIdentity'))
    result['displayName'] = compose_display_name(result['realName'], result['username'], result['playerName'])
    _normalize_player_row(result)
    return result


@router.post("")
async def create_player_record(player: SubmitPlayer, background_tasks: BackgroundTasks, user: UserDB = Depends(require_access("players", "edit"))):
    try:
        logger.info(f"/players/create | {str(player)}")
        new_player:Player = Player(player.playerName, player.realName)
        if await new_player.create_player():
            update_dict = {}
            if player.active is False:
                update_dict['active'] = player.active
            if player.favoriteCardName is not None:
                update_dict['favoriteCardName'] = player.favoriteCardName
            if player.favoriteCardScryfallId is not None:
                update_dict['favoriteCardScryfallId'] = player.favoriteCardScryfallId
            if player.favoriteCardArtist is not None:
                update_dict['favoriteCardArtist'] = player.favoriteCardArtist
            if player.favoriteCardSetCode is not None:
                update_dict['favoriteCardSetCode'] = player.favoriteCardSetCode
            if player.favoriteCardFace is not None:
                update_dict['favoriteCardFace'] = player.favoriteCardFace
            if player.favoriteColorIdentityId is not None:
                update_dict['favoriteColorIdentityId'] = player.favoriteColorIdentityId
            if update_dict:
                # By the UUID the insert just stored, as a parameter: a name with an apostrophe
                # (O'Brien) broke the old name lookup, so these fields were silently never saved.
                created = await sql.select(
                    "SELECT p.PlayerID FROM Players p WHERE p.PlayerUUID = ? ORDER BY p.PlayerID OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY",
                    headers=['playerId'], params=(new_player.player_uuid,))
                if created:
                    await new_player.patch_player(created[0]['playerId'], update_dict, updator_id(user))
            from API.handlers.background_tasks import send_ntfy_notification
            background_tasks.add_task(send_ntfy_notification, f"Player={player.playerName} successfully created!")
            return {"results": f"PlayerName={player.playerName} - created successfully"}
    except Exception as exc:
        return HTTPException(400, f"/players/create - PlayerName={player.playerName} - Error={exc}")


@router.delete("/{player_id}")
async def delete_player_record(player_id: int, _: UserDB = Depends(require_access("players", "edit"))):
    try:
        player = Player()
        logger.info(f"/players/delete | PlayerID: {player_id}")
        response = await player.delete_player(player_id)
        if response:
            return {"results": f"PlayerID={player_id} - deleted successfully"}
    except Exception as exc:
        return HTTPException(400, f"/players/delete - PlayerID={player_id} - Error={exc}")


@router.get("/{player_id}/stats")
async def get_player_stats(player_id:int):
    logger.info(f"/players/{player_id}/stats")
    player = Player()
    stats = await player.get_player_stats(player_id)
    return stats


@router.get("/{player_id}/decks/most-played")
async def get_most_played(player_id:int, page:int=1, page_size:int=5):
    logger.info(f"/players/{player_id}/stats")
    rows = await reports.player_most_played(player_id, page, page_size)
    return [dict(zip(['deckId','deckName','totalCount','gamesWon','winPercentage'], r)) for r in rows]


@router.get("/{player_id}/missing-cards")
async def get_missing_cards_by_player(player_id:int, archidekt_query_delay:int=1, include_maybeboard:bool=False, include_sideboard:bool=False):
    logger.info(f"/players/{player_id}/missing-cards")
    decks:list[dict] = await get_decks(active=True, owner_id=player_id)
    missing_cards = {"ownerId": player_id, "decks": []}
    missing_archidekt_id = []
    missing_card_count, missing_card_cost = 0, 0.0
    for deck in decks:
        if deck.get('archidektId',1) == 1:
            missing_archidekt_id.append(deck)
            continue
        cards:list[Card] = await get_missing_cards(deck['archidektId'], include_maybeboard, include_sideboard)
        if len(cards) > 0:
            missing_card_count += len(cards)
            for card in cards:
                missing_card_cost += card.price
            deck['missingCards'] = cards
            missing_cards['decks'].append(deck)
        sleep(archidekt_query_delay)
    missing_cards['costMissingCards'] = missing_card_cost
    missing_cards['countMissingCards'] = missing_card_count
    missing_cards['decksMissingArchidektId'] = missing_archidekt_id
    return missing_cards


@router.get("/{player_id}/missing-cards/download")
async def get_missing_cards_by_player_download(player_id:int, archidekt_query_delay:int=1, include_maybeboard:bool=False, include_sideboard:bool=False):
    logger.info(f"/players/{player_id}/missing-cards/download")
    missing_cards = await get_missing_cards_by_player(player_id, archidekt_query_delay, include_maybeboard, include_sideboard)
    os.makedirs(MISSING_CARDS_DIR, exist_ok=True)
    with open(f'{MISSING_CARDS_DIR}/Missing Cards - PlayerID {player_id}.txt','w+') as file:
        file.write(f"Summary\n")
        file.write(f"Cards Missing: {missing_cards.get('countMissingCards',0)}\n")
        file.write(f"Cards Estimated Cost: ${round(missing_cards.get('costMissingCards',0.0),2)}\n")
        if len(missing_cards.get('decksMissingArchidektId')) > 0:
            file.write('Decks Missing ArchidektID:\n')
            for deck in missing_cards.get('decksMissingArchidektId',[]):
                file.write(f" - {deck.get('deckName','')}\n")
        file.write('\n\n')
        all_missing_cards:list[dict] = []
        types = []
        for deck in missing_cards['decks']:
            for card in deck['missingCards']:
                if card.types[0] not in types:
                    types.append(card.types[0])
                all_missing_cards.append({"name": card.name, "type": card.types[0], "price": card.price})
        sorted_cards = sorted(all_missing_cards, key=lambda c: (c['type'], c['name']))
        for type in types:
            file.write(f"{type}:\n")
            for card in sorted_cards:
                if card['type'] == type:
                    file.write(f" - {card['name']}\n")
            else:
                file.write('\n')
    return FileResponse(f'{MISSING_CARDS_DIR}/Missing Cards - PlayerID {player_id}.txt', media_type="text/plain", filename=f'Missing Cards - PlayerID {player_id}.txt')


@router.get("/{player_id}/missing-cards/tcgplayer-import")
async def get_missing_cards_by_player_tcgplayer(player_id:int, archidekt_query_delay:int=1, include_maybeboard:bool=False, include_sideboard:bool=False):
    logger.info(f"/players/{player_id}/missing-cards/tcgplayer-import")
    missing_cards = await get_missing_cards_by_player(player_id, archidekt_query_delay, include_maybeboard, include_sideboard)
    os.makedirs(TCGPLAYER_EXPORT_DIR, exist_ok=True)
    with open(f'{TCGPLAYER_EXPORT_DIR}/TCGPlayer Export - PlayerID {player_id}.txt','w+') as file:
        file.write(f"Summary\n")
        file.write(f"Cards Missing: {missing_cards.get('countMissingCards',0)}\n")
        file.write(f"Cards Estimated Cost: ${round(missing_cards.get('costMissingCards',0.0),2)}\n")
        if len(missing_cards.get('decksMissingArchidektId')) > 0:
            file.write('Decks Missing ArchidektID:\n')
            for deck in missing_cards.get('decksMissingArchidektId',[]):
                file.write(f" - {deck.get('deckName','')}\n")
        file.write('\n\n')
        all_missing_cards:list[dict] = []
        for deck in missing_cards['decks']:
            for card in deck['missingCards']:
                all_missing_cards.append({"name": card.name})
        sorted_cards = sorted(all_missing_cards, key=lambda c: c['name'])
        for card in sorted_cards:
            file.write(f"{card['name']}\n")
    return FileResponse(f'{TCGPLAYER_EXPORT_DIR}/TCGPlayer Export - PlayerID {player_id}.txt', media_type="text/plain", filename=f'TCGPlayer Export - PlayerID {player_id}.txt')
