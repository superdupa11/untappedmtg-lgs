"""Player retention for store staff (Tududi 452): new and returning players per month, how many of
last month's players came back, and the players who haven't played in 30 or 60 days.

It lists players by name, so it's staff-only: the Admin → Retention page and
GET /api/admin/retention, both Admin-role only. Nothing here syncs to Central.

Games count when they're finished (a winner or a completion time, as games_list(completed=True)
counts them), by when they were played (Games.CreateDate, the store's clock). A player who sat in
a game with two decks played it once. `retention()` is pure, so the tests feed it rows directly;
the router loads them."""
from datetime import date, datetime
from typing import Optional

# The month rows the page shows, newest last.
MONTHS = 12

# A player is lapsed once their last game is at least this many days old (the page's chips).
LAPSED_DAYS = (30, 60)


def month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def month_label(key: str) -> str:
    return f"{date(int(key[:4]), int(key[5:7]), 1):%b %Y}"


def last_months(today: date, count: int = MONTHS) -> list[str]:
    """The `count` month keys ending with today's month, oldest first."""
    y, m = today.year, today.month
    keys = []
    for _ in range(count):
        keys.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return list(reversed(keys))


def previous_key(key: str) -> str:
    y, m = int(key[:4]), int(key[5:7])
    return f"{y - 1:04d}-12" if m == 1 else f"{y:04d}-{m - 1:02d}"


def _day(value) -> date:
    return value.date() if isinstance(value, datetime) else value


def retention(seats: list[dict], players: dict, today: date, months: int = MONTHS) -> dict:
    """`seats` are the seats of finished games ({"playerId", "gameId", "played"}: datetime or
    date); `players` maps a playerId to {"name", "active"}.

    {"months": [{"key", "label", "players", "new", "returning", "kept", "lastMonth"}] (oldest
    first; `kept` of `lastMonth` players played in both months), "lapsed": [{"playerId", "name",
    "active", "lastPlayed", "firstPlayed", "daysSince", "games"}] (every player whose last game is
    LAPSED_DAYS[0]+ days old, most recent first), "players": everyone who ever played}"""
    first: dict = {}
    last: dict = {}
    games: dict = {}
    by_month: dict = {}
    for s in seats:
        p, day = s["playerId"], _day(s["played"])
        if day is None:
            continue
        first[p] = min(first.get(p, day), day)
        last[p] = max(last.get(p, day), day)
        games.setdefault(p, set()).add(s["gameId"])
        by_month.setdefault(month_key(day), set()).add(p)

    rows = []
    for key in last_months(today, months):
        active = by_month.get(key, set())
        new = {p for p in active if month_key(first[p]) == key}
        before = by_month.get(previous_key(key), set())
        rows.append({"key": key, "label": month_label(key), "players": len(active), "new": len(new),
                     "returning": len(active - new), "kept": len(active & before), "lastMonth": len(before)})

    lapsed = []
    for p, day in last.items():
        days = (today - day).days
        if days < LAPSED_DAYS[0]:
            continue
        info = players.get(p) or {}
        lapsed.append({"playerId": p, "name": info.get("name") or f"Player {p}", "active": info.get("active", True),
                       "lastPlayed": day, "firstPlayed": first[p], "daysSince": days, "games": len(games[p])})
    lapsed.sort(key=lambda r: (r["daysSince"], -r["games"], r["name"].lower()))
    return {"months": rows, "lapsed": lapsed, "players": len(last), "lapsedDays": list(LAPSED_DAYS),
            "today": today}


def name_of(real_name: Optional[str], username: Optional[str], player_name: str) -> str:
    """What staff see everywhere else (c_player.compose_display_name)."""
    from API.classes.c_player import compose_display_name
    return compose_display_name(real_name, username, player_name)
