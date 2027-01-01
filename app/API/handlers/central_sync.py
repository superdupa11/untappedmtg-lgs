import asyncio
import configparser
import json
import re
import os
import sys
import time
from datetime import datetime, timezone
from urllib.parse import quote

import requests

import API.handlers.config as cf
import API.handlers.sql_handler as sql
import API.handlers.repo.decks as decks_repo
import API.handlers.repo.players as players_repo
from API.classes.c_deck import Deck
from API.handlers.central_signing import get_public_key_pem
from API.handlers.colors import color_identity_code
from API.handlers.logs import Logging
from API.routers.decks import save_commander_image


logger = Logging()

WATERMARK_DIR = str(cf.APP_FILES_DIR / "CentralSync")
WATERMARK_FILE = f"{WATERMARK_DIR}/last_sync.json"
GAMES_BATCH_SIZE = 50
GAMES_MAX_BATCHES_PER_RUN = 10
RETRY_BACKOFF_SECONDS = 5
EPOCH = "1900-01-01T00:00:00"
# Stamped on rows changed by a player's edit made on Central.
EDIT_UPDATOR = "MTG-Central"
# The cron checks every 15 minutes, and each run stamps _last_run a moment after its tick. How long
# that takes varies, so the next tick can land a fraction of a second short of the interval. Without
# this slack that tick reads "not due" and a 15-minute setting syncs every 30 minutes.
SCHEDULE_SLACK_MINUTES = 1


class CentralRegistrationError(Exception):
    """Raised when a registration-related call (register or update) is rejected by Central; carries
    its HTTP status through to the API layer."""
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def _error_detail(response: requests.Response) -> str:
    try:
        body = response.json()
        return body.get("detail") or body.get("message") or response.text
    except ValueError:
        return response.text


def _sql_iso(dt) -> str:
    """To the millisecond, the precision of the schema's timestamp(3) columns, so a watermark
    compares equal to the row it came from."""
    return dt.isoformat(timespec="milliseconds")


_WATERMARK = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d{1,7})?")


def _watermark(value: str) -> str:
    """Central's watermark, checked before it goes into a query as a literal. Central sends
    back the same naive store-local text it was sent."""
    value = str(value)
    if not _WATERMARK.fullmatch(value):
        raise ValueError(f"Central-Sync: unexpected watermark {value!r}")
    return value


def _settings() -> dict:
    return cf.load_config("Central-Sync")


def _read_watermarks() -> dict:
    if not os.path.exists(WATERMARK_FILE):
        return {}
    with open(WATERMARK_FILE, "r") as f:
        return json.load(f)


def _write_watermark(key: str, value: str) -> None:
    os.makedirs(WATERMARK_DIR, exist_ok=True)
    watermarks = _read_watermarks()
    watermarks[key] = value
    # Written whole and then swapped in, so the other process (the cron run and the web server's
    # Sync now both write here) never reads a half-written file.
    temp = f"{WATERMARK_FILE}.{os.getpid()}.tmp"
    with open(temp, "w") as f:
        json.dump(watermarks, f)
    os.replace(temp, WATERMARK_FILE)


def _mark_pending_approval(value: bool) -> None:
    _write_watermark("_pending_approval", value)


def central_sync_on() -> bool:
    """This store syncs with Central: turned on, registered and holding an API key."""
    try:
        settings = _settings()
    except Exception:
        return False
    return bool(settings.get("enabled") and settings.get("api_key") and settings.get("lgs_id"))


def is_due_for_scheduled_sync() -> bool:
    settings = _settings()
    if not settings.get("enabled") or not settings.get("api_key"):
        return False
    frequency_minutes = settings.get("sync_frequency_minutes", 15)
    last_run = _read_watermarks().get("_last_run")
    if last_run is None:
        return True
    elapsed_minutes = (datetime.now() - datetime.fromisoformat(last_run)).total_seconds() / 60
    if elapsed_minutes < 0:
        # The stamp is in the future: the clock went back since (the fall DST change, or the
        # container's move from UTC to the store's zone). Waiting for the clock to catch up would
        # leave the store unsynced for up to six hours.
        return True
    return elapsed_minutes >= frequency_minutes - SCHEDULE_SLACK_MINUTES


def _write_rotated_key(new_key: str) -> None:
    config = configparser.ConfigParser(interpolation=None)
    config.read(cf.CONFIG_PATH)
    if "Central-Sync" not in config:
        config["Central-Sync"] = {}
    config["Central-Sync"]["api_key"] = json.dumps(new_key)
    cf.save_config(config)
    logger.info("Central-Sync: picked up rotated API key from X-Rotated-Api-Key")


def _auth_headers(settings: dict) -> dict:
    return {"Authorization": f"Bearer {settings['api_key']}", "X-LGS-Id": settings["lgs_id"]}


def _track_approval_state(response: requests.Response) -> None:
    """A 401 on a sync call is Central telling us this LGS is still Pending approval; a 2xx means
    it's been approved. Other error codes (5xx, etc.) are unrelated to approval state and are left
    alone so a transient failure can't be mistaken for approval."""
    if response.status_code == 401:
        _mark_pending_approval(True)
    elif response.status_code < 300:
        _mark_pending_approval(False)


async def _post(path: str, payload: dict, timeout: int = 30, retry: bool = True) -> requests.Response:
    settings = _settings()
    url = settings["central_url"].rstrip("/") + path
    headers = _auth_headers(settings)
    response = await asyncio.to_thread(requests.post, url, json=payload, headers=headers, timeout=timeout)
    if retry and response.status_code >= 500:
        logger.error(f"Central-Sync: POST {path} returned {response.status_code}; backing off {RETRY_BACKOFF_SECONDS}s and retrying once")
        await asyncio.sleep(RETRY_BACKOFF_SECONDS)
        response = await asyncio.to_thread(requests.post, url, json=payload, headers=headers, timeout=timeout)
    rotated_key = response.headers.get("X-Rotated-Api-Key")
    if rotated_key:
        _write_rotated_key(rotated_key)
    _track_approval_state(response)
    return response


async def _get(path: str, timeout: int = 30, retry: bool = True) -> requests.Response:
    settings = _settings()
    url = settings["central_url"].rstrip("/") + path
    headers = _auth_headers(settings)
    response = await asyncio.to_thread(requests.get, url, headers=headers, timeout=timeout)
    if retry and response.status_code >= 500:
        logger.error(f"Central-Sync: GET {path} returned {response.status_code}; backing off {RETRY_BACKOFF_SECONDS}s and retrying once")
        await asyncio.sleep(RETRY_BACKOFF_SECONDS)
        response = await asyncio.to_thread(requests.get, url, headers=headers, timeout=timeout)
    rotated_key = response.headers.get("X-Rotated-Api-Key")
    if rotated_key:
        _write_rotated_key(rotated_key)
    _track_approval_state(response)
    return response


async def _patch(path: str, payload: dict, timeout: int = 30, retry: bool = True) -> requests.Response:
    settings = _settings()
    url = settings["central_url"].rstrip("/") + path
    headers = _auth_headers(settings)
    response = await asyncio.to_thread(requests.patch, url, json=payload, headers=headers, timeout=timeout)
    if retry and response.status_code >= 500:
        logger.error(f"Central-Sync: PATCH {path} returned {response.status_code}; backing off {RETRY_BACKOFF_SECONDS}s and retrying once")
        await asyncio.sleep(RETRY_BACKOFF_SECONDS)
        response = await asyncio.to_thread(requests.patch, url, json=payload, headers=headers, timeout=timeout)
    rotated_key = response.headers.get("X-Rotated-Api-Key")
    if rotated_key:
        _write_rotated_key(rotated_key)
    _track_approval_state(response)
    return response


# ── Registration ──────────────────────────────────────────────────────

async def register_with_central(instance_name: str, contact_email: str) -> dict:
    if not contact_email:
        raise CentralRegistrationError(422, "contactEmail is required")
    settings = _settings()
    url = settings["central_url"].rstrip("/") + "/register"
    payload = {
        "instanceName": instance_name,
        "signingPublicKeyPem": get_public_key_pem(),
        "contactEmail": contact_email,
    }
    response = await asyncio.to_thread(requests.post, url, json=payload, timeout=30)
    if response.status_code != 201:
        detail = _error_detail(response)
        logger.error(f"Central-Sync: registration failed ({response.status_code}): {detail}")
        raise CentralRegistrationError(response.status_code, detail)
    body = response.json()

    config = configparser.ConfigParser(interpolation=None)
    config.read(cf.CONFIG_PATH)
    if "Central-Sync" not in config:
        config["Central-Sync"] = {}
    config["Central-Sync"]["lgs_id"] = json.dumps(body["lgsId"])
    config["Central-Sync"]["api_key"] = json.dumps(body["apiKey"])
    config["Central-Sync"]["instance_name"] = json.dumps(instance_name)
    config["Central-Sync"]["contact_email"] = json.dumps(contact_email)
    config["Central-Sync"].pop("bootstrap_token", None)
    cf.save_config(config)

    _mark_pending_approval(True)
    logger.info(f"Central-Sync: registered as LgsID={body['lgsId']} (status={body.get('status', 'pending')})")
    return body


