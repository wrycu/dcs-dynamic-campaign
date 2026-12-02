"""An airbase's taxiway network, read from DCS's own files, and routes on it (proof P22, Run 30).

DCS keeps each airbase's taxiways and runways as a road network the aircraft AI taxis on:
``Mods/terrains/<theatre>/AirfieldsTaxiways/<Airbase_Name>.rn5`` in the DCS install. Nothing in
the Lua APIs plans a route on it for a vehicle, so the engine reads the file itself and gives the
ride's Humvee waypoints along the taxiways ("Off Road" waypoints, close together), instead of a
straight line across the ground.

The format isn't documented; what this reads (decoded 2026-11-27 from Khalkhalah.rn5, DCS 2.9.32):
after a header (at byte 32 a 32-bit length and ``t5::rn5file``, then 4 bytes) and a list of segment
type names (their count, then each as a 32-bit length and its characters: ``taxiway_15m``, ``taxiway_24m``, ``taxiway_34m``, ``runway_45m``...;
then stand and junction names), each edge is a record of 32-bit ints
``[?, edge id, type, node a, ?, node b, ?, 0, n]`` followed by ``n`` points of three float64s
``(x, height, z)`` in DCS world coordinates (x north, z east), then more data this doesn't use.
An edge's type is its index in the file's own list: a ``runway_*`` type is a runway (``vpp``,
``vpp_60`` on the Caucasus and Persian Gulf maps; index 3 at
Khalkhalah, but 2 at Prince Hassan, whose list starts ``taxiway_15m, taxiway_41m, runway_60m``). The polylines stop short of their junctions, so the network is joined by
the node ids, and each node sits where its edges' nearest ends are. Records are found by
scanning for that shape, which is robust to the parts not understood.
"""
from __future__ import annotations

import heapq
import json
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path

from .model import Pos
from .roads import simplify

RUNWAY = 3                 # the runway's edge type when a file's type names can't be read


def is_runway(type_name: str) -> bool:
    """A segment type that's a runway: Syria's ``runway_60m``; the Caucasus's and the Persian
    Gulf's ``vpp``, ``vpp_60`` (Russian ВПП, runway)."""
    t = type_name.lower()
    return t.startswith("runway") or t == "vpp" or t.startswith("vpp_")
RUNWAY_PENALTY = 20.0      # a metre of runway counts as this many (vehicles keep off it)
WORLD_M = 1.0e6            # coordinates beyond this aren't points
HEIGHT_M = 1.0e4
MAX_POINTS = 1000


@dataclass
class Edge:
    id: int
    type: int
    a: int
    b: int
    points: list[Pos]
    length: float = 0.0
    runway: bool | None = None     # from the file's type names; None: type == RUNWAY
    inside: bool = False           # runs through a building (a shelter's own line): campaign/ride.py's carve_paving

    def __post_init__(self) -> None:
        self.length = sum(math.dist((p.x, p.y), (q.x, q.y)) for p, q in zip(self.points, self.points[1:]))
        if self.runway is None:
            self.runway = self.type == RUNWAY


