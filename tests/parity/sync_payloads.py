"""Writes every payload the Central sync would send for this database (players, decks, all games,
events) to a JSON file, without contacting Central: the sync's POST is replaced by one that
records the payload, and its watermark file is never written. Run it against two engines holding
the same data and diff the files; Central's side of the sync doesn't change, so identical payloads
mean Central stores identical rows (docs/postgres_migration.md, Phase 4).

usage: .venv/bin/python tests/parity/sync_payloads.py OUT.json

Reads [SQL-Info] and the SQL_INFO_* env overrides like the app, so they can point it
at another copy.
"""
import asyncio
import json
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
sys.path.insert(0, str(APP))

import API.handlers.central_sync as cs  # noqa: E402
import API.handlers.sql_handler as sql  # noqa: E402

SINCE = "1900-01-01T00:00:00.000"


class _Sent:
    status_code = 200
    text = "{}"

    def json(self):
        return {}


async def main(out: str):
    sent: dict[str, list] = {}

    async def record(path, payload, timeout=30, retry=True):
        sent.setdefault(path, []).append(payload)
        return _Sent()

    cs._post = record
    cs._write_watermark = lambda key, value: None
    await sql.init_pool()
    try:
        await cs._sync_players(SINCE)
        await cs._sync_decks(SINCE)
        game_ids = await cs._dirty_game_ids(SINCE)
        games = [await cs._fetch_game_payload(game_id) for game_id in game_ids]
        await cs._sync_tournaments(SINCE)
    finally:
        await sql.close_pool()
    result = {
        "players": [p for batch in sent.get("/api/sync/players", []) for p in batch["players"]],
        "decks": [d for batch in sent.get("/api/sync/decks", []) for d in batch["decks"]],
        "games": games,
        "tournaments": [t for batch in sent.get("/api/sync/tournaments", []) for t in batch["tournaments"]],
    }
    Path(out).write_text(json.dumps(result, indent=1, sort_keys=True, ensure_ascii=False, default=str) + "\n",
                         encoding="utf-8")
    print(f"{out}: " + ", ".join(f"{len(v)} {k}" for k, v in result.items()))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1]))
