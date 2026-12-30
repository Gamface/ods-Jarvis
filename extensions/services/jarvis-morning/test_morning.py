"""Run: python3 test_morning.py"""
import tempfile
from datetime import datetime
from pathlib import Path

import morning as m

NOW = datetime(2026, 12, 30, 7, 0, tzinfo=m.TZ)


def ev(title, start, end, **k):
    return {"eventId": title, "summary": title, "start": start, "end": end, "allDay": len(start) == 10, "calendarId": "me", **k}


def at(day, a, b):
    return f"2026-12-{day}T{a}:00-05:00", f"2026-12-{day}T{b}:00-05:00"


dentist, call = ev("Dentist", *at(30, "10:00", "11:00")), ev("Call", *at(30, "10:30", "11:30"))
text, _ = m.compose([dentist, call], NOW, set())
assert "Today: Dentist (10 AM to 11 AM) overlaps Call (10:30 AM to 11:30 AM)" in text, text
print(text, "\n")
no = lambda *e: not m.conflicts(list(e), NOW)
assert no(dentist, ev("Lunch", *at(30, "11:00", "12:00")))                              # back to back
assert no(dentist, {**call, "myResponse": "declined"})
assert no(dentist, {**call, "calendarId": "en.usa#holiday@group.v.calendar.google.com"})
assert no(dentist, ev("Vacation", "2026-12-30", "2026-12-31"))                          # all day
assert no(dentist, {**dentist, "eventId": "copy", "calendarId": "family"})              # same event on two calendars
assert no(ev("A", *at(30, "05:00", "06:30")), ev("B", *at(30, "06:00", "06:45")))       # already over
assert not no(dentist, ev("UTC", "2026-12-30T15:30:00Z", "2026-12-30T16:00:00Z"))       # 10:30 here
long = ev("Long", *at(30, "09:00", "17:00"))
assert len(m.conflicts([long, dentist, ev("Late", *at(30, "15:00", "16:00"))], NOW)) == 2
later = [ev("X", *at(31, "13:00", "14:00")), ev("Y", *at(31, "13:30", "14:30"), myResponse="needsAction")]
text, keys = m.compose(later, NOW, set())
assert "Tomorrow: X" in text and "confirmed" in text and "Nothing on the calendar" in text
assert m.compose(later, NOW, set(keys))[0] == ""                                        # told once
assert "Today: X" in m.compose(later, NOW.replace(day=31), set(keys))[0]                # and again on the day
moved = [later[0], {**later[1], "start": at(31, "13:15", "14:30")[0]}]
assert "Tomorrow" in m.compose(moved, NOW, set(keys))[0]                                # changed: tell again
assert m.compose([], NOW, set())[0] == ""
assert "All day: Vacation" in m.compose([ev("Vacation", "2026-12-29", "2026-12-31")], NOW, set())[0]
assert "All day" not in m.compose([ev("Gone", "2026-12-29", "2026-12-30"), dentist], NOW, set())[0]
assert "MEDIA:" not in m.compose([ev("MEDIA:/x", *at(30, "10:00", "11:00"))], NOW, set())[0]

sent = []
m.STATE = Path(tempfile.mkdtemp()) / "s.json"
m.time.sleep = lambda s: None
m.send = lambda t: sent.append(t) or True
bad = {"ok": False, "error": {"response": {"code": "OAuthReconnectRequired"}}}
m.read_calendar = lambda: m.events_from(bad)
m.main(); m.main()
assert len(sent) == 1 and "sign in again" in sent[0]                                    # told once per outage
m.read_calendar = lambda: m.events_from({"ok": True, "value": {"events": [], "errors": []}})
m.main()
m.read_calendar = lambda: m.events_from(bad)
m.main()
assert len(sent) == 2                                                                   # new outage, new message
try:
    m.events_from({"ok": True, "value": {"events": [], "errors": [{"account": "a", "message": "x"}]}})
    raise SystemExit("half a calendar was accepted")
except m.CalendarError:
    pass
print("all checks passed")
