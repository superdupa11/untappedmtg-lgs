"""One game shared across several phones (Upkeep Tududi 520): who hears what, and what gets a
connection closed. Runs the real server and WebSocket protocol on a free local port. No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import asyncio
import json
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import uvicorn
from fastapi import FastAPI
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

import API.classes.c_auth as auth
import API.handlers.game_rooms as game_rooms
import API.routers.shared_games as shared_games
from API.handlers.game_rooms import Close, Connection, Rooms

HOST_USER = auth.UserDB(username="store", id=7, active=True)


class Phone:
    """A device's end of the connection."""

    def __init__(self, socket):
        self.socket = socket

    async def send(self, type_, **fields):
        await self.socket.send(json.dumps({"type": type_, **fields}))

    async def next(self):
        async with asyncio.timeout(3):
            return json.loads(await self.socket.recv())

    async def closed(self) -> int:
        """The code it's closed with, skipping messages still on their way."""
        async with asyncio.timeout(3):
            try:
                while True:
                    await self.socket.recv()
            except ConnectionClosed as closed:
                return closed.rcvd.code


class SharedGameTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rooms = Rooms()
        self.enterContext(patch.object(shared_games, "rooms", self.rooms))
        self.app = FastAPI()
        self.app.include_router(shared_games.router)
        self.app.dependency_overrides[auth.get_current_active_user] = lambda: HOST_USER
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=0, log_level="error", lifespan="off"))
        self.serving = asyncio.create_task(self.server.serve())
        while not self.server.started:
            await asyncio.sleep(0.01)
        self.address = "127.0.0.1:%d" % self.server.servers[0].sockets[0].getsockname()[1]
        self.sockets = []

    async def asyncTearDown(self):
        for socket in self.sockets:
            await socket.close()
        self.server.should_exit = True
        await self.serving

    async def open_room(self) -> dict:
        def post():
            request = urllib.request.Request(f"http://{self.address}/api/shared-games", method="POST")
            with urllib.request.urlopen(request, timeout=3) as response:
                return json.load(response)
        return await asyncio.to_thread(post)

    async def dial(self) -> Phone:
        socket = await connect(f"ws://{self.address}/api/shared-games/socket")
        self.sockets.append(socket)
        return Phone(socket)

    async def host(self, room) -> Phone:
        phone = await self.dial()
        await phone.send("hello", version=1, hostKey=room["hostKey"])
        return phone

    async def join(self, room, device="phone-2") -> Phone:
        phone = await self.dial()
        await phone.send("hello", version=1, code=room["code"], device=device)
        return phone

    async def table(self):
        """A host and one joined phone, past their welcomes."""
        room = await self.open_room()
        host = await self.host(room)
        await host.next()
        phone = await self.join(room)
        await phone.next()
        await host.next()
        return room, host, phone

    async def test_a_tap_reaches_the_host_and_the_game_comes_back(self):
        room = await self.open_room()
        host = await self.host(room)
        self.assertEqual(await host.next(),
                         {"type": "welcome", "devices": [], "code": room["code"], "locked": False})
        phone = await self.join(room)
        self.assertEqual(await phone.next(), {"type": "welcome", "host": True})
        self.assertEqual(await host.next(), {"type": "joined", "device": "phone-2"})

        await phone.send("action", data={"type": "endTurn", "turn": 3})
        self.assertEqual(await host.next(),
                         {"type": "action", "device": "phone-2", "data": {"type": "endTurn", "turn": 3}})
        await host.send("game", data={"turnNumber": 4})
        self.assertEqual(await phone.next(), {"type": "game", "data": {"turnNumber": 4}})

    async def test_someone_joining_late_gets_the_setup_and_the_latest_game(self):
        room, host, phone = await self.table()
        await host.send("setup", data={"format": "Commander"})
        for turn in (1, 2):
            await host.send("game", data={"turnNumber": turn})
        # The first game may have been dropped for the second.
        while (await phone.next())["data"] != {"turnNumber": 2}:
            pass
        late = await self.join(room, "phone-3")
        self.assertEqual([await late.next() for _ in range(3)], [
            {"type": "welcome", "host": True},
            {"type": "setup", "data": {"format": "Commander"}},
            {"type": "game", "data": {"turnNumber": 2}},
        ])

    async def test_the_host_leaving_and_coming_back(self):
        room, host, phone = await self.table()
        await host.socket.close()
        self.assertEqual(await phone.next(), {"type": "host", "connected": False})
        await phone.send("action", data={"type": "endTurn"})  # dropped, and nobody is cut off
        waiting = await self.join(room, "phone-3")
        self.assertEqual(await waiting.next(), {"type": "welcome", "host": False})
        host = await self.host(room)
        self.assertEqual((await host.next())["devices"], ["phone-2", "phone-3"])
        self.assertEqual(await phone.next(), {"type": "host", "connected": True})

    async def test_a_phone_that_reconnects_replaces_its_old_connection(self):
        room, host, phone = await self.table()
        again = await self.join(room)
        self.assertEqual(await phone.closed(), Close.REPLACED)
        await again.next()
        # Still the same device to the host: it never left.
        self.assertEqual(await host.next(), {"type": "joined", "device": "phone-2"})
        await again.send("action", data={"n": 1})
        self.assertEqual((await host.next())["type"], "action")
        await again.socket.close()
        self.assertEqual(await host.next(), {"type": "left", "device": "phone-2"})

    async def test_a_second_host_connection_replaces_the_first(self):
        room, host, phone = await self.table()
        await (await self.host(room)).next()
        self.assertEqual(await host.closed(), Close.REPLACED)
        self.assertEqual(await phone.next(), {"type": "host", "connected": True})

    async def test_ending_the_game_closes_the_room_for_good(self):
        room, host, phone = await self.table()
        await host.send("game", data={"over": True})
        await host.send("end")
        self.assertEqual(await phone.next(), {"type": "game", "data": {"over": True}})
        self.assertEqual([await host.closed(), await phone.closed()], [Close.ENDED, Close.ENDED])
        self.assertEqual(await (await self.join(room)).closed(), Close.NOT_FOUND)
        self.assertEqual(await (await self.host(room)).closed(), Close.NOT_FOUND)
        self.assertEqual(len(self.rooms), 0)

    async def test_a_room_closes_when_its_host_stays_away(self):
        with patch.object(game_rooms, "HOST_AWAY_SECONDS", 0.3):
            room = await self.open_room()
            phone = await self.join(room)
            self.assertEqual(await phone.closed(), Close.ENDED)
            # A host that's connected keeps it open.
            room = await self.open_room()
            await (await self.host(room)).next()
            await asyncio.sleep(0.5)
            self.assertEqual(len(self.rooms), 1)

    async def test_the_code_only_joins(self):
        room, host, phone = await self.table()
        self.assertRegex(room["code"], r"^[0-9]{12}$")  # the app types it on a number keyboard
        typed = " " + ":".join(room["code"][i:i + 2] for i in range(0, 12, 2)) + " "
        self.assertEqual((await (await self.join({"code": typed}, "phone-3")).next())["type"], "welcome")
        self.assertEqual(await (await self.host({"hostKey": room["code"]})).closed(), Close.NOT_FOUND)
        for type_ in ("game", "setup", "end"):
            pretender = await self.join(room, "phone-4")
            await pretender.next()
            await pretender.send(type_, data={"life": 999})
            self.assertEqual(await pretender.closed(), Close.BAD_MESSAGE, type_)
        await host.send("game", data={"life": 40})
        self.assertEqual(await phone.next(), {"type": "game", "data": {"life": 40}})

    @staticmethod
    def wrong(code: str) -> dict:
        """For the same room, but not its code."""
        return {"code": code[:-1] + str((int(code[-1]) + 1) % 10)}

    async def test_wrong_codes_lock_the_room_until_its_host_makes_a_new_code(self):
        room, host, phone = await self.table()
        other = await self.open_room()
        old = room["code"]
        for n in range(4):
            self.assertEqual(await (await self.join(self.wrong(old), f"guess-{n}")).closed(), Close.NOT_FOUND)
        self.assertEqual(await (await self.join(self.wrong(old), "guess-4")).closed(), Close.CODE_LOCKED)
        self.assertEqual(await host.next(), {"type": "locked"})
        # Even the right one, or it could still be guessed.
        self.assertEqual(await (await self.join(room, "phone-3")).closed(), Close.CODE_LOCKED)
        self.assertEqual((await (await self.join(other, "phone-3")).next())["type"], "welcome")

        # The phone that had joined plays on, and gets back in.
        await phone.send("action", data={"n": 1})
        self.assertEqual((await host.next())["type"], "action")
        phone = await self.join(room)
        await phone.next()
        self.assertEqual(await host.next(), {"type": "joined", "device": "phone-2"})
        # The host coming back hears that it's locked.
        host = await self.host(room)
        self.assertTrue((await host.next())["locked"])
        self.assertEqual(await phone.next(), {"type": "host", "connected": True})

        await host.send("newCode")
        new = await host.next()
        self.assertEqual(new["type"], "code")
        self.assertRegex(new["code"], r"^[0-9]{12}$")
        self.assertNotEqual(new["code"], old)
        self.assertEqual(await (await self.join(room, "phone-3")).closed(), Close.NOT_FOUND)
        self.assertEqual((await (await self.join(new, "phone-3")).next())["type"], "welcome")
        self.assertEqual(await host.next(), {"type": "joined", "device": "phone-3"})
        # With the code it joined with.
        await phone.socket.close()
        self.assertEqual(await host.next(), {"type": "left", "device": "phone-2"})
        self.assertEqual((await (await self.join(room)).next())["type"], "welcome")

    async def test_handing_over_makes_another_phone_the_host(self):
        room, host, phone = await self.table()
        for n in range(5):  # locked, which must not keep the old host out
            await (await self.join(self.wrong(room["code"]), f"guess-{n}")).closed()
        self.assertEqual(await host.next(), {"type": "locked"})
        await host.send("game", data={"turnNumber": 4})
        await phone.next()

        await host.send("handOver", device="phone-2", **{"from": "phone-1"}, data={"turns": [1, 2]})
        offer = await phone.next()
        self.assertEqual((offer["type"], offer["data"]), ("handOver", {"turns": [1, 2]}))
        self.assertNotEqual(offer["hostKey"], room["hostKey"])
        new_host = await self.host(offer)
        self.assertEqual((await new_host.next())["devices"], ["phone-2"])
        self.assertEqual(await host.closed(), Close.REPLACED)

        # The old one's key is no good any more, even after its app was killed. It's one of the others.
        self.assertEqual(await (await self.host(room)).closed(), Close.REPLACED)
        old = await self.join(room, "phone-1")
        self.assertEqual([(await old.next())["type"] for _ in range(2)], ["welcome", "game"])
        self.assertEqual(await new_host.next(), {"type": "joined", "device": "phone-1"})
        # And it can be handed back.
        await new_host.send("handOver", device="phone-1", **{"from": "phone-2"}, data={})
        back = await self.host(await old.next())
        self.assertEqual((await back.next())["type"], "welcome")
        self.assertEqual(await new_host.closed(), Close.REPLACED)

    async def test_a_hand_over_that_came_to_nothing_leaves_the_host_alone(self):
        room, host, phone = await self.table()

        async def offer():
            await host.send("handOver", device="phone-2", **{"from": "phone-1"}, data={})
            return await phone.next()

        late = await offer()
        await host.send("cancelHandOver", device="phone-2")
        self.assertEqual(await phone.next(), {"type": "cancelHandOver"})
        self.assertEqual(await (await self.host(late)).closed(), Close.NOT_FOUND)
        # The host losing its connection calls it off too: it comes back as the host.
        late = await offer()
        host = await self.host(room)
        self.assertEqual((await host.next())["type"], "welcome")
        self.assertEqual(await phone.next(), {"type": "host", "connected": True})
        self.assertEqual(await (await self.host(late)).closed(), Close.NOT_FOUND)
        # To a phone that isn't there.
        await host.send("handOver", device="phone-9", **{"from": "phone-1"}, data={})
        await phone.send("action", data={"n": 1})
        self.assertEqual((await host.next())["type"], "action")
        # Only the host can, and it has to say who it is.
        await phone.send("handOver", device="phone-2", **{"from": "phone-2"}, data={})
        self.assertEqual(await phone.closed(), Close.BAD_MESSAGE)
        await host.send("handOver", device="phone-2", data={})
        self.assertEqual(await host.closed(), Close.BAD_MESSAGE)

    async def test_a_room_forgets_the_oldest_of_many_devices(self):
        room = self.rooms.create(1)
        with patch.object(game_rooms, "MAX_KNOWN_DEVICES", 2):
            for device in ("a", "b", "c"):
                room.connect_device(device, Connection())
        self.assertEqual([room.refusal("x", d) for d in ("a", "b", "c")], [Close.NOT_FOUND, None, None])
        room.close()

    async def test_what_is_refused_at_the_door(self):
        room = await self.open_room()
        hello = {"type": "hello", "version": 1, "code": room["code"], "device": "a"}
        for message, code in [
            (hello | {"code": "x"}, Close.NOT_FOUND),
            (hello | {"version": 2}, Close.OLD_VERSION),
            (hello | {"type": "action"}, Close.BAD_MESSAGE),
            (hello | {"device": ""}, Close.BAD_MESSAGE),
            (hello | {"device": "x" * 65}, Close.BAD_MESSAGE),
            (hello | {"device": None}, Close.BAD_MESSAGE),
            ([], Close.BAD_MESSAGE),
        ]:
            with self.subTest(message=message):
                phone = await self.dial()
                await phone.socket.send(json.dumps(message))
                self.assertEqual(await phone.closed(), code)
        for raw in ("not json", b"\x00", "[" * 5000, '{"type": "hello", "version": NaN}'):
            phone = await self.dial()
            await phone.socket.send(raw)
            self.assertEqual(await phone.closed(), Close.BAD_MESSAGE)
        with patch.object(shared_games, "HELLO_SECONDS", 0.1):
            self.assertEqual(await (await self.dial()).closed(), Close.HELLO_TIMEOUT)

    async def test_a_full_room_and_a_flood(self):
        room, host, phone = await self.table()
        with patch.object(game_rooms, "MAX_DEVICES", 1):
            self.assertEqual(await (await self.join(room, "phone-3")).closed(), Close.ROOM_FULL)
        with patch.object(shared_games, "MESSAGES_PER_SECOND", 0), patch.object(shared_games, "MESSAGE_BURST", 5):
            flood = await self.join(room, "phone-2")
            for n in range(6):
                await flood.send("action", data={"n": n})
            self.assertEqual(await flood.closed(), Close.TOO_MANY)
        await host.send("game", data={})  # the host is unharmed
        self.assertEqual((await host.next())["type"], "joined")

    async def test_only_so_many_rooms(self):
        with patch.object(game_rooms, "MAX_ROOMS_PER_USER", 1):
            await self.open_room()
            with self.assertRaises(urllib.error.HTTPError) as refused:
                await self.open_room()
            self.assertEqual(refused.exception.code, 503)
            refused.exception.close()

    async def test_opening_a_room_takes_an_account(self):
        self.app.dependency_overrides.clear()
        with self.assertRaises(urllib.error.HTTPError) as refused:
            await self.open_room()
        self.assertEqual(refused.exception.code, 401)
        refused.exception.close()


class SlowPhoneTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_newest_game_waits(self):
        connection = Connection()
        connection.send("setup", data={})
        for turn in range(game_rooms.MAX_UNSENT * 2):
            connection.send("game", data={"turn": turn})
        connection.close(Close.ENDED)
        sent = [json.loads(text) async for text in connection.outgoing()]
        self.assertEqual([m["type"] for m in sent], ["setup", "game"])
        self.assertEqual(sent[-1]["data"], {"turn": game_rooms.MAX_UNSENT * 2 - 1})

    async def test_falling_too_far_behind_closes_it(self):
        connection = Connection()
        for n in range(game_rooms.MAX_UNSENT + 1):
            connection.send("action", n=n)
        self.assertEqual(connection.close_code, Close.TOO_SLOW)
        self.assertEqual([m async for m in connection.outgoing()], [])


if __name__ == "__main__":
    unittest.main()
