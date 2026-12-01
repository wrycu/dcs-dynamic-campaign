"""DCS's road network, read from the terrain's own file, to answer road questions without DCS.

The mission bridge asks DCS where the nearest road is (``query road_point``:
``land.getClosestPointOnRoads``) and the way along the roads between two points (``road_path``:
``land.findPathOnRoads``). Both work on the terrain's road network, which ships as
``Mods/terrains/<theatre>/roads/<theatre>.rn4`` (2.3 GB for Syria). This reads that file, keeps the
roads near the airbases (tools/extract_roads.py caches them per theatre), and answers the same two
questions from it (RoadNet below): the nearest point on a road, and the cheapest way over the file's
own links between road ends, at their costs: that's DCS's own routing (Run 57: DCS's 2.6 km road
route at Prince Hassan, its 830 m of tracks and all, came out within 4 m; the shortest way by
length took another road). The replay tools use them in place of DCS.

The file (found by reading it, Run 57; not documented), little-endian:

- a 32-byte preamble, ``landscape4::lRoadNetwork`` as a 32-bit length and its characters, two
  32-bit ints, the road type names (a count, then each as a length and its characters:
  ``track``, ``secondary``, ``primary``... ``rail_main``);
- the ends: a count (two per road), then for each ``1, junction, road, k`` and ``k`` pairs of
  (the end it links to, a cost): 32-bit ints. An end links to its road's other end (the cost about
  its length) and to the ends of the roads it may turn onto at its junction (50, 100...): DCS's
  routing graph. Roads stop short of their junctions (about 24 m, median), so an end's place is
  its road's first or last point, whichever is nearer the roads it turns onto (mostly the first
  for the header's first junction, not always);
- the roads: a count, then each road in turn: ``6`` (32-bit), its type (16-bit: the type's index
  in the high byte), its two junctions (32-bit), a count of properties and each as two strings
  (``oneway`` / ``inversetraffic`` = ``true``), its point count and the points (x, height, z:
  doubles; the mission's x north, y east is (x, z)), then more per point (directions, curve data)
  this doesn't need. The roads are found in order: each by its two junctions, as the ends say.
"""
from __future__ import annotations

import heapq
import json
import math
import mmap
import re
import struct
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .model import Pos
from .taxinet import Edge, _node_positions

CACHE_DIR = Path("build/cache/roads")
RADIUS_M = 6000.0          # the roads kept round each airbase
RAIL = ("rail", "viaduct_rail")   # type names that aren't roads
SEARCH_BYTES = 2_000_000   # a road's header is looked for this far after the last one


@dataclass
class Road:
    id: int
    type: str
    a: int
    b: int
    points: list[Pos]
    props: dict[str, str] = field(default_factory=dict)
    # its two ends: (end id, its links: (end id, cost)), the one at the first point first
    ends: list[tuple[int, list[tuple[int, int]]]] = field(default_factory=list)


def _string(m: mmap.mmap, o: int) -> tuple[str, int]:
    n = struct.unpack_from("<i", m, o)[0]
    if not 0 <= n < 256:
        raise ValueError(f"bad string length {n} at {o}")
    return m[o + 4:o + 4 + n].decode("latin1"), o + 4 + n


def _header(m: mmap.mmap, h: int) -> tuple[int, int, int, dict[str, str], int, int] | None:
    """(type index, junction a, junction b, properties, point count, offset of the points) for a
    road header at ``h``, or None if it isn't one."""
    try:
        tag, kind, a, b, nprops = struct.unpack_from("<ihiii", m, h)
        if tag != 6 or not 0 <= nprops < 16:
            return None
        o, props = h + 18, {}
        for _ in range(nprops):
            key, o = _string(m, o)
            props[key], o = _string(m, o)
        k = struct.unpack_from("<i", m, o)[0]
        if not 2 <= k < 1_000_000:
            return None
        return kind >> 8, a, b, props, k, o + 4
    except (struct.error, ValueError):
        return None


