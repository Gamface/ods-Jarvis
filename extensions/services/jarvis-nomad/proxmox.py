"""The user's Proxmox server: look at it, and start, shut down or restart its machines.

Uses its own limited Proxmox user (see proxmox-setup.sh), so Proxmox itself refuses anything else.
The server's certificate is remembered at setup and checked before the key is sent.
"""

import hashlib
import http.client
import json
import os
import socket
import ssl
import time
import urllib.parse
from pathlib import Path

HOST, PORT = os.environ.get("PROXMOX_ADDRESS", "127.0.0.1:8006").rsplit(":", 1)
KEY_FILE = Path(os.environ.get("PROXMOX_KEY_FILE", "~/ods/data/jarvis-nomad/proxmox.json")).expanduser()
SETUP = str(Path(__file__).with_name("proxmox-setup.sh"))
ACTIONS = {"start": "start", "shutdown": "shutdown", "restart": "reboot"}


def fingerprint(host=HOST, port=PORT):
    ctx = ssl._create_unverified_context()
    with socket.create_connection((host, int(port)), timeout=8) as s, ctx.wrap_socket(s) as t:
        return hashlib.sha256(t.getpeercert(True)).hexdigest()


def _call(method, path, _key=None, **data):
    try:
        key = _key or json.loads(KEY_FILE.read_text())
    except (OSError, ValueError):
        raise ValueError(f"Proxmox isn't connected yet: the user has to run {SETUP} once on this computer") from None
    c = http.client.HTTPSConnection(HOST, int(PORT), timeout=20, context=ssl._create_unverified_context())
    try:
        c.connect()
        if hashlib.sha256(c.sock.getpeercert(True)).hexdigest() != key["fingerprint"]:
            raise ValueError(f"Proxmox's certificate changed, so the key was not sent. If the user renewed it, they run {SETUP} again")
        c.request(method, "/api2/json" + urllib.parse.quote(path), body=urllib.parse.urlencode(data) if method == "POST" else None,
                  headers={"Authorization": f"PVEAPIToken={key['id']}={key['secret']}",
                           "Content-Type": "application/x-www-form-urlencoded"})
        r = c.getresponse()
        body = r.read()
        if r.status == 401:
            raise ValueError(f"Proxmox refused the key (deleted or expired). The user can make a new one and run {SETUP}")
        if r.status == 403:
            raise ValueError("Jarvis's Proxmox user isn't allowed to do that")
        if r.status >= 400:
            raise ValueError(f"Proxmox answered {r.status} {r.reason}")
        return json.loads(body)["data"]
    except (OSError, http.client.HTTPException) as e:
        raise ValueError(f"Can't reach Proxmox ({type(e).__name__}): the server may be off, the Ethernet cable out, "
                         "or the proxmox-link service stopped") from None
    finally:
        c.close()


def _gb(n):
    return f"{(n or 0) / 2**30:.1f}"


def _time(s):
    d, h, m = int(s or 0) // 86400, int(s or 0) % 86400 // 3600, int(s or 0) % 3600 // 60
    return f"{d} d {h} h" if d else f"{h} h {m} min"


def _guests():
    return sorted((g for g in _call("GET", "/cluster/resources") if g["type"] in ("qemu", "lxc")), key=lambda g: g["vmid"])


def _guest(name):
    want, all_ = str(name).strip().lower(), _guests()
    hits = [g for g in all_ if want in (str(g["vmid"]), (g.get("name") or "").lower())] or \
           [g for g in all_ if want and want in (g.get("name") or "").lower()]
    if len(hits) == 1:
        return hits[0]
    listed = "; ".join(f"{g['vmid']} {g.get('name')}" for g in (hits or all_))
    raise ValueError(("Which one? " if hits else f"No machine '{name}'. Machines: ") + (listed or "none"))


def _line(g):
    kind = "container" if g["type"] == "lxc" else "VM"
    if g.get("template"):
        return f"- {g['vmid']} {g.get('name')} ({kind} template)"
    run = g.get("status") == "running"
    return f"- {g['vmid']} {g.get('name')} ({kind}): {g.get('status')}" + (
        f", up {_time(g.get('uptime'))}, processor {100 * (g.get('cpu') or 0):.0f}%, memory {_gb(g.get('mem'))} of {_gb(g.get('maxmem'))} GB" if run else "")


