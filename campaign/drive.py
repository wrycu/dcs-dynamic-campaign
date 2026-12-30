"""Where the rides' Humvee may drive, and its way there: only on tarmac and roads, round everything solid.

Asked 2026-12-29, after a ride went through a container, a hedge, two fences, a hangar and past an A-10. DCS's object search
doesn't return walls, fences, containers or parked cars; those come from the terrain's scene file (campaign/scene.py). DCS says
where tarmac and roads are, and the ride never leaves them: if there's no way on them, there's no ride.

- ``Ground`` is what doesn't change: DCS's surface types (``surface_grid``), the taxiways' and roads' own lines, the runways
  (kept off), and the buildings (``ride.Footprint``).
- ``Space`` is that and what's parked and placed there now, on a grid of CELL, with ``clear`` metres kept from everything.
- ``plan`` finds the start and the way together: a search out from the stops by the jets' noses to every place a ride could
  start at, so a building there's no clean way from is never the start.
- ``faults`` checks the points as they're sent against the outlines themselves, not the grid.

DCS's driver keeps within about 2.5 m of "Off Road" lines if it's given points often enough and slow enough round the corners
(``waypoints``); one that strays is told its way again (``rejoin``).
Pure planning; campaign/rides.py asks DCS and drives.
"""
from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from . import ride
from .model import Pos
from .ride import Footprint, Leg
from .taxinet import TaxiNet

CELL = 2.5               # the grid
WIDE = 5.0               # DCS's surface types are asked for this far apart
TAXI_HALF_M = 6.0        # tarmac this far to each side of a taxiway's line, whatever DCS's surface types say
ROAD_HALF_M = 3.0        # and road, of a road's
RUNWAY_HALF_M = 35.0     # not this near a runway's line
CLEARS = (3.0, 2.0)      # kept from everything solid, from the Humvee's middle (it's 2.2 m wide): the second if there's no way
EVEN_M = 2.5             # little bends are straightened out by up to this much
SLACK_M = 0.6            # a line may come this much nearer than that: the grid's coarseness
OFF_OK_M = 2             # a way may be off the tarmac for this far in all: a corner of the grid,
EASE_OFF_M = 12          # and this much for a bend that's eased (``Space.ease``)
EASE_M = 24.0            # which reaches this far to each side of it
EASE_DEG = 60.0          # a bend, or two close together, of this much in all is eased
NEAR_M = 4.0             # within this much more it's dearer
NEAR_COST, EDGE_COST = 1.8, 1.5
LONGEST_M = 2000.0       # no longer a ride than this (2.5 min), but from a start the user marked
LONGEST_MARKED_M = 4000.0
SHORT_M = 300.0          # a shorter one is hardly a ride: only if there's nothing farther near enough
BUILDING_M = 60.0        # a start is this near its building, in plain sight of it
OFF_COST = 10.0          # and each metre off it is worth this many of driving
HUT_M = 10.0             # a building narrower than this is a shed, not somewhere pilots come out of
SEEN_M = 2.0             # smaller things than this don't hide a building
MARK_M = 40.0            # and this near the user's mark, if that's off the tarmac
JET_START_M = 60.0       # no start this near the jets
OPEN_M = (250.0, 500.0)  # nothing to start beside: somewhere this far along
ACROSS_M = (25.0, 15.0)  # it comes up to the nose from the side, straight for this far
AWAY_M = (150.0, 300.0)  # after the last stop: on to somewhere this far off
OUT_M = (0.0, 4.0, 8.0, 12.0, 18.0, 25.0)              # the stop: this much further out than it should be,
SIDE_M = (0.0, 5.0, -5.0, 10.0, -10.0, 15.0, -15.0)    # and to a side, if something's there
JET_HALF_L, JET_HALF_W = 9.5, 8.5                      # a fighter's outline
SHED_M = 8.0              # a building this big can have a taxiway into it
PIN_M = 25.0              # DCS is given a point at least this often: on a 140 m straight it went its own way, by 22 m (2026-12-29)
CORNER_M = 10.0           # a corner is what it turns within this far to each side...
S_M = 15.0                # bends this near each other are one
CORNER_DEG = 20.0         # ...if that's as much as this
CORNER_MS2 = 2.0          # it takes one at this much sideways: 90 degrees at 18 km/h, 45 at 25 (2026-12-29: 90 at 36 km/h went 15 m wide,
                          # through a wall; 56 at 30 km/h stayed within 2 m)
SLOWEST_MS = 3.5
BRAKE_MS2 = 1.2           # and slows down for it at this
CLOSE_PIN_M = 8.0         # with points this often while it does
REJOIN_M = (10.0, 16.0, 25.0, 40.0, -15.0, -30.0)   # off its line, it comes back to it this far on (or back): the first that's clear
BODY_M = 1.9              # nothing solid this near its middle when it has strayed
TURN_M = (9.0, 12.0, 7.5)   # it turns round in circles of this radius, the first there's room for
TURN_DEG = 50.0           # a way that sets off this far from where it's facing needs one
TURN_STEP_DEG = 15.0
HUGE_M = 400.0           # a "building" this big is ground
Cell = tuple[int, int]


