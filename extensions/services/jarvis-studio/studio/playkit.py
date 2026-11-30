"""Production kits for plays: everything a church, school or theatre group needs to stage one.

Jarvis writes the parts (cast breakdown, audition sides, rehearsal schedule, director's notes,
songs & lyrics, teacher pack or study guide); this module saves them, prints the script and
every part to PDF (plus a watermarked perusal copy), adds the poster, songs and trailer, zips the
kit and copies it to the operator's Drive: Plays/<Title>/Production Kit/. Nothing is sold or
posted from here.
"""

import html
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from . import plays
from .books.layout import print_pdf

PARTS = {
    "cast_breakdown": "Cast Breakdown",
    "audition_sides": "Audition Sides",
    "rehearsal_schedule": "Rehearsal Schedule",
    "director_notes": "Director's Notes",
    "songs": "Songs and Lyrics",
    "teacher_pack": "Teacher Pack",
    "study_guide": "Study Guide",
}
REQUIRED = ["cast_breakdown", "audition_sides", "rehearsal_schedule", "director_notes"]
MEDIA_EXT = {".mp3", ".wav", ".flac", ".m4a", ".mp4", ".png", ".jpg", ".jpeg"}
MEDIA_ROOTS = [Path.home() / "Music/Jarvis", Path.home() / "Videos/Jarvis", Path.home() / "Documents/Jarvis",
               Path.home() / "ods/data/hermes/uploads"]

CSS = """
@page { size: Letter; margin: 0.9in 1in; }
body { font-family: 'Courier Prime', 'Courier New', monospace; font-size: 12pt; line-height: 1.35; color: #111; }
h1 { font-family: 'Noto Serif Display', Georgia, serif; text-align: center; font-size: 30pt; margin: 2.2in 0 0.2in; }
h2 { font-family: 'Noto Serif Display', Georgia, serif; text-align: center; font-size: 16pt; margin-top: 0.4in;
     page-break-before: auto; }
h3 { text-transform: uppercase; font-size: 12pt; margin-top: 0.3in; text-decoration: underline; }
p { margin: 0 0 0.12in; }
p.char { margin: 0.18in 0 0 2.2in; text-transform: uppercase; }
p.dir { margin: 0 0 0.06in 1.6in; font-style: italic; }
p.line { margin: 0 1.2in 0.1in 1.0in; }
p.action { font-style: normal; }
ul { margin: 0 0 0.12in 0.3in; }
.doc h1 { margin-top: 0.4in; font-size: 22pt; }
.doc body, .doc { font-family: 'Inter', Arial, sans-serif; font-size: 11pt; }
.doc p.char, .doc p.dir, .doc p.line { margin: 0 0 0.1in; text-transform: none; font-style: normal; }
.perusal { position: fixed; top: 45%; left: 0; right: 0; text-align: center; transform: rotate(-30deg);
           font: 700 46pt Arial, sans-serif; color: rgba(200, 0, 0, 0.13); z-index: 9; }
.footer { position: fixed; bottom: -0.55in; left: 0; right: 0; text-align: center; font: 9pt Arial, sans-serif; color: #777; }
"""


