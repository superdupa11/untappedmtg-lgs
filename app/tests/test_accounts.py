"""Unit tests: only staff change elimination methods (Tududi 497), and players can change their own
display name without losing their session (Tududi 498). No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from starlette.routing import Match

import API.classes.c_auth as auth
import API.routers.auth as auth_routes
import API.routers.elimination_methods as elimination_methods


def dependencies(dependant):
    found = {dependant.call}
    for child in dependant.dependencies:
        found |= dependencies(child)
    return found


class EliminationMethods(unittest.TestCase):
    def test_writes_need_the_lookups_area_and_reads_dont(self):
        writes = 0
        edits_lookups = auth.require_access("lookups", "edit")
        for route in elimination_methods.router.routes:
            guarded = edits_lookups in dependencies(route.dependant)
            is_write = route.methods != {"GET"}
            writes += is_write
            self.assertEqual(guarded, is_write, f"{route.methods} {route.path}")
        self.assertEqual(writes, 5)


class DisplayName(unittest.IsolatedAsyncioTestCase):
    def test_users_me_reaches_its_own_route(self):
        scope = {"type": "http", "method": "PATCH", "path": "/api/users/me", "root_path": "", "headers": []}
        first = next(r for r in auth_routes.router.routes if r.matches(scope)[0] == Match.FULL)
        self.assertIs(first.endpoint, auth_routes.patch_own_user)

    async def rename(self, username):
        with patch.object(auth_routes.sql, "select", AsyncMock(return_value=[])), \
                patch.object(auth_routes.users_repo, "rename_api_user", AsyncMock(return_value=True)) as rename:
            await auth_routes.patch_own_user(auth_routes.PatchOwnUser(username=username), auth.UserDB(username="old", id=5))
        return rename

    async def test_rename_trims_and_ignores_blank(self):
        (await self.rename("  new  ")).assert_awaited_once_with(5, "new")
        (await self.rename("   ")).assert_not_awaited()


class SessionToken(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # A fresh clone has no config.ini, so no key.
        key = patch.object(auth, "SECRET_KEY", "x" * 32)
        key.start()
        self.addCleanup(key.stop)

    async def lookup(self, claims, rows):
        token = auth.create_access_token(claims)
        with patch.object(auth.sql, "select", AsyncMock(return_value=rows)) as select:
            user = await auth.get_current_user(token)
        return user, select.await_args

    ROW = [{"user_id": 5, "username": "new", "email": "", "hashed_password": "", "active": 1,
            "playerId": None, "roleId": 2, "roleName": "Player"}]

    async def test_token_follows_the_account_through_a_rename(self):
        user, call = await self.lookup(auth.token_claims(auth.UserDB(username="old", id=5)), self.ROW)
        self.assertEqual(user.username, "new")
        self.assertIn("u.UserID = ?", call.args[0])
        self.assertEqual(call.kwargs["params"], (5,))

    async def test_older_token_goes_by_username(self):
        _, call = await self.lookup({"sub": "new"}, self.ROW)
        self.assertEqual(call.kwargs["params"], ("new",))

    async def test_token_for_a_missing_account_is_refused(self):
        with self.assertRaises(HTTPException) as caught:
            await self.lookup({"sub": "gone", "uid": 9}, [])
        self.assertEqual(caught.exception.status_code, 401)
