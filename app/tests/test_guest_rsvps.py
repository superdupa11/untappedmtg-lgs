"""Unit tests for RSVPs without an account (API/handlers/event_rsvps.py, Tududi 504): names, who may do
what, and the cookie. No database: tests/parity/event_rsvps.py covers the saving.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from fastapi import BackgroundTasks, HTTPException, Response
from starlette.requests import Request

from API.classes.c_auth import UserDB
from API.handlers import event_rsvps as er
from API.routers import tournaments as routes

NOON = datetime(2027, 1, 1, 12, tzinfo=timezone.utc)
CUSTOM = 3


def event(capacity=None):
    return {'tournament': {'tournamentId': 1, 'rsvpMode': 'Waitlist', 'status': 'Draft', 'startDate': None, 'gameFormatId': 1, 'capacity': capacity},
            'entrants': []}


def player(id, minutes):
    return {'player': id, 'playerUuid': f'uuid-{id}', 'active': True, 'going': True, 'at': NOON + timedelta(minutes=minutes), 'displayName': f'P{id}'}


def guest(id, minutes):
    return {'guest': id, 'player': er._guest_key(id), 'playerUuid': er._guest_key(id), 'going': True, 'at': NOON + timedelta(minutes=minutes),
            'displayName': f'G{id}'}


class NameTests(unittest.TestCase):
    def test_a_name_is_tidied(self):
        for typed, kept in (('  Sam   R. ', 'Sam R.'), ('Sam\nR', 'Sam R'), ('S\u200bam\u202e', 'Sam'), ('Zoe\u0308', 'Zo\u00eb'),
                            ("D'Arcy", "D'Arcy"), ('\u674e\u96f7', '\u674e\u96f7')):
            self.assertEqual(er.clean_guest_name(typed), kept)

    def test_a_name_is_needed(self):
        for typed in (None, '', '   ', 'S', '12', '...', '\u200b\u200b\u200b', 'x' * 51):
            with self.subTest(typed=typed), self.assertRaises(ValueError):
                er.clean_guest_name(typed)


class LineTests(unittest.IsolatedAsyncioTestCase):
    async def test_guests_share_the_line_and_the_limit(self):
        with patch.object(er, 'rows', AsyncMock(return_value=[player(5, 1), player(6, 3)])), \
                patch.object(er, 'guests', AsyncMock(return_value=[guest(5, 2), guest(9, 4)])), \
                patch.object(er.tm, 'entrant_size', AsyncMock(return_value=1)):
            line = await er.lineup(event(capacity=2), date(2027, 1, 1))
        self.assertEqual([r['player'] for r in line['going']], [5, 'guest-5'])
        self.assertEqual([r['player'] for r in line['waiting']], [6, 'guest-9'])
        self.assertEqual(line['summary']['label'], '2 of 2 going, 2 on the waitlist')


class RouteTests(unittest.IsolatedAsyncioTestCase):
    def request(self, cookie=None):
        return Request({'type': 'http', 'method': 'POST', 'path': '/api/events/7/guest-rsvp', 'query_string': b'', 'client': ('10.0.0.1', 1),
                        'headers': [(b'cookie', cookie.encode())] if cookie else []})

    async def save(self, body, token, cookie=None):
        response = Response()
        with patch.object(er, 'set_guest_rsvp', AsyncMock(return_value=token)) as saved, patch.object(er, 'guest_answer', AsyncMock(return_value={})), \
                patch('API.handlers.central_sync.pull_rsvps_now', AsyncMock()), patch.object(routes.cf, 'load_config', return_value={}):
            # __wrapped__: without the rate limit, which needs the running app.
            await routes.save_guest_rsvp.__wrapped__(7, routes.GuestRsvp(**body), self.request(cookie), response, BackgroundTasks())
        return saved.await_args.args, response.headers['set-cookie']

    async def test_the_key_is_kept_in_a_cookie_scripts_cannot_read(self):
        args, cookie = await self.save({'going': True, 'name': 'Sam'}, 'secret')
        self.assertEqual(args, (7, None, True, 'Sam'))
        for part in ('guest_rsvp_7=secret', 'HttpOnly', 'Path=/api/events/7/guest-rsvp', 'SameSite=lax'):
            self.assertIn(part, cookie)

    async def test_canceling_uses_the_cookie_and_clears_it(self):
        args, cookie = await self.save({'going': False}, None, cookie='guest_rsvp_7=secret; guest_rsvp_8=other')
        self.assertEqual(args, (7, 'secret', False, None))
        self.assertIn('Max-Age=0', cookie)

    async def test_staff_taking_a_guest_off_tells_central(self):
        tasks, staff = BackgroundTasks(), UserDB(username="staff", id=7, role_id=CUSTOM, levels={'events': 'edit'})
        with patch.object(er, 'remove_guest', AsyncMock()) as removed:
            await routes.remove_guest(7, 1, tasks, staff)
        self.assertEqual((removed.await_args.args[:2], [t.func.__name__ for t in tasks.tasks]), ((7, 1), ['push_events_to_central']))

    async def test_only_a_role_that_edits_players_can_make_one(self):
        events_only = UserDB(username="staff", id=7, role_id=CUSTOM, levels={'events': 'edit'})
        with patch.object(er, 'match_guest', AsyncMock()) as match, self.assertRaises(HTTPException) as caught:
            await routes.check_in_guest(7, 1, routes.GuestMatch(newPlayer='Sam'), BackgroundTasks(), events_only)
        self.assertEqual((caught.exception.status_code, match.await_count), (403, 0))


if __name__ == "__main__":
    unittest.main()
