"""Find places, businesses, streets and water on NOMAD's offline maps, using the index build_index.py makes."""

import math
import os
import re
import sqlite3
from pathlib import Path

INDEX = Path(os.environ.get("NOMAD_INDEX", "~/ods/data/jarvis-nomad/index.db")).expanduser()
STATES = dict(p.split(":") for p in (
    "AL:Alabama AK:Alaska AZ:Arizona AR:Arkansas CA:California CO:Colorado CT:Connecticut DE:Delaware FL:Florida GA:Georgia "
    "HI:Hawaii ID:Idaho IL:Illinois IN:Indiana IA:Iowa KS:Kansas KY:Kentucky LA:Louisiana ME:Maine MD:Maryland "
    "MA:Massachusetts MI:Michigan MN:Minnesota MS:Mississippi MO:Missouri MT:Montana NE:Nebraska NV:Nevada NH:New_Hampshire "
    "NJ:New_Jersey NM:New_Mexico NY:New_York NC:North_Carolina ND:North_Dakota OH:Ohio OK:Oklahoma OR:Oregon PA:Pennsylvania "
    "RI:Rhode_Island SC:South_Carolina SD:South_Dakota TN:Tennessee TX:Texas UT:Utah VT:Vermont VA:Virginia WA:Washington "
    "WV:West_Virginia WI:Wisconsin WY:Wyoming").split())
FULL = {v.replace("_", " ").lower(): k for k, v in STATES.items()}
KINDS = {  # what people say -> kinds on the map
    "gas": "fuel", "gas station": "fuel", "petrol": "fuel", "fuel": "fuel", "hospital": "hospital", "emergency room": "hospital",
    "doctor": "doctors clinic hospital", "clinic": "clinic doctors", "medical": "hospital clinic doctors pharmacy", "pharmacy": "pharmacy chemist",
    "drugstore": "pharmacy chemist", "grocery": "supermarket grocery convenience", "food": "supermarket grocery convenience restaurant fast_food",
    "supermarket": "supermarket grocery", "restaurant": "restaurant fast_food cafe", "coffee": "cafe", "police": "police", "fire station": "fire_station",
    "water": "drinking_water spring water_point well", "drinking water": "drinking_water water_point spring", "campground": "camp_site caravan_site",
    "camping": "camp_site caravan_site", "shelter": "shelter", "hardware": "hardware doityourself", "hotel": "hotel motel guest_house hostel",
    "library": "library", "school": "school", "church": "place_of_worship", "park": "park nature_reserve national_park", "airport": "aerodrome",
    "toilet": "toilets", "restroom": "toilets", "bank": "bank atm", "atm": "atm bank", "vet": "veterinary", "music store": "music musical_instrument",
    "boat launch": "slipway", "marina": "marina", "ev charging": "charging_station", "post office": "post_office", "gun shop": "weapons",
    "outdoor store": "outdoor sports"}


def db():
    if not INDEX.exists():
        raise ValueError("The place index hasn't been built yet (build_index.py)")
    return sqlite3.connect(f"file:{INDEX}?mode=ro", uri=True)


def miles(a, b, c, d):
    p, q = math.radians(a), math.radians(c)
    h = math.sin((q - p) / 2) ** 2 + math.cos(p) * math.cos(q) * math.sin(math.radians(d - b) / 2) ** 2
    return 7917.6 * math.asin(math.sqrt(h))


def bearing(a, b, c, d):
    p, q, l = math.radians(a), math.radians(c), math.radians(d - b)
    t = math.degrees(math.atan2(math.sin(l) * math.cos(q), math.cos(p) * math.sin(q) - math.sin(p) * math.cos(q) * math.cos(l)))
    return ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"][round(t / 45) % 8]


def _box(lat, lon, r):
    dy = r / 69.0
    dx = dy / max(0.1, math.cos(math.radians(lat)))
    return lon - dx, lon + dx, lat - dy, lat + dy


def _match(text):
    return " ".join('"' + w + '"' for w in re.findall(r"\w+", text))


def split_state(text):
    text = text.strip().strip(".")
    m = re.match(r"^(.*?)[, ]+([A-Za-z]{2})$", text)
    if m and m.group(2).upper() in STATES and ("," in text or m.group(2).isupper()):
        return m.group(1).strip(" ,"), m.group(2).upper()
    for full, ab in sorted(FULL.items(), key=lambda x: -len(x[0])):
        if text.lower().endswith(full) and len(text) > len(full) and text[-len(full) - 1] in " ,":
            return text[:-len(full)].strip(" ,"), ab
    return text, ""


