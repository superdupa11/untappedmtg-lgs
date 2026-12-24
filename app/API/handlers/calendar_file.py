"""Events as a calendar file (iCalendar, RFC 5545): one event to add to a calendar, or a feed a
calendar app subscribes to.

UntappedMTG LGS and UntappedMTG Central keep identical copies of this file (docs/lgs_parity.md in
Central). Each app reads its own tables into the plain dicts below. Pure: no database, no app imports.

event: uuid (TournamentUUID: the same event has the same ID from either app, so a calendar doesn't
       show it twice), name, startDate (a date), startTime (a time or None), zone (the store's
       tzinfo; None or left out means this machine's), updatedAt (a datetime; naive means this
       machine's zone), location, description, url. The last three can be None.

An event with no start time is an all-day entry on its start date. One with a time gets TIMED_LENGTH,
a guess, because stores don't enter an end and an entry with none shows as a sliver. Neither marks
the person as busy. The end date isn't used: it's the day staff closed the event, not a planned one.
"""
import re
from datetime import date, datetime, timedelta, timezone

MEDIA_TYPE = "text/calendar; charset=utf-8"
TIMED_LENGTH = "PT4H"
_REFRESH = "PT6H"  # how often a subscribed calendar is asked to look again; Google picks its own time


def _text(value: str) -> str:
    value = value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    value = re.sub(r"\r\n|\r|\n", r"\\n", value)
    return re.sub(r"[\x00-\x1f\x7f]", "", value)


def _uri(value: str) -> str:
    return re.sub(r"[\x00-\x20\x7f]", "", value)


def _fold(line: str) -> str:
    """At most 75 bytes a line, continued on lines that start with a space, never splitting a
    character."""
    out, size = [], 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 75:
            out.append("\r\n ")
            size = 1
        out.append(ch)
        size += n
    return "".join(out)


def _day(d: date) -> str:
    return f"{d:%Y%m%d}"


def _utc(at: datetime) -> str:
    return f"{at.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"


def _when(e: dict) -> list[str]:
    start: date = e["startDate"]
    if e.get("startTime"):
        return [f"DTSTART:{_utc(datetime.combine(start, e['startTime'], e.get('zone')))}", f"DURATION:{TIMED_LENGTH}"]
    return [f"DTSTART;VALUE=DATE:{_day(start)}",
            f"DTEND;VALUE=DATE:{_day(start + timedelta(days=1))}"]  # the day after: DTEND is exclusive


def _event_lines(e: dict) -> list[str]:
    updated = _utc(e["updatedAt"])
    lines = [
        "BEGIN:VEVENT",
        f"UID:{e['uuid']}@untappedmtg",
        f"DTSTAMP:{updated}",
        f"LAST-MODIFIED:{updated}",
        *_when(e),
        f"SUMMARY:{_text(e['name'])}",
    ]
    if e.get("location"):
        lines.append(f"LOCATION:{_text(e['location'])}")
    if e.get("description"):
        lines.append(f"DESCRIPTION:{_text(e['description'])}")
    if e.get("url"):
        lines.append(f"URL:{_uri(e['url'])}")
    return lines + ["TRANSP:TRANSPARENT", "END:VEVENT"]


def calendar(events: list[dict], feed_name: str = None) -> str:
    """The .ics text. Events with no start date are left out. feed_name makes it a feed to subscribe
    to, called that in the calendar app."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//UntappedMTG//Events//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH"]
    if feed_name:
        lines += [f"NAME:{_text(feed_name)}", f"X-WR-CALNAME:{_text(feed_name)}",
                  f"REFRESH-INTERVAL;VALUE=DURATION:{_REFRESH}", f"X-PUBLISHED-TTL:{_REFRESH}"]
    for e in events:
        if e["startDate"]:
            lines += _event_lines(e)
    lines.append("END:VCALENDAR")
    return "".join(_fold(line) + "\r\n" for line in lines)


def filename(name: str) -> str:
    """A plain ASCII file name for a download."""
    return (re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-")[:60] or "event") + ".ics"