def read(path: Path, near: Iterable[Pos] = (), radius: float = RADIUS_M) -> tuple[list[str], list[Road]]:
    """The file's road type names, and its roads (not railways) with a point within ``radius`` of
    one of ``near`` (all of them if ``near`` is empty)."""
    near = list(near)
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        o = 32
        _magic, o = _string(m, o)
        o += 4                          # a version (5)
        ntypes = struct.unpack_from("<i", m, o)[0]
        o += 4
        types = []
        for _ in range(ntypes):
            t, o = _string(m, o)
            types.append(t)
        nends = struct.unpack_from("<i", m, o)[0]
        o += 4
        ends: dict[int, list[int]] = defaultdict(list)          # road -> its ends' junctions
        end_ids: dict[int, list[int]] = defaultdict(list)       # road -> its end ids
        end_road: list[int] = []
        links: list[list[tuple[int, int]]] = []
        for e in range(nends):
            _one, junction, road, k = struct.unpack_from("<4i", m, o)
            v = struct.unpack_from(f"<{2 * k}i", m, o + 16)
            ends[road].append(junction)
            end_ids[road].append(e)
            end_road.append(road)
            links.append([(v[2 * i], v[2 * i + 1]) for i in range(k)])
            o += 16 + 8 * k
        nroads = struct.unpack_from("<i", m, o)[0]
        cur = o + 4
        roads: list[Road] = []
        for rid in range(nroads):
            j = ends.get(rid, [])
            if len(j) != 2:
                continue
            pairs = {struct.pack("<ii", j[0], j[1]), struct.pack("<ii", j[1], j[0])}
            rx = re.compile(b"\x06\x00\x00\x00..(?:" + b"|".join(re.escape(p) for p in pairs) + b")", re.S)
            found = None
            pos = cur
            while found is None:
                mt = rx.search(m, pos, cur + SEARCH_BYTES)
                if mt is None:
                    break
                found = _header(m, mt.start())
                pos = mt.start() + 1
            if found is None:
                continue        # a few loops (a road from a junction back to it) aren't found
            kind, a, b, props, k, po = found
            cur = po + 24 * k
            name = types[kind] if kind < len(types) else str(kind)
            if name.startswith(RAIL):
                continue
            if near:
                # cheap first: the road's ends and middle, then every point
                probe = [struct.unpack_from("<3d", m, po + 24 * i) for i in (0, k // 2, k - 1)]
                if not any(math.hypot(x - c.x, z - c.y) < radius + 5000 for x, _, z in probe for c in near):
                    continue
            raw = struct.unpack_from(f"<{3 * k}d", m, po)
            pts = [Pos(raw[i], raw[i + 2]) for i in range(0, 3 * k, 3)]
            if near and not any(math.hypot(p.x - c.x, p.y - c.y) <= radius for p in pts for c in near):
                continue
            roads.append(Road(rid, name, a, b, pts, props))
        # Each road's ends, the one at its first point first, and their links among the roads kept:
        # each junction placed where its roads' ends cluster (taxinet's _node_positions), each end
        # at the road's point nearer its junction; with nothing else at either junction, the
        # header's first junction at the first point.
        kept = {r.id: r for r in roads}
        nodes = _node_positions([Edge(r.id, 0, ends[r.id][0], ends[r.id][1], r.points) for r in roads])
        degree: dict[int, int] = defaultdict(int)
        for r in roads:
            for j in ends[r.id][:2]:
                degree[j] += 1
        for r in roads:
            (e1, e2), (j1, j2) = end_ids[r.id][:2], ends[r.id][:2]
            first, last = r.points[0], r.points[-1]
            if j1 != j2 and (degree[j1] > 1 or degree[j2] > 1):
                straight = math.dist((first.x, first.y), (nodes[j1].x, nodes[j1].y)) + \
                    math.dist((last.x, last.y), (nodes[j2].x, nodes[j2].y))
                crossed = math.dist((first.x, first.y), (nodes[j2].x, nodes[j2].y)) + \
                    math.dist((last.x, last.y), (nodes[j1].x, nodes[j1].y))
                swap = crossed < straight
            else:
                swap = j1 != r.a
            order = (e2, e1) if swap else (e1, e2)
            r.ends = [(e, [(t, c) for t, c in links[e] if end_road[t] in kept]) for e in order]
        return types, roads


def rn4_path(dcs_dir: Path, theatre: str) -> Path:
    return dcs_dir / "Mods" / "terrains" / theatre / "roads" / f"{theatre}.rn4"


def cache_path(theatre: str, cache_dir: Path = CACHE_DIR) -> Path:
    return cache_dir / f"{theatre.lower()}.json"


def save(roads: list[Road], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([{"id": r.id, "type": r.type, "a": r.a, "b": r.b, "props": r.props,
                                 "ends": [[e, [list(t) for t in lk]] for e, lk in r.ends],
                                 "points": [[round(p.x, 1), round(p.y, 1)] for p in r.points]} for r in roads]))


def load(theatre: str, cache_dir: Path = CACHE_DIR) -> list[Road] | None:
    """The cached roads (tools/extract_roads.py), or None if there's no cache."""
    path = cache_path(theatre, cache_dir)
    if not path.is_file():
        return None
    return [Road(r["id"], r["type"], r["a"], r["b"], [Pos(x, y) for x, y in r["points"]], r.get("props") or {},
                 [(e, [(t, c) for t, c in lk]) for e, lk in r.get("ends", [])])
            for r in json.loads(path.read_text())]


def _project(p: Pos, a: Pos, b: Pos) -> tuple[Pos, float]:
    dx, dy = b.x - a.x, b.y - a.y
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / l2))
    return Pos(a.x + dx * t, a.y + dy * t), t


