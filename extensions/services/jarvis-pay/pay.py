"""Weekly pay check: matches one company's service requests to its payment notices, one Telegram message.

Only reads mail. No AI is involved: order numbers, dates and amounts come straight from the PDFs.
`pay.py --print` shows the message without sending or remembering anything.
"""

import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "jarvis-mail"))
import mail                                     # also makes jarvis-morning importable
from morning import send_or_retry

LEDGER = Path(os.environ.get("JARVIS_PAY_LEDGER", Path.home() / "ods/data/jarvis-pay/ledger.json"))
SETTLED = Path(os.environ.get("JARVIS_PAY_SETTLED", Path.home() / "ods/data/hermes/pay/settled.txt"))   # Jarvis adds order numbers here
DOMAIN = mail.SERVICE_DOMAIN
FIRST_DAYS = 90                                 # how far back the first run looks
LATE_DAYS = 21                                  # a job unpaid for longer than this is reported
PAGE = 30                                       # Gmail refuses bigger searches
WORK_DOMAIN = mail.WORK_DOMAIN
ORDER = rf"(?:{mail.ORDER}|\d+I-\d+)"           # service requests and the sister company's work orders
INVOICE_DAYS = 15                               # an invoice sent later than this is paid at the estimate only
MONEY = r"\(?-?\$[\d,]+\.\d\d\)?"


def money(text):
    value = float(re.sub(r"[^\d.]", "", text))
    return -value if "(" in text or "-" in text else value


def day(text):
    return dt.datetime.strptime(text, "%m/%d/%Y").date().isoformat()


def show(value):
    return f"-${-value:,.2f}" if value < 0 else f"${value:,.2f}"


def pretty(iso):
    d = dt.date.fromisoformat(iso)
    return f"{d:%b} {d.day}"


def read_payment(text):
    """The payment and its lines. Raises unless the lines add up to the company's own total."""
    head = re.search(rf"(\d{{1,2}}/\d{{1,2}}/\d{{4}}) +({MONEY}) +(\d+)\s*$", text, re.M)
    jobs, charges = {}, []
    for line in text[text.index("Amount Paid"):].splitlines()[1:]:
        amounts = re.findall(MONEY, line)
        if len(amounts) < 2:
            continue
        billed, paid = money(amounts[0]), money(amounts[-1])
        order = re.match(rf"\s*({ORDER})\b", line)
        if order:
            old = jobs.get(order[1], [0, 0])
            jobs[order[1]] = [round(old[0] + billed, 2), round(old[1] + paid, 2)]
        else:
            note = re.search(rf"{MONEY}\s+(\S.*?)\s+{MONEY}", line)
            charges.append([mail.one_line(note[1] if note else line.split()[0], 60), paid])
    total = money(head[2])
    # Charges are already taken out of one job's paid amount, so usually only the job lines add up to the total.
    lines = sum(p for _, p in jobs.values())
    if min(abs(lines - total), abs(lines + sum(c for _, c in charges) - total)) > 0.005:
        raise ValueError("lines don't add up")
    return {"date": day(head[1]), "total": total, "jobs": jobs, "charges": charges}


