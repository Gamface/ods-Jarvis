"""What Jarvis can do with Concat: plain edits on projects in one folder. Every edit saves the version before it."""

import datetime
import math
import re
import shutil
import threading
import time
from pathlib import Path

import engine
from engine import PROJECTS, Engine

HERMES = engine.HOME / "ods/data/hermes"
INCOMING = [HERMES / "uploads", HERMES / "cache"]          # what the user sent Jarvis
SEND = HERMES / "uploads/concat"                            # where Jarvis can pick up files to send
MAX_SEND = 48 * 2**20                                       # Telegram bots can send up to 50 MB
MEDIA = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac",
         ".jpg", ".jpeg", ".png", ".webp", ".gif"}
SHAPES = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350)}
KEEP = 30
LOCK = threading.Lock()                                     # one Concat at a time
EXPORT = {}


def slug(name: str) -> str:
    s = re.sub(r"[^\w -]", "", str(name)).strip()[:60]
    if not s:
        raise ValueError("Give the project a name with letters or numbers.")
    return s


def folder(name: str) -> Path:
    p = PROJECTS / slug(name)
    if not (p / "project.concat").is_file():
        have = ", ".join(projects()) or "none yet"
        raise ValueError(f"There is no project called {slug(name)}. Projects: {have}.")
    return p


def projects() -> list[str]:
    found = [p.parent for p in PROJECTS.glob("*/project.concat")]
    return [p.name for p in sorted(found, key=lambda p: -(p / "project.concat").stat().st_mtime)]


def source(path: str, project: Path) -> str:
    """A file Concat may read. What the user sent Jarvis is copied into the project, since those folders get cleaned."""
    raw = str(path).strip()
    if raw.startswith("/opt/data/"):
        raw = str(HERMES / raw[len("/opt/data/"):])
    p = Path(raw).expanduser().resolve()
    if p.suffix.lower() not in MEDIA:
        raise ValueError(f"{p.name} isn't a video, sound or picture file Concat takes.")
    if any(p.is_relative_to(r.resolve()) for r in engine.READ_ONLY):
        if not p.is_file():
            raise ValueError(f"There is no file at {path}.")
        return str(p)
    if any(p.is_relative_to(r.resolve()) for r in INCOMING):
        if not p.is_file():
            raise ValueError(f"There is no file at {path}.")
        dest = project / "media" / p.name
        n = 1
        while dest.exists() and dest.stat().st_size != p.stat().st_size:
            n += 1
            dest = dest.with_name(f"{p.stem}-{n}{p.suffix}")
        if not dest.exists():
            dest.parent.mkdir(exist_ok=True)
            shutil.copy2(p, dest)
        return str(dest)
    raise ValueError(f"{path} is outside the folders Concat may use: ~/Videos, ~/Music/Jarvis and files the user sent. "
                     "Bring it in with studio_import_file first.")


def open_(c: Engine, p: Path):
    try:
        c.call("project_open", path=str(p))
    except RuntimeError as e:
        if re.search(r"lock|open in|another|already open", str(e), re.I):
            raise RuntimeError("This project is open in the Concat window. Ask the user to save and close it there first.")
        raise


def summary(c: Engine, p: Path) -> str:
    s = c.call("timeline_read", path=str(p))
    v, t = s["project"], s["timeline"]
    lanes = {x["id"]: x["index"] for x in t["tracks"]}
    out = [f"{p.name}: {v['width']}x{v['height']}, {t['duration']:.1f} s long. Folder: {p}"]
    for k in sorted(t["clips"], key=lambda k: (k["start"], lanes.get(k.get("track"), 0))):
        extra = "".join(f", {a} {k[a]}" for a in ("speed", "volume", "fadeIn", "fadeOut") if k.get(a) not in (None, 1, 0))
        what = f'text "{k["text"]}"' if k["kind"] == "text" else f"{k['kind']} {k['name']}"
        src = f", from {k['sourceStart']:.1f} s of the file" if k.get("sourceStart") else ""
        out.append(f"- {k['id']}: {k['start']:.2f} to {k['end']:.2f} s, {what}{src}{extra}")
    return "\n".join(out if len(out) > 1 else out + ["(nothing on the timeline yet)"])


def snapshot(p: Path):
    d = p / "history"
    d.mkdir(exist_ok=True)
    shutil.copy2(p / "project.concat", d / f"{time.time_ns()}.concat")
    for old in sorted(d.glob("*.concat"))[:-KEEP]:
        old.unlink()


def number(e: dict, key: str, default=None, low=0.0, high=86400.0) -> float:
    v = e.get(key, default)
    if v is None:
        raise ValueError(f"'{e.get('do')}' needs {key}.")
    v = float(v)
    if not math.isfinite(v) or not low <= v <= high:
        raise ValueError(f"{key} must be between {low:g} and {high:g}.")
    return v


