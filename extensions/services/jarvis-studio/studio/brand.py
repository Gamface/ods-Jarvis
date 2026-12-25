"""Brand kits: the operator's logo, colours, fonts, author bio and call to action, applied to
book interiors and covers (through a page template), the EPUB, show notes and quote cards.

A kit lives in BRANDS/<slug>/brand.json (logo copied next to it). One kit can be the default:
new imports pick it up. A book only looks branded when its "brand" field names a kit, so
setting a default never changes books that were already built.
"""

import json
import os
import re
import shutil
from pathlib import Path

BRANDS = Path(os.environ.get("JARVIS_BRANDS", "~/ods/data/jarvis-studio/brands")).expanduser()
HOME = Path.home()
LOGO_ROOTS = [HOME / "Music/Jarvis", HOME / "Studio", HOME / "Videos/Jarvis", HOME / "Pictures", HOME / "Downloads",
              HOME / "Documents", HOME / "GoogleDrive", HOME / "ods/data/hermes/uploads", HOME / "ods/data/hermes/gdrive"]
LOGO_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".svg")

# heading font, body font: installed families only (fc-list), with fallbacks
FONT_PAIRS = {
    "classic":   ("Lato", "'Gentium Book Basic'", "clean sans headings, bookish serif text"),
    "modern":    ("'Inter Display'", "Inter", "Inter throughout: crisp, current, easy on screens"),
    "editorial": ("'Linux Libertine Display O'", "'Linux Libertine O'", "magazine serif, quietly literary"),
    "geometric": ("'League Spartan'", "Lato", "bold geometric headings, friendly sans text"),
    "friendly":  ("'URW Gothic'", "'Charis SIL'", "round geometric headings, sturdy readable serif"),
    "elegant":   ("P052", "P052", "Palatino-style serif throughout, warm and formal"),
    "bookish":   ("C059", "C059", "Century Schoolbook throughout, old-school clear"),
}
FALLBACK = {"sans": "Lato, Inter, 'DejaVu Sans', sans-serif", "serif": "'Gentium Book Basic', C059, 'DejaVu Serif', serif"}
SANS = {"Lato", "Inter", "'Inter Display'", "'League Spartan'", "'URW Gothic'"}

DEFAULTS = {"primary": "#1d2b3a", "accent": "#e9b44c", "ink": "#1d1d1f", "paper": "#ffffff"}
FIELDS = ("name", "author", "tagline", "website", "about", "fonts", "template", "socials")
CTA_FIELDS = ("heading", "text", "button", "url")
HEX = re.compile(r"#[0-9a-fA-F]{6}")


def font_stack(fam: str) -> str:
    return f"{fam}, {FALLBACK['sans' if fam in SANS else 'serif']}"


def fonts(kit: dict | None) -> tuple[str, str]:
    """(heading stack, body stack) for a kit, or None-safe classic."""
    head, body, _ = FONT_PAIRS.get((kit or {}).get("fonts") or "classic", FONT_PAIRS["classic"])
    return font_stack(head), font_stack(body)


# --- colour checks --------------------------------------------------------------------------
def _lum(h: str) -> float:
    def ch(v):
        v = int(v, 16) / 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(h[1:3]) + 0.7152 * ch(h[3:5]) + 0.0722 * ch(h[5:7])


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def on(color: str) -> str:
    """Readable text colour on top of a fill."""
    return "#ffffff" if contrast(color, "#ffffff") >= contrast(color, "#111111") else "#111111"


def colors(kit: dict | None) -> dict:
    c = dict(DEFAULTS)
    c.update({k: v for k, v in ((kit or {}).get("colors") or {}).items() if k in DEFAULTS and HEX.fullmatch(str(v))})
    return c


def warnings(kit: dict) -> list[str]:
    c, out = colors(kit), []
    if contrast(c["ink"], c["paper"]) < 7:
        out.append(f"Text {c['ink']} on page {c['paper']} is hard to read ({contrast(c['ink'], c['paper']):.1f}:1, want 7+).")
    if contrast(c["primary"], c["paper"]) < 3:
        out.append(f"Primary {c['primary']} is too pale on the page for headings ({contrast(c['primary'], c['paper']):.1f}:1, "
                   "want 3+): headings use the text colour instead.")
    if contrast(c["accent"], c["primary"]) < 1.6:
        out.append(f"Accent {c['accent']} and primary {c['primary']} look alike: the accent won't stand out on covers.")
    if not kit.get("logo"):
        out.append("No logo yet (optional).")
    return out


