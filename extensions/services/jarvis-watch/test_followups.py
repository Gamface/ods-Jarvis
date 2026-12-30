"""Offline checks with made-up mail: python3 test_followups.py"""
import json, os, tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
os.environ["JARVIS_FOLLOWUP_STATE"] = tempfile.mkdtemp() + "/f.json"
import followups as f

T = date.today()
def ago(d): return (datetime.now(timezone.utc) - timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
def m(i, days, labels=("SENT",), to="Pat <pat@example.com>"):
    return {"account": "me@example.com", "messageId": f"m{i}", "threadId": f"t{i}", "from": "me@example.com", "to": to,
            "subject": f"Subject {i}", "snippet": "", "date": ago(days), "labels": list(labels)}

def go(state, mails, yes=(), day=T, newest=None, found=(), ok=True):
    log = {"sent": [], "judged": 0}
    def read(tool, ask):
        if tool == "search":
            return {"threads": mails if ask["query"].startswith("in:sent") else list(found)}
        if tool == "readThread": return {"messages": [{"messageId": newest}]}
        return {"body": "body of " + ask["messageId"]}
    def ask(messages):
        parts = messages[1]["content"].split("EMAIL ")[1:]; log["judged"] += len(parts)
        assert "To: " in parts[0] and "SENT" in messages[0]["content"]
        return json.dumps([{"n": n, "important": any(p.rstrip().endswith("body of " + y) for y in yes), "why": "the invoice"} for n, p in enumerate(parts, 1)])
    try: log["result"] = f.check(state, day, read, ask, lambda t: log["sent"].append(t) or ok)
    except f.mail.MailError as e: log["error"] = str(e)
    return log

# sent mail: old enough, unanswered and expecting a reply
s = f.load()
r = go(s, [m(1, 5), m(2, 5), m(3, 1), m(4, 5, ("INBOX",)), m(5, 5, to="me@example.com")], {"m1", "m3"})
assert r["judged"] == 2 and len(r["sent"]) == 1 and "Subject 1" in r["sent"][0] and "Subject 2" not in r["sent"][0]
assert [i["message"] for i in s["items"]] == ["m1"]
r = go(s, [m(1, 5), m(2, 5)], {"m1", "m2"});                    assert not r["sent"] and not r["judged"]     # not twice
s2 = json.loads(json.dumps(s)); r = go(s2, [m(1, 12)], day=T + timedelta(7)); assert "last reminder" in r["sent"][0] and not s2["items"]
r = go(s2, [m(1, 13)], {"m1"}, day=T + timedelta(8));           assert not r["sent"]
s2 = json.loads(json.dumps(s)); r = go(s2, [], newest="m1", day=T + timedelta(7)); assert r["sent"]          # out of the window, still unanswered
s2 = json.loads(json.dumps(s)); r = go(s2, [m(1, 12, ("INBOX",))], newest="x9", day=T + timedelta(7)); assert not r["sent"] and not s2["items"]   # answered
# told by the user
i = f.add("Sam", "the contract", 2, email="sam@example.com");   s = f.load()
assert not go(s, [])["sent"]
r = go(s, [], day=T + timedelta(2), found=[m(9, 0)]);           assert "Sam: the contract" in r["sent"][0] and "emailed you since then: Subject 9" in r["sent"][0]
s = f.load(); r = go(s, [], day=T + timedelta(2), ok=False);    assert "Telegram" in r["error"] and s["items"][0]["nudges"] == 0
assert f.later(i["id"], 5)["due"] == (T + timedelta(5)).isoformat()
for bad in (("", "x"), ("Sam", "x", 0), ("Sam", "x", 3, "2020-01-01"), ("Sam", "x", 3, "", "a@b.co OR in:inbox")):
    try: f.add(*bad); raise SystemExit(f"accepted {bad}")
    except ValueError: pass
f.done(i["id"]); assert not f.load()["items"]
f.add("Lee", "keys", 1); st = f.load(); assert f.check(st, T + timedelta(1), None, None, lambda t: True, use_mail=False) == "reminded about 1"
print("all checks passed")
