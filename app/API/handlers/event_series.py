"""Weekly events, such as Friday Night Magic (Tududi 501). Staff set one up once. Each date is then an
ordinary event (tournaments.py) with the series' SeriesID, made WEEKS_AHEAD weeks ahead so it's on the
calendar feeds and can take entrants, be changed or be deleted on its own.

TournamentSeries holds the settings a new date starts with, and NextDate, the first date not made yet.
NextDate only moves forward, so a date staff delete isn't made again. crontab.txt runs the top-up
hourly, in its own process, so everything that makes or changes a series' dates first locks the
series' row.

The Central sync sends events oldest change first and carries on from the newest one Central has, so
events sharing an UpdateDate could be skipped after a failed send. Events written together here get
UpdateDates a millisecond apart.
"""
import asyncio
import sys
import uuid
from datetime import date, timedelta

import API.handlers.db as db
import API.handlers.sql_handler as sql
import API.handlers.tournaments as tm
from API.handlers.logs import Logging


logger = Logging()

WEEKS_AHEAD = 12
WEEK = timedelta(weeks=1)
UNUSED_DAYS = 7  # how long a date that nobody entered stays after its day
ACTOR = 'MTG-EVENT-SERIES'

# What every date of a series shares: an event's settings, less its date.
_COLUMNS = {k: v for k, v in tm._SETTING_COLUMNS.items() if k != 'startDate'}


def dates_due(next_date: date, today: date) -> tuple[list[date], date]:
    """The dates to make now, and the NextDate to store. Dates that went by while nothing ran are
    skipped."""
    while next_date < today:
        next_date += WEEK
    dates = []
    while next_date < today + WEEKS_AHEAD * WEEK:
        dates.append(next_date)
        next_date += WEEK
    return dates, next_date


async def _make_events(crsr, series_id: int, settings: dict, dates: list[date], actor: str) -> list[int]:
    ids = []
    for n, day in enumerate(dates):
        await crsr.execute(
            db.insert_returning_id_sql('Tournaments', ['TournamentUUID', *_COLUMNS.values(), 'StartDate', 'SeriesID', 'Status',
                                                       'CreatorID', 'UpdatorID'], 'TournamentID', now_columns=['CreateDate'],
                                       offset_columns={'UpdateDate': ('millisecond', n)}),
            (str(uuid.uuid4()), *(settings[k] for k in _COLUMNS), day, series_id, tm.DRAFT, actor, actor))
        ids.append(int((await crsr.fetchone())[0]))
    return ids


async def create_series(settings: dict, start_date: date, actor: str = ACTOR, today: date = None) -> list[int]:
    """Sets up a weekly event from start_date and makes its first dates. settings has every key of
    _COLUMNS. Returns the new TournamentIDs, soonest first."""
    today = today or date.today()
    if start_date < today:
        raise ValueError("A weekly event's first date can't be in the past")
    tm.check_changes(settings, {})
    await tm.entrant_size(settings['gameFormatId'])
    dates, next_date = dates_due(start_date, today)
    if not dates:  # it starts further out than the dates are made ahead
        dates, next_date = [start_date], start_date + WEEK
    try:
        async with db.transaction() as crsr:
            await crsr.execute(
                db.insert_returning_id_sql('TournamentSeries', ['SeriesUUID', *_COLUMNS.values(), 'NextDate', 'CreatorID', 'UpdatorID'],
                                           'SeriesID', now_columns=['CreateDate', 'UpdateDate']),
                (str(uuid.uuid4()), *(settings[k] for k in _COLUMNS), next_date, actor, actor))
            series_id = int((await crsr.fetchone())[0])
            ids = await _make_events(crsr, series_id, settings, dates, actor)
    except Exception as exc:
        logger.error(f"Event series | create | {exc}")
        raise SystemError("Couldn't create the weekly event")
    logger.info(f"Event series | SeriesID={series_id} created by {actor} with {len(ids)} date(s)")
    return ids


