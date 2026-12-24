"""Import spike: turn a source into one clean intermediate package.

Sources: a webpage URL, a YouTube URL, a PDF, a Word file (.docx), or an audio/video file.
Every source becomes the same package, so later steps (outline, book project) never care
where the material came from:

  ~/Documents/Jarvis/imports/<slug>/
    package.json   title, source, metadata, sections, images, warnings
    text.md        readable text; each section carries a [src:sN] marker
    images/        pictures pulled from the source

Each section has a `ref` pointing back into the source (page number, timestamp, URL,
paragraph range), so generated text can cite where an idea or quote came from.

CLI:  python -m studio.ingest <url-or-path> [--title T] [--language en]
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .config import safe_name

IMPORTS_OUT = Path(os.environ.get("JARVIS_IMPORTS_OUT", "~/Documents/Jarvis/imports")).expanduser()
MEDIA_EXT = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".aac",
             ".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v"}
MIN_IMAGE_PX = 120          # skip icons, bullets and spacer images
MAX_IMAGES = 60
UA = "Mozilla/5.0 (X11; Linux x86_64) JarvisStudio/1.0"


# ---------------------------------------------------------------- package helpers

def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _clean(text: str) -> str:
    text = text.replace("\u00ad", "").replace("\r", "")
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)          # re-join hyphenated line breaks
    text = re.sub(r"(?<![.!?:\"'”])\n(?!\n)", " ", text)  # unwrap hard-wrapped lines
    text = re.sub(r"\n{3,}", "\n\n", text)
    # letter-spaced display type: "C H A P T E R 1" -> "CHAPTER 1"
    text = re.sub(r"\b(?:[A-Za-z] ){3,}[A-Za-z]\b", lambda m: m.group(0).replace(" ", ""), text)
    return "\n".join(l.strip() for l in text.splitlines()).strip()


def _good_title(t: str | None, fallback: str) -> str:
    """Metadata titles are often file names ("Report.html", "Microsoft Word - x.docx")."""
    t = re.sub(r"^(microsoft (word|powerpoint) - )", "", (t or "").strip(), flags=re.I)
    t = re.sub(r"\.(html?|docx?|pdf|pptx?|txt|indd)$", "", t, flags=re.I).strip()
    if not t or t.lower() in {"untitled", "title", "document"} or re.fullmatch(r"[\w-]+\d{3,}", t):
        return fallback
    return t


def _ts(t: float) -> str:
    h, rem = divmod(int(t), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class Package:
    def __init__(self, kind: str, uri: str):
        self.kind, self.uri = kind, uri
        self.title = ""
        self.meta: dict = {}
        self.sections: list[dict] = []
        self.images: list[dict] = []
        self.warnings: list[str] = []
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis-ingest-"))
        (self.tmp / "images").mkdir()

    def add(self, text: str, ref: dict, heading: str = "", level: int = 0) -> None:
        text = text.strip()
        if not text and not heading:
            return
        self.sections.append({"id": f"s{len(self.sections) + 1}", "heading": heading.strip(),
                              "level": level, "text": text, "ref": ref})

    def add_image(self, data: bytes, ext: str, ref: dict, caption: str = "") -> None:
        if len(self.images) >= MAX_IMAGES:
            return
        digest = hashlib.sha1(data).hexdigest()[:12]
        if any(i["sha1"] == digest for i in self.images):
            return
        name = f"img{len(self.images) + 1:02d}.{ext.lstrip('.').lower() or 'png'}"
        (self.tmp / "images" / name).write_bytes(data)
        self.images.append({"file": f"images/{name}", "sha1": digest, "ref": ref,
                            "caption": caption.strip()})

    def save(self, title: str | None = None) -> Path:
        self.title = (title or self.title or "Untitled import").strip()[:150]
        if not self.sections:
            raise RuntimeError(f"Nothing readable came out of {self.uri}"
                               + (f" ({'; '.join(self.warnings)})" if self.warnings else ""))
        slug = safe_name(self.title)[:80] or "import"
        dest = IMPORTS_OUT / slug
        n = 2
        while dest.exists():
            dest = IMPORTS_OUT / f"{slug}-{n}"
            n += 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(self.tmp), dest)
        body = "\n\n".join(s["text"] for s in self.sections)
        pkg = {"version": 1, "title": self.title, "imported": _now(),
               "source": {"kind": self.kind, "uri": self.uri},
               "metadata": self.meta,
               "stats": {"sections": len(self.sections), "words": len(body.split()),
                         "images": len(self.images)},
               "warnings": self.warnings, "sections": self.sections, "images": self.images}
        (dest / "package.json").write_text(json.dumps(pkg, indent=2, ensure_ascii=False))
        (dest / "text.md").write_text(self.markdown())
        if not self.images:
            (dest / "images").rmdir()
        return dest

    def markdown(self) -> str:
        out = [f"# {self.title}", "", f"_Source: {self.kind} · {self.uri}_", ""]
        for s in self.sections:
            if s["heading"]:
                out += [f"{'#' * min(6, max(2, s['level'] + 1))} {s['heading']}", ""]
            if s["text"]:
                out += [f"{s['text']} [src:{s['id']}]", ""]
        return "\n".join(out).rstrip() + "\n"


# ---------------------------------------------------------------- PDF

def _pdf(path: Path, pkg: Package) -> None:
    import pymupdf
    doc = pymupdf.open(path)
    info = doc.metadata or {}
    pkg.title = _good_title(info.get("title"), path.stem.replace("_", " "))
    pkg.meta.update({k: v for k, v in {"author": info.get("author"), "pages": doc.page_count,
                                       "created": info.get("creationDate")}.items() if v})
    toc = {p: (t, lvl) for lvl, t, p in doc.get_toc(simple=True)}  # page -> heading
    sizes: list[float] = []
    for page in doc:
        for b in page.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                sizes += [s["size"] for s in l["spans"] if s["text"].strip()]
    body = sorted(sizes)[len(sizes) // 2] if sizes else 11
    empty_pages = 0
    for page in doc:
        pno = page.number + 1
        if pno in toc:
            pkg.add("", {"page": pno}, heading=toc[pno][0], level=toc[pno][1])
        paras: list[str] = []
        for b in page.get_text("dict")["blocks"]:
            if b.get("type") != 0:
                continue
            spans = [s for l in b["lines"] for s in l["spans"] if s["text"].strip()]
            text = _clean("\n".join("".join(s["text"] for s in l["spans"]) for l in b["lines"]))
            if not text or re.fullmatch(r"\d{1,4}", text):   # page numbers
                continue
            big = spans and max(s["size"] for s in spans) >= body * 1.25 and len(text) < 120
            last = pkg.sections[-1] if pkg.sections else None
            if big and not toc and not paras and last and last["heading"] and not last["text"] \
                    and last["ref"].get("page") == pno:
                last["heading"] += " " + text          # heading wrapped onto a second line
            elif big and not toc:
                if paras:
                    pkg.add("\n\n".join(paras), {"page": pno})
                    paras = []
                pkg.add("", {"page": pno}, heading=text, level=1)
            else:
                paras.append(text)
        if paras:
            pkg.add("\n\n".join(paras), {"page": pno})
        elif not page.get_images():
            empty_pages += 1
        for img in page.get_images(full=True):
            try:
                x = doc.extract_image(img[0])
            except Exception:
                continue
            if min(x.get("width", 0), x.get("height", 0)) >= MIN_IMAGE_PX:
                pkg.add_image(x["image"], x.get("ext", "png"), {"page": pno})
        if not page.get_text().strip() and page.get_images():
            empty_pages += 1
    if empty_pages > doc.page_count / 2:
        pkg.warnings.append(f"{empty_pages} of {doc.page_count} pages have no text layer "
                            "(scanned?); OCR is not in this spike")


# ---------------------------------------------------------------- DOCX

def _docx(path: Path, pkg: Package) -> None:
    import docx
    d = docx.Document(str(path))
    cp = d.core_properties
    pkg.title = _good_title(cp.title, "")
    pkg.meta.update({k: v for k, v in {"author": cp.author,
                                       "created": cp.created.isoformat() if cp.created else None
                                       }.items() if v})
    rels = d.part.rels
    buf: list[str] = []
    start = 1

    def flush(end: int):
        nonlocal buf, start
        if buf:
            pkg.add("\n\n".join(buf), {"paragraphs": f"{start}-{end}"})
        buf, start = [], end + 1

    for i, p in enumerate(d.paragraphs, 1):
        style = (p.style.name or "").lower() if p.style is not None else ""
        text = p.text.strip()
        for blip in p._p.xpath(".//a:blip/@r:embed"):
            part = rels.get(blip)
            if part is not None and "image" in part.reltype:
                ext = Path(part.target_ref).suffix or ".png"
                pkg.add_image(part.target_part.blob, ext, {"paragraph": i})
        if not text:
            continue
        m = re.match(r"(heading|title)\s*(\d*)", style)
        if m:
            flush(i - 1)
            level = 0 if m.group(1) == "title" else int(m.group(2) or 1)
            if level == 0 and not pkg.title:
                pkg.title = text
            pkg.add("", {"paragraph": i}, heading=text, level=max(1, level))
            start = i + 1
        else:
            prefix = "- " if "list" in style else ""
            buf.append(prefix + text)
    flush(len(d.paragraphs))
    for t_i, table in enumerate(d.tables, 1):
        rows = [" | ".join(c.text.strip() for c in r.cells) for r in table.rows]
        pkg.add("\n".join(rows), {"table": t_i})
    if not pkg.title:
        pkg.title = path.stem.replace("_", " ")


# ---------------------------------------------------------------- media (Whisper)

def _segments_to_sections(pkg: Package, segments: list[dict], chapters: list[dict] | None = None,
                          chunk_secs: float = 120) -> None:
    """Group transcript segments into ~2-minute passages (or the video's own chapters)."""
    marks = sorted(chapters or [], key=lambda c: c["start_time"])
    ci = 0
    buf, t0 = [], None

    def flush(t1):
        nonlocal buf, t0
        if buf:
            pkg.add(_clean(" ".join(buf)), {"start": round(t0, 1), "end": round(t1, 1),
                                            "time": f"{_ts(t0)}-{_ts(t1)}"})
        buf, t0 = [], None

    for s in segments:
        while ci < len(marks) and s["start"] >= marks[ci]["start_time"]:
            flush(s["start"])
            name = marks[ci].get("title", "")
            if not re.fullmatch(r"\s*<?untitled chapter \d+>?\s*", name, flags=re.I):
                pkg.add("", {"start": marks[ci]["start_time"], "time": _ts(marks[ci]["start_time"])},
                        heading=name, level=1)
            ci += 1
        t0 = s["start"] if t0 is None else t0
        buf.append(s["text"].strip())
        if not marks and s["end"] - t0 >= chunk_secs and s["text"].rstrip().endswith((".", "?", "!")):
            flush(s["end"])
    if segments:
        flush(segments[-1]["end"])


def _media(path: Path, pkg: Package, language: str | None = None) -> None:
    from .video.captions import transcribe
    pkg.title = pkg.title or path.stem.replace("_", " ")
    try:
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                    "-of", "csv=p=0", str(path)], capture_output=True, text=True,
                                   timeout=60).stdout.strip() or 0)
        pkg.meta["duration"] = _ts(dur)
    except Exception:
        pass
    segments = transcribe(path, language)
    pkg.meta["transcript"] = "whisper"
    if not segments:
        pkg.warnings.append("Whisper heard no speech")
    _segments_to_sections(pkg, segments)


