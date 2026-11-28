"""Promo kit for a finished book cover: a 3D paperback mockup, social posts and a short teaser video.

Everything is made on this computer with ImageMagick (mockup), Inkscape (posts with real text)
and ffmpeg (teaser). Files go to <book folder>/promo/, or ~/Music/Jarvis/promo/<name>/ for a
plain picture.
"""

import html
import re
import subprocess
import tempfile
import textwrap
from pathlib import Path

from ..config import out_dir, safe_name
from ..design import FONTS, INKSCAPE, _run
from ..images import image_size, resolve_image

POSTS = {"square": (1080, 1080), "story": (1080, 1920), "wide": (1920, 1080)}
AUDIO_ROOTS = [Path.home() / "Music", Path.home() / "ods/data/hermes/uploads"]
AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus"}


def _magick(args: list[str]) -> None:
    _run(["magick", *args], timeout=180)


def mockup(cover: Path, dest: Path, height: int = 1600, spine_color: str | None = None) -> Path:
    """A paperback standing slightly turned: spine on the left, the front in light perspective,
    page edges, a soft gloss and a drop shadow, on a transparent background."""
    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        w = round(height * 0.625)
        sw = max(40, round(height * 0.06))       # spine width before perspective
        tilt = round(height * 0.03)
        _magick([str(cover), "-resize", f"{w}x{height}^", "-gravity", "center", "-extent", f"{w}x{height}",
                 "+repage", str(t / "front.png")])
        # front: right edge a little shorter (turned away), plus a diagonal gloss
        _magick([str(t / "front.png"), "-alpha", "set", "-virtual-pixel", "transparent", "-distort", "Perspective",
                 f"0,0 0,0  {w},0 {w},{tilt}  {w},{height} {w},{height - tilt}  0,{height} 0,{height}",
                 "(", "-size", f"{w}x{height}", "gradient:rgba(255,255,255,0.20)-rgba(255,255,255,0)",
                 "-rotate", "0", ")", "-compose", "screen", "-composite", str(t / "front3d.png")])
        # spine: a plain band in the book's colour (or the cover's average edge colour), shaded
        ssw = round(sw * 0.6)
        fill = (["-size", f"{ssw}x{height}", f"xc:{spine_color}"] if spine_color else
                [str(t / "front.png"), "-crop", f"{sw}x{height}+0+0", "+repage", "-scale", "1x1!",
                 "-scale", f"{ssw}x{height}!"])
        _magick([*fill, "(", "-size", f"{height}x{ssw}", "gradient:gray(35%)-gray(75%)", "-rotate", "90", ")",
                 "-compose", "multiply", "-composite", "-alpha", "set", "-virtual-pixel", "transparent",
                 "-distort", "Perspective",
                 f"0,0 0,{tilt}  {ssw},0 {ssw},0  {ssw},{height} {ssw},{height}  0,{height} 0,{height - tilt}",
                 str(t / "spine.png")])
        # a thin page-edge highlight where spine meets front
        _magick(["-size", f"3x{height}", "xc:rgba(255,255,255,0.35)", str(t / "edge.png")])
        _magick([str(t / "spine.png"), str(t / "edge.png"), str(t / "front3d.png"), "-background", "none",
                 "+append", str(t / "book.png")])
        pad = round(height * 0.08)
        _magick([str(t / "book.png"), "-bordercolor", "none", "-border", str(pad),
                 "(", "+clone", "-background", "black", "-shadow", f"55x{round(height * 0.018)}+{round(height * 0.02)}+{round(height * 0.025)}", ")",
                 "+swap", "-background", "none", "-layers", "merge", "+repage", "-trim", "+repage", str(dest)])
    return dest


def _wrap(text: str, size: int, width_px: int) -> list[str]:
    per_line = max(8, int(width_px / (size * 0.52)))
    return textwrap.wrap(text, per_line)[:4]


