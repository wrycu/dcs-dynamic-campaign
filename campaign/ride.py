"""The ride to the jets (proof P22, Run 30): where the Humvee starts, the order it visits the jets,
where it stops beside each, and its waypoints along the base's taxiways (campaign/taxinet.py).

Pure planning; tools/ride_probe.py drives it in DCS (and the campaign, later). Positions are DCS
map coordinates (x north, y east), metres.
"""
from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from typing import Any, Iterable

from .model import Pos
from .roads import simplify
from .taxinet import TaxiNet, route_length

STOP_M = 15.0            # the Humvee stops this far ahead of a jet's centre, beside its nose (a
                         # Hornet is 17 m long), side on to it (Run 30: driving into each stand to
                         # face the nose, then looping back out, looked wrong)
APPROACH_M = 15.0        # leaving the last stop, it first drives this far on along the row
IN_M = 35.0              # it joins the row this far before the first stop, so it arrives driving
                         # along the row, not back from past the jet (Run 30, second try)
DIRECT_M = 150.0         # the next stop this close: straight there along the row, not by the taxiways
AWAY_M = 250.0           # after the last stop it drives on to a junction about this far away, as
AWAY_RANGE_M = (120.0, 400.0)   # nearly ahead as there is (Run 30: it went back the way it came);
AWAY_FAR_M = 1500.0      # none ahead that close: look this far
AWAY_TRIES = 8           # junctions tried for a way off clear of buildings, most nearly ahead first
DETOUR = 1.5             # a way off along the taxiways longer than this times the straight line turns
                         # back (jets on an open ramp past the taxiway's end): straight on instead
BESIDE_M = 20.0          # the briefing-room start: this far from the building, towards the taxiways
TOWER_WORDS = ("tower", "kdp")
BUILDING_WORDS = ("hangar", "angar", "build", "bld", "house", "barrack", "office", "shelter", "ukrytie")


@dataclass
class Leg:
    to: Pos                  # where this leg ends
    points: list[Pos]        # the way there, starting where the last leg ended
    jet: int | None          # the jet it stops at (its index), or None (driving off)
    road_end: Pos | None = None   # its points up to this one are DCS's road: driven "On Road" (Run 40)
    road_from: Pos | None = None  # its points from this one on are DCS's road: driven "On Road" (the way off)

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


def taxi_entry(net: TaxiNet | None, p: Pos) -> Pos | None:
    """The nearest point on the taxiways (off the runway), or None without a network."""
    return net.nearest(p)[2] if net is not None else None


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


def stop_beside(net: TaxiNet | None, jet: Pos, heading: float | None = None, came_from: Pos | None = None,
                m: float = STOP_M) -> Pos:
    """Where the Humvee stops for a jet: ``m`` (STOP_M, or more for a jet in a shelter: see
    out_of_shelter) ahead of its centre along its heading (radians from north; or the way out of
    its stand, or towards ``came_from``), beside its nose."""
    h = heading if heading is not None else parked_heading(net, jet)
    if h is None:
        if came_from is None or _d(came_from, jet) < 1:
            return jet
        return _toward(jet, came_from, m)
    return Pos(jet.x + m * math.cos(h), jet.y + m * math.sin(h))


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


def way(net: TaxiNet | None, a: Pos, b: Pos) -> list[Pos]:
    """The way from ``a`` to ``b``: along the taxiways (not through a building: TaxiNet.route's
    ``keep_out``), or straight without a network."""
    if net is None:
        return [a, b]
    try:
        return net.route(a, b, keep_out=True)
    except ValueError:
        return [a, b]


def _unit(a: Pos, b: Pos) -> tuple[float, float]:
    d = _d(a, b)
    return ((b.x - a.x) / d, (b.y - a.y) / d) if d > 0 else (1.0, 0.0)


def _along(p: Pos, u: tuple[float, float], m: float) -> Pos:
    return Pos(p.x + u[0] * m, p.y + u[1] * m)


SPIKE_DEG = 135.0        # a route doubling back by more than this at a point: the point goes (Run 35: the
                         # Humvee drove to a road's dead end and back, looping round some sheds)
ROAD_STEP_M = 20.0       # where to leave the road is looked for this often along it
OFF_PAVING_COST = 5.0    # a metre over open ground, from the road to the paving, counts as this many (Run 36:
                         # it left the road early and drove across the dirt to the tarmac)


PAVED_M = 15.0           # within this of a taxiway's centreline counts as paving (the apron's open concrete)
PAVED_CELL_M = 5.0
SURFACE_RUNWAY = "5"     # DCS's land.SurfaceType.RUNWAY in a surface_grid row: its airfield concrete
SURFACE_ROAD = "4"       # and ROAD: only for the way out from a building (Run 45: a base street not in DCS's
                         # road network). Not paving: as paving, every road point "met the tarmac", and the
                         # route left the road anywhere in straight lines (Run 47).
RUNWAY_CLEAR_M = 35.0    # DCS's paving this close to a runway's centreline isn't for driving across
PAVING_SEARCH_M = 200.0  # the nearest paving to a point is looked for this far


def _cell(p: Pos) -> tuple[int, int]:
    return int(round(p.x / PAVED_CELL_M)), int(round(p.y / PAVED_CELL_M))


def _cell_pos(c: tuple[int, int]) -> Pos:
    return Pos(c[0] * PAVED_CELL_M, c[1] * PAVED_CELL_M)