async def top_up(today: date = None) -> int:
    """Makes the dates every running series is short of. Returns how many it made."""
    today = today or date.today()
    due = await sql.select("SELECT s.SeriesID FROM TournamentSeries s JOIN GameFormats gf ON gf.GameFormatID = s.GameFormatID "
                           "WHERE s.Active AND s.NextDate < ? ORDER BY s.SeriesID",
                           headers=['seriesId'], params=(today + WEEKS_AHEAD * WEEK,))
    made = 0
    for row in due:
        series_id = row['seriesId']
        try:
            async with db.transaction() as crsr:
                # Read again under the lock: staff may have just changed or stopped it.
                await crsr.execute(f"SELECT NextDate, {', '.join(_COLUMNS.values())} FROM TournamentSeries "
                                   "WHERE SeriesID = ? AND Active FOR UPDATE", (series_id,))
                found = await crsr.fetchone()
                if not found:
                    continue
                dates, next_date = dates_due(found[0], today)
                ids = await _make_events(crsr, series_id, dict(zip(_COLUMNS, found[1:])), dates, ACTOR)
                await crsr.execute("UPDATE TournamentSeries SET NextDate = ?, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? "
                                   "WHERE SeriesID = ?", (next_date, ACTOR, series_id))
            made += len(ids)
            logger.info(f"Event series | SeriesID={series_id} | Made {len(ids)} date(s)")
        except Exception as exc:  # one bad series shouldn't hold up the others
            logger.error(f"Event series | top up SeriesID={series_id} | {exc}")
    return made


def _update_events(sets: str, params: tuple, where: str, where_params: tuple, actor: str) -> tuple:
    """An UPDATE of several events, with UpdateDates a millisecond apart."""
    return (f"""UPDATE Tournaments SET {sets}, UpdatorID = ?,
                    UpdateDate = CURRENT_TIMESTAMP + picked.n * INTERVAL '1 millisecond'
                FROM (SELECT t.TournamentID AS id, ROW_NUMBER() OVER (ORDER BY t.StartDate, t.TournamentID) - 1 AS n
                      FROM Tournaments t WHERE {where}) picked
                WHERE TournamentID = picked.id""", (*params, actor, *where_params))


_UNENTERED = "NOT EXISTS (SELECT 1 FROM TournamentEntrants te WHERE te.TournamentID = t.TournamentID)"
_NO_RSVPS = ("NOT EXISTS (SELECT 1 FROM TournamentRSVPs r WHERE r.TournamentID = t.TournamentID AND r.Going) "
             "AND NOT EXISTS (SELECT 1 FROM TournamentGuestRSVPs g WHERE g.TournamentID = t.TournamentID AND g.PlayerID IS NULL)")


async def remove_unused(today: date = None) -> int:
    """Deletes series dates that nobody entered or started, UNUSED_DAYS after their day. A store that
    doesn't run every week in the app would otherwise collect them on its events page."""
    before = (today or date.today()) - timedelta(days=UNUSED_DAYS)
    where, params = f"t.SeriesID IS NOT NULL AND t.Status = ? AND t.StartDate < ? AND {_UNENTERED}", (tm.DRAFT, before)
    async with tm._lock:
        rows = await sql.select(f"SELECT t.TournamentID FROM Tournaments t WHERE {where}", headers=['tournamentId'], params=params)
        if rows and not await sql.exec_transaction([_update_events("Status = ?", (tm.DELETED,), where, params, ACTOR)]):
            raise SystemError("Couldn't remove the unused weekly dates")
    if rows:
        logger.info(f"Event series | Removed {len(rows)} date(s) nobody entered")
    return len(rows)


async def series_of(tournament_id: int) -> dict | None:
    """The weekly event a date belongs to, for its staff page: whether it's still running, and its
    later dates that haven't started. None for a one-off event."""
    rows = await sql.select("""
        SELECT s.SeriesID, s.Active, t.StartDate FROM Tournaments t JOIN TournamentSeries s ON s.SeriesID = t.SeriesID
        WHERE t.TournamentID = ?""", headers=['seriesId', 'active', 'startDate'], params=(tournament_id,))
    if not rows:
        return None
    later = await sql.select("""
        SELECT t.TournamentID, t.Name, t.StartDate, t.StartTime,
               (SELECT COUNT(*) FROM TournamentEntrants te WHERE te.TournamentID = t.TournamentID),
               (SELECT COUNT(*) FROM TournamentRSVPs r WHERE r.TournamentID = t.TournamentID AND r.Going)
                + (SELECT COUNT(*) FROM TournamentGuestRSVPs g WHERE g.TournamentID = t.TournamentID AND g.PlayerID IS NULL)
        FROM Tournaments t WHERE t.SeriesID = ? AND t.Status = ? AND t.StartDate >= ? AND t.TournamentID <> ?
        ORDER BY t.StartDate, t.TournamentID""",
        headers=['tournamentId', 'name', 'startDate', 'startTime', 'entrantCount', 'rsvpCount'],
        params=(rows[0]['seriesId'], tm.DRAFT, rows[0]['startDate'], tournament_id))
    return {**rows[0], 'later': later}


