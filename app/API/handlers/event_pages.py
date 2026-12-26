"""Reads an event for its pages and its Central sync: the engine's state (tournaments.py) plus each
entrant's players, the deck each played and its colors, and each attached game's UUID and time.
view() turns that into what macros/event.html renders (event_view.py).
"""
import asyncio
from collections import defaultdict

import API.handlers.event_rsvps as event_rsvps
import API.handlers.sql_handler as sql
import API.handlers.tournaments as tournaments
from API.classes.c_player import compose_display_name
from API.handlers.event_view import build_event


async def load(tournament_id: int) -> dict | None:
    """The event as tournament_state() has it, plus 'format' (name, code, hasTeams), 'players'
    ({EntrantID: [{playerId, playerUuid, displayName, deckId, deckUuid, colors}]}) 'gameUuids'
    ({GameID: GameUUID}) for every game in the event, attached to a match or not, and 'rsvps' (event_rsvps.lineup). An entrant player's deck is the one staff entered, else the one
    they played in their latest game at the event. None for a missing or deleted event."""
    state = await tournaments.tournament_state(tournament_id)
    if not state or state['tournament']['status'] == tournaments.DELETED:
        return None
    t = state['tournament']
    formats, entrant_players, seats, rsvps = await asyncio.gather(
        sql.select("SELECT GameFormatName, RTRIM(GameFormatCode), HasTeams, PlayerCount FROM GameFormats WHERE GameFormatID = ?",
                   headers=['name', 'code', 'hasTeams', 'playerCount'], params=(t['gameFormatId'],)),
        sql.select("""
            SELECT tep.EntrantID, tep.PlayerID, p.PlayerUUID, p.PlayerName, p.RealName,
                   (SELECT u.Username FROM APIUsers u WHERE u.PlayerID = p.PlayerID ORDER BY u.UserID
                    OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY),
                   tep.DeckID, d.DeckUUID, ci.IdentityCode
            FROM TournamentEntrantPlayers tep
            JOIN TournamentEntrants te ON te.EntrantID = tep.EntrantID
            JOIN Players p ON p.PlayerID = tep.PlayerID
            LEFT JOIN Decks d ON d.DeckID = tep.DeckID
            LEFT JOIN ColorIdentities ci ON ci.IdentityID = d.ColorIdentityID
            WHERE te.TournamentID = ?
            ORDER BY tep.EntrantPlayerID""",
            headers=['entrantId', 'playerId', 'playerUuid', 'playerName', 'realName', 'username', 'deckId',
                     'deckUuid', 'colors'],
            params=(tournament_id,)),
        sql.select("""
            SELECT g.GameID, g.GameUUID, g.CreateDate, gd.PlayerID, gd.DeckID, d.DeckUUID, ci.IdentityCode
            FROM TournamentGames tg
            JOIN Games g ON g.GameID = tg.GameID
            JOIN GameDetails gd ON gd.GameID = g.GameID
            LEFT JOIN Decks d ON d.DeckID = gd.DeckID
            LEFT JOIN ColorIdentities ci ON ci.IdentityID = d.ColorIdentityID
            WHERE tg.TournamentID = ?
            ORDER BY g.CreateDate, g.GameID""",
            headers=['gameId', 'gameUuid', 'at', 'playerId', 'deckId', 'deckUuid', 'colors'],
            params=(tournament_id,)),
        event_rsvps.lineup(state),
    )
    game_uuids, played = {}, {}
    for s in seats:
        game_uuids[s['gameId']] = s['gameUuid']
        # Seats come oldest game first, so the last one kept is the player's latest deck.
        played[s['playerId']] = s
    players = defaultdict(list)
    for p in entrant_players:
        deck = p if p['deckId'] is not None else played.get(p['playerId'], {})
        players[p['entrantId']].append({
            'playerId': p['playerId'], 'playerUuid': p['playerUuid'],
            'displayName': compose_display_name(p['realName'], p['username'], p['playerName']),
            'deckId': deck.get('deckId'), 'deckUuid': deck.get('deckUuid'), 'colors': deck.get('colors') or '',
        })
    fmt = formats[0] if formats else {'name': None, 'code': None, 'hasTeams': False, 'playerCount': None}
    return {**state, 'format': fmt, 'players': dict(players), 'gameUuids': game_uuids, 'rsvps': rsvps}


def players_of(loaded: dict) -> dict:
    return {e['entrantId']: {p['playerId'] for p in e['players']} for e in loaded['entrants']}


def side_lives(game: dict, entrant1_id, entrant2_id, by_entrant: dict) -> tuple:
    """Each side's life when the game ended (a team's shared total, its highest seat if they
    disagree), and the side that won: 1, 2 or None."""
    def life(entrant_id):
        totals = [game['life'][p] for p in by_entrant.get(entrant_id, ()) if game['life'].get(p) is not None]
        return max(totals) if totals else None
    winner = tournaments.game_winner(game, entrant1_id, entrant2_id, by_entrant)
    side = 1 if winner is not None and winner == entrant1_id else 2 if winner is not None else None
    return life(entrant1_id), life(entrant2_id), side


