"""Events API ("Events" in the UI; Tournament* in the tables): staff set up and run round-robin,
Swiss and playoff events. The engine is API/handlers/tournaments.py. Every write needs edit access to
events, except a player's own RSVP or a guest's. Each one ends by pushing the store's changed events to Central, when Central-Sync is on.
"""
from datetime import date, time
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

import API.handlers.config as cf
import API.handlers.event_rsvps as event_rsvps
import API.handlers.event_series as event_series
import API.handlers.sql_handler as sql
import API.handlers.tournaments as tournaments
from API.classes.c_auth import UserDB, get_current_active_user, require_access, updator_id
from API.classes.c_player import compose_display_name
from API.handlers.logs import Logging
from API.handlers.rate_limit import limiter


logger = Logging()
router = APIRouter(prefix="/api/events", tags=['Events'])


def _fail(exc: Exception):
    """The engine raises ValueError for anything staff can fix and SystemError when a save fails."""
    if isinstance(exc, ValueError):
        raise HTTPException(404 if str(exc).endswith("Not Found") else 400, str(exc))
    logger.error(f"Events API | {exc}")
    raise HTTPException(500, "The event couldn't be saved. Try again.")


def _actor(user: UserDB) -> str:
    return updator_id(user)


def _pushed(background_tasks: BackgroundTasks) -> None:
    from API.handlers.background_tasks import push_events_to_central
    background_tasks.add_task(push_events_to_central)


def _summary(state: dict | None) -> dict:
    """What a write answers with: the event's status and anything staff should look at."""
    if not state:
        return {"ok": True}
    return {"ok": True, "status": state.get('status'), "warnings": state.get('warnings', []),
            "ties": state.get('ties', [])}


class EventCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    gameFormatId: int
    startDate: date
    startTime: Optional[time] = None  # on the store's own clock
    bestOf: int = 1
    groupCount: int = 1
    playoffSize: int = 4  # 0 for no playoff
    # 'RoundRobin' or 'Swiss'. A Swiss event with no roundCount gets one from its entrants at the start.
    pairing: str = tournaments.ROUND_ROBIN
    roundCount: Optional[int] = None
    # A draft ('Booster') or sealed ('Sealed') event and its set, or neither.
    limitedType: Optional[str] = None
    setCode: Optional[str] = None
    capacity: Optional[int] = None  # the most entrants it takes; none for no limit
    # Takes RSVPs, with a 'Waitlist' once it's full or until it's 'SoldOut'. None for no RSVPs.
    rsvpMode: Optional[str] = None
    # Makes this the first date of a weekly event, with dates kept 12 weeks ahead (event_series.py).
    weekly: bool = False


def _clean_limited(values: dict) -> dict:
    """An empty type or set code is none, and set codes are kept in capitals."""
    for key in ('limitedType', 'setCode'):
        if key in values:
            values[key] = (values[key] or '').strip() or None
    if values.get('setCode'):
        values['setCode'] = values['setCode'].upper()
    return values


class EventPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    gameFormatId: Optional[int] = None
    startDate: Optional[date] = None
    bestOf: Optional[int] = None
    groupCount: Optional[int] = None
    playoffSize: Optional[int] = None
    pairing: Optional[str] = None
    # Also changes a weekly event's later dates that haven't started. A new startDate moves only this one.
    laterDates: bool = False
    # null clears these six; leaving one out keeps it.
    startTime: Optional[time] = None
    roundCount: Optional[int] = None
    limitedType: Optional[str] = None
    setCode: Optional[str] = None
    capacity: Optional[int] = None
    rsvpMode: Optional[str] = None


class Rsvp(BaseModel):
    going: bool


class GuestRsvp(BaseModel):
    going: bool
    name: Optional[str] = Field(default=None, max_length=200)


class GuestMatch(BaseModel):
    """Which player a guest is: an existing one, or the name for a new one."""
    playerId: Optional[int] = None
    newPlayer: Optional[str] = Field(default=None, max_length=200)


class RsvpEnter(BaseModel):
    playerIds: List[int] = Field(min_length=1, max_length=tournaments.MAX_CAPACITY)


class EntrantPlayer(BaseModel):
    playerId: int
    deckId: Optional[int] = None


class EntrantCreate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=100)
    players: List[EntrantPlayer]


