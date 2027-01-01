import asyncio
import errno
import os
import re
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

import mailtrap as mt

import API.handlers.config as cf
from API.handlers.secret_check import is_placeholder


# Every email here is either required or optional. Required ones (sign-up codes, the code that
# confirms an address later, and Server Settings' test) use _send and always go out. Optional ones
# use _send_optional and go only to players whose Players.OptionalEmails is on, checked by the
# caller, and carry a way to turn them off. None send today: wishlist alerts, the only one, went
# with the Shop on 2026-11-16 (git tag archive/inventory-orders).
#
# Adding an email? Confirm with the project owner which category it belongs in before wiring it.
# Account, security and order emails are usually required; alerts, digests and news optional. The
# switch is labelled "wishlist alerts" on Central's unsubscribe page, which is the only place to set
# it since Edit Player's checkbox went. So a new optional email also needs a decision on sharing that
# switch or getting its own, and a place to set it here for stores that aren't connected to Central.
# This store's switch covers only this store's emails: Central and other stores have their own.

OFF, SMTP, MAILTRAP = "off", "smtp", "mailtrap"
METHODS = (OFF, SMTP, MAILTRAP)
SMTP_TLS_PORT = 465  # encrypted from the start; every other port starts plain and switches (STARTTLS)
TIMEOUT_SECONDS = 20

# [Server-Info]'s mail settings, all optional. Without mail_method, a Mailtrap key alone turns email
# on, as it did before there was a choice.
FIELDS = ("mail_method", "mail_from", "mail_from_name", "smtp_host", "smtp_port", "smtp_username",
          "smtp_password", "mailtrap_key")

# Google shows an app password in four groups of four. It works without the spaces, and copying it
# can bring non-breaking ones, which smtplib can't send.
_GOOGLE_APP_PASSWORD = re.compile(r"[a-z]{4}(?:\s[a-z]{4}){3}")


class MailError(Exception):
    """Why an email couldn't be sent, in words for whoever is setting it up."""


def settings() -> dict:
    """What's in force: config.ini, with .env over it."""
    saved = cf.load_config("Server-Info")
    # .env.example's CHANGE_ME values are the same as nothing.
    saved = {k: v for k, v in saved.items() if v not in (None, "") and not is_placeholder(v)}
    method = saved.get("mail_method")
    if method not in METHODS:
        method = MAILTRAP if saved.get("mailtrap_key") else OFF
    username = str(saved.get("smtp_username", ""))
    password = str(saved.get("smtp_password", ""))
    if _GOOGLE_APP_PASSWORD.fullmatch(password.strip()):
        password = "".join(password.split())
    default_from = username if method == SMTP else saved.get("mailtrap_sender", "noreply@mtgstats.local")
    return {
        "method": method,
        "from_address": saved.get("mail_from") or default_from,
        "from_name": saved.get("mail_from_name") or saved.get("mailtrap_sender_name", "UntappedMTG LGS"),
        "smtp_host": saved.get("smtp_host", ""),
        "smtp_port": int(saved.get("smtp_port", 587)),
        "smtp_username": username,
        "smtp_password": password,
        "mailtrap_key": saved.get("mailtrap_key", ""),
    }


def set_in_env() -> list[str]:
    """The FIELDS that .env sets, which win over anything saved in Server Settings."""
    return [f for f in FIELDS if f"SERVER_INFO_{f.upper()}" in os.environ]


def is_set_up() -> bool:
    s = settings()
    if s["method"] == SMTP:
        return bool(s["smtp_host"] and s["from_address"])
    return s["method"] == MAILTRAP and bool(s["mailtrap_key"])


def _send(to_email: str, subject: str, body: str, headers: dict | None = None) -> None:
    s = settings()
    if s["method"] == SMTP:
        _send_smtp(s, to_email, subject, body, headers)
        return
    mail = mt.Mail(
        sender=mt.Address(email=s["from_address"], name=s["from_name"]),
        to=[mt.Address(email=to_email)],
        subject=subject,
        text=body,
        category="Transactional",
        headers=headers,
    )
    mt.MailtrapClient(token=s["mailtrap_key"]).send(mail)