def kit_dir(title: str) -> Path:
    d = plays.PLAYS_OUT / plays.safe_title(title) / "Production Kit"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _inline(s: str) -> str:
    s = html.escape(s, quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    return re.sub(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<i>\1</i>", s)


def _script_html(md: str, title: str, perusal: bool, doc: bool = False) -> str:
    """Stage-play layout: CAPS names centred-ish, (directions) indented italics, dialogue indented."""
    out, prev_char, in_list = [], False, False
    for raw in md.replace("\r", "").split("\n"):
        s = raw.strip()
        if not s:
            if in_list:
                out.append("</ul>")
                in_list = False
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", s)
        if m:
            if in_list:
                out.append("</ul>")
                in_list = False
            n = len(m.group(1))
            out.append(f"<h{n}>{_inline(m.group(2))}</h{n}>")
            prev_char = False
            continue
        b = re.match(r"^[-*•]\s+(.*)", s)
        if b:
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_inline(b.group(1))}</li>")
            continue
        plain = re.sub(r"[*_]", "", s)
        if not doc and re.fullmatch(r"[A-Z0-9 .'’\-&()]{2,40}", plain) and plain.upper() == plain and not plain.startswith("("):
            out.append(f"<p class='char'>{_inline(plain)}</p>")
            prev_char = True
        elif not doc and plain.startswith("(") and plain.endswith(")"):
            out.append(f"<p class='dir'>{_inline(plain)}</p>")
        elif not doc and prev_char:
            out.append(f"<p class='line'>{_inline(s)}</p>")
            prev_char = s.endswith(")") and s.startswith("(")
        else:
            out.append(f"<p class='action'>{_inline(s)}</p>")
            prev_char = False
    if in_list:
        out.append("</ul>")
    mark = "<div class='perusal'>PERUSAL COPY · NOT FOR PERFORMANCE</div>" if perusal else ""
    foot = f"<div class='footer'>{html.escape(title)} · © Aldra Miller · Performance rights required</div>"
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
            f"<style>{CSS}</style></head><body class='{'doc' if doc else 'script'}'>{mark}{foot}"
            + "\n".join(out) + "</body></html>")


def _script_md(title: str) -> str:
    local = plays.PLAYS_OUT / plays.safe_title(title) / "Full Script.md"
    if local.is_file():
        return local.read_text(encoding="utf-8")
    text = plays._doc_text(f"{title}/Full Script")
    if not text.strip():
        raise ValueError(f"'{title}' has no Full Script yet: write it first (play_context('script', title=...)).")
    return text


def status(title: str) -> str:
    title = plays.safe_title(title)
    d = kit_dir(title)
    have = {k for k in PARTS if (d / f"{PARTS[k]}.md").is_file()}
    script = (plays.PLAYS_OUT / title / "Full Script.md").is_file() or bool(plays._doc_text(f"{title}/Full Script").strip())
    media = sorted(p.name for p in (d / "media").glob("*")) if (d / "media").is_dir() else []
    lines = [f"Production kit for '{title}' ({d}):",
             f"- Full Script: {'yes' if script else 'MISSING (write it first)'}"]
    for k, name in PARTS.items():
        tag = "yes" if k in have else ("MISSING" if k in REQUIRED else "optional")
        lines.append(f"- {k} ({name}): {tag}")
    lines.append(f"- media (poster, songs, trailer): {', '.join(media) or 'none yet'}")
    built = sorted(p.name for p in d.glob("*.pdf")) + sorted(p.name for p in d.glob("*.zip"))
    lines.append(f"- built: {', '.join(built) or 'not built yet'}")
    return "\n".join(lines)


def save_part(title: str, part: str, text: str) -> str:
    title = plays.safe_title(title)
    part = (part or "").strip().lower()
    if part not in PARTS:
        raise ValueError(f"part is one of: {', '.join(PARTS)}")
    text = (text or "").replace("\\n", "\n").strip()
    words = len(re.findall(r"[\w'’-]+", text))
    if words < 120:
        raise ValueError(f"That {part} is only {words} words; write it properly first.")
    if plays._key(title) not in {plays._key(t) for t in plays.existing_titles()}:
        raise ValueError(f"No play '{title}' in Plays.")
    d = kit_dir(title)
    (d / f"{PARTS[part]}.md").write_text(text + "\n", encoding="utf-8")
    return f"Saved {PARTS[part]} ({words} words) for '{title}'.\n" + status(title)


