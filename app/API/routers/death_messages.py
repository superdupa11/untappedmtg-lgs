from fastapi import APIRouter, Depends
from fastapi.exceptions import HTTPException
from API.handlers.logs import Logging
import API.handlers.sql_handler as sql
import API.classes.c_death_message as dm
from API.classes.c_auth import get_current_active_user, require_access, UserDB
from pydantic import BaseModel
from typing import Optional


class DeathMessagePatch(BaseModel):
    deathMessage: Optional[str] = None
    friendly: Optional[bool] = None


logger = Logging()
# Any signed-in user reads. Writes are Admins'.
router = APIRouter(prefix="/api/deathMessages", tags=['DeathMessages'], dependencies=[Depends(get_current_active_user)])


@router.get("")
async def get_messages(friendly:bool = None):
    logger.info("/deathMessages")
    parameters = []
    query = """
        SELECT dm.DeathMessageID, dm.DeathMessage, dm.Friendly
        FROM DeathMessages dm
        """
    params = ()
    if friendly:
        query += "WHERE dm.Friendly = ?\n"
        params = (True,)
    query += 'ORDER BY dm.DeathMessageID'
    messages = await sql.select(query, headers=['deathMessageId', 'deathMessage', 'friendly'], params=params)
    return messages


@router.get("/{death_message_id}")
async def get_messages_by_id(death_message_id: int):
    logger.info(f"/deathMessages/{death_message_id}")
    messages = await sql.select("""
        SELECT dm.DeathMessageID, dm.DeathMessage, dm.Friendly
        FROM DeathMessages dm
        WHERE dm.DeathMessageID = ?
        """
        ,headers=['deathMessageId', 'deathMessage', 'friendly'], params=(death_message_id,))
    return messages


@router.post("/create")
async def create_message_record(death_message:str, friendly:bool = False, _: UserDB = Depends(require_access("lookups", "edit"))):
    logger.info("/deathMessages/create")
    message = dm.DeathMessage(death_message=death_message, friendly=friendly)
    logger.info(f"/deathMessages/create | {death_message}")
    if await message.create_message():
        return {"deathMessageId": message.death_message_id, "results": f'DeathMessage="{message.death_message}"" - created successfully'}


@router.delete("/deathMessages/{death_message_id}")
async def delete_message_record(death_message_id: int, _: UserDB = Depends(require_access("lookups", "edit"))):
    message = dm.DeathMessage()
    logger.info(f"/deathMessages/delete | DeckID: {death_message_id}")
    if await message.delete_message(death_message_id=death_message_id):
        return {"results": f"DeathMessageID={death_message_id} - deleted successfully"}


@router.patch("/{death_message_id}")
async def patch_message_record(death_message_id: int, update_death_message: DeathMessagePatch, _: UserDB = Depends(require_access("lookups", "edit"))):
    logger.info(f"PATCH /deathMessages/{death_message_id}")
    message_row = await sql.select("""
        SELECT dm.DeathMessageID, dm.DeathMessage, dm.Friendly
        FROM DeathMessages dm
        WHERE dm.DeathMessageID = ?
        """, headers=['deathMessageId', 'deathMessage', 'friendly'], params=(death_message_id,))
    if len(message_row) == 0:
        raise HTTPException(404, f"DeathMessageID={death_message_id} Not Found")
    update_dict = {k: v for k, v in update_death_message.model_dump().items() if v is not None}
    message = dm.DeathMessage()
    logger.info(f"PATCH /deathMessages/{death_message_id} - UpdateDict={update_dict}")
    if await message.patch_message(death_message_id, update_dict):
        return {"results": f"DeathMessageID={death_message_id} updated successfully", "reference": message_row[0], "updates": update_dict}
