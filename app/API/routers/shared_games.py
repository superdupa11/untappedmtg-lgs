"""One game shared across several phones or tablets (Upkeep Tududi 510, 520). See game_rooms.py for how
a room works.

The host, signed in, opens a room with POST /api/shared-games and shows its code as a QR code. Every
device then connects to the WebSocket /api/shared-games/socket. Joining takes only the code, so a
phone needs no account. Codes and keys go in the first message, never the URL, which proxies log.

Messages are JSON objects with a "type". "data" is the app's own and isn't read here.

    First, within 10 seconds:
      host     {"type": "hello", "version": 1, "hostKey": "..."}
      others   {"type": "hello", "version": 1, "code": "...", "device": "<an ID it keeps>"}
    To the host:
      {"type": "welcome", "devices": ["..."], "code": "...", "locked": false}  who's already here
      {"type": "joined" | "left", "device": "..."}  joined comes again if it reconnects
      {"type": "action", "device": "...", "data": {}}
      {"type": "locked"}                           too many wrong codes: nobody new can join
      {"type": "code", "code": "..."}              the new one it asked for, which unlocks it
      Another device's host key closes it with REPLACED: that one is the host now. It can join as
      one of the others, without the code.
    To the others:
      {"type": "welcome", "host": true}            whether the host is connected
      {"type": "host", "connected": false}         it left, or came back
      {"type": "setup" | "game", "data": {}}       the latest of each also comes after welcome
      {"type": "handOver", "hostKey": "...", "data": {}}  the first hello with this key makes that
                                                   connection the host, until the host cancels it
      {"type": "cancelHandOver"}
    From the host:
      {"type": "setup", "data": {}}                what stays the same all game
      {"type": "game", "data": {}}                 the whole game, after every change
      {"type": "newCode"}                          the devices that have joined stay
      {"type": "handOver", "device": "...", "from": "<its own ID>", "data": {}}
      {"type": "cancelHandOver", "device": "..."}
      {"type": "end"}                              closes the room for everyone
    From the others:
      {"type": "action", "data": {}}

A connection closed by the server has one of game_rooms.Close's codes.
"""
import asyncio
import json
import time

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect

from API.classes.c_auth import User, get_current_active_user
from API.handlers.game_rooms import Close, Connection, Room, RoomLimit, rooms
from API.handlers.logs import Logging

logger = Logging()

router = APIRouter(prefix="/api/shared-games", tags=["Shared Games"])

PROTOCOL_VERSION = 1
HELLO_SECONDS = 10
MAX_DEVICE_ID = 64
# A tap is well under 1 KB. The host's game and setup may be up to main.py's ws_max_size.
MAX_ACTION_SIZE = 8 * 1024
# Holding + on a phone sends about 14 a second.
MESSAGES_PER_SECOND = 100
MESSAGE_BURST = 200


# What each may send once it's connected, and the fields that has to have.
_HOST_MESSAGES = {
    "setup": {"data": dict},
    "game": {"data": dict},
    "newCode": {},
    "handOver": {"device": str, "from": str, "data": dict},
    "cancelHandOver": {"device": str},
    "end": {},
}
_DEVICE_MESSAGES = {"action": {"data": dict}}


class Refused(Exception):
    def __init__(self, code: Close):
        self.code = code


@router.post("", status_code=201)
async def open_shared_game(current_user: User = Depends(get_current_active_user)):
    """Opens a room for a game this device runs. Anyone with the code can join; hostKey is for this
    device only."""
    try:
        room = rooms.create(current_user.id)
    except RoomLimit:
        raise HTTPException(503, "Too many shared games are open. Try again later.")
    return {"code": room.code, "hostKey": room.host_key, "version": PROTOCOL_VERSION}


