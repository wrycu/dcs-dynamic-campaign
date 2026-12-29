"""Every object standing on a DCS map, from the terrain's own scene file (2026-12-29: the ride's Humvee drove through
concrete walls and a parked van on the tarmac; DCS's object search doesn't return walls, fences, containers or cars).

``Mods/terrains/<theatre>/Scenes/<theatre>.scn5`` (``landscape5::Scene5File``, version 9; decoded from Syria's, DCS 2.9):

- from 0x3a: version, number of models (int32); their names, each an int32 length and that many bytes; the number again, and
  each model's box, six float32s: min and max (x, up, z) in its own axes (x forward, z right);
- groups of objects. Around the text ``TYPE_OPTIONS`` in each: a 4 x 4 matrix of doubles (the group's origin in it) 211 bytes
  before, the box round all its objects (map x, up, z) 79 before, their number 47 before. Then four tables, each its size in
  bytes (int64) and place (48 bits, from the data's start, which is the int32 at 8): positions (3 float32s from the origin),
  models (uint16 in 4 bytes), seeds, and directions (6 int16s; the first and third give the model's forward x and z, each as
  -sign * (1 - |v| / 32768)).

Only groups near the place asked for are read: about a quarter of a second for an airfield.
"""
from __future__ import annotations

import logging
import math
import mmap
import re
import struct
from pathlib import Path

from .model import Pos
from .ride import Footprint

log = logging.getLogger("campaign")

HEAD, KIND, VERSION = 0x20, b"\x16\0\0\0landscape5::Scene5File", 9
BOX_AT, ORIGIN_AT, COUNT_AT = 79, 211, 47      # before TYPE_OPTIONS
LOW_M = 0.35         # lower than this is driven over: kerbs, lights in the tarmac, markings
OVER_M = 3.0         # what starts higher than this is driven under
TREE_M = 0.7         # a tree's trunk: its box is its crown
NOT_THINGS = re.compile(r"@|halo|glow|lightmap|light_source|_tab_|^mark_|(omni|spot)_(white|blue|red|green|orange|yellow)")   # light, not matter
WOOD = re.compile(r"beech|cypress|poplar|(^|_)ash$|mesquite|spruce|pine|oak|palm|tree|shrub|holly|magnolia|blackgum|myrtle|juniper|birch|maple|willow|olive")


class SceneError(ValueError):
    pass


def path_for(dcs_dir: Path, theatre: str) -> Path | None:
    d = dcs_dir / "Mods" / "terrains" / theatre / "Scenes"
    return next(iter(sorted(d.glob("*.scn5"))), None) if d.is_dir() else None


def trees(terrain: Path) -> set[str]:
    return {p.stem.lower() for p in (terrain / "surfaceDetails").glob("*.ref")}


def near(dcs_dir: Path, theatre: str, x0: float, x1: float, y0: float, y1: float) -> list[Footprint] | None:
    """What stands in that box (map x and y) and can't be driven over or under. None: this map's file can't be read."""
    path = path_for(dcs_dir, theatre)
    if path is None:
        return None
    try:
        with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
            return _read(m, trees(path.parent.parent), x0, x1, y0, y1)
    except (OSError, SceneError, struct.error, UnicodeDecodeError) as e:
        log.warning("SCENE %s can't be read (%s): walls, fences and cars there aren't known", path.name, e)
        return None


def _models(m: mmap.mmap) -> tuple[list[str], int, int]:
    """The models' names, where their boxes start, and where those end."""
    if m[HEAD:HEAD + len(KIND)] != KIND:
        raise SceneError("not a scene file we know")
    o = HEAD + len(KIND)
    version, n = struct.unpack_from("<2I", m, o)
    if version != VERSION:
        raise SceneError(f"version {version}, not {VERSION}")
    o += 8
    names = []
    for _ in range(n):
        size, = struct.unpack_from("<I", m, o)
        if size > 500:
            raise SceneError("its model names don't read")
        names.append(m[o + 4:o + 4 + size].decode("cp1251", "replace").lower())
        o += 4 + size
    if struct.unpack_from("<I", m, o)[0] != n:
        raise SceneError("its model boxes don't read")
    return names, o + 4, o + 4 + 24 * n


def _read(m: mmap.mmap, wood: set[str], x0: float, x1: float, y0: float, y1: float) -> list[Footprint]:
    names, boxes, o = _models(m)
    data, = struct.unpack_from("<Q", m, 8)
    out = []
    known: dict[int, tuple[str, tuple[float, ...]] | None] = {}

    def model(k: int) -> tuple[str, tuple[float, ...]] | None:
        if k not in known:
            name, b = names[k], struct.unpack_from("<6f", m, boxes + 24 * k)
            ok = b[4] - max(0.0, b[1]) >= LOW_M and b[1] < OVER_M and not NOT_THINGS.search(name)
            known[k] = (name, b) if ok else None
        return known[k]

    def table(at: int) -> bytes:
        size, = struct.unpack_from("<Q", m, at)
        start = data + int.from_bytes(m[at + 8:at + 14], "little")
        return m[start:start + size]

    groups = 0
    while (s := m.find(b"TYPE_OPTIONS", o, data)) >= 0:
        o, groups = s + 12, groups + 1
        b = struct.unpack_from("<6f", m, s - BOX_AT)
        if not (b[0] < x1 and b[3] > x0 and b[2] < y1 and b[5] > y0):
            continue
        origin = struct.unpack_from("<16d", m, s - ORIGIN_AT)
        n, = struct.unpack_from("<I", m, s - COUNT_AT)
        axis = m.find(b"AXIS", s, s + 200)
        if origin[15] != 1.0 or axis < 0:
            raise SceneError("its groups don't read")
        places, kinds, ways = table(s - 22), table(s + 20), table(axis + 12)
        if len(places) != 12 * n or len(kinds) != 4 * n or len(ways) != 12 * n:
            raise SceneError("its groups' tables don't read")
        for k in range(n):
            px, _, py = struct.unpack_from("<3f", places, 12 * k)
            x, y = px + origin[12], py + origin[14]
            if not (x0 <= x <= x1 and y0 <= y <= y1):
                continue
            kind, = struct.unpack_from("<H", kinds, 4 * k)
            if kind >= len(names) or (what := model(kind)) is None:
                continue
            name, box = what
            if name in wood or WOOD.search(name):
                out.append(Footprint(Pos(x, y), radius=TREE_M, type=name))
                continue
            u = struct.unpack_from("<6h", ways, 12 * k)
            fx, fy = (math.copysign(1 - abs(v) / 32768, -v) for v in (u[0], u[2]))
            size = math.hypot(fx, fy)
            if not 0.9 < size < 1.1:       # lying on its side: which way isn't worked out
                out.append(Footprint(Pos(x, y), radius=max(abs(v) for v in box), type=name))
                continue
            fx, fy = fx / size, fy / size
            corners = [Pos(x + fx * a - fy * c, y + fy * a + fx * c)
                       for a, c in ((box[0], box[2]), (box[3], box[2]), (box[3], box[5]), (box[0], box[5]))]
            out.append(Footprint(Pos(x, y), corners, type=name))
    if not groups:
        raise SceneError("no groups in it")
    return out
