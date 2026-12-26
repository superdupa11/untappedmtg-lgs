"""Unit tests for the event engine (API/handlers/tournaments.py). No database: Event below plays
games and saves results the way tournaments._recompute does.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from itertools import combinations

from API.handlers.tournaments import (
    BYE, COMPLETE, LIVE, OPEN, PENDING, PLAYOFF, GROUP,
    _check_limited, bracket_seed_order, compute, current_round, deck_names, entrants_for_game, group_matches, limited_label,
    result_options, round_robin, split_groups)


class Event:
    """An event in memory. Entrant n's players are 10n, 10n+1, ... so a game's winner is easy to name."""

    def __init__(self, count, players_each=1, groups=1, playoff_size=4, best_of=1, names=None):
        self.tournament = {'status': LIVE, 'bestOf': best_of, 'groupCount': groups, 'playoffSize': playoff_size}
        self.entrants = [{
            'entrantId': n, 'name': names[n - 1] if names else f'E{n}', 'entryOrder': n, 'groupNumber': 1,
            'staffTiebreak': None, 'seed': None, 'placement': None,
            'players': [{'playerId': 10 * n + i, 'deckId': None} for i in range(players_each)],
        } for n in range(1, count + 1)]
        split = split_groups([e['entrantId'] for e in self.entrants], groups)
        for g, ids in enumerate(split, start=1):
            for e in ids:
                self.entrant(e)['groupNumber'] = g
        self.matches = []
        for m in group_matches(split):
            self._add_match(m)
        self.games = []
        self.state = self.save()

    def _add_match(self, m):
        self.matches.append({**m, 'matchId': len(self.matches) + 1, 'entrant1Wins': 0, 'entrant2Wins': 0,
                             'winnerEntrantId': None, 'timeCalledAt': None})

    def entrant(self, entrant_id):
        return next(e for e in self.entrants if e['entrantId'] == entrant_id)

    def match(self, a, b, stage=None):
        """The match between a and b: the open one if there is one, else the latest."""
        pair = [m for m in self.matches if {m['entrant1Id'], m['entrant2Id']} == {a, b} and stage in (None, m['stage'])]
        return next((m for m in pair if m['status'] == OPEN), pair[-1] if pair else None)

    def play(self, a, b, winner, life=None):
        """Logs a game between a and b won by winner, with each side's life at the end (default
        winner 10, loser 0), and saves."""
        life = life or {winner: 10, (b if winner == a else a): 0}
        m = self.match(a, b)
        self.games.append({
            'gameId': len(self.games) + 1, 'matchId': m['matchId'], 'winnerPlayerId': 10 * winner,
            'life': {p['playerId']: life[e] for e in (a, b) for p in self.entrant(e)['players']},
        })
        return self.save()

    def save(self):
        while True:
            state = compute(self.tournament, self.entrants, self.matches, self.games)
            for m in self.matches:
                m.update(state['matches'][m['matchId']])
            for e in self.entrants:
                e.update(state['entrants'][e['entrantId']])
            self.tournament['status'] = state['status']
            for m in state['newMatches']:
                self._add_match(m)
            if not state['newMatches']:
                self.state = state
                return state

    def order(self, group=1):
        return [r['entrantId'] for r in self.state['standings'][group]]

    def playoff(self, round_number):
        return [(m['entrant1Id'], m['entrant2Id']) for m in self.matches
                if m['stage'] == PLAYOFF and m['roundNumber'] == round_number]

    def placements(self):
        return {e['entrantId']: e['placement'] for e in self.entrants}

    def finish_groups(self, winners, life=None):
        """Plays every group match out; winners(a, b) names who wins each game, and life(a, b, winner)
        gives each side's life at the end."""
        for m in list(self.matches):
            while m['stage'] == GROUP and m['status'] == OPEN:
                a, b = m['entrant1Id'], m['entrant2Id']
                winner = winners(a, b)
                self.play(a, b, winner, life(a, b, winner) if life else None)


def by_seed(a, b):
    """The lower entrant ID wins."""
    return min(a, b)


def group_two_wins_bigger(a, b, winner):
    """With groups 1-4 and 5-8, group 2's winners win by 20 and group 1's by 10, so no place is
    tied across the groups."""
    return {winner: 20 if winner >= 5 else 10, (b if winner == a else a): 0}