def near_town(con, lat, lon):
    for r in (4, 12, 40):
        w, e, s, n = _box(lat, lon, r)
        rows = con.execute("select p.name, p.state, p.lat, p.lon from rt join place p on p.id=rt.id where rt.x1>=? and rt.x0<=? "
                           "and rt.y1>=? and rt.y0<=? and p.kind='locality'", (w, e, s, n)).fetchall()
        if rows:
            t = min(rows, key=lambda x: miles(lat, lon, x[2], x[3]))
            return f"{t[0]}, {t[1]}"
    return ""


def resolve(text):
    """(label, lat, lon) for "lat,lon", a town, or any named place."""
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*[, ]\s*(-?\d+(?:\.\d+)?)\s*$", text)
    if m:
        return f"{float(m[1]):.4f}, {float(m[2]):.4f}", float(m[1]), float(m[2])
    name, state = split_state(text)
    con = db()
    try:
        q = ("select p.name, p.state, p.lat, p.lon, p.kind from fts join place p on p.id=fts.rowid where fts match ? "
             + ("and p.state=? " if state else "") + "order by (lower(p.name)=lower(?)) desc, p.rank limit 1")
        row = con.execute(q, [_match(name)] + ([state] if state else []) + [name]).fetchone() if _match(name) else None
        if not row and "," in name:            # "Tops, Tonawanda NY": the place near the town
            what, _, town = name.rpartition(",")
            hits = search(what, near=f"{town.strip()}, {state}" if state else town, limit=1)
            if hits:
                h = hits[0]
                return f"{h['name']} ({h['near']})", h["lat"], h["lon"]
        if not row:
            raise ValueError(f"'{text}' isn't on the offline maps. They cover the 50 US states; give a town and state, or lat,lon")
        return f"{row[0]}, {row[1]}", row[2], row[3]
    finally:
        con.close()


def _row(con, r, origin):
    d = {"name": r[0] or r[1].replace("_", " "), "kind": r[1].replace("_", " "), "state": r[2], "lat": r[3], "lon": r[4],
         "near": near_town(con, r[3], r[4])}
    if origin:
        d["miles"] = miles(origin[1], origin[2], r[3], r[4])
        d["dir"] = bearing(origin[1], origin[2], r[3], r[4])
    return d


def search(query, near="", limit=8):
    name, state = split_state(query)
    origin = resolve(near) if near else None
    con = db()
    try:
        sql, args = "select p.name, p.kind, p.state, p.lat, p.lon from fts join place p on p.id=fts.rowid where fts match ?", [_match(name)]
        if state:
            sql, args = sql + " and p.state=?", args + [state]
        if origin:
            w, e, s, n = _box(origin[1], origin[2], 60)
            rows = con.execute(sql + " and p.lon between ? and ? and p.lat between ? and ? limit 3000", args + [w, e, s, n]).fetchall()
            rows.sort(key=lambda r: miles(origin[1], origin[2], r[3], r[4]))
        else:
            rows = con.execute(sql + " order by (lower(p.name)=lower(?)) desc, p.rank limit ?", args + [name, limit]).fetchall()
        return [_row(con, r, origin) for r in rows[:limit]]
    finally:
        con.close()


def nearby(place, kind, radius=10.0, limit=10):
    origin = resolve(place)
    k = kind.strip().lower()
    kinds = (KINDS.get(k) or KINDS.get(k.rstrip("s")) or k.replace(" ", "_") + " " + k.rstrip("s").replace(" ", "_")).split()
    radius = max(0.5, min(float(radius), 60))
    w, e, s, n = _box(origin[1], origin[2], radius)
    con = db()
    try:
        rows = con.execute(f"select p.name, p.kind, p.state, p.lat, p.lon from rt join place p on p.id=rt.id where rt.x1>=? and rt.x0<=? "
                           f"and rt.y1>=? and rt.y0<=? and p.kind in ({','.join('?' * len(kinds))})", [w, e, s, n] + kinds).fetchall()
        rows = [r for r in rows if miles(origin[1], origin[2], r[3], r[4]) <= radius]
        rows.sort(key=lambda r: miles(origin[1], origin[2], r[3], r[4]))
        return origin, kinds, [_row(con, r, origin) for r in rows[:limit]], len(rows)
    finally:
        con.close()
