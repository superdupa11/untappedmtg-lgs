import asyncio
import os
import json
import configparser
from datetime import date, datetime, timedelta
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from typing import Optional
from API.classes.c_auth import UserDB, get_current_admin_user, get_current_staff_user, require_access
from API.classes.c_player import compose_display_name
from API.handlers.config import CONFIG_PATH, save_config
import API.handlers.accounts as accounts
import API.handlers.backups as backups
import API.handlers.config as cf
import API.handlers.event_qr as event_qr
import API.handlers.mail as mail
import API.handlers.secret_check as secret_check
from API.handlers.logs import LOG_DIR, Logging
from API.handlers.rate_limit import limiter
import API.handlers.repo.account_requests as requests_repo
import API.handlers.sql_handler as sql
import API.handlers.scryfall_bulk as scryfall_bulk
import API.handlers.scryfall_images as scryfall_images
import API.handlers.central_sync as central_sync
import API.handlers.archidekt_sync as archidekt_sync
import API.handlers.index_maintenance as index_maintenance
import API.handlers.retention as retention

logger = Logging()
router = APIRouter(
    prefix="/api/admin",
    tags=["Admin"],
    # Only the door: every route below also names its area (tests/test_permissions.py checks).
    dependencies=[Depends(get_current_staff_user)],
)


class ServerInfoUpdate(BaseModel):
    host: Optional[str] = None
    port: Optional[int] = None
    uvicorn_reload: Optional[bool] = None
    log_level: Optional[str] = None
    secret_key: Optional[str] = None
    ntfy_url: Optional[str] = None
    program_directory: Optional[str] = None
    # For printed event codes (API/handlers/event_qr.py): the address players open, and the store's
    # Wi-Fi name if the site only opens there. '' clears either.
    site_url: Optional[str] = None
    site_wifi: Optional[str] = None


# The rest of ServerInfoUpdate is Admin only: the sign-in key and the server's address and folder.
SERVER_FIELDS_FOR_EDITORS = {"log_level", "ntfy_url"}

# What GET /config sends, by section: the area that sees it, its plain fields, and its secrets,
# which are only ever reported as set or not. A section or field not listed is never sent.
CONFIG_SENT = {
    "Server-Info": ("settings", ["host", "port", "uvicorn_reload", "log_level", "site_url", "site_wifi"], ["secret_key", "ntfy_url"]),
    "SQL-Info": ("settings", ["server", "database", "username"], ["password"]),
    "Central-Sync": ("settings", ["enabled", "central_url", "sync_frequency_minutes"], []),
    "Scryfall-Settings": ("maintenance", ["bulk_refresh_frequency_hours", "bulk_refresh_time"], []),
    "Archidekt-Settings": ("maintenance", ["enabled", "refresh_frequency_hours", "refresh_time", "active_decks_only"], []),
    "Index-Maintenance": ("maintenance", ["enabled", "rebuild_frequency_hours", "rebuild_time"], []),
}


class MailUpdate(BaseModel):
    """Email settings, saved in [Server-Info]. A secret left out keeps the saved one."""
    mail_method: str
    mail_from: str = ""
    mail_from_name: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: Optional[str] = None
    mailtrap_key: Optional[str] = None


class MailTest(BaseModel):
    to: str


class SqlInfoUpdate(BaseModel):
    server: Optional[str] = None
    database: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None


class ScryfallSettingsUpdate(BaseModel):
    bulk_refresh_frequency_hours: Optional[int] = None
    bulk_refresh_time: Optional[str] = None


class ArchidektSettingsUpdate(BaseModel):
    enabled: Optional[bool] = None
    refresh_frequency_hours: Optional[int] = None
    refresh_time: Optional[str] = None
    query_delay_seconds: Optional[int] = None
    active_decks_only: Optional[bool] = None


class CentralSyncSettingsUpdate(BaseModel):
    enabled: Optional[bool] = None
    central_url: Optional[str] = None
    sync_frequency_minutes: Optional[int] = None


