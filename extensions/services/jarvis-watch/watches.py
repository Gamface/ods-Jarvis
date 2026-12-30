"""The watches: add, list, remove, and the loop that checks them, sends one Telegram message and deletes the watch."""

import json
import logging
import os
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import page
from page import Page, PageError

STATE = Path(os.environ.get("JARVIS_WATCH_STATE", Path.home() / "ods/data/jarvis-watch/watches.json"))
KINDS = ("price_below", "in_stock", "text_appears", "text_gone", "changes")
MIN_MINUTES = 10
MAX_WATCHES = 50
CONFIRM_SECONDS = int(os.environ.get("JARVIS_WATCH_CONFIRM", "20"))
TROUBLE_SECONDS = 24 * 3600
lock = threading.RLock()
log = logging.getLogger("jarvis-watch")


def load():
    return json.loads(STATE.read_text()) if STATE.exists() else []


def save(items):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1))
    tmp.chmod(0o600)
    tmp.replace(STATE)


def _snippet(p, near):
    return p.after(near)[:300] if near else p.text


def look(w):
    """Read the page once. Returns (met, what it shows now)."""
    p = Page(page.fetch(w["url"], w.get("browser", False)))
    kind = w["kind"]
    if kind == "price_below":
        n = p.price(w["near"])
        return n < w["target"], f"{n:,.2f}", p
    if kind == "in_stock":
        ok = p.in_stock()
        return ok, "in stock" if ok else "not in stock", p
    if kind in ("text_appears", "text_gone"):
        here = " ".join(w["text"].lower().split()) in p.flat().lower()
        # A broken or half-loaded page also lacks the words, so don't trust one much shorter than before.
        if kind == "text_gone" and not here and len(p.text) < w.get("size", 0) * 0.5:
            raise PageError("the page looks incomplete")
        return here == (kind == "text_appears"), f'"{w["text"]}" is {"" if here else "not "}on the page', p
    now = _snippet(p, w["near"])
    if "before" not in w:
        return False, "saved how it looks now", p
    if now == w["before"]:
        return False, "no change", p
    if len(now) < len(w["before"]) * 0.3:
        raise PageError("the page looks incomplete")
    old = set(w["before"].splitlines())
    new = [x for x in now.splitlines() if x not in old]
    return True, "new: " + " / ".join(new)[:300] if new else "something was removed", p


def describe(w):
    near = f' (after "{w["near"]}")' if w["near"] else ""
    return {"price_below": f"price below {w.get('target') or 0:,.2f}{near}", "in_stock": "back in stock",
            "text_appears": f'"{w["text"]}" appears', "text_gone": f'"{w["text"]}" disappears',
            "changes": f"any change{near}"}[w["kind"]]


def add(url, kind, target=None, text="", near="", name="", every_minutes=30):
    if kind not in KINDS:
        raise PageError("kind must be one of: " + ", ".join(KINDS))
    if kind == "price_below" and not (target and target > 0):
        raise PageError("price_below needs target, the price to go under")
    if kind.startswith("text_") and not text.strip():
        raise PageError(f"{kind} needs text, the words to look for")
    w = {"url": url.strip(), "kind": kind, "target": target, "text": text.strip(), "near": near.strip(),
         "every": max(MIN_MINUTES, min(int(every_minutes), 1440))}
    with lock:
        items = load()
        if len(items) >= MAX_WATCHES:
            raise PageError(f"there are already {MAX_WATCHES} watches; remove one first")
        if any(all(o[k] == w[k] for k in ("url", "kind", "target", "text", "near")) for o in items):
            raise PageError("that exact watch already exists")

    errors = []
    for w["browser"] in (False, True):      # plain first; run the page's scripts only if needed
        try:
            met, shows, p = look(w)
            # Words missing from a page that is built by scripts prove nothing: look again with the browser.
            if not w["browser"] and kind.startswith("text_") and text.lower() not in p.flat().lower():
                errors.append("the words aren't in the plain page")
                continue
            break
        except PageError as e:
            errors.append(str(e))
    else:
        raise PageError("I can't watch this page: " + max(errors, key=len))
    if met:
        return None, f"Not saved: it's already true. The page shows {shows} now."
    if kind == "changes":
        w["before"] = _snippet(p, w["near"])
        time.sleep(3)
        if look(w)[0]:
            raise PageError("this page changes on every visit (ads, clocks...). Set near= to words just before the part that matters, "
                            "or use another kind")
    w["size"] = len(p.text)
    w["name"] = (name.strip() or p.title or w["url"])[:100]
    now = time.time()
    w |= {"created": now, "checked": now, "last_ok": now, "shows": shows, "error": "", "told_trouble": False}
    with lock:
        items = load()
        w["id"] = max((o["id"] for o in items), default=0) + 1
        save(items + [w])
    return w, f"The page shows {shows} now."


def remove(wid):
    with lock:
        items = load()
        gone = [w for w in items if w["id"] == wid]
        if not gone:
            raise PageError(f"there is no watch {wid}")
        save([w for w in items if w["id"] != wid])
    return gone[0]


def update(wid, **changes):
    with lock:
        items = load()
        for w in items:
            if w["id"] == wid:
                w |= changes
        save(items)


def send(message):
    """Telegram, through Hermes's own sender. MEDIA: would make Hermes attach a file, so page text can't use it."""
    message = message.replace("MEDIA:", "MEDIA ")
    cmd = os.environ.get("JARVIS_WATCH_SEND", "docker exec -i -u hermes ods-hermes hermes send -q -t telegram -f -").split()
    try:
        r = subprocess.run(cmd, input=message.encode(), capture_output=True, timeout=90)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("Telegram failed: %s", type(e).__name__)
        return False
    if r.returncode:
        log.warning("Telegram failed, exit %s: %s", r.returncode, r.stderr.decode("utf-8", "replace")[-300:])
    return r.returncode == 0


def check(w):
    now = time.time()
    try:
        met, shows, _ = look(w)
        if met:                     # a second look, so a glitch doesn't use up the one message
            time.sleep(CONFIRM_SECONDS)
            met, shows, _ = look(w)
    except PageError as e:
        update(w["id"], checked=now, error=str(e)[:300])
        log.info("watch %s: %s", w["id"], e)
        if now - w["last_ok"] > TROUBLE_SECONDS and not w["told_trouble"]:
            if send(f"I haven't been able to read a page you're watching for a day: {w['name']}\n{str(e)[:200]}\n{w['url']}\n"
                    "I'll keep trying. Tell me to stop if you don't need it."):
                update(w["id"], told_trouble=True)
        return
    update(w["id"], checked=now, last_ok=now, shows=shows, error="", told_trouble=False)
    if not met:
        return
    with lock:                      # removed by the user while we were looking?
        if not any(o["id"] == w["id"] for o in load()):
            return
    when = datetime.now().strftime("%-I:%M %p")
    if send(f"Page watch: {w['name']}\nYou asked for: {describe(w)}\nNow: {shows} (checked {when})\n{w['url']}\nThis watch is done and deleted."):
        with lock:
            save([o for o in load() if o["id"] != w["id"]])
        log.info("watch %s fired and was deleted", w["id"])
    # If Telegram failed, the watch stays and is tried again at the next check.


def run_forever(tick=30):
    while True:
        try:
            for w in load():
                if time.time() - w["checked"] >= w["every"] * 60:
                    check(w)
        except Exception:
            log.exception("check loop")
        time.sleep(tick)