def _post(kind: str, bg: Path, mock: Path, tagline: str, cta: str, colors: list, dest: Path) -> Path:
    W, H = POSTS[kind]
    mw, mh = image_size(mock)
    accent = colors[1] if len(colors) > 1 else "#f2aa4c"
    ink = colors[2] if len(colors) > 2 else "#ffffff"
    esc = lambda s: html.escape(s, quote=True)
    if kind == "wide":
        box = (round(W * 0.05), round(H * 0.06), round(W * 0.45), round(H * 0.88))     # mockup area x, y, w, h
        tx, ty, tw, anchor = round(W * 0.55), round(H * 0.34), round(W * 0.40), "start"
    elif kind == "story":
        box = (round(W * 0.08), round(H * 0.20), round(W * 0.84), round(H * 0.58))
        tx, ty, tw, anchor = W // 2, round(H * 0.08), round(W * 0.84), "middle"
    else:
        box = (round(W * 0.06), round(H * 0.03), round(W * 0.88), round(H * 0.70))
        tx, ty, tw, anchor = W // 2, round(H * 0.81), round(W * 0.88), "middle"
    scale = min(box[2] / mw, box[3] / mh)
    iw, ih = mw * scale, mh * scale
    ix, iy = box[0] + (box[2] - iw) / 2, box[1] + (box[3] - ih) / 2
    ts = {"wide": 62, "story": 64, "square": 50}[kind]
    lines = _wrap(tagline, ts, tw) if tagline else []
    if kind == "square" and len(lines) > 2:
        ts, lines = 40, _wrap(tagline, 40, tw)[:3]
    cs = round(ts * (0.72 if kind == "story" else 0.55))
    texts, y = [], ty
    for ln in lines:
        texts.append(f'<text x="{tx}" y="{y}" text-anchor="{anchor}" font-family="{FONTS["serif"]}" font-size="{ts}" '
                     f'font-weight="700" fill="{ink}" filter="url(#sh)">{esc(ln)}</text>')
        y += round(ts * 1.2)
    if cta:
        cy = round(H * 0.93) if kind == "story" else y + round(cs * 1.1)
        texts.append(f'<text x="{tx}" y="{cy}" text-anchor="{anchor}" font-family="{FONTS["sans"]}" font-size="{cs}" '
                     f'font-weight="600" letter-spacing="{cs * 0.1:.1f}" fill="{accent}" filter="url(#sh)">'
                     f'{esc(cta.upper())}</text>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{W}" '
           f'height="{H}" viewBox="0 0 {W} {H}"><defs><filter id="sh" x="-10%" y="-40%" width="120%" height="180%">'
           f'<feGaussianBlur in="SourceAlpha" stdDeviation="5"/><feOffset dy="3"/><feComponentTransfer>'
           f'<feFuncA type="linear" slope="0.85"/></feComponentTransfer><feMerge><feMergeNode/>'
           f'<feMergeNode in="SourceGraphic"/></feMerge></filter></defs>'
           f'<image xlink:href="file://{esc(str(bg))}" x="0" y="0" width="{W}" height="{H}" preserveAspectRatio="xMidYMid slice"/>'
           f'<image xlink:href="file://{esc(str(mock))}" x="{ix:.0f}" y="{iy:.0f}" width="{iw:.0f}" height="{ih:.0f}"/>'
           f'{"".join(texts)}</svg>')
    src = dest.with_suffix(".svg")
    src.write_text(svg)
    _run([INKSCAPE, str(src), "--export-type=png", f"--export-filename={dest}", f"--export-width={W}"])
    return dest


def _background(cover: Path, W: int, H: int, dest: Path) -> Path:
    _magick([str(cover), "-resize", f"{W // 4}x{H // 4}^", "-gravity", "center", "-extent", f"{W // 4}x{H // 4}",
             "-blur", "0x14", "-resize", f"{W}x{H}!", "-modulate", "45,85", "-attenuate", "0.4", "+noise", "Gaussian", str(dest)])
    return dest


