"""Import spike: turn a source into one clean intermediate package.

Sources: a webpage URL, a YouTube URL, a Google Docs / Slides / Drive link, a PDF, a Word file
(.docx), or an audio/video file.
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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .config import safe_name

IMPORTS_OUT = Path(os.environ.get("JARVIS_IMPORTS_OUT", "~/Documents/Jarvis/imports")).expanduser()
MEDIA_EXT = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".aac",
             ".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v"}
MIN_IMAGE_PX = 120          # skip icons, bullets and spacer images
MAX_IMAGES = 60
OCR_DPI = 300               # for pages whose scan resolution can't be read
OCR_DPI_RANGE = (150, 400)  # render at the scan's own resolution, kept inside this range:
                            # resampling it (either way) costs Tesseract accuracy
OCR_MAX_PAGES = 600
OCR_MIN_TEXT = 25           # a page with less text-layer text than this gets OCR'd
OCR_MIN_WORDS = 12          # fewer OCR words than this -> a picture page; keep the image
OCR_LOW_CONF = 65           # mean word confidence below this -> warn
TESSERACT = shutil.which("tesseract") or "tesseract"
# ISO 639-1 -> Tesseract language packs (apt: tesseract-ocr-<code>)
TESS_LANG = {"en": "eng", "fr": "fra", "de": "deu", "es": "spa", "it": "ita", "pt": "por",
             "nl": "nld", "sv": "swe", "da": "dan", "no": "nor", "fi": "fin", "pl": "pol",
             "ru": "rus", "uk": "ukr", "el": "ell", "tr": "tur", "ar": "ara", "he": "heb",
             "hi": "hin", "ja": "jpn", "ko": "kor", "zh": "chi_sim", "vi": "vie", "id": "ind"}
UA = "Mozilla/5.0 (X11; Linux x86_64) JarvisStudio/1.0"


# ---------------------------------------------------------------- package helpers

def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _clean(text: str) -> str:
    text = text.replace("\u00ad", "").replace("\r", "")
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)          # re-join hyphenated line breaks
    text = re.sub(r"(?<![.!?:\"'”])\n(?![\n•])", " ", text)  # unwrap hard-wrapped lines
    text = re.sub(r"\n{3,}", "\n\n", text)
    # letter-spaced display type: "C H A P T E R 1" -> "CHAPTER 1"
    text = re.sub(r"\b(?:[A-Za-z] ){3,}[A-Za-z]\b", lambda m: m.group(0).replace(" ", ""), text)
    return "\n".join(l.strip() for l in text.splitlines()).strip()


def _good_title(t: str | None, fallback: str) -> str:
    """Metadata titles are often file names ("Report.html", "Microsoft Word - x.docx")."""
    t = re.sub(r"^(microsoft (word|powerpoint) - )", "", (t or "").strip(), flags=re.I)
    t = re.sub(r"\.(html?|docx?|pdf|pptx?|txt|indd)$", "", t, flags=re.I).strip()
    if not t or t.lower() in {"untitled", "title", "document", "word document",
                              "untitled document"} or re.fullmatch(r"[\w-]+\d{3,}", t):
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

def _tess_langs() -> set[str]:
    try:
        out = subprocess.run([TESSERACT, "--list-langs"], capture_output=True, text=True,
                             timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {l.strip() for l in out.splitlines()[1:] if l.strip()}


def _ocr_lang(language: str | None, pkg: Package) -> str | None:
    """Pick Tesseract packs for `language` ('en', 'fr', 'eng+fra'); None if OCR is missing."""
    have = _tess_langs()
    if not have:
        return None
    want = [TESS_LANG.get(c.strip().lower().split("-")[0], c.strip().lower())
            for c in re.split(r"[+, ]+", language or "en") if c.strip()]
    got = [w for w in want if w in have]
    if missing := [w for w in want if w not in have]:
        pkg.warnings.append(f"OCR language pack missing ({', '.join(missing)}); install "
                            f"tesseract-ocr-{missing[0]}. Read it as English instead.")
    if not got:
        got = ["eng"] if "eng" in have else sorted(have - {"osd"})[:1]
    return "+".join(got) or None


def _scan_dpi(page) -> int:
    """The embedded scan's own resolution, clamped to OCR_DPI_RANGE."""
    best = 0.0
    for img in page.get_images(full=True):
        try:
            rects = page.get_image_rects(img[0])
        except Exception:
            continue
        for r in rects:
            if r.width > 0 and r.height > 0 and abs(r & page.rect) > abs(page.rect) * 0.3:
                # smaller axis, so a sideways scan doesn't read as twice the resolution
                best = max(best, min(img[2], img[3]) / (min(r.width, r.height) / 72))
    if not best:
        return OCR_DPI
    lo, hi = OCR_DPI_RANGE
    return int(round(min(max(best, lo), hi)))


