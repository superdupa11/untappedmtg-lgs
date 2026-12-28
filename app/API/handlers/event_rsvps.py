"""RSVPs for events (Tududi 501): a player says they're coming, on this store's event page or on
UntappedMTG Central's, and staff turn the RSVPs into entrants.

Both sites keep a copy of every RSVP (TournamentRSVPs here). A change made here goes to Central with
its event (central_sync._tournament_payload), and one made there is pulled by central_sync.pull_rsvps.
The newest ChangedAt wins on both sides, so it doesn't matter which order they cross in. RsvpAt is a
player's place in line; event_view.py works out who has a spot and who's waiting from it.

An RSVP is one player's, in a team format too: staff put the teams together. Players who are already
entrants aren't in line, whether or not they RSVP'd.

Someone without an account can RSVP as a guest, with only a name (TournamentGuestRSVPs, Tududi 504).
They're in the same line. When they turn up, staff say which player they are, or make them one, and
match_guest() moves the RSVP to that player. So a public form never adds to the player list. Guests'
names are for staff only: they aren't on the event's page and don't go to Central, which gets only when
each guest joined the line, to count them and work out the same waitlist.
"""
import hashlib
import secrets
import unicodedata
from datetime import date, datetime

import API.handlers.db as db
import API.handlers.sql_handler as sql
import API.handlers.tournaments as tm
from API.classes.c_player import Player, compose_display_name
from API.handlers.event_view import rsvp_answer, rsvp_line, rsvp_summary, rsvps_open
from API.handlers.logs import Logging


logger = Logging()

CENTRAL_ACTOR = 'MTG-CENTRAL-RSVP'
GUEST_ACTOR = 'MTG-GUEST-RSVP'
GUEST_NAME_MAX = 50
MAX_GUESTS = 200  # in one event. Anyone can send the form, and an event may have no limit of its own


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


def _guest_key(guest_id: int) -> str:
    """What stands for a guest in the line-up, where a player has their PlayerID."""
    return f"guest-{guest_id}"


async def guests(tournament_id: int) -> list[dict]:
    """The guests staff haven't matched to a player yet, as the line-up takes them. Only they have 'guest'."""
    found = await sql.select("SELECT GuestRsvpID, GuestName, RsvpAt FROM TournamentGuestRSVPs "
                             "WHERE TournamentID = ? AND PlayerID IS NULL ORDER BY RsvpAt, GuestRsvpID",
                             headers=['guest', 'displayName', 'at'], params=(tournament_id,))
    return [{**g, 'player': _guest_key(g['guest']), 'playerUuid': _guest_key(g['guest']), 'going': True} for g in found]


async def lineup(data: dict, today: date = None) -> dict:
    """An event's RSVPs (data from load_tournament): 'entered' (PlayerIDs), 'going' and 'waiting' (rows()
    and guests() in line order), and 'summary' for its pages, None while it takes no RSVPs."""
    t = data['tournament']
    entered = {p['playerId'] for e in data['entrants'] for p in e['players']}
    if not rsvps_open(t['rsvpMode'], t['status'], t['startDate'], today or date.today()):
        return {'entered': entered, 'going': [], 'waiting': [], 'summary': None}
    size = await tm.entrant_size(t['gameFormatId'])
    active = [r for r in await rows(t['tournamentId']) if r['active']] + await guests(t['tournamentId'])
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


# ── Guests ───────────────────────────────────────────────────────────

def clean_guest_name(value: str | None) -> str:
    """A guest's name as staff see it: one line, single spaces, and no invisible characters."""
    name = ''.join(c for c in ' '.join(unicodedata.normalize('NFC', value or '').split()) if c.isprintable()).strip()
    if len(name) < 2 or not any(c.isalpha() for c in name):
        raise ValueError("Enter your name, so the store can find you on the list")
    if len(name) > GUEST_NAME_MAX:
        raise ValueError(f"Use a shorter name, up to {GUEST_NAME_MAX} characters")
    return name


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def _guest_of(tournament_id: int, token: str | None) -> dict | None:
    """The guest whose cookie this is. Their playerId is None until staff match them to a player."""
    found = await sql.select("SELECT GuestRsvpID, GuestName, PlayerID FROM TournamentGuestRSVPs WHERE TournamentID = ? AND TokenHash = ?",
                             headers=['guest', 'name', 'playerId'], params=(tournament_id, _hash(token))) if token else []
    return found[0] if found else None


async def _names_taken(tournament_id: int) -> set[str]:
    """The names already in an event, as its pages and staff see them, in lower case."""
    players = await sql.select("""
        SELECT p.RealName, (SELECT u.Username FROM APIUsers u WHERE u.PlayerID = p.PlayerID ORDER BY u.UserID
                            OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY), p.PlayerName
        FROM Players p WHERE p.PlayerID IN (
            SELECT r.PlayerID FROM TournamentRSVPs r WHERE r.TournamentID = ? AND r.Going
            UNION SELECT tep.PlayerID FROM TournamentEntrantPlayers tep JOIN TournamentEntrants te ON te.EntrantID = tep.EntrantID
                  WHERE te.TournamentID = ?)""",
        headers=['realName', 'username', 'playerName'], params=(tournament_id, tournament_id))
    return {name.casefold() for name in [compose_display_name(p['realName'], p['username'], p['playerName']) for p in players]
            + [g['displayName'] for g in await guests(tournament_id)]}


async def guest_answer(tournament_id: int, token: str | None) -> dict:
    """What the event page tells someone who isn't signed in: rsvp_answer, and the 'name' they RSVP'd with."""
    line = await lineup(await _event(tournament_id))
    guest = await _guest_of(tournament_id, token)
    key = 'no RSVP' if not guest else guest['playerId'] or _guest_key(guest['guest'])
    return {**rsvp_answer(line, key, ''), 'name': guest['name'] if guest else None}


