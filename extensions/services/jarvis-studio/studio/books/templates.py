"""Page templates for prose books (novels, ebooks, lead magnets), styled by a brand kit.

classic   the plain trade-book look (the original layout); black-and-white safe
modern    sans headings, open block paragraphs, accent rules and tinted quote boxes
workbook  lead-magnet look: colour title page, colour chapter bands, checklists, callouts,
          brand + website in the footer (meant as a PDF download, letter size)
bold      big colour chapter openers with a large number, strong headings

Every template keeps "Chapter N" as the first text on a chapter's first page: the build finds
chapter pages for the contents list by it.
"""

import html

from .. import brand

e = html.escape

TEMPLATES = {
    "classic": ("plain trade book, black-and-white safe", "classic", False),
    "modern": ("clean sans headings, open paragraphs, accent rules", "modern", False),
    "workbook": ("lead magnet: colour title page and chapter bands, checklists, callouts", "geometric", True),
    "bold": ("big colour chapter openers with large numbers", "geometric", True),
}
KIND_DEFAULT = {"novel": "classic", "ebook": "modern"}


def resolve(book: dict) -> dict:
    """Everything layout needs: template name, kit (or None), colours and font stacks."""
    kit = brand.for_book(book)
    name = book.get("template") or (kit or {}).get("template") or (KIND_DEFAULT.get(book["kind"]) if kit else None) \
        or "classic"
    if name not in TEMPLATES or book["kind"] not in ("novel", "ebook"):
        name = "classic"
    pair = (kit or {}).get("fonts") or TEMPLATES[name][1]
    head, body = brand.fonts({"fonts": pair})
    c = brand.colors(kit)
    return {"name": name, "kit": kit, "c": c, "head": head, "body": body,
            "hc": brand.heading_color(kit) if (kit or name != "classic") else "#111",
            "ac": brand.accent_text(kit), "colour": TEMPLATES[name][2]}


def uses_colour(book: dict) -> bool:
    return resolve(book)["colour"]


def _tint(hex_: str, amount: float) -> str:
    """Mix a colour with white (amount 0..1 of the colour kept)."""
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    mix = lambda v: round(255 - (255 - v) * amount)
    return f"#{mix(r):02x}{mix(g):02x}{mix(b):02x}"


