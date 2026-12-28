"""Runs RSVPs on the configured test database, then rolls everything back: RSVPing, the waitlist, selling
out, guests, entering players, the payload Central gets and the changes it sends back. The unit tests use no
database. Refuses the prod database.

Run from the repo root: .venv/bin/python tests/parity/event_rsvps.py
"""
import asyncio
import os
import sys
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import dbconn

os.chdir(dbconn.REPO / "app")
sys.path.insert(0, str(dbconn.REPO / "app"))

import API.handlers.central_sync as cs  # noqa: E402
import API.handlers.db as db  # noqa: E402
import API.handlers.event_pages as pages  # noqa: E402
import API.handlers.event_rsvps as er  # noqa: E402
import API.handlers.event_series as es  # noqa: E402
import API.handlers.sql_handler as sql  # noqa: E402
import API.handlers.tournaments as tm  # noqa: E402

TODAY = date.today()


class _Undo(Exception):
    pass


async def refused(coro, part: str) -> None:
    try:
        await coro
    except ValueError as exc:
        assert part in str(exc), exc
        return
    raise AssertionError(f"should have been refused: {part}")


async def line(event: int) -> tuple[list, list]:
    found = await er.lineup(await tm.load_tournament(event))
    return [r["player"] for r in found["going"]], [r["player"] for r in found["waiting"]]


async def payload(event: int) -> dict:
    [row] = [r for r in await cs._dirty_tournaments(cs.EPOCH) if r["tournamentId"] == event]
    return await cs._tournament_payload(row)