class CentralSyncNowRequest(BaseModel):
    # Empty/omitted = sync everything dirty, same as before this field existed. A non-empty list
    # force-pushes just those players (+ their owned decks) to Central immediately, ignoring the
    # delta watermark -- for "this one player isn't showing up right" without waiting for their
    # row to look dirty again. PlayerID (not PlayerUUID) since that's what the admin UI's player
    # picker already works with -- resolved to PlayerUUID server-side before reaching
    # central_sync, which only ever deals in UUIDs (the identifier Central actually stores).
    playerIds: Optional[list[int]] = None


class IndexMaintenanceSettingsUpdate(BaseModel):
    enabled: Optional[bool] = None
    rebuild_frequency_hours: Optional[int] = None
    rebuild_time: Optional[str] = None


class CentralSyncRegisterRequest(BaseModel):
    instanceName: str
    contactEmail: str
    storefrontUrl: Optional[str] = None


class CentralSyncLocationRequest(BaseModel):
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    zip: Optional[str] = None
    country: Optional[str] = None


class UpdateUserRole(BaseModel):
    role_id: int


def _read_raw_config():
    config = configparser.ConfigParser(interpolation=None)
    config.read(CONFIG_PATH)
    result = {}
    for section in config.sections():
        result[section] = {}
        for key, value in config.items(section):
            try:
                result[section][key] = json.loads(value)
            except (json.JSONDecodeError, ValueError):
                result[section][key] = value
    return result


def _write_section(section: str, updates: dict):
    config = configparser.ConfigParser(interpolation=None)
    config.read(CONFIG_PATH)
    if section not in config:
        config[section] = {}
    for key, value in updates.items():
        config[section][key] = json.dumps(value)
    save_config(config)


def visible_config(raw: dict, user: UserDB) -> dict:
    """The sections of config.ini this user's role sees, without a password or key in them."""
    sent = {}
    for section, (area, fields, secrets) in CONFIG_SENT.items():
        if not user.can(area, "view"):
            continue
        saved = raw.get(section, {})
        sent[section] = {f: saved[f] for f in fields if f in saved}
        sent[section].update({f"{f}_set": bool(saved.get(f)) for f in secrets})
    # Anyone with an ntfy topic's address can read it and post to it, so only those who set it see it.
    if user.can("settings", "edit"):
        sent["Server-Info"]["ntfy_url"] = raw.get("Server-Info", {}).get("ntfy_url")
    return sent


@router.get("/config")
async def get_config(user: UserDB = Depends(get_current_staff_user)):
    """What Server Settings and Server Maintenance show, each only to a role that sees that page."""
    logger.info("GET /api/admin/config")
    try:
        return visible_config(_read_raw_config(), user)
    except Exception as e:
        logger.error(f"Error reading config: {e}")
        raise HTTPException(500, detail=str(e))


@router.put("/config/server")
async def update_server_config(body: ServerInfoUpdate, user: UserDB = Depends(require_access("settings", "edit"))):
    logger.info("PUT /api/admin/config/server")
    if not user.is_admin and set(body.model_dump(exclude_none=True)) - SERVER_FIELDS_FOR_EDITORS:
        raise HTTPException(403, detail="Only an Admin can change the sign-in key or the server's own settings")
    # Checked outside the try, whose except would turn this 400 into a 500. Saving a weak key
    # would also stop the server at its next start (secret_check.startup_problems).
    if body.secret_key is not None:
        problem = secret_check.secret_key_problem(body.secret_key)
        if problem:
            raise HTTPException(400, detail=f"{problem} {secret_check.GENERATE_HINT}")
    if body.site_url is not None:
        try:
            body.site_url = event_qr.check_site_url(body.site_url)
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc))
    if body.site_wifi is not None:
        body.site_wifi = body.site_wifi.strip()
    try:
        updates = {k: v for k, v in body.model_dump().items() if v is not None}
        if updates:
            _write_section("Server-Info", updates)
        return {"status": "ok"}
    except Exception as e:
        logger.error(f"Error updating server config: {e}")
        raise HTTPException(500, detail=str(e))


@router.get("/config/mail", dependencies=[Depends(require_access("settings", "view"))])
async def get_mail_config():
    """What email uses now, .env included, without the password or key."""
    in_force = mail.settings()
    sent = {k: v for k, v in in_force.items() if k not in ("smtp_password", "mailtrap_key")}
    return sent | {"smtp_password_set": bool(in_force["smtp_password"]), "mailtrap_key_set": bool(in_force["mailtrap_key"]),
                   "set_up": mail.is_set_up(), "set_in_env": mail.set_in_env()}


