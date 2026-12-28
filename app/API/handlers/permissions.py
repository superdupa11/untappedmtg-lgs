"""What a role can open and change (Tududi 493): the one list of areas, and the rules for reading a
role's levels. No database here; API/handlers/repo/roles.py stores the levels, and
API/classes/c_auth.py turns them into route guards (require_access, require_web_access).

Admin can do everything. Player has nothing beyond its own profile and decks. A custom role has a
level per area, and an area it has no level for is at the area's lowest one. So a new feature that
adds an area here is hidden from every custom role until an Admin turns it on.

Some things stay Admin only whatever a role says (get_current_admin_user), because each would let
a role make itself Admin: roles, creating or deleting accounts, an Admin's account, the sign-in
key, the database, the server's address, and Central's address (which the store's key is sent to)."""
from typing import NamedTuple

ROLE_ADMIN = 1
ROLE_PLAYER = 2
BUILT_IN_ROLES = (ROLE_ADMIN, ROLE_PLAYER)

HIDDEN, VIEW, EDIT = "hidden", "view", "edit"
_ORDER = {HIDDEN: 0, VIEW: 1, EDIT: 2}

ADMIN_PAGES = "Admin pages"
SITE = "The rest of the site"


class Area(NamedTuple):
    key: str
    name: str
    group: str
    # What each level allows, lowest first. The first is what a role gets with nothing saved.
    # Areas every player already sees start at View; ones with nothing to change stop there.
    levels: dict[str, str]


AREAS = [
    Area("formats", "Formats and layouts", ADMIN_PAGES, {
        HIDDEN: "Can't open the Formats page", VIEW: "See the formats and layouts",
        EDIT: "Add, change and delete formats and layouts"}),
    Area("users", "Users", ADMIN_PAGES, {
        HIDDEN: "Can't open the Users page", VIEW: "See accounts, emails and roles",
        EDIT: "Approve new accounts, turn accounts on or off, and link them to players. Only an Admin changes roles"}),
    Area("analytics", "Analytics", ADMIN_PAGES, {
        HIDDEN: "Can't open the Analytics page", VIEW: "See new, returning and missing players"}),
    Area("settings", "Server Settings", ADMIN_PAGES, {
        HIDDEN: "Can't open Server Settings", VIEW: "See the settings, without passwords or keys",
        EDIT: "Change logging, notifications and the connection to Central"}),
    Area("maintenance", "Server Maintenance", ADMIN_PAGES, {
        HIDDEN: "Can't open Server Maintenance", VIEW: "See schedules and when each job last ran",
        EDIT: "Change schedules and start jobs"}),
    Area("logs", "Logs", ADMIN_PAGES, {
        HIDDEN: "Can't open the logs", VIEW: "Read the server's logs"}),
    Area("events", "Events", SITE, {
        HIDDEN: "Sees events like any player", VIEW: "Open an event's staff page",
        EDIT: "Create, run and delete events"}),
    Area("players", "Players", SITE, {
        VIEW: "Sees players like any player", EDIT: "Add, change and delete any player"}),
    Area("decks", "Decks", SITE, {
        HIDDEN: "Sees decks like any player", VIEW: "Also see private card lists",
        EDIT: "Add, change, merge, sync and delete anyone's decks"}),
    Area("games", "Games", SITE, {
        VIEW: "Sees games like any player", EDIT: "Correct and delete games"}),
    Area("lookups", "Elimination methods, damage types and death messages", SITE, {
        VIEW: "Sees them like any player", EDIT: "Add, change and delete them"}),
]
AREAS_BY_KEY = {a.key: a for a in AREAS}


def lowest(area: str) -> str:
    return next(iter(AREAS_BY_KEY[area].levels))


def check(area: str, level: str):
    """Raises KeyError for an area or level that isn't in AREAS, so a typo in a guard stops the
    app from starting instead of leaving a page open or shut."""
    AREAS_BY_KEY[area].levels[level]


def level_of(role_id: int | None, saved: dict[str, str], area: str) -> str:
    levels = AREAS_BY_KEY[area].levels
    if role_id == ROLE_ADMIN:
        return list(levels)[-1]
    level = saved.get(area) if role_id not in BUILT_IN_ROLES else None
    return level if level in levels else lowest(area)


def can(role_id: int | None, saved: dict[str, str], area: str, level: str) -> bool:
    check(area, level)
    return _ORDER[level_of(role_id, saved, area)] >= _ORDER[level]


def is_staff(role_id: int | None, saved: dict[str, str]) -> bool:
    """Whether any admin page opens for this role, so whether it gets the Admin link."""
    return any(can(role_id, saved, a.key, VIEW) for a in AREAS if a.group == ADMIN_PAGES)


def clean(levels: dict[str, str]) -> dict[str, str]:
    """The levels worth saving from a role form: each area's, less those at its lowest. ValueError
    for an unknown area or a level the area doesn't have."""
    for area, level in levels.items():
        if area not in AREAS_BY_KEY:
            raise ValueError(f"There's no area called {area!r}")
        if level not in AREAS_BY_KEY[area].levels:
            raise ValueError(f"{AREAS_BY_KEY[area].name} can't be set to {level!r}")
    return {area: level for area, level in levels.items() if level != lowest(area)}


def describe() -> list[dict]:
    """AREAS for the role editor."""
    return [{"key": a.key, "name": a.name, "group": a.group,
             "levels": [{"level": level, "does": does} for level, does in a.levels.items()]} for a in AREAS]
