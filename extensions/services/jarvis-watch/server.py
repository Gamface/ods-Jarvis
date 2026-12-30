"""jarvis-watch: lets Jarvis (Hermes) watch public web pages. Checks run here without any AI; when a condition is met
the user gets one Telegram message and the watch is deleted. Also keeps their follow-ups (followups.py). MCP needs the bearer token in JARVIS_WATCH_TOKEN."""

import functools
import hmac
import logging
import os
import threading
import time

import uvicorn
from mcp.server.fastmcp import FastMCP
from starlette.responses import Response

import followups
import watches

TOKEN = os.environ["JARVIS_WATCH_TOKEN"]
BIND = os.environ.get("JARVIS_WATCH_BIND", "127.0.0.1")
PORT = int(os.environ.get("JARVIS_WATCH_PORT", "7725"))
mcp = FastMCP("watch", host=BIND, port=PORT, stateless_http=True)


def guarded(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except Exception as e:      # report, don't crash the tool call
            return f"FAILED: {e}"
    return wrapper


@mcp.tool(structured_output=False)
@guarded
def watch_add(url: str, kind: str, target: float | None = None, text: str = "", near: str = "", name: str = "",
              every_minutes: int = 30) -> str:
    """Watch a public web page; when the condition is met the user gets one Telegram message and the watch deletes
    itself. Use this, not a cron job, for "tell me when this page...". Only when the user asks. kind:
    price_below (target = price), in_stock, text_appears / text_gone (text = exact words on the page), changes.
    near: words shown just before the right price or part, when a page has several. every_minutes: 10 or more.
    It reads the page first: tell the user what it shows now, so they can spot a wrong price. If it FAILED,
    nothing is being watched: say so."""
    w, note = watches.add(url, kind, target, text, near, name, every_minutes)
    if not w:
        return note
    return f"Watching (number {w['id']}): {w['name']}, for {watches.describe(w)}, every {w['every']} minutes. {note}"


@mcp.tool(structured_output=False)
@guarded
def watch_list() -> str:
    """The web pages being watched, what each showed at the last check, and any trouble reading them."""
    out = []
    for w in watches.load():
        ago = int((time.time() - w["checked"]) / 60)
        out.append(f"{w['id']}. {w['name']}: {watches.describe(w)}, every {w['every']} min. Last good reading: {w['shows']}. "
                   f"Checked {ago} min ago" + (f", but failed: {w['error']}" if w["error"] else "") + f"\n   {w['url']}")
    return "\n".join(out) or "No pages are being watched."


@mcp.tool(structured_output=False)
@guarded
def watch_remove(number: int) -> str:
    """Stop watching a page, by its number from watch_list, when the user asks."""
    return f"Stopped watching {watches.remove(number)['name']}."


@mcp.tool(structured_output=False)
@guarded
def followup_add(who: str, what: str, days: int = 3, on: str = "", email: str = "") -> str:
    """Remember something the user is waiting for from someone else ("remind me if Sam hasn't sent the invoice by
    Friday"). At 9 AM on that day they get a Telegram reminder, and one more a week later. Only when the user asks.
    days: how many days from today, or on: the exact day as YYYY-MM-DD. email: the person's address if the user gave it
    or it's known for certain; the reminder then says whether they have written since. It never contacts anyone.
    Emails the user sent that got no reply are noticed by themselves, so those needn't be added."""
    i = followups.add(who, what, days, on, email)
    return f"Saved (number {i['id']}): waiting on {i['who']} for {i['what']}. Reminder on {followups.day(i['due'])} at 9 AM."


@mcp.tool(structured_output=False)
@guarded
def followup_list() -> str:
    """What the user is waiting on from other people, with the next reminder day."""
    return "\n".join(f"{i['id']}. {i['who']}: {i['what']} (since {followups.day(i['since'])}, next reminder {followups.day(i['due'])}"
                     + (", from a sent email)" if i["message"] else ")") for i in followups.load()["items"]) or "Not waiting on anything."


@mcp.tool(structured_output=False)
@guarded
def followup_done(number: int) -> str:
    """Stop reminding about a follow-up, by its number, when the user says it's done or no longer matters."""
    i = followups.done(number)
    return f"Done: {i['who']}, {i['what']}."


@mcp.tool(structured_output=False)
@guarded
def followup_later(number: int, days: int = 3) -> str:
    """Move a follow-up's reminder to this many days from today, by its number, when the user asks."""
    i = followups.later(number, days)
    return f"Next reminder about {i['who']} on {followups.day(i['due'])} at 9 AM."


class BearerAuth:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            given = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
            if not hmac.compare_digest(given.encode(), f"Bearer {TOKEN}".encode()):
                await Response("unauthorized", 401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    threading.Thread(target=watches.run_forever, daemon=True).start()
    threading.Thread(target=followups.run_forever, daemon=True).start()
    uvicorn.run(BearerAuth(mcp.streamable_http_app()), host=BIND, port=PORT, log_level="warning")
