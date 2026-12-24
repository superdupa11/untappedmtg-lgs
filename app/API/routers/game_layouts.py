import json
from fastapi import APIRouter, Depends, Request
from fastapi.exceptions import HTTPException
from API.handlers.logs import Logging
import API.handlers.sql_handler as sql
from API.classes.c_game_layout import GameLayout
from API.classes.c_auth import get_current_active_user, require_access


logger = Logging()
router = APIRouter(prefix="/api/gameLayouts", tags=['Game Layouts'], dependencies=[Depends(get_current_active_user)])


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validated_components(components, default_player_count: int) -> list:
    """Checks a layout's components before they're saved. The tablet draws one card per seat and
    the web game form caps a game at the player count, so the two must agree: seats 1..N each
    appear once, N is the player count, and every seat has a position and size. A team tag is one
    character (GameDetails.Team is NVARCHAR(1)), and a team layout needs at least two sides."""
    if not isinstance(components, list):
        raise HTTPException(400, "A layout needs its components")
    if default_player_count < 1:
        raise HTTPException(400, "A layout needs at least 1 player")
    seats = [c for c in components if isinstance(c, dict) and c.get('type') == 'player']
    numbers = [c.get('seat') for c in seats]
    if not all(isinstance(n, int) and not isinstance(n, bool) for n in numbers):
        raise HTTPException(400, "Every player card needs a seat number")
    if len(seats) != default_player_count:
        raise HTTPException(400, f"The layout has {len(seats)} player card(s) but a player count of {default_player_count}. "
                                 f"Add or remove player cards, or change the player count.")
    if sorted(numbers) != list(range(1, default_player_count + 1)):
        raise HTTPException(400, f"Seats must be numbered 1 to {default_player_count}, each used once (found {', '.join(str(n) for n in sorted(numbers))})")
    for c in seats:
        if not all(_is_number(c.get(k)) for k in ('cx', 'cy', 'w', 'h')) or c['w'] <= 0 or c['h'] <= 0:
            raise HTTPException(400, f"Seat {c['seat']} is missing its position or size")
        life = c.get('startingLife')
        if life is not None and (not isinstance(life, int) or isinstance(life, bool) or life < 1):
            raise HTTPException(400, f"Seat {c['seat']}'s starting life must be at least 1")
        team = c.get('team')
        if team is not None and (not isinstance(team, str) or len(team) != 1):
            raise HTTPException(400, f"Seat {c['seat']}'s team must be a single letter")
    teams = [c.get('team') for c in seats]
    if any(teams) and len({t or f"solo_{c['seat']}" for t, c in zip(teams, seats)}) < 2:
        raise HTTPException(400, "Every seat is on the same team. A team layout needs at least two sides.")
    return components


# The seat details a layout's iPad and iPhone versions share. Only position, size and rotation
# differ between them, along with the star, shapes and images.
SEAT_DETAILS = (('name', 'name'), ('color', 'color'), ('team', 'team'), ('startingLife', 'starting life'))


def _seats_by_number(components: list) -> dict:
    return {c['seat']: c for c in components if isinstance(c, dict) and c.get('type') == 'player'}


# A phone plays up to 4 players, so a layout with more seats has no iPhone
# version. Bigger games are left to syncing several devices as one game (Upkeep Tududi 473).
PHONE_MAX_SEATS = 4


def _validated_phone_components(phone_components, components: list, default_player_count: int) -> list:
    """Checks a layout's iPhone version (Tududi 463) against its iPad version, which has already
    passed _validated_components. It's checked the same way on its own, and must hold the same
    seats with the same details. Only layouts a phone can play (up to 4 seats) have one."""
    if default_player_count > PHONE_MAX_SEATS:
        raise HTTPException(400, f"Phones play up to {PHONE_MAX_SEATS} players, so a {default_player_count}-player "
                                 f"layout can't have an iPhone layout")
    try:
        _validated_components(phone_components, default_player_count)
    except HTTPException as exc:
        raise HTTPException(exc.status_code, f"iPhone layout: {exc.detail}")
    ipad = _seats_by_number(components)
    for seat, card in sorted(_seats_by_number(phone_components).items()):
        for key, label in SEAT_DETAILS:
            if card.get(key) != ipad[seat].get(key):
                raise HTTPException(400, f"Seat {seat}'s {label} is different on the iPad and iPhone layouts")
    return phone_components


def _phone_with_seat_details(phone_components: list, components: list) -> list:
    """A stored iPhone version, given the seat details of a new iPad version, for a save that
    leaves the iPhone version out. If the seats themselves changed it can't be kept."""
    ipad = _seats_by_number(components)
    phone_seats = [c.get('seat') for c in phone_components if isinstance(c, dict) and c.get('type') == 'player']
    if sorted(phone_seats) != sorted(ipad):
        raise HTTPException(400, "This layout's iPhone version has different seats from the new iPad version. "
                                 "Open it in the Layout Builder and save both versions together.")
    return [{**c, **{key: ipad[c['seat']].get(key) for key, _ in SEAT_DETAILS}}
            if isinstance(c, dict) and c.get('type') == 'player' else c
            for c in phone_components]


