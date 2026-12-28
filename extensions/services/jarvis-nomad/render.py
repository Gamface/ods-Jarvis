"""Draw a map picture from the offline tiles."""

import io
import math

from PIL import Image, ImageDraw, ImageFont

import tiles as T

SEA, LAND, WATER, BUILDING = "#a9d3de", "#f3f1ec", "#a9d3de", "#ddd8cf"
LANDUSE = {"park": "#cfe6c1", "national_park": "#cfe6c1", "nature_reserve": "#d3e8c8", "protected_area": "#dcebd3", "forest": "#c9dfbb",
           "wood": "#c9dfbb", "grass": "#dcebd0", "golf_course": "#d3e8c8", "cemetery": "#d6e2cd", "beach": "#f5ebc4", "sand": "#f5ebc4",
           "hospital": "#f3dcdc", "school": "#ece4f2", "university": "#ece4f2", "college": "#ece4f2", "industrial": "#e8e5e3",
           "aerodrome": "#e3e6ec", "runway": "#cfd3dc", "wetland": "#cfe3d8", "farmland": "#eff0dc", "military": "#eadfd6"}
ROADS = {"highway": ("#f0a45d", "#c67a33", 5), "major_road": ("#fbe08a", "#cfae4c", 3.6), "medium_road": ("#ffffff", "#cbc6bd", 3),
         "minor_road": ("#ffffff", "#cbc6bd", 2.2), "other": ("#ffffff", "#d8d4cc", 1.4), "path": ("#c9a98a", None, 1),
         "rail": ("#9a97a0", None, 1.2), "ferry": ("#7ba7c9", None, 1), "aeroway": ("#cfd3dc", None, 4)}
ORDER = ["ferry", "path", "other", "aeroway", "rail", "minor_road", "medium_road", "major_road", "highway"]
SHOW_POI = {"hospital", "fuel", "pharmacy", "police", "fire_station", "supermarket", "aerodrome", "camp_site", "drinking_water", "library",
            "school", "university", "park", "peak", "marina", "museum", "station", "hotel", "restaurant", "cafe", "place_of_worship"}
SS = 2      # drawn double size, then smoothed


def _font(size, bold=False):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    try:
        return ImageFont.truetype(name, int(size * SS))
    except OSError:
        return ImageFont.load_default(int(size * SS))


def _area(ring):
    return sum(ring[i - 1][0] * p[1] - p[0] * ring[i - 1][1] for i, p in enumerate(ring))


