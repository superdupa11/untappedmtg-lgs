"""Unit tests for sign-in not revealing which usernames exist (Tududi 480). No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

import API.classes.c_auth as auth

HASH = auth.PWD_CONTEXT.hash("right")


def row(active=1):
    return [{"user_id": 1, "username": "sam", "email": "", "hashed_password": HASH, "active": active,
             "playerId": None, "roleId": 2, "roleName": "Player"}]


class SignIn(unittest.IsolatedAsyncioTestCase):
    async def sign_in(self, rows, password):
        with patch.object(auth.sql, "select", AsyncMock(return_value=rows)):
            return await auth.UserDB(username="sam", password=password).authenticate_user()

    async def refusal(self, rows, password):
        with self.assertRaises(HTTPException) as caught:
            await self.sign_in(rows, password)
        return caught.exception.status_code, caught.exception.detail, caught.exception.headers

    async def test_right_password(self):
        self.assertEqual((await self.sign_in(row(), "right")).id, 1)

    async def test_unknown_user_wrong_password_and_inactive_user_look_alike(self):
        wrong = await self.refusal(row(), "wrong")
        self.assertEqual(wrong[0], 401)
        self.assertEqual(await self.refusal([], "wrong"), wrong)
        self.assertEqual(await self.refusal(row(active=0), "wrong"), wrong)

    async def test_unknown_user_still_checks_a_password(self):
        with patch.object(auth.UserDB, "verify_password", return_value=False) as verify:
            await self.refusal([], "wrong")
        verify.assert_called_once()

    async def test_inactive_user_with_the_right_password(self):
        self.assertEqual((await self.refusal(row(active=0), "right"))[1], "User is inactive!")
