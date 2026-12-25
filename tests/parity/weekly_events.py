"""Runs a weekly event and entrant limits on the configured test database, then rolls everything back.
The unit tests use no database. Refuses the prod database.

Run from the repo root: .venv/bin/python tests/parity/weekly_events.py
"""
import asyncio
import os
import sys
from contextlib import asynccontextmanager
from datetime import date, time, timedelta

import dbconn

os.chdir(dbconn.REPO / "app")
sys.path.insert(0, str(dbconn.REPO / "app"))

import API.handlers.central_sync as cs  # noqa: E402
import API.handlers.db as db  # noqa: E402
import API.handlers.event_series as es  # noqa: E402
import API.handlers.sql_handler as sql  # noqa: E402
import API.handlers.tournaments as tm  # noqa: E402

TODAY = date.today()
WEEK = timedelta(weeks=1)


class _Undo(Exception):
    pass


async def refused(coro, part: str) -> None:
    try:
        await coro
    except ValueError as exc:
        assert part in str(exc), exc
        return
    raise AssertionError(f"should have been refused: {part}")


async def events(series_id: int, status: str = tm.DRAFT) -> list[dict]:
    return await sql.select(
        "SELECT TournamentID, Name, StartDate, StartTime, Capacity, UpdateDate FROM Tournaments WHERE SeriesID = ? AND Status = ? "
        "ORDER BY StartDate, TournamentID", headers=["id", "name", "date", "time", "capacity", "updated"], params=(series_id, status))


