"""The Register page (Tududi 487), and where it sends people once they've signed in."""
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import API.handlers.accounts as accounts
from API.classes.c_auth import RETURNING_COOKIE, ROLE_PLAYER, UserDB, WebAuthRequired
from API.routers import api
from Web.routers import home

WEB = Path(home.__file__).resolve().parent.parent
PLAYER = UserDB(username="player", id=2, role_id=ROLE_PLAYER)


class RegisterPageTests(unittest.IsolatedAsyncioTestCase):
    async def sent_to(self, redirect):
        return (await home.register_page(None, redirect, PLAYER)).headers["location"]

    async def test_signing_in_goes_back_to_the_page_they_came_from(self):
        for path in ("/events/4", "/games?game_format_id=1&all=1", "/join?session=ab-12", "/players?search=J%C3%B6rg%20L", "/"):
            with self.subTest(path=path):
                self.assertEqual(await self.sent_to(path), path)

    async def test_signing_in_goes_home_when_there_is_no_page_to_go_back_to(self):
        for path in ("", "/register", "/register?redirect=%2Fdecks"):
            with self.subTest(path=path):
                self.assertEqual(await self.sent_to(path), "/home")

    async def test_never_leaves_the_site(self):
        for path in ("https://evil.example/", "//evil.example/", "/\\evil.example/", "\\\\evil.example/", "/\t/evil.example/",
                     "\t//evil.example/", " //evil.example/", "/\n/evil.example/", "/decks\r\nSet-Cookie: a=b", "/decks\n",
                     "javascript:alert(1)", "evil.example", "events/4"):
            with self.subTest(path=path):
                self.assertEqual(await self.sent_to(path), "/home")

    async def test_a_guest_gets_the_form_for_how_this_site_adds_people(self):
        for mode in (accounts.SETUP, accounts.CODE, accounts.APPROVAL):
            with self.subTest(mode=mode), patch.object(home.templates, "TemplateResponse") as render, \
                    patch.object(accounts, "register_mode", AsyncMock(return_value=mode)):
                await home.register_page(None, "/events/4", None)
                self.assertEqual(render.call_args.args[1:], ("register.html", {"mode": mode}))

    async def opened(self, path, cookies=(), setup=False, admin_required=False):
        """Where a guest who opens `path` goes, or what the page they get there is told."""
        request = SimpleNamespace(url=SimpleNamespace(path=path), cookies=dict.fromkeys(cookies, "1"))
        with patch.object(home.templates, "TemplateResponse") as render, \
                patch.object(accounts, "setup_needed", AsyncMock(return_value=setup)):
            answer = await api.web_auth_required(request, WebAuthRequired(admin_required))
        return render.call_args.args[2] if render.called else answer.headers["location"]

    async def test_the_front_door(self):
        self.assertEqual(await self.opened("/home"), "/register")
        self.assertTrue((await self.opened("/home", [RETURNING_COOKIE]))["open_login"])
        self.assertEqual(await self.opened("/home", [RETURNING_COOKIE], setup=True), "/register")

    async def test_other_pages_ask_a_guest_to_sign_in(self):
        for path, admin in (("/decks/create", False), ("/admin", True)):
            for cookies in ([], [RETURNING_COOKIE]):
                with self.subTest(path=path, cookies=cookies):
                    self.assertEqual(await self.opened(path, cookies, admin_required=admin),
                                     {"admin_required": admin, "open_login": False})

    def test_the_page_has_every_field_its_scripts_use(self):
        ids = {found for template in ("register.html", "layout.html")
               for found in re.findall(r'id="([\w-]+)"', (WEB / "templates" / template).read_text())}
        for script in ("pages/register.js", "layout.js"):
            used = set(re.findall(r'"((?:reg|register|verify|wait|login|done)[A-Z]\w+)"', (WEB / "static" / script).read_text()))
            self.assertTrue(used)
            self.assertEqual(used - ids, set(), script)


if __name__ == "__main__":
    unittest.main()
