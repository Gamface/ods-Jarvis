"""Build the search index over NOMAD's maps and PDF collections. Run again after adding maps or books:
   ~/ods/data/jarvis-nomad/venv/bin/python build_index.py"""

import json
import os
import re
import sqlite3
import sys
import time
import urllib.parse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

import library
import tiles as T
from places import FULL, INDEX

NAMELESS = {"drinking_water", "spring", "water_point", "well", "toilets", "fuel", "shelter", "hospital", "pharmacy", "slipway",
            "camp_site", "police", "fire_station", "charging_station"}
RANK = {"locality": 0, "neighbourhood": 3, "aerodrome": 3, "national_park": 2, "hospital": 4, "peak": 4}


def scan(path):
    a, seen, out = T.Archive(path), set(), []
    state = FULL.get(a.name.replace("_", " "), "")
    for tx, ty, raw in a.walk(a.maxz):
        for layer, (extent, feats) in T.layers(raw, {"places", "pois", "water", "roads"}).items():
            for typ, p, geom in feats:
                name, kind = p.get("name") or "", p.get("kind") or layer
                if not name and kind not in NAMELESS:
                    continue
                if layer == "places" and kind not in ("locality", "neighbourhood", "macrohood"):
                    continue
                if layer == "roads":
                    kind = "road"
                pts = [q for part in T.geometry(geom, typ) for q in part]
                if not pts:
                    continue
                x, y = pts[len(pts) // 2] if layer == "roads" else (sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts))
                if not (0 <= x <= extent and 0 <= y <= extent) and layer in ("places", "pois"):
                    continue                    # the neighbour tile has it
                gx, gy = tx + x / extent, ty + y / extent
                # one entry per street or lake per ~10 km, per shop per ~600 m
                cell = 16 if layer in ("roads", "water") else 1
                key = (name, kind, int(gx // cell), int(gy // cell), None if name else (round(x), round(y)))
                if key in seen:
                    continue
                seen.add(key)
                lat, lon = T.to_latlon(gx, gy, a.maxz)
                rank = 9 if layer == "roads" else 7 if layer == "water" else RANK.get(kind, 6)
                if kind == "locality":          # bigger towns first
                    rank = float(p.get("min_zoom") or 12) / 6
                out.append((name, kind, state, round(lat, 6), round(lon, 6), rank))
    return a.name, out


def pdfs():
    for name, b in library.books().items():
        if name not in library.PDF_TOPICS:
            continue
        js = library._get(f"/content/{b['id']}/database.js")
        entries = [(m[0], m[1], re.findall(r"'((?:[^'\\]|\\.)*)'", m[2])) for m in re.findall(
            r"'ti': '((?:[^'\\]|\\.)*)', 'dsc': '((?:[^'\\]|\\.)*)'.*?'fp': \[(.*?)\]", js)]

        def one(e):
            title, desc, files = e
            rows = []
            for f in files:
                path = "files/" + f.replace("\\'", "'")
                try:
                    data, _ = library._get(f"/content/{b['id']}/" + urllib.parse.quote(path), raw=True)
                    text = library.pdf_text(data) if f.lower().endswith(".pdf") else ""
                except Exception as x:
                    print("  skipped", b["id"], path, x)
                    continue
                rows.append((name, path, title.replace("\\'", "'"), desc.replace("\\'", "'") + "\n" + text))
            return rows
        with ThreadPoolExecutor(6) as pool:
            for rows in pool.map(one, entries):
                yield from rows


def main():
    t0, tmp = time.time(), INDEX.with_suffix(".building")
    INDEX.parent.mkdir(parents=True, exist_ok=True)
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    con.executescript("""pragma journal_mode=off; pragma synchronous=off;
        create table place(id integer primary key, name, kind, state, lat real, lon real, rank real);
        create virtual table fts using fts5(name, content='place', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
        create virtual table rt using rtree(id, x0, x1, y0, y1);
        create virtual table pdf using fts5(book unindexed, path unindexed, title, body, tokenize='porter');""")
    n = 0
    for row in pdfs():
        con.execute("insert into pdf values (?,?,?,?)", row)
        n += 1
    print(f"{n} PDFs indexed ({time.time() - t0:.0f}s)", flush=True)
    paths = sorted((p for p in T.MAPS.glob("*.pmtiles") if p.stem != "world"), key=lambda p: -p.stat().st_size)
    seen = set()
    with ProcessPoolExecutor(int(os.environ.get("WORKERS", "10"))) as pool:
        for name, rows in pool.map(scan, paths):
            fresh = []
            for r in rows:                      # border tiles are in two states' files
                key = hash((r[0], r[1], round(r[3], 3), round(r[4], 3)))
                if key not in seen:
                    seen.add(key)
                    fresh.append(r)
            con.executemany("insert into place(name,kind,state,lat,lon,rank) values (?,?,?,?,?,?)", fresh)
            print(f"{name}: {len(fresh):,} places ({time.time() - t0:.0f}s)", flush=True)
    con.execute("insert into fts(fts) values('rebuild')")
    con.execute("insert into rt select id, lon, lon, lat, lat from place where kind<>'road'")
    con.commit()
    con.close()
    os.replace(tmp, INDEX)
    print(f"done in {time.time() - t0:.0f}s, {INDEX.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    sys.exit(main())
