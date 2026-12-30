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
``[?, edge id, type, node a, a's port, node b, b's port, 0, n]`` followed by ``n`` points of three float64s
``(x, height, z)`` in DCS world coordinates (x north, z east), then ``n - 3`` and more data this doesn't use. The points
are a spline's, from node a to node b: the first and the last only shape its ends (they can lie hundreds of metres off), and the
taxiway runs from the second to the last but one (found 2026-12-29: so read, the ends at every junction of the Syria, Caucasus and
Persian Gulf maps meet within 12 m). Each edge at a junction has a port of its own there (0 to 3).
An edge's type is its index in the file's own list: a ``runway_*`` type is a runway (``vpp``,
``vpp_60`` on the Caucasus and Persian Gulf maps; index 3 at
Khalkhalah, but 2 at Prince Hassan, whose list starts ``taxiway_15m, taxiway_41m, runway_60m``). The network is joined by the node ids, and each node sits in the middle of its edges' ends there. Records are found by
scanning for that shape, which is robust to the parts not understood.
"""
from __future__ import annotations

import heapq
import json
import math
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .model import Pos
from .roads import simplify

RUNWAY = 3                 # the runway's edge type when a file's type names can't be read


def is_runway(type_name: str) -> bool:
    """A segment type that's a runway: Syria's ``runway_60m``; the Caucasus's and the Persian
    Gulf's ``vpp``, ``vpp_60`` (Russian ВПП, runway)."""
    t = type_name.lower()
    return t.startswith("runway") or t == "vpp" or t.startswith("vpp_")
