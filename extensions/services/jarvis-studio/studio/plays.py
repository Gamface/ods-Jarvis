"""Daily play writing from the operator's Google Drive "Plays" folder.

Jarvis writes treatments (and, when the operator asks, full scripts); these helpers read the
operator's ideas doc and save each piece as a Google Doc in its own folder: Plays/<Title>/.
Drive is reached with rclone (remote "gdrive:"); nothing outside Plays/ is written, nothing is
ever deleted, and existing docs are never overwritten.
"""

import datetime
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

RCLONE = shutil.which("rclone") or str(Path.home() / ".local/bin/rclone")
ROOT = os.environ.get("JARVIS_PLAYS_DRIVE", "gdrive:Plays")
IDEAS_DOC = "Play Ideas"
PLAYS_OUT = Path(os.environ.get("JARVIS_PLAYS_OUT", "~/Documents/Jarvis/plays")).expanduser()
STATE = Path(os.environ.get("JARVIS_PLAYS_STATE", "~/ods/data/jarvis-studio/plays-state.json")).expanduser()
LIMITS = {"treatment": 5, "script": 1}           # per day, a guard against runaway schedules
DOC_NAMES = {"treatment": "Treatment", "script": "Full Script"}
IDEAS_HEAD = "PLAY IDEAS"
FULL_HEAD = "WRITE IN FULL"


def _rc(args: list[str], timeout: int = 120, input_text: str | None = None) -> str:
    r = subprocess.run([RCLONE, *args], capture_output=True, text=True, timeout=timeout, input=input_text)
    if r.returncode:
        err = [l for l in r.stderr.splitlines() if "client_id" not in l]
        raise RuntimeError("Google Drive: " + (err[-1] if err else "rclone failed")[:300])
    return r.stdout


def _today() -> str:
    return datetime.date.today().isoformat()


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _load() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {"ideas_used": [], "plays": {}, "days": {}}


