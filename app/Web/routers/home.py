import re
import hashlib
from datetime import datetime, date
from functools import lru_cache
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi.responses import RedirectResponse, Response
import API.handlers.accounts as accounts
import API.handlers.mail as mail
from API.handlers.logs import Logging
from API.routers.games import games_list, games_count, game_by_id
from API.routers.game_turns import game_turns_by_game
from API.routers.players import get_players, get_players_by_id, get_most_played as get_player_most_played, get_players_leaderboard, get_player_elo_ratings, get_players_overview_leaderboard, get_player_favorite_card_art_map
from API.routers.decks import get_decks, get_deck, get_deck_color_map, get_deck_commander2_map, get_deck_commander_art_map, get_most_played as get_deck_matchups, get_decks_leaderboard, get_color_identities
from API.routers.game_formats import get_formats
from API.classes.c_player import Player, compose_display_name
from API.classes.c_deck import Deck
from API.classes.c_auth import require_web_login, require_web_access, require_web_staff, optional_web_user, UserDB, WebAuthRequired
import API.handlers.sql_handler as sql_h
import API.handlers.central_sync as central_sync
import API.handlers.central_decklists as central_decklists
import API.handlers.config as cf
from API.handlers.colors import color_identity_chars, color_identity_name


_COLOR_NAMES = {"W": "White", "U": "Blue", "B": "Black", "R": "Red", "G": "Green", "C": "Colorless"}

# EliminationMethods is an editable lookup table (see API/routers/elimination_methods.py) — its
# IDs are stable, its display names are not, so game-detail reconciliation below matches on ID.
_ELIM_METHOD_COMBAT_DAMAGE = 1
_ELIM_METHOD_COMMANDER_DAMAGE = 2
_ELIM_METHOD_POISON_COUNTERS = 3
_ELIM_METHOD_LOSE_LIFE = 8
_ELIM_METHODS_LIFE_ZERO = {_ELIM_METHOD_COMBAT_DAMAGE, _ELIM_METHOD_LOSE_LIFE}


def _parse_game_date(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
                "%b %d, %Y", "%B %d, %Y", "%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y"):
        try:
            return datetime.strptime(s[:len(fmt) + 8], fmt).date()
        except (ValueError, TypeError):
            continue
    try:
        return datetime.fromisoformat(s.replace("Z", "")).date()
    except (ValueError, TypeError):
        return None


def _resolve_mine_state(request: Request, current_user: UserDB | None, player_id: list[int]):
    """The mobile "Mine" toggle scopes /decks and /games to the signed-in player without the
    user having to set a Player filter by hand. Persisted as a plain (JS-writable, not
    httponly) cookie rather than real session middleware — this app has neither, and a cookie
    is the only thing that both survives a plain <a href> navigation between pages (unlike
    e.g. sessionStorage) and can be read server-side to actually filter the query. An explicit
    ?mine= query param (used by the AJAX filter re-fetch) always wins over the cookie so the
    toggle feels instant; the caller is responsible for re-writing the cookie to match via
    _set_mine_cookie() once it has a Response to attach it to.

    Returns (mine, mine_player_id, effective_player_ids) — effective_player_ids is player_id
    with the signed-in player's ID appended (deduped) when mine is active and resolvable,
    ready to hand straight to the existing player_id-based filtering. mine_player_id is None
    whenever mine can't resolve to anyone (logged out, or an account with no linked Player).
    """
    query_mine = request.query_params.get("mine")
    mine = (query_mine == "1") if query_mine is not None else (request.cookies.get("mine") == "1")
    mine_player_id = current_user.player_id if (mine and current_user and current_user.player_id) else None
    effective_player_ids = list(player_id)
    if mine_player_id is not None and mine_player_id not in effective_player_ids:
        effective_player_ids.append(mine_player_id)
    return mine, mine_player_id, effective_player_ids


def _set_mine_cookie(response, mine: bool):
    response.set_cookie("mine", "1" if mine else "0", max_age=60 * 60 * 24 * 365, samesite="lax")


def _parse_percent(value) -> float:
    """MTG_Stats_Report_Player_Stats returns WinRate as a T-SQL FORMAT(...,'P') string like
    '50.00%' rather than a number - parse it back to a float for display/comparison."""
    if not value:
        return None
    try:
        return float(str(value).rstrip('%'))
    except (ValueError, TypeError):
        return None


def _month_key(d: date):
    return d.year * 12 + (d.month - 1)


def _month_label(key: int):
    y, m = divmod(key, 12)
    return f"{datetime(y, m + 1, 1):%b} '{str(y)[2:]}"


async def build_deck_modules(deck_id: int):
    try:
        try:
            cnt = await games_count(completed=True, deck_id=[deck_id])
            total = cnt.get("count", 0) if isinstance(cnt, dict) else 0
        except Exception:
            total = 0
        page_size = max(total, 1) if total else 500
        resp = await games_list(1, page_size, completed=True, deck_id=[deck_id])
        games = resp.get("games", []) if isinstance(resp, dict) else []
        if not games:
            return {}

        try:
            color_map = {d["deckId"]: d["colorIdentity"] for d in await get_deck_color_map()}
        except Exception:
            color_map = {}

        rows = []
        for g in games:
            d = _parse_game_date(g.get("createDate"))
            players = g.get("players", []) or []
            mine = next((p for p in players if p.get("deckId") == deck_id), None)
            if mine is None:
                continue
            won = bool(mine.get("won"))
            my_team = mine.get("team")
            opp_colors = set()
            for p in players:
                # Teammates aren't opponents.
                if p.get("deckId") == deck_id or (my_team and p.get("team") == my_team):
                    continue
                for c in color_map.get(p.get("deckId"), []):
                    opp_colors.add(c)
            gt = g.get("gameTime")
            minutes = 0
            if gt:
                try:
                    # "1h 30m" → 90 minutes
                    import re as _re
                    m = _re.match(r'(\d+)h\s*(\d+)m', str(gt))
                    if m:
                        minutes = int(m.group(1)) * 60 + int(m.group(2))
                    else:
                        minutes = int(gt)
                except (ValueError, TypeError):
                    minutes = 0
            rows.append({
                "date": d,
                "won": won,
                "seat": mine.get("turnOrder") or 0,
                "oppColors": opp_colors,
                "minutes": minutes,
                "gameId": g.get("gameId"),
            })
        rows = [r for r in rows if r["date"] is not None]
        rows.sort(key=lambda r: (r["date"], r["gameId"] or 0))
        if not rows:
            return {}

        n_games = len(rows)
        n_wins = sum(1 for r in rows if r["won"])

        first_key = _month_key(rows[0]["date"])
        last_key = _month_key(rows[-1]["date"])
        span = list(range(first_key, last_key + 1))
        gms = {k: 0 for k in span}
        wns = {k: 0 for k in span}
        for r in rows:
            k = _month_key(r["date"])
            gms[k] += 1
            if r["won"]:
                wns[k] += 1
        months = [_month_label(k) for k in span]
        games_arr = [gms[k] for k in span]
        wins_arr = [wns[k] for k in span]
        rolling = []
        for i in range(len(span)):
            lo = max(0, i - 3)
            g = sum(games_arr[lo:i + 1])
            w = sum(wins_arr[lo:i + 1])
            rolling.append(round(w / g, 4) if g else 0.0)

        def _idx_of_key(k):
            return max(0, min(len(span) - 1, k - first_key))

        best_streak = cur = 0
        best_streak_end = None
        running = 0
        for r in rows:
            if r["won"]:
                running += 1
                if running > best_streak:
                    best_streak = running
                    best_streak_end = r["date"]
            else:
                running = 0
        for r in reversed(rows):
            if r["won"]:
                cur += 1
            else:
                break

        chronicle = []
        first = rows[0]
        chronicle.append({"date": f"{first['date']:%b %d, %Y}", "monthIdx": _idx_of_key(_month_key(first["date"])),
                          "text": "First game logged", "hot": False})
        first_win = next((r for r in rows if r["won"]), None)
        if first_win:
            chronicle.append({"date": f"{first_win['date']:%b %d, %Y}", "monthIdx": _idx_of_key(_month_key(first_win["date"])),
                             "text": "First victory", "hot": True})
        for thresh in (100, 50, 25):
            if n_games >= thresh:
                r = rows[thresh - 1]
                chronicle.append({"date": f"{r['date']:%b %d, %Y}", "monthIdx": _idx_of_key(_month_key(r["date"])),
                                 "text": f"{thresh} games played", "hot": False})
                break
        if best_streak >= 2 and best_streak_end:
            chronicle.append({"date": f"{best_streak_end:%b %d, %Y}", "monthIdx": _idx_of_key(_month_key(best_streak_end)),
                             "text": f"Best win streak · {best_streak} in a row", "hot": True})
        last_win = next((r for r in reversed(rows) if r["won"]), None)
        if last_win:
            chronicle.append({"date": f"{last_win['date']:%b %d, %Y}", "monthIdx": _idx_of_key(_month_key(last_win["date"])),
                             "text": "Most recent win", "hot": True})
        seen = set()
        uniq = []
        for c in sorted(chronicle, key=lambda c: c["monthIdx"]):
            key = (c["monthIdx"], c["text"])
            if key not in seen:
                seen.add(key)
                uniq.append(c)
        chronicle = uniq

        color_g = {c: 0 for c in "WUBRG"}
        color_w = {c: 0 for c in "WUBRG"}
        for r in rows:
            for c in r["oppColors"]:
                if c in color_g:
                    color_g[c] += 1
                    if r["won"]:
                        color_w[c] += 1
        color_matchup = []
        for c in "WUBRG":
            if color_g[c] > 0:
                color_matchup.append({
                    "c": c, "name": f"vs {_COLOR_NAMES[c]}",
                    "games": color_g[c], "wins": color_w[c],
                    "rate": round(color_w[c] / color_g[c], 4),
                })

        seat_g, seat_w = {}, {}
        for r in rows:
            s = r["seat"]
            if not s:
                continue
            seat_g[s] = seat_g.get(s, 0) + 1
            if r["won"]:
                seat_w[s] = seat_w.get(s, 0) + 1
        seat = [{"seat": s, "games": seat_g[s], "wins": seat_w.get(s, 0),
                 "rate": round(seat_w.get(s, 0) / seat_g[s], 4)}
                for s in sorted(seat_g)]

        best_color = max(color_matchup, key=lambda c: c["rate"], default=None)
        seat1 = next((s for s in seat if s["seat"] == 1), None)
        played = [r["minutes"] for r in rows if r["minutes"]]
        highlights = {
            "totalGames": n_games,
            "totalWins": n_wins,
            "bestStreak": best_streak,
            "currentStreak": cur,
            "bestColorName": _COLOR_NAMES.get(best_color["c"]) if best_color else None,
            "bestColorRate": best_color["rate"] if best_color else None,
            "seat1Rate": seat1["rate"] if seat1 else None,
            "seat1Games": seat1["games"] if seat1 else None,
            "avgGameMinutes": round(sum(played) / len(played)) if played else None,
        }

        return {
            "trajectory": {"months": months, "games": games_arr, "wins": wins_arr, "rolling": rolling},
            "chronicle": chronicle,
            "colorMatchup": color_matchup,
            "seat": seat,
            "highlights": highlights,
        }
    except Exception:
        logger.exception("build_deck_modules failed for deck %s", deck_id)
        return {}


