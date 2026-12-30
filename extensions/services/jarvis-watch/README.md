# jarvis-watch

Lets Jarvis (ODS Hermes) watch public web pages. When a condition is met the user gets one Telegram message and the watch is deleted. The checks are plain code, so they use no AI and no ChatGPT plan usage.

| Tool | What it does |
|---|---|
| `watch_add(url, kind, target, text, near, name, every_minutes)` | `price_below`, `in_stock`, `text_appears`, `text_gone` or `changes`; every 30 minutes by default, 10 at least |
| `watch_list()` | The watches, their last reading, and any trouble |
| `watch_remove(number)` | Stop one |
| `followup_add(who, what, days, on, email)` | Remember something the user is waiting for from someone |
| `followup_list()`, `followup_done(number)`, `followup_later(number, days)` | See, finish or postpone them |

- **Service:** `jarvis-watch.service` (user unit), MCP on 172.19.0.1:7725. Token in `~/ods/data/jarvis-watch/watch.env`; the same value is `JARVIS_WATCH_MCP_TOKEN` in Hermes's `.env`. After changing a tool, send Jarvis `/reload-mcp`.
- **Watches:** `~/ods/data/jarvis-watch/watches.json`.
- **Reading a page:** a plain request first, then a throwaway headless Chrome with no sign-ins if the page needs its scripts. Prices come from the page's product data, or from the text after `near`. With several prices it refuses to guess.
- **False alarms:** a match is read twice, 20 seconds apart. Broken or blocked pages never count as a change.
- **Telegram:** sent with `hermes send` in the `ods-hermes` container. If that fails the watch stays and tries again. A page that can't be read for a day gets one notice.
- **Not covered:** pages behind a sign-in, sites that block automatic visits, home network addresses.
- **Venv:** `uv venv ~/ods/data/jarvis-watch/venv`, then install `'mcp<2' uvicorn lxml httpx`.

## Follow-ups (`followups.py`)

At 9 AM (or when the computer is next on, until 9 PM) one Telegram message lists what the user is still waiting on. Each one is mentioned at most twice, a week apart. Nobody else is ever contacted.

- **From sent email:** threads from the last 14 days where the user wrote last, at least 3 days ago. The same tool-less AI call as `../jarvis-mail` decides whether a reply was expected (`RULES`). A reply in that thread ends it.
- **From the user:** `followup_add`. With an email address, the reminder also says whether that person has written since.
- **State:** `~/ods/data/jarvis-watch/followups.json`. If Gmail can't be read for about 2 hours, the ones the user added still go out.
- **Try it:** with the venv's Python, `followups.py --print` shows today's message without sending. Tests: `test_followups.py`.
