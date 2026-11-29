"""Recurring characters for explainers.

The image models here can't take a reference picture, so a character is drawn once (or taken
from a picture you give), cut out from its plain background, and that same cut-out is placed
into every scene it's in. It looks identical in each scene; it doesn't change pose.

A character: {"name": "Bea", "look": "a small round bumblebee with big blue eyes and a red
scarf"} or {"name": "Bea", "image": "/path/bea.png"} (transparent PNG, or a plain background),
optional "seed" (a different drawing of the same look). A scene's cast: ["Bea"] or
[{"name": "Bea", "at": "left", "flip": true, "size": 0.7}].
"""

import json
import re
import subprocess
from pathlib import Path

import numpy as np

from .. import images
from ..audio import run
from ..config import safe_name
from .common import IMAGE_EXT
from . import styles as stl

MAX_CHARACTERS = 8
MAX_CAST = 3                     # characters in one scene
PLACES = ("left", "center", "right")
REF_SIZE = "512x768"             # portrait: the whole figure fits
PLACE_X = {"left": 0.27, "center": 0.5, "right": 0.73}
DEFAULT_PLACES = {1: ["center"], 2: ["left", "right"], 3: ["left", "center", "right"]}


def _name(v, where: str) -> str:
    name = " ".join(str(v or "").split())
    if not name or len(name) > 40:
        raise ValueError(f"{where}: a character needs a name of 1 to 40 characters")
    return name


def clean(characters) -> list[dict]:
    """Check the character list. Accepts a list of objects, {name: look}, or a JSON string."""
    if not characters:
        return []
    if isinstance(characters, str):
        try:
            characters = json.loads(characters)
        except ValueError as e:
            raise ValueError(f"characters must be a JSON list or object: {e}") from e
    if isinstance(characters, dict):
        characters = [{"name": k, **(v if isinstance(v, dict) else {"look": v})} for k, v in characters.items()]
    if not isinstance(characters, list):
        raise ValueError("characters must be a list of {name, look} or {name, image}")
    if len(characters) > MAX_CHARACTERS:
        raise ValueError(f"Up to {MAX_CHARACTERS} characters")
    out, seen = [], set()
    for i, c in enumerate(characters):
        if not isinstance(c, dict):
            raise ValueError(f"Character {i + 1} must be an object with a name and a look or image")
        name = _name(c.get("name"), f"Character {i + 1}")
        if name.lower() in seen:
            raise ValueError(f"Two characters are called {name}")
        seen.add(name.lower())
        item = {"name": name}
        look = " ".join(str(c.get("look") or "").split())
        if look:
            item["look"] = look[:400]
        if c.get("image"):
            p = Path(str(c["image"])).expanduser()
            if not p.is_file() or p.suffix.lower() not in IMAGE_EXT:
                raise ValueError(f"{name}: image not found or not a picture: {p}")
            item["image"] = str(p)
        if not item.get("look") and not item.get("image"):
            raise ValueError(f"{name}: describe the look (what they look like) or give an image")
        if c.get("seed") is not None:
            item["seed"] = int(c["seed"])
        out.append(item)
    return out


def clean_cast(cast, names: list[str], i: int) -> list[dict]:
    """A scene's cast: names, or {name, at, flip, size}."""
    if not cast:
        return []
    if isinstance(cast, str):
        cast = [c.strip() for c in cast.split(",") if c.strip()]
    if not isinstance(cast, list):
        raise ValueError(f"Scene {i + 1}: cast must be a list of character names")
    if len(cast) > MAX_CAST:
        raise ValueError(f"Scene {i + 1}: up to {MAX_CAST} characters in one scene")
    known = {n.lower(): n for n in names}
    out = []
    for c in cast:
        c = c if isinstance(c, dict) else {"name": c}
        name = _name(c.get("name"), f"Scene {i + 1}")
        if name.lower() not in known:
            raise ValueError(f"Scene {i + 1}: no character called {name}. "
                             f"Characters: {', '.join(names) or 'none (pass characters=...)'}")
        item = {"name": known[name.lower()]}
        if c.get("at"):
            at = str(c["at"]).strip().lower()
            if at not in PLACES:
                raise ValueError(f"Scene {i + 1}: at must be one of {', '.join(PLACES)}")
            item["at"] = at
        if c.get("flip"):
            item["flip"] = True
        if c.get("size") is not None:
            item["size"] = max(0.3, min(1.0, float(c["size"])))
        out.append(item)
    return out


