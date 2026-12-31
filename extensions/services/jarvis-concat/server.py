"""jarvis-concat: lets Jarvis (Hermes) edit videos with Concat, only in ~/Videos/Jarvis/concat. MCP needs the bearer token
in JARVIS_CONCAT_TOKEN."""

import functools
import hmac
import logging
import os

import uvicorn
from mcp.server.fastmcp import FastMCP
from starlette.responses import Response

import editor

TOKEN = os.environ["JARVIS_CONCAT_TOKEN"]
BIND = os.environ.get("JARVIS_CONCAT_BIND", "127.0.0.1")
PORT = int(os.environ.get("JARVIS_CONCAT_PORT", "7726"))
mcp = FastMCP("concat", host=BIND, port=PORT, stateless_http=True)


def tool(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except Exception as e:      # report, don't crash the tool call
            return f"FAILED: {e}"
    return mcp.tool(structured_output=False)(wrapper)


@tool
def concat_projects() -> str:
    """The Concat video projects, newest first."""
    return "\n".join(editor.projects()) or "No projects yet."


@tool
def concat_create(name: str, files: list[str] | None = None, shape: str = "16:9") -> str:
    """Start a hand-editable video project in Concat, the user's video editor, with these files end to end. Use the
    concat_ tools for exact edits (cut 3 seconds, change a title, reorder); for automatic work use video_shorts,
    video_captions or video_auto_edit instead. files: paths from studio_find_files, or /opt/data/... files the user sent.
    shape: 16:9, 9:16 (phone), 1:1 or 4:5. The original files are never changed."""
    return editor.create(name, files or [], shape)


@tool
def concat_show(name: str) -> str:
    """What is on a project's timeline: each clip's id, times in seconds, and text."""
    return editor.show(name)


@tool
def concat_edit(name: str, edits: list[dict]) -> str:
    """Change a project. All the edits are saved together, or none if one fails. Get clip ids from concat_show first; ids
    and times shift after cuts, so read the reply before the next call. Times are seconds. Each edit is one of:
    {"do":"add","file":path} at the end, or with "start" to insert there; "over":true puts music or a picture on its own lane
    {"do":"trim","clip":id,"cut_start":s,"cut_end":s} takes seconds off either end
    {"do":"split","clip":id,"at":time}   {"do":"remove","clip":id}   {"do":"move","clip":id,"start":time}
    {"do":"speed","clip":id,"speed":2}   {"do":"sound","clip":id,"volume":0.3,"fade_in":s,"fade_out":s} (volume 1 = as is)
    {"do":"frame","clip":id,"how":"fill" or "fit"}   {"do":"shape","to":"9:16"} for the whole video
    {"do":"title","text":...,"start":s,"seconds":4,"place":"top/middle/bottom","color":"#ffffff","background":"#000000cc","size":0.09}
    {"do":"captions","lines":[{"start":s,"end":s,"text":...}]} (you give the words; it doesn't listen to the video)
    To change a title: remove it with "close_gap":false and add a new one. trim, remove and speed close the gap unless
    "close_gap":false."""
    return editor.edit(name, edits)


@tool
def concat_undo(name: str) -> str:
    """Put a project back to how it was before the last concat_edit."""
    return editor.undo(name)


@tool
def concat_preview(name: str, at: float) -> str:
    """A still picture of the finished look at this second. Check it with your vision tool after adding text."""
    return editor.preview(name, at)


@tool
def concat_export(name: str) -> str:
    """Make the finished mp4. Long videos keep going in the background: check with concat_export_status."""
    return editor.export(name)


@tool
def concat_export_status(name: str) -> str:
    """How a project's export is going, and where the finished file is."""
    return editor.export_status(name)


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
    uvicorn.run(BearerAuth(mcp.streamable_http_app()), host=BIND, port=PORT, log_level="warning")
