from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel
from jose import JWTError, jwt
from datetime import timedelta, datetime
import API.handlers.sql_handler as sql
import API.handlers.repo.account_requests as requests_repo
import API.handlers.repo.users as users_repo
import API.handlers.repo.roles as roles_repo
import API.handlers.permissions as permissions
from API.handlers.permissions import ROLE_ADMIN, ROLE_PLAYER
from functools import lru_cache
from typing import Optional
from passlib.context import CryptContext
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from datetime import timedelta, timezone
import API.handlers.config as cf
from API.handlers.logs import Logging

logger = Logging()

TIMEZONE = timezone(offset=timedelta(hours=7))
SECRET_KEY = cf.load_config('Server-Info').get('secret_key')
ALGORITHM = "HS256"
PWD_CONTEXT = CryptContext(schemes=['bcrypt'], deprecated='auto')
# Checked when a sign-in names an unknown user, so it takes as long as a wrong password does.
DUMMY_PASSWORD_HASH = PWD_CONTEXT.hash("no such user")
OATH_2_SCHEME = OAuth2PasswordBearer(tokenUrl='/api/token')


class Token(BaseModel):
    access_token: str
    token_type: str
    player_id: Optional[int] = None
    role_id: Optional[int] = None
    role_name: Optional[str] = None


class User(BaseModel):
    username: str
    id: Optional[int] = None
    email: Optional[str] = None
    password: Optional[str] = None
    active: Optional[bool] = False
    player_id: Optional[int] = None
    role_id: Optional[int] = ROLE_PLAYER
    role_name: Optional[str] = 'Player'