# Admin only: whoever runs the mail server reads the codes that prove an address.
@router.put("/config/mail", dependencies=[Depends(get_current_admin_user)])
async def update_mail_config(body: MailUpdate):
    logger.info(f"PUT /api/admin/config/mail -> {body.mail_method}")
    if body.mail_method not in mail.METHODS:
        raise HTTPException(400, detail="Pick how to send email")
    updates = {k: v.strip() if isinstance(v, str) else v for k, v in body.model_dump(exclude_none=True).items()}
    # A new password or key replaces the saved one; an empty field keeps it.
    updates = {k: v for k, v in updates.items() if v != "" or k not in ("smtp_password", "mailtrap_key")}
    if body.mail_method == mail.SMTP:
        if not updates["smtp_host"]:
            raise HTTPException(400, detail="Type your mail server's name")
        if not 1 <= body.smtp_port <= 65535:
            raise HTTPException(400, detail="A port is a number from 1 to 65535. Most mail servers use 587 or 465")
    if body.mail_method == mail.MAILTRAP and not (updates.get("mailtrap_key") or mail.settings()["mailtrap_key"]):
        raise HTTPException(400, detail="Type your Mailtrap API key")
    if body.mail_method != mail.OFF:
        sender = updates["mail_from"] or (updates["smtp_username"] if body.mail_method == mail.SMTP else mail.settings()["from_address"])
        try:
            accounts.check_email(sender)
        except HTTPException:
            raise HTTPException(400, detail="Type the address the emails come from")
    try:
        _write_section("Server-Info", updates)
    except Exception as e:
        logger.error(f"Error updating email config: {e}")
        raise HTTPException(500, detail=str(e))
    return {"status": "ok", "set_up": mail.is_set_up()}


@router.post("/mail/test", dependencies=[Depends(get_current_admin_user)])
@limiter.limit("5/minute")
async def send_test_email(request: Request, body: MailTest):
    if not mail.is_set_up():
        raise HTTPException(400, detail="Save your email settings first")
    to = accounts.check_email(body.to)
    try:
        await mail.send_test_email(to)
    except Exception as exc:
        logger.error(f"Test email failed: {exc!r}")
        raise HTTPException(502, detail=mail.explain(exc))
    return {"status": "ok"}


@router.put("/config/sql", dependencies=[Depends(get_current_admin_user)])
async def update_sql_config(body: SqlInfoUpdate):
    logger.info("PUT /api/admin/config/sql")
    try:
        updates = {k: v for k, v in body.model_dump().items() if v is not None}
        if updates:
            _write_section("SQL-Info", updates)
        return {"status": "ok"}
    except Exception as e:
        logger.error(f"Error updating SQL config: {e}")
        raise HTTPException(500, detail=str(e))


@router.put("/config/scryfall", dependencies=[Depends(require_access("maintenance", "edit"))])
async def update_scryfall_config(body: ScryfallSettingsUpdate):
    logger.info("PUT /api/admin/config/scryfall")
    try:
        updates = {k: v for k, v in body.model_dump().items() if v is not None}
        if updates:
            _write_section("Scryfall-Settings", updates)
        return {"status": "ok"}
    except Exception as e:
        logger.error(f"Error updating Scryfall config: {e}")
        raise HTTPException(500, detail=str(e))


@router.get("/scryfall/bulk-refresh-status", dependencies=[Depends(require_access("maintenance", "view"))])
async def get_scryfall_bulk_refresh_status():
    logger.info("GET /api/admin/scryfall/bulk-refresh-status")
    return scryfall_bulk.get_last_refresh_status() or {"completedAt": None, "cardCount": 0}


@router.post("/scryfall/bulk-refresh", dependencies=[Depends(require_access("maintenance", "edit"))])
async def trigger_scryfall_bulk_refresh(btasks: BackgroundTasks):
    logger.info("POST /api/admin/scryfall/bulk-refresh")
    btasks.add_task(func=scryfall_bulk.refresh_bulk_data)
    return {"message": "Started Scryfall bulk-data refresh"}


