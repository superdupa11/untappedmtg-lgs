"""RSVPs for events (Tududi 501): a player says they're coming, on this store's event page or on
UntappedMTG Central's, and staff turn the RSVPs into entrants.

Both sites keep a copy of every RSVP (TournamentRSVPs here). A change made here goes to Central with
its event (central_sync._tournament_payload), and one made there is pulled by central_sync.pull_rsvps.
The newest ChangedAt wins on both sides, so it doesn't matter which order they cross in. RsvpAt is a
player's place in line; event_view.py works out who has a spot and who's waiting from it.

An RSVP is one player's, in a team format too: staff put the teams together. Players who are already
entrants aren't in line, whether or not they RSVP'd.
"""
from datetime import date, datetime

import API.handlers.db as db
import API.handlers.sql_handler as sql
import API.handlers.tournaments as tm
from API.classes.c_player import compose_display_name
from API.handlers.event_view import rsvp_answer, rsvp_line, rsvp_summary, rsvps_open
from API.handlers.logs import Logging


logger = Logging()

CENTRAL_ACTOR = 'MTG-CENTRAL-RSVP'


async def rows(tournament_id: int) -> list[dict]:
    """Every RSVP to an event, canceled ones included."""
    found = await sql.select("""
        SELECT r.PlayerID, p.PlayerUUID, p.Active, r.Going, r.RsvpAt, r.ChangedAt, p.PlayerName, p.RealName,
               (SELECT u.Username FROM APIUsers u WHERE u.PlayerID = p.PlayerID ORDER BY u.UserID
                OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY)
        FROM TournamentRSVPs r JOIN Players p ON p.PlayerID = r.PlayerID
        WHERE r.TournamentID = ? ORDER BY r.RsvpAt, r.PlayerID""",
        headers=['player', 'playerUuid', 'active', 'going', 'at', 'changedAt', 'playerName', 'realName', 'username'],
        params=(tournament_id,))
    for r in found:
        r['displayName'] = compose_display_name(r.pop('realName'), r.pop('username'), r.pop('playerName'))
    return found


async def lineup(data: dict, today: date = None) -> dict:
    """An event's RSVPs (data from load_tournament): 'entered' (PlayerIDs), 'going' and 'waiting' (rows()
    in line order), and 'summary' for its pages, None while it takes no RSVPs."""
    t = data['tournament']
    entered = {p['playerId'] for e in data['entrants'] for p in e['players']}
    if not rsvps_open(t['rsvpMode'], t['status'], t['startDate'], today or date.today()):
        return {'entered': entered, 'going': [], 'waiting': [], 'summary': None}
    size = await tm.entrant_size(t['gameFormatId'])
    active = [r for r in await rows(t['tournamentId']) if r['active']]
    going, waiting = rsvp_line(active, entered, t['capacity'], len(data['entrants']), size)
    return {'entered': entered, 'going': going, 'waiting': waiting,
            'summary': rsvp_summary(t['rsvpMode'], len(going) + len(waiting), len(entered), len(data['entrants']), t['capacity'], size)}


async def _event(tournament_id: int) -> dict:
    data = await tm.load_tournament(tournament_id)
    if not data or data['tournament']['status'] == tm.DELETED:
        raise ValueError(f"TournamentID={tournament_id} Not Found")
    return data


async def answer(tournament_id: int, player_id: int | None) -> dict:
    """What the event page tells this player about their RSVP (event_view.rsvp_answer)."""
    return rsvp_answer(await lineup(await _event(tournament_id)), player_id, "Your account isn't linked to a player here yet. Ask the store to set that up.")


def _save(tournament_id: int, player_id: int, going: bool, actor: str) -> tuple:
    """ChangedAt always moves forward, so a change made here beats the one it replaces even if Central's
    clock is ahead of the store's."""
    return ("""
        INSERT INTO TournamentRSVPs (TournamentID, PlayerID, Going, RsvpAt, ChangedAt, CreatorID, UpdatorID)
        VALUES (?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, ?, ?)
        ON CONFLICT (TournamentID, PlayerID) DO UPDATE SET Going = EXCLUDED.Going,
            RsvpAt = CASE WHEN EXCLUDED.Going THEN EXCLUDED.RsvpAt ELSE TournamentRSVPs.RsvpAt END,
            ChangedAt = GREATEST(EXCLUDED.ChangedAt, TournamentRSVPs.ChangedAt + INTERVAL '1 millisecond'),
            UpdateDate = CURRENT_TIMESTAMP, UpdatorID = EXCLUDED.UpdatorID
        WHERE TournamentRSVPs.Going <> EXCLUDED.Going""", (tournament_id, player_id, going, actor, actor))


async def set_rsvp(tournament_id: int, player_id: int, going: bool, actor: str) -> None:
    """A player RSVPs or cancels, or staff take an RSVP off the list. Saying the same thing twice
    changes nothing."""
    async with tm._lock:
        data = await _event(tournament_id)
        line = await lineup(data)
        in_line = {r['player'] for r in line['going'] + line['waiting']}
        if going:
            if not line['summary']:
                raise ValueError("This event isn't taking RSVPs")
            if player_id in line['entered']:
                raise ValueError("You're already entered in this event")
            if player_id in in_line:
                return
            if line['summary']['soldOut']:
                raise ValueError("This event is sold out")
        elif player_id not in in_line:
            return
        if not await sql.exec_transaction([_save(tournament_id, player_id, going, actor), tm._touch(tournament_id, actor)]):
            raise SystemError(f"Couldn't save the RSVP to TournamentID={tournament_id}")
    logger.info(f"Event RSVPs | TournamentID={tournament_id} | PlayerID={player_id} | Going={going} by {actor}")


async def apply_from_central(tournament_uuid: str, player_uuid: str, going: bool, rsvp_at: datetime, changed_at: datetime) -> bool:
    """Saves a change a player made on Central, unless this store has a newer one. Returns whether it
    saved. The limit isn't checked again: Central checked it, and if both sites gave out the last spot
    the later player is simply next in line. The event isn't touched, since Central already has this."""
    async with db.transaction() as crsr:
        await crsr.execute("""
            INSERT INTO TournamentRSVPs (TournamentID, PlayerID, Going, RsvpAt, ChangedAt, CreatorID, UpdatorID)
            SELECT t.TournamentID, p.PlayerID, ?, ?, ?, ?, ? FROM Tournaments t, Players p
            WHERE t.TournamentUUID = ? AND t.Status = ? AND p.PlayerUUID = ?
            ON CONFLICT (TournamentID, PlayerID) DO UPDATE SET Going = EXCLUDED.Going, RsvpAt = EXCLUDED.RsvpAt,
                ChangedAt = EXCLUDED.ChangedAt, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = EXCLUDED.UpdatorID
            WHERE EXCLUDED.ChangedAt > TournamentRSVPs.ChangedAt""",
            (going, rsvp_at, changed_at, CENTRAL_ACTOR, CENTRAL_ACTOR, tournament_uuid, tm.DRAFT, player_uuid))
        return crsr.rowcount > 0