def css(book: dict, s: dict, m: dict) -> str:
    """CSS added after the base layout (it overrides it)."""
    c, kit = s["c"], s["kit"]
    if not kit and s["name"] == "classic":
        return ""     # unbranded classic = the original layout, unchanged
    box_h = _trim_h(book) - m["top"] - m["bottom"] - 0.15
    out = [f"""
body {{ font-family: {s['body']}; color: {c['ink'] if kit else '#111'}; }}
h1, h2, h3, .label, .toc h2 {{ font-family: {s['head']}; }}
.titlepage .logo {{ position: absolute; left: 0; right: 0; bottom: 0; text-align: center; }}
.titlepage .logo > span {{ display: inline-block; }}
.titlepage {{ position: relative; box-sizing: border-box; height: {box_h:.2f}in; }}
.endpage {{ break-before: page; }}
.endpage h2 {{ font-size: 15pt; margin: 18% 0 1em; text-align: center; color: {s['hc']}; }}
.endpage .text p {{ text-indent: 0; margin: 0 0 .7em; text-align: left; }}
.endpage .photo {{ text-align: center; margin-bottom: 1em; }}
.endpage .photo img {{ max-height: .9in; max-width: 2.6in; }}
.cta .box {{ border: 2px solid {s['ac']}; border-radius: 10px; padding: .3in .35in; text-align: center; margin-top: .3in; }}
.cta .box p {{ text-align: center !important; }}
.cta .btn {{ display: inline-block; margin-top: .6em; padding: .45em 1.1em; border-radius: 999px; font-family: {s['head']};
  font-weight: 700; background: {c['accent'] if s['colour'] else 'transparent'}; color: {brand.on(c['accent']) if s['colour'] else s['hc']};
  border: {'0' if s['colour'] else '1.5px solid ' + s['hc']}; }}
.cta .url {{ display: block; margin-top: .5em; font-family: {s['head']}; letter-spacing: .03em; color: {s['ac']}; }}
"""]
    if kit and s["name"] == "classic":
        out.append(f".chapter .label {{ color: {s['ac']}; }}\n")
    if s["name"] in ("modern", "workbook", "bold"):
        quote_bg = _tint(c["accent"], 0.14)
        out.append(f"""
.text p {{ text-indent: 0; text-align: left; hyphens: manual; margin: 0 0 .62em; }}
.text h2 {{ font-size: 14.5pt; color: {s['hc']}; margin: 1.4em 0 .45em; }}
.text h3 {{ font-size: 12pt; color: {s['hc']}; }}
.text blockquote {{ font-style: normal; background: {quote_bg}; border-left: 4px solid {c['accent']};
  margin: 1em 0; padding: .7em 1em; border-radius: 0 6px 6px 0; }}
.text ul li::marker, .text ol li::marker {{ color: {s['ac']}; font-weight: 700; }}
.text .break {{ color: {s['ac']}; }}
.toc li .t {{ border-bottom-color: {_tint(c['ink'], .35)}; }}
.toc h2 {{ color: {s['hc']}; }}
""")
    if s["name"] == "modern":
        out.append(f"""
.chapter .label {{ text-align: left; color: {s['ac']}; margin-top: 12%; font-weight: 700; letter-spacing: .2em; }}
.chapter h1 {{ text-align: left; font-size: 23pt; font-weight: 700; color: {s['hc']}; margin: .25em 0 .4em; }}
.chapter .rule {{ width: 1in; height: 4px; background: {c['accent']}; margin: 0 0 1.6em; border-radius: 2px; }}
.text h2 {{ border-left: 4px solid {c['accent']}; padding-left: .45em; }}
.titlepage h1 {{ color: {s['hc']}; font-size: 30pt; font-weight: 700; }}
.titlepage .by {{ color: {s['ac']}; }}
""")
    if s["name"] == "workbook":
        on_p = brand.on(c["primary"])
        foot = e((kit or {}).get("website") or (kit or {}).get("name") or "").replace('"', "")
        out.append(f"""
@page {{ @bottom-center {{ content: none; }}
  @bottom-left {{ content: "{foot}"; font: 8.5pt {s['head']}; color: {_tint(c['ink'], .55)}; }}
  @bottom-right {{ content: counter(page); font: 700 9pt {s['head']}; color: {s['ac']}; }} }}
@page front {{ @bottom-left {{ content: none; }} @bottom-right {{ content: none; }} }}
@page cover {{ margin: 0; @bottom-left {{ content: none; }} @bottom-right {{ content: none; }} @bottom-center {{ content: none; }} }}
.titlepage.cover {{ page: cover; background: {c['primary']}; color: {on_p}; height: {_trim_h(book)}in; min-height: 0;
  padding: 0; box-sizing: border-box; text-align: left; }}
.titlepage.cover .inner {{ position: absolute; left: .9in; right: .9in; top: 30%; }}
.titlepage.cover .kicker {{ font: 700 10pt {s['head']}; letter-spacing: .22em; text-transform: uppercase; color: {c['accent']}; }}
.titlepage.cover h1 {{ font-size: 38pt; line-height: 1.05; font-weight: 800; margin: .3em 0 .35em; color: {on_p}; }}
.titlepage.cover .sub {{ font-style: normal; font-size: 15pt; opacity: .9; margin: 0 0 1.4em; }}
.titlepage.cover .bar {{ width: 1.3in; height: 6px; background: {c['accent']}; border-radius: 3px; margin-bottom: 1.2em; }}
.titlepage.cover .by {{ letter-spacing: .1em; font-size: 12pt; }}
.titlepage.cover .logo {{ left: .9in; right: auto; bottom: .8in; text-align: left; }}
.chapter .opener {{ background: {c['primary']}; color: {on_p}; border-radius: 10px; padding: .32in .38in .36in; margin: 0 0 1.3em; }}
.chapter .label {{ text-align: left; margin: 0; color: {c['accent']}; font-weight: 700; letter-spacing: .22em; }}
.chapter h1 {{ text-align: left; font-size: 24pt; font-weight: 800; margin: .2em 0 0; color: {on_p}; }}
.text ul {{ list-style: none; padding-left: 0; margin-left: 0; }}
.text ul li {{ padding-left: 1.7em; position: relative; margin: .35em 0; }}
.text ul li::before {{ content: ""; position: absolute; left: 0; top: .2em; width: .85em; height: .85em;
  border: 2px solid {c['accent']}; border-radius: 3px; }}
.text blockquote {{ border-left-width: 6px; font-size: 1.04em; }}
.text h2 {{ background: {_tint(c['primary'], .1)}; padding: .3em .5em; border-radius: 5px; border-left: 0; }}
""")
    if s["name"] == "bold":
        on_p = brand.on(c["primary"])
        out.append(f"""
.chapter .opener {{ background: {c['primary']}; color: {on_p}; height: 48%; min-height: 3in; position: relative;
  border-radius: 0 0 0 40px; margin: 0 0 1.4em; padding: .35in .4in; box-sizing: border-box; }}
.chapter .label {{ text-align: left; margin: 0; color: {c['accent']}; font-weight: 700; letter-spacing: .24em; }}
.chapter h1 {{ position: absolute; left: .4in; right: .4in; bottom: .35in; text-align: left; font-size: 26pt;
  font-weight: 800; line-height: 1.1; margin: 0; color: {on_p}; }}
.chapter h1::before {{ content: attr(data-n); display: block; font-size: 64pt; line-height: 1; color: {c['accent']};
  opacity: .9; margin-bottom: .1em; }}
.titlepage h1 {{ font-size: 34pt; font-weight: 800; color: {s['hc']}; }}
.titlepage .by {{ color: {s['ac']}; }}
.text h2 {{ text-transform: uppercase; letter-spacing: .06em; font-size: 12.5pt; }}
""")
    return "".join(out)


