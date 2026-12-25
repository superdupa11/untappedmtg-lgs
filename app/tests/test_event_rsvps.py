"""Unit tests for RSVPs: who has a spot, and what a page says about it (API/handlers/event_view.py). No
database: tests/parity/event_rsvps.py covers the saving and the sync.

UntappedMTG LGS and UntappedMTG Central keep identical copies of this file, like event_view.py.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from datetime import date, datetime, timedelta, timezone

from API.handlers.event_view import build_event, rsvp_answer, rsvp_line, rsvp_summary, rsvps_open

TODAY = date(2027, 1, 8)
NOON = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)
NO_PLAYER = "No player here."


def rsvp(player, minutes, going=True):
    return {'player': player, 'playerUuid': f'uuid-{player}', 'going': going, 'at': NOON + timedelta(minutes=minutes)}


def lineup(rsvps, mode='Waitlist', capacity=None, entered=(), team_size=1):
    entrants = len(entered) // team_size
    going, waiting = rsvp_line(rsvps, set(entered), capacity, entrants, team_size)
    return {'entered': set(entered), 'going': going, 'waiting': waiting,
            'summary': rsvp_summary(mode, len(going) + len(waiting), len(entered), entrants, capacity, team_size)}


def players(rows):
    return [r['player'] for r in rows]


class LineTests(unittest.TestCase):
    def test_first_come_first_served_whatever_order_they_arrive_in(self):
        line = lineup([rsvp('c', 3), rsvp('a', 1), rsvp('d', 4), rsvp('b', 2)], capacity=3)
        self.assertEqual((players(line['going']), players(line['waiting'])), (['a', 'b', 'c'], ['d']))

    def test_canceling_moves_the_next_player_up(self):
        line = lineup([rsvp('a', 1, going=False), rsvp('b', 2), rsvp('c', 3)], capacity=2)
        self.assertEqual((players(line['going']), players(line['waiting'])), (['b', 'c'], []))

    def test_entrants_take_spots_and_leave_the_line(self):
        line = lineup([rsvp('a', 1), rsvp('b', 2), rsvp('c', 3)], capacity=2, entered=['a'])
        self.assertEqual((players(line['going']), players(line['waiting'])), (['b'], ['c']))

    def test_a_team_takes_a_spot_for_each_player(self):
        line = lineup([rsvp(p, n) for n, p in enumerate('abcde')], capacity=3, entered=['x', 'y'], team_size=2)
        self.assertEqual((players(line['going']), players(line['waiting'])), (list('abcd'), ['e']))
        self.assertEqual(line['summary']['label'], '6 of 6 going, 1 on the waitlist')

    def test_no_limit_means_everyone_has_a_spot(self):
        line = lineup([rsvp(n, n) for n in range(40)])
        self.assertEqual((len(line['going']), line['waiting'], line['summary']['full']), (40, [], False))

    def test_more_entrants_than_the_limit_leaves_no_spots(self):
        self.assertEqual(players(lineup([rsvp('c', 1)], capacity=2, entered=['a', 'b', 'x'])['waiting']), ['c'])


class SummaryTests(unittest.TestCase):
    def label(self, *args, **kwargs):
        return lineup(*args, **kwargs)['summary']['label']

    def test_labels(self):
        two = [rsvp('a', 1), rsvp('b', 2)]
        self.assertEqual(self.label([]), 'RSVPs open')
        self.assertEqual(self.label(two, entered=['x']), '3 going')
        self.assertEqual(self.label([], capacity=4), '0 of 4 going')
        self.assertEqual(self.label(two, capacity=4), '2 of 4 going')
        self.assertEqual(self.label(two, capacity=2), '2 of 2 going, waitlist open')
        self.assertEqual(self.label(two + [rsvp('c', 3)], capacity=2), '2 of 2 going, 1 on the waitlist')
        self.assertEqual(self.label(two, mode='SoldOut', capacity=2), '2 of 2 going, sold out')

    def test_the_counts_agree_with_the_line(self):
        for capacity in (None, 2, 5, 9):
            for entered in ([], ['x', 'y']):
                line = lineup([rsvp(n, n) for n in range(5)], capacity=capacity, entered=entered)
                self.assertEqual((line['summary']['going'], line['summary']['waiting']),
                                 (len(line['going']) + len(entered), len(line['waiting'])), (capacity, entered))


class OpenTests(unittest.TestCase):
    def test_only_before_the_event_and_only_when_turned_on(self):
        self.assertTrue(rsvps_open('Waitlist', 'Draft', TODAY, TODAY))
        self.assertTrue(rsvps_open('SoldOut', 'Draft', None, TODAY))
        for mode, status, day in ((None, 'Draft', TODAY), ('Waitlist', 'Live', TODAY), ('Waitlist', 'Complete', TODAY),
                                  ('Waitlist', 'Draft', TODAY - timedelta(days=1))):
            self.assertFalse(rsvps_open(mode, status, day, TODAY), (mode, status, day))


class AnswerTests(unittest.TestCase):
    def says(self, line, player):
        a = rsvp_answer(line, player, NO_PLAYER)
        return a['state'], a['button'], a['going']

    def test_each_player(self):
        line = lineup([rsvp('a', 1), rsvp('b', 2), rsvp('c', 3)], capacity=3, entered=['e'])
        self.assertEqual(self.says(line, 'a'), ('going', 'Cancel RSVP', False))
        self.assertEqual(self.says(line, 'c'), ('waiting', 'Leave the waitlist', False))
        self.assertIn('number 1 on the waitlist', rsvp_answer(line, 'c', NO_PLAYER)['text'])
        self.assertEqual(self.says(line, 'e'), ('entered', None, None))
        self.assertEqual(self.says(line, 'z'), ('none', 'Join the waitlist', True))
        self.assertEqual((self.says(line, None)[0], rsvp_answer(line, None, NO_PLAYER)['text']), ('noPlayer', NO_PLAYER))

    def test_sold_out_only_stops_new_ones(self):
        line = lineup([rsvp('a', 1), rsvp('b', 2)], mode='SoldOut', capacity=2)
        self.assertEqual(self.says(line, 'z'), ('soldOut', None, None))
        self.assertEqual(self.says(line, 'a'), ('going', 'Cancel RSVP', False))

    def test_room_left(self):
        self.assertEqual(self.says(lineup([], capacity=2), 'z'), ('none', 'RSVP', True))

    def test_closed(self):
        closed = {'entered': {'e'}, 'going': [], 'waiting': [], 'summary': None}
        self.assertEqual(self.says(closed, 'z'), ('closed', None, None))
        self.assertEqual(self.says(closed, 'e'), ('entered', None, None))


class PageTests(unittest.TestCase):
    def view(self, summary, status='Draft', capacity=4):
        return build_event({'name': 'FNM', 'status': status, 'startDate': TODAY, 'formatName': 'Standard', 'hasTeams': False,
                            'bestOf': 1, 'groupCount': 1, 'playoffSize': 0, 'pairing': 'RoundRobin', 'capacity': capacity,
                            'rsvp': summary}, [], [])

    def test_the_hero_counts_rsvps(self):
        some = [rsvp('a', 1), rsvp('b', 2)]
        view = self.view(lineup(some, capacity=4)['summary'])
        self.assertIn('2 of 4 going', view['chips'])
        self.assertEqual(view['sub'], '2 spots left')
        self.assertEqual(self.view(lineup(some, capacity=2)['summary'])['sub'], 'Full, with a waitlist')
        self.assertEqual(self.view(lineup(some, mode='SoldOut', capacity=2)['summary'])['sub'], 'Sold out: all 2 spots are taken')
        self.assertEqual(self.view(lineup(some)['summary'], capacity=None)['sub'], 'RSVPs are open')

    def test_without_rsvps_nothing_changes(self):
        view = self.view(None)
        self.assertIsNone(view['rsvp'])
        self.assertIn('0 of 4 players', view['chips'])

    def test_a_started_event_shows_none(self):
        self.assertIsNone(self.view(lineup([rsvp('a', 1)])['summary'], status='Live')['rsvp'])


if __name__ == '__main__':
    unittest.main()