def ref_prompt(look: str, style_prompt: str) -> str:
    """The prompt that draws a character once, alone on a plain background that's easy to cut out."""
    style = re.sub(r"[^,]*\bcharacters?\b[^,]*,?\s*", "", style_prompt or "").strip(", ")
    parts = [f"full body character design of {look}", "standing, facing the viewer, whole figure in frame",
             style, "centered, isolated on a plain flat pure white background, no shadow, no scenery",
             stl.NO_TEXT]
    return ", ".join(p for p in parts if p)[:1000]


def background_prompt(subject: str, style_prompt: str) -> str:
    """A scene's setting with nobody in it: the cast is put in afterwards."""
    style = re.sub(r"[^,]*\b(characters?|people|person)\b[^,]*,?\s*", "", style_prompt or "").strip(", ")
    subject = (subject or "a simple soft backdrop").strip().rstrip(",")
    return stl.picture_prompt(f"{subject}, empty scene, background only, no people, no characters, no animals",
                              style)


# --- cutting out ------------------------------------------------------------------------

def _read_rgba(path: Path) -> np.ndarray:
    w, h = images.image_size(path)
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgba", "-"],
        capture_output=True, timeout=120, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(h, w, 4).copy()


def _write_png(rgba: np.ndarray, dest: Path) -> Path:
    h, w = rgba.shape[:2]
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}",
                    "-i", "-", "-frames:v", "1", str(dest)],
                   input=np.ascontiguousarray(rgba).tobytes(), capture_output=True, timeout=120, check=True)
    return dest


def _grow(reach: np.ndarray, allowed: np.ndarray) -> np.ndarray:
    """Spread the seed pixels through the allowed ones they touch."""
    reach = reach & allowed
    while True:
        g = reach.copy()
        g[1:] |= reach[:-1]
        g[:-1] |= reach[1:]
        g[:, 1:] |= reach[:, :-1]
        g[:, :-1] |= reach[:, 1:]
        g &= allowed
        if np.array_equal(g, reach):
            return reach
        reach = g


def _grow_from_border(bg: np.ndarray) -> np.ndarray:
    """The background pixels joined to the picture's edge (enclosed ones, like eyes, are kept)."""
    seed = np.zeros_like(bg)
    seed[0, :] = seed[-1, :] = seed[:, 0] = seed[:, -1] = True
    return _grow(seed, bg)


def _main_figure(kept: np.ndarray) -> np.ndarray:
    """Only the figure nearest the middle: drops stray marks such as a fake signature."""
    ys, xs = np.where(kept)
    h, w = kept.shape
    j = np.argmin((ys - h / 2) ** 2 + (xs - w / 2) ** 2)
    seed = np.zeros_like(kept)
    seed[ys[j], xs[j]] = True
    near = kept.copy()                      # bridge one-pixel gaps (thin outlines, antennae)
    near[1:] |= kept[:-1]
    near[:-1] |= kept[1:]
    near[:, 1:] |= kept[:, :-1]
    near[:, :-1] |= kept[:, 1:]
    return _grow(seed, near) & kept


