"""Runs draft and sealed events from setup to reopening on the configured test database, then rolls
everything back. The unit tests use no database. Refuses the prod database.

Run from the repo root: .venv/bin/python tests/parity/limited_events.py
"""
import asyncio
import os
import sys
from contextlib import asynccontextmanager
from datetime import date, time
from unittest import mock

import dbconn

os.chdir(dbconn.REPO / "app")
sys.path.insert(0, str(dbconn.REPO / "app"))

import API.handlers.central_sync as cs  # noqa: E402
import API.handlers.db as db  # noqa: E402
import API.handlers.repo.decks as decks_repo  # noqa: E402
import API.handlers.sql_handler as sql  # noqa: E402
import API.handlers.tournaments as tm  # noqa: E402

DAY = date(2026, 8, 24)


class _Undo(Exception):
    pass


async def decks_of(tournament_id: int) -> list[dict]:
    return await sql.select("SELECT DeckID, OwnerID, Name, CentralName, Active, GameFormatID FROM Decks WHERE TournamentID = ? ORDER BY DeckID",
                            headers=["deckId", "ownerId", "name", "centralName", "active", "gameFormatId"], params=(tournament_id,))


async def active(tournament_id: int) -> set:
    return {d["active"] for d in await decks_of(tournament_id)}