def _paved_cells(net: TaxiNet) -> set[tuple[int, int]]:
    """The cells (PAVED_CELL_M) within about PAVED_M of the taxiways (off the runway), once per
    network, and any DCS has said are paved (add_paving)."""
    cached = getattr(net, "_paved", None)
    if cached is not None:
        return cached
    cells: set[tuple[int, int]] = set()
    r = int(math.ceil(PAVED_M / PAVED_CELL_M)) - 1
    for e in net.edges:
        if e.runway:
            continue
        for a, b in zip(e.points, e.points[1:]):
            n = max(1, int(_d(a, b) / PAVED_CELL_M))
            for k in range(n + 1):
                i = int(round((a.x + (b.x - a.x) * k / n) / PAVED_CELL_M))
                j = int(round((a.y + (b.y - a.y) * k / n) / PAVED_CELL_M))
                for di in range(-r, r + 1):
                    for dj in range(-r, r + 1):
                        if di * di + dj * dj <= r * r:
                            cells.add((i + di, j + dj))
    net._paved = cells   # type: ignore[attr-defined]
    return cells


def add_paving(net: TaxiNet, x0: float, y0: float, rows: list[str], min_share: float = 0.3) -> tuple[int, float]:
    """Merge DCS's own paving into the network's paved cells (Run 38: the taxiway centrelines miss
    the open apron, so a road meeting it looked like dirt). ``rows`` is a ``surface_grid`` answer
    with cells of PAVED_CELL_M from (x0, y0): rows north, cells east, one digit each. Its
    runway-type cells count, except within RUNWAY_CLEAR_M of a runway, and only if they cover at
    least ``min_share`` of the centrelines' cells in the grid (else DCS doesn't mark taxiways that
    way here, and the centrelines alone count). Returns (the cells DCS called paved, that share)."""
    base = _paved_cells(net)
    runway: set[tuple[int, int]] = set()
    r = int(math.ceil(RUNWAY_CLEAR_M / PAVED_CELL_M))
    for e in net.edges:
        if not e.runway:
            continue
        for a, b in zip(e.points, e.points[1:]):
            n = max(1, int(_d(a, b) / PAVED_CELL_M))
            for k in range(n + 1):
                i, j = _cell(Pos(a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n))
                for di in range(-r, r + 1):
                    for dj in range(-r, r + 1):
                        if di * di + dj * dj <= r * r:
                            runway.add((i + di, j + dj))
    i0, j0 = _cell(Pos(x0, y0))
    dcs: set[tuple[int, int]] = set()
    roads = _road_cells(net)
    for i, row in enumerate(rows):
        for j, ch in enumerate(row):
            if ch == SURFACE_RUNWAY:
                dcs.add((i0 + i, j0 + j))
            elif ch == SURFACE_ROAD:
                roads.add((i0 + i, j0 + j))
    dcs -= runway
    in_grid = [c for c in base if i0 <= c[0] < i0 + len(rows) and j0 <= c[1] < j0 + max((len(x) for x in rows), default=0)]
    share = sum(1 for c in in_grid if c in dcs) / len(in_grid) if in_grid else 0.0
    if share >= min_share:
        base |= dcs
        net._dcs_paving = True   # type: ignore[attr-defined]
    return len(dcs), share


CARVE_M = 2.5            # paving this close to a building's footprint isn't for driving across


def carve_paving(net: TaxiNet, obstacles: list["Footprint"]) -> int:
    """Take the buildings standing on the paving out of it (Run 39: the straight line across a
    paved strip went through a shed). Only footprints of known size (DCS's box or the model's);
    the guessed circles of small things (lights, signs) would riddle the apron. Returns the
    cells taken out."""
    cells = _paved_cells(net)
    blocked = _blocked_cells(net)
    gone = 0
    for o in obstacles:
        if not o.corners and o.radius <= NO_BOX_DEFAULT_M:
            continue
        pts = o.corners or [o.pos]
        reach = (o.radius if not o.corners else 0.0) + CARVE_M
        lo = _cell(Pos(min(p.x for p in pts) - reach, min(p.y for p in pts) - reach))
        hi = _cell(Pos(max(p.x for p in pts) + reach, max(p.y for p in pts) + reach))
        for i in range(lo[0], hi[0] + 1):
            for j in range(lo[1], hi[1] + 1):
                if o.distance(_cell_pos((i, j))) <= CARVE_M:
                    blocked.add((i, j))
                    if (i, j) in cells:
                        cells.discard((i, j))
                        gone += 1
    # A taxiway line through a building (a shelter's, from its back wall out of its mouth) isn't a
    # way for the ride (TaxiNet.route's keep_out; Run 57). Only well inside: a line beside a wall
    # touches the carved margin.
    for e in net.edges:
        if e.runway or e.inside:
            continue
        for a, b in zip(e.points, e.points[1:]):
            n = max(1, int(_d(a, b) / (PAVED_CELL_M / 2)))
            if any(o.distance(_toward(a, b, _d(a, b) * k / n)) <= 0.0 for o in obstacles
                   if o.corners and _d(o.pos, a) < _d(a, b) + o.radius + 60.0 for k in range(n + 1)):
                e.inside = True
                break
    return gone


def _blocked_cells(net: TaxiNet) -> set[tuple[int, int]]:
    """The cells under buildings (carve_paving), paved or not."""
    cached = getattr(net, "_blocked", None)
    if cached is None:
        cached = set()
        net._blocked = cached   # type: ignore[attr-defined]
    return cached


def _clear_line(net: TaxiNet, a: Pos, b: Pos) -> bool:
    """Nothing carve_paving knows of stands on the straight line from a to b."""
    blocked = _blocked_cells(net)
    if not blocked:
        return True
    n = max(1, int(_d(a, b) / (PAVED_CELL_M / 2)))
    return not any((int(round((a.x + (b.x - a.x) * k / n) / PAVED_CELL_M)),
                    int(round((a.y + (b.y - a.y) * k / n) / PAVED_CELL_M))) in blocked for k in range(n + 1))


JET_CLEAR_M = 11.0       # a straight line this close to a parked jet's centre would hit it (an A-10's
                         # half span is 9 m; Run 43: DCS's driver went round a revetment through one)