_BULLET = re.compile(r"^(?:[•·●▪■◦¢«*+»>]|[-–—](?=\s))\s+")


def _ocr_page(png: bytes, lang: str, dpi: int = OCR_DPI) -> tuple[list[dict], float]:
    """OCR one rendered page with Tesseract's hOCR. Returns (paragraphs, mean confidence);
    each paragraph is {text, lines, size}: size is the median font size in points, from
    Tesseract's per-line x_size (unlike the line box, it doesn't shrink without descenders)."""
    import xml.etree.ElementTree as ET
    with tempfile.NamedTemporaryFile(suffix=".png") as f:
        f.write(png)
        f.flush()
        r = subprocess.run([TESSERACT, f.name, "stdout", "-l", lang, "--psm", "1",
                            "--dpi", str(dpi), "hocr"],
                           capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[-300:] or "tesseract failed")
    ns = "{http://www.w3.org/1999/xhtml}"
    root = ET.fromstring(re.sub(r"<!DOCTYPE[^>]*>", "", r.stdout, flags=re.S).encode())

    def title(el, key):
        m = re.search(rf"{key} ([-\d.]+)", el.get("title", ""))
        return float(m.group(1)) if m else None

    out, confs = [], []
    for par in root.iter(f"{ns}p"):
        lines, sizes = [], []
        for line in par.iter(f"{ns}span"):
            if not (line.get("class") or "").startswith(("ocr_line", "ocr_header",
                                                         "ocr_caption", "ocr_textfloat")):
                continue
            words = []
            for w in line.iter(f"{ns}span"):
                if w.get("class") != "ocrx_word":
                    continue
                t = "".join(w.itertext()).strip()
                c = title(w, "x_wconf")
                if t and c is not None:
                    words.append(t)
                    confs.append(c)
            if words:
                lines.append(_BULLET.sub("• ", " ".join(words)))
                sizes.append((title(line, "x_size") or 0) * 72 / dpi)
        if lines:
            sizes.sort()
            out.append({"text": "\n".join(lines), "lines": len(lines),
                        "size": round(sizes[len(sizes) // 2], 2)})
    return out, (sum(confs) / len(confs) if confs else 0.0)


def _looks_like_heading(text: str) -> bool:
    """A lone short line in Title Case with no closing punctuation ('Four Baseline Measures')."""
    if "\n" in text or len(text) > 90 or text.endswith((".", ",", ";", ":", "?", "!", "\"", "”")) \
            or text.startswith("•"):
        return False
    words = re.findall(r"[A-Za-z][\w'’-]*", text)
    if not 1 <= len(words) <= 10:
        return False
    major = [w for w in words if len(w) > 3]
    return bool(major) and sum(w[0].isupper() for w in major) / len(major) >= 0.75


def ocr_match(quote: str, text: str, min_ratio: float = 0.9) -> bool:
    """Does normalised `quote` appear in OCR'd `text`, allowing for misread letters
    ('hawe' for 'have')? Both arguments are already lower-cased and space-normalised."""
    import difflib
    q, words = quote.split(), text.split()
    n = len(q)
    if n < 4 or len(words) < n:
        return False
    for i in range(len(words) - n + 1):
        win = " ".join(words[i:i + n])
        m = difflib.SequenceMatcher(None, quote, win, autojunk=False)
        if m.real_quick_ratio() >= min_ratio and m.quick_ratio() >= min_ratio \
                and m.ratio() >= min_ratio:
            return True
    return False


def _needs_ocr(page) -> bool:
    if len(page.get_text().strip()) >= OCR_MIN_TEXT:
        return False
    area = abs(page.rect)
    cover = 0.0
    for img in page.get_images(full=True):
        try:
            for r in page.get_image_rects(img[0]):
                cover += abs(r & page.rect)
        except Exception:
            continue
    return area > 0 and cover / area > 0.3


def _ocr_pages(doc, pages: list[int], lang: str, progress=None) -> dict[int, tuple]:
    """OCR the given 0-based pages in parallel; {pno: (paragraphs, confidence)}."""
    import pymupdf
    done: dict[int, tuple] = {}
    workers = max(1, min(8, (os.cpu_count() or 2) // 2))

    dpis: dict[int, int] = {}

    def render(i: int) -> bytes:
        dpis[i] = _scan_dpi(doc[i])
        pix = doc[i].get_pixmap(dpi=dpis[i], colorspace=pymupdf.csGRAY)
        return pix.tobytes("png")

    errors: list[str] = []
    with ThreadPoolExecutor(workers) as ex:
        # render here (MuPDF isn't thread-safe), OCR in the pool; keep a small window of
        # rendered pages in flight so a 500-page scan doesn't sit in memory at once
        futs: dict = {}
        queue = list(pages)
        n = 0
        while queue or futs:
            while queue and len(futs) < workers * 2:
                i = queue.pop(0)
                png = render(i)
                futs[i] = ex.submit(_ocr_page, png, lang, dpis[i])
            i = min(futs)
            try:
                done[i] = futs.pop(i).result()
            except Exception as e:                      # one bad page shouldn't sink the book
                done[i] = ([], 0.0)
                errors.append(f"page {i + 1}: {e}")
            n += 1
            if progress:
                progress(f"reading scanned pages (OCR {n}/{len(pages)})",
                         0.1 + 0.8 * n / len(pages))
    if errors:
        done["errors"] = errors
    if dpis:
        done["dpi"] = max(set(dpis.values()), key=list(dpis.values()).count)
    return done


def _pdf(path: Path, pkg: Package, language: str | None = None, progress=None) -> None:
    import pymupdf
    doc = pymupdf.open(path)
    info = doc.metadata or {}
    pkg.title = _good_title(info.get("title"), path.stem.replace("_", " "))
    pkg.meta.update({k: v for k, v in {"author": info.get("author"), "pages": doc.page_count,
                                       "created": info.get("creationDate")}.items() if v})
    toc = {p: (t, lvl) for lvl, t, p in doc.get_toc(simple=True)}  # page -> heading
    scanned = [p.number for p in doc if _needs_ocr(p)]
    ocr: dict = {}
    if scanned:
        lang = _ocr_lang(language, pkg)
        if not lang:
            pkg.warnings.append(f"{len(scanned)} of {doc.page_count} pages are scans and OCR "
                                "isn't installed (apt install tesseract-ocr)")
        else:
            if len(scanned) > OCR_MAX_PAGES:
                pkg.warnings.append(f"Only the first {OCR_MAX_PAGES} of {len(scanned)} scanned "
                                    "pages were read")
                scanned = scanned[:OCR_MAX_PAGES]
            ocr = _ocr_pages(doc, scanned, lang, progress)
            pkg.warnings += [f"OCR failed on {e}" for e in ocr.pop("errors", [])]
            dpi = ocr.pop("dpi", OCR_DPI)
            # almost no words: a full-page picture, not a page of text; keep the picture
            for i in [i for i, (ps, _) in ocr.items()
                      if sum(len(p["text"].split()) for p in ps) < OCR_MIN_WORDS]:
                del ocr[i]
        if ocr:
            confs = [c for _, c in ocr.values() if c]
            low = [i + 1 for i, (_, c) in sorted(ocr.items()) if c and c < OCR_LOW_CONF]
            pkg.meta["ocr"] = {"pages": len(ocr), "language": lang, "dpi": dpi,
                               "confidence": round(sum(confs) / len(confs), 1) if confs else 0}
            if low:
                pkg.warnings.append(f"OCR is shaky on {len(low)} page(s) ({_pages(low)}); "
                                    "check quotes from those pages against the scan")
            if len(ocr) == doc.page_count:
                pkg.warnings.append(f"Scanned PDF: all {len(ocr)} pages read with OCR "
                                    f"(mean confidence {pkg.meta['ocr']['confidence']}%)")
            else:
                pkg.warnings.append(f"{len(ocr)} of {doc.page_count} pages were scans, read "
                                    "with OCR")
    ocr_sz = sorted(p["size"] for ps, _ in ocr.values() for p in ps for _ in range(p["lines"]))
    ocr_body = ocr_sz[len(ocr_sz) // 2] if ocr_sz else 0
    sizes: list[float] = []
    for page in doc:
        if page.number in ocr:
            continue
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
        if page.number in ocr:
            blocks = [{"text": _clean(p["text"]),
                       "big": p["lines"] <= 2 and (bool(ocr_body) and p["size"] >= ocr_body * 1.25
                                                   or _looks_like_heading(p["text"]))}
                      for p in ocr[page.number][0]]
            words = [b for b in blocks if not re.fullmatch(r"[\d\s.·…]*", b["text"])]
            if any(re.fullmatch(r"(table of )?contents", b["text"], flags=re.I) for b in words) \
                    or sum(b["big"] for b in words) > max(3, len(words) / 2):
                for b in blocks:                       # contents page or list, not headings
                    b["big"] = False
            ref = {"page": pno, "ocr": True}
        else:
            blocks = []
            for b in page.get_text("dict")["blocks"]:
                if b.get("type") != 0:
                    continue
                spans = [s for l in b["lines"] for s in l["spans"] if s["text"].strip()]
                blocks.append({"text": _clean("\n".join("".join(s["text"] for s in l["spans"])
                                                        for l in b["lines"])),
                               "big": bool(spans) and max(s["size"] for s in spans) >= body * 1.25})
            ref = {"page": pno}
        for b in blocks:
            text = b["text"]
            if not text or re.fullmatch(r"\d{1,4}|[-–—]?\s*\d{1,4}\s*[-–—]?|page \d+", text,
                                        flags=re.I):  # page numbers
                continue
            label = re.fullmatch(r"(chapter|part|section|book)[.:]?\s+([\w.]+?)[.:]?", text,
                                 flags=re.I)
            big = (b["big"] or bool(label)) and len(text) < 120 \
                and not text.endswith((".", ",", ";"))
            if label:
                text = f"{label.group(1).title()} {label.group(2)}"
            last = pkg.sections[-1] if pkg.sections else None
            if big and not toc and not paras and last and last["heading"] and not last["text"] \
                    and last["ref"].get("page") == pno:
                # "Chapter 1" + "Speed Is a System" -> one heading; or a heading wrapped
                # onto a second line
                sep = ": " if re.fullmatch(r"(Chapter|Part|Section|Book) [\w.]+",
                                           last["heading"]) else " "
                last["heading"] += sep + text
            elif big and not toc:
                if paras:
                    pkg.add("\n\n".join(paras), dict(ref))
                    paras = []
                pkg.add("", dict(ref), heading=text, level=1)
            else:
                paras.append(text)
        if paras:
            pkg.add("\n\n".join(paras), dict(ref))
        elif not page.get_images():
            empty_pages += 1
        if page.number in ocr:
            continue                                   # the only picture is the scan itself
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
        pkg.warnings.append(f"{empty_pages} of {doc.page_count} pages have no readable text")


def _pages(nums: list[int]) -> str:
    """[1,2,3,7] -> '1-3, 7'"""
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ", ".join(out[:8]) + (" …" if len(out) > 8 else "")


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

    def styled(p) -> bool:
        return p.style is not None and bool(re.match(r"(heading|title)", (p.style.name or "").lower()))

    # Plain documents (no heading styles, common in Google Docs): a short line that is all
    # bold, or numbered like "3. Apostles are called", counts as a heading.
    plain = not any(styled(p) for p in d.paragraphs)

    def plain_heading(p, text: str) -> bool:
        if len(text) > 100 or len(text.split()) > 14 or text.endswith((".", ",", ";", ":", "?", "!")) \
                or text.startswith(("“", '"', "•", "-")):
            return False
        if re.search(r"(\b(and|or|but|the|a|an|of|to|in|with|for)|[,…])$", text, flags=re.I) \
                or not text[0].isupper() and not text[0].isdigit() or re.search(r"\d:\d", text) \
                or not re.search(r"[A-Za-z]{3}", text):
            return False                       # a cut-off sentence or a verse reference
        runs = [r for r in p.runs if r.text.strip()]
        return (bool(runs) and all(r.bold for r in runs) and len(text.split()) <= 12) \
            or (bool(re.match(r"\d{1,2}[.)]\s+[A-Z]", text)) and len(text.split()) <= 9)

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
        if not m and plain and plain_heading(p, text):
            m = re.match(r"(heading)\s*(\d*)", "heading 1")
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


# ---------------------------------------------------------------- Google Docs / Drive

RCLONE = shutil.which("rclone") or str(Path.home() / ".local/bin/rclone")
GDRIVE_REMOTE = os.environ.get("JARVIS_GDRIVE_REMOTE", "gdrive:")
GOOGLE_MAX_BYTES = 2 * 1024 ** 3
_GOOGLE_ID = r"([A-Za-z0-9_-]{20,})"


def _google_link(url: str) -> tuple[str, str] | None:
    """('document'|'presentation'|'spreadsheets'|'file'|'published'|'folder', id) for a Google
    Docs / Slides / Sheets / Drive link, else None."""
    u = urlparse(url)
    host = (u.hostname or "").lower()
    if host not in {"docs.google.com", "drive.google.com", "drive.usercontent.google.com"}:
        return None
    m = re.search(r"/(document|presentation|spreadsheets)/(?:u/\d+/)?d/(e/)?" + _GOOGLE_ID, u.path)
    if m:
        return ("published" if m.group(2) else m.group(1)), m.group(3)
    m = re.search(r"/file/(?:u/\d+/)?d/" + _GOOGLE_ID, u.path)
    if m:
        return "file", m.group(1)
    m = re.search(r"/folders/" + _GOOGLE_ID, u.path)
    if m:
        return "folder", m.group(1)
    q = parse_qs(u.query).get("id")
    if q and re.fullmatch(_GOOGLE_ID, q[0]):
        return "file", q[0]
    return None


def _is_google(url: str) -> bool:
    return _google_link(url) is not None


def _fetch_rclone(fid: str, dest: Path) -> Path | None:
    """Copy a Drive file the operator can open (own or shared) by ID; Google formats are
    exported (Docs as .docx, Slides as .pdf). None if rclone can't reach it."""
    if not Path(RCLONE).exists() and not shutil.which(RCLONE):
        return None
    try:
        r = subprocess.run([RCLONE, "backend", "copyid", GDRIVE_REMOTE, fid, f"{dest}/",
                            "--drive-export-formats", "docx,pdf", "--max-size", str(GOOGLE_MAX_BYTES)],
                           capture_output=True, text=True, timeout=1800)
    except (OSError, subprocess.SubprocessError):
        return None
    files = [f for f in dest.iterdir() if f.is_file()]
    if r.returncode or not files:
        return None
    return files[0]


def _fetch_public(kind: str, fid: str, dest: Path) -> Path | None:
    """Download a file shared as 'Anyone with the link'. None if Google wants a sign-in."""
    import httpx
    url = {"document": f"https://docs.google.com/document/d/{fid}/export?format=docx",
           "presentation": f"https://docs.google.com/presentation/d/{fid}/export/pdf"}.get(
        kind, f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t")
    try:
        with httpx.stream("GET", url, timeout=120, follow_redirects=True,
                          headers={"User-Agent": UA}) as r:
            ctype = r.headers.get("content-type", "")
            if r.status_code != 200 or "text/html" in ctype or "accounts.google.com" in str(r.url):
                return None
            cd = r.headers.get("content-disposition", "")
            m = re.search(r"filename\*=UTF-8''([^;]+)", cd) or re.search(r'filename="([^"]+)"', cd)
            from urllib.parse import unquote
            name = unquote(m.group(1)) if m else fid + (".docx" if kind == "document" else ".pdf")
            out = dest / (Path(name).name or "download")
            size = 0
            with out.open("wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    size += len(chunk)
                    if size > GOOGLE_MAX_BYTES:
                        raise ValueError("That Google Drive file is over 2 GB")
                    f.write(chunk)
    except httpx.HTTPError:
        return None
    return out


def google_problem(url: str) -> str | None:
    """Why a Google link can't be imported (checked before queueing), or None."""
    g = _google_link(url)
    if g and g[0] == "folder":
        return "That's a Drive folder: link one Doc or file inside it"
    if g and g[0] == "spreadsheets":
        return "Google Sheets aren't book material; link a Doc, Slides or a file"
    return None


def _google(url: str, pkg: Package, language: str | None = None, progress=None) -> None:
    if problem := google_problem(url):
        raise ValueError(problem)
    kind, fid = _google_link(url)
    if kind == "published":
        pkg.kind = "webpage"                  # "Publish to web" page: plain HTML
        _web(url, pkg)
        return
    tmp = Path(tempfile.mkdtemp(prefix="jarvis-gdoc-"))
    try:
        if progress:
            progress("fetching from Google Drive", 0.05)
        f, via = _fetch_rclone(fid, tmp), "your Google Drive"
        if f is None:
            f, via = _fetch_public(kind, fid, tmp), "public link"
        if f is None:
            raise PermissionError(
                "Can't open that Google file: it isn't in your Google Drive or shared with your "
                "Google account, and it isn't shared as 'Anyone with the link'.")
        ext = f.suffix.lower()
        pkg.kind = {"document": "google-doc", "presentation": "google-slides"}.get(kind, "google-drive")
        pkg.meta.update({"url": url, "drive_id": fid, "fetched_via": via, "file": f.name,
                         "sha256": hashlib.sha256(f.read_bytes()).hexdigest()})
        if ext == ".docx":
            _docx(f, pkg)
        elif ext == ".pdf":
            _pdf(f, pkg, language, progress)
        elif ext in MEDIA_EXT:
            _media(f, pkg, language)
        elif ext in {".xlsx", ".xls", ".csv", ".ods"}:
            raise ValueError("That's a spreadsheet; link a Doc, Slides or a file")
        else:
            raise ValueError(f"Can't import {ext or 'that kind of'} files from Drive yet "
                             "(Docs, Slides, PDF, DOCX, audio/video)")
        if not pkg.title or pkg.title == f.stem.replace("_", " "):
            pkg.title = f.stem              # the Drive file name
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- entry point

def ingest(source: str, title: str | None = None, language: str | None = None,
           progress=None) -> Path:
    """Import one source; returns the package folder."""
    source = source.strip()
    if re.match(r"https?://", source):
        if _is_google(source):
            pkg = Package("google", source)
            _google(source, pkg, language, progress)
        elif _is_youtube(source):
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
            _pdf(path, pkg, language, progress)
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