@dataclass
class TaxiNet:
    edges: list[Edge]
    nodes: dict[int, Pos] = field(default_factory=dict)
    _adj: dict[int, list[Edge]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        for e in self.edges:
            self._adj.setdefault(e.a, []).append(e)
            self._adj.setdefault(e.b, []).append(e)
        if not self.nodes:
            self.nodes = _node_positions(self.edges)

    # ----- geometry -----

    def through(self, near: Pos, radius: float, stub_m: float = 150.0) -> list[tuple[Pos, Pos]]:
        """The taxiways' segments within ``radius`` of ``near`` that aircraft taxi along: not the
        runways, not a stand's own lead-in (a line shorter than ``stub_m`` with a dead end: a shelter's
        is up to 125 m at Prince Hassan), and not
        a line through a building (a shelter's own)."""
        out = []
        for e in self.edges:
            if e.runway or e.inside or (e.length < stub_m and (len(self._adj.get(e.a, ())) == 1 or len(self._adj.get(e.b, ())) == 1)):
                continue
            for a, b in zip(e.points, e.points[1:]):
                if _d(near, _project(near, a, b)) <= radius:
                    out.append((a, b))
        return out

    def oriented(self, e: Edge, start_node: int) -> list[Pos]:
        """The edge's points running away from ``start_node``."""
        pts = e.points
        n = self.nodes[start_node]
        if _d(pts[-1], n) < _d(pts[0], n):
            return list(reversed(pts))
        return list(pts)

    def nearest(self, p: Pos, keep_off_runway: bool = True, keep_out: bool = False) -> tuple[Edge, int, Pos, float]:
        """The nearest point on the network to ``p``: (edge, segment index, the point, distance).
        ``keep_out``: not on an edge that runs through a building (``Edge.inside``)."""
        best: tuple[Edge, int, Pos, float] | None = None
        for e in self.edges:
            if keep_off_runway and e.runway:
                continue
            if keep_out and e.inside:
                continue
            for i, (a, b) in enumerate(zip(e.points, e.points[1:])):
                q = _project(p, a, b)
                d = _d(p, q)
                if best is None or d < best[3]:
                    best = (e, i, q, d)
        if best is None:
            if keep_out:
                return self.nearest(p, keep_off_runway)
            if keep_off_runway:
                return self.nearest(p, keep_off_runway=False)
            raise ValueError("empty taxiway network")
        return best

    # ----- routes -----

    def route(self, start: Pos, goal: Pos, tolerance_m: float = 2.0, keep_out: bool = False) -> list[Pos]:
        """A route from ``start`` to ``goal`` along the taxiways: straight onto the network at its
        nearest point, along it (keeping off the runway where it can), and straight off it to the
        goal. Thinned to ``tolerance_m``. ``keep_out`` (a vehicle, not a jet): edges through a
        building (``Edge.inside``: a shelter's own line, from its back wall out of its mouth) cost
        as the runway does and aren't joined or left (Run 57: the ride hopped from the road behind
        a shelter onto its line, and DCS's driver went round the shelter)."""
        def cost(e: Edge) -> float:
            return RUNWAY_PENALTY if e.runway or (keep_out and e.inside) else 1.0
        e0, i0, p0, _ = self.nearest(start, keep_out=keep_out)
        e1, i1, p1, _ = self.nearest(goal, keep_out=keep_out)
        if e0 is e1:   # the same edge: along it between the two points
            pts = e0.points
            if i0 <= i1:
                mid = pts[i0 + 1:i1 + 1]
            else:
                mid = list(reversed(pts[i1 + 1:i0 + 1]))
            if i0 == i1:
                mid = []
            return simplify([start, p0, *mid, p1, goal], tolerance_m)
        # Leaving the start's edge towards either of its nodes, arriving on the goal's edge from either.
        out = {e0.a: self._piece(e0, i0, p0, e0.a), e0.b: self._piece(e0, i0, p0, e0.b)}
        into = {e1.a: self._piece(e1, i1, p1, e1.a), e1.b: self._piece(e1, i1, p1, e1.b)}
        dist: dict[int, float] = {}
        prev: dict[int, tuple[int, Edge] | None] = {}
        heap: list[tuple[float, int]] = []
        for n, piece in out.items():
            c = _length(piece) * cost(e0)
            if c < dist.get(n, math.inf):
                dist[n], prev[n] = c, None
                heapq.heappush(heap, (c, n))
        done: set[int] = set()
        while heap:
            c, n = heapq.heappop(heap)
            if n in done:
                continue
            done.add(n)
            for e in self._adj.get(n, []):
                if e is e0 or e is e1:
                    continue
                m = e.b if e.a == n else e.a
                nc = c + e.length * cost(e)
                if nc < dist.get(m, math.inf):
                    dist[m], prev[m] = nc, (n, e)
                    heapq.heappush(heap, (nc, m))
        best_n, best_c = None, math.inf
        for n, piece in into.items():
            c = dist.get(n, math.inf) + _length(piece) * cost(e1)
            if c < best_c:
                best_n, best_c = n, c
        if best_n is None:
            raise ValueError("no route on the taxiways")
        chain: list[Pos] = []
        n = best_n
        legs: list[list[Pos]] = []
        while prev.get(n) is not None:
            m, e = prev[n]
            legs.append(self.oriented(e, m))
            n = m
        first = list(reversed(out[n]))     # p0 -> node n
        for leg in reversed(legs):
            chain.extend(leg)
        last = into[best_n]                # node -> p1
        pts = [start, *first, *chain, *last, goal]
        return simplify(pts, tolerance_m)

    def _piece(self, e: Edge, i: int, p: Pos, node: int) -> list[Pos]:
        """The part of edge ``e`` from point ``p`` (on segment ``i``) to its end at ``node``,
        listed from the node to p."""
        pts = e.points
        toward_end = _d(pts[-1], self.nodes[node]) < _d(pts[0], self.nodes[node])
        if toward_end:
            return list(reversed([p, *pts[i + 1:]]))
        return [*pts[:i + 1], p]


def route_length(points: list[Pos]) -> float:
    return _length(points)


# ---------- reading the file ----------

def type_names(data: bytes) -> list[str]:
    """The file's segment type names, in order (an edge's type indexes them); [] if not readable."""
    try:
        magic = struct.unpack_from("<i", data, 32)[0]      # the length of "t5::rn5file"
        if not 0 < magic < 32:
            return []
        o = 36 + magic + 4
        n = struct.unpack_from("<i", data, o)[0]
        if not 0 < n < 64:
            return []
        o, out = o + 4, []
        for _ in range(n):
            k = struct.unpack_from("<i", data, o)[0]
            if not 0 < k < 64:
                return []
            name = data[o + 4:o + 4 + k].decode("ascii")
            if not name.replace("_", "").isalnum():
                return []
            out.append(name)
            o += 4 + k
        return out
    except (struct.error, UnicodeDecodeError):
        return []


def parse(data: bytes) -> TaxiNet:
    """The network in an .rn5 file's bytes (see the module docstring)."""
    names = type_names(data)
    edges: dict[int, Edge] = {}
    o = 40
    size = len(data)
    while o < size - 24:
        n = struct.unpack_from("<i", data, o - 4)[0]
        if 2 <= n <= MAX_POINTS and o + 24 * n <= size and o >= 36:
            pts = [struct.unpack_from("<ddd", data, o + 24 * i) for i in range(n)]
            if all(_is_point(x, y, z) for x, y, z in pts):
                hdr = struct.unpack_from("<9i", data, o - 36)
                _, eid, etype, a, _, b, _, zero, _ = hdr
                if 0 <= eid < 100_000 and 0 <= etype < 64 and a >= 0 and b >= 0 and zero == 0 and eid not in edges:
                    edges[eid] = Edge(eid, etype, a, b, [Pos(x, z) for x, _, z in pts],
                                      runway=is_runway(names[etype]) if etype < len(names) else None)
                    o += 24 * n
                    continue
        o += 1
    if not edges:
        raise ValueError("no taxiway edges found")
    return TaxiNet([edges[k] for k in sorted(edges)])


def taxiways_file(dcs_dir: Path, theatre: str, airbase: str) -> Path:
    return dcs_dir / "Mods" / "terrains" / theatre / "AirfieldsTaxiways" / f"{airbase.replace(' ', '_')}.rn5"


def load(dcs_dir: Path, theatre: str, airbase: str) -> TaxiNet | None:
    """The airbase's network from the file named after it, or None if DCS has none by that name
    (see find: most names don't match)."""
    path = taxiways_file(dcs_dir, theatre, airbase)
    if not path.is_file():
        return None
    return parse(path.read_bytes())


MATCH_M = 1500.0           # an airbase this far outside a network's extent isn't that network's
INDEX_DIR = Path("build/taxinet")


def index(dcs_dir: Path, theatre: str, cache_dir: Path = INDEX_DIR) -> dict[str, list[float]]:
    """Every network file of the theatre by where it lies: {file stem: [min x, min y, max x, max y]},
    from parsing them all once (about 10 s for Syria's 225), cached in ``cache_dir`` while the
    files' sizes and times are the same. Files with no taxiways (helipads) aren't in it."""
    folder = dcs_dir / "Mods" / "terrains" / theatre / "AirfieldsTaxiways"
    files = sorted(folder.glob("*.rn5")) if folder.is_dir() else []
    if not files:
        return {}
    sig = [[p.name, p.stat().st_size, int(p.stat().st_mtime)] for p in files]
    cache = cache_dir / f"{theatre.lower()}.json"
    try:
        saved = json.loads(cache.read_text())
        if saved.get("files") == sig:
            return saved["extents"]
    except (OSError, ValueError, AttributeError):
        pass
    extents: dict[str, list[float]] = {}
    for p in files:
        try:
            net = parse(p.read_bytes())
        except ValueError:
            continue
        xs = [q.x for e in net.edges for q in e.points]
        ys = [q.y for e in net.edges for q in e.points]
        extents[p.stem] = [min(xs), min(ys), max(xs), max(ys)]
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"files": sig, "extents": extents}))
    except OSError:
        pass
    return extents