SHARP_DEG = 130.0          # a jet can't turn this far round where two taxiways meet...
SHARP_COST_M = 5_000.0     # ...unless there's no other way
LOOK_M = 50.0              # at a junction, which way a taxiway goes: as far along it as this
ON_WAY_M = 3.0             # a taxiway this near the way for that far is the way
POCKET_M = 400.0           # taxiways that go nowhere but to stands, less than this of them in all: nobody takes that for the way out
PLAIN_DEG = 20.0           # the way's plain if every other one bends off this much more than it does
KEEP_DEG = 40.0            # less of a bend than this is keeping to a side, not turning
GAP_M = 130.0              # two taxiways this near each other, in line, that DCS's file doesn't join (``gaps``)
GAP_LEAST_M = 12.0
GAP_DEG = 12.0             # in line: no more of a bend than this at either end
GAP_BACK_M = 150.0         # looked for this far back from where they come together
GAP_NODES_M = 40.0         # which is one node, or two this near with a taxiway between
GAP_STEP_M = 4.0
GAP_DETOUR_M = 300.0       # and only if the way round is this much longer
SAME_M = 60.0              # choices to the same side this near each other are one
Step = tuple[int, int]     # an edge (its id) and the node it's left at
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
    _by_id: dict[int, Edge] = field(default_factory=dict, repr=False)
    names: list[tuple[Pos, str]] = field(default_factory=list)      # the runway ends', as painted: "27", "13R"

    def __post_init__(self) -> None:
        self._index()
        if not self.nodes:
            ends: dict[int, list[Pos]] = {}
            for e in self.edges:
                ends.setdefault(e.a, []).append(e.points[0])
                ends.setdefault(e.b, []).append(e.points[-1])
            self.nodes = {n: Pos(sum(p.x for p in v) / len(v), sum(p.y for p in v) / len(v)) for n, v in ends.items()}

    def _index(self) -> None:
        self._by_id, self._adj = {}, {}
        for e in self.edges:
            self._by_id[e.id] = e
            self._adj.setdefault(e.a, []).append(e)
            self._adj.setdefault(e.b, []).append(e)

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
        return list(e.points) if start_node == e.a else list(reversed(e.points))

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
        return simplify(self._way(start, goal, keep_out)[0], tolerance_m)

    def _way(self, start: Pos, goal: Pos, keep_out: bool = False) -> tuple[list[Pos], float]:
        """``route``'s points, all of them, and what it costs (metres of taxiing)."""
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
            return (pts := [start, p0, *mid, p1, goal]), _length(pts)
        into = {e1.a: self._piece(e1, i1, p1, e1.a), e1.b: self._piece(e1, i1, p1, e1.b)}
        sharp = 0.0 if keep_out else SHARP_COST_M
        dist, prev, out = self._spread(e0, i0, p0, cost, skip=e1, sharp=sharp)
        best, best_c = None, math.inf
        for (eid, n), c in dist.items():
            if n in into:
                c += _length(into[n]) * cost(e1) + (sharp if self._is_sharp(self._by_id[eid], n, e1) else 0.0)
                if c < best_c:
                    best, best_c = (eid, n), c
        if best is None:
            raise ValueError("no route on the taxiways")
        # p0 to the node, and from it to p1
        return [start, *self._chain(best, prev, out), *into[best[1]], goal], best_c

    # ----- what the file leaves out -----

    def gaps(self) -> list[tuple[Pos, Pos]]:
        """Where a jet can go straight on from one taxiway to another in line with it, if it's paved between, though DCS's file only
        has the two bending off to the same side to meet there: from where to where, the best first. King Abdullah II's apron is
        two such halves, and the way from one to the other was over the runway and all the way round (2026-12-30)."""
        ends = [(e, n) for e in self.edges if not e.runway and not e.inside and min(len(self._adj[e.a]), len(self._adj[e.b])) > 1
                for n in sorted({e.a, e.b})]
        found: list[tuple[float, Pos, Pos]] = []
        for i, (e, n) in enumerate(ends):
            for f, m in ends[i + 1:]:
                if e is f or _d(self.nodes[n], self.nodes[m]) > GAP_NODES_M or n != m and not any({g.a, g.b} == {n, m} for g in self._adj[n]):
                    continue
                best = None
                for s, p, h in self._back_from(e, n):
                    for t, q, g in self._back_from(f, m):
                        d = _d(p, q)
                        if not GAP_LEAST_M < d < GAP_M or s + t < GAP_LEAST_M:
                            continue
                        way = math.degrees(math.atan2(q.y - p.y, q.x - p.x))
                        x, y = abs((way - h) % 360 - 180), abs((way - g + 180) % 360 - 180)      # h, g: away from the node
                        if max(x, y) <= GAP_DEG and (best is None or d + 4 * (x + y) < best[0]):
                            best = d + 4 * (x + y), p, q
                if best is not None and self.needs(*best[1:]):
                    found.append(best)
        return [(p, q) for _, p, q in sorted(found, key=lambda t: t[0])]

    def _back_from(self, e: Edge, n: int) -> list[tuple[float, Pos, float]]:
        """Points along ``e`` from its node ``n``: how far, where, and which way it goes there (degrees)."""
        out, m, pts = [], 0.0, self.oriented(e, n)
        for a, b in zip(pts, pts[1:]):
            d, h, k = _d(a, b), math.degrees(math.atan2(b.y - a.y, b.x - a.x)), 0.0
            while k < d and m + k <= GAP_BACK_M:
                out.append((m + k, Pos(a.x + (b.x - a.x) * k / d, a.y + (b.y - a.y) * k / d), h))
                k += GAP_STEP_M
            m += d
            if m > GAP_BACK_M:
                break
        return out

    def needs(self, a: Pos, b: Pos) -> bool:
        """The way between them is a long way round, or turns a jet back on itself."""
        d = _d(a, b)
        x, y = (b.x - a.x) / d * GAP_STEP_M, (b.y - a.y) / d * GAP_STEP_M      # from a little before to a little after: not at a junction
        try:
            return self._way(Pos(a.x - x, a.y - y), Pos(b.x + x, b.y + y))[1] > d + GAP_DETOUR_M
        except ValueError:
            return True

    def join(self, a: Pos, b: Pos) -> None:
        """A taxiway straight between two points of others."""
        n, kind = self._node_at(a)
        m, _ = self._node_at(b)
        e = Edge(max(self._by_id) + 1, kind, n, m, [self.nodes[n], self.nodes[m]], runway=False)
        self.edges.append(e)
        self._index()

    def _node_at(self, p: Pos) -> tuple[int, int]:
        """The node there, a new one in the middle of its taxiway if there's none, and the taxiway's type."""
        e, i, q, _ = self.nearest(p)
        for n, end in ((e.a, e.points[0]), (e.b, e.points[-1])):
            if _d(end, q) < 1.0:
                return n, e.type
        n, k = max(self.nodes) + 1, max(self._by_id) + 1
        self.nodes[n] = q
        at = self.edges.index(e)
        self.edges[at:at + 1] = [Edge(k, e.type, e.a, n, [*(o for o in e.points[:i + 1] if _d(o, q) > 0.1), q], runway=e.runway, inside=e.inside),
                                 Edge(k + 1, e.type, n, e.b, [q, *(o for o in e.points[i + 1:] if _d(o, q) > 0.1)], runway=e.runway, inside=e.inside)]
        self._index()
        return n, e.type

    def route_to_node(self, start: Pos, goals: dict[int, float], cross: dict[int, float] | None = None,
                      tolerance_m: float = 2.0) -> tuple[list[Pos], int]:
        """A jet's route from ``start`` along the taxiways to the cheapest of the nodes ``goals`` (each with what being there
        costs, in metres of taxiing), and which. ``cross``: nodes that cost this much to go through (on a runway)."""
        def cost(e: Edge) -> float:
            return RUNWAY_PENALTY if e.runway else 1.0
        e0, i0, p0, _ = self.nearest(start)
        dist, prev, out = self._spread(e0, i0, p0, cost, cross=cross, sharp=SHARP_COST_M)
        best = min((k for k in dist if k[1] in goals), key=lambda k: (dist[k] + goals[k[1]], k), default=None)
        if best is None:
            raise ValueError("no route on the taxiways")
        return simplify([start, *self._chain(best, prev, out), self.nodes[best[1]]], tolerance_m), best[1]

    def choices(self, way: list[Pos], pockets: bool = True, passed_m: float = 0.0, heading: float | None = None) -> list[tuple[float, float]]:
        """Where a jet on the way could go wrong: how far along it, and the turn to take there (degrees, right positive). Only
        where taxiways meet, and not where the way is plainly the one that goes on: a bend with nowhere else to go is none.
        ``pockets``: count the ways that lead to a few stands and nothing else. Not the junctions in the first ``passed_m``.
        And the turn off a stand onto a taxiway that goes both ways: the stand's line may only bend one way, but the tarmac goes both
        (Ramat David, 2026-12-29). ``heading``: the jet's at the start, degrees true."""
        at = [0.0]
        for a, b in zip(way, way[1:]):
            at.append(at[-1] + _d(a, b))

        def along(m: float) -> Pos:
            i = next((i for i in range(1, len(at)) if at[i] >= m), len(at) - 1)
            t = max(0.0, min(1.0, (m - at[i - 1]) / ((at[i] - at[i - 1]) or 1.0)))
            return Pos(way[i - 1].x + (way[i].x - way[i - 1].x) * t, way[i - 1].y + (way[i].y - way[i - 1].y) * t)

        def off(p: Pos) -> float:
            return min(_d(p, _project(p, a, b)) for a, b in zip(way, way[1:]))

        def bearing(a: Pos, b: Pos) -> float:
            return math.degrees(math.atan2(b.y - a.y, b.x - a.x))

        def turn(a: float, b: float) -> float:
            return (b - a + 180) % 360 - 180
        found: list[tuple[float, float]] = []
        if len(way) > 1 and (out_ := self._off_stand(way, at)) is not None and out_ >= passed_m:
            ways = [bearing(along(m), along(m + 5.0)) for m in range(int(max(0.0, out_ - LOOK_M)), int(min(at[-1], out_ + LOOK_M)) - 5, 5)]
            if heading is not None and out_ <= LOOK_M:
                ways = [heading, *ways]
            t = sum(turn(a, b) for a, b in zip(ways, ways[1:]))       # all the way round, so it's never the wrong side
            if abs(t) >= KEEP_DEG:
                found.append((out_, t))
        for n, p in self.nodes.items():
            if len(self._adj.get(n, ())) < 3 or len(way) < 2 or off(p) > ON_WAY_M:
                continue
            m = min((at[i] + _d(a, q), _d(p, q)) for i, (a, b) in enumerate(zip(way, way[1:])) for q in (_project(p, a, b),)
                    if _d(p, q) <= ON_WAY_M)[0]
            if m < passed_m or at[-1] - m < 5.0:
                continue
            here = along(m)
            into = bearing(along(max(0.0, m - 15.0)), here) if m > 1.0 else bearing(here, along(m + 5.0))
            mine = turn(into, bearing(here, along(min(at[-1], m + LOOK_M))))
            others = []
            for e in self._adj[n]:
                line = self._on(e, n, LOOK_M)
                if all(off(q) <= ON_WAY_M for q in line) or (not pockets and self._pocket(e, n)):
                    continue
                t = turn(into, bearing(p, line[-1]))
                if abs(t) <= SHARP_DEG:
                    others.append(t)
            if others and abs(mine) + PLAIN_DEG > min(abs(t) for t in others):
                near = min(others, key=lambda t: abs(t - mine))
                found.append((m, mine if abs(mine) >= KEEP_DEG else math.copysign(max(abs(mine), 1.0), mine - near)))
        out: list[tuple[float, float]] = []
        for m, t in sorted(found):
            if out and m - out[-1][0] <= SAME_M and t * out[-1][1] > 0:
                out[-1] = (out[-1][0], max(out[-1][1], t, key=abs))
            else:
                out.append((m, t))
        return out

    def _off_stand(self, way: list[Pos], at: list[float]) -> float | None:
        """How far along the way it leaves the stand's own line for a taxiway that goes on the other way too; None: it doesn't
        start on one, or the other way there's nothing but stands."""
        def place(p: Pos) -> tuple[float, float]:       # how far off the way, and along it
            return min((_d(p, q), at[i] + _d(a, q)) for i, (a, b) in enumerate(zip(way, way[1:])) for q in (_project(p, a, b),))
        on = sorted((m, n) for n, p in self.nodes.items() if len(self._adj.get(n, ())) > 2 for off, m in (place(p),) if off <= ON_WAY_M)
        for m, n in on:
            back = ahead = None
            for e in self._adj[n]:
                off, there = place(self._on(e, n, min(10.0, e.length))[-1])
                if off <= ON_WAY_M and there < m - 1.0:
                    back = e
                elif off <= ON_WAY_M and there > m + 1.0:
                    ahead = e
            if back is None or not self._pocket(back, n):
                return None
            if ahead is not None and not self._pocket(ahead, n):
                return m if any(e is not back and e is not ahead and not self._pocket(e, n) for e in self._adj[n]) else None
        return None

    def _on(self, e: Edge, n: int, m: float) -> list[Pos]:
        """The taxiway from the node ``n`` along ``e`` for ``m`` metres, straight on where it meets others: a point every few."""
        out, left = [], m
        while True:
            pts = self.oriented(e, n)
            for a, b in zip(pts, pts[1:]):
                d = _d(a, b)
                steps = max(1, math.ceil(min(d, left) / 5.0))
                out += [Pos(a.x + (b.x - a.x) * k * min(d, left) / steps / (d or 1.0), a.y + (b.y - a.y) * k * min(d, left) / steps / (d or 1.0))
                        for k in range(1, steps + 1)]
                left -= d
                if left <= 0:
                    return out
            n = e.b if e.a == n else e.a
            came = math.atan2(pts[-1].y - pts[-2].y, pts[-1].x - pts[-2].x)

            def bend(o: Edge, n: int = n, came: float = came) -> float:
                q = self.oriented(o, n)
                return abs((math.atan2(q[1].y - q[0].y, q[1].x - q[0].x) - came + math.pi) % (2 * math.pi) - math.pi)
            on = [o for o in self._adj[n] if o is not e and len(o.points) > 1]
            if not on:
                return out
            e = min(on, key=bend)

    def _pocket(self, e: Edge, n: int) -> bool:
        """The taxiway ``e`` from the node ``n`` leads to a few stands and nowhere else."""
        seen, todo, total = {e.id}, [(e, e.b if e.a == n else e.a)], 0.0
        while todo:
            by, m = todo.pop()
            total += by.length
            if by.runway or m == n or total > POCKET_M:
                return False
            for o in self._adj[m]:
                if o.id not in seen:
                    seen.add(o.id)
                    todo.append((o, o.b if o.a == m else o.a))
        return True

    def _is_sharp(self, e: Edge, n: int, to: Edge) -> bool:
        """Going from edge ``e`` through node ``n`` onto ``to`` turns a jet round further than it can."""
        a, b = self.oriented(e, n), self.oriented(to, n)
        d = math.atan2(b[1].y - b[0].y, b[1].x - b[0].x) - math.atan2(a[0].y - a[1].y, a[0].x - a[1].x)
        return abs((math.degrees(d) + 180) % 360 - 180) > SHARP_DEG

    def _spread(self, e0: Edge, i0: int, p0: Pos, cost: Callable[[Edge], float], skip: Edge | None = None,
                cross: dict[int, float] | None = None, sharp: float = 0.0) -> tuple[dict[Step, float], dict[Step, Step | None], dict[int, list[Pos]]]:
        """Dijkstra from the point ``p0`` on edge ``e0`` (segment ``i0``), leaving it towards either of its nodes. Its steps are
        an edge and the node it's left at, as what's a turn too sharp depends on the way in (``sharp``: what one costs): what each
        costs, the step before it (None: straight from p0), and the pieces of ``e0`` (node to p0)."""
        out = {e0.a: self._piece(e0, i0, p0, e0.a), e0.b: self._piece(e0, i0, p0, e0.b)}
        dist: dict[Step, float] = {}
        prev: dict[Step, Step | None] = {}
        heap: list[tuple[float, Step]] = []
        for n, piece in out.items():
            dist[e0.id, n], prev[e0.id, n] = _length(piece) * cost(e0), None
            heapq.heappush(heap, (dist[e0.id, n], (e0.id, n)))
        done: set[Step] = set()
        while heap:
            c, k = heapq.heappop(heap)
            if k in done:
                continue
            done.add(k)
            by, n = self._by_id[k[0]], k[1]
            c += (cross or {}).get(n, 0.0)
            for e in self._adj.get(n, []):
                if e is e0 or e is skip or e is by:
                    continue
                m = e.b if e.a == n else e.a
                nc = c + e.length * cost(e) + (sharp if sharp and self._is_sharp(by, n, e) else 0.0)
                if nc < dist.get((e.id, m), math.inf):
                    dist[e.id, m], prev[e.id, m] = nc, k
                    heapq.heappush(heap, (nc, (e.id, m)))
        return dist, prev, out

    def _chain(self, k: Step, prev: dict[Step, Step | None], out: dict[int, list[Pos]]) -> list[Pos]:
        """The points of the way ``_spread`` found to the step ``k``."""
        legs: list[list[Pos]] = []
        while (before := prev.get(k)) is not None:
            legs.append(self.oriented(self._by_id[k[0]], before[1]))
            k = before
        return [*reversed(out[k[1]]), *(p for leg in reversed(legs) for p in leg)]

    def _piece(self, e: Edge, i: int, p: Pos, node: int) -> list[Pos]:
        """The part of edge ``e`` from point ``p`` (on segment ``i``) to its end at ``node``,
        listed from the node to p."""
        if node == e.b:
            return list(reversed([p, *e.points[i + 1:]]))
        return [*e.points[:i + 1], p]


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
                    after = o + 24 * n
                    if n > 3 and after + 4 <= size and struct.unpack_from("<i", data, after)[0] == n - 3:
                        pts = pts[1:-1]     # a spline: its first and last points aren't on it
                    edges[eid] = Edge(eid, etype, a, b, [Pos(x, z) for x, _, z in pts],
                                      runway=is_runway(names[etype]) if etype < len(names) else None)
                    o += 24 * n
                    continue
        o += 1
    if not edges:
        raise ValueError("no taxiway edges found")
    return TaxiNet([edges[k] for k in sorted(edges)], names=_painted(data))


# A named point (a runway's end, a stand): its place, NAME_AT bytes on its name's length, and the name. A runway's may have
# its number in the file first: "1#27".
NAME_AT = 160
NAMED = re.compile(rb"[\x02-\x06]\x00\x00\x00(?:\d#)?([0-3]\d[LRC]?)")


def _painted(data: bytes) -> list[tuple[Pos, str]]:
    """Every point with a name like a runway's. The stands' are among them: only those at a runway's end count
    (campaign/taxi_brief.py)."""
    out = []
    for m in NAMED.finditer(data):
        o = m.start() - NAME_AT
        if o < 0 or data[m.start()] != m.end() - m.start() - 4:
            continue
        x, y, z = struct.unpack_from("<ddd", data, o)
        if _is_point(x, y, z):
            out.append((Pos(x, z), m[1].decode()))
    return out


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
    """For roads whose ends aren't known to be in order (campaign/roadnet.py): each node where its edges' ends meet: start from the mean of all their ends, then keep, for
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