@router.get("/scryfall/image-warm-status", dependencies=[Depends(require_access("maintenance", "view"))])
async def get_scryfall_image_warm_status():
    logger.info("GET /api/admin/scryfall/image-warm-status")
    return scryfall_images.get_last_warm_status() or {"completedAt": None, "downloaded": 0, "skipped": 0, "failed": 0}


@router.post("/scryfall/warm-images", dependencies=[Depends(require_access("maintenance", "edit"))])
async def trigger_scryfall_image_warm(btasks: BackgroundTasks):
    logger.info("POST /api/admin/scryfall/warm-images")
    btasks.add_task(func=scryfall_images.warm_image_cache)
    return {"message": "Started Scryfall image cache warm"}


@router.get("/scryfall/broad-art-warm-status", dependencies=[Depends(require_access("maintenance", "view"))])
async def get_scryfall_broad_art_warm_status():
    logger.info("GET /api/admin/scryfall/broad-art-warm-status")
    return scryfall_images.get_last_broad_warm_status() or {"completedAt": None, "downloaded": 0, "skipped": 0, "failed": 0}


@router.post("/scryfall/warm-broad-art", dependencies=[Depends(require_access("maintenance", "edit"))])
async def trigger_scryfall_broad_art_warm(btasks: BackgroundTasks):
    logger.info("POST /api/admin/scryfall/warm-broad-art")
    btasks.add_task(func=scryfall_images.warm_broad_art_cache)
    return {"message": "Started Scryfall broad art-crop cache warm"}


@router.put("/config/archidekt", dependencies=[Depends(require_access("maintenance", "edit"))])
async def update_archidekt_config(body: ArchidektSettingsUpdate):
    logger.info("PUT /api/admin/config/archidekt")
    try:
        updates = {k: v for k, v in body.model_dump().items() if v is not None}
        if updates:
            _write_section("Archidekt-Settings", updates)
        return {"status": "ok"}
    except Exception as e:
        logger.error(f"Error updating Archidekt config: {e}")
        raise HTTPException(500, detail=str(e))


@router.put("/config/index-maintenance", dependencies=[Depends(require_access("maintenance", "edit"))])
async def update_index_maintenance_config(body: IndexMaintenanceSettingsUpdate):
    logger.info("PUT /api/admin/config/index-maintenance")
    try:
        updates = {k: v for k, v in body.model_dump().items() if v is not None}
        if updates:
            _write_section("Index-Maintenance", updates)
        return {"status": "ok"}
    except Exception as e:
        logger.error(f"Error updating Index-Maintenance config: {e}")
        raise HTTPException(500, detail=str(e))


@router.get("/index-maintenance/status", dependencies=[Depends(require_access("maintenance", "view"))])
async def get_index_maintenance_status():
    logger.info("GET /api/admin/index-maintenance/status")
    return index_maintenance.get_last_rebuild_status() or {"completedAt": None, "tableCount": 0, "failedTables": []}


@router.post("/index-maintenance/rebuild-now", dependencies=[Depends(require_access("maintenance", "edit"))])
async def trigger_index_maintenance_rebuild(btasks: BackgroundTasks):
    logger.info("POST /api/admin/index-maintenance/rebuild-now")
    btasks.add_task(func=index_maintenance.rebuild_all_indexes)
    return {"message": "Started full index rebuild"}


@router.get("/archidekt/sync-status", dependencies=[Depends(require_access("maintenance", "view"))])
async def get_archidekt_sync_status():
    logger.info("GET /api/admin/archidekt/sync-status")
    return archidekt_sync.get_last_sync_status() or {"completedAt": None, "deckCount": 0}


@router.post("/archidekt/sync-now", dependencies=[Depends(require_access("maintenance", "edit"))])
async def trigger_archidekt_sync_now(btasks: BackgroundTasks):
    logger.info("POST /api/admin/archidekt/sync-now")
    btasks.add_task(func=archidekt_sync.run_archidekt_sync)
    return {"message": "Started Archidekt sync"}


