"""Content-to-book: imported source packages -> proposal -> approved Jarvis book project.

Flow
  1. ingest.ingest(source)  -> package folder (package.json, text.md, images/)   [background job]
  2. Jarvis reads it (read), then proposes title, audience, promise and an outline whose
     chapters name the source sections they draw on (propose). Status: awaiting approval.
  3. The user approves it on the dashboard or in chat (approve) -> a book project is created
     with the outline already approved and each chapter linked to its source passages.
  4. book_context then hands Jarvis the linked passages for each chapter, and book_write warns
     when a quotation isn't found word for word in the sources.

Each package folder also gets an import.json with the requested output and the proposal.
"""

from __future__ import annotations

import datetime
import json
import re
import shutil
from pathlib import Path

from . import ingest, jobqueue
from .books import project as books

OUTPUTS = {
    "ebook": {"label": "Ebook", "kind": "ebook", "target_words": 1500, "chapters": (5, 15)},
    "lead_magnet": {"label": "Lead magnet", "kind": "ebook", "target_words": 700, "chapters": (3, 7)},
}
DOCS = {"show_notes": "Show notes", "marketing_pack": "Marketing pack"}  # made by repurpose.py
ALL_OUTPUTS = {**{k: v["label"] for k, v in OUTPUTS.items()}, **DOCS}
OUTPUT_ALIASES = {"book": "ebook", "lead-magnet": "lead_magnet", "leadmagnet": "lead_magnet",
                  "guide": "lead_magnet", "checklist": "lead_magnet"}
EVERYTHING = ("everything", "all", "repurpose_everything", "repurpose")
STATUS_TEXT = {"imported": "Imported: ask Jarvis to propose an outline",
               "proposed": "Outline proposed: waiting for your approval",
               "approved": "Approved: book project created",
               "working": "In progress", "review": "Waiting for your approval", "done": "All approved"}
PART_TEXT = {"todo": "not started", "drafting": "Jarvis is drafting it", "proposed": "outline waiting for you",
             "draft": "draft waiting for you", "approved": "approved", "failed": "Jarvis couldn't finish it"}


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def outputs_from(o) -> list[str]:
    """'everything' -> all four; 'ebook, show notes' or a list -> those; one name -> [it]."""
    if isinstance(o, (list, tuple)):
        items = list(o)
    else:
        raw = (o or "ebook").strip().lower()
        if raw.replace(" ", "_") in EVERYTHING:
            return list(ALL_OUTPUTS)
        items = re.split(r"\s*(?:,|\+|\band\b)\s*", raw) if ("," in raw or "+" in raw or " and " in raw) else [raw]
    out = []
    for i in items:
        if str(i).strip():
            k = _output(str(i))
            if k not in out:
                out.append(k)
    return out or ["ebook"]


def _output(o: str | None, book_only: bool = False) -> str:
    o = (o or "ebook").strip().lower().replace(" ", "_")
    o = OUTPUT_ALIASES.get(o, o)
    if o not in ALL_OUTPUTS:   # "Lead magnet: a 12-page PDF workbook" and the like
        o = next((k for k, words in (("lead_magnet", ("lead", "magnet", "workbook", "checklist", "guide")),
                                      ("show_notes", ("show_notes", "show notes")),
                                      ("marketing_pack", ("marketing",)), ("ebook", ("book",)))
                  if any(w in o.replace("_", " ") or w in o for w in words)), o)
    if o in DOCS and book_only:
        raise ValueError(f"{DOCS[o]} isn't a book: use import_brief and import_draft for it.")
    if o not in ALL_OUTPUTS:
        raise ValueError(f"output must be one of {', '.join(ALL_OUTPUTS)}")
    return o


# ------------------------------------------------------------------ packages

def _dir(name: str) -> Path:
    """Package folder by folder name or title (case-insensitive), never outside IMPORTS_OUT."""
    root = ingest.IMPORTS_OUT
    name = (name or "").strip()
    if not name:
        raise ValueError("Say which import (its name from import_list).")
    p = Path(name).expanduser()
    if p.is_absolute() and p.parent == root and (p / "package.json").exists():
        return p
    cand = root / name
    if "/" not in name and (cand / "package.json").exists():
        return cand
    for d in sorted(root.glob("*/package.json")):
        try:
            if json.loads(d.read_text())["title"].lower() == name.lower() or d.parent.name.lower() == name.lower():
                return d.parent
        except (ValueError, KeyError):
            continue
    raise FileNotFoundError(f"No import called '{name}'. import_list shows them.")