class Reply:
    def __init__(self, body=None, status=200):
        self.body, self.status_code, self.text = body, status, ""

    def json(self):
        return self.body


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

            async def place(event, *order):
                # Everything here shares one transaction, so one CURRENT_TIMESTAMP. Spread them out.
                for n, p in enumerate(order):
                    await sql.execute_ok("UPDATE TournamentRSVPs SET RsvpAt = CURRENT_TIMESTAMP + ? * INTERVAL '1 second' "
                                         "WHERE TournamentID = ? AND PlayerID = ?", (n, event, p))

            [duel] = await sql.select("SELECT GameFormatID FROM GameFormats WHERE PlayerCount = 2 AND NOT HasTeams ORDER BY GameFormatID LIMIT 1", headers=["id"])
            [teams] = await sql.select("SELECT GameFormatID FROM GameFormats WHERE PlayerCount = 4 AND HasTeams ORDER BY GameFormatID LIMIT 1", headers=["id"])
            found = await sql.select("SELECT PlayerID, PlayerUUID FROM Players WHERE Active AND PlayerUUID IS NOT NULL ORDER BY PlayerID LIMIT 6", headers=["id", "uuid"])
            a, b, c, d, e, f = [r["id"] for r in found]
            uuid_of = {r["id"]: r["uuid"] for r in found}

            event = await tm.create_tournament("RSVP test", duel["id"], TODAY, 1, 1, 0, capacity=2)
            await refused(er.set_rsvp(event, a, True, "t"), "isn't taking RSVPs")
            assert (await pages.page(event))["view"]["rsvp"] is None
            await refused(tm.update_tournament(event, {"rsvpMode": "Maybe"}), "RSVPs must be one of")
            await tm.update_tournament(event, {"rsvpMode": "Waitlist"})
            for p in (a, b, c, d):
                await er.set_rsvp(event, p, True, "t")
            await place(event, b, a, d, c)
            await er.set_rsvp(event, b, True, "t")
            assert await line(event) == ([b, a], [d, c]), "saying it twice keeps your place"
            assert (await er.answer(event, c))["text"].startswith("You're number 2 on the waitlist")
            assert (await er.answer(event, None))["state"] == "noPlayer"
            await er.set_rsvp(event, b, False, "t")
            assert await line(event) == ([a, d], [c])
            print("ok  off by default; then first come first served, and canceling moves the waitlist up")

            await tm.update_tournament(event, {"rsvpMode": "SoldOut"})
            await refused(er.set_rsvp(event, e, True, "t"), "sold out")
            assert await line(event) == ([a, d], [c]), "the ones already waiting keep their place"
            await er.set_rsvp(event, c, False, "t")
            await er.set_rsvp(event, d, False, "t")
            await er.set_rsvp(event, e, True, "t")
            await place(event, a, e)
            assert await line(event) == ([a, e], [])
            print("ok  a sold-out event takes no new RSVPs until someone cancels")

            entrant = await tm.add_entrant(event, "A", [(a, None)])
            assert await line(event) == ([e], [])
            assert (await er.answer(event, a))["state"] == "entered"
            await refused(er.set_rsvp(event, a, True, "t"), "already entered")
            await er.set_rsvp(event, a, False, "t")
            shown = (await pages.page(event))["view"]
            assert shown["rsvp"]["label"] == "2 of 2 going, sold out", shown["rsvp"]
            await tm.remove_entrant(entrant)
            assert await line(event) == ([a, e], []), "taking an entrant out puts their RSVP back"
            [listed] = [t for t in await tm.list_tournaments() if t["tournamentId"] == event]
            assert (listed["rsvpCount"], listed["enteredPlayers"], listed["rsvpMode"], listed["playerCount"]) == (2, 0, "SoldOut", 2)
            print("ok  entering a player keeps their spot, and the event list counts the same")

            sent = await payload(event)
            assert (sent["rsvpMode"], sent["teamSize"]) == ("SoldOut", 1)
            by_player = {r["playerUuid"]: r for r in sent["rsvps"]}
            assert {p: by_player[uuid_of[p]]["going"] for p in (a, b, c, d, e)} == {a: True, b: False, c: False, d: False, e: True}
            assert all(r["changedAt"].endswith("+00:00") for r in sent["rsvps"])
            print("ok  Central gets every RSVP, canceled ones too, with times it can compare")

            async def change(player, going, minutes):
                at = datetime.now(timezone.utc) + timedelta(minutes=minutes)
                return {"tournamentUuid": sent["tournamentUuid"], "playerUuid": player, "going": going,
                        "rsvpAt": at.isoformat(timespec="milliseconds"), "changedAt": at.isoformat(timespec="milliseconds")}
            before = (await tm.load_tournament(event))["tournament"]["updateDate"]
            theirs = [await change(uuid_of[a], False, -60), await change(uuid_of[e], False, 5), await change(uuid_of[f], True, 6),
                      await change("no-such-player", True, 1), {**await change(uuid_of[f], True, 1), "tournamentUuid": "no-such-event"}]
            with patch.object(cs, "_get", AsyncMock(return_value=Reply({"rsvps": theirs}))), \
                    patch.object(cs, "_post", AsyncMock(return_value=Reply())) as post:
                assert await cs.pull_rsvps()
            assert await line(event) == ([a, f], []), "a's was older than the store's, e's and f's newer"
            assert len(post.await_args.args[1]["rsvps"]) == 5 and set(post.await_args.args[1]["rsvps"][0]) == {"tournamentUuid", "playerUuid", "changedAt"}
            assert (await tm.load_tournament(event))["tournament"]["updateDate"] == before
            await er.set_rsvp(event, f, False, "t")
            [mine] = [r for r in await er.rows(event) if r["player"] == f]
            assert mine["changedAt"] > datetime.fromisoformat(theirs[2]["changedAt"]), "the store's change wins though Central's clock is ahead"
            for reply, ok in ((Reply(status=404), True), (Reply(status=500), False), (Reply({"rsvps": []}), True)):
                with patch.object(cs, "_get", AsyncMock(return_value=reply)), patch.object(cs, "_post", AsyncMock()) as post:
                    assert await cs.pull_rsvps() is ok and not post.await_count
            print("ok  changes from Central apply when they're newer, and are acked either way")

            for p in (a, b):
                await tm.add_entrant(event, f"P{p}", [(p, None)])
            await tm.start_tournament(event)
            await refused(er.set_rsvp(event, c, True, "t"), "isn't taking RSVPs")
            assert not await er.apply_from_central(sent["tournamentUuid"], uuid_of[c], True, datetime.now(timezone.utc), datetime.now(timezone.utc) + timedelta(days=1))
            print("ok  RSVPs close once the event starts")

            hg = await tm.create_tournament("2HG", teams["id"], TODAY, 1, 1, 0, capacity=2, rsvp_mode="Waitlist")
            for p in (a, b, c, d, e):
                await er.set_rsvp(hg, p, True, "t")
            await place(hg, a, b, c, d, e)
            assert await line(hg) == ([a, b, c, d], [e]) and (await payload(hg))["teamSize"] == 2
            await tm.add_entrant(hg, "Team", [(a, None), (e, None)])
            assert await line(hg) == ([b, c], [d])
            print("ok  in a team format each player RSVPs, and a team takes two spots")

            async def named_line(event):
                found = await er.lineup(await tm.load_tournament(event))
                return [[r["displayName"] if "guest" in r else r["player"] for r in found[k]] for k in ("going", "waiting")]

            async def guest_id(event, name):
                [found] = [g["guest"] for g in await er.guests(event) if g["displayName"] == name]
                return found

            async def player_count():
                [found] = await sql.select("SELECT COUNT(*) FROM Players", headers=["n"])
                return found["n"]

            event = await tm.create_tournament("Guests", duel["id"], TODAY, 1, 1, 0, capacity=3, rsvp_mode="Waitlist")
            await er.set_rsvp(event, a, True, "t")
            await place(event, a)
            keys = {name: await er.set_guest_rsvp(event, None, True, f" {name} ") for name in ("Zed Q", "Yan Q", "Wes Q")}
            for n, name in enumerate(keys, start=100):
                await sql.execute_ok("UPDATE TournamentGuestRSVPs SET RsvpAt = CURRENT_TIMESTAMP + ? * INTERVAL '1 second' "
                                     "WHERE TournamentID = ? AND GuestName = ?", (n, event, name))
            assert len(set(keys.values())) == 3 and await named_line(event) == [[a, "Zed Q", "Yan Q"], ["Wes Q"]]
            assert await er.set_guest_rsvp(event, keys["Zed Q"], True, "Someone Else") == keys["Zed Q"], "saying it twice changes nothing"
            await refused(er.set_guest_rsvp(event, None, True, "zed q"), "already has that name")
            [mine] = [r for r in await er.rows(event) if r["player"] == a]
            await refused(er.set_guest_rsvp(event, None, True, mine["displayName"].upper()), "already has that name")
            await refused(er.set_guest_rsvp(event, None, True, " "), "Enter your name")
            said = await er.guest_answer(event, keys["Wes Q"])
            assert (said["state"], said["name"]) == ("waiting", "Wes Q") and said["text"].startswith("You're number 1")
            assert (await er.guest_answer(event, None))["button"] == "Join the waitlist"
            assert (await er.guest_answer(event, "made-up"))["name"] is None
            with patch.object(er, "MAX_GUESTS", 3):
                await refused(er.set_guest_rsvp(event, None, True, "Vic Q"), "can't take more guests")
            assert await er.set_guest_rsvp(event, keys["Yan Q"], False) is None
            assert await named_line(event) == [[a, "Zed Q", "Wes Q"], []]
            assert (await er.guest_answer(event, keys["Yan Q"]))["name"] is None, "nothing of a canceled guest is kept"
            [listed] = [t for t in await tm.list_tournaments() if t["tournamentId"] == event]
            sent = await payload(event)
            assert listed["rsvpCount"] == 3 and len(sent["rsvps"]) == 1 and " Q'" not in repr(sent), "guests' names stay here"
            assert sent["guestRsvps"] == [cs._utc_iso(g["at"]) for g in await er.guests(event)] and len(sent["guestRsvps"]) == 2

            async def touched(coro) -> bool:
                """Whether a change marks the event as one to send to Central."""
                await sql.execute_ok("UPDATE Tournaments SET UpdateDate = '2026-01-01' WHERE TournamentID = ?", (event,))
                await coro
                return (await tm.load_tournament(event))["tournament"]["updateDate"] != datetime(2026, 1, 1)
            assert await touched(er.set_guest_rsvp(event, None, True, "Uma Q")) and len((await payload(event))["guestRsvps"]) == 3
            assert await touched(er.remove_guest(event, await guest_id(event, "Uma Q"), "t")) and len((await payload(event))["guestRsvps"]) == 2
            assert not await touched(er.set_guest_rsvp(event, keys["Zed Q"], True)), "nothing new to send"
            print("ok  guests RSVP with a name, share the line and cancel with their own key. Central gets their times, not their names")

            before = await player_count()
            zed, wes = await guest_id(event, "Zed Q"), await guest_id(event, "Wes Q")
            await refused(er.match_guest(event, 0, b, None, "t"), "isn't on the list")
            await er.set_rsvp(event, b, True, "t")
            await sql.execute_ok("UPDATE TournamentRSVPs SET RsvpAt = RsvpAt + INTERVAL '1 hour' WHERE TournamentID = ? AND PlayerID = ?", (event, b))
            assert await er.match_guest(event, zed, b, None, "t") == b
            assert await named_line(event) == [[a, b, "Wes Q"], []], "b keeps the earlier of their two places"
            assert (await er.guest_answer(event, keys["Zed Q"]))["state"] == "going", "the phone still knows its RSVP"
            await refused(er.match_guest(event, zed, c, None, "t"), "isn't on the list")
            await tm.add_entrant(event, "B", [(b, None)])
            assert (await er.guest_answer(event, keys["Zed Q"]))["state"] == "entered"
            await refused(er.match_guest(event, wes, b, None, "t"), "already checked in")
            [existing] = await sql.select("SELECT PlayerName FROM Players WHERE PlayerID = ?", headers=["name"], params=(c,))
            await refused(er.match_guest(event, wes, None, existing["name"].lower(), "t"), "already a player called")
            assert await player_count() == before, "nothing refused leaves a player behind"
            made = await er.match_guest(event, wes, None, "Wes Quill", "t")
            [new] = await sql.select("SELECT PlayerName, Active, PlayerUUID FROM Players WHERE PlayerID = ?", headers=["name", "active", "uuid"], params=(made,))
            assert (new["name"], new["active"]) == ("Wes Quill", True) and await line(event) == ([a, made], [])
            assert new["uuid"] in {r["playerUuid"] for r in (await payload(event))["rsvps"]}, "a matched guest syncs like anyone"
            await er.set_guest_rsvp(event, keys["Wes Q"], False)
            assert await line(event) == ([a], []), "they can still cancel from their phone"
            await er.set_guest_rsvp(event, keys["Wes Q"], True, "ignored")
            assert sorted((await line(event))[0]) == sorted([a, made])
            late = await er.set_guest_rsvp(event, None, True, "Late Q")
            for p in (a, made):
                await tm.add_entrant(event, f"P{p}", [(p, None)])
            await refused(er.match_guest(event, await guest_id(event, "Late Q"), c, None, "t"), "event is full")
            await tm.start_tournament(event)
            await refused(er.set_guest_rsvp(event, None, True, "Too Late"), "isn't taking RSVPs")
            assert (await er.guest_answer(event, late))["state"] == "closed"
            print("ok  staff match a guest to a player, or make one, at the same place in line")

            pair = await tm.create_tournament("2HG guests", teams["id"], TODAY, 1, 1, 0, capacity=2, rsvp_mode="SoldOut")
            for name in ("Zed Q", "Yan Q", "Wes Q", "Vic Q"):
                await er.set_guest_rsvp(pair, None, True, name)
            await refused(er.set_guest_rsvp(pair, None, True, "Uma Q"), "sold out")
            await er.match_guest(pair, await guest_id(pair, "Zed Q"), a, None, "t")
            await er.remove_guest(pair, await guest_id(pair, "Yan Q"), "t")
            found = await er.lineup(await tm.load_tournament(pair))
            assert len(found["going"]) == 3 and [r["player"] for r in found["going"] if "guest" not in r] == [a] and not found["entered"]
            print("ok  guests take a team event's spots too, and staff can take them off")

            past = await tm.create_tournament("Past", duel["id"], TODAY - timedelta(days=1), 1, 1, 0, rsvp_mode="Waitlist")
            await refused(er.set_rsvp(past, a, True, "t"), "isn't taking RSVPs")
            settings = {"name": "FNM", "gameFormatId": duel["id"], "startTime": None, "bestOf": 1, "groupCount": 1, "playoffSize": 0,
                        "pairing": "RoundRobin", "roundCount": None, "capacity": None, "limitedType": None, "setCode": None, "rsvpMode": "Waitlist"}
            weekly = await es.create_series(settings, TODAY)
            await er.set_rsvp(weekly[4], a, True, "t")
            await er.set_guest_rsvp(weekly[6], None, True, "Zed Q")
            assert [x["rsvpCount"] for x in (await es.series_of(weekly[0]))["later"]].count(1) == 2
            assert await es.stop_series(weekly[0]) == 9
            assert [x["tournamentId"] for x in (await es.series_of(weekly[0]))["later"]] == [weekly[4], weekly[6]]
            print("ok  weekly dates take RSVPs, and stopping keeps a date someone RSVP'd to")
            raise _Undo
    except _Undo:
        print("rolled back")
    finally:
        db.transaction = real_transaction
        await db.close_pool()


if __name__ == "__main__":
    dbconn.Connection()  # refuses prod
    asyncio.run(run())
