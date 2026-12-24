from fastapi import APIRouter, Depends
from fastapi.exceptions import HTTPException
from API.handlers.logs import Logging
import API.handlers.sql_handler as sql
from API.classes.c_damage_type import DamageType
from pydantic import BaseModel
from typing import Optional
from API.classes.c_auth import get_current_active_user, require_access, UserDB


logger = Logging()
# Any signed-in user reads. Writes are Admins'.
router = APIRouter(prefix="/api/damageTypes", tags=['Damage Types'], dependencies=[Depends(get_current_active_user)])


class DamageTypePatch(BaseModel):
    typeName: Optional[str] = None
    description: Optional[str] = None


@router.get("")
async def damage_types_list(page:int=1, page_size:int=50):
    logger.info("/damageTypes")
    parameters = []
    query = """
        SELECT dt.DamageTypeID, dt.TypeName, dt.Description
        FROM DamageTypes dt
        """
    params = ()
    query += 'ORDER BY dt.DamageTypeID'
    # (The page window used to be added before ORDER BY, which SQL Server refused.)
    if page_size > 0 and (page!=1 and page_size!=50):
        query += '\nOFFSET ? ROWS FETCH NEXT ? ROWS ONLY'
        params = (page_size * page, page_size)
    return await sql.select(query, headers=['damageTypeId', 'typeName', 'description'], params=params)


@router.post("/create", status_code=201)
async def create_damage_type(type_name:str, description:str=None, _: UserDB = Depends(require_access("lookups", "edit"))):
    dt = DamageType()
    if await dt.create_damage_type(type_name, description):
         return {"message": "DamageType created successfully!", "damageTypeId": dt.damage_type_id}
    return HTTPException(400, f"Unable to create DamageType | TypeName={type_name} | Description={description}")


@router.get("/{damage_type_id}", status_code=200)
async def get_damage_type_by_id(damage_type_id:int):
    logger.info(f"/damageTypes/{damage_type_id}")
    dt = await sql.select("""
        SELECT dt.DamageTypeID, dt.TypeName, dt.Description
        FROM DamageTypes dt
        WHERE dt.DamageTypeID = ?
        """
        ,headers=['damageTypeId', 'typeName', 'description'], params=(damage_type_id,))
    if len(dt) == 0:
        raise HTTPException(404, f"DamageTypeID={damage_type_id} not found!")
    return dt


@router.delete("/{damage_type_id}", status_code=204)
async def delete_damage_type(damage_type_id: int, _: UserDB = Depends(require_access("lookups", "edit"))):
    dt = DamageType(damage_type_id)
    dt_check = await sql.select("""
        SELECT dt.DamageTypeID, dt.TypeName, dt.Description
        FROM DamageTypes dt
        WHERE dt.DamageTypeID = ?
        """
        ,headers=['damageTypeId', 'typeName', 'description'], params=(damage_type_id,))
    if len(dt_check) == 0:
        raise HTTPException(status_code=404, detail=f"DamageTypeID={damage_type_id} not found!")
    if await dt.delete_damage_type():
         return {"message": f"DamageTypeID={damage_type_id} deleted successfully!"}


@router.patch("/{damage_type_id}")
async def patch_damage_type_record(damage_type_id: int, update_damage_type: DamageTypePatch, _: UserDB = Depends(require_access("lookups", "edit"))):
    dt = DamageType(damage_type_id)
    update_dict = {k: v for k, v in update_damage_type.model_dump().items() if v is not None}
    logger.info(f"PATCH /damageTypes/{damage_type_id} - UpdateDict={update_dict}")
    dt_check = await sql.select("""
        SELECT dt.DamageTypeID, dt.TypeName, dt.Description
        FROM DamageTypes dt
        WHERE dt.DamageTypeID = ?
        """
        ,headers=['damageTypeId', 'typeName', 'description'], params=(damage_type_id,))
    if len(dt_check) == 0:
        raise HTTPException(status_code=404, detail=f"DamageTypeID={damage_type_id} not found!")
    if await dt.patch_damage_type(update_dict):
         return {"results": f"DamageTypeID={damage_type_id} updated successfully", "reference": dt_check, "updates": update_dict}
    raise HTTPException(status_code=400, detail=f"Unable to update DamageTypeId={damage_type_id} | UpdateDict={update_dict}")
