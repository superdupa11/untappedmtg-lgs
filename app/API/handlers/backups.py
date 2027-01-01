"""Admin → Backups (Tududi 552): the app's side of the db-backup service (docker/db-init/backup.sh).
That service is the only thing that runs pg_dump, and the app never holds its database login. The
app reads the dumps it writes to BACKUP_DIR (mounted read-only here), and asks for one by leaving a
file in INBOX_DIR, which db-backup checks every few seconds. What came of it is in
INBOX_DIR/status.json.

A download is a zip of one dump with the files the database doesn't hold: the settings, the keys
that tie the store to Central, and saved images. docs/store_setup.md ("Restoring a backup") says how
to put one back."""
import json
import os
import re
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import BinaryIO, Iterator, Optional

import API.handlers.config as cf
from API.handlers.files import atomic_write
from API.handlers.logs import Logging

logger = Logging()

# Mounted only by a docker-compose.yml that has this feature, so neither exists on a dev server or
# where the app was updated without its compose file.
BACKUP_DIR = cf.APP_FILES_DIR / "Backups"
INBOX_DIR = cf.APP_FILES_DIR / "BackupInbox"

# backup.sh names dumps <database>_<YYYY-MM-DD_HHMMSS>[_manual].dump (older ones have HHMM). Only
# names of that shape are ever listed or served, so a name can never reach outside BACKUP_DIR.
_DUMP_NAME_RE = re.compile(r"(?P<database>[A-Za-z0-9_]+?)_(?P<taken>\d{4}-\d{2}-\d{2}_\d{4,6})(?:_(?P<kind>manual))?\.dump")

# The folders of App_Files that go in a download. The rest can be fetched or made again (card data
# and images, exports, job status), or isn't worth keeping (logs).
FOLDERS = ("Config", "CentralSync", "Images")

# The admin home asks for a download once the last one is this old.
REMIND_AFTER = timedelta(days=30)
# db-backup looks for a request every 5 seconds. Long enough for a nightly dump to finish first.
ANSWER_WITHIN_SECONDS = 180
_CHUNK = 1024 * 1024

_README = """UntappedMTG LGS backup

Database:  {name}
Settings, keys and images: as they were when this was downloaded, {downloaded}

Keep this private. It holds your players' email addresses and scrambled passwords, and the site's
own keys and passwords.

To restore it, follow "Restoring a backup" in the setup guide:
https://github.com/superdupa11/untappedmtg-lgs/blob/main/docs/store_setup.md#restoring-a-backup

If the site was connected to UntappedMTG Central, don't run the old and the restored site at the
same time. They would both send Central their games as the same store.
"""


def available() -> bool:
    return BACKUP_DIR.is_dir() and INBOX_DIR.is_dir()


def _dump(name: str) -> Optional[re.Match]:
    """The parts of a dump's name, if it's one of this site's own database. A server can hold
    another's beside it, such as mtgapi_test."""
    match = _DUMP_NAME_RE.fullmatch(name)
    return match if match and match["database"] == cf.load_config("SQL-Info").get("database") else None


def list_backups() -> list[dict]:
    """This site's dumps, newest first."""
    rows = []
    for entry in os.scandir(BACKUP_DIR):
        match = _dump(entry.name)
        if not match or not entry.is_file(follow_symlinks=False):
            continue
        stat = entry.stat()
        rows.append({
            "name": entry.name,
            "kind": match["kind"] or "nightly",
            "sizeBytes": stat.st_size,
            "createdAt": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        })
    return sorted(rows, key=lambda r: (r["createdAt"], r["name"]), reverse=True)


def open_backup(name: str) -> Optional[BinaryIO]:
    """The dump called `name`, or None if there's none. Open, so the nightly clean-up can't take it
    away in the middle of a download."""
    path = BACKUP_DIR / name
    if not _dump(name) or path.is_symlink() or not path.is_file():
        return None
    return open(path, "rb")


