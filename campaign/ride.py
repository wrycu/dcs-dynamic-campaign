"""Geometry and choices the Humvee rides share: things' outlines, a parked jet's heading and nose, which buildings pilots come
out of, and lines (campaign/drive.py plans the ways; the planner that was here until 2026-12-29 went round no more than half
of what stood in its way).

Positions are DCS map coordinates (x north, y east), metres.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from .model import Pos
from .taxinet import TaxiNet, route_length

STOP_M = 15.0            # the Humvee stops this far ahead of a jet's centre, beside its nose (a
                         # Hornet is 17 m long), side on to it (Run 30: driving into each stand to
                         # face the nose, then looping back out, looked wrong)
TOWER_WORDS = ("tower", "kdp")
BUILDING_WORDS = ("hangar", "angar", "build", "bld", "house", "barrack", "office", "shelter", "ukrytie")


@dataclass
class Leg:
    to: Pos                  # where this leg ends
    points: list[Pos]        # the way there, starting where the last leg ended
    jet: int | None          # the jet it stops at (its index), or None (driving off)

    @property
    def length(self) -> float:
        return route_length(self.points)


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _toward(a: Pos, b: Pos, m: float) -> Pos:
    """The point ``m`` metres from ``a`` towards ``b`` (``b`` itself if nearer)."""
    d = _d(a, b)
    if d <= m or d == 0:
        return b
    return Pos(a.x + (b.x - a.x) * m / d, a.y + (b.y - a.y) * m / d)


ON_NET_M = 5.0           # a jet this close to the network is on its stand's lead-in (DCS's stands
                         # are the ends of short taxiway spokes)
LEAD_IN_M = 30.0         # how far out along the lead-in a parked jet faces


def lead_in(net: TaxiNet | None, jet: Pos, m: float = LEAD_IN_M) -> Pos | None:
    """The way out of a jet's stand: ``m`` metres from the jet along the taxiway it leaves by. A jet
    on the network (its stand is the end of a spoke) walks out along that spoke from its end; one off
    it goes to the nearest point on it. None without a network."""
    if net is None:
        return None
    e, i, q, d = net.nearest(jet)
    if d > ON_NET_M:
        return q
    pts = e.points
    # q is on segment i (pts[i] to pts[i + 1]); walk away from the end nearer the jet
    if _d(pts[0], jet) <= _d(pts[-1], jet):
        path = [q, *pts[i + 1:]]
    else:
        path = [q, *reversed(pts[:i + 1])]
    left = m
    for a, b in zip(path, path[1:]):
        seg = _d(a, b)
        if seg >= left:
            return _toward(a, b, left)
        left -= seg
    # the spoke is shorter than m: carry on from its far end towards the next point on the network
    return path[-1]


SHELTER_OUT_M = 10.0     # a jet in a shelter: the stop is this far out past its mouth (Run 34: the
                         # Humvee drove into the shelter at the jet, and stuck beside the next one)


def out_of_shelter(jet: Pos, heading: float, obstacles: list["Footprint"]) -> float:
    """How far ahead of a jet's centre the Humvee should stop: STOP_M, or, if the jet stands inside
    something's footprint (a hardened shelter), out along its nose past that footprint's edge
    and SHELTER_OUT_M more."""
    around = [o for o in obstacles if o.distance(jet) == 0.0]
    if not around:
        return STOP_M
    u = (math.cos(heading), math.sin(heading))
    d = 0.0
    while d < 150.0 and any(o.distance(_along(jet, u, d)) == 0.0 for o in around):
        d += 1.0
    return max(STOP_M, d + SHELTER_OUT_M)


def parked_heading(net: TaxiNet | None, jet: Pos) -> float | None:
    """The heading (radians, from north) a jet parked at ``jet`` most likely has: nose towards the
    taxiway it leaves by. None without a network."""
    entry = lead_in(net, jet)
    if entry is None or _d(entry, jet) < 1:
        return None
    return math.atan2(entry.y - jet.y, entry.x - jet.x) % (2 * math.pi)


def _unit(a: Pos, b: Pos) -> tuple[float, float]:
    d = _d(a, b)
    return ((b.x - a.x) / d, (b.y - a.y) / d) if d > 0 else (1.0, 0.0)


def _along(p: Pos, u: tuple[float, float], m: float) -> Pos:
    return Pos(p.x + u[0] * m, p.y + u[1] * m)


                         # Humvee drove to a road's dead end and back, looping round some sheds)
                         # it left the road early and drove across the dirt to the tarmac)


SURFACE_RUNWAY = "5"     # DCS's land.SurfaceType.RUNWAY in a surface_grid row: its airfield concrete
SURFACE_ROAD = "4"       # and ROAD: only for the way out from a building (Run 45: a base street not in DCS's
                         # road network). Not paving: as paving, every road point "met the tarmac", and the
                         # route left the road anywhere in straight lines (Run 47).


                         # half span is 9 m; Run 43: DCS's driver went round a revetment through one)


                         # paving metres count 1, open ground OFF_PAVING_COST)


def cut(points: list[Pos], m: float) -> list[Pos]:
    """The first ``m`` metres of a route."""
    out = [points[0]]
    left = m
    for a, b in zip(points, points[1:]):
        seg = _d(a, b)
        if seg >= left:
            out.append(_toward(a, b, left))
            return out
        out.append(b)
        left -= seg
    return out


# ---------- meeting a jet that's still taxiing in (campaign/ride_home.py) ----------

WAIT_OUT_M = (0.0, 8.0, 16.0)          # the waiting place: this much further out than the stop by the nose,
WAIT_SIDE_M = (24.0, 29.0, 34.0, 40.0)   # and this far to a side of the way in
WAY_IN_M = 20.0          # nothing waits this close to the jet's way in (its wings, and room to swing)
WAIT_JET_M = 14.0        # nor to a parked jet's middle


def off_way(p: Pos, points: list[Pos]) -> float:
    """How far ``p`` is from a way."""
    def one(a: Pos, b: Pos) -> float:
        dx, dy = b.x - a.x, b.y - a.y
        t = max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy or 1.0)))
        return math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy)
    return min((one(a, b) for a, b in zip(points, points[1:])), default=math.inf)


def meets(points: list[Pos], speed_ms: float, jet_way: list[Pos], jet_ms: float, late_s: float,
          gap: float = WAY_IN_M) -> bool:
    """Whether a jet that sets off now along ``jet_way``, at any speed up to ``jet_ms``, could come across a Humvee that sets
    off ``late_s`` from now along ``points``."""
    total, m, step = route_length(points), 0.0, 10.0
    while True:
        t = late_s + m / speed_ms
        if off_way(cut(points, max(m, 0.1))[-1], cut(jet_way, max(jet_ms * t, 0.1))) < gap:
            return True
        if m >= total:
            return False
        m = min(total, m + step)


def clear_until(points: list[Pos], jet_way: list[Pos], gap: float = WAY_IN_M) -> float:
    """How far along ``points`` (metres) a Humvee can go before it's near the jet's way at all."""
    total, m, step = route_length(points), 0.0, 10.0
    while m < total and off_way(cut(points, m + step)[-1], jet_way) >= gap:
        m += step
    return min(m, total)


# ---------- a clear spot to start (Run 31: the Humvee started inside a terminal) ----------

NO_BOX_M = {"build": 15.0, "hangar": 25.0, "angar": 25.0, "tower": 12.0, "house": 8.0, "barrack": 12.0,
            "shelter": 20.0, "ukrytie": 20.0, "office": 12.0, "bld": 12.0}   # radius when DCS gives no box
NO_BOX_DEFAULT_M = 2.0


@dataclass
class Footprint:
    """An object's ground footprint: a polygon (its box, turned as it stands), or a circle."""
    pos: Pos
    corners: list[Pos] | None = None
    radius: float = 0.0
    type: str = ""

    def distance(self, p: Pos) -> float:
        """From ``p`` to the footprint's edge; 0 inside it."""
        if not self.corners:
            return max(0.0, _d(p, self.pos) - self.radius)
        if _inside(p, self.corners):
            return 0.0
        return min(_d(p, _seg_point(p, a, b)) for a, b in zip(self.corners, self.corners[1:] + self.corners[:1]))