async def update_central_registration(instance_name: str, contact_email: str, storefront_url: str = None) -> dict:
    """Pushes a changed Instance Name / Contact Email / StorefrontUrl to the already-registered
    Central record (PATCH /api/sync/instance) and only persists them locally once Central
    confirms — keeping the two in sync rather than letting a failed call leave this instance's
    local record stale."""
    settings = _settings()
    if not settings.get("lgs_id") or not settings.get("api_key"):
        raise CentralRegistrationError(409, "Not yet registered with Central")

    payload = {"instanceName": instance_name, "contactEmail": contact_email}
    if storefront_url:
        payload["storefrontUrl"] = storefront_url
    response = await _patch("/api/sync/instance", payload)
    if response.status_code >= 400:
        detail = _error_detail(response)
        logger.error(f"Central-Sync: updating instance record failed ({response.status_code}): {detail}")
        raise CentralRegistrationError(response.status_code, detail)
    body = response.json()

    config = configparser.ConfigParser(interpolation=None)
    config.read(cf.CONFIG_PATH)
    if "Central-Sync" not in config:
        config["Central-Sync"] = {}
    config["Central-Sync"]["instance_name"] = json.dumps(instance_name)
    config["Central-Sync"]["contact_email"] = json.dumps(contact_email)
    if storefront_url:
        config["Central-Sync"]["storefront_url"] = json.dumps(storefront_url)
    cf.save_config(config)

    logger.info("Central-Sync: updated instance record (InstanceName/ContactEmail/StorefrontUrl) with Central")
    return body


async def update_central_location(address: str = None, city: str = None, state: str = None,
                                    zip_code: str = None, country: str = None) -> dict:
    """Pushes this store's address to Central (PATCH /api/sync/instance/location), where it's
    geocoded once and cached for "stores near me" radius search. Mirrors
    update_central_registration()'s confirm-then-persist-locally shape, persisting to the
    Central-Sync config section so the admin UI can redisplay what's on file without a round trip."""
    settings = _settings()
    if not settings.get("lgs_id") or not settings.get("api_key"):
        raise CentralRegistrationError(409, "Not yet registered with Central")

    payload = {"address": address, "city": city, "state": state, "zip": zip_code, "country": country}
    response = await _patch("/api/sync/instance/location", payload)
    if response.status_code >= 400:
        detail = _error_detail(response)
        logger.error(f"Central-Sync: updating instance location failed ({response.status_code}): {detail}")
        raise CentralRegistrationError(response.status_code, detail)
    body = response.json()

    config = configparser.ConfigParser(interpolation=None)
    config.read(cf.CONFIG_PATH)
    if "Central-Sync" not in config:
        config["Central-Sync"] = {}
    for key, value in (("address", address), ("city", city), ("state", state), ("zip", zip_code), ("country", country)):
        if value:
            config["Central-Sync"][key] = json.dumps(value)
    cf.save_config(config)

    logger.info(f"Central-Sync: updated instance location with Central (geocoded={body.get('geocoded')})")
    return body


# ── Watermarks (sourced from Central, not stored locally) ────────────────
#
# Central reports the newest SourceUpdateDate it already has per entity for this LgsID — used
# as the delta-sync cursor instead of a local file so that clearing an instance's data on Central
# (see untappedmtg-central's admin "Clear Data" action) naturally resets the cursor too: with no
# rows left, Central reports null, this instance treats that as EPOCH, and the next sync pushes
# everything from scratch. A null/failed fetch is treated as "don't sync yet" rather than
# defaulting to EPOCH, so a transient Central outage can't be mistaken for "resync everything."

async def _fetch_central_watermarks() -> dict | None:
    response = await _get("/api/sync/watermarks")
    if response.status_code >= 400:
        logger.error(f"Central-Sync: fetching watermarks failed ({response.status_code}): {response.text}")
        return None
    raw = response.json()
    return {
        key: _sql_iso(datetime.fromisoformat(raw[key])) if raw.get(key) else EPOCH
        for key in ("players", "decks", "games", "tournaments")
    }


# ── Players / Decks (flat delta sync) ───────────────────────────────────

_PLAYER_HEADERS = ["playerUuid", "realName", "active", "elo", "createDate", "updateDate", "username", "email", "userUpdateDate",
                    "favoriteCardName", "favoriteCardScryfallId", "favoriteCardArtFocusX", "favoriteCardArtFocusY",
                    "favoriteCardFace", "favoriteColorIdentity", "optionalEmails"]
_PLAYER_FROM = """FROM Players p
            LEFT JOIN APIUsers u ON u.PlayerID = p.PlayerID
            LEFT JOIN ColorIdentities ci ON ci.IdentityID = p.FavoriteColorIdentityID"""
# Only an address its owner has proved (accounts.py). Central combines players with the same email into
# one public profile, so a typo or a made-up address could attach someone's games to a stranger.
_PLAYER_COLUMNS = """p.PlayerUUID, p.RealName, p.Active, p.ELO, p.CreateDate, p.UpdateDate, u.Username,
                   CASE WHEN u.EmailVerified THEN u.Email END AS Email, u.UpdateDate AS UserUpdateDate,
                   p.FavoriteCardName, p.FavoriteCardScryfallID, p.FavoriteCardArtFocusX, p.FavoriteCardArtFocusY,
                   p.FavoriteCardFace, ci.IdentityCode AS FavoriteColorIdentity, p.OptionalEmails"""


def _player_row_to_payload(r: dict) -> dict:
    # The updateDate sent to Central must cover every column the dirty WHERE clause tests, not
    # just p.UpdateDate — otherwise a player whose APIUsers row (email) changed more recently than
    # their Players row would never clear the dirty check once Central's reported watermark
    # becomes the sync cursor, and would resync every run.
    #
    # realName and username are sent as separate fields — realName is the player's actual real
    # name (player-editable, defaults to PlayerName at creation); username is their chosen handle
    # on this LGS's own tracker app (player-editable, tied to their registered Email), non-null
    # only once they've signed up. Central never shows realName publicly — only username (or a
    # UUID-derived pseudonym for unclaimed players) — so don't collapse these into one field here.
    return {
        "playerUuid": r["playerUuid"],
        "realName": r["realName"],
        "username": r["username"],
        "active": bool(r["active"]),
        "elo": r["elo"],
        "email": r["email"],
        "createDate": _sql_iso(r["createDate"]),
        "updateDate": _sql_iso(max(r["updateDate"], r["userUpdateDate"]) if r["userUpdateDate"] else r["updateDate"]),
        "favoriteCardName": r["favoriteCardName"],
        "favoriteCardScryfallId": r["favoriteCardScryfallId"],
        # DECIMAL(5,2) columns come back as decimal.Decimal, which the plain
        # stdlib json.dumps requests uses for this POST can't serialize - float() first.
        "favoriteCardArtFocusX": float(r["favoriteCardArtFocusX"]) if r["favoriteCardArtFocusX"] is not None else None,
        "favoriteCardArtFocusY": float(r["favoriteCardArtFocusY"]) if r["favoriteCardArtFocusY"] is not None else None,
        # 'front'/'back' for reversible cards whose faces have different art; NULL means front.
        "favoriteCardFace": r["favoriteCardFace"],
        # The player's favorite color identity as its code ('UG'); Central draws the player's
        # identity ring from it. NULL when none is picked.
        "favoriteColorIdentity": r["favoriteColorIdentity"],
        # The player's switch for this store's optional emails (none today). Central's unsubscribe
        # page shows it and queues changes back (_apply_player_edit).
        "optionalEmails": bool(r["optionalEmails"]),
    }


async def _sync_players(watermark: str) -> bool:
    watermark = _watermark(watermark)
    rows = await sql.select(
        f"""SELECT {_PLAYER_COLUMNS}
            {_PLAYER_FROM}
            WHERE p.PlayerUUID IS NOT NULL
              AND (p.CreateDate > '{watermark}' OR p.UpdateDate > '{watermark}' OR u.UpdateDate > '{watermark}')
            ORDER BY p.UpdateDate, p.PlayerID""",
        headers=_PLAYER_HEADERS,
    )
    if not rows:
        return True
    payload = {"players": [_player_row_to_payload(r) for r in rows]}
    response = await _post("/api/sync/players", payload)
    if response.status_code >= 400:
        logger.error(f"Central-Sync: players sync failed ({response.status_code}): {response.text}")
        return False
    logger.info(f"Central-Sync: synced {len(rows)} players")
    return True


_DECK_HEADERS = ["deckUuid", "ownerPlayerUuid", "name", "gameFormatCode", "colorIdentityCode",
                 "cmc", "active", "createDate", "updateDate", "archidektId",
                 "commanderImageUrl", "commanderImageScryfallId", "commanderArtist", "commanderSetCode",
                 "commander2Name", "commander2ImageUrl", "commander2ImageScryfallId",
                 "commander2Artist", "commander2SetCode", "description"]
_DECK_FROM = """FROM Decks d
            JOIN Players p ON p.PlayerID = d.OwnerID
            LEFT JOIN GameFormats gf ON gf.GameFormatID = d.GameFormatID
            LEFT JOIN ColorIdentities ci ON ci.IdentityID = d.ColorIdentityID"""
_DECK_COLUMNS = """d.DeckUUID, p.PlayerUUID AS OwnerPlayerUUID, COALESCE(d.CentralName, d.Name) AS Name, RTRIM(gf.GameFormatCode) AS GameFormatCode,
                   ci.IdentityCode AS ColorIdentityCode, d.CMC, d.Active, d.CreateDate, d.UpdateDate,
                   CASE WHEN d.ArchidektID IN (0, 1) THEN NULL ELSE d.ArchidektID END AS ArchidektID,
                   d.CommanderImageURL, d.CommanderImageScryfallID, d.CommanderArtist, d.CommanderSetCode,
                   d.Commander2Name, d.Commander2ImageURL, d.Commander2ImageScryfallID,
                   d.Commander2Artist, d.Commander2SetCode, d.Description"""