class PairingTests(unittest.TestCase):

    def check_round_robin(self, ids):
        rounds = round_robin(ids)
        n = len(ids) + len(ids) % 2
        self.assertEqual(len(rounds), n - 1)
        pairs = [frozenset(p) for r in rounds for p in r if None not in p]
        self.assertEqual(sorted(map(sorted, pairs)), sorted(map(sorted, map(frozenset, combinations(ids, 2)))))
        for r in rounds:
            seated = [e for p in r for e in p if e is not None]
            self.assertEqual(sorted(seated), sorted(ids), "everyone plays or has the bye, once a round")
        byes = [p[0] for r in rounds for p in r if p[1] is None]
        self.assertEqual(sorted(byes), sorted(ids) if len(ids) % 2 else [])
        return rounds

    def test_four(self):
        rounds = self.check_round_robin([1, 2, 3, 4])
        self.assertTrue(all(len(r) == 2 for r in rounds))

    def test_five_gives_each_one_bye(self):
        rounds = self.check_round_robin([1, 2, 3, 4, 5])
        self.assertEqual(len(rounds), 5)
        self.assertTrue(all(r[-1][1] is None for r in rounds), "the bye is listed last")

    def test_eight(self):
        rounds = self.check_round_robin(list(range(1, 9)))
        self.assertEqual(len(rounds), 7)

    def test_two_groups(self):
        self.assertEqual(split_groups(list(range(1, 9)), 2), [[1, 2, 3, 4], [5, 6, 7, 8]])
        self.assertEqual(split_groups(list(range(1, 8)), 2), [[1, 2, 3, 4], [5, 6, 7]])
        matches = group_matches(split_groups(list(range(1, 8)), 2))
        group1 = [m for m in matches if m['groupNumber'] == 1]
        group2 = [m for m in matches if m['groupNumber'] == 2]
        self.assertEqual(len(group1), 6)
        self.assertEqual(sum(m['status'] == BYE for m in group2), 3)
        self.assertEqual(sum(m['status'] == OPEN for m in group2), 3)
        self.assertTrue(all({m['entrant1Id'], m['entrant2Id']} <= {1, 2, 3, 4} for m in group1))

    def test_march_14_rounds(self):
        # Entry order BA, TD, BM, NV pairs the rounds the store played on 2026-03-14.
        self.assertEqual(round_robin(['BA', 'TD', 'BM', 'NV']), [
            [('BA', 'NV'), ('TD', 'BM')],
            [('BA', 'BM'), ('NV', 'TD')],
            [('BA', 'TD'), ('BM', 'NV')],
        ])

    def test_bracket_order(self):
        self.assertEqual(bracket_seed_order(2), [1, 2])
        self.assertEqual(bracket_seed_order(4), [1, 4, 2, 3])
        self.assertEqual(bracket_seed_order(8), [1, 8, 4, 5, 2, 7, 3, 6])