def color(e: dict, key: str, default: str) -> str:
    v = str(e.get(key) or default)
    if not re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", v):
        raise ValueError(f"{key} must look like #ffcc00.")
    return v


def look(e: dict, size: float) -> dict:
    s = {"color": color(e, "color", "#ffffff"), "fontSize": number(e, "size", size, 0.01, 0.5)}
    if e.get("background"):
        s["background"] = color(e, "background", "#000000")
    return s


def bring_in(c: Engine, p: Path, path: str) -> str:
    f = source(path, p)
    s = c.call("media_import", path=str(p), file=f)
    return next(m["id"] for m in s["media"] if m["path"] == f)


HEIGHT = {"top": -0.35, "middle": 0.0, "bottom": 0.35}


def apply(c: Engine, p: Path, e: dict):
    P, do = str(p), e.get("do")
    ripple = bool(e.get("close_gap", True))

    def clip():
        if not e.get("clip"):
            raise ValueError(f"'{do}' needs clip, an id from concat_show.")
        have = {k["id"] for k in c.call("timeline_read", path=P)["timeline"]["clips"]}
        if e["clip"] not in have:
            raise ValueError(f"There is no clip {e['clip']}. Look again with concat_show.")
        return e["clip"]

    if do == "add":
        m = bring_in(c, p, e.get("file") or "")
        t = c.call("timeline_read", path=P)["timeline"]
        if e.get("over"):                                   # music, or a picture over the video
            t["tracks"] = [{"id": c.call("track_add", path=P, bottom=False)["createdId"]}]
            c.call("clip_add", path=P, mediaId=m, trackId=t["tracks"][0]["id"], start=number(e, "start", 0))
        else:
            main = [k for k in t["clips"] if k["kind"] != "text" and k["track"] == t["tracks"][-1]["id"]]
            c.call("clips_add_sequence", path=P, mediaIds=[m], ripple=e.get("start") is not None,
                   start=number(e, "start", max([k["end"] for k in main], default=0)), trackId=t["tracks"][-1]["id"])
    elif do == "trim":
        a, b = number(e, "cut_start", 0), number(e, "cut_end", 0)
        if not a and not b:
            raise ValueError("'trim' needs cut_start or cut_end, in seconds.")
        k = clip()
        if a:
            c.call("clip_trim", path=P, clipId=k, edge="start", delta=a, ripple=ripple)
        if b:
            c.call("clip_trim", path=P, clipId=k, edge="end", delta=-b, ripple=ripple)
    elif do == "split":
        c.call("clips_split", path=P, clipIds=[clip()], time=number(e, "at"))
    elif do == "remove":
        c.call("clips_remove", path=P, clipIds=[clip()], ripple=ripple)
    elif do == "move":
        c.call("clips_move", path=P, moves=[{"clipId": clip(), "start": number(e, "start")}])
    elif do == "speed":
        c.call("clip_speed", path=P, clipId=clip(), speed=number(e, "speed", None, 0.0625, 16), ripple=ripple)
    elif do == "sound":
        patch = {}
        if "volume" in e:
            patch["volume"] = number(e, "volume", None, 0, 4)
        for a, b in (("fade_in", "fadeIn"), ("fade_out", "fadeOut")):
            if a in e:
                patch[b] = number(e, a, None, 0, 60)
        if not patch:
            raise ValueError("'sound' needs volume, fade_in or fade_out.")
        c.call("clip_update", path=P, clipId=clip(), patch=patch)
    elif do == "frame":
        if e.get("how") not in ("fit", "fill"):
            raise ValueError("'frame' needs how: fit or fill.")
        c.call("clip_frame", path=P, clipId=clip(), framing=e["how"])
    elif do == "title":
        if not str(e.get("text") or "").strip():
            raise ValueError("'title' needs text.")
        c.call("title_add", path=P, start=number(e, "start", 0), duration=number(e, "seconds", 4, 0.1), above=True,
               offsetY=HEIGHT.get(e.get("place", "middle"), 0.0), style={"content": str(e["text"]), **look(e, 0.09)})
    elif do == "captions":
        lines = [{"start": number(x, "start"), "end": number(x, "end"), "text": str(x["text"])} for x in e.get("lines") or []]
        if not lines:
            raise ValueError("'captions' needs lines: [{start, end, text}].")
        c.call("captions_add", path=P, captions=lines, offsetY=HEIGHT.get(e.get("place", "bottom"), 0.35), style=look(e, 0.05))
    elif do == "shape":
        w, h = SHAPES.get(e.get("to"), (0, 0))
        if not w:
            raise ValueError("'shape' needs to: " + ", ".join(SHAPES) + ".")
        c.call("project_set_video", path=P, video={"width": w, "height": h, "rateNum": 30, "rateDen": 1})
    else:
        raise ValueError(f"There is no edit called {do!r}.")