def heading_color(kit: dict | None) -> str:
    c = colors(kit)
    return c["primary"] if contrast(c["primary"], c["paper"]) >= 3 else c["ink"]


def accent_text(kit: dict | None) -> str:
    """The accent where it's used as text or thin rules on the page: darkened toward ink if pale."""
    c = colors(kit)
    return c["accent"] if contrast(c["accent"], c["paper"]) >= 3 else heading_color(kit)


# --- storage -----------------------------------------------------------------------------------
def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:40]
    if not s:
        raise ValueError("A brand kit needs a name, e.g. 'Aldra Miller'.")
    return s


def _path(slug: str) -> Path:
    return BRANDS / slug / "brand.json"


def _default_slug() -> str | None:
    f = BRANDS / "default.txt"
    s = f.read_text().strip() if f.exists() else ""
    return s if s and _path(s).exists() else None


def list_kits() -> list[dict]:
    d = _default_slug()
    out = []
    for p in sorted(BRANDS.glob("*/brand.json")):
        k = json.loads(p.read_text())
        k["default"] = k["slug"] == d
        out.append(k)
    return out


def load(name: str | None = None, required: bool = True) -> dict | None:
    """A kit by name or slug; None/'' = the default kit (None when there is none and not required)."""
    slug = _slug(name) if name else _default_slug()
    if not slug:
        if required:
            raise ValueError("No brand kit yet: make one with brand_kit(name=..., colors=..., logo=...).")
        return None
    p = _path(slug)
    if not p.exists():
        names = ", ".join(k["name"] for k in list_kits()) or "none yet"
        raise ValueError(f"No brand kit '{name}' (kits: {names}).")
    return json.loads(p.read_text())


def for_book(book: dict) -> dict | None:
    """The kit a book uses, or None (unbranded). A deleted kit just means unbranded."""
    name = book.get("brand")
    if not name:
        return None
    try:
        return load(name)
    except ValueError:
        return None


def resolve_logo(path: str) -> Path:
    p = str(path or "").strip()
    if p.startswith("/opt/data/"):
        p = str(HOME / "ods/data/hermes" / p[len("/opt/data/"):])
    full = Path(p).expanduser().resolve()
    if not any(full.is_relative_to(r.resolve()) for r in LOGO_ROOTS if r.exists()):
        raise ValueError("Use a logo under ~/Pictures, ~/Downloads, ~/Documents, ~/Music/Jarvis, Google Drive "
                         "or the dashboard uploads.")
    if not full.is_file() or full.suffix.lower() not in LOGO_TYPES:
        raise ValueError(f"No PNG, JPEG, WebP or SVG logo at {full}")
    if full.stat().st_size > 8_000_000:
        raise ValueError("That logo is over 8 MB: use a smaller PNG or an SVG.")
    return full


def _clean_colors(v) -> dict:
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            v = re.findall(r"#[0-9a-fA-F]{6}", v)
    if isinstance(v, (list, tuple)):
        v = dict(zip(("primary", "accent", "ink", "paper"), v))
    if not isinstance(v, dict):
        raise ValueError('colors: {"primary": "#14213d", "accent": "#fca311"} (ink and paper optional)')
    out = {}
    for k, x in v.items():
        if k not in DEFAULTS:
            raise ValueError(f"colors: unknown '{k}' (use primary, accent, ink, paper)")
        if not HEX.fullmatch(str(x).strip()):
            raise ValueError(f"colors.{k}: a hex colour like #14213d, not {x!r}")
        out[k] = str(x).strip().lower()
    return out


