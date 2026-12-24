from fastapi import APIRouter, Depends
from fastapi.exceptions import HTTPException
from API.handlers.logs import Logging
import API.handlers.sql_handler as sql
from API.classes.c_elimination_method import EliminationMethod
from API.classes.c_auth import UserDB, get_current_active_user, require_access
from pydantic import BaseModel
from typing import Optional


logger = Logging()
router = APIRouter(prefix="/api/eliminationMethods", tags=['EliminationMethods'], dependencies=[Depends(get_current_active_user)])


class EliminationMethodPatch(BaseModel):
    eliminationMethod: Optional[str] = None
    hasCardReference: Optional[bool] = None


def _lower_oracle_ids(rows: list[dict]) -> list[dict]:
    """Scryfall oracle IDs in Scryfall's own lowercase form. SQL Server returned its
    uniqueidentifier columns uppercase; Postgres returns them lowercase."""
    for row in rows:
        if row.get('scryfallOracleId') is not None:
            row['scryfallOracleId'] = str(row['scryfallOracleId']).lower()
    return rows


@router.get("")
async def get_elimination_methods(has_card_reference: bool = None):
    logger.info("/eliminationMethods")
    parameters = []
    query = """
        SELECT em.EliminationMethodID, em.EliminationMethod, em.HasCardReference, emc.EliminationMethodCardID, emc.ScryfallOracleID, sc.CardName
        FROM EliminationMethods em
        LEFT JOIN EliminationMethodCards emc ON emc.EliminationMethodID = em.EliminationMethodID
        LEFT JOIN ScryfallCards sc ON sc.ScryfallOracleID = emc.ScryfallOracleID
        """
    params = ()
    if has_card_reference is not None:
        query += "WHERE em.HasCardReference = ?\n"
        params = (bool(has_card_reference),)
    query += 'ORDER BY em.EliminationMethodID, emc.EliminationMethodCardID'
    methods = await sql.select(query, headers=['eliminationMethodId','eliminationMethod','hasCardReference','eliminationMethodCardId','scryfallOracleId','cardName'],
                               params=params)
    return _lower_oracle_ids(methods)


@router.post("/create", status_code=201)
async def create_elimination_method(elimination_method: str, has_card_reference: bool, _: UserDB = Depends(require_access("lookups", "edit"))):
    logger.info("/eliminationMethods/create")
    em = EliminationMethod()
    if await em.create_elimination_method(elimination_method, has_card_reference):
        return {"message": "EliminationMethod created successfully!", "eliminationMethodId": em.elimination_method_id}
    return HTTPException(400, f"Unable to create EliminationMethod | EliminationMethod={elimination_method}")


@router.get("/{elimination_method_id}/cards")
async def get_elimination_method_cards(elimination_method_id: int):
    logger.info(f"/eliminationMethods/{elimination_method_id}/cards")
    query = """
        SELECT emc.EliminationMethodCardID, emc.EliminationMethodID, emc.ScryfallOracleID, sc.CardName
        FROM EliminationMethodCards emc
        LEFT JOIN ScryfallCards sc ON sc.ScryfallOracleID = emc.ScryfallOracleID
        WHERE emc.EliminationMethodID = ?
        ORDER BY emc.EliminationMethodCardID
        """
    cards = await sql.select(query, headers=['eliminationMethodCardId','eliminationMethodId','scryfallOracleId','cardName'],
                             params=(elimination_method_id,))
    return _lower_oracle_ids(cards)


@router.post("/{elimination_method_id}/cards/create", status_code=201)
async def create_elimination_method_card(elimination_method_id: int, scryfall_oracle_id: str, _: UserDB = Depends(require_access("lookups", "edit"))):
    logger.info(f"/eliminationMethods/{elimination_method_id}/cards/create")
    em_check = await sql.select("""
        SELECT em.EliminationMethodID FROM EliminationMethods em
        WHERE em.EliminationMethodID = ?
        """, headers=['eliminationMethodId'], params=(elimination_method_id,))
    if len(em_check) == 0:
        raise HTTPException(status_code=404, detail=f"EliminationMethodID={elimination_method_id} not found!")
    em = EliminationMethod(elimination_method_id)
    if await em.create_elimination_method_card(scryfall_oracle_id):
        return {"message": "EliminationMethodCard created successfully!", "eliminationMethodId": elimination_method_id}
    return HTTPException(400, f"Unable to create EliminationMethodCard | EliminationMethodID={elimination_method_id}")