def _build_damage_matrix(players: list, field: str) -> dict:
    """Build a {receiverDeckId: {senderDeckId: damage}} matrix from each player's
    [{targetDeckId, damage}] pair list for the given damage field."""
    matrix = {}
    for p in players:
        src_deck_id = p['deckId']
        for pair in p.get(field, []):
            dmg = pair.get('damage', 0)
            if not dmg:
                continue
            matrix.setdefault(pair['targetDeckId'], {})[src_deck_id] = dmg
    return matrix


def _deck_abbr(name: str) -> str:
    name = (name or '').strip()
    if name.lower().startswith('the '):
        name = name[4:]
    name = re.sub(r'[^A-Za-z0-9\s]', '', name)
    return name[:4].strip().upper()


_WEB_DIR = Path(__file__).parents[1]

logger = Logging()
router = APIRouter(tags=['Web'], include_in_schema=False, dependencies=[Depends(require_web_login)])
router.mount("/static", StaticFiles(directory=_WEB_DIR / "static"), name="static")
# Device-pairing pages (QR scan / Central link) are meant to work on a device with no
# pre-existing Web session — they're excluded from the router-wide login requirement above.
public_router = APIRouter(tags=['Web'], include_in_schema=False, dependencies=[Depends(optional_web_user)])
# Read-only pages viewable by anyone on the shop's local network without an account.
# Must be included in api.py AFTER `router` so literal paths like /games/create and
# /decks/create (on `router`) are matched before the int-typed wildcards /games/{game_id}
# and /decks/{deck_id} (on this router) get a chance to 422 on them.
guest_router = APIRouter(tags=['Web'], include_in_schema=False, dependencies=[Depends(optional_web_user)])


def viewer_context(request: Request) -> dict:
    """For every template: `access`, what the signed-in user's role allows (UserDB.access(), None
    for a guest), and can("events", "edit"). Only decides what a page shows; the API and the page
    routes check for themselves."""
    viewer = getattr(request.state, "viewer", None)
    return {"access": viewer.access() if viewer else None,
            "can": lambda area, level: bool(viewer and viewer.can(area, level))}


def short_date(value: str) -> str:
    """games_list's "12-02-2026" as "Dec 2", with the year when it isn't this one."""
    try:
        day = datetime.strptime(value, "%m-%d-%Y")
    except (TypeError, ValueError):
        return value or ""
    return f"{day:%b} {day.day}" + ("" if day.year == datetime.now().year else f", {day.year}")


def short_time(value: str) -> str:
    """games_list's "01h 05m" as "1h 05m", and "00h 42m" as "42m"."""
    hours, _, minutes = str(value or "").partition("h ")
    if not (hours.isdigit() and minutes[:-1].isdigit()):
        return value or ""
    return f"{int(hours)}h {minutes}" if int(hours) else f"{int(minutes[:-1])}m"


templates = Jinja2Templates(directory=_WEB_DIR / "templates", context_processors=[viewer_context])
# A template rendered without a request sees what a guest does.
templates.env.globals.update(access=None, can=lambda area, level: False)
templates.env.filters['deck_abbr'] = _deck_abbr
# Identity rings / color dots (macros/components.html) take color letters in WUBRG order.
templates.env.filters['color_chars'] = color_identity_chars
templates.env.filters['color_name'] = color_identity_name
templates.env.filters['short_date'] = short_date
templates.env.filters['short_time'] = short_time
# Nav wordmark on every page. Not `store_name`: a few routes already pass that in their context,
# which would shadow a global of the same name.
templates.env.globals['store_brand'] = cf.get_store_name


@lru_cache(maxsize=None)
def _static_file_hash(path: Path, mtime_ns: int) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:10]


def asset_version(name: str) -> str:
    """Cache-buster for a file under /static: a short hash of its contents. The ?version= on our
    own stylesheet and scripts comes from this, so a deploy that changes one changes its URL, and
    phones stop pairing new markup with a stylesheet they cached from the last image. Keyed on
    mtime too, so an edit under the dev server's reloader (which only watches .py files) shows."""
    path = _WEB_DIR / "static" / name
    return _static_file_hash(path, path.stat().st_mtime_ns)


templates.env.globals['asset_version'] = asset_version


# Each admin section is its own page, admin_<section>.html, on admin_base.html's shared nav
# (the same layout as Central's /admin).
# Each with the area whose View level opens it (API/handlers/permissions.py), or None for Admin only.
ADMIN_SECTIONS = {
    "formats": "formats", "users": "users", "roles": None, "retention": "analytics", "settings": "settings",
    "maintenance": "maintenance", "backups": None, "logs": "logs", "docs": None,
}


def _opens_section(user: UserDB, section: str) -> bool:
    area = ADMIN_SECTIONS[section]
    return user.is_admin if area is None else user.can(area, "view")


@router.get("/admin")
async def admin_page(request: Request, user: UserDB = Depends(require_web_staff)):
    return templates.TemplateResponse(request, "admin_home.html", {
        "section": "home", "opens": [s for s in ADMIN_SECTIONS if _opens_section(user, s)]})


@router.get("/admin/{section}")
async def admin_section_page(request: Request, section: str, user: UserDB = Depends(require_web_staff)):
    if section == "central":  # part of Server Settings now; old links and bookmarks still work
        return RedirectResponse("/admin/settings#connections")
    if section not in ADMIN_SECTIONS:
        raise HTTPException(404)
    if not _opens_section(user, section):
        raise WebAuthRequired(admin_required=True)
    return templates.TemplateResponse(request, f"admin_{section}.html", {
        "section": section, "opens": [s for s in ADMIN_SECTIONS if _opens_section(user, s)]})


@router.get("/game-formats", dependencies=[Depends(require_web_access("formats", "edit"))])
async def game_formats_page(request: Request):
    return templates.TemplateResponse(request, "game_formats.html", {})


@router.get("/layout-builder", dependencies=[Depends(require_web_access("formats", "edit"))])
async def layout_builder_page(request: Request):
    return templates.TemplateResponse(request, "layout_builder.html", {})


def _merge_winner_art(games: list[dict], deck_art_map: dict) -> None:
    """A game card's art window and credit line show the winning deck's commander."""
    for game in games:
        winner_art = deck_art_map.get(game.get('winningDeckId'), {})
        game['winnerCommanderArtist'] = winner_art.get('commanderArtist')
        game['winnerCommanderSetCode'] = winner_art.get('commanderSetCode')
        game['winnerCommanderArtUrl'] = winner_art.get('commanderArtUrl')


@router.get("/tools")
async def tools_page(request: Request):
    players = await get_players(active=True)
    all_decks = await get_decks(active=True)
    archidekt_decks = sorted(
        (d for d in all_decks if d.get("archidektId") and d.get("archidektId") != 1),
        key=lambda d: (d.get("ownerName") or "", d.get("name") or ""),
    )
    try:
        deck_art_map = await get_deck_commander_art_map()
        for d in archidekt_decks:
            d.update(deck_art_map.get(d['deckId'], {}))
    except Exception:
        pass
    return templates.TemplateResponse(request, "tools.html", {"players": players, "archidekt_decks": archidekt_decks})


@public_router.get("/join")
async def join_game(request: Request, session: str = ""):
    return templates.TemplateResponse(request, "join.html", {"session_id": session})


@public_router.get("/central-link")
async def central_link_page(request: Request):
    # The token is in the URL's fragment, which only the page's own script can see.
    return templates.TemplateResponse(request, "central_link.html", {})


@public_router.get("/credits")
async def credits_page(request: Request):
    # Upkeep links here, so its address can't change.
    return templates.TemplateResponse(request, "credits.html", {})


# A page here, as a browser writes its address: percent-encoded, and not // or /\, which browsers
# read as another site's.
_SITE_PATH = re.compile(r"/(?![/\\])[\x21-\x7e]*")


@public_router.get("/register")
async def register_page(request: Request, redirect: str = "", viewer: UserDB | None = Depends(optional_web_user)):
    """`redirect` is the page a visitor opened Register from. Signing in reloads this page, which
    then sends them back there."""
    if viewer:
        back = _SITE_PATH.fullmatch(redirect) and not redirect.startswith("/register")
        return RedirectResponse(redirect if back else "/home")
    return templates.TemplateResponse(request, "register.html", {"mode": await accounts.register_mode()})


