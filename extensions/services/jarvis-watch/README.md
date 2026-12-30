# jarvis-watch

Lets Jarvis (ODS Hermes) watch public web pages. When a condition is met the user gets one Telegram message and the watch is deleted. The checks are plain code, so they use no AI and no ChatGPT plan usage.

| Tool | What it does |
|---|---|
| `watch_add(url, kind, target, text, near, name, every_minutes)` | `price_below`, `in_stock`, `text_appears`, `text_gone` or `changes`; every 30 minutes by default, 10 at least |
| `watch_list()` | The watches, their last reading, and any trouble |
| `watch_remove(number)` | Stop one |

- **Service:** `jarvis-watch.service` (user unit), MCP on 172.19.0.1:7725. Token in `~/ods/data/jarvis-watch/watch.env`; the same value is `JARVIS_WATCH_MCP_TOKEN` in Hermes's `.env`. After changing a tool, send Jarvis `/reload-mcp`.
- **Watches:** `~/ods/data/jarvis-watch/watches.json`.
- **Reading a page:** a plain request first, then a throwaway headless Chrome with no sign-ins if the page needs its scripts. Prices come from the page's product data, or from the text after `near`. With several prices it refuses to guess.
- **False alarms:** a match is read twice, 20 seconds apart. Broken or blocked pages never count as a change.
- **Telegram:** sent with `hermes send` in the `ods-hermes` container. If that fails the watch stays and tries again. A page that can't be read for a day gets one notice.
- **Not covered:** pages behind a sign-in, sites that block automatic visits, home network addresses.
- **Venv:** `uv venv ~/ods/data/jarvis-watch/venv`, then install `'mcp<2' uvicorn lxml httpx`.
