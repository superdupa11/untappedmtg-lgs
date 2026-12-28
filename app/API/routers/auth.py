from fastapi import BackgroundTasks, Depends, HTTPException, APIRouter, Form, Response, Request
from fastapi.security import OAuth2PasswordRequestForm
from typing import Annotated, Optional
import API.classes.c_auth as c
import API.handlers.accounts as accounts
import API.handlers.config as cf
import API.handlers.sql_handler as sql
import API.handlers.repo.users as users_repo
import API.handlers.mail as mail
from API.classes.c_auth import get_current_admin_user, require_access
from API.handlers.rate_limit import limiter
from datetime import timedelta, datetime, timezone
from API.handlers.logs import Logging
from pydantic import BaseModel


ACCESS_TOKEN_EXPIRE_MINUTES = 60
_PENDING: dict[str, dict] = {}

logger = Logging()
router = APIRouter(prefix='/api', tags=['Auth'])


class PatchUser(BaseModel):
    playerId: Optional[int] = None
    active: Optional[bool] = None
    roleId: Optional[int] = None


class PatchOwnUser(BaseModel):
    username: Optional[str] = None


class RegisterRequest(BaseModel):
    username: str
    friendly_name: str
    email: str
    password: str
    existing_player_id: Optional[int] = None
    setup_code: Optional[str] = None  # the first account only


class ClaimPlayerRequest(BaseModel):
    player_id: int


class VerifyRequest(BaseModel):
    email: str
    code: str


class EmailCodeRequest(BaseModel):
    email: Optional[str] = None


class ConfirmEmailRequest(BaseModel):
    code: str


@router.post("/token", response_model=c.Token)
@limiter.limit("10/minute")
async def get_access_token(request: Request, response: Response, form_data: OAuth2PasswordRequestForm = Depends()):
    user = c.UserDB(username=form_data.username, password=form_data.password)
    user = await user.authenticate_user()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid username/password", headers={"WWW-Authenticate": "Bearer"})
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = c.create_access_token(data=c.token_claims(user), expires_delta=access_token_expires)
    # Also set as an httponly cookie: a plain page navigation (the server-rendered Web UI)
    # never carries an Authorization header, only a cookie, so this is what lets home.py's
    # routes recognize a logged-in session. The JSON access_token below is unchanged for the
    # existing localStorage-based JS and any API/mobile clients.
    response.set_cookie(
        key="access_token",
        value=access_token,
        max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=True,
        samesite="lax",
        # False by default (plain HTTP, e.g. a home network) — set Server-Info.secure_cookies
        # (SERVER_INFO_SECURE_COOKIES=true) once this sits behind TLS.
        secure=cf.load_config('Server-Info').get('secure_cookies', False),
    )
    # Outlives the sign-in: someone who's signed out gets the sign-in dialog at the site's front
    # door, and someone new gets the Register page (api.py's web_auth_required).
    response.set_cookie(c.RETURNING_COOKIE, "1", max_age=365 * 86400, httponly=True, samesite="lax")
    return {"access_token": access_token, "token_type": "bearer", "player_id": user.player_id, "role_id": user.role_id, "role_name": user.role_name}


@router.post("/logout")
async def logout(response: Response):
    """Clears the httponly session cookie set by /token. JS can't do this itself — HttpOnly
    blocks script access to the cookie entirely, by design — so the Web UI's logout() calls
    this before clearing its own localStorage state."""
    response.delete_cookie("access_token")
    return {"message": "Logged out"}


@router.get("/users")
async def get_users(page: int = 1, page_size: int = 50, active: bool = True, _: c.UserDB = Depends(require_access("users", "view"))):
    logger.info("/users")
    users = await c.get_users(active)
    return users


@router.get("/users/{user_id}")
async def get_user(user_id: int, _: c.UserDB = Depends(require_access("users", "view"))):
    return await c.UserDB(username='', id=user_id).get_user_by_id()


@router.post("/users", status_code=201)
async def create_user(form_data: Annotated[c.User, Form(...)], _: c.UserDB = Depends(get_current_admin_user)):
    try:
        user = c.UserDB(username=form_data.username)
        await user.get_user()
        if user.username == form_data.username:
            raise HTTPException(status_code=400, detail="User already exists", headers={"WWW-Authenticate": "Bearer"})
    except HTTPException as exc:
        if exc.status_code == 404:
            user = c.UserDB(username=form_data.username, password=form_data.password, email=form_data.email, active=form_data.active)
            user.hashed_password = user.get_password_hash()
            if await user.create_user():
                return {"message": f"Username={form_data.username} created successfully!"}
        if exc.status_code == 400:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)
    raise HTTPException(status_code=400, detail="Invalid user object", headers={"WWW-Authenticate": "Bearer"})