def cover_extra(book: dict, s: dict, b: float, has_pic: bool) -> tuple[str, str]:
    """(css, html) added to the front cover for modern/workbook/bold when there's no cover picture:
    a typographic brand cover instead of the plain centred one."""
    if s["name"] == "classic" or has_pic:
        return "", ""
    c, kit = s["c"], s["kit"] or {}
    on_p = brand.on(c["primary"])
    kicker = kit.get("tagline") or kit.get("name") or ""
    big = {"workbook": 44, "bold": 46, "modern": 40}[s["name"]]
    css = f"""
.ttl {{ left: .75in !important; right: {0.75 + b}in !important; top: 34% !important; text-align: left !important;
  color: {on_p} !important; text-shadow: none !important; font: 800 {big}pt/1.04 {s['head']} !important; }}
.sub {{ font: 400 15pt/1.35 {s['body']} !important; margin-top: .55em !important; opacity: .92; }}
.au {{ left: .75in !important; right: auto !important; text-align: left !important; color: {on_p} !important;
  text-shadow: none !important; font: 600 13pt {s['head']} !important; }}
.kick {{ position: absolute; left: .75in; top: calc(34% - .5in); font: 700 11pt {s['head']}; letter-spacing: .24em;
  text-transform: uppercase; color: {c['accent']}; }}
.abar {{ position: absolute; left: .75in; top: calc(34% - .2in); width: 1.4in; height: 7px; border-radius: 4px; background: {c['accent']}; }}
.flogo {{ position: absolute; right: {0.75 + b}in; bottom: {b + 0.5}in; }}
"""
    deco = {"workbook": f'<div style="position:absolute;right:-1.2in;top:-1.2in;width:3.6in;height:3.6in;border-radius:50%;'
                        f'background:{c["accent"]};opacity:.9"></div>',
            "bold": f'<div style="position:absolute;left:0;right:0;bottom:0;height:22%;background:{c["accent"]}"></div>',
            "modern": f'<div style="position:absolute;left:0;top:0;bottom:0;width:.28in;background:{c["accent"]}"></div>'}[s["name"]]
    if s["name"] == "bold":
        css += f".au {{ color: {brand.on(c['accent'])} !important; }}\n"
        logo = brand.logo_img(s["kit"], ".55in", "1.9in", c["accent"])
    else:
        logo = brand.logo_img(s["kit"], ".55in", "1.9in", c["primary"])
    html_ = (deco + (f'<div class="kick">{e(kicker)}</div>' if kicker else "") + '<div class="abar"></div>'
             + (f'<div class="flogo">{logo}</div>' if logo else ""))
    return css, html_


def _trim_h(book: dict) -> float:
    from .project import TRIMS
    return TRIMS[book["trim"]][1]


def chapter(r: dict, s: dict, body: str) -> str:
    n = r["n"]
    dn = f' data-n="{n:02d}"' if s["name"] == "bold" else ""
    head = f'<span class="label">Chapter {n}</span><h1{dn}>{e(r["title"])}</h1>'
    if s["name"] in ("workbook", "bold"):
        head = f'<header class="opener">{head}</header>'
    elif s["name"] == "modern":
        head += '<div class="rule"></div>'
    return f'<section class="chapter">{head}<div class="text">{body}</div></section>'


def title_page(book: dict, s: dict) -> str | None:
    """A custom title page, or None for the base one (plus logo, added by logo_html)."""
    if s["name"] != "workbook":
        return None
    L, kit = book.get("listing", {}), s["kit"] or {}
    kicker = kit.get("tagline") or kit.get("name") or ""
    return ('<section class="front titlepage cover"><div class="inner">'
            + (f'<div class="kicker">{e(kicker)}</div>' if kicker else "")
            + f'<h1>{e(book["title"])}</h1>'
            + (f'<div class="sub">{e(L["subtitle"])}</div>' if L.get("subtitle") else "")
            + '<div class="bar"></div>'
            + (f'<div class="by">{e(book.get("author") or kit.get("author") or "")}</div>')
            + f"</div>{logo_html(s, s['c']['primary'])}</section>")


