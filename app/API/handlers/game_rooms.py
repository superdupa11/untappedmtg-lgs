"""Rooms for games shared across several phones or tablets (Upkeep Tududi 510, 520).

One device, the host, runs the game. The others send it what was tapped, and it sends back the game.
A room only passes those messages on: the server doesn't read them, and turns and results still
reach it through the usual API calls, which only the host makes.

Rooms live in memory, so they need the single server process the app runs as, and a restart ends
them. The messages themselves are described in API/routers/shared_games.py.
"""
import asyncio
import json
import secrets
import string
from collections import deque
from enum import IntEnum

from API.handlers.logs import Logging

logger = Logging()

# A join code is digits, typed in pairs on a number keyboard when a QR code can't be scanned. The
# first ones are the room's number, which it keeps. The rest have to be guessed, and a few wrong
# guesses lock the room to anyone new until its host asks for a new code.
NUMBER_DIGITS = 4
SECRET_DIGITS = 8
MAX_WRONG_CODES = 5
_SEPARATORS = str.maketrans("", "", ":- ")

MAX_ROOMS = 200
# A store may sign every tablet in to one account.
MAX_ROOMS_PER_USER = 20
MAX_DEVICES = 8
# Devices a room lets back in without its latest code.
MAX_KNOWN_DEVICES = 100
# How long a room waits for its host to connect, or come back, before it closes.
HOST_AWAY_SECONDS = 30 * 60
# Messages a device can fall behind by before it's cut off. It catches up when it reconnects.
MAX_UNSENT = 500


class Close(IntEnum):
    """Why a connection was closed. The app shows its own words for each."""
    BAD_MESSAGE = 4400
    CODE_LOCKED = 4401  # too many wrong codes: the host has to make a new one
    NOT_FOUND = 4404  # wrong code, or the game is over
    HELLO_TIMEOUT = 4408
    REPLACED = 4409  # the same device connected again
    ENDED = 4410
    TOO_SLOW = 4413
    ROOM_FULL = 4423
    OLD_VERSION = 4426
    TOO_MANY = 4429


class RoomLimit(Exception):
    """No room for another room."""


def _digits(count: int) -> str:
    return "".join(secrets.choice(string.digits) for _ in range(count))


class Connection:
    """What's waiting to go out to one device. Sending only queues, so a slow phone never holds up
    the others."""

    def __init__(self):
        self._unsent: deque[tuple[str, str]] = deque()
        self._wake = asyncio.Event()
        self.close_code: Close | None = None

    def send(self, type_: str, **fields):
        if self.close_code is not None:
            return
        if type_ == "game":
            # Each one is the whole game, so only the newest matters.
            self._unsent = deque(m for m in self._unsent if m[0] != "game")
        if len(self._unsent) >= MAX_UNSENT:
            self._unsent.clear()
            self.close(Close.TOO_SLOW)
            return
        self._unsent.append((type_, json.dumps({"type": type_, **fields}, separators=(",", ":"))))
        self._wake.set()

    def close(self, code: Close):
        """Closes once what's queued has gone out. Only the first reason counts."""
        if self.close_code is None:
            self.close_code = code
            self._wake.set()

    async def outgoing(self):
        """Each message to send, until the connection is to be closed."""
        while True:
            while self._unsent:
                yield self._unsent.popleft()[1]
            if self.close_code is not None:
                return
            self._wake.clear()
            await self._wake.wait()