def save(name: str, colors=None, logo: str | None = None, cta=None, make_default: bool = False,
         logo_light: str | None = None, **fields) -> dict:
    from .books import templates   # late: templates imports brand
    slug = _slug(name)
    p = _path(slug)
    kit = json.loads(p.read_text()) if p.exists() else {"slug": slug, "name": name.strip()[:80]}
    for k, v in fields.items():
        if v is None or k not in FIELDS:
            continue
        if k == "fonts":
            v = str(v).strip().lower()
            if v not in FONT_PAIRS:
                raise ValueError(f"fonts: one of {', '.join(FONT_PAIRS)}")
        elif k == "template":
            v = str(v).strip().lower()
            if v and v not in templates.TEMPLATES:
                raise ValueError(f"template: one of {', '.join(templates.TEMPLATES)}")
        elif k == "socials":
            v = [s.strip()[:80] for s in (v if isinstance(v, list) else re.split(r"[,\n]", str(v))) if s.strip()][:6]
        elif k == "website":
            v = str(v).strip()[:120]
            if v and not re.match(r"(https?://)?[\w.-]+\.[a-z]{2,}(/\S*)?$", v, re.I):
                raise ValueError("website: a web address like example.com or https://example.com/start")
        else:
            v = str(v).strip()[:1500 if k == "about" else 120]
        kit[k] = v
    if colors is not None:
        kit["colors"] = {**kit.get("colors", {}), **_clean_colors(colors)}
    if cta is not None:
        if isinstance(cta, str):
            try:
                cta = json.loads(cta)
            except ValueError:
                cta = {"text": cta}
        if not isinstance(cta, dict):
            raise ValueError('cta: {"heading", "text", "button", "url"}')
        c = {k: str(cta.get(k) or "").strip()[:400 if k == "text" else 120] for k in CTA_FIELDS}
        kit["cta"] = {k: v for k, v in c.items() if v}
    p.parent.mkdir(parents=True, exist_ok=True)
    for key, val in (("logo", logo), ("logo_light", logo_light)):
        if val is None:
            continue
        for old in p.parent.glob(f"{key}.*"):
            old.unlink()
        if val.strip():
            src = resolve_logo(val)
            dest = p.parent / f"{key}{src.suffix.lower()}"
            shutil.copy2(src, dest)
            kit[key] = str(dest)
            kit[key + "_from"] = str(src)
        else:
            kit.pop(key, None)
            kit.pop(key + "_from", None)
    kit.setdefault("fonts", "classic")
    p.write_text(json.dumps(kit, indent=2, ensure_ascii=False))
    if make_default or not _default_slug():
        (BRANDS / "default.txt").write_text(slug)
    return load(slug)


def delete(name: str) -> str:
    slug = _slug(name)
    if not _path(slug).exists():
        raise ValueError(f"No brand kit '{name}'.")
    shutil.rmtree(BRANDS / slug)
    if (BRANDS / "default.txt").exists() and (BRANDS / "default.txt").read_text().strip() == slug:
        (BRANDS / "default.txt").unlink()
    return slug


def logo_uri(kit: dict | None, dark: bool = False) -> str | None:
    """The logo file as a URI; dark=True prefers the light version made for dark backgrounds."""
    for key in (("logo_light", "logo") if dark else ("logo",)):
        p = Path((kit or {}).get(key) or "")
        if p.is_file():
            return p.as_uri()
    return None


def logo_img(kit: dict | None, max_h: str, max_w: str, on_fill: str | None = None) -> str:
    """<img> for the logo. On a dark fill without a light logo it sits on a small white plate so a
    dark logo doesn't vanish."""
    dark = bool(on_fill) and on(on_fill) == "#ffffff"
    uri = logo_uri(kit, dark)
    if not uri:
        return ""
    img = f'<img src="{uri}" alt="" style="max-height:{max_h};max-width:{max_w};display:block">'
    if dark and not (kit or {}).get("logo_light"):
        return (f'<span style="display:inline-block;background:#fff;border-radius:8px;padding:.07in .12in">'
                f"{img}</span>")
    return f'<span style="display:inline-block">{img}</span>'


def describe(kit: dict) -> str:
    from .books import templates
    c = colors(kit)
    head, body, desc = FONT_PAIRS[kit.get("fonts") or "classic"]
    lines = [f"Brand kit '{kit['name']}'{' (default)' if kit.get('default') or kit['slug'] == _default_slug() else ''}:",
             f"  colours: primary {c['primary']}, accent {c['accent']}, text {c['ink']}, page {c['paper']}",
             f"  fonts: {kit.get('fonts') or 'classic'} ({head.strip(chr(39))} + {body.strip(chr(39))}: {desc})",
             f"  template: " + (f"{kit['template']} ({templates.TEMPLATES[kit['template']][0]})" if kit.get("template")
                                 else "by book kind (ebooks modern, novels classic, lead magnets workbook)")]
    for k in ("author", "tagline", "website"):
        if kit.get(k):
            lines.append(f"  {k}: {kit[k]}")
    if kit.get("socials"):
        lines.append("  socials: " + ", ".join(kit["socials"]))
    lines.append(f"  logo: {kit.get('logo') or 'none'}" + (f" (light version: {kit['logo_light']})" if kit.get("logo_light") else ""))
    lines.append(f"  about: {(kit.get('about') or 'none')[:160]}")
    cta = kit.get("cta") or {}
    lines.append("  call to action: " + (" | ".join(f"{k}: {cta[k]}" for k in CTA_FIELDS if cta.get(k)) or "none"))
    w = warnings(kit)
    if w:
        lines.append("  notes: " + " ".join(w))
    return "\n".join(lines)