async def update_later(tournament_id: int, changes: dict, actor: str = ACTOR) -> None:
    """Staff change a date that hasn't started and every later one, including those not made yet, to
    the same settings. A new startDate moves only this date. All of it saves or none."""
    changes = dict(changes)
    async with tm._lock:
        data = await tm.load_tournament(tournament_id)
        if not data or data['tournament']['status'] == tm.DELETED:
            raise ValueError(f"TournamentID={tournament_id} Not Found")
        t = data['tournament']
        series = await series_of(tournament_id)
        if not series:
            raise ValueError("This event doesn't repeat")
        if t['status'] != tm.DRAFT:
            raise ValueError("Later dates can only be changed from one that hasn't started")
        moved = {'startDate': changes.pop('startDate')} if 'startDate' in changes else {}
        [template] = await sql.select(f"SELECT {', '.join(_COLUMNS.values())} FROM TournamentSeries WHERE SeriesID = ?",
                                      headers=list(_COLUMNS), params=(series['seriesId'],))
        tm.check_changes(template, changes)
        await tm.check_draft_changes(data, changes)
        for later in series['later']:
            try:
                await tm.check_draft_changes(await tm.load_tournament(later['tournamentId']), changes)
            except ValueError as exc:
                raise ValueError(f"{later['startDate']:%b} {later['startDate'].day}: {exc}")
        statements = []
        if changes:
            sets = ', '.join(f"{_COLUMNS[k]} = ?" for k in changes)
            statements = [
                # First, for its lock on the series' row (see the top of this file).
                (f"UPDATE TournamentSeries SET {sets}, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE SeriesID = ?",
                 (*changes.values(), actor, series['seriesId'])),
                _update_events(sets, tuple(changes.values()), "t.SeriesID = ? AND t.Status = ? AND t.StartDate >= ?",
                               (series['seriesId'], tm.DRAFT, t['startDate']), actor)]
        if moved:
            statements.append(("UPDATE Tournaments SET StartDate = ? WHERE TournamentID = ?", (moved['startDate'], tournament_id)))
            if not changes:
                statements.append(tm._touch(tournament_id, actor))
        if statements and not await sql.exec_transaction(statements):
            raise SystemError(f"Couldn't save SeriesID={series['seriesId']}'s settings")


async def stop_series(tournament_id: int, actor: str = ACTOR) -> int:
    """Staff stop a weekly event after this date: no more dates are made, and the later ones nobody has
    entered or RSVP'd to are deleted. Returns how many that was. The others stay, for staff to decide."""
    async with tm._lock:
        series = await series_of(tournament_id)
        if not series:
            raise ValueError("This event doesn't repeat")
        if not series['active']:
            raise ValueError("This weekly event has already been stopped")
        if not await sql.exec_transaction([
                ("UPDATE TournamentSeries SET Active = false, UpdateDate = CURRENT_TIMESTAMP, UpdatorID = ? WHERE SeriesID = ?",
                 (actor, series['seriesId'])),
                _update_events("Status = ?", (tm.DELETED,),
                               f"t.SeriesID = ? AND t.Status = ? AND t.StartDate >= ? AND t.TournamentID <> ? AND {_UNENTERED} AND {_NO_RSVPS}",
                               (series['seriesId'], tm.DRAFT, series['startDate'], tournament_id), actor)]):
            raise SystemError(f"Couldn't stop SeriesID={series['seriesId']}")
    removed = sum(1 for later in series['later'] if not later['entrantCount'] and not later['rsvpCount'])
    logger.info(f"Event series | SeriesID={series['seriesId']} stopped by {actor} | Removed {removed} date(s)")
    return removed


async def _run_cron() -> None:
    from API.handlers.background_tasks import push_events_to_central
    await sql.init_pool()
    try:
        if await top_up() + await remove_unused():
            await push_events_to_central()
    except Exception as exc:
        logger.error(f"Event series (cron): {exc}")
    finally:
        await sql.close_pool()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "go-cron":
        asyncio.run(_run_cron())
