"""Unit tests for the event page's view model (API/handlers/event_view.py), fed by the engine's own
results through test_tournaments.Event. No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from datetime import date, datetime, time, timedelta

from API.handlers.event_view import bracket_seed_order, build_event, match_label
from API.handlers.tournaments import DRAFT, LIVE, COMPLETE
from tests.test_tournaments import Event, by_seed


def view_of(event: Event, has_teams=False, status=None, best_of=None):
    """The event as event_pages.view() hands it to build_event, with made-up names and times."""
    standing = {r['entrantId']: r for rows in event.state['standings'].values() for r in rows}
    players_of = {e['entrantId']: [p['playerId'] for p in e['players']] for e in event.entrants}
    start = datetime(2026, 11, 5, 12, 0)
    games_by_match = {}
    for g in event.games:
        games_by_match.setdefault(g['matchId'], []).append(g)
    matches = []
    for m in event.matches:
        games = []
        for g in games_by_match.get(m['matchId'], []):
            winner = next((e for e in (m['entrant1Id'], m['entrant2Id']) if g['winnerPlayerId'] in players_of.get(e, ())), None)
            life = lambda e: max(g['life'][p] for p in players_of[e])
            games.append({'url': f"/games/{g['gameId']}", 'at': start + timedelta(minutes=10 * g['gameId']),
                          'life1': life(m['entrant1Id']), 'life2': life(m['entrant2Id']),
                          'winner': 1 if winner == m['entrant1Id'] else 2 if winner else None})
        matches.append({'key': m['matchId'], 'stage': m['stage'], 'groupNumber': m['groupNumber'], 'roundNumber': m['roundNumber'],
                        'bracketSlot': m['bracketSlot'], 'entrant1': m['entrant1Id'], 'entrant2': m['entrant2Id'],
                        'entrant1Wins': m['entrant1Wins'], 'entrant2Wins': m['entrant2Wins'], 'winner': m['winnerEntrantId'],
                        'status': m['status'], 'timeCalled': m['timeCalledAt'] is not None, 'games': games})
    entrants = [{'key': e['entrantId'], 'name': e['name'] if has_teams else None, 'entryOrder': e['entryOrder'],
                 'groupNumber': e['groupNumber'], 'seed': e['seed'], 'placement': e['placement'],
                 'dropped': e.get('droppedAfterRound') is not None,
                 'players': [{'name': f"P{p['playerId']}", 'colors': 'WU', 'url': None} for p in e['players']],
                 'standing': standing.get(e['entrantId'])} for e in event.entrants]
    t = event.tournament
    return build_event({'name': 'Test Event', 'status': status or t['status'], 'startDate': date(2026, 11, 5),
                        'formatName': 'Standard', 'hasTeams': has_teams, 'bestOf': best_of or t['bestOf'],
                        'groupCount': t['groupCount'], 'playoffSize': t['playoffSize'],
                        'pairing': t.get('pairing'), 'roundCount': t.get('roundCount')}, entrants, matches)


class BracketTests(unittest.TestCase):

    def test_projected_eight(self):
        e = Event(8, playoff_size=8)
        v = view_of(e)
        self.assertEqual([r['name'] for r in v['bracket']], ['Quarterfinals', 'Semifinals', 'Final'])
        firsts = [[row['seed'] for row in m['rows']] for m in v['bracket'][0]['matches']]
        self.assertEqual(firsts, [[1, 8], [4, 5], [2, 7], [3, 6]])
        self.assertEqual([row['placeholder'] for row in v['bracket'][1]['matches'][1]['rows']],
                         ['Winner of quarterfinal 3', 'Winner of quarterfinal 4'])
        self.assertIn('1 v 8, 4 v 5, 2 v 7 and 3 v 6', v['playoffNote'])
        self.assertIn('quarterfinal losers 5th', v['playoffNote'])

    def test_labels(self):
        self.assertEqual(match_label('Group', 2, 1, group_count=2, group_number=2), 'Round 2 · Group B')
        self.assertEqual(match_label('Playoff', 1, 2, playoff_rounds=2), 'Semifinal 2')
        self.assertEqual(match_label('Playoff', 2, 1, playoff_rounds=2), 'Final')
        self.assertEqual(bracket_seed_order(4), [1, 4, 2, 3])


class LiveTests(unittest.TestCase):

    def test_round_in_play(self):
        e = Event(4)
        e.play(1, 4, 1)
        v = view_of(e)
        self.assertEqual(v['pill'], {'text': 'Live · Round 1 in play', 'kind': 'live'})
        rounds = v['groups'][0]['rounds']
        self.assertTrue(rounds[0]['state']['live'])
        self.assertEqual(rounds[1]['state']['text'], 'Up next')
        self.assertEqual([m['state'] for m in rounds[0]['matches']], ['done', 'live'])
        self.assertEqual(v['nowPlaying'][0]['where'], 'Round 1')
        self.assertTrue(v['sub'].startswith('Last result 12:10 PM: P10 beat P40'))
        self.assertEqual(v['groups'][0]['tag'], 'Provisional')

    def test_bye_and_form(self):
        e = Event(3)
        v = view_of(e)
        rows = v['groups'][0]['rows']
        self.assertEqual(len(v['groups'][0]['rounds']), 3)
        self.assertTrue(all(len(r['byes']) == 1 for r in v['groups'][0]['rounds']))
        marks = [f['mark'] for row in rows for f in row['form']]
        self.assertEqual(marks.count('B'), 3)

    def test_best_of_three_scores_are_wins(self):
        e = Event(4, best_of=3)
        e.play(1, 4, 1)
        v = view_of(e)
        card = v['groups'][0]['rounds'][0]['matches'][0]
        self.assertEqual([r['score'] for r in card['rows']], [1, 0])
        self.assertEqual(card['progress'], '1–0')
        self.assertEqual(card['state'], 'live')


class FinishedTests(unittest.TestCase):

    def test_podium_and_champion(self):
        e = Event(4)
        e.finish_groups(by_seed)
        semis = e.playoff(1)
        e.play(*semis[0], semis[0][1])     # the 4 seed beats the 1 seed
        e.play(*semis[1], semis[1][0])
        final = e.playoff(2)[0]
        e.play(*final, final[0])
        v = view_of(e)
        self.assertEqual(v['status'], COMPLETE)
        self.assertEqual(v['pill']['text'], 'Final')
        self.assertEqual(v['champion']['key'], 4)
        self.assertEqual(v['championNote'], '4 seed · groups 0–3 · playoff 2–0')
        self.assertEqual([(p['label'], p['entrant']['key']) for p in v['podium']], [('1st', 4), ('2nd', 2), ('3rd', 1), ('3rd', 3)])
        self.assertTrue(all(r['advanced'] for r in v['groups'][0]['rows']))

    def test_ended_early(self):
        e = Event(4)
        e.play(1, 4, 1)
        v = view_of(e, status=COMPLETE)
        self.assertEqual(v['pill']['text'], 'Ended')
        self.assertEqual(v['groups'][0]['rounds'][1]['state']['text'], 'Not played')
        self.assertFalse(v['nowPlaying'])


class DraftTests(unittest.TestCase):

    def test_upcoming(self):
        v = build_event({'name': 'Draft Night', 'status': DRAFT, 'startDate': date(2026, 11, 12), 'startTime': time(18, 30), 'formatName': '2HG',
                         'hasTeams': True, 'bestOf': 1, 'groupCount': 2, 'playoffSize': 4},
                        [{'key': 1, 'name': 'Team A', 'entryOrder': 1, 'groupNumber': 1, 'seed': None, 'placement': None,
                          'players': [{'name': 'Ann', 'colors': 'G', 'url': '/players/1'}, {'name': 'Bo', 'colors': '', 'url': None}],
                          'standing': None}], [])
        self.assertEqual(v['pill'], {'text': 'Upcoming', 'kind': 'upcoming'})
        self.assertFalse(v['groupsStarted'])
        self.assertEqual(v['chips'], ['Thu, Nov 12, 2026 · 6:30 PM', '2HG', '1 team', '2 groups, then playoff', 'Best of 1', 'Top 4 advance'])
        self.assertEqual(v['entrants'][0]['pips'], [['G'], []])
        self.assertEqual(v['sub'], '1 team entered so far')


if __name__ == '__main__':
    unittest.main()