def _outside(ext: list[float], p: Pos) -> float:
    """How far ``p`` is outside the extent [min x, min y, max x, max y] (0 inside)."""
    dx = max(ext[0] - p.x, 0.0, p.x - ext[2])
    dy = max(ext[1] - p.y, 0.0, p.y - ext[3])
    return math.hypot(dx, dy)


def find(dcs_dir: Path, theatre: str, airbase: str, near: Pos | None,
         cache_dir: Path = INDEX_DIR) -> tuple[TaxiNet, str] | None:
    """The airbase's network and its file's name: the file named after it if that lies at ``near``
    (the airbase or its jets), else the file whose network does (After Run 41: DCS's file for "King
    Hussein Air College" is King_Hussein.rn5, and 147 of Syria's 225 airbase names match no file).
    Without ``near``, by name only. None if no network lies there."""
    try:
        named = load(dcs_dir, theatre, airbase)
    except ValueError:   # a file with no taxiways (a strip, a helipad)
        named = None
    if named is not None:
        if near is None:
            return named, taxiways_file(dcs_dir, theatre, airbase).stem
        xs = [q.x for e in named.edges for q in e.points]
        ys = [q.y for e in named.edges for q in e.points]
        if _outside([min(xs), min(ys), max(xs), max(ys)], near) <= MATCH_M:
            return named, taxiways_file(dcs_dir, theatre, airbase).stem
    if near is None:
        return None
    ext = index(dcs_dir, theatre, cache_dir)
    best = min(ext.items(), key=lambda kv: (_outside(kv[1], near),
                                            math.hypot((kv[1][0] + kv[1][2]) / 2 - near.x,
                                                       (kv[1][1] + kv[1][3]) / 2 - near.y)), default=None)
    if best is None or _outside(best[1], near) > MATCH_M:
        return None
    path = dcs_dir / "Mods" / "terrains" / theatre / "AirfieldsTaxiways" / f"{best[0]}.rn5"
    return parse(path.read_bytes()), best[0]


