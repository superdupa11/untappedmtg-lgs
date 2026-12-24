from fastapi import APIRouter, Depends
from fastapi.exceptions import HTTPException
from API.handlers.logs import Logging
import API.handlers.sql_handler as sql
from API.classes.c_game_format import GameFormat
from pydantic import BaseModel
from typing import List, Optional
from API.classes.c_auth import get_current_active_user, require_access, UserDB


logger = Logging()
# Any signed-in user reads (the tablet loads formats with a player's token). Writes are Admins'.
router = APIRouter(prefix="/api/gameFormats", tags=['Game Formats'], dependencies=[Depends(get_current_active_user)])


class FormatLayout(BaseModel):
    gameLayoutId: int
    startingLife: Optional[int] = None


class GameFormatLayouts(BaseModel):
    layouts: Optional[List[FormatLayout]] = None


async def _validated_layouts(layouts: List[FormatLayout]) -> list[dict]:
    """Checks the extra layouts a format can be played on before they're written: each layout
    exists and is listed once, and a starting-life override is at least 1."""
    ids = [l.gameLayoutId for l in layouts]
    if len(ids) != len(set(ids)):
        raise HTTPException(400, "A layout can only be listed once per format")
    if any(l.startingLife is not None and l.startingLife < 1 for l in layouts):
        raise HTTPException(400, "A layout's starting life must be at least 1")
    if ids:
        known = await sql.select(f"""
            SELECT gl.GameLayoutID FROM GameLayouts gl WHERE gl.GameLayoutID IN ({', '.join('?' for _ in ids)})
        """, headers=['gameLayoutId'], params=tuple(int(i) for i in ids))
        missing = set(ids) - {k['gameLayoutId'] for k in known}
        if missing:
            raise HTTPException(400, f"Unknown GameLayoutID(s): {', '.join(str(i) for i in sorted(missing))}")
    return [l.model_dump() for l in layouts]


async def _attach_layouts(formats: list[dict]) -> list[dict]:
    """Adds `layouts` to each format: every layout it can be played on, its default first, then the
    extras from GameFormatLayouts by seat count. The tablet offers these as the seat choice at game
    start. startingLife is resolved (the layout's override, else the format's own), and
    startingLifeOverride is the raw override for the admin form."""
    layout_rows = await sql.select("""
        SELECT gl.GameLayoutID, gl.LayoutKey, gl.LayoutName,
               gl.DefaultPlayerCount, gl.DefaultHasTeams, gl.SharedTeamResources
        FROM GameLayouts gl
        ORDER BY gl.GameLayoutID
    """, headers=['gameLayoutId', 'layoutKey', 'layoutName', 'playerCount', 'hasTeams', 'sharedTeamResources'])
    extra_rows = await sql.select("""
        SELECT gfl.GameFormatID, gfl.GameLayoutID, gfl.StartingLife
        FROM GameFormatLayouts gfl
        ORDER BY gfl.GameFormatID, gfl.GameLayoutID
    """, headers=['gameFormatId', 'gameLayoutId', 'startingLife'])
    layouts_by_id = {l['gameLayoutId']: l for l in layout_rows}
    extras_by_format = {}
    for row in extra_rows:
        extras_by_format.setdefault(row['gameFormatId'], []).append(row)

    for f in formats:
        default = layouts_by_id.get(f['gameLayoutId'])
        defaults = [{**default, 'startingLife': f['startingLife'], 'startingLifeOverride': None, 'isDefault': True}] if default else []
        extras = []
        for row in extras_by_format.get(f['gameFormatId'], []):
            layout = layouts_by_id.get(row['gameLayoutId'])
            if layout is None or row['gameLayoutId'] == f['gameLayoutId']:
                continue
            extras.append({
                **layout,
                'startingLife': row['startingLife'] if row['startingLife'] is not None else f['startingLife'],
                'startingLifeOverride': row['startingLife'],
                'isDefault': False,
            })
        extras.sort(key=lambda l: (l['playerCount'], l['layoutName']))
        f['layouts'] = defaults + extras
    return formats


