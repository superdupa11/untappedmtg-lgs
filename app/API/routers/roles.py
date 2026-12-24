"""Admin → Roles (Tududi 493): custom roles and what each can open and change. Admin only, all of
it, so no role can give itself more. The plain list of names for the Users page is admin.py's."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
import API.handlers.permissions as permissions
import API.handlers.repo.roles as roles_repo
from API.classes.c_auth import UserDB, get_current_admin_user
from API.handlers.logs import Logging

logger = Logging()
router = APIRouter(prefix="/api/admin/roles", tags=["Admin"], dependencies=[Depends(get_current_admin_user)])


class RoleForm(BaseModel):
    name: str
    description: str | None = None
    # Area → level. An area left out is saved at its lowest level.
    levels: dict[str, str] = {}


async def _checked(form: RoleForm, role_id: int = 0) -> tuple[str, str | None, dict[str, str]]:
    name = " ".join(form.name.split())
    description = " ".join((form.description or "").split()) or None
    if not name:
        raise HTTPException(400, "Give the role a name")
    if len(name) > 50:
        raise HTTPException(400, "The name can be up to 50 characters")
    if description and len(description) > 255:
        raise HTTPException(400, "The description can be up to 255 characters")
    if await roles_repo.name_taken(name, role_id):
        raise HTTPException(400, f"There's already a role called {name}")
    try:
        return name, description, permissions.clean(form.levels)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


def _custom(role_id: int):
    if role_id in permissions.BUILT_IN_ROLES:
        raise HTTPException(403, "The Admin and Player roles can't be changed")


@router.get("/details")
async def get_role_details():
    return {"areas": permissions.describe(), "roles": await roles_repo.all_roles()}


@router.post("", status_code=201)
async def create_role(form: RoleForm, user: UserDB = Depends(get_current_admin_user)):
    name, description, levels = await _checked(form)
    role_id = await roles_repo.create(name, description, levels)
    logger.info(f"POST /api/admin/roles | {user.username} created RoleID={role_id} {name!r} {levels}")
    return {"roleId": role_id}


@router.put("/{role_id}")
async def update_role(role_id: int, form: RoleForm, user: UserDB = Depends(get_current_admin_user)):
    _custom(role_id)
    name, description, levels = await _checked(form, role_id)
    if not await roles_repo.update(role_id, name, description, levels):
        raise HTTPException(404, "That role doesn't exist any more")
    logger.info(f"PUT /api/admin/roles/{role_id} | {user.username} saved {name!r} {levels}")
    return {"roleId": role_id}


@router.delete("/{role_id}", status_code=204)
async def delete_role(role_id: int, user: UserDB = Depends(get_current_admin_user)):
    _custom(role_id)
    if not await roles_repo.delete(role_id):
        raise HTTPException(409, "Someone still has this role. Give them another one first, then delete it.")
    logger.info(f"DELETE /api/admin/roles/{role_id} | {user.username}")