class Room:
    def __init__(self, number: str, user_id: int, on_close):
        self.number = number
        self.renew_code()
        self.host_key = self._new_key()
        self._next_key: str | None = None  # of the device the host is handing over to
        self._past_keys: set[str] = set()
        self.user_id = user_id
        self.host: Connection | None = None
        self.devices: dict[str, Connection] = {}
        self._known: dict[str, None] = {}  # every device that has joined, oldest first
        self.setup: dict | None = None
        self.game: dict | None = None
        self._on_close = on_close
        self._expiry: asyncio.TimerHandle | None = None
        self._wait_for_host()

    def _new_key(self) -> str:
        return f"{self.number}.{secrets.token_urlsafe(32)}"

    def _wait_for_host(self):
        self._expiry = asyncio.get_running_loop().call_later(HOST_AWAY_SECONDS, self.close)

    def _tell_devices(self, type_: str, **fields):
        for connection in self.devices.values():
            connection.send(type_, **fields)

    def renew_code(self):
        """Lets new devices in again. The ones that have joined don't need the new code."""
        self.code = self.number + _digits(SECRET_DIGITS)
        self._wrong_codes = 0

    @property
    def locked(self) -> bool:
        return self._wrong_codes >= MAX_WRONG_CODES

    def refusal(self, code: str, device: str) -> Close | None:
        """Why [device] can't join with [code], or None when it can. Counts the wrong ones."""
        # Its ID is as hard to guess as a key, and only this room's devices have seen it.
        if device in self._known:
            return None
        if not self.locked:
            if code.translate(_SEPARATORS) == self.code:
                return None
            self._wrong_codes += 1
            if self.locked and self.host is not None:
                self.host.send("locked")
        return Close.CODE_LOCKED if self.locked else Close.NOT_FOUND

    def host_refusal(self, host_key: str) -> Close | None:
        """Why [host_key] doesn't make a connection the host, or None when it does. Exactly one device
        can be: the first use of a handed over key ends the one before it."""
        if host_key == self._next_key:
            self._past_keys.add(self.host_key)
            self.host_key, self._next_key = host_key, None
        if host_key == self.host_key:
            return None
        return Close.REPLACED if host_key in self._past_keys else Close.NOT_FOUND

    def connect_host(self, connection: Connection):
        # One that lost its connection while handing over carries on.
        self._next_key = None
        if self.host is not None:
            self.host.close(Close.REPLACED)
        self._expiry.cancel()
        self.host = connection
        connection.send("welcome", devices=list(self.devices), code=self.code, locked=self.locked)
        self._tell_devices("host", connected=True)

    def connect_device(self, device: str, connection: Connection):
        """A device keeps its ID when it reconnects, so the host can give it its seats back."""
        old = self.devices.get(device)
        if old is None and len(self.devices) >= MAX_DEVICES:
            connection.close(Close.ROOM_FULL)
            return
        if old is not None:
            old.close(Close.REPLACED)
        self.devices[device] = connection
        self._remember(device)
        connection.send("welcome", host=self.host is not None)
        if self.setup is not None:
            connection.send("setup", data=self.setup)
        if self.game is not None:
            connection.send("game", data=self.game)
        if self.host is not None:
            self.host.send("joined", device=device)

    def _remember(self, device: str):
        self._known[device] = None
        if len(self._known) > MAX_KNOWN_DEVICES:
            del self._known[next(iter(self._known))]

    def disconnect(self, connection: Connection, device: str | None):
        """[device] is None for the host. Does nothing for a connection that was already replaced."""
        if device is None:
            if self.host is connection:
                self.host = None
                self._tell_devices("host", connected=False)
                self._wait_for_host()
        elif self.devices.get(device) is connection:
            del self.devices[device]
            if self.host is not None:
                self.host.send("left", device=device)

    def from_host(self, message: dict):
        match message["type"]:
            case "end":
                self.close()
            case "newCode":
                self.renew_code()
                self.host.send("code", code=self.code)
            case "handOver":
                if (connection := self.devices.get(message["device"])) is not None:
                    self._next_key = self._new_key()
                    self._remember(message["from"])
                    connection.send("handOver", hostKey=self._next_key, data=message["data"])
            case "cancelHandOver":
                self._next_key = None
                if (connection := self.devices.get(message["device"])) is not None:
                    connection.send("cancelHandOver")
            case "setup" | "game" as type_:
                # Kept for devices that join or come back later.
                setattr(self, type_, message["data"])
                self._tell_devices(type_, data=message["data"])

    def from_device(self, device: str, data: dict):
        """Dropped while the host is away. The app sends it again until the game shows it."""
        if self.host is not None:
            self.host.send("action", device=device, data=data)

    def close(self):
        self._expiry.cancel()
        for connection in (self.host, *self.devices.values()):
            if connection is not None:
                connection.close(Close.ENDED)
        self.host = None
        self.devices = {}
        self._on_close(self)


class Rooms:
    def __init__(self):
        self._by_number: dict[str, Room] = {}

    def __len__(self):
        return len(self._by_number)

    def create(self, user_id: int) -> Room:
        mine = sum(room.user_id == user_id for room in self._by_number.values())
        if len(self._by_number) >= MAX_ROOMS or mine >= MAX_ROOMS_PER_USER:
            raise RoomLimit()
        number = _digits(NUMBER_DIGITS)
        while number in self._by_number:
            number = _digits(NUMBER_DIGITS)
        room = Room(number, user_id, self._forget)
        self._by_number[number] = room
        logger.info(f"Shared game opened by UserID={user_id} ({len(self._by_number)} open)")
        return room

    def _forget(self, room: Room):
        if self._by_number.pop(room.number, None) is not None:
            logger.info(f"Shared game closed ({len(self._by_number)} open)")

    def by_code(self, code: str) -> Room | None:
        """The room a join code or host key is for. It may still refuse it."""
        return self._by_number.get(code.translate(_SEPARATORS)[:NUMBER_DIGITS])


rooms = Rooms()
