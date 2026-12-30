"""jarvis-watch: lets Jarvis (Hermes) watch public web pages. Checks run here without any AI; when a condition is met
the user gets one Telegram message and the watch is deleted. MCP needs the bearer token in JARVIS_WATCH_TOKEN."""

import functools
import hmac
import logging
import os
import threading
import time

import uvicorn
from mcp.server.fastmcp import FastMCP
from starlette.responses import Response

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
    uvicorn.run(BearerAuth(mcp.streamable_http_app()), host=BIND, port=PORT, log_level="warning")
