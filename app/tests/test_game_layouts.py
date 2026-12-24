"""Unit tests for a layout's iPhone version (API/routers/game_layouts.py, Tududi 463). No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest

from fastapi.exceptions import HTTPException

from API.routers.game_layouts import _phone_with_seat_details, _validated_phone_components


def player(seat, **kw):
    card = {'id': f'p_{seat}', 'type': 'player', 'seat': seat, 'name': f'Player {seat}', 'color': 'U',
            'team': None, 'startingLife': None, 'cx': 100, 'cy': 100, 'w': 300, 'h': 180, 'rot': 0}
    card.update(kw)
    return card


STAR = {'id': 'star_1', 'type': 'star', 'cx': 437, 'cy': 190, 'w': 120, 'h': 120, 'rot': 0}


class ValidatedPhoneComponents(unittest.TestCase):
    def setUp(self):
        self.ipad = [player(1, name='Ash'), player(2, color='R', team='A'), STAR]

    def test_same_seats_and_details_pass(self):
        phone = [player(1, name='Ash', cx=250, w=368, h=184), player(2, color='R', team='A', rot=180), STAR]
        self.assertEqual(_validated_phone_components(phone, self.ipad, 2), phone)

    def test_geometry_may_differ_but_details_may_not(self):
        phone = [player(1, name='Ash'), player(2, color='G', team='A')]
        with self.assertRaises(HTTPException) as ctx:
            _validated_phone_components(phone, self.ipad, 2)
        self.assertEqual(ctx.exception.detail, "Seat 2's color is different on the iPad and iPhone layouts")

    def test_missing_detail_counts_as_none(self):
        phone = [player(1, name='Ash'), {k: v for k, v in player(2, color='R', team='A').items() if k != 'startingLife'}]
        _validated_phone_components(phone, self.ipad, 2)

    def test_its_own_checks_name_the_iphone(self):
        with self.assertRaises(HTTPException) as ctx:
            _validated_phone_components([player(1, name='Ash')], self.ipad, 2)
        self.assertTrue(ctx.exception.detail.startswith('iPhone layout: The layout has 1 player card(s)'))

    def test_not_a_list(self):
        with self.assertRaises(HTTPException):
            _validated_phone_components({'components': []}, self.ipad, 2)

    def test_a_phone_plays_up_to_4(self):
        four = [player(n) for n in range(1, 5)]
        self.assertEqual(_validated_phone_components(four, four, 4), four)
        five = [player(n) for n in range(1, 6)]
        with self.assertRaises(HTTPException) as ctx:
            _validated_phone_components(five, five, 5)
        self.assertEqual(ctx.exception.detail,
                         "Phones play up to 4 players, so a 5-player layout can't have an iPhone layout")


class PhoneWithSeatDetails(unittest.TestCase):
    def test_takes_the_new_ipad_details_and_keeps_its_geometry(self):
        stored = [STAR, player(2, cx=624, rot=180), player(1, cx=250)]
        ipad = [player(1, name='Ash', color='W', startingLife=30), player(2, team='B')]
        kept = _phone_with_seat_details(stored, ipad)
        self.assertEqual(kept[0], STAR)
        self.assertEqual((kept[1]['cx'], kept[1]['rot'], kept[1]['team']), (624, 180, 'B'))
        self.assertEqual((kept[2]['cx'], kept[2]['name'], kept[2]['color'], kept[2]['startingLife']), (250, 'Ash', 'W', 30))

    def test_different_seats_are_refused(self):
        with self.assertRaises(HTTPException):
            _phone_with_seat_details([player(1), player(2)], [player(1), player(2), player(3)])


if __name__ == '__main__':
    unittest.main()