def drivable(net: TaxiNet | None, a: Pos, b: Pos, jets: Iterable[Pos] = ()) -> bool:
    """A straight drive from a to b: nothing carve_paving knows of on it, on the paving all the way
    where DCS's own paving is known (Run 43: between two jets the line crossed an unpaved revetment,
    which DCS's object search doesn't return), and clear of the ``jets``."""
    if any(_d(j, _seg_point(j, a, b)) < JET_CLEAR_M for j in jets):
        return False
    if net is None:
        return True
    if not _clear_line(net, a, b):
        return False
    return not getattr(net, "_dcs_paving", False) or _paved_line(_paved_cells(net), a, b)


def _road_cells(net: TaxiNet) -> set[tuple[int, int]]:
    """The cells DCS calls road surface (add_paving): for the way out from a building only."""
    cached = getattr(net, "_roads", None)
    if cached is None:
        cached = set()
        net._roads = cached   # type: ignore[attr-defined]
    return cached


def is_paved(net: TaxiNet | None, p: Pos) -> bool:
    return net is not None and _cell(p) in _paved_cells(net)


def nearest_paving(net: TaxiNet | None, p: Pos, within: float = PAVING_SEARCH_M) -> Pos | None:
    """The nearest paved point to ``p`` (a cell's centre; ``p`` itself if it's paved), or None
    within ``within`` m."""
    if net is None:
        return None
    cells = _paved_cells(net)
    c = _cell(p)
    if c in cells:
        return p
    best: tuple[float, tuple[int, int]] | None = None
    for ring in range(1, int(within / PAVED_CELL_M) + 1):
        if best is not None and (ring - 1) * PAVED_CELL_M > best[0]:
            break
        for di in range(-ring, ring + 1):
            for dj in ((-ring, ring) if abs(di) != ring else range(-ring, ring + 1)):
                q = (c[0] + di, c[1] + dj)
                if q in cells:
                    d = _d(p, _cell_pos(q))
                    if best is None or d < best[0]:
                        best = (d, q)
    if best is None or best[0] > within:
        return None
    return _cell_pos(best[1])


