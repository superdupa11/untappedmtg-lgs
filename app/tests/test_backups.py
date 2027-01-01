"""Admin → Backups (Tududi 552): what's listed, who can download, and what a download holds."""
import asyncio
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from API.classes import c_auth as auth
from API.handlers import backups
from API.handlers.rate_limit import limiter
from API.routers.api import app

PASSWORD = "correct horse battery staple"
HASH = auth.PWD_CONTEXT.hash(PASSWORD)
NIGHTLY = "mtgapi_2027-01-31_0330.dump"
MANUAL = "mtgapi_2027-01-31_120000_manual.dump"
REPO = Path(__file__).resolve().parents[2]


def user(role_id, **levels):
    return auth.UserDB(username="someone", id=7, role_id=role_id, active=True, hashed_password=HASH, levels=levels)


class BackupCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.files = Path(folder.name)
        for name in ("Backups", "BackupInbox", "Config", "CentralSync", "Images", "Logs"):
            (self.files / name).mkdir()
        for patcher in (patch.object(backups.cf, "APP_FILES_DIR", self.files),
                        patch.object(backups, "BACKUP_DIR", self.files / "Backups"),
                        patch.object(backups, "INBOX_DIR", self.files / "BackupInbox"),
                        patch.object(backups.cf, "load_config", lambda section: {"database": "mtgapi"})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def dump(self, name, content=b"PGDMP"):
        (self.files / "Backups" / name).write_bytes(content)


class HandlerTests(BackupCase):
    def test_only_this_sites_finished_dumps_are_listed_newest_first(self):
        for age, name in enumerate((MANUAL, NIGHTLY)):
            self.dump(name)
            os.utime(self.files / "Backups" / name, (time.time() - age * 60,) * 2)
        for other in ("mtgapi_test_2027-01-31_0330.dump", "mtgapi_2027-01-31_0331.dump.partial", "config.ini", "notes.dump"):
            self.dump(other)
        (self.files / "Backups" / "mtgapi_2027-01-30_0330.dump").symlink_to(self.files / "Backups" / "config.ini")
        self.assertEqual([(b["name"], b["kind"]) for b in backups.list_backups()], [(MANUAL, "manual"), (NIGHTLY, "nightly")])

    def test_a_name_cant_reach_another_file(self):
        (self.files / "Config" / "config.ini").write_text("secret")
        self.dump("mtgapi_test_2027-01-31_0330.dump")
        for name in ("../Config/config.ini", "/etc/passwd", f"../Backups/{NIGHTLY}", f"{NIGHTLY}\n", "", "mtgapi_test_2027-01-31_0330.dump", NIGHTLY):
            self.assertIsNone(backups.open_backup(name), name)

    def test_status_follows_a_request(self):
        self.assertIsNone(backups.status())
        backups.request_backup()
        self.assertEqual((backups.status()["state"], backups.busy()), ("waiting", True))
        long_ago = time.time() - backups.ANSWER_WITHIN_SECONDS - 5
        os.utime(self.files / "BackupInbox" / "backup-now", (long_ago, long_ago))
        self.assertEqual((backups.status()["state"], backups.busy()), ("unanswered", False))
        (self.files / "BackupInbox" / "backup-now").unlink()
        (self.files / "BackupInbox" / "status.json").write_text('{"state": "running", "message": "m"}')
        self.assertTrue(backups.busy())

    def test_the_reminder(self):
        self.assertFalse(backups.download_overdue())  # nothing to download yet
        self.dump(NIGHTLY)
        self.assertTrue(backups.download_overdue())
        for days, overdue in ((1, False), (31, True)):
            at = datetime.now(timezone.utc) - timedelta(days=days)
            (self.files / "BackupInbox" / "last-download.json").write_text(json.dumps({"at": at.isoformat()}))
            self.assertEqual(backups.download_overdue(), overdue)
        with patch.object(backups, "INBOX_DIR", self.files / "missing"):
            self.assertFalse(backups.download_overdue())

    def test_a_file_that_cant_be_read_breaks_the_download_off(self):
        self.dump(NIGHTLY)
        locked = self.files / "Config" / "config.ini"
        locked.write_text("x")
        real_open = open
        with patch("builtins.open", lambda p, *a, **k: (_ for _ in ()).throw(PermissionError()) if p == locked else real_open(p, *a, **k)):
            with self.assertRaises(PermissionError):
                list(backups.zip_backup(NIGHTLY, backups.open_backup(NIGHTLY)))
        self.assertIsNone(backups.last_download())


class Response:
    def __init__(self, messages):
        self.status_code = messages[0]["status"]
        self.headers = {k.decode(): v.decode() for k, v in messages[0]["headers"]}
        self.content = b"".join(m.get("body", b"") for m in messages[1:])

    def json(self):
        return json.loads(self.content)


def request(method, path, body=None):
    """One request to the app, without a server or an HTTP client."""
    async def send_it():
        messages, sent = [], False

        async def receive():
            nonlocal sent
            if sent:  # the browser stays connected
                await asyncio.sleep(3600)
            sent = True
            return {"type": "http.request", "body": json.dumps(body).encode() if body is not None else b""}

        async def send(message):
            messages.append(message)
        await app({"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1", "method": method,
                   "path": path, "raw_path": path.encode(), "root_path": "", "scheme": "http", "query_string": b"",
                   "headers": [(b"host", b"test"), (b"content-type", b"application/json")],
                   "client": ("127.0.0.1", 1), "server": ("test", 80)}, receive, send)
        return Response(messages)
    return asyncio.run(send_it())


class RouteTests(BackupCase):
    def setUp(self):
        super().setUp()
        limiter.reset()
        self.addCleanup(app.dependency_overrides.clear)
        self.sign_in(user(auth.ROLE_ADMIN))

    def sign_in(self, who):
        app.dependency_overrides[auth.get_current_user] = lambda: who

    def download(self, name=NIGHTLY, password=PASSWORD):
        return request("POST", f"/api/admin/backups/{name}/download", {"password": password})

    def test_a_download_holds_everything_needed_to_restore(self):
        big = os.urandom(3 * 1024 * 1024 + 17)
        self.dump(NIGHTLY, big)
        wanted = {"Config/config.ini": b"[Central-Sync]\napi_key = 1", "CentralSync/signing_key.pem": b"key",
                  "Images/deckid_1.png": b"png", "Images/old/deckid_2.png": b""}
        for path, content in wanted.items():
            (self.files / path).parent.mkdir(exist_ok=True)
            (self.files / path).write_bytes(content)
        os.utime(self.files / "Images" / "deckid_1.png", (0, 0))  # before a zip's first date
        for skipped in ("Logs/today.txt", "Config/config.ini.tmp-1-2", "CentralSync/.gitignore"):
            (self.files / skipped).write_text("no")

        response = self.download()
        self.assertEqual(response.status_code, 200)
        self.assertIn('filename="untappedmtg-lgs_2027-01-31_0330.zip"', response.headers["content-disposition"])
        self.assertEqual(response.headers["cache-control"], "no-store")
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertIn(NIGHTLY, archive.read("READ ME.txt").decode())
            self.assertEqual({n: archive.read(n) for n in archive.namelist() if n != "READ ME.txt"}, {NIGHTLY: big, **wanted})
        self.assertIsNotNone(request("GET", "/api/admin/backups").json()["lastDownloadAt"])

    def test_a_wrong_password_gets_nothing(self):
        self.dump(NIGHTLY)
        for password in ("", "wrong", PASSWORD.upper()):
            self.assertEqual(self.download(password=password).status_code, 403)
        self.assertIsNone(backups.last_download())

    def test_password_tries_are_limited(self):
        self.dump(NIGHTLY)
        self.assertEqual([self.download(password="wrong").status_code for _ in range(11)][-1], 429)

    def test_a_missing_backup(self):
        self.assertEqual(self.download().status_code, 404)

    def test_only_an_admin_gets_in(self):
        self.dump(NIGHTLY)
        everything = {area: "edit" for area in ("settings", "maintenance", "users", "logs", "formats", "analytics")}
        for who, expected in ((user(99, **everything), 403), (user(auth.ROLE_PLAYER), 403), (None, 401)):
            if who:
                self.sign_in(who)
            else:
                app.dependency_overrides.clear()
            self.assertEqual(request("GET", "/api/admin/backups").status_code, expected)
            self.assertEqual(request("POST", "/api/admin/backups").status_code, expected)
            self.assertEqual(self.download().status_code, expected)
        self.assertFalse((self.files / "BackupInbox" / "backup-now").exists())

    def test_one_backup_at_a_time(self):
        self.assertEqual([request("POST", "/api/admin/backups").status_code for _ in range(2)], [202, 409])

    def test_a_site_without_the_new_compose_file(self):
        with patch.object(backups, "INBOX_DIR", self.files / "missing"):
            self.assertFalse(request("GET", "/api/admin/backups").json()["available"])
            self.assertEqual(request("POST", "/api/admin/backups").status_code, 503)
            self.assertEqual(self.download().status_code, 503)
        self.assertFalse((self.files / "missing").exists())


class StackTests(unittest.TestCase):
    def test_the_backup_script_parses(self):
        self.assertEqual(subprocess.run(["bash", "-n", REPO / "docker/db-init/backup.sh"]).returncode, 0)

    def test_both_sides_share_the_same_folders(self):
        for name in ("docker-compose.yml", "docker-compose.unraid.yml"):
            text = (REPO / name).read_text()
            for mount in ("}:/backups\n", "- backup_inbox:/inbox\n", "}:/app/App_Files/Backups:ro\n", "- backup_inbox:/app/App_Files/BackupInbox\n"):
                self.assertEqual(text.count(mount), 1, (name, mount))


if __name__ == "__main__":
    unittest.main()