def search(words, start, end, read, domain=None):
    """Every match between two days, in slices small enough that none is cut off."""
    span = (end - start).days
    found = read("search", {"query": f"{words if domain == '' else f'from:{domain or DOMAIN} {words}'} after:{start:%Y/%m/%d} before:{end:%Y/%m/%d}", "max": PAGE})["threads"] if span <= 14 else None
    if found is not None and (len(found) < PAGE or span <= 1):
        return found
    middle = start + dt.timedelta(days=span // 2)
    return search(words, start, middle, read, domain) + search(words, middle, end, read, domain)


def from_company(m):
    address = re.search(r"<([^<>]+)>\s*$", m["from"])
    return (address[1] if address else m["from"]).strip().lower().endswith("@" + DOMAIN)


def update_orders(ledger, today, read):
    """The sister company's work orders, and which invoices it asked for. They pay only after an invoice."""
    if not WORK_DOMAIN:
        return
    start = dt.date.fromisoformat(ledger["orders_checked"]) - dt.timedelta(days=3) if ledger.get("orders_checked") else today - dt.timedelta(days=FIRST_DAYS)
    end, orders, read_already = today + dt.timedelta(days=1), ledger.setdefault("orders", {}), set(ledger.setdefault("order_mails", []))
    found = []
    for m in search('subject:"New Work Order"', start, end, read, WORK_DOMAIN):
        rows = read("readThread", {"account": m["account"], "threadId": m["threadId"]})["messages"] if int(m.get("messageCount") or 1) > 1 else [m]
        found += [x for x in rows if mail.work_order(x) and x["messageId"] not in read_already]
    for m in sorted(found, key=lambda m: m["date"]):                # the newest version of each job wins
        try:
            job = mail.read_order(mail.pdf_text(m, read) or "")
            old = orders.get(job["order"], {})
            orders[job["order"]] = {**old, "days": job["days"], "who": job["who"], "town": job["town"]}
        except ValueError:
            pass                                                    # its email alert already said it couldn't be read
        read_already.add(m["messageId"])
    for m in search('subject:"Invoice needed for payment"', start, end, read, ""):
        number = re.search(r"\bJob (\d+I)[ -](\d+)\b", m["subject"])
        mine = mail.from_self(m)
        if number and f"{number[1]}-{number[2]}" in orders and (mine or mail.address(m).endswith("@" + WORK_DOMAIN)):
            job = orders[f"{number[1]}-{number[2]}"]
            # The newest mail of the thread decides: a reply means the user answered, a bare reminder means they still wait.
            key = "invoice" if mine or re.match(r"\s*re:", m["subject"], re.I) else "asked"
            job[key] = max(job.get(key, ""), m["date"][:10])
    ledger["order_mails"], ledger["orders_checked"] = sorted(read_already), today.isoformat()


def order_report(ledger, today, done=()):
    """Work orders already done: invoices to send, and jobs whose payment can't be seen."""
    paid = {o for p in ledger["payments"].values() for o, (_, amount) in p.get("jobs", {}).items() if amount > 0}
    rows = sorted((j["days"][-1], o, j) for o, j in ledger.get("orders", {}).items() if j["days"] and j["days"][-1] < today.isoformat() and o not in paid and o not in done)
    out, invoices, waiting, recent = [], [], [], 0
    for d, o, j in rows:
        label = f"- {o}, {pretty(d)} ({', '.join(x for x in (j.get('who'), j.get('town')) if x)})"
        due = dt.date.fromisoformat(d) + dt.timedelta(days=INVOICE_DAYS)
        if not j.get("invoice") or j.get("asked", "") > j["invoice"]:
            if j.get("asked", "") > j.get("invoice", ""):
                invoices.append(f"{label}: they asked for it {pretty(j['asked'])}, due {pretty(due.isoformat())}")
                continue
            if due >= today:
                invoices.append(f"{label}: due {pretty(due.isoformat())}")
                continue
        if (today - dt.date.fromisoformat(d)).days > LATE_DAYS:
            waiting.append(label + (f": you answered their invoice request {pretty(j['invoice'])}" if j.get("invoice") else ": no invoice in your email"))
        else:
            recent += 1
    if invoices:
        out += ["", "Work orders with no invoice in your email (sent in their app? Then ignore this):"] + invoices[:10]
    if waiting:
        out += ["", f"Work orders done over {LATE_DAYS // 7} weeks ago, payment not seen:"] + waiting[:15]
    if recent:
        out += ["", f"Work orders in the normal wait: {recent}."]
    return out


def blank_notices(ledger, since):
    return [f"Payment notice {n} ({pretty(d)}) {ledger['payments'][n]['problem']}, so a job could be on it."
            for d, n in sorted((p["date"], n) for n, p in ledger["payments"].items() if "problem" in p and p["date"] >= since)[-3:]]


def update(ledger, today, read):
    """Bring the ledger up to date. Returns the new payment numbers."""
    start = dt.date.fromisoformat(ledger["checked"]) - dt.timedelta(days=3) if ledger.get("checked") else today - dt.timedelta(days=FIRST_DAYS)
    end = today + dt.timedelta(days=1)
    jobs, payments = ledger.setdefault("jobs", {}), ledger.setdefault("payments", {})
    newest = {}
    for m in search('subject:"Service Request for"', start, end, read):
        order = re.match(rf"\s*Service Request for ({ORDER})\b", m["subject"], re.I)
        if order and from_company(m) and (order[1] not in newest or m["date"] > newest[order[1]]["date"]):
            newest[order[1]] = m
    for order, m in sorted(newest.items()):
        job = jobs.setdefault(order, {})
        if job.get("mail") == m["messageId"]:
            continue
        job["canceled"] = bool(re.search(r"\bcancell?ed\b", m["subject"], re.I))
        if not job["canceled"]:
            try:
                found = mail.read_request(mail.pdf_text(m, read) or "")
                job.update(date=found["days"][-1], who=found["who"], town=found["town"], guessed=False)
            except ValueError:
                job.update(date=m["date"][:10], guessed=True)       # the day it was sent is close enough to keep watching it
        job["mail"] = m["messageId"]
    new = []
    for m in search(f'subject:"{ledger["payment_subject"]}"', start, end, read):
        number = re.search(r"(\d{4,})\s*$", m["subject"])
        if not number or not from_company(m) or number[1] in payments:
            continue
        text = mail.pdf_text(m, read)
        try:
            payments[number[1]] = read_payment(text) if text else {"date": m["date"][:10], "problem": "came without its list of jobs"}
        except (ValueError, TypeError):
            payments[number[1]] = {"date": m["date"][:10], "problem": "couldn't be read"}
        new.append(number[1])
    update_orders(ledger, today, read)
    ledger["checked"] = today.isoformat()
    return new


def settled():
    return set(re.findall(ORDER, SETTLED.read_text().upper())) if SETTLED.exists() else set()


def unpaid(ledger, today, done=()):
    """(late, waiting): jobs whose day has passed with no payment, oldest first."""
    paid = {o for p in ledger["payments"].values() for o, (_, amount) in p.get("jobs", {}).items() if amount > 0}
    rows = sorted((j["date"], o) for o, j in ledger["jobs"].items()
                  if j.get("date") and not j["canceled"] and o not in paid and o not in done and j["date"] < today.isoformat())
    late = [o for d, o in rows if (today - dt.date.fromisoformat(d)).days > LATE_DAYS]
    return late, [o for _, o in rows if o not in late]


def compose(ledger, new, today, done=(), first=False):
    pays, jobs = [ledger["payments"][n] | {"n": n} for n in new], ledger["jobs"]
    good = sorted((p for p in pays if "total" in p), key=lambda p: p["date"])
    count = sum(len(p["jobs"]) for p in good)
    since = f"in the last {FIRST_DAYS} days" if first else "since the last check"
    out = ["Your weekly pay check:", ""]
    out.append(f"Paid {since}: {show(sum(p['total'] for p in good))} for {count} job{'s' * (count != 1)}." if good else f"No payment notice {since}.")
    charges = [c for p in good for c in p["charges"]]
    if charges:
        out.append(f"They took off {show(-sum(a for _, a in charges))} in charges: " + "; ".join(n for n, _ in charges[:4]) + ".")
    for p in good:
        short = sum(b - a for b, a in p["jobs"].values()) + sum(a for _, a in p["charges"])
        if short > 0.005:
            out.append(f"Payment {p['n']} is {show(short)} less than they billed: " +
                       ", ".join(f"{o} ({show(a)} of {show(b)})" for o, (b, a) in p["jobs"].items() if a < b) + ".")
    late, waiting = unpaid(ledger, today, done)
    if late:
        out += ["", f"No payment found after more than {LATE_DAYS // 7} weeks:"]
        for o in late[:15]:
            j = jobs[o]
            place = ", ".join(x for x in (j.get("who"), j.get("town")) if x)
            out.append(f"- {o}, {'around ' * bool(j.get('guessed'))}{pretty(j['date'])}" + (f" ({place})" if place else ""))
        if len(late) > 15:
            out.append(f"- and {len(late) - 15} more")
    else:
        out += ["", "No late payments."]
    work = order_report(ledger, today, done)
    out += work
    unseen = [w.split(",")[0][2:] for w in work if w.startswith("- ")]
    if late or unseen:
        days = [jobs[o]["date"] for o in late] + [ledger["orders"][o]["days"][-1] for o in unseen]
        out += [""] * bool(work) + blank_notices(ledger, min(days))
        out += ["", f'Already paid, or not a job you did? Tell me "{(late + unseen)[0]} is settled" and I\'ll stop listing it.']
    if waiting:
        out += ["", f"Still in the normal wait: {len(waiting)} job{'s' * (len(waiting) != 1)}, oldest from {pretty(jobs[waiting[0]]['date'])}."]
    return "\n".join(out)


def save(ledger):
    LEDGER.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = LEDGER.with_suffix(".tmp")
    tmp.write_text(json.dumps(ledger, indent=1))
    tmp.chmod(0o600)
    tmp.replace(LEDGER)


def gently(tool, ask, waits=(20, 40, 60)):
    """Gmail limits how fast it can be read: pause between calls, and wait and retry when it says 403 or 429."""
    for wait in (*waits, None):
        time.sleep(1)
        try:
            return mail.gmail(tool, ask)
        except mail.MailError as e:
            if e.sign_in or wait is None or not re.search(r"\b(403|429)\b", str(e)):
                raise
        time.sleep(wait)


def load():
    return json.loads(LEDGER.read_text()) if LEDGER.exists() else {}


def main(today=None, read=gently, send=send_or_retry):
    today = today or dt.date.today()
    show_only = "--print" in sys.argv
    subject = (json.loads(mail.SETTINGS.read_text()) if mail.SETTINGS.exists() else {}).get("payment_subject")
    if not DOMAIN or not subject:
        print("service_request_domain and payment_subject are not set in the jarvis-mail settings", file=sys.stderr)
        return 2
    ledger = {**load(), "payment_subject": subject}
    first = not ledger.get("checked")
    try:
        new = update(ledger, today, read)
    except mail.MailError as e:
        print(e, file=sys.stderr)
        if show_only:
            return 1
        old = load()                            # nothing from the failed run is kept, so the next one reads it all again
        fails = old.get("fails", 0) + 1
        if e.sign_in or fails >= 3:             # systemd tries again every hour until this gives up for the week
            send("I couldn't do your weekly pay check. " + ("Google needs you to sign in again: open Executor, go to the Gmail app's Accounts tab "
                 "and reconnect." if e.sign_in else f"Reason: {e}.") + " I'll include this week in the next one.")
            save({**old, "fails": 0})
            return 0
        save({**old, "fails": fails})
        return 1
    text = compose(ledger, new, today, settled(), first)
    if show_only:
        print(text)
        return 0
    if not send(text):
        return 1
    save({**ledger, "fails": 0})
    print(f"{len(new)} payments, {len(ledger['jobs'])} jobs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