async def play(tournament_id: int, format_id: int) -> None:
    """Every open match goes to its first entrant, until none is open."""
    while True:
        data = await tm.load_tournament(tournament_id)
        match = next((m for m in data["matches"] if m["status"] == tm.OPEN), None)
        if not match:
            return
        seats = {e["entrantId"]: e["players"][0] for e in data["entrants"]}
        a, b = seats[match["entrant1Id"]], seats[match["entrant2Id"]]
        game_id = await sql.insert_returning_id(
            "Games", {"GameFormatID": format_id, "WinningDeckID": a["deckId"], "CreatorID": "T", "UpdatorID": "T"},
            "GameID", now_columns=["CreateDate", "UpdateDate"])
        for seat, life in ((a, 20 - match["matchId"] % 7), (b, 0)):
            assert await sql.execute_ok(
                "INSERT INTO GameDetails (GameID, DeckID, PlayerID, PoisonCounters, LifeTotal, CreateDate, CreatorID, UpdateDate, UpdatorID) "
                "VALUES (?, ?, ?, 0, ?, CURRENT_TIMESTAMP, 'T', CURRENT_TIMESTAMP, 'T')", (game_id, seat["deckId"], seat["playerId"], life))
        assert await tm.game_changed(game_id) == tournament_id, "the game attached to its match by itself"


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

            formats = {r["code"].lower(): r["id"] for r in await sql.select(
                "SELECT GameFormatCode, GameFormatID FROM GameFormats WHERE GameFormatCode IN ('LIM', 'TwoHG-Lim')", headers=["code", "id"])}
            named = "SELECT u.Username FROM APIUsers u WHERE u.PlayerID = p.PlayerID"
            users = [r["id"] for r in await sql.select(
                f"SELECT p.PlayerID FROM Players p WHERE p.Active AND EXISTS ({named}) ORDER BY p.PlayerID LIMIT 2", headers=["id"])]
            guests = [r["id"] for r in await sql.select(
                f"SELECT p.PlayerID FROM Players p WHERE p.Active AND NOT EXISTS ({named}) ORDER BY p.PlayerID LIMIT 2", headers=["id"])]
            assert len(users) == len(guests) == 2, "the test database needs two players with accounts and two without"
            own_active = await sql.select("SELECT DeckID, Active FROM Decks WHERE TournamentID IS NULL ORDER BY DeckID")

            event = await tm.create_tournament("Limited test", formats["lim"], DAY, 1, 1, 2, "Sealed", "BLB", start_time=time(18, 30))
            for p in users + guests:
                await tm.add_entrant(event, f"P{p}", [(p, None)])
            plan = await tm.planned_decks(await tm.load_tournament(event))
            assert len(plan) == 4 and await decks_of(event) == []
            print("ok  four decks are planned, and none exist before the start")

            real_insert = tm._insert_match
            with mock.patch.object(tm, "_insert_match", lambda t, m, a: (real_insert(t, m, a)[0].replace("MatchUUID", "NoSuch"), real_insert(t, m, a)[1])):
                try:
                    await tm.start_tournament(event)
                    raise AssertionError("the start should have failed")
                except SystemError:
                    pass
            assert await decks_of(event) == [] and (await tm.load_tournament(event))["tournament"]["status"] == tm.DRAFT
            print("ok  a start that fails leaves no decks")

            await tm.start_tournament(event)
            made = await decks_of(event)
            assert [d["name"] for d in made] == [d["name"] for d in plan] and {d["gameFormatId"] for d in made} == {formats["lim"]}
            linked = {p["playerId"]: p["deckId"] for e in (await tm.load_tournament(event))["entrants"] for p in e["players"]}
            assert linked == {d["ownerId"]: d["deckId"] for d in made} and await active(event) == {1}
            print("ok  starting makes the planned decks, active and linked to their entrants")

            async def sent(deck_id):
                [row] = await sql.select(f"SELECT {cs._DECK_COLUMNS} {cs._DECK_FROM} WHERE d.DeckID = ?", headers=cs._DECK_HEADERS, params=(deck_id,))
                return cs._deck_row_to_payload(row)["name"]
            by_owner = {d["ownerId"]: d for d in made}
            for p in users:
                assert await sent(by_owner[p]["deckId"]) == by_owner[p]["name"]
            for p in guests:
                assert await sent(by_owner[p]["deckId"]) == "BLB Sealed 2026-08-24"
            print("ok  Central gets the username, or no name for a player without an account")

            [row] = [r for r in await cs._dirty_tournaments(cs.EPOCH) if r["tournamentId"] == event]
            payload = await cs._tournament_payload(row)
            assert (payload["limitedType"], payload["setCode"], payload["gameFormatCode"]) == ("Sealed", "BLB", "LIM")
            assert payload["startTime"] == "18:30:00"
            for changed in (None, time(9, 5)):  # a start time can change, or go, after the start
                await tm.update_tournament(event, {"startTime": changed})
                assert (await cs._tournament_payload(row))["startTime"] == (changed and changed.isoformat())
            print("ok  Central gets the event's type, set and start time")

            guest_deck = by_owner[guests[0]]
            assert await decks_repo.patch_deck(guest_deck["deckId"], {"name": guest_deck["name"], "description": "x"})
            assert await sent(guest_deck["deckId"]) == "BLB Sealed 2026-08-24"
            assert await decks_repo.patch_deck(guest_deck["deckId"], {"name": "Otter tempo"})
            assert await sent(guest_deck["deckId"]) == "Otter tempo"
            print("ok  only a real rename changes what Central gets")

            await play(event, formats["lim"])
            assert (await tm.load_tournament(event))["tournament"]["status"] == tm.COMPLETE and await active(event) == {0}
            print("ok  the final ends the event and sets its decks inactive")

            again = await tm.create_tournament("Same day", formats["lim"], DAY, 1, 1, 2, "Sealed", "BLB")
            for p in users:
                await tm.add_entrant(again, f"P{p}", [(p, None)])
            await tm.start_tournament(again)
            assert all(d["name"].endswith(" (2)") for d in await decks_of(again))
            await tm.end_tournament(again)
            assert await active(again) == {0}
            await tm.reopen_tournament(again)
            assert await active(again) == {1}
            await tm.delete_tournament(again)
            assert await active(again) == {0}
            print("ok  repeats are numbered; ending, reopening and deleting switch the decks")

            teams = await tm.create_tournament("2HG", formats["twohg-lim"], DAY, 1, 1, 2, "Booster", "BLB")
            await tm.add_entrant(teams, "A", [(p, None) for p in users])
            await tm.add_entrant(teams, "B", [(p, None) for p in guests])
            await tm.start_tournament(teams)
            assert len(await decks_of(teams)) == 4 and all("BLB Draft 2026-08-24" in d["name"] for d in await decks_of(teams))
            print("ok  a Two-Headed Giant draft makes a deck for each player")

            plain = await tm.create_tournament("Constructed", formats["lim"], DAY, 1, 1, 2)
            for p in users:
                await tm.add_entrant(plain, f"P{p}", [(p, None)])
            await tm.start_tournament(plain)
            assert await decks_of(plain) == []
            assert await sql.select("SELECT DeckID, Active FROM Decks WHERE TournamentID IS NULL ORDER BY DeckID") == own_active
            print("ok  other events make no decks, and players' own decks never changed")
            raise _Undo
    except _Undo:
        print("rolled back")
    finally:
        db.transaction = real_transaction
        await db.close_pool()


if __name__ == "__main__":
    dbconn.Connection()  # refuses prod
    asyncio.run(run())