class NoWay(ValueError):
    """There's no clean way."""


@dataclass
class Jet:
    pos: Pos
    heading: float
    stop_m: float = ride.STOP_M


@dataclass
class Start:
    """A place a ride could start at: a building, or the user's mark."""
    pos: Pos
    what: str
    cost: float = 0.0        # metres of driving it's worse than the best
    marked: bool = False


@dataclass
class Plan:
    start: Pos
    beside: str
    legs: list[Leg]


def cell(p: Pos) -> Cell:
    return round(p.x / CELL), round(p.y / CELL)


def at(c: Cell) -> Pos:
    return Pos(c[0] * CELL, c[1] * CELL)


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _band(points: list[Pos], half: float, size: float) -> Iterable[Cell]:
    """The cells (of ``size``) within ``half`` of a line."""
    r = int(math.ceil(half / size))
    for a, b in zip(points, points[1:]):
        n = max(1, int(_d(a, b) / size) + 1)
        for k in range(n + 1):
            x, y = a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n
            i0, j0 = round(x / size), round(y / size)
            for i in range(i0 - r, i0 + r + 1):
                for j in range(j0 - r, j0 + r + 1):
                    if math.hypot(i * size - x, j * size - y) <= half:
                        yield i, j


def jet_outline(pos: Pos, heading: float) -> Footprint:
    c, s = math.cos(heading), math.sin(heading)
    return Footprint(pos, [Pos(pos.x + c * f - s * r, pos.y + s * f + c * r) for f, r in (
        (-JET_HALF_L, -JET_HALF_W), (JET_HALF_L, -JET_HALF_W), (JET_HALF_L, JET_HALF_W), (-JET_HALF_L, JET_HALF_W))], type="jet")


def _reach(f: Footprint) -> tuple[float, float, float, float]:
    if f.corners:
        xs, ys = [c.x for c in f.corners], [c.y for c in f.corners]
        return min(xs), max(xs), min(ys), max(ys)
    return f.pos.x - f.radius, f.pos.x + f.radius, f.pos.y - f.radius, f.pos.y + f.radius


def _marks(things: Iterable[Footprint], clear: float) -> tuple[set[Cell], set[Cell]]:
    """The cells too near them, and those only just far enough."""
    shut: set[Cell] = set()
    near: set[Cell] = set()
    m = clear + NEAR_M
    for f in things:
        x0, x1, y0, y1 = _reach(f)
        for i in range(math.floor((x0 - m) / CELL), math.ceil((x1 + m) / CELL) + 1):
            for j in range(math.floor((y0 - m) / CELL), math.ceil((y1 + m) / CELL) + 1):
                if (i, j) not in shut and (d := f.distance(at((i, j)))) < m:
                    (shut if d < clear else near).add((i, j))
    return shut, near


