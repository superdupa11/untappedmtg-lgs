"""Snapshots the LGS's read endpoints so two builds, or the same data on two database backends, can
be compared with diff_snapshots.py (docs/postgres_migration.md). Read-only: it only sends GETs, and
leaves out every endpoint that calls Archidekt, Scryfall or Central, or reports cron and log state.

usage: .venv/bin/python tests/parity/snapshot_endpoints.py --base-url http://127.0.0.1:8765 \\
           --as-user USERNAME --out DIR [--samples 3]

Almost every LGS page and API needs a signed-in user. --as-user signs a session token for that
APIUsers username with the local config.ini's secret_key (or SERVER_INFO_SECRET_KEY), the same
token /api/token issues, and sends it as the bearer header and the access_token cookie. Use an
admin, so the admin pages are covered too. Guest pages are fetched a second time with no token.
Never point this at prod: the token is only for a local server on a test copy.

Run the server with CENTRAL_SYNC_ENABLED=false: /games/create pulls pending edits from Central
before rendering, which would write to the database between two snapshots. Take the baseline and
the candidate on the same day, since the date_days filters move with the clock.

Detail pages (players, decks, games, events, ...) are picked from the list endpoints: the lowest
and highest --samples IDs, so both runs pick the same rows even if the list endpoints return them
in a different order, and both old and recent rows are covered.

Calibrate before trusting a diff: snapshot the same build twice and diff the two runs. Anything
that differs between them is noise that NORMALIZERS should strip.
"""
import argparse
import configparser
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from jose import jwt

REPO = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO / "app" / "App_Files" / "Config" / "config.ini"
USER_AGENT = "untappedmtg-lgs-parity-snapshot/1"
MISSING_ID = 999999999

# Signed-in pages and API reads, with query variants chosen to hit each branch of the stats SQL:
# every leaderboard category, active filters, paging, sorting, search, and the game filters.
STATIC_PATHS = [
    "/home", "/tools", "/game-formats", "/layout-builder",
    "/admin", *[f"/admin/{s}" for s in ("central", "formats", "users", "retention", "settings", "maintenance", "logs", "docs")],
    "/games", "/games?page=2", "/games?date_days=30", "/games?outcome=win", "/games/create",
    "/players", "/players?all=true", "/players?page=2", "/players?search=a", "/players?sort=elo",
    "/players?sort=recent", "/players?color=B",
    "/decks", "/decks?all=true", "/decks?page=2", "/decks?sort=winrate", "/decks?sort=games",
    "/decks?sort=owner", "/decks?color=G", "/decks?format_id=1", "/decks/create", "/decks-classic",
    "/decks-classic?all=true",
    "/leaderboard", *[f"/leaderboard?cat={c}" for c in ("elo", "commanderDamageDealt", "commanderDamageReceived",
                                                       "poisonCounters", "endingLifeTotal", "winStreak")],
    *[f"/leaderboard?sub={s}" for s in ("winRate", "gamesPlayed")], "/leaderboard?active=false",
    "/deck-leaderboard", "/deck-leaderboard?cat=winRate", "/deck-leaderboard?cat=gamesPlayed",
    "/deck-leaderboard?active=false",
    "/events", "/events/new", "/api/search?q=a", "/api/search?q=sol",
    "/api/players", "/api/players?active=true", "/api/players/elo", "/api/players/overview-leaderboard",
    "/api/players/leaderboard-stats", "/api/players/favorite-card-art-map",
    "/api/decks", "/api/decks?active=true", "/api/decks?game_format_id=1", "/api/decks/leaderboard-stats",
    "/api/decks/color-map", "/api/decks/commander2-map", "/api/decks/commander-art-map",
    "/api/games", "/api/games?page=2&page_size=10", "/api/games?completed=true", "/api/games?completed=false",
    "/api/games?date_days=30", "/api/games?outcome=win", "/api/games?outcome=loss", "/api/games?game_format_id=1",
    "/api/games?search=a", "/api/games/count", "/api/games/count?completed=true", "/api/games/count?search=a",
    "/api/gameFormats", "/api/gameLayouts", "/api/eliminationMethods", "/api/eliminationMethods?has_card_reference=true",
    "/api/damageTypes", "/api/deathMessages", "/api/deathMessages?friendly=true",
    "/api/events", "/api/users", "/api/users?active=false", "/api/auth/unlinked-players",
    "/api/device/players/unclaimed",
    "/api/admin/roles", "/api/admin/users", "/api/admin/retention", "/api/admin/summary",
    # Not /api/scryfall-cache/prints: a stale cache row makes it refetch from Scryfall and write.
    # 404 handling
    f"/players/{MISSING_ID}", f"/decks/{MISSING_ID}", f"/games/{MISSING_ID}", f"/events/{MISSING_ID}",
    f"/api/players/{MISSING_ID}", f"/api/decks/{MISSING_ID}", f"/api/games/{MISSING_ID}",
    f"/api/events/{MISSING_ID}", f"/api/gameFormats/{MISSING_ID}", "/api/device/session/no-such-session",
]