def _deck_row_to_payload(r: dict) -> dict:
    return {
        "deckUuid": r["deckUuid"],
        "ownerPlayerUuid": r["ownerPlayerUuid"],
        "name": r["name"],
        "gameFormatCode": r["gameFormatCode"],
        "colorIdentityCode": r["colorIdentityCode"],
        "cmc": r["cmc"],
        "archidektId": r["archidektId"],
        "active": bool(r["active"]),
        "createDate": _sql_iso(r["createDate"]),
        "updateDate": _sql_iso(r["updateDate"]),
        "commanderImageUrl": r["commanderImageUrl"],
        "commanderImageScryfallId": r["commanderImageScryfallId"],
        "commanderArtist": r["commanderArtist"],
        "commanderSetCode": r["commanderSetCode"],
        "commander2Name": r["commander2Name"],
        "commander2ImageUrl": r["commander2ImageUrl"],
        "commander2ImageScryfallId": r["commander2ImageScryfallId"],
        "commander2Artist": r["commander2Artist"],
        "commander2SetCode": r["commander2SetCode"],
        "description": r["description"],
    }


async def _sync_decks(watermark: str) -> bool:
    watermark = _watermark(watermark)
    rows = await sql.select(
        f"""SELECT {_DECK_COLUMNS}
            {_DECK_FROM}
            WHERE d.DeckUUID IS NOT NULL AND p.PlayerUUID IS NOT NULL
              AND (d.CreateDate > '{watermark}' OR d.UpdateDate > '{watermark}')
            ORDER BY d.UpdateDate, d.DeckID""",
        headers=_DECK_HEADERS,
    )
    if not rows:
        return True
    payload = {"decks": [_deck_row_to_payload(r) for r in rows]}
    response = await _post("/api/sync/decks", payload)
    if response.status_code >= 400:
        logger.error(f"Central-Sync: decks sync failed ({response.status_code}): {response.text}")
        return False
    logger.info(f"Central-Sync: synced {len(rows)} decks")
    return True


async def push_deck_changes() -> bool:
    """The players and decks changed since Central last had them, sent now (as the scheduled run
    sends them), so a deck's Sync now uses the ArchidektID it was just given here."""
    watermarks = await _fetch_central_watermarks()
    if watermarks is None:
        return False
    players = await _run_step("players", _sync_players(watermarks["players"]))
    decks = await _run_step("decks", _sync_decks(watermarks["decks"]))
    return players and decks


# ── Targeted sync (admin-triggered, bypasses the delta watermark) ───────
#
# Force-pushes specific players (+ their owned decks) to Central right now, regardless of
# whether their rows currently look "dirty" against Central's reported watermark. For fixing a
# single player who isn't showing up right on Central without waiting for (or artificially
# forcing) a change to their row. Deliberately does not touch games -- a game involves multiple
# players/decks, so force-syncing "this player's games" would drag in every co-player and deck
# in those games too, well outside what was selected. Games still flow through the normal
# scheduled delta sync.

async def sync_specific_players(player_uuids: list[str]) -> dict:
    if not player_uuids:
        return {"players": 0, "decks": 0, "ok": True}
    placeholders = ",".join("?" for _ in player_uuids)

    player_rows = await sql.select(
        f"""SELECT {_PLAYER_COLUMNS}
            {_PLAYER_FROM}
            WHERE p.PlayerUUID IN ({placeholders})
            ORDER BY p.UpdateDate""",
        headers=_PLAYER_HEADERS,
        params=tuple(player_uuids),
    )
    players_ok = True
    if player_rows:
        response = await _post("/api/sync/players", {"players": [_player_row_to_payload(r) for r in player_rows]})
        if response.status_code >= 400:
            logger.error(f"Central-Sync (targeted): players sync failed ({response.status_code}): {response.text}")
            players_ok = False

    deck_rows = await sql.select(
        f"""SELECT {_DECK_COLUMNS}
            {_DECK_FROM}
            WHERE d.DeckUUID IS NOT NULL AND p.PlayerUUID IN ({placeholders})
            ORDER BY d.UpdateDate""",
        headers=_DECK_HEADERS,
        params=tuple(player_uuids),
    )
    decks_ok = True
    if deck_rows:
        response = await _post("/api/sync/decks", {"decks": [_deck_row_to_payload(r) for r in deck_rows]})
        if response.status_code >= 400:
            logger.error(f"Central-Sync (targeted): decks sync failed ({response.status_code}): {response.text}")
            decks_ok = False

    logger.info(f"Central-Sync (targeted): synced {len(player_rows)} player(s), {len(deck_rows)} deck(s) for {len(player_uuids)} requested UUID(s)")
    return {"players": len(player_rows), "decks": len(deck_rows), "ok": players_ok and decks_ok}


# ── Games (full aggregate replace per dirty game) ────────────────────────

async def _dirty_game_ids(watermark: str) -> list[int]:
    watermark = _watermark(watermark)
    rows = await sql.select(f"""
        SELECT g.GameID
        FROM Games g
        WHERE g.GameUUID IS NOT NULL
          AND (g.WinningDeckID IS NOT NULL OR g.GameCompleted IS NOT NULL)
          AND (
            g.CreateDate > '{watermark}' OR g.UpdateDate > '{watermark}'
            OR EXISTS (SELECT 1 FROM GameDetails gd WHERE gd.GameID = g.GameID AND (gd.CreateDate > '{watermark}' OR gd.UpdateDate > '{watermark}'))
            OR EXISTS (
                SELECT 1 FROM GameTurnDamage td
                JOIN GameTurns gt ON gt.GamePlayerTurnID = td.GamePlayerTurnID
                WHERE gt.GameID = g.GameID AND (td.CreateDate > '{watermark}' OR td.UpdateDate > '{watermark}')
            )
            OR EXISTS (
                SELECT 1 FROM GameTurnPlayerStates ps
                JOIN GameTurns gt ON gt.GamePlayerTurnID = ps.GamePlayerTurnID
                WHERE gt.GameID = g.GameID AND (ps.CreateDate > '{watermark}' OR ps.UpdateDate > '{watermark}')
            )
            OR EXISTS (SELECT 1 FROM GameDamageStats gds WHERE gds.GameID = g.GameID AND (gds.CreateDate > '{watermark}' OR gds.UpdateDate > '{watermark}'))
          )
        ORDER BY g.GameID
    """, headers=["gameId"])
    return [r["gameId"] for r in rows]


def _iso(row: dict, keys=("createDate", "updateDate")) -> dict:
    out = dict(row)
    for k in keys:
        if out.get(k) is not None:
            out[k] = _sql_iso(out[k])
    return out


