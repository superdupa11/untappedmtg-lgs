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
from collections import deque
from enum import IntEnum

from API.handlers.logs import Logging

logger = Logging()

# Join codes are typed in when a QR code can't be scanned, so they leave out I, L, O and U.
CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 8
_MISREAD = str.maketrans({"O": "0", "I": "1", "L": "1", "-": None, " ": None})

MAX_ROOMS = 200
# A store may sign every tablet in to one account.
MAX_ROOMS_PER_USER = 20
MAX_DEVICES = 8
# How long a room waits for its host to connect, or come back, before it closes.
HOST_AWAY_SECONDS = 30 * 60
# Messages a device can fall behind by before it's cut off. It catches up when it reconnects.
MAX_UNSENT = 500


class Close(IntEnum):
    """Why a connection was closed. The app shows its own words for each."""
    BAD_MESSAGE = 4400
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
    def __init__(self, code: str, user_id: int, on_close):
        self.code = code
        self.host_key = secrets.token_urlsafe(32)
        self.user_id = user_id
        self.host: Connection | None = None
        self.devices: dict[str, Connection] = {}
        self.setup: dict | None = None
        self.game: dict | None = None
        self._on_close = on_close
        self._expiry: asyncio.TimerHandle | None = None
        self._wait_for_host()

    def _wait_for_host(self):
        self._expiry = asyncio.get_running_loop().call_later(HOST_AWAY_SECONDS, self.close)

    def _tell_devices(self, type_: str, **fields):
        for connection in self.devices.values():
            connection.send(type_, **fields)

    def connect_host(self, connection: Connection):
        if self.host is not None:
            self.host.close(Close.REPLACED)
        self._expiry.cancel()
        self.host = connection
        connection.send("welcome", devices=list(self.devices))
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
        connection.send("welcome", host=self.host is not None)
        if self.setup is not None:
            connection.send("setup", data=self.setup)
        if self.game is not None:
            connection.send("game", data=self.game)
        if self.host is not None:
            self.host.send("joined", device=device)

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

    def from_host(self, type_: str, data: dict | None):
        if type_ == "end":
            self.close()
            return
        # Kept for devices that join or come back later.
        if type_ == "setup":
            self.setup = data
        else:
            self.game = data
        self._tell_devices(type_, data=data)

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
        self._by_code: dict[str, Room] = {}
        self._by_host_key: dict[str, Room] = {}

    def __len__(self):
        return len(self._by_code)

    def create(self, user_id: int) -> Room:
        mine = sum(room.user_id == user_id for room in self._by_code.values())
        if len(self._by_code) >= MAX_ROOMS or mine >= MAX_ROOMS_PER_USER:
            raise RoomLimit()
        code = self._new_code()
        while code in self._by_code:
            code = self._new_code()
        room = Room(code, user_id, self._forget)
        self._by_code[code] = self._by_host_key[room.host_key] = room
        logger.info(f"Shared game opened by UserID={user_id} ({len(self._by_code)} open)")
        return room

    @staticmethod
    def _new_code() -> str:
        return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))

    def _forget(self, room: Room):
        if self._by_code.pop(room.code, None) is not None:
            del self._by_host_key[room.host_key]
            logger.info(f"Shared game closed ({len(self._by_code)} open)")

    def by_code(self, code: str) -> Room | None:
        return self._by_code.get(code.upper().translate(_MISREAD))

    def by_host_key(self, host_key: str) -> Room | None:
        return self._by_host_key.get(host_key)


rooms = Rooms()