def _send_smtp(s: dict, to_email: str, subject: str, body: str, headers: dict | None = None) -> None:
    message = EmailMessage()
    message["From"] = formataddr((s["from_name"], s["from_address"]))
    message["To"] = to_email
    message["Subject"] = subject
    message["Date"] = formatdate()
    message["Message-ID"] = make_msgid(domain=s["from_address"].rpartition("@")[2] or None)
    for name, value in (headers or {}).items():
        message[name] = value
    message.set_content(body)

    context = ssl.create_default_context()
    if s["smtp_port"] == SMTP_TLS_PORT:
        server = smtplib.SMTP_SSL(s["smtp_host"], s["smtp_port"], timeout=TIMEOUT_SECONDS, context=context)
    else:
        server = smtplib.SMTP(s["smtp_host"], s["smtp_port"], timeout=TIMEOUT_SECONDS)
    with server:
        if s["smtp_port"] != SMTP_TLS_PORT:
            server.ehlo()
            if server.has_extn("starttls"):
                server.starttls(context=context)
                server.ehlo()
            elif s["smtp_username"]:
                raise MailError("The mail server doesn't offer an encrypted connection, so the password wasn't sent to it")
        if s["smtp_username"]:
            try:
                server.login(s["smtp_username"], s["smtp_password"])
            except smtplib.SMTPServerDisconnected as exc:
                # Gmail refuses a wrong password and hangs up, while smtplib is already trying the
                # next way to log in. What reaches us is the hang-up, not the refusal.
                raise smtplib.SMTPAuthenticationError(535, "The mail server hung up during login") from exc
            except UnicodeEncodeError:  # it holds the password, so it must not reach a log
                raise MailError("The username or password has a character that can't be sent to a mail server. "
                                "Use only unaccented letters, numbers and symbols.") from None
        server.send_message(message)


def explain(exc: Exception) -> str:
    """A failed send, for the admin who's setting email up."""
    if isinstance(exc, MailError):
        return str(exc)
    if isinstance(exc, mt.exceptions.AuthorizationError):
        return ("Mailtrap refused the API key. Check that it can send from your domain, that the domain says "
                "Verified in Mailtrap, and that the From Address is on it.")
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "The mail service refused the username or password. Gmail and some others need an app password, not your usual one."
    if isinstance(exc, ssl.SSLError):
        return f"Couldn't make a secure connection to the mail server. Check the server name and port. ({exc})"
    if isinstance(exc, socket.gaierror):
        return "There's no mail server with that name. Check the server name."
    if (isinstance(exc, (TimeoutError, ConnectionError, smtplib.SMTPServerDisconnected))
            or getattr(exc, "errno", None) in (errno.ENETUNREACH, errno.EHOSTUNREACH)):
        return ("Couldn't reach the mail server. Check the server name and port. If they're right, your network "
                "or hosting company may block outgoing email.")
    return f"The email couldn't be sent: {str(exc)[:300]}"


async def _send_optional(to_email: str, subject: str, body: str, unsubscribe_url: str) -> None:
    """The footer links unsubscribe_url (central_signing.unsubscribe_url, this store's page on
    Central), and the RFC 8058 headers give mail apps their own one-click Unsubscribe button. A
    store that isn't connected to Central has no link (None), so it can't send these: there would be
    no way to turn them off."""
    store = cf.get_store_name()
    body += (f"\n\n—\nDon't want wishlist alerts from {store}? Turn them off here:\n{unsubscribe_url}\n"
             f"Sign-up codes and order emails still come either way.")
    headers = {"List-Unsubscribe": f"<{unsubscribe_url}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
    await asyncio.to_thread(_send, to_email, subject, body, headers)


async def send_verification_email(to_email: str, username: str, code: str) -> None:
    store = cf.get_store_name()
    body = (
        f"Hi {username},\n\n"
        f"Your {store} verification code is:\n\n"
        f"    {code}\n\n"
        f"This code expires in 15 minutes.\n\n"
        f"If you did not request this, you can ignore this email."
    )
    await asyncio.to_thread(_send, to_email, f"Verify your {store} account", body)


async def send_test_email(to_email: str) -> None:
    """Server Settings' Send Test, to the admin who pressed it."""
    store = cf.get_store_name()
    body = (
        f"This is a test from {store}.\n\n"
        f"Email works. New players now get a code at their own address when they register.\n\n"
        f"If you did not request this, you can ignore this email."
    )
    await asyncio.to_thread(_send, to_email, f"Test email from {store}", body)