# Pages a guest can open; fetched again without a token, since they render differently.
GUEST_PATHS = [
    "/games", "/players", "/decks", "/decks-classic", "/leaderboard", "/deck-leaderboard", "/events",
    "/api/search?q=a", "/join", "/register", "/central-link", "/home",
]

# (list endpoint, JSON key holding the ID, detail paths to fetch per sampled ID)
SAMPLE_SOURCES = [
    ("/api/players?active=false", "playerId", [
        "/players/{id}", "/players/{id}/edit", "/api/players/{id}", "/api/players/{id}/stats",
        "/api/players/{id}/decks/most-played", "/api/games?player_id={id}", "/api/games?player_id={id}&outcome=win",
        "/api/games/count?player_id={id}", "/games?player_id={id}", "/decks?player_id={id}"]),
    ("/api/decks?active=false", "deckId", [
        "/decks/{id}", "/decks/{id}/edit", "/api/decks/{id}", "/api/decks/{id}/stats",
        "/api/decks/{id}/players/deck-matchups", "/api/games?deck_id={id}", "/games?deck_id={id}"]),
    ("/api/games?page_size=1000", "gameId", [
        "/games/{id}", "/games/{id}/edit", "/api/games/{id}", "/api/gameTurns/game/{id}"]),
    ("/api/events", "tournamentId", [
        "/events/{id}", "/events/{id}?fragment=true", "/events/{id}?tv=true", "/events/{id}/manage", "/api/events/{id}"]),
    ("/api/gameFormats", "gameFormatId", ["/api/gameFormats/{id}", "/api/decks?game_format_id={id}",
                                          "/api/games?game_format_id={id}"]),
    ("/api/gameLayouts", "layoutKey", ["/api/gameLayouts/byKey/{id}"]),
    ("/api/eliminationMethods", "eliminationMethodId", ["/api/eliminationMethods/{id}",
                                                        "/api/eliminationMethods/{id}/cards"]),
    ("/api/damageTypes", "damageTypeId", ["/api/damageTypes/{id}"]),
    ("/api/deathMessages", "deathMessageId", ["/api/deathMessages/{id}"]),
    ("/api/users?active=false", "userId", ["/api/users/{id}"]),
]

# (pattern, replacement) applied to HTML bodies. Extend these when a self-diff shows noise.
NORMALIZERS = [
    (re.compile(r'([?&]v=)[0-9A-Za-z._-]+'), r'\1X'),       # static asset cache-busters
    (re.compile(r'\bnonce="[^"]*"'), 'nonce="X"'),
]


def secret_key() -> str:
    if os.environ.get("SERVER_INFO_SECRET_KEY"):
        return os.environ["SERVER_INFO_SECRET_KEY"]
    config = configparser.ConfigParser(interpolation=None)
    if not config.read(CONFIG_PATH):
        sys.exit(f"{CONFIG_PATH} not found and SERVER_INFO_SECRET_KEY not set")
    return json.loads(config.get("Server-Info", "secret_key"))