def _save(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(STATE)


def safe_title(title: str) -> str:
    t = re.sub(r"[/\\:*?\"<>|\n\r\t]+", " ", (title or "").strip())
    t = re.sub(r"\s+", " ", t).strip(" .")
    if not t or len(t) > 90:
        raise ValueError("Give the play a title of 1-90 characters.")
    return t


def _doc_text(path: str) -> str:
    """Plain text of a Google Doc (path without extension, relative to Plays/)."""
    try:
        return _rc(["cat", f"{ROOT}/{path}.txt", "--drive-export-formats", "txt"], timeout=60).lstrip("﻿")
    except RuntimeError:
        return ""


def _sections(text: str) -> tuple[list[str], list[str]]:
    ideas, full, cur = [], [], None
    for raw in text.splitlines():
        line = raw.strip()
        up = line.upper()
        head = line.strip(" :#")      # the all-caps section headings (the doc title is "Play Ideas")
        if head == IDEAS_HEAD:
            cur = ideas
            continue
        if head == FULL_HEAD:
            cur = full
            continue
        item = re.sub(r"^([*\-•]|\d+[.)])\s*", "", line).strip()
        if cur is not None and item and not item.startswith("("):
            cur.append(item)
    return ideas, full


def existing_titles() -> list[str]:
    out = _rc(["lsf", ROOT, "--dirs-only"], timeout=60)
    return sorted(d.rstrip("/") for d in out.splitlines() if d.strip())


def _html(md: str, title: str) -> str:
    """Small Markdown -> HTML (headings, bold, italics, bullets, paragraphs) for Google Docs import."""
    def inline(s: str) -> str:
        s = html.escape(s, quote=False)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        return re.sub(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<i>\1</i>", s)
    out, in_list = [f"<html><head><meta charset='utf-8'><title>{html.escape(title)}</title></head><body>"], False
    for line in md.replace("\r", "").split("\n"):
        s = line.rstrip()
        m = re.match(r"^(#{1,4})\s+(.*)", s)
        b = re.match(r"^\s*[-*•]\s+(.*)", s)
        if b and not m:
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{inline(b.group(1))}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if m:
            n = len(m.group(1))
            out.append(f"<h{n}>{inline(m.group(2))}</h{n}>")
        elif s.strip():
            out.append(f"<p>{inline(s.strip())}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out + ["</body></html>"])


def _upload_doc(folder: str, name: str, md: str) -> str:
    """Create Plays/<folder>/<name> as a Google Doc (never overwrites: adds (2), (3)...). Returns its link."""
    have = set(_rc(["lsf", f"{ROOT}/{folder}", "--files-only"], timeout=60).splitlines()) if folder in existing_titles() else set()
    base, n = name, 2
    while f"{name}.docx" in have:
        name = f"{base} ({n})"
        n += 1
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / f"{name}.html"
        src.write_text(_html(md, name), encoding="utf-8")
        _rc(["copyto", str(src), f"{ROOT}/{folder}/{name}.html", "--drive-import-formats", "html", "--drive-export-formats", "html"], timeout=180)
    info = json.loads(_rc(["lsjson", f"{ROOT}/{folder}", "--files-only", "--no-modtime"], timeout=60) or "[]")
    doc = next((f for f in info if f.get("Name", "").rsplit(".", 1)[0] == name), None)
    return f"https://docs.google.com/document/d/{doc['ID']}/edit" if doc and doc.get("ID") else f"{ROOT}/{folder}/{name}"


def ensure_ideas_doc() -> str:
    """Create Plays/Play Ideas if it isn't there (never touches it otherwise)."""
    files = _rc(["lsf", ROOT, "--files-only", "--max-depth", "1"], timeout=60).splitlines()
    if f"{IDEAS_DOC}.docx" in files:
        return "exists"
    md = (f"# {IDEAS_DOC}\n\nJarvis writes 5 play treatments a day. He takes ideas from the top of this list first, "
          "then invents his own in your style when it's empty. Each play gets its own folder in Plays.\n\n"
          f"## {IDEAS_HEAD}\n\n(One idea per line: a title, a premise, or both. Delete a line once it's done, or leave it: "
          "Jarvis remembers what he's used.)\n\n"
          f"## {FULL_HEAD}\n\n(Type the title of a treatment you like here and Jarvis writes the full script that night, "
          "one a day.)\n")
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / f"{IDEAS_DOC}.html"
        src.write_text(_html(md, IDEAS_DOC), encoding="utf-8")
        _rc(["copyto", str(src), f"{ROOT}/{IDEAS_DOC}.html", "--drive-import-formats", "html", "--drive-export-formats", "html"], timeout=120)
    return "created"


def context(for_kind: str = "treatment", title: str | None = None) -> str:
    """What Jarvis needs before writing: today's count, the next ideas, full-script requests, titles to avoid."""
    st = _load()
    day = st["days"].get(_today(), {})
    ideas, full = _sections(_doc_text(IDEAS_DOC))
    used = set(st.get("ideas_used", []))
    fresh = [i for i in ideas if _key(i) not in used]
    titles = existing_titles()
    lines = [f"Today ({_today()}): {day.get('treatment', 0)}/{LIMITS['treatment']} treatments, "
             f"{day.get('script', 0)}/{LIMITS['script']} full scripts written."]
    if for_kind == "script":
        done = {k for k, v in st["plays"].items() if v.get("script")}
        pending = []
        if title:   # the operator asked for this one directly (in chat)
            folder = next((x for x in titles if _key(x) == _key(title)), None)
            if not folder:
                raise ValueError(f"No play folder '{title}' in Plays.")
            full = [folder] + full
        for t in full:
            folder = next((x for x in titles if _key(x) == _key(t)), None)
            if folder and _key(folder) not in done:
                pending.append(folder)
        if not pending:
            lines.append("Full scripts requested: none waiting (the WRITE IN FULL list is empty or already written).")
        else:
            first = pending[0]
            lines.append(f"Full scripts requested: {', '.join(pending)}. Write '{first}' now.")
            treat = _doc_text(f"{first}/Treatment")
            lines += ["", f"=== Treatment of '{first}' (write the script from this) ===", treat[:12000] or "(no Treatment doc found)"]
    else:
        lines.append("Next ideas from the operator's list (use the FIRST one): "
                     + (" | ".join(fresh[:5]) if fresh else "none left: invent a new one in the operator's style."))
    lines += ["", "Titles that already exist in Plays (never reuse or closely copy one):", ", ".join(titles)]
    recent = sorted(((v.get("treatment", ""), k, v.get("logline", "")) for k, v in st["plays"].items()), reverse=True)[:15]
    if recent:
        lines += ["", "Your recent treatments (vary genre, audience and setting from these):"]
        lines += [f"- {d}: {k} — {lg}" for d, k, lg in recent]
    return "\n".join(lines)


def save(title: str, kind: str, text: str, idea: str | None = None, logline: str | None = None) -> str:
    kind = (kind or "").lower().strip()
    if kind not in LIMITS:
        raise ValueError("kind is treatment or script")
    title = safe_title(title)
    text = (text or "").replace("\\n", "\n").strip()
    words = len(re.findall(r"[\w'’-]+", text))
    need = 500 if kind == "treatment" else 3000
    if words < need:
        raise ValueError(f"That {kind} is only {words} words; a {kind} needs at least {need}. Keep writing.")
    st = _load()
    day = st["days"].setdefault(_today(), {})
    if day.get(kind, 0) >= LIMITS[kind]:
        raise ValueError(f"Today's limit of {LIMITS[kind]} {kind}s is already reached. Stop here.")
    titles = existing_titles()
    match = next((x for x in titles if _key(x) == _key(title)), None)
    if kind == "treatment" and match:
        raise ValueError(f"A play called '{match}' already exists in Plays. Pick a new title.")
    if kind == "script" and not match:
        raise ValueError(f"No play folder '{title}' in Plays; scripts are written for existing treatments.")
    folder = match or title
    if kind == "treatment":
        _rc(["mkdir", f"{ROOT}/{folder}"], timeout=60)
    link = _upload_doc(folder, DOC_NAMES[kind], text)
    local = PLAYS_OUT / folder
    local.mkdir(parents=True, exist_ok=True)
    (local / f"{DOC_NAMES[kind]}.md").write_text(text + "\n", encoding="utf-8")
    rec = st["plays"].setdefault(_key(folder), {"title": folder})
    rec[kind] = _today()
    rec[f"{kind}_link"] = link
    if logline:
        rec["logline"] = logline.strip()[:300]
    if idea:
        st.setdefault("ideas_used", []).append(_key(idea))
    day[kind] = day.get(kind, 0) + 1
    st.setdefault("log", []).append({"at": datetime.datetime.now().isoformat(timespec="seconds"), "kind": kind,
                                     "title": folder, "words": words, "link": link})
    st["log"] = st["log"][-500:]
    _save(st)
    return (f"Saved the {kind} of '{folder}' ({words} words) as a Google Doc in Plays/{folder}/: {link}\n"
            f"Today: {day.get('treatment', 0)}/{LIMITS['treatment']} treatments, {day.get('script', 0)}/{LIMITS['script']} scripts.")


def today_summary() -> str:
    st = _load()
    rows = [e for e in st.get("log", []) if e["at"].startswith(_today())]
    if not rows:
        return f"No plays written today ({_today()})."
    return f"Plays written today ({_today()}):\n" + "\n".join(
        f"- {e['kind']}: {e['title']} ({e['words']} words) {e['link']}" for e in rows)
