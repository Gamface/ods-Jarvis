"""The user's Homebox inventory. There is no delete here on purpose: a Homebox key can do everything its owner can."""

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

URL = os.environ.get("HOMEBOX_URL", "http://127.0.0.1:8470").rstrip("/")
KEY_FILE = Path(os.environ.get("HOMEBOX_KEY_FILE", "~/ods/data/jarvis-nomad/homebox.key")).expanduser()
SETUP = str(Path(__file__).with_name("homebox-setup.sh"))
DETAILS = {"manufacturer": "Maker", "modelNumber": "Model", "serialNumber": "Serial", "purchaseFrom": "Bought from",
           "purchaseDate": "Bought", "purchasePrice": "Price", "warrantyExpires": "Warranty until", "warrantyDetails": "Warranty",
           "notes": "Notes"}


def _call(method, path, body=None, **query):
    try:
        key = KEY_FILE.read_text().strip()
    except OSError:
        key = ""
    if not key:
        raise ValueError(f"Homebox isn't connected yet: the user has to run {SETUP} once on this computer with a Homebox API key")
    q = {k: v for k, v in query.items() if v not in (None, "", [])}
    req = urllib.request.Request(f"{URL}/api/v1{path}" + ("?" + urllib.parse.urlencode(q, doseq=True) if q else ""), method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = r.read()
            return json.loads(data) if data else None
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise ValueError(f"Homebox refused the key (expired or deleted). The user can make a new one and run {SETUP}") from None
        raise ValueError(f"Homebox answered {e.code}: {e.read(300).decode('utf-8', 'replace')}") from None
    except (urllib.error.URLError, TimeoutError) as e:
        raise ValueError(f"Homebox isn't answering (container nomad_homebox): {e}") from None


def _is_place(e):
    return bool((e.get("entityType") or {}).get("isLocation"))


def _all(q="", parents=None):
    out, page = [], 1
    while page <= 20:
        r = _call("GET", "/entities", q=q, page=page, pageSize=100, parentIds=parents)
        items = r.get("items") or []
        out += items
        if len(items) < 100:
            break
        page += 1
    return out


def _places():
    """{id: "Garage / Shelf 2"}"""
    out = {}

    def walk(nodes, above):
        for n in nodes or []:
            path = f"{above} / {n['name']}" if above else n["name"]
            out[n["id"]] = path
            walk(n.get("children"), path)
    walk(_call("GET", "/entities/tree", withItems="false"), "")
    return out


def _place(name):
    places, want = _places(), name.strip().lower()
    for test in (lambda p: p.lower() == want, lambda p: p.split(" / ")[-1].lower() == want, lambda p: want in p.lower()):
        hits = [i for i, p in places.items() if test(p)]
        if len(hits) == 1:
            return hits[0], places[hits[0]]
        if hits:
            raise ValueError("Which one? " + "; ".join(places[i] for i in hits[:8]))
    raise ValueError(f"No location '{name}'. Locations: " + ("; ".join(list(places.values())[:40]) or "none yet"))


def _item(name):
    found = [e for e in _all(q=name) if not _is_place(e)]
    exact = [e for e in found if e["name"].lower() == name.strip().lower() or e.get("assetId") == name.strip()]
    hits = exact or found
    if not hits:
        raise ValueError(f"Nothing called '{name}' in the inventory")
    if len(hits) > 1:
        places = _places()
        raise ValueError("Which one? " + "; ".join(
            f"{e['name']} (asset {e.get('assetId')}, in {places.get((e.get('parent') or {}).get('id'), 'no location')})" for e in hits[:8]))
    return _call("GET", f"/entities/{hits[0]['id']}")


def _line(e, places):
    where = places.get((e.get("parent") or {}).get("id"), "no location")
    return f"- {e['name']} x{e.get('quantity') or 0:g}, in {where}" + (f". {e['description'][:100]}" if e.get("description") else "")


def find(query="", location="", limit=15):
    places = _places()
    parents = None
    if location:
        _, path = _place(location)
        parents = [i for i, p in places.items() if p == path or p.startswith(path + " / ")]
    items = [e for e in _all(query, parents) if not _is_place(e) and not e.get("archived")]
    if not items and len(query.split()) > 1:       # any of the words
        seen = {}
        for w in query.split():
            seen.update({e["id"]: e for e in _all(w, parents) if len(w) > 2 and not _is_place(e) and not e.get("archived")})
        items = list(seen.values())
    if not items:
        empty = not any(not _is_place(e) for e in _all())
        return ("The inventory has no items yet" if empty else "Nothing found") + ". Locations: " + ("; ".join(list(places.values())[:40]) or "none yet")
    items.sort(key=lambda e: e["name"].lower())
    more = f"\n...and {len(items) - limit} more; narrow it down." if len(items) > limit else ""
    head = "" if query or location else f"{len(items)} items in {len(places)} locations: {'; '.join(list(places.values())[:40])}\n"
    return head + "\n".join(_line(e, places) for e in items[:limit]) + more


def show(name):
    e, places = _item(name), _places()
    out = [_line(e, places).lstrip("- "), f"Asset ID: {e.get('assetId')}"]
    for k, label in DETAILS.items():
        v = e.get(k)
        if v and not str(v).startswith("0001-"):
            out.append(f"{label}: {str(v)[:10] if k in ('purchaseDate', 'warrantyExpires') else v}")
    out += [f"{f.get('name')}: {f.get('textValue') or f.get('numberValue') or f.get('booleanValue')}" for f in e.get("fields") or []]
    if e.get("tags"):
        out.append("Tags: " + ", ".join(t["name"] for t in e["tags"]))
    out.append(f"Page: {URL}/item/{e['id']}")
    return "\n".join(out)


def add(name, location, quantity=1, description="", new_location=False):
    name = name.strip()
    if not name:
        raise ValueError("Give it a name")
    if new_location:
        if any(p.lower() == location.strip().lower() for p in _places().values()):
            raise ValueError(f"'{location}' already exists")
        kind = next(t for t in _call("GET", "/entity-types") if t["isLocation"])
        pid = _call("POST", "/entities", {"name": location.strip(), "entityTypeId": kind["id"], "quantity": 1})["id"]
        path = location.strip()
    else:
        pid, path = _place(location)
    _call("POST", "/entities", {"name": name, "parentId": pid, "quantity": max(0, float(quantity)), "description": description[:1000]})
    return f"Added {name} x{float(quantity):g} to {path}" + (" (new location)." if new_location else ".")


def update(name, quantity=None, move_to="", description="", note=""):
    e, done = _item(name), []
    body = {k: e.get(k) for k in ("id", "name", "description", "notes", "quantity", "archived", "assetId", "insured", "lifetimeWarranty",
                                  "manufacturer", "modelNumber", "serialNumber", "purchaseDate", "purchaseFrom", "purchasePrice", "soldDate",
                                  "soldNotes", "soldPrice", "soldTo", "syncChildEntityLocations", "warrantyDetails", "warrantyExpires", "fields")}
    body["parentId"] = (e.get("parent") or {}).get("id")
    body["entityTypeId"] = (e.get("entityType") or {}).get("id")
    body["tagIds"] = [t["id"] for t in e.get("tags") or []]
    if quantity is not None:
        body["quantity"] = max(0, float(quantity))
        done.append(f"quantity {e.get('quantity') or 0:g} -> {body['quantity']:g}")
    if move_to:
        body["parentId"], path = _place(move_to)
        done.append(f"moved to {path}")
    if description:
        body["description"] = description[:1000]
        done.append("new description")
    if note:
        body["notes"] = ((e.get("notes") or "") + "\n" + note).strip()[:1000]
        done.append("note added")
    if not done:
        raise ValueError("Say what to change: quantity, move_to, description or note")
    _call("PUT", f"/entities/{e['id']}", body)
    return f"{e['name']}: " + ", ".join(done) + "."
