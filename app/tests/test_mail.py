"""Email settings and sending through a mailbox (Tududi 487). Nothing is sent.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import errno
import os
import smtplib
import socket
import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

import API.handlers.mail as mail
import API.routers.admin as admin

GMAIL = {"mail_method": "smtp", "smtp_host": "smtp.gmail.com", "smtp_username": "store@gmail.com", "smtp_password": "app-pass"}


def saved(**fields):
    return patch.object(mail.cf, "load_config", lambda section: dict(fields) if section == "Server-Info" else {"instance_name": "The Shop"})


class Settings(unittest.TestCase):
    def check(self, method, set_up, **fields):
        with self.subTest(fields=fields), saved(**fields):
            self.assertEqual((mail.settings()["method"], mail.is_set_up()), (method, set_up))

    def test_what_counts_as_set_up(self):
        self.check("off", False)
        self.check("off", False, mailtrap_key="")
        self.check("off", False, mailtrap_key="CHANGE_ME_mailtrap_api_key", mailtrap_sender="hello@yourdomain.com")
        self.check("mailtrap", True, mailtrap_key="k")  # sites from before there was a choice
        self.check("off", False, mail_method="off", mailtrap_key="k")
        self.check("mailtrap", False, mail_method="mailtrap")
        self.check("smtp", True, **GMAIL)
        self.check("smtp", False, mail_method="smtp", smtp_username="store@gmail.com")
        self.check("smtp", False, mail_method="smtp", smtp_host="relay")  # nobody for it to come from

    def test_who_it_comes_from(self):
        for fields, sender in ((GMAIL, "store@gmail.com"), (GMAIL | {"mail_from": "hi@shop.com"}, "hi@shop.com"),
                               ({"mailtrap_key": "k", "mailtrap_sender": "hi@shop.com"}, "hi@shop.com")):
            with self.subTest(fields=fields), saved(**fields):
                self.assertEqual(mail.settings()["from_address"], sender)

    def test_a_google_app_password_as_google_shows_it(self):
        for typed, used in (("abcd efgh ijkl mnop", "abcdefghijklmnop"), (" abcd\xa0efgh\xa0ijkl\xa0mnop ", "abcdefghijklmnop"),
                            ("abcdefghijklmnop", "abcdefghijklmnop"), ("correct horse battery staple", "correct horse battery staple")):
            with self.subTest(typed=typed), saved(**GMAIL | {"smtp_password": typed}):
                self.assertEqual(mail.settings()["smtp_password"], used)

    def test_env_values_are_reported(self):
        with patch.dict(os.environ, {"SERVER_INFO_MAILTRAP_KEY": "k", "SERVER_INFO_PORT": "80"}):
            self.assertEqual(mail.set_in_env(), ["mailtrap_key"])


class Mailbox(unittest.TestCase):
    def send(self, starttls=True, **fields):
        server = MagicMock()
        server.__enter__.return_value = server
        server.has_extn.return_value = starttls
        with saved(**(GMAIL | fields)), patch.object(smtplib, "SMTP", return_value=server) as plain, \
                patch.object(smtplib, "SMTP_SSL", return_value=server) as tls:
            try:
                mail._send("sam@example.com", "Hello", "Body", {"X-Extra": "1"})
            finally:
                self.opened = "tls" if tls.called else "plain" if plain.called else None
        return server

    def test_the_connection_is_encrypted_before_the_password(self):
        server = self.send()
        self.assertEqual(self.opened, "plain")
        steps = [call[0] for call in server.method_calls]
        self.assertLess(steps.index("starttls"), steps.index("login"))
        server.login.assert_called_once_with("store@gmail.com", "app-pass")
        message = server.send_message.call_args.args[0]
        self.assertEqual((message["To"], message["From"], message["Subject"], message["X-Extra"]),
                         ("sam@example.com", "MTG Stats Tracker <store@gmail.com>", "Hello", "1"))
        self.assertEqual(message.get_content(), "Body\n")

    def test_port_465_is_encrypted_from_the_start(self):
        server = self.send(smtp_port=465)
        self.assertEqual(self.opened, "tls")
        server.starttls.assert_not_called()

    def test_a_password_never_goes_out_unencrypted(self):
        with self.assertRaises(mail.MailError):
            self.send(starttls=False)

    def test_a_local_relay_needs_no_password(self):
        server = self.send(starttls=False, smtp_username="", mail_from="store@home.example")
        server.login.assert_not_called()
        server.send_message.assert_called_once()

    def test_a_server_that_hangs_up_on_a_wrong_password(self):  # as Gmail does
        server = MagicMock()
        server.__enter__.return_value, server.__exit__.return_value = server, False
        server.login.side_effect = smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
        with saved(**GMAIL), patch.object(smtplib, "SMTP", return_value=server), self.assertRaises(smtplib.SMTPException) as caught:
            mail._send("sam@example.com", "Hello", "Body")
        self.assertIn("app password", mail.explain(caught.exception))
        server.send_message.assert_not_called()

    def test_a_password_that_cant_be_sent_stays_out_of_the_error(self):
        server = MagicMock()
        server.__enter__.return_value, server.__exit__.return_value = server, False
        server.login.side_effect = lambda user, password: password.encode("ascii")
        with saved(**GMAIL | {"smtp_password": "pässword"}), patch.object(smtplib, "SMTP", return_value=server), \
                self.assertRaises(mail.MailError) as caught:
            mail._send("sam@example.com", "Hello", "Body")
        self.assertNotIn("ä", repr(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)

    def test_failures_in_plain_words(self):
        for exc, says in ((smtplib.SMTPAuthenticationError(535, b"no"), "app password"), (TimeoutError(), "Couldn't reach"),
                          (ConnectionRefusedError(), "Couldn't reach"),
                          (mail.mt.exceptions.AuthorizationError(["Unauthorized"]), "Mailtrap refused"),
                          (OSError(errno.ENETUNREACH, "Network is unreachable"), "Couldn't reach"),
                          (smtplib.SMTPServerDisconnected("closed"), "Couldn't reach"), (socket.gaierror(8, "no"), "no mail server"), (mail.MailError("Because"), "Because")):
            self.assertIn(says, mail.explain(exc))


class SettingsPage(unittest.IsolatedAsyncioTestCase):
    async def save(self, before, **fields):
        with saved(**before), patch.object(admin, "_write_section") as write:
            await admin.update_mail_config(admin.MailUpdate(**fields))
        self.assertEqual(write.call_args.args[0], "Server-Info")
        return write.call_args.args[1]

    async def refused(self, says, **fields):
        with self.assertRaises(HTTPException) as caught:
            await self.save({}, **fields)
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIn(says, caught.exception.detail)

    async def test_no_secret_is_sent(self):
        with saved(**GMAIL, mailtrap_key="trap-key"):
            sent = await admin.get_mail_config()
        self.assertNotIn("app-pass", str(sent))
        self.assertNotIn("trap-key", str(sent))
        self.assertTrue(sent["smtp_password_set"] and sent["mailtrap_key_set"] and sent["set_up"])

    async def test_an_empty_secret_keeps_the_saved_one(self):
        fields = GMAIL | {"smtp_password": ""}
        self.assertNotIn("smtp_password", await self.save(GMAIL, **fields))
        self.assertNotIn("mailtrap_key", await self.save(GMAIL, **fields))
        self.assertEqual((await self.save(GMAIL, **GMAIL | {"smtp_password": "new"}))["smtp_password"], "new")

    async def test_what_is_refused(self):
        await self.refused("Pick how", mail_method="pigeon")
        await self.refused("mail server", mail_method="smtp")
        await self.refused("come from", mail_method="smtp", smtp_host="h", smtp_username="store")
        await self.refused("1 to 65535", mail_method="smtp", smtp_host="h", smtp_username="a@b.com", smtp_port=0)
        await self.refused("Mailtrap API key", mail_method="mailtrap", mail_from="a@b.com")

    async def test_turning_it_off_keeps_the_rest(self):
        written = await self.save(GMAIL, mail_method="off", smtp_host="smtp.gmail.com", smtp_username="store@gmail.com")
        self.assertEqual((written["mail_method"], written["smtp_host"]), ("off", "smtp.gmail.com"))


if __name__ == "__main__":
    unittest.main()