async def _request_body(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def _parsed_json(value):
    if not value:
        return None
    try:
        return json.loads(value)
    except Exception:
        return None


LAYOUT_COLUMNS = """gl.GameLayoutID, gl.LayoutKey, gl.LayoutName,
               gl.DefaultPlayerCount, gl.DefaultStartingLife, gl.DefaultHasTeams,
               gl.ComponentsJson, gl.SharedTeamResources, gl.PhoneComponentsJson"""
LAYOUT_HEADERS = ['gameLayoutId', 'layoutKey', 'layoutName', 'defaultPlayerCount', 'defaultStartingLife',
                  'defaultHasTeams', 'componentsJson', 'sharedTeamResources', 'phoneComponentsJson']


@router.get("")
async def get_layouts():
    logger.info("/gameLayouts")
    return await sql.select(f"""
        SELECT {LAYOUT_COLUMNS}
        FROM GameLayouts gl
        ORDER BY gl.GameLayoutID
    """, headers=LAYOUT_HEADERS)


@router.get("/byKey/{layout_key}")
async def get_layout_by_key(layout_key: str):
    logger.info(f"/gameLayouts/byKey/{layout_key}")
    results = await sql.select(f"""
        SELECT {LAYOUT_COLUMNS}
        FROM GameLayouts gl
        WHERE gl.LayoutKey = ?
        ORDER BY gl.GameLayoutID
    """, headers=LAYOUT_HEADERS, params=(layout_key,))
    if not results:
        raise HTTPException(status_code=404, detail=f"Layout key '{layout_key}' not found")
    row = results[0]
    row['components'] = _parsed_json(row.get('componentsJson')) or []
    # None until the iPhone version has been laid out; the app then arranges the seats itself.
    row['phoneComponents'] = _parsed_json(row.get('phoneComponentsJson'))
    return row


@router.post("/create", status_code=201)
async def create_layout(
    layout_key: str,
    layout_name: str,
    default_player_count: int,
    default_starting_life: int,
    default_has_teams: bool = False,
    default_shared_team_resources: bool = False,
    request: Request = None,
    _: dict = Depends(require_access("formats", "edit")),
):
    body = await _request_body(request)
    components = _validated_components(body.get('components'), default_player_count)
    phone_components = body.get('phoneComponents')
    if phone_components is not None:
        phone_components = _validated_phone_components(phone_components, components, default_player_count)

    gl = GameLayout()
    if await gl.create_game_layout(layout_key, layout_name, default_player_count, default_starting_life, default_has_teams, components, default_shared_team_resources, phone_components):
        return {"message": "GameLayout created successfully!", "gameLayoutId": gl.game_layout_id}
    raise HTTPException(400, f"Unable to create GameLayout | LayoutKey={layout_key}")


@router.patch("/{layout_id}", status_code=200)
async def update_layout(
    layout_id: int,
    layout_key: str,
    layout_name: str,
    default_player_count: int,
    default_starting_life: int,
    default_has_teams: bool = False,
    default_shared_team_resources: bool = False,
    request: Request = None,
    _: dict = Depends(require_access("formats", "edit")),
):
    rows = await sql.select("""
        SELECT gl.GameLayoutID, gl.PhoneComponentsJson FROM GameLayouts gl WHERE gl.GameLayoutID = ?
    """, headers=['gameLayoutId', 'phoneComponentsJson'], params=(layout_id,))
    if not rows:
        raise HTTPException(status_code=404, detail=f"GameLayoutID={layout_id} not found!")

    # Required here too: MTG_Stats_Update_GameLayout writes ComponentsJson as given, so leaving the
    # components out would wipe the layout's seats.
    body = await _request_body(request)
    components = _validated_components(body.get('components'), default_player_count)

    # The iPhone version is replaced when the body has one (null clears it). A body without one
    # keeps the stored version, with its seat details brought in line with the iPad's.
    if 'phoneComponents' in body:
        set_phone, phone_components = True, body['phoneComponents']
        if phone_components is not None:
            phone_components = _validated_phone_components(phone_components, components, default_player_count)
    else:
        stored = _parsed_json(rows[0].get('phoneComponentsJson'))
        set_phone = isinstance(stored, list)
        phone_components = _phone_with_seat_details(stored, components) if set_phone else None

    gl = GameLayout(layout_id)
    if await gl.update_game_layout(layout_key, layout_name, default_player_count, default_starting_life, default_has_teams, components, default_shared_team_resources, set_phone, phone_components):
        return {"message": "GameLayout updated successfully!", "gameLayoutId": layout_id}
    raise HTTPException(400, f"Unable to update GameLayout | GameLayoutID={layout_id}")


@router.delete("/{layout_id}", status_code=204)
async def delete_layout(layout_id: int, _: dict = Depends(require_access("formats", "edit"))):
    rows = await sql.select("""
        SELECT gl.GameLayoutID, gl.LayoutKey FROM GameLayouts gl WHERE gl.GameLayoutID = ?
    """, headers=['gameLayoutId', 'layoutKey'], params=(layout_id,))
    if not rows:
        raise HTTPException(status_code=404, detail=f"GameLayoutID={layout_id} not found!")
    # A format uses a layout as its default (GameFormats) or as one of its extras (GameFormatLayouts).
    usages = await sql.select("""
        SELECT gf.GameFormatName FROM GameFormats gf WHERE gf.GameLayoutID = ?
        UNION
        SELECT gf.GameFormatName FROM GameFormatLayouts gfl
        JOIN GameFormats gf ON gf.GameFormatID = gfl.GameFormatID
        WHERE gfl.GameLayoutID = ?
        ORDER BY 1
    """, headers=['gameFormatName'], params=(layout_id, layout_id))
    if usages:
        names = ', '.join(u['gameFormatName'] for u in usages)
        raise HTTPException(status_code=409, detail=f"Layout is used by {len(usages)} format(s): {names}. Remove it from those formats or delete them first.")
    gl = GameLayout(layout_id)
    if await gl.delete_game_layout():
        return {"message": f"GameLayoutID={layout_id} deleted successfully!"}