class TiebreakTests(unittest.TestCase):

    def test_two_way_tie_goes_to_the_matchup(self):
        # 3 beats 1, so 1 and 3 (2-1 each) are tied on points; 3 won their match.
        event = Event(4, playoff_size=2)
        # 4 beats 2, so 2 and 4 (1-2 each) are tied too, and 4 goes ahead.
        event.finish_groups(lambda a, b: 3 if {a, b} == {1, 3} else (4 if {a, b} == {2, 4} else min(a, b)))
        self.assertEqual(event.order(), [3, 1, 4, 2])
        self.assertFalse(any(r['tied'] for r in event.state['standings'][1]))

    def test_three_way_tie_goes_to_margin(self):
        # 1 > 2 > 3 > 1, all beat 4: points and the matchups among them are level, margin decides.
        event = Event(4, playoff_size=2)
        lives = {(1, 2): 5, (2, 3): 20, (1, 3): 12}
        for a, b in combinations([1, 2, 3, 4], 2):
            winner = 3 if (a, b) == (1, 3) else a
            event.play(a, b, winner, {winner: lives.get((a, b), 10), (b if winner == a else a): 0})
        margins = {r['entrantId']: r['margin'] for r in event.state['standings'][1]}
        self.assertEqual(margins, {1: 5 - 12 + 10, 2: -5 + 20 + 10, 3: -20 + 12 + 10, 4: -30})
        self.assertEqual(event.order(), [2, 1, 3, 4])

    def test_margin_split_restarts_at_the_matchup(self):
        # 1 > 3 > 2 > 1, all beat 4. 1 has the best margin; 2 and 3 have the same, so their own
        # match (3 beat 2) puts 3 ahead.
        event = Event(4, playoff_size=2)
        winners = {(1, 2): 2, (1, 3): 1, (2, 3): 3}
        for a, b in combinations([1, 2, 3, 4], 2):
            winner = winners.get((a, b), a)
            event.play(a, b, winner, {winner: 30 if (a, b) == (1, 4) else 10, (b if winner == a else a): 0})
        self.assertEqual(event.order(), [1, 3, 2, 4])

    def test_unsettled_tie_waits_for_staff(self):
        # A perfect three-way tie for first: every margin is the same.
        event = Event(4, playoff_size=2, names=['A', 'B', 'C', 'D'])
        for a, b in combinations([1, 2, 3, 4], 2):
            event.play(a, b, 3 if (a, b) == (1, 3) else a)
        self.assertTrue(event.state['groupsComplete'])
        self.assertEqual(event.playoff(1), [], "no playoff while the seeds are tied")
        self.assertIn("Break the tie between A, B and C to start the playoff.", event.state['warnings'])
        self.assertEqual(event.order(), [1, 2, 3, 4], "tied entrants wait in entry order")
        for e, pick in ((1, 2), (2, 3), (3, 1)):
            event.entrant(e)['staffTiebreak'] = pick
        event.save()
        self.assertEqual(event.order(), [3, 1, 2, 4])
        self.assertEqual(event.playoff(1), [(3, 1)])

    def test_tie_outside_the_playoff_doesnt_block_it(self):
        # 3 > 4 > 5 > 3 with the same margins, all losing to 1 and 2. Only the top 2 advance.
        event = Event(5, playoff_size=2, names=['A', 'B', 'C', 'D', 'E'])
        event.finish_groups(lambda a, b: 5 if {a, b} == {3, 5} else min(a, b))
        self.assertEqual(event.playoff(1), [(1, 2)])
        self.assertIn("C, D and E are tied. They're listed in entry order until staff break the tie.",
                      event.state['warnings'])
        event.play(1, 2, 2)
        self.assertEqual(event.placements(), {2: 1, 1: 2, 3: 3, 4: 4, 5: 5})

    def test_draws_score_a_point(self):
        # Best of 3: staff call time at 1-1 on 1 v 2, so it's a draw.
        event = Event(3, best_of=3, playoff_size=2)
        event.play(1, 2, 1)
        event.play(1, 2, 2)
        match = event.match(1, 2)
        match['timeCalledAt'] = '2026-11-03 20:00'
        event.save()
        self.assertEqual((match['status'], match['winnerEntrantId']), (COMPLETE, None))
        rows = {r['entrantId']: r for r in event.state['standings'][1]}
        self.assertEqual((rows[1]['points'], rows[1]['draws']), (1, 1))
        self.assertEqual((rows[2]['points'], rows[2]['draws']), (1, 1))


class MatchTests(unittest.TestCase):

    def test_best_of_three_takes_two_wins(self):
        event = Event(2, best_of=3, playoff_size=2)
        event.play(1, 2, 1)
        match = event.match(1, 2, GROUP)
        self.assertEqual((match['status'], match['entrant1Wins']), (OPEN, 1))
        event.play(1, 2, 2)
        self.assertEqual(match['status'], OPEN)
        event.play(1, 2, 1)
        self.assertEqual((match['status'], match['winnerEntrantId'], match['entrant1Wins'], match['entrant2Wins']),
                         (COMPLETE, 1, 2, 1))

    def test_time_called_gives_the_leader_the_match(self):
        event = Event(2, best_of=3, playoff_size=2)
        event.play(1, 2, 2)
        match = event.match(1, 2, GROUP)
        match['timeCalledAt'] = '2026-11-03 20:00'
        event.save()
        self.assertEqual((match['status'], match['winnerEntrantId']), (COMPLETE, 2))

    def test_a_level_playoff_match_plays_on_after_time(self):
        event = Event(2, best_of=3, playoff_size=2)
        event.finish_groups(by_seed)
        final = event.match(1, 2, PLAYOFF)
        event.play(1, 2, 1)
        event.play(1, 2, 2)
        final['timeCalledAt'] = '2026-11-03 20:00'
        event.save()
        self.assertEqual(final['status'], OPEN, "a playoff match can't draw")
        event.play(1, 2, 2)
        self.assertEqual((final['status'], final['winnerEntrantId']), (COMPLETE, 2))
        self.assertEqual(event.tournament['status'], COMPLETE)

    def test_removing_a_game_reopens_its_match(self):
        event = Event(4, playoff_size=2)
        event.play(1, 2, 1)
        match = event.match(1, 2)
        self.assertEqual(match['status'], COMPLETE)
        event.games = []
        event.save()
        self.assertEqual((match['status'], match['winnerEntrantId']), (OPEN, None))

    def test_a_changed_winner_flips_the_match(self):
        event = Event(4, playoff_size=2)
        event.play(1, 2, 1)
        event.games[0]['winnerPlayerId'] = 20
        event.save()
        self.assertEqual(event.match(1, 2)['winnerEntrantId'], 2)