def footprints(objects: Iterable[dict[str, Any]], boxes: dict[str, list[float]] | None = None) -> list[Footprint]:
    """From the mission bridge's ``footprints`` query: ``{type, pos, box?: [4 corners], fwd?, right?}``.
    Without a box from DCS, the model's box from the terrain's files (``boxes``, type name lower
    case -> [min x, min up, min z, max x, max up, max z]; campaign/model_boxes.py), turned by the
    object's axes; else a radius by its type name."""
    out = []
    for o in objects:
        if not isinstance(o.get("pos"), dict):
            continue
        pos = Pos(float(o["pos"]["x"]), float(o["pos"]["y"]))
        t = str(o.get("type") or "")
        box = o.get("box")
        mb = (boxes or {}).get(t.lower())
        fwd, right = o.get("fwd"), o.get("right")
        if isinstance(box, list) and len(box) >= 3 and all(isinstance(c, dict) for c in box):
            out.append(Footprint(pos, [Pos(float(c["x"]), float(c["y"])) for c in box], type=t))
        elif mb and isinstance(fwd, dict) and isinstance(right, dict):
            fx, fy, rx, ry = float(fwd["x"]), float(fwd["y"]), float(right["x"]), float(right["y"])
            corners = [Pos(pos.x + fx * a + rx * c, pos.y + fy * a + ry * c)
                       for a, c in ((mb[0], mb[2]), (mb[3], mb[2]), (mb[3], mb[5]), (mb[0], mb[5]))]
            out.append(Footprint(pos, corners, type=t))
        elif mb:   # its size but not which way it faces: a circle round the whole box
            r = max(math.hypot(a, c) for a in (mb[0], mb[3]) for c in (mb[2], mb[5]))
            out.append(Footprint(pos, radius=r, type=t))
        else:
            lt = t.lower()
            r = next((m for w, m in NO_BOX_M.items() if w in lt), NO_BOX_DEFAULT_M)
            out.append(Footprint(pos, radius=r, type=t))
    return out


