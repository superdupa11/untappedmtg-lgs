import uuid
import io
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from jose import JWTError
from pydantic import BaseModel
import qrcode
import API.handlers.config as cf
import API.handlers.central_signing as central_signing
import API.handlers.central_sync as central_sync
import API.handlers.sql_handler as sql
import API.handlers.repo.games as games_repo
import API.handlers.repo.users as users_repo
from API.classes.c_auth import get_current_active_user, create_access_token, token_claims
from API.classes.c_game import claim_game_seat, refuse_if_finished, seat_position
from API.classes.c_player import compose_display_name
from API.handlers.logs import Logging


logger = Logging()
router = APIRouter(prefix="/api/device", tags=["Device Auth"])

SESSION_TTL_MINUTES = 10
DEVICE_TOKEN_EXPIRE_DAYS = 30
# Short because a "Link to Central" QR code carries the token itself: anyone who photographs the
# screen, or a scanner app that keeps its history, holds a working login until it expires.
CENTRAL_TOKEN_LIFETIME = timedelta(hours=24)


class CreateSession(BaseModel):
    game_id: Optional[int] = None
    game_detail_id: Optional[int] = None
    # The tablet seat the QR code was opened from (1 to n). The phone's player and deck go into that
    # seat's row.
    position_id: Optional[int] = None


class ConfirmSession(BaseModel):
    deck_id: int


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


@router.post("/session", status_code=201)
async def create_session(request: Request, body: CreateSession = None):
    await central_sync.pull_latest_before_game_start()
    session_id = str(uuid.uuid4())
    expires_at = datetime.now() + timedelta(minutes=SESSION_TTL_MINUTES)
    expires_str = expires_at.strftime("%Y-%m-%d %H:%M:%S")

    game_id = body.game_id if body else None
    game_detail_id = body.game_detail_id if body else None
    position_id = seat_position(body.position_id) if body else None

    # Stored with the database's clock, the one the session is checked against. (game_detail_id
    # isn't stored: the procedure never had a parameter for it, so a request with one used to fail.)
    if not await users_repo.insert_device_session(session_id, game_id, SESSION_TTL_MINUTES, position_id):
        raise HTTPException(500, "Failed to create session")

    base = _base_url(request)
    return {
        "sessionId": session_id,
        "expiresAt": expires_str,
        "joinUrl": f"{base}/join?session={session_id}",
        "qrUrl": f"{base}/api/device/session/{session_id}/qr",
        "gameDetailId": game_detail_id,
    }


@router.post("/token")
async def get_device_token(current_user=Depends(get_current_active_user)):
    """Issue a long-lived JWT for persistent mobile sessions on the join page."""
    token = create_access_token(
        data=token_claims(current_user),
        expires_delta=timedelta(days=DEVICE_TOKEN_EXPIRE_DAYS),
    )
    return {"access_token": token, "token_type": "bearer", "player_id": current_user.player_id}


class RevokeCentralTokenRequest(BaseModel):
    centralToken: str


@router.post("/central-token")
async def get_central_token(current_user=Depends(get_current_active_user)):
    """Mint a Central-verifiable player token (§3b): signed with this LGS's own private key, so
    Central can verify it purely by signature — good for the full expiry window from anywhere,
    with zero further contact with this LGS required."""
    if not current_user.player_id:
        raise HTTPException(400, "Account is not linked to a player profile. Claim a profile first.")

    central_settings = cf.load_config("Central-Sync")
    lgs_id = central_settings.get("lgs_id")
    if not lgs_id:
        raise HTTPException(400, "This LGS is not registered with Central yet")

    player_rows = await sql.select(
        """SELECT p.PlayerUUID, p.RealName, p.PlayerName, u.Username
            FROM Players p LEFT JOIN APIUsers u ON u.PlayerID = p.PlayerID
            WHERE p.PlayerID = ?
            ORDER BY u.UserID""",
        headers=["playerUuid", "realName", "playerName", "username"], params=(current_user.player_id,),
    )
    if not player_rows or not player_rows[0]["playerUuid"]:
        raise HTTPException(400, "Player profile hasn't synced to Central yet — try again after the next sync")
    player = player_rows[0]

    now = datetime.now(timezone.utc)
    expires_at = now + CENTRAL_TOKEN_LIFETIME
    claims = {
        "playerUuid": player["playerUuid"],
        "displayName": compose_display_name(player["realName"], player["username"], player["playerName"]),
        "lgsId": lgs_id,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": expires_at,
    }
    token = central_signing.sign_player_token(claims)
    logger.info(f"Issued Central token for PlayerID={current_user.player_id}, expires {expires_at.isoformat()}")
    return {"centralToken": token, "expiresAt": expires_at.isoformat()}