# ---------------------------------------------------------------- YouTube

def _is_youtube(u: str) -> bool:
    host = urlparse(u).netloc.lower()
    return any(h in host for h in ("youtube.com", "youtu.be", "youtube-nocookie.com"))


def _vtt_segments(vtt: str) -> list[dict]:
    """YouTube auto-captions repeat each line as it scrolls; keep each new line once."""
    segs, seen = [], set()
    for block in vtt.split("\n\n"):
        m = re.search(r"(\d+):(\d+):(\d+\.\d+) --> (\d+):(\d+):(\d+\.\d+)", block)
        if not m:
            continue
        a = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
        b = int(m[4]) * 3600 + int(m[5]) * 60 + float(m[6])
        for line in block.splitlines()[1:]:
            line = re.sub(r"<[^>]+>", "", line).strip()
            if line and "-->" not in line and line not in seen:
                seen.add(line)
                segs.append({"start": a, "end": b, "text": line})
    return segs


def _youtube(url: str, pkg: Package, language: str | None = None) -> None:
    import yt_dlp
    lang = language or "en"
    base = {"quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True}
    with tempfile.TemporaryDirectory() as td:
        with yt_dlp.YoutubeDL({**base, "skip_download": True}) as y:
            info = y.extract_info(url, download=False)
        # Pick ONE track: uploader's own captions first, then the original-language auto track.
        # Asking for "en.*" also pulls dozens of machine translations and YouTube answers 429.
        manual = set((info.get("subtitles") or {}).keys())
        auto = set((info.get("automatic_captions") or {}).keys())
        pick = next((c for c in (lang, f"{lang}-US", f"{lang}-GB") if c in manual), None) \
            or next((c for c in (f"{lang}-orig", lang) if c in auto), None)
        if pick:
            try:
                with yt_dlp.YoutubeDL({**base, "skip_download": True, "subtitlesformat": "vtt",
                                       "writesubtitles": pick in manual,
                                       "writeautomaticsub": pick not in manual,
                                       "subtitleslangs": [pick],
                                       "outtmpl": f"{td}/v.%(ext)s"}) as y:
                    y.process_ie_result(info, download=True)
            except Exception as e:
                pkg.warnings.append(f"captions download failed ({str(e)[:120]})")
        pkg.title = info.get("title") or ""
        pkg.meta.update({k: v for k, v in {
            "channel": info.get("channel") or info.get("uploader"),
            "published": info.get("upload_date"), "duration": _ts(info.get("duration") or 0),
            "url": info.get("webpage_url") or url, "video_id": info.get("id")}.items() if v})
        desc = (info.get("description") or "").strip()
        if desc:
            pkg.meta["description"] = desc[:3000]
        thumb = info.get("thumbnail")
        if thumb:
            try:
                import httpx
                r = httpx.get(thumb, timeout=30, follow_redirects=True)
                if r.status_code == 200:
                    pkg.add_image(r.content, Path(urlparse(thumb).path).suffix or ".jpg",
                                  {"url": thumb}, caption="video thumbnail")
            except Exception:
                pass
        vtts = list(Path(td).glob("v*.vtt"))
        if vtts:
            pkg.meta["transcript"] = "youtube captions" + ("" if pick in manual else " (auto)")
            _segments_to_sections(pkg, _vtt_segments(vtts[0].read_text(errors="replace")),
                                  info.get("chapters"))
            return
        pkg.warnings.append("no YouTube captions; downloaded audio for Whisper")
        aopts = {**base, "format": "bestaudio/best", "outtmpl": f"{td}/a.%(ext)s"}
        with yt_dlp.YoutubeDL(aopts) as y:
            y.download([url])
        audio = next(Path(td).glob("a.*"))
        from .video.captions import transcribe
        pkg.meta["transcript"] = "whisper"
        _segments_to_sections(pkg, transcribe(audio, language), info.get("chapters"))


# ---------------------------------------------------------------- webpage

def _web(url: str, pkg: Package) -> None:
    import httpx
    import trafilatura
    r = httpx.get(url, timeout=45, follow_redirects=True, headers={"User-Agent": UA})
    r.raise_for_status()
    ctype = r.headers.get("content-type", "")
    if "pdf" in ctype:       # a link straight to a PDF
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(r.content)
        try:
            pkg.kind = "pdf"
            _pdf(Path(f.name), pkg)
        finally:
            os.unlink(f.name)
        return
    html = r.text
    meta = trafilatura.extract_metadata(html, default_url=str(r.url))
    if meta:
        pkg.title = meta.title or ""
        pkg.meta.update({k: v for k, v in {"author": meta.author, "site": meta.sitename,
                                           "published": meta.date, "url": str(r.url),
                                           "description": meta.description}.items() if v})
    md = trafilatura.extract(html, url=str(r.url), output_format="markdown", include_images=True,
                             include_links=False, include_tables=True, favor_recall=True)
    if not md:
        pkg.warnings.append("no main article text found (page may need JavaScript)")
        return
    heading, level, paras, n = "", 0, [], 0

    def flush():
        nonlocal paras
        if paras:
            pkg.add("\n\n".join(paras), {"url": str(r.url), "block": n})
        paras = []

    img_urls, skipping = [], False
    for block in re.split(r"\n\s*\n", md):
        block = block.strip()
        if not block:
            continue
        n += 1
        for alt, src in re.findall(r"!\[([^\]]*)\]\(([^)\s]+)", block):
            img_urls.append((src, alt, n))
        block = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", block).strip()
        if not block:
            continue
        h = re.match(r"(#{1,6})\s+(.*)", block)
        if h and re.fullmatch(r"(see also|references|notes|external links|further reading|"
                              r"sources|bibliography|related (posts|articles)|share this|comments)",
                              h.group(2).strip().lower()):
            flush()
            skipping = True
            continue
        if h:
            skipping = False
        elif skipping:
            continue
        if h:
            flush()
            pkg.add("", {"url": str(r.url), "block": n}, heading=h.group(2), level=len(h.group(1)) - 1 or 1)
        else:
            paras.append(block)
    flush()
    for src, alt, blk in img_urls[:MAX_IMAGES]:
        try:
            full = str(httpx.URL(str(r.url)).join(src))
            ir = httpx.get(full, timeout=20, follow_redirects=True, headers={"User-Agent": UA})
            if ir.status_code != 200 or not ir.headers.get("content-type", "").startswith("image/"):
                continue
            if len(ir.content) < 4000:   # icons and trackers
                continue
            ext = ir.headers["content-type"].split("/")[1].split(";")[0].replace("jpeg", "jpg")
            pkg.add_image(ir.content, ext, {"url": full, "block": blk}, caption=alt)
        except Exception:
            continue


# ---------------------------------------------------------------- entry point

def ingest(source: str, title: str | None = None, language: str | None = None) -> Path:
    """Import one source; returns the package folder."""
    source = source.strip()
    if re.match(r"https?://", source):
        if _is_youtube(source):
            pkg = Package("youtube", source)
            _youtube(source, pkg, language)
        else:
            pkg = Package("webpage", source)
            _web(source, pkg)
    else:
        path = Path(source).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"No such file: {path}")
        ext = path.suffix.lower()
        if ext == ".pdf":
            pkg = Package("pdf", str(path))
            _pdf(path, pkg)
        elif ext == ".docx":
            pkg = Package("docx", str(path))
            _docx(path, pkg)
        elif ext in MEDIA_EXT:
            pkg = Package("media", str(path))
            _media(path, pkg, language)
        elif ext == ".doc":
            raise ValueError("Old .doc files aren't supported; save it as .docx first")
        else:
            raise ValueError(f"Can't import {ext} files yet (PDF, DOCX, audio/video, web links)")
        if path.exists():
            pkg.meta["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        return pkg.save(title)
    finally:
        if pkg.tmp.exists():
            shutil.rmtree(pkg.tmp, ignore_errors=True)


def summary(dest: Path) -> str:
    p = json.loads((dest / "package.json").read_text())
    s = p["stats"]
    heads = [x["heading"] for x in p["sections"] if x["heading"]][:12]
    lines = [f"Imported '{p['title']}' ({p['source']['kind']}) -> {dest}",
             f"{s['words']} words in {s['sections']} sections, {s['images']} images"]
    if p["metadata"].get("transcript"):
        lines.append(f"transcript: {p['metadata']['transcript']}")
    if heads:
        lines.append("headings: " + " | ".join(heads))
    lines += [f"warning: {w}" for w in p["warnings"]]
    return "\n".join(lines)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("source")
    ap.add_argument("--title")
    ap.add_argument("--language")
    a = ap.parse_args()
    try:
        print(summary(ingest(a.source, a.title, a.language)))
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