def _inside(p: Pos, poly: list[Pos]) -> bool:
    inside = False
    for a, b in zip(poly, poly[1:] + poly[:1]):
        if (a.y > p.y) != (b.y > p.y):
            x = a.x + (p.y - a.y) * (b.x - a.x) / (b.y - a.y)
            if p.x < x:
                inside = not inside
    return inside


def _seg_point(p: Pos, a: Pos, b: Pos) -> Pos:
    dx, dy = b.x - a.x, b.y - a.y
    l2 = dx * dx + dy * dy
    if l2 == 0:
        return a
    t = max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / l2))
    return Pos(a.x + dx * t, a.y + dy * t)


# Administrative buildings, best first, with the metres a ride's start may lie farther from the jets
# to be at one rather than the next. Only the models the user called out at Prince Hassan (Run 32:
# B194/B195 "where people could be briefed", and the block of six that "look administrative").
# The office (AIRFIELDS_BUILDING_7) is an office, but the one at Prince Hassan stands in a swimming
# complex (Run 33): it counts only where no briefing or admin building is within about 450 m more.
ADMIN_MODELS = {
    "airfields_building_13": 0.0,      # briefing building (Pri B195)
    "airfields_building_2": 0.0,       # briefing building (Pri B194)
    "airfields_building_19_2": 50.0,   # administrative block (Pri B95, B161, B163, B164, B166, B168)
    "airfields_building_7": 450.0,     # office (Pri B23, by the pool; Kha B4)
}
# Buildings the user picked out as briefing buildings, by DCS map object id (the ``scenery`` query's
# ``id``; build/airfield_buildings/<base>.json). Exact, so ahead of the models above: the same model
# is a briefing building at one base and part of the HQ at another (AIRFIELDS_BUILDING_13: Pri B195,
# briefing; Kin B47, by the HQ).
BRIEFING_IDS = {
    "155503039": "King Hussein Air College B39 (AIRFIELDS_BUILDING_2)",
    "94627896": "King Hussein Air College B40 (AIRFIELDS_BUILDING_6)",
    "94627899": "King Hussein Air College B41 (AIRFIELDS_BUILDING_20)",
    # Not starts there: B30/B31 the tower, B32 a warehouse, B47/B50 and round them the HQ.
}


def proper_start(what: str) -> bool:
    """Whether pilots would come out of there: a briefing or administrative building, or the user's own mark."""
    return what == "the mapped start" or what.lower() in ADMIN_MODELS or any(f"({what.upper()})" in name for name in BRIEFING_IDS.values())


SHELTER_WORDS = ("covered", "shelter", "ukrytie", "bunker", "revet")   # hardened aircraft shelters
TOWN_WORDS = ("city", "village", "syria_block", "syria_house", "residential")   # the town's, not the base's
HANGAR_WORDS = ("hangar", "angar", "warehouse", "storage", "depot", "tank")   # last (Run 44: "warehouse"
                                                                              # matched "house")


def building_tier(type_name: str) -> int | None:
    """How good a start a building of this type is: 0 a building (office, barracks, house...), 1 the
    tower, 2 a hangar or a store (warehouse, tank); None not a start at all (an aircraft shelter,
    the town's houses, or not a building)."""
    t = type_name.lower()
    if any(w in t for w in SHELTER_WORDS + TOWN_WORDS):   # Run 44: a town's houses are near the base
        return None
    if any(w in t for w in TOWER_WORDS):
        return 1
    if any(w in t for w in HANGAR_WORDS):
        return 2
    if any(w in t for w in BUILDING_WORDS):
        return 0
    return None