@router.get("/central-token/qr")
async def get_central_token_qr(request: Request, current_user=Depends(get_current_active_user)):
    """QR-code delivery for the central token — kiosk shows this, the player scans it with their
    own phone to land directly on Central's own /link page (§3b, §7), which stores the token and
    opens their profile there. Falls back to this LGS's own central-link.html if Central has no
    web frontend configured (central_url unset) — still usable, just no direct profile landing.
    The token goes in the URL's fragment, which browsers never send to a server, so it stays out of
    every access log along the way."""
    token_data = await get_central_token(current_user)
    central_settings = cf.load_config("Central-Sync")
    central_url = central_settings.get("central_url")
    if central_url:
        link_url = f"{central_url.rstrip('/')}/link#token={token_data['centralToken']}"
    else:
        link_url = f"{_base_url(request)}/central-link#token={token_data['centralToken']}"
    img = qrcode.make(link_url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return Response(content=buf.read(), media_type="image/png")


@router.delete("/central-token")
async def revoke_central_token(body: RevokeCentralTokenRequest, current_user=Depends(get_current_active_user)):
    """Self-service early revocation (e.g. 'I lost my phone') — recorded locally and picked up by
    the next Central-Sync heartbeat (§3b). A player can only revoke their own token."""
    try:
        claims = central_signing.verify_player_token(body.centralToken)
    except JWTError:
        raise HTTPException(400, "Invalid or already-expired token")

    player_rows = await sql.select(
        "SELECT PlayerUUID FROM Players WHERE PlayerID = ?",
        headers=["playerUuid"], params=(current_user.player_id,),
    )
    if not player_rows or claims.get("playerUuid") != player_rows[0]["playerUuid"]:
        raise HTTPException(403, "You can only revoke your own Central token")

    jti = claims.get("jti")
    if not jti or not await users_repo.revoke_player_token(jti):
        raise HTTPException(500, "Failed to revoke token")
    logger.info(f"Revoked Central token jti={jti} for PlayerID={current_user.player_id}")
    return {"status": "revoked", "jti": jti}


@router.get("/session/{session_id}/qr")
async def get_session_qr(session_id: str, request: Request):
    rows = await sql.select(
        "SELECT SessionID FROM DeviceAuthSessions WHERE SessionID = ? AND ExpiresAt > CURRENT_TIMESTAMP",
        headers=["sessionId"], params=(session_id,),
    )
    if not rows:
        raise HTTPException(404, "Session not found or expired")

    join_url = f"{_base_url(request)}/join?session={session_id}"
    img = qrcode.make(join_url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return Response(content=buf.read(), media_type="image/png")


@router.get("/session/{session_id}")
async def poll_session(session_id: str):
    rows = await sql.select(
        """SELECT das.SessionID, das.GameID, das.Status, das.PlayerID, das.DeckID, das.PlayerName, das.DeckName, das.ExpiresAt,
                   g.GameFormatID, RTRIM(gf.GameFormatCode), gd.ID AS GameDetailID
            FROM DeviceAuthSessions das
            LEFT JOIN Games g ON g.GameID = das.GameID
            LEFT JOIN GameFormats gf ON gf.GameFormatID = g.GameFormatID
            LEFT JOIN GameDetails gd ON gd.GameID = das.GameID
                AND ((das.PositionID IS NOT NULL AND gd.PositionID = das.PositionID)
                  OR (das.PositionID IS NULL AND gd.DeckID = das.DeckID AND gd.PlayerID = das.PlayerID))
            WHERE das.SessionID = ?
            ORDER BY gd.ID""",
        headers=["sessionId", "gameId", "status", "playerId", "deckId", "playerName", "deckName", "expiresAt", "gameFormatId", "gameFormatCode", "gameDetailId"],
        params=(session_id,),
    )
    if not rows:
        raise HTTPException(404, "Session not found")
    row = rows[0]
    if row["expiresAt"] < datetime.now():
        raise HTTPException(410, "Session expired")
    return {
        "sessionId": row["sessionId"],
        "gameId": row["gameId"],
        "gameFormatId": row["gameFormatId"],
        "gameFormatCode": row["gameFormatCode"],
        "status": row["status"],
        "playerId": row["playerId"],
        "deckId": row["deckId"],
        "playerName": row["playerName"],
        "deckName": row["deckName"],
        "gameDetailId": row["gameDetailId"],
    }


@router.delete("/session/{session_id}", status_code=204)
async def cancel_session(session_id: str):
    await users_repo.cancel_device_session(session_id)


@router.get("/players/unclaimed")
async def get_unclaimed_players(current_user=Depends(get_current_active_user)):
    """Active players not yet linked to any user account."""
    rows = await sql.select(
        """SELECT p.PlayerID, p.PlayerName
           FROM Players p
           WHERE p.Active = ?
             AND p.PlayerID NOT IN (
                 SELECT au.PlayerID FROM APIUsers au WHERE au.PlayerID IS NOT NULL
             )
           ORDER BY p.PlayerName, p.PlayerID""",
        headers=["playerId", "playerName"], params=(True,),
    )
    return rows or []


@router.post("/claim/{player_id}")
async def claim_player(player_id: int, current_user=Depends(get_current_active_user)):
    """Link the current user account to an unclaimed player profile."""
    if current_user.player_id:
        raise HTTPException(400, "Your account is already linked to a player profile")

    taken = await sql.select(
        "SELECT UserID FROM APIUsers WHERE PlayerID = ?",
        headers=["userId"], params=(player_id,),
    )
    if taken:
        raise HTTPException(409, "That player profile is already claimed by another account")

    player_rows = await sql.select(
        "SELECT p.PlayerID, p.PlayerName FROM Players p WHERE p.PlayerID = ? AND p.Active = ?",
        headers=["playerId", "playerName"], params=(player_id, True),
    )
    if not player_rows:
        raise HTTPException(404, "Player not found")

    updated = await sql.execute_ok("UPDATE APIUsers SET PlayerID = ? WHERE UserID = ?", (player_id, current_user.id))
    if not updated:
        raise HTTPException(500, "Failed to claim player profile")

    logger.info(f"UserID={current_user.id} claimed PlayerID={player_id}")
    return {"playerId": player_rows[0]["playerId"], "playerName": player_rows[0]["playerName"]}


@router.post("/session/{session_id}/confirm")
async def confirm_session(
    session_id: str,
    body: ConfirmSession,
    current_user=Depends(get_current_active_user),
):
    if not current_user.player_id:
        raise HTTPException(400, "Account is not linked to a player profile. Claim a profile first.")

    rows = await sql.select(
        "SELECT SessionID, GameID, Status, PositionID FROM DeviceAuthSessions "
        "WHERE SessionID = ? AND ExpiresAt > CURRENT_TIMESTAMP",
        headers=["sessionId", "gameId", "status", "positionId"], params=(session_id,),
    )
    if not rows:
        raise HTTPException(404, "Session not found or expired")
    if rows[0]["status"] != "pending":
        raise HTTPException(409, "Session already confirmed")

    deck_rows = await sql.select(
        """SELECT d.DeckID, d.Name FROM Decks d
            WHERE d.DeckID = ?
              AND d.Active = 1""",
        headers=["deckId", "deckName"], params=(body.deck_id,),
    )
    if not deck_rows:
        raise HTTPException(404, "Deck not found or is inactive")

    player_rows = await sql.select(
        "SELECT p.PlayerName FROM Players p WHERE p.PlayerID = ?",
        headers=["playerName"], params=(current_user.player_id,),
    )
    if not player_rows:
        raise HTTPException(404, "Player profile not found")

    player_name = player_rows[0]["playerName"]
    deck_name = deck_rows[0]["deckName"]

    # Register to game BEFORE confirming session status so the poll always
    # sees a non-null gameDetailId the first time it reads status='confirmed'.
    game_id = rows[0]["gameId"]
    position_id = rows[0]["positionId"]
    if game_id is not None:
        await refuse_if_finished(game_id, current_user)
    if game_id is not None and position_id is not None:
        # The seat's row, whether the tablet registered it already or not.
        if await claim_game_seat(game_id, position_id, current_user.player_id, body.deck_id) is None:
            raise HTTPException(500, "Failed to register the player to the game")
        logger.info(f"Registered PlayerID={current_user.player_id} DeckID={body.deck_id} to GameID={game_id} seat {position_id} via device session")
    elif game_id is not None:
        existing = await sql.select(
            "SELECT ID FROM GameDetails WHERE GameID = ? AND DeckID = ? AND PlayerID = ?",
            headers=["id"], params=(game_id, body.deck_id, current_user.player_id),
        )
        if not existing:
            await games_repo.insert_game_details(game_id, body.deck_id, current_user.player_id)
            logger.info(f"Registered PlayerID={current_user.player_id} DeckID={body.deck_id} to GameID={game_id} via device session")

    if not await users_repo.confirm_device_session(session_id, current_user.player_id, body.deck_id, player_name, deck_name):
        raise HTTPException(500, "Failed to confirm session")

    logger.info(f"Device session {session_id} confirmed: player={current_user.player_id}, deck={body.deck_id}")
    return {
        "status": "confirmed",
        "playerId": current_user.player_id,
        "playerName": player_rows[0]["playerName"],
        "deckId": body.deck_id,
        "deckName": deck_rows[0]["deckName"],
    }
