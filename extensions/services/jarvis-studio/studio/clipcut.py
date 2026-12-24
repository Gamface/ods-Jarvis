"""Cut the marketing pack's clips into ready-to-post short videos.

For each clip in <import>/outputs/marketing-pack/draft.json:
  1. get the footage: the imported recording itself, or just that stretch of a YouTube video
     (yt-dlp download_ranges, a few seconds of padding)
  2. transcribe the padded stretch with Whisper and snap start/end to sentence boundaries,
     so a clip never starts or stops mid-sentence
  3. render each aspect (9:16 default): video fitted over a blurred fill (audio-only sources get
     a waveform), word-by-word captions, the hook as a headline at the top, -14 LUFS audio
Output: outputs/marketing-pack/clips/NN-title-9x16.mp4 (+ .srt).
"""

from __future__ import annotations

import datetime
import json
import re
import shutil
import tempfile
from pathlib import Path

from . import jobqueue
from .audio import run
from .config import safe_name
from .video import caption_styles as cstyles
from .video import captions as cap
from .video.common import FPS, VIDEO_EXT, probe, render, size_of, ass_path

PAD = 4.0          # seconds fetched/transcribed either side of a clip
SNAP = 3.0         # how far a boundary may move to land on a sentence edge
MAX_CLIP = 90.0
CAPTION_STYLES = ("highlight", "pop", "box", "subtle", "none")


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _words(segments: list[dict]) -> list[tuple[float, float, str]]:
    """Whisper (whisper.cpp) sub-word tokens -> whole words; a leading space starts a new word."""
    out: list[list] = []
    skipping = False  # inside "(Laughter)" / "[music]" annotations, which come as several tokens
    for s in segments:
        toks = s.get("words") or [{"start": s["start"], "end": s["end"], "word": " " + s["text"].strip()}]
        for t in toks:
            w = t.get("word", "")
            if w.strip().startswith(("(", "[")):
                skipping = True
            if skipping:
                if any(c in w for c in ")]"):
                    skipping = False
                continue
            if not w.strip():
                continue
            if out and not w.startswith(" "):
                out[-1][1], out[-1][2] = t["end"], out[-1][2] + w
            else:
                out.append([t["start"], t["end"], w.strip()])
    return [(a, b, t) for a, b, t in out if t]


def _snap(words, a: float, z: float) -> tuple[float, float]:
    """Move a/z (seconds in the padded file) to nearby sentence starts/ends."""
    if not words:
        return a, z
    starts = [words[0][0]] + [w[0] for p, w in zip(words, words[1:]) if p[2].endswith((".", "?", "!"))]
    ends = [w[1] for w in words if w[2].endswith((".", "?", "!"))] + [words[-1][1]]
    sa = min(starts, key=lambda t: abs(t - a))
    sz = min(ends, key=lambda t: abs(t - z))
    na = sa if abs(sa - a) <= SNAP else a
    nz = sz if abs(sz - z) <= SNAP and sz > na + 5 else z
    return max(0.0, na - 0.05), nz + 0.35


def _youtube_range(url: str, a: float, z: float, dest: Path, cache: Path) -> tuple[Path, float]:
    """(file, the source time it starts at). Fetches just the range, retrying; if YouTube keeps
    refusing ranges, downloads the whole video once (cached) and cuts from that."""
    import time
    if cache.exists():
        return cache, 0.0
    last = None
    for attempt in range(3):
        try:
            for f in dest.parent.glob(dest.stem + ".*"):
                f.unlink()
            return _youtube_range_once(url, a, z, dest), a
        except Exception as e:  # googlevideo hiccups (ffmpeg exit 8, 403) are usually transient
            last = e
            time.sleep(4 * (attempt + 1))
    import yt_dlp
    cache.parent.mkdir(parents=True, exist_ok=True)
    opts = {"quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
            "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080]/b",
            "merge_output_format": "mp4", "outtmpl": str(cache.with_suffix(".%(ext)s"))}
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            y.download([url])
    except Exception as e:
        raise RuntimeError(f"YouTube wouldn't give the video ({str(last)[:120]}; full download: {str(e)[:120]})")
    if not cache.exists():
        got = [g for g in cache.parent.glob(cache.stem + ".*") if g.suffix in (".mp4", ".mkv", ".webm")]
        if not got:
            raise RuntimeError("YouTube download gave no video")
        got[0].replace(cache)
    return cache, 0.0


def _youtube_range_once(url: str, a: float, z: float, dest: Path) -> Path:
    import yt_dlp
    from yt_dlp.utils import download_range_func
    opts = {"quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
            "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080]/b",
            "merge_output_format": "mp4", "outtmpl": str(dest.with_suffix(".%(ext)s")),
            "download_ranges": download_range_func(None, [(max(0.0, a), z)]),
            "force_keyframes_at_cuts": True}
    with yt_dlp.YoutubeDL(opts) as y:
        y.download([url])
    got = sorted(dest.parent.glob(dest.stem + ".*"), key=lambda p: p.stat().st_size, reverse=True)
    got = [g for g in got if g.suffix in (".mp4", ".mkv", ".webm")]
    if not got:
        raise RuntimeError("YouTube download gave no video")
    if got[0] != dest:
        got[0].replace(dest)
    return dest