@router.get("/home")
async def home(request: Request, current_user: UserDB = Depends(require_web_login)):
    player_id = current_user.player_id

    try:
        all_players = await get_players(active=True)
    except Exception:
        all_players = []
    player_lookup = {p['playerId']: p for p in all_players}

    try:
        active_decks = await get_decks(active=True)
        try:
            deck_art_map = await get_deck_commander_art_map()
            for d in active_decks:
                d.update(deck_art_map.get(d['deckId'], {}))
        except Exception:
            deck_art_map = {}
    except Exception:
        active_decks = []
        deck_art_map = {}

    try:
        fav_card_art_map = await get_player_favorite_card_art_map()
    except Exception:
        fav_card_art_map = {}

    try:
        elo_players = await get_player_elo_ratings()
        if elo_players and all_players:
            active_ids = {p['playerId'] for p in all_players}
            elo_players = [p for p in elo_players if p['playerId'] in active_ids]
            for entry in elo_players:
                info = player_lookup.get(entry['playerId'], {})
                color_identity = info.get('favoriteColorIdentity')
                entry['favoriteColorIdentity'] = list(color_identity) if color_identity else None
                entry['displayName'] = info.get('displayName')
                entry['favoriteCardName'] = info.get('favoriteCardName')
                entry['favoriteCardScryfallId'] = info.get('favoriteCardScryfallId')
                entry['favoriteCardArtFocusX'] = info.get('favoriteCardArtFocusX')
                entry['favoriteCardArtFocusY'] = info.get('favoriteCardArtFocusY')
                entry['favoriteCardFace'] = info.get('favoriteCardFace')
                entry.update(fav_card_art_map.get(entry['playerId'], {}))
    except Exception:
        elo_players = []

    try:
        deck_lb = await get_decks_leaderboard()
        if deck_lb and active_decks:
            deck_lookup = {d['deckId']: d for d in active_decks}
            try:
                c2_map = await get_deck_commander2_map()
            except Exception:
                c2_map = {}
            for category in deck_lb.values():
                for entry in category:
                    deck_info = deck_lookup.get(entry.get('deckId'), {})
                    entry['colorIdentity'] = deck_info.get('colorIdentity')
                    entry['gameFormatCode'] = deck_info.get('gameFormatCode')
                    entry['ownerName'] = deck_info.get('ownerName')
                    entry['ownerDisplayName'] = deck_info.get('ownerDisplayName')
                    entry['commanderArtist'] = deck_info.get('commanderArtist')
                    entry['commander2Artist'] = deck_info.get('commander2Artist')
                    entry['commanderSetCode'] = deck_info.get('commanderSetCode')
                    entry['commander2SetCode'] = deck_info.get('commander2SetCode')
                    entry['commanderArtUrl'] = deck_info.get('commanderArtUrl')
                    entry['commander2ArtUrl'] = deck_info.get('commander2ArtUrl')
                    entry.update(c2_map.get(entry.get('deckId'), {}))
    except Exception:
        deck_lb = None

    viewer_info = player_lookup.get(player_id, {})
    # get_players_by_id()/get_players() always compute displayName for any row they return, so the
    # old playerName fallback is only reachable if player_lookup has no entry at all (e.g. player_id
    # is None for an admin-only account with no linked Player) - current_user.username covers that.
    viewer_name = viewer_info.get('displayName') or current_user.username

    # Everything below is scoped to the signed-in player - APIUsers not linked to a Player (rare,
    # mostly admin-only accounts) simply skip it; home.html shows a single notice banner instead.
    my_stats = None
    my_recent_games = []
    if player_id:
        rank = of_total = my_elo = None
        if elo_players:
            of_total = len(elo_players)
            for i, p in enumerate(elo_players):
                if p['playerId'] == player_id:
                    rank, my_elo = i + 1, p['elo']
                    break
        if my_elo is None:
            my_elo = player_lookup.get(player_id, {}).get('elo')

        win_rate_30d = None
        games_logged = win_rate_alltime = my_deck_count = None
        try:
            player_stats = await Player().get_player_stats(player_id)
            win_rate_30d = _parse_percent((player_stats or {}).get('recentGames', {}).get('winRate'))
            games_logged = (player_stats or {}).get('allTime', {}).get('gamesPlayed')
            win_rate_alltime = _parse_percent((player_stats or {}).get('allTime', {}).get('winRate'))
            my_deck_count = (player_stats or {}).get('deckCount', {}).get('active')
        except Exception:
            pass

        win_streak = None
        try:
            overview = await get_players_overview_leaderboard()
            my_overview = next((r for r in overview if r['playerId'] == player_id), None)
            if my_overview:
                win_streak = my_overview['currentStreak']
        except Exception:
            pass

        my_stats = {
            "elo": my_elo, "rank": rank, "ofTotal": of_total,
            "winRate30d": win_rate_30d, "winStreak": win_streak,
            "gamesLogged": games_logged, "winRateAllTime": win_rate_alltime,
            "deckCount": my_deck_count,
        }

        try:
            games_resp = await games_list(1, 6, completed=True, player_id=[player_id])
            my_recent_games = games_resp.get("games", []) if isinstance(games_resp, dict) else []
            _merge_winner_art(my_recent_games, deck_art_map)
        except Exception:
            my_recent_games = []

    try:
        event_lists = await _event_lists()
    except Exception:
        event_lists = {'live': [], 'upcoming': []}
    today = date.today()
    upcoming = [e for e in event_lists['upcoming'] if not e['startDate'] or e['startDate'] >= today]
    tonight = next((e for e in event_lists['live'] + upcoming if e['startDate'] == today), None)

    return templates.TemplateResponse(request, "home.html", {
        "events_strip": (event_lists['live'] + upcoming)[:4],
        "tonight_event": tonight,
        "current_user": current_user,
        "viewer_name": viewer_name,
        "store_name": cf.get_store_name(),
        "elo_players": elo_players,
        "deck_lb": deck_lb,
        "my_stats": my_stats,
        "my_recent_games": my_recent_games,
        "mine": request.cookies.get("mine") == "1",
    })


@guest_router.get("/games")
async def games(request: Request, page: int = 1,
                player_id: list[int] = Query(default=[]), deck_id: list[int] = Query(default=[]),
                date_days: int = None, outcome: str = None, game_format_id: int = None,
                current_user: UserDB | None = Depends(optional_web_user)):
    import math
    page_size = 10
    page = max(1, page)
    mine, mine_player_id, effective_player_ids = _resolve_mine_state(request, current_user, player_id)
    try:
        response = await games_list(page, page_size, completed=True,
                                    player_id=effective_player_ids, deck_id=deck_id,
                                    date_days=date_days, outcome=outcome,
                                    game_format_id=game_format_id)
        game_list = response.get("games", []) if isinstance(response, dict) else []
        try:
            _merge_winner_art(game_list, await get_deck_commander_art_map())
        except Exception:
            pass
    except Exception:
        game_list = []
    try:
        count_resp = await games_count(completed=True,
                                       player_id=effective_player_ids, deck_id=deck_id,
                                       date_days=date_days, outcome=outcome,
                                       game_format_id=game_format_id)
        total_games = count_resp.get("count", 0) if isinstance(count_resp, dict) else 0
    except Exception:
        total_games = len(game_list)
    total_pages = max(1, math.ceil(total_games / page_size))
    page = min(page, total_pages)

    try:
        formats = await get_formats()
    except Exception:
        formats = []

    try:
        all_players = await get_players(active=True)
    except Exception:
        all_players = []

    try:
        all_decks = await get_decks(active=True)
    except Exception:
        all_decks = []

    # Resolve each selected ID to a display label for chip hydration on full page load
    # (falls back to the raw ID if the player/deck isn't in the active list, e.g. inactive).
    # The "Mine" player (if any) is kept out of the regular chip list and surfaced separately
    # as filter_mine, so the mobile active-filter strip can render it as a removable
    # "Mine: <name>" tag ahead of the ordinary Player chips instead of an indistinguishable one.
    players_by_id = {p["playerId"]: p.get("displayName") or p["playerName"] for p in all_players}
    decks_by_id = {d["deckId"]: d["name"] for d in all_decks}
    filter_players = [{"id": pid, "label": players_by_id.get(pid, str(pid))} for pid in player_id
                      if pid != mine_player_id]
    filter_decks = [{"id": did, "label": decks_by_id.get(did, str(did))} for did in deck_id]
    filter_mine = {"id": mine_player_id, "label": players_by_id.get(mine_player_id, "")} if mine_player_id else None

    response = templates.TemplateResponse(request, "games.html", {
        "games": game_list,
        "total_games": total_games,
        "page": page,
        "total_pages": total_pages,
        "formats": formats,
        "all_players": all_players,
        "all_decks": all_decks,
        "filter_players": filter_players,
        "filter_decks": filter_decks,
        "filter_date_days": date_days,
        "filter_outcome": outcome,
        "filter_game_format_id": game_format_id,
        "mine": mine,
        "filter_mine": filter_mine,
        "viewer_player_id": current_user.player_id if current_user else None,
        "store_name": cf.get_store_name(),
    })
    _set_mine_cookie(response, mine)
    return response


@guest_router.get("/api/search")
async def web_search(request: Request, q: str = "", current_user: UserDB | None = Depends(optional_web_user)):
    """Backs the mobile shell's search sheet. Deliberately small — top ~5 matches per type,
    substring-matched over the same in-memory lists /decks and /players already page over.
    This app has no full-text index and doesn't need one at LGS scale."""
    term = q.strip().lower()
    if not term:
        return {"results": []}
    mine, mine_player_id, _ = _resolve_mine_state(request, current_user, [])

    results = []
    try:
        all_players = await get_players(active=True)
        matches = [p for p in all_players if term in (p.get("displayName") or p["playerName"]).lower()]
        for p in matches[:5]:
            label = p.get("displayName") or p["playerName"]
            results.append({"type": "player", "id": p["playerId"], "label": label, "sub": "Player", "url": f"/players/{p['playerId']}"})
    except Exception:
        pass

    try:
        all_decks = await get_decks(active=True)
        if mine and mine_player_id:
            all_decks = [d for d in all_decks if d.get("ownerId") == mine_player_id]
        matches = [d for d in all_decks if term in (d.get("name") or "").lower()]
        for d in matches[:5]:
            results.append({"type": "deck", "id": d["deckId"], "label": d["name"], "sub": d.get("ownerDisplayName") or d.get("ownerName") or "", "url": f"/decks/{d['deckId']}"})
    except Exception:
        pass

    try:
        game_player_ids = [mine_player_id] if (mine and mine_player_id) else []
        resp = await games_list(1, 5, search=q.strip(), completed=True, player_id=game_player_ids)
        for g in resp.get("games", []):
            winner = next((p for p in g.get("players", []) if p.get("deckId") == g.get("winningDeckId")), None)
            label = f"Game #{g['gameId']}" + (f" · {winner['deckName']}" if winner and winner.get("deckName") else "")
            results.append({"type": "game", "id": g["gameId"], "label": label, "sub": g.get("createDate") or "", "url": f"/games/{g['gameId']}"})
    except Exception:
        pass

    return {"results": results}


@router.get("/games/create")
async def game_create(request: Request):
    await central_sync.pull_latest_before_game_start()
    formats = await get_formats()
    return templates.TemplateResponse(request, "game_create.html", {
        "formats": formats,
    })


@router.get("/games/{game_id}/edit", dependencies=[Depends(require_web_access("games", "edit"))])
async def game_edit_page(request: Request, game_id: int):
    from API.routers.elimination_methods import get_elimination_methods
    import API.handlers.sql_handler as sql_h

    try:
        game = await game_by_id(game_id)
        if hasattr(game, 'status_code'):
            game = None
    except Exception:
        game = None

    if game:
        gt = game.get('gameTime')
        if gt is not None:
            if hasattr(gt, 'hour'):
                game['gameTime'] = gt.hour * 60 + gt.minute
            else:
                try:
                    parts = str(gt).split(':')
                    game['gameTime'] = int(parts[0]) * 60 + int(parts[1])
                except (ValueError, IndexError):
                    game['gameTime'] = None

        if 'gameDetails' in game:
            game['players'] = [
                {'gameDetailId': d['gameDetailId'], **d['deck'], **d['player'], **d['game']}
                for d in game['gameDetails']
            ]

        detail_rows = await sql_h.select(
            "SELECT gd.ID, gd.EliminationMethodID FROM GameDetails gd WHERE gd.GameID = ? ORDER BY gd.ID",
            headers=['gameDetailId', 'eliminationMethodId'], params=(game_id,)
        )
        elim_by_detail = {r['gameDetailId']: r['eliminationMethodId'] for r in detail_rows}
        for p in game.get('players', []):
            p['eliminationMethodId'] = elim_by_detail.get(p.get('gameDetailId'))

    # Players joined with their APIUser username so the edit form can show
    # "RealName (apiUsername)" for easier identification
    all_players = await sql_h.select("""
        SELECT p.PlayerID, p.PlayerName, u.Username, p.RealName
        FROM Players p
        LEFT JOIN APIUsers u ON u.PlayerID = p.PlayerID
        WHERE p.Active = ?
        ORDER BY p.PlayerName, p.PlayerID, u.UserID
    """, headers=['playerId', 'playerName', 'apiUsername', 'realName'], params=(True,))
    for p in all_players:
        p['displayName'] = compose_display_name(p['realName'], p['apiUsername'], p['playerName'])

    decks = await get_decks(active=True)
    formats = await get_formats()

    all_em = await get_elimination_methods()
    seen_em = set()
    elimination_methods = []
    for em in all_em:
        if em['eliminationMethodId'] not in seen_em:
            seen_em.add(em['eliminationMethodId'])
            elimination_methods.append(em)

    return templates.TemplateResponse(request, "game_edit.html", {
        "game": game,
        "game_id": game_id,
        "all_players": all_players,
        "formats": formats,
        "all_decks": decks,
        "elimination_methods": elimination_methods,
    })


