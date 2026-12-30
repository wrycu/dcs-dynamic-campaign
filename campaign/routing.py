"""Routes round the enemy's air defence (backlog item 45), for the planner's packages (item 46).

The threat is the enemy's SAM sites as rings: each its range (combat.SAM_TYPES) and its shot-down
chance per aircraft (``pk``). A route's ``exposure`` is, for each ring it enters, the share of the
ring's diameter it flies inside, times the ring's pk (at most pk: straight through the middle),
summed: about the chance of losing an aircraft to the sites on the way.

``Field`` is the cheapest way from anywhere in a box to one place (its ``goal``), on a grid of
CELL_M: a metre inside rings costs 1 + INSIDE_COST x their summed pk, so routes go round the rings
where there's a way round and cut across the weakest where there isn't. ``Field.path`` is the way
from a point, straightened (``straighten``) into a few turn points: a straight line replaces a run of
the grid's points when it's no more exposed.
"""
from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from typing import Iterable

from .model import Pos

CELL_M = 5000.0          # the grid (coarser for a big box: at most MAX_CELLS a side)
MAX_CELLS = 160
MARGIN_M = 80_000.0      # the box: round everything that matters, this much more (or 40% of its span)
INSIDE_COST = 400.0      # a metre inside rings of summed pk p costs 1 + this x p (pk 0.05: 21 times)
SAMPLE_M = 1000.0        # exposure is measured this often along a route
ENEMY_COST = 0.5         # a metre over the enemy's ground costs this much more (Ground)
GROUND_CELL_M = 5000.0   # Ground's depth is worked out once per cell this size
ENEMY_SLACK_M = 2000.0   # straightening may add this much flying over the enemy's ground


@dataclass(frozen=True)
class Ring:
    pos: Pos
    r: float          # range, metres
    pk: float         # shot-down chance per aircraft, flying through the middle
    id: str = ""


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


