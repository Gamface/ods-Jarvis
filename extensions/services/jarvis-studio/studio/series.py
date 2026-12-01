"""Book series, one step per scheduled run, about one book a day.

The operator approves every outline first. Each run writes the next unwritten chapter of the first
unfinished book in the series; when all its chapters are written the run lists and builds it. After
a book is built, the rest of that day's runs stay silent, so the next book starts the next day.
Nothing is published or sold: the operator does that.
"""

import datetime
import json
import os
from pathlib import Path

from .books import project as books

STATE = Path(os.environ.get("JARVIS_SERIES_STATE", "~/ods/data/jarvis-studio/series-state.json")).expanduser()

DEFAULT = {"series": [{
    "name": "Built to Move",
    "author": "Aldra Miller",
    "books": ["The High-Margin Offer Architecture", "Velocity by Design", "Content with Consequences"],
    "notes": ["/opt/data/books-inbox/series/source-notes.md", "/opt/data/books-inbox/series/series-plan.md"],
    "rules": ("Original nonfiction in Aldra Miller's own voice: plain, direct, warm, practical. Teach the ideas in "
              "the notes; never copy the source videos' wording. Credit ideas that clearly come from Alex Hormozi in "
              "the text the way a business book cites a source (\"as Alex Hormozi puts it\"), but never put his name, "
              "brand or book titles in titles, subtitles, covers or listings. Figures such as 30% to 70%, 5x or $1M are "
              "examples, never promises. Each chapter: a short opening story or scenario, the idea, how to do it "
              "step by step, a common mistake, and a short worksheet or checklist at the end. No made-up statistics, "
              "studies or named real clients; invented examples are clearly hypothetical."),
    "finished": {},
}]}


def _load() -> dict:
    try:
        return json.loads(STATE.read_text())
    except FileNotFoundError:
        return json.loads(json.dumps(DEFAULT))


def _save(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(STATE)


def _slug(title: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in title.lower()).strip("-")


def _built(title: str | None) -> bool:
    try:
        return "kdp" in ((books.load(title).get("built") or {}).get("formats") or [])
    except (FileNotFoundError, TypeError):
        return False


def next_step() -> str:
    st = _load()
    today = datetime.date.today().isoformat()
    for s in st["series"]:
        bld = s.get("building") or {}
        if today in s.get("finished", {}).values() or (bld.get("day") == today and _built(bld.get("title"))):
            return f"STEP: REST. A '{s['name']}' book was already finished today. Reply exactly [SILENT]."
        for i, title in enumerate(s["books"], 1):
            if title in s.get("finished", {}):
                continue
            try:
                b = books.load(title)
            except FileNotFoundError:
                return f"STEP: NONE. Book '{title}' has no project. Reply exactly [SILENT]."
            if not b.get("approved"):
                return f"STEP: WAIT. '{title}' is waiting for the operator to approve its outline. Reply exactly [SILENT]."
            target = b.get("target_words") or 2200
            rows = books.chapter_rows(b)
            todo = [r for r in rows if r["words"] < max(10, target * 0.7)]
            head = f"'{title}' (book {i} of {len(s['books'])} in the series '{s['name']}', by {s.get('author', 'Aldra Miller')})"
            if todo:
                n = todo[0]["n"]
                return (f"STEP: WRITE. Write chapter {n} of {len(rows)} of {head}: '{todo[0]['title']}'.\n"
                        f"1. book_context('{title}', {n}). Read the series notes with read_file: {', '.join(s['notes'])}.\n"
                        f"2. Write about {target} words in Markdown (no chapter-number heading; start with the text or "
                        f"### section headings). Rules: {s['rules']}\n"
                        f"3. write_file to /opt/data/books-inbox/{_slug(title)}-ch{n}.md, then book_write('{title}', {n}, "
                        f"text_file=..., notes=<terms, examples and promises made so far, for later chapters>).\n"
                        f"4. Reply exactly [SILENT].")
            built = (b.get("built") or {}).get("formats") or []
            if "kdp" not in built:
                if bld.get("title") == title:
                    return (f"STEP: CHECK. The build of '{title}' was queued. Call studio_jobs; if it failed, call "
                            f"book_build('{title}') once more. Reply exactly [SILENT].")
                s["building"] = {"title": title, "day": today}
                _save(st)
                return (f"STEP: FINISH. All {len(rows)} chapters of {head} are written.\n"
                        f"1. book_listing('{title}', ...) with a full listing: description with a bold hook, 7 keywords, "
                        f"3 categories, back text, suggested prices. No Alex Hormozi name in any listing field.\n"
                        f"2. book_build('{title}').\n"
                        f"3. Reply to the operator in 2-3 lines: the book is drafted and building, word count, and that "
                        f"nothing was published.")
            s.setdefault("finished", {})[title] = bld.get("day", today) if bld.get("title") == title else today
            s.pop("building", None)
            _save(st)
            bld = {}
    return "STEP: NONE. Every series book is finished. Reply exactly [SILENT]."
