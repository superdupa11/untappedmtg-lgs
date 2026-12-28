"""People waiting for staff to approve their account (AccountRequests, API/handlers/accounts.py)."""
import API.handlers.sql_handler as sql
from API.handlers.repo.common import clip

_COLUMNS = "r.AccountRequestID, r.Username, r.Email, r.Password, r.FriendlyName, r.PlayerID"
_HEADERS = ["requestId", "username", "email", "hashedPassword", "friendlyName", "playerId"]


async def insert(username: str, email: str, hashed_password: str, friendly_name: str, player_id: int | None) -> bool:
    return await sql.execute_ok(
        "INSERT INTO AccountRequests (Username, Email, Password, FriendlyName, PlayerID) VALUES (?, ?, ?, ?, ?)",
        (clip(50)(username), clip(255)(email), hashed_password, clip(255)(friendly_name), player_id))


async def list_waiting() -> list[dict]:
    """Oldest first, without passwords. playerName is the existing player they say they are, if any."""
    return await sql.select("""
        SELECT r.AccountRequestID, r.Username, r.Email, r.FriendlyName, r.PlayerID, p.PlayerName, r.CreateDate
        FROM AccountRequests r
        LEFT JOIN Players p ON p.PlayerID = r.PlayerID
        ORDER BY r.CreateDate, r.AccountRequestID
    """, headers=["requestId", "username", "email", "friendlyName", "playerId", "playerName", "createDate"])


async def count() -> int:
    return (await sql.select("SELECT COUNT(*) AS Waiting FROM AccountRequests", headers=["waiting"]))[0]["waiting"]


async def get(request_id: int) -> dict | None:
    rows = await sql.select(f"SELECT {_COLUMNS} FROM AccountRequests r WHERE r.AccountRequestID = ?",
                            headers=_HEADERS, params=(request_id,))
    return rows[0] if rows else None


async def password_of(username: str) -> str | None:
    """The password hash of whoever is waiting under this username."""
    rows = await sql.select("SELECT r.Password FROM AccountRequests r WHERE r.Username = ?",
                            headers=["waitingPassword"], params=(username,))
    return rows[0]["waitingPassword"] if rows else None


async def delete(request_id: int) -> bool:
    """False if it was already gone, so two people answering one request can't both act on it."""
    return bool(await sql.execute("DELETE FROM AccountRequests WHERE AccountRequestID = ?", (request_id,)))