class UserDB(User):
    hashed_password: Optional[str] = None
    # A custom role's saved level per area. Read with can(), never directly.
    levels: dict[str, str] = {}

    @property
    def is_admin(self) -> bool:
        return self.role_id == ROLE_ADMIN

    @property
    def is_staff(self) -> bool:
        return permissions.is_staff(self.role_id, self.levels)

    def can(self, area: str, level: str) -> bool:
        return permissions.can(self.role_id, self.levels, area, level)

    def access(self) -> dict:
        """What the pages need to show or hide their controls (layout.html's can())."""
        return {"admin": self.is_admin, "staff": self.is_staff, "roleName": self.role_name,
                "areas": {a.key: permissions.level_of(self.role_id, self.levels, a.key) for a in permissions.AREAS}}

    def get_password_hash(self):
        return PWD_CONTEXT.hash(self.password)

    def verify_password(self):
        return PWD_CONTEXT.verify(self.password, self.hashed_password)

    async def create_user(self):
        """An account an Admin makes through the API. Nobody has proved its address."""
        return await users_repo.insert_api_user(self.username, self.email, self.hashed_password, bool(self.active), email_verified=False)

    async def authenticate_user(self):
        # An unknown username and a wrong password answer alike, so sign-in doesn't reveal which
        # usernames exist (Tududi 480). "Inactive", or that the account is still waiting for staff to
        # approve it (accounts.py), is only said once the password is right.
        invalid = HTTPException(401, "Invalid username/password", {"WWW-Authenticate": "Bearer"})
        user = UserDB(username=self.username, password=self.password)
        try:
            user = await user.get_user()
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            try:
                waiting = await requests_repo.password_of(self.username)
            except Exception as error:  # an updated app whose database isn't yet: sign-in still answers
                logger.error(f"Couldn't check for an account waiting for approval: {error}")
                waiting = None
            user.hashed_password = waiting or DUMMY_PASSWORD_HASH
            if user.verify_password() and waiting:
                raise HTTPException(401, "Your account is waiting for an admin to approve it")
            raise invalid
        if not user.verify_password():
            raise invalid
        if not user.active:
            raise HTTPException(401, "User is inactive!")
        return user

    async def get_user(self):
        return await self._load("u.Username", self.username)

    async def get_token_user(self):
        """The account a session token was issued to: by its ID, so the token keeps working after a
        display name change and never reaches someone who takes the old name. Tokens issued before
        they carried an ID (up to 30 days old, for device tokens) go by username."""
        if self.id is None:
            return await self.get_user()
        return await self._load("u.UserID", self.id)

    async def _load(self, column: str, value):
        query = f"""
            SELECT u.UserID, u.Username, u.Email, u.Password, u.Active, u.PlayerID,
                   COALESCE(u.RoleID, {ROLE_PLAYER}) AS RoleID,
                   COALESCE(r.RoleName, 'Player') AS RoleName
            FROM APIUsers u
            LEFT JOIN Roles r ON r.RoleID = u.RoleID
            WHERE {column} = ?"""
        user = await sql.select(query, headers=['user_id', 'username', 'email', 'hashed_password', 'active', 'playerId', 'roleId', 'roleName'],
                                params=(value,))
        if len(user) > 0:
            self.username = user[0]['username']
            self.id = user[0]['user_id']
            self.email = user[0]['email']
            self.hashed_password = user[0]['hashed_password']
            self.player_id = user[0]['playerId']
            self.role_id = user[0]['roleId']
            self.role_name = user[0]['roleName']
            # Read on every request, so a change to a role applies to people already signed in.
            self.levels = {} if self.role_id in permissions.BUILT_IN_ROLES else await roles_repo.levels_of(self.role_id)
            if user[0]['active'] == 1:
                self.active = True
            else:
                self.active = False
            return self
        raise HTTPException(404, detail="User was not found!")

    async def get_user_by_id(self):
        query = f"""
            SELECT u.UserID, u.Username, u.Email, u.Password, u.Active, u.PlayerID,
                   COALESCE(u.RoleID, {ROLE_PLAYER}) AS RoleID,
                   COALESCE(r.RoleName, 'Player') AS RoleName
            FROM APIUsers u
            LEFT JOIN Roles r ON r.RoleID = u.RoleID
            WHERE u.UserID = ?"""
        user = await sql.select(query, headers=['user_id', 'username', 'email', 'hashed_password', 'active', 'playerId', 'roleId', 'roleName'],
                                params=(self.id,))
        if len(user) > 0:
            return {
                "userId": user[0]['user_id'],
                "username": user[0]['username'],
                "email": user[0]['email'],
                "active": user[0]['active'],
                "playerId": user[0]['playerId'],
                "roleId": user[0]['roleId'],
                "roleName": user[0]['roleName'],
            }
        raise HTTPException(404, detail="User was not found!")

    async def delete_user(self):
        return await users_repo.delete_api_user(self.id)


async def get_users(active: bool = True):
    query = f"""
        SELECT u.UserID, u.Username, u.Email, u.Active,
               COALESCE(u.RoleID, {ROLE_PLAYER}) AS RoleID,
               COALESCE(r.RoleName, 'Player') AS RoleName,
               u.PlayerID, p.PlayerName
        FROM APIUsers u
        LEFT JOIN Roles r ON r.RoleID = u.RoleID
        LEFT JOIN Players p ON p.PlayerID = u.PlayerID
        """
    params = ()
    if active:
        query += "WHERE u.Active = ?\n"
        params = (True,)
    query += 'ORDER BY u.Username, u.UserID'
    users = await sql.select(query, headers=['userId', 'username', 'email', 'active', 'roleId', 'roleName', 'playerId', 'playerName'],
                             params=params)
    if len(users) == 0:
        raise HTTPException(404, "No users found!", {"WWW-Authenticate": "Bearer"})
    return users


def token_claims(user: User) -> dict:
    return {"sub": user.username, "uid": user.id}


def create_access_token(data: dict, expires_delta: timedelta = None):
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(TIMEZONE) + expires_delta
    else:
        expire = datetime.now(TIMEZONE) + timedelta(minutes=15)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


