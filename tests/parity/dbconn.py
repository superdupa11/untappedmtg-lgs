"""A plain synchronous connection for the parity tools, to the database [SQL-Info] (or the SQL_INFO_*
env overrides the app also reads) names. Queries use `?` placeholders, like the app's. Refuses the
prod database named in [SQL-Deploy]."""
import configparser
import json
import os
import re
from pathlib import Path

import psycopg

REPO = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO / "app" / "App_Files" / "Config" / "config.ini"


def _section(name: str) -> dict:
    config = configparser.ConfigParser(interpolation=None)
    config.read(CONFIG_PATH)
    values = {k: json.loads(v) for k, v in config.items(name)} if config.has_section(name) else {}
    prefix = f"{name.upper().replace('-', '_')}_"
    for key, value in os.environ.items():
        if key.startswith(prefix):
            try:
                values[key[len(prefix):].lower()] = json.loads(value)
            except json.JSONDecodeError:
                values[key[len(prefix):].lower()] = value
    return values


def settings() -> dict:
    info = _section("SQL-Info")
    info["prod_database"] = _section("SQL-Deploy").get("prod_database", "mtgapi")
    return info


class Row(dict):
    """A row whose column names match case-insensitively: Postgres folds unquoted names to
    lowercase."""

    def __init__(self, pairs):
        super().__init__((k.lower(), v) for k, v in pairs)

    def __getitem__(self, key):
        return super().__getitem__(key.lower())

    def get(self, key, default=None):
        return super().get(key.lower(), default)


class Connection:
    """execute() returns rows as Row dicts, keyed by lowercase column name."""

    def __init__(self, allow_prod: bool = False):
        s = settings()
        self.database = s["database"]
        if not allow_prod and self.database.lower() == str(s["prod_database"]).lower():
            raise SystemExit(f"Refusing to run against the prod database ({self.database})")
        self._conn = psycopg.connect(host=s["server"], port=s.get("port", 5432), dbname=s["database"],
                                     user=s["username"], password=s.get("password") or None, autocommit=True)

    def execute(self, query: str, params: tuple = ()) -> list[dict]:
        if params:
            query = re.sub(r"'(?:[^']|'')*'|\?|%",
                           lambda m: "%s" if m.group(0) == "?" else m.group(0).replace("%", "%%"), query)
        cur = self._conn.cursor()
        cur.execute(query, params) if params else cur.execute(query)
        if cur.description is None:
            return []
        cols = [d[0] for d in cur.description]
        return [Row(zip(cols, row)) for row in cur.fetchall()]

    def close(self):
        self._conn.close()
