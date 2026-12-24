"""Runs central_decklists.apply_checks (the Central sync's decklist checks) on the configured test
database, then rolls everything back. The unit tests use no database, and db_smoke.py can't reach
this write over HTTP without Central. Refuses the prod database.

Run from the repo root: .venv/bin/python tests/parity/decklist_checks.py
"""
import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager

import dbconn

os.chdir(dbconn.REPO / "app")
sys.path.insert(0, str(dbconn.REPO / "app"))

import API.handlers.central_decklists as cl  # noqa: E402
import API.handlers.db as db  # noqa: E402


class _Undo(Exception):
    pass


async def run() -> None:
    real_transaction = db.transaction
    await db.init_pool()
    try:
        async with real_transaction() as crsr:
            @asynccontextmanager
            async def shared():
                yield crsr
            db.transaction = shared

            async def lists() -> dict:
                await crsr.execute("SELECT DeckID, ListJson FROM CentralDecklists")
                return {deck_id: json.loads(text) for deck_id, text in await crsr.fetchall()}

            await crsr.execute("SELECT cl.DeckID, d.DeckUUID, cl.DecklistUUID FROM CentralDecklists cl "
                               "JOIN Decks d ON d.DeckID = cl.DeckID ORDER BY cl.DeckID")
            rows = await crsr.fetchall()
            assert len(rows) >= 2, "the test database needs two Central lists; run test_setup.py"
            before = await lists()
            (deck, deck_uuid, list_uuid), (_, other_uuid, _) = rows[0], rows[1]

            def check(**extra):
                return {"deckUuid": str(deck_uuid), "decklistUuid": str(list_uuid), "lastCheckedAt": "T1",
                        "checkError": None, "checkErrorSince": None, **extra}

            base = {k: v for k, v in before[deck].items() if k not in ("lastCheckedAt", "checkError", "checkErrorSince")}
            failing = {"checkError": "It's gone: Lim-Dûl?", "checkErrorSince": "S"}
            assert await cl.apply_checks([check(**failing)]) == 1
            assert await lists() == {**before, deck: {**base, "lastCheckedAt": "T1", **failing}}
            print("ok  an error is kept, and no other list changes")

            assert await cl.apply_checks([check(lastCheckedAt="T2")]) == 1
            after = {**before, deck: {**base, "lastCheckedAt": "T2"}}
            assert await lists() == after
            print("ok  a passing check clears the error")

            assert await cl.apply_checks([check(deckUuid=str(other_uuid), lastCheckedAt="T3"),
                                          check(deckUuid="no-such-deck", lastCheckedAt="T3")]) == 2
            assert await lists() == after
            print("ok  another list's or deck's check changes nothing")

            every = [{"deckUuid": str(d), "decklistUuid": str(u), "lastCheckedAt": "T4"} for _, d, u in rows]
            assert await cl.apply_checks(every) == len(rows)
            assert {e["lastCheckedAt"] for e in (await lists()).values()} == {"T4"}
            print(f"ok  all {len(rows)} lists in one page")
            raise _Undo
    except _Undo:
        print("rolled back")
    finally:
        db.transaction = real_transaction
        await db.close_pool()


if __name__ == "__main__":
    dbconn.Connection()  # refuses prod
    asyncio.run(run())
