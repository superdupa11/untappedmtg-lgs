"""Events as a calendar file (iCalendar, RFC 5545): one event to add to a calendar, or a feed a
calendar app subscribes to.

UntappedMTG LGS and UntappedMTG Central keep identical copies of this file (docs/lgs_parity.md in
Central). Each app reads its own tables into the plain dicts below. Pure: no database, no app imports.

event: uuid (TournamentUUID: the same event has the same ID from either app, so a calendar doesn't
       show it twice), name, startDate (a date), updatedAt (a datetime; naive means this
       machine's zone), location, description, url. The last three can be None.

Events have a date and no time, so each is an all-day entry on its start date that doesn't mark the
day as busy. The end date isn't used: it's the day staff closed the event, not a planned one.
"""
import re
from datetime import date, datetime, timedelta, timezone

MEDIA_TYPE = "text/calendar; charset=utf-8"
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


def _event_lines(e: dict) -> list[str]:
    start: date = e["startDate"]
    updated: datetime = e["updatedAt"].astimezone(timezone.utc)
    lines = [
        "BEGIN:VEVENT",
        f"UID:{e['uuid']}@untappedmtg",
        f"DTSTAMP:{updated:%Y%m%dT%H%M%SZ}",
        f"LAST-MODIFIED:{updated:%Y%m%dT%H%M%SZ}",
        f"DTSTART;VALUE=DATE:{_day(start)}",
        f"DTEND;VALUE=DATE:{_day(start + timedelta(days=1))}",  # the day after: DTEND is exclusive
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