async def _fetch_game_payload(game_id: int) -> dict | None:
    game_rows = await sql.select("""
        SELECT g.GameUUID, RTRIM(gf.GameFormatCode) AS GameFormatCode, g.GameCompleted, wd.DeckUUID AS WinningDeckUUID,
               g.CreateDate, g.UpdateDate
        FROM Games g
        LEFT JOIN GameFormats gf ON gf.GameFormatID = g.GameFormatID
        LEFT JOIN Decks wd ON wd.DeckID = g.WinningDeckID
        WHERE g.GameID = ?
    """, headers=["gameUuid", "gameFormatCode", "gameCompleted", "winningDeckUuid", "createDate", "updateDate"],
        params=(game_id,))
    if not game_rows or not game_rows[0]["gameUuid"]:
        return None
    game = game_rows[0]

    # Oracle IDs go up in Scryfall's lowercase form (SQL Server's uniqueidentifier text was uppercase).
    details = await sql.select("""
        SELECT d.DeckUUID, p.PlayerUUID, gd.TurnOrder, gd.PoisonCounters, gd.LifeTotal,
               em.EliminationMethod, LOWER(CAST(emc.ScryfallOracleID AS VARCHAR(36))) AS EliminationMethodCardScryfallOracleID,
               eb.PlayerUUID AS EliminatedByPlayerUUID, gd.Team, gd.CreateDate, gd.UpdateDate
        FROM GameDetails gd
        JOIN Decks d ON d.DeckID = gd.DeckID
        JOIN Players p ON p.PlayerID = gd.PlayerID
        LEFT JOIN EliminationMethods em ON em.EliminationMethodID = gd.EliminationMethodID
        LEFT JOIN EliminationMethodCards emc ON emc.EliminationMethodCardID = gd.EliminationMethodCardID
        LEFT JOIN Players eb ON eb.PlayerID = gd.EliminatedByID
        WHERE gd.GameID = ?
        ORDER BY gd.ID
    """, headers=["deckUuid", "playerUuid", "turnOrder", "poisonCounters", "lifeTotal",
                  "eliminationMethodName", "eliminationMethodCardScryfallOracleId",
                  "eliminatedByPlayerUuid", "team", "createDate", "updateDate"], params=(game_id,))

    # In the order the turns were recorded: Central's game fingerprint hashes the damage in the
    # payload's last 3 turns. With no ORDER BY, SQL Server's join plan returned them grouped by
    # deck, so the fingerprint read the last deck's turns rather than the game's.
    turns = await sql.select("""
        SELECT gt.GamePlayerTurnID, d.DeckUUID AS TurnDeckUUID, gt.TurnNumber, gt.GameTurnTime
        FROM GameTurns gt
        LEFT JOIN Decks d ON d.DeckID = gt.DeckID
        WHERE gt.GameID = ?
        ORDER BY gt.GamePlayerTurnID
    """, headers=["gamePlayerTurnId", "turnDeckUuid", "turnNumber", "gameTurnTime"], params=(game_id,))
    turn_by_id = {t["gamePlayerTurnId"]: t for t in turns}
    turn_ids = tuple(t["gamePlayerTurnId"] for t in turns) or (-1,)
    in_turns = ",".join("?" for _ in turn_ids)

    turn_damage_rows = await sql.select(f"""
        SELECT td.GamePlayerTurnID, sd.DeckUUID AS SourceDeckUUID, tgd.DeckUUID AS TargetDeckUUID,
               td.CumulativeDamage, dt.TypeName AS DamageTypeName, td.CreateDate, td.UpdateDate
        FROM GameTurnDamage td
        JOIN Decks sd ON sd.DeckID = td.SourceDeckID
        JOIN Decks tgd ON tgd.DeckID = td.TargetDeckID
        LEFT JOIN DamageTypes dt ON dt.DamageTypeID = td.DamageTypeID
        WHERE td.GamePlayerTurnID IN ({in_turns})
        ORDER BY td.GameTurnDamageID
    """, headers=["gamePlayerTurnId", "sourceDeckUuid", "targetDeckUuid", "cumulativeDamage",
                  "damageTypeName", "createDate", "updateDate"], params=turn_ids)

    player_state_rows = await sql.select(f"""
        SELECT ps.GamePlayerTurnID, d.DeckUUID AS StateDeckUUID, ps.LifeTotal, ps.PoisonCounters,
               ps.IsEliminated, ps.CreateDate, ps.UpdateDate
        FROM GameTurnPlayerStates ps
        JOIN Decks d ON d.DeckID = ps.DeckID
        WHERE ps.GamePlayerTurnID IN ({in_turns})
        ORDER BY ps.GameTurnPlayerStateID
    """, headers=["gamePlayerTurnId", "stateDeckUuid", "lifeTotal", "poisonCounters",
                  "isEliminated", "createDate", "updateDate"], params=turn_ids)

    for t in turns:
        t["turnDamage"] = []
        t["playerStates"] = []
    for row in turn_damage_rows:
        turn = turn_by_id.get(row["gamePlayerTurnId"])
        if turn:
            turn["turnDamage"].append(_iso({k: v for k, v in row.items() if k != "gamePlayerTurnId"}))
    for row in player_state_rows:
        turn = turn_by_id.get(row["gamePlayerTurnId"])
        if turn:
            turn["playerStates"].append(_iso({k: v for k, v in row.items() if k != "gamePlayerTurnId"}))

    damage_stats = await sql.select("""
        SELECT dd.DeckUUID AS DealingDeckUUID, dmg.DeckUUID AS DamagedDeckUUID,
               gds.CommanderDamage, gds.CombatDamage, gds.PoisonDamage, gds.CreateDate, gds.UpdateDate
        FROM GameDamageStats gds
        JOIN Decks dd ON dd.DeckID = gds.DealingDeckID
        JOIN Decks dmg ON dmg.DeckID = gds.DamagedDeckID
        WHERE gds.GameID = ?
        ORDER BY gds.DealingDeckID, gds.DamagedDeckID
    """, headers=["dealingDeckUuid", "damagedDeckUuid", "commanderDamage", "combatDamage",
                  "poisonDamage", "createDate", "updateDate"], params=(game_id,))

    return {
        "gameUuid": game["gameUuid"],
        "gameFormatCode": game["gameFormatCode"],
        "gameCompleted": _sql_iso(game["gameCompleted"]) if game["gameCompleted"] else None,
        "winningDeckUuid": game["winningDeckUuid"],
        "createDate": _sql_iso(game["createDate"]),
        "updateDate": _sql_iso(game["updateDate"]),
        "details": [_iso(d) for d in details],
        "turns": [
            {
                "turnDeckUuid": t["turnDeckUuid"],
                "turnNumber": t["turnNumber"],
                "gameTurnTime": str(t["gameTurnTime"]) if t["gameTurnTime"] is not None else None,
                "turnDamage": t["turnDamage"],
                "playerStates": t["playerStates"],
            } for t in turns
        ],
        # GameActions was removed locally; still sent (always empty) so Central's ingest
        # payload shape is unchanged.
        "actions": [],
        "damageStats": [_iso(ds) for ds in damage_stats],
    }


def _max_timestamp_in_payload(game: dict) -> str:
    """The games watermark must cover every timestamp _dirty_game_ids() inspects (GameDetails,
    GameTurnDamage, GameTurnPlayerStates, GameDamageStats), not just the parent
    Games row — otherwise a game whose child row was touched more recently than the game itself
    never clears the dirty check once Central's reported watermark becomes the sync cursor, and
    would resync every run. Used to override the payload's top-level updateDate before sending,
    so what Central stores as SourceUpdateDate (and later reports back via GET
    /api/sync/watermarks) reflects the true max across the whole aggregate. ISO strings here are
    all fixed-width, timezone-naive, millisecond precision, so plain string comparison sorts
    chronologically."""
    timestamps = [game["createDate"], game["updateDate"]]
    for d in game["details"]:
        timestamps += [d["createDate"], d["updateDate"]]
    for t in game["turns"]:
        for td in t["turnDamage"]:
            timestamps += [td["createDate"], td["updateDate"]]
        for ps in t["playerStates"]:
            timestamps += [ps["createDate"], ps["updateDate"]]
    for ds in game["damageStats"]:
        timestamps += [ds["createDate"], ds["updateDate"]]
    return max(ts for ts in timestamps if ts is not None)


def _failed_game_uuids(response: requests.Response) -> set[str] | None:
    """The gameUuids a failed POST /api/sync/games names in its {"detail": {"failed": [...]}}, or
    None when the response doesn't say (then every game in the batch counts as failed)."""
    try:
        failed = response.json()["detail"]["failed"]
    except (ValueError, KeyError, TypeError):
        return None
    return set(failed) if isinstance(failed, list) else None


async def _send_game_batch(game_ids: list[int]) -> list[int]:
    """Sends these games and returns the IDs Central didn't store (empty when all went in). A game
    that's no longer syncable (deleted, no GameUUID, not finished) is skipped and not returned."""
    games_payload, id_by_uuid = [], {}
    for game_id in game_ids:
        game = await _fetch_game_payload(game_id)
        if game:
            game["updateDate"] = _max_timestamp_in_payload(game)
            games_payload.append(game)
            id_by_uuid[game["gameUuid"]] = game_id
    if not games_payload:
        return []

    response = await _post("/api/sync/games", {"games": games_payload})
    if response.status_code >= 400:
        logger.error(f"Central-Sync: games sync batch failed ({response.status_code}): {response.text}")
        failed_uuids = _failed_game_uuids(response)
        if failed_uuids is None:
            return list(id_by_uuid.values())
        return [game_id for uuid, game_id in id_by_uuid.items() if uuid in failed_uuids]

    logger.info(f"Central-Sync: synced {len(games_payload)} games")
    return []


async def _post_game_batch(game_ids: list[int]) -> bool:
    return not await _send_game_batch(game_ids)


# Games found dirty but not yet stored on Central, kept in last_sync.json between runs. Central's
# games watermark is the newest SourceUpdateDate it holds, so a game left behind with an older
# timestamp than one sent after it would fall under the watermark and never look dirty again: the
# games past the per-run cap (on a first sync from empty, 69 of 574 were lost that way), and a game
# Central rejects from a batch whose other games it stores.
GAMES_PENDING_KEY = "_games_pending"


async def _sync_games(watermark: str) -> bool:
    pending = [int(i) for i in _read_watermarks().get(GAMES_PENDING_KEY) or []]
    dirty_ids = await _dirty_game_ids(watermark)
    # Leftovers from earlier runs go first, then the new delta; dict.fromkeys drops repeats in order.
    queue = list(dict.fromkeys([*pending, *dirty_ids]))
    if not queue:
        return True

    all_ok = True
    failed_ids = []
    batches = 0
    while queue and batches < GAMES_MAX_BATCHES_PER_RUN:
        batch_ids, queue = queue[:GAMES_BATCH_SIZE], queue[GAMES_BATCH_SIZE:]
        batch_failed = await _send_game_batch(batch_ids)
        batches += 1
        if batch_failed:
            failed_ids += batch_failed
            all_ok = False
            break

    left = failed_ids + queue
    if left or pending:
        _write_watermark(GAMES_PENDING_KEY, left)
    if left:
        logger.info(f"Central-Sync: {len(left)} games left for the next run (per-run cap or a failed batch)")
    return all_ok


# ── Events (tournaments) ─────────────────────────────────────────────
#
# Each changed event goes up whole: its settings, entrants (each player's UUID, deck and colors, and
# the standings the engine computes) and matches (each game's UUID and both sides' life). Central
# replaces the whole event, so a resend is harmless. A deleted event goes up with Status Deleted.
# Entrant names go up for teams only: a duel entrant is named for its player locally, which can be
# a real name, and Central names it from the player's public name instead.
#
# An event is dirty when its own row or one of its games changed since Central's watermark: a game
# edited after the fact can move margins without the engine writing anything. updateDate covers
# both, like _max_timestamp_in_payload does for games. push_tournaments() runs this step right
# after each result, so Central's event pages trail the store by seconds. It sends every dirty event,
# not only the one that changed, so none falls under the watermark unsent.

_EVENT_UPDATED_SQL = """(SELECT MAX(v) FROM (VALUES (t.UpdateDate), (t.CreateDate),
        ((SELECT MAX(g.UpdateDate) FROM TournamentGames tg JOIN Games g ON g.GameID = tg.GameID WHERE tg.TournamentID = t.TournamentID)),
        ((SELECT MAX(gd.UpdateDate) FROM TournamentGames tg JOIN GameDetails gd ON gd.GameID = tg.GameID WHERE tg.TournamentID = t.TournamentID))
    ) AS u(v))"""


async def _dirty_tournaments(watermark: str) -> list[dict]:
    watermark = _watermark(watermark)
    return await sql.select(f"""
        SELECT t.TournamentID, t.TournamentUUID, t.Name, t.Status, t.CreateDate, {_EVENT_UPDATED_SQL}
        FROM Tournaments t
        WHERE {_EVENT_UPDATED_SQL} > '{watermark}'
        ORDER BY 6, t.TournamentID""",
        headers=["tournamentId", "tournamentUuid", "name", "status", "createDate", "updateDate"])


