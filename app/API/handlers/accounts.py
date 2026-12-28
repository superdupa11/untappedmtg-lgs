"""How someone gets an account here (Tududi 487). A site doesn't need email to start: register_mode()
says which way applies.

- SETUP: nobody has an account yet. Whoever has the setup code, printed in the server's log, makes
  the first one, and it's an Admin.
- CODE: email is set up (API/handlers/mail.py). A code sent to the address proves it's theirs.
- APPROVAL: there's no email. The account waits until staff approve it in Admin -> Users.

Only a code proves an address, so SETUP and APPROVAL accounts are saved with EmailVerified off.
Central is never sent an address like that (central_sync.py), because it combines players with the
same email into one public profile. Their owner can prove it later, from Edit Player
(send_email_code, confirm_email).

None of this involves Central: a site that isn't connected to it works the same."""
import asyncio
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

import API.handlers.mail as mail
import API.handlers.repo.account_requests as requests_repo
import API.handlers.repo.users as users_repo
import API.handlers.sql_handler as sql
from API.handlers.permissions import ROLE_ADMIN, ROLE_PLAYER

SETUP, CODE, APPROVAL = "setup", "code", "approval"

CODE_EXPIRE_MINUTES = 15
CODE_ATTEMPTS = 5
MIN_ADMIN_PASSWORD = 8
# A site open to the internet could be sent any number of these.
MAX_WAITING = 200

# No 0/O or 1/I/L: people copy this from a terminal.
_SETUP_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
# One address, and nothing that a To header would read as more than one.
_EMAIL = re.compile(r"[^\s@,;:<>()\"\\]+@[^\s@,;:<>()\"\\]+\.[^\s@,;:<>()\"\\]+")

_has_accounts = False
_setup_code: str | None = None
_setup_lock = asyncio.Lock()
_confirming: dict[int, dict] = {}


def new_code() -> str:
    return str(secrets.randbelow(1_000_000)).zfill(6)


# ── Which way ───────────────────────────────────────────────────────────

async def setup_needed() -> bool:
    global _has_accounts
    if not _has_accounts:
        _has_accounts = bool(await sql.select("SELECT u.UserID FROM APIUsers u LIMIT 1", headers=["userId"]))
    return not _has_accounts


async def register_mode() -> str:
    if await setup_needed():
        setup_code()
        return SETUP
    return CODE if mail.is_set_up() else APPROVAL


def setup_code() -> str:
    """This run's setup code. The first call prints it: straight to the container's log, whatever
    the log level is, and not to the log files."""
    global _setup_code
    if _setup_code is None:
        code = "".join(secrets.choice(_SETUP_ALPHABET) for _ in range(8))
        _setup_code = f"{code[:4]}-{code[4:]}"
        line = "=" * 64
        print(f"\n{line}\n  This site has no accounts yet. To set it up, open it in a browser\n"
              f"  and enter this setup code:\n\n      {_setup_code}\n\n"
              f"  It works until the first account is made or the server restarts.\n{line}\n", flush=True)
    return _setup_code


def is_setup_code(typed: str | None) -> bool:
    def plain(code):
        return re.sub(r"[^A-Z0-9]", "", (code or "").upper()).encode()
    return hmac.compare_digest(plain(typed), plain(setup_code()))


# ── Making an account ───────────────────────────────────────────────────

def check_email(email: str | None) -> str:
    email = (email or "").strip()
    if len(email) > 255 or not _EMAIL.fullmatch(email):
        raise HTTPException(400, "That doesn't look like an email address")
    return email


async def _already_taken(username: str, email: str) -> str | None:
    rows = await sql.select("SELECT u.Username, u.Email FROM APIUsers u WHERE u.Username = ? OR u.Email = ?",
                            headers=["username", "email"], params=(username, email))
    if any((r["username"] or "").lower() == username.lower() for r in rows):
        return "Username already taken"
    return "Email already registered" if rows else None


async def check_new(username: str, friendly_name: str, email: str, password: str) -> tuple[str, str, str]:
    """The names and address of a new account, tidied, or a 400 that says what's wrong."""
    username, friendly_name = (username or "").strip(), (friendly_name or "").strip()
    if not username or not friendly_name or not password:
        raise HTTPException(400, "Fill in a username, a friendly name and a password")
    if len(username) > 50:
        raise HTTPException(400, "A username can be up to 50 characters")
    email = check_email(email)
    taken = await _already_taken(username, email)
    if taken:
        raise HTTPException(400, taken)
    return username, friendly_name, email


async def create(username: str, email: str, hashed_password: str, friendly_name: str, existing_player_id: int | None,
                 *, email_verified: bool, role_id: int = ROLE_PLAYER) -> None:
    """The account, linked to existing_player_id if nobody has that player yet, or to a new player."""
    if not await users_repo.insert_api_user(username, email, hashed_password, True,
                                            email_verified=email_verified, role_id=role_id):
        raise HTTPException(500, "Failed to create account")
    rows = await sql.select("SELECT u.UserID FROM APIUsers u WHERE u.Username = ?", headers=["userId"], params=(username,))
    user_id = rows[0]["userId"] if rows else None

    if existing_player_id:
        rows = await sql.select(
            """SELECT p.PlayerID FROM Players p
                WHERE p.PlayerID = ?
                  AND NOT EXISTS (SELECT 1 FROM APIUsers u WHERE u.PlayerID = p.PlayerID)""",
            headers=["playerId"], params=(existing_player_id,))
    else:
        from API.classes.c_player import Player
        new_player = Player(friendly_name)
        await new_player.create_player()
        rows = await sql.select("SELECT p.PlayerID FROM Players p WHERE p.PlayerUUID = ?",
                                headers=["playerId"], params=(new_player.player_uuid,))
    if rows and user_id:
        await sql.execute_ok("UPDATE APIUsers SET PlayerID = ? WHERE UserID = ?", (rows[0]["playerId"], user_id))


