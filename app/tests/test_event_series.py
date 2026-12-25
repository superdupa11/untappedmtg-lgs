"""Unit tests for entrant limits and weekly events (API/handlers/event_series.py, event_view.py). No
database: tests/parity/weekly_events.py covers the saving.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from datetime import date, timedelta

from API.handlers.event_series import WEEKS_AHEAD, dates_due
from API.handlers.event_view import build_event, entrant_count, group_series
from API.handlers.tournaments import MAX_CAPACITY, check_changes

FRIDAY = date(2027, 1, 8)
WEEK = timedelta(weeks=1)
SETTINGS = {'bestOf': 1, 'groupCount': 1, 'playoffSize': 4, 'pairing': 'RoundRobin', 'roundCount': None, 'capacity': None,
            'limitedType': None, 'setCode': None, 'rsvpMode': None}


class DatesTests(unittest.TestCase):
    def test_twelve_weeks_from_today(self):
        dates, following = dates_due(FRIDAY, FRIDAY)
        self.assertEqual((len(dates), dates[0], dates[-1]), (WEEKS_AHEAD, FRIDAY, FRIDAY + 11 * WEEK))
        self.assertEqual(following, FRIDAY + 12 * WEEK)

    def test_one_more_each_week(self):
        _, following = dates_due(FRIDAY, FRIDAY)
        self.assertEqual(dates_due(following, FRIDAY), ([], following))
        self.assertEqual(dates_due(following, FRIDAY + timedelta(days=1)), ([following], following + WEEK))

    def test_missed_weeks_are_skipped_on_the_same_weekday(self):
        dates, _ = dates_due(FRIDAY, FRIDAY + timedelta(days=17))
        self.assertEqual(dates[0], FRIDAY + 3 * WEEK)
        self.assertEqual({d.weekday() for d in dates}, {4})

    def test_a_far_start_makes_none_yet(self):
        far = FRIDAY + 20 * WEEK
        self.assertEqual(dates_due(far, FRIDAY), ([], far))


class CapacityTests(unittest.TestCase):
    def test_limit_must_fit_the_setup(self):
        for changes in ({'capacity': None}, {'capacity': 4}, {'capacity': MAX_CAPACITY}, {'capacity': 2, 'playoffSize': 0}):
            check_changes(SETTINGS, changes)
        for changes in ({'capacity': 3}, {'capacity': 0}, {'capacity': MAX_CAPACITY + 1}, {'capacity': 5, 'groupCount': 3},
                        {'capacity': 7, 'playoffSize': 8}):
            with self.assertRaises(ValueError, msg=changes):
                check_changes(SETTINGS, changes)

    def test_a_change_is_checked_against_the_limit_already_set(self):
        with self.assertRaises(ValueError):
            check_changes({**SETTINGS, 'capacity': 4}, {'playoffSize': 8})

    def test_counts(self):
        self.assertEqual([entrant_count(1, 'team'), entrant_count(3, 'player', 16), entrant_count(16, 'player', 16)],
                         ['1 team', '3 of 16 players', '16 of 16 players, full'])

    def view(self, entered, capacity, status='Draft'):
        entrants = [{'key': n, 'name': None, 'entryOrder': n, 'groupNumber': 1, 'seed': None, 'placement': None,
                     'players': [{'name': f'P{n}', 'colors': '', 'url': None}], 'standing': None} for n in range(entered)]
        return build_event({'name': 'FNM', 'status': status, 'startDate': FRIDAY, 'formatName': 'Standard', 'hasTeams': False,
                            'playoffSize': 4, 'capacity': capacity}, entrants, [])

    def test_event_page(self):
        self.assertEqual([self.view(*a)['sub'] for a in ((0, None), (0, 8), (3, None), (3, 8), (7, 8), (8, 8))],
                         ['Entries open', 'Entries open, with room for 8 players', '3 players entered so far',
                          '3 players entered so far, 5 spots left', '7 players entered so far, 1 spot left',
                          'Full: all 8 spots are taken'])
        self.assertIn('3 of 8 players', self.view(3, 8)['chips'])
        self.assertIn('0 of 8 players', self.view(0, 8)['chips'])
        self.assertIn('5 players', self.view(5, 8, 'Live')['chips'])


class GroupTests(unittest.TestCase):
    def test_later_dates_fold_under_the_next_one(self):
        def item(name, weeks, series=None, status='Draft'):
            return {'name': name, 'startDate': FRIDAY + weeks * WEEK, 'series': series, 'status': status}
        items = [item('unplayed', -1, 7), item('fnm1', 0, 7), item('prerelease', 0), item('modern1', 1, 8), item('fnm2', 1, 7),
                 item('fnm3', 2, 7)]
        folded = group_series(items, FRIDAY)
        self.assertEqual([i['name'] for i in folded], ['unplayed', 'fnm1', 'prerelease', 'modern1'])
        self.assertEqual([[m['name'] for m in i.get('more', [])] for i in folded], [[], ['fnm2', 'fnm3'], [], []])
        self.assertNotIn('more', items[1])

    def test_only_upcoming_events_fold(self):
        live = {'name': 'tonight', 'startDate': FRIDAY, 'series': 7, 'status': 'Live'}
        after = {'name': 'next', 'startDate': FRIDAY + WEEK, 'series': 7, 'status': 'Draft'}
        self.assertEqual([i['name'] for i in group_series([live, after], FRIDAY)], ['tonight', 'next'])


if __name__ == '__main__':
    unittest.main()