def _length(pts: list[Pos]) -> float:
    return sum(math.hypot(b.x - a.x, b.y - a.y) for a, b in zip(pts, pts[1:]))


class RoadNet:
    """Roads and DCS's routing graph over their ends (see the module docstring)."""

    def __init__(self, roads: Iterable[Road]) -> None:
        self.roads = {r.id: r for r in roads}
        self.end_of: dict[int, tuple[int, int]] = {}          # end id -> (road id, 0 first point | -1 last)
        self.links: dict[int, list[tuple[int, int]]] = {}
        for r in self.roads.values():
            for (e, lk), at in zip(r.ends, (0, -1)):
                self.end_of[e] = (r.id, at)
                self.links[e] = lk

    def traverse(self, r: Road) -> float:
        """The cost of a road end to end: its ends' link, else its length."""
        if len(r.ends) == 2:
            for t, c in r.ends[0][1]:
                if t == r.ends[1][0]:
                    return float(c)
        return _length(r.points)

    def nearest(self, p: Pos) -> tuple[Road, int, Pos, float]:
        """The nearest point on the roads: (road, segment, the point, distance)."""
        best: tuple[Road, int, Pos, float] | None = None
        for r in self.roads.values():
            for i, (a, b) in enumerate(zip(r.points, r.points[1:])):
                q, _ = _project(p, a, b)
                d = math.hypot(p.x - q.x, p.y - q.y)
                if best is None or d < best[3]:
                    best = (r, i, q, d)
        if best is None:
            raise ValueError("no roads")
        return best

    def road_point(self, p: Pos) -> Pos:
        """The nearest point on a road (``query road_point``)."""
        return self.nearest(p)[2]

    def road_path(self, a: Pos, b: Pos) -> list[Pos]:
        """The way along the roads between the points nearest ``a`` and ``b`` (``query
        road_path``): the cheapest over the links between road ends, as DCS routes."""
        ra, ia, pa, _ = self.nearest(a)
        rb, ib, pb, _ = self.nearest(b)
        # From pa, out along its road to either end; into rb from either end, along it to pb.
        out = {0: [pa, *reversed(ra.points[:ia + 1])], -1: [pa, *ra.points[ia + 1:]]}
        into = {0: [*rb.points[:ib + 1], pb], -1: [*reversed(rb.points[ib + 1:]), pb]}
        # Costs are the links' (not metres: a road's end-to-end link is about 85% of its length);
        # a part of a road costs that share of its end-to-end link.
        def part(r: Road, pts: list[Pos]) -> float:
            return self.traverse(r) * _length(pts) / max(_length(r.points), 0.1)
        best: tuple[float, list[Pos]] | None = None
        if ra.id == rb.id:
            lo, hi = sorted(((ia, pa), (ib, pb)), key=lambda t: (t[0], _length([ra.points[t[0]], t[1]])))
            pts = [lo[1], *ra.points[lo[0] + 1:hi[0] + 1], hi[1]]
            best = (part(ra, pts), pts if (ia, pa) == lo else list(reversed(pts)))
        dist: dict[int, float] = {}
        prev: dict[int, int | None] = {}
        heap: list[tuple[float, int]] = []
        for (e, _), at in zip(ra.ends, (0, -1)):
            dist[e], prev[e] = part(ra, out[at]), None
            heapq.heappush(heap, (dist[e], e))
        # Never along the whole of the first or last road: it's left, or joined, part way.
        skip = {ra.ends[0][0], ra.ends[1][0], rb.ends[0][0], rb.ends[1][0]} if len(ra.ends) == 2 == len(rb.ends) else set()
        goal = {e: at for (e, _), at in zip(rb.ends, (0, -1))}
        done: set[int] = set()
        while heap:
            d, e = heapq.heappop(heap)
            if e in done:
                continue
            if best is not None and d >= best[0]:
                break
            done.add(e)
            if e in goal and not (ra.id == rb.id and prev[e] is None):
                total = d + part(rb, into[goal[e]])
                if best is None or total < best[0]:
                    best = (total, self._geometry(e, prev, out, into[goal[e]]))
            for t, c in self.links.get(e, []):
                if e in skip and t in skip and self.end_of[e][0] == self.end_of[t][0]:
                    continue   # end to end along the first or last road
                if d + c < dist.get(t, math.inf):
                    dist[t], prev[t] = d + c, e
                    heapq.heappush(heap, (d + c, t))
        if best is None:
            raise ValueError("no way along the roads")
        return best[1]

    def _geometry(self, last: int, prev: dict[int, int | None], out: dict[int, list[Pos]],
                  into: list[Pos]) -> list[Pos]:
        chain = [last]
        while prev[chain[-1]] is not None:
            chain.append(prev[chain[-1]])   # type: ignore[arg-type]
        chain.reverse()
        first_road, at = self.end_of[chain[0]]
        pts = list(out[at])
        for e, f in zip(chain, chain[1:]):
            if self.end_of[e][0] == self.end_of[f][0]:   # along a road, end to end
                r = self.roads[self.end_of[e][0]]
                _join(pts, r.points if self.end_of[e][1] == 0 else list(reversed(r.points)))
        _join(pts, into)
        return pts