def standings_by_entrant(loaded: dict) -> dict:
    return {row['entrantId']: row for rows in loaded['standings'].values() for row in rows}


def view(loaded: dict) -> dict:
    """The event page's content (event_view.build_event) with this store's names and links."""
    t = loaded['tournament']
    has_teams = bool(loaded['format']['hasTeams'])
    standing = standings_by_entrant(loaded)
    by_entrant = players_of(loaded)
    entrants = [{
        'key': e['entrantId'], 'name': e['name'] if has_teams else None, 'entryOrder': e['entryOrder'],
        'groupNumber': e['groupNumber'], 'seed': e['seed'], 'placement': e['placement'],
        'dropped': e['droppedAfterRound'] is not None,
        'players': [{'name': p['displayName'], 'colors': p['colors'], 'url': f"/players/{p['playerId']}"}
                    for p in loaded['players'].get(e['entrantId'], [])],
        'standing': standing.get(e['entrantId']),
    } for e in loaded['entrants']]
    games_by_match = defaultdict(list)
    for g in loaded['games']:
        games_by_match[g['matchId']].append(g)
    matches = []
    for m in loaded['matches']:
        games = []
        for g in games_by_match.get(m['matchId'], []):
            life1, life2, side = side_lives(g, m['entrant1Id'], m['entrant2Id'], by_entrant)
            if tournaments.staff_set(m):
                life1 = life2 = None  # they can contradict the result staff set
            games.append({'url': f"/games/{g['gameId']}", 'at': g['createDate'], 'life1': life1, 'life2': life2, 'winner': side})
        matches.append({
            'key': m['matchId'], 'stage': m['stage'], 'groupNumber': m['groupNumber'], 'roundNumber': m['roundNumber'],
            'bracketSlot': m['bracketSlot'], 'entrant1': m['entrant1Id'], 'entrant2': m['entrant2Id'],
            'entrant1Wins': m['entrant1Wins'], 'entrant2Wins': m['entrant2Wins'], 'winner': m['winnerEntrantId'],
            'status': m['status'], 'timeCalled': m['timeCalledAt'] is not None, 'games': games,
        })
    limited = tournaments.limited_label(t)
    format_name = ' · '.join(x for x in (limited, loaded['format']['name']) if x)
    event = {'name': t['name'], 'status': t['status'], 'startDate': t['startDate'], 'startTime': t['startTime'], 'formatName': format_name,
             'hasTeams': has_teams, 'bestOf': t['bestOf'], 'groupCount': t['groupCount'], 'playoffSize': t['playoffSize'],
             'pairing': t['pairing'], 'roundCount': t['roundCount'], 'capacity': t['capacity'],
             'rsvp': loaded['rsvps']['summary']}
    return build_event(event, entrants, matches)


async def page(tournament_id: int) -> dict | None:
    loaded = await load(tournament_id)
    return {**loaded, 'view': view(loaded)} if loaded else None


def matchups(event: dict, round_key: str = None) -> dict:
    """One round's matchups for the big-screen page, from the event page's own content (view). Rounds
    are keyed 'r1', 'r2', ... and 'p1', ... for the playoff. round_key picks one; otherwise it's the
    round being played, or the latest paired. A round's tables are numbered across its groups."""
    rounds = {}
    several = len(event['groups']) > 1
    for g in event['groups']:
        for number, rnd in zip(g['roundNumbers'], g['rounds']):
            entry = rounds.setdefault(f'r{number}', {'key': f'r{number}', 'tab': rnd['name'], 'tables': [], 'byes': [],
                                                     'name': rnd['name'] + (f" of {event['roundCount']}" if event['roundCount'] else '')})
            entry['tables'] += [{'number': len(entry['tables']) + i, 'match': m, 'group': g['title'] if several else None}
                                for i, m in enumerate(rnd['matches'], start=1)]
            entry['byes'] += rnd['byes']
    if event['playoffStarted']:
        for i, rnd in enumerate(event['bracket'], start=1):
            rounds[f'p{i}'] = {'key': f'p{i}', 'tab': rnd['name'], 'name': rnd['name'], 'byes': [],
                               'tables': [{'number': n, 'match': m, 'group': None} for n, m in enumerate(rnd['matches'], start=1)]}
    listed = list(rounds.values())
    for rnd in listed:
        rnd['done'] = all(t['match']['state'] == 'done' for t in rnd['tables'])
    current = next((rnd for rnd in listed if not rnd['done']), listed[-1] if listed else None)
    shown = rounds.get(round_key) or current
    note = ''
    if shown and shown is current and event['status'] == 'Live':
        left = sum(t['match']['state'] != 'done' for t in shown['tables'])
        if left:
            note = f"{left} match{'' if left == 1 else 'es'} still playing"
        elif shown['key'].startswith('r') and event['roundCount'] and int(shown['key'][1:]) < event['roundCount']:
            note = 'Round finished. The next pairings show here once staff post them'
        else:
            note = 'Round finished'
    return {'rounds': listed, 'shown': shown, 'current': current, 'note': note,
            # Records are the standings now, so they'd mislead beside an older round's or the playoff's matches.
            'showRecords': shown is current and shown is not None and shown['key'].startswith('r')}