def status(machine=""):
    if machine:
        g = _guest(machine)
        base = f"/nodes/{g['node']}/{g['type']}/{g['vmid']}"
        out = [_line(g).lstrip("- "), f"On {g['node']}. {g.get('maxcpu')} processor cores, disk {_gb(g.get('maxdisk'))} GB"]
        conf = _call("GET", base + "/config")
        out.append("Starts by itself with the server: " + ("yes" if conf.get("onboot") else "no"))
        if conf.get("description"):
            out.append("Notes: " + str(conf["description"])[:400])
        snaps = [s["name"] for s in _call("GET", base + "/snapshot") if s["name"] != "current"]
        out.append("Snapshots: " + (", ".join(snaps[:15]) or "none"))
        return "\n".join(out)
    everything = _call("GET", "/cluster/resources")
    out = []
    for n in (x for x in everything if x["type"] == "node"):
        out.append(f"Server {n['node']}: {n.get('status')}" + (
            f", up {_time(n.get('uptime'))}, processor {100 * (n.get('cpu') or 0):.0f}% of {n.get('maxcpu')} cores, "
            f"memory {_gb(n.get('mem'))} of {_gb(n.get('maxmem'))} GB" if n.get("status") == "online" else ""))
    for s in (x for x in everything if x["type"] == "storage"):
        full = f"{_gb(s.get('disk'))} of {_gb(s.get('maxdisk'))} GB used" if s.get("maxdisk") else s.get("status")
        out.append(f"Storage {s['storage']}: {full}")
    guests = sorted((g for g in everything if g["type"] in ("qemu", "lxc")), key=lambda g: g["vmid"])
    return "\n".join(out + ([_line(g) for g in guests] or ["No machines yet."]))


def power(machine, action, confirmed=False):
    if action not in ACTIONS:
        raise ValueError("action must be start, shutdown or restart. Forced stops are for the user, in Proxmox")
    g = _guest(machine)
    name, running = f"{g['vmid']} {g.get('name')}", g.get("status") == "running"
    if g.get("template"):
        raise ValueError(f"{name} is a template, it can't run")
    if action == "start" and running:
        return f"{name} is already running."
    if action != "start" and not running:
        return f"{name} isn't running ({g.get('status')})."
    if action != "start" and confirmed is not True:
        return f"NOT DONE. Ask the user first: {action} {name}, up {_time(g.get('uptime'))}? Anything using it stops working."
    task = _call("POST", f"/nodes/{g['node']}/{g['type']}/{g['vmid']}/status/{ACTIONS[action]}")
    end = time.monotonic() + 60
    while time.monotonic() < end:
        time.sleep(1.5)
        t = _call("GET", f"/nodes/{g['node']}/tasks/{task}/status")
        if t.get("status") == "stopped":
            if t.get("exitstatus") == "OK":
                return f"{name}: {action} done."
            raise ValueError(f"{name}: {action} didn't work: {t.get('exitstatus')}")
    return f"{name}: {action} is still going after a minute. Check again with proxmox_status."


def setup(secret, token_id="jarvis@pve!jarvis"):
    """Check a new key and save it. Refuses a key that can do more than it should."""
    key = {"id": token_id, "secret": secret, "fingerprint": fingerprint()}
    rights = {p for r in _call("GET", "/access/permissions", _key=key).values() for p in r}
    extra = rights - {"VM.Audit", "VM.PowerMgmt", "Datastore.Audit", "Sys.Audit"}
    if extra:
        raise ValueError(f"That key can do too much ({', '.join(sorted(extra)[:6])}). Nothing was saved")
    if "VM.Audit" not in rights:
        raise ValueError("The key works but has no rights yet. Run all four commands in Proxmox. Nothing was saved")
    new = KEY_FILE.with_suffix(".new")
    fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(key, f)
    os.replace(new, KEY_FILE)