@router.websocket("/socket")
async def shared_game_socket(socket: WebSocket):
    # Accepted before it's checked: a refused handshake reaches the app as a bare 403, without the
    # close code that says why.
    await socket.accept()
    try:
        room, device = await _hello(socket)
    except WebSocketDisconnect:
        return
    except Refused as refused:
        await _close(socket, refused.code)
        return

    connection = Connection()
    if device is None:
        room.connect_host(connection)
    else:
        room.connect_device(device, connection)
    sending = asyncio.create_task(_send_all(socket, connection))
    receiving = asyncio.create_task(_receive_all(socket, room, device, connection))
    try:
        # Receiving ends when the device leaves, sending when the server closes the connection.
        await asyncio.wait({sending, receiving}, return_when=asyncio.FIRST_COMPLETED)
        if connection.close_code is not None:
            # Let what's queued go out first, but not to a phone that stopped reading.
            await asyncio.wait({sending}, timeout=5)
            await _close(socket, connection.close_code)
    finally:
        room.disconnect(connection, device)
        for task in (sending, receiving):
            task.cancel()
        for error in await asyncio.gather(sending, receiving, return_exceptions=True):
            if isinstance(error, Exception):
                logger.error(f"Shared game connection failed: {error!r}")


async def _hello(socket: WebSocket) -> tuple[Room, str | None]:
    """The room a new connection is for, and its device ID, which is None for the host."""
    try:
        async with asyncio.timeout(HELLO_SECONDS):
            hello = _parsed(await _text(socket), MAX_ACTION_SIZE)
    except TimeoutError:
        raise Refused(Close.HELLO_TIMEOUT)
    if hello["type"] != "hello":
        raise Refused(Close.BAD_MESSAGE)
    if hello.get("version") != PROTOCOL_VERSION:
        raise Refused(Close.OLD_VERSION)

    host_key, code, device = hello.get("hostKey"), hello.get("code"), hello.get("device")
    if isinstance(host_key, str):
        room, device = rooms.by_code(host_key), None
    elif isinstance(code, str) and isinstance(device, str) and 0 < len(device) <= MAX_DEVICE_ID:
        room = rooms.by_code(code)
    else:
        raise Refused(Close.BAD_MESSAGE)
    if room is None:
        raise Refused(Close.NOT_FOUND)
    refusal = room.host_refusal(host_key) if device is None else room.refusal(code, device)
    if refusal is not None:
        raise Refused(refusal)
    return room, device


async def _text(socket: WebSocket) -> str:
    message = await socket.receive()
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", 1006))
    text = message.get("text")
    if text is None:  # binary
        raise Refused(Close.BAD_MESSAGE)
    return text


def _not_json(constant: str):
    raise ValueError(constant)


def _parsed(text: str, max_size: int | None = None) -> dict:
    if max_size is not None and len(text) > max_size:
        raise Refused(Close.BAD_MESSAGE)
    try:
        # Python reads NaN and Infinity, but they aren't JSON, and the app can't.
        message = json.loads(text, parse_constant=_not_json)
    except (ValueError, RecursionError):
        raise Refused(Close.BAD_MESSAGE)
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise Refused(Close.BAD_MESSAGE)
    return message


async def _receive_all(socket: WebSocket, room: Room, device: str | None, connection: Connection):
    allowed, last = float(MESSAGE_BURST), time.monotonic()
    try:
        while connection.close_code is None:
            text = await _text(socket)
            now = time.monotonic()
            allowed = min(MESSAGE_BURST, allowed + (now - last) * MESSAGES_PER_SECOND) - 1
            last = now
            if allowed < 0:
                raise Refused(Close.TOO_MANY)
            if connection.close_code is not None:  # replaced or ended while this was on its way
                return
            message = _parsed(text, None if device is None else MAX_ACTION_SIZE)
            fields = (_HOST_MESSAGES if device is None else _DEVICE_MESSAGES).get(message["type"])
            if fields is None or any(not isinstance(message.get(name), t) for name, t in fields.items()):
                raise Refused(Close.BAD_MESSAGE)
            if device is None:
                room.from_host(message)
            else:
                room.from_device(device, message["data"])
    except WebSocketDisconnect:
        return
    except Refused as refused:
        connection.close(refused.code)


async def _send_all(socket: WebSocket, connection: Connection):
    try:
        async for text in connection.outgoing():
            await socket.send_text(text)
    except (WebSocketDisconnect, RuntimeError):  # it left while this was being sent
        return


async def _close(socket: WebSocket, code: Close):
    try:
        await socket.close(code)
    except (WebSocketDisconnect, RuntimeError):
        pass
