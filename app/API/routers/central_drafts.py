from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, Field

import API.handlers.draft_import as draft_import
from API.classes.c_auth import UserDB, get_current_active_user


router = APIRouter(prefix="/api/central/deck-drafts", tags=['Central'], dependencies=[Depends(get_current_active_user)])


class DraftPick(BaseModel):
    draftUuids: list[str] = Field(max_length=25)


class DraftCode(BaseModel):
    code: str = Field(max_length=20)


@router.get("/offers")
async def get_draft_offers(background: BackgroundTasks, gameFormatCode: Optional[str] = Query(None, max_length=10),
                           current_user: UserDB = Depends(get_current_active_user)):
    """The deck drafts this player made on UntappedMTG Central that they can import here, optionally one
    format only. Shown after login; never imports anything by itself."""
    return await draft_import.get_offers(current_user, background, gameFormatCode)


@router.post("/send-code")
async def send_draft_code(current_user: UserDB = Depends(get_current_active_user)):
    """Central emails the player a code. Typed in here (/confirm), it shows Central the email this
    store has for them is theirs, which it needs before offering their drafts here. Once per store."""
    return await draft_import.send_code(current_user)


@router.post("/confirm")
async def confirm_draft_code(body: DraftCode, current_user: UserDB = Depends(get_current_active_user)):
    return await draft_import.confirm_code(current_user, body.code)


@router.post("/import")
async def import_draft_decks(body: DraftPick, background: BackgroundTasks,
                             current_user: UserDB = Depends(get_current_active_user)):
    return await draft_import.import_drafts(current_user, body.draftUuids, background)


@router.post("/dismiss")
async def dismiss_draft_offers(body: DraftPick, current_user: UserDB = Depends(get_current_active_user)):
    """"Don't offer here": Central stops offering these drafts at this store."""
    return await draft_import.dismiss_drafts(current_user, body.draftUuids)
