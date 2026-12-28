"""Show notes and marketing packs from an imported source package.

Jarvis writes the words (import_brief tells him the exact shape), import_draft checks and renders
them, and the operator approves on the dashboard's Import tab (or says yes in chat).

Checks that keep it honest:
  - every quotation must appear word for word in the source; its page/timestamp is filled in
  - chapter and clip times must exist in the recording; "s12" means that passage's start
  - posts respect each platform's length limit
Files go to <package>/outputs/show-notes/ or outputs/marketing-pack/ (with a zip).
"""

from __future__ import annotations

import csv
import datetime
import html
import io
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from . import brand, ingest
from .books.layout import CHROME

FOLDERS = {"show_notes": "show-notes", "marketing_pack": "marketing-pack"}
LABELS = {"show_notes": "Show notes", "marketing_pack": "Marketing pack"}
PLATFORM_LIMITS = {"x": 280, "twitter": 280, "threads": 500, "bluesky": 300, "linkedin": 3000,
                   "instagram": 2200, "facebook": 5000, "tiktok": 2200, "youtube": 5000}
DEFAULT_COLORS = ["#14213d", "#fca311", "#ffffff"]
MAX_CARDS = 8


# ------------------------------------------------------------------ helpers

def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _norm(t: str) -> str:
    t = t.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"[^a-z0-9']+", " ", t).strip()