class PlayoffTests(unittest.TestCase):

    def test_top_two_from_one_group(self):
        event = Event(4, playoff_size=2)
        event.finish_groups(by_seed)
        self.assertEqual(event.playoff(1), [(1, 2)])
        event.play(1, 2, 2)
        self.assertEqual(event.tournament['status'], COMPLETE)
        self.assertEqual(event.placements(), {2: 1, 1: 2, 3: 3, 4: 4})

    def test_top_four_from_one_group(self):
        event = Event(4, playoff_size=4)
        event.finish_groups(by_seed)
        self.assertEqual(event.playoff(1), [(1, 4), (2, 3)])
        self.assertEqual(event.playoff(2), [(None, None)])
        self.assertEqual(event.match(1, 4, PLAYOFF)['status'], OPEN)
        event.play(1, 4, 4)
        self.assertEqual(event.playoff(2), [(4, None)])
        self.assertEqual([m['status'] for m in event.matches if m['roundNumber'] == 2 and m['stage'] == PLAYOFF], [PENDING])
        event.play(2, 3, 2)
        self.assertEqual(event.playoff(2), [(4, 2)])
        self.assertEqual(event.tournament['status'], LIVE)
        event.play(4, 2, 4)
        self.assertEqual(event.tournament['status'], COMPLETE)
        self.assertEqual(event.placements(), {4: 1, 2: 2, 1: 3, 3: 3})

    def test_top_eight(self):
        event = Event(8, playoff_size=8)
        event.finish_groups(by_seed)
        self.assertEqual(event.playoff(1), [(1, 8), (4, 5), (2, 7), (3, 6)])
        for a, b in event.playoff(1):
            event.play(a, b, a)
        self.assertEqual(event.playoff(2), [(1, 4), (2, 3)])
        event.play(1, 4, 1)
        event.play(2, 3, 3)
        event.play(1, 3, 3)
        self.assertEqual(event.placements(), {3: 1, 1: 2, 4: 3, 2: 3, 8: 5, 5: 5, 7: 5, 6: 5})

    def test_entrants_who_dont_advance_are_placed_by_standings(self):
        event = Event(6, playoff_size=2)
        event.finish_groups(by_seed)
        event.play(1, 2, 1)
        self.assertEqual(event.placements(), {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6})

    def test_two_groups_seed_across_groups(self):
        # Group 1 is 1-4, group 2 is 5-8. Group 2's winner sweeps by more, so it's seed 1.
        # Group 1 is 1-4, group 2 is 5-8. Group 2's winners win by more, so 5 is seed 1 and 6 seed 4.
        event = Event(8, groups=2, playoff_size=4)
        event.finish_groups(by_seed, group_two_wins_bigger)
        self.assertEqual(event.state['ranking'], [5, 1, 6, 2, 3, 7, 4, 8])
        self.assertEqual(event.playoff(1), [(5, 2), (1, 6)])
        self.assertEqual({e['entrantId']: e['seed'] for e in event.entrants if e['seed']}, {5: 1, 1: 2, 6: 3, 2: 4})

    def test_top_two_and_top_eight_from_two_groups(self):
        top2 = Event(8, groups=2, playoff_size=2)
        top2.finish_groups(by_seed, group_two_wins_bigger)
        self.assertEqual(top2.playoff(1), [(5, 1)])
        top8 = Event(8, groups=2, playoff_size=8)
        top8.finish_groups(by_seed, group_two_wins_bigger)
        # Seeds 5, 1, 6, 2, 3, 7, 4, 8 in bracket order 1v8, 4v5, 2v7, 3v6.
        self.assertEqual(top8.playoff(1), [(5, 8), (2, 3), (1, 4), (6, 7)])

    def test_group_change_after_the_playoff_starts_is_flagged(self):
        event = Event(4, playoff_size=2)
        event.finish_groups(by_seed)
        self.assertEqual(event.playoff(1), [(1, 2)])
        # The 2 v 3 game is edited so 3 won: 3 is now second, but the bracket stays.
        game = next(g for g in event.games if g['matchId'] == event.match(2, 3, GROUP)['matchId'])
        game['winnerPlayerId'] = 30
        event.save()
        self.assertEqual(event.state['ranking'][:2], [1, 3])
        self.assertIn("The group standings changed after the playoff started. The bracket wasn't reseeded.",
                      event.state['warnings'])
        self.assertEqual(event.playoff(1), [(1, 2)])

    def test_feeder_change_after_its_next_match_was_played_is_flagged(self):
        event = Event(4, playoff_size=4)
        event.finish_groups(by_seed)
        event.play(1, 4, 1)
        event.play(2, 3, 2)
        event.play(1, 2, 1)
        semi = next(g for g in event.games if g['matchId'] == event.match(1, 4, PLAYOFF)['matchId'])
        semi['winnerPlayerId'] = 40
        event.save()
        self.assertEqual(event.playoff(2), [(1, 2)], "the played final keeps its entrants")
        self.assertTrue(any(w.startswith("A feeder result changed after the final") for w in event.state['warnings']))