def _hook_ass(ass: Path | None, hook: str, size: tuple[int, int], dur: float) -> Path | None:
    """Add the hook as a boxed headline at the top for the whole clip."""
    if not hook:
        return ass
    w, h = size
    base = min(w, h)
    fs = base * (0.066 if h > w else 0.052)
    style = (f"Style: Hook,{cstyles.FONT},{fs:.0f},&H00FFFFFF,&H00FFFFFF,&HC0141414,&HC0141414,-1,0,0,0,"
             f"100,100,0,0,3,{base * 0.02:.1f},0,8,90,90,{h * (0.09 if h > w else 0.06):.0f},1")
    text = cstyles._esc(hook)
    line = f"Dialogue: 1,{cstyles._ts(0)},{cstyles._ts(dur)},Hook,,0,0,0,,{{\\fad(250,0)}}{text}"
    if ass is None:
        ass = Path(tempfile.mkdtemp(prefix="jarvis-hook-")) / "hook.ass"
        body = ("[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
                f"PlayResX: {w}\nPlayResY: {h}\n\n[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
                "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
                "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n" + style +
                "\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    else:
        body = re.sub(r"(Style: Main[^\n]*\n)", lambda m: m.group(1) + style + "\n", ass.read_text(), count=1)
    ass.write_text(body.rstrip("\n") + "\n" + line + "\n", encoding="utf-8")
    return ass


def _render_one(src: Path, start: float, dur: float, words, aspect: str, captions: str, hook: str,
                dest: Path, has_video: bool, accent: str) -> Path:
    w, h = size_of(aspect)
    work = dest.parent / ".work"
    work.mkdir(exist_ok=True)
    inputs = ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(src)]
    if has_video:
        graph = ["[0:v]split[a][b]",
                 f"[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},gblur=sigma=30,eq=brightness=-0.25[bg]",
                 f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease[fg]",
                 f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={FPS}[v0]"]
    else:  # audiogram: waveform on a plain background
        col = accent.lstrip("#")
        inputs += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", f"color=c=0x17212B:s={w}x{h}:r={FPS}"]
        graph = [f"[0:a]asplit[aw][ap]",
                 f"[aw]showwaves=s={w - 160}x{h // 4}:mode=cline:colors=0x{col}:scale=sqrt:draw=full:rate={FPS},format=rgba[wv]",
                 f"[1:v][wv]overlay=80:(H-h)/2,setsar=1[v0]"]
    v = "v0"
    # only words that begin inside the clip (no tail of the sentence before it)
    rel = [(max(0.0, a - start), b - start, t) for a, b, t in words if a >= start - 0.02 and a < start + dur - 0.1]
    ass = None
    if captions != "none" and rel:
        ass = cstyles.write(rel, work / (dest.stem + ".ass"), (w, h), captions)
        cap.write_srt([(a, b, t) for a, b, t in cap.cues_from_whisper(
            [{"start": a, "end": b, "text": " " + t, "words": [{"start": a, "end": b, "word": " " + t}]} for a, b, t in rel])],
            dest.with_suffix(".srt"))
    ass = _hook_ass(ass, hook, (w, h), dur)
    if ass:
        graph.append(f"[{v}]ass={ass_path(ass)}[cv]")
        v = "cv"
    graph.append(f"[{v}]fade=t=in:st=0:d=0.25,fade=t=out:st={max(0, dur - 0.4):.2f}:d=0.4[vf]")
    graph.append(("[ap]" if not has_video else "[0:a]") +
                 f"loudnorm=I=-14:TP=-1:LRA=11,afade=t=in:st=0:d=0.15,afade=t=out:st={max(0, dur - 0.5):.2f}:d=0.5[af]")
    return render(inputs, ";".join(graph), "vf", dest, "af", extra=["-t", f"{dur:.3f}"])


def cut(name: str, which=None, aspects=None, captions: str = "highlight", hook: bool = True,
        progress=lambda step, frac=None: None) -> dict:
    from . import importer
    d, pkg, meta = importer.load(name)
    mdir = d / "outputs" / "marketing-pack"
    dj = mdir / "draft.json"
    if not dj.exists():
        raise ValueError("No marketing pack yet: Jarvis makes one with import_draft first.")
    data = json.loads(dj.read_text())
    clips = data.get("clips") or []
    if not clips:
        raise ValueError("The marketing pack has no clips (the source isn't a recording, or none were picked).")
    if which:
        idx = sorted({int(x) for x in re.findall(r"\d+", str(which))})
        bad = [i for i in idx if not 1 <= i <= len(clips)]
        if bad:
            raise ValueError(f"clip numbers go from 1 to {len(clips)}")
    else:
        idx = list(range(1, len(clips) + 1))
    aspects = aspects or ["9:16"]
    if isinstance(aspects, str):
        aspects = [a.strip() for a in aspects.split(",") if a.strip()]
    for a in aspects:
        size_of(a)
    if captions not in CAPTION_STYLES:
        raise ValueError(f"captions must be one of {', '.join(CAPTION_STYLES)}")
    kind, uri = pkg["source"]["kind"], pkg["source"]["uri"]
    if kind not in ("youtube", "media"):
        raise ValueError("Clips need a recording or a YouTube video as the source.")
    if kind == "media" and not Path(uri).is_file():
        raise FileNotFoundError(f"The original recording isn't at {uri} any more.")
    out_dir = mdir / "clips"
    out_dir.mkdir(exist_ok=True)
    accent = (data.get("colors") or ["#14213d", "#fca311"])[1]
    made, notes = [], []
    for k, i in enumerate(idx):
        c = clips[i - 1]
        a0, z0 = c["secs"]
        if z0 - a0 > MAX_CLIP:
            z0 = a0 + MAX_CLIP
            notes.append(f"clip {i} shortened to {int(MAX_CLIP)} s")
        progress(f"clip {i}: getting the footage", k / len(idx))
        with tempfile.TemporaryDirectory(prefix="jarvis-clip-", dir=out_dir) as td:
            td = Path(td)
            pa = max(0.0, a0 - PAD)
            if kind == "youtube":
                src, offset = _youtube_range(uri, pa, z0 + PAD, td / "src.mp4", d / "media" / "video.mp4")
            else:
                src, offset = Path(uri), 0.0
            info = probe(src)
            # an mp3's cover art counts as a "video" stream to ffprobe; go by the file type
            has_video = info["has_video"] and (kind == "youtube" or src.suffix.lower() in VIDEO_EXT)
            progress(f"clip {i}: transcribing", (k + 0.4) / len(idx))
            wav = td / "speech.wav"
            ss = max(0.0, a0 - offset - PAD)
            span = (z0 - a0) + 2 * PAD
            run(["ffmpeg", "-y", "-v", "error", "-ss", f"{ss:.3f}", "-t", f"{span:.3f}", "-i", str(src),
                 "-vn", "-ac", "1", "-ar", "16000", str(wav)])
            words = [(a + ss, b + ss, t) for a, b, t in _words(cap.transcribe(wav))]
            # clip window in this file's own time
            fa, fz = a0 - offset, z0 - offset
            sa, sz = _snap(words, fa, fz)
            sz = min(sz, info["duration"])
            dur = max(3.0, sz - sa)
            for asp in aspects:
                progress(f"clip {i}: rendering {asp}", (k + 0.6) / len(idx))
                dest = out_dir / f"{i:02d}-{safe_name(c.get('title') or 'clip')[:50]}-{asp.replace(':', 'x')}.mp4"
                _render_one(src, sa, dur, words, asp, captions, c.get("hook", "") if hook else "", dest,
                            has_video, accent)
                made.append({"clip": i, "aspect": asp, "file": str(dest.relative_to(d)),
                             "start": round(sa + offset, 2), "end": round(sa + offset + dur, 2),
                             "seconds": round(dur, 1)})
    shutil.rmtree(out_dir / ".work", ignore_errors=True)
    dr = meta.setdefault("drafts", {}).setdefault("marketing_pack", {})
    keep = [x for x in dr.get("clips_cut", []) if (x["clip"], x["aspect"]) not in {(m["clip"], m["aspect"]) for m in made}]
    dr["clips_cut"] = sorted(keep + made, key=lambda x: (x["clip"], x["aspect"]))
    dr["clips_cut_at"] = _now()
    importer._save_meta(d, meta)
    return {"made": made, "notes": notes, "dir": out_dir}


def summary(res: dict) -> str:
    def ts(t):
        return f"{int(t // 60)}:{int(t % 60):02d}"
    lines = [f"Cut {len(res['made'])} clip video(s) into {res['dir']}:"]
    lines += [f"- clip {m['clip']} {m['aspect']}: {ts(m['start'])}-{ts(m['end'])} ({m['seconds']} s) {Path(m['file']).name}"
              for m in res["made"]]
    lines += [f"note: {n}" for n in res["notes"]]
    lines.append("Starts and ends were moved to the nearest sentence edges. Nothing was posted.")
    return "\n".join(lines)


@jobqueue.handler("clips", "Clip videos")
def _job(args: dict, progress) -> str:
    return summary(cut(args["name"], args.get("clips"), args.get("aspects"), args.get("captions", "highlight"),
                       args.get("hook", True), progress))
