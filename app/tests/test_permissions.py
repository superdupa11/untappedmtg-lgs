"""Custom roles (Tududi 493): what each level allows, that nothing is left open by accident, and that
no role can make itself Admin. No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from fastapi.routing import APIRoute

import API.classes.c_auth as auth
import API.handlers.permissions as permissions
import API.routers.admin as admin
import API.routers.auth as auth_routes
import API.routers.roles as roles
from API.classes.c_auth import UserDB
from API.routers.api import app
from Web.routers import home

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "Dev_Tools"))
import sql_definition_changes  # noqa: E402  (its own imports need that folder on the path)

CUSTOM = 3
WEB = Path(home.__file__).resolve().parent.parent

# API writes any signed-in player (or a tablet) may call. A write that isn't here has to name an area
# or be Admin only.
PLAYER_WRITES = {
    "POST /api/token", "POST /api/logout", "PATCH /api/users/me", "POST /api/auth/register",
    "POST /api/auth/register/verify", "POST /api/auth/email/send-code", "POST /api/auth/email/confirm", "POST /api/auth/claim-player", "POST /api/auth/unlink-player",
    "POST /api/device/session", "POST /api/device/token", "POST /api/device/central-token",
    "DELETE /api/device/central-token", "DELETE /api/device/session/{session_id}",
    "POST /api/device/claim/{player_id}", "POST /api/device/session/{session_id}/confirm",
    "POST /api/central/deck-drafts/send-code", "POST /api/central/deck-drafts/confirm",
    "POST /api/central/deck-drafts/import", "POST /api/central/deck-drafts/dismiss",
    # The owner's, or anyone's for a role that edits the area: checked inside.
    "PATCH /api/players/{player_id}", "POST /api/decks", "PATCH /api/decks/{deck_id}",
    "POST /api/decks/{deck_id}/commander-image", "DELETE /api/decks/{deck_id}/commander-image",
    "POST /api/archidekt/decks/{deck_id}/sync", "POST /api/archidekt/{archidekt_id}/decks/{deck_id}/update",
    "POST /api/archidekt/sync",
    # Reads that take a body, and a background card refresh.
    "POST /api/archidekt/export-all", "POST /api/scryfall/card/by-oracle-id", "POST /api/scryfall/card/by-name",
    "POST /api/scryfall/update-win-con-cards",
    # Playing a game on the tablet. Those that change a game refuse once it's finished (test_finished_games.py).
    # Their own RSVP, never anyone else's.
    "POST /api/events/{tournament_id}/rsvp",
    # A guest's own RSVP, known by their cookie. Needs no account, so it's rate limited.
    "POST /api/events/{tournament_id}/guest-rsvp",
    "POST /api/games", "POST /api/games/import",
    "PATCH /api/games/{game_id}", "POST /api/games/{game_id}/players", "PATCH /api/games/details/{game_detail_id}",
    "POST /api/gameTurns/create", "PUT /api/gameTurns/game/{game_id}", "DELETE /api/gameTurns/{turn_id}",
    # Opens a room other phones can join, and changes nothing in the database.
    "POST /api/shared-games",
}
# Admin API routes for anyone with an admin page, which pick what to send by role themselves.
STAFF_ROUTES = {"GET /api/admin/summary", "GET /api/admin/config"}
# Pages without a guard of their own. /admin's two check the section (test_admin_pages.py, below).
OPEN_PAGES = {
    "/admin", "/admin/{section}", "/api/search", "/central-link", "/credits", "/deck-leaderboard", "/decks", "/decks-classic",
    "/decks/create", "/decks/{deck_id}", "/decks/{deck_id}/edit", "/events", "/events/{tournament_id}", "/events/{tournament_id}/calendar.ics",
    "/events/{tournament_id}/pairings",
    "/games", "/games/create", "/games/{game_id}", "/home", "/join", "/leaderboard", "/players", "/players/{player_id}",
    "/players/{player_id}/edit", "/register", "/tools",
}


def calls(dependant):
    found = {dependant.call}
    for child in dependant.dependencies:
        found |= calls(child)
    return found


def api_routes(routes):
    return (route for route in routes if isinstance(route, APIRoute))


def staff(**levels):
    return UserDB(username="staff", id=7, role_id=CUSTOM, levels=levels)


ADMIN = UserDB(username="admin", id=1, role_id=auth.ROLE_ADMIN)
PLAYER = UserDB(username="player", id=2, role_id=auth.ROLE_PLAYER)


class Levels(unittest.TestCase):
    def test_each_level_in_each_area(self):
        order = [permissions.HIDDEN, permissions.VIEW, permissions.EDIT]
        for area in permissions.AREAS:
            for has in area.levels:
                for needs in area.levels:
                    with self.subTest(area=area.key, has=has, needs=needs):
                        self.assertEqual(staff(**{area.key: has}).can(area.key, needs), order.index(has) >= order.index(needs))

    def test_a_new_area_starts_hidden_except_for_admin(self):
        new = permissions.Area("new", "New", permissions.ADMIN_PAGES, {"hidden": "", "view": "", "edit": ""})
        with patch.object(permissions, "AREAS_BY_KEY", {**permissions.AREAS_BY_KEY, "new": new}):
            everything = {a.key: list(a.levels)[-1] for a in permissions.AREAS}
            self.assertFalse(staff(**everything).can("new", "view"))
            self.assertFalse(PLAYER.can("new", "view"))
            self.assertTrue(ADMIN.can("new", "edit"))

    def test_built_in_roles_ignore_saved_levels(self):
        player = UserDB(username="p", role_id=auth.ROLE_PLAYER, levels={"users": "edit"})
        self.assertFalse(player.can("users", "view"))
        self.assertFalse(player.is_staff)
        self.assertTrue(ADMIN.is_staff)

    def test_a_level_the_area_does_not_have_counts_as_its_lowest(self):
        self.assertFalse(staff(logs="edit").can("logs", "view"))

    def test_only_admin_pages_make_someone_staff(self):
        self.assertFalse(staff(events="edit", games="edit").is_staff)
        self.assertTrue(staff(logs="view").is_staff)

    def test_a_guard_with_a_typo_stops_the_app(self):
        for area, level in (("event", "edit"), ("logs", "edit")):
            with self.assertRaises(KeyError):
                auth.require_access(area, level)


class Guards(unittest.IsolatedAsyncioTestCase):
    def test_every_admin_route_and_every_write_is_guarded(self):
        seen, unguarded = 0, set()
        for route in api_routes(app.routes):
            if not route.path.startswith("/api/"):
                continue
            found = calls(route.dependant)
            guarded = auth.get_current_admin_user in found or any(hasattr(f, "access") for f in found)
            for method in route.methods - {"HEAD"}:
                seen += 1
                if (method != "GET" or route.path.startswith("/api/admin")) and not guarded:
                    unguarded.add(f"{method} {route.path}")
        self.assertGreater(seen, 100)
        self.assertEqual(unguarded, PLAYER_WRITES | STAFF_ROUTES)

    def test_deck_art_is_the_only_part_of_decks_open_to_anyone(self):
        open_routes = {f"{method} {route.path}" for route in api_routes(app.routes) if route.path.startswith("/api/decks")
                       and auth.get_current_user not in calls(route.dependant) for method in route.methods - {"HEAD"}}
        self.assertEqual(open_routes, {"GET /api/decks/{deck_id}/commander-image"})

    def test_every_page_is_guarded_or_listed_as_open(self):
        open_pages = {r.path for router in (home.router, home.public_router, home.guest_router) for r in router.routes
                      if isinstance(r, APIRoute) and not any(hasattr(f, "access") for f in calls(r.dependant))}
        self.assertEqual(open_pages, OPEN_PAGES)

    def test_a_write_never_asks_only_for_view(self):
        for route in api_routes(app.routes):
            if route.path.startswith("/api/") and route.methods - {"GET", "HEAD"}:
                for f in calls(route.dependant):
                    if hasattr(f, "access"):
                        self.assertEqual(f.access[1], "edit", route.path)

    async def test_guards_let_in_and_keep_out(self):
        for make in (auth.require_access, auth.require_web_access):
            guard = make("events", "edit")
            self.assertIs(await guard(ADMIN), ADMIN)
            await guard(staff(events="edit"))
            for user in (PLAYER, staff(), staff(events="view"), staff(users="edit")):
                with self.assertRaises((HTTPException, auth.WebAuthRequired)):
                    await guard(user)

    async def test_admin_sections_follow_the_role(self):
        for section, area in home.ADMIN_SECTIONS.items():
            for user, opens in ((ADMIN, True), (staff(**({area: "view"} if area else {"users": "edit"})), area is not None),
                                (staff(events="edit"), False)):
                with self.subTest(section=section, user=user.username), patch.object(home.templates, "TemplateResponse"):
                    if opens:
                        await home.admin_section_page(None, section, user)
                    else:
                        with self.assertRaises(auth.WebAuthRequired):
                            await home.admin_section_page(None, section, user)

    def test_page_controls_name_real_areas(self):
        specs = 0
        for path in [*(WEB / "templates").rglob("*.html"), *(WEB / "static").glob("*.js")]:
            text = path.read_text()
            found = [s.split(":") for s in re.findall(r'data-(?:can|fields)="([^"]+)"', text) if s not in ("admin", "staff")]
            found += re.findall(r'''\bcan\(["'](\w+)["'], ?["'](\w+)["']\)''', text)
            for area, level in found:
                permissions.check(area, level)
                specs += 1
        self.assertGreater(specs, 30)


class Secrets(unittest.TestCase):
    RAW = {
        "Server-Info": {"host": "h", "port": 80, "secret_key": "SECRET1", "ntfy_url": "https://ntfy/SECRET2", "new_key": "SECRET3"},
        "SQL-Info": {"server": "db", "password": "SECRET4"},
        "SQL-Deploy": {"admin_password": "SECRET5"},
        "Central-Sync": {"enabled": True, "api_key": "SECRET6", "bootstrap_token": "SECRET7"},
        "Scryfall-Settings": {"bulk_refresh_time": "04:00"},
        "Mail": {"api_key": "SECRET8"},
    }

    def test_no_secret_is_sent_even_to_an_admin(self):
        sent = admin.visible_config(self.RAW, ADMIN)
        self.assertEqual(set(re.findall(r"SECRET\d", str(sent))), {"SECRET2"})  # the ntfy address, which it edits
        self.assertTrue(sent["Server-Info"]["secret_key_set"])
        self.assertTrue(sent["SQL-Info"]["password_set"])

    def test_each_role_gets_its_own_sections(self):
        self.assertNotIn("SECRET", str(admin.visible_config(self.RAW, staff(settings="view"))))
        self.assertEqual(set(admin.visible_config(self.RAW, staff(maintenance="edit"))),
                         {"Scryfall-Settings", "Archidekt-Settings", "Index-Maintenance"})
        self.assertEqual(admin.visible_config(self.RAW, staff(users="edit")), {})


class NoWayToAdmin(unittest.IsolatedAsyncioTestCase):
    """A role with every area at its highest level."""
    def setUp(self):
        self.all = staff(**{a.key: list(a.levels)[-1] for a in permissions.AREAS})

    async def refused(self, call):
        with self.assertRaises(HTTPException) as caught:
            await call
        self.assertEqual(caught.exception.status_code, 403)

    async def test_admin_only_routes(self):
        await self.refused(auth.get_current_admin_user(self.all))
        admin_only = {f"{m} {r.path}" for r in api_routes(app.routes) for m in r.methods
                      if auth.get_current_admin_user in calls(r.dependant)}
        self.assertEqual(admin_only, {
            "GET /api/admin/roles/details", "POST /api/admin/roles", "PUT /api/admin/roles/{role_id}",
            "DELETE /api/admin/roles/{role_id}", "PATCH /api/admin/users/{user_id}/role", "PUT /api/admin/config/sql",
            "PUT /api/admin/config/mail", "POST /api/admin/mail/test",
            "GET /api/admin/backups", "POST /api/admin/backups", "POST /api/admin/backups/{name}/download",
            "POST /api/users", "DELETE /api/users/{user_id}"})

    async def test_server_settings(self):
        with patch.object(admin, "_write_section") as write:
            for field, value in (("secret_key", "x" * 40), ("host", "h"), ("port", 1), ("uvicorn_reload", True), ("program_directory", "/")):
                await self.refused(admin.update_server_config(admin.ServerInfoUpdate(**{field: value}, log_level="info"), self.all))
            await self.refused(admin.update_central_sync_config(admin.CentralSyncSettingsUpdate(central_url="https://x"), self.all))
            write.assert_not_called()
            await admin.update_server_config(admin.ServerInfoUpdate(log_level="info"), self.all)
            await admin.update_central_sync_config(admin.CentralSyncSettingsUpdate(enabled=True), self.all)
            self.assertEqual(write.call_count, 2)

    async def patch_user(self, target_role, current, user_id=9, **fields):
        with patch.object(auth_routes.c.UserDB, "get_user_by_id", AsyncMock(return_value={"roleId": target_role})), \
                patch.object(auth_routes.sql, "select", AsyncMock(side_effect=[[{"playerId": 1}], []])), \
                patch.object(auth_routes.sql, "execute_ok", AsyncMock(return_value=True)) as write:
            await auth_routes.patch_user(user_id, auth_routes.PatchUser(**fields), current)
        return write.await_args.args

    async def test_accounts(self):
        await self.refused(self.patch_user(2, self.all, roleId=1))
        await self.refused(self.patch_user(1, self.all, active=False))
        await self.refused(self.patch_user(1, self.all, playerId=1))
        await self.refused(self.patch_user(1, ADMIN, user_id=1, roleId=2))
        await self.refused(self.patch_user(1, ADMIN, user_id=1, active=False))
        self.assertEqual((await self.patch_user(2, self.all, active=False))[1], (False, 9))
        self.assertEqual((await self.patch_user(2, self.all, playerId=1))[1], (1, 9))
        self.assertEqual((await self.patch_user(2, self.all, playerId=None))[1], (None, 9))


class RoleForms(unittest.IsolatedAsyncioTestCase):
    async def checked(self, taken=False, **form):
        with patch.object(roles.roles_repo, "name_taken", AsyncMock(return_value=taken)):
            return await roles._checked(roles.RoleForm(**form))

    async def test_saves_only_levels_above_the_lowest(self):
        self.assertEqual(await self.checked(name="  Event   Staff ", description=" ", levels={"events": "edit", "logs": "hidden", "games": "view"}),
                         ("Event Staff", None, {"events": "edit"}))

    async def test_refuses_bad_forms(self):
        for form in ({"name": " "}, {"name": "x" * 51}, {"name": "x", "levels": {"nope": "view"}}, {"name": "x", "levels": {"logs": "edit"}},
                     {"name": "x", "description": "x" * 256}, {"name": "Admin", "taken": True}):
            with self.subTest(form=form), self.assertRaises(HTTPException) as caught:
                await self.checked(**form)
            self.assertEqual(caught.exception.status_code, 400)

    async def test_built_in_roles_cannot_be_changed(self):
        for role_id in permissions.BUILT_IN_ROLES:
            for call in (roles.update_role(role_id, roles.RoleForm(name="x"), ADMIN), roles.delete_role(role_id, ADMIN)):
                with self.assertRaises(HTTPException) as caught:
                    await call
                self.assertEqual(caught.exception.status_code, 403)


class Seed(unittest.TestCase):
    def test_a_stores_own_roles_stay_out_of_the_seed(self):
        rows = "".join(f"INSERT INTO public.roles (roleid, rolename, description) VALUES ({i}, 'Role {i}', NULL);\n" for i in (1, 2, 3, 12))
        self.assertEqual(re.findall(r"Role (\d+)", sql_definition_changes._CUSTOM_ROLE_LINE.sub("", rows)), ["1", "2"])


if __name__ == "__main__":
    unittest.main()
