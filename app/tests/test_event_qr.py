"""Unit tests for the printed event QR codes (API/handlers/event_qr.py, Tududi 504): where they point, and
which dates get one. No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import base64
import unittest
from datetime import date, time, timedelta
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from starlette.requests import Request

from API.classes.c_auth import ROLE_ADMIN, UserDB
from API.handlers import event_qr, tournaments
from API.routers import admin
from Web.routers import home

TODAY = date.today()


def event(id, days=7, series=None, rsvp='Waitlist', status='Draft'):
    return {'tournamentId': id, 'name': f'Event {id}', 'status': status, 'startDate': TODAY + timedelta(days=days),
            'startTime': time(18, 30), 'gameFormatName': 'Limited', 'limitedType': 'Booster', 'setCode': 'BLB',
            'seriesId': series, 'rsvpMode': rsvp}


class AddressTests(unittest.TestCase):
    def test_a_good_address_is_tidied(self):
        for typed, saved in ((' https://stats.example.com/ ', 'https://stats.example.com'), ('http://192.168.1.20:8080', 'http://192.168.1.20:8080'),
                             ('', ''), ('  ', '')):
            self.assertEqual(event_qr.check_site_url(typed), saved)

    def test_an_address_a_phone_cannot_open_is_refused(self):
        for typed in ('stats.example.com', 'ftp://stats.example.com', 'https://', 'https://stats.example.com/events', 'https://stats.example.com?a=1',
                      'https://my store.com', 'https://stats.example.com:port', 'http://localhost:8080', 'http://127.0.0.1', 'http://0.0.0.0', 'http://[::1]:80'):
            with self.subTest(typed=typed), self.assertRaises(ValueError):
                event_qr.check_site_url(typed)

    def test_the_saved_address_wins_over_the_one_staff_are_on(self):
        site = event_qr.site({'site_url': 'https://stats.example.com'}, 'http://localhost:8080/')
        self.assertEqual(site, {'url': 'https://stats.example.com', 'saved': True, 'dead': False, 'wifi': None})

    def test_with_none_saved_localhost_is_a_dead_code(self):
        site = event_qr.site({}, 'http://localhost:8080/')
        self.assertEqual((site['url'], site['saved'], site['dead']), ('http://localhost:8080', False, True))
        self.assertFalse(event_qr.site({}, 'https://stats.example.com/')['dead'])

    def test_a_bad_address_from_the_environment_is_not_printed(self):
        with patch.object(event_qr.logger, 'error'):
            self.assertEqual(event_qr.site({'site_url': 'http://localhost'}, 'https://stats.example.com/')['url'], 'https://stats.example.com')

    def test_when_the_page_mentions_wifi(self):
        wifi = lambda url, **settings: event_qr.site({'site_url': url, **settings}, 'http://x/')['wifi']
        self.assertIsNone(wifi('https://stats.example.com'))
        self.assertIsNone(wifi('http://8.8.8.8'))
        for url in ('http://192.168.1.20:8080', 'http://10.0.0.5', 'http://store.local', 'http://store.home.arpa', 'http://tracker'):
            self.assertEqual(wifi(url), "First, join the store's Wi-Fi", url)
        self.assertEqual(wifi('https://stats.example.com', site_wifi='Guest'), 'First, join our Wi-Fi: Guest')
        self.assertEqual(wifi('https://stats.example.com', site_wifi=1234), 'First, join our Wi-Fi: 1234')  # .env values are read as JSON


class SheetTests(unittest.TestCase):
    def test_a_sheet(self):
        sheet = event_qr.sheet({**event(5), 'startDate': date(2027, 1, 8)}, 'https://stats.example.com')
        qr = sheet.pop('qr')
        self.assertEqual(sheet, {'name': 'Event 5', 'when': 'Fri, Jan 8, 2027 · 6:30 PM', 'details': 'Draft · BLB · Limited',
                                 'url': 'https://stats.example.com/events/5', 'typed': 'stats.example.com/events/5'})
        kind, data = qr.split(',')
        self.assertEqual(kind, 'data:image/svg+xml;base64')
        self.assertIn(b'<svg', base64.b64decode(data))


class PageTests(unittest.IsolatedAsyncioTestCase):
    async def page(self, id, events, every=False, headers=()):
        request = Request({'type': 'http', 'method': 'GET', 'path': f'/events/{id}/qr', 'query_string': b'', 'scheme': 'http',
                           'server': ('stats.example.com', 80), 'headers': [(b'host', b'stats.example.com'), *headers]})
        with patch.object(tournaments, 'list_tournaments', AsyncMock(return_value=events)), patch.object(home.cf, 'load_config', return_value={}):
            return await home.event_qr_page(request, id, every)

    async def printed(self, *args, **kwargs):
        return [s['typed'].split('/')[-1] for s in (await self.page(*args, **kwargs)).context['sheets']]

    async def test_a_weekly_event_prints_one_date_or_every_open_one(self):
        events = [event(4, 21, 1, rsvp=None), event(3, 14, 1), event(9, 7, 2), event(8, 7), event(2, 7, 1), event(1, -7, 1)]
        self.assertEqual(await self.printed(3, events), ['3'])
        self.assertEqual(await self.printed(3, events, every=True), ['2', '3'])
        self.assertEqual(await self.printed(8, events, every=True), ['8'])

    async def test_no_code_for_an_event_that_takes_no_rsvps(self):
        for closed, why in ((event(1, rsvp=None), "take RSVPs"), (event(1, days=-1), "gone by"), (event(1, status='Live'), "has started")):
            page = await self.page(1, [closed])
            self.assertEqual(page.context['sheets'], [])
            self.assertIn(why, page.body.decode())

    async def test_an_unknown_event_is_a_404(self):
        self.assertEqual((await self.page(7, [event(1)])).status_code, 404)

    async def test_https_in_front_of_the_app_is_kept(self):
        page = await self.page(1, [event(1)], headers=[(b'x-forwarded-proto', b'https')])
        self.assertEqual(page.context['sheets'][0]['url'], 'https://stats.example.com/events/1')
        self.assertEqual((await self.page(1, [event(1)])).context['sheets'][0]['url'], 'http://stats.example.com/events/1')


class SettingsTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_address_is_checked_before_it_is_saved(self):
        user = UserDB(username="admin", role_id=ROLE_ADMIN)
        with patch.object(admin, '_write_section') as write:
            await admin.update_server_config(admin.ServerInfoUpdate(site_url='https://stats.example.com/', site_wifi=' Guest '), user)
            write.assert_called_once_with('Server-Info', {'site_url': 'https://stats.example.com', 'site_wifi': 'Guest'})
            with self.assertRaises(HTTPException) as caught:
                await admin.update_server_config(admin.ServerInfoUpdate(site_url='http://localhost:8080'), user)
            self.assertEqual((caught.exception.status_code, write.call_count), (400, 1))


if __name__ == "__main__":
    unittest.main()