@guest_router.get("/games/{game_id}")
async def game_detail(request: Request, game_id: int):
    try:
        game = await game_by_id(game_id)
        if hasattr(game, 'status_code'):
            game = None
    except Exception:
        game = None

    if game:
        gt = game.get('gameTime')
        if gt is not None:
            if hasattr(gt, 'hour'):
                game['gameTime'] = gt.hour * 60 + gt.minute
            else:
                try:
                    parts = str(gt).split(':')
                    game['gameTime'] = int(parts[0]) * 60 + int(parts[1])
                except (ValueError, IndexError):
                    game['gameTime'] = None

        if 'gameDetails' in game:
            game['players'] = [
                {'gameDetailId': d['gameDetailId'], **d['deck'], **d['player'], **d['game']}
                for d in game['gameDetails']
            ]

        for p in game.get('players', []):
            if p.get('turnOrder') is None:
                p['turnOrder'] = 0

        # Normalize the format's lethal thresholds once so both this reconciliation pass and the
        # template read the same effective value instead of each re-deriving their own fallback.
        game['maxCommanderDamage'] = game.get('maxCommanderDamage') or 21
        game['maxPoisonCounters'] = game.get('maxPoisonCounters') or 10

        # Reconcile life/poison against the elimination method before anything downstream reads
        # them — manual game-log entry is often imprecise (a player's final tick isn't always
        # recorded exactly), but the elimination method itself tells us what must be true.
        # Display-only: never written back to the DB.
        for p in game.get('players', []):
            method_id = p.get('eliminationMethodId')
            if method_id in _ELIM_METHODS_LIFE_ZERO:
                p['lifeTotal'] = min(p.get('lifeTotal') or 0, 0)
            elif method_id == _ELIM_METHOD_POISON_COUNTERS:
                p['poisonCounters'] = max(p.get('poisonCounters') or 0, game['maxPoisonCounters'])

        deck_to_player = {p['deckId']: p['playerId'] for p in game.get('players', [])}

        winner = next((p for p in game.get('players', []) if p.get('deckId') == game.get('winningDeckId')), None)
        if winner:
            # Always set, so the template's "is not none" check sees None rather than a missing key.
            winner['marginOfVictory'] = None
        if winner and winner.get('lifeTotal') is not None:
            # Against the players who lost, so a 2HG winner isn't measured against a teammate.
            others_life = [p['lifeTotal'] for p in game.get('players', [])
                           if not p.get('won') and p.get('lifeTotal') is not None]
            if others_life:
                winner['marginOfVictory'] = winner['lifeTotal'] - max(others_life)

        cmd_dmg = _build_damage_matrix(game.get('players', []), 'commanderDamage')
        if cmd_dmg:
            game['commanderDamage'] = cmd_dmg
        combat_dmg = _build_damage_matrix(game.get('players', []), 'combatDamage')
        if combat_dmg:
            game['combatDamage'] = combat_dmg
        poison_dmg = _build_damage_matrix(game.get('players', []), 'poisonDamage')
        if poison_dmg:
            game['poisonDamage'] = poison_dmg

        try:
            turns_data = await game_turns_by_game(game_id)
            turns = turns_data.get('turns', [])
        except Exception:
            turns = []

        if turns:
            turns_sorted = sorted(turns, key=lambda t: t['turnId'])
            game['totalTurns'] = max(t['turnNumber'] for t in turns_sorted)

            def _turn_minutes(t_str):
                if not t_str:
                    return None
                parts = t_str.split(':')
                try:
                    if len(parts) == 3:
                        return round(int(parts[0]) * 60 + int(parts[1]) + int(parts[2]) / 60, 1)
                    if len(parts) == 2:
                        return round(int(parts[0]) + int(parts[1]) / 60, 1)
                except (ValueError, TypeError):
                    pass
                return None

            lengths = [_turn_minutes(t.get('gameTurnTime')) for t in turns_sorted]
            if any(l is not None for l in lengths):
                game['turnLengths'] = [l for l in lengths if l is not None]

            player_by_deck = {p['deckId']: p for p in game.get('players', [])}
            deck_ids = [p['deckId'] for p in game.get('players', [])]
            life_by_turn = {did: [None] * len(turns_sorted) for did in deck_ids}
            turn_labels = []
            turn_active_deck_ids = []
            deck_turn_times: dict = {}
            last_cumulative_damage: dict = {}
            damage_type_totals_by_turn: dict = {}
            damage_type_names: dict = {}
            first_blood_turn = None
            alpha_strike = None
            for i, turn in enumerate(turns_sorted):
                deck_name = turn.get('deckName') or player_by_deck.get(turn['deckId'], {}).get('deckName', '')
                label = f"T{turn['turnNumber']} ({_deck_abbr(deck_name)})"
                turn_labels.append(label)
                turn_active_deck_ids.append(turn['deckId'])
                t_min = _turn_minutes(turn.get('gameTurnTime'))
                if t_min is not None:
                    deck_turn_times.setdefault(turn['deckId'], []).append(t_min)
                elim_this_turn = []
                for state in turn.get('playerStates', []):
                    did = state['deckId']
                    if did in life_by_turn:
                        life_by_turn[did][i] = state['lifeTotal']
                    if state.get('isEliminated') and did in player_by_deck:
                        p = player_by_deck[did]
                        if p.get('eliminatedTurn') is None:
                            p['eliminatedTurn'] = turn['turnNumber']
                            elim_this_turn.append(did)

                # First Blood / Alpha Strike / damage-by-type: GameTurnDamage stores running
                # cumulative damage per (source, target, damageType) triple, so diff against the
                # last-seen value for that triple to get the actual damage dealt this turn.
                turn_damage_total = 0
                turn_deltas_by_target: dict = {}
                for de in turn.get('damageEvents', []):
                    key = (de['sourceDeckId'], de['targetDeckId'], de['damageTypeId'])
                    prev = last_cumulative_damage.get(key, 0)
                    delta = de['cumulativeDamage'] - prev
                    last_cumulative_damage[key] = de['cumulativeDamage']
                    if delta <= 0:
                        continue
                    turn_damage_total += delta
                    turn_deltas_by_target.setdefault(de['targetDeckId'], []).append((de['sourceDeckId'], delta))
                    type_id = de['damageTypeId']
                    if type_id not in damage_type_totals_by_turn:
                        damage_type_totals_by_turn[type_id] = [0] * len(turns_sorted)
                    damage_type_totals_by_turn[type_id][i] += delta
                    damage_type_names[type_id] = de['damageType']
                if turn_damage_total > 0:
                    if first_blood_turn is None:
                        first_blood_turn = turn
                    if alpha_strike is None or turn_damage_total > alpha_strike['amount']:
                        alpha_strike = {'turn': turn, 'amount': turn_damage_total}

                # Attribute each elimination this turn to whichever opponent dealt it the
                # most damage this turn — EliminatedByID is never populated by any code path
                # (confirmed empty across the live DB), so derive it from GameTurnDamage instead.
                for did in elim_this_turn:
                    candidates = turn_deltas_by_target.get(did, [])
                    if not candidates:
                        continue
                    best_source, _ = max(candidates, key=lambda c: c[1])
                    killer = player_by_deck.get(best_source)
                    if killer:
                        p = player_by_deck[did]
                        p['eliminatedByDeckId'] = best_source
                        p['eliminatedByPlayerId'] = killer.get('playerId')
                        p['eliminatedByPlayerName'] = killer.get('playerName')
                        p['eliminatedByPlayerDisplayName'] = killer.get('displayName') or killer.get('playerName')
                        p['eliminatedByDeckName'] = killer.get('deckName')

            for did, times in deck_turn_times.items():
                if did in player_by_deck:
                    player_by_deck[did]['avgTurnTime'] = round(sum(times) / len(times), 1)
                    player_by_deck[did]['totalTurnTime'] = round(sum(times), 1)

            if first_blood_turn is not None:
                fb_player = player_by_deck.get(first_blood_turn['deckId'])
                if fb_player:
                    game['firstBlood'] = {
                        'turnNumber': first_blood_turn['turnNumber'],
                        'deckId': first_blood_turn['deckId'],
                        'deckName': fb_player.get('deckName'),
                        'playerName': fb_player.get('playerName'),
                        'playerDisplayName': fb_player.get('displayName') or fb_player.get('playerName'),
                    }

            if alpha_strike is not None:
                as_player = player_by_deck.get(alpha_strike['turn']['deckId'])
                if as_player:
                    game['alphaStrike'] = {
                        'turnNumber': alpha_strike['turn']['turnNumber'],
                        'deckId': alpha_strike['turn']['deckId'],
                        'deckName': as_player.get('deckName'),
                        'playerName': as_player.get('playerName'),
                        'playerDisplayName': as_player.get('displayName') or as_player.get('playerName'),
                        'amount': alpha_strike['amount'],
                    }

            if winner and winner.get('deckId') in life_by_turn:
                winner_life_values = [v for v in life_by_turn[winner['deckId']] if v is not None]
                if winner_life_values and winner.get('lifeTotal') is not None:
                    comeback = winner['lifeTotal'] - min(winner_life_values)
                    if comeback > 0:
                        winner['comebackMargin'] = comeback

            if damage_type_totals_by_turn:
                # labels come from game.turnLabels (set below alongside lifeByTurn) — both are
                # always populated together whenever turns exist, so there's one shared list
                # instead of a second copy of the same per-turn labels.
                game['damageByType'] = {
                    'series': [
                        {'damageTypeId': tid, 'name': damage_type_names.get(tid, f'Type {tid}'), 'values': damage_type_totals_by_turn[tid]}
                        for tid in sorted(damage_type_totals_by_turn.keys())
                    ],
                }

            events = []
            for p in game.get('players', []):
                if p.get('eliminatedTurn') is not None:
                    text = f"{p.get('displayName') or p.get('playerName')} eliminated ({p.get('deckName')})"
                    subtext_parts = []
                    method = p.get('eliminationMethod')
                    if method:
                        method_text = f"Eliminated by {method}"
                        card = p.get('eliminationCardName')
                        if card:
                            method_text += f" ({card})"
                        subtext_parts.append(method_text)
                    killer_name = p.get('eliminatedByPlayerDisplayName') or p.get('eliminatedByPlayerName')
                    if killer_name:
                        subtext_parts.append(f"dealt by {killer_name}")
                    subtext = ' — '.join(subtext_parts) if subtext_parts else None
                    events.append({
                        'turn': p['eliminatedTurn'], 'type': 'elimination', 'text': text,
                        'subtext': subtext, 'playerId': p.get('playerId'),
                    })
            if winner:
                events.append({
                    'turn': game['totalTurns'], 'type': 'victory',
                    'text': f"{winner.get('displayName') or winner.get('playerName')} wins the game! ({winner.get('deckName')})",
                    'subtext': None, 'playerId': winner.get('playerId'),
                })
            if events:
                events.sort(key=lambda e: e['turn'])
                game['events'] = events

            if life_by_turn:
                game['lifeByTurn'] = life_by_turn
                game['turnLabels'] = turn_labels
                game['turnActiveDeckIds'] = turn_active_deck_ids

        # Commander Damage elimination reconciliation: if a player died to commander damage,
        # some single commander's cumulative damage against them must have reached the lethal
        # threshold, even if the recorded matrix cell undershoots it. Prefer the turn-derived
        # killer when available; otherwise assume it was whichever dealer already has the
        # highest recorded commander damage against this player. Display-only.
        if game.get('commanderDamage'):
            cmd_lethal = game['maxCommanderDamage']
            for p in game.get('players', []):
                if p.get('eliminationMethodId') != _ELIM_METHOD_COMMANDER_DAMAGE:
                    continue
                row = game['commanderDamage'].get(p['deckId'], {})
                killer_deck_id = p.get('eliminatedByDeckId') or (max(row, key=row.get) if row else None)
                if killer_deck_id is not None:
                    game['commanderDamage'].setdefault(p['deckId'], {})[killer_deck_id] = max(row.get(killer_deck_id, 0), cmd_lethal)

    game_event = None
    if game:
        try:
            from API.handlers.tournaments import game_event as find_game_event
            game_event = await find_game_event(game_id)
        except Exception as exc:
            logger.error(f"game_detail | GameID={game_id} | event chip: {exc}")

    return templates.TemplateResponse(request, "game_detail.html", {"game": game, "game_id": game_id, "game_event": game_event})