@router.delete("/{elimination_method_id}/cards/{elimination_method_card_id}", status_code=204)
async def delete_elimination_method_card(elimination_method_id: int, elimination_method_card_id: int, _: UserDB = Depends(require_access("lookups", "edit"))):
    logger.info(f"/eliminationMethods/{elimination_method_id}/cards/{elimination_method_card_id}")
    card_check = await sql.select("""
        SELECT emc.EliminationMethodCardID FROM EliminationMethodCards emc
        WHERE emc.EliminationMethodCardID = ?
        AND emc.EliminationMethodID = ?
        """, headers=['eliminationMethodCardId'], params=(elimination_method_card_id, elimination_method_id,))
    if len(card_check) == 0:
        raise HTTPException(status_code=404, detail=f"EliminationMethodCardID={elimination_method_card_id} not found!")
    em = EliminationMethod(elimination_method_id)
    if await em.delete_elimination_method_card(elimination_method_card_id):
        return {"message": f"EliminationMethodCardID={elimination_method_card_id} deleted successfully!"}


@router.get("/{elimination_method_id}")
async def get_elimination_method_by_id(elimination_method_id: int):
    logger.info(f"/eliminationMethods/{elimination_method_id}")
    query = """
        SELECT em.EliminationMethodID, em.EliminationMethod, em.HasCardReference, emc.EliminationMethodCardID, emc.ScryfallOracleID, sc.CardName
        FROM EliminationMethods em
        LEFT JOIN EliminationMethodCards emc ON emc.EliminationMethodID = em.EliminationMethodID
        LEFT JOIN ScryfallCards sc ON sc.ScryfallOracleID = emc.ScryfallOracleID
        WHERE em.EliminationMethodID = ?
        ORDER BY emc.EliminationMethodCardID
        """
    ems = _lower_oracle_ids(await sql.select(query, headers=['eliminationMethodId','eliminationMethod','hasCardReference','eliminationMethodCardId','scryfallOracleId','cardName'],
                                             params=(elimination_method_id,)))
    if len(ems) == 0:
        raise HTTPException(status_code=404, detail=f"EliminationMethodID={elimination_method_id} not found!")
    return ems


@router.patch("/{elimination_method_id}")
async def patch_elimination_method(elimination_method_id: int, update_elimination_method: EliminationMethodPatch, _: UserDB = Depends(require_access("lookups", "edit"))):
    logger.info(f"PATCH /eliminationMethods/{elimination_method_id}")
    em = EliminationMethod(elimination_method_id)
    update_dict = {k: v for k, v in update_elimination_method.model_dump().items() if v is not None}
    logger.info(f"PATCH /eliminationMethods/{elimination_method_id} - UpdateDict={update_dict}")
    em_check = await sql.select("""
        SELECT em.EliminationMethodID, em.EliminationMethod, em.HasCardReference
        FROM EliminationMethods em
        WHERE em.EliminationMethodID = ?
        """, headers=['eliminationMethodId','eliminationMethod','hasCardReference'], params=(elimination_method_id,))
    if len(em_check) == 0:
        raise HTTPException(status_code=404, detail=f"EliminationMethodID={elimination_method_id} not found!")
    if await em.patch_elimination_method(update_dict):
        return {"results": f"EliminationMethodID={elimination_method_id} updated successfully", "reference": em_check, "updates": update_dict}
    raise HTTPException(status_code=400, detail=f"Unable to update EliminationMethodID={elimination_method_id} | UpdateDict={update_dict}")


@router.delete("/{elimination_method_id}", status_code=204)
async def delete_elimination_method(elimination_method_id: int, _: UserDB = Depends(require_access("lookups", "edit"))):
    logger.info(f"DELETE /eliminationMethods/{elimination_method_id}")
    em = EliminationMethod(elimination_method_id)
    em_check = await sql.select("""
        SELECT em.EliminationMethodID FROM EliminationMethods em
        WHERE em.EliminationMethodID = ?
        """, headers=['eliminationMethodId'], params=(elimination_method_id,))
    if len(em_check) == 0:
        raise HTTPException(status_code=404, detail=f"EliminationMethodID={elimination_method_id} not found!")
    if await em.delete_elimination_method():
        return {"message": f"EliminationMethodID={elimination_method_id} deleted successfully!"}
