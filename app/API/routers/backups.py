"""Admin → Backups (Tududi 552). For the Admin role only, and not an area a role can be given: a
backup holds every player's email and password hash, and the site's keys."""
import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import API.handlers.backups as backups
from API.classes.c_auth import UserDB, get_current_admin_user
from API.handlers.logs import Logging
from API.handlers.rate_limit import limiter

logger = Logging()
router = APIRouter(prefix="/api/admin/backups", tags=["Admin"])


class BackupDownload(BaseModel):
    password: str


def _require_available() -> None:
    if not backups.available():
        raise HTTPException(503, "Backups aren't set up for this page yet")


@router.get("")
async def list_backups(_: UserDB = Depends(get_current_admin_user)):
    if not backups.available():
        return {"available": False, "backups": [], "status": None, "busy": False, "lastDownloadAt": None}
    return {"available": True, "backups": await asyncio.to_thread(backups.list_backups), "status": backups.status(),
            "busy": backups.busy(), "lastDownloadAt": backups.last_download()}


@router.post("", status_code=202)
async def back_up_now(admin: UserDB = Depends(get_current_admin_user)):
    _require_available()
    if backups.busy():
        raise HTTPException(409, "A backup is already being made")
    backups.request_backup()
    logger.info(f"UserID={admin.id} asked for a backup")
    return {"message": "Backup requested"}


@router.post("/{name}/download")
# Each try checks a password, so this is as strict as signing in.
@limiter.limit("10/minute")
async def download_backup(request: Request, name: str, body: BackupDownload, admin: UserDB = Depends(get_current_admin_user)):
    """One dump with the site's settings, keys and images, as a zip. Asks for the Admin's password
    again, so a signed-in tablet left on the counter isn't enough."""
    _require_available()
    check = UserDB(username=admin.username, password=body.password)
    check.hashed_password = admin.hashed_password
    if not await asyncio.to_thread(check.verify_password):
        logger.info(f"UserID={admin.id} gave a wrong password for backup {name!r}")
        # Not 401, which means signed out.
        raise HTTPException(403, "That isn't your password")
    try:
        dump = backups.open_backup(name)
    except PermissionError as exc:
        logger.error(f"Can't read backup {name}: {exc}")
        raise HTTPException(500, "The site can't read that file. Copy it from the server's backups folder instead.")
    if not dump:
        raise HTTPException(404, "Backup not found")
    logger.info(f"UserID={admin.id} is downloading backup {name}")
    return StreamingResponse(backups.zip_backup(name, dump), media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="{backups.download_name(name)}"', "Cache-Control": "no-store"})