async def run() -> None:
    real_transaction = db.transaction
    await db.init_pool()
    try:
        async with real_transaction() as crsr:
            lock = asyncio.Lock()

            @asynccontextmanager
            async def shared():
                # One connection, one statement block at a time, each undone on its own if it fails.
                async with lock:
                    await crsr.execute("SAVEPOINT step")
                    try:
                        yield crsr
                    except Exception:
                        await crsr.execute("ROLLBACK TO SAVEPOINT step")
                        raise
            db.transaction = shared

            await sql.execute_ok("UPDATE TournamentSeries SET Active = false")  # only this test's, and rolled back
            [fmt] = await sql.select("SELECT GameFormatID FROM GameFormats WHERE PlayerCount = 2 AND NOT HasTeams ORDER BY GameFormatID LIMIT 1", headers=["id"])
            players = [r["id"] for r in await sql.select("SELECT PlayerID FROM Players WHERE Active ORDER BY PlayerID LIMIT 5", headers=["id"])]
            settings = {"name": "FNM", "gameFormatId": fmt["id"], "startTime": time(18, 30), "bestOf": 3, "groupCount": 1,
                        "playoffSize": 0, "pairing": "Swiss", "roundCount": None, "capacity": 4, "limitedType": None, "setCode": None, "rsvpMode": "SoldOut"}

            await refused(es.create_series(settings, TODAY - WEEK), "past")
            await refused(es.create_series({**settings, "capacity": 1}, TODAY), "limit")
            ids = await es.create_series(settings, TODAY)
            series_id = (await tm.load_tournament(ids[0]))["tournament"]["seriesId"]
            made = await events(series_id)
            assert [e["id"] for e in made] == ids and [e["date"] for e in made] == [TODAY + n * WEEK for n in range(12)]
            assert {(e["name"], e["time"], e["capacity"]) for e in made} == {("FNM", time(18, 30), 4)}
            assert len({e["updated"] for e in made}) == 12 and [e["updated"] for e in made] == sorted(e["updated"] for e in made)
            print("ok  a weekly event makes 12 dates, each with its own UpdateDate")

            sent = [r for r in await cs._dirty_tournaments(cs.EPOCH) if r["tournamentId"] in ids]
            payloads = [await cs._tournament_payload(r) for r in sent]
            assert [r["tournamentId"] for r in sent] == ids
            assert {p["capacity"] for p in payloads} == {4} and len({p["seriesUuid"] for p in payloads}) == 1 and payloads[0]["seriesUuid"]
            left = await cs._dirty_tournaments(payloads[4]["updateDate"])
            assert [r["tournamentId"] for r in left if r["tournamentId"] in ids] == ids[5:]
            print("ok  Central gets the limit and series, and a sync that stopped partway carries on from there")

            assert await es.top_up() == 0
            await tm.delete_tournament(ids[3])
            assert await es.top_up() == 0 and len(await events(series_id)) == 11
            assert await es.top_up(TODAY + timedelta(days=1)) == 1 and (await events(series_id))[-1]["date"] == TODAY + 12 * WEEK
            assert await es.top_up(TODAY + timedelta(days=1)) == 0
            print("ok  topping up adds one date a week, and never remakes a deleted one")

            for p in players[:4]:
                await tm.add_entrant(ids[1], f"P{p}", [(p, None)])
            await refused(tm.add_entrant(ids[1], "late", [(players[4], None)]), "full")
            await refused(tm.update_tournament(ids[1], {"capacity": 3}), "already entered")
            await tm.update_tournament(ids[1], {"capacity": 5})
            await tm.add_entrant(ids[1], "late", [(players[4], None)])
            await tm.update_tournament(ids[1], {"capacity": None})
            print("ok  a full event takes no one else until its limit is raised, and the limit can go")

            day = TODAY + WEEK  # ids[1]
            await refused(es.update_later(ids[0], {"capacity": 4}), f"{day:%b} {day.day}: 5 have already entered")
            assert {e["capacity"] for e in await events(series_id)} == {4, None}, "a refused change saves nothing"
            await es.update_later(ids[2], {"name": "Friday Modern", "capacity": 32, "startTime": None, "startDate": TODAY + 2 * WEEK + timedelta(days=1)})
            now = {e["id"]: e for e in await events(series_id)}
            assert [now[i]["name"] for i in ids[:2]] == ["FNM", "FNM"]
            assert {(e["name"], e["capacity"], e["time"]) for i, e in now.items() if i not in ids[:2]} == {("Friday Modern", 32, None)}
            assert now[ids[2]]["date"] == TODAY + 2 * WEEK + timedelta(days=1) and now[ids[4]]["date"] == TODAY + 4 * WEEK
            assert len({e["updated"] for i, e in now.items() if i not in ids[:2]}) == len(now) - 2
            assert await es.top_up(TODAY + timedelta(days=8)) == 1 and (await events(series_id))[-1]["name"] == "Friday Modern"
            print("ok  a change to later dates reaches them and new ones, not earlier ones; a new date moves one event")

            await tm.start_tournament(ids[1])
            await refused(es.update_later(ids[1], {"name": "x"}), "hasn't started")
            await tm.add_entrant(ids[6], "P", [(players[0], None)])
            shown = await es.series_of(ids[1])
            removed = await es.stop_series(ids[1])
            assert removed == sum(1 for e in shown["later"] if not e["entrantCount"]) and removed > 5
            assert {e["id"] for e in await events(series_id)} == {ids[0], ids[6]}
            await refused(es.stop_series(ids[1]), "already been stopped")
            assert await es.top_up(TODAY + 30 * WEEK) == 0
            print("ok  stopping deletes later dates nobody entered, keeps the rest, and makes no more")

            assert await es.remove_unused(TODAY + timedelta(days=7)) == 0
            one_off = await tm.create_tournament("One-off", fmt["id"], TODAY, 1, 1, 2)
            assert await es.remove_unused(TODAY + timedelta(days=8)) == 1
            assert [e["id"] for e in await events(series_id)] == [ids[6]]
            assert (await tm.load_tournament(one_off))["tournament"]["status"] == tm.DRAFT
            assert await es.remove_unused(TODAY + 30 * WEEK) == 0, "a date with an entrant stays"
            await refused(es.stop_series(one_off), "doesn't repeat")
            print("ok  a date nobody entered goes a week after its day; entered dates and one-off events stay")

            far = await es.create_series({**settings, "capacity": None}, TODAY + 20 * WEEK)
            assert len(far) == 1 and await es.top_up() == 0
            print("ok  a weekly event starting further out makes only its first date")
            raise _Undo
    except _Undo:
        print("rolled back")
    finally:
        db.transaction = real_transaction
        await db.close_pool()


if __name__ == "__main__":
    dbconn.Connection()  # refuses prod
    asyncio.run(run())
