"""Tournament events ("Events" in the UI): a round-robin group stage, then a single-elimination
playoff for the top 2, 4 or 8. Staff run events in this app. Games attach to matches by who played
them, so the tablet app needs no changes.

Everything is recomputed from the attached games each time (recompute_tournament), so a deleted
game or a changed winner corrects itself. Only values that change are written, and each write
bumps that row's and the event's UpdateDate for the watermark-based Central sync.

Scoring follows MTG events: a match win is 3 points and a draw 1. A match is drawn only when staff
call time on a group match with the games level. Group ties go to points from the matches among the
tied entrants, then margin, then the staff's pick (StaffTiebreak). A game's margin is the winner's
life minus the loser's, floored at 0. An entrant's margin adds its wins' margins and subtracts its
losses'. Schema: Migrations/2026-11-03_01_tournaments.sql.

A draft or sealed event (LimitedType and SetCode) makes each player a deck when it starts, and sets
those decks inactive once it's over, since most are taken apart.
"""
import asyncio
import re
import uuid
from collections import defaultdict
from fractions import Fraction
from itertools import groupby

import API.handlers.db as db
import API.handlers.sql_handler as sql
from API.handlers.logs import Logging


logger = Logging()

DRAFT, LIVE, COMPLETE, DELETED = 'Draft', 'Live', 'Complete', 'Deleted'
GROUP, PLAYOFF = 'Group', 'Playoff'
PENDING, OPEN, BYE = 'Pending', 'Open', 'Bye'  # a match's other status is COMPLETE
BEST_OF = (1, 3)
PLAYOFF_SIZES = (2, 4, 8)
WIN_POINTS, DRAW_POINTS = 3, 1
ACTOR = 'MTG-EVENTS-API'
# LimitedType and how it reads. 'Booster', because an event's Status already uses 'Draft'.
LIMITED_TYPES = {'Booster': 'Draft', 'Sealed': 'Sealed'}
_SET_CODE = re.compile(r'[A-Z0-9]{2,10}')

# Every event write runs under this lock: attaching a game and building the playoff each read
# then write, and the app runs in one process.
_lock = asyncio.Lock()


# ── Pairings ─────────────────────────────────────────────────────

def split_groups(entrant_ids: list, group_count: int) -> list[list]:
    """Cuts the staff's entrant order into group_count runs whose sizes differ by at most one."""
    size, extra = divmod(len(entrant_ids), group_count)
    groups, start = [], 0
    for g in range(group_count):
        end = start + size + (1 if g < extra else 0)
        groups.append(list(entrant_ids[start:end]))
        start = end
    return groups