class GameFormatPatch(BaseModel):
    gameFormatName: Optional[str] = None
    gameFormatCode: Optional[str] = None
    rulesDescription: Optional[str] = None
    startingLife: Optional[int] = None
    commanderDamage: Optional[int] = None
    maxCommanderDamage: Optional[int] = None
    hasPoisonCounters: Optional[int] = None
    maxPoisonCounters: Optional[int] = None
    active: Optional[int] = None
    gameLayoutId: Optional[int] = None
    scryfallFormatCode: Optional[str] = None
    # The extra layouts the format can be played on, replacing the whole list. Left out = unchanged.
    layouts: Optional[List[FormatLayout]] = None


@router.get("")
async def get_formats(page:int=1, page_size:int=50):
    logger.info("/gameFormats")
    parameters = []
    # LEFT JOIN GameLayouts so the response keeps returning layoutKey/playerCount/hasTeams/
    # sharedTeamResources denormalized (as before the GameLayouts decoupling) -- the Tablet
    # app's GameSettings/GameTracker build the player roster and fetch layout details from
    # these fields synchronously at format-selection time, so removing them from this
    # response would break live gameplay there. GameFormats itself no longer stores these
    # columns (single source of truth is GameLayouts now); this is a read-time join only.
    query = """
        SELECT gf.GameFormatID, gf.GameFormatName, RTRIM(gf.GameFormatCode), gf.RulesDescription,
               gl.LayoutKey, gl.DefaultPlayerCount, gf.StartingLife,
               gf.CommanderDamage, gf.MaxCommanderDamage,
               gf.HasPoisonCounters, gf.MaxPoisonCounters,
               gl.DefaultHasTeams, gl.SharedTeamResources, gf.Active,
               gf.GameLayoutID, gf.ScryfallFormatCode,
               gf.UpdateDate
        FROM GameFormats gf
        LEFT JOIN GameLayouts gl ON gl.GameLayoutID = gf.GameLayoutID
        """
    params = ()
    query += 'ORDER BY gf.GameFormatID'
    # (The page window used to be added before ORDER BY, which SQL Server refused.)
    if page_size > 0 and (page!=1 and page_size!=50):
        query += '\nOFFSET ? ROWS FETCH NEXT ? ROWS ONLY'
        params = (page_size * page, page_size)
    formats = await sql.select(query, params=params, headers=[
        'gameFormatId', 'gameFormatName', 'gameFormatCode', 'rulesDescription',
        'layoutKey', 'playerCount', 'startingLife',
        'commanderDamage', 'maxCommanderDamage',
        'hasPoisonCounters', 'maxPoisonCounters',
        'hasTeams', 'sharedTeamResources', 'active',
        'gameLayoutId', 'scryfallFormatCode', 'updatedDate'
    ])
    return await _attach_layouts(formats)


@router.post("/create", status_code=201)
async def create_format(
    format_name: str,
    format_code: str,
    game_layout_id: int,
    starting_life: int,
    commander_damage: bool,
    rules_description: str = None,
    max_commander_damage: int = None,
    has_poison_counters: bool = False,
    max_poison_counters: int = None,
    scryfall_format_code: str = None,
    body: Optional[GameFormatLayouts] = None,
    _: UserDB = Depends(require_access("formats", "edit")),
):
    layouts = await _validated_layouts(body.layouts) if body and body.layouts else []
    gf = GameFormat()
    if await gf.create_game_format(
        format_name, format_code, game_layout_id, starting_life,
        commander_damage, rules_description, max_commander_damage,
        has_poison_counters, max_poison_counters, scryfall_format_code
    ):
        if layouts and not await gf.set_game_format_layouts(layouts):
            raise HTTPException(500, f"GameFormatID={gf.game_format_id} was created, but its extra layouts couldn't be saved")
        return {"message": "GameFormat created successfully!", "gameFormatId": gf.game_format_id}
    return HTTPException(400, f"Unable to create GameFormat | FormatName={format_name} | GameLayoutID={game_layout_id}")