def _read_json(path: Path) -> Optional[dict]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def status() -> Optional[dict]:
    """What came of the last backup asked for: state (waiting, unanswered, running, succeeded,
    failed), message and updatedAt. None before the first one."""
    try:
        asked = (INBOX_DIR / "backup-now").stat().st_mtime
    except FileNotFoundError:
        return _read_json(INBOX_DIR / "status.json")
    at = datetime.fromtimestamp(asked, timezone.utc).isoformat()
    if time.time() - asked > ANSWER_WITHIN_SECONDS:
        return {"state": "unanswered", "updatedAt": at,
                "message": "The backup service isn't answering. Check that db-backup is running and up to date."}
    return {"state": "waiting", "message": "Waiting for the backup service", "updatedAt": at}


def busy() -> bool:
    return (status() or {}).get("state") in ("waiting", "running")


def request_backup() -> None:
    atomic_write(INBOX_DIR / "backup-now", b"")


def last_download() -> Optional[str]:
    """When someone last downloaded a whole backup."""
    return (_read_json(INBOX_DIR / "last-download.json") or {}).get("at")


def download_overdue() -> bool:
    """Whether to remind an Admin to keep a copy somewhere else: there's something to download, and
    nobody has in REMIND_AFTER."""
    if not available() or not list_backups():
        return False
    at = last_download()
    return not at or datetime.now(timezone.utc) - datetime.fromisoformat(at) > REMIND_AFTER


def _note_download() -> None:
    try:
        atomic_write(INBOX_DIR / "last-download.json",
                     json.dumps({"at": datetime.now(timezone.utc).isoformat()}).encode())
    except OSError as exc:  # the download itself worked
        logger.error(f"Couldn't record a backup download: {exc}")


def download_name(name: str) -> str:
    return f"untappedmtg-lgs_{_dump(name)['taken']}.zip"


def _files() -> Iterator[tuple[str, Path]]:
    for folder in FOLDERS:
        for path in sorted((cf.APP_FILES_DIR / folder).rglob("*")):
            # .tmp-: atomic_write's, in the middle of a save. The .gitignore keeps an empty folder.
            if path.is_file() and not path.is_symlink() and ".tmp-" not in path.name and path.name != ".gitignore":
                yield path.relative_to(cf.APP_FILES_DIR).as_posix(), path


class _Pipe:
    """Where zipfile writes. It can't seek, so the zip goes out as it's made: no second copy of
    everything on disk or in memory."""

    def __init__(self):
        self._parts: list[bytes] = []

    def write(self, data) -> int:
        self._parts.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        data, self._parts = b"".join(self._parts), []
        return data


def zip_backup(name: str, dump: BinaryIO) -> Iterator[bytes]:
    """The download, piece by piece. Closes `dump`. A file that can't be read breaks the download
    off, rather than leaving something out of it without saying so."""
    pipe = _Pipe()
    with dump, zipfile.ZipFile(pipe, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        archive.writestr("READ ME.txt", _README.format(name=name, downloaded=f"{datetime.now():%Y-%m-%d %H:%M}")
                         .replace("\n", "\r\n"))
        yield from _add(archive, pipe, name, dump)
        for arcname, path in _files():
            try:
                source = open(path, "rb")
            except FileNotFoundError:  # deleted since it was listed
                continue
            with source:
                yield from _add(archive, pipe, arcname, source)
    yield pipe.take()
    _note_download()


def _add(archive: zipfile.ZipFile, pipe: _Pipe, arcname: str, source: BinaryIO) -> Iterator[bytes]:
    stat = os.fstat(source.fileno())
    # A zip can't hold a date before 1980.
    entry = zipfile.ZipInfo(arcname, max(time.localtime(stat.st_mtime)[:6], (1980, 1, 1, 0, 0, 0)))
    entry.compress_type = zipfile.ZIP_DEFLATED
    entry.external_attr = 0o600 << 16
    with archive.open(entry, "w", force_zip64=stat.st_size > 1 << 30) as target:
        while chunk := source.read(_CHUNK):
            target.write(chunk)
            if data := pipe.take():
                yield data