def load(name: str) -> tuple[Path, dict, dict]:
    d = _dir(name)
    pkg = json.loads((d / "package.json").read_text())
    st = d / "import.json"
    meta = json.loads(st.read_text()) if st.exists() else {"status": "imported", "output": "ebook"}
    _migrate(meta)
    return d, pkg, meta


def _migrate(meta: dict) -> None:
    """Imports made before several outputs per import: one proposal/book -> the per-output maps."""
    if "proposals" in meta:
        return
    out = meta.get("output") or "ebook"
    meta["outputs"] = [out] + [k for k in DOCS if k in meta.get("drafts", {}) and k != out]
    meta["proposals"] = {out: meta.pop("proposal")} if meta.get("proposal") and out in OUTPUTS else {}
    meta.pop("proposal", None)
    meta["books"] = {out: meta.pop("book")} if meta.get("book") and out in OUTPUTS else {}
    meta.pop("book", None)
    if meta.get("approved") and out in OUTPUTS:
        meta["proposals"].get(out, {}).setdefault("approved", meta.pop("approved"))


def part_state(meta: dict, out: str) -> str:
    job = (meta.get("handoff") or {}).get(out) or {}
    if out in OUTPUTS:
        if out in meta.get("books", {}):
            return "approved"
        if out in meta.get("proposals", {}):
            return "proposed"
    else:
        dr = meta.get("drafts", {}).get(out)
        if dr:
            return "approved" if dr.get("status") == "approved" else "draft"
    if job.get("state") == "drafting":   # a server restart can leave this behind: ask the queue
        try:
            st = jobqueue.get(job.get("job", ""))["status"]
        except Exception:
            st = "failed"
        return "drafting" if st in ("queued", "running") else "failed"
    return "failed" if job.get("state") == "failed" else "todo"


def parts(meta: dict) -> list[dict]:
    """One row per wanted output: what it is and where it stands."""
    rows = []
    for out in meta.get("outputs") or [meta.get("output") or "ebook"]:
        st = part_state(meta, out)
        row = {"output": out, "label": ALL_OUTPUTS[out], "state": st, "text": PART_TEXT[st]}
        if out in meta.get("books", {}):
            row["book"] = meta["books"][out]
        if st == "failed":
            row["error"] = (meta.get("handoff") or {}).get(out, {}).get("error", "")
        rows.append(row)
    return rows


def overall(meta: dict) -> str:
    states = [r["state"] for r in parts(meta)]
    if all(x == "approved" for x in states):
        return "done"
    if any(x in ("proposed", "draft") for x in states):
        return "review"
    if any(x != "todo" for x in states):
        return "working"
    return "imported"


def status_line(meta: dict) -> str:
    rows = parts(meta)
    if len(rows) == 1 and rows[0]["output"] in OUTPUTS:
        st = rows[0]["state"]
        return STATUS_TEXT.get({"todo": "imported", "proposed": "proposed", "approved": "approved"}.get(st, ""),
                               PART_TEXT[st])
    return "; ".join(f"{r['label']}: {r['text']}" for r in rows)


def _save_meta(d: Path, meta: dict) -> None:
    meta["updated"] = _now()
    tmp = d / "import.json.tmp"
    tmp.write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    tmp.replace(d / "import.json")


def check_source(source: str) -> str:
    """URLs pass; files must be in the operator's own folders (container paths are mapped)."""
    source = (source or "").strip()
    if re.match(r"https?://", source):
        if problem := ingest.google_problem(source):
            raise ValueError(problem)
        return source
    if not source:
        raise ValueError("Give a web link, or the path of a PDF, Word file or recording.")
    from .design import IMPORT_FROM, _host_path
    roots = IMPORT_FROM + [Path.home() / "Music", Path.home() / "Videos", Path.home() / "ods/data/hermes/books-inbox",
                           Path.home() / "ods/data/hermes/gdrive"]
    src = _host_path(source)
    if not any(src.is_relative_to(r.resolve()) for r in roots if r.exists()):
        raise ValueError("Import files from ~/Downloads, ~/Desktop, ~/Documents, ~/Pictures, ~/Music, "
                         "~/Videos, Google Drive or the dashboard uploads.")
    if not src.is_file():
        raise FileNotFoundError(f"No file at {src}")
    return str(src)