class March14Tests(unittest.TestCase):
    """The 2026-03-14 Two-Headed Giant event, as Migrations/2026-11-03_02_backfill_woe_2hg_event.sql records it."""

    BA, TD, BM, NV = 1, 2, 3, 4

    def setUp(self):
        self.event = Event(4, players_each=2, playoff_size=4, names=['Team BA', 'Team TD', 'Team BM', 'Team NV'])

    def play_groups(self):
        BA, TD, BM, NV = self.BA, self.TD, self.BM, self.NV
        e = self.event
        e.play(BA, NV, NV, {BA: 2, NV: 30})
        e.play(TD, BM, BM, {TD: 0, BM: 5})
        e.play(NV, TD, NV, {NV: 9, TD: 0})
        e.play(BA, BM, BM, {BA: 3, BM: 4})
        e.play(BA, TD, TD, {BA: 9, TD: 27})
        e.play(BM, NV, NV, {BM: 0, NV: 15})

    def test_group_stage(self):
        BA, TD, BM, NV = self.BA, self.TD, self.BM, self.NV
        self.play_groups()
        rows = self.event.state['standings'][1]
        self.assertEqual([r['entrantId'] for r in rows], [NV, BM, TD, BA])
        self.assertEqual([(r['wins'], r['losses']) for r in rows], [(3, 0), (2, 1), (1, 2), (0, 3)])
        self.assertEqual([r['margin'] for r in rows], [52, -9, 4, -47])
        self.assertEqual(self.event.state['warnings'], [])
        self.assertEqual(self.event.playoff(1), [(NV, BA), (BM, TD)])

    def test_playoff(self):
        BA, TD, BM, NV = self.BA, self.TD, self.BM, self.NV
        self.play_groups()
        e = self.event
        e.play(BM, TD, BM, {BM: 13, TD: 0})
        e.play(NV, BA, BA, {NV: 0, BA: 12})
        self.assertEqual(e.playoff(2), [(BA, BM)])
        e.play(BA, BM, BA, {BA: 26, BM: 3})
        self.assertEqual(e.tournament['status'], COMPLETE)
        self.assertEqual(e.placements(), {BA: 1, BM: 2, NV: 3, TD: 3})
        self.assertEqual({x['entrantId']: x['seed'] for x in e.entrants}, {NV: 1, BM: 2, TD: 3, BA: 4})
        self.assertEqual(e.state['warnings'], [])


