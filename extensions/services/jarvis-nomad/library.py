"""Search and read Project NOMAD's offline library (Kiwix), including the PDF collections Kiwix can't search."""

import html
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from lxml import etree
from lxml import html as LH

KIWIX = os.environ.get("NOMAD_KIWIX", "http://127.0.0.1:8090").rstrip("/")
INDEX = Path(os.environ.get("NOMAD_INDEX", "~/ods/data/jarvis-nomad/index.db")).expanduser()

# Book names (without the date) for each topic, best first.
TOPICS = {
    "general": ["wikipedia_en_all", "wikibooks_en_all", "wikiversity_en_all"],
    "medical": ["medlineplus.gov_en_all", "wikipedia_en_medicine", "nhs.uk_en_medicines", "irp.fas.org_en_military-medicine",
                "libretexts.org_en_med", "wwwnc.cdc.gov_en_all", "librepathology_en_all"],
    "survival": ["www.ready.gov_en", "cd3wdproject.org_en_all", "outdoors.stackexchange.com_en_all", "lrnselfreliance_en_all",
                 "urban-prepper_en_all", "canadian-prepper_en_bugoutconcepts", "canadian-prepper_en_winterprepping"],
    "food": ["cooking.stackexchange.com_en_all", "based.cooking_en_all", "foss.cooking_en_all",
             "canadian-prepper_en_preppingfood", "gardening.stackexchange.com_en_all"],
    "garden": ["gardening.stackexchange.com_en_all", "gutenberg_en_lcc-s", "cd3wdproject.org_en_all"],
    "repair": ["ifixit_en_all", "diy.stackexchange.com_en_all", "mechanics.stackexchange.com_en_all",
               "woodworking.stackexchange.com_en_all"],
    "electronics": ["electronics.stackexchange.com_en_all", "arduino.stackexchange.com_en_all",
                    "raspberrypi.stackexchange.com_en_all", "robotics.stackexchange.com_en_all"],
    "radio": ["ham.stackexchange.com_en_all", "electronics.stackexchange.com_en_all"],
    "coding": ["devdocs_en_python", "devdocs_en_javascript", "devdocs_en_bash", "devdocs_en_git", "devdocs_en_docker",
               "devdocs_en_node", "devdocs_en_react", "devdocs_en_html", "devdocs_en_css", "freecodecamp_en_all"],
    "science": ["libretexts.org_en_phys", "libretexts.org_en_chem", "libretexts.org_en_bio", "libretexts.org_en_math",
                "libretexts.org_en_eng", "libretexts.org_en_geo", "wikipedia_en_all"],
    "humanities": ["libretexts.org_en_human", "libretexts.org_en_biz", "wikipedia_en_all"],
    "books": ["gutenberg_en_lcc-s", "gutenberg_en_lcc-u", "wikibooks_en_all"],
    "video": ["ted_mul_ted-ed", "ted_mul_ted-conference", "lrnselfreliance_en_all", "urban-prepper_en_all",
              "crosstalk-solutions", "modern-rogue", "canadian-prepper_en_bugoutroll"],
    "nomad": ["project-nomad", "crosstalk-solutions"],
}
PDF_TOPICS = {"zimgit-water_en": "survival", "zimgit-post-disaster_en": "survival", "zimgit-knots_en": "survival",
              "zimgit-medicine_en": "medical", "zimgit-food-preparation_en": "food"}
STOP = set("a an the how to do does did i you we my your is are was were be can could should what when where why who which "
           "of for in on at with and or it its this that there from about me tell explain please if".split())
_lock = threading.Lock()
_books = {"ts": 0.0, "data": {}}