def _date_iso(d) -> str | None:
    return d.isoformat() if d else None


def _utc_iso(at: datetime) -> str:
    """For an RSVP's times, the only ones both sides write: each carries its offset, unlike the store's
    other times, so the two sides' compare exactly."""
    return at.astimezone(timezone.utc).isoformat(timespec="milliseconds")


async def _tournament_payload(row: dict) -> dict | None:
    from API.handlers import event_pages, event_rsvps
    base = {"tournamentUuid": row["tournamentUuid"], "name": row["name"], "status": row["status"],
            "createDate": _sql_iso(row["createDate"]), "updateDate": _sql_iso(row["updateDate"])}
    if row["status"] == "Deleted":
        return {**base, "entrants": [], "matches": []}
    loaded = await event_pages.load(row["tournamentId"])
    if not loaded:
        return None
    t = loaded["tournament"]
    has_teams = bool(loaded["format"]["hasTeams"])
    standing = event_pages.standings_by_entrant(loaded)
    by_entrant = event_pages.players_of(loaded)
    uuid_of = {e["entrantId"]: e["entrantUuid"] for e in loaded["entrants"]}
    entrants = []
    for e in loaded["entrants"]:
        s = standing.get(e["entrantId"])
        entrants.append({
            "entrantUuid": e["entrantUuid"],
            "name": e["name"] if has_teams else None,
            "entryOrder": e["entryOrder"], "groupNumber": e["groupNumber"], "seed": e["seed"], "placement": e["placement"],
            "dropped": e["droppedAfterRound"] is not None,
            "standing": {**{k: s[k] for k in ("place", "points", "wins", "draws", "losses", "played", "margin", "tied")},
                         "opponentWinPct": s.get("opponentWinPct")} if s else None,
            "players": [{"playerUuid": p["playerUuid"], "deckUuid": p["deckUuid"], "colorIdentity": p["colors"] or None}
                        for p in loaded["players"].get(e["entrantId"], [])],
        })
    games_by_match = {}
    for g in loaded["games"]:
        games_by_match.setdefault(g["matchId"], []).append(g)
    matches = []
    for m in loaded["matches"]:
        games = []
        for n, g in enumerate(games_by_match.get(m["matchId"], []), start=1):
            life1, life2, side = event_pages.side_lives(g, m["entrant1Id"], m["entrant2Id"], by_entrant)
            if m["staffEntrant1Wins"] is not None:
                life1 = life2 = None  # they can contradict the result staff set
            games.append({"gameUuid": loaded["gameUuids"].get(g["gameId"]), "gameNumber": n,
                          "playedAt": _sql_iso(g["createDate"]) if g["createDate"] else None,
                          "entrant1Life": life1, "entrant2Life": life2, "winnerSide": side})
        matches.append({
            "matchUuid": m["matchUuid"], "stage": m["stage"], "groupNumber": m["groupNumber"],
            "roundNumber": m["roundNumber"], "bracketSlot": m["bracketSlot"],
            "entrant1Uuid": uuid_of.get(m["entrant1Id"]), "entrant2Uuid": uuid_of.get(m["entrant2Id"]),
            "entrant1Wins": m["entrant1Wins"], "entrant2Wins": m["entrant2Wins"],
            "winnerEntrantUuid": uuid_of.get(m["winnerEntrantId"]), "status": m["status"],
            "timeCalled": m["timeCalledAt"] is not None,
            "games": [g for g in games if g["gameUuid"]],
        })
    return {
        **base, "name": t["name"], "status": t["status"],
        "gameFormatCode": loaded["format"]["code"], "gameFormatName": loaded["format"]["name"], "hasTeams": has_teams,
        "bestOf": t["bestOf"], "groupCount": t["groupCount"], "playoffSize": t["playoffSize"],
        "pairing": t["pairing"], "roundCount": t["roundCount"],
        "limitedType": t["limitedType"], "setCode": t["setCode"],
        "capacity": t["capacity"], "seriesUuid": t["seriesUuid"],
        "rsvpMode": t["rsvpMode"], "teamSize": (loaded["format"]["playerCount"] or 2) // 2 if has_teams else 1,
        "rsvps": [{"playerUuid": r["playerUuid"], "going": r["going"], "rsvpAt": _utc_iso(r["at"]), "changedAt": _utc_iso(r["changedAt"])}
                  for r in await event_rsvps.rows(row["tournamentId"]) if r["playerUuid"]],
        "guestRsvps": [_utc_iso(g["at"]) for g in await event_rsvps.guests(row["tournamentId"])],  # never their names
        "startDate": _date_iso(t["startDate"]), "startTime": _date_iso(t["startTime"]), "endDate": _date_iso(t["endDate"]),
        "entrants": entrants, "matches": matches,
    }


async def _sync_tournaments(watermark: str) -> bool:
    try:
        rows = await _dirty_tournaments(watermark)
    except Exception as exc:
        # e.g. Migrations/2026-11-03_01_tournaments.sql not run yet -- fail this step only
        logger.error(f"Central-Sync: events lookup failed: {exc}")
        return False
    # One event per POST, oldest change first, stopping at the first failure: Central's watermark is
    # the newest event it holds, so storing a newer event past a failed older one would leave the
    # older one under the watermark, never sent. (This step keeps no pending list in
    # last_sync.json, since push_tournaments runs it from the web process alongside the cron's.)
    sent = 0
    for row in rows:
        payload = await _tournament_payload(row)
        if not payload:
            continue
        response = await _post("/api/sync/tournaments", {"tournaments": [payload]})
        if response.status_code >= 400:
            logger.error(f"Central-Sync: event sync failed for TournamentID={row['tournamentId']} "
                         f"({response.status_code}): {response.text}")
            return False
        sent += 1
    if sent:
        logger.info(f"Central-Sync: synced {sent} event(s)")
    return True


async def push_tournaments() -> bool:
    """The event step on its own, right after a result (background_tasks.push_events_to_central).
    Does nothing unless Central-Sync is enabled and registered. A failure waits for the scheduled
    sync, which retries it."""
    settings = _settings()
    if not settings.get("enabled") or not settings.get("api_key") or not settings.get("central_url"):
        return False
    watermarks = await _fetch_central_watermarks()
    if watermarks is None:
        return False
    return await _sync_tournaments(watermarks["tournaments"])


# ── RSVPs made on Central ─────────────────────────────────────────────
#
# A player can RSVP to an event here or on Central (event_rsvps.py). Changes made here go up with
# their event, above. Changes made there wait on Central until this store has fetched and acked them.

_last_rsvp_pull = float("-inf")


async def pull_rsvps(timeout: int = 30, retry: bool = True) -> bool:
    from API.handlers import event_rsvps
    response = await _get("/api/sync/rsvps", timeout=timeout, retry=retry)
    if response.status_code == 404:
        return True  # a Central from before it took RSVPs
    if response.status_code >= 400:
        logger.error(f"Central-Sync: fetching RSVPs failed ({response.status_code}): {response.text}")
        return False
    rsvps = response.json().get("rsvps", [])
    if not rsvps:
        return True
    saved = 0
    for r in rsvps:
        saved += await event_rsvps.apply_from_central(r["tournamentUuid"], r["playerUuid"], r["going"],
                                                      datetime.fromisoformat(r["rsvpAt"]), datetime.fromisoformat(r["changedAt"]))
    # All of them, the ones not saved too: those are for events that started or were deleted here, or
    # older than this store's own, and it won't want them next time either.
    ack = await _post("/api/sync/rsvps/ack", {"rsvps": [{k: r[k] for k in ("tournamentUuid", "playerUuid", "changedAt")}
                                                        for r in rsvps]}, timeout=timeout, retry=retry)
    if ack.status_code >= 400:
        logger.error(f"Central-Sync: acking {len(rsvps)} RSVP(s) failed ({ack.status_code}): {ack.text}")
        return False
    logger.info(f"Central-Sync: got {len(rsvps)} RSVP change(s) from Central, saved {saved}")
    return True


async def pull_rsvps_now(max_age_seconds: int = 30) -> None:
    """Fetches RSVPs while someone waits on a page: staff opening an event, or a player taking a spot.
    Like pull_latest_before_game_start, it waits at most a few seconds and never raises. Skipped if the
    last one, even one that failed, was less than max_age_seconds ago."""
    global _last_rsvp_pull
    if not central_sync_on() or time.monotonic() - _last_rsvp_pull < max_age_seconds:
        return
    _last_rsvp_pull = time.monotonic()
    try:
        await pull_rsvps(timeout=3, retry=False)
    except Exception as exc:
        logger.error(f"Central-Sync: on-demand RSVP pull failed/timed out: {exc}")


# ── Deleted games ─────────────────────────────────────────────────────
#
# MTG_Stats_Delete_Game records every deleted game in DeletedGames inside its own transaction,
# so this outbox can't miss a delete the way a post-delete callback could. Rows stay pending
# (CentralSyncedAt IS NULL) until Central acknowledges them; Central's delete is idempotent
# (an unknown or already-deleted UUID is reported back as notFound), so resending after a
# failed or partial run is safe. Games without a GameUUID were never syncable, so they're
# never sent; their rows stay as a local record only.

DELETED_GAMES_BATCH_SIZE = 200


