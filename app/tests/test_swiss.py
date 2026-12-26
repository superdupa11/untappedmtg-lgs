"""Unit tests for Swiss events: pairing (API/handlers/tournaments.py), their page (event_view.py) and
the matchups page (event_pages.matchups). No database: SwissEvent does what pair_round, start_playoff
and drop_entrant do, in memory.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import random
import unittest
from collections import Counter, defaultdict

from API.handlers.event_pages import matchups
from API.handlers.tournaments import (
    BYE, COMPLETE, GROUP, LIVE, OPEN, PLAYOFF, SWISS, _check_settings, compute, first_swiss_round, most_rounds,
    suggested_rounds, swiss_matches, swiss_points, swiss_round)
from tests.test_event_view import view_of
from tests.test_tournaments import Event


class SwissEvent(Event):

    def __init__(self, count, rounds=None, playoff_size=0, best_of=1, seed=1):
        super().__init__(count, playoff_size=playoff_size, best_of=best_of)
        self.rng = random.Random(seed)
        self.tournament.update(pairing=SWISS, roundCount=rounds or suggested_rounds(count), status=LIVE)
        for e in self.entrants:
            e.update(droppedAfterRound=None, seed=None, placement=None)
        self.matches = []
        self.pair()

    def _add_match(self, m):
        super()._add_match(m)
        self.matches[-1]['matchId'] = self.next_id = getattr(self, 'next_id', 0) + 1

    @property
    def latest(self):
        return max((m['roundNumber'] for m in self.matches if m['stage'] == GROUP), default=0)

    def pair(self):
        number = self.latest + 1
        active = [e['entrantId'] for e in self.entrants if e['droppedAfterRound'] is None]
        points = swiss_points(self.matches, number)
        if number == 1:
            pairs = first_swiss_round(active)
        else:
            met, byes = defaultdict(int), defaultdict(int)
            for m in self.matches:
                if m['status'] == BYE:
                    byes[m['entrant1Id']] += 1
                else:
                    met[frozenset((m['entrant1Id'], m['entrant2Id']))] += 1
            pairs = swiss_round([e for e in self.state['ranking'] if e in active], points, met, byes, self.rng)
        for m in swiss_matches(number, pairs, points):
            self._add_match(m)
        return self.save()

    def start_playoff(self):
        for m in compute(self.tournament, self.entrants, self.matches, self.games, start_playoff=True)['newMatches']:
            self._add_match(m)
        # As _recompute does, the seeds are saved with the bracket.
        for i, e in enumerate([e for e in self.state['ranking'] if self.entrant(e)['droppedAfterRound'] is None]
                              [:self.state['nextStep']['size']], start=1):
            self.entrant(e)['seed'] = i
        return self.save()

    def drop(self, entrant_id):
        playing = any(m['status'] == OPEN and entrant_id in (m['entrant1Id'], m['entrant2Id']) for m in self.matches)
        self.entrant(entrant_id)['droppedAfterRound'] = self.latest - 1 if playing else self.latest
        return self.save()

    def play_round(self, winners=min, life=None):
        for m in [m for m in self.matches if m['roundNumber'] == self.latest and m['stage'] == GROUP]:
            while m['status'] == OPEN:
                a, b = m['entrant1Id'], m['entrant2Id']
                winner = winners(a, b)
                self.play(a, b, winner, life(a, b, winner) if life else None)
        return self.state

    def pairs(self, number):
        return [(m['entrant1Id'], m['entrant2Id']) for m in self.matches if m['stage'] == GROUP and m['roundNumber'] == number]

    def row(self, entrant_id):
        return next(r for r in self.state['standings'][1] if r['entrantId'] == entrant_id)


class SwissPairingTests(unittest.TestCase):

    def test_round_counts(self):
        self.assertEqual([suggested_rounds(n) for n in (2, 4, 5, 8, 9, 16, 17, 32, 33, 64)], [1, 2, 3, 3, 4, 4, 5, 5, 6, 6])
        self.assertEqual([most_rounds(n) for n in (2, 3, 8, 9)], [1, 3, 7, 9])

    def test_round_one_plays_across_the_table(self):
        self.assertEqual(first_swiss_round([1, 2, 3, 4, 5, 6, 7, 8]), [(1, 5), (2, 6), (3, 7), (4, 8)])
        self.assertEqual(first_swiss_round([1, 2, 3, 4, 5]), [(1, 3), (2, 4), (5, None)])

    def test_random_events(self):
        """Whole events with upsets, draws and drops: everyone left plays once a round, no one meets
        twice or has two byes, and nobody plays far from their points."""
        for seed in range(40):
            rng = random.Random(seed)
            count = rng.randint(4, 64)
            e = SwissEvent(count, rounds=min(suggested_rounds(count), most_rounds(count)), seed=seed)
            dropped = set()
            while True:
                number = e.latest
                seated = [x for p in e.pairs(number) for x in p if x is not None]
                self.assertEqual(sorted(seated), sorted(set(range(1, count + 1)) - dropped))
                points = swiss_points(e.matches, number)
                gaps = [abs(points[a] - points[b]) for a, b in e.pairs(number) if b is not None]
                self.assertLessEqual(max(gaps, default=0), 6, (seed, number))
                for m in [m for m in e.matches if m['status'] == OPEN]:
                    a, b = m['entrant1Id'], m['entrant2Id']
                    if rng.random() < 0.08:
                        m['timeCalledAt'] = 'now'
                        e.save()
                    else:
                        winner = rng.choice((a, b))
                        e.play(a, b, winner, {a: rng.randint(0, 20) if winner == a else 0, b: rng.randint(0, 20) if winner == b else 0})
                if number == e.tournament['roundCount']:
                    break
                self.assertEqual(e.state['nextStep'], {'kind': 'round', 'number': number + 1})
                if count - len(dropped) > 12 and rng.random() < 0.3:
                    out = rng.choice(sorted(set(range(1, count + 1)) - dropped))
                    dropped.add(out)
                    e.drop(out)
                e.pair()
            met = Counter(frozenset(p) for n in range(1, e.latest + 1) for p in e.pairs(n) if None not in p)
            byes = Counter(p[0] for n in range(1, e.latest + 1) for p in e.pairs(n) if p[1] is None)
            self.assertEqual(max(met.values()), 1, seed)
            self.assertLessEqual(max(byes.values(), default=0), 1, seed)
            self.assertTrue(e.tournament['status'] == COMPLETE or any(t['blocking'] for t in e.state['ties']))

    def test_full_length_events(self):
        """As many rounds as the field allows, where the first pairing tried often runs into a wall."""
        for count in (4, 5, 6, 7, 8):
            for seed in range(20):
                e = SwissEvent(count, rounds=most_rounds(count), seed=seed)
                e.play_round()
                while e.latest < e.tournament['roundCount']:
                    e.pair()
                    e.play_round()
                byes = Counter(p[0] for n in range(1, e.latest + 1) for p in e.pairs(n) if p[1] is None)
                self.assertLessEqual(sum(byes.values()), count if count % 2 else 0)
                self.assertTrue(all(sum(1 for m in e.matches if x in (m['entrant1Id'], m['entrant2Id'])) == most_rounds(count)
                                    for x in range(1, count + 1)))

    def test_the_bye_goes_to_the_lowest_without_one(self):
        e = SwissEvent(5)
        e.play_round()
        self.assertEqual(e.row(5)['points'], 3)
        lowest = [x for x in e.state['ranking'] if x != 5][-1]
        e.pair()
        self.assertEqual(e.pairs(2)[-1], (lowest, None))

    def test_a_rematch_only_when_nothing_else_is_left(self):
        e = SwissEvent(4, rounds=3)
        e.play_round()
        e.drop(3)
        e.drop(4)
        e.pair()
        self.assertEqual(sorted(e.pairs(2)[0]), [1, 2])
        e.play_round()
        e.pair()
        self.assertEqual(sorted(e.pairs(3)[0]), [1, 2])
        self.assertTrue(any('rematch' in w for w in e.state['warnings']))


class SwissResultTests(unittest.TestCase):

    def test_tiebreakers(self):
        """Checked by hand. 1 beat 3 and 2; 2 beat 4 and lost to 1; 3 lost to 1 and beat 4."""
        e = SwissEvent(4, rounds=2, best_of=3)
        self.assertEqual(e.pairs(1), [(1, 3), (2, 4)])
        for a, b, w in ((1, 3, 1), (1, 3, 3), (1, 3, 1), (2, 4, 2), (2, 4, 2)):
            e.play(a, b, w)
        e.pair()
        self.assertEqual(sorted(map(sorted, e.pairs(2))), [[1, 2], [3, 4]])
        for a, b, w in ((1, 2, 1), (1, 2, 1), (3, 4, 3), (3, 4, 3)):
            e.play(a, b, w)
        # 2 and 3 have 3 points each. Both played 1 (100%) and 4 (0%, counted as 33%).
        self.assertEqual([e.row(x)['opponentWinPct'] for x in (2, 3)], [66.5, 66.5])
        # 2 won 2 of 4 games, 3 won 3 of 5.
        self.assertEqual([e.row(x)['gameWinPct'] for x in (2, 3)], [50.0, 60.0])
        self.assertEqual(e.order(), [1, 3, 2, 4])
        self.assertEqual(e.tournament['status'], COMPLETE)
        self.assertEqual(e.placements(), {1: 1, 3: 2, 2: 3, 4: 4})

    def test_a_bye_is_a_win_but_not_an_opponent(self):
        e = SwissEvent(3)
        self.assertEqual((e.row(3)['points'], e.row(3)['wins'], e.row(3)['opponentWinPct']), (3, 1, 33.0))

    def test_level_after_time_is_a_draw(self):
        e = SwissEvent(4)
        e.match(1, 3)['timeCalledAt'] = 'now'
        e.save()
        self.assertEqual((e.row(1)['points'], e.row(3)['points'], e.row(1)['draws']), (1, 1, 1))

    def test_no_playoff_waits_only_for_a_tie_for_first(self):
        e = SwissEvent(4, rounds=1)
        e.play_round()
        self.assertEqual(e.tournament['status'], LIVE)
        self.assertEqual([t['blocking'] for t in e.state['ties']], [True, False])
        self.assertTrue(any('decide the winner' in w for w in e.state['warnings']))
        e.entrant(1)['staffTiebreak'], e.entrant(2)['staffTiebreak'] = 2, 1
        e.save()
        self.assertEqual((e.tournament['status'], e.placements()[2]), (COMPLETE, 1))

    def test_removing_the_last_result_reopens_the_event(self):
        e = SwissEvent(2)
        e.play_round()
        self.assertEqual(e.tournament['status'], COMPLETE)
        e.games.pop()
        e.save()
        self.assertEqual((e.tournament['status'], e.placements()), (LIVE, {1: None, 2: None}))

    def test_round_robin_can_skip_the_playoff(self):
        e = Event(3, playoff_size=0)
        e.finish_groups(min)
        self.assertEqual((e.tournament['status'], e.placements()), (COMPLETE, {1: 1, 2: 2, 3: 3}))
        self.assertEqual(e.playoff(1), [])

    def test_corrections_keep_the_pairings_and_warn(self):
        e = SwissEvent(8)
        e.play_round()
        e.pair()
        self.assertEqual(e.state['warnings'], [])
        paired = e.pairs(2)
        first = next(g for g in e.games if g['matchId'] == e.match(1, 5)['matchId'])
        first['winnerPlayerId'] = 50
        first['life'] = {10: 0, 50: 10}
        e.save()
        self.assertEqual(e.row(5)['points'], 3)
        self.assertEqual(e.pairs(2), paired)
        self.assertTrue(any('An earlier result changed after round 2' in w for w in e.state['warnings']))
        e.games.remove(first)
        e.save()
        self.assertTrue(any('round 1 match is open again' in w for w in e.state['warnings']))
        self.assertIsNone(e.state['nextStep'])


class DropTests(unittest.TestCase):

    def test_dropping_mid_match_gives_it_to_the_opponent(self):
        e = SwissEvent(4, best_of=3)
        e.play(1, 3, 1)
        e.drop(1)
        m = e.match(1, 3)
        self.assertEqual((m['status'], m['winnerEntrantId'], m['entrant1Wins'], m['entrant2Wins']), (COMPLETE, 3, 1, 2))
        e.entrant(1)['droppedAfterRound'] = None
        e.save()
        self.assertEqual((m['status'], m['entrant1Wins'], m['entrant2Wins']), (OPEN, 1, 0))

    def test_dropping_after_a_round_keeps_the_result(self):
        e = SwissEvent(8)
        e.play_round()
        e.drop(1)
        self.assertEqual(e.row(1)['points'], 3)
        e.pair()
        self.assertNotIn(1, [x for p in e.pairs(2) for x in p])
        self.assertEqual(sum(b is None for _, b in e.pairs(2)), 1)

    def test_the_playoff_waits_for_staff_and_skips_whoever_dropped(self):
        e = SwissEvent(8, playoff_size=4)
        for n in range(3):
            if n:
                e.pair()
            e.play_round(life=lambda a, b, w: {w: 20 - w, (b if w == a else a): 0})
        self.assertEqual(e.state['nextStep'], {'kind': 'playoff', 'size': 4})
        self.assertEqual(e.playoff(1), [])
        ranking = e.state['ranking']
        e.drop(ranking[1])
        e.start_playoff()
        seeds = [ranking[0], *ranking[2:5]]
        self.assertEqual(e.playoff(1), [(seeds[0], seeds[3]), (seeds[1], seeds[2])])
        self.assertEqual([w for w in e.state['warnings'] if 'reseeded' in w], [])
        for a, b in e.playoff(1):
            e.play(a, b, a)
        a, b = e.playoff(2)[0]
        e.play(a, b, a)
        self.assertEqual(e.tournament['status'], COMPLETE)
        self.assertEqual(sorted(e.placements().values()), [1, 2, 3, 3, 5, 6, 7, 8])

    def test_a_field_too_small_for_its_playoff_gets_a_smaller_one(self):
        e = SwissEvent(8, playoff_size=8)
        for n in range(3):
            if n:
                e.pair()
            e.play_round(life=lambda a, b, w: {w: 20 - w, (b if w == a else a): 0})
        e.drop(8)
        self.assertEqual(e.state['nextStep'], {'kind': 'playoff', 'size': 4})


class SwissSettingsTests(unittest.TestCase):

    def test_settings(self):
        _check_settings(1, 1, 0, SWISS, None)
        _check_settings(3, 1, 8, SWISS, 4)
        for bad in ((1, 2, 4, SWISS, None), (1, 1, 4, SWISS, 0), (1, 1, 4, SWISS, 16), (1, 1, 4, 'RoundRobin', 3),
                    (1, 2, 0, 'RoundRobin', None), (1, 1, 3, SWISS, None), (1, 1, 4, 'Other', None)):
            with self.assertRaises(ValueError, msg=bad):
                _check_settings(*bad)


class SwissViewTests(unittest.TestCase):

    def test_page(self):
        e = SwissEvent(5, rounds=3)
        v = view_of(e)
        self.assertEqual(v['pill']['text'], 'Live · Round 1 of 3 in play')
        self.assertIn('Swiss, 3 rounds', v['chips'])
        self.assertIn('No playoff', v['chips'])
        self.assertEqual((v['hasPlayoff'], v['bracket'], v['playoffNote']), (False, [], ''))
        e.play_round()
        v = view_of(e)
        self.assertEqual(v['pill']['text'], 'Live · Round 1 of 3 done')
        self.assertEqual(v['groups'][0]['tag'], 'Provisional')
        self.assertEqual(v['groups'][0]['rows'][0]['opponentWinPct'][-1], '%')

    def test_only_a_win_by_drop_says_so(self):
        for e in (SwissEvent(4), Event(4)):
            dropped, corrected = e.matches[0], e.matches[1]
            e.entrant(dropped['entrant1Id'])['droppedAfterRound'] = 0
            corrected.update(staffEntrant1Wins=1, staffEntrant2Wins=0)
            e.save()
            by_drop = {m['key']: m['byDrop'] for g in view_of(e)['groups'] for r in g['rounds'] for m in r['matches']}
            self.assertTrue(by_drop[dropped['matchId']])
            self.assertFalse(by_drop[corrected['matchId']], "staff set this one, and nobody in it dropped")

    def test_champion_without_a_playoff(self):
        e = SwissEvent(2)
        e.play_round()
        v = view_of(e)
        self.assertEqual((v['sub'], v['championNote'], v['podium'][0]['sub']), ('Champion P10', 'Swiss 1–0', 'Swiss 1–0'))

    def test_matchups_follow_the_event(self):
        self.assertIsNone(matchups(view_of(Event(4), status='Live') | {'groups': []})['shown'])
        e = SwissEvent(5, rounds=3)
        m = matchups(view_of(e))
        self.assertEqual((m['shown']['name'], [t['number'] for t in m['shown']['tables']]), ('Round 1 of 3', [1, 2]))
        self.assertEqual([b['name'] for b in m['shown']['byes']], ['P50'])
        self.assertEqual(m['note'], '2 matches still playing')
        e.play_round()
        self.assertIn('next pairings show here', matchups(view_of(e))['note'])
        e.pair()
        self.assertEqual(matchups(view_of(e))['shown']['key'], 'r2')
        pinned = matchups(view_of(e), 'r1')
        self.assertEqual((pinned['shown']['key'], pinned['showRecords'], pinned['note']), ('r1', False, ''))
        self.assertEqual(matchups(view_of(e), 'nope')['shown']['key'], 'r2')

    def test_matchups_number_tables_across_groups(self):
        m = matchups(view_of(Event(8, groups=2)))
        self.assertEqual([(t['number'], t['group']) for t in m['shown']['tables']],
                         [(1, 'Group A'), (2, 'Group A'), (3, 'Group B'), (4, 'Group B')])


if __name__ == '__main__':
    unittest.main()
