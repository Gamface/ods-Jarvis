# jarvis-concat

Lets Jarvis (ODS Hermes) edit videos with [Concat](https://github.com/jub0t/Concat), the user's video editor. He makes the exact cuts, titles and captions; the user can open the same project in Concat and finish it.

| Tool | What it does |
|---|---|
| `concat_create(name, files, shape)`, `concat_projects()` | Start a project from files; list projects |
| `concat_show(name)` | The timeline, with clip ids |
| `concat_edit(name, edits)` | Add, trim, split, remove, move, speed, sound, frame, shape, title, captions. All saved or none |
| `concat_undo(name)` | Back to before the last edit (30 kept) |
| `concat_preview(name, at)` | A still picture |
| `concat_export(name)`, `concat_export_status(name)` | Make the mp4 |

- **Why not Concat's own MCP server directly:** its 50 tools' descriptions are about 168,000 characters, sent with every message.
- **Service:** `jarvis-concat.service` (user unit), MCP on 172.19.0.1:7726. Token in `~/ods/data/jarvis-concat/concat.env`; the same value is `JARVIS_CONCAT_MCP_TOKEN` in Hermes's `.env`. After changing a tool, send Jarvis `/reload-mcp`.
- **Locked box (`engine.py`):** Concat runs in bubblewrap with no internet. It reads `~/Videos` and `~/Music/Jarvis`, and writes only to `~/Videos/Jarvis/concat`. (systemd's `ProtectHome` does nothing in user units here.) Files the user sent Jarvis are copied into the project.
- **Never deletes** a project, export or original. No tool for it.
- **Open in the window:** Concat locks a project, so Jarvis is refused until the user closes it.
- **Sending:** exports up to 48 MB are copied to `/opt/data/uploads/concat` for Telegram; those copies go after 7 days.
- **Concat updates:** it is unpacked again by itself when `~/Applications/Concat/Concat.AppImage` changes.
- **Not covered:** listening to a video to write captions (`video_captions` in jarvis-studio does that), transitions, effects.
- **Setup:** `python3 -m venv ~/ods/data/jarvis-concat/venv`, install `'mcp<2' uvicorn`. Tests: `test_concat.py` with that Python.