def read_part(title: str, part: str) -> str:
    """The saved text of one kit part, or of the script (part="script")."""
    title = plays.safe_title(title)
    if (part or "").lower() == "script":
        return _script_md(title)
    part = (part or "").strip().lower()
    if part not in PARTS:
        raise ValueError(f"part is script or one of: {', '.join(PARTS)}")
    f = kit_dir(title) / f"{PARTS[part]}.md"
    if not f.is_file():
        raise ValueError(f"No {part} saved yet for '{title}'.")
    return f.read_text(encoding="utf-8")


def _media(path: str) -> Path:
    p = str(path or "").strip()
    if p.startswith("/opt/data/uploads/"):
        p = str(Path.home() / "ods/data/hermes/uploads" / p[len("/opt/data/uploads/"):])
    full = Path(p).expanduser().resolve()
    if not any(full.is_relative_to(r.resolve()) for r in MEDIA_ROOTS) or not full.is_file():
        raise ValueError(f"No file at {full} (use files under ~/Music/Jarvis, ~/Videos/Jarvis or ~/Documents/Jarvis).")
    if full.suffix.lower() not in MEDIA_EXT:
        raise ValueError(f"{full.name}: media is a poster (png/jpg), a song (mp3/wav/flac/m4a) or a trailer (mp4).")
    return full


def add_media(title: str, files: list[str]) -> list[str]:
    d = kit_dir(title) / "media"
    d.mkdir(exist_ok=True)
    added = []
    for f in files or []:
        src = _media(f)
        if src.suffix.lower() in (".wav", ".flac"):   # smaller for the kit and for Drive
            dest = d / (src.stem + ".mp3")
            r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-b:a", "256k", str(dest)],
                               capture_output=True, text=True, timeout=300)
            if r.returncode:
                raise RuntimeError("ffmpeg: " + r.stderr[-300:])
        else:
            dest = d / src.name
            shutil.copy2(src, dest)
        added.append(dest.name)
    return added


def build(title: str, media: list[str] | None = None, upload: bool = True) -> str:
    title = plays.safe_title(title)
    d = kit_dir(title)
    missing = [k for k in REQUIRED if not (d / f"{PARTS[k]}.md").is_file()]
    if missing:
        raise ValueError(f"Write these parts first (play_kit action='save'): {', '.join(missing)}")
    added = add_media(title, media or [])
    work = d / ".work"
    script = _script_md(title)
    made = [print_pdf(_script_html(script, title, perusal=False), d / f"{title} - Script.pdf", work),
            print_pdf(_script_html(script, title, perusal=True), d / f"{title} - Perusal Script.pdf", work)]
    for k, name in PARTS.items():
        src = d / f"{name}.md"
        if src.is_file():
            body = f"# {title}\n## {name}\n\n" + src.read_text(encoding="utf-8")
            made.append(print_pdf(_script_html(body, title, perusal=False, doc=(k != "audition_sides")),
                                  d / f"{title} - {name}.pdf", work))
    shutil.rmtree(work, ignore_errors=True)
    # the sellable kit: everything except the free perusal copy
    zpath = d / f"{title} - Production Kit.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(d.glob("*.pdf")):
            if "Perusal" not in p.name:
                z.write(p, p.name)
        for p in sorted((d / "media").glob("*")) if (d / "media").is_dir() else []:
            z.write(p, f"media/{p.name}")
    lines = [f"Built the production kit for '{title}' in {d}:"]
    lines += [f"- {p.name} ({p.stat().st_size / 1e6:.1f} MB)" for p in made + [zpath]]
    if added:
        lines.append("- media added: " + ", ".join(added))
    if upload:
        dest = f"{plays.ROOT}/{title}/Production Kit"
        plays._rc(["copy", str(d), dest, "--exclude", "*.md", "--exclude", ".work/**"], timeout=900)
        lines.append(f"Copied to Google Drive: Plays/{title}/Production Kit/")
    lines.append("Preview the PDFs (studio_convert_file to png, or open them) before telling the operator it's ready. "
                 "Selling or posting is the operator's call.")
    return "\n".join(lines)