async def _sync_deleted_games() -> bool:
    try:
        rows = await sql.select(
            "SELECT DeletedGameID, GameUUID FROM DeletedGames "
            "WHERE CentralSyncedAt IS NULL AND GameUUID IS NOT NULL ORDER BY DeletedGameID "
            "OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY",
            headers=["deletedGameId", "gameUuid"], params=(DELETED_GAMES_BATCH_SIZE,),
        )
    except Exception as exc:
        # e.g. Migrations/2026-10-04_add_deleted_games.sql not run yet -- fail this step only,
        # so merged decks and revoked tokens still sync this run
        logger.error(f"Central-Sync: deleted-games lookup failed: {exc}")
        return False
    if not rows:
        return True
    response = await _post("/api/sync/games/deleted", {"gameUuids": [r["gameUuid"] for r in rows]})
    if response.status_code >= 400:
        logger.error(f"Central-Sync: deleted-games sync failed ({response.status_code}): {response.text}")
        return False
    ids = tuple(int(r["deletedGameId"]) for r in rows)
    await sql.execute_ok(f"UPDATE DeletedGames SET CentralSyncedAt = CURRENT_TIMESTAMP WHERE DeletedGameID IN "
                         f"({','.join('?' for _ in ids)})", ids)
    logger.info(f"Central-Sync: synced {len(rows)} deleted games")
    return True


# ── Merged decks ──────────────────────────────────────────────────────
#
# MTG_Stats_Merge_Deck records every merge in MergedDecks inside its own transaction, and doesn't
# touch the moved rows' UpdateDates, so the delta sync above never sees them. This step re-pushes
# every game using a merge's target deck (a superset of the moved games, since nothing records
# which ones moved; Central replaces each game whole, so that's harmless), then asks Central to
# remove the source deck. Central refuses while a game there still uses it, so a row stays pending
# until the deck is really gone. A pending row's target may itself have been merged away since: its
# games are then pushed by the later merge's row, which is pending too.

MERGED_DECKS_BATCH_SIZE = 200


async def _game_ids_using_decks(deck_ids: list[int]) -> list[int]:
    deck_ids = [int(i) for i in deck_ids]
    ids = ",".join("?" for _ in deck_ids)
    rows = await sql.select(f"""
        SELECT g.GameID
        FROM Games g
        WHERE g.GameUUID IS NOT NULL
          AND (g.WinningDeckID IS NOT NULL OR g.GameCompleted IS NOT NULL)
          AND (
            g.WinningDeckID IN ({ids})
            OR EXISTS (SELECT 1 FROM GameDetails gd WHERE gd.GameID = g.GameID AND gd.DeckID IN ({ids}))
            OR EXISTS (SELECT 1 FROM GameDamageStats gds WHERE gds.GameID = g.GameID AND (gds.DealingDeckID IN ({ids}) OR gds.DamagedDeckID IN ({ids})))
            OR EXISTS (SELECT 1 FROM GameTurns gt WHERE gt.GameID = g.GameID AND gt.DeckID IN ({ids}))
            OR EXISTS (
                SELECT 1 FROM GameTurnDamage td
                JOIN GameTurns gt ON gt.GamePlayerTurnID = td.GamePlayerTurnID
                WHERE gt.GameID = g.GameID AND (td.SourceDeckID IN ({ids}) OR td.TargetDeckID IN ({ids}))
            )
            OR EXISTS (
                SELECT 1 FROM GameTurnPlayerStates ps
                JOIN GameTurns gt ON gt.GamePlayerTurnID = ps.GamePlayerTurnID
                WHERE gt.GameID = g.GameID AND ps.DeckID IN ({ids})
            )
          )
        ORDER BY g.GameID
    """, headers=["gameId"], params=tuple(deck_ids) * 9)
    return [r["gameId"] for r in rows]


async def _sync_merged_decks() -> bool:
    try:
        rows = await sql.select(
            "SELECT m.MergedDeckID, m.SourceDeckUUID, m.TargetDeckID, d.DeckUUID "
            "FROM MergedDecks m LEFT JOIN Decks d ON d.DeckID = m.TargetDeckID "
            "WHERE m.CentralSyncedAt IS NULL AND m.SourceDeckUUID IS NOT NULL ORDER BY m.MergedDeckID "
            "OFFSET 0 ROWS FETCH NEXT ? ROWS ONLY",
            headers=["mergedDeckId", "sourceDeckUuid", "targetDeckId", "targetDeckUuid"], params=(MERGED_DECKS_BATCH_SIZE,),
        )
    except Exception as exc:
        # e.g. Migrations/2026-11-01_merged_decks_outbox.sql not run yet -- fail this step only,
        # so revoked tokens still sync this run
        logger.error(f"Central-Sync: merged-decks lookup failed: {exc}")
        return False
    if not rows:
        return True

    game_ids = await _game_ids_using_decks([r["targetDeckId"] for r in rows])
    for start in range(0, len(game_ids), GAMES_BATCH_SIZE):
        if not await _post_game_batch(game_ids[start:start + GAMES_BATCH_SIZE]):
            return False

    # The deck each went into, so Central can move a merged-away deck's card list to it.
    targets = {r["sourceDeckUuid"]: r["targetDeckUuid"] for r in rows if r["targetDeckUuid"]}
    response = await _post("/api/sync/decks/merged", {"deckUuids": [r["sourceDeckUuid"] for r in rows],
                                                      "targets": targets})
    if response.status_code >= 400:
        logger.error(f"Central-Sync: merged-decks sync failed ({response.status_code}): {response.text}")
        return False
    result = response.json()
    still_referenced = result.get("stillReferenced", [])
    if still_referenced:
        logger.error(f"Central-Sync: Central still has games using merged deck(s) {still_referenced}; retrying next run")
    done = [r for r in rows if r["sourceDeckUuid"] not in still_referenced]
    if done:
        ids = tuple(int(r["mergedDeckId"]) for r in done)
        await sql.execute_ok(f"UPDATE MergedDecks SET CentralSyncedAt = CURRENT_TIMESTAMP WHERE MergedDeckID IN "
                             f"({','.join('?' for _ in ids)})", ids)
    logger.info(f"Central-Sync: synced {len(done)} merged decks")
    return not still_referenced


# ── Decklists — players' card lists, kept on Central and pulled down here ──

DECKLISTS_CURSOR_KEY = "_decklists_cursor"
DECKLISTS_PAGE_SIZE = 25
DECKLISTS_MAX_PAGES_PER_RUN = 40
CHECKS_CURSOR_KEY = "_decklist_checks_cursor"
CHECKS_PAGE_SIZE = 500
CHECKS_MAX_PAGES_PER_RUN = 10
# Decks per POST /api/sync/decklists/refresh, Central's own cap.
REFRESH_BATCH = 10
# Central reads each deck from Archidekt one a second, and stops starting reads after 30 s.
REFRESH_TIMEOUT = 75

# One pull at a time in this process: two Sync now presses would otherwise pull the same pages.
_decklists_lock = asyncio.Lock()


async def _sync_decklists() -> bool:
    """Pulls the card lists of this store's decks that changed on Central since the last pull, and
    keeps each one (central_decklists.apply), then when Central last read each one from Archidekt
    (_sync_decklist_checks). Central sends nothing while its decklists switch is off, and the
    cursor stays where it was, so the first pull after launch gets every list. The cursor only
    moves past a page once every list on it is kept, so a failure retries the same page next run.
    A Central from before decklists answers 404, which isn't a failure."""
    async with _decklists_lock:
        if not await _pull_decklists():
            return False
        return await _sync_decklist_checks()


async def _pull_decklists() -> bool:
    from API.handlers import central_decklists
    cursor = _read_watermarks().get(DECKLISTS_CURSOR_KEY)
    counts: dict[str, int] = {}
    for _ in range(DECKLISTS_MAX_PAGES_PER_RUN):
        path = f"/api/sync/decklists?limit={DECKLISTS_PAGE_SIZE}"
        if cursor:
            path += f"&cursor={quote(cursor, safe='')}"
        response = await _get(path)
        if response.status_code == 404:
            return True
        if response.status_code >= 400:
            logger.error(f"Central-Sync: decklists pull failed ({response.status_code}): {_error_detail(response)}")
            return False
        body = response.json()
        if not body.get("enabled"):
            return True
        for entry in body.get("decklists", []):
            outcome = await central_decklists.apply(entry)
            if outcome is None:
                return False
            counts[outcome] = counts.get(outcome, 0) + 1
        if body.get("cursor"):
            cursor = body["cursor"]
            _write_watermark(DECKLISTS_CURSOR_KEY, cursor)
        if not body.get("more"):
            break
    if counts.get("kept") or counts.get("removed"):
        logger.info(f"Central-Sync: decklists {counts}")
    return True


async def _sync_decklist_checks() -> bool:
    """When Central last read each list's Archidekt deck, and why it can't while it can't
    (Archidekt source phase 3), kept with the list (central_decklists.apply_checks). Central's daily
    check doesn't change most lists, so the lists feed doesn't send them again; this feed does,
    from its own cursor. A Central from before phase 3 answers 404, which isn't a failure."""
    from API.handlers import central_decklists
    cursor = _read_watermarks().get(CHECKS_CURSOR_KEY)
    kept = 0
    for _ in range(CHECKS_MAX_PAGES_PER_RUN):
        path = f"/api/sync/decklists/checks?limit={CHECKS_PAGE_SIZE}"
        if cursor:
            path += f"&cursor={quote(cursor, safe='')}"
        response = await _get(path)
        if response.status_code == 404:
            return True
        if response.status_code >= 400:
            logger.error(f"Central-Sync: decklist checks pull failed ({response.status_code}): {_error_detail(response)}")
            return False
        body = response.json()
        if not body.get("enabled"):
            return True
        found = await central_decklists.apply_checks(body.get("checks", []))
        if found is None:
            return False
        kept += found
        if body.get("cursor"):
            cursor = body["cursor"]
            _write_watermark(CHECKS_CURSOR_KEY, cursor)
        if not body.get("more"):
            break
    if kept:
        logger.debug(f"Central-Sync: {kept} decklist checks kept")
    return True