@router.get("/{format_id}", status_code=200)
async def get_format_by_id(format_id:int):
    logger.info(f"/gameFormats/{format_id}")
    gf = await sql.select("""
        SELECT gf.GameFormatID, gf.GameFormatName, RTRIM(gf.GameFormatCode), gf.RulesDescription,
               gl.LayoutKey, gl.DefaultPlayerCount, gf.StartingLife,
               gf.CommanderDamage, gf.MaxCommanderDamage,
               gf.HasPoisonCounters, gf.MaxPoisonCounters,
               gl.DefaultHasTeams, gl.SharedTeamResources, gf.Active,
               gf.GameLayoutID, gf.ScryfallFormatCode,
               gf.UpdateDate
        FROM GameFormats gf
        LEFT JOIN GameLayouts gl ON gl.GameLayoutID = gf.GameLayoutID
        WHERE gf.GameFormatID = ?
        """, params=(format_id,),
        headers=[
            'gameFormatId', 'gameFormatName', 'gameFormatCode', 'rulesDescription',
            'layoutKey', 'playerCount', 'startingLife',
            'commanderDamage', 'maxCommanderDamage',
            'hasPoisonCounters', 'maxPoisonCounters',
            'hasTeams', 'sharedTeamResources', 'active',
            'gameLayoutId', 'scryfallFormatCode', 'updatedDate'
        ])
    if len(gf) == 0:
        raise HTTPException(404, f"GameFormatID={format_id} not found!")
    return await _attach_layouts(gf)


@router.delete("/{format_id}", status_code=204)
async def delete_format(format_id: int, _: UserDB = Depends(require_access("formats", "edit"))):
    gf = GameFormat(format_id)
    gat_check = await sql.select("""
        SELECT gf.GameFormatID, gf.GameFormatName
        FROM GameFormats gf
        WHERE gf.GameFormatID = ?
        """,
        headers=['gameFormatId', 'gameFormatName'], params=(format_id,))
    if len(gat_check) == 0:
        raise HTTPException(status_code=404, detail=f"GameFormatID={format_id} not found!")
    if await gf.delete_game_format():
         return {"message": f"GameFormatID={format_id} deleted successfully!"}


@router.patch("/{format_id}")
async def patch_format(format_id: int, update_game_format: GameFormatPatch, _: UserDB = Depends(require_access("formats", "edit"))):
    gf = GameFormat(format_id)
    update_dict = {k: v for k, v in update_game_format.model_dump(exclude={'layouts'}).items() if v is not None}
    layouts = await _validated_layouts(update_game_format.layouts) if update_game_format.layouts is not None else None
    logger.info(f"PATCH /gameFormats/{format_id} - UpdateDict={update_dict} | Layouts={layouts}")
    gat_check = await sql.select("""
        SELECT gf.GameFormatID, gf.GameFormatName, RTRIM(gf.GameFormatCode), gf.RulesDescription,
               gf.StartingLife,
               gf.CommanderDamage, gf.MaxCommanderDamage,
               gf.HasPoisonCounters, gf.MaxPoisonCounters,
               gf.Active, gf.GameLayoutID, gf.ScryfallFormatCode
        FROM GameFormats gf
        WHERE gf.GameFormatID = ?
        """, params=(format_id,),
        headers=[
            'gameFormatId', 'gameFormatName', 'gameFormatCode', 'rulesDescription',
            'startingLife',
            'commanderDamage', 'maxCommanderDamage',
            'hasPoisonCounters', 'maxPoisonCounters',
            'active', 'gameLayoutId', 'scryfallFormatCode'
        ])
    if len(gat_check) == 0:
        raise HTTPException(status_code=404, detail=f"GameFormatID={format_id} not found!")
    # Patch first, so a changed default layout is in place before the proc skips it from the extras.
    # Also bumps UpdateDate when only layouts change, which is what tells tablets to refetch formats.
    if await gf.patch_game_format(update_dict):
        if layouts is not None and not await gf.set_game_format_layouts(layouts):
            raise HTTPException(status_code=500, detail=f"GameFormatID={format_id} was updated, but its extra layouts couldn't be saved")
        return {"results": f"GameFormatID={format_id} updated successfully", "reference": gat_check, "updates": update_dict, "layouts": layouts}
    raise HTTPException(status_code=400, detail=f"Unable to update GameFormatId={format_id} | UpdateDict={update_dict}")
