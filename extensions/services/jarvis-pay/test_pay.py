"""Offline checks with made-up jobs: python3 test_pay.py"""
import base64
import datetime as dt
import sys

import pay

pay.DOMAIN = "jobs.example"
TODAY = dt.date(2026, 12, 30)


def request(order, when, who="PAT LEE", town="Elmira"):
    return f"Service Request   Revised\nOrder #: {order}\nCustomer: {who}            Trust\n12/1/2026 09:00 AM\nCustomer:      Contact:\n1 MAIN ST\n{town}, NY 10002\n12/1/2026 3:26:18 PM  updated\nDescription   Service Date   Solid   Status\nService Call      {when}      Authorized\nGlass (3 x 2)      {when}   N   Authorized"


def notice(total, *lines, n="500", date="12/29/2026"):
    rows = "\n".join(f"{o}   NAME   {date}   {b}   {note}   {p}" for o, b, p, note in lines)
    return f"Vendor   Payment Date   Payment Amount   Payment No.\n1   ME   {date}      {total} {n}\nOrder   Amount   Sub Invoice   Amount Paid\n{rows}\n000000000036\n"


def mailbox(items):
    """items: (date, subject, pdf text or None, sender)"""
    log = []
    def read(tool, ask):
        log.append(tool)
        if tool == "search":
            q = ask["query"]; a, b = (q.split(k)[1][:10].replace("/", "-") for k in ("after:", "before:")); s = q.split('"')[1]
            hits = [{"account": "me", "messageId": str(i), "from": x[3], "subject": x[1], "date": x[0] + "T10:00:00Z"} for i, x in enumerate(items) if a <= x[0] < b and s in x[1]]
            return {"threads": hits[::-1][:ask["max"]]}
        if tool == "readMessage":
            return {"attachments": [{"filename": "a.pdf", "attachmentId": "x"}] if items[int(ask["messageId"])][2] else []}
        return {"base64": base64.urlsafe_b64encode(items[int(ask["messageId"])][2].encode()).decode().rstrip("=")}
    return read, log


class FakePdf:                                  # the made-up PDFs are plain text already
    def __init__(self, data): self.stdout = data


pay.mail.subprocess.run = lambda cmd, input, **k: FakePdf(input)
A = "Boss <a@jobs.example>"
items = [("2026-11-20", "Service Request for M10001-D", request("M10001-D", "11/25/2026"), A),
         ("2026-11-21", "Service Request for M10002-O", request("M10002-O", "11/26/2026"), A),
         ("2026-11-22", "Service Request for M10003-D", request("M10003-D", "11/27/2026"), A),
         ("2026-11-23", "Service Request for M10003-D (Revised) (CANCELED)", None, A),
         ("2026-12-10", "Service Request for M10004-D", request("M10004-D", "12/12/2026"), A),
         ("2026-12-11", "Service Request for M10004-D (Revised)", request("M10004-D", "12/20/2026"), A),
         ("2026-12-29", "Service Request for M10005-D", request("M10005-D", "1/4/2027"), A),
         ("2026-11-20", "Service Request for M66666-D", request("M66666-D", "11/25/2026"), "Fake <a@jobs.example.evil.com>"),
         ("2026-12-28", "Pay Dept - 499", None, A),
         ("2026-12-29", "Pay Dept - 5000", notice("$139.00", ("M10002-O", "$150.00", "$139.00", ""), ("FEE-", "($11.00)", "($11.00)", "INV1 - MAY26"), n="5000"), A),
         ("2026-12-29", "Pay Dept - 5001", None, A)]
read, log = mailbox(items)
L = {"payment_subject": "Pay Dept"}
new = pay.update(L, TODAY, read)
assert new == ["5001", "5000"] or sorted(new) == ["5000", "5001"], new
assert set(L["jobs"]) == {"M10001-D", "M10002-O", "M10003-D", "M10004-D", "M10005-D"} and L["jobs"]["M10003-D"]["canceled"]
assert L["jobs"]["M10004-D"]["date"] == "2026-12-20" and L["jobs"]["M10001-D"]["who"] == "PAT LEE" and L["jobs"]["M10001-D"]["town"] == "Elmira"
assert pay.unpaid(L, TODAY) == (["M10001-D"], ["M10004-D"])                    # paid, canceled and future jobs are left out
text = pay.compose(L, new, TODAY, first=True)
for want in ("$139.00 for 1 job.", "$11.00 in charges: INV1 - MAY26", "- M10001-D, Nov 25 (PAT LEE, Elmira)", "5001 (Dec 29) came without", "1 job, oldest from Dec 20"):
    assert want in text, (want, text)