def create(name: str, files: list[str], shape: str = "16:9") -> str:
    if shape not in SHAPES:
        raise ValueError("shape must be one of " + ", ".join(SHAPES) + ".")
    p = PROJECTS / slug(name)
    if p.exists():
        raise ValueError(f"There is already a project called {p.name}. Pick another name, or edit that one.")
    w, h = SHAPES[shape]
    with LOCK, Engine() as c:
        for f in files:                                     # a bad file must not leave a half-made project
            if not str(f).startswith("/opt/data/"):
                source(f, p)
        try:
            c.call("project_create", location=str(PROJECTS), name=p.name,
                   video={"width": w, "height": h, "rateNum": 30, "rateDen": 1})
            for f in files:
                apply(c, p, {"do": "add", "file": f})
            c.call("project_save", path=str(p))
            return summary(c, p)
        except Exception:
            c.__exit__()
            shutil.rmtree(p, ignore_errors=True)            # made just now, by this call
            raise


def show(name: str) -> str:
    with LOCK, Engine() as c:
        p = folder(name)
        open_(c, p)
        return summary(c, p)


def edit(name: str, edits: list[dict]) -> str:
    if not edits:
        raise ValueError("Give at least one edit.")
    with LOCK, Engine() as c:
        p = folder(name)
        open_(c, p)
        for i, e in enumerate(edits, 1):
            try:
                apply(c, p, e)
            except Exception as err:                        # nothing was saved yet, so all or nothing
                raise RuntimeError(f"edit {i} ({e.get('do')}) didn't work, so none were saved: {err}")
        snapshot(p)
        c.call("project_save", path=str(p))
        return summary(c, p)


def undo(name: str) -> str:
    with LOCK, Engine() as c:
        p = folder(name)
        old = sorted((p / "history").glob("*.concat"))
        if not old:
            raise ValueError("There is nothing to undo.")
        open_(c, p)                                         # refuses if it's open in the window
        c.call("project_close", path=str(p), save=False)
        old[-1].replace(p / "project.concat")
        c.call("project_open", path=str(p))
        return summary(c, p)


def hand_over(f: Path) -> str:
    SEND.mkdir(parents=True, exist_ok=True)
    for old in SEND.iterdir():                              # only this service's own copies
        if time.time() - old.stat().st_mtime > 7 * 86400:
            old.unlink()
    dest = SEND / f"{f.parent.parent.name}-{f.name}".replace(" ", "-")
    shutil.copyfile(f, dest)
    return f"/opt/data/uploads/concat/{dest.name}"


def preview(name: str, at: float) -> str:
    with LOCK, Engine() as c:
        p = folder(name)
        open_(c, p)
        out = p / "previews" / f"at-{float(at):.1f}s.png"
        out.parent.mkdir(exist_ok=True)
        c.call("preview_frame", path=str(p), time=float(at), output=str(out))
        return f"Picture at {float(at):.1f} s: {hand_over(out)}"


def _export(p: Path, out: Path):
    try:
        with LOCK, Engine() as c:
            open_(c, p)
            job = c.call("export_start", path=str(p), output=str(out))["job"]
            while True:
                s = c.call("export_wait", timeout=60, job=job, timeoutSeconds=5)
                EXPORT[p.name] = {"state": s["state"], "done": s.get("fraction", 0), "out": out, "error": s.get("message", "")}
                if s["state"] != "running":
                    break
        if s["state"] == "done" and out.stat().st_size <= MAX_SEND:
            EXPORT[p.name]["send"] = hand_over(out)
    except Exception as e:
        EXPORT[p.name] = {"state": "failed", "error": str(e), "out": out}


def export(name: str) -> str:
    p = folder(name)
    if any(x["state"] == "running" for x in EXPORT.values()):
        return "Another export is still running. Check it with concat_export_status."
    out = p / "exports" / f"{p.name.replace(' ', '-')}-{datetime.datetime.now():%Y%m%d-%H%M%S}.mp4"
    out.parent.mkdir(exist_ok=True)
    EXPORT[p.name] = {"state": "running", "done": 0, "out": out}
    threading.Thread(target=_export, args=(p, out), daemon=True).start()
    for _ in range(80):                                     # short videos finish within the call
        time.sleep(0.5)
        if EXPORT[p.name]["state"] != "running" :
            break
    return export_status(name)


def export_status(name: str) -> str:
    x = EXPORT.get(folder(name).name)
    if not x:
        return "No export has been started since the service last started."
    if x["state"] == "running":
        return f"Still exporting: {x['done'] * 100:.0f}% done. Ask again in a minute."
    if x["state"] != "done":
        return f"FAILED: the export ended as {x['state']}. {x.get('error', '')}"
    mb = x["out"].stat().st_size / 2**20
    return f"Finished: {x['out']} ({mb:.1f} MB). " + (
        f"To send it to the user: MEDIA:{x['send']}" if x.get("send") else "It's too big for Telegram (over 48 MB); tell the user where it is.")