@router.put("/config/central-sync")
async def update_central_sync_config(body: CentralSyncSettingsUpdate, user: UserDB = Depends(require_access("settings", "edit"))):
    logger.info("PUT /api/admin/config/central-sync")
    # Every sync sends this store's Central key to that address, so a role can't point it elsewhere.
    if body.central_url is not None and not user.is_admin:
        raise HTTPException(403, detail="Only an Admin can change Central's address")
    try:
        updates = {k: v for k, v in body.model_dump().items() if v is not None}
        if updates:
            _write_section("Central-Sync", updates)
        return {"status": "ok"}
    except Exception as e:
        logger.error(f"Error updating Central-Sync config: {e}")
        raise HTTPException(500, detail=str(e))


@router.get("/central-sync/status", dependencies=[Depends(require_access("settings", "view"))])
async def get_central_sync_status():
    logger.info("GET /api/admin/central-sync/status")
    return central_sync.get_sync_status()


# Central Sync counts as quiet once it's gone this long without a run while it's on.
CENTRAL_QUIET_AFTER_HOURS = 24


@router.get("/summary")
async def get_admin_summary(user: UserDB = Depends(get_current_staff_user)):
    """What's waiting on staff, for the admin home's "Needs you": each part only for a role that
    sees its page. admin.js also uses it as the sign-in check."""
    logger.info("GET /api/admin/summary")
    waiting = await requests_repo.count() if user.can("users", "edit") else 0
    if not user.can("settings", "view"):
        return {"accountRequests": waiting, "central": None, "backup": None}
    status = central_sync.get_sync_status()
    enabled = bool(cf.load_config("Central-Sync").get("enabled"))
    quiet = False
    if enabled and status["registered"] and not status["pendingApproval"]:
        last_run = status["lastRunAt"]
        # _last_run is the container's local time (datetime.now()), so compare it here, not in the browser.
        quiet = not last_run or datetime.now() - datetime.fromisoformat(last_run) > timedelta(hours=CENTRAL_QUIET_AFTER_HOURS)
    backup = None
    if user.is_admin:
        backup = {"overdue": await asyncio.to_thread(backups.download_overdue), "lastDownloadAt": backups.last_download()}
    return {"accountRequests": waiting, "backup": backup, "central": {
        "enabled": enabled,
        "registered": status["registered"],
        "pendingApproval": bool(status["pendingApproval"]),
        "lastRunAt": status["lastRunAt"],
        "quiet": quiet,
        "quietAfterHours": CENTRAL_QUIET_AFTER_HOURS,
        "failing": central_sync.failing_steps(central_sync.FAILING_RUNS_BEFORE_WARNING) if enabled else [],
    }}


@router.post("/central-sync/register", dependencies=[Depends(require_access("settings", "edit"))])
async def register_central_sync(body: CentralSyncRegisterRequest):
    logger.info(f"POST /api/admin/central-sync/register | instanceName={body.instanceName}")
    try:
        result = await central_sync.register_with_central(body.instanceName, body.contactEmail)
        return {
            "status": result.get("status", "pending"),
            "lgsId": result["lgsId"],
            "message": result.get("message"),
        }
    except central_sync.CentralRegistrationError as e:
        logger.error(f"Error registering with central ({e.status_code}): {e.detail}")
        raise HTTPException(e.status_code, detail=e.detail)
    except Exception as e:
        logger.error(f"Error registering with central: {e}")
        raise HTTPException(500, detail=str(e))


@router.put("/central-sync/registration", dependencies=[Depends(require_access("settings", "edit"))])
async def update_central_sync_registration(body: CentralSyncRegisterRequest):
    logger.info(f"PUT /api/admin/central-sync/registration | instanceName={body.instanceName}")
    try:
        result = await central_sync.update_central_registration(body.instanceName, body.contactEmail, body.storefrontUrl)
        return {
            "status": "ok",
            "instanceName": result.get("instanceName"),
            "contactEmail": result.get("contactEmail"),
            "storefrontUrl": result.get("storefrontUrl"),
        }
    except central_sync.CentralRegistrationError as e:
        logger.error(f"Error updating Central-Sync registration ({e.status_code}): {e.detail}")
        raise HTTPException(e.status_code, detail=e.detail)
    except Exception as e:
        logger.error(f"Error updating Central-Sync registration: {e}")
        raise HTTPException(500, detail=str(e))