def _ts(t: float) -> str:
    h, rem = divmod(int(round(t)), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _secs(v, by_id: dict) -> float | None:
    """'12:34', '1:02:03', 754, or 's12' (that passage's start) -> seconds."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    v = str(v).strip()
    if re.fullmatch(r"s\d+", v):
        ref = by_id.get(v, {}).get("ref", {})
        return float(ref["start"]) if "start" in ref else None
    parts = v.split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None
    total = 0.0
    for n in nums:
        total = total * 60 + n
    return total


def _duration(pkg: dict) -> float | None:
    d = pkg["metadata"].get("duration")
    if d:
        return _secs(d, {})
    ends = [s["ref"].get("end") for s in pkg["sections"] if s["ref"].get("end") is not None]
    return max(ends) if ends else None


def _ref_text(ref: dict) -> str:
    from .importer import _ref_text as rt
    return rt(ref)


def _find_quote(q: str, pkg: dict, hint: str | None) -> dict | None:
    """Section that contains the quotation word for word (hint first)."""
    nq = _norm(q)
    if len(nq) < 3:
        return None
    secs = pkg["sections"]
    if hint:
        secs = sorted(secs, key=lambda s: s["id"] != hint)
    for s in secs:
        if nq in _norm(s["text"]):
            return s
    # a quote can straddle two passages
    for a, b in zip(pkg["sections"], pkg["sections"][1:]):
        if nq in _norm(a["text"] + " " + b["text"]):
            return a
    # scanned pages: OCR may have misread a letter the quote gets right
    for s in secs:
        if s["ref"].get("ocr") and ingest.ocr_match(nq, _norm(s["text"])):
            return s
    return None


def _as_dict(content, content_file: str | None, inbox: Path) -> dict:
    if content_file:
        p = inbox / Path(content_file.strip()).name
        if not p.is_file():
            raise ValueError(f"No file {p.name} in /opt/data/books-inbox/. Write it there with write_file first.")
        content = p.read_text(encoding="utf-8", errors="replace")
    if isinstance(content, str):
        s = content.strip()
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
        try:
            content = json.loads(s)
        except ValueError as e:
            raise ValueError(f"content must be JSON in the shape import_brief gives ({e})")
    if not isinstance(content, dict):
        raise ValueError("content must be a JSON object in the shape import_brief gives")
    return content


def _strs(v, n: int, cap: int) -> list[str]:
    if isinstance(v, str):
        v = [x for x in re.split(r"\n+", v) if x.strip()]
    return [re.sub(r"^\s*[-*•]\s*", "", str(x)).strip()[:cap] for x in (v or [])[:n] if str(x).strip()]


# ------------------------------------------------------------------ brief for Jarvis

SHOW_NOTES_SHAPE = """{
  "title": "episode title (can improve on the source's)",
  "summary": "2-3 sentences: what the listener gets",
  "description": "1-2 paragraphs for the podcast app / YouTube description",
  "chapters": [{"time": "0:00" or "s3", "title": "short chapter name"}],
  "takeaways": ["5-8 concrete points, one sentence each"],
  "quotes": [{"text": "WORD FOR WORD from the source", "source": "s12", "speaker": "name"}],
  "people": [{"name": "guest or person mentioned", "about": "one line, only from the source"}],
  "resources": [{"name": "book/tool/site mentioned", "url": "only if the source gives it"}],
  "cta": "one closing call to action"
}"""

MARKETING_SHAPE = """{
  "hooks": ["5-10 headline/hook options"],
  "posts": [{"platform": "linkedin|x|threads|instagram|facebook|bluesky|tiktok", "text": "the post",
             "source": "s4 (the passage it's based on)"}],
  "email": {"subject": "...", "preview": "preview line", "body": "plain text newsletter, 150-300 words"},
  "blog": {"title": "...", "meta_description": "under 160 characters", "body": "markdown article, ## headings"},
  "clips": [{"start": "2:10" or "s5", "end": "2:55", "title": "...", "hook": "on-screen text"}],
  "quote_cards": [{"text": "WORD FOR WORD from the source, under 30 words", "source": "s7", "speaker": "name"}],
  "seo": {"title": "under 60 characters", "description": "under 160", "keywords": ["..."]},
  "colors": ["#background", "#accent", "#text"]
}"""


def brief(name: str, output: str) -> str:
    from . import importer
    d, pkg, meta = importer.load(name)
    media = any("start" in s["ref"] for s in pkg["sections"])
    dur = _duration(pkg)
    if output == "show_notes":
        shape = SHOW_NOTES_SHAPE
        rules = ["chapters: " + ("times from the passage ids/timestamps you read (first one 0:00); "
                                 f"the recording is {_ts(dur) if dur else 'of unknown length'}"
                                 if media else "for a document, use passage ids as 'time' (e.g. \"s4\")"),
                 "people/resources: only what the source actually mentions; no invented links"]
        try:
            kit = brand.load(meta.get("brand") or None, required=False) if meta.get("brand") != "" else None
        except ValueError:
            kit = None
        cta = (kit or {}).get("cta") or {}
        if cta.get("url") or (kit or {}).get("website"):
            rules.append(f"cta: the operator's own call to action, e.g. {cta.get('url') or kit.get('website')}"
                         + (f" ({cta['heading']})" if cta.get("heading") else ""))
    else:
        shape = MARKETING_SHAPE
        rules = ["posts: 1-2 per platform for linkedin, x, threads, instagram, facebook; "
                 + ", ".join(f"{k} ≤{v}" for k, v in PLATFORM_LIMITS.items() if k != "twitter") + " characters",
                 "clips: " + (f"3-6 short moments (20-60 s) worth cutting as Shorts/Reels, inside 0:00-{_ts(dur)}"
                              if media and dur else "leave [] (the source isn't a recording)"),
                 f"quote_cards: up to {MAX_CARDS}, each a striking line under 30 words",
                 "colors: optional; pick ones that suit the topic, readable together"]
        try:
            kit = brand.load(meta.get("brand") or None, required=False) if meta.get("brand") != "" else None
        except ValueError:
            kit = None
        if kit:
            rules[-1] = f"colors: leave out; the cards use the '{kit['name']}' brand kit"
            cta = (kit.get("cta") or {})
            if cta.get("url") or kit.get("website"):
                rules.append(f"call to action: point to {cta.get('url') or kit.get('website')}"
                             + (f" ({cta['heading']})" if cta.get("heading") else "") + " where a CTA fits")
    rules += ["quotes and quote_cards: copy WORD FOR WORD from the source and give its passage id; "
              "anything that isn't found is rejected, so paraphrase without quote marks instead",
              "credit the original author/speaker by name where you use their ideas; your own words otherwise",
              "long content: write the JSON to /opt/data/books-inbox/<name>.json with write_file and pass "
              "content_file=that path"]
    return (
        f"{LABELS[output].upper()} for '{pkg['title']}' ({pkg['source']['kind']}, {pkg['stats']['words']} words)\n"
        f"Read the source with import_read('{d.name}') if you haven't, then call "
        f"import_draft('{d.name}', output='{output}', content=...).\n\nSHAPE:\n{shape}\n\nRULES:\n- "
        + "\n- ".join(rules)
        + "\n\nAfter saving, show the operator the summary and ask them to approve it on the dashboard's "
          "Import tab (or say yes, then call import_approve with output). Never post or send anything.")


# ------------------------------------------------------------------ validation

def _check_quotes(items, pkg, errors, field) -> list[dict]:
    out = []
    for i, q in enumerate(items or [], 1):
        if isinstance(q, str):
            q = {"text": q}
        text = str(q.get("text") or "").strip().strip('"“”')
        if not text:
            continue
        s = _find_quote(text, pkg, str(q.get("source") or "").strip() or None)
        if s is None:
            errors.append(f"{field} {i} isn't word for word in the source: \"{text[:90]}\"")
            continue
        out.append({"text": text, "speaker": str(q.get("speaker") or "").strip()[:80],
                    "source": s["id"], "ref": _ref_text(s["ref"]),
                    **({"start": s["ref"]["start"]} if "start" in s["ref"] else {})})
    return out


def validate(output: str, c: dict, pkg: dict) -> tuple[dict, list[str], list[str]]:
    errors, warnings = [], []
    by_id = {s["id"]: s for s in pkg["sections"]}
    dur = _duration(pkg)
    media = any("start" in s["ref"] for s in pkg["sections"])
    if output == "show_notes":
        out = {"title": str(c.get("title") or pkg["title"]).strip()[:150],
               "summary": str(c.get("summary") or "").strip()[:1200],
               "description": str(c.get("description") or "").strip()[:5000],
               "takeaways": _strs(c.get("takeaways"), 12, 400),
               "cta": str(c.get("cta") or "").strip()[:400]}
        if not out["summary"]:
            errors.append("summary is empty")
        chapters = []
        for i, ch in enumerate(c.get("chapters") or [], 1):
            if isinstance(ch, str):
                m = re.match(r"\s*(\d+:\d+(?::\d+)?|s\d+)\s*[-–—]?\s*(.*)", ch)
                ch = {"time": m[1], "title": m[2]} if m else {"title": ch}
            t, title = ch.get("time", ch.get("start")), str(ch.get("title") or "").strip()[:120]
            if media:
                secs = _secs(t, by_id)
                if secs is None:
                    errors.append(f"chapter {i} ('{title}') has no usable time: {t!r}")
                    continue
                if dur and secs > dur + 1:
                    errors.append(f"chapter {i} ('{title}') at {_ts(secs)} is past the end ({_ts(dur)})")
                    continue
                chapters.append({"time": _ts(secs), "secs": secs, "title": title})
            else:
                sid = str(t or "").strip()
                ref = _ref_text(by_id[sid]["ref"]) if sid in by_id else ""
                chapters.append({"time": ref, "title": title, "source": sid if sid in by_id else ""})
        if media:
            chapters.sort(key=lambda x: x["secs"])
            if chapters and chapters[0]["secs"] > 0:
                chapters.insert(0, {"time": "0:00", "secs": 0.0, "title": "Intro"})
        out["chapters"] = chapters
        out["quotes"] = _check_quotes(c.get("quotes"), pkg, errors, "quote")
        out["people"] = [{"name": str(p.get("name", "")).strip()[:100], "about": str(p.get("about", "")).strip()[:300]}
                         for p in (c.get("people") or []) if isinstance(p, dict) and p.get("name")][:20]
        corpus = " ".join(s["text"] for s in pkg["sections"]) + " " + json.dumps(pkg["metadata"])
        res = []
        for r in c.get("resources") or []:
            r = {"name": r} if isinstance(r, str) else r
            url = str(r.get("url") or "").strip()
            if url and url.rstrip("/").split("//")[-1].split("/")[0] not in corpus:
                warnings.append(f"dropped the link for '{r.get('name')}' (not in the source)")
                url = ""
            if r.get("name"):
                res.append({"name": str(r["name"]).strip()[:150], "url": url})
        out["resources"] = res[:30]
        if media and 0 < len(chapters) < 3:
            warnings.append("YouTube shows chapters only when there are at least 3")
    else:
        out = {"hooks": _strs(c.get("hooks"), 12, 200)}
        posts = []
        for i, p in enumerate(c.get("posts") or [], 1):
            if not isinstance(p, dict):
                continue
            plat = str(p.get("platform") or "").strip().lower()
            plat = "x" if plat in ("twitter", "x.com") else plat
            text = str(p.get("text") or "").strip()
            if not text:
                continue
            lim = PLATFORM_LIMITS.get(plat)
            if lim is None:
                warnings.append(f"post {i}: unknown platform '{plat}', kept as is")
            elif len(text) > lim:
                errors.append(f"post {i} ({plat}) is {len(text)} characters; the limit is {lim}")
                continue
            posts.append({"platform": plat or "post", "text": text,
                          "source": str(p.get("source") or "").strip()})
        out["posts"] = posts
        e = c.get("email") or {}
        out["email"] = {k: str(e.get(k) or "").strip()[:6000] for k in ("subject", "preview", "body")} if e else {}
        b = c.get("blog") or {}
        out["blog"] = {k: str(b.get(k) or "").strip()[:30000] for k in ("title", "meta_description", "body")} if b else {}
        clips = []
        for i, cl in enumerate(c.get("clips") or [], 1):
            if not isinstance(cl, dict):
                continue
            a, z = _secs(cl.get("start"), by_id), _secs(cl.get("end"), by_id)
            if not media or a is None:
                warnings.append(f"clip {i} skipped (no recording time)")
                continue
            if z is None or z <= a:
                z = a + 45
            if dur and (a >= dur or z > dur + 1):
                errors.append(f"clip {i} ({_ts(a)}-{_ts(z)}) runs past the end ({_ts(dur)})")
                continue
            clips.append({"start": _ts(a), "end": _ts(z), "secs": [a, z],
                          "title": str(cl.get("title") or "").strip()[:120],
                          "hook": str(cl.get("hook") or "").strip()[:150]})
        out["clips"] = clips
        out["quote_cards"] = _check_quotes((c.get("quote_cards") or [])[:MAX_CARDS], pkg, errors, "quote card")
        seo = c.get("seo") or {}
        out["seo"] = {"title": str(seo.get("title") or "").strip()[:120],
                      "description": str(seo.get("description") or "").strip()[:300],
                      "keywords": _strs(seo.get("keywords"), 20, 60)}
        cols = [x for x in (c.get("colors") or []) if re.fullmatch(r"#[0-9a-fA-F]{6}", str(x))]
        out["colors"] = cols[:3] if len(cols) >= 3 else DEFAULT_COLORS
        if not posts and not out["email"] and not out["blog"]:
            errors.append("no posts, email or blog: nothing to market with")
        if out["blog"].get("meta_description") and len(out["blog"]["meta_description"]) > 160:
            warnings.append("blog meta_description is over 160 characters")
    return out, errors, warnings


# ------------------------------------------------------------------ rendering

CSS = """body{font:16px/1.6 Inter,system-ui,sans-serif;max-width:760px;margin:40px auto;padding:0 20px;color:#1d1d1f}
h1{font-size:30px;line-height:1.2;margin-bottom:4px}h2{margin-top:32px;font-size:20px;border-bottom:1px solid #ddd;padding-bottom:4px}
.meta{color:#666;font-size:14px}blockquote{margin:14px 0;padding:6px 16px;border-left:4px solid #fca311;color:#333}
blockquote cite{display:block;font-size:13px;color:#777;font-style:normal;margin-top:4px}
.ch{font-variant-numeric:tabular-nums;color:#555;min-width:64px;display:inline-block}
.post{border:1px solid #ddd;border-radius:10px;padding:12px 14px;margin:10px 0;white-space:pre-wrap}
.post b{display:block;text-transform:uppercase;font-size:12px;color:#888;margin-bottom:6px}
.cards img{width:220px;border-radius:8px;margin:6px}
table{border-collapse:collapse}td,th{border:1px solid #ddd;padding:4px 8px;font-size:14px;text-align:left}
@media print{body{margin:0}}"""


def _brand_bits(kit: dict | None, dest: Path) -> tuple[str, str, str, list[Path]]:
    """(css, header, footer, files) that brand an HTML output: kit fonts and colours, the logo
    (copied next to the page so the folder/zip stays self-contained), website and socials."""
    if not kit:
        return "", "", "", []
    c = brand.colors(kit)
    head, body = brand.fonts(kit)
    hc, ac = brand.heading_color(kit), brand.accent_text(kit)
    css = (f"body{{font-family:{body};color:{c['ink']};background:{c['paper']}}}h1,h2,h3,.bh{{font-family:{head}}}"
           f"h1,h2{{color:{hc}}}h2{{border-bottom:2px solid {c['accent']}}}blockquote{{border-left-color:{c['accent']}}}"
           f"a{{color:{ac}}}.bh{{display:flex;align-items:center;gap:12px;padding-bottom:14px;margin-bottom:18px;"
           f"border-bottom:1px solid #e5e5e5;font-weight:700;color:{hc}}}.bh img{{max-height:44px;max-width:220px}}"
           f".bf{{margin-top:40px;padding-top:14px;border-top:1px solid #e5e5e5;font-size:14px;color:#666}}")
    files, logo = [], ""
    lp = Path(kit.get("logo") or "")
    if lp.is_file():
        f = dest / f"logo{lp.suffix.lower()}"
        shutil.copy2(lp, f)
        files.append(f)
        logo = f"<img src='{f.name}' alt='{_e(kit['name'])}'>"
    header = f"<header class=bh>{logo}{'' if logo else _e(kit['name'])}</header>"
    bits = [x for x in [kit.get("website")] + list(kit.get("socials") or []) if x]
    footer = f"<footer class=bf>{_e(kit['name'])}" + (" · " + " · ".join(_e(x) for x in bits) if bits else "") + "</footer>"
    return css, header, footer, files


def _e(t) -> str:
    return html.escape(str(t or ""))


def _md_inline(t: str) -> str:
    t = _e(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return re.sub(r"(?<!\*)\*(?!\*)(.+?)\*", r"<i>\1</i>", t)


def _md_to_html(md: str) -> str:
    out, para, lst = [], [], []
    def flush():
        nonlocal para, lst
        if para:
            out.append("<p>" + _md_inline(" ".join(para)) + "</p>")
        if lst:
            out.append("<ul>" + "".join(f"<li>{_md_inline(x)}</li>" for x in lst) + "</ul>")
        para, lst = [], []
    for line in md.splitlines():
        h = re.match(r"(#{2,4})\s+(.*)", line)
        if h:
            flush()
            out.append(f"<h{len(h[1]) + 1}>{_md_inline(h[2])}</h{len(h[1]) + 1}>")
        elif re.match(r"\s*[-*]\s+", line):
            if para:
                out.append("<p>" + _md_inline(" ".join(para)) + "</p>")
                para = []
            lst.append(re.sub(r"^\s*[-*]\s+", "", line))
        elif not line.strip():
            flush()
        else:
            para.append(line.strip())
    flush()
    return "\n".join(out)


def _source_line(pkg: dict) -> str:
    md = pkg["metadata"]
    who = md.get("channel") or md.get("author") or ""
    return f"Source: {pkg['title']}" + (f" — {who}" if who else "") + f" ({pkg['source']['uri']})"


def _show_notes_files(n: dict, pkg: dict, dest: Path, kit: dict | None = None) -> list[Path]:
    md = [f"# {n['title']}", "", n["summary"], ""]
    if n["description"]:
        md += [n["description"], ""]
    if n["chapters"]:
        md += ["## Chapters", ""] + [f"- {c['time']} {c['title']}" for c in n["chapters"]] + [""]
    if n["takeaways"]:
        md += ["## Key takeaways", ""] + [f"- {t}" for t in n["takeaways"]] + [""]
    if n["quotes"]:
        md += ["## Quotes", ""]
        for q in n["quotes"]:
            md += [f"> \"{q['text']}\"" + (f" — {q['speaker']}" if q["speaker"] else "") + f" ({q['ref']})", ""]
    if n["people"]:
        md += ["## People", ""] + [f"- **{p['name']}**" + (f": {p['about']}" if p["about"] else "") for p in n["people"]] + [""]
    if n["resources"]:
        md += ["## Mentioned", ""] + [f"- {r['name']}" + (f" — {r['url']}" if r["url"] else "") for r in n["resources"]] + [""]
    if n["cta"]:
        md += [n["cta"], ""]
    md += [f"_{_source_line(pkg)}_"]
    (dest / "show-notes.md").write_text("\n".join(md) + "\n")

    h = [f"<h1>{_e(n['title'])}</h1>", f"<p class=meta>{_e(_source_line(pkg))}</p>", f"<p><b>{_e(n['summary'])}</b></p>"]
    if n["description"]:
        h += [f"<p>{_e(p)}</p>" for p in n["description"].split("\n\n")]
    if n["chapters"]:
        h += ["<h2>Chapters</h2>"] + [f"<div><span class=ch>{_e(c['time'])}</span> {_e(c['title'])}</div>" for c in n["chapters"]]
    if n["takeaways"]:
        h += ["<h2>Key takeaways</h2><ul>"] + [f"<li>{_e(t)}</li>" for t in n["takeaways"]] + ["</ul>"]
    if n["quotes"]:
        h += ["<h2>Quotes</h2>"] + [f"<blockquote>“{_e(q['text'])}”<cite>{_e(q['speaker'])} · {_e(q['ref'])}</cite></blockquote>"
                                    for q in n["quotes"]]
    if n["people"]:
        h += ["<h2>People</h2><ul>"] + [f"<li><b>{_e(p['name'])}</b> {_e(p['about'])}</li>" for p in n["people"]] + ["</ul>"]
    if n["resources"]:
        h += ["<h2>Mentioned</h2><ul>"] + [
            f"<li>{_e(r['name'])}" + (f" — <a href='{_e(r['url'])}'>{_e(r['url'])}</a>" if r["url"] else "") + "</li>"
            for r in n["resources"]] + ["</ul>"]
    if n["cta"]:
        h += [f"<p><b>{_e(n['cta'])}</b></p>"]
    bcss, bhead, bfoot, bfiles = _brand_bits(kit, dest)
    page = (f"<!doctype html><meta charset=utf-8><title>{_e(n['title'])}</title><style>{CSS}{bcss}</style>"
            + bhead + "\n".join(h) + bfoot)
    (dest / "show-notes.html").write_text(page)
    files = [dest / "show-notes.md", dest / "show-notes.html"] + bfiles
    if n["chapters"] and n["chapters"][0].get("secs") is not None:
        yt = [n["summary"], ""] + ([n["description"], ""] if n["description"] else [])
        yt += [f"{c['time']} {c['title']}" for c in n["chapters"]]
        if n["resources"]:
            yt += ["", "Mentioned:"] + [f"- {r['name']}" + (f" {r['url']}" if r["url"] else "") for r in n["resources"]]
        (dest / "youtube-description.txt").write_text("\n".join(yt).strip() + "\n")
        files.append(dest / "youtube-description.txt")
    return files


def _card(q: dict, title: str, colors: list[str], dest: Path, kit: dict | None = None) -> Path:
    bg, accent, fg = colors
    head = "'Inter Display',Inter,sans-serif"
    mark = foot = ""
    if kit:
        k = brand.colors(kit)
        bg, accent, fg = k["primary"], k["accent"], brand.on(k["primary"])
        head = brand.fonts(kit)[0]
        lp = Path(kit.get("logo_light") or kit.get("logo") or "")
        if lp.is_file():
            plate = "" if kit.get("logo_light") or brand.on(bg) == "#111111" else "background:#fff;border-radius:10px;padding:10px 16px;"
            mark = f"<div class=lg style='{plate}'><img src='{lp.as_uri()}' alt=''></div>"
        foot = kit.get("website") or (kit.get("socials") or [""])[0] or ""
        if foot:
            mark += f"<div class=wb>{_e(foot)}</div>"
    n = len(q["text"])
    size = 74 if n < 60 else 62 if n < 110 else 52 if n < 160 else 44
    page = f"""<!doctype html><meta charset=utf-8><style>
html,body{{margin:0;width:1080px;height:1080px;background:{bg};color:{fg};font-family:{head}}}
.lg{{position:absolute;left:100px;bottom:80px;display:inline-block}}.wb{{position:absolute;right:100px;bottom:92px;font-size:26px;font-weight:600;color:{accent}}}.lg img{{max-height:64px;max-width:300px;display:block}}
.w{{box-sizing:border-box;width:1080px;height:1080px;padding:110px 100px;display:flex;flex-direction:column;justify-content:center}}
.m{{font-family:'DejaVu Serif',Georgia,serif;font-size:240px;line-height:.9;color:{accent};font-weight:700;height:120px}}
.q{{font-size:{size}px;line-height:1.22;font-weight:600;letter-spacing:-.01em}}
.s{{margin-top:48px;font-size:30px;font-weight:600;color:{accent}}}
.t{{margin-top:8px;font-size:24px;opacity:.7}}</style>
<div class=w><div class=m>“</div><div class=q>{_e(q['text'])}</div>
<div class=s>{_e(q['speaker'] or '')}</div><div class=t>{_e(title)}</div></div>{mark}"""
    with tempfile.TemporaryDirectory(prefix="jarvis-card-") as td:
        src = Path(td) / "card.html"
        src.write_text(page, encoding="utf-8")
        subprocess.run([CHROME, "--headless", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                        f"--user-data-dir={td}/prof", "--allow-file-access-from-files", "--window-size=1080,1080", "--force-device-scale-factor=1",
                        "--virtual-time-budget=5000", f"--screenshot={dest}", src.as_uri()],
                       capture_output=True, text=True, timeout=120)
    if not dest.exists():
        raise RuntimeError("Chrome could not draw the quote card")
    return dest


def _marketing_files(m: dict, pkg: dict, dest: Path, kit: dict | None = None) -> list[Path]:
    files = []
    md = [f"# Marketing pack: {pkg['title']}", "", f"_{_source_line(pkg)}_", ""]
    if m["hooks"]:
        md += ["## Hooks and headlines", ""] + [f"- {h}" for h in m["hooks"]] + [""]
    if m["posts"]:
        (dest / "posts").mkdir(exist_ok=True)
        md += ["## Social posts", ""]
        by = {}
        for p in m["posts"]:
            by.setdefault(p["platform"], []).append(p["text"])
            md += [f"### {p['platform'].title()}", "", p["text"], ""]
        for plat, texts in by.items():
            f = dest / "posts" / f"{plat}.txt"
            f.write_text("\n\n---\n\n".join(texts) + "\n")
            files.append(f)
    if m["email"]:
        e = m["email"]
        txt = f"Subject: {e['subject']}\nPreview: {e['preview']}\n\n{e['body']}\n"
        (dest / "email.txt").write_text(txt)
        files.append(dest / "email.txt")
        md += ["## Email", "", f"**Subject:** {e['subject']}  ", f"**Preview:** {e['preview']}", "", e["body"], ""]
    if m["blog"]:
        b = m["blog"]
        (dest / "blog.md").write_text(f"# {b['title']}\n\n<!-- meta: {b['meta_description']} -->\n\n{b['body']}\n")
        files.append(dest / "blog.md")
        md += ["## Blog post", "", f"**{b['title']}**", "", f"Meta: {b['meta_description']}", "", b["body"], ""]
    if m["clips"]:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["start", "end", "title", "hook"])
        for c in m["clips"]:
            w.writerow([c["start"], c["end"], c["title"], c["hook"]])
        (dest / "clips.csv").write_text(buf.getvalue())
        files.append(dest / "clips.csv")
        md += ["## Clips to cut", ""] + [f"- {c['start']}-{c['end']} **{c['title']}** — {c['hook']}" for c in m["clips"]] + [""]
    cards = []
    if m["quote_cards"]:
        (dest / "cards").mkdir(exist_ok=True)
        md += ["## Quote cards", ""]
        for i, q in enumerate(m["quote_cards"], 1):
            f = _card(q, pkg["title"], m["colors"], dest / "cards" / f"quote-{i:02d}.png", kit)
            cards.append(f)
            files.append(f)
            md += [f"- cards/{f.name}: \"{q['text']}\" — {q['speaker']} ({q['ref']})"]
        md += [""]
    if any(m["seo"].values()):
        s = m["seo"]
        (dest / "seo.txt").write_text(f"Title: {s['title']}\nDescription: {s['description']}\n"
                                      f"Keywords: {', '.join(s['keywords'])}\n")
        files.append(dest / "seo.txt")
        md += ["## SEO", "", f"- Title: {s['title']}", f"- Description: {s['description']}",
               f"- Keywords: {', '.join(s['keywords'])}", ""]
    (dest / "marketing-pack.md").write_text("\n".join(md) + "\n")
    files.insert(0, dest / "marketing-pack.md")

    h = [f"<h1>Marketing pack</h1><p class=meta>{_e(_source_line(pkg))}</p>"]
    if m["hooks"]:
        h += ["<h2>Hooks and headlines</h2><ul>"] + [f"<li>{_e(x)}</li>" for x in m["hooks"]] + ["</ul>"]
    if m["posts"]:
        h += ["<h2>Social posts</h2>"] + [f"<div class=post><b>{_e(p['platform'])} · {len(p['text'])} chars</b>{_e(p['text'])}</div>"
                                          for p in m["posts"]]
    if m["email"]:
        e = m["email"]
        h += [f"<h2>Email</h2><p><b>Subject:</b> {_e(e['subject'])}<br><b>Preview:</b> {_e(e['preview'])}</p>",
              f"<div class=post>{_e(e['body'])}</div>"]
    if m["blog"]:
        b = m["blog"]
        h += [f"<h2>Blog post</h2><h3>{_e(b['title'])}</h3><p class=meta>{_e(b['meta_description'])}</p>", _md_to_html(b["body"])]
    if m["clips"]:
        h += ["<h2>Clips to cut</h2><table><tr><th>Start</th><th>End</th><th>Title</th><th>On-screen hook</th></tr>"] + [
            f"<tr><td>{c['start']}</td><td>{c['end']}</td><td>{_e(c['title'])}</td><td>{_e(c['hook'])}</td></tr>" for c in m["clips"]] + ["</table>"]
    if cards:
        h += ["<h2>Quote cards</h2><div class=cards>"] + [f"<img src='cards/{f.name}' alt=''>" for f in cards] + ["</div>"]
    if any(m["seo"].values()):
        s = m["seo"]
        h += [f"<h2>SEO</h2><p><b>{_e(s['title'])}</b><br>{_e(s['description'])}<br><span class=meta>{_e(', '.join(s['keywords']))}</span></p>"]
    bcss, bhead, bfoot, bfiles = _brand_bits(kit, dest)
    (dest / "marketing-pack.html").write_text(
        f"<!doctype html><meta charset=utf-8><title>Marketing pack</title><style>{CSS}{bcss}</style>" + bhead
        + "\n".join(h) + bfoot)
    files.insert(1, dest / "marketing-pack.html")
    files += bfiles
    zp = dest / "marketing-pack.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.relative_to(dest))
    files.append(zp)
    return files


# ------------------------------------------------------------------ save / approve

def draft(name: str, output: str, content=None, content_file: str | None = None, inbox: Path | None = None,
          brand_kit: str | None = None) -> dict:
    """brand_kit: a kit name, "" for none; None = the import's kit, else the default kit."""
    from . import importer
    d, pkg, meta = importer.load(name)
    if output not in FOLDERS:
        raise ValueError("output must be show_notes or marketing_pack")
    inbox = inbox or (Path.home() / "ods/data/hermes/books-inbox")
    c = _as_dict(content, content_file, inbox)
    data, errors, warnings = validate(output, c, pkg)
    if errors:
        raise ValueError("Not saved; fix these and call import_draft again:\n- " + "\n- ".join(errors[:15]))
    dest = d / "outputs" / FOLDERS[output]
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    (dest / "draft.json").write_text(json.dumps(data, indent=2, ensure_ascii=False))
    if brand_kit is not None:
        meta["brand"] = brand.load(brand_kit)["name"] if brand_kit.strip() else ""
    kit = None
    if meta.get("brand") != "":
        try:
            kit = brand.load(meta.get("brand") or None, required=False)
        except ValueError:
            warnings.append(f"brand kit '{meta.get('brand')}' is gone: made it unbranded")
    if kit and output == "marketing_pack" and (c.get("colors") or []):
        warnings.append(f"used the '{kit['name']}' brand colours for the quote cards, not the suggested ones")
    files = (_show_notes_files if output == "show_notes" else _marketing_files)(data, pkg, dest, kit)
    if output not in meta.setdefault("outputs", []):
        meta["outputs"].append(output)
    drafts = meta.setdefault("drafts", {})
    drafts[output] = {"status": "draft", "saved": _now(), "warnings": warnings,
                      "files": [str(f.relative_to(d)) for f in files], "brand": (kit or {}).get("name")}
    importer._save_meta(d, meta)
    return {"dir": dest, "data": data, "warnings": warnings, "files": files}


def approve(name: str, output: str) -> dict:
    from . import importer
    d, pkg, meta = importer.load(name)
    dr = meta.get("drafts", {}).get(output)
    if not dr:
        raise ValueError(f"No {LABELS.get(output, output).lower()} draft yet.")
    dr["status"], dr["approved"] = "approved", _now()
    importer._save_meta(d, meta)
    return dr


def summary(res: dict, output: str) -> str:
    data = res["data"]
    if output == "show_notes":
        parts = [f"{len(data['chapters'])} chapters", f"{len(data['takeaways'])} takeaways",
                 f"{len(data['quotes'])} verified quotes", f"{len(data['resources'])} resources"]
    else:
        parts = [f"{len(data['posts'])} posts", f"{len(data['hooks'])} hooks",
                 "email" if data["email"] else "", "blog post" if data["blog"] else "",
                 f"{len(data['clips'])} clips", f"{len(data['quote_cards'])} quote cards"]
    out = [f"Saved {LABELS[output].lower()} draft: " + ", ".join(p for p in parts if p) + f".\nFiles: {res['dir']}"]
    out += [f"note: {w}" for w in res["warnings"]]
    out.append("Show the operator and ask them to approve it on the dashboard's Import tab (or say yes, "
               f"then import_approve(name, output='{output}')).")
    return "\n".join(out)