_DECK_LB_CATEGORIES = {
    "mostWins":    {"label": "Most Wins",   "icon": "🏆", "field": "winCount",   "header": "Wins"},
    "winRate":     {"label": "Win Rate",    "icon": "📈", "field": "winRate",    "header": "Win Rate"},
    "gamesPlayed": {"label": "Most Played", "icon": "🎮", "field": "gamesCount", "header": "Games"},
}


@guest_router.get("/deck-leaderboard")
async def deck_leaderboard(request: Request, cat: str = "mostWins", active: bool = True):
    if cat not in _DECK_LB_CATEGORIES:
        cat = "mostWins"

    try:
        lb_data = await get_decks_leaderboard()
    except Exception:
        lb_data = {}

    try:
        all_decks = await get_decks(active=False)
        active_ids = {d["deckId"] for d in all_decks if d.get("active")}
        deck_lookup = {d["deckId"]: d for d in all_decks}
    except Exception:
        active_ids = set()
        deck_lookup = {}

    rows = lb_data.get(cat, []) if lb_data else []
    if active and active_ids:
        rows = [r for r in rows if r.get("deckId") in active_ids]

    for r in rows:
        deck_info = deck_lookup.get(r.get("deckId"), {})
        r["ownerName"] = deck_info.get("ownerName")
        r["ownerDisplayName"] = deck_info.get("ownerDisplayName")
        # Identity ring / color dots on each row
        r.setdefault("colorIdentity", deck_info.get("colorIdentity"))

    try:
        c2_map = await get_deck_commander2_map()
        for r in rows:
            r.update(c2_map.get(r.get("deckId"), {}))
    except Exception:
        pass
    try:
        deck_art_map = await get_deck_commander_art_map()
        for r in rows:
            r.update(deck_art_map.get(r.get("deckId"), {}))
    except Exception:
        pass

    return templates.TemplateResponse(request, "deck_leaderboard.html", {
        "categories": _DECK_LB_CATEGORIES,
        "current_cat": cat,
        "active_only": active,
        "rows": rows,
        "cat_info": _DECK_LB_CATEGORIES[cat],
    })


_LB_CATEGORIES = {
    "overview":                {"label": "Overview",              "icon": "🏆"},
    "elo":                     {"label": "ELO Rating",           "icon": "🎯", "field": "elo",                 "header": "ELO"},
    "commanderDamageDealt":    {"label": "CMD Damage Dealt",     "icon": "⚔️", "field": "damageDealt",         "header": "Damage Dealt"},
    "commanderDamageReceived": {"label": "CMD Damage Received",  "icon": "🛡️", "field": "damageReceived",      "header": "Damage Received"},
    "poisonCounters":          {"label": "Poison Counters",      "icon": "☠️", "field": "totalPoisonCounters", "header": "Poison"},
    "endingLifeTotal":         {"label": "Highest Life Total",   "icon": "❤️", "field": "highestLifeTotal",    "header": "Life Total"},
}

# The Overview tab merges these 4 stats into one row per player (rank medal, movement badge,
# all stats together, expandable last-5-games) instead of the old one-stat-per-page layout -
# `sub` picks which stat currently drives sort order. See LEADERBOARD_IMPLEMENTATION.md.
_LB_OVERVIEW_SORTS = {
    "mostWins":    {"label": "Total Wins",   "icon": "🏆"},
    "winRate":     {"label": "Win Rate",     "icon": "📈"},
    "gamesPlayed": {"label": "Games Played", "icon": "🎮"},
    "winStreak":   {"label": "Win Streak",   "icon": "🔥"},
}
_OVERVIEW_SORT_FIELDS = {
    "mostWins":    ("wins", "priorWins"),
    "winRate":     ("winRate", "priorWinRate"),
    "gamesPlayed": ("gamesPlayed", "priorGamesPlayed"),
    "winStreak":   ("currentStreak", "priorCurrentStreak"),
}


def _rank_overview_rows(rows: list[dict], sub: str) -> list[dict]:
    """Assigns current rank (sorted by the active `sub` stat) and a rankMovement delta against
    each player's prior snapshot value for that same stat - positive means moved up."""
    field, prior_field = _OVERVIEW_SORT_FIELDS[sub]
    current_order = sorted(rows, key=lambda r: r[field], reverse=True)
    prior_order = sorted(rows, key=lambda r: r[prior_field], reverse=True)
    prior_rank = {r["playerId"]: i + 1 for i, r in enumerate(prior_order)}
    ranked = []
    for i, r in enumerate(current_order):
        rank = i + 1
        row = dict(r)
        row["rank"] = rank
        row["rankMovement"] = prior_rank.get(r["playerId"], rank) - rank
        ranked.append(row)
    return ranked


@guest_router.get("/leaderboard")
async def leaderboard(request: Request, cat: str = "overview", sub: str = "mostWins", active: bool = True):
    if cat not in _LB_CATEGORIES:
        cat = "overview"
    if sub not in _LB_OVERVIEW_SORTS:
        sub = "mostWins"

    try:
        active_players = await get_players(active=True)
        active_ids = {p["playerId"] for p in active_players}
        player_lookup = {p["playerId"]: p for p in active_players}
    except Exception:
        active_ids = set()
        player_lookup = {}

    if cat == "overview":
        try:
            rows = await get_players_overview_leaderboard()
        except Exception:
            rows = []
        if active and active_ids:
            rows = [r for r in rows if r.get("playerId") in active_ids]
        rows = _rank_overview_rows(rows, sub)
        for row in rows:
            info = player_lookup.get(row.get("playerId"), {})
            row["displayName"] = info.get("displayName")
            row["favoriteCardScryfallId"] = info.get("favoriteCardScryfallId")
            row["favoriteCardArtFocusX"] = info.get("favoriteCardArtFocusX")
            row["favoriteCardArtFocusY"] = info.get("favoriteCardArtFocusY")
            row["favoriteCardFace"] = info.get("favoriteCardFace")
            row["favoriteColorIdentity"] = info.get("favoriteColorIdentity")
    elif cat == "elo":
        try:
            rows = await get_player_elo_ratings()
        except Exception:
            rows = []
        for row in rows:
            info = player_lookup.get(row.get("playerId"), {})
            row["displayName"] = info.get("displayName")
            row["favoriteCardName"] = info.get("favoriteCardName")
            row["favoriteCardScryfallId"] = info.get("favoriteCardScryfallId")
            row["favoriteCardArtFocusX"] = info.get("favoriteCardArtFocusX")
            row["favoriteCardArtFocusY"] = info.get("favoriteCardArtFocusY")
            row["favoriteCardFace"] = info.get("favoriteCardFace")
            row["favoriteColorIdentity"] = info.get("favoriteColorIdentity")
        if active and active_ids:
            rows = [r for r in rows if r.get("playerId") in active_ids]
    else:
        try:
            lb_data = await get_players_leaderboard()
        except Exception:
            lb_data = {}
        rows = lb_data.get(cat, []) if lb_data else []
        for row in rows:
            info = player_lookup.get(row.get("playerId"), {})
            row["displayName"] = info.get("displayName")
            row["favoriteCardArtFocusX"] = info.get("favoriteCardArtFocusX")
            row["favoriteCardArtFocusY"] = info.get("favoriteCardArtFocusY")
            row["favoriteCardFace"] = info.get("favoriteCardFace")
            row["favoriteColorIdentity"] = info.get("favoriteColorIdentity")
        if active and active_ids:
            rows = [r for r in rows if r.get("playerId") in active_ids]

    try:
        fav_card_art_map = await get_player_favorite_card_art_map()
    except Exception:
        fav_card_art_map = {}
    for row in rows:
        row.update(fav_card_art_map.get(row.get("playerId"), {}))

    return templates.TemplateResponse(request, "leaderboard.html", {
        "categories": _LB_CATEGORIES,
        "overview_sorts": _LB_OVERVIEW_SORTS,
        "current_cat": cat,
        "current_sub": sub,
        "active_only": active,
        "rows": rows,
        "cat_info": _LB_CATEGORIES[cat],
    })


@guest_router.get("/players")
async def players(request: Request, all: bool = False, page: int = 1,
                   search: str = "", color: list[str] = Query(default=[]), sort: str = "name"):
    import math
    page_size = 10
    player_list = await get_players(active=not all)
    try:
        fav_card_art_map = await get_player_favorite_card_art_map()
        for p in player_list:
            p.update(fav_card_art_map.get(p['playerId'], {}))
    except Exception:
        pass
    if search:
        term = search.lower()
        player_list = [p for p in player_list if term in (p.get('playerName') or '').lower()]
    if color:
        color_set = set(color)
        player_list = [p for p in player_list if set(p.get('favoriteColorIdentity') or []) & color_set]

    def sort_key(p):
        if sort == "recent":
            raw = p.get('lastGameDate')
            try:
                return -datetime.strptime(raw, '%m-%d-%Y').toordinal() if raw else 0
            except ValueError:
                return 0
        if sort == "elo":
            return -(p.get('elo') or 0)
        return (p.get('playerName') or '').lower()
    player_list.sort(key=sort_key)
    for p in player_list:
        last_game = _parse_game_date(p.get('lastGameDate'))
        if last_game:
            p['lastGameDate'] = f"{last_game:%b %d, %Y}"

    total = len(player_list)
    total_pages = max(1, math.ceil(total / page_size))
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size
    color_identities = await get_color_identities()
    return templates.TemplateResponse(request, "players.html", {
        "players": player_list[start:start + page_size],
        "show_all": all,
        "total_players": total,
        "page": page,
        "total_pages": total_pages,
        "color_identities": color_identities,
        "search": search,
        "filter_colors": color,
        "filter_sort": sort,
        "store_name": cf.get_store_name(),
    })


