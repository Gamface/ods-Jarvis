"""Plays -> matching books, one step per scheduled run.

A play with a Full Script becomes a book with the same title: a novel, or a shorter middle-grade
novel for youth plays. One book is worked on at a time. The operator approves every outline
(on Telegram or the dashboard's Books tab); until then nothing is written. Each run returns
exactly one next step for Jarvis.
"""

import datetime
import re

from . import plays
from .books import project as books

ADULT = {"kind": "novel", "target_words": 2500, "audience": "adult readers of faith-and-family fiction"}
YOUTH = {"kind": "novel", "target_words": 1500, "audience": "middle grade (ages 8-12)"}
CHAPTERS = "8-12"


def _is_youth(text: str) -> bool:
    head = text[:3000].lower()
    return bool(re.search(r"youth|middle[- ]school|middle[- ]grade|ages? (8|9|10|11|12)|elementary|teen", head))


def _book(title: str) -> dict | None:
    try:
        return books.load(title)
    except FileNotFoundError:
        return None


def _scripted() -> list[tuple[str, dict]]:
    st = plays._load()
    rows = [(v.get("title") or k, v) for k, v in st["plays"].items() if v.get("script")]
    return sorted(rows, key=lambda r: r[1].get("script", ""))


def _mark(title: str, **fields) -> None:
    st = plays._load()
    rec = st["plays"].setdefault(plays._key(title), {"title": title})
    rec.setdefault("book_info", {}).update(fields)
    plays._save(st)


def next_step() -> str:
    st = plays._load()
    today = datetime.date.today().isoformat()
    hour = datetime.datetime.now().hour
    for title, rec in _scripted():
        info = rec.get("book_info", {})
        if info.get("done"):
            continue
        b = _book(title)
        if not b:
            continue
        if not b.get("outline"):
            return (f"STEP: PLAN. The book '{title}' exists but has no outline yet. Read the play with "
                    f"play_kit('{title}', 'read', part='script'), then book_plan('{title}', plan=..., outline=[{CHAPTERS} "
                    f"chapters]), then reply with the outline for the operator to approve (not [SILENT]).")
        if not b.get("approved"):
            if info.get("reminded") != today and hour >= 12:
                _mark(title, reminded=today)
                outline = "\n".join(f"{r['n']}. {r['title']}: {r['summary']}" for r in books.chapter_rows(b))
                return (f"STEP: REMIND. The outline of the book '{title}' is still waiting for the operator's approval. "
                        f"Reply with a short reminder and the outline:\n{outline}\n"
                        f"They can say 'approve the {title} outline' to you, or approve it on the dashboard's Books tab.")
            return f"STEP: WAIT. '{title}' is waiting for the operator to approve its outline. Reply exactly [SILENT]."
        target = b.get("target_words", 2500)
        rows = books.chapter_rows(b)
        todo = [r for r in rows if r["words"] < max(10, target * 0.7)]
        if todo:
            n = todo[0]["n"]
            return (f"STEP: WRITE. Write chapter {n} of {len(rows)} of the book '{title}' ('{todo[0]['title']}'). "
                    f"Call book_context('{title}', {n}); for scenes from the play, play_kit('{title}', 'read', "
                    f"part='script'). Write about {target} words: turn the play's dialogue and stage directions into "
                    f"prose with inner thoughts, setting and the characters' history, keeping the play's events and "
                    f"names. Save with write_file to /opt/data/books-inbox/<slug>-ch{n}.md, then "
                    f"book_write('{title}', {n}, text_file=..., notes=<continuity facts>). Then reply exactly [SILENT].")
        built = (b.get("built") or {}).get("formats") or []
        if "kdp" not in built:
            return (f"STEP: FINISH. All {len(rows)} chapters of '{title}' are written. Call book_listing('{title}') "
                    f"and save a full listing (description with a bold hook, 7 keywords, 3 categories, back text, "
                    f"suggested prices), then book_build('{title}') and wait for it (studio_jobs), then "
                    f"book_promo('{title}', music=<a song of the play from ~/Music/Jarvis/songs, if one exists>). "
                    f"Reply with the book's files and the promo kit for the operator (not [SILENT]).")
        _mark(title, done=today)
    # nothing in progress: start the next scripted play that has no book
    for title, rec in _scripted():
        if rec.get("book_info", {}).get("done") or _book(title):
            continue
        script = ""
        try:
            from .playkit import _script_md
            script = _script_md(title)
        except Exception:
            pass
        treat = (plays.PLAYS_OUT / plays.safe_title(title) / "Treatment.md")
        treat_text = treat.read_text(encoding="utf-8") if treat.is_file() else plays._doc_text(f"{title}/Treatment")
        cfg = YOUTH if _is_youth(treat_text + script) else ADULT
        _mark(title, started=today, audience=cfg["audience"])
        return (f"STEP: START. Turn the play '{title}' into a book. It reads as "
                f"{'a YOUTH play: make a middle-grade novel' if cfg is YOUTH else 'an adult play: make a novel'}.\n"
                f"1. book_new('{title}', kind='novel', brief=<one paragraph from the treatment>, audience='{cfg['audience']}', "
                f"author='Aldra Miller', target_words={cfg['target_words']}).\n"
                f"2. book_plan('{title}', plan=<story bible: premise, characters with how they look and talk, setting, "
                f"tone, ending, all from the play>, outline=[{CHAPTERS} chapters as {{'title','summary'}} following the "
                f"play's scenes, adding the backstory and moments the stage couldn't show]).\n"
                f"3. Reply with the outline for the operator and ask them to approve it (they can tell you, or use the "
                f"dashboard's Books tab). Do NOT approve it yourself.\n\n"
                f"=== Treatment ===\n{treat_text[:6000]}\n\n=== Script (read the rest with play_kit read) ===\n{script[:20000]}")
    return "STEP: NONE. No scripted play is waiting for a book. Reply exactly [SILENT]."