class Threats:
    def __init__(self, rings: Iterable[Ring], ignore: Iterable[str] = ()) -> None:
        ignored = set(ignore)
        self.rings = [r for r in rings if r.id not in ignored and r.pk > 0 and r.r > 0]

    def without(self, ids: Iterable[str]) -> "Threats":
        return Threats(self.rings, ids)

    def pk_at(self, p: Pos) -> float:
        return sum(r.pk for r in self.rings if _d(p, r.pos) <= r.r)

    def covering(self, path: list[Pos]) -> list[Ring]:
        """The rings the path enters."""
        if not path:
            return []
        x0, x1 = min(p.x for p in path), max(p.x for p in path)
        y0, y1 = min(p.y for p in path), max(p.y for p in path)
        near = [r for r in self.rings if x0 - r.r <= r.pos.x <= x1 + r.r and y0 - r.r <= r.pos.y <= y1 + r.r]
        return [r for r in near if any(_seg_dist(r.pos, a, b) <= r.r for a, b in zip(path, path[1:]))
                or (len(path) == 1 and _d(path[0], r.pos) <= r.r)]

    def exposure(self, path: list[Pos]) -> float:
        """For each ring, the share of its diameter the path flies inside times its pk (at most its
        pk), summed."""
        total = 0.0
        for ring in self.covering(path):
            inside = 0.0
            for a, b in zip(path, path[1:]):
                seg = _d(a, b)
                n = max(1, int(seg // SAMPLE_M))
                step = seg / n
                inside += step * sum(1 for k in range(n) if _d(_at(a, b, (k + 0.5) / n), ring.pos) <= ring.r)
            total += ring.pk * min(1.0, inside / (2 * ring.r))
        return total


class Ground:
    """Whose ground each point is, as the briefing room's map shades it (campaign/picture.py ``territory``): the
    side holding the nearest objective. ``depth`` is how far behind the front a point is: half the
    difference of its distances to the enemy's nearest objective and ours (exact between two),
    negative over the enemy's ground. Worked out once per ``GROUND_CELL_M`` cell, at its middle."""

    BUCKET_M = 60_000.0

    def __init__(self, ours: Iterable[Pos], theirs: Iterable[Pos]) -> None:
        self.ours, self.theirs = list(ours), list(theirs)
        self._b = [self._buckets(self.ours), self._buckets(self.theirs)]
        self._cache: dict[tuple[int, int], float] = {}

    def _buckets(self, pts: list[Pos]) -> dict[tuple[int, int], list[Pos]]:
        out: dict[tuple[int, int], list[Pos]] = {}
        for p in pts:
            out.setdefault((int(p.x // self.BUCKET_M), int(p.y // self.BUCKET_M)), []).append(p)
        return out

    def _nearest(self, k: int, x: float, y: float) -> float:
        pts, b = (self.ours, self.theirs)[k], self._b[k]
        if not pts:
            return math.inf
        i, j = int(x // self.BUCKET_M), int(y // self.BUCKET_M)
        best = min((math.hypot(p.x - x, p.y - y) for di in (-1, 0, 1) for dj in (-1, 0, 1)
                    for p in b.get((i + di, j + dj), ())), default=math.inf)
        if best > self.BUCKET_M:   # nothing near enough to be sure: all of them
            best = min(math.hypot(p.x - x, p.y - y) for p in pts)
        return best

    def depth(self, p: Pos) -> float:
        c = (int(math.floor(p.x / GROUND_CELL_M)), int(math.floor(p.y / GROUND_CELL_M)))
        d = self._cache.get(c)
        if d is None:
            x, y = (c[0] + 0.5) * GROUND_CELL_M, (c[1] + 0.5) * GROUND_CELL_M
            ours, theirs = self._nearest(0, x, y), self._nearest(1, x, y)
            if math.isinf(ours) or math.isinf(theirs):   # one side holds nothing: all the other's
                d = math.inf if math.isinf(theirs) else -math.inf
            else:
                d = (theirs - ours) / 2
            self._cache[c] = d
        return d

    def enemy_m(self, path: list[Pos]) -> float:
        """How far the path flies over the enemy's ground."""
        total = 0.0
        for a, b in zip(path, path[1:]):
            seg = _d(a, b)
            n = max(1, int(seg // SAMPLE_M))
            total += seg / n * sum(1 for k in range(n) if self.depth(_at(a, b, (k + 0.5) / n)) < 0)
        return total


def _at(a: Pos, b: Pos, t: float) -> Pos:
    return Pos(a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t)


def _seg_dist(p: Pos, a: Pos, b: Pos) -> float:
    dx, dy = b.x - a.x, b.y - a.y
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / l2))
    return _d(p, Pos(a.x + dx * t, a.y + dy * t))


class Field:
    """The cheapest way from anywhere in the box round ``points`` to ``goal``, round ``threats``
    (and, with ``ground``, through our side where that's not much longer)."""

    def __init__(self, goal: Pos, threats: Threats, points: Iterable[Pos], ground: Ground | None = None) -> None:
        self.goal, self.threats, self.ground = goal, threats, ground
        pts = [goal, *points]
        span = max(max(p.x for p in pts) - min(p.x for p in pts), max(p.y for p in pts) - min(p.y for p in pts))
        m = max(MARGIN_M, 0.4 * span)   # room to go round
        x0, x1 = min(p.x for p in pts) - m, max(p.x for p in pts) + m
        y0, y1 = min(p.y for p in pts) - m, max(p.y for p in pts) + m
        self.cell = max(CELL_M, (x1 - x0) / MAX_CELLS, (y1 - y0) / MAX_CELLS)
        self.x0, self.y0 = x0, y0
        self.nx, self.ny = int((x1 - x0) / self.cell) + 1, int((y1 - y0) / self.cell) + 1
        weight = [[1.0] * self.ny for _ in range(self.nx)]
        for ring in threats.rings:   # each ring adds to the cells inside it
            i0, j0 = self.index(Pos(ring.pos.x - ring.r, ring.pos.y - ring.r))
            i1, j1 = self.index(Pos(ring.pos.x + ring.r, ring.pos.y + ring.r))
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    if _d(self.pos((i, j)), ring.pos) <= ring.r:
                        weight[i][j] += INSIDE_COST * ring.pk
        if ground is not None:
            for i in range(self.nx):
                for j in range(self.ny):
                    if ground.depth(self.pos((i, j))) < 0:
                        weight[i][j] += ENEMY_COST
        self.cost: dict[tuple[int, int], float] = {}
        self.next: dict[tuple[int, int], tuple[int, int] | None] = {}
        start = self.index(goal)
        self.cost[start], self.next[start] = 0.0, None
        heap = [(0.0, start)]
        steps = [(di, dj, math.hypot(di, dj)) for di in (-1, 0, 1) for dj in (-1, 0, 1) if di or dj]
        done: set[tuple[int, int]] = set()
        while heap:
            c, (i, j) = heapq.heappop(heap)
            if (i, j) in done:
                continue
            done.add((i, j))
            for di, dj, k in steps:
                n = (i + di, j + dj)
                if not (0 <= n[0] < self.nx and 0 <= n[1] < self.ny) or n in done:
                    continue
                nc = c + k * self.cell * (weight[i][j] + weight[n[0]][n[1]]) / 2
                if nc < self.cost.get(n, math.inf):
                    self.cost[n], self.next[n] = nc, (i, j)
                    heapq.heappush(heap, (nc, n))

    def index(self, p: Pos) -> tuple[int, int]:
        return (min(self.nx - 1, max(0, int(round((p.x - self.x0) / self.cell)))),
                min(self.ny - 1, max(0, int(round((p.y - self.y0) / self.cell)))))

    def pos(self, c: tuple[int, int]) -> Pos:
        return Pos(self.x0 + c[0] * self.cell, self.y0 + c[1] * self.cell)

    def path(self, start: Pos) -> list[Pos]:
        """The way from ``start`` to the goal: straightened, ``start`` and the goal at its ends."""
        c: tuple[int, int] | None = self.index(start)
        cells = []
        while c is not None:
            cells.append(self.pos(c))
            c = self.next.get(c)
        return straighten([start, *cells[1:-1], self.goal], self.threats, ground=self.ground)

    def route_cost(self, start: Pos) -> float:
        return self.cost.get(self.index(start), math.inf)


def straighten(points: list[Pos], threats: Threats, slack: float = 0.002, ground: Ground | None = None) -> list[Pos]:
    """From each point on to the farthest later one the straight line to which is no more exposed
    than the way there (``slack`` more at most), and with ``ground`` flies no farther over the
    enemy's ground (``ENEMY_SLACK_M``): the grid's staircase becomes a few turn points."""
    if len(points) < 3:
        return list(points)

    def worse(i: int, j: int) -> bool:
        if threats.exposure([points[i], points[j]]) > threats.exposure(points[i:j + 1]) + slack:
            return True
        return ground is not None and \
            ground.enemy_m([points[i], points[j]]) > ground.enemy_m(points[i:j + 1]) + ENEMY_SLACK_M

    out, i = [points[0]], 0
    while i < len(points) - 1:
        j = len(points) - 1
        while j > i + 1 and worse(i, j):
            j -= 1
        out.append(points[j])
        i = j
    return out


def length(path: list[Pos]) -> float:
    return sum(_d(a, b) for a, b in zip(path, path[1:]))


def back_along(path: list[Pos], m: float) -> Pos:
    """The point ``m`` metres back from the path's end, along it (its start if it's shorter)."""
    left = m
    for a, b in zip(reversed(path[1:]), reversed(path[:-1])):
        seg = _d(a, b)
        if seg >= left:
            return _at(a, b, left / seg if seg else 0.0)
        left -= seg
    return path[0]


def cut_at(path: list[Pos], p: Pos) -> tuple[list[Pos], list[Pos]]:
    """The path up to its point nearest ``p``, and from there on (``p`` itself ends the first and
    starts the second)."""
    best, k = math.inf, 0
    for i, (a, b) in enumerate(zip(path, path[1:])):
        d = _seg_dist(p, a, b)
        if d < best:
            best, k = d, i
    return [*path[:k + 1], p], [p, *path[k + 1:]]