JOIN_M = 250.0          # roads are joined within this of where they meet
JOIN_GAP_M = 40.0       # ...at points this close


def _join(pts: list[Pos], more: list[Pos]) -> None:
    """``more`` onto the end of ``pts`` where they meet. Roads overlap there: one runs on past the
    junction, or starts tens of metres back along the other, so whole roads end to end would
    double back. Within JOIN_M of the join on each, the pair of points (vertices of one, projected
    onto the other) that makes the way shortest: ``pts`` cut there, ``more`` from there."""
    if not pts or len(more) < 2:
        pts.extend(more)
        return
    # the tail of pts, back from its end: (index of the point it starts at, metres back)
    tail: list[tuple[int, float]] = [(len(pts) - 1, 0.0)]
    while tail[-1][0] > 0 and tail[-1][1] < JOIN_M:
        k = tail[-1][0]
        tail.append((k - 1, tail[-1][1] + math.hypot(pts[k].x - pts[k - 1].x, pts[k].y - pts[k - 1].y)))
    # the head of more: (index, metres along)
    head: list[tuple[int, float]] = [(0, 0.0)]
    while head[-1][0] < len(more) - 1 and head[-1][1] < JOIN_M:
        k = head[-1][0]
        head.append((k + 1, head[-1][1] + math.hypot(more[k + 1].x - more[k].x, more[k + 1].y - more[k].y)))
    best: tuple[float, int, Pos, int, Pos] | None = None   # (cost, cut pts after k, at, more from j, at)
    def consider(cost: float, k: int, at: Pos, j: int, frm: Pos) -> None:
        nonlocal best
        if best is None or cost < best[0]:
            best = (cost, k, at, j, frm)
    for (j, along) in head:                                  # more's points onto pts' tail
        for (k, back) in tail[1:]:
            a, b = pts[k], pts[k + 1]
            q, t = _project(more[j], a, b)
            d = math.hypot(q.x - more[j].x, q.y - more[j].y)
            if d <= JOIN_GAP_M:
                cut_back = back - t * math.hypot(b.x - a.x, b.y - a.y)
                consider(-cut_back + d - along, k, q, j, more[j])
    for (k, back) in tail:                                    # pts' points onto more's head
        for (j, along) in head[1:]:
            a, b = more[j - 1], more[j]
            q, t = _project(pts[k], a, b)
            d = math.hypot(q.x - pts[k].x, q.y - pts[k].y)
            if d <= JOIN_GAP_M:
                consider(-back + d - (along - (1 - t) * math.hypot(b.x - a.x, b.y - a.y)), k, pts[k], j - 1, q)
    if best is None:                                          # they don't meet: straight across
        pts.extend(more)
        return
    _, k, at, j, frm = best
    del pts[k + 1:]
    if math.hypot(at.x - pts[-1].x, at.y - pts[-1].y) > 0.01:
        pts.append(at)
    if math.hypot(frm.x - at.x, frm.y - at.y) > 0.01:
        pts.append(frm)
    pts.extend(more[j + 1:])