def paving_edge(net: TaxiNet, center: Pos, radius: float, step: float) -> list[Pos]:
    """Points on the paving's edge within ``radius`` of ``center``, about ``step`` apart, nearest
    ``center`` first: where a road can meet the tarmac."""
    cells = _paved_cells(net)
    rc = radius / PAVED_CELL_M
    ci, cj = _cell(center)
    bins: dict[tuple[int, int], tuple[float, Pos]] = {}
    for (i, j) in cells:
        if (i - ci) ** 2 + (j - cj) ** 2 > rc * rc:
            continue
        if all(n in cells for n in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1))):
            continue
        p = _cell_pos((i, j))
        d = _d(p, center)
        k = (int(p.x // step), int(p.y // step))
        if k not in bins or d < bins[k][0]:
            bins[k] = (d, p)
    return [p for _, p in sorted(bins.values(), key=lambda t: t[0])]


def _paved_line(cells: set[tuple[int, int]], a: Pos, b: Pos) -> bool:
    n = max(1, int(_d(a, b) / (PAVED_CELL_M / 2)))
    return all((int(round((a.x + (b.x - a.x) * k / n) / PAVED_CELL_M)),
                int(round((a.y + (b.y - a.y) * k / n) / PAVED_CELL_M))) in cells for k in range(n + 1))


def pull_string(net: TaxiNet | None, points: list[Pos], avoid: Iterable[Pos] = ()) -> list[Pos]:
    """Straight across the paving where the taxiway centrelines wind: from each point, on to the
    farthest later one the straight line to which stays on paving (Run 35: the route hooked in and
    out of the stand spokes on an open apron). The ends stay."""
    if net is None or len(points) < 3:
        return list(points)
    cells = _paved_cells(net)
    avoid = list(avoid)
    out = [points[0]]
    i = 0
    while i < len(points) - 1:
        j = len(points) - 1
        while j > i + 1 and not (_paved_line(cells, points[i], points[j])
                                 and all(_d(q, _seg_point(q, points[i], points[j])) >= JET_CLEAR_M for q in avoid)):
            j -= 1
        out.append(points[j])
        i = j
    return out


def _turn_deg(a: Pos, b: Pos, c: Pos) -> float:
    """How sharply a route turns at ``b`` (0 straight on, 180 straight back), degrees."""
    h1 = math.atan2(b.y - a.y, b.x - a.x)
    h2 = math.atan2(c.y - b.y, c.x - b.x)
    return abs(math.degrees((h2 - h1 + math.pi) % (2 * math.pi) - math.pi))


def despike(points: list[Pos]) -> list[Pos]:
    """The route without its U-turns: a point where it doubles back (out and back the same way)
    is dropped, again until there's none; the ends stay."""
    pts = list(points)
    changed = True
    while changed and len(pts) > 2:
        changed = False
        for k in range(1, len(pts) - 1):
            if _d(pts[k], pts[k - 1]) < 0.01 or _turn_deg(pts[k - 1], pts[k], pts[k + 1]) > SPIKE_DEG:
                del pts[k]
                changed = True
                break
    return pts


def leave_road(net: TaxiNet | None, road: list[Pos], goal: Pos) -> tuple[list[Pos], list[Pos]]:
    """Where to leave a road route for the taxiways to ``goal``: the point along it (every
    ROAD_STEP_M) that makes the road plus the way on shortest, not the road's end, which can be a
    dead end beyond the turn-off (Run 35); a metre of the hop from the road to the paving
    (PAVED_M round the taxiways) counts OFF_PAVING_COST times, so it leaves where the road meets
    the tarmac (Run 36). The paving is DCS's own where add_paving has it (Run 38: the apron's open
    concrete, far from any centreline, counted as dirt, and it cut across the real dirt to a
    taxiway instead). The way on hops onto the nearest paving, then across it (pull_string), and
    is scored as that. Returns (the road up to there, the way on from there)."""
    cands: list[tuple[float, int, Pos]] = []   # (road metres, segment, point)
    done = 0.0
    for i, (a, b) in enumerate(zip(road, road[1:])):
        seg = _d(a, b)
        n = max(1, int(seg // ROAD_STEP_M))
        for k in range(n):
            cands.append((done + seg * k / n, i, _toward(a, b, seg * k / n)))
        done += seg
    cands.append((done, len(road) - 2, road[-1]))
    found = _leave_by_ground(net, road, cands, goal)
    if found is not None:
        return found
    # A way on that crosses a building (carve_paving) only if every one does (Run 57: the paving
    # nearest the road was a slab behind a shelter, and the way on went straight through it).
    best: tuple[float, list[Pos], list[Pos]] | None = None
    blocked: tuple[float, list[Pos], list[Pos]] | None = None
    for m, i, p in cands:
        q = nearest_paving(net, p)
        off = _d(p, q) if q is not None else (net.nearest(p)[3] if net is not None else 0.0)
        extra = (OFF_PAVING_COST - 1) * off
        if best is not None and m + _d(p, goal) + extra >= best[0] - 0.5:
            continue   # can't win even straight there
        if q is not None and off > 0.01:
            on = [p, *pull_string(net, way(net, q, goal))]
        else:
            on = pull_string(net, way(net, p, goal))
        cost = m + route_length(on) + extra
        found = (cost, [*road[:i + 1], p] if _d(p, road[i]) > 0.01 else road[:i + 1], on)
        if net is not None and not all(_clear_line(net, a, b) for a, b in zip(on, on[1:])):
            if blocked is None or cost < blocked[0] - 0.5:
                blocked = found
            continue
        if best is None or cost < best[0] - 0.5:
            best = found
    best = best or blocked
    assert best is not None
    return best[1], best[2]


HOP_MAX = 600.0          # the ground search from the road to the paving stops at this cost (road and
                         # paving metres count 1, open ground OFF_PAVING_COST)
HOP_TRIES = 25           # the cheapest places it reaches the paving, about HOP_BIN_M apart, scored on
HOP_BIN_M = 20.0


def _leave_by_ground(net: TaxiNet | None, road: list[Pos], cands: list[tuple[float, int, Pos]],
                     goal: Pos) -> tuple[list[Pos], list[Pos]] | None:
    """leave_road over DCS's ground (add_paving's grid): from the road route's points (each at its
    road metres) across the cells to the paving, road surface counting as paving does, open ground
    OFF_PAVING_COST times, never through a building (carve_paving); then the way on along the
    taxiways, as leave_road scores it. Run 57: the route kept to DCS's road route past a road that
    led straight onto the taxiway (a side road, not on the route), and hopped onto a slab behind a
    shelter instead. None without DCS's grid, or if no way on is clear of buildings."""
    if net is None or not getattr(net, "_dcs_paving", False):
        return None
    paved, roads, blocked = _paved_cells(net), _road_cells(net), _blocked_cells(net)
    cost: dict[tuple[int, int], float] = {}
    parent: dict[tuple[int, int], tuple[int, int] | None] = {}
    source: dict[tuple[int, int], int] = {}
    heap: list[tuple[float, tuple[int, int]]] = []
    for k, (m, _i, p) in enumerate(cands):
        c = _cell(p)
        if c in blocked or m >= cost.get(c, math.inf):
            continue
        cost[c], parent[c], source[c] = m, None, k
        heapq.heappush(heap, (m, c))
    reached: list[tuple[float, tuple[int, int]]] = []
    done: set[tuple[int, int]] = set()
    steps = [(di, dj, math.hypot(di, dj) * PAVED_CELL_M) for di in (-1, 0, 1) for dj in (-1, 0, 1) if di or dj]
    while heap:
        cst, c = heapq.heappop(heap)
        if c in done:
            continue
        done.add(c)
        if c in paved:
            reached.append((cst, c))
            continue   # on the paving: the way on is the taxiways'
        if cst - cands[source[c]][0] > HOP_MAX:
            continue
        for di, dj, step in steps:
            n = (c[0] + di, c[1] + dj)
            if n in blocked or n in done:
                continue
            nc = cst + step * (1.0 if n in roads or n in paved else OFF_PAVING_COST)
            if nc < cost.get(n, math.inf):
                cost[n], parent[n], source[n] = nc, c, source[c]
                heapq.heappush(heap, (nc, n))
    if not reached:
        return None
    bins: dict[tuple[int, int], tuple[float, tuple[int, int]]] = {}
    for cst, c in reached:
        p = _cell_pos(c)
        key = (int(p.x // HOP_BIN_M), int(p.y // HOP_BIN_M))
        if key not in bins or cst < bins[key][0]:
            bins[key] = (cst, c)
    best: tuple[float, list[Pos], list[Pos]] | None = None
    for cst, c in sorted(bins.values())[:HOP_TRIES]:
        if best is not None and cst + _d(_cell_pos(c), goal) >= best[0] - 0.5:
            continue   # can't win even straight there
        cells = [c]
        while parent[cells[-1]] is not None:
            cells.append(parent[cells[-1]])   # type: ignore[arg-type]
        m, i, p = cands[source[c]]
        hop = simplify([p, *[_cell_pos(x) for x in reversed(cells[:-1])]], 2.0) if len(cells) > 1 else [p]
        rest = pull_string(net, way(net, hop[-1], goal))
        on = [*hop, *rest[1:]] if _d(rest[0], hop[-1]) < 0.01 else [*hop, *rest]
        if not all(_clear_line(net, a, b) for a, b in zip(on, on[1:])):
            continue
        total = cst + route_length(rest)
        if best is None or total < best[0] - 0.5:
            best = (total, [*road[:i + 1], p] if _d(p, road[i]) > 0.01 else road[:i + 1], on)
    return (best[1], best[2]) if best else None


def plan(net: TaxiNet | None, start: Pos, jets: list[Pos], headings: list[float | None] | None = None,
         away_m: float = AWAY_M, lead: list[Pos] | None = None, stop_m: list[float] | None = None,
         lead_road: bool = True) -> list[Leg]:
    """The ride: from ``start`` past each jet in turn (the nearest next), stopping beside each nose,
    side on, then on and away. Along the taxiways to the row, joining it IN_M before the first stop;
    straight down the row between stops close together (by the taxiways if far apart); then straight
    on along the row, and to a taxiway ahead only if one carries on forward."""
    headings = headings or [None] * len(jets)
    stop_m = stop_m or [STOP_M] * len(jets)
    stops = [stop_beside(net, j, h, start, m) for j, h, m in zip(jets, headings, stop_m)]
    order: list[int] = []
    here = start
    left = list(range(len(jets)))
    while left:
        i = min(left, key=lambda k: route_length(way(net, here, stops[k])))
        order.append(i)
        left.remove(i)
        here = stops[i]
    # The direction along the row at each stop: towards the next stop; at the last, the way it came
    # in; for one jet, across its nose, away from the start.
    dirs: list[tuple[float, float]] = []
    for n, i in enumerate(order):
        if n + 1 < len(order):
            dirs.append(_unit(stops[i], stops[order[n + 1]]))
        elif n > 0:
            dirs.append(dirs[-1])
        else:
            h = headings[i] if headings[i] is not None else parked_heading(net, jets[i])
            if h is None:
                dirs.append(_unit(start, stops[i]))
            else:
                u = (-math.sin(h), math.cos(h))          # across the nose
                v = _unit(start, stops[i])
                dirs.append(u if u[0] * v[0] + u[1] * v[1] >= 0 else (-u[0], -u[1]))
    legs: list[Leg] = []
    here = start
    for n, i in enumerate(order):
        s = stops[i]
        if n == 0:
            # Along the taxiways to the row, joining it IN_M before the stop, then down the row.
            u0 = dirs[0]
            into = _along(s, u0, -IN_M)
            if lead and len(lead) > 1:   # along the start's roads first, leaving them where it's best
                road, rest = leave_road(net, lead, into)
                pts = despike([*road, *pull_string(net, rest, jets)[1:], s])
                # "On Road" only along DCS's own road route, not a way out found round a building's
                # footprints (Run 45: sent "On Road", DCS drove it its own way, across the dirt)
                legs.append(Leg(s, pts, i, road[-1] if lead_road and len(road) > 1 else None))
                here = s
                continue
            else:
                pts = despike([*pull_string(net, way(net, here, into), jets), s]) if _d(here, s) > IN_M else [here, s]
        elif _d(here, s) <= DIRECT_M and drivable(net, here, s, jets):
            pts = [here, s]           # straight down the row (if nothing's in the way: Runs 39, 43)
        else:
            pts = despike(pull_string(net, way(net, here, s), jets))
        legs.append(Leg(s, pts, i))
        here = s
    # On and away, the way it was going: straight on along the row, then to the taxiway junction
    # most nearly ahead if the way there carries on forward; otherwise straight on (the jets are
    # on an open ramp and the taxiways all lie behind).
    u = dirs[-1] if dirs else (1.0, 0.0)
    out = _along(here, u, APPROACH_M)
    # Straight on only over paving, clear of the jets, where DCS's paving is known (Run 43: it
    # drove off straight across the dirt), and only as far as that lasts (Run 57: the first 30 m
    # were paved, the rest of the 250 m dirt and a road); too short, along the taxiways, wherever
    # they lead.
    straight = away_m
    if net is not None:
        straight = 0.0
        while straight < away_m and drivable(net, here, _along(here, u, min(away_m, straight + 10.0)), jets):
            straight = min(away_m, straight + 10.0)
    straight_ok = straight >= min(away_m, AWAY_RANGE_M[0])
    pts = [here, _along(here, u, straight if straight_ok else away_m)]
    if net is not None and not drivable(net, here, out, jets):
        out = here
    if net is not None:
        def ahead_of(p: Pos) -> float:
            v = _unit(out, p)
            return v[0] * u[0] + v[1] * u[1] - abs(_d(out, p) - away_m) / (10 * away_m)
        def is_ahead(p: Pos) -> bool:
            v = _unit(out, p)
            return v[0] * u[0] + v[1] * u[1] > 0.3
        # Junctions a vehicle may drive to: not the end of a line inside a building (a shelter's
        # back wall: Run 57's drive off went through the shelter to the dirt behind it).
        nodes = [p for n, p in net.nodes.items() if any(not e.inside and not e.runway for e in net._adj.get(n, []))]
        near = [p for p in nodes if AWAY_RANGE_M[0] <= _d(out, p) <= AWAY_RANGE_M[1] and is_ahead(p)]
        farther = [p for p in nodes if AWAY_RANGE_M[0] <= _d(out, p) <= AWAY_FAR_M and is_ahead(p)]

        def clear(route: list[Pos]) -> bool:
            return all(_clear_line(net, a, b) for a, b in zip(route, route[1:]))
        for options in (near, farther):
            options = sorted(options, key=ahead_of, reverse=True)[:AWAY_TRIES]
            found = None
            for target in options:   # the most nearly ahead whose way there is clear of buildings
                on = pull_string(net, way(net, out, target), jets)
                if clear([here, *on]):
                    found = (target, on)
                    break
            if found is not None and route_length(found[1]) <= DETOUR * _d(out, found[0]):
                pts = [here, *found[1]] if out is not here else found[1]
                break
        else:
            if not straight_ok:   # no taxiway ahead and the straight way isn't driveable: any way off
                anywhere = sorted((p for p in nodes if AWAY_RANGE_M[0] <= _d(here, p) <= AWAY_FAR_M),
                                  key=ahead_of, reverse=True)[:AWAY_TRIES]
                for target in anywhere:
                    on = pull_string(net, way(net, here, target), jets)
                    if clear(on):
                        pts = on
                        break
    pts = cut(pts, away_m)   # gone after away_m: out of sight, not a tour of the base
    legs.append(Leg(pts[-1], pts, None))
    return legs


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
WAIT_CLEAR_M = 3.0       # nor to a building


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


def wait_spot(net: TaxiNet | None, stand: Pos, heading: float, stop_m: float, jet_way: list[Pos], jets: Iterable[Pos],
              obstacles: list["Footprint"], start: Pos) -> Pos | None:
    """Where a Humvee waits for a jet to come in to ``stand``: to a side of its way in, a short clear drive from the stop by its
    nose, on paving; the side ``start`` is on if it can."""
    jets = list(jets)
    ahead, side = (math.cos(heading), math.sin(heading)), (-math.sin(heading), math.cos(heading))
    stop = _along(stand, ahead, stop_m)
    near = 1.0 if (start.x - stand.x) * side[0] + (start.y - stand.y) * side[1] >= 0 else -1.0
    for s in (near, -near):
        for y in WAIT_SIDE_M:
            for x in WAIT_OUT_M:
                p = _along(_along(stop, ahead, x), side, s * y)
                if (off_way(p, jet_way) >= WAY_IN_M and all(_d(p, j) >= WAIT_JET_M for j in jets)
                        and clearance(p, obstacles) >= WAIT_CLEAR_M and (net is None or is_paved(net, p))
                        and drivable(net, p, stop, [*jets, stand])):
                    return p
    return None


SMOOTH_M = 3.0           # the route is smoothed this much
MIN_GAP_M = 12.0         # waypoints closer than this to the last one are dropped (keeping the end)


def waypoints(points: list[Pos], speed_ms: float, road_end: Pos | None = None,
              road_from: Pos | None = None) -> list[dict[str, Any]]:
    """DCS ground route points ("Off Road": straight between them; the taxiways aren't DCS roads),
    all at ``speed_ms``: the AI slows for its turns and stops by itself (the user, after Run 35;
    braking points made it needlessly slow). The route is smoothed, its U-turns dropped, and
    crowded points too. Up to ``road_end`` (one of ``points``) the route is DCS's road: each point
    before it is "On Road", so DCS's driver keeps to the road from there (Run 40: straight lines
    between the road's points ran beside it, past the guardrail); from ``road_end`` on, "Off Road"
    as before. From ``road_from`` (one of ``points``) on, "On Road" again: the way off, along DCS's
    road (Run 57: DCS finds the road's way itself). (A point's action is how the group drives from
    it to the next.)"""
    first: dict[Pos, int] = {}
    for k, p in enumerate(points):
        first.setdefault(p, k)
    road_k = first.get(road_end, -1) if road_end is not None else -1
    from_k = first.get(road_from, len(first)) if road_from is not None else len(first)
    points = simplify(despike(points), SMOOTH_M) if len(points) > 2 else list(points)
    pts = [points[0]] if points else []
    for p in points[1:-1]:
        if _d(p, pts[-1]) >= MIN_GAP_M:
            pts.append(p)
    if len(points) > 1:
        if len(pts) > 1 and _d(points[-1], pts[-1]) < MIN_GAP_M:
            pts[-1] = points[-1]
        else:
            pts.append(points[-1])
    return [{"x": round(p.x, 1), "y": round(p.y, 1),
             "action": "On Road" if first.get(p, len(first)) < road_k or from_k <= first.get(p, -1)
             else "Off Road", "type": "Turning Point",
             "speed": speed_ms, "speed_locked": True, "ETA": 0, "ETA_locked": False, "formation_template": ""}
            for p in pts]


# ---------- a clear spot to start (Run 31: the Humvee started inside a terminal) ----------

CLEAR_M = 4.0            # the start this far from anything (the Humvee is 5 m long)
NO_BOX_M = {"build": 15.0, "hangar": 25.0, "angar": 25.0, "tower": 12.0, "house": 8.0, "barrack": 12.0,
            "shelter": 20.0, "ukrytie": 20.0, "office": 12.0, "bld": 12.0}   # radius when DCS gives no box
NO_BOX_DEFAULT_M = 2.0
SEARCH_M = 150.0         # look this far out from the building
SEARCH_STEP_M = 3.0
SEARCH_DIRS = 24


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


def clearance(p: Pos, obstacles: list[Footprint]) -> float:
    return min((o.distance(p) for o in obstacles), default=math.inf)


def _line_clear(a: Pos, b: Pos, obstacles: list[Footprint], m: float) -> bool:
    n = max(1, int(_d(a, b) / 2.0))
    return all(clearance(Pos(a.x + (b.x - a.x) * i / n, a.y + (b.y - a.y) * i / n), obstacles) >= m
               for i in range(n + 1))


GRID_M = 2.0             # the way out is found on a grid this fine
WAY_CLEAR_M = 1.5        # keeping this far from everything (the Humvee is 2.2 m wide): through a gate
GRID_PAD_M = 120.0       # the grid reaches this far past the nearest taxiway
GRID_MAX_M = 450.0       # and no farther than this from the building (a few seconds of Python)


class WayOut:
    """The ways from round a building onto the taxiways, going round everything in the way (Run 33:
    an office in a walled compound, 290 m from the taxiway, had no straight line out): distances to
    the taxiways over a grid, flooded out from them past every footprint."""

    def __init__(self, center: Pos, net: TaxiNet | None, obstacles: list[Footprint], toward: Pos | None = None):
        # Over paving or road (DCS's, add_paving) a metre counts as one, over open ground as
        # OFF_PAVING_COST (Run 45: the way out went straight across the dirt beside a street).
        paved = (_paved_cells(net) | _road_cells(net)) if net is not None else set()
        target = taxi_entry(net, center) or toward
        r = min(GRID_MAX_M, max(150.0, _d(center, target) + GRID_PAD_M)) if target is not None else 150.0
        self.n = int(2 * r / GRID_M) + 1
        self.x0, self.y0 = center.x - r, center.y - r
        n = self.n
        blocked = bytearray(n * n)
        for f in obstacles:
            if f.corners:
                xs, ys = [c.x for c in f.corners], [c.y for c in f.corners]
                lo_x, hi_x, lo_y, hi_y = min(xs), max(xs), min(ys), max(ys)
            else:
                lo_x, hi_x, lo_y, hi_y = f.pos.x - f.radius, f.pos.x + f.radius, f.pos.y - f.radius, f.pos.y + f.radius
            i0, i1 = self._i(lo_x - WAY_CLEAR_M), self._i(hi_x + WAY_CLEAR_M)
            j0, j1 = self._j(lo_y - WAY_CLEAR_M), self._j(hi_y + WAY_CLEAR_M)
            for i in range(max(0, i0), min(n - 1, i1) + 1):
                for j in range(max(0, j0), min(n - 1, j1) + 1):
                    if not blocked[i * n + j] and f.distance(self._p(i, j)) < WAY_CLEAR_M:
                        blocked[i * n + j] = 1
        goals: set[int] = set()
        if net is not None:
            for e in net.edges:
                if e.runway:
                    continue
                for a, b in zip(e.points, e.points[1:]):
                    steps = max(1, int(_d(a, b) / (GRID_M / 2)))
                    for k in range(steps + 1):
                        q = Pos(a.x + (b.x - a.x) * k / steps, a.y + (b.y - a.y) * k / steps)
                        i, j = self._i(q.x), self._j(q.y)
                        if 0 <= i < n and 0 <= j < n and not blocked[i * n + j]:
                            goals.add(i * n + j)
        elif target is not None:
            i, j = self._i(target.x), self._j(target.y)
            if 0 <= i < n and 0 <= j < n:
                goals.add(i * n + j)
        self.dist = [math.inf] * (n * n)
        heap = [(0.0, g) for g in goals]
        for g in goals:
            self.dist[g] = 0.0
        heapq.heapify(heap)
        steps8 = [(-1, -1, math.sqrt(2)), (-1, 0, 1.0), (-1, 1, math.sqrt(2)), (0, -1, 1.0), (0, 1, 1.0),
                  (1, -1, math.sqrt(2)), (1, 0, 1.0), (1, 1, math.sqrt(2))]
        dist = self.dist
        while heap:
            c, k = heapq.heappop(heap)
            if c > dist[k]:
                continue
            i, j = divmod(k, n)
            for di, dj, w in steps8:
                a, b = i + di, j + dj
                if 0 <= a < n and 0 <= b < n:
                    m = a * n + b
                    q = self._p(a, b)
                    nc = c + w * GRID_M * (1.0 if not paved or _cell(q) in paved else OFF_PAVING_COST)
                    if not blocked[m] and nc < dist[m]:
                        dist[m] = nc
                        heapq.heappush(heap, (nc, m))
        self.blocked = blocked

    def _i(self, x: float) -> int:
        return int(round((x - self.x0) / GRID_M))

    def _j(self, y: float) -> int:
        return int(round((y - self.y0) / GRID_M))

    def _p(self, i: int, j: int) -> Pos:
        return Pos(self.x0 + i * GRID_M, self.y0 + j * GRID_M)

    def path(self, p: Pos) -> list[Pos] | None:
        """From ``p`` onto the taxiways round everything, or None if there's no way."""
        n = self.n
        i, j = self._i(p.x), self._j(p.y)
        if not (0 <= i < n and 0 <= j < n) or self.dist[i * n + j] == math.inf:
            return None
        pts = [p]
        k = i * n + j
        while self.dist[k] > 0:
            i, j = divmod(k, n)
            k = min(((i + di) * n + (j + dj) for di in (-1, 0, 1) for dj in (-1, 0, 1)
                     if (di or dj) and 0 <= i + di < n and 0 <= j + dj < n), key=lambda m: self.dist[m])
            pts.append(self._p(*divmod(k, n)))
        return simplify(pts, GRID_M / 2)


def clear_spot(center: Pos, net: TaxiNet | None, obstacles: list[Footprint],
               toward: Pos | None = None) -> tuple[Pos, float, list[Pos]] | None:
    """A spot beside the building at ``center``: out from it in some direction to the first point
    CLEAR_M from everything, with a way onto the taxiways round everything in the way (WayOut;
    towards ``toward`` without a network). The nearest such spot to the building wins, ties going
    to the side facing the taxiways and the shorter way out. Returns (spot, metres from the
    building's centre, the way out from it), or None."""
    best: tuple[float, Pos, float, list[Pos]] | None = None
    aim = taxi_entry(net, center) or toward
    base = math.atan2(aim.y - center.y, aim.x - center.x) if aim is not None else 0.0
    ways = WayOut(center, net, obstacles, toward) if aim is not None else None
    for k in range(SEARCH_DIRS):
        a = base + 2 * math.pi * k / SEARCH_DIRS
        u = (math.cos(a), math.sin(a))
        d = SEARCH_STEP_M
        while d <= SEARCH_M:
            p = _along(center, u, d)
            if clearance(p, obstacles) >= CLEAR_M:
                break
            d += SEARCH_STEP_M
        else:
            continue
        out = ways.path(p) if ways is not None else [p]
        if out is None:
            continue
        turn = abs((a - base + math.pi) % (2 * math.pi) - math.pi)
        score = d + 10.0 * turn / math.pi + 0.05 * route_length(out)
        if best is None or score < best[0]:
            best = (score, p, d, out)
    return (best[1], best[2], best[3]) if best else None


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
ADMIN_GROUNDS_M = 600.0  # an admin building this close to the taxiways is on the airfield's grounds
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


def pick_admin(objects: Iterable[dict[str, Any]], net: TaxiNet | None, jets: list[Pos]) -> dict[str, Any] | None:
    """The administrative building for a ride to these jets: the best of rank_admin."""
    ranked = rank_admin(objects, net, jets)
    return ranked[0] if ranked else None


def rank_admin(objects: Iterable[dict[str, Any]], net: TaxiNet | None, jets: list[Pos]) -> list[dict[str, Any]]:
    """The administrative buildings for a ride to these jets, best first: the known briefing
    buildings (BRIEFING_IDS), nearest them first; else by model (ADMIN_MODELS), nearest them first,
    the better models counting as nearer by their allowance."""
    c = Pos(sum(j.x for j in jets) / len(jets), sum(j.y for j in jets) / len(jets)) if jets else None
    objects = list(objects)
    known = [o for o in objects if str(o.get("id")) in BRIEFING_IDS and isinstance(o.get("pos"), dict)]
    if known:
        return sorted(known, key=lambda o: _d(Pos(float(o["pos"]["x"]), float(o["pos"]["y"])), c) if c else 0.0)
    scored: list[tuple[float, int, dict[str, Any]]] = []
    for i, o in enumerate(objects):
        t = str(o.get("type") or "").lower()
        if t not in ADMIN_MODELS or not isinstance(o.get("pos"), dict):
            continue
        p = Pos(float(o["pos"]["x"]), float(o["pos"]["y"]))
        entry = taxi_entry(net, p)
        if entry is not None and _d(entry, p) > ADMIN_GROUNDS_M:
            continue
        scored.append(((_d(p, c) if c is not None else 0.0) + ADMIN_MODELS[t], i, o))
    return [o for _, _, o in sorted(scored, key=lambda t: t[:2])]


def beside(p: Pos, building: dict[str, Any], objects: Iterable[dict[str, Any]]) -> bool:
    """``p`` is beside ``building``: no other building (of ``objects``, scenery as the ``scenery``
    query gives it) is nearer it. Run 57: the road nearest an office was 100 m off it and 60 m from
    a hangar, and the ride started at the hangar."""
    bp = Pos(float(building["pos"]["x"]), float(building["pos"]["y"]))
    mine = _d(p, bp)
    for o in objects:
        if o is building or not isinstance(o.get("pos"), dict):
            continue
        if _d(p, Pos(float(o["pos"]["x"]), float(o["pos"]["y"]))) < mine:
            return False
    return True


def pick_building(objects: Iterable[dict[str, Any]], net: TaxiNet | None, jets: list[Pos],
                  max_from_taxiway_m: float = 400.0) -> dict[str, Any] | None:
    """The building (a tower counts) nearest the jets, near the taxiways (scenery from the mission
    bridge's ``scenery`` query: ``{type, pos}``). Only a guess: bases' real starts are mapped by
    hand (campaign/ride_starts.py; Run 31: the tower is rarely the right place)."""
    def near_jets(o: dict[str, Any]) -> float:
        p = Pos(o["pos"]["x"], o["pos"]["y"])
        return min((_d(p, j) for j in jets), default=0.0)

    usable = []
    for o in objects:
        if not isinstance(o.get("pos"), dict):
            continue
        p = Pos(o["pos"]["x"], o["pos"]["y"])
        entry = taxi_entry(net, p)
        if entry is not None and _d(entry, p) > max_from_taxiway_m:
            continue
        usable.append(o)
    # Run 43: a hardened aircraft shelter (HANGARCOVERED3, "hangar" in its name) isn't where pilots
    # come out of a briefing. Buildings first, then the tower, then hangars last (the user: briefings
    # aren't given in hangars); never an aircraft shelter.
    for tier in (0, 1, 2):
        found = [o for o in usable if building_tier(str(o.get("type", ""))) == tier]
        if found:
            return min(found, key=near_jets)
    return None


FALLBACK_M = 300.0       # no building: start on a taxiway about this far from the jets
FALLBACK_JET_M = 60.0    # and at least this far from each (Run 44: it started at an A-10)


def fallback_start(net: TaxiNet, jets: list[Pos]) -> Pos:
    """Where a ride starts with no building to start by: a taxiway point (off the runway) about
    FALLBACK_M from the jets, none of them within FALLBACK_JET_M (Run 44: "300 m north" was the
    end of a stand's spoke, under the jet)."""
    c = Pos(sum(j.x for j in jets) / len(jets), sum(j.y for j in jets) / len(jets))
    best: tuple[float, Pos] | None = None
    for e in net.edges:
        if e.runway:
            continue
        for a, b in zip(e.points, e.points[1:]):
            n = max(1, int(_d(a, b) // 20))
            for k in range(n + 1):
                q = Pos(a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n)
                if min((_d(q, j) for j in jets), default=math.inf) < FALLBACK_JET_M:
                    continue
                score = abs(_d(q, c) - FALLBACK_M)
                if best is None or score < best[0]:
                    best = (score, q)
    return best[1] if best else net.nearest(Pos(c.x + FALLBACK_M, c.y))[2]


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


def briefing_point(objects: Iterable[dict[str, Any]], net: TaxiNet | None, jets: list[Pos],
                   max_from_taxiway_m: float = 400.0) -> tuple[Pos, str] | None:
    """Where the ride starts without footprints: BESIDE_M from the building ``pick_building``
    chooses, towards the taxiways. Returns (point, what it's beside), or None."""
    pick = pick_building(objects, net, jets, max_from_taxiway_m)
    if pick is None:
        return None
    p = Pos(pick["pos"]["x"], pick["pos"]["y"])
    entry = taxi_entry(net, p) or (jets[0] if jets else p)
    return _toward(p, entry, BESIDE_M), str(pick.get("type"))