def logo_html(s: dict, fill: str | None = None) -> str:
    img = brand.logo_img(s["kit"], ".7in", "2.4in", fill)
    return f'<div class="logo">{img}</div>' if img else ""


def end_pages(book: dict, s: dict, text_html) -> str:
    kit = s["kit"]
    if not kit:
        return ""
    out = []
    if kit.get("about"):
        out.append(f'<section class="endpage about"><h2>About the author</h2><div class="text">'
                   f'{text_html(kit["about"])}</div></section>')
    cta = kit.get("cta") or {}
    if cta.get("text") or cta.get("url"):
        url = cta.get("url") or kit.get("website") or ""
        out.append(f'<section class="endpage cta"><h2>{e(cta.get("heading") or "What next?")}</h2><div class="box text">'
                   f'{text_html(cta.get("text") or "")}'
                   + (f'<span class="btn">{e(cta["button"])}</span>' if cta.get("button") else "")
                   + (f'<span class="url">{e(url.removeprefix("https://").removeprefix("http://"))}</span>' if url else "")
                   + "</div></section>")
    return "".join(out)


def epub_css(book: dict) -> str:
    s = resolve(book)
    if not s["kit"] and s["name"] == "classic":
        return ""
    c = s["c"]
    return f"""
body {{ font-family: {s['body']}; }}
h1, h2, h3, .label {{ font-family: {s['head']}; }}
h1, h2, h3 {{ color: {s['hc']}; }}
.label {{ color: {s['ac']}; }}
blockquote {{ border-left: 4px solid {c['accent']}; margin: 1em 0; padding: .3em 1em; }}
.cta .url {{ display: block; margin-top: .6em; color: {s['ac']}; }}
""" + ("p { text-indent: 0; margin: 0 0 .7em; }\n" if s["name"] != "classic" else "")


SAMPLE_TEXT = """Most people start with the product. The better start is the problem you already understand.

## Three questions first

Write down who you help, what they struggle with, and what changes for them when it works.

- Who do you already know well?
- What do they pay to fix?
- What can you prove you've done?

> A clear offer answers one painful question for one kind of person.

Keep the answers short. You'll come back to them in every chapter."""


def preview(kit_name: str | None, template: str, dest_png, work) -> "Path":
    """A strip of three sample pages (ebook cover, title page, chapter opener) for a kit + template,
    for the dashboard. kit_name None/'' = unbranded."""
    import subprocess
    from pathlib import Path
    from . import kdp, layout
    dest_png, work = Path(dest_png), Path(work)
    work.mkdir(parents=True, exist_ok=True)
    kit = brand.load(kit_name) if kit_name else None
    book = {"title": "The Offer Playbook", "kind": "ebook", "trim": "8.5x11" if template == "workbook" else "6x9",
            "paper": "white", "author": (kit or {}).get("author") or "Your Name", "brand": (kit or {}).get("name"),
            "template": template, "listing": {"subtitle": "Find the problem worth solving"},
            "outline": [{"title": "Start With What You Know"}], "chapters": [{"text": SAMPLE_TEXT}], "cover": {}}
    pdf = layout.print_pdf(layout.prose_html(book, kdp.margins(24)), work / "preview.pdf", work)
    subprocess.run(["pdftoppm", "-q", "-r", "50", "-png", "-f", "1", "-l", "4", str(pdf), str(work / "pg")], check=True)
    pages = sorted(work.glob("pg-*.png"))
    cover = layout.screenshot(layout.front_only_html(book, None), work / "cover.png", work, size=(400, 640))
    title_pg, opener = pages[0], pages[-1]
    r = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout.split("\f")
    for i, t in enumerate(r):
        if "Start With What You Know" in t and "Contents" not in t:
            opener = work / f"pg-{i + 1}.png" if (work / f"pg-{i + 1}.png").exists() else pages[min(i, len(pages) - 1)]
            break
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(cover), "-i", str(title_pg), "-i", str(opener),
                    "-filter_complex", "[0]scale=-2:420,pad=iw+16:ih:0:0:white[a];[1]scale=-2:420,pad=iw+16:ih:0:0:white[b];"
                    "[2]scale=-2:420[c];[a][b][c]hstack=3", str(dest_png)], check=True)
    return dest_png
