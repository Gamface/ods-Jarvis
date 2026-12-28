# jarvis-nomad

Gives Jarvis (ODS Hermes) Project NOMAD's offline library and maps. Read-only, no internet needed.

| Tool | What it does |
|---|---|
| `library_search(query, topic, book)` | Search the Kiwix books by topic, plus the 155 PDFs in the "zimgit" collections that Kiwix can't search |
| `library_read(ref, find, part)` | Text of a page or PDF; `find` returns only the matching passages |
| `library_books(topic)` | What's in the library |
| `map_search(query, near)` | Towns, businesses, streets, parks, lakes, peaks in the 50 states |
| `map_nearby(place, kind, radius)` | Closest hospital, gas, drinking water, campground... |
| `map_show(place, to)` | Link to the map page, straight-line distance and direction |

No turn-by-turn routing, opening hours or street addresses: the map files don't hold them.

- **Service:** `jarvis-nomad.service` (user unit). MCP on 172.19.0.1:7723 with a bearer token
  (`~/ods/data/jarvis-nomad/nomad.env`; the same value is `JARVIS_NOMAD_MCP_TOKEN` in both Hermes `.env` files).
  Map page on http://127.0.0.1:7724, this computer only.
- **Needs:** the `nomad_kiwix_server` container (port 8090) and `/opt/project-nomad/storage/maps/pmtiles`.
  `nomad_admin`, NOMAD's own web page, doesn't have to run.
- **Index:** `~/ods/data/jarvis-nomad/index.db` (about 1.1 GB). Rebuild after adding maps or PDF books (about 3 minutes):
  `~/ods/data/jarvis-nomad/venv/bin/python build_index.py`. New ordinary Kiwix books are found by themselves with
  `book=`; add them to `TOPICS` in `library.py` to include them in topic searches.
- **Venv:** `uv venv ~/ods/data/jarvis-nomad/venv`, then install `'mcp<2' uvicorn lxml pillow`. `pdftotext` (poppler-utils) reads the PDFs.
- **Files:** `tiles.py` reads the map files, `places.py` finds places, `render.py` draws, `library.py` is Kiwix.

Map data © OpenStreetMap contributors.