def _get(path, timeout=40, raw=False):
    req = urllib.request.Request(KIWIX + path)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if not r.geturl().startswith(KIWIX + "/"):
                raise ValueError("The library page points outside the library")
            data = r.read(60_000_000)
            return (data, r.headers.get("Content-Type", "")) if raw else data.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise ValueError(f"The library answered {e.code} for {urllib.parse.unquote(path)[:120]}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise ValueError(f"The offline library isn't answering (container nomad_kiwix_server): {e}") from None


def books():
    """{name: {id, title, count, summary}}"""
    with _lock:
        if time.time() - _books["ts"] < 600:
            return _books["data"]
        out = {}
        root = etree.fromstring(_get("/catalog/v2/entries?count=-1").encode())
        A = "{http://www.w3.org/2005/Atom}"
        for e in root.iter(A + "entry"):
            link = next((l.get("href") for l in e.iter(A + "link") if l.get("href", "").startswith("/content/")), None)
            name = e.findtext(A + "name")
            if not link or (name in out and "nopic" in link):
                continue
            out[name] = {"id": link.split("/")[2], "title": e.findtext(A + "title"),
                         "count": int(e.findtext(A + "articleCount") or 0), "summary": e.findtext(A + "summary") or ""}
        _books.update(ts=time.time(), data=out)
        return out


def list_books(topic=""):
    all_books = books()
    if topic:
        names = [n for n in TOPICS.get(topic, []) if n in all_books] + [n for n, t in PDF_TOPICS.items() if t == topic and n in all_books]
        if not names:
            raise ValueError(f"No topic '{topic}'. Topics: {', '.join(TOPICS)}")
        return "\n".join(f"- {n}: {all_books[n]['title']} ({all_books[n]['count']:,} pages). {all_books[n]['summary'][:90]}" for n in names)
    lines = [f"{len(all_books)} books, all offline. Topics for library_search:"]
    for t, names in TOPICS.items():
        titles = [all_books[n]["title"] for n in names if n in all_books]
        titles += [all_books[n]["title"] for n, pt in PDF_TOPICS.items() if pt == t and n in all_books]
        lines.append(f"- {t}: " + ", ".join(dict.fromkeys(titles)))
    return "\n".join(lines)


def _clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s or ""))).strip(" .")


def _words(query):
    w = [x for x in re.findall(r"[\w'’.-]+", query) if x.lower() not in STOP]
    return w or re.findall(r"\w+", query)


def _search_book(name, words, n):
    b = books()[name]
    seen, out = set(), []

    def add(title, path, text):
        key = path.split("#")[0]
        if key not in seen:
            seen.add(key)
            out.append({"book": b["title"], "title": title, "ref": f"{b['id']}/{path}", "text": text})
    q = urllib.parse.quote(" ".join(words))
    try:   # a page with exactly this title beats full-text ranking
        for s in json.loads(_get(f"/suggest?content={b['id']}&term={q}&count=2", 20)):
            if s.get("kind") == "path":
                add(html.unescape(s["value"]), s["path"], "")
    except (ValueError, KeyError):
        pass
    try:
        root = etree.fromstring(_get(f"/search?pattern={q}&content={b['id']}&pageLength={n + 1}&format=xml").encode(),
                                etree.XMLParser(recover=True))
        for it in root.iter("item"):
            path = urllib.parse.unquote(it.findtext("link") or "").split(f"/content/{b['id']}/", 1)[-1]
            if path.startswith(("questions/tagged", "users/", "tags")):   # Q&A list pages, not answers
                continue
            d = it.find("description")
            add(_clean(it.findtext("title")), path, _clean("".join(d.itertext()) if d is not None else ""))
    except (ValueError, etree.XMLSyntaxError):
        pass       # no full-text index (or a multi-language book): titles only
    return out[:n]


def _search_pdfs(words, topic, n):
    if not INDEX.exists():
        return []
    q = " ".join('"' + w.replace('"', "") + '"' for w in words)
    db = sqlite3.connect(f"file:{INDEX}?mode=ro", uri=True)
    try:
        rows = db.execute("select book, path, title, snippet(pdf, 3, '', '', '…', 24) from pdf where pdf match ? "
                          "order by bm25(pdf, 0, 0, 8, 1) limit 30", (q,)).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        db.close()
    return [{"book": books()[b]["title"] + " (PDF)", "title": t, "ref": f"{books()[b]['id']}/{p}", "text": _clean(x)}
            for b, p, t, x in rows if b in books() and (not topic or PDF_TOPICS.get(b) == topic)][:n]


