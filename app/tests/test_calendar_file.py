"""Unit tests for the calendar files (API/handlers/calendar_file.py). No database. The LGS and
Central keep identical copies of this file too.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import unittest
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from API.handlers.calendar_file import calendar, filename


def event(**changes):
    return {"uuid": "u-1", "name": "Friday Draft", "startDate": date(2026, 12, 31),
            "updatedAt": datetime(2026, 12, 24, 18, 5, tzinfo=timezone.utc),
            "location": None, "description": None, "url": None, **changes}


def unfolded(text):
    return text.replace("\r\n ", "").split("\r\n")


class CalendarFileTest(unittest.TestCase):
    def test_an_all_day_event(self):
        lines = unfolded(calendar([event()]))
        for line in ("UID:u-1@untappedmtg", "DTSTAMP:20261224T180500Z", "DTSTART;VALUE=DATE:20261231",
                     "DTEND;VALUE=DATE:20270101", "SUMMARY:Friday Draft", "TRANSP:TRANSPARENT"):
            self.assertIn(line, lines)
        self.assertEqual((lines[0], lines[-2], lines[-1]), ("BEGIN:VCALENDAR", "END:VCALENDAR", ""))
        self.assertFalse([l for l in lines if l.startswith(("LOCATION", "DESCRIPTION", "URL", "X-WR"))])

    def test_a_start_time_is_the_stores_own_and_follows_daylight_saving(self):
        zone = ZoneInfo("America/Chicago")
        for day, starts in ((date(2027, 1, 8), "20270109T003000Z"), (date(2027, 7, 9), "20270709T233000Z")):
            lines = unfolded(calendar([event(startDate=day, startTime=time(18, 30), zone=zone)]))
            self.assertIn(f"DTSTART:{starts}", lines)
            self.assertIn("DURATION:PT4H", lines)
            self.assertFalse([l for l in lines if l.startswith(("DTEND", "DTSTART;"))])

    def test_text_is_escaped_and_cannot_add_lines(self):
        lines = unfolded(calendar([event(name="A, B; C\\D\r\nEND:VEVENT", url="https://x.test/a\r\nb")]))
        self.assertIn("SUMMARY:A\\, B\\; C\\\\D\\nEND:VEVENT", lines)
        self.assertIn("URL:https://x.test/ab", lines)
        self.assertEqual(lines.count("END:VEVENT"), 1)

    def test_long_lines_fold_at_75_bytes_between_characters(self):
        name = "Dräft · " * 12
        text = calendar([event(name=name)])
        self.assertTrue(all(len(line) <= 75 for line in text.encode("utf-8").split(b"\r\n")))
        self.assertIn(f"SUMMARY:{name}", unfolded(text))

    def test_a_feed_has_a_name_and_skips_undated_events(self):
        lines = unfolded(calendar([event(), event(uuid="u-2", startDate=None)], "Home LGS events"))
        self.assertIn("X-WR-CALNAME:Home LGS events", lines)
        self.assertEqual(lines.count("BEGIN:VEVENT"), 1)
        self.assertEqual(calendar([], "Empty").count("VEVENT"), 0)

    def test_filename(self):
        self.assertEqual(filename('Wilds of "Eldraine" - 2HG'), "Wilds-of-Eldraine-2HG.ics")
        self.assertEqual(filename("éé"), "event.ics")


if __name__ == "__main__":
    unittest.main()