class Ground:
    def __init__(self, net: TaxiNet | None = None, roads: Iterable[list[Pos]] = ()) -> None:
        self.net = net
        self.wide: set[Cell] = set()          # DCS's tarmac and road, WIDE apart
        self.lines: set[Cell] = set()         # along the taxiways and roads
        self.runway: set[Cell] = set()
        self.buildings: list[Footprint] = []
        self._seen: set[tuple[str, int, int]] = set()
        self._marked: dict[float, tuple[set[Cell], set[Cell]]] = {}
        self._sights: dict[Any, dict[Cell, float]] = {}
        for e in net.edges if net is not None else ():
            if e.runway:
                self.runway.update(_band(e.points, RUNWAY_HALF_M, CELL))
            else:
                self.lines.update(_band(e.points, TAXI_HALF_M, CELL))
        for pts in roads:
            self.lines.update(_band(pts, ROAD_HALF_M, CELL))

    def add_rows(self, x0: float, y0: float, rows: list[str]) -> int:
        """A ``surface_grid`` answer (WIDE cells, rows north): how much of it is tarmac or road."""
        i0, j0, n = round(x0 / WIDE), round(y0 / WIDE), 0
        for i, row in enumerate(rows):
            for j, ch in enumerate(row):
                if ch in (ride.SURFACE_RUNWAY, ride.SURFACE_ROAD):
                    self.wide.add((i0 + i, j0 + j))
                    n += 1
        return n

    def add_buildings(self, things: Iterable[Footprint]) -> None:
        for f in things:
            k = (f.type.lower(), round(f.pos.x), round(f.pos.y))
            x0, x1, y0, y1 = _reach(f)
            if k in self._seen or max(x1 - x0, y1 - y0) > HUGE_M:
                continue
            self._seen.add(k)
            self.buildings.append(f)
            if f.corners and self.net is not None and min(x1 - x0, y1 - y0) >= SHED_M:   # a shelter's own line isn't a taxiway others use (TaxiNet.through)
                for e in self.net.edges:
                    if not e.runway and not e.inside and any(f.distance(ride._seg_point(f.pos, a, b)) == 0.0
                                                             for a, b in zip(e.points, e.points[1:])):
                        e.inside = True
        self._marked.clear()

    def surface(self, c: Cell) -> bool:
        """Tarmac or road, and not the runway."""
        if c in self.runway:
            return False
        if c in self.lines:
            return True
        i, j = c   # between two of DCS's points: both of them
        return all((a, b) in self.wide for a in {i // 2, (i + 1) // 2} for b in {j // 2, (j + 1) // 2})

    def in_sight(self, own: Footprint) -> dict[Cell, float]:
        """The tarmac round a building with nothing built between them, and how far each bit is from its wall."""
        key = (own.type, own.pos, len(self.buildings), len(self.wide))
        if key in self._sights:
            return self._sights[key]
        reach = BUILDING_M + max(_d(own.pos, c) for c in own.corners)
        hidden: set[tuple[int, int]] = set()       # metre by metre, what's in the way
        for f in self.buildings:
            r = _reach(f)
            if f is own or not f.corners or max(r[1] - r[0], r[3] - r[2]) < SEEN_M \
                    or r[0] > own.pos.x + reach or r[1] < own.pos.x - reach or r[2] > own.pos.y + reach or r[3] < own.pos.y - reach:
                continue
            hidden.update((i, j) for i in range(math.floor(r[0]) - 1, math.ceil(r[1]) + 2) for j in range(math.floor(r[2]) - 1, math.ceil(r[3]) + 2)
                          if f.distance(Pos(i, j)) < 0.75)
        out = {}
        n, (i0, j0) = int(reach / CELL), cell(own.pos)
        walls = list(zip(own.corners, own.corners[1:] + own.corners[:1]))
        for c in ((i, j) for i in range(i0 - n, i0 + n + 1) for j in range(j0 - n, j0 + n + 1)):
            p = at(c)
            if not self.surface(c) or not 0 < (d := own.distance(p)) <= BUILDING_M:
                continue
            w = min((ride._seg_point(p, a, b) for a, b in walls), key=lambda q: _d(p, q))
            m = math.ceil(d)      # to 2 m off: what's built onto its wall doesn't hide it
            if not any((round(p.x + (w.x - p.x) * k / m), round(p.y + (w.y - p.y) * k / m)) in hidden for k in range(m - 1)):
                out[c] = d
        self._sights[key] = out
        return out

    def marks(self, clear: float) -> tuple[set[Cell], set[Cell]]:
        if clear not in self._marked:
            self._marked[clear] = _marks(self.buildings, clear)
        return self._marked[clear]


NEXT = [(i, j, math.hypot(i, j) * CELL) for i in (-1, 0, 1) for j in (-1, 0, 1) if i or j]


class Space:
    """The ground with what stands on it now."""

    def __init__(self, ground: Ground, placed: Iterable[Footprint] = (), clear: float = CLEARS[0]) -> None:
        self.ground, self.placed, self.clear = ground, list(placed), clear
        self.shut, self.near = ground.marks(clear)
        self.shut2, self.near2 = _marks(self.placed, clear)
        self._cost: dict[Cell, float] = {}

    def cost(self, c: Cell) -> float:
        """What a metre there counts as; 0: not to be driven on."""
        v = self._cost.get(c)
        if v is None:
            if c in self.shut or c in self.shut2 or not self.ground.surface(c):
                v = 0.0
            else:
                v = NEAR_COST if c in self.near or c in self.near2 else 1.0
                if not self.inner(c):
                    v *= EDGE_COST
            self._cost[c] = v
        return v

    def inner(self, c: Cell) -> bool:
        """With tarmac or road all round it."""
        s = self.ground.surface
        return s((c[0] + 1, c[1])) and s((c[0] - 1, c[1])) and s((c[0], c[1] + 1)) and s((c[0], c[1] - 1))

    def free(self, p: Pos) -> bool:
        return self.cost(cell(p)) > 0

    def line(self, a: Pos, b: Pos, edge: set[Cell] | frozenset[Cell] | None = frozenset()) -> bool:
        """Straight from a to b, well on the tarmac and well clear of everything, but in the cells of ``edge`` (None: anywhere it
        can drive will do)."""
        n = max(1, math.ceil(_d(a, b)))
        for k in range(n + 1):
            c = cell(Pos(a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n))
            v = self.cost(c)
            if not v or edge is not None and v > 1.0 and c not in edge:
                return False
        return True

    def search(self, sources: dict[Cell, float], goals: dict[Cell, float], longest: float,
               short: float = 0.0) -> tuple[dict[Cell, float], dict[Cell, Cell | None], Cell | None]:
        """Out from ``sources`` (what each costs to begin with) to the cheapest of ``goals`` (likewise): what every cell reached
        costs, where it was reached from, and the goal. A way shorter than ``short`` counts for more."""
        dist = dict(sources)
        prev: dict[Cell, Cell | None] = {c: None for c in sources}
        heap = [(d, c) for c, d in sources.items()]
        heapq.heapify(heap)
        done: set[Cell] = set()
        best, won = math.inf, None
        least = min(goals.values(), default=0.0)
        cost = self.cost
        while heap:
            d, c = heapq.heappop(heap)
            if c in done:
                continue
            if d > longest or d + least >= best:
                break
            done.add(c)
            if c in goals and (total := d + goals[c] + 2 * max(0.0, short - d)) < best:
                best, won = total, c
            i, j = c
            for di, dj, m in NEXT:
                q = (i + di, j + dj)
                if q in done:
                    continue
                k = cost(q)
                if not k or di and dj and not (cost((i + di, j)) and cost((i, j + dj))):
                    continue
                nd = d + m * k
                if nd < dist.get(q, math.inf):
                    dist[q], prev[q] = nd, c
                    heapq.heappush(heap, (nd, q))
        return {c: dist[c] for c in done}, prev, won

    def pull(self, cells: list[Cell]) -> list[Pos]:
        """Straight where it can be, from each point as far on as there's a good line to; then the little bends the grid leaves
        in a narrow road out."""
        edge = {c for c in cells if self.cost(c) > 1.0}
        pts = [at(c) for c in cells]
        out, i = [pts[0]], 0
        while i < len(pts) - 1:
            good, step = i + 1, 8
            while i + step < len(pts) and self.line(pts[i], pts[i + step], edge):
                good, step = i + step, step * 2
            lo, hi = good, min(len(pts) - 1, i + step)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if self.line(pts[i], pts[mid], edge):
                    lo = mid
                else:
                    hi = mid - 1
            i = max(lo, i + 1)
            out.append(pts[i])
        even, i = [out[0]], 0
        while i < len(out) - 1:
            j = i + 1
            while (j + 1 < len(out) and all(_d(q, ride._seg_point(q, out[i], out[j + 1])) <= EVEN_M for q in out[i + 1:j + 1])
                   and self.line(out[i], out[j + 1], None)):
                j += 1
            i = j
            even.append(out[i])
        return self.ease(even)

    def ease(self, pts: list[Pos]) -> list[Pos]:
        """Bends right after each other taken out, cutting the corner over a little verge if nothing solid is near. DCS's driver doesn't
        make the second of two within 10 m or so, and goes straight on, however slowly it drives: 23 m off its line at Ramat David
        (2026-12-29), through a lamp post's fence and into a wall at King Abdullah II (2026-12-30)."""
        off = 0
        for _ in range(12):
            tight = [m for m, turn, n in _bends(pts) if n > 1 and turn >= math.radians(EASE_DEG)]
            best = None
            total = ride.route_length(pts)
            now = _winding(pts)
            for m in tight:
                for a in range(0, int(EASE_M) + 1, 4):
                    for b in range(4, int(EASE_M) + 1, 4):
                        if m - a < 0 or m + b > total:
                            continue
                        head, tail = ride.cut(pts, m - a) if m - a > 0.1 else pts[:1], _from(pts, m + b)
                        new = [*head, *tail]
                        less = now - _winding(new)
                        if less < math.radians(20) or best is not None and less <= best[0] + 0.01:
                            continue
                        grass = self._verge(head[-1], tail[0])
                        if grass is not None and off + grass <= EASE_OFF_M:
                            best = less, new, grass
            if best is None:
                return pts
            pts, off = best[1], off + best[2]
        return pts

    def _verge(self, a: Pos, b: Pos) -> int | None:
        """How many metres of a line are off the tarmac; None if there's something solid near it, or a runway."""
        n, off = max(1, math.ceil(_d(a, b))), 0
        for k in range(n + 1):
            c = cell(Pos(a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n))
            if c in self.shut or c in self.shut2 or c in self.ground.runway:
                return None
            off += not self.ground.surface(c)
        return off


def _from(points: list[Pos], m: float) -> list[Pos]:
    """The rest of a way from ``m`` metres along it."""
    head = ride.cut(points, m)
    return [head[-1], *(p for p in points[len(head) - 1:] if _d(p, head[-1]) > 0.1)]


def _bends(points: list[Pos]) -> list[tuple[float, float, int]]:
    """Each bend: how far along, how much is turned within S_M after it, all told, and in how many bends."""
    m, each = 0.0, []
    for a, b, c in zip(points, points[1:], points[2:]):
        m += _d(a, b)
        if (t := _off(math.atan2(c.y - b.y, c.x - b.x), math.atan2(b.y - a.y, b.x - a.x))) > math.radians(10):
            each.append((m, t))
    return [(m, sum(near), len(near)) for m, _ in each for near in ([t for x, t in each if 0 <= x - m <= S_M],)]


def _winding(points: list[Pos]) -> float:
    """How tight its bends are, all told: those close together count together."""
    return sum(turn for _, turn, _ in _bends(points))


def _chain(prev: dict[Cell, Cell | None], c: Cell) -> list[Cell]:
    out = [c]
    while (p := prev[out[-1]]) is not None:
        out.append(p)
    return out


def stops(space: Space, jet: Jet) -> dict[Cell, tuple[float, Pos | None]]:
    """Where the Humvee can come up to a jet's nose: a cell to be at, what's wrong with it (metres), and the stop straight on
    from there, across the nose (None: that cell's the stop)."""
    c, s = math.cos(jet.heading), math.sin(jet.heading)
    out: dict[Cell, tuple[float, Pos | None]] = {}

    def add(p: Pos, cost: float, stop: Pos | None) -> None:
        k = cell(p)
        if k not in out or cost < out[k][0]:
            out[k] = (cost, stop)
    for x in OUT_M:
        for y in SIDE_M:
            f = jet.stop_m + x
            p = Pos(jet.pos.x + c * f - s * y, jet.pos.y + s * f + c * y)
            if not space.free(p):
                continue
            bad = 4 * x + 5 * abs(y)
            for way in (1, -1):
                for m in ACROSS_M:
                    q = Pos(p.x + s * m * way, p.y - c * m * way)
                    if space.line(q, p, None):
                        add(q, bad + ACROSS_M[0] - m, p)
                        break
            add(p, bad + 80, None)
    if not out:      # nowhere ahead of it: anywhere near
        for r in range(12, 62, 5):
            for k in range(24):
                a = jet.heading + k * math.pi / 12
                p = Pos(jet.pos.x + r * math.cos(a), jet.pos.y + r * math.sin(a))
                if space.free(p):
                    add(p, 200 + 5 * r + 60 * (1 - math.cos(a - jet.heading)), None)
    return out


def _near_cells(space: Space, p: Pos, within: float) -> Iterable[tuple[Cell, float]]:
    r, (i0, j0) = int(within / CELL), cell(p)
    for i in range(i0 - r, i0 + r + 1):
        for j in range(j0 - r, j0 + r + 1):
            d = _d(at((i, j)), p)
            if d <= within and space.cost((i, j)):
                yield (i, j), d


def _beside(space: Space, s: Start) -> Iterable[tuple[Cell, float]]:
    """Where a ride could start by a building, and how far off its wall: with no other wall, fence or building between."""
    own = next((f for f in space.ground.buildings if f.corners and f.type.lower() == s.what.lower() and _d(f.pos, s.pos) < 2.0), None)
    if own is None:       # its size isn't known
        yield from _near_cells(space, s.pos, BUILDING_M)
        return
    if min(_d(own.corners[0], own.corners[1]), _d(own.corners[1], own.corners[2])) < HUT_M and not ride.proper_start(s.what):
        return
    yield from ((c, d) for c, d in space.ground.in_sight(own).items() if space.cost(c))


def _begin(space: Space, here: Pos) -> tuple[Cell, Pos]:
    """The cell to set off from, and the first point: ``here`` itself if it's all right."""
    if space.free(here):
        return cell(here), here
    c = min(_near_cells(space, here, MARK_M), key=lambda t: t[1], default=None)
    if c is None:
        raise NoWay("no tarmac or road there")
    return c[0], at(c[0])


def _leg(space: Space, cells: list[Cell], first: Pos, stop: Pos | None, jet: int | None) -> Leg:
    pts = space.pull(cells)
    if _d(first, pts[0]) > 0.1:
        pts[0] = first
    if stop is not None:
        pts.append(stop)
    elif len(pts) == 1:
        pts.append(pts[0])
    return Leg(pts[-1], pts, jet)


def way(space: Space, here: Pos, to: Pos) -> Leg:
    """From one place to another."""
    c, first = _begin(space, here)
    if not space.free(to):
        raise NoWay("it's not clear there")
    _, prev, won = space.search({c: 0.0}, {cell(to): 0.0}, LONGEST_MARKED_M)
    if won is None:
        raise NoWay("no way there on tarmac and roads")
    cells = _chain(prev, won)[::-1]
    return _leg(space, cells, first, to if _d(at(cells[-1]), to) > 0.1 else None, 0)


def _start(space: Space, jets: list[Jet], starts: list[Start]) -> tuple[Pos, str, list[Cell], Pos | None, int]:
    """The best start with a clean way to one of the jets: the start, what it's beside, the way, the stop and which jet."""
    seeds: dict[Cell, tuple[float, Pos | None, int]] = {}
    for n, jet in enumerate(jets):
        for c, (cost, stop) in stops(space, jet).items():
            if c not in seeds or cost < seeds[c][0]:
                seeds[c] = (cost, stop, n)
    if not seeds:
        raise NoWay("nowhere clear to stop by the jet")
    sources = {c: v[0] for c, v in seeds.items()}

    def found(prev: dict[Cell, Cell | None], c: Cell, first: Pos, what: str) -> tuple[Pos, str, list[Cell], Pos | None, int]:
        cells = _chain(prev, c)
        _, stop, n = seeds[cells[-1]]
        return first, what, cells, stop, n
    for marked in (True, False):
        goals: dict[Cell, float] = {}
        whose: dict[Cell, Start] = {}
        for s in starts:
            if s.marked != marked:
                continue
            for c, d in _near_cells(space, s.pos, MARK_M) if marked else _beside(space, s):
                cost = s.cost + (20 if marked else OFF_COST) * d
                if (c not in goals or cost < goals[c]) and (marked or all(_d(at(c), j.pos) >= JET_START_M for j in jets)):
                    goals[c], whose[c] = cost, s
        if marked and not goals:
            continue
        dist, prev, won = space.search(sources, goals, LONGEST_MARKED_M if marked else LONGEST_M, 0.0 if marked else SHORT_M)
        if won is not None:
            s = whose[won]
            return found(prev, won, s.pos if marked and cell(s.pos) == won else at(won), s.what)
    far = {c: d for c, d in dist.items() if all(_d(at(c), j.pos) >= JET_START_M for j in jets)}
    there = {c: d for c, d in far.items() if OPEN_M[0] <= d <= OPEN_M[1]} or {c: d for c, d in far.items() if d >= SHORT_M / 2}
    if not there:
        raise NoWay("the jet's cut off from the rest of the tarmac and roads")
    c = min(there, key=lambda c: (not space.inner(c), abs(there[c] - sum(OPEN_M) / 2), c))
    return found(prev, c, at(c), "the tarmac")


def reached(space: Space, jets: list[Jet], starts: Iterable[Start]) -> set[int]:
    """Which of ``jets`` there's a clean way to from the user's marks or a building pilots come out of."""
    near: dict[Cell, float] = {}
    for s in starts:
        if s.marked or ride.proper_start(s.what):
            for c, _ in _near_cells(space, s.pos, MARK_M) if s.marked else _beside(space, s):
                near[c] = 0.0
    if not near:
        return set()
    dist, _, _ = space.search(near, {}, LONGEST_M)
    return {n for n, jet in enumerate(jets) if any(c in dist for c in stops(space, jet))}


def _away(space: Space, last: Leg) -> Leg | None:
    """On from the last stop, the way it was going, out of the way."""
    try:
        c, first = _begin(space, last.to)
    except NoWay:
        return None
    dist, prev, _ = space.search({c: 0.0}, {}, AWAY_M[1])
    a = last.points[-2] if len(last.points) > 1 else last.to
    u = ride._unit(a, last.to)

    def ahead(q: Cell) -> float:
        v = ride._unit(first, at(q))
        return v[0] * u[0] + v[1] * u[1]
    far = [q for q, d in dist.items() if d >= AWAY_M[0]]
    if not far:
        return None
    best = max(far, key=lambda q: (round(ahead(q), 2), dist[q], q))
    return _leg(space, _chain(prev, best)[::-1], first, None, None)


def plan(space: Space, jets: list[Jet], starts: list[Start] = (), here: Pos | None = None, away: bool = True) -> Plan:
    """The ride: from ``here``, or the best of ``starts``, to each jet, nearest next, and off. NoWay if there's none that's clean."""
    left = dict(enumerate(jets))
    legs: list[Leg] = []
    begin, beside = here, ""
    if here is None:
        begin, beside, cells, stop, n = _start(space, jets, list(starts))
        legs.append(_leg(space, cells, begin, stop, n))
        del left[n]
        here = legs[-1].to
    while left:
        c, first = _begin(space, here)
        if not legs:
            begin = first
        goals: dict[Cell, float] = {}
        ends: dict[Cell, tuple[Pos | None, int]] = {}
        for n, jet in left.items():
            for q, (cost, stop) in stops(space, jet).items():
                if q not in goals or cost < goals[q]:
                    goals[q], ends[q] = cost, (stop, n)
        _, prev, won = space.search({c: 0.0}, goals, LONGEST_MARKED_M)
        if won is None:
            raise NoWay("no way to the jet on tarmac and roads")
        stop, n = ends[won]
        legs.append(_leg(space, _chain(prev, won)[::-1], first, stop, n))
        del left[n]
        here = legs[-1].to
    if away and legs and (off := _away(space, legs[-1])) is not None:
        legs.append(off)
    for leg in legs:
        if bad := faults(space, leg.points):
            raise NoWay(bad[0])
    return Plan(begin, beside, legs)


def faults(space: Space, points: list[Pos]) -> list[str]:
    """What's wrong with a way as it's sent: anything solid nearer than it should be, or off the tarmac."""
    out = []
    keep = space.clear - SLACK_M
    x0, x1 = min(p.x for p in points) - keep, max(p.x for p in points) + keep
    y0, y1 = min(p.y for p in points) - keep, max(p.y for p in points) + keep
    things = [f for f in (*space.ground.buildings, *space.placed)
              if (r := _reach(f))[0] <= x1 and r[1] >= x0 and r[2] <= y1 and r[3] >= y0]
    hit: set[int] = set()
    off = 0
    for a, b in zip(points, points[1:]):
        n = max(1, math.ceil(_d(a, b)))
        for k in range(n + 1):
            p = Pos(a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n)
            off += not space.ground.surface(cell(p))
            for t, f in enumerate(things):
                if t not in hit and math.hypot(p.x - f.pos.x, p.y - f.pos.y) < 150 and f.distance(p) < keep:
                    hit.add(t)
                    out.append(f"{f.type or 'something'} in the way at x {p.x:.0f} y {p.y:.0f}")
    if off > OFF_OK_M + EASE_OFF_M:
        out.append(f"{off} m off the tarmac and roads")
    return out


def hits(space: Space, points: list[Pos], things: Iterable[Footprint]) -> list[Footprint]:
    """Which of ``things`` a way comes too near."""
    one = Space(space.ground, [], space.clear)
    out = []
    for f in things:
        one.placed = [f]
        if any(" in the way " in x and x.startswith(f.type or "something") for x in faults(one, points)):
            out.append(f)
    return out


def waypoints(points: list[Pos], speed_ms: float, end_ms: float | None = None) -> list[dict[str, Any]]:
    """DCS's route points: these, and more between them (PIN_M), slower into the corners, and down to ``end_ms`` at the end."""
    slow = corners(points)
    if end_ms is not None:
        slow.append((ride.route_length(points), end_ms))

    def limit(m: float) -> float:
        """How fast it may be this far along."""
        return min([speed_ms, *(max(min(v, speed_ms), math.sqrt(v * v + 2 * BRAKE_MS2 * max(0.0, abs(m - at) - CORNER_M))) for at, v in slow)])
    out: list[tuple[float, Pos]] = []
    m = 0.0
    for a, b in zip(points, points[1:]):
        d = _d(a, b)
        n = max(1, math.ceil(d / (CLOSE_PIN_M if min(limit(m + d * k / 8) for k in range(9)) < 0.95 * speed_ms else PIN_M)))
        out += [(m + d * k / n, Pos(a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n)) for k in range(n)]
        m += d
    out += [(m, p) for p in points[-1:]]
    # the lower of its own and the next one's: whichever side of a point DCS goes by its speed on
    speeds = [min(limit(x), limit(y)) for (x, _), (y, _) in zip(out, [*out[1:], *out[-1:]])]
    return [{"x": round(p.x, 1), "y": round(p.y, 1), "action": "Off Road", "type": "Turning Point", "speed": round(v, 1),
             "speed_locked": True, "ETA": 0, "ETA_locked": False, "formation_template": ""} for (_, p), v in zip(out, speeds)]


def corners(points: list[Pos]) -> list[tuple[float, float]]:
    """How far along a way its corners are, and the speed for each (m/s). Bends close together are one corner."""
    m, bends = 0.0, []
    pts = [p for i, p in enumerate(points) if i == 0 or _d(p, points[i - 1]) > 0.1]
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        m += _d(a, b)
        turn = math.atan2(c.y - b.y, c.x - b.x) - math.atan2(b.y - a.y, b.x - a.x)
        bends.append((m, (turn + math.pi) % (2 * math.pi) - math.pi))
    out = []
    for at_m, own in bends:
        turn = sum(abs(t) for x, t in bends if abs(x - at_m) <= S_M)      # both ways: an S is as tight (2026-12-30: 6 m wide of one)
        if turn >= math.radians(CORNER_DEG):
            out.append((at_m, max(SLOWEST_MS, math.sqrt(CORNER_MS2 * 2 * CORNER_M / turn))))
    return out


def rejoin(here: Pos, points: list[Pos], on: float = 10.0) -> list[Pos]:
    """From off a way, straight back to it, ``on`` metres further along, and on."""
    best = min(range(len(points) - 1), key=lambda i: _d(here, ride._seg_point(here, points[i], points[i + 1])))
    p = ride._seg_point(here, points[best], points[best + 1])
    for i in range(best + 1, len(points)):
        d = _d(p, points[i])
        if d > on:
            q = Pos(p.x + (points[i].x - p.x) * on / d, p.y + (points[i].y - p.y) * on / d)
            return [here, q, *points[i:]]
        p, on = points[i], on - d
    return [here, points[-1]]


def _again(here: Pos, points: list[Pos], back: float) -> list[Pos]:
    """From off a way, on to it ``back`` metres before the place nearest, to take a bend again."""
    m, best = 0.0, (math.inf, 0.0)
    for a, b in zip(points, points[1:]):
        q = ride._seg_point(here, a, b)
        best = min(best, (_d(here, q), m + _d(a, q)))
        m += _d(a, b)
    first = ride.cut(points, max(0.0, best[1] - back))
    return [here, first[-1], *points[len(first) - 1:]]


def back_to(space: Space, here: Pos, heading: float | None, points: list[Pos]) -> list[Pos] | None:
    """From off a way, back to it and on along it, clear of everything solid: the nearest place on it there's a clean line to, turning
    round first if it must, or else a way of its own to the end. None if there's none: straight back went through a lamp post's fence and
    into a wall (2026-12-30)."""
    def turned(pts: list[Pos]) -> list[Pos] | None:
        return pts if heading is None else turn_round(space, here, heading, pts, lambda p: unhurt(space, here, p))
    tried: list[list[Pos]] = []
    for on in REJOIN_M:
        pts = rejoin(here, points, on) if on > 0 else _again(here, points, -on)
        if pts not in tried:
            tried.append(pts)
            if (got := turned(pts)) is not None and unhurt(space, here, got):
                return got
    try:
        leg = way(space, here, points[-1])
    except NoWay:
        return None
    got = turned(leg.points if _d(here, leg.points[0]) < 0.1 else [here, *leg.points])
    return got if got is not None and unhurt(space, here, got) else None


def unhurt(space: Space, here: Pos, points: list[Pos]) -> bool:
    """Nothing solid is nearer than BODY_M to a way for a Humvee that's strayed to ``here``. It may be on the grass, and by something
    already: then it only mustn't go nearer."""
    x0, x1 = min(p.x for p in points) - BODY_M, max(p.x for p in points) + BODY_M
    y0, y1 = min(p.y for p in points) - BODY_M, max(p.y for p in points) + BODY_M
    near = [(f, min(BODY_M, f.distance(here) - 0.1)) for f in (*space.ground.buildings, *space.placed)
            if (r := _reach(f))[0] <= x1 and r[1] >= x0 and r[2] <= y1 and r[3] >= y0]
    for a, b in zip(points, points[1:]):
        n = max(1, math.ceil(_d(a, b)))
        for k in range(n + 1):
            p = Pos(a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n)
            if any(math.hypot(p.x - f.pos.x, p.y - f.pos.y) < 150 and f.distance(p) < keep for f, keep in near):
                return False
    return True


def _off(a: float, b: float) -> float:
    """The angle between two headings (radians, 0 to pi)."""
    return abs((a - b + math.pi) % (2 * math.pi) - math.pi)


def turn_round(space: Space, here: Pos, heading: float, points: list[Pos],
               clear: Callable[[list[Pos]], bool] | None = None) -> list[Pos] | None:
    """A way for a Humvee at ``here`` facing ``heading`` (radians): as it is if that sets off more or less ahead, else with a turn
    on to it clear of everything (``clear``: whether a line is). None if there's no room for one: left to itself, DCS's driver makes it anywhere, through a jet
    too (2026-12-29)."""
    clear = clear or (lambda pts: not faults(space, pts))
    marks: list[tuple[float, Pos, float, int]] = []   # along the way: how far, where, which way it goes there, the next point
    m = 0.0
    for i, (a, b) in enumerate(zip(points, points[1:])):
        d = _d(a, b)
        marks += [(m + k, Pos(a.x + (b.x - a.x) * k / d, a.y + (b.y - a.y) * k / d), math.atan2(b.y - a.y, b.x - a.x), i + 1)
                  for k in range(0, math.ceil(d), 3)] if d > 0.1 else []
        m += d
    ahead = next((p for at_m, p, _, _ in marks if at_m >= 8.0 and _d(here, p) > 4.0), points[-1])
    limit = math.radians(TURN_DEG)
    if _off(math.atan2(ahead.y - here.y, ahead.x - here.x), heading) <= limit:
        return points
    step = math.radians(TURN_STEP_DEG)
    for radius in TURN_M:
        best: tuple[float, list[Pos]] | None = None
        for side in (1, -1):
            c = Pos(here.x - side * math.sin(heading) * radius, here.y + side * math.cos(heading) * radius)
            arc = [here]
            for k in range(1, round(math.radians(300) / step) + 1):
                h = heading + side * step * k
                arc.append(Pos(c.x + side * math.sin(h) * radius, c.y - side * math.cos(h) * radius))
                if not clear(arc[-2:]):
                    break
                for at_m, p, way_h, nxt in marks:
                    if at_m > 60.0 or (d := _d(arc[-1], p)) < 4.0:
                        continue
                    to = math.atan2(p.y - arc[-1].y, p.x - arc[-1].x)
                    if _off(to, h) > step or _off(way_h, to) > limit:
                        continue
                    cost = k * step * radius + d - at_m
                    if (best is None or cost < best[0]) and clear([arc[-1], p]):
                        best = cost, [*arc, p, *points[nxt:]]
        if best is not None:
            return best[1]
    return None


def wait_spot(space: Space, stand: Pos, heading: float, stop_m: float, jet_way: list[Pos], others: Iterable[Pos],
              start: Pos) -> Pos | None:
    """Where a Humvee waits for a jet to come in to ``stand``: to a side of its way in, a short clean drive from the stop by its
    nose; the side ``start`` is on if it can."""
    c, s = math.cos(heading), math.sin(heading)
    others = list(others)
    near = 1.0 if (start.x - stand.x) * -s + (start.y - stand.y) * c >= 0 else -1.0
    stop = Pos(stand.x + c * stop_m, stand.y + s * stop_m)
    for side in (near, -near):
        for y in ride.WAIT_SIDE_M:
            for x in ride.WAIT_OUT_M:
                p = Pos(stop.x + c * x - s * side * y, stop.y + s * x + c * side * y)
                if ride.off_way(p, jet_way) >= ride.WAY_IN_M and all(_d(p, o) >= ride.WAIT_JET_M for o in others) and space.line(p, stop, None):
                    return p
    return None


def starts_from(found: Iterable[dict[str, Any]], jets: list[Pos], marked: Iterable[Pos] = ()) -> list[Start]:
    """Where a ride could start: the user's marks, the briefing and administrative buildings, and any other but a shelter."""
    c = Pos(sum(j.x for j in jets) / len(jets), sum(j.y for j in jets) / len(jets))
    out = [Start(p, "the mapped start", 0.0, True) for p in sorted(marked, key=lambda p: _d(p, c))]
    for o in found:
        if not isinstance(o.get("pos"), dict):
            continue
        kind = str(o.get("type") or "")
        tier = ride.building_tier(kind)
        if str(o.get("id")) in ride.BRIEFING_IDS:
            cost = 0.0
        elif kind.lower() in ride.ADMIN_MODELS:
            cost = 500.0 + ride.ADMIN_MODELS[kind.lower()]
        elif tier is not None:
            cost = (1100.0, 1300.0, 1600.0)[tier]
        else:
            continue
        out.append(Start(Pos(float(o["pos"]["x"]), float(o["pos"]["y"])), kind, cost))
    return out