def _audio(path: str) -> Path:
    p = str(path or "").strip()
    if p.startswith("/opt/data/uploads/"):
        p = str(Path.home() / "ods/data/hermes/uploads" / p[len("/opt/data/uploads/"):])
    full = Path(p).expanduser().resolve()
    if not any(full.is_relative_to(r.resolve()) for r in AUDIO_ROOTS):
        raise ValueError("music: use a track under ~/Music (e.g. ~/Music/Jarvis/...) or a dashboard upload.")
    if not full.is_file() or full.suffix.lower() not in AUDIO_EXT:
        raise ValueError(f"No audio file at {full}")
    return full


def teaser(still: Path, dest: Path, seconds: float = 12, music: Path | None = None) -> Path:
    """A slow push-in on the story post with fades; music starts at the track's loudest part."""
    seconds = max(5.0, min(30.0, float(seconds)))
    W, H = image_size(still)
    frames = round(seconds * 30)
    vf = (f"scale={W * 2}:{H * 2},zoompan=z='1+0.10*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
          f":d={frames}:s={W}x{H}:fps=30,fade=t=in:st=0:d=0.8,fade=t=out:st={seconds - 1:.2f}:d=1,format=yuv420p")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(still)]   # one frame; zoompan makes all of them
    if music:
        from ..video.common import loudest_window
        start = loudest_window(music, seconds)
        cmd += ["-ss", f"{start:.2f}", "-t", f"{seconds}", "-i", str(music)]
    cmd += ["-vf", vf]
    if music:
        cmd += ["-af", f"afade=t=in:st=0:d=1,afade=t=out:st={seconds - 1.5:.2f}:d=1.5", "-c:a", "aac", "-b:a", "192k",
                "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart", str(dest)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode:
        raise RuntimeError("ffmpeg failed: " + r.stderr[-400:])
    return dest


def make_kit(book: dict | None = None, image: str | None = None, tagline: str | None = None,
             cta: str | None = None, music: str | None = None, teaser_seconds: float = 12,
             make_teaser: bool = True, name: str | None = None) -> tuple[Path, list[Path], list[str]]:
    notes = []
    if book:
        from .project import book_dir
        d = book_dir(book["title"])
        cover = resolve_image(image) if image else d / "kdp" / "ebook cover.jpg"
        if not cover.is_file():
            raise ValueError("No ebook cover yet: run book_build first (or pass image=...).")
        outdir = d / "promo"
        from .layout import book_colors
        colors = list(book_colors(book))   # [background, accent, text], as the printed cover uses them
        if tagline is None:
            m = re.search(r"<b>(.*?)</b>", (book.get("listing") or {}).get("description", ""), re.S)
            tagline = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip() if m else ""
            if not tagline:
                notes.append("No tagline: pass tagline='one gripping line' (or save a listing that opens with a bold hook).")
    else:
        if not image:
            raise ValueError("Give a book title or an image.")
        cover = resolve_image(image)
        outdir = out_dir("promo", safe_name(name or cover.stem))
        colors = []
    outdir.mkdir(parents=True, exist_ok=True)
    tagline = re.sub(r"\s+", " ", tagline or "").strip()[:160]
    cta = (cta if cta is not None else "Out now in paperback and ebook").strip()[:60]
    made = []
    mock = mockup(cover, outdir / "mockup.png", spine_color=colors[0] if colors else None)
    made.append(mock)
    with tempfile.TemporaryDirectory() as td:
        for kind, (W, H) in POSTS.items():
            bg = _background(cover, W, H, Path(td) / f"bg-{kind}.png")
            # keep the background next to the .svg so the source stays editable
            keep = outdir / f"bg-{kind}.jpg"
            _magick([str(bg), "-quality", "88", str(keep)])
            made.append(_post(kind, keep, mock, tagline, cta, colors, outdir / f"post-{kind}.png"))
    if make_teaser:
        track = _audio(music) if music else None
        if not track:
            notes.append("Teaser has no sound: pass music='~/Music/Jarvis/<track>' to add one of your songs.")
        made.append(teaser(outdir / "post-story.png", outdir / "teaser.mp4", teaser_seconds, track))
    return outdir, made, notes