def run_import(source: str, output=None, title: str | None = None,
               language: str | None = None, via: str = "jarvis", progress=None, auto_draft: bool = False) -> Path:
    outs = outputs_from(output)
    source = check_source(source)
    d = ingest.ingest(source, title, language, progress)
    primary = next((o for o in outs if o in OUTPUTS), outs[0])
    _save_meta(d, {"status": "imported", "output": primary, "outputs": outs, "proposals": {}, "books": {},
                   "via": via, "created": _now(), "auto_draft": bool(auto_draft)})
    return d


def list_imports() -> list[dict]:
    root = ingest.IMPORTS_OUT
    out = []
    for f in sorted(root.glob("*/package.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            d, pkg, meta = load(str(f.parent))
        except (ValueError, KeyError, FileNotFoundError):
            continue
        out.append({"name": d.name, "title": pkg["title"], "kind": pkg["source"]["kind"],
                    "uri": pkg["source"]["uri"], "words": pkg["stats"]["words"],
                    "sections": pkg["stats"]["sections"], "images": pkg["stats"]["images"],
                    "imported": pkg["imported"], "status": overall(meta), "status_text": status_line(meta),
                    "output": meta.get("output", "ebook"), "outputs": meta.get("outputs"), "parts": parts(meta),
                    "book": next(iter(meta.get("books", {}).values()), None), "books": meta.get("books", {}),
                    "drafts": {k: v.get("status") for k, v in meta.get("drafts", {}).items()},
                    "warnings": pkg.get("warnings", [])})
    return out


def _ref_text(ref: dict, mark_ocr: bool = False) -> str:
    if "page" in ref:
        return f"p.{ref['page']}" + (" (scan)" if mark_ocr and ref.get("ocr") else "")
    if "time" in ref:
        return ref["time"]
    if "paragraphs" in ref:
        return f"¶{ref['paragraphs']}"
    if "paragraph" in ref:
        return f"¶{ref['paragraph']}"
    if "table" in ref:
        return f"table {ref['table']}"
    if "block" in ref:
        return f"block {ref['block']}"
    return ""


def _sid_range(spec) -> list[str]:
    """'s3-s7, s9' or ['s3', 's4'] -> ids."""
    if isinstance(spec, (list, tuple)):
        spec = ",".join(str(x) for x in spec)
    ids = []
    for part in re.split(r"[,\s]+", str(spec or "")):
        m = re.fullmatch(r"s?(\d+)(?:-s?(\d+))?", part.strip().lower())
        if m:
            a, b = int(m[1]), int(m[2] or m[1])
            ids += [f"s{i}" for i in range(min(a, b), min(max(a, b), min(a, b) + 400) + 1)]
    return ids


def outline_view(pkg: dict) -> str:
    """Headings and the first words of each section, for a quick overview."""
    lines = []
    for s in pkg["sections"]:
        r = _ref_text(s["ref"])
        if s["heading"]:
            lines.append(f"{s['id']} {'#' * max(1, s['level'])} {s['heading']} ({r})")
        if s["text"]:
            lines.append(f"{s['id']}   {len(s['text'].split())} words ({r}): {s['text'][:90]}…")
    return "\n".join(lines)


def read(name: str, sections=None, max_chars: int = 18_000) -> str:
    """Package text with section ids, for Jarvis. No sections: overview first, then text from the
    start until max_chars; next call continues with sections='sN-...'."""
    d, pkg, meta = load(name)
    want = set(_sid_range(sections)) if sections else None
    head = [f"IMPORT: {pkg['title']} ({pkg['source']['kind']}: {pkg['source']['uri']})",
            f"{pkg['stats']['words']} words, {pkg['stats']['sections']} sections, "
            f"{pkg['stats']['images']} images",
            "TO MAKE: " + "; ".join(f"{r['label']} ({r['output']}): {r['text']}" for r in parts(meta))]
    md = {k: v for k, v in pkg["metadata"].items() if k not in ("sha256", "description")}
    if md:
        head.append("metadata: " + ", ".join(f"{k}={v}" for k, v in md.items()))
    if pkg.get("warnings"):
        head.append("warnings: " + "; ".join(pkg["warnings"]))
    out, used, last = list(head), sum(map(len, head)), None
    if want is None and pkg["stats"]["sections"] > 12:
        ov = outline_view(pkg)
        ov = ov if len(ov) < max_chars // 3 else ov[:max_chars // 3] + "\n…"
        out += ["", "OVERVIEW:", ov]
        used += len(ov)
    out += ["", "TEXT:"]
    for s in pkg["sections"]:
        if want is not None and s["id"] not in want:
            continue
        chunk = (f"[{s['id']} {_ref_text(s['ref'], True)}]" + (f" ## {s['heading']}" if s["heading"] else "")
                 + (f"\n{s['text']}" if s["text"] else ""))
        if used + len(chunk) > max_chars and last is not None:
            n = int(s["id"][1:])
            out.append(f"\n… more: import_read('{d.name}', sections='s{n}-s{n + 60}')")
            break
        out.append(chunk)
        used += len(chunk)
        last = s["id"]
    for o, p in meta.get("proposals", {}).items():
        if o not in meta.get("books", {}):
            out += ["", f"CURRENT {ALL_OUTPUTS[o].upper()} PROPOSAL:", proposal_view(p, pkg)]
    return "\n".join(out)


# ------------------------------------------------------------------ proposals

def propose(name: str, title: str, outline, audience: str = "", promise: str = "",
            subtitle: str = "", output: str | None = None, author: str = "", notes: str = "") -> dict:
    d, pkg, meta = load(name)
    if not output:   # the first wanted book output that isn't approved yet
        wanted = [o for o in meta.get("outputs", []) if o in OUTPUTS]
        output = next((o for o in wanted if o not in meta["books"]), wanted[0] if wanted else "ebook")
    output = _output(output, book_only=True)
    if output in meta["books"]:
        raise PermissionError(f"The {ALL_OUTPUTS[output].lower()} from this import is already the book "
                              f"'{meta['books'][output]}'. Change that book with book_plan instead.")
    if isinstance(outline, str):
        try:
            outline = json.loads(outline)
        except ValueError:
            raise ValueError('outline must be a list of {"title", "summary", "sources": "s3-s9"}')
    if not isinstance(outline, list) or not outline:
        raise ValueError('outline must be a list of {"title", "summary", "sources": "s3-s9"}')
    ids = {s["id"] for s in pkg["sections"]}
    clean, missing, unsourced = [], set(), []
    for i, o in enumerate(outline, 1):
        if isinstance(o, str):
            o = {"title": o}
        src = [x for x in _sid_range(o.get("sources") or o.get("source") or "")]
        missing |= {x for x in src if x not in ids}
        src = [x for x in src if x in ids]
        if not src:
            unsourced.append(i)
        clean.append({"title": str(o.get("title") or f"Chapter {i}").strip()[:160],
                      "summary": str(o.get("summary") or "").strip()[:2000], "sources": src})
    lo, hi = OUTPUTS[output]["chapters"]
    title = (title or "").strip()[:120]
    if not title:
        raise ValueError("Give the book a title.")
    clash = [o for o, t in meta["books"].items() if t.lower() == title.lower()] + \
            [o for o, q in meta["proposals"].items() if o != output and q["title"].lower() == title.lower()]
    if clash:
        raise ValueError(f"'{title}' is already the {ALL_OUTPUTS[clash[0]].lower()}'s title: give this one its own.")
    if output not in meta["outputs"]:
        meta["outputs"].append(output)
    meta["proposals"][output] = {
        "title": title, "subtitle": (subtitle or "").strip()[:200], "audience": (audience or "").strip()[:300],
        "promise": (promise or "").strip()[:1500], "author": (author or "").strip()[:120],
        "notes": (notes or "").strip()[:2000], "outline": clean, "proposed": _now()}
    meta["status"] = overall(meta)
    warn = []
    if missing:
        warn.append(f"ignored unknown source ids: {', '.join(sorted(missing, key=lambda x: int(x[1:]))[:10])}")
    if unsourced:
        warn.append(f"chapters with no sources (Jarvis would write them from general knowledge): "
                    f"{', '.join(map(str, unsourced))}")
    if not lo <= len(clean) <= hi:
        warn.append(f"a {OUTPUTS[output]['label'].lower()} usually has {lo}-{hi} chapters; this has {len(clean)}")
    meta["proposals"][output]["warnings"] = warn
    _save_meta(d, meta)
    meta["proposal"], meta["output_proposed"] = meta["proposals"][output], output   # for the caller's reply
    return meta


def proposal_view(p: dict, pkg: dict | None = None) -> str:
    lines = [f"Title: {p['title']}" + (f" — {p['subtitle']}" if p.get("subtitle") else "")]
    if p.get("audience"):
        lines.append(f"Reader: {p['audience']}")
    if p.get("promise"):
        lines.append(f"Promise: {p['promise']}")
    for i, o in enumerate(p["outline"], 1):
        src = _compact(o["sources"])
        lines.append(f"{i}. {o['title']} — {o['summary']} [sources: {src or 'none'}]")
    lines += [f"⚠ {w}" for w in p.get("warnings", [])]
    return "\n".join(lines)


def _compact(ids: list[str]) -> str:
    nums = sorted({int(x[1:]) for x in ids})
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(f"s{nums[i]}" + (f"-s{nums[j]}" if j > i else ""))
        i = j + 1
    return ", ".join(out)


def set_outline_text(name: str, text: str, output: str | None = None) -> dict:
    """Dashboard edit: one chapter per line, 'Title — summary [sources: s3-s5]'."""
    d, pkg, meta = load(name)
    output = _pick_proposal(meta, output)
    p = meta["proposals"][output]
    items = []
    for line in text.splitlines():
        line = re.sub(r"^\s*\d+[.)]\s*", "", line).strip()
        if not line:
            continue
        m = re.search(r"\[sources?:\s*([^\]]*)\]\s*$", line)
        src = m.group(1) if m else ""
        line = line[:m.start()].strip() if m else line
        parts = re.split(r"\s+[—–-]\s+", line, maxsplit=1)
        items.append({"title": parts[0], "summary": parts[1] if len(parts) > 1 else "", "sources": src})
    return propose(name, p["title"], items, p.get("audience", ""), p.get("promise", ""),
                   p.get("subtitle", ""), output, p.get("author", ""), p.get("notes", ""))


def _pick_proposal(meta: dict, output: str | None) -> str:
    """Which waiting proposal is meant: the named one, or the only one waiting."""
    waiting = [o for o in meta.get("proposals", {}) if o not in meta.get("books", {})]
    if output:
        output = _output(output, book_only=True)
        if output in meta.get("books", {}):
            raise ValueError(f"The {ALL_OUTPUTS[output].lower()} is already the book '{meta['books'][output]}'.")
        if output not in meta.get("proposals", {}):
            raise ValueError(f"No {ALL_OUTPUTS[output].lower()} outline yet: Jarvis has to propose one first.")
        return output
    if not waiting:
        raise ValueError("Nothing to approve yet: Jarvis has to propose an outline first.")
    if len(waiting) > 1:
        raise ValueError("Both a book and a lead magnet outline are waiting: say which (output=ebook or lead_magnet).")
    return waiting[0]


def approve(name: str, title: str | None = None, author: str | None = None, brand_kit: str | None = None,
            template: str | None = None, output: str | None = None) -> dict:
    """Turn the approved proposal into a book project (outline approved, chapters linked to sources).
    brand_kit: a kit name, "" for unbranded, None = the default kit if there is one. Lead magnets get
    the workbook template at letter size."""
    d, pkg, meta = load(name)
    if output and _output(output, book_only=True) in meta.get("books", {}):
        return books.load(meta["books"][_output(output)])
    which = _pick_proposal(meta, output)
    p = meta["proposals"][which]
    out = OUTPUTS[which]
    title = (title or p["title"]).strip()
    brief = p.get("promise") or ""
    brief += (f"\n\nBuilt from: {pkg['title']} ({pkg['source']['kind']}: {pkg['source']['uri']})."
              " Use the linked source passages for facts, examples and quotations; quote word for word.")
    from . import brand
    if brand_kit is None:
        kit = brand.load(None, required=False)
        brand_kit = kit["name"] if kit else ""
    lead = which == "lead_magnet"
    if template is None and lead:
        template = "workbook"
    kit_author = (brand.load(brand_kit) if brand_kit else {}).get("author", "")
    b = books.create(title, out["kind"], brief.strip(), p.get("audience", ""),
                     author or p.get("author", "") or kit_author, target_words=out["target_words"],
                     trim="8.5x11" if lead else None, brand_kit=brand_kit, template=template)
    bd = books.book_dir(b["title"])
    src_dir = bd / "sources"
    if src_dir.exists():
        shutil.rmtree(src_dir)
    shutil.copytree(d, src_dir, ignore=shutil.ignore_patterns("import.json*"))
    plan = "\n".join(x for x in [
        f"Reader: {p['audience']}" if p.get("audience") else "",
        f"Promise: {p['promise']}" if p.get("promise") else "",
        f"Output: {out['label']}" + (f" (lead magnet: short, practical, ends with one clear next step)"
                                     if lead else ""),
        f"Source: {pkg['title']} — {pkg['source']['uri']}",
        p.get("notes", "")] if x)
    books.set_plan(b["title"], plan=plan, subtitle=p.get("subtitle") or None,
                   outline=[{"title": o["title"], "summary": o["summary"], "sources": o["sources"]}
                            for o in p["outline"]], approve=True)
    b = books.load(b["title"])
    b["source_package"] = str(src_dir)
    books.save(b)
    meta["books"][which] = b["title"]
    p["approved"] = _now()
    meta["status"] = overall(meta)
    _save_meta(d, meta)
    return b


# ------------------------------------------------------------------ provenance during writing

def _book_pkg(b: dict) -> dict | None:
    sp = b.get("source_package")
    if not sp:
        return None
    f = Path(sp) / "package.json"
    return json.loads(f.read_text()) if f.exists() else None


def chapter_sources(b: dict, chapter: int, budget: int = 9000) -> str:
    """Source passages linked to a chapter, for book_context."""
    pkg = _book_pkg(b)
    if not pkg or not 1 <= chapter <= len(b.get("outline", [])):
        return ""
    ids = b["outline"][chapter - 1].get("sources") or []
    if not ids:
        return ("SOURCE MATERIAL: none linked to this chapter. Keep to what the earlier chapters and the "
                "plan establish; don't invent statistics or quotations.")
    by_id = {s["id"]: s for s in pkg["sections"]}
    parts, used = [], 0
    for sid in ids:
        s = by_id.get(sid)
        if not s:
            continue
        chunk = f"[{sid} {_ref_text(s['ref'], True)}]" + (f" {s['heading']}" if s["heading"] else "") \
            + (f"\n{s['text']}" if s["text"] else "")
        if used + len(chunk) > budget:
            chunk = chunk[:max(0, budget - used)] + " …"
            parts.append(chunk)
            parts.append(f"(more linked passages: import_read('{Path(b['source_package']).name}', "
                         f"sections='{_compact(ids)}') — the package is in the book's sources/ folder)")
            break
        parts.append(chunk)
        used += len(chunk)
    return ("SOURCE MATERIAL for this chapter (from " + pkg["title"] + "). Base facts, examples and "
            "quotations on these passages; any quotation must match the source word for word, and "
            "credit the speaker or author in the sentence. Rewrite everything else in your own words:\n"
            + "\n\n".join(parts))


def _norm(t: str) -> str:
    t = t.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"[^a-z0-9']+", " ", t).strip()


def check_quotes(b: dict, text: str) -> list[str]:
    """Quotations (6+ words) in a chapter that don't appear in the source package."""
    pkg = _book_pkg(b)
    if not pkg:
        return []
    corpus = _norm(" ".join(s["text"] for s in pkg["sections"]))
    scanned = [_norm(s["text"]) for s in pkg["sections"] if s["ref"].get("ocr")]
    quotes = re.findall(r"[\"“]([^\"”]{25,600})[\"”]", text)
    bad = []
    for q in quotes:
        nq = _norm(q)
        if len(nq.split()) >= 6 and nq not in corpus \
                and not any(ingest.ocr_match(nq, t) for t in scanned):
            bad.append(q.strip()[:120])
    return bad


@jobqueue.handler("import", "Import")
def _job(args: dict, progress) -> str:
    progress("reading the source (recordings and scanned PDFs take a while)", 0.1)
    d = run_import(args["source"], args.get("output"), args.get("title"), args.get("language"),
                   args.get("via", "jarvis"), progress, auto_draft=bool(args.get("auto_draft")))
    _, _, meta = load(d.name)
    if meta.get("auto_draft"):
        from . import handoff
        handoff.queue_all(d.name)
        return ingest.summary(d) + "\nJarvis is drafting: " + ", ".join(ALL_OUTPUTS[o] for o in meta["outputs"]) \
            + ". Each waits for approval on the Import tab."
    outs = meta["outputs"]
    steps = [("import_propose(output='%s')" % o) if o in OUTPUTS else f"import_brief/import_draft(output='{o}')"
             for o in outs]
    return ingest.summary(d) + f"\nNext: import_read('{d.name}'), then " + "; ".join(steps) + "."
