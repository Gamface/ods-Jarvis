"""Morning calendar check: one Telegram message with today's events and any that overlap. Only reads the calendar.

Plain code, no AI. `morning.py --print` shows the message without sending it or remembering anything.
"""

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ZONE = os.environ.get("JARVIS_MORNING_TZ", "America/New_York")
TZ = ZoneInfo(ZONE)
DAYS = 7
STATE = Path(os.environ.get("JARVIS_MORNING_STATE", Path.home() / "ods/data/jarvis-morning/state.json"))
EXECUTOR = Path.home() / ".npm-global/bin/executor"
EXECUTOR_ENV = Path.home() / ".config/executor/executor.env"
SEND = ["docker", "exec", "-i", "-u", "hermes", "ods-hermes", "hermes", "send", "-q", "-t", "telegram", "-f", "-"]


class CalendarError(Exception):
    def __init__(self, message, sign_in=False):
        super().__init__(message)
        self.sign_in = sign_in


def read_calendar(start="today", days=DAYS):
    env = dict(os.environ)
    for line in EXECUTOR_ENV.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    ask = {"from": start, "days": days, "timeZone": ZONE}
    try:
        r = subprocess.run([EXECUTOR, "call", 'tools["google-calendar"].agenda', "--input", json.dumps(ask)],
                           env=env, capture_output=True, text=True, timeout=90)
        result = json.loads(r.stdout)["execution"]["value"]
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError) as e:
        raise CalendarError(f"Executor didn't answer ({type(e).__name__})")
    return events_from(result)


def events_from(result):
    error = None if result.get("ok") else result.get("error") or "unknown error"
    if not error:
        error = result["value"].get("errors") or None       # one of several accounts failed: don't report half a calendar
    if error:
        raise CalendarError(str(error)[:300], sign_in="Reconnect" in str(error))
    return result["value"]["events"]


def when(text):
    return datetime.fromisoformat(text).astimezone(TZ)


def mine(e):
    """Leaves out declined invitations and calendars the user only subscribes to (holidays, sports...)."""
    return e.get("myResponse") != "declined" and not str(e.get("calendarId", "")).endswith(("@group.v.calendar.google.com", "@import.calendar.google.com"))


def conflicts(events, now):
    timed = sorted(({**e, "s": when(e["start"]), "e": when(e["end"])} for e in events if not e.get("allDay") and mine(e)),
                   key=lambda e: e["s"])
    out = []
    for i, a in enumerate(timed):
        for b in timed[i + 1:]:
            if b["s"] >= a["e"]:
                break
            same = a["summary"] == b["summary"] and a["s"] == b["s"] and a["e"] == b["e"]     # one event on two calendars
            if b["e"] > b["s"] and min(a["e"], b["e"]) > now and not same:
                out.append((a, b))
    return out


def clock(t):
    return t.strftime("%-I:%M %p").replace(":00 ", " ")


def name(e):
    return " ".join(e["summary"].split())[:80].replace("MEDIA:", "MEDIA ")      # MEDIA: would make Hermes attach a file


def key(pair):
    return "|".join(f'{e["eventId"]}@{e["start"]}-{e["end"]}' for e in pair)


def compose(events, now, seen):
    """The message ('' = nothing to say) and the conflicts to remember. Later days' conflicts are mentioned only once."""
    today = now.date()
    pairs = conflicts(events, now)
    fresh = [p for p in pairs if p[1]["s"].date() <= today or key(p) not in seen]
    todays = []
    for e in filter(mine, events):
        if e.get("allDay"):
            if e["start"] <= today.isoformat() < e["end"]:
                todays.append((0, f"- All day: {name(e)}"))
        elif when(e["start"]).date() <= today and when(e["end"]) > now:
            todays.append((when(e["start"]).timestamp(), f"- {clock(when(e['start']))} to {clock(when(e['end']))}: {name(e)}"))
    if not todays and not fresh:
        return "", [key(p) for p in pairs]
    out = [f"Good morning. {now:%A, %B} {now.day}."]
    if fresh:
        out += ["", "Calendar conflict:" if len(fresh) == 1 else f"{len(fresh)} calendar conflicts:"]
        for a, b in fresh:
            day = "Today" if b["s"].date() <= today else "Tomorrow" if b["s"].date() == today + timedelta(1) else f'{b["s"]:%A, %B} {b["s"].day}'
            maybe = " (one isn't confirmed yet)" if {a.get("myResponse"), b.get("myResponse")} & {"tentative", "needsAction"} else ""
            out.append(f"- {day}: {name(a)} ({clock(a['s'])} to {clock(a['e'])}) overlaps {name(b)} ({clock(b['s'])} to {clock(b['e'])}){maybe}")
    out += ["", "Today:"] + ([t for _, t in sorted(todays)] or ["- Nothing on the calendar"])
    if fresh:
        out += ["", "I haven't changed anything. Tell me if you want one moved."]
    else:
        out += ["", "No new conflicts in the next week."]
    return "\n".join(out)[:3900], [key(p) for p in pairs]


def send(text):
    try:
        return subprocess.run(SEND, input=text.encode(), capture_output=True, timeout=90).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def send_or_retry(text, wait=60):
    for i in range(4):
        if send(text):
            return True
        if i < 3:
            time.sleep(wait)
    print("Telegram message could not be sent", file=sys.stderr)
    return False


def main(show_only=False):
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    events = None
    for i in range(1 if show_only else 4):      # after waking up, the network can take a few minutes
        try:
            events = read_calendar()
            break
        except CalendarError as e:
            problem = e
            if e.sign_in or show_only or i == 3:
                break
            time.sleep(90)
    if events is None:
        text = ("I couldn't read your Google Calendar this morning, so conflicts aren't being checked. "
                + ("Google needs you to sign in again: open Executor, go to the Google Calendar app's Accounts tab and reconnect."
                   if problem.sign_in else "I'll try again tomorrow.")
                + " I won't repeat this until it works again.")
        print(problem, file=sys.stderr)
        if show_only:
            print(text)
        elif not state.get("broken") and send_or_retry(text):
            save(state | {"broken": True})
        return 1
    text, keys = compose(events, datetime.now(TZ), set(state.get("seen", [])))
    if show_only:
        print(text or "(nothing to send)")
        return 0
    if text and not send_or_retry(text):
        return 1
    save({"seen": keys})
    print("sent" if text else "nothing to send")
    return 0


def save(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.chmod(0o600)
    tmp.replace(STATE)


if __name__ == "__main__":
    sys.exit(main("--print" in sys.argv))