async def create_first(typed_code: str | None, username: str, email: str, password: str, hashed_password: str,
                       friendly_name: str, existing_player_id: int | None) -> None:
    global _has_accounts
    if not is_setup_code(typed_code):
        raise HTTPException(403, "That isn't the setup code in the server's log")
    if len(password) < MIN_ADMIN_PASSWORD:
        raise HTTPException(400, f"This account runs the site, so its password needs at least {MIN_ADMIN_PASSWORD} characters")
    async with _setup_lock:  # pressed twice, only the first one is an Admin
        if not await setup_needed():
            raise HTTPException(409, "This site is already set up")
        await create(username, email, hashed_password, friendly_name, existing_player_id,
                     email_verified=False, role_id=ROLE_ADMIN)
        _has_accounts = True


# ── Waiting for approval ────────────────────────────────────────────────

async def ask_to_join(username: str, email: str, hashed_password: str, friendly_name: str, existing_player_id: int | None) -> None:
    waiting = await requests_repo.list_waiting()
    if any(r["username"].lower() == username.lower() or r["email"].lower() == email.lower() for r in waiting):
        raise HTTPException(400, "Someone is already waiting with that username or email. If that's you, ask an admin to approve it.")
    if len(waiting) >= MAX_WAITING:
        raise HTTPException(503, "Too many people are waiting for an account. Ask an admin to go through them first.")
    if not await requests_repo.insert(username, email, hashed_password, friendly_name, existing_player_id):
        raise HTTPException(500, "Failed to save your account")


async def approve(request_id: int) -> str:
    """Makes the account and returns its username."""
    waiting = await requests_repo.get(request_id)
    if not waiting:
        raise HTTPException(404, "Someone already answered this one")
    taken = await _already_taken(waiting["username"], waiting["email"])
    if taken:
        raise HTTPException(400, f"{taken}. Decline this one, and they can register again.")
    if not await requests_repo.delete(request_id):
        raise HTTPException(404, "Someone already answered this one")
    account = (waiting["username"], waiting["email"], waiting["hashedPassword"], waiting["friendlyName"], waiting["playerId"])
    try:
        await create(*account, email_verified=False)
    except Exception:
        await requests_repo.insert(*account)  # back in the list, to try again
        raise
    return waiting["username"]


async def decline(request_id: int) -> None:
    if not await requests_repo.delete(request_id):
        raise HTTPException(404, "Someone already answered this one")


# ── Proving an address later ────────────────────────────────────────────

async def email_status(user_id: int) -> dict:
    rows = await sql.select("SELECT u.Email, u.EmailVerified FROM APIUsers u WHERE u.UserID = ?",
                            headers=["email", "verified"], params=(user_id,))
    return {"email": rows[0]["email"] or "", "verified": bool(rows[0]["verified"])}


async def verified_email(user_id: int) -> str | None:
    status = await email_status(user_id)
    return status["email"].strip() or None if status["verified"] else None


async def send_email_code(user_id: int, name: str, email: str | None) -> str:
    """Sends a code to the account's unproven address, or to the one that should replace it."""
    status = await email_status(user_id)
    if status["verified"] and status["email"]:
        raise HTTPException(400, "Your email is already confirmed")
    if not mail.is_set_up():
        raise HTTPException(503, "This site can't send email yet")
    email = check_email(email or status["email"])
    if await sql.select("SELECT u.UserID FROM APIUsers u WHERE u.Email = ? AND u.UserID <> ?",
                        headers=["userId"], params=(email, user_id)):
        raise HTTPException(400, "Another account here has that email")
    code = new_code()
    await mail.send_verification_email(email, name, code)
    _confirming[user_id] = {"email": email, "code": code, "attempts": CODE_ATTEMPTS,
                            "expires_at": datetime.now(timezone.utc) + timedelta(minutes=CODE_EXPIRE_MINUTES)}
    return email


async def confirm_email(user_id: int, typed_code: str) -> str:
    pending = _confirming.get(user_id)
    if not pending or pending["attempts"] <= 0 or datetime.now(timezone.utc) > pending["expires_at"]:
        _confirming.pop(user_id, None)
        raise HTTPException(400, "That code has expired. Send a new one.")
    if not hmac.compare_digest(pending["code"].encode(), (typed_code or "").strip().encode()):
        pending["attempts"] -= 1
        raise HTTPException(400, "Invalid verification code")
    if not await users_repo.save_verified_email(user_id, pending["email"]):
        raise HTTPException(500, "Couldn't save your email")
    _confirming.pop(user_id, None)
    return pending["email"]