@router.get("/players/{player_id}/edit")
async def player_edit(request: Request, player_id: int, user=Depends(require_web_login)):
    player = await get_players_by_id(player_id)
    color_identities = await get_color_identities()
    own_profile = user.player_id == int(player_id)
    return templates.TemplateResponse(request, "player_edit.html", {
        # Saving a display name renames the signed-in account (PATCH /api/users/me), so staff editing
        # someone else's profile only see theirs.
        "own_profile": own_profile,
        "email_status": await accounts.email_status(user.id) if own_profile else None,
        "email_works": mail.is_set_up(),
        "player": player,
        "color_identities": color_identities,
    })


@guest_router.get("/players/{player_id}")
async def player_detail(request: Request, player_id: int):
    try:
        player = await get_players_by_id(player_id)
    except HTTPException as e:
        if e.status_code != 404:
            raise
        return templates.TemplateResponse(request, "player_detail.html", {"player": None, "player_id": player_id}, status_code=404)
    stats = await Player().get_player_stats(player_id)
    most_played = await get_player_most_played(player_id, page_size=10)
    try:
        deck_art_map = await get_deck_commander_art_map()
    except Exception:
        deck_art_map = {}
    if most_played:
        player_decks = await get_decks(active=False)
        deck_map = {d['deckId']: d for d in player_decks}
        try:
            c2_map = await get_deck_commander2_map()
        except Exception:
            c2_map = {}
        for entry in most_played:
            deck_info = deck_map.get(entry['deckId'], {})
            entry['colorIdentity'] = deck_info.get('colorIdentity') or []
            # The Vault's creature deck cards show the format chip and description text box
            entry['gameFormatCode'] = deck_info.get('gameFormatCode')
            entry['description'] = deck_info.get('description')
            entry.update(c2_map.get(entry['deckId'], {}))
            entry.update(deck_art_map.get(entry['deckId'], {}))
    recent_games = await games_list(1, 60, completed=True, player_id=[player_id], date_days=30)
    _merge_winner_art(recent_games["games"], deck_art_map)
    return templates.TemplateResponse(request, "player_detail.html", {
        "player": player,
        "stats": stats,
        "most_played": most_played,
        "recent_games_full": recent_games["games"],
    })


@guest_router.get("/decks")
async def decks(request: Request, all: bool = False, page: int = 1,
                 player_id: list[int] = Query(default=[]), deck_id: list[int] = Query(default=[]),
                 format_id: list[int] = Query(default=[]), color: list[str] = Query(default=[]),
                 sort: str = "name", current_user: UserDB | None = Depends(optional_web_user)):
    import math
    page_size = 20
    mine, mine_player_id, effective_player_ids = _resolve_mine_state(request, current_user, player_id)
    deck_list = await get_decks(active=not all)
    if effective_player_ids:
        player_set = set(effective_player_ids)
        deck_list = [d for d in deck_list if d.get('ownerId') in player_set]
    if deck_id:
        deck_set = set(deck_id)
        deck_list = [d for d in deck_list if d.get('deckId') in deck_set]
    if format_id:
        deck_list = [d for d in deck_list if d.get('gameFormatId') in format_id]
    if color:
        color_set = set(color)
        deck_list = [d for d in deck_list if set(d.get('colorIdentity') or []) & color_set]

    def sort_key(d):
        if sort == "winrate":
            games = d.get('gamesCount') or 0
            return -((d.get('winCount') or 0) / games) if games else 1
        if sort == "games":
            return -(d.get('gamesCount') or 0)
        if sort == "owner":
            return (d.get('ownerName') or '').lower()
        return (d.get('name') or '').lower()
    deck_list.sort(key=sort_key)

    total = len(deck_list)
    total_pages = max(1, math.ceil(total / page_size))
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size
    try:
        formats = await get_formats()
    except Exception:
        formats = []

    try:
        all_players = await get_players(active=True)
    except Exception:
        all_players = []

    try:
        all_decks = await get_decks(active=True)
    except Exception:
        all_decks = []

    # Resolve each selected ID to a display label for chip hydration on full page load
    # (falls back to the raw ID if the player/deck isn't in the active list, e.g. inactive).
    # As on /games, the "Mine" player stays out of the Player chips: as one, they'd still be
    # selected after "Mine" is turned off.
    players_by_id = {p["playerId"]: p.get("displayName") or p["playerName"] for p in all_players}
    decks_by_id = {d["deckId"]: d["name"] for d in all_decks}
    filter_players = [{"id": pid, "label": players_by_id.get(pid, str(pid))} for pid in player_id
                      if pid != mine_player_id]
    filter_decks = [{"id": did, "label": decks_by_id.get(did, str(did))} for did in deck_id]
    filter_mine = {"id": mine_player_id, "label": players_by_id.get(mine_player_id, "")} if mine_player_id else None

    page_decks = deck_list[start:start + page_size]
    try:
        c2_map = await get_deck_commander2_map()
        for d in page_decks:
            d.update(c2_map.get(d["deckId"], {}))
    except Exception:
        pass
    try:
        deck_art_map = await get_deck_commander_art_map()
        for d in page_decks:
            d.update(deck_art_map.get(d["deckId"], {}))
    except Exception:
        pass

    response = templates.TemplateResponse(request, "decks.html", {
        "decks": page_decks,
        "show_all": all,
        "total_decks": total,
        "page": page,
        "total_pages": total_pages,
        "formats": formats,
        "filter_format_ids": format_id,
        "filter_colors": color,
        "filter_sort": sort,
        "all_players": all_players,
        "all_decks": all_decks,
        "filter_players": filter_players,
        "filter_decks": filter_decks,
        "mine": mine,
        "filter_mine": filter_mine,
        "store_name": cf.get_store_name(),
    })
    _set_mine_cookie(response, mine)
    return response


@guest_router.get("/decks-classic")
async def decks_classic(request: Request, all: bool = False):
    deck_list = await get_decks(active=not all)
    try:
        c2_map = await get_deck_commander2_map()
        for d in deck_list:
            d.update(c2_map.get(d["deckId"], {}))
    except Exception:
        pass
    try:
        deck_art_map = await get_deck_commander_art_map()
        for d in deck_list:
            d.update(deck_art_map.get(d["deckId"], {}))
    except Exception:
        pass
    return templates.TemplateResponse(request, "decks_classic.html", {"decks": deck_list, "show_all": all})


@router.get("/decks/create")
async def deck_create(request: Request):
    player_list = await get_players(active=True)
    formats = await get_formats()
    color_identities = await get_color_identities()
    return templates.TemplateResponse(request, "decks_create.html", {"players": player_list, "formats": formats, "color_identities": color_identities})


@router.get("/decks/{deck_id}/edit")
async def deck_edit_page(request: Request, deck_id: int):
    all_decks = await get_decks(active=False)
    deck = next((d for d in all_decks if d["deckId"] == deck_id), None)
    if not deck:
        deck = await get_deck(deck_id)
    else:
        # get_decks() (the list query) doesn't carry the Commander2* columns or the commander
        # art -- see get_deck_commander2_map's docstring for why -- so pull them from get_deck()
        # (single-row, low blast radius) to pre-populate the commander sections of the edit form.
        try:
            full_deck = await get_deck(deck_id)
            for key in ('commander2Name', 'commanderArtist', 'commander2Artist', 'commander2SetCode', 'commander2ImageUrl',
                        'commanderArtUrl', 'commander2ArtUrl',
                        'commanderImageScryfallId', 'commander2ImageScryfallId'):
                deck[key] = full_deck.get(key)
        except Exception:
            pass
    player_list = await get_players(active=False)
    formats = await get_formats()
    color_identities = await get_color_identities()
    return templates.TemplateResponse(request, "deck_edit.html", {
        "deck": deck,
        "players": player_list,
        "formats": formats,
        "color_identities": color_identities,
    })


async def _deck_decklist(deck: dict, viewer: UserDB | None) -> tuple[dict | None, str | None]:
    """The deck's card list from UntappedMTG Central for its page, and a link to it there. A private
    list shows only to the deck's owner and the Admin role; anyone else gets {"hidden": True}, and
    no link (Central would only say it's private)."""
    try:
        entry = await central_decklists.for_deck(deck["deckId"])
    except Exception as exc:
        logger.error(f"Deck page: couldn't read the Central decklist for DeckID={deck['deckId']}: {exc}")
        return None, None
    if not entry:
        return None, None
    if not central_decklists.can_see(entry.get("visibility"), deck.get("ownerId"), viewer):
        return {"hidden": True}, None
    view = central_decklists.list_view(entry)
    owner = viewer is not None and viewer.player_id is not None and viewer.player_id == deck.get("ownerId")
    view["viewerIsOwner"] = owner
    url = None
    try:
        central_url = (central_sync._settings().get("central_url") or "").rstrip("/")
    except Exception:
        central_url = ""
    if central_url and view["decklistUuid"] and (view["visibility"] != "private" or owner):
        url = f"{central_url}/decklists/{view['decklistUuid']}"
    return view, url


@guest_router.get("/decks/{deck_id}")
async def deck_detail(request: Request, deck_id: int, current_user: UserDB | None = Depends(optional_web_user)):
    try:
        deck = await get_deck(deck_id)
    except HTTPException as e:
        if e.status_code != 404:
            raise
        return templates.TemplateResponse(request, "deck_detail.html", {"deck": None, "deck_id": deck_id}, status_code=404)
    decklist, decklist_url = await _deck_decklist(deck, current_user)
    stats = await Deck().get_deck_stats(deck_id)
    matchups = await get_deck_matchups(deck_id, page_size=20)

    try:
        color_map = {d["deckId"]: d["colorIdentity"] for d in await get_deck_color_map()}
        for m in (matchups or []):
            m["colorIdentity"] = color_map.get(m["deckId"], [])
    except Exception:
        pass

    modules = await build_deck_modules(deck_id)

    return templates.TemplateResponse(request, "deck_detail.html", {
        "deck": deck,
        "stats": stats,
        "matchups": matchups,
        "modules": modules,
        "decklist": decklist,
        "decklist_url": decklist_url,
    })


# ── Events ("Events" in the UI; API/handlers/tournaments.py) ──────────

def _event_list_item(t: dict, today: date) -> dict:
    """One row of an event list (macros/event.html's event_card)."""
    from API.handlers.event_view import date_label, entrant_count, rsvp_summary, rsvps_open
    from API.handlers.tournaments import limited_label
    d = t.get('startDate')
    noun = 'team' if t.get('hasTeams') else 'player'
    n = t.get('entrantCount') or 0
    if t['status'] == 'Live':
        pill = {'text': 'Live', 'kind': 'live'}
    elif t['status'] == 'Draft':
        pill = {'text': 'Upcoming' if not d or d >= today else 'Not started', 'kind': 'upcoming'}
    else:
        pill = {'text': 'Final' if t.get('champion') else 'Ended', 'kind': 'final'}
    if rsvps_open(t.get('rsvpMode'), t['status'], d, today):
        size = t['playerCount'] // 2 if t.get('hasTeams') else 1
        count = rsvp_summary(t['rsvpMode'], t['rsvpCount'], t['enteredPlayers'], n, t.get('capacity'), size)['label']
    else:
        count = entrant_count(n, noun, t.get('capacity') if t['status'] == 'Draft' else None)
    sub = ' · '.join(x for x in (date_label(d, t.get('startTime')), limited_label(t), t.get('gameFormatName'), count) if x)
    return {
        'url': f"/events/{t['tournamentId']}", 'name': t['name'], 'live': t['status'] == 'Live',
        'month': f"{d:%b}" if d else '', 'day': d.day if d else '–', 'pill': pill,
        'sub': sub + (f" · won by {t['champion']}" if t.get('champion') else ''),
        'side': None, 'status': t['status'], 'startDate': d,
        'startTime': t.get('startTime') or datetime.min.time(), 'series': t.get('seriesId'),
    }


