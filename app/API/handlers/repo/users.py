"""Sign-in accounts (APIUsers), device sign-in sessions, and revoked player tokens."""
import API.handlers.db as db
import API.handlers.sql_handler as sql
from API.handlers.permissions import ROLE_PLAYER
from API.handlers.repo.common import STATS_CREATOR, as_bool, clip


async def insert_api_user(username: str, email: str, password_hash: str, active: bool = False, *,
                          email_verified: bool, role_id: int = ROLE_PLAYER) -> bool:
    """email_verified: whether a code sent to the address was typed back in (accounts.py)."""
    return await sql.execute_ok(
        "INSERT INTO APIUsers (Username, Email, Password, Active, EmailVerified, RoleID, CreateDate, CreatorID, UpdateDate, UpdatorID) "
        "VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?, CURRENT_TIMESTAMP, ?)",
        (clip(50)(username), clip(255)(email), password_hash, as_bool(active), email_verified, role_id, STATS_CREATOR, STATS_CREATOR))


async def save_verified_email(user_id: int, email: str) -> bool:
    """UpdateDate moves too, so the next sync sends the address to Central."""
    return await sql.execute_ok(
        "UPDATE APIUsers SET Email = ?, EmailVerified = ?, UpdateDate = CURRENT_TIMESTAMP WHERE UserID = ?",
        (clip(255)(email), True, user_id))


async def rename_api_user(user_id: int, username: str) -> bool:
    """MTG_Stats_Patch_APIUser_Username."""
    return await sql.execute_ok("UPDATE APIUsers SET Username = ?, UpdateDate = CURRENT_TIMESTAMP WHERE UserID = ?",
                                (clip(50)(username), user_id))


async def delete_api_user(user_id: int) -> bool:
    """MTG_Stats_Delete_APIUser."""
    return await sql.execute_ok("DELETE FROM APIUsers WHERE UserID = ?", (user_id,))


async def insert_device_session(session_id: str, game_id: int = None, expire_minutes: int = 10,
                                position_id: int = None) -> bool:
    """MTG_Stats_Insert_DeviceAuthSession: clears expired sessions, then adds a pending one that
    expires `expire_minutes` from now on the database's clock (the clock it's checked against)."""
    return await sql.exec_transaction([
        ("DELETE FROM DeviceAuthSessions WHERE ExpiresAt < CURRENT_TIMESTAMP", ()),
        ("INSERT INTO DeviceAuthSessions (SessionID, GameID, Status, ExpiresAt, PositionID) "
         f"VALUES (?, ?, 'pending', {db.ts_add('minute', int(expire_minutes))}, ?)", (session_id, game_id, position_id)),
    ])


async def confirm_device_session(session_id: str, player_id: int, deck_id: int, player_name: str, deck_name: str) -> bool:
    """MTG_Stats_Confirm_DeviceAuthSession: only a pending, unexpired session is confirmed."""
    return await sql.execute_ok(
        "UPDATE DeviceAuthSessions SET Status = 'confirmed', PlayerID = ?, DeckID = ?, PlayerName = ?, DeckName = ? "
        "WHERE SessionID = ? AND Status = 'pending' AND ExpiresAt > CURRENT_TIMESTAMP",
        (player_id, deck_id, clip(255)(player_name), clip(255)(deck_name), session_id))


async def cancel_device_session(session_id: str) -> bool:
    """MTG_Stats_Cancel_DeviceAuthSession."""
    return await sql.execute_ok("DELETE FROM DeviceAuthSessions WHERE SessionID = ?", (session_id,))


async def revoke_player_token(jti: str) -> bool:
    """MTG_Stats_Insert_RevokedPlayerToken: recorded once; a second revoke is ignored."""
    try:
        async with db.transaction() as crsr:
            await crsr.execute("SELECT 1 FROM RevokedPlayerTokens WHERE Jti = ?", (jti,))
            if await crsr.fetchone() is None:
                await crsr.execute("INSERT INTO RevokedPlayerTokens (Jti, RevokedAt) VALUES (?, CURRENT_TIMESTAMP)", (jti,))
        return True
    except Exception as exc:
        sql.logger.error(f"Revoke player token | Message: {exc}")
        return False