async def set_guest_rsvp(tournament_id: int, token: str | None, going: bool, name: str = None) -> str | None:
    """A guest RSVPs with their name, or cancels, which forgets it. Returns the key for their cookie."""
    guest = await _guest_of(tournament_id, token)
    if guest and guest['playerId']:
        await set_rsvp(tournament_id, guest['playerId'], going, GUEST_ACTOR)
        return token
    if not going:
        if guest:
            await remove_guest(tournament_id, guest['guest'], GUEST_ACTOR)
        return None
    async with tm._lock:
        line = await lineup(await _event(tournament_id))
        if guest and any(r.get('guest') == guest['guest'] for r in line['going'] + line['waiting']):
            return token
        if not line['summary']:
            raise ValueError("This event isn't taking RSVPs")
        if line['summary']['soldOut']:
            raise ValueError("This event is sold out")
        name = clean_guest_name(name)
        if name.casefold() in await _names_taken(tournament_id):
            raise ValueError("Someone on the list already has that name. Add your last initial.")
        if sum('guest' in r for r in line['going'] + line['waiting']) >= MAX_GUESTS:
            raise ValueError("This event can't take more guests. Sign in to RSVP, or ask the store.")
        token = secrets.token_urlsafe(24)
        if not await sql.exec_transaction([
                ("INSERT INTO TournamentGuestRSVPs (TournamentID, GuestName, TokenHash, RsvpAt, UpdatorID) "
                 "VALUES (?, ?, ?, CURRENT_TIMESTAMP, ?)", (tournament_id, name, _hash(token), GUEST_ACTOR)),
                tm._touch(tournament_id, GUEST_ACTOR)]):
            raise SystemError(f"Couldn't save a guest's RSVP to TournamentID={tournament_id}")
    logger.info(f"Event RSVPs | TournamentID={tournament_id} | A guest is going")
    return token


async def remove_guest(tournament_id: int, guest_id: int, actor: str) -> None:
    """A guest cancels, or staff take one off the list. Nothing of them is kept."""
    if not await sql.exec_transaction([
            ("DELETE FROM TournamentGuestRSVPs WHERE TournamentID = ? AND GuestRsvpID = ? AND PlayerID IS NULL", (tournament_id, guest_id)),
            tm._touch(tournament_id, actor)]):
        raise SystemError(f"Couldn't remove a guest from TournamentID={tournament_id}")
    logger.info(f"Event RSVPs | TournamentID={tournament_id} | GuestRsvpID={guest_id} removed by {actor}")


async def match_guest(tournament_id: int, guest_id: int, player_id: int | None, new_name: str | None, actor: str) -> int:
    """Staff say which player a guest is, or name a new one. The guest's RSVP becomes that player's, at the
    same place in line. Returns the PlayerID."""
    async with tm._lock:
        data = await _event(tournament_id)
        line = await lineup(data)
        if not line['summary']:
            raise ValueError("This event isn't taking RSVPs")
        guest = next((r for r in line['going'] + line['waiting'] if r.get('guest') == guest_id), None)
        if not guest:
            raise ValueError("That guest isn't on the list anymore. Reload the page.")
        capacity = data['tournament']['capacity']
        if capacity and len(data['entrants']) >= capacity and await tm.entrant_size(data['tournament']['gameFormatId']) == 1:
            raise ValueError(f"The event is full: it takes {capacity} entrants")
        if player_id is None:
            player_id = await _new_player(new_name)
        elif player_id in line['entered']:
            raise ValueError("That player is already checked in")
        if not await sql.exec_transaction([
                ("""INSERT INTO TournamentRSVPs (TournamentID, PlayerID, Going, RsvpAt, ChangedAt, CreatorID, UpdatorID)
                    VALUES (?, ?, true, ?, CURRENT_TIMESTAMP, ?, ?)
                    ON CONFLICT (TournamentID, PlayerID) DO UPDATE SET Going = true,
                        RsvpAt = CASE WHEN TournamentRSVPs.Going THEN LEAST(TournamentRSVPs.RsvpAt, EXCLUDED.RsvpAt) ELSE EXCLUDED.RsvpAt END,
                        ChangedAt = GREATEST(EXCLUDED.ChangedAt, TournamentRSVPs.ChangedAt + INTERVAL '1 millisecond'),
                        UpdateDate = CURRENT_TIMESTAMP, UpdatorID = EXCLUDED.UpdatorID""",
                 (tournament_id, player_id, guest['at'], actor, actor)),
                ("UPDATE TournamentGuestRSVPs SET PlayerID = ?, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE GuestRsvpID = ?",
                 (player_id, actor, guest_id)),
                tm._touch(tournament_id, actor)]):
            raise SystemError(f"Couldn't match a guest in TournamentID={tournament_id}")
    logger.info(f"Event RSVPs | TournamentID={tournament_id} | GuestRsvpID={guest_id} is PlayerID={player_id}, matched by {actor}")
    return player_id


async def _new_player(name: str | None) -> int:
    name = clean_guest_name(name)
    if await sql.select("SELECT PlayerID FROM Players WHERE lower(PlayerName) = lower(?) LIMIT 1", headers=['id'], params=(name,)):
        raise ValueError(f"There's already a player called {name}. Pick them from the list, or change the name.")
    player = Player(name)
    created = await player.create_player() and await sql.select("SELECT PlayerID FROM Players WHERE PlayerUUID = ?",
                                                                headers=['id'], params=(player.player_uuid,))
    if not created:
        raise SystemError("Couldn't add the player")
    return created[0]['id']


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