async def _event_lists() -> dict:
    from API.handlers.event_view import group_series
    from API.handlers.tournaments import list_tournaments
    today = date.today()
    items = [_event_list_item(t, today) for t in await list_tournaments()]
    return {
        'live': [i for i in items if i['status'] == 'Live'],
        'upcoming': group_series(sorted((i for i in items if i['status'] == 'Draft'),
                                        key=lambda i: (i['startDate'] or today, i['startTime'], i['name'])), today),
        'finished': [i for i in items if i['status'] == 'Complete'],
    }


async def _event_formats() -> list[dict]:
    """The formats an event can use: a duel, or two teams."""
    rows = await sql_h.select("SELECT GameFormatID, GameFormatName, PlayerCount, HasTeams FROM GameFormats ORDER BY GameFormatName, GameFormatID",
                              headers=['gameFormatId', 'name', 'playerCount', 'hasTeams'])
    return [{**r, 'teamSize': r['playerCount'] // 2 if r['hasTeams'] else 1, 'limited': 'limited' in r['name'].lower()} for r in rows
            if (r['hasTeams'] and r['playerCount'] % 2 == 0) or (not r['hasTeams'] and r['playerCount'] == 2)]


@guest_router.get("/events")
async def events_page(request: Request):
    return templates.TemplateResponse(request, "events.html", await _event_lists())


@router.get("/events/new", dependencies=[Depends(require_web_access("events", "edit"))])
async def event_new_page(request: Request):
    from API.handlers.event_series import WEEKS_AHEAD
    from API.handlers.tournaments import MAX_CAPACITY, MAX_SWISS_ROUNDS
    return templates.TemplateResponse(request, "event_new.html", {
        "formats": await _event_formats(), "today": date.today().isoformat(),
        "max_rounds": MAX_SWISS_ROUNDS, "max_capacity": MAX_CAPACITY, "weeks_ahead": WEEKS_AHEAD,
    })


@guest_router.get("/events/{tournament_id}")
async def event_page(request: Request, tournament_id: int, fragment: bool = False, tv: bool = False,
                     current_user: UserDB | None = Depends(optional_web_user)):
    """The live page: standings, rounds and bracket, refreshing itself every 15 seconds while the
    event is Live. ?tv=1 drops the app's chrome and enlarges it for a screen across the room.
    ?fragment=1 is just the part the page swaps in when it refreshes. Staff who can change events
    get a link on each matchup that opens its menu."""
    from API.handlers.event_pages import page
    data = await page(tournament_id)
    if not data:
        return templates.TemplateResponse(request, "event_detail.html", {"event": None, "tv": tv}, status_code=404)
    staff = bool(current_user and current_user.can("events", "edit")) and not tv
    if staff:
        rounds = [r for g in data['view']['groups'] for r in g['rounds']] + (data['view']['bracket'] or [])
        for m in (m for r in rounds for m in r['matches'] if all(row['entrant'] for row in m['rows'])):
            m['links'] = m['links'] + [{'url': f"/events/{tournament_id}/manage#match-{m['key']}", 'label': 'Edit'}]
    context = {"event": data['view'], "tournament_id": tournament_id, "tv": tv, "staff": staff, "store_name": cf.get_store_name(),
               "calendar": _in_calendar(data['tournament'])}
    if fragment:
        return templates.TemplateResponse(request, "event_fragment.html", context)
    return templates.TemplateResponse(request, "event_detail.html", context)


def _in_calendar(t: dict) -> bool:
    """Whether an event's page offers Add to calendar: it has a date and isn't over."""
    return bool(t['startDate']) and t['status'] != 'Complete'


@guest_router.get("/events/{tournament_id}/calendar.ics")
async def event_calendar(tournament_id: int):
    """The event as a file to add to a calendar. A store's site is only on its own network, so there's
    no feed to subscribe to here: Central has one for each store. The link goes to the event's page there."""
    from API.handlers import calendar_file
    from API.handlers.event_pages import load
    from API.handlers.tournaments import limited_label
    data = await load(tournament_id)
    if not data or not data['tournament']['startDate']:
        raise HTTPException(404, "Event not found")
    t = data['tournament']
    central = cf.load_config("Central-Sync")
    central_url = (central.get("central_url") or "").rstrip("/") if central.get("enabled") and central.get("api_key") else ""
    text = calendar_file.calendar([{
        'uuid': t['tournamentUuid'], 'name': t['name'], 'startDate': t['startDate'], 'startTime': t['startTime'], 'updatedAt': t['updateDate'],
        'location': cf.get_store_name(),
        'description': ' · '.join(x for x in (limited_label(t), data['format']['name']) if x),
        'url': f"{central_url}/events/{t['tournamentUuid']}" if central_url else None,
    }])
    return Response(text, media_type=calendar_file.MEDIA_TYPE, headers={
        "Content-Disposition": f'attachment; filename="{calendar_file.filename(t["name"])}"'})


@router.get("/events/{tournament_id}/qr", dependencies=[Depends(require_web_access("events", "view"))])
async def event_qr_page(request: Request, tournament_id: int, every: bool = False):
    """A page to print with a QR code that players scan to RSVP. ?every=1 is one page for each upcoming
    date of a weekly event."""
    from API.handlers import event_qr
    from API.handlers.event_view import rsvps_open
    from API.handlers.tournaments import list_tournaments
    events = await list_tournaments()
    event = next((e for e in events if e['tournamentId'] == tournament_id), None)
    if not event:
        return templates.TemplateResponse(request, "event_qr.html", {"event": None}, status_code=404)
    dates = [e for e in events if e is event or (event['seriesId'] and e['seriesId'] == event['seriesId'])]
    dates = sorted((e for e in dates if rsvps_open(e['rsvpMode'], e['status'], e['startDate'], date.today())),
                   key=lambda e: (e['startDate'] or date.max, e['tournamentId']))
    # Behind a proxy the app itself is reached over http, whatever the browser used.
    secure = request.headers.get("x-forwarded-proto") == "https"
    site = event_qr.site(cf.load_config("Server-Info"), str(request.base_url.replace(scheme="https") if secure else request.base_url))
    printed = dates if every else [e for e in dates if e is event]
    return templates.TemplateResponse(request, "event_qr.html", {
        "event": event, "tournament_id": tournament_id, "every": every, "date_count": len(dates), "site": site,
        "sheets": [event_qr.sheet(e, site['url']) for e in printed],
    })


@guest_router.get("/events/{tournament_id}/pairings")
async def event_pairings_page(request: Request, tournament_id: int, round: str = None, fragment: bool = False, tv: bool = False):
    """Who plays whom, one round at a time in large type, for a store screen or a player's phone. It
    follows the event to each new round, unless ?round= pins one ('r2', 'p1'). ?tv=1 and ?fragment=1
    work as on the event page."""
    from API.handlers.event_pages import matchups, page
    data = await page(tournament_id)
    context = {"event": data['view'] if data else None, "tournament_id": tournament_id, "tv": tv}
    if not data:
        return templates.TemplateResponse(request, "event_pairings.html", context, status_code=404)
    context["pairings"] = matchups(data['view'], round)
    return templates.TemplateResponse(request, "event_pairings_fragment.html" if fragment else "event_pairings.html", context)


async def _event_entrant_decks(data: dict, entrant_names: dict) -> list[dict]:
    """For the staff page: each entrant player's deck and its card list's legality for the event's
    format, from the lists UntappedMTG Central sends (private ones too, but only whether each is legal: the list itself needs the Decks area). A player's
    deck is the one entered or last played at the event; before they've played, it's each of their
    active decks in the event's format."""
    t = data['tournament']
    seats = [(e['entrantId'], p) for e in data['entrants'] for p in data['players'].get(e['entrantId'], [])]
    if not seats:
        return []
    unknown = sorted({p['playerId'] for _, p in seats if not p.get('deckId')})
    candidates: dict[int, list[int]] = {}
    if unknown and t.get('gameFormatId'):
        owners = [int(i) for i in unknown]
        for r in await sql_h.select(
                f"SELECT DeckID, OwnerID FROM Decks WHERE Active = 1 AND GameFormatID = ? "
                f"AND OwnerID IN ({','.join('?' for _ in owners)}) ORDER BY Name, DeckID",
                headers=['deckId', 'ownerId'], params=(t['gameFormatId'], *owners)):
            candidates.setdefault(r['ownerId'], []).append(r['deckId'])
    deck_ids = {p['deckId'] for _, p in seats if p.get('deckId')} | {d for ds in candidates.values() for d in ds}
    decks, lists = {}, {}
    if deck_ids:
        ids = sorted(int(i) for i in deck_ids)
        decks = {r['deckId']: r for r in await sql_h.select(
            f"SELECT d.DeckID, d.Name, RTRIM(gf.GameFormatCode) FROM Decks d "
            f"LEFT JOIN GameFormats gf ON gf.GameFormatID = d.GameFormatID WHERE d.DeckID IN ({','.join('?' for _ in ids)})",
            headers=['deckId', 'name', 'formatCode'], params=tuple(ids))}
        try:
            lists = await central_decklists.for_decks(deck_ids)
        except Exception as exc:
            logger.error(f"Event staff page: couldn't read Central decklists: {exc}")
    event_code = (data.get('format') or {}).get('code')
    rows, previous = [], None
    for entrant_id, p in seats:
        known = p.get('deckId')
        rows.append({
            # A team's name on its first player's row only.
            'entrant': entrant_names.get(entrant_id, '') if entrant_id != previous else '',
            'player': p['displayName'], 'known': bool(known),
            'decks': [{'deckId': d, 'name': decks[d]['name'],
                       'check': central_decklists.status_for_format(lists.get(d), event_code, decks[d]['formatCode'])}
                      for d in ([known] if known else candidates.get(p['playerId'], [])) if d in decks],
        })
        previous = entrant_id
    return rows


def _staff_matches(data: dict) -> list[dict]:
    """Every match but the byes, as the staff page's cards and the matchup menu show them."""
    from API.handlers import event_pages, tournaments as tm
    from API.handlers.event_view import clock, match_label, playoff_round_name
    t = data['tournament']
    names = {v['key']: v['name'] for v in data['view']['entrants']}
    by_entrant = event_pages.players_of(data)
    dropped = {e['entrantId'] for e in data['entrants'] if e['droppedAfterRound'] is not None}
    can_drop, can_bring_back = _drop_rules(data)
    playoff_rounds = max((m['roundNumber'] for m in data['matches'] if m['stage'] == tm.PLAYOFF), default=0)
    out = []
    for m in data['matches']:
        if m['status'] == tm.BYE:
            continue
        known = bool(m['entrant1Id'] and m['entrant2Id'])
        name1, name2 = (names.get(m[k], 'To be decided') for k in ('entrant1Id', 'entrant2Id'))
        w1, w2 = m['entrant1Wins'], m['entrant2Wins']
        score = f"{max(w1, w2)}–{min(w1, w2)}"
        if m['status'] == tm.COMPLETE:
            state = f"Draw {score}" if m['winnerEntrantId'] is None else f"{name1 if m['winnerEntrantId'] == m['entrant1Id'] else name2} won {score}"
        else:
            state = 'Waiting for its players' if not known else f"Not finished, {w1}–{w2} so far" if w1 or w2 else 'Not played yet'
        results = tm.result_options(t['bestOf'], m['stage']) if known else []
        choices = [(f"{name1} wins", [s for s in results if s[0] > s[1]]), (f"{name2} wins", [s for s in results if s[0] < s[1]]),
                   ('Draw', [s for s in results if s[0] == s[1]])]
        out.append({
            **m, 'label': match_label(m['stage'], m['roundNumber'], m['bracketSlot'], t['groupCount'], m['groupNumber'], playoff_rounds),
            'round': playoff_round_name(m['roundNumber'], playoff_rounds) if m['stage'] == tm.PLAYOFF else f"Round {m['roundNumber']}",
            'known': known, 'name1': name1, 'name2': name2, 'staffSet': tm.staff_set(m),
            'stateLabel': state + (' · set by staff' if tm.staff_set(m) else ' · time called' if m['timeCalledAt'] else ''),
            'results': results, 'choices': [c for c in choices if c[1]],
            'canCallTime': known and t['status'] == tm.LIVE and not tm.staff_set(m) and (m['status'] == tm.OPEN or bool(m['timeCalledAt'])),
            'drops': [{'entrantId': e, 'name': names.get(e, ''), 'dropped': e in dropped} for e in (m['entrant1Id'], m['entrant2Id'])
                      if (can_bring_back if e in dropped else can_drop)] if known else [],
            'games': [{'gameId': g['gameId'], 'time': clock(g['createDate']),
                       'winner': names.get(tm.game_winner(g, m['entrant1Id'], m['entrant2Id'], by_entrant))}
                      for g in data['games'] if g['matchId'] == m['matchId']],
        })
    return out


def _drop_rules(data: dict) -> tuple[bool, bool]:
    """Whether staff can drop someone from the event now, and whether they can bring someone back."""
    from API.handlers import tournaments as tm
    t = data['tournament']
    if any(m['stage'] == tm.PLAYOFF for m in data['matches']):
        return False, False
    return t['status'] == tm.LIVE, t['status'] == tm.LIVE or (t['status'] == tm.COMPLETE and not t.get('endDate'))


@router.get("/events/{tournament_id}/matches/{match_id}", dependencies=[Depends(require_web_access("events", "view"))])
async def event_match_menu(request: Request, tournament_id: int, match_id: int):
    """What the matchup menu shows for one match (macros/event_match.html)."""
    from API.handlers import event_pages, tournaments as tm
    data = await event_pages.page(tournament_id)
    match = next((m for m in _staff_matches(data) if m['matchId'] == match_id), None) if data else None
    if not match:
        raise HTTPException(404, "Match not found")
    return templates.TemplateResponse(request, "event_match.html", {
        "m": match, "t": data['tournament'], "swiss": data['tournament']['pairing'] == tm.SWISS})


@router.get("/events/{tournament_id}/manage", dependencies=[Depends(require_web_access("events", "view"))])
async def event_manage_page(request: Request, tournament_id: int, created: bool = False):
    """Staff run an event here: entrants and settings before it starts, then ties, games to
    attach, time calls and every match. Its buttons call /api/events (API/routers/tournaments.py).
    ?created=1, from the New Event page, offers the event's QR code first."""
    from API.handlers import event_pages, event_series, tournaments as tm
    from API.handlers.central_sync import central_sync_on, pull_rsvps_now
    from API.handlers.event_view import clock, match_label, date_label, entrant_count
    data = await event_pages.page(tournament_id)
    if not data:
        return templates.TemplateResponse(request, "event_manage.html", {"event": None}, status_code=404)
    if data['rsvps']['summary'] and central_sync_on():
        await pull_rsvps_now()  # so staff see RSVPs made on Central in the last few minutes
        data = await event_pages.page(tournament_id)
    t = data['tournament']
    formats = await _event_formats()
    fmt = next((f for f in formats if f['gameFormatId'] == t['gameFormatId']), None)
    names = {v['key']: v['name'] for v in data['view']['entrants']}
    players = {p['playerId']: p['displayName'] for ps in data['players'].values() for p in ps}
    by_entrant = event_pages.players_of(data)
    playoff_rounds = max((m['roundNumber'] for m in data['matches'] if m['stage'] == tm.PLAYOFF), default=0)

    unattached = []
    if t['status'] in (tm.LIVE, tm.COMPLETE):
        all_players = {p['playerId']: p['displayName'] for p in await get_players(active=False)}
        for g in await tm.unattached_games(t['gameFormatId'], t['startDate']):
            fits = tm.fitting_matches(g['seats'], data['matches'], by_entrant)
            unattached.append({
                **g, 'players': ', '.join(all_players.get(p, f"Player {p}") for p in g['seats']),
                'winner': all_players.get(g['winnerPlayerId']),
                'fits': [{'matchId': m['matchId'], 'label': f"{match_label(m['stage'], m['roundNumber'], m['bracketSlot'], t['groupCount'], m['groupNumber'], playoff_rounds)}: "
                          f"{names.get(m['entrant1Id'])} v {names.get(m['entrant2Id'])}"} for m in fits],
            })

    entered = {p for ps in by_entrant.values() for p in ps}
    eligible = [p for p in await get_players(active=True) if p['playerId'] not in entered] if t['status'] == tm.DRAFT else []
    eligible.sort(key=lambda p: (p.get('displayName') or '').lower())
    rsvps = [{**r, 'place': i, 'waiting': r in data['rsvps']['waiting'], 'atLabel': f"{r['at'].astimezone():%b} {r['at'].astimezone().day}, {clock(r['at'].astimezone())}"}
             for i, r in enumerate(data['rsvps']['going'] + data['rsvps']['waiting'], start=1)]
    # Checking a guest in starts from the player with their name, if there is one.
    by_name = {name.casefold(): p['playerId'] for p in reversed(eligible) for name in (p.get('realName'), p['playerName'], p['displayName']) if name}
    for r in rsvps:
        if 'guest' in r:
            r['likely'] = by_name.get(r['displayName'].casefold())
    groups = {}
    if t['status'] == tm.DRAFT and data['entrants']:
        split = tm.split_groups([e['entrantId'] for e in data['entrants']], t['groupCount'])
        groups = {e: tm.group_letter(g) for g, ids in enumerate(split, start=1) for e in ids}
    new_decks = {}
    if t['status'] == tm.DRAFT:
        for d in await tm.planned_decks(data):
            new_decks.setdefault(d['entrantId'], []).append(d['name'])
    dropped = {e['entrantId'] for e in data['entrants'] if e['droppedAfterRound'] is not None}
    standings = [{'title': f"Group {tm.group_letter(g)}" if len(data['standings']) > 1 else None,
                  'rows': [{**row, 'name': names[row['entrantId']], 'dropped': row['entrantId'] in dropped} for row in rows]}
                 for g, rows in sorted(data['standings'].items())]
    group_rounds = [m['roundNumber'] for m in data['matches'] if m['stage'] == tm.GROUP]
    latest_round = max(group_rounds, default=0)
    playoff_started = any(m['stage'] == tm.PLAYOFF for m in data['matches'])
    can_drop, can_bring_back = _drop_rules(data)
    latest_ids = {m['matchId'] for m in data['matches'] if m['stage'] == tm.GROUP and m['roundNumber'] == latest_round}
    can_pair_again = (t['pairing'] == tm.SWISS and t['status'] == tm.LIVE and not playoff_started
                      and not any(g['matchId'] in latest_ids for g in data['games'])
                      and not any(tm.staff_set(m) for m in data['matches'] if m['matchId'] in latest_ids))
    ended_early = t['status'] == tm.COMPLETE and t.get('endDate') is not None and not data['view']['champion']
    ties = [{'entrantIds': tie['entrantIds'], 'blocking': tie['blocking'],
             'names': [names.get(e, f"Entrant {e}") for e in tie['entrantIds']]} for tie in data['ties']]
    try:
        entrant_decks = await _event_entrant_decks(data, names)
    except Exception as exc:
        logger.error(f"Event staff page: entrant decks for TournamentID={tournament_id} failed: {exc}")
        entrant_decks = []
    series = await event_series.series_of(tournament_id)
    if series:
        noun = 'team' if fmt and fmt['hasTeams'] else 'player'
        series['later'] = [{**d, 'label': date_label(d['startDate'], d['startTime']), 'entered': entrant_count(d['entrantCount'], noun)
                            + (f", {d['rsvpCount']} RSVP{'s' if d['rsvpCount'] > 1 else ''}" if d['rsvpCount'] else '')}
                           for d in series['later']]

    return templates.TemplateResponse(request, "event_manage.html", {
        "event": data['view'], "t": t, "limited": tm.limited_label(t), "new_decks": new_decks,
        "tournament_id": tournament_id, "format": fmt, "formats": formats,
        "entrants": [{**e, 'displayName': names[e['entrantId']], 'group': groups.get(e['entrantId']),
                      'playerNames': [players.get(p['playerId'], '') for p in e['players']]} for e in data['entrants']],
        "matches": _staff_matches(data), "unattached": unattached, "eligible": eligible, "ties": ties,
        "warnings": data['warnings'], "date_label": date_label(t['startDate']), "start_time": clock(t['startTime']),
        "has_staff_tiebreaks": any(e['staffTiebreak'] is not None for e in data['entrants']),
        "entrant_decks": entrant_decks,
        "swiss": t['pairing'] == tm.SWISS, "standings": standings,
        "can_drop": can_drop, "can_bring_back": can_bring_back,
        "next_step": data['nextStep'], "latest_round": latest_round,
        "playoff_started": playoff_started, "can_pair_again": can_pair_again,
        "suggested_rounds": tm.suggested_rounds(max(2, len(data['entrants']))), "max_rounds": tm.MAX_SWISS_ROUNDS,
        "max_capacity": tm.MAX_CAPACITY, "series": series, "weeks_ahead": event_series.WEEKS_AHEAD,
        "full": t['capacity'] is not None and len(data['entrants']) >= t['capacity'],
        "rsvps": rsvps, "rsvp_ids": {r['player'] for r in rsvps}, "rsvp_summary": data['rsvps']['summary'], "on_central": central_sync_on(),
        "ended_early": ended_early, "created": created,
    })