def session_token(username: str) -> str:
    return jwt.encode({"sub": username, "exp": int(time.time()) + 3600}, secret_key(), algorithm="HS256")


def fetch(base_url: str, path: str, token: str | None) -> tuple[int, str, bytes]:
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
        headers["Cookie"] = f"access_token={token}"
    req = urllib.request.Request(base_url + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.headers.get("Content-Type", ""), err.read()


def normalize(content_type: str, body: bytes) -> str:
    text = body.decode("utf-8", errors="replace")
    if "json" in content_type:
        try:
            return json.dumps(json.loads(text), sort_keys=True, indent=1, ensure_ascii=False) + "\n"
        except ValueError:
            return text
    for pattern, replacement in NORMALIZERS:
        text = pattern.sub(replacement, text)
    # One tag per line with collapsed whitespace, so a diff points at the element that changed.
    text = re.sub(r">\s*<", ">\n<", text)
    return "\n".join(" ".join(line.split()) for line in text.splitlines()) + "\n"


def find_values(obj, key: str) -> list:
    if isinstance(obj, dict):
        found = [obj[key]] if key in obj and obj[key] is not None else []
        return found + [v for value in obj.values() for v in find_values(value, key)]
    if isinstance(obj, list):
        return [v for item in obj for v in find_values(item, key)]
    return []


def pick(values: list, samples: int) -> list[str]:
    """The lowest and highest `samples` IDs, numeric IDs compared as numbers."""
    ids = sorted({str(v) for v in values}, key=lambda v: (0, int(v), "") if v.isdigit() else (1, 0, v))
    return list(dict.fromkeys(ids[:samples] + ids[-samples:]))


def slug(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_")[:150] or "root"


def main():
    ap = argparse.ArgumentParser(description="Snapshot the LGS's read endpoints for parity diffs.")
    ap.add_argument("--base-url", required=True, help="e.g. http://127.0.0.1:8765")
    ap.add_argument("--as-user", required=True, help="APIUsers username to sign in as (an admin)")
    ap.add_argument("--out", required=True, help="directory to write the snapshot into (created; must be empty)")
    ap.add_argument("--samples", type=int, default=3, help="lowest and highest IDs per entity type")
    args = ap.parse_args()

    base_url = args.base_url.rstrip("/")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        sys.exit(f"{out} is not empty")
    token = session_token(args.as_user)
    status, _, _ = fetch(base_url, "/api/admin/roles", token)
    if status != 200:
        sys.exit(f"/api/admin/roles returned {status} as {args.as_user}: is it an active admin on this server's DB?")

    requests = [(path, token) for path in STATIC_PATHS]
    for list_path, key, templates in SAMPLE_SOURCES:
        status, content_type, body = fetch(base_url, list_path, token)
        if status != 200 or "json" not in content_type:
            print(f"warning: {list_path} returned {status}; no {key} samples", file=sys.stderr)
            continue
        ids = pick(find_values(json.loads(body), key), args.samples)
        if not ids:
            print(f"warning: {list_path} has no {key} values", file=sys.stderr)
        requests += [(t.format(id=urllib.parse.quote(i)), token) for i in ids for t in templates]
    requests += [(path, None) for path in GUEST_PATHS]

    manifest = {}
    for n, (path, auth) in enumerate(dict.fromkeys(requests)):
        name = path if auth else f"guest:{path}"
        status, content_type, body = fetch(base_url, path, auth)
        text = normalize(content_type, body)
        filename = f"{n:03d}_{slug(name)}.txt"
        (out / filename).write_text(text, encoding="utf-8")
        manifest[name] = {"status": status, "contentType": content_type.split(";")[0], "file": filename,
                          "sha256": hashlib.sha256(text.encode()).hexdigest()}
        print(f"{status}  {name}")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    print(f"\n{len(manifest)} endpoint(s) written to {out}")


if __name__ == "__main__":
    main()