class EntrantRename(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class EntrantMove(BaseModel):
    offset: int


class CallTime(BaseModel):
    called: bool = True


class MatchResult(BaseModel):
    entrant1Wins: int = Field(ge=0)
    entrant2Wins: int = Field(ge=0)


class TieOrder(BaseModel):
    entrantIds: List[int]


class PairRound(BaseModel):
    round: int
    # Pair the latest round again, while no game is attached to it.
    again: bool = False


class DropEntrant(BaseModel):
    dropped: bool = True


class AttachGame(BaseModel):
    gameId: int


# ── Reads ────────────────────────────────────────────────────────────

@router.get("", dependencies=[Depends(get_current_active_user)])
async def list_events():
    return await tournaments.list_tournaments()


@router.get("/{tournament_id}", dependencies=[Depends(get_current_active_user)])
async def get_event(tournament_id: int):
    state = await tournaments.tournament_state(tournament_id)
    if not state or state['tournament']['status'] == tournaments.DELETED:
        raise HTTPException(404, f"TournamentID={tournament_id} Not Found")
    return state


# ── Setup ────────────────────────────────────────────────────────────

@router.post("", status_code=201)
async def create_event(body: EventCreate, background_tasks: BackgroundTasks,
                       user: UserDB = Depends(require_access("events", "edit"))):
    limited = _clean_limited({"limitedType": body.limitedType, "setCode": body.setCode})
    try:
        if body.weekly:
            settings = {**body.model_dump(exclude={"startDate", "weekly"}), **limited, "name": body.name.strip()}
            ids = await event_series.create_series(settings, body.startDate, actor=_actor(user))
            tournament_id = ids[0]
        else:
            tournament_id = await tournaments.create_tournament(
                body.name.strip(), body.gameFormatId, body.startDate, body.bestOf, body.groupCount, body.playoffSize,
                limited["limitedType"], limited["setCode"], body.pairing, body.roundCount, body.startTime, body.capacity,
                body.rsvpMode, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    logger.info(f"Events API | TournamentID={tournament_id} created by {user.username}")
    _pushed(background_tasks)
    return {"tournamentId": tournament_id}


@router.patch("/{tournament_id}")
async def update_event(tournament_id: int, body: EventPatch, background_tasks: BackgroundTasks,
                       user: UserDB = Depends(require_access("events", "edit"))):
    changes = _clean_limited({k: v for k, v in body.model_dump(exclude_unset=True, exclude={'laterDates'}).items()
                              if v is not None or k in ('startTime', 'limitedType', 'setCode', 'roundCount', 'capacity', 'rsvpMode')})
    if 'name' in changes:
        changes['name'] = changes['name'].strip()
    try:
        save = event_series.update_later if body.laterDates else tournaments.update_tournament
        await save(tournament_id, changes, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return {"ok": True}


@router.delete("/{tournament_id}")
async def delete_event(tournament_id: int, background_tasks: BackgroundTasks,
                       user: UserDB = Depends(require_access("events", "edit"))):
    try:
        await tournaments.delete_tournament(tournament_id, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return {"ok": True}


@router.post("/{tournament_id}/stop-weekly")
async def stop_weekly(tournament_id: int, background_tasks: BackgroundTasks,
                      user: UserDB = Depends(require_access("events", "edit"))):
    """Ends a weekly event after this date. Later dates with entrants stay."""
    try:
        removed = await event_series.stop_series(tournament_id, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return {"ok": True, "removed": removed}


async def _check_players(player_ids: list[int]) -> dict:
    """The players, active ones only, by ID. 400 for any that aren't."""
    if not player_ids:
        raise HTTPException(400, "Pick at least one player")
    marks = ','.join('?' for _ in player_ids)
    rows = await sql.select(f"""
        SELECT p.PlayerID, p.PlayerName, p.RealName,
               (SELECT u.Username FROM APIUsers u WHERE u.PlayerID = p.PlayerID ORDER BY u.UserID
                OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY)
        FROM Players p WHERE p.Active = ? AND p.PlayerID IN ({marks})
        ORDER BY p.PlayerID""",
        headers=['playerId', 'playerName', 'realName', 'username'], params=(True, *player_ids))
    found = {r['playerId']: r for r in rows}
    missing = [p for p in player_ids if p not in found]
    if missing:
        raise HTTPException(400, f"PlayerID(s) {missing} aren't active players")
    return found


def _entrant_name(player: dict) -> str:
    return compose_display_name(player['realName'], player['username'], player['playerName'])[:100]


# ── RSVPs ────────────────────────────────────────────────────────────

@router.get("/{tournament_id}/rsvp")
async def get_rsvp(tournament_id: int, user: UserDB = Depends(get_current_active_user)):
    """What the event page tells the signed-in player about their RSVP (event_view.rsvp_answer)."""
    try:
        return await event_rsvps.answer(tournament_id, user.player_id)
    except (ValueError, SystemError) as exc:
        _fail(exc)


@router.post("/{tournament_id}/rsvp")
async def save_rsvp(tournament_id: int, body: Rsvp, background_tasks: BackgroundTasks,
                    user: UserDB = Depends(get_current_active_user)):
    """The signed-in player RSVPs to the event, or cancels. Only ever for themselves."""
    from API.handlers.central_sync import pull_rsvps_now
    if user.player_id is None:
        raise HTTPException(400, "Your account isn't linked to a player here yet")
    await pull_rsvps_now(max_age_seconds=5)  # someone may have just taken the last spot there
    try:
        await event_rsvps.set_rsvp(tournament_id, user.player_id, body.going, _actor(user))
        answer = await event_rsvps.answer(tournament_id, user.player_id)
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return answer


@router.post("/{tournament_id}/rsvps/enter", status_code=201)
async def enter_rsvps(tournament_id: int, body: RsvpEnter, background_tasks: BackgroundTasks,
                      user: UserDB = Depends(require_access("events", "edit"))):
    """Staff enter players from the RSVP list, in the order given. For one-player entrants: a team is
    put together with POST /entrants. Stops at the first that can't be entered; the ones before it stay."""
    found = await _check_players(body.playerIds)
    try:
        for player_id in body.playerIds:
            await tournaments.add_entrant(tournament_id, _entrant_name(found[player_id]), [(player_id, None)], actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    finally:
        _pushed(background_tasks)
    return {"ok": True, "entered": len(body.playerIds)}


@router.delete("/{tournament_id}/rsvps/{player_id}")
async def remove_rsvp(tournament_id: int, player_id: int, background_tasks: BackgroundTasks,
                      user: UserDB = Depends(require_access("events", "edit"))):
    """Staff take a player's RSVP off the list. The player can RSVP again."""
    try:
        await event_rsvps.set_rsvp(tournament_id, player_id, False, _actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return {"ok": True}


# ── Guests: RSVPs without an account ─────────────────────────────────

GUEST_COOKIE_DAYS = 180


def _guest_cookie(tournament_id: int) -> dict:
    """A cookie of its own for each event, sent only to the two routes below. The server sets it because
    Safari forgets what a page's own script stores after a week, and an event can be months away."""
    return {"key": f"guest_rsvp_{tournament_id}", "path": f"/api/events/{tournament_id}/guest-rsvp", "httponly": True, "samesite": "lax",
            "secure": cf.load_config('Server-Info').get('secure_cookies', False)}


@router.get("/{tournament_id}/guest-rsvp")
async def get_guest_rsvp(tournament_id: int, request: Request):
    """What the event page tells someone who isn't signed in: the RSVP made on this phone, if there is one."""
    try:
        return await event_rsvps.guest_answer(tournament_id, request.cookies.get(f"guest_rsvp_{tournament_id}"))
    except (ValueError, SystemError) as exc:
        _fail(exc)


# Everyone in the store may share one address, and so does everyone behind a proxy, so this only stops a script.
@router.post("/{tournament_id}/guest-rsvp")
@limiter.limit("40/minute")
async def save_guest_rsvp(tournament_id: int, body: GuestRsvp, request: Request, response: Response, background_tasks: BackgroundTasks):
    """Someone without an account RSVPs with their name, or cancels the RSVP made on this phone."""
    from API.handlers.central_sync import pull_rsvps_now
    await pull_rsvps_now(max_age_seconds=5)  # someone may have just taken the last spot there
    cookie = _guest_cookie(tournament_id)
    try:
        token = await event_rsvps.set_guest_rsvp(tournament_id, request.cookies.get(cookie["key"]), body.going, body.name)
        answer = await event_rsvps.guest_answer(tournament_id, token)
    except (ValueError, SystemError) as exc:
        _fail(exc)
    if token:
        response.set_cookie(value=token, max_age=GUEST_COOKIE_DAYS * 86400, **cookie)
    else:
        response.delete_cookie(**cookie)
    _pushed(background_tasks)
    return answer


@router.post("/{tournament_id}/guests/{guest_id}/check-in", status_code=201)
async def check_in_guest(tournament_id: int, guest_id: int, body: GuestMatch, background_tasks: BackgroundTasks,
                         user: UserDB = Depends(require_access("events", "edit"))):
    """Staff say which player a guest is, or make them a new one, and enter them. In a team format they
    only become that player's RSVP: the team is put together with POST /entrants."""
    if body.playerId is not None:
        await _check_players([body.playerId])
    elif not user.can("players", "edit"):
        raise HTTPException(403, "Your role can't add players. Pick one that exists.")
    try:
        player_id = await event_rsvps.match_guest(tournament_id, guest_id, body.playerId, body.newPlayer, _actor(user))
        event = await tournaments.load_tournament(tournament_id)
        entered = await tournaments.entrant_size(event['tournament']['gameFormatId']) == 1
        if entered:
            player = (await _check_players([player_id]))[player_id]
            await tournaments.add_entrant(tournament_id, _entrant_name(player), [(player_id, None)], actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    if body.playerId is None:  # as adding one on the Players page does
        from API.handlers.background_tasks import send_ntfy_notification
        background_tasks.add_task(send_ntfy_notification, f"Player={body.newPlayer} successfully created!")
    _pushed(background_tasks)
    return {"ok": True, "playerId": player_id, "entered": entered}


@router.delete("/{tournament_id}/guests/{guest_id}")
async def remove_guest(tournament_id: int, guest_id: int, background_tasks: BackgroundTasks,
                       user: UserDB = Depends(require_access("events", "edit"))):
    """Staff take a guest's RSVP off the list. They can RSVP again."""
    try:
        await event_rsvps.remove_guest(tournament_id, guest_id, _actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return {"ok": True}


# ── Entrants ─────────────────────────────────────────────────────────

@router.post("/{tournament_id}/entrants", status_code=201)
async def add_entrant(tournament_id: int, body: EntrantCreate, background_tasks: BackgroundTasks,
                      user: UserDB = Depends(require_access("events", "edit"))):
    """A team for a team format (its name and players), or one player for a duel. A duel entrant
    goes by its player's name, so its name is optional."""
    found = await _check_players([p.playerId for p in body.players])
    name = (body.name or '').strip()
    if not name:
        if len(body.players) != 1:
            event = await tournaments.load_tournament(tournament_id)
            if not event:
                raise HTTPException(404, f"TournamentID={tournament_id} Not Found")
            try:
                size = await tournaments.entrant_size(event['tournament']['gameFormatId'])
            except ValueError as exc:
                _fail(exc)
            raise HTTPException(400, "Give the team a name" if size > 1 else "Each entrant needs 1 player")
        name = _entrant_name(found[body.players[0].playerId])
    try:
        entrant_id = await tournaments.add_entrant(tournament_id, name, [(p.playerId, p.deckId) for p in body.players],
                                                   actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return {"entrantId": entrant_id}


@router.patch("/entrants/{entrant_id}")
async def rename_entrant(entrant_id: int, body: EntrantRename, background_tasks: BackgroundTasks,
                         user: UserDB = Depends(require_access("events", "edit"))):
    try:
        await tournaments.rename_entrant(entrant_id, body.name.strip(), actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return {"ok": True}


@router.delete("/entrants/{entrant_id}")
async def remove_entrant(entrant_id: int, background_tasks: BackgroundTasks,
                         user: UserDB = Depends(require_access("events", "edit"))):
    try:
        await tournaments.remove_entrant(entrant_id, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return {"ok": True}


@router.post("/entrants/{entrant_id}/move")
async def move_entrant(entrant_id: int, body: EntrantMove, background_tasks: BackgroundTasks,
                       user: UserDB = Depends(require_access("events", "edit"))):
    try:
        await tournaments.move_entrant(entrant_id, -1 if body.offset < 0 else 1, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return {"ok": True}


# ── Running it ───────────────────────────────────────────────────────

@router.post("/{tournament_id}/start")
async def start_event(tournament_id: int, background_tasks: BackgroundTasks,
                      user: UserDB = Depends(require_access("events", "edit"))):
    try:
        await tournaments.start_tournament(tournament_id, actor=_actor(user))
        state = await tournaments.recompute_tournament(tournament_id, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    logger.info(f"Events API | TournamentID={tournament_id} started by {user.username}")
    _pushed(background_tasks)
    return _summary(state)


@router.post("/{tournament_id}/rounds")
async def pair_round(tournament_id: int, body: PairRound, background_tasks: BackgroundTasks,
                     user: UserDB = Depends(require_access("events", "edit"))):
    """Pairs a Swiss event's next round, or its latest one again."""
    try:
        state = await tournaments.pair_round(tournament_id, body.round, body.again, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return _summary(state)


@router.post("/{tournament_id}/playoff")
async def start_playoff(tournament_id: int, background_tasks: BackgroundTasks,
                        user: UserDB = Depends(require_access("events", "edit"))):
    """Starts a Swiss event's playoff. A round robin's starts by itself."""
    try:
        state = await tournaments.start_playoff(tournament_id, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return _summary(state)


@router.post("/entrants/{entrant_id}/drop")
async def drop_entrant(entrant_id: int, body: DropEntrant, background_tasks: BackgroundTasks,
                       user: UserDB = Depends(require_access("events", "edit"))):
    """Drops an entrant, who loses the matches they haven't finished, or brings them back."""
    try:
        state = await tournaments.drop_entrant(entrant_id, body.dropped, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return _summary(state)


@router.post("/{tournament_id}/end")
async def end_event(tournament_id: int, background_tasks: BackgroundTasks,
                    user: UserDB = Depends(require_access("events", "edit"))):
    try:
        state = await tournaments.end_tournament(tournament_id, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return _summary(state)


@router.post("/{tournament_id}/reopen")
async def reopen_event(tournament_id: int, background_tasks: BackgroundTasks,
                       user: UserDB = Depends(require_access("events", "edit"))):
    try:
        state = await tournaments.reopen_tournament(tournament_id, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return _summary(state)


@router.post("/matches/{match_id}/call-time")
async def call_time(match_id: int, body: CallTime, background_tasks: BackgroundTasks,
                    user: UserDB = Depends(require_access("events", "edit"))):
    try:
        state = await tournaments.call_time(match_id, body.called, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return _summary(state)


@router.post("/matches/{match_id}/result")
async def set_result(match_id: int, body: MatchResult, background_tasks: BackgroundTasks,
                     user: UserDB = Depends(require_access("events", "edit"))):
    """Staff set a match's result by hand, over whatever its games say."""
    try:
        state = await tournaments.set_result(match_id, (body.entrant1Wins, body.entrant2Wins), actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return _summary(state)


@router.delete("/matches/{match_id}/result")
async def clear_result(match_id: int, background_tasks: BackgroundTasks,
                       user: UserDB = Depends(require_access("events", "edit"))):
    """Takes back a result staff set, so the match's games decide it again."""
    try:
        state = await tournaments.set_result(match_id, None, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return _summary(state)


@router.post("/{tournament_id}/ties")
async def order_tie(tournament_id: int, body: TieOrder, background_tasks: BackgroundTasks,
                    user: UserDB = Depends(require_access("events", "edit"))):
    """Staff put a tie the rules left open in order, best first."""
    try:
        state = await tournaments.order_tie(tournament_id, body.entrantIds, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return _summary(state)


@router.delete("/{tournament_id}/ties")
async def clear_ties(tournament_id: int, background_tasks: BackgroundTasks,
                     user: UserDB = Depends(require_access("events", "edit"))):
    try:
        state = await tournaments.clear_tiebreaks(tournament_id, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return _summary(state)


@router.post("/matches/{match_id}/games")
async def attach_game(match_id: int, body: AttachGame, background_tasks: BackgroundTasks,
                      user: UserDB = Depends(require_access("events", "edit"))):
    try:
        state = await tournaments.attach_game(body.gameId, match_id, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return _summary(state)


@router.delete("/games/{game_id}")
async def detach_game(game_id: int, background_tasks: BackgroundTasks,
                      user: UserDB = Depends(require_access("events", "edit"))):
    try:
        state = await tournaments.detach_game(game_id, actor=_actor(user))
    except (ValueError, SystemError) as exc:
        _fail(exc)
    _pushed(background_tasks)
    return _summary(state)
