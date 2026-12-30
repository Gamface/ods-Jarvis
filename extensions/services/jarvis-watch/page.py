"""Fetch a web page and read prices, stock and text from it. No AI involved."""

import html
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
from urllib.parse import urlsplit

import httpx
import lxml.html

UA = "Mozilla/5.0 (compatible; page-watch/1.0)"      # honest: we don't pretend to be a person's browser
MAX_BYTES = 8_000_000
ALLOW_LOCAL = os.environ.get("JARVIS_WATCH_ALLOW_LOCAL") == "1"      # tests only
CHALLENGE = re.compile(r"verify (that )?you are (a )?human|are you a robot|access denied|unusual traffic|enable javascript and cookies"
                       r"|pardon our interruption|checking your browser|just a moment\.\.\.", re.I)
MONEY = re.compile(r"(?:US|CA|AU)?([$€£])\s?(\d{1,3}(?:,\d{3})+(?:\.\d{2})?|\d+(?:\.\d{1,2})?)")


class PageError(Exception):
    pass


def check_address(url):
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise PageError("the link must start with http:// or https://")
    if ALLOW_LOCAL:
        return
    try:
        found = socket.getaddrinfo(p.hostname, p.port or 443, type=socket.SOCK_STREAM)
    except OSError:
        raise PageError(f"can't find the site {p.hostname}")
    if any(not ipaddress.ip_address(a[4][0].split("%")[0]).is_global for a in found):
        raise PageError("that address is on the home network; only public web pages can be watched")


def fetch(url, browser=False):
    """HTML of a page. browser=True runs its scripts first, in a throwaway headless Chrome with no sign-ins."""
    check_address(url)
    if browser:
        return _render(url)
    try:
        with httpx.Client(follow_redirects=True, timeout=25, headers={"User-Agent": UA, "Accept-Language": "en-US,en"},
                          event_hooks={"request": [lambda r: check_address(str(r.url))]}) as c, c.stream("GET", url) as r:
            if r.status_code != 200:
                raise PageError(f"the site answered with error {r.status_code}")
            if "html" not in r.headers.get("content-type", "html"):
                raise PageError("that link is a file, not a web page")
            body = b""
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise PageError("the page is too big")
            return body.decode(r.encoding or "utf-8", "replace")
    except httpx.HTTPError as e:
        raise PageError(f"couldn't load the page ({type(e).__name__})")


def _render(url):
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        raise PageError("no browser installed to run the page")
    with tempfile.TemporaryDirectory(prefix="jarvis-watch-", ignore_cleanup_errors=True) as profile:
        try:
            r = subprocess.run([chrome, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                                "--virtual-time-budget=12000", "--timeout=30000", "--dump-dom", url],
                               capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            raise PageError("the page took too long to load")
    if len(r.stdout) < 200:
        raise PageError("the page came back empty")
    return r.stdout.decode("utf-8", "replace")


class Page:
    def __init__(self, source):
        try:
            tree = lxml.html.document_fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", source))
        except Exception:
            raise PageError("the page is empty or unreadable")
        self.title = " ".join((tree.findtext(".//title") or "").split())[:150]
        self.data = []
        for s in tree.xpath('//script[@type="application/ld+json"]/text()'):
            try:
                self._walk(json.loads(s))
            except ValueError:
                try:
                    self._walk(json.loads(html.unescape(s), strict=False))
                except ValueError:
                    pass
        self.meta = [v for v in tree.xpath('//meta[@property="product:price:amount" or @property="og:price:amount"]/@content')]
        self.item = [e.get("content") or e.text_content() for e in tree.xpath('//*[@itemprop="price"]')]
        self.item_stock = [e.get("href") or e.get("content") or "" for e in tree.xpath('//*[@itemprop="availability"]')]
        for e in tree.xpath("//script|//style|//noscript|//template|//svg|//head"):
            e.drop_tree()
        for e in tree.xpath('//*[@hidden or contains(translate(@style," ",""),"display:none")]'):
            if e.getparent() is not None:
                e.drop_tree()
        for e in tree.iter("p", "div", "li", "br", "tr", "td", "th", "h1", "h2", "h3", "h4", "section", "option", "button"):
            e.tail = "\n" + (e.tail or "")
            if e.tag != "br":
                e.text = "\n" + (e.text or "")
        lines = (" ".join(x.split()) for x in tree.text_content().splitlines())
        self.lines = [x for x in lines if x]
        self.text = "\n".join(self.lines)
        if len(self.text) < 3000 and CHALLENGE.search(self.title + "\n" + self.text):
            raise PageError("the site is blocking automatic visits")

    def _walk(self, d):
        if isinstance(d, list):
            for x in d:
                self._walk(x)
        elif isinstance(d, dict):
            if any(k in d for k in ("price", "lowPrice", "availability")):
                self.data.append(d)
            for k, v in d.items():
                if k not in ("isRelatedTo", "isSimilarTo", "priceSpecification"):
                    self._walk(v)

    def after(self, near):
        """The text from `near` on, or an error if it isn't on the page."""
        i = self.flat().lower().find(" ".join(near.lower().split()))
        if i < 0:
            raise PageError(f'"{near}" isn\'t on the page')
        return self.flat()[i:]

    def flat(self):
        return " ".join(self.lines)

    def price(self, near=""):
        """The one price of the item. Refuses to guess between several."""
        if near:
            m = MONEY.search(self.after(near)[:600])
            if not m:
                raise PageError(f'no price close after "{near}"')
            return _number(m[2])
        for source in ([d.get("price", d.get("lowPrice")) for d in self.data], self.meta, self.item):
            found = {n for n in map(_number, source) if n}
            if len(found) == 1:
                return found.pop()
            if found:
                break
        flat = self.flat()
        seen = {}
        for m in MONEY.finditer(flat):
            seen.setdefault(_number(m[2]), flat[max(0, m.start() - 60):m.end()])
        if len(seen) == 1 and not found:
            return next(iter(seen))
        if not seen:
            raise PageError("no price found on the page")
        raise PageError("several prices on the page. Set near= to words shown just before the right one:\n"
                        + "\n".join(f"- ...{v}" for v in list(seen.values())[:12]))

    def in_stock(self):
        states = [str(d["availability"]) for d in self.data if d.get("availability")] or [s for s in self.item_stock if s]
        if not states:
            raise PageError('the page has no stock label I can read. Use text_gone with the words it shows now, like "Out of stock"')
        return any(re.search(r"(InStock|LimitedAvailability|OnlineOnly)$", s.strip()) for s in states)


def _number(v):
    m = re.search(r"\d+(?:\.\d+)?", str(v if v is not None else "").replace(",", ""))
    return float(m[0]) if m else None