@router.put("/central-sync/location", dependencies=[Depends(require_access("settings", "edit"))])
async def update_central_sync_location(body: CentralSyncLocationRequest):
    logger.info("PUT /api/admin/central-sync/location")
    try:
        result = await central_sync.update_central_location(body.address, body.city, body.state, body.zip, body.country)
        return {"status": "ok", "geocoded": result.get("geocoded"), "latitude": result.get("latitude"), "longitude": result.get("longitude")}
    except central_sync.CentralRegistrationError as e:
        logger.error(f"Error updating Central-Sync location ({e.status_code}): {e.detail}")
        raise HTTPException(e.status_code, detail=e.detail)
    except Exception as e:
        logger.error(f"Error updating Central-Sync location: {e}")
        raise HTTPException(500, detail=str(e))


@router.post("/central-sync/sync-now", dependencies=[Depends(require_access("settings", "edit"))])
async def trigger_central_sync_now(btasks: BackgroundTasks, body: CentralSyncNowRequest = CentralSyncNowRequest()):
    if body.playerIds:
        placeholders = ",".join("?" for _ in body.playerIds)
        rows = await sql.select(
            f"SELECT PlayerUUID FROM Players WHERE PlayerID IN ({placeholders}) AND PlayerUUID IS NOT NULL ORDER BY PlayerID",
            headers=["playerUuid"], params=tuple(body.playerIds),
        )
        player_uuids = [r["playerUuid"] for r in rows]
        if not player_uuids:
            raise HTTPException(422, "None of the selected players have a PlayerUUID to sync")
        logger.info(f"POST /api/admin/central-sync/sync-now | playerIds={body.playerIds}")
        btasks.add_task(func=central_sync.sync_specific_players, player_uuids=player_uuids)
        return {"message": f"Started Central-Sync for {len(player_uuids)} player(s)"}
    logger.info("POST /api/admin/central-sync/sync-now | all")
    btasks.add_task(func=central_sync.run_sync_now)
    return {"message": "Started Central-Sync"}


@router.get("/logs", dependencies=[Depends(require_access("logs", "view"))])
async def list_logs():
    logger.info("GET /api/admin/logs")
    try:
        if not os.path.exists(LOG_DIR):
            return {"files": []}
        files = sorted(
            [f for f in os.listdir(LOG_DIR) if f.endswith(".txt")],
            reverse=True,
        )
        return {"files": files}
    except Exception as e:
        logger.error(f"Error listing logs: {e}")
        raise HTTPException(500, detail=str(e))


@router.get("/logs/{filename}", dependencies=[Depends(require_access("logs", "view"))])
async def get_log(filename: str, lines: int = Query(default=0, ge=0, le=5000)):
    logger.info(f"GET /api/admin/logs/{filename}")
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(400, detail="Invalid filename")
    if not filename.endswith(".txt"):
        raise HTTPException(400, detail="Only .txt log files are accessible")
    path = os.path.join(LOG_DIR, filename)
    if not os.path.abspath(path).startswith(os.path.abspath(LOG_DIR)):
        raise HTTPException(400, detail="Invalid path")
    if not os.path.exists(path):
        raise HTTPException(404, detail="Log file not found")
    try:
        with open(path, "r") as f:
            all_lines = f.readlines()
        tail = all_lines[-lines:] if lines else all_lines
        return {"filename": filename, "content": "".join(tail), "total_lines": len(all_lines)}
    except Exception as e:
        logger.error(f"Error reading log {filename}: {e}")
        raise HTTPException(500, detail=str(e))


@router.get("/roles", dependencies=[Depends(require_access("users", "view"))])
async def get_roles():
    logger.info("GET /api/admin/roles")
    return await sql.select(
        "SELECT r.RoleID, r.RoleName, r.Description FROM Roles r ORDER BY r.RoleID",
        headers=['roleId', 'roleName', 'description']
    )


