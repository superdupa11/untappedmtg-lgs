"""New accounts on a site with and without email (Tududi 487): the setup code, staff approval, codes,
and proving an address later. No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest.mock import ANY, AsyncMock, patch

from fastapi import BackgroundTasks, HTTPException

import API.classes.c_auth as auth
import API.handlers.accounts as accounts
import API.handlers.central_sync as central_sync
import API.routers.auth as routes
from API.handlers.permissions import ROLE_ADMIN

HASH = auth.PWD_CONTEXT.hash("right")
WAITING = {"requestId": 3, "username": "sam", "email": "sam@example.com", "hashedPassword": HASH,
           "friendlyName": "Sam", "playerId": None}
NEW = {"username": " sam ", "friendly_name": "Sam", "email": "sam@example.com", "password": "long enough"}


class Accounts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.select = self.mock(accounts.sql, "select", [])
        self.insert_user = self.mock(accounts.users_repo, "insert_api_user", True)
        for name, value in (("_has_accounts", True), ("_setup_code", None), ("_confirming", {})):
            patcher = patch.object(accounts, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def mock(self, target, name, result):
        patcher = patch.object(target, name, AsyncMock(return_value=result))
        self.addCleanup(patcher.stop)
        return patcher.start()

    async def refused(self, call, status, says=""):
        with self.assertRaises(HTTPException) as caught:
            await call
        self.assertEqual(caught.exception.status_code, status, caught.exception.detail)
        self.assertIn(says, caught.exception.detail)

    async def register(self, mode, **over):
        with patch.object(accounts, "register_mode", AsyncMock(return_value=mode)), patch.object(accounts, "create", AsyncMock()) as create:
            answer = await routes.register.__wrapped__(None, routes.RegisterRequest(**{**NEW, **over}), BackgroundTasks())
        return answer, create


class Mode(Accounts):
    async def test_each_way(self):
        with redirect_stdout(io.StringIO()):
            for has_accounts, email, expected in ((False, True, accounts.SETUP), (False, False, accounts.SETUP),
                                                  (True, True, accounts.CODE), (True, False, accounts.APPROVAL)):
                accounts._has_accounts = False
                self.select.return_value = [{"userId": 1}] if has_accounts else []
                with self.subTest(accounts=has_accounts, email=email), patch.object(accounts.mail, "is_set_up", return_value=email):
                    self.assertEqual(await accounts.register_mode(), expected)

    async def test_a_set_up_site_stops_asking_the_database(self):
        accounts._has_accounts = False
        self.select.return_value = [{"userId": 1}]
        self.assertFalse(await accounts.setup_needed())
        self.assertFalse(await accounts.setup_needed())
        self.select.assert_awaited_once()


class FirstAccount(Accounts):
    def setUp(self):
        super().setUp()
        accounts._has_accounts = False
        self.log = io.StringIO()
        with redirect_stdout(self.log):
            self.code = accounts.setup_code()

    async def test_the_code_is_in_the_log_once(self):
        with redirect_stdout(self.log):
            self.assertEqual(accounts.setup_code(), self.code)
        self.assertEqual(self.log.getvalue().count(self.code), 1)
        self.assertRegex(self.code, r"^[A-HJKMNP-Z2-9]{4}-[A-HJKMNP-Z2-9]{4}$")

    async def test_typed_loosely(self):
        for typed in (self.code, self.code.lower(), self.code.replace("-", ""), f" {self.code[:4]} {self.code[5:]} "):
            self.assertTrue(accounts.is_setup_code(typed), typed)
        for typed in ("", None, "-", "é", self.code[:-1], self.code + "A", "XXXX-XXXX"):
            self.assertFalse(accounts.is_setup_code(typed), typed)

    async def test_makes_an_admin_whose_address_is_not_proved(self):
        answer, create = await self.register(accounts.SETUP, setup_code=self.code)
        self.assertEqual(answer["next"], "signin")
        create.assert_awaited_once_with("sam", "sam@example.com", ANY, "Sam", None, email_verified=False, role_id=ROLE_ADMIN)

    async def test_only_with_the_code(self):
        for typed in (None, "", "ABCD-EFGH2"):
            await self.refused(self.register(accounts.SETUP, setup_code=typed), 403, "setup code")
        self.insert_user.assert_not_awaited()

    async def test_only_once(self):
        await self.register(accounts.SETUP, setup_code=self.code)
        await self.refused(self.register(accounts.SETUP, setup_code=self.code), 409)

    async def test_a_short_password_is_refused(self):
        await self.refused(self.register(accounts.SETUP, setup_code=self.code, password="short"), 400, "8 characters")


class WithEmail(Accounts):
    async def test_a_code_proves_the_address(self):
        with patch.object(routes.mail, "send_verification_email", AsyncMock()) as send:
            answer, create = await self.register(accounts.CODE)
        self.assertEqual(answer["next"], "code")
        create.assert_not_awaited()
        code = send.await_args.args[2]
        with patch.object(accounts, "create", AsyncMock()) as create:
            await self.refused(routes.verify_registration.__wrapped__(None, routes.VerifyRequest(email="sam@example.com", code="nope")), 400)
            create.assert_not_awaited()
            await routes.verify_registration.__wrapped__(None, routes.VerifyRequest(email="sam@example.com", code=code))
        create.assert_awaited_once_with("sam", "sam@example.com", ANY, "Sam", None, email_verified=True)

    async def test_what_a_form_needs(self):
        for over, says in (({"username": "  "}, "Fill in"), ({"friendly_name": ""}, "Fill in"), ({"password": ""}, "Fill in"),
                           ({"username": "x" * 51}, "50"), ({"email": "sam"}, "email address"), ({"email": ""}, "email address")):
            with self.subTest(over=over):
                await self.refused(self.register(accounts.CODE, **over), 400, says)

    async def test_taken(self):
        self.select.return_value = [{"username": "SAM", "email": "other@example.com"}]
        await self.refused(self.register(accounts.CODE), 400, "Username already taken")
        self.select.return_value = [{"username": "other", "email": "SAM@example.com"}]
        await self.refused(self.register(accounts.CODE), 400, "Email already registered")

    def test_one_address_and_nothing_else(self):
        self.assertEqual(accounts.check_email(" sam@mail.example.com "), "sam@mail.example.com")
        for bad in (None, "", "sam", "sam@example", "a@b.com, c@d.com", "a@b.com;c@d.com", "Sam <a@b.com>", "a@b.com\nBcc: c@d.com",
                    "a b@c.com", "x" * 250 + "@b.com"):
            with self.subTest(bad=bad), self.assertRaises(HTTPException):
                accounts.check_email(bad)


class Approval(Accounts):
    def setUp(self):
        super().setUp()
        self.repo = {name: self.mock(accounts.requests_repo, name, result) for name, result in
                     (("list_waiting", []), ("insert", True), ("get", dict(WAITING)), ("delete", True))}

    async def test_registering_only_asks(self):
        answer, create = await self.register(accounts.APPROVAL, existing_player_id=7)
        self.assertEqual(answer["next"], "approval")
        create.assert_not_awaited()
        self.repo["insert"].assert_awaited_once_with("sam", "sam@example.com", ANY, "Sam", 7)

    async def test_asking_twice(self):
        self.repo["list_waiting"].return_value = [WAITING | {"username": "Sam", "email": "x@y.com"}]
        await self.refused(self.register(accounts.APPROVAL), 400, "already waiting")

    async def test_a_flood_is_stopped(self):
        self.repo["list_waiting"].return_value = [{"username": f"u{i}", "email": f"u{i}@x.com"} for i in range(accounts.MAX_WAITING)]
        await self.refused(self.register(accounts.APPROVAL), 503)

    async def test_approving_makes_a_player_whose_address_is_not_proved(self):
        with patch.object(accounts, "create", AsyncMock()) as create:
            self.assertEqual(await accounts.approve(3), "sam")
        create.assert_awaited_once_with("sam", "sam@example.com", HASH, "Sam", None, email_verified=False)

    async def test_two_people_answering_at_once(self):
        self.repo["delete"].return_value = False
        with patch.object(accounts, "create", AsyncMock()) as create:
            await self.refused(accounts.approve(3), 404)
        create.assert_not_awaited()
        await self.refused(accounts.decline(3), 404)

    async def test_a_name_taken_since_leaves_it_waiting(self):
        self.select.return_value = [{"username": "sam", "email": "other@example.com"}]
        await self.refused(accounts.approve(3), 400, "Username already taken")
        self.repo["delete"].assert_not_awaited()

    async def test_a_failure_puts_it_back(self):
        self.insert_user.return_value = False
        await self.refused(accounts.approve(3), 500)
        self.repo["insert"].assert_awaited_once_with("sam", "sam@example.com", HASH, "Sam", None)

    async def test_signing_in_while_waiting(self):
        for password, says in (("right", "waiting for an admin"), ("wrong", "Invalid username/password")):
            with patch.object(auth.requests_repo, "password_of", AsyncMock(return_value=HASH)):
                await self.refused(auth.UserDB(username="sam", password=password).authenticate_user(), 401, says)


    async def test_signing_in_before_the_database_is_updated(self):
        with patch.object(auth.requests_repo, "password_of", AsyncMock(side_effect=RuntimeError("no such table"))):
            await self.refused(auth.UserDB(username="sam", password="right").authenticate_user(), 401, "Invalid username/password")


class ProvingAnAddress(Accounts):
    def setUp(self):
        super().setUp()
        self.status = self.mock(accounts, "email_status", {"email": "old@example.com", "verified": False})
        self.send = self.mock(accounts.mail, "send_verification_email", None)
        self.save = self.mock(accounts.users_repo, "save_verified_email", True)
        patcher = patch.object(accounts.mail, "is_set_up", return_value=True)
        self.is_set_up = patcher.start()
        self.addCleanup(patcher.stop)

    async def test_the_code_saves_the_address_it_went_to(self):
        self.assertEqual(await accounts.send_email_code(5, "sam", "new@example.com"), "new@example.com")
        code = self.send.await_args.args[2]
        self.assertEqual(self.send.await_args.args[0], "new@example.com")
        with self.assertRaises(HTTPException):  # someone else's code
            await accounts.confirm_email(6, code)
        self.assertEqual(await accounts.confirm_email(5, f" {code} "), "new@example.com")
        self.save.assert_awaited_once_with(5, "new@example.com")
        await self.refused(accounts.confirm_email(5, code), 400, "expired")

    async def test_five_wrong_codes_end_it(self):
        await accounts.send_email_code(5, "sam", None)
        for _ in range(accounts.CODE_ATTEMPTS):
            await self.refused(accounts.confirm_email(5, "x"), 400, "Invalid")
        await self.refused(accounts.confirm_email(5, self.send.await_args.args[2]), 400, "expired")

    async def test_an_old_code_is_refused(self):
        await accounts.send_email_code(5, "sam", None)
        accounts._confirming[5]["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        await self.refused(accounts.confirm_email(5, self.send.await_args.args[2]), 400, "expired")

    async def test_when_no_code_is_sent(self):
        self.select.return_value = [{"userId": 9}]
        await self.refused(accounts.send_email_code(5, "sam", "taken@example.com"), 400, "Another account")
        self.is_set_up.return_value = False
        await self.refused(accounts.send_email_code(5, "sam", None), 503)
        self.status.return_value = {"email": "old@example.com", "verified": True}
        await self.refused(accounts.send_email_code(5, "sam", "new@example.com"), 400, "already confirmed")
        self.send.assert_not_awaited()


class Central(unittest.TestCase):
    def test_only_a_proved_address_is_sent(self):
        self.assertIn("CASE WHEN u.EmailVerified THEN u.Email END", central_sync._PLAYER_COLUMNS)
        self.assertEqual(central_sync._PLAYER_COLUMNS.count("u.Email "), 1)


if __name__ == "__main__":
    unittest.main()