class AttachTests(unittest.TestCase):
    ENTRANTS = {1: {10, 11}, 2: {20, 21}, 3: {30, 31}}

    def test_two_headed_giant(self):
        self.assertEqual(entrants_for_game({10: 'A', 11: 'A', 20: 'B', 21: 'B'}, self.ENTRANTS), (1, 2))

    def test_teams_must_split_the_same_way(self):
        self.assertIsNone(entrants_for_game({10: 'A', 11: 'B', 20: 'A', 21: 'B'}, self.ENTRANTS))
        self.assertIsNone(entrants_for_game({10: '', 11: '', 20: '', 21: ''}, self.ENTRANTS))
        self.assertIsNone(entrants_for_game({10: None, 11: None, 20: None, 21: None}, self.ENTRANTS))

    def test_players_must_be_exactly_two_entrants(self):
        self.assertIsNone(entrants_for_game({10: 'A', 11: 'A', 20: 'B', 99: 'B'}, self.ENTRANTS))
        self.assertIsNone(entrants_for_game({10: 'A', 11: 'A', 20: 'B', 21: 'B', 30: 'C', 31: 'C'}, self.ENTRANTS))
        self.assertIsNone(entrants_for_game({10: 'A', 11: 'A'}, self.ENTRANTS))

    def test_one_v_one(self):
        self.assertEqual(entrants_for_game({7: None, 8: None}, {1: {7}, 2: {8}, 3: {9}}), (1, 2))
        self.assertIsNone(entrants_for_game({7: None, 8: None, 9: None}, {1: {7}, 2: {8}, 3: {9}}))


class CurrentRoundTests(unittest.TestCase):
    """Games only count towards the round being played."""

    def current(self, event):
        return [(m['stage'], m['roundNumber'], {m['entrant1Id'], m['entrant2Id']}) for m in current_round(event.matches)]

    def test_a_round_waits_for_every_match_before_it(self):
        event = Event(4, playoff_size=2, best_of=3)
        self.assertEqual(self.current(event), [(GROUP, 1, {1, 4}), (GROUP, 1, {2, 3})])
        event.play(1, 4, 1)
        self.assertEqual(self.current(event), [(GROUP, 1, {1, 4}), (GROUP, 1, {2, 3})])
        event.play(1, 4, 1)
        self.assertEqual(self.current(event), [(GROUP, 1, {2, 3})])
        event.play(2, 3, 2)
        event.play(2, 3, 2)
        self.assertEqual([r for _, r, _ in self.current(event)], [2, 2])

    def test_a_match_played_ahead_leaves_its_round_waiting(self):
        event = Event(4, playoff_size=2)
        ahead = next(m for m in event.matches if m['roundNumber'] == 2)
        event.play(ahead['entrant1Id'], ahead['entrant2Id'], ahead['entrant1Id'])
        self.assertEqual([r for _, r, _ in self.current(event)], [1, 1])

    def test_every_group_finishes_the_round(self):
        event = Event(8, groups=2)
        first = [m for m in event.matches if m['roundNumber'] == 1]
        for m in first[:-1]:
            event.play(m['entrant1Id'], m['entrant2Id'], m['entrant1Id'])
        last = first[-1]
        self.assertEqual(self.current(event), [(GROUP, 1, {last['entrant1Id'], last['entrant2Id']})])

    def test_playoff_rounds_wait_too(self):
        event = Event(8, playoff_size=8)
        event.finish_groups(by_seed)
        for a, b in event.playoff(1)[:2]:
            event.play(a, b, a)
        self.assertEqual([m['status'] for m in event.matches if m['stage'] == PLAYOFF and m['roundNumber'] == 2], [OPEN, PENDING])
        self.assertEqual([(s, r) for s, r, _ in self.current(event)], [(PLAYOFF, 1)] * 2)

    def test_nothing_is_being_played_once_its_over(self):
        event = Event(2, playoff_size=0)
        event.play(1, 2, 1)
        self.assertEqual(self.current(event), [])