@router.delete("/users/{user_id}", status_code=204, response_description="User deleted successfully!")
async def delete_user(user_id: int, _: c.UserDB = Depends(get_current_admin_user)):
    user = c.UserDB(username='', id=user_id)
    await user.get_user_by_id()
    if await user.delete_user():
        return
    raise HTTPException(status_code=500, detail="Unexpected error occured")


# Before /users/{user_id}, which would otherwise take "me" as the ID and refuse it (Tududi 498).
@router.patch("/users/me")
async def patch_own_user(patch: PatchOwnUser, current_user: c.UserDB = Depends(c.get_current_active_user)):
    """Self-service display-name (Username) change — unlike PATCH /users/{id}, ownership is
    implicit (the caller's own account) rather than admin-only. Username is the "DisplayName"
    a player picks, tied 1:1 to their registered Email (both live on APIUsers) — this is the
    only field editable here; Email/Password changes are out of scope for now."""
    username = (patch.username or "").strip()
    if not username:
        return {"message": "No fields to update"}
    dup = await sql.select(
        "SELECT UserID FROM APIUsers WHERE Username = ? AND UserID <> ?", params=(username, current_user.id),
        headers=["userId"])
    if dup:
        raise HTTPException(status_code=400, detail="Display name already taken")
    if not await users_repo.rename_api_user(current_user.id, username):
        raise HTTPException(status_code=500, detail="Failed to update display name")
    return {"message": "Account updated"}


@router.patch("/users/{user_id}")
async def patch_user(user_id: int, patch: PatchUser, current_user: c.UserDB = Depends(require_access("users", "edit"))):
    """`playerId: null` unlinks the player; a field left out isn't touched."""
    existing = await c.UserDB(username='', id=user_id).get_user_by_id()
    updates = {k: v for k, v in patch.model_dump(exclude_unset=True).items() if v is not None or k == 'playerId'}
    if not current_user.is_admin and ('roleId' in updates or existing['roleId'] == c.ROLE_ADMIN):
        raise HTTPException(status_code=403, detail="Only an Admin can change a role, or an Admin's account")
    if current_user.id == user_id and ('roleId' in updates or updates.get('active') is False):
        raise HTTPException(status_code=403, detail="You can't change your own role or turn off your own account")
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    set_clauses = []
    if updates.get('playerId') is None and 'playerId' in updates:
        set_clauses.append(("PlayerID = ?", None))
    elif 'playerId' in updates:
        player_check = await sql.select(
            "SELECT p.PlayerID FROM Players p WHERE p.PlayerID = ?", params=(updates['playerId'],),
            headers=['playerId'])
        if not player_check:
            raise HTTPException(status_code=404, detail=f"PlayerID={updates['playerId']} not found")
        claimed = await sql.select(
            "SELECT u.Username FROM APIUsers u WHERE u.PlayerID = ? AND u.UserID <> ? ORDER BY u.UserID",
            params=(updates['playerId'], user_id), headers=['username'])
        if claimed:
            raise HTTPException(status_code=400, detail=f"That player is already linked to {claimed[0]['username']}")
        set_clauses.append(("PlayerID = ?", updates['playerId']))
    if 'active' in updates:
        set_clauses.append(("Active = ?", bool(updates['active'])))
    if 'roleId' in updates:
        role_check = await sql.select(
            "SELECT r.RoleID FROM Roles r WHERE r.RoleID = ?", params=(updates['roleId'],),
            headers=['roleId'])
        if not role_check:
            raise HTTPException(status_code=404, detail=f"RoleID={updates['roleId']} not found")
        set_clauses.append(("RoleID = ?", updates['roleId']))

    query = f"UPDATE APIUsers SET {', '.join(clause for clause, _ in set_clauses)} WHERE UserID = ?"
    if await sql.execute_ok(query, (*[value for _, value in set_clauses], user_id)):
        return {"results": f"UserID={user_id} updated successfully", "reference": existing, "updates": updates}
    raise HTTPException(status_code=500, detail="Update failed")