# ---------- helpers ----------

def _is_point(x: float, y: float, z: float) -> bool:
    return (abs(x) < WORLD_M and abs(z) < WORLD_M and abs(y) < HEIGHT_M and (abs(x) > 1 or abs(z) > 1)
            and math.isfinite(x) and math.isfinite(z))


def _node_positions(edges: list[Edge]) -> dict[int, Pos]:
    """Each node where its edges' ends meet: start from the mean of all their ends, then keep, for
    each edge, the end nearer the node, a few times over."""
    ends: dict[int, list[tuple[Pos, Pos]]] = {}
    for e in edges:
        pair = (e.points[0], e.points[-1])
        ends.setdefault(e.a, []).append(pair)
        ends.setdefault(e.b, []).append(pair)
    nodes: dict[int, Pos] = {}
    for n, pairs in ends.items():
        pts = [p for pair in pairs for p in pair]
        c = Pos(sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts))
        for _ in range(5):
            near = [min(pair, key=lambda p: _d(p, c)) for pair in pairs]
            c = Pos(sum(p.x for p in near) / len(near), sum(p.y for p in near) / len(near))
        nodes[n] = c
    # A node at the end of one edge only: its end is ambiguous from the mean; take the end of that
    # edge farther from the edge's other node.
    for e in edges:
        for n, other in ((e.a, e.b), (e.b, e.a)):
            if len(ends[n]) == 1 and other in nodes and len(ends[other]) > 1:
                first, last = e.points[0], e.points[-1]
                nodes[n] = first if _d(first, nodes[other]) > _d(last, nodes[other]) else last
    return nodes


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _length(points: list[Pos]) -> float:
    return sum(_d(p, q) for p, q in zip(points, points[1:]))


def _project(p: Pos, a: Pos, b: Pos) -> Pos:
    dx, dy = b.x - a.x, b.y - a.y
    seg2 = dx * dx + dy * dy
    if seg2 == 0:
        return a
    t = max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / seg2))
    return Pos(a.x + dx * t, a.y + dy * t)
