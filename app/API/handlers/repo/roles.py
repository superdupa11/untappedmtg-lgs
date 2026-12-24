"""Custom roles and their level in each area (API/handlers/permissions.py)."""
import API.handlers.db as db
import API.handlers.sql_handler as sql
from API.handlers.permissions import BUILT_IN_ROLES


async def levels_of(role_id: int) -> dict[str, str]:
    rows = await sql.select("SELECT rp.Area, rp.AccessLevel FROM RolePermissions rp WHERE rp.RoleID = ? ORDER BY rp.Area",
                            headers=["area", "level"], params=(role_id,))
    return {r["area"]: r["level"] for r in rows}


async def all_roles() -> list[dict]:
    roles = await sql.select("""
        SELECT r.RoleID, r.RoleName, r.Description,
               (SELECT COUNT(*) FROM APIUsers u WHERE u.RoleID = r.RoleID) AS UserCount
        FROM Roles r ORDER BY r.RoleID""", headers=["roleId", "roleName", "description", "userCount"])
    rows = await sql.select("SELECT rp.RoleID, rp.Area, rp.AccessLevel FROM RolePermissions rp ORDER BY rp.RoleID, rp.Area",
                            headers=["roleId", "area", "level"])
    levels = {}
    for r in rows:
        levels.setdefault(r["roleId"], {})[r["area"]] = r["level"]
    return [{**r, "builtIn": r["roleId"] in BUILT_IN_ROLES, "levels": levels.get(r["roleId"], {})} for r in roles]


async def name_taken(name: str, except_role_id: int = 0) -> bool:
    return bool(await sql.select("SELECT r.RoleID FROM Roles r WHERE LOWER(r.RoleName) = LOWER(?) AND r.RoleID <> ?",
                                 headers=["roleId"], params=(name, except_role_id)))


async def _save_levels(crsr, role_id: int, levels: dict[str, str]):
    await crsr.execute("DELETE FROM RolePermissions WHERE RoleID = ?", (role_id,))
    for area, level in levels.items():
        await crsr.execute("INSERT INTO RolePermissions (RoleID, Area, AccessLevel) VALUES (?, ?, ?)", (role_id, area, level))


async def create(name: str, description: str | None, levels: dict[str, str]) -> int:
    async with db.transaction() as crsr:
        await crsr.execute(db.insert_returning_id_sql("Roles", ["RoleName", "Description"], "RoleID"), (name, description))
        role_id = int((await crsr.fetchone())[0])
        await _save_levels(crsr, role_id, levels)
    return role_id


async def update(role_id: int, name: str, description: str | None, levels: dict[str, str]) -> bool:
    """False when there's no such role."""
    async with db.transaction() as crsr:
        await crsr.execute("UPDATE Roles SET RoleName = ?, Description = ? WHERE RoleID = ?", (name, description, role_id))
        if not crsr.rowcount:
            return False
        await _save_levels(crsr, role_id, levels)
    return True


async def delete(role_id: int) -> bool:
    """False when an account still has the role, or it's already gone. Checked in the DELETE itself,
    and FK_APIUsers_Roles refuses it if one gets the role at the same moment."""
    return bool(await sql.execute("DELETE FROM Roles WHERE RoleID = ? AND NOT EXISTS "
                                  "(SELECT 1 FROM APIUsers u WHERE u.RoleID = ?)", (role_id, role_id)))