def cut_out(src: Path, dest: Path, tolerance: int = 38) -> Path:
    """Remove a plain background (or keep a PNG's own transparency), trim to the figure."""
    img = _read_rgba(src)
    h, w = img.shape[:2]
    alpha = img[..., 3]
    if (alpha < 16).mean() > 0.05:              # already transparent: keep its own cut-out
        a = alpha.astype(np.float32)
    else:
        rgb = img[..., :3].astype(np.int16)
        border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
        bgc = np.median(border, axis=0)
        dist = np.abs(rgb - bgc).max(axis=2)
        bg = dist < tolerance
        if bgc.min() > 200:                 # light backdrop: pale grey floor shadows go too
            bright, sat = rgb.min(axis=2), rgb.max(axis=2) - rgb.min(axis=2)
            bg |= (bright > 170) & (sat < 22)
        reach = _grow_from_border(bg)
        # gaps the figure closes off (between legs, under an arm) that are exactly the flat backdrop:
        # only big flat patches, so small white details like eye highlights stay
        flat = (dist < 10) & ~reach
        core = flat.copy()
        for _ in range(6):
            c = core.copy()
            c[1:] &= core[:-1]
            c[:-1] &= core[1:]
            c[:, 1:] &= core[:, :-1]
            c[:, :-1] &= core[:, 1:]
            core = c
        if core.any():
            reach |= _grow(core, flat)
        a = np.where(reach, 0.0, 255.0).astype(np.float32)
        # soften the edge by a pixel so it doesn't look stencilled
        pad = np.pad(a, 1, mode="edge")
        a = sum(pad[y:y + h, x:x + w] for y in range(3) for x in range(3)) / 9.0
        a = np.where(reach & (a > 0), a * 0.6, a)
    kept = a > 24
    if kept.any():
        main = _main_figure(kept)
        a = np.where(main, a, 0.0)
        kept = main
    share = kept.mean()
    if share < 0.03 or share > 0.92:
        raise ValueError(f"Couldn't cut the character out of {src.name}: the background isn't plain enough. "
                         "Give a transparent PNG or a picture on a plain background, or a new seed.")
    ys, xs = np.where(kept)
    m = 6
    y0, y1 = max(0, ys.min() - m), min(h, ys.max() + m + 1)
    x0, x1 = max(0, xs.min() - m), min(w, xs.max() + m + 1)
    out = img.copy()
    out[..., 3] = np.clip(a, 0, 255).astype(np.uint8)
    return _write_png(out[y0:y1, x0:x1], dest)


# --- putting them in a scene -----------------------------------------------------------

def place_cast(background: Path, cast: list[tuple[Path, dict]], dest: Path, aspect: str) -> Path:
    """Overlay each cut-out on the scene, standing on the bottom edge, with a soft shadow."""
    w, h = images.image_size(background)
    default_size = 0.62 if aspect == "9:16" else 0.8
    places = DEFAULT_PLACES[len(cast)]
    inputs, graph, last = ["-i", str(background)], [], "0:v"
    for j, (png, spec) in enumerate(cast, 1):
        at = spec.get("at") or places[j - 1]
        ch = int(h * spec.get("size", default_size)) // 2 * 2
        cw, chh = images.image_size(png)
        cwid = max(2, int(cw * ch / chh) // 2 * 2)
        cx = int(w * PLACE_X[at] - cwid / 2)
        cx = max(-cwid // 4, min(w - cwid * 3 // 4, cx))
        cy = h - ch - int(h * 0.02)
        inputs += ["-i", str(png)]
        flip = ",hflip" if spec.get("flip") else ""
        sw, sh = int(cwid * 0.8), max(4, int(h * 0.05))
        graph += [
            f"[{j}:v]format=rgba,scale={cwid}:{ch}{flip}[c{j}]",
            f"color=black@0.0:s={sw}x{sh},format=rgba,geq=r=0:g=0:b=0:"
            f"a='90*max(0,1-((X-{sw}/2)/({sw}/2))^2-((Y-{sh}/2)/({sh}/2))^2)'[s{j}]",
            f"[{last}][s{j}]overlay={cx + (cwid - sw) // 2}:{cy + ch - sh * 2 // 3}[b{j}]",
            f"[b{j}][c{j}]overlay={cx}:{cy}[v{j}]",
        ]
        last = f"v{j}"
    run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(graph),
         "-map", f"[{last}]", "-frames:v", "1", str(dest)])
    return dest


def sheet_name(name: str) -> str:
    return f"{safe_name(name)}.png"