@router.get("/users", dependencies=[Depends(require_access("users", "view"))])
async def get_admin_users():
    logger.info("GET /api/admin/users")
    users = await sql.select("""
        SELECT u.UserID, u.Username, u.Email, u.EmailVerified, u.Active,
               COALESCE(u.RoleID, 2) AS RoleID,
               COALESCE(r.RoleName, 'Player') AS RoleName,
               u.PlayerID, p.PlayerName, p.RealName
        FROM APIUsers u
        LEFT JOIN Roles r ON r.RoleID = u.RoleID
        LEFT JOIN Players p ON p.PlayerID = u.PlayerID
        ORDER BY u.Username, u.UserID
    """, headers=['userId', 'username', 'email', 'emailVerified', 'active', 'roleId', 'roleName', 'playerId', 'playerName', 'playerRealName'])
    for user in users:
        if user.get('playerName'):
            user['displayName'] = compose_display_name(user['playerRealName'], user['username'], user['playerName'])
    return users


# ── People waiting for an account, on a site without email (API/handlers/accounts.py) ──

@router.get("/account-requests", dependencies=[Depends(require_access("users", "view"))])
async def get_account_requests():
    return await requests_repo.list_waiting()


@router.post("/account-requests/{request_id}/approve")
async def approve_account_request(request_id: int, user: UserDB = Depends(require_access("users", "edit"))):
    username = await accounts.approve(request_id)
    logger.info(f"Account approved: Username={username} by {user.username}")
    return {"username": username}


@router.delete("/account-requests/{request_id}")
async def decline_account_request(request_id: int, user: UserDB = Depends(require_access("users", "edit"))):
    await accounts.decline(request_id)
    logger.info(f"Account declined: AccountRequestID={request_id} by {user.username}")
    return {"status": "ok"}


@router.patch("/users/{user_id}/role")
async def update_user_role(user_id: int, body: UpdateUserRole, current_user=Depends(get_current_admin_user)):
    logger.info(f"PATCH /api/admin/users/{user_id}/role -> roleId={body.role_id}")
    if current_user.id == user_id:
        raise HTTPException(status_code=403, detail="You cannot change your own role")
    role_check = await sql.select(
        "SELECT r.RoleID FROM Roles r WHERE r.RoleID = ?",
        headers=['roleId'], params=(body.role_id,))
    if not role_check:
        raise HTTPException(status_code=404, detail=f"RoleID={body.role_id} not found")
    user_check = await sql.select(
        "SELECT u.UserID FROM APIUsers u WHERE u.UserID = ?",
        headers=['userId'], params=(user_id,))
    if not user_check:
        raise HTTPException(status_code=404, detail=f"UserID={user_id} not found")
    await sql.execute_ok("UPDATE APIUsers SET RoleID = ? WHERE UserID = ?", (body.role_id, user_id))
    return {"message": f"UserID={user_id} role updated to RoleID={body.role_id}"}


@router.get("/retention", dependencies=[Depends(require_access("analytics", "view"))])
async def get_retention():
    """Player retention for staff (Tududi 452, handlers/retention.py): new and returning players
    per month, and who hasn't played in 30 or 60 days, by name. Never synced to Central."""
    logger.info("GET /api/admin/retention")
    seats = await sql.select("""
        SELECT DISTINCT gd.PlayerID, g.GameID, g.CreateDate
        FROM GameDetails gd
        JOIN Games g ON g.GameID = gd.GameID
        WHERE g.WinningDeckID IS NOT NULL OR g.GameCompleted IS NOT NULL
        ORDER BY g.CreateDate, g.GameID, gd.PlayerID
    """, headers=['playerId', 'gameId', 'played'])
    rows = await sql.select("""
        SELECT p.PlayerID, p.PlayerName, p.RealName, p.Active,
               (SELECT u.Username FROM APIUsers u WHERE u.PlayerID = p.PlayerID ORDER BY u.UserID
                OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY) AS Username
        FROM Players p
        ORDER BY p.PlayerID
    """, headers=['playerId', 'playerName', 'realName', 'active', 'username'])
    players = {r['playerId']: {"name": retention.name_of(r['realName'], r['username'], r['playerName']),
                               "active": bool(r['active'])} for r in rows}
    # The store's clock: the container runs on the store's zone (TZ), as Games.CreateDate does.
    return retention.retention(seats, players, date.today())