def load_near(theatre: str, near: Pos, radius: float = RADIUS_M, cache_dir: Path = CACHE_DIR) -> "RoadNet | None":
    """The cached roads with a point within ``radius`` of ``near``, as a RoadNet; None without a
    cache (tools/extract_roads.py) or roads there."""
    path = cache_path(theatre, cache_dir)
    if not path.is_file():
        return None
    r2 = radius * radius
    kept = []
    for r in json.loads(path.read_text()):
        if any((x - near.x) ** 2 + (y - near.y) ** 2 <= r2 for x, y in r["points"]):
            kept.append(Road(r["id"], r["type"], r["a"], r["b"], [Pos(x, y) for x, y in r["points"]],
                             r.get("props") or {}, [(e, [(t, c) for t, c in lk]) for e, lk in r.get("ends", [])]))
    return RoadNet(kept) if kept else None


def network(roads: Iterable[Road], near: Pos | None = None, radius: float = RADIUS_M) -> "RoadNet | None":
    """The roads with a point within ``radius`` of ``near`` (all, if None) as a RoadNet."""
    kept = [r for r in roads if near is None or any(math.hypot(p.x - near.x, p.y - near.y) <= radius for p in r.points)]
    return RoadNet(kept) if kept else None


def answer(net: RoadNet, what: str, data: dict) -> dict:
    """A mission bridge ``query`` reply for ``road_point`` / ``road_path``, from ``net``."""
    if what == "road_point":
        q = net.road_point(Pos(float(data["pos"]["x"]), float(data["pos"]["y"])))
        return {"found": True, "pos": {"x": q.x, "y": q.y}}
    if what == "road_path":
        a = Pos(float(data["from"]["x"]), float(data["from"]["y"]))
        b = Pos(float(data["to"]["x"]), float(data["to"]["y"]))
        try:
            pts = net.road_path(a, b)
        except ValueError:
            return {"points": []}
        return {"points": [{"x": p.x, "y": p.y} for p in pts]}
    raise ValueError(f"not a road query: {what}")


def caller(net: RoadNet):
    """A stand-in for the mission bridge's ``call`` that answers its road queries from ``net``
    (rides.find_start, rides.road_away), for replays and tests without DCS; other queries get {}."""
    async def call(op: str, data: dict) -> dict:
        if op == "query" and data.get("what") in ("road_point", "road_path"):
            return answer(net, data["what"], data)
        return {}
    return call