class DropTests(unittest.TestCase):
    """Dropping from a round robin. test_swiss.py has Swiss events."""

    def drop(self, e, entrant_id, dropped=True):
        e.entrant(entrant_id)['droppedAfterRound'] = 0 if dropped else None
        return e.save()

    def row(self, e, entrant_id):
        return next(r for r in e.state['standings'][1] if r['entrantId'] == entrant_id)

    def test_they_lose_every_match_they_havent_finished(self):
        e = Event(4, best_of=3, playoff_size=0)
        first = next(m for m in e.matches if m['roundNumber'] == 1 and 1 in (m['entrant1Id'], m['entrant2Id']))
        rival = first['entrant2Id'] if first['entrant1Id'] == 1 else first['entrant1Id']
        e.play(1, rival, 1)
        e.play(1, rival, 1)
        self.drop(e, 1)
        self.assertEqual((first['status'], first['winnerEntrantId']), (COMPLETE, 1), "a finished match stands")
        for other in {2, 3, 4} - {rival}:
            m = e.match(1, other)
            self.assertEqual((m['status'], m['winnerEntrantId']), (COMPLETE, other))
            self.assertEqual(max(m['entrant1Wins'], m['entrant2Wins']), 2)
        row = self.row(e, 1)
        self.assertEqual((row['wins'], row['losses'], row['played']), (1, 2, 3))
        self.assertEqual(row['margin'], 20, "a loss by dropping has no margin")

    def test_the_rounds_go_on_without_them(self):
        e = Event(4)
        self.assertEqual({m['roundNumber'] for m in current_round(e.matches)}, {1})
        others = next({m['entrant1Id'], m['entrant2Id']} for m in e.matches
                      if m['roundNumber'] == 1 and 1 not in (m['entrant1Id'], m['entrant2Id']))
        self.drop(e, 1)
        self.assertEqual([{m['entrant1Id'], m['entrant2Id']} for m in current_round(e.matches)], [others])
        e.play(*others, min(others))
        self.assertEqual({m['roundNumber'] for m in current_round(e.matches)}, {2})

    def test_bringing_them_back_reopens_their_matches(self):
        e = Event(4, best_of=3)
        rival = 2
        e.play(1, rival, 1)
        self.drop(e, 1)
        self.assertEqual(e.match(1, rival)['winnerEntrantId'], rival)
        self.drop(e, 1, False)
        m = e.match(1, rival)
        self.assertEqual((m['status'], m['winnerEntrantId'], m['entrant1Wins'] + m['entrant2Wins']), (OPEN, None, 1))
        self.assertEqual(sum(x['status'] == OPEN for x in e.matches), 6)

    def test_bringing_someone_back_reopens_an_event_their_drop_finished(self):
        e = Event(2, playoff_size=0)
        self.drop(e, 1)
        self.assertEqual((e.tournament['status'], e.placements()), (COMPLETE, {1: 2, 2: 1}))
        self.drop(e, 1, False)
        self.assertEqual(e.tournament['status'], LIVE)

    def test_the_playoff_skips_them_and_shrinks_to_fit(self):
        e = Event(4, playoff_size=4)
        e.play(1, 2, 1)
        self.drop(e, 1)
        for a, b in ((2, 3), (2, 4), (3, 4)):
            e.play(a, b, a)
        self.assertEqual(e.playoff(1), [(2, 3)], "three are left, so the top two play")
        e.play(2, 3, 2)
        self.assertEqual(e.tournament['status'], COMPLETE)
        self.assertEqual(sorted(e.placements().values()), [1, 2, 3, 4])

    def test_a_full_field_keeps_its_playoff(self):
        e = Event(5, playoff_size=4)
        self.drop(e, 5)
        e.finish_groups(by_seed)
        self.assertEqual(e.playoff(1), [(1, 4), (2, 3)])