async def get_current_user(token: str = Depends(OATH_2_SCHEME)):
    credential_exception = HTTPException(status_code=401, detail="Could not validate credentials", headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credential_exception
    except JWTError:
        raise credential_exception
    try:
        return await UserDB(username=username, id=payload.get("uid")).get_token_user()
    except HTTPException:
        raise credential_exception


async def get_current_active_user(current_user: UserDB = Depends(get_current_user)):
    if not current_user.active:
        raise HTTPException(status_code=400, detail="Inactive user")
    return current_user


async def get_current_admin_user(current_user: UserDB = Depends(get_current_active_user)):
    if current_user.role_id != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


async def get_current_staff_user(current_user: UserDB = Depends(get_current_active_user)):
    """Anyone whose role opens at least one admin page. Only for what every admin page needs; a
    route that shows or changes anything of an area's takes require_access as well."""
    if not current_user.is_staff:
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


@lru_cache(maxsize=None)
def require_access(area: str, level: str):
    """Depends(require_access("events", "edit")): the signed-in user, if their role has at least
    that level in that area (API/handlers/permissions.py), else a 403."""
    permissions.check(area, level)

    async def allowed(current_user: UserDB = Depends(get_current_active_user)) -> UserDB:
        if not current_user.can(area, level):
            raise HTTPException(status_code=403, detail="Your role doesn't allow this")
        return current_user

    allowed.access = (area, level)
    return allowed


def updator_id(user: User | None) -> str | None:
    """What a signed-in user's write stamps in UpdatorID/CreatorID: 'WEB:<username>', the form
    events have used since they shipped. None (no user) lets the proc keep its own system value,
    such as 'MTG-Stats' or 'MTG-Central'. A rename doesn't rewrite older rows."""
    if user is None:
        return None
    return f"WEB:{user.username}"[:50]


RETURNING_COOKIE = "returning"  # set by signing in: this browser's owner already has an account


class WebAuthRequired(Exception):
    """Raised by the Web-layer (cookie-based) auth dependencies below. Unlike the header-based
    dependencies above (which 401/403 as JSON, fine for API clients), a plain page navigation
    needs an HTML response — see the exception handler registered in API/routers/api.py, which
    renders sign_in_required.html instead of redirecting (every Web page embeds real data
    server-side, so there's no auth-free landing page to safely redirect to)."""
    def __init__(self, admin_required: bool = False):
        self.admin_required = admin_required


async def require_web_login(request: Request) -> UserDB:
    """Cookie counterpart to get_current_active_user. A page navigation never carries the
    Authorization header the bearer-token flow relies on — only a cookie survives that, which
    is why /api/token also sets one (see auth.py) purely for this purpose."""
    token = request.cookies.get("access_token")
    if not token:
        raise WebAuthRequired()
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username = payload.get("sub")
        if not username:
            raise WebAuthRequired()
    except JWTError:
        raise WebAuthRequired()
    try:
        user = await UserDB(username=username, id=payload.get("uid")).get_token_user()
    except HTTPException:
        raise WebAuthRequired()
    if not user.active:
        raise WebAuthRequired()
    request.state.viewer = user  # for home.py's viewer_context
    return user


async def require_web_staff(user: UserDB = Depends(require_web_login)) -> UserDB:
    if not user.is_staff:
        raise WebAuthRequired(admin_required=True)
    return user


@lru_cache(maxsize=None)
def require_web_access(area: str, level: str):
    """Cookie counterpart to require_access, for a page."""
    permissions.check(area, level)

    async def allowed(user: UserDB = Depends(require_web_login)) -> UserDB:
        if not user.can(area, level):
            raise WebAuthRequired(admin_required=True)
        return user

    allowed.access = (area, level)
    return allowed


async def optional_web_user(request: Request) -> UserDB | None:
    """Cookie counterpart to require_web_login for guest-accessible pages (/decks, /games,
    /api/search) that want to know who's viewing, if anyone, without gating access on it —
    e.g. to resolve the "Mine" toggle's player_id. Never raises; any missing/invalid/expired
    cookie just resolves to None, same as an anonymous visitor."""
    try:
        return await require_web_login(request)
    except WebAuthRequired:
        return None
