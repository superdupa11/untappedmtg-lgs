"""Unit tests for the .env that Dev_Tools/generate_secrets.py writes for a computer in the store or at
home (docs/store_setup.md, Tududi 528). No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path

import API.handlers.secret_check as sc
from Dev_Tools import generate_secrets as gs

ENV_EXAMPLE = Path(__file__).resolve().parents[2] / ".env.example"


def settings(text):
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line and not line.startswith("#"))


class WriteEnv(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        Path(".env.example").write_text(ENV_EXAMPLE.read_text())

    def write(self, time_zone):
        with contextlib.redirect_stdout(io.StringIO()):
            gs.write_env(time_zone)

    def test_fills_in_env_example(self):
        self.write("America/New_York")
        env = settings(Path(".env").read_text())
        self.assertEqual(env["TZ"], "America/New_York")
        self.assertEqual(env["COMPOSE_FILE"].split(env["COMPOSE_PATH_SEPARATOR"]),
                         ["docker-compose.yml", "docker-compose.store.yml"])
        self.assertNotIn("CHANGE_ME", "".join(env.values()))
        self.assertNotEqual(env["SQL_INFO_PASSWORD"], env["POSTGRES_PASSWORD"])
        self.assertEqual(sc.startup_problems({"secret_key": env["SERVER_INFO_SECRET_KEY"]},
                                             {"password": env["SQL_INFO_PASSWORD"]}), [])

    def test_never_replaces_an_env(self):
        Path(".env").write_text("mine")
        with self.assertRaises(SystemExit):
            self.write("America/New_York")
        self.assertEqual(Path(".env").read_text(), "mine")

    def test_refuses_a_bad_time_zone(self):
        for typed in ("Eastern", "America/Nowhere", "../etc/passwd", "/etc/passwd", "America/"):
            with self.subTest(typed), self.assertRaises(SystemExit):
                self.write(typed)
        self.assertFalse(Path(".env").exists())

    def test_a_changed_env_example_is_noticed(self):
        with self.assertRaises(ValueError):
            gs.store_env("TZ=America/Chicago\n", gs._values(), "America/New_York")


if __name__ == "__main__":
    unittest.main()