async def refresh_decklists(deck_uuids: list[str]) -> dict | None:
    """Asks Central to read these decks' lists from Archidekt now (POST
    /api/sync/decklists/refresh), REFRESH_BATCH at a time. Returns {"enabled", "results": {deckUuid:
    {status, message, ...}}}, with enabled false when Central's lists are off (or it's from before
    phase 3), or None when Central couldn't be reached or refused, so the caller can say so.
    Doesn't pull the lists: _sync_decklists() does that."""
    results: dict[str, dict] = {}
    for start in range(0, len(deck_uuids), REFRESH_BATCH):
        batch = deck_uuids[start:start + REFRESH_BATCH]
        try:
            response = await _post("/api/sync/decklists/refresh", {"deckUuids": batch},
                                   timeout=REFRESH_TIMEOUT, retry=False)
        except Exception as exc:
            logger.error(f"Central-Sync: decklist refresh failed/timed out: {exc}")
            return None
        if response.status_code == 404:
            return {"enabled": False, "results": {}}
        if response.status_code == 429:
            for uuid in deck_uuids[start:]:
                results[uuid] = {"deckUuid": uuid, "status": "limited",
                                 "message": "UntappedMTG Central is busy with this store's syncs. Try again in a minute."}
            break
        if response.status_code >= 400:
            logger.error(f"Central-Sync: decklist refresh failed ({response.status_code}): {_error_detail(response)[:300]}")
            return None
        body = response.json()
        if not body.get("enabled"):
            return {"enabled": False, "results": {}}
        for r in body.get("results", []):
            results[r["deckUuid"]] = r
    return {"enabled": True, "results": results}


# ── Revoked player tokens (§3b) ──────────────────────────────────────

async def _sync_revoked_tokens() -> bool:
    rows = await sql.select(
        "SELECT Jti FROM RevokedPlayerTokens WHERE SyncedAt IS NULL ORDER BY RevokedPlayerTokenID",
        headers=["jti"],
    )
    if not rows:
        return True
    jtis = [r["jti"] for r in rows]
    response = await _post("/api/sync/revoked-tokens", {"jtis": jtis})
    if response.status_code >= 400:
        logger.error(f"Central-Sync: revoked-tokens sync failed ({response.status_code}): {response.text}")
        return False
    await sql.execute_ok(f"UPDATE RevokedPlayerTokens SET SyncedAt = CURRENT_TIMESTAMP WHERE Jti IN "
                         f"({','.join('?' for _ in jtis)})", tuple(jtis))
    logger.info(f"Central-Sync: synced {len(jtis)} revoked tokens")
    return True


# ── Pending edits (§7b) — player-initiated edits from Central, pulled and applied here ──

async def _apply_player_edit(player_uuid: str, fields: dict) -> bool:
    rows = await sql.select("SELECT PlayerID FROM Players WHERE PlayerUUID = ?", headers=["playerId"],
                             params=(player_uuid,))
    if not rows:
        logger.error(f"Central-Sync: pending edit for unknown PlayerUUID={player_uuid}")
        return False
    update_dict = {}
    if fields.get("realName"):
        update_dict["realName"] = fields["realName"]
    # Set on Central's unsubscribe page. Patch_Player bumps UpdateDate, so the next
    # player sync sends the new value back up too.
    if isinstance(fields.get("optionalEmails"), bool):
        update_dict["optionalEmails"] = fields["optionalEmails"]
    if not update_dict:
        return True
    return await players_repo.patch_player(rows[0]['playerId'], update_dict, EDIT_UPDATOR)


async def _apply_deck_edit(deck_uuid: str, fields: dict) -> bool:
    """Central checks each field before queueing it (stats.py edit_deck there), and sends only the
    ones the player changed. A key that's present with a null value clears that field."""
    rows = await sql.select("SELECT DeckID FROM Decks WHERE DeckUUID = ?", headers=["deckId"],
                             params=(deck_uuid,))
    if not rows:
        logger.error(f"Central-Sync: pending edit for unknown DeckUUID={deck_uuid}")
        return False
    deck_id = rows[0]["deckId"]
    update_dict = {}
    if fields.get("name"):
        update_dict["name"] = fields["name"]
    if "description" in fields:
        update_dict["description"] = fields["description"] or ""
    if "archidektId" in fields:
        update_dict["archidektId"] = fields["archidektId"] or 1  # 1 is this table's "no Archidekt deck"
    if fields.get("gameFormatCode"):
        fmt = await sql.select(
            "SELECT GameFormatID FROM GameFormats WHERE GameFormatCode = ? ORDER BY GameFormatID",
            headers=["gameFormatId"], params=(fields["gameFormatCode"],))
        if fmt:
            update_dict["gameFormatId"] = fmt[0]["gameFormatId"]
    if fields.get("colorIdentityCode"):
        # ColorIdentities stores codes in color-pie order ('GW'); Central sends WUBRG order ('WG'),
        # so they're matched as color sets, as draft_import._color_identity_ids does.
        wanted = color_identity_code(fields["colorIdentityCode"])
        ci = await sql.select("SELECT IdentityID, IdentityCode FROM ColorIdentities ORDER BY IdentityID",
                              headers=["identityId", "identityCode"])
        match = next((r["identityId"] for r in ci if color_identity_code(r["identityCode"]) == wanted), None)
        if match:
            update_dict["colorIdentityID"] = match
    if fields.get("cmc") is not None:
        update_dict["cmc"] = fields["cmc"]
    if fields.get("manaCost"):
        update_dict["manaCost"] = fields["manaCost"]
    if fields.get("active") is not None:
        update_dict["active"] = 1 if fields["active"] else 0
    applied = True
    if update_dict:
        applied = await decks_repo.patch_deck(deck_id, update_dict, EDIT_UPDATOR)

    # A picked commander's print, the same way this store's own Edit Deck page saves one.
    for slot, prefix in ((1, "commander"), (2, "commander2")):
        if f"{prefix}ImageUrl" not in fields:
            continue
        if fields[f"{prefix}ImageUrl"]:
            applied &= await save_commander_image(deck_id, fields[f"{prefix}ImageUrl"], fields.get(f"{prefix}Artist"),
                                                  fields.get(f"{prefix}SetCode"), slot,
                                                  fields.get("commander2Name") if slot == 2 else None, EDIT_UPDATOR)
        else:
            applied &= await Deck(deck_id).clear_commander_slot(deck_id, slot, EDIT_UPDATOR)
    return applied


async def _apply_pending_edits(timeout: int = 30, retry: bool = True) -> bool:
    response = await _get("/api/sync/pending-edits", timeout=timeout, retry=retry)
    if response.status_code >= 400:
        logger.error(f"Central-Sync: fetching pending edits failed ({response.status_code}): {response.text}")
        return False

    edits = response.json().get("edits", [])
    if not edits:
        return True

    all_ok = True
    for edit in edits:
        if edit["entityType"] == "player":
            applied = await _apply_player_edit(edit["entityUuid"], edit["fields"])
        elif edit["entityType"] == "deck":
            applied = await _apply_deck_edit(edit["entityUuid"], edit["fields"])
        else:
            logger.error(f"Central-Sync: unknown pending edit entityType={edit['entityType']!r}")
            applied = False

        if applied:
            ack = await _post(f"/api/sync/pending-edits/{edit['id']}/ack", {}, timeout=timeout, retry=retry)
            if ack.status_code >= 400:
                logger.error(f"Central-Sync: failed to ack pending edit id={edit['id']} ({ack.status_code})")
                all_ok = False
        else:
            all_ok = False

    logger.info(f"Central-Sync: applied {len(edits)} pending edit(s)")
    return all_ok


async def pull_latest_before_game_start(timeout_seconds: int = 3) -> bool:
    """Best-effort on-demand pull of Central-side pending edits, called from game-start entry
    points so a player's Central-side display-name/deck edit doesn't wait for the next cron
    heartbeat. The timeout is passed all the way down to the underlying `requests` calls (not
    enforced via asyncio.wait_for) because a blocking `requests` call running inside
    asyncio.to_thread can't be interrupted by task cancellation once it's started — wait_for
    would silently fail to bound an unreachable Central. Retries on 5xx are skipped here too,
    since the cron path's retry-with-backoff isn't appropriate on a page load a user is waiting
    on. Never raises — Central being slow or unreachable must not stop a game from starting."""
    settings = _settings()
    if not settings.get("enabled") or not settings.get("api_key"):
        return True
    try:
        return await _apply_pending_edits(timeout=timeout_seconds, retry=False)
    except Exception as exc:
        logger.error(f"Central-Sync: on-demand pull before game start failed/timed out: {exc}")
        return False


# ── Deck drafts — decks a player drafted on Central, imported here when they pick them ──
# Called while a player is waiting on a page, so like pull_latest_before_game_start these use
# short timeouts, never retry and never raise: Central being slow or down just means no offers.

DRAFT_IMPORTS_PER_LOGIN_CEILING = 25


def draft_import_settings() -> dict:
    """Import is on only when Central sync is set up and import_drafts_enabled (the kill switch)
    isn't false. Drafts come in batches the player picks by hand, up to 25 at a time, with no daily
    cap. The batch size can be lowered in config but never raised past the ceiling."""
    settings = _settings()
    per_login = int(settings.get("max_draft_imports_per_login", DRAFT_IMPORTS_PER_LOGIN_CEILING))
    return {
        "enabled": bool(settings.get("enabled") and settings.get("api_key") and settings.get("lgs_id")
                        and settings.get("import_drafts_enabled", True)),
        "max_per_login": max(1, min(per_login, DRAFT_IMPORTS_PER_LOGIN_CEILING)),
    }