def draw(lat, lon, zoom=13, width=900, height=640, markers=()):
    zoom = max(2, min(int(zoom), 18))
    width, height = max(200, min(int(width), 1800)), max(200, min(int(height), 1400))
    dz = max(0, min(zoom - 1, 15))                  # data zoom; one data tile covers 512 px
    size = 256 * 2 ** (zoom - dz) * SS
    cx, cy = T.to_tile(lat, lon, dz)
    ox, oy = cx * size - width * SS / 2, cy * size - height * SS / 2
    img = Image.new("RGB", (width * SS, height * SS), SEA)
    d = ImageDraw.Draw(img)
    n, stack, under = 1 << dz, [], {}
    for tx in range(int(ox // size), int((ox + width * SS) // size) + 1):
        for ty in range(int(oy // size), int((oy + height * SS) // size) + 1):
            if not 0 <= ty < n:
                continue
            if dz > 5:      # coarse world map underneath, so land outside the US isn't drawn as sea
                up = dz - 5
                wx, wy, k = (tx % n) >> up, ty >> up, 1 << up
                for a in T.archives():
                    raw = a.tile(5, wx, wy) if a.name == "world" else None
                    if raw and (wx, wy) not in under:
                        under[(wx, wy)] = ((tx - (tx % k)) * size - ox, (ty - (ty % k)) * size - oy, size * k,
                                           T.layers(raw, {"earth", "water"}))
            la1, lo0 = T.to_latlon(tx, ty, dz)
            la0, lo1 = T.to_latlon(tx + 1, ty + 1, dz)
            for a in T.archives():
                world = a.name == "world"
                if world != (dz <= a.maxz if world else dz <= 5) or a.bbox[0] > lo1 or a.bbox[2] < lo0 or a.bbox[1] > la1 or a.bbox[3] < la0:
                    continue
                raw = a.tile(dz, tx % n, ty)
                if raw:
                    stack.append((tx * size - ox, ty * size - oy,
                                  T.layers(raw, {"earth", "landuse", "water", "buildings", "roads", "boundaries", "places", "pois"})))

    def each(layer):
        for x0, y0, L in stack:
            if layer in L:
                k = size / L[layer][0]
                for typ, p, g in L[layer][1]:
                    yield typ, p, [[(x0 + x * k, y0 + y * k) for x, y in part] for part in T.geometry(g, typ)]

    def polygons(layer, fill):
        for typ, p, parts in each(layer):
            color = fill(p)
            if typ == 3 and color:
                for ring in parts:
                    if len(ring) > 2:
                        d.polygon(ring, fill=color if _area(ring) >= 0 else LAND)
            elif typ == 2 and layer == "water" and color:
                for line in parts:
                    if len(line) > 1:
                        d.line(line, fill=color, width=int((2 if p.get("kind") == "river" else 1) * SS))
    for x0, y0, big, L in under.values():
        for layer, color in (("earth", LAND), ("water", WATER)):
            extent, feats = L.get(layer, (4096, []))
            for typ, p, g in feats:
                for ring in T.geometry(g, typ) if typ == 3 else []:
                    if len(ring) > 2:
                        pts = [(x0 + x * big / extent, y0 + y * big / extent) for x, y in ring]
                        d.polygon(pts, fill=color if _area(ring) >= 0 else LAND)
    polygons("earth", lambda p: LAND)
    polygons("landuse", lambda p: LANDUSE.get(p.get("kind")))
    polygons("water", lambda p: WATER)
    if zoom >= 14:
        polygons("buildings", lambda p: BUILDING)
    for typ, p, parts in each("boundaries"):
        for line in parts:
            if len(line) > 1 and p.get("kind") in ("country", "region", "county"):
                d.line(line, fill="#9b8fb0" if p["kind"] != "county" else "#d3ccdd", width=(2 if p["kind"] != "county" else 1) * SS)
    roads = {}
    for typ, p, parts in each("roads"):
        k = p.get("kind")
        roads.setdefault(k if k in ROADS else "other", []).append((p, parts))
    scale = max(0.35, min(3.2, 1.45 ** (zoom - 14))) * SS
    for casing in (True, False):
        for k in ORDER:
            fill, edge, w = ROADS[k]
            for p, parts in roads.get(k, []):
                for line in parts:
                    if len(line) > 1 and not (casing and not edge):
                        wide = max(1, round(w * scale + (2 * SS if casing else 0)))
                        if not casing or zoom >= 12:
                            d.line(line, fill=edge if casing else fill, width=wide, joint="curve")
    # labels: towns first, then roads, then places of interest; none may overlap
    taken, W, H = [], width * SS, height * SS

    def label(x, y, text, font, color, dot=None, center=True):
        b = d.textbbox((0, 0), text, font=font, stroke_width=SS)
        w, h = b[2] - b[0], b[3] - b[1]
        lx, ly = (x - w / 2 if center else x + 6 * SS), y - h / 2
        box = (lx - 3 * SS, ly - 3 * SS, lx + w + 3 * SS, ly + h + 3 * SS)
        if box[0] < 0 or box[1] < 0 or box[2] > W or box[3] > H or any(
                box[0] < t[2] and box[2] > t[0] and box[1] < t[3] and box[3] > t[1] for t in taken):
            return False
        taken.append(box)
        if dot:
            d.ellipse((x - 3 * SS, y - 3 * SS, x + 3 * SS, y + 3 * SS), fill=dot, outline="white", width=SS)
        d.text((lx - b[0], ly - b[1]), text, font=font, fill=color, stroke_width=SS, stroke_fill="white")
        return True
    pins = []
    for mlat, mlon, text in markers:
        mx, my = T.to_tile(mlat, mlon, dz)
        x, y = mx * size - ox, my * size - oy
        pins.append((x, y))
        taken.append((x - 9 * SS, y - 24 * SS, x + 9 * SS, y + 2 * SS))
        label(x, y + 12 * SS, text[:40], _font(12, True), "#8f1d14")
    seen, towns = set(), []
    for typ, p, parts in each("places"):
        name = p.get("name:en") or p.get("name")
        if name and parts and parts[0]:
            towns.append((float(p.get("min_zoom") or 9), name, p.get("kind"), parts[0][0]))
    for mz, name, kind, (x, y) in sorted(towns, key=lambda t: (t[2] == "neighbourhood", t[0])):
        if (name, kind) in seen or (kind == "neighbourhood" and zoom < 13):
            continue
        big = kind in ("country", "region") or mz < zoom - 5
        if label(x, y, name.upper() if kind in ("country", "region", "neighbourhood") else name,
                 _font(10 if kind == "neighbourhood" else 14 if big else 12, big), "#6f6b7a" if kind != "locality" else "#22252b"):
            seen.add((name, kind))
    if zoom >= 14:
        for k in reversed(ORDER):
            for p, parts in roads.get(k, []):
                name = p.get("name")
                if name and name not in seen and k not in ("path", "rail", "ferry") and (zoom >= 15 or k in ("highway", "major_road", "medium_road")):
                    line = max(parts, key=len, default=[])
                    if len(line) > 1 and label(*line[len(line) // 2], name, _font(9.5), "#5d574c"):
                        seen.add(name)
    if zoom >= 14:
        for typ, p, parts in each("pois"):
            name = p.get("name")
            if name and name not in seen and p.get("kind") in SHOW_POI and parts and parts[0]:
                if label(*parts[0][0], name[:32], _font(9.5), "#7a3b52", dot="#c2577c", center=False):
                    seen.add(name)
    for x, y in pins:
        d.polygon([(x, y), (x - 8 * SS, y - 15 * SS), (x + 8 * SS, y - 15 * SS)], fill="#d8382b")
        d.ellipse((x - 9 * SS, y - 25 * SS, x + 9 * SS, y - 7 * SS), fill="#d8382b", outline="white", width=SS)
        d.ellipse((x - 3 * SS, y - 19 * SS, x + 3 * SS, y - 13 * SS), fill="white")
    # scale bar and credit
    per_px = 24901 * math.cos(math.radians(lat)) / (256 * 2 ** zoom)
    bar = max((m for m in (0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 25, 50, 100, 250, 500, 1000) if m / per_px <= 150), default=0.05)
    w = bar / per_px * SS
    d.rectangle((10 * SS, H - 26 * SS, 22 * SS + w, H - 6 * SS), fill="white")
    d.line((16 * SS, H - 10 * SS, 16 * SS + w, H - 10 * SS), fill="#333", width=2 * SS)
    d.text((16 * SS, H - 25 * SS), f"{bar:g} mi", font=_font(9), fill="#333")
    d.text((W - 8 * SS, H - 8 * SS), "© OpenStreetMap", font=_font(8), fill="#555", anchor="rs", stroke_width=SS, stroke_fill="white")
    out = io.BytesIO()
    img.resize((width, height), Image.LANCZOS).save(out, "PNG")
    return out.getvalue()