assert "less than they billed" not in text                                     # the charge explains the difference
assert "No late payments." in pay.compose(L, [], TODAY, {"M10001-D"}) and "No payment notice" in pay.compose(L, [], TODAY)
# the next run reads only what is new, and a late payment clears the job
items.append(("2026-12-30", "Pay Dept - 5002", notice("$90.00", ("M10001-D", "$100.00", "$90.00", ""), n="5002"), A)); log.clear()
new = pay.update(L, TODAY, read)
assert new == ["5002"] and log.count("attachment") == 1 and pay.unpaid(L, TODAY)[0] == []
assert "$10.00 less than they billed: M10001-D ($90.00 of $100.00)" in pay.compose(L, new, TODAY)
# work orders of the sister company: newest version wins, two jobs in one thread, invoices asked for and answered
pay.WORK_DOMAIN = pay.mail.WORK_DOMAIN = "orders.example"
def order(o, d): return f"Team   {o}   PAT LEE   12/1/2026 9:00 AM\nElmira, NY 10002\nProject Tasks\nLabor   work   {d}   10:00 AM\nRequired Tools/Equipment"
W, ME = "t@orders.example", "Me <me@me.example>"
thread = {"t1": [("a", order("901I-1", "11/20/2026")), ("b", order("901I-2", "12/22/2026"))], "t2": [("c", order("7I-3", "12/1/2026"))], "t3": [("d", order("7I-3", "12/28/2026"))], "t4": [("e", order("7I-4", "1/5/2027"))]}
texts = {i: x for v in thread.values() for i, x in v}
def mails(t, date): return [{"account": "me@me.example", "messageId": i, "threadId": t, "from": W, "subject": "New Work Order - 1", "date": date + "T10:00:00Z"} for i, _ in thread[t]]
asked = [("901I 1", ME, "Re: ", "2026-11-28"), ("7I 3", W, "", "2026-12-29"), ("901I 2", "x@evil.example", "", "2026-12-29")]
def read3(tool, ask):
    if tool == "search":
        q = ask["query"]; a, b = (q.split(k)[1][:10].replace("/", "-") for k in ("after:", "before:"))
        if "New Work" in q: rows = [{**mails(t, d)[-1], "messageCount": len(thread[t])} for t, d in (("t1", "2026-11-18"), ("t2", "2026-11-25"), ("t3", "2026-12-20"), ("t4", "2026-12-28"))]
        elif "Invoice" in q: rows = [{"account": "me@me.example", "messageId": n, "from": f, "subject": f"{re}Pure Job {n}, Invoice needed for payment", "date": d + "T10:00:00Z"} for n, f, re, d in asked]
        else: rows = []
        return {"threads": [r for r in rows if a <= r["date"][:10] < b]}
    if tool == "readThread": return {"messages": mails(ask["threadId"], "2026-11-18")}
    if tool == "readMessage": return {"attachments": [{"filename": "a.pdf", "attachmentId": "x"}]}
    return {"base64": base64.b64encode(texts[ask["messageId"]].encode()).decode()}
O = {"payment_subject": "Pay Dept", "payments": {"5001": {"date": "2026-12-16", "problem": "came without its list of jobs"}}}
pay.update(O, TODAY, read3)
assert {o: j["days"] for o, j in O["orders"].items()} == {"901I-1": ["2026-11-20"], "901I-2": ["2026-12-22"], "7I-3": ["2026-12-28"], "7I-4": ["2027-01-05"]}
text = pay.compose(O, [], TODAY)
for want in ("- 7I-3, Dec 28 (PAT LEE, Elmira): they asked for it Dec 29, due Jan 12", "- 901I-2, Dec 22 (PAT LEE, Elmira): due Jan 6", "- 901I-1, Nov 20 (PAT LEE, Elmira): you answered their invoice request Nov 28", "5001 (Dec 16)", '"901I-2 is settled"'):
    assert want in text, (want, text)
assert "7I-4" not in text and "901I-1" not in pay.compose(O, [], TODAY, {"901I-1"})
O["payments"]["6000"] = {"date": "2026-12-20", **{"total": 90.0, "charges": [], "jobs": pay.read_payment(notice("$90.00", ("901I-1", "$90.00", "$90.00", "")))["jobs"]}}
assert "901I-1" not in pay.compose(O, [], TODAY)                               # a notice that does list it settles it
pay.WORK_DOMAIN = ""
# a payment that doesn't add up is never counted
for bad in (notice("$200.00", ("M10001-D", "$90.00", "$90.00", "")), "Amount Paid nothing here", ""):
    try: pay.read_payment(bad); raise SystemExit("accepted a bad notice")
    except (ValueError, TypeError): pass
# busy weeks are split so nothing is cut off
busy = [("2026-12-%02d" % (d % 28 + 1), f"Service Request for M2{d:04}-D (CANCELED)", None, A) for d in range(200)]
read, _ = mailbox(busy); L2 = {"payment_subject": "Pay Dept"}; pay.update(L2, TODAY, read); assert len(L2["jobs"]) == 200
# failures: nothing kept, told once after three tries or at once for a sign-in
saved, sent = [], []
pay.save, pay.load = saved.append, lambda: saved[-1] if saved else {"checked": "2026-12-20", "jobs": {}, "payments": {}}
pay.mail.SETTINGS = type("S", (), {"exists": lambda s: True, "read_text": lambda s: '{"payment_subject": "Pay Dept"}'})()
def broken(tool, ask): raise pay.mail.MailError("down")
sys.argv = ["pay.py"]
assert [pay.main(TODAY, broken, lambda t: sent.append(t) or True) for _ in range(3)] == [1, 1, 0] and len(sent) == 1 and saved[-1]["checked"] == "2026-12-20"
read, _ = mailbox(items); n = len(saved)
assert pay.main(TODAY, read, lambda t: False) == 1 and len(saved) == n           # not delivered: not remembered
assert pay.main(TODAY, read, lambda t: True) == 0 and saved[-1]["checked"] == "2026-12-30"
# Gmail's speed limit is waited out, other errors are not
real, pay.time.sleep = pay.mail.gmail, lambda s: None
answers = [pay.mail.MailError("failed with status 403"), pay.mail.MailError("status 429"), {"ok": 1}]
def limited(tool, ask):
    a = answers.pop(0)
    if isinstance(a, Exception): raise a
    return a
pay.mail.gmail = limited
assert pay.gently("search", {}) == {"ok": 1}
answers = [pay.mail.MailError("down"), {"ok": 1}]
try: pay.gently("search", {}); raise SystemExit("retried the wrong error")
except pay.mail.MailError: pass
print("all good")