def round_robin(entrant_ids: list) -> list[list[tuple]]:
    """Every round of a round robin, by the circle method: the first entrant keeps its seat and the
    rest rotate one seat a round. An odd group gets an empty seat, so one entrant has a bye each
    round. Each round lists its pairs, then the bye as (entrant, None)."""
    seats = list(entrant_ids) + ([None] if len(entrant_ids) % 2 else [])
    n = len(seats)
    rounds = []
    for _ in range(n - 1):
        pairs = [(seats[i], seats[n - 1 - i]) for i in range(n // 2)]
        matches = [p for p in pairs if None not in p]
        byes = [(a if b is None else b, None) for a, b in pairs if None in (a, b)]
        rounds.append(matches + byes)
        seats = [seats[0], seats[-1]] + seats[1:-1]
    return rounds


def bracket_seed_order(size: int) -> list[int]:
    """Seeds in bracket order, so the top seeds meet as late as possible: [1, 4, 2, 3] for 4 and
    [1, 8, 4, 5, 2, 7, 3, 6] for 8. Each adjacent pair is a first-round match."""
    order = [1]
    while len(order) < size:
        total = len(order) * 2 + 1
        order = [s for seed in order for s in (seed, total - seed)]
    return order


def playoff_round_name(round_number: int, round_count: int) -> str:
    return {0: 'Final', 1: 'Semifinals', 2: 'Quarterfinals'}.get(round_count - round_number, f'Playoff round {round_number}')


def _new_match(stage, group_number, round_number, slot, entrant1_id, entrant2_id, status) -> dict:
    return {'stage': stage, 'groupNumber': group_number, 'roundNumber': round_number, 'bracketSlot': slot,
            'entrant1Id': entrant1_id, 'entrant2Id': entrant2_id, 'status': status}


def group_matches(groups: list[list]) -> list[dict]:
    """Every group match for every round, made when the event starts. A bye is a match row too."""
    matches = []
    for group_number, ids in enumerate(groups, start=1):
        for round_number, pairs in enumerate(round_robin(ids), start=1):
            for slot, (a, b) in enumerate(pairs, start=1):
                matches.append(_new_match(GROUP, group_number, round_number, slot, a, b, BYE if b is None else OPEN))
    return matches


def playoff_matches(seeded: list) -> list[dict]:
    """The whole bracket for the seeded entrants (best first). The first round is paired by
    bracket_seed_order; later rounds wait as Pending until their feeder matches finish."""
    size = len(seeded)
    order = bracket_seed_order(size)
    matches = [_new_match(PLAYOFF, None, 1, slot + 1, seeded[order[2 * slot] - 1], seeded[order[2 * slot + 1] - 1], OPEN)
               for slot in range(size // 2)]
    round_number, count = 2, size // 4
    while count:
        matches += [_new_match(PLAYOFF, None, round_number, slot + 1, None, None, PENDING) for slot in range(count)]
        round_number, count = round_number + 1, count // 2
    return matches


# ── Results and standings ────────────────────────────────────────

def game_winner(game: dict, entrant1_id, entrant2_id, players_of: dict):
    """The entrant whose players include the player of the game's winning deck, or None."""
    for e in (entrant1_id, entrant2_id):
        if game['winnerPlayerId'] in players_of.get(e, ()):
            return e
    return None


def game_margin(game: dict, winner_id, loser_id, players_of: dict) -> int:
    """The winner's life minus the loser's, floored at 0. A team's life is its shared total (the
    highest, if its seats disagree). A missing total counts as 0."""
    def life(entrant_id):
        totals = [game['life'][p] for p in players_of[entrant_id] if game['life'].get(p) is not None]
        return max(totals, default=0)
    return life(winner_id) - max(0, life(loser_id))


def match_result(match: dict, entrant1_id, entrant2_id, games: list[dict], players_of: dict, best_of: int) -> dict:
    """A match's wins, winner and status from its attached games. Best of 3 takes 2 wins. Once
    staff call time, the side ahead wins. Level games are a draw in the group stage; a playoff
    match goes on to another game."""
    out = {'entrant1Id': entrant1_id, 'entrant2Id': entrant2_id, 'entrant1Wins': 0, 'entrant2Wins': 0, 'winnerEntrantId': None}
    if match['status'] == BYE:
        return {**out, 'status': BYE}
    if entrant1_id is None or entrant2_id is None:
        return {**out, 'status': PENDING}
    for g in games:
        winner = game_winner(g, entrant1_id, entrant2_id, players_of)
        if winner == entrant1_id:
            out['entrant1Wins'] += 1
        elif winner == entrant2_id:
            out['entrant2Wins'] += 1
    w1, w2 = out['entrant1Wins'], out['entrant2Wins']
    called = match.get('timeCalledAt') is not None
    if w1 != w2 and (max(w1, w2) >= best_of // 2 + 1 or called):
        out['winnerEntrantId'] = entrant1_id if w1 > w2 else entrant2_id
        status = COMPLETE
    elif called and match['stage'] == GROUP:
        status = COMPLETE
    else:
        status = OPEN
    return {**out, 'status': status}


def _tiers(items: list, key) -> list[list]:
    """items sorted by key, with equal keys grouped together, lowest key first."""
    return [list(tier) for _, tier in groupby(sorted(items, key=key), key=key)]


def _staff_order(tier: list, entrants_by_id: dict) -> list[list]:
    """The staff's order for a tie the rules can't settle: StaffTiebreak, lowest first. Until every
    tied entrant has one, the tie stands, listed in entry order."""
    by_entry = sorted(tier, key=lambda e: entrants_by_id[e]['entryOrder'])
    picks = {e: entrants_by_id[e]['staffTiebreak'] for e in tier}
    if None in picks.values():
        return [by_entry]
    return _tiers(by_entry, key=lambda e: picks[e])


def _break_tie(tier: list, stats: dict, results: list, entrants_by_id: dict) -> list[list]:
    """Orders entrants level on points: points from the matches among them, then margin, then the
    staff's pick. Whenever a rule splits the tie, each smaller tie starts again from the top.
    Returns tiers, best first; a tier of more than one is a tie nothing settled."""
    if len(tier) == 1:
        return [tier]
    among = set(tier)
    h2h = dict.fromkeys(tier, 0)
    for e1, e2, winner in results:
        if e1 in among and e2 in among:
            if winner is None:
                h2h[e1] += DRAW_POINTS
                h2h[e2] += DRAW_POINTS
            else:
                h2h[winner] += WIN_POINTS
    for key in (lambda e: -h2h[e], lambda e: -stats[e]['margin']):
        split = _tiers(tier, key)
        if len(split) > 1:
            return [t for sub in split for t in _break_tie(sub, stats, results, entrants_by_id)]
    return _staff_order(tier, entrants_by_id)


def group_standings(entrant_ids: list, matches: list[dict], games_by_match: dict, players_of: dict,
                    entrants_by_id: dict) -> tuple[list[dict], list[set]]:
    """One group's table, best first, and its ties that nothing settled (sets of entrant IDs).
    matches are the group's matches with their current results. Margin counts every attached
    game, so a best-of-3 in progress counts too."""
    stats = {e: {'entrantId': e, 'points': 0, 'wins': 0, 'draws': 0, 'losses': 0, 'played': 0, 'margin': 0}
             for e in entrant_ids}
    results = []
    for m in matches:
        e1, e2 = m['entrant1Id'], m['entrant2Id']
        if m['status'] == BYE or e1 not in stats or e2 not in stats:
            continue
        for g in games_by_match.get(m['matchId'], []):
            winner = game_winner(g, e1, e2, players_of)
            if winner is None:
                continue
            loser = e2 if winner == e1 else e1
            margin = game_margin(g, winner, loser, players_of)
            stats[winner]['margin'] += margin
            stats[loser]['margin'] -= margin
        if m['status'] != COMPLETE:
            continue
        results.append((e1, e2, m['winnerEntrantId']))
        for e in (e1, e2):
            s = stats[e]
            s['played'] += 1
            if m['winnerEntrantId'] is None:
                s['draws'] += 1
                s['points'] += DRAW_POINTS
            elif m['winnerEntrantId'] == e:
                s['wins'] += 1
                s['points'] += WIN_POINTS
            else:
                s['losses'] += 1
    # Fewer matches played ranks first only mid-stage; at the end everyone has played the same.
    tiers = [t for tier in _tiers(entrant_ids, key=lambda e: (-stats[e]['points'], stats[e]['played']))
             for t in _break_tie(tier, stats, results, entrants_by_id)]
    rows, ties = [], []
    for tier in tiers:
        if len(tier) > 1:
            ties.append(set(tier))
        for e in tier:
            rows.append({**stats[e], 'place': len(rows) + 1, 'tied': len(tier) > 1})
    return rows, ties


def overall_ranking(standings: dict, entrants_by_id: dict) -> tuple[list, list[set]]:
    """Every entrant, best first, across groups: group place, then points per match played, then
    margin, then the staff's pick. This orders the playoff seeds and the places of those who don't
    advance. Also returns every tie nothing settled, the groups' own included."""
    rows = [r for g in sorted(standings) for r in standings[g][0]]
    ties = [t for g in sorted(standings) for t in standings[g][1]]
    order = []
    key = lambda r: (r['place'], -Fraction(r['points'], r['played'] or 1), -r['margin'])
    for tier in _tiers(rows, key):
        for sub in _staff_order([r['entrantId'] for r in tier], entrants_by_id):
            order += sub
            if len(sub) > 1:
                ties.append(set(sub))
    return order, ties


def compute(tournament: dict, entrants: list[dict], matches: list[dict], games: list[dict]) -> dict:
    """The event's state from its attached games: each match's result, the group standings, the
    playoff (built once every group match is done and no tie blocks the seeds), seeds, placements
    and status, plus the ties staff must break and warnings for staff. Pure: the caller writes
    what differs from what's stored.

    entrants carry 'players' ([{'playerId', 'deckId'}]). games are the attached games, each with
    'matchId', 'winnerPlayerId' (the player of the winning deck) and 'life' ({playerId: life})."""
    entrants = sorted(entrants, key=lambda e: e['entryOrder'])
    entrants_by_id = {e['entrantId']: e for e in entrants}
    players_of = {e['entrantId']: {p['playerId'] for p in e['players']} for e in entrants}
    games_by_match = defaultdict(list)
    for g in games:
        games_by_match[g['matchId']].append(g)
    name = lambda e: entrants_by_id[e]['name'] if e in entrants_by_id else f'Entrant {e}'
    warnings = []
    result = {}

    def settle(m, e1, e2):
        attached = games_by_match.get(m['matchId'], [])
        result[m['matchId']] = match_result(m, e1, e2, attached, players_of, tournament['bestOf'])
        for g in attached:
            if g['winnerPlayerId'] is not None and game_winner(g, e1, e2, players_of) is None:
                warnings.append(f"Game {g['gameId']} is attached to a match its winner didn't play in.")

    group_stage = [m for m in matches if m['stage'] == GROUP]
    for m in group_stage:
        settle(m, m['entrant1Id'], m['entrant2Id'])
    standings = {}
    for g in sorted({e['groupNumber'] for e in entrants}):
        ids = [e['entrantId'] for e in entrants if e['groupNumber'] == g]
        ms = [{**m, **result[m['matchId']]} for m in group_stage if m['groupNumber'] == g]
        standings[g] = group_standings(ids, ms, games_by_match, players_of, entrants_by_id)
    groups_done = bool(group_stage) and all(result[m['matchId']]['status'] in (COMPLETE, BYE) for m in group_stage)
    order, ties = overall_ranking(standings, entrants_by_id)
    position = {e: i + 1 for i, e in enumerate(order)}

    playoff = sorted((m for m in matches if m['stage'] == PLAYOFF), key=lambda m: (m['roundNumber'], m['bracketSlot']))
    size = 2 * sum(1 for m in playoff if m['roundNumber'] == 1) if playoff else tournament['playoffSize']
    blocking = [t for t in ties if min(position[e] for e in t) <= size]
    if groups_done:
        for t in ties:
            tied = [name(e) for e in sorted(t, key=position.get)]
            names = ', '.join(tied[:-1]) + ' and ' + tied[-1]
            if t in blocking and not playoff:
                warnings.append(f"Break the tie between {names} to start the playoff.")
            else:
                warnings.append(f"{names} are tied. They're listed in entry order until staff break the tie.")

    open_ties = [{'entrantIds': sorted(t, key=position.get), 'blocking': t in blocking and not playoff}
                 for t in ties] if groups_done else []

    seeds = {e['entrantId']: e['seed'] for e in entrants if e['seed'] is not None}
    new_matches = []
    if not playoff:
        seeds = {}
        if tournament['status'] == LIVE and groups_done and not blocking:
            seeds = {e: i + 1 for i, e in enumerate(order[:size])}
            new_matches = playoff_matches(order[:size])
    else:
        if not groups_done:
            warnings.append("A group match is open again, but the playoff has started. The bracket wasn't reseeded.")
        elif not blocking and order[:size] != sorted(seeds, key=seeds.get):
            warnings.append("The group standings changed after the playoff started. The bracket wasn't reseeded.")
        by_slot = {(m['roundNumber'], m['bracketSlot']): m for m in playoff}
        round_count = playoff[-1]['roundNumber']
        for m in playoff:
            e1, e2 = m['entrant1Id'], m['entrant2Id']
            if m['roundNumber'] > 1:
                feeders = [by_slot.get((m['roundNumber'] - 1, 2 * m['bracketSlot'] - s)) for s in (1, 0)]
                wanted = tuple(result[f['matchId']]['winnerEntrantId'] if f else None for f in feeders)
                if wanted != (e1, e2):
                    if games_by_match.get(m['matchId']):
                        warnings.append(f"A feeder result changed after the {playoff_round_name(m['roundNumber'], round_count).lower()} "
                                        f"was played. It keeps {name(e1)} v {name(e2)}.")
                    else:
                        e1, e2 = wanted
            settle(m, e1, e2)

    status = tournament['status']
    placements = dict.fromkeys(entrants_by_id)
    final = result[playoff[-1]['matchId']] if playoff else None
    if final and final['winnerEntrantId'] is not None:
        status = COMPLETE
        for m in playoff:
            r = result[m['matchId']]
            if r['winnerEntrantId'] is not None:
                loser = r['entrant2Id'] if r['winnerEntrantId'] == r['entrant1Id'] else r['entrant1Id']
                placements[loser] = (size >> m['roundNumber']) + 1
        placements[final['winnerEntrantId']] = 1
        unseeded = [e for e in order if e not in seeds]
        for i, e in enumerate(unseeded):
            placements[e] = size + i + 1
    elif status == COMPLETE and not tournament.get('endDate'):
        # The final's result went away. An event staff ended early (EndDate set) stays ended.
        status = LIVE

    return {
        'status': status,
        'matches': result,
        'newMatches': new_matches,
        'entrants': {e: {'seed': seeds.get(e), 'placement': placements[e]} for e in entrants_by_id},
        'standings': {g: rows for g, (rows, _) in standings.items()},
        'ranking': order,
        'groupsComplete': groups_done,
        'ties': open_ties,
        'warnings': warnings,
    }


def entrants_for_game(seats: dict, entrants: dict):
    """The two entrants who played a game, or None. seats maps each player in the game to their
    team letter; entrants maps entrant ID to its set of player IDs. The game's players must be
    exactly two entrants' players. A team entrant's players must share a team letter, and the
    other side must have a different one."""
    players = set(seats)
    inside = sorted(e for e, ps in entrants.items() if ps and ps <= players)
    if len(inside) != 2:
        return None
    a, b = inside
    if entrants[a] | entrants[b] != players:
        return None
    if len(entrants[a]) > 1 or len(entrants[b]) > 1:
        teams_a = {(seats[p] or '').strip() for p in entrants[a]}
        teams_b = {(seats[p] or '').strip() for p in entrants[b]}
        if len(teams_a) != 1 or len(teams_b) != 1 or teams_a == teams_b or '' in teams_a | teams_b:
            return None
    return a, b


# ── Database ─────────────────────────────────────────────────────

_MATCH_COLUMNS = {'entrant1Id': 'Entrant1ID', 'entrant2Id': 'Entrant2ID', 'entrant1Wins': 'Entrant1Wins',
                  'entrant2Wins': 'Entrant2Wins', 'winnerEntrantId': 'WinnerEntrantID', 'status': 'Status'}
_ENTRANT_COLUMNS = {'seed': 'Seed', 'placement': 'Placement'}


async def load_tournament(tournament_id: int) -> dict | None:
    rows = await sql.select("""
        SELECT TournamentID, TournamentUUID, Name, GameFormatID, Status, BestOf, GroupCount, PlayoffSize, StartDate,
               EndDate, UpdateDate, LimitedType, SetCode
        FROM Tournaments WHERE TournamentID = ?""",
        headers=['tournamentId', 'tournamentUuid', 'name', 'gameFormatId', 'status', 'bestOf', 'groupCount',
                 'playoffSize', 'startDate', 'endDate', 'updateDate', 'limitedType', 'setCode'],
        params=(tournament_id,))
    if not rows:
        return None
    entrants, players, matches, games, seats = await asyncio.gather(
        sql.select("""
            SELECT EntrantID, EntrantUUID, Name, EntryOrder, GroupNumber, StaffTiebreak, Seed, Placement
            FROM TournamentEntrants WHERE TournamentID = ? ORDER BY EntryOrder""",
            headers=['entrantId', 'entrantUuid', 'name', 'entryOrder', 'groupNumber', 'staffTiebreak', 'seed', 'placement'],
            params=(tournament_id,)),
        sql.select("""
            SELECT tep.EntrantID, tep.PlayerID, tep.DeckID
            FROM TournamentEntrantPlayers tep
            JOIN TournamentEntrants te ON te.EntrantID = tep.EntrantID
            WHERE te.TournamentID = ?""",
            headers=['entrantId', 'playerId', 'deckId'], params=(tournament_id,)),
        sql.select("""
            SELECT MatchID, MatchUUID, Stage, GroupNumber, RoundNumber, BracketSlot, Entrant1ID, Entrant2ID,
                   Entrant1Wins, Entrant2Wins, WinnerEntrantID, Status, TimeCalledAt
            FROM TournamentMatches WHERE TournamentID = ?
            ORDER BY Stage DESC, GroupNumber, RoundNumber, BracketSlot""",
            headers=['matchId', 'matchUuid', 'stage', 'groupNumber', 'roundNumber', 'bracketSlot', 'entrant1Id',
                     'entrant2Id', 'entrant1Wins', 'entrant2Wins', 'winnerEntrantId', 'status', 'timeCalledAt'],
            params=(tournament_id,)),
        sql.select("""
            SELECT tg.MatchID, g.GameID, w.PlayerID, g.CreateDate
            FROM TournamentGames tg
            JOIN Games g ON g.GameID = tg.GameID
            LEFT JOIN GameDetails w ON w.GameID = g.GameID AND w.DeckID = g.WinningDeckID
            WHERE tg.TournamentID = ? AND tg.MatchID IS NOT NULL
            ORDER BY g.CreateDate, g.GameID""",
            headers=['matchId', 'gameId', 'winnerPlayerId', 'createDate'], params=(tournament_id,)),
        sql.select("""
            SELECT gd.GameID, gd.PlayerID, gd.LifeTotal
            FROM TournamentGames tg
            JOIN GameDetails gd ON gd.GameID = tg.GameID
            WHERE tg.TournamentID = ? AND tg.MatchID IS NOT NULL""",
            headers=['gameId', 'playerId', 'lifeTotal'], params=(tournament_id,)),
    )
    players_by_entrant = defaultdict(list)
    for p in players:
        players_by_entrant[p['entrantId']].append({'playerId': p['playerId'], 'deckId': p['deckId']})
    for e in entrants:
        e['players'] = players_by_entrant[e['entrantId']]
    life = defaultdict(dict)
    for s in seats:
        life[s['gameId']][s['playerId']] = s['lifeTotal']
    for g in games:
        g['life'] = life[g['gameId']]
    return {'tournament': rows[0], 'entrants': entrants, 'matches': matches, 'games': games}


def _update(table: str, key_column: str, key: int, columns: dict, changes: dict, actor: str) -> tuple:
    sets = ', '.join(f"{columns[k]} = ?" for k in changes)
    return (f"UPDATE {table} SET {sets}, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE {key_column} = ?",
            (*changes.values(), actor, key))


def _touch(tournament_id: int, actor: str, status: str = None) -> tuple:
    if status:
        return ("UPDATE Tournaments SET Status = ?, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE TournamentID = ?",
                (status, actor, tournament_id))
    return ("UPDATE Tournaments SET UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE TournamentID = ?", (actor, tournament_id))


def _set_decks_active(tournament_id: int, active: bool, actor: str) -> tuple:
    """Only the decks the event made, never a player's own."""
    return ("UPDATE Decks SET Active = ?, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE TournamentID = ? AND Active <> ?",
            (int(active), actor, tournament_id, int(active)))


def _insert_match(tournament_id: int, m: dict, actor: str) -> tuple:
    return ("""INSERT INTO TournamentMatches (MatchUUID, TournamentID, Stage, GroupNumber, RoundNumber, BracketSlot,
                   Entrant1ID, Entrant2ID, Status, CreateDate, CreatorID, UpdateDate, UpdatorID)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?, CURRENT_TIMESTAMP, ?)""",
            (str(uuid.uuid4()), tournament_id, m['stage'], m['groupNumber'], m['roundNumber'], m['bracketSlot'],
             m['entrant1Id'], m['entrant2Id'], m['status'], actor, actor))


async def _recompute(tournament_id: int, actor: str) -> dict | None:
    data = await load_tournament(tournament_id)
    if not data or data['tournament']['status'] not in (LIVE, COMPLETE):
        return None
    t = data['tournament']
    state = compute(t, data['entrants'], data['matches'], data['games'])
    statements = []
    for m in data['matches']:
        changes = {k: v for k, v in state['matches'][m['matchId']].items() if m[k] != v}
        if changes:
            statements.append(_update('TournamentMatches', 'MatchID', m['matchId'], _MATCH_COLUMNS, changes, actor))
    statements += [_insert_match(tournament_id, m, actor) for m in state['newMatches']]
    for e in data['entrants']:
        changes = {k: v for k, v in state['entrants'][e['entrantId']].items() if e[k] != v}
        if changes:
            statements.append(_update('TournamentEntrants', 'EntrantID', e['entrantId'], _ENTRANT_COLUMNS, changes, actor))
    if statements or state['status'] != t['status']:
        statements.append(_touch(tournament_id, actor, state['status'] if state['status'] != t['status'] else None))
        if state['status'] != t['status']:
            statements.append(_set_decks_active(tournament_id, state['status'] == LIVE, actor))
        if not await sql.exec_transaction(statements):
            raise SystemError(f"Couldn't save TournamentID={tournament_id}'s results")
        logger.info(f"Tournaments | TournamentID={tournament_id} | Saved {len(statements)} change(s), Status={state['status']}")
    return state


async def recompute_tournament(tournament_id: int, actor: str = ACTOR) -> dict | None:
    """Recomputes a Live or Complete event from its games and saves what changed. Returns the
    computed state (see compute), or None for a missing, Draft or Deleted event."""
    async with _lock:
        return await _recompute(tournament_id, actor)


async def tournament_state(tournament_id: int) -> dict | None:
    """The event as stored, with its standings, ranking and warnings computed. Saves nothing."""
    data = await load_tournament(tournament_id)
    if not data:
        return None
    if not data['matches']:
        return {**data, 'standings': {}, 'ranking': [], 'groupsComplete': False, 'ties': [], 'warnings': []}
    state = compute(data['tournament'], data['entrants'], data['matches'], data['games'])
    return {**data, **{k: state[k] for k in ('standings', 'ranking', 'groupsComplete', 'ties', 'warnings')}}


# ── Setup ────────────────────────────────────────────────────────

async def entrant_size(game_format_id: int) -> int:
    """Players per entrant: 1 for a duel format, half the table for a team format. Raises
    ValueError for any other format, such as a Commander pod."""
    rows = await sql.select("SELECT PlayerCount, HasTeams FROM GameFormats WHERE GameFormatID = ?",
                            headers=['playerCount', 'hasTeams'], params=(game_format_id,))
    if not rows:
        raise ValueError(f"GameFormatID={game_format_id} Not Found")
    count, teams = rows[0]['playerCount'], rows[0]['hasTeams']
    if teams and count % 2 == 0:
        return count // 2
    if not teams and count == 2:
        return 1
    raise ValueError("Events need a two-sided format: a duel, or two teams")


def _check_settings(best_of: int, group_count: int, playoff_size: int) -> None:
    if best_of not in BEST_OF:
        raise ValueError(f"Best of must be one of {BEST_OF}")
    if playoff_size not in PLAYOFF_SIZES:
        raise ValueError(f"Top {playoff_size} can't advance. Pick one of {PLAYOFF_SIZES}")
    if group_count < 1:
        raise ValueError("An event needs at least one group")


def _check_limited(limited_type: str | None, set_code: str | None) -> None:
    if limited_type is None and set_code is None:
        return
    if limited_type is None:
        raise ValueError("Only a draft or sealed event has a set code")
    if limited_type not in LIMITED_TYPES:
        raise ValueError(f"The event type must be one of {tuple(LIMITED_TYPES)}")
    if not set_code or not _SET_CODE.fullmatch(set_code):
        raise ValueError("A draft or sealed event needs a set code: 2 to 10 letters or numbers, such as BLB")


def limited_label(tournament: dict) -> str | None:
    """'Sealed · BLB' for a draft or sealed event, else None."""
    kind = LIMITED_TYPES.get(tournament.get('limitedType'))
    return f"{kind} · {tournament['setCode']}" if kind else None


async def create_tournament(name: str, game_format_id: int, start_date, best_of: int, group_count: int,
                            playoff_size: int, limited_type: str = None, set_code: str = None, actor: str = ACTOR) -> int:
    """Creates a Draft event and returns its TournamentID."""
    _check_settings(best_of, group_count, playoff_size)
    _check_limited(limited_type, set_code)
    await entrant_size(game_format_id)
    tournament_id = await sql.insert_returning_id(
        'Tournaments', {'TournamentUUID': str(uuid.uuid4()), 'Name': name, 'GameFormatID': game_format_id,
                        'StartDate': start_date, 'Status': DRAFT, 'BestOf': best_of, 'GroupCount': group_count,
                        'PlayoffSize': playoff_size, 'LimitedType': limited_type, 'SetCode': set_code, 'CreatorID': actor, 'UpdatorID': actor},
        'TournamentID', now_columns=['CreateDate', 'UpdateDate'])
    if tournament_id is None:
        raise SystemError("Couldn't create the event")
    return tournament_id


async def add_entrant(tournament_id: int, name: str, players: list[tuple], actor: str = ACTOR) -> int:
    """Adds an entrant to a Draft event and returns its EntrantID. players are (PlayerID, DeckID or
    None) pairs: one for a duel format, a full team for a team format."""
    data = await load_tournament(tournament_id)
    if not data:
        raise ValueError(f"TournamentID={tournament_id} Not Found")
    if data['tournament']['status'] != DRAFT:
        raise ValueError("Entrants can only change before the event starts")
    size = await entrant_size(data['tournament']['gameFormatId'])
    player_ids = [p for p, _ in players]
    if len(player_ids) != size or len(set(player_ids)) != size:
        raise ValueError(f"Each entrant needs {size} different player(s)")
    taken = {p['playerId'] for e in data['entrants'] for p in e['players']} & set(player_ids)
    if taken:
        raise ValueError(f"PlayerID(s) {sorted(taken)} already have an entrant in this event")
    entry_order = max((e['entryOrder'] for e in data['entrants']), default=0) + 1
    try:
        async with db.transaction() as crsr:
            await crsr.execute(
                db.insert_returning_id_sql('TournamentEntrants', ['EntrantUUID', 'TournamentID', 'Name', 'EntryOrder',
                                                                  'GroupNumber', 'CreatorID', 'UpdatorID'], 'EntrantID',
                                           now_columns=['CreateDate', 'UpdateDate']),
                (str(uuid.uuid4()), tournament_id, name, entry_order, 1, actor, actor))
            entrant_id = int((await crsr.fetchone())[0])
            for player_id, deck_id in players:
                await crsr.execute(
                    "INSERT INTO TournamentEntrantPlayers (EntrantID, PlayerID, DeckID, CreateDate, CreatorID, UpdateDate, "
                    "UpdatorID) VALUES (?, ?, ?, CURRENT_TIMESTAMP, ?, CURRENT_TIMESTAMP, ?)",
                    (entrant_id, player_id, deck_id, actor, actor))
            await crsr.execute(*_touch(tournament_id, actor))
    except Exception as exc:
        logger.error(f"Tournaments | add entrant to TournamentID={tournament_id} | {exc}")
        raise SystemError(f"Couldn't add the entrant to TournamentID={tournament_id}")
    return entrant_id


_SETTING_COLUMNS = {'name': 'Name', 'startDate': 'StartDate', 'gameFormatId': 'GameFormatID', 'bestOf': 'BestOf',
                    'groupCount': 'GroupCount', 'playoffSize': 'PlayoffSize', 'limitedType': 'LimitedType',
                    'setCode': 'SetCode'}
_DRAFT_SETTINGS = {'gameFormatId', 'bestOf', 'groupCount', 'playoffSize', 'limitedType', 'setCode'}


async def update_tournament(tournament_id: int, changes: dict, actor: str = ACTOR) -> None:
    """Staff edit an event's settings (keys of _SETTING_COLUMNS). The name and date can change
    any time. Everything else only changes before it starts."""
    async with _lock:
        data = await load_tournament(tournament_id)
        if not data or data['tournament']['status'] == DELETED:
            raise ValueError(f"TournamentID={tournament_id} Not Found")
        t = data['tournament']
        changes = {k: v for k, v in changes.items() if t[k] != v}
        if not changes:
            return
        if t['status'] != DRAFT and changes.keys() & _DRAFT_SETTINGS:
            raise ValueError("Only the name and date can change once the event starts")
        _check_settings(changes.get('bestOf', t['bestOf']), changes.get('groupCount', t['groupCount']),
                        changes.get('playoffSize', t['playoffSize']))
        _check_limited(changes.get('limitedType', t['limitedType']), changes.get('setCode', t['setCode']))
        if 'gameFormatId' in changes:
            size = await entrant_size(changes['gameFormatId'])
            if any(len(e['players']) != size for e in data['entrants']):
                raise ValueError(f"That format needs {size} player(s) per entrant. Remove the entrants that don't fit first")
        if not await sql.exec_transaction([_update('Tournaments', 'TournamentID', tournament_id, _SETTING_COLUMNS, changes, actor)]):
            raise SystemError(f"Couldn't save TournamentID={tournament_id}'s settings")


async def delete_tournament(tournament_id: int, actor: str = ACTOR) -> None:
    """Staff delete an event. Its row stays, as Deleted, so the Central sync can pass the delete
    on. Its games leave it, so they can count toward another event."""
    async with _lock:
        rows = await sql.select("SELECT Status FROM Tournaments WHERE TournamentID = ?",
                                headers=['status'], params=(tournament_id,))
        if not rows or rows[0]['status'] == DELETED:
            raise ValueError(f"TournamentID={tournament_id} Not Found")
        if not await sql.exec_transaction([("DELETE FROM TournamentGames WHERE TournamentID = ?", (tournament_id,)),
                                           _set_decks_active(tournament_id, False, actor),
                                           _touch(tournament_id, actor, DELETED)]):
            raise SystemError(f"Couldn't delete TournamentID={tournament_id}")
        logger.info(f"Tournaments | TournamentID={tournament_id} deleted by {actor}")


async def end_tournament(tournament_id: int, actor: str = ACTOR) -> dict | None:
    """Staff end a Live event before its final, such as when players leave early. It shows as
    Complete with no champion, keeps its results, and builds no playoff. reopen_tournament undoes
    it. Returns the event's recomputed state."""
    async with _lock:
        rows = await sql.select("SELECT Status FROM Tournaments WHERE TournamentID = ?",
                                headers=['status'], params=(tournament_id,))
        if not rows or rows[0]['status'] == DELETED:
            raise ValueError(f"TournamentID={tournament_id} Not Found")
        if rows[0]['status'] != LIVE:
            raise ValueError(f"The event is {rows[0]['status']}, not Live")
        if not await sql.exec_transaction([
                ("UPDATE Tournaments SET Status = ?, EndDate = CAST(CURRENT_TIMESTAMP AS date), UpdateDate = CURRENT_TIMESTAMP, "
                 "UpdatorID = ? WHERE TournamentID = ?", (COMPLETE, actor, tournament_id)),
                _set_decks_active(tournament_id, False, actor)]):
            raise SystemError(f"Couldn't end TournamentID={tournament_id}")
        logger.info(f"Tournaments | TournamentID={tournament_id} ended by {actor}")
        return await _recompute(tournament_id, actor)


async def reopen_tournament(tournament_id: int, actor: str = ACTOR) -> dict | None:
    """Takes back staff ending an event: it goes Live again and carries on from its results. An
    event whose final was played goes straight back to Complete. Returns the recomputed state."""
    async with _lock:
        rows = await sql.select("SELECT Status, EndDate FROM Tournaments WHERE TournamentID = ?",
                                headers=['status', 'endDate'], params=(tournament_id,))
        if not rows or rows[0]['status'] == DELETED:
            raise ValueError(f"TournamentID={tournament_id} Not Found")
        if rows[0]['status'] != COMPLETE:
            raise ValueError(f"The event is {rows[0]['status']}, not Complete")
        if not await sql.exec_transaction([
                ("UPDATE Tournaments SET Status = ?, EndDate = NULL, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? "
                 "WHERE TournamentID = ?", (LIVE, actor, tournament_id)),
                _set_decks_active(tournament_id, True, actor)]):
            raise SystemError(f"Couldn't reopen TournamentID={tournament_id}")
        logger.info(f"Tournaments | TournamentID={tournament_id} reopened by {actor}")
        return await _recompute(tournament_id, actor)


async def _entrant(entrant_id: int) -> dict:
    rows = await sql.select("""
        SELECT te.TournamentID, te.EntryOrder, t.Status
        FROM TournamentEntrants te
        JOIN Tournaments t ON t.TournamentID = te.TournamentID
        WHERE te.EntrantID = ?""",
        headers=['tournamentId', 'entryOrder', 'status'], params=(entrant_id,))
    if not rows or rows[0]['status'] == DELETED:
        raise ValueError(f"EntrantID={entrant_id} Not Found")
    return rows[0]


async def rename_entrant(entrant_id: int, name: str, actor: str = ACTOR) -> None:
    e = await _entrant(entrant_id)
    if not await sql.exec_transaction([
            ("UPDATE TournamentEntrants SET Name = ?, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE EntrantID = ?",
             (name, actor, entrant_id)),
            _touch(e['tournamentId'], actor)]):
        raise SystemError(f"Couldn't rename EntrantID={entrant_id}")


async def remove_entrant(entrant_id: int, actor: str = ACTOR) -> None:
    """Takes an entrant out of a Draft event."""
    async with _lock:
        e = await _entrant(entrant_id)
        if e['status'] != DRAFT:
            raise ValueError("Entrants can only change before the event starts")
        if not await sql.exec_transaction([
                ("DELETE FROM TournamentEntrantPlayers WHERE EntrantID = ?", (entrant_id,)),
                ("DELETE FROM TournamentEntrants WHERE EntrantID = ?", (entrant_id,)),
                _touch(e['tournamentId'], actor)]):
            raise SystemError(f"Couldn't remove EntrantID={entrant_id}")


async def move_entrant(entrant_id: int, offset: int, actor: str = ACTOR) -> None:
    """Swaps a Draft event's entrant with the one above (offset -1) or below (+1) it in the entry
    order, which decides the groups and the pairings."""
    async with _lock:
        e = await _entrant(entrant_id)
        if e['status'] != DRAFT:
            raise ValueError("Entrants can only change before the event starts")
        up = offset < 0
        rows = await sql.select(f"""
            SELECT EntrantID, EntryOrder FROM TournamentEntrants
            WHERE TournamentID = ? AND EntryOrder {'<' if up else '>'} ?
            ORDER BY EntryOrder {'DESC' if up else 'ASC'}, EntrantID
            OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY""",
            headers=['entrantId', 'entryOrder'], params=(e['tournamentId'], e['entryOrder']))
        if not rows:
            return
        swap = "UPDATE TournamentEntrants SET EntryOrder = ?, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE EntrantID = ?"
        if not await sql.exec_transaction([(swap, (rows[0]['entryOrder'], actor, entrant_id)),
                                           (swap, (e['entryOrder'], actor, rows[0]['entrantId'])),
                                           _touch(e['tournamentId'], actor)]):
            raise SystemError(f"Couldn't move EntrantID={entrant_id}")


def deck_names(player: dict, event_part: str, taken: set[str]) -> tuple[str, str | None]:
    """A player's event deck: its Name, and its CentralName or None when Central gets the same. Both
    go by the username. A player with no account has none, and PlayerName can be a real name, which
    Central never shows, so there the name is the event's part alone. taken: the lowercased names of
    the player's other decks; a repeat gets (2), (3) and so on."""
    base, n = f"{player['username'] or player['playerName']} - {event_part}", 1
    while (name := base if n == 1 else f"{base} ({n})").lower() in taken:
        n += 1
    if player['username']:
        return name, None
    return name, event_part if n == 1 else f"{event_part} ({n})"


async def planned_decks(data: dict) -> list[dict]:
    """The decks a draft or sealed event (load_tournament's data) makes when it starts: one for each
    player who hasn't got one set. Empty for any other event."""
    t = data['tournament']
    waiting = [(e['entrantId'], p['playerId']) for e in data['entrants'] for p in e['players'] if p['deckId'] is None]
    if not t['limitedType'] or not waiting:
        return []
    marks = ','.join('?' for _ in waiting)
    ids = tuple(p for _, p in waiting)
    rows, owned = await asyncio.gather(
        sql.select(f"""
            SELECT p.PlayerID, p.PlayerName,
                   (SELECT u.Username FROM APIUsers u WHERE u.PlayerID = p.PlayerID ORDER BY u.UserID
                    OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY)
            FROM Players p WHERE p.PlayerID IN ({marks})""",
            headers=['playerId', 'playerName', 'username'], params=ids),
        sql.select(f"SELECT OwnerID, Name FROM Decks WHERE OwnerID IN ({marks})", headers=['ownerId', 'name'], params=ids))
    players = {r['playerId']: r for r in rows}
    taken = defaultdict(set)
    for r in owned:
        taken[r['ownerId']].add(r['name'].lower())
    event_part = f"{t['setCode']} {LIMITED_TYPES[t['limitedType']]} {t['startDate']:%Y-%m-%d}"
    decks = []
    for entrant_id, player_id in waiting:
        name, central_name = deck_names(players[player_id], event_part, taken[player_id])
        decks.append({'entrantId': entrant_id, 'playerId': player_id, 'name': name, 'centralName': central_name})
    return decks


async def start_tournament(tournament_id: int, actor: str = ACTOR) -> None:
    """Starts a Draft event: splits the entrants into groups by entry order, makes every group
    round, and sets it Live. A draft or sealed event also makes its players' decks (planned_decks).
    All of it or none."""
    async with _lock:
        data = await load_tournament(tournament_id)
        if not data:
            raise ValueError(f"TournamentID={tournament_id} Not Found")
        t, entrants = data['tournament'], data['entrants']
        if t['status'] != DRAFT:
            raise ValueError(f"The event is {t['status']}, not Draft")
        size = await entrant_size(t['gameFormatId'])
        if any(len(e['players']) != size for e in entrants):
            raise ValueError(f"Every entrant needs {size} player(s)")
        if len(entrants) < 2 * t['groupCount']:
            raise ValueError(f"{t['groupCount']} group(s) need at least {2 * t['groupCount']} entrants")
        if t['playoffSize'] > len(entrants):
            raise ValueError(f"Top {t['playoffSize']} can't advance from {len(entrants)} entrants")
        groups = split_groups([e['entrantId'] for e in entrants], t['groupCount'])
        statements = [("UPDATE TournamentEntrants SET GroupNumber = ?, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE EntrantID = ?",
                       (g, actor, e)) for g, ids in enumerate(groups, start=1) for e in ids]
        statements += [_insert_match(tournament_id, m, actor) for m in group_matches(groups)]
        statements.append(_touch(tournament_id, actor, LIVE))
        decks = await planned_decks(data)
        try:
            async with db.transaction() as crsr:
                for d in decks:
                    # ArchidektID 1 is "no Archidekt deck".
                    await crsr.execute(
                        db.insert_returning_id_sql(
                            'Decks', ['Name', 'CentralName', 'Description', 'GameFormatID', 'Active', 'ArchidektID', 'OwnerID',
                                      'TournamentID', 'DeckUUID', 'CreatorID', 'UpdatorID'], 'DeckID',
                            now_columns=['CreateDate', 'UpdateDate']),
                        (d['name'], d['centralName'], '', t['gameFormatId'], 1, 1, d['playerId'], tournament_id,
                         str(uuid.uuid4()), actor, actor))
                    deck_id = int((await crsr.fetchone())[0])
                    await crsr.execute("UPDATE TournamentEntrantPlayers SET DeckID = ?, UpdateDate = CURRENT_TIMESTAMP, "
                                       "UpdatorID = ? WHERE EntrantID = ? AND PlayerID = ?",
                                       (deck_id, actor, d['entrantId'], d['playerId']))
                for query, params in statements:
                    await crsr.execute(query, params)
        except Exception as exc:
            logger.error(f"Tournaments | start TournamentID={tournament_id} | {exc}")
            raise SystemError(f"Couldn't start TournamentID={tournament_id}")
        if decks:
            logger.info(f"Tournaments | TournamentID={tournament_id} | Made {len(decks)} deck(s)")


async def call_time(match_id: int, called: bool = True, actor: str = ACTOR) -> dict | None:
    """Staff call time on a match (or take the call back): the side ahead wins it, and level games
    draw a group match. Returns the event's recomputed state."""
    rows = await sql.select("SELECT TournamentID FROM TournamentMatches WHERE MatchID = ?",
                            headers=['tournamentId'], params=(match_id,))
    if not rows:
        raise ValueError(f"MatchID={match_id} Not Found")
    async with _lock:
        if not await sql.exec_transaction([
                (f"UPDATE TournamentMatches SET TimeCalledAt = {'CURRENT_TIMESTAMP' if called else 'NULL'}, UpdateDate = CURRENT_TIMESTAMP, "
                 f"UpdatorID = ? WHERE MatchID = ?", (actor, match_id)),
                _touch(rows[0]['tournamentId'], actor)]):
            raise SystemError(f"Couldn't call time on MatchID={match_id}")
        return await _recompute(rows[0]['tournamentId'], actor)


async def set_staff_tiebreak(entrant_id: int, tiebreak: int | None, actor: str = ACTOR) -> dict | None:
    """Staff settle a tie the rules can't: among tied entrants, the lowest StaffTiebreak ranks
    first. Returns the event's recomputed state."""
    rows = await sql.select("SELECT TournamentID FROM TournamentEntrants WHERE EntrantID = ?",
                            headers=['tournamentId'], params=(entrant_id,))
    if not rows:
        raise ValueError(f"EntrantID={entrant_id} Not Found")
    async with _lock:
        if not await sql.exec_transaction([
                ("UPDATE TournamentEntrants SET StaffTiebreak = ?, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE EntrantID = ?",
                 (tiebreak, actor, entrant_id)),
                _touch(rows[0]['tournamentId'], actor)]):
            raise SystemError(f"Couldn't save EntrantID={entrant_id}'s tiebreak")
        return await _recompute(rows[0]['tournamentId'], actor)


async def order_tie(tournament_id: int, entrant_ids: list[int], actor: str = ACTOR) -> dict | None:
    """Staff put a tie the rules can't settle in order, best first. Each tied entrant's
    StaffTiebreak becomes one of the places the tie holds in the event's ranking, so a later tie
    between some of them and another group's entrants can't undo this order. Returns the event's
    recomputed state."""
    async with _lock:
        data = await load_tournament(tournament_id)
        if not data or data['tournament']['status'] not in (LIVE, COMPLETE):
            raise ValueError(f"TournamentID={tournament_id} has no ties to break")
        state = compute(data['tournament'], data['entrants'], data['matches'], data['games'])
        if not any(set(t['entrantIds']) == set(entrant_ids) for t in state['ties']) or len(set(entrant_ids)) != len(entrant_ids):
            raise ValueError("Those entrants aren't a tie the rules left open")
        position = {e: i + 1 for i, e in enumerate(state['ranking'])}
        places = sorted(position[e] for e in entrant_ids)
        statements = [("UPDATE TournamentEntrants SET StaffTiebreak = ?, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE EntrantID = ?",
                       (place, actor, e)) for e, place in zip(entrant_ids, places)]
        if not await sql.exec_transaction(statements + [_touch(tournament_id, actor)]):
            raise SystemError(f"Couldn't save TournamentID={tournament_id}'s tie order")
        return await _recompute(tournament_id, actor)


async def clear_tiebreaks(tournament_id: int, actor: str = ACTOR) -> dict | None:
    """Takes back every tie order staff set in an event. Returns the event's recomputed state."""
    async with _lock:
        if not await sql.exec_transaction([
                ("UPDATE TournamentEntrants SET StaffTiebreak = NULL, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? "
                 "WHERE TournamentID = ? AND StaffTiebreak IS NOT NULL", (actor, tournament_id)),
                _touch(tournament_id, actor)]):
            raise SystemError(f"Couldn't clear TournamentID={tournament_id}'s tie orders")
        return await _recompute(tournament_id, actor)


# ── Attaching games ──────────────────────────────────────────────

async def tournament_for_game(game_id: int) -> int | None:
    rows = await sql.select("SELECT TournamentID FROM TournamentGames WHERE GameID = ?",
                            headers=['tournamentId'], params=(game_id,))
    return rows[0]['tournamentId'] if rows else None


async def _game_seats(game_id: int) -> dict:
    rows = await sql.select("SELECT PlayerID, Team FROM GameDetails WHERE GameID = ?",
                            headers=['playerId', 'team'], params=(game_id,))
    return {r['playerId']: r['team'] for r in rows}


async def _find_open_match(game_id: int, game_format_id: int) -> dict | None:
    """The one open match, in a Live event of the game's format, between the two entrants who
    played the game. A pair has at most one open match at a time: the playoff only starts once
    the group stage is done."""
    seats = await _game_seats(game_id)
    if not seats:
        return None
    marks = ','.join('?' for _ in seats)
    rows = await sql.select(f"""
        SELECT te.TournamentID, te.EntrantID, tep.PlayerID
        FROM Tournaments t
        JOIN TournamentEntrants te ON te.TournamentID = t.TournamentID
        JOIN TournamentEntrantPlayers tep ON tep.EntrantID = te.EntrantID
        WHERE t.Status = ? AND t.GameFormatID = ?
          AND te.EntrantID IN (SELECT EntrantID FROM TournamentEntrantPlayers WHERE PlayerID IN ({marks}))""",
        headers=['tournamentId', 'entrantId', 'playerId'], params=(LIVE, game_format_id, *seats))
    by_tournament = defaultdict(lambda: defaultdict(set))
    for r in rows:
        by_tournament[r['tournamentId']][r['entrantId']].add(r['playerId'])
    found = []
    for tournament_id, entrants in by_tournament.items():
        pair = entrants_for_game(seats, entrants)
        if not pair:
            continue
        a, b = pair
        found += await sql.select("""
            SELECT MatchID, TournamentID FROM TournamentMatches
            WHERE TournamentID = ? AND Status = ?
              AND ((Entrant1ID = ? AND Entrant2ID = ?) OR (Entrant1ID = ? AND Entrant2ID = ?))""",
            headers=['matchId', 'tournamentId'], params=(tournament_id, OPEN, a, b, b, a))
    if len(found) > 1:
        logger.info(f"Tournaments | GameID={game_id} fits {len(found)} open matches; leaving it for staff | {found}")
        return None
    return found[0] if found else None


async def _attach(game_id: int, tournament_id: int, match_id: int, actor: str) -> None:
    if not await sql.exec_transaction([
            ("""INSERT INTO TournamentGames (TournamentID, GameID, MatchID, CreateDate, CreatorID, UpdateDate, UpdatorID)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP, ?, CURRENT_TIMESTAMP, ?)""", (tournament_id, game_id, match_id, actor, actor)),
            _touch(tournament_id, actor)]):
        raise SystemError(f"Couldn't attach GameID={game_id} to MatchID={match_id}")
    logger.info(f"Tournaments | GameID={game_id} attached to MatchID={match_id} (TournamentID={tournament_id})")


async def game_changed(game_id: int, actor: str = ACTOR) -> int | None:
    """Runs after any write that can change a game's result. A game already in an event has its
    event recomputed. A finished game that isn't attaches to its open match, if it has exactly
    one. Returns the event's TournamentID, if any."""
    async with _lock:
        rows = await sql.select("""
            SELECT g.GameFormatID, g.WinningDeckID, tg.TournamentID
            FROM Games g
            LEFT JOIN TournamentGames tg ON tg.GameID = g.GameID
            WHERE g.GameID = ?""",
            headers=['gameFormatId', 'winningDeckId', 'tournamentId'], params=(game_id,))
        if not rows:
            return None
        game = rows[0]
        if game['tournamentId'] is not None:
            await _recompute(game['tournamentId'], actor)
            return game['tournamentId']
        if game['winningDeckId'] is None:
            return None
        match = await _find_open_match(game_id, game['gameFormatId'])
        if not match:
            return None
        await _attach(game_id, match['tournamentId'], match['matchId'], actor)
        await _recompute(match['tournamentId'], actor)
        return match['tournamentId']


async def attach_game(game_id: int, match_id: int, actor: str = ACTOR) -> dict | None:
    """Staff attach a game to a match by hand. The game's players must be exactly the match's two
    entrants, split into the same teams. Returns the event's recomputed state."""
    async with _lock:
        if await tournament_for_game(game_id) is not None:
            raise ValueError(f"GameID={game_id} is already in an event. Detach it first")
        rows = await sql.select("SELECT TournamentID, Entrant1ID, Entrant2ID, Status FROM TournamentMatches WHERE MatchID = ?",
                                headers=['tournamentId', 'entrant1Id', 'entrant2Id', 'status'], params=(match_id,))
        if not rows:
            raise ValueError(f"MatchID={match_id} Not Found")
        match = rows[0]
        if match['status'] in (PENDING, BYE):
            raise ValueError(f"MatchID={match_id} has no opponents to play yet")
        players = await sql.select("SELECT EntrantID, PlayerID FROM TournamentEntrantPlayers WHERE EntrantID IN (?, ?)",
                                   headers=['entrantId', 'playerId'], params=(match['entrant1Id'], match['entrant2Id']))
        entrants = defaultdict(set)
        for p in players:
            entrants[p['entrantId']].add(p['playerId'])
        if entrants_for_game(await _game_seats(game_id), entrants) is None:
            raise ValueError(f"GameID={game_id}'s players aren't this match's two sides")
        await _attach(game_id, match['tournamentId'], match_id, actor)
        return await _recompute(match['tournamentId'], actor)


async def detach_game(game_id: int, actor: str = ACTOR) -> dict | None:
    """Staff take a game out of its event. Returns the event's recomputed state."""
    async with _lock:
        tournament_id = await tournament_for_game(game_id)
        if tournament_id is None:
            raise ValueError(f"GameID={game_id} isn't in an event")
        if not await sql.exec_transaction([("DELETE FROM TournamentGames WHERE GameID = ?", (game_id,)),
                                           _touch(tournament_id, actor)]):
            raise SystemError(f"Couldn't detach GameID={game_id}")
        return await _recompute(tournament_id, actor)


# ── Reads for the pages ──────────────────────────────────────────

async def list_tournaments() -> list[dict]:
    """Every event but the deleted ones, newest first, with its entrant count and champion."""
    return await sql.select("""
        SELECT t.TournamentID, t.Name, t.Status, t.StartDate, t.GameFormatID, gf.GameFormatName, gf.HasTeams,
               t.BestOf, t.GroupCount, t.PlayoffSize, t.LimitedType, t.SetCode,
               (SELECT COUNT(*) FROM TournamentEntrants te WHERE te.TournamentID = t.TournamentID),
               (SELECT te.Name FROM TournamentEntrants te WHERE te.TournamentID = t.TournamentID AND te.Placement = 1
                ORDER BY te.EntrantID OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY)
        FROM Tournaments t
        LEFT JOIN GameFormats gf ON gf.GameFormatID = t.GameFormatID
        WHERE t.Status <> ?
        ORDER BY t.StartDate DESC, t.TournamentID DESC""",
        headers=['tournamentId', 'name', 'status', 'startDate', 'gameFormatId', 'gameFormatName', 'hasTeams',
                 'bestOf', 'groupCount', 'playoffSize', 'limitedType', 'setCode', 'entrantCount', 'champion'],
        params=(DELETED,))


def fitting_matches(seats: dict, matches: list[dict], players_of: dict) -> list[dict]:
    """The matches a game could attach to: both sides known, and the game's players exactly
    those two sides, split the same way (see entrants_for_game)."""
    return [m for m in matches
            if m['status'] in (OPEN, COMPLETE) and m['entrant1Id'] is not None and m['entrant2Id'] is not None
            and entrants_for_game(seats, {e: players_of.get(e, set()) for e in (m['entrant1Id'], m['entrant2Id'])})]


async def unattached_games(game_format_id: int, start_date) -> list[dict]:
    """Finished games in the event's format, logged on its date or today, that aren't in any
    event: the ones staff may need to attach by hand. Each has its seats ({PlayerID: team})."""
    rows = await sql.select("""
        SELECT g.GameID, g.CreateDate, w.PlayerID, gd.PlayerID, gd.Team
        FROM Games g
        JOIN GameDetails gd ON gd.GameID = g.GameID
        LEFT JOIN GameDetails w ON w.GameID = g.GameID AND w.DeckID = g.WinningDeckID
        WHERE g.GameFormatID = ? AND g.WinningDeckID IS NOT NULL
          AND CAST(g.CreateDate AS date) IN (?, CAST(CURRENT_TIMESTAMP AS date))
          AND NOT EXISTS (SELECT 1 FROM TournamentGames tg WHERE tg.GameID = g.GameID)
        ORDER BY g.CreateDate DESC, g.GameID DESC, gd.ID""",
        headers=['gameId', 'createDate', 'winnerPlayerId', 'playerId', 'team'],
        params=(game_format_id, start_date))
    games = {}
    for r in rows:
        g = games.setdefault(r['gameId'], {'gameId': r['gameId'], 'createDate': r['createDate'],
                                           'winnerPlayerId': r['winnerPlayerId'], 'seats': {}})
        g['seats'][r['playerId']] = r['team']
    return list(games.values())


async def game_event(game_id: int) -> dict | None:
    """The event a game is in and where in it, for the game page's chip, or None."""
    rows = await sql.select("""
        SELECT t.TournamentID, t.Name, t.GroupCount, tg.RoundName, m.Stage, m.GroupNumber, m.RoundNumber, m.BracketSlot,
               (SELECT MAX(pm.RoundNumber) FROM TournamentMatches pm WHERE pm.TournamentID = t.TournamentID AND pm.Stage = ?)
        FROM TournamentGames tg
        JOIN Tournaments t ON t.TournamentID = tg.TournamentID
        LEFT JOIN TournamentMatches m ON m.MatchID = tg.MatchID
        WHERE tg.GameID = ? AND t.Status <> ?""",
        headers=['tournamentId', 'name', 'groupCount', 'roundName', 'stage', 'groupNumber', 'roundNumber',
                 'bracketSlot', 'playoffRounds'],
        params=(PLAYOFF, game_id, DELETED))
    if not rows:
        return None
    r = rows[0]
    return {'tournamentId': r['tournamentId'], 'name': r['name'], 'where': match_label(r) or r['roundName']}


def match_label(m: dict) -> str | None:
    """A match's place in its event: "Round 2" (with its group when there are several),
    "Semifinal 1", "Final". m has stage, roundNumber and bracketSlot, plus groupCount and
    groupNumber for a group match and playoffRounds for a playoff match."""
    if m.get('stage') == GROUP:
        return f"Round {m['roundNumber']}" + (f" · Group {group_letter(m['groupNumber'])}" if m['groupCount'] > 1 else '')
    if m.get('stage') == PLAYOFF:
        name = playoff_round_name(m['roundNumber'], m['playoffRounds'])
        return {'Semifinals': f"Semifinal {m['bracketSlot']}", 'Quarterfinals': f"Quarterfinal {m['bracketSlot']}"}.get(name, name)
    return None


def group_letter(group_number: int) -> str:
    return chr(ord('A') + group_number - 1)