async def fetch_draft_offers(player_uuid: str, timeout: int = 3, game_format_code: str | None = None) -> dict | None:
    try:
        query = f"playerUuid={quote(player_uuid)}"
        if game_format_code:
            query += f"&gameFormatCode={quote(game_format_code)}"
        response = await _get(f"/api/sync/deck-drafts/offers?{query}", timeout=timeout, retry=False)
        if response.status_code >= 400:
            logger.error(f"Central-Sync: fetching deck draft offers failed ({response.status_code}): {response.text[:300]}")
            return None
        return response.json()
    except Exception as exc:
        logger.error(f"Central-Sync: fetching deck draft offers failed/timed out: {exc}")
        return None


async def _post_draft_call(path: str, payload: dict, timeout: int) -> dict | None:
    try:
        response = await _post(path, payload, timeout=timeout, retry=False)
        if response.status_code >= 400:
            logger.error(f"Central-Sync: POST {path} failed ({response.status_code}): {response.text[:300]}")
            return None
        return response.json()
    except Exception as exc:
        logger.error(f"Central-Sync: POST {path} failed/timed out: {exc}")
        return None


async def claim_draft_imports(player_uuid: str, draft_uuids: list[str], timeout: int = 10) -> dict | None:
    return await _post_draft_call("/api/sync/deck-drafts/claim",
                                  {"playerUuid": player_uuid, "draftUuids": draft_uuids}, timeout)


async def ack_draft_imports(player_uuid: str, deck_uuids: list[str], timeout: int = 5) -> bool:
    if not deck_uuids:
        return True
    return await _post_draft_call("/api/sync/deck-drafts/ack",
                                  {"playerUuid": player_uuid, "deckUuids": deck_uuids}, timeout) is not None


async def dismiss_drafts(player_uuid: str, draft_uuids: list[str], timeout: int = 5) -> bool:
    return await _post_draft_call("/api/sync/deck-drafts/dismiss",
                                  {"playerUuid": player_uuid, "draftUuids": draft_uuids}, timeout) is not None


# Central offers a player's drafts here only after they confirm the email this store has on file is
# theirs, with a code Central emails them (once per store). These return (status, body) for any
# response, so a wrong code, too many codes or a failed email reaches the player as Central worded
# it; None means Central couldn't be reached.

async def _post_draft_code_call(path: str, payload: dict, timeout: int) -> tuple[int, dict] | None:
    try:
        response = await _post(path, payload, timeout=timeout, retry=False)
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code >= 500:
            logger.error(f"Central-Sync: POST {path} failed ({response.status_code}): {response.text[:300]}")
        elif response.status_code >= 400:
            logger.info(f"Central-Sync: POST {path} refused ({response.status_code}): {_error_detail(response)[:300]}")
        return response.status_code, body if isinstance(body, dict) else {}
    except Exception as exc:
        logger.error(f"Central-Sync: POST {path} failed/timed out: {exc}")
        return None


async def send_draft_code(player_uuid: str, timeout: int = 15) -> tuple[int, dict] | None:
    """Central emails the code itself, so this waits on its mail provider too."""
    return await _post_draft_code_call("/api/sync/deck-drafts/send-code", {"playerUuid": player_uuid}, timeout)


async def confirm_draft_code(player_uuid: str, code: str, timeout: int = 5) -> tuple[int, dict] | None:
    return await _post_draft_code_call("/api/sync/deck-drafts/confirm",
                                       {"playerUuid": player_uuid, "code": code}, timeout)


# ── Orchestration ────────────────────────────────────────────────────

async def _run_step(name: str, coro) -> bool:
    # A connection error/timeout raises out of _post/_get rather than returning a 4xx/5xx;
    # contain it so one unreachable call doesn't skip the remaining steps
    try:
        return await coro
    except Exception as exc:
        logger.error(f"Central-Sync: {name} step failed: {exc}")
        return False


# The steps whose last run failed, kept in last_sync.json: {step: {"since": ..., "runs": ...}}, the
# time of the first failure and how many runs in a row have failed since. A failed step doesn't stop
# the rest of the run or its _last_run stamp, so the admin reads this to tell staff.
FAILING_KEY = "_failing"
# Central restarting can fail one run, so "Needs you" waits for a second one in a row.
FAILING_RUNS_BEFORE_WARNING = 2
STEP_LABELS = {
    "connection": "connecting to Central",
    "players": "players",
    "decks": "decks",
    "games": "games",
    "tournaments": "events",
    "deletedGames": "deleted games",
    "mergedDecks": "merged decks",
    "decklists": "decklists",
    "revokedTokens": "signed-out devices",
    "pendingEdits": "edits made on Central",
    "rsvps": "RSVPs made on Central",
}


def _record_results(results: dict) -> None:
    """Updates FAILING_KEY from one run. A step the run didn't reach keeps what it had."""
    before = _read_watermarks().get(FAILING_KEY) or {}
    failing = {step: entry for step, entry in before.items() if step not in results}
    for step, ok in results.items():
        if not ok:
            last = before.get(step) or {"since": datetime.now().isoformat(), "runs": 0}
            failing[step] = {"since": last["since"], "runs": last["runs"] + 1}
    if failing != before:
        _write_watermark(FAILING_KEY, failing)


def failing_steps(min_runs: int = 1) -> list[dict]:
    """The steps that failed in at least min_runs runs in a row, longest-failing first."""
    failing = _read_watermarks().get(FAILING_KEY) or {}
    steps = [{"step": step, "label": STEP_LABELS.get(step, step), "since": entry["since"], "runs": entry["runs"]}
             for step, entry in failing.items() if entry["runs"] >= min_runs]
    return sorted(steps, key=lambda s: s["since"])


async def _report_status() -> None:
    """Tells Central which steps are failing here, or that none are, so its admins hear about a step
    that fails on this side after Central answered normally (POST /api/sync/status, Tududi 458). Best
    effort: whatever happens here, the run's own result stands. A Central without the endpoint
    answers 404."""
    failing = [{"step": s["step"], "runs": s["runs"],
                # _failing keeps naive container time; Central gets it with the offset.
                "since": datetime.fromisoformat(s["since"]).astimezone().isoformat()} for s in failing_steps()]
    try:
        response = await _post("/api/sync/status", {"failing": failing}, timeout=10, retry=False)
        if response.status_code >= 400 and response.status_code != 404:
            logger.error(f"Central-Sync: reporting this run failed ({response.status_code}): {response.text}")
    except Exception as exc:
        logger.error(f"Central-Sync: reporting this run failed: {exc}")


async def run_sync_now() -> dict:
    try:
        results = await _run_steps()
    except Exception:
        # Central couldn't be reached at all, so the run stopped before most steps.
        _record_results({"connection": False})
        # It may only have been this one call, and then Central should hear the run isn't finishing.
        await _report_status()
        raise
    _record_results({"connection": True, **results})
    await _report_status()
    return results


async def _run_steps() -> dict:
    # Stamped at start, not completion, so is_due_for_scheduled_sync() measures the interval
    # between run starts. Stamping after completion let a run's own duration eat into the next
    # interval, delaying the following run.
    _write_watermark("_last_run", datetime.now().isoformat())
    # Players' Central edits first, so the players and decks they change go back up in this run,
    # not the next one.
    pending_edits = await _run_step("pending-edits", _apply_pending_edits())
    rsvps = await _run_step("rsvps", pull_rsvps())
    watermarks = await _fetch_central_watermarks()
    if watermarks is None:
        results = {"players": False, "decks": False, "games": False, "tournaments": False}
    else:
        results = {
            "players": await _run_step("players", _sync_players(watermarks["players"])),
            "decks": await _run_step("decks", _sync_decks(watermarks["decks"])),
            "games": await _run_step("games", _sync_games(watermarks["games"])),
            # After games, so an event's games are usually on Central before the event names them.
            "tournaments": await _run_step("tournaments", _sync_tournaments(watermarks["tournaments"])),
        }
    results["deletedGames"] = await _run_step("deleted-games", _sync_deleted_games())
    results["mergedDecks"] = await _run_step("merged-decks", _sync_merged_decks())
    # After merges, so a merged-away deck's list has moved to the deck it went into.
    results["decklists"] = await _run_step("decklists", _sync_decklists())
    results["revokedTokens"] = await _run_step("revoked-tokens", _sync_revoked_tokens())
    results["pendingEdits"] = pending_edits
    results["rsvps"] = rsvps
    return results


def get_sync_status() -> dict:
    settings = _settings()
    watermarks = _read_watermarks()
    return {
        "lastRunAt": watermarks.get("_last_run"),
        "pendingApproval": watermarks.get("_pending_approval", False),
        "failing": failing_steps(),
        "registered": bool(settings.get("lgs_id") and settings.get("api_key")),
        "instanceName": settings.get("instance_name"),
        "contactEmail": settings.get("contact_email"),
        "storefrontUrl": settings.get("storefront_url"),
        "address": settings.get("address"),
        "city": settings.get("city"),
        "state": settings.get("state"),
        "zip": settings.get("zip"),
        "country": settings.get("country"),
    }


async def _run_cron_check() -> None:
    await sql.init_pool()
    try:
        if is_due_for_scheduled_sync():
            logger.info("Central-Sync: due, starting sync")
            results = await run_sync_now()
            logger.info(f"Central-Sync: complete | {results}")
        else:
            logger.debug("Central-Sync: not due yet")
    except Exception as exc:
        logger.error(f"Central-Sync (cron): {exc}")
    finally:
        await sql.close_pool()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "go-cron":
        asyncio.run(_run_cron_check())