def search(query, topic="", book="", limit=6):
    words = _words(query)
    if not words:
        raise ValueError("Say what to look for")
    limit = max(1, min(int(limit), 15))
    all_books, topic = books(), topic.strip().lower()
    if book:
        names = [n for n, b in all_books.items() if book.lower() in (n.lower(), b["id"].lower())] or \
                [n for n, b in all_books.items() if book.lower() in n.lower() or book.lower() in b["title"].lower()]
        if not names:
            raise ValueError(f"No book like '{book}'. library_books lists them")
        names = names[:4]
    else:
        if topic and topic not in TOPICS:
            raise ValueError(f"No topic '{topic}'. Topics: {', '.join(TOPICS)}")
        names = [n for n in TOPICS[topic or "general"] if n in all_books]
    per = limit if len(names) == 1 else 3
    with ThreadPoolExecutor(8) as pool:
        lists = list(pool.map(lambda n: _search_book(n, words, per), names))
    if not book:
        lists.insert(1, _search_pdfs(words, topic, 2))
    low = [w.lower().rstrip("s") for w in words]

    def score(r):
        t = r["title"].lower()
        return sum(w in t for w in low) * 2 + sum(w in r["text"].lower() for w in low)
    ranked = [r for i in range(per) for l in lists for r in l[i:i + 1]]
    ranked.sort(key=lambda r: -score(r))
    return ranked[:limit]


def _page_text(data):
    doc = LH.fromstring(data.decode("utf-8", "replace") or "<p></p>")
    for bad in doc.xpath("//script|//style|//nav|//footer|//noscript|//svg|//form|//sup[contains(@class,'reference')]"
                         "|//*[contains(@class,'navbox') or contains(@class,'mw-editsection') or contains(@class,'reflist')"
                         " or contains(@class,'hatnote') or @id='toc']"):
        if bad.getparent() is not None:
            bad.drop_tree()
    root = next(iter(doc.xpath("//main|//article|//*[@id='mw-content-text']|//*[@id='content']|//body")), doc)
    for el in root.iter("p", "li", "h1", "h2", "h3", "h4", "h5", "tr", "br", "div", "pre", "dt", "dd"):
        mark = {"h1": "\n\n# ", "h2": "\n\n## ", "h3": "\n\n### ", "li": "\n- "}.get(el.tag, "\n")
        el.text = mark + (el.text or "")
        el.tail = "\n" + (el.tail or "")
    text = root.text_content()
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n(- )?\n+", "\n\n", re.sub(r"\n{3,}", "\n\n", text)).strip()


def pdf_text(data):
    p = subprocess.run(["pdftotext", "-layout", "-q", "-", "-"], input=data, capture_output=True, timeout=90)
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]{2,}", "  ", p.stdout.decode("utf-8", "replace"))).strip()


def link(ref):
    return "http://127.0.0.1:8090/content/" + urllib.parse.quote(ref, safe="/()',;:@!$&*+=~.-_")


def read(ref, find="", part=1, size=3500):
    ref = urllib.parse.unquote(ref.strip()).split("/content/")[-1].lstrip("/")
    book, _, path = ref.partition("/")
    known = {b["id"]: b["title"] for b in books().values()}
    if book not in known:
        raise ValueError("Use a ref exactly as library_search gave it")
    data, ctype = _get("/content/" + urllib.parse.quote(ref, safe="/"), raw=True)
    if "pdf" in ctype or path.lower().endswith(".pdf"):
        text = pdf_text(data)
        if not text:
            return f"This PDF is only scanned pictures, so there is no text to read. Open it: {link(ref)}"
    elif "html" in ctype:
        text = _page_text(data)
    elif ctype.startswith("text/"):
        text = data.decode("utf-8", "replace")
    else:
        return f"This is a {ctype.split(';')[0]} file, not text. Open it: {link(ref)}"
    head = f"From {known[book]} | open: {link(ref)}\n\n"
    if find:
        words = [w.lower() for w in _words(find)]
        paras = [p for p in re.split(r"\n\s*\n", text) if len(p) > 30]
        best = sorted(range(len(paras)), key=lambda i: -sum(min(paras[i].lower().count(w), 3) + 2 * (w in paras[i].lower())
                                                           for w in words))
        keep, total = [], 0
        for i in best:
            if not any(w in paras[i].lower() for w in words) or total > size:
                break
            keep.append(i)
            total += min(len(paras[i]), 1500)
        if keep:
            return head + "\n\n".join(paras[i][:1500] for i in sorted(keep))[:size]
        head += f"(Nothing about '{find}' on this page; here is the start.)\n\n"
    parts = max(1, -(-len(text) // size))
    part = max(1, min(int(part), parts))
    more = f"\n\n[part {part} of {parts}; ask for part={part + 1} to go on]" if part < parts else ""
    return head + text[(part - 1) * size:part * size] + more
