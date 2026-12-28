"""Read Project NOMAD's offline map files (PMTiles v3, Mapbox vector tiles) with no extra libraries."""

import gzip
import math
import mmap
import os
import struct
import threading
from functools import lru_cache
from pathlib import Path

MAPS = Path(os.environ.get("NOMAD_MAPS", "/opt/project-nomad/storage/maps/pmtiles"))


def _varints(buf):
    out, n, shift = [], 0, 0
    for b in buf:
        n |= (b & 0x7F) << shift
        if b & 0x80:
            shift += 7
        else:
            out.append(n)
            n = shift = 0
    return out


def _hilbert(z, x, y):
    base, d, s = ((1 << (2 * z)) - 1) // 3, 0, (1 << z) >> 1
    while s:
        rx, ry = 1 if x & s else 0, 1 if y & s else 0
        d += s * s * ((3 * rx) ^ ry)
        if ry == 0:
            if rx:
                x, y = s - 1 - (x & (s - 1)), s - 1 - (y & (s - 1))
            x, y = y, x
        s >>= 1
    return base + d


def _unhilbert(tid):
    z = 0
    while ((1 << (2 * (z + 1))) - 1) // 3 <= tid:
        z += 1
    d, x, y, s = tid - ((1 << (2 * z)) - 1) // 3, 0, 0, 1
    while s < (1 << z):
        rx = 1 & (d // 2)
        ry = 1 & (d ^ rx)
        if ry == 0:
            if rx:
                x, y = s - 1 - x, s - 1 - y
            x, y = y, x
        x += s * rx
        y += s * ry
        d //= 4
        s *= 2
    return z, x, y


class Archive:
    def __init__(self, path):
        self.path = Path(path)
        self.name = self.path.stem.split("_2")[0]
        with open(path, "rb") as f:
            self.mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        h = self.mm[:127]
        if h[:7] != b"PMTiles":
            raise ValueError(f"{path} is not a PMTiles file")
        self.root, self.rootlen, _, _, self.leaf, _, self.data = struct.unpack("<7Q", h[8:64])
        self.minz, self.maxz = h[100], h[101]
        w, s, e, n = struct.unpack("<4i", h[102:118])
        self.bbox = (w / 1e7, s / 1e7, e / 1e7, n / 1e7)
        self._dirs = lru_cache(maxsize=64)(self._dir)

    def _dir(self, off, length):
        v = _varints(gzip.decompress(self.mm[off:off + length]))
        n = v[0]
        ids, runs, lens, offs = [], v[1 + n:1 + 2 * n], v[1 + 2 * n:1 + 3 * n], []
        cur = 0
        for d in v[1:1 + n]:
            cur += d
            ids.append(cur)
        for i, o in enumerate(v[1 + 3 * n:1 + 4 * n]):
            offs.append(offs[-1] + lens[i - 1] if o == 0 and i else o - 1)
        return ids, runs, lens, offs

    def tile(self, z, x, y):
        from bisect import bisect_right
        tid, off, length = _hilbert(z, x, y), self.root, self.rootlen
        for _ in range(4):
            ids, runs, lens, offs = self._dirs(off, length)
            i = bisect_right(ids, tid) - 1
            if i < 0:
                return None
            if runs[i] == 0:
                off, length = self.leaf + offs[i], lens[i]
                continue
            if tid < ids[i] + runs[i]:
                a = self.data + offs[i]
                return gzip.decompress(self.mm[a:a + lens[i]])
            return None
        return None

    def walk(self, zoom):
        """Every (x, y, raw tile) at one zoom."""
        lo, hi = ((1 << (2 * zoom)) - 1) // 3, ((1 << (2 * (zoom + 1))) - 1) // 3
        stack = [(self.root, self.rootlen)]
        while stack:
            ids, runs, lens, offs = self._dirs(*stack.pop())
            for i, tid in enumerate(ids):
                if runs[i] == 0:
                    if tid < hi and (i + 1 >= len(ids) or ids[i + 1] > lo):
                        stack.append((self.leaf + offs[i], lens[i]))
                elif runs[i] == 1 and lo <= tid < hi:   # long runs are empty sea/land
                    a = self.data + offs[i]
                    _, x, y = _unhilbert(tid)
                    yield x, y, gzip.decompress(self.mm[a:a + lens[i]])


_lock = threading.Lock()
_archives = None


def archives():
    global _archives
    with _lock:
        if _archives is None:
            _archives = [Archive(p) for p in sorted(MAPS.glob("*.pmtiles"))]
    return _archives


# ---- vector tile decoding

def _fields(buf):
    i, n = 0, len(buf)
    while i < n:
        key = shift = 0
        while True:
            b = buf[i]; i += 1
            key |= (b & 0x7F) << shift
            if b < 0x80:
                break
            shift += 7
        kind = key & 7
        if kind == 0 or kind == 2:
            v = shift = 0
            while True:
                b = buf[i]; i += 1
                v |= (b & 0x7F) << shift
                if b < 0x80:
                    break
                shift += 7
            if kind == 2:
                yield key >> 3, buf[i:i + v]
                i += v
            else:
                yield key >> 3, v
        elif kind == 1:
            yield key >> 3, struct.unpack("<d", buf[i:i + 8])[0]; i += 8
        else:
            yield key >> 3, struct.unpack("<f", buf[i:i + 4])[0]; i += 4


def _value(buf):
    for f, v in _fields(buf):
        if f == 1:
            return v.decode("utf-8", "replace")
        if f == 6:
            return (v >> 1) ^ -(v & 1)
        return v


def geometry(cmds, kind):
    """Rings/lines/points as lists of (x, y) in tile units."""
    v, i, x, y, parts, cur = _varints(cmds), 0, 0, 0, [], []
    while i < len(v):
        op, count = v[i] & 7, v[i] >> 3
        i += 1
        if op == 7:
            continue
        for _ in range(count):
            dx, dy = v[i], v[i + 1]
            i += 2
            x += (dx >> 1) ^ -(dx & 1)
            y += (dy >> 1) ^ -(dy & 1)
            if op == 1:
                cur = [(x, y)]
                parts.append(cur)
            else:
                cur.append((x, y))
    return parts


def layers(raw, wanted):
    """{layer: (extent, [(type, props, geometry bytes)])} for the wanted layers only."""
    out = {}
    for f, body in _fields(raw):
        if f != 3:
            continue
        parts = list(_fields(body))
        name = next(v for k, v in parts if k == 1).decode()
        if name not in wanted:
            continue
        keys = [v.decode() for k, v in parts if k == 3]
        vals = [_value(v) for k, v in parts if k == 4]
        extent = next((v for k, v in parts if k == 5), 4096)
        feats = []
        for k, v in parts:
            if k != 2:
                continue
            tags, typ, geom = b"", 0, b""
            for fk, fv in _fields(v):
                if fk == 2:
                    tags = fv
                elif fk == 3:
                    typ = fv
                elif fk == 4:
                    geom = fv
            t = _varints(tags)
            feats.append((typ, {keys[t[i]]: vals[t[i + 1]] for i in range(0, len(t) - 1, 2)}, geom))
        out[name] = (extent, feats)
    return out


def to_tile(lat, lon, z):
    n = 1 << z
    r = math.radians(max(-85.05, min(85.05, lat)))
    return (lon + 180) / 360 * n, (1 - math.asinh(math.tan(r)) / math.pi) / 2 * n


def to_latlon(x, y, z):
    n = 1 << z
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n)))), x / n * 360 - 180