class StaffResultTests(unittest.TestCase):

    def set(self, e, match, a, wins):
        """Sets match to wins, entrant a's first."""
        w1, w2 = (wins if match['entrant1Id'] == a else wins[::-1]) if wins else (None, None)
        match.update(staffEntrant1Wins=w1, staffEntrant2Wins=w2)
        return e.save()

    def score(self, m, a):
        return (m['entrant1Wins'], m['entrant2Wins']) if m['entrant1Id'] == a else (m['entrant2Wins'], m['entrant1Wins'])

    def test_it_replaces_the_games_until_taken_back(self):
        e = Event(4, best_of=3)
        e.play(1, 2, 2)
        e.play(1, 2, 2)
        m = e.match(1, 2)
        self.set(e, m, 1, (2, 1))
        self.assertEqual((m['status'], m['winnerEntrantId'], self.score(m, 1)), (COMPLETE, 1, (2, 1)))
        rows = {r['entrantId']: r for r in e.state['standings'][1]}
        self.assertEqual((rows[1]['points'], rows[2]['points']), (3, 0))
        self.assertEqual((rows[1]['margin'], rows[2]['margin']), (0, 0), "the replaced games' margins don't count")
        self.set(e, m, 1, None)
        self.assertEqual((m['winnerEntrantId'], self.score(m, 1)), (2, (0, 2)))

    def test_it_finishes_a_match_nobody_logged(self):
        e = Event(4, best_of=3)
        for m in [m for m in e.matches if m['roundNumber'] == 1]:
            self.set(e, m, m['entrant1Id'], (2, 0))
        self.assertEqual({m['roundNumber'] for m in current_round(e.matches)}, {2})

    def test_a_draw(self):
        e = Event(4, best_of=3)
        m = e.match(1, 2)
        self.set(e, m, 1, (1, 1))
        self.assertEqual((m['status'], m['winnerEntrantId']), (COMPLETE, None))
        self.assertEqual({r['points'] for r in e.state['standings'][1] if r['entrantId'] in (1, 2)}, {1})

    def test_it_stands_when_someone_in_it_drops(self):
        e = Event(4)
        m = e.match(1, 2)
        self.set(e, m, 1, (1, 0))
        e.entrant(1)['droppedAfterRound'] = 0
        e.save()
        self.assertEqual(m['winnerEntrantId'], 1)
        self.assertEqual(e.match(1, 3)['winnerEntrantId'], 3)

    def test_correcting_a_semifinal_moves_the_right_player_on(self):
        e = Event(4, playoff_size=4)
        e.finish_groups(by_seed)
        e.play(1, 4, 4)
        e.play(2, 3, 2)
        self.assertEqual(e.playoff(2), [(4, 2)])
        semi = next(m for m in e.matches if m['stage'] == PLAYOFF and {m['entrant1Id'], m['entrant2Id']} == {1, 4})
        self.set(e, semi, 1, (1, 0))
        self.assertEqual(e.playoff(2), [(1, 2)])

    def test_correcting_the_final_changes_the_champion(self):
        e = Event(4, playoff_size=2)
        e.finish_groups(by_seed)
        e.play(1, 2, 2)
        self.assertEqual((e.tournament['status'], e.placements()[2]), (COMPLETE, 1))
        final = next(m for m in e.matches if m['stage'] == PLAYOFF)
        self.set(e, final, 1, (1, 0))
        self.assertEqual((e.tournament['status'], e.placements()[1], e.placements()[2]), (COMPLETE, 1, 2))

    def test_the_results_a_match_can_end_on(self):
        self.assertEqual(result_options(1, GROUP), [(1, 0), (0, 1), (0, 0)])
        self.assertEqual(result_options(1, PLAYOFF), [(1, 0), (0, 1)])
        self.assertEqual(result_options(3, GROUP), [(2, 0), (2, 1), (1, 0), (0, 2), (1, 2), (0, 1), (1, 1), (0, 0)])
        self.assertNotIn((1, 1), result_options(3, PLAYOFF))


class LimitedTests(unittest.TestCase):
    PART = 'BLB Sealed 2026-08-24'

    def test_deck_goes_by_the_username_here_and_on_central(self):
        self.assertEqual(deck_names({'username': 'alice', 'playerName': 'Alice Chen'}, self.PART, set()),
                         ('alice - BLB Sealed 2026-08-24', None))

    def test_a_player_without_an_account_isnt_named_on_central(self):
        self.assertEqual(deck_names({'username': None, 'playerName': 'Alice Chen'}, self.PART, set()),
                         ('Alice Chen - BLB Sealed 2026-08-24', self.PART))

    def test_a_repeated_name_is_numbered(self):
        taken = {'alice chen - blb sealed 2026-08-24', 'alice chen - blb sealed 2026-08-24 (2)'}
        self.assertEqual(deck_names({'username': None, 'playerName': 'Alice Chen'}, self.PART, taken),
                         ('Alice Chen - BLB Sealed 2026-08-24 (3)', 'BLB Sealed 2026-08-24 (3)'))

    def test_type_and_set_code_go_together(self):
        for fine in ((None, None), ('Booster', 'BLB'), ('Sealed', 'CUBE')):
            _check_limited(*fine)
        for bad in (('Sealed', None), (None, 'BLB'), ('Draft', 'BLB'), ('Sealed', 'blb'), ('Sealed', 'B-1'), ('Sealed', 'B')):
            with self.assertRaises(ValueError, msg=bad):
                _check_limited(*bad)

    def test_label(self):
        self.assertEqual(limited_label({'limitedType': 'Booster', 'setCode': 'BLB'}), 'Draft · BLB')
        self.assertIsNone(limited_label({'limitedType': None, 'setCode': None}))


if __name__ == '__main__':
    unittest.main()