@router.post("/auth/register", status_code=200)
@limiter.limit("10/minute")
async def register(request: Request, req: RegisterRequest, background_tasks: BackgroundTasks):
    """`next` says what happens now: a code to type in (/auth/register/verify), waiting for staff to
    approve the account, or signing in. Which one is accounts.register_mode()'s to say."""
    username, friendly_name, email = await accounts.check_new(req.username, req.friendly_name, req.email, req.password)
    hashed = c.UserDB(username=username, password=req.password).get_password_hash()
    mode = await accounts.register_mode()

    if mode == accounts.SETUP:
        await accounts.create_first(req.setup_code, username, email, req.password, hashed, friendly_name, req.existing_player_id)
        logger.info(f"Site set up: Username={username} is its first Admin")
        return {"message": "Account created successfully", "next": "signin"}

    if mode == accounts.APPROVAL:
        await accounts.ask_to_join(username, email, hashed, friendly_name, req.existing_player_id)
        from API.handlers.background_tasks import send_ntfy_notification
        background_tasks.add_task(send_ntfy_notification, f"{username} is waiting for you to approve their account")
        return {"message": "Waiting for an admin to approve the account", "next": "approval"}

    code = accounts.new_code()
    _PENDING[email] = {
        "username": username,
        "friendly_name": friendly_name,
        "existing_player_id": req.existing_player_id,
        "hashed_password": hashed,
        "code": code,
        "expires_at": datetime.now(timezone.utc) + timedelta(minutes=accounts.CODE_EXPIRE_MINUTES),
    }

    try:
        await mail.send_verification_email(email, friendly_name, code)
    except Exception as exc:
        del _PENDING[email]
        logger.error(f"Failed to send verification email to {email}: {exc}")
        raise HTTPException(status_code=500, detail="Failed to send verification email")

    return {"message": "Verification code sent", "next": "code"}


@router.post("/auth/register/verify", status_code=201)
@limiter.limit("10/minute")
async def verify_registration(request: Request, req: VerifyRequest):
    email = req.email.strip()
    pending = _PENDING.get(email)
    if not pending:
        raise HTTPException(status_code=400, detail="No pending registration for this email")

    if datetime.now(timezone.utc) > pending["expires_at"]:
        del _PENDING[email]
        raise HTTPException(status_code=400, detail="Verification code expired. Please register again.")

    if pending["code"] != req.code.strip():
        raise HTTPException(status_code=400, detail="Invalid verification code")

    await accounts.create(pending["username"], email, pending["hashed_password"], pending["friendly_name"],
                          pending["existing_player_id"], email_verified=True)
    _PENDING.pop(email, None)
    return {"message": "Account created successfully"}


@router.post("/auth/email/send-code")
@limiter.limit("5/minute")
async def send_email_code(request: Request, req: EmailCodeRequest, current_user: c.UserDB = Depends(c.get_current_active_user)):
    """For an account made without a code: sends one to its address, or to `email` instead of it."""
    try:
        return {"email": await accounts.send_email_code(current_user.id, current_user.username, req.email)}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(f"Failed to send an email code to UserID={current_user.id}: {exc}")
        raise HTTPException(status_code=502, detail="Couldn't send the code. Try again in a bit.")


@router.post("/auth/email/confirm")
@limiter.limit("10/minute")
async def confirm_email(request: Request, req: ConfirmEmailRequest, current_user: c.UserDB = Depends(c.get_current_active_user)):
    return {"email": await accounts.confirm_email(current_user.id, req.code)}


@router.get("/auth/unlinked-players")
async def get_unlinked_players():
    return await sql.select("""
        SELECT p.PlayerID, p.PlayerName
        FROM Players p
        WHERE p.Active = ?
          AND NOT EXISTS (SELECT 1 FROM APIUsers u WHERE u.PlayerID = p.PlayerID)
        ORDER BY p.PlayerName, p.PlayerID
    """, headers=["playerId", "playerName"], params=(True,))


@router.post("/auth/claim-player")
async def claim_player(req: ClaimPlayerRequest, current_user: c.UserDB = Depends(c.get_current_active_user)):
    if current_user.player_id:
        raise HTTPException(status_code=400, detail="Your account is already linked to a player profile. Unlink it first.")
    unlinked = await sql.select(
        """SELECT p.PlayerID FROM Players p
            WHERE p.PlayerID = ?
              AND NOT EXISTS (SELECT 1 FROM APIUsers u WHERE u.PlayerID = p.PlayerID)""",
        headers=["playerId"], params=(req.player_id,))
    if not unlinked:
        raise HTTPException(status_code=400, detail="Player not found or already claimed by another account")
    await sql.execute_ok("UPDATE APIUsers SET PlayerID = ? WHERE UserID = ?", (req.player_id, current_user.id))
    return {"message": "Player linked successfully", "playerId": req.player_id}


@router.post("/auth/unlink-player")
async def unlink_player(current_user: c.UserDB = Depends(c.get_current_active_user)):
    if not current_user.player_id:
        raise HTTPException(status_code=400, detail="Your account isn't linked to a player profile")
    await sql.execute_ok("UPDATE APIUsers SET PlayerID = NULL WHERE UserID = ?", (current_user.id,))
    return {"message": "Player unlinked successfully"}
