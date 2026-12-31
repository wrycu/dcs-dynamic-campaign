"""The war as one side sees it: what the briefing room's map and whiteboard (campaign/room.py) and the
kneeboards draw, and what a flight's target is called.

``Picture`` builds it from the campaign state, as that side knows it ("plausible intel": what a real
side would know, not everything the engine knows):

- who holds which objective: known to everyone, shaded as territory (each point of the map belongs
  to the side holding the nearest objective), with the front line where the two meet;
- the side's own formations, airbases, squadrons, battles and flights: all of it;
- both sides' depots, factories and power (with their damage);
- air defence, in three layers (each site is sent once, tagged with its layer):
  - always: long range SAMs (``LORAD``), both sides';
  - zoomed in to ``DETAIL_SCALE_M`` or closer: every site the side knows of: all its own, the
    enemy's SAMs reaching ``LONG_SAM_M`` (they radiate), and the enemy's short range air defence
    within ``CONTACT_M`` of the side's ground or in a battle;
  - while one of the side's flights is selected (clicked): every enemy site that reaches its route
    or target, whatever its size (the mission's threat brief);
  the enemy's with a rough strength;
- the enemy's airbases (and the aircraft types reported there), and its formations only within
  ``CONTACT_M`` of the side's ground (in contact), or when in a battle, with a rough strength;
- the enemy's flights: only while airborne within radar cover (``RADAR_M`` of an airbase the
  side holds, or ``AWACS_M`` of the side's airborne AWACS), with their kind but not their type;
- the enemy's SAM sites, airbases and formations the side struck lately (item 28,
  campaign/intel.py): as the side believes them, "struck, result unknown" (a "?" label) until
  assessed, then the last BDA and its age; a site believed unable to fire grey and dotted, and no
  threat on the routes. ``god_view``: the truth, with the beliefs in the info, and the whole
  enemy: every formation, air defence site and flight in the air, and its squadrons, exactly.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any, Iterable

from . import air_goals, damage, industry
from .bubble import strength
from .catalog import THREAT_RANGE_M, flight_cruise_ms, module_for, threat_range
from .combat import SAM_LAUNCHERS, sam_class
from .front_ad import low_places, low_text
from .intel import STORES, Intel
from .model import (CampaignState, Flight, FlightState, GroundOrder, GroundRole, GroundUnit, ObjectiveType, Pos,
                    Side, Theater, Waypoint)
from .seats import CAN_GET_IN, FLY_OPEN_S, MAX_FLIGHT, free_seats, grow_block, seat_name, seat_of
from .support import racetrack, stations

log = logging.getLogger("campaign")

NM = 1852.0
FT = 0.3048
CELL_M = 2.5 * NM          # territory grid
MARGIN_M = 8 * NM          # the territory reaches this far beyond the outermost objectives
SIMPLIFY_M = 0.3 * NM      # front line points closer than this to a straight line are dropped
CONTACT_M = 8 * NM         # enemy formations this close to our ground are seen
RADAR_M = 80 * NM          # enemy flights this close to an airbase we hold are seen
AWACS_M = 150 * NM         # ...or this close to our airborne AWACS
LORAD = {"SA-2", "SA-5", "SA-10", "SA-20", "Patriot"}   # long range SAMs: always drawn
LONG_SAM_M = 15_000        # the enemy's SAM sites reaching this far radiate: known (drawn zoomed in)
DETAIL_SCALE_M = 40 * NM   # zoomed in to this (metres across) or closer: every known site
SEAD_FIND_M = 5_000        # a SEAD flight's target: the enemy SAM site this close to its SEAD waypoint
ROUTE_MARGIN_M = 3 * NM    # a selected flight shows the enemy's air defence within its reach of the route, plus this
PANEL_AHEAD_S = 3 * 3600   # our players' flights taking off within this can be looked at
SUPPORT_AHEAD_S = 3600     # our AWACS and tanker tracks manned now or within this
TRACK_HALF_M = 2.5 * NM    # a track's oval, drawn: half its width
TIMED_ACTIONS = ("ORBIT", "CAS", "SEAD", "DEAD", "BOMB")   # waypoint actions that hold the flight there a while
WP_WORD = {"CAS": "TGT", "BOMB": "TGT", "SEAD": "TGT", "DEAD": "TGT", "RECON": "TGT", "ORBIT": "STN", "LAND": "LAND"}

AIRBORNE = {FlightState.TAXI, FlightState.ENROUTE, FlightState.ON_STATION, FlightState.EGRESS}
DONE = {FlightState.LANDED, FlightState.LOST}

BLUE = [0.35, 0.6, 1.0, 1.0]
RED = [1.0, 0.3, 0.25, 1.0]
GREY = [0.75, 0.75, 0.75, 1.0]
YELLOW = [1.0, 0.85, 0.2, 1.0]
WHITE = [1.0, 1.0, 1.0, 1.0]
CLEAR = [0, 0, 0, 0]
SIDE_COLOR = {Side.BLUE: BLUE, Side.RED: RED, Side.NEUTRAL: GREY}
TERRITORY_FILL = {Side.BLUE: [0.3, 0.55, 1.0, 0.20], Side.RED: [1.0, 0.3, 0.25, 0.20]}

ROLE_SYM = {GroundRole.ARMOR: "tank", GroundRole.MECH: "ifv", GroundRole.INFANTRY: "apc",
            GroundRole.ARTILLERY: "artillery", GroundRole.SUPPLY: "truck", GroundRole.HQ: "hq",
            GroundRole.AAA: "aaa"}
ROLE_WORD = {GroundRole.ARMOR: "armour", GroundRole.MECH: "mechanised infantry", GroundRole.INFANTRY: "infantry",
             GroundRole.ARTILLERY: "artillery", GroundRole.SUPPLY: "supply column", GroundRole.HQ: "headquarters",
             GroundRole.AAA: "air defence guns", GroundRole.SAM: "SAM site"}
ORDER_WORD = {GroundOrder.HOLD: "Holding", GroundOrder.DEFEND: "Defending", GroundOrder.ATTACK: "Attacking",
              GroundOrder.MOVE: "Moving to", GroundOrder.RESERVE: "In reserve", GroundOrder.RETREAT: "Retreating to"}
# Reporting names of air defence types that combat.sam_class doesn't class (short range, ours).
AD_NAME = {"Tor 9A331": "SA-15", "Osa 9A33 ln": "SA-8", "2S6 Tunguska": "SA-19", "Strela-10M3": "SA-13",
           "Strela-1 9P31": "SA-9", "SA-18 Igla manpad": "SA-18", "Roland ADS": "Roland", "M1097 Avenger": "Avenger",
           "M48 Chaparral": "Chaparral", "Patriot ln": "Patriot", "NASAMS_LN_C": "NASAMS", "NASAMS_LN_B": "NASAMS",
           "ZSU-23-4 Shilka": "ZSU-23-4", "ZSU_57_2": "ZSU-57-2", "ZU-23 Emplacement": "ZU-23", "Gepard": "Gepard",
           "Vulcan": "Vulcan", "ZU-23 Emplacement Closed": "ZU-23", "Ural-375 ZU-23": "ZU-23",
           "S-60_Type59_Artillery": "S-60", "bofors40": "Bofors", "M45_Quadmount": "Quadmount"}
FIGHTER_MISSIONS = {"CAP", "BARCAP", "TARCAP", "ESCORT", "SWEEP", "INTERCEPT"}
HELO_TYPES = {"AH-64D_BLK_II", "Ka-50", "Ka-50_3", "Mi-24P", "Mi-8MT", "UH-1H", "SA342M", "CH-47Fbl1", "UH-60A",
              "OH58D", "AH-1W", "Mi-28N"}
INFRA_SYM = {ObjectiveType.DEPOT: "depot", ObjectiveType.FUEL_DEPOT: "depot", ObjectiveType.FACTORY: "building",
             ObjectiveType.REFINERY: "building", ObjectiveType.POWER_PLANT: "building",
             ObjectiveType.SUBSTATION: "building", ObjectiveType.RADAR: "radar", ObjectiveType.PORT: "building",
             ObjectiveType.DAM: "building"}
TYPE_WORD = {t: t.name.lower().replace("_", " ") for t in ObjectiveType}


def enemy_of(side: Side) -> Side:
    return Side.RED if side is Side.BLUE else Side.BLUE


def xy(p: Pos) -> dict[str, float]:
    return {"x": round(p.x), "y": round(p.y)}


def about(n: int) -> str:
    """A rough count, as intel would give it."""
    if n <= 3:
        return "a few"
    if n < 10:
        return "under 10"
    return f"about {5 * round(n / 5)}"


def target_point(plan: list[tuple[Pos, float, Any]]) -> tuple[Pos, float] | None:
    """Where a flight does its job, and when: its attack or station; an escort's is its package's target."""
    return next(((p, eta) for p, eta, w in plan[1:] if w.action in (*TIMED_ACTIONS, "RECON") or w.params.get("target")), None)


def few(n: int) -> str:
    """A rough count of something small and countable, like a SAM site's launchers."""
    if n <= 0:
        return "none"
    if n <= 6:
        lo = n - (n + 1) % 2   # 1-2, 3-4, 5-6
        return f"{lo} or {lo + 1}"
    return about(n)


def t_minus(dt: float) -> str:
    """Time to take-off, as BMS shows it: T-0:19:32 (T+ once it's past)."""
    s = int(round(dt))
    sign, s = ("-", s) if s >= 0 else ("+", -s)
    return f"T{sign}{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


KT = 0.514444


def weather_text(w: dict[str, Any] | None) -> str:
    """The mission's weather in a line: clouds, visibility, wind, temperature (the mission bridge's
    ``query mission`` summary). Wind is given without its direction."""
    if not w:
        return ""
    parts = []
    preset = str(w.get("preset") or "")
    base = w.get("base")
    at = f" at {round(float(base) / FT / 500) * 500:,.0f} ft" if isinstance(base, (int, float)) and base > 0 else ""
    if preset.startswith("RainyPreset"):
        parts.append(f"overcast and rain{at}")
    elif preset.startswith("Preset"):
        try:
            n = int(preset.removeprefix("Preset"))
        except ValueError:
            n = 0
        kind = "few clouds" if n <= 2 else "scattered clouds" if n <= 12 else "broken clouds" if n <= 19 \
            else "overcast"
        parts.append(kind + at)
    else:
        parts.append("clear")
    if w.get("fog"):
        parts.append("fog")
    vis = w.get("visibility")
    if isinstance(vis, (int, float)) and vis > 0:
        nm = vis / NM
        parts.append("visibility 10+ nm" if nm >= 10 else f"visibility {nm:.0f} nm")
    wind = w.get("wind_ground")
    if isinstance(wind, dict) and isinstance(wind.get("speed"), (int, float)):
        kt = wind["speed"] / KT
        parts.append("calm" if kt < 2 else f"wind {kt:.0f} kt")
    temp = w.get("temperature")
    if isinstance(temp, (int, float)):
        parts.append(f"{temp:.0f}°C")
    return ", ".join(parts)


def hhmm(t: float) -> str:
    s = int(t)
    return f"{s // 3600 % 24:02d}:{s // 60 % 60:02d}"


def decap(text: str) -> str:
    """"Struck at" -> "struck at", in the middle of a line ("BDA" stays)."""
    return text[:1].lower() + text[1:] if text[1:2].islower() else text


def age(dt: float) -> str:
    """How old a report is: "20 min old", "3 h old"."""
    if dt < 3600:
        return f"{max(1, round(dt / 60))} min old"
    return f"{round(dt / 3600)} h old"


# ---------- territory and the front line ----------

class _Nearest:
    """Distance to the nearest of a set of points, searched in buckets (capped at ``cap``)."""

    def __init__(self, pts: Iterable[Pos], cap: float) -> None:
        self.cap = cap
        self.b: dict[tuple[int, int], list[Pos]] = {}
        for p in pts:
            self.b.setdefault((int(p.x // cap), int(p.y // cap)), []).append(p)

    def __call__(self, x: float, y: float) -> float:
        i, j = int(x // self.cap), int(y // self.cap)
        best = self.cap
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                for p in self.b.get((i + di, j + dj), ()):
                    d = math.hypot(p.x - x, p.y - y)
                    if d < best:
                        best = d
        return best


@dataclass
class Territory:
    blue: list[list[dict[str, float]]] = field(default_factory=list)   # polygons
    red: list[list[dict[str, float]]] = field(default_factory=list)
    front: list[list[dict[str, float]]] = field(default_factory=list)  # polylines


def _clip(poly: list[tuple[float, float, float]], sign: float) -> list[tuple[float, float]]:
    """The part of a cell polygon (x, y, f at each corner) where sign * f > 0, f linear along edges."""
    out: list[tuple[float, float]] = []
    n = len(poly)
    for k in range(n):
        x0, y0, f0 = poly[k]
        x1, y1, f1 = poly[(k + 1) % n]
        a, b = sign * f0, sign * f1
        if a > 0:
            out.append((x0, y0))
        if (a > 0) != (b > 0):
            t = a / (a - b)
            out.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
    return out


def _simplify(pts: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    """Douglas-Peucker."""
    if len(pts) < 3:
        return pts
    (ax, ay), (bx, by) = pts[0], pts[-1]
    dx, dy = bx - ax, by - ay
    n = math.hypot(dx, dy)
    best, idx = -1.0, 0
    for i in range(1, len(pts) - 1):
        px, py = pts[i]
        d = abs(dy * (px - ax) - dx * (py - ay)) / n if n else math.hypot(px - ax, py - ay)
        if d > best:
            best, idx = d, i
    if best <= tol:
        return [pts[0], pts[-1]]
    return _simplify(pts[:idx + 1], tol)[:-1] + _simplify(pts[idx:], tol)


def territory(blue: list[Pos], red: list[Pos], cell: float = CELL_M, margin: float = MARGIN_M) -> Territory:
    """Shade each side's ground (points nearer a side's objective than the other side's) and trace
    the front between them.

    A grid of ``cell``; f = (distance to red) - (distance to blue) at each corner, so blue ground
    is f > 0 and the front is f = 0, found by marching squares (linear along each cell edge).
    Cells wholly one side's are merged into strips; cells the front crosses are cut along it."""
    out = Territory()
    if not blue or not red:
        return out
    pts = blue + red
    x0, x1 = min(p.x for p in pts) - margin, max(p.x for p in pts) + margin
    y0, y1 = min(p.y for p in pts) - margin, max(p.y for p in pts) + margin
    ni, nj = max(1, math.ceil((x1 - x0) / cell)), max(1, math.ceil((y1 - y0) / cell))
    cap = max(x1 - x0, y1 - y0)   # beyond the bucket search, both distances cap here: f = 0 far from both
    near_b, near_r = _Nearest(blue, cell * 12), _Nearest(red, cell * 12)
    big = cell * 12

    def f_at(x: float, y: float) -> float:
        db, dr = near_b(x, y), near_r(x, y)
        if db >= big and dr >= big:   # far from both: fall back to a full search
            db = min(math.hypot(p.x - x, p.y - y) for p in blue)
            dr = min(math.hypot(p.x - x, p.y - y) for p in red)
        elif db >= big:
            db = min(cap, min(math.hypot(p.x - x, p.y - y) for p in blue))
        elif dr >= big:
            dr = min(cap, min(math.hypot(p.x - x, p.y - y) for p in red))
        v = dr - db
        return v if v != 0 else 1e-6

    gx = [x0 + i * cell for i in range(ni + 1)]
    gy = [y0 + j * cell for j in range(nj + 1)]
    f = [[f_at(x, y) for y in gy] for x in gx]

    # The front: marching squares on f, the crossings keyed by the cell edge they sit on.
    def cross(a: tuple[int, int], b: tuple[int, int]) -> tuple[float, float]:
        fa, fb = f[a[0]][a[1]], f[b[0]][b[1]]
        t = fa / (fa - fb)
        return (gx[a[0]] + (gx[b[0]] - gx[a[0]]) * t, gy[a[1]] + (gy[b[1]] - gy[a[1]]) * t)

    point: dict[tuple, tuple[float, float]] = {}
    links: dict[tuple, list[tuple]] = {}
    for i in range(ni):
        for j in range(nj):
            ring = [(i, j), (i, j + 1), (i + 1, j + 1), (i + 1, j)]
            edges = []
            for k in range(4):
                a, b = ring[k], ring[(k + 1) % 4]
                if (f[a[0]][a[1]] > 0) != (f[b[0]][b[1]] > 0):
                    key = (min(a, b), max(a, b))
                    point.setdefault(key, cross(a, b))
                    edges.append(key)
            if len(edges) == 2:
                pairs = [(edges[0], edges[1])]
            elif len(edges) == 4:   # a saddle: split by the cell centre's side
                centre = sum(f[a][b] for a, b in ring) > 0
                first_in = (f[i][j] > 0) == centre
                pairs = [(edges[0], edges[1]), (edges[2], edges[3])] if not first_in else \
                    [(edges[3], edges[0]), (edges[1], edges[2])]
            else:
                pairs = []
            for a, b in pairs:
                links.setdefault(a, []).append(b)
                links.setdefault(b, []).append(a)
    # Chains: open ones end on the grid's edge (an edge crossing shared by one cell only); the
    # rest are closed rings (enclaves).
    seen: set[tuple] = set()
    chains: list[list[tuple[float, float]]] = []
    rings: list[tuple[list[tuple[float, float]], tuple]] = []
    starts = [k for k, v in links.items() if len(v) == 1] + [k for k, v in links.items() if len(v) != 1]
    for start in starts:
        if start in seen:
            continue
        chain, cur, prev = [start], start, None
        seen.add(start)
        while True:
            nxt = [n for n in links[cur] if n != prev and n not in seen]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            seen.add(cur)
            chain.append(cur)
        line = [point[k] for k in chain]
        if len(links[start]) == 1:
            chains.append(_simplify(line, SIMPLIFY_M))
        elif len(line) >= 3:
            rings.append((_simplify(line + [line[0]], SIMPLIFY_M)[:-1], start))
    for line in chains + [r + r[:1] for r, _ in rings]:
        out.front.append([{"x": round(x), "y": round(y)} for x, y in line])

    # Fill: each side's ground as whole polygons, bounded by the front chains and the grid's edge.
    # Walk the edge (x0,y0) -> (x0,Y1) -> (X1,Y1) -> (X1,y0); between two chain ends the edge is
    # one side's; at a chain end, follow the chain to its other end and carry on along the edge.
    X1, Y1 = gx[-1], gy[-1]
    W, H = Y1 - y0, X1 - x0
    eps = cell * 1e-6

    def t_of(x: float, y: float) -> float:
        if abs(x - x0) < eps:
            return y - y0
        if abs(y - Y1) < eps:
            return W + (x - x0)
        if abs(x - X1) < eps:
            return W + H + (Y1 - y)
        return 2 * W + H + (X1 - x)

    edge_corners = [(0.0, (x0, y0), f[0][0]), (W, (x0, Y1), f[0][nj]), (W + H, (X1, Y1), f[ni][nj]),
                    (2 * W + H, (X1, y0), f[ni][0])]
    edge_pts = sorted(  # every grid corner on the edge, with its t and f: an arc's side
        [(t_of(gx[0], gy[j]), (gx[0], gy[j]), f[0][j]) for j in range(nj + 1)]
        + [(t_of(gx[i], gy[nj]), (gx[i], gy[nj]), f[i][nj]) for i in range(1, ni + 1)]
        + [(t_of(gx[ni], gy[j]), (gx[ni], gy[j]), f[ni][j]) for j in range(nj)]
        + [(t_of(gx[i], gy[0]), (gx[i], gy[0]), f[i][0]) for i in range(1, ni)])
    ends = sorted(((t_of(*c[e]), n, e) for n, c in enumerate(chains) for e in (0, -1)))
    dest = {Side.BLUE: out.blue, Side.RED: out.red}

    def between(ta: float, tb: float, pts=edge_pts) -> list[tuple[float, tuple[float, float], float]]:
        """Points on the edge after ta up to before tb (going round, wrapping past t = 0)."""
        if tb > ta:
            return [c for c in pts if ta < c[0] < tb]
        return [c for c in pts if c[0] > ta] + [c for c in pts if c[0] < tb]

    if not ends:
        s = Side.BLUE if f[0][0] > 0 else Side.RED
        dest[s].append([{"x": round(x), "y": round(y)} for _, (x, y), _ in edge_corners])
    done: set[int] = set()
    index = {(n, e): k for k, (_, n, e) in enumerate(ends)}
    for k0 in range(len(ends)):
        if k0 in done:
            continue
        arc = between(ends[k0][0], ends[(k0 + 1) % len(ends)][0])
        s = Side.BLUE if arc and arc[0][2] > 0 else Side.RED
        poly: list[tuple[float, float]] = []
        k = k0
        while k not in done:
            done.add(k)
            nxt = (k + 1) % len(ends)
            t_a, t_b = ends[k][0], ends[nxt][0]
            poly += [pt for _, pt, _ in between(t_a, t_b, edge_corners)]   # the box's corners
            _, n, e = ends[nxt]
            c = chains[n] if e == 0 else chains[n][::-1]
            poly += c
            k = index[(n, -1 if e == 0 else 0)]
        if len(poly) >= 3:
            dest[s].append([{"x": round(x), "y": round(y)} for x, y in poly])
    for ring, key in rings:   # an enclave: the side of the grid corner inside it
        a, b = key
        inside = _inside(gx[a[0]], gy[a[1]], ring)
        fa = f[a[0]][a[1]] if inside else f[b[0]][b[1]]
        dest[Side.BLUE if fa > 0 else Side.RED].append([{"x": round(x), "y": round(y)} for x, y in ring])
    return out


def _dist_to_route(p: Pos, route: list[Pos]) -> float:
    """Distance from ``p`` to the polyline ``route`` (or to its one point)."""
    if len(route) == 1:
        return math.hypot(p.x - route[0].x, p.y - route[0].y)
    best = math.inf
    for a, b in zip(route, route[1:]):
        dx, dy = b.x - a.x, b.y - a.y
        len2 = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / len2)) if len2 else 0.0
        best = min(best, math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy)))
    return best


def _hmm(s: float) -> str:
    s = max(0, int(s))
    return f"{s // 3600}:{s // 60 % 60:02d}"


def _inside(x: float, y: float, ring: list[tuple[float, float]]) -> bool:
    """Point in polygon (even-odd)."""
    n, c = len(ring), False
    for k in range(n):
        (xa, ya), (xb, yb) = ring[k], ring[(k + 1) % n]
        if (ya > y) != (yb > y) and x < xa + (xb - xa) * (y - ya) / (yb - ya):
            c = not c
    return c


# ---------- what a side knows ----------

def sam_name(u: GroundUnit, whole: bool = False) -> str:
    """The site's reporting name from what's left of it ("SA-6"); ``whole``: as it was built (all
    its types, even those destroyed)."""
    comp = {t: 1 for t in u.composition} if whole else u.composition
    cls = sam_class(comp)
    if cls:
        return cls
    for t, n in sorted(comp.items(), key=lambda kv: -THREAT_RANGE_M.get(kv[0], 0.0)):
        if n > 0 and t in SAM_LAUNCHERS:
            return SAM_LAUNCHERS[t]        # launchers left, its radar gone
        if n > 0 and t in AD_NAME:
            return AD_NAME[t]
    return "SAM" if u.role is GroundRole.SAM else "AAA"


def flight_sym(f: Flight, aircraft_type: str) -> str:
    if aircraft_type in HELO_TYPES:
        return "helo"
    if f.mission in ("AWACS",):
        return "awacs"
    if f.mission in ("TANKER",):
        return "tanker"
    if f.mission in FIGHTER_MISSIONS:
        return "fighter"
    return "attack"


def flight_kind(f: Flight, aircraft_type: str) -> str:
    return {"helo": "helicopters", "awacs": "AWACS", "tanker": "tanker", "fighter": "fighters",
            "attack": "attack aircraft"}[flight_sym(f, aircraft_type)]


class Picture:
    """The war as ``side`` knows it."""

    def __init__(self, state: CampaignState, theater: Theater, side: Side = Side.BLUE, *, magvar: float = 0.0,
                 news: Iterable[str] = (), side_names: dict[Side, str] | None = None,
                 terrain: Territory | None = None, tod_offset: float = 0.0, weather: str = "",
                 me: str | None = None, pilots: dict[str, str] | None = None,
                 flyable: set[str] | None = None, max_flight: int = MAX_FLIGHT,
                 intel: Any = None, god_view: bool = False,
                 ended: list[str] | None = None, forecast: str = "") -> None:
        self.st, self.th, self.side, self.magvar = state, theater, side, magvar
        # Item 28: the side's beliefs about the enemy targets it struck (campaign/intel.py ``Intel``),
        # drawn instead of the truth; god_view: the truth, with the beliefs in the info.
        self.intel, self.god = intel, god_view
        # Item 19: the war is over: its summary (campaign/victory.py), over the whiteboard's text; no flights.
        self.ended = ended or []
        self.max_flight = max_flight  # player flights grow to this many jets for their players
        self.enemy = enemy_of(side)
        self.news = list(news)        # the viewer's, the oldest first
        self.names = side_names or {}
        self.terrain = terrain
        self.off = tod_offset      # campaign clock + this = DCS time of day (seconds since the mission date's midnight)
        self.weather = weather
        self.forecast = forecast      # the campaign's weather to come (item 12), a line
        self.me = me                  # the viewer's ucid, if known: their seat in a flight
        self.pilots = pilots or {}    # ucid -> name, for the seats
        self.flyable = flyable        # the unit types the viewer's DCS can fly (None: not known)
        self.objects: list[dict[str, Any]] = []
        self.enemy_ad: list[tuple[GroundUnit, str, float, dict[str, Any]]] = []

    # ----- helpers -----

    def name(self, side: Side) -> str:
        return self.names.get(side) or side.name.lower()

    def opos(self, oid: str) -> Pos:
        return self.th.objectives[oid].pos

    def held(self, side: Side) -> list[str]:
        return [oid for oid, o in self.st.objectives.items() if o.owner is side and oid in self.th.objectives]

    def mag(self, hdg_true: float) -> str:
        return f"{(hdg_true - self.magvar) % 360:03.0f}M"

    def target_name(self, target_id: str) -> str:
        if target_id in self.th.objectives:
            return self.th.objectives[target_id].name
        u = self.st.ground_units.get(target_id)
        if u is not None:
            return u.name if u.side is self.side else f"enemy {ROLE_WORD.get(u.role, 'forces')}"
        return ""   # e.g. a CAP's "front"

    def own_target(self, f: Flight, pkg) -> tuple[Pos, str] | None:
        """Where the flight attacks and what (Run 27: the package's target isn't each flight's): a SEAD
        or DEAD flight's SAM site, a moving target where it is now, else its attack waypoint. None for a flight
        without one (a CAP on its station)."""
        wp = next((w for w in f.waypoints if w.action in ("CAS", "BOMB", "SEAD", "DEAD", "RECON")
                   or (f.mission == "ESCORT" and w.params.get("target"))), None)
        if wp is None:
            return None
        tid = f.target_id or (pkg.target_id if pkg else "")     # a shared package's flights have their own
        main = self.target_name(tid)
        if f.mission in ("SEAD", "DEAD"):
            mine = self.st.ground_units.get(str(wp.params.get("site", "")))
            sites = [mine] if mine is not None and strength(mine) > 0 else [
                u for u in self.st.ground_units.values() if u.side is self.enemy and u.role is GroundRole.SAM
                and strength(u) > 0 and math.hypot(u.pos.x - wp.pos.x, u.pos.y - wp.pos.y) <= SEAD_FIND_M]
            if sites:
                u = min(sites, key=lambda u: math.hypot(u.pos.x - wp.pos.x, u.pos.y - wp.pos.y))
                return u.pos, f"{sam_name(u)} site" + (f" near {self.near(u.pos)}" if self.near(u.pos) else "")
            return wp.pos, "air defence" + (f" near {self.near(wp.pos)}" if self.near(wp.pos) else "")
        if tid in self.st.ground_units and f.mission != "ESCORT":
            return self.st.ground_units[tid].pos, main    # where it is now
        if f.mission == "ESCORT":
            return wp.pos, f"escort to {main}" if main else "escort"
        return wp.pos, main

    def goal_part(self, f: Flight) -> str:
        """"Part of: shut down An Nasiriyah airbase", for a flight of a package that strikes one of our air goal's targets."""
        goal, pkg = self.st.air_goals.get(self.side), self.st.packages.get(f.package_id)
        if goal is None or pkg is None or pkg.side is not self.side:
            return ""
        mine = [m for i in pkg.flight_ids if (m := self.st.flights.get(i)) is not None and m.mission == "STRIKE"]
        return f"Part of: {decap(goal.text)}" if any(self.st.target_id(m) in goal.targets for m in mine) else ""

    def goal_line(self) -> str:
        """Our air goal and how far along it is, as we believe: "Air goal: shut down X airbase (1 of 1 out)"."""
        goal = self.st.air_goals.get(self.side)
        if goal is None or self.ended:
            return ""
        out = air_goals.out(self.st, self.th.objectives, self.intel, self.side, goal)
        done = {"airbase": "closed for now" if out else "still open"}.get(goal.kind, f"{out} of {len(goal.targets)} out")
        return f"Air goal: {decap(goal.text)} ({done})"

    def near(self, p: Pos) -> str:
        """The nearest objective's name, within 15 km. Not a bridge's: "Bridge 95994514" says nothing."""
        best = min((o for o in self.th.objectives.values() if o.type is not ObjectiveType.BRIDGE), key=lambda o: math.hypot(o.pos.x - p.x, o.pos.y - p.y), default=None)
        if best is None or math.hypot(best.pos.x - p.x, best.pos.y - p.y) > 15_000:
            return ""
        return best.name

    def target_pos(self, target_id: str) -> Pos | None:
        if target_id in self.th.objectives:
            return self.th.objectives[target_id].pos
        u = self.st.ground_units.get(target_id)
        return u.pos if u is not None else None

    def order_text(self, u: GroundUnit) -> str:
        """E.g. "Attacking Jabab", "Moving to As Sanamayn", "In reserve"."""
        order = ORDER_WORD.get(u.order, u.order.name.capitalize())
        where = self.target_name(u.order_target) if u.order_target else ""
        if not where:
            return order.removesuffix(" to")
        return f"{order} {where}"

    def in_contact(self, p: Pos, ours: list[Pos]) -> bool:
        return any(math.hypot(p.x - q.x, p.y - q.y) <= CONTACT_M for q in ours)

    # ----- what the side believes (item 28) -----

    def belief(self, target_id: str) -> Any:
        """The side's belief about a target it struck (an ``intel.Belief``), or None."""
        return self.intel.belief(self.side, target_id) if self.intel is not None else None

    def believed(self, target_id: str) -> Any:
        """The belief to draw instead of the truth: None in god view."""
        return None if self.god else self.belief(target_id)

    def bda_lines(self, target_id: str) -> list[str]:
        """What the side knows of a target it struck: "Struck 14:20 (Colt 4): result unknown", and
        its last BDA with its age. [] for a target it hasn't struck lately."""
        b = self.belief(target_id)
        if b is None:
            return []
        out = []
        if b.strikes:
            who = ", ".join(dict.fromkeys(s.callsign for s in b.strikes))
            out.append(f"Struck {hhmm(b.strikes[-1].t + self.off)} ({who}): result unknown")
        if b.look is not None:
            src = {"recon": " (recon)", "contact": " (ground contact)", "pilot": " (pilot report)"}.get(b.look.source, "")
            out.append(f"{'Last BDA' if b.strikes else 'BDA'} {hhmm(b.look.t + self.off)}, "
                       f"{age(self.st.clock - b.look.t)}{src}: {Intel.seen_text(b, stores=self.god)}")
        if self.god:
            out = [f"{self.name(self.side).capitalize()} believes: {decap(x)}" for x in out]
        return out

    # ----- the picture -----

    def build(self) -> dict[str, Any]:
        """``objects`` (areas, lines, icons, rings, texts; ``groups``: the flights, ``f:<id>``, whose route they
        belong to; ``detail``: only from nearer than ``detail_scale``, metres across), ``status`` and ``war``:
        lines for the whiteboard, and ``flights_none``: what it says without coming flights."""
        st = self.st
        ours_ground = [self.opos(o) for o in self.held(self.side)] + \
            [u.pos for u in st.ground_units.values() if u.side is self.side and strength(u) > 0]
        terr = self.terrain or territory([self.opos(o) for o in self.held(Side.BLUE)],
                                         [self.opos(o) for o in self.held(Side.RED)])
        for s, polys in ((Side.BLUE, terr.blue), (Side.RED, terr.red)):
            for poly in polys:
                self.objects.append({"kind": "area", "points": poly, "color": CLEAR, "fill": TERRITORY_FILL[s]})
        front_info = (f"The front\n{self.name(Side.BLUE)} holds {len(self.held(Side.BLUE))} objectives, "
                      f"{self.name(Side.RED)} {len(self.held(Side.RED))}")
        for line in terr.front:
            self.objects.append({"kind": "line", "points": line, "color": [0.95, 0.95, 0.95, 1], "style": "boundary",
                                 "info": front_info})
        self._airbases()
        self._infrastructure()
        self._air_defence(ours_ground)
        seen = self._formations(ours_ground)
        self._battles()
        self._support()
        self._flights()
        # A site only shown on a route that's on nobody's route isn't sent.
        self.objects = [o for o in self.objects if o.get("groups") != [] or o.get("detail")]
        return {"objects": self.objects, "detail_scale": round(DETAIL_SCALE_M), "status": self._status(),
                "war": self._war(seen),
                "flights_none": "none: the war is over" if self.ended else f"none in the next {PANEL_AHEAD_S // 3600} h"}

    def _centre(self) -> Pos | None:
        """The middle of the battles, else of the front, else of our ground."""
        pts = [self.opos(b.at) for b in self.st.battles.values() if b.at in self.th.objectives]
        if not pts:
            front = [p for line in (self.terrain.front if self.terrain else []) for p in line]
            pts = [Pos(p["x"], p["y"]) for p in front]
        if not pts:
            pts = [self.opos(o) for o in self.held(self.side)]
        if not pts:
            return None
        return Pos(sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts))

    def _airbases(self) -> None:
        sqs: dict[str, list] = {}
        for sq in self.st.squadrons.values():
            sqs.setdefault(sq.base_id, []).append(sq)
        for oid, os_ in self.st.objectives.items():
            o = self.th.objectives.get(oid)
            if o is None or o.type not in (ObjectiveType.AIRBASE, ObjectiveType.FARP):
                continue
            owner = os_.owner
            lines = [f"{o.name} ({self.name(owner)})"]
            here = sqs.get(oid, [])
            if owner is self.side or self.god:
                lines += [f"{sq.name}: {sq.aircraft_ready} {sq.aircraft_type} ready" +
                          (f", {len(sq.aircraft_turning)} turning round" if sq.aircraft_turning else "") +
                          (f", {sq.aircraft_damaged} damaged: {sq.in_repair(self.st.clock)}" if sq.aircraft_damaged else "")
                          for sq in here]
            elif here:
                types = sorted({sq.aircraft_type for sq in here if sq.side is owner})
                if types:
                    lines.append("Reported here: " + ", ".join(types))
            b = self.believed(oid) if owner is not self.side else None
            func = os_.function(o) if b is None else float(b.seen.get("runway", 1.0))
            if func < 0.99:
                lines.append(f"Damaged: working at {func:.0%}")
            if self.god:   # testing: the stores (the sortie rate's), the truth
                short = [f"{STORES[k]} {1 - os_.stores.get(k, 0.0):.0%}" for k in STORES if os_.stores.get(k, 0.0) >= 0.005]
                if short:
                    lines.append("Stores left: " + ", ".join(short))
            if owner is not self.side:
                lines += self.bda_lines(oid)
            struck = self.belief(oid) if owner is not self.side else None
            self.objects.append({"kind": "icon", "sym": "airbase" if o.type is ObjectiveType.AIRBASE else "farp",
                                 "color": SIDE_COLOR[owner], **xy(o.pos),
                                 "label": o.name + (" ?" if struck is not None and struck.unknown else ""),
                                 "info": "\n".join(lines)})

    def _infrastructure(self) -> None:
        """Depots, factories, power, fuel: ours and the enemy's (with their damage)."""
        for oid, os_ in self.st.objectives.items():
            o = self.th.objectives.get(oid)
            if o is None or os_.owner not in (self.side, self.enemy) or o.type not in INFRA_SYM:
                continue
            b = None if os_.owner is self.side else self.believed(oid)
            func = os_.function(o) if b is None or "damage" not in b.seen else 1 - float(b.seen["damage"])   # as last seen
            info = f"{o.name}: {TYPE_WORD[o.type]} ({self.name(os_.owner)})"
            if func < 0.99:
                info += f"\nDamaged: working at {func:.0%}"
            if o.type in industry.DOES:
                info += f"\n{industry.DOES[o.type]}"
            self.objects.append({"kind": "icon", "sym": INFRA_SYM[o.type], "color": SIDE_COLOR[os_.owner],
                                 **xy(o.pos), "info": info, **(self._struck(oid) if b is not None else {})})
        # Bridges down (item 15): their roads cut until they're repaired. An enemy one struck lately: as we believe it.
        for oid, os_ in self.st.objectives.items():
            o = self.th.objectives.get(oid)
            if o is None or o.type is not ObjectiveType.BRIDGE:
                continue
            b = None if os_.owner is self.side else self.believed(oid)
            if b is not None:
                if b.unknown or b.seen.get("down"):
                    self.objects.append({"kind": "icon", "sym": "target", "color": SIDE_COLOR[os_.owner], **xy(o.pos),
                                         "label": "bridge down" if b.seen.get("down") else "bridge ?",
                                         "info": "\n".join([o.name] + self.bda_lines(oid))})
                continue
            if os_.feature_damage.get("span", 0.0) <= 0:
                continue
            hours = os_.feature_damage["span"] / damage.REPAIR_H[ObjectiveType.BRIDGE]
            self.objects.append({"kind": "icon", "sym": "target", "color": SIDE_COLOR[os_.owner], **xy(o.pos),
                                 "label": "bridge down",
                                 "info": f"{o.name}: down, the road over it cut (repaired in about {hours:.0f} h)"})

    def site_state(self, u: GroundUnit) -> tuple[str, float, bool, int, int, bool]:
        """An air defence site as the side knows it: its name, range (m), whether it can fire, its launchers or
        guns, its vehicles, and whether its radar is one we model (it can be down)."""
        b = None if u.side is self.side else self.believed(u.id)
        modelled = any(t in SAM_LAUNCHERS for t in u.composition)
        if b is None:   # the truth (ours, the enemy's not struck lately, or god view)
            weapons = sum(n for t, n in u.composition.items() if t in THREAT_RANGE_M or t in SAM_LAUNCHERS)
            return (sam_name(u), threat_range(u.composition), not modelled or sam_class(u.composition) is not None,
                    weapons, strength(u), modelled)
        v = b.seen      # struck: as the side last saw it (it may be dead, or working again)
        rng = max((THREAT_RANGE_M.get(t, 0.0) for t in u.composition), default=0.0)
        n = int(v.get("vehicles", 0))
        if b.kind == "sam" and modelled:
            return (str(v.get("cls") or sam_name(u, whole=True)), rng, bool(v.get("can_fire")),
                    int(v.get("launchers", 0)), n, modelled)
        return sam_name(u, whole=True), rng, n > 0, n, n, modelled

    def _air_defence(self, ours_ground: list[Pos]) -> None:
        """Air defence sites, in three layers (see the module docstring); keeps the enemy's sites for
        the flights' route threats (``_route_threats``)."""
        for u in self.st.ground_units.values():
            if u.role not in (GroundRole.SAM, GroundRole.AAA):
                continue
            mine = u.side is self.side
            guns = u.role is GroundRole.AAA
            b = None if mine else self.believed(u.id)
            full = u.full or strength(u)
            if b is None and strength(u) == 0:
                continue
            name, rng, up, weapons, n, modelled = self.site_state(u)
            if rng <= 0:
                continue
            down = not mine and not up   # the enemy's, believed (or known) unable to fire
            lorad = name in LORAD and u.role is GroundRole.SAM
            if lorad:
                layer = {}                                  # always
            elif mine or self.god or (u.role is GroundRole.SAM and rng >= LONG_SAM_M) or u.battle \
                    or self.in_contact(u.pos, ours_ground) or self.belief(u.id) is not None:
                layer = {"detail": True}                    # known: zoomed in (struck: known)
            else:
                layer = {"groups": []}                      # not known: only on a selected flight's route
            col = SIDE_COLOR[u.side]
            word = "guns" if guns else "launchers"
            if mine:
                lines = [u.name, f"{name}: {weapons} {word}, {n} of {full} vehicles"]
            elif self.god:
                lines = [f"{u.name} ({self.name(u.side)})", f"{name}: {weapons} {word}, {n} of {full} vehicles"]
            elif b is not None and n == 0:
                lines = [f"{name} ({self.name(u.side)})", "Believed destroyed"]
            else:
                lines = [f"{name} ({self.name(u.side)})", f"{few(weapons)} {word}"]
                if n < 0.75 * full:
                    lines.append("Reported damaged")
            if n and modelled:
                lines.append("Radar active" if up else "Radar down")
            if not mine:
                lines += self.bda_lines(u.id)
            sym = "aaa" if guns else "sam_long" if rng >= 40_000 else "sam_medium" if rng >= LONG_SAM_M else "sam_short"
            b_any = None if mine else self.belief(u.id)
            label = name + (" ?" if b_any is not None and b_any.unknown else "")
            icon = {"kind": "icon", "sym": sym, "color": col, **xy(u.pos), "label": label, "info": "\n".join(lines),
                    **layer}
            # No info on the ring: it would take the clicks meant for what's inside it. A site the side
            # believes can't fire: grey and dotted, its reach as it was (no threat on the routes).
            if down:
                ring = {"kind": "ring", **xy(u.pos), "r": round(rng), "color": GREY, "fill": CLEAR, "style": "dot",
                        **layer}
            else:
                ring = {"kind": "ring", **xy(u.pos), "r": round(rng), "color": col,
                        "fill": [col[0], col[1], col[2], 0.06], "style": "solid2" if rng >= 40_000 else "dash", **layer}
            if "groups" in layer:
                ring["groups"] = icon["groups"]             # the same list: a flight's group lands on both
            self.objects += [icon, ring]
            if not mine and not down:
                self.enemy_ad.append((u, name, rng, icon))

    def _route_threats(self, gid: str, route: list[Pos]) -> str:
        """Tags the enemy's air defence along ``route`` (and its target) with ``gid``, so selecting the
        flight shows them all. Returns them as a line for the flight's info, e.g. "SA-6 x2, ZSU-23-4"."""
        counts: dict[str, int] = {}
        for u, name, rng, icon in self.enemy_ad:
            if _dist_to_route(u.pos, route) > rng + ROUTE_MARGIN_M:
                continue
            counts[name] = counts.get(name, 0) + 1
            if "groups" in icon:
                icon["groups"].append(gid)
            elif icon.get("detail"):
                icon.setdefault("groups", []).append(gid)
                ring = self.objects[self.objects.index(icon) + 1]
                ring["groups"] = icon["groups"]
        return ", ".join(f"{n} x{k}" if k > 1 else n for n, k in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))

    def _formations(self, ours_ground: list[Pos]) -> int:
        """Ground formations: all of ours, the enemy's in contact. Returns how many enemy ones are seen."""
        seen = 0
        for u in self.st.ground_units.values():
            if u.role in (GroundRole.GARRISON, GroundRole.SAM, GroundRole.AAA):
                continue
            b = self.believed(u.id) if u.side is not self.side else None
            if strength(u) == 0 and b is None:
                continue
            sym = ROLE_SYM.get(u.role, "ifv")
            heading = 0.0
            if u.route and u.route[0] in self.th.objectives:
                to = self.opos(u.route[0])
                heading = math.degrees(math.atan2(to.y - u.pos.y, to.x - u.pos.x)) % 360
            if u.side is self.side:
                n, full = strength(u), u.full or strength(u)
                lines = [u.name, self.order_text(u),
                         f"{n} of {full} vehicles, morale {u.morale:.0%}, supply {u.supply:.0%}"]
                if u.battle:
                    lines.append(f"In the battle for {self.target_name(u.battle)}")
                # No label: formations stand together and their names would pile up (click for them).
                self.objects.append({"kind": "icon", "sym": sym, "color": SIDE_COLOR[self.side], **xy(u.pos),
                                     "heading": round(heading), "info": "\n".join(lines)})
            elif self.god and strength(u) > 0:
                # God view: every enemy formation, as it is.
                seen += 1 if u.battle or self.in_contact(u.pos, ours_ground) else 0
                n, full = strength(u), u.full or strength(u)
                lines = [f"{u.name} ({self.name(u.side)})", self.order_text(u),
                         f"{n} of {full} vehicles, morale {u.morale:.0%}, supply {u.supply:.0%}"]
                if u.battle:
                    lines.append(f"In the battle for {self.target_name(u.battle)}")
                lines += self.bda_lines(u.id)
                self.objects.append({"kind": "icon", "sym": sym, "color": SIDE_COLOR[u.side], **xy(u.pos),
                                     "heading": round(heading), "info": "\n".join(lines), **self._struck(u.id)})
            elif strength(u) > 0 and (u.battle or self.in_contact(u.pos, ours_ground)):
                seen += 1
                word = ROLE_WORD.get(u.role, "forces")
                lines = [f"Enemy {word}", f"{about(strength(u))} vehicles"]
                if u.battle:
                    lines.append(f"In the battle for {self.target_name(u.battle)}")
                elif u.route:
                    lines.append("On the move")
                struck = self.belief(u.id)
                if struck is not None and struck.unknown:   # in contact: the count above is the news
                    lines += self.bda_lines(u.id)
                self.objects.append({"kind": "icon", "sym": sym, "color": SIDE_COLOR[u.side], **xy(u.pos),
                                     "heading": round(heading), "info": "\n".join(lines), **self._struck(u.id)})
            elif b is not None:
                # Struck lately, out of contact: as the side last saw it.
                word = ROLE_WORD.get(u.role, "forces")
                n = int(b.seen.get("vehicles", 0))
                lines = [f"Enemy {word}", f"{about(n)} vehicles" if n else "Believed destroyed"] + self.bda_lines(u.id)
                self.objects.append({"kind": "icon", "sym": sym, "color": SIDE_COLOR[u.side] if n else GREY,
                                     **xy(u.pos), "heading": round(heading), "info": "\n".join(lines),
                                     **self._struck(u.id)})
        return seen

    def _struck(self, target_id: str) -> dict[str, Any]:
        """A "?" label on a target struck with the result unknown."""
        b = self.belief(target_id)
        return {"label": "?"} if b is not None and b.unknown else {}

    def _battles(self) -> None:
        for b in self.st.battles.values():
            if b.at not in self.th.objectives:
                continue
            o = self.th.objectives[b.at]
            ours = b.attacker is self.side
            info = (f"Battle of {o.name}, hour {b.hours}\n{self.name(b.attacker)} attacking"
                    f"\n{'We are attacking' if ours else 'We are defending' if self.st.objectives[b.at].owner is self.side else ''}").rstrip()
            self.objects.append({"kind": "icon", "sym": "target", "color": YELLOW, **xy(o.pos), "info": info})
            self.objects.append({"kind": "text", "x": round(o.pos.x + 2.5 * NM), "y": round(o.pos.y + 2 * NM),
                                 "text": f"Battle of {o.name}", "color": YELLOW, "size": 13, "info": info})

    def _flights(self) -> None:
        """Our flights in the air, the enemy's in radar cover, and our flights' plans (drawn while one
        is selected: its route in white with times, its package's other flights in yellow, its target
        and the air defence along the way)."""
        st = self.st
        radars = [self.opos(oid) for oid in self.held(self.side)
                  if self.th.objectives[oid].type is ObjectiveType.AIRBASE]
        awacs = []
        for f in st.flights.values():
            sq = st.squadrons.get(f.squadron_id)
            if sq and sq.side is self.side and f.state in AIRBORNE and f.mission == "AWACS" and f.pos:
                awacs.append(f.pos)
        live = [f for f in sorted(st.flights.values(), key=lambda f: f.takeoff_time)
                if f.squadron_id in st.squadrons and f.state not in DONE and f.aircraft > 0]
        ours = [f for f in live if st.squadrons[f.squadron_id].side is self.side]
        coming = [] if self.ended else \
            [f for f in ours if f.player_preferred and f.takeoff_time <= st.clock + PANEL_AHEAD_S]
        # The flights one can select: all of the packages with players' flights to come, and ours in the air.
        going = {f.package_id for f in coming}
        selectable = {f.id for f in ours if f.package_id in going or f in coming or (f.state in AIRBORNE and f.pos is not None)}
        infos: dict[str, str] = {}
        for f in ours:
            sq = st.squadrons[f.squadron_id]
            pkg = st.packages.get(f.package_id)
            own = self.own_target(f, pkg)
            target, tpos = (own[1], own[0]) if own else (self.target_name(st.target_id(f)), None)
            plan = self._plan(f)
            gid = f"f:{f.id}"
            mates = [m for m in (pkg.flight_ids if pkg else []) if m != f.id and m in selectable]
            if f.id in selectable:
                pts = [p for p, _, _ in plan] + ([f.pos] if f.pos and f.state in AIRBORNE else []) + \
                    ([tpos] if tpos else [])
                threats = self._route_threats(gid, pts)
                infos[f.id] = self._flight_info(f, sq, target) + \
                    f"\nAir defence on the route: {threats or 'none known'}"
                if low := low_text(low_places(self.st, self.th, self.side, pts)):
                    infos[f.id] += f"\n{low}"
                if len(plan) >= 2:   # its route, white, with the time at each waypoint
                    self.objects.append({"kind": "line", "points": [xy(p) for p, _, _ in plan], "color": WHITE,
                                         "style": "solid2", "info": infos[f.id], "select": gid, "groups": [gid]})
                for i, (p, eta, w) in enumerate(plan[1:], 1):
                    word = WP_WORD.get(w.action or "", f"WP{i}")
                    if "push" in w.params:
                        word, eta = "PUSH", max(eta, float(w.params["push"]))
                    self.objects.append({"kind": "text", **xy(Pos(p.x + 0.8 * NM, p.y + 0.8 * NM)), "color": WHITE,
                                         "size": 12, "groups": [gid],
                                         "text": f"{word} {hhmm(eta + self.off)} +{_hmm(eta - f.takeoff_time)}"})
                if tpos is not None:
                    self.objects.append({"kind": "icon", "sym": "target", "color": WHITE, **xy(tpos),
                                         "label": f"{f.callsign} target", "groups": [gid],
                                         "info": f"{f.callsign}'s target: {target or 'here'}"})
            if mates and len(plan) >= 2:     # supporting the selected flight: yellow
                groups = [f"f:{m}" for m in mates]
                brief = self._flight_info(f, sq, target)
                self.objects.append({"kind": "line", "points": [xy(p) for p, _, _ in plan], "color": YELLOW,
                                     "style": "dash", "info": brief, "groups": groups})
                at = target_point(plan)
                if at:
                    self.objects.append({"kind": "text", **xy(Pos(at[0].x - 1.5 * NM, at[0].y + 0.8 * NM)),
                                         "color": YELLOW, "size": 12, "groups": list(groups),
                                         "text": f"{f.callsign} {f.mission} {hhmm(at[1] + self.off)}"})
        for f in live:
            if f.state not in AIRBORNE or f.pos is None:
                continue
            sq = st.squadrons[f.squadron_id]
            hdg = f.hdg if f.hdg is not None else 0.0
            if sq.side is self.side:
                self.objects.append({"kind": "icon", "sym": flight_sym(f, sq.aircraft_type),
                                     "color": YELLOW if f.player_preferred else SIDE_COLOR[self.side], **xy(f.pos),
                                     "heading": round(hdg), "label": f.callsign, "info": infos.get(f.id, ""),
                                     "select": f"f:{f.id}"})
            elif self.god:   # every enemy flight, as it is
                alt = f", {f.alt_m / FT:,.0f} ft" if f.alt_m is not None else ""
                target = self.target_name(st.target_id(f))
                self.objects.append({"kind": "icon", "sym": flight_sym(f, sq.aircraft_type),
                                     "color": SIDE_COLOR[sq.side], **xy(f.pos), "heading": round(hdg),
                                     "label": f.callsign,
                                     "info": f"{f.callsign} ({self.name(sq.side)}): {f.aircraft}x {sq.aircraft_type}"
                                             f"\n{f.mission}" + (f" at {target}" if target else "") +
                                             f"\n{f.state.name.lower().replace('_', ' ')}{alt}, heading {self.mag(hdg)}"})
            elif any(math.hypot(f.pos.x - r.x, f.pos.y - r.y) <= RADAR_M for r in radars) or \
                    any(math.hypot(f.pos.x - a.x, f.pos.y - a.y) <= AWACS_M for a in awacs):
                alt = f" at {round((f.alt_m or 0) / FT / 1000)},000 ft" if f.alt_m else ""
                self.objects.append({"kind": "icon", "sym": flight_sym(f, sq.aircraft_type),
                                     "color": SIDE_COLOR[sq.side], **xy(f.pos), "heading": round(hdg),
                                     "info": f"Enemy {flight_kind(f, sq.aircraft_type)}, {about(f.aircraft) if f.aircraft > 3 else f.aircraft}"
                                             f"\nHeading {self.mag(hdg)}{alt}"})

    def _support(self) -> None:
        """Our AWACS and tanker tracks manned now or soon: a dashed oval each, with its callsign and
        radio."""
        now = self.st.clock
        out = stations(self.st, self.side, now, now + SUPPORT_AHEAD_S)
        for s in out:
            info = (f"{s.flight.callsign}: {s.short}, {s.aircraft_type}\n{s.radio()}, {s.flight_level()}\n"
                    f"On station {hhmm(s.t0 + self.off)} to {hhmm(s.t1 + self.off)}")
            if s.mission == "AWACS":
                esc = s.escorts_between(now, s.t1)
                info += "\nEscort: " + (", ".join(f"{e.text()} {hhmm(e.t0 + self.off)}-{hhmm(e.t1 + self.off)}"
                                                   for e in esc) if esc else "none planned")
            oval = racetrack(s.a, s.b, TRACK_HALF_M)
            self.objects.append({"kind": "line", "points": [xy(p) for p in oval + oval[:1]],
                                 "color": SIDE_COLOR[self.side], "style": "dash", "info": info})
            self.objects.append({"kind": "text", **xy(Pos(s.center.x, s.center.y)), "color": SIDE_COLOR[self.side],
                                 "size": 12, "text": f"{s.flight.callsign} {s.radio()}"})

    def _plan(self, f: Flight) -> list[tuple[Pos, float, Waypoint | None]]:
        """The flight's plan: its airbase at take-off, then each waypoint with its time (its own time on
        target if it has one, else flown at the leg's speed; an orbit or attack holds it there)."""
        sq = self.st.squadrons[f.squadron_id]
        if sq.base_id not in self.th.objectives:
            return []
        here = self.opos(sq.base_id)
        t = f.takeoff_time
        out: list[tuple[Pos, float, Waypoint | None]] = [(here, t, None)]
        cruise = flight_cruise_ms(self.st, f)
        for w in f.waypoints:
            t += math.hypot(w.pos.x - here.x, w.pos.y - here.y) / (w.speed_ms or cruise)
            if w.tot is not None:
                t = w.tot
            out.append((w.pos, t, w))
            if w.action in TIMED_ACTIONS:
                t += float(w.params.get("duration_s", 0) or 0)
            t = max(t, float(w.params.get("push", 0.0)))   # holds for its package (campaign/push.py)
            here = w.pos
        return out

    def takeoff_text(self, f: Flight, sq) -> str:
        base = self.th.objectives.get(sq.base_id)
        return f"Takes off {hhmm(f.takeoff_time + self.off)} from {base.name if base is not None else sq.base_id}"

    @staticmethod
    def task_text(f: Flight, target: str) -> str:
        return f.mission + (f" at {target}" if target else "")

    def _flight_info(self, f: Flight, sq, target: str) -> str:
        lines = [f"{f.callsign}: {f.aircraft}x {sq.aircraft_type}", self.task_text(f, target)]
        tid = self.st.target_id(f)
        if tid:
            lines += [f"Target: {decap(x)}" for x in self.bda_lines(tid)]
        if part := self.goal_part(f):
            lines.append(part)
        if f.state is FlightState.PLANNED:
            lines.append(self.takeoff_text(f, sq))
        push = next((float(w.params["push"]) for w in f.waypoints[f.next_wp:] if "push" in w.params), None)
        if push is not None and f.state is not FlightState.EGRESS:
            lines.append(f"Meets its package at the RV, pushes at {hhmm(push + self.off)}")
        else:
            alt = f", {f.alt_m / FT:,.0f} ft" if f.alt_m is not None else ""
            hdg = f", heading {self.mag(f.hdg)}" if f.hdg is not None else ""
            lines.append(f"{f.state.name.lower().replace('_', ' ')}{alt}{hdg}")
        if f.player_preferred:
            taken = {seat: who for seat, who in f.player_seats.items() if who}
            lines.append(f"Player flight: {len(taken)} of {f.aircraft} seats taken"
                         + (", committed" if f.committed else ""))
            for seat in sorted(taken):
                who = taken[seat]
                lines.append(f"  {seat_name(f, seat)}: " + ("you" if who == self.me else self.pilots.get(who, "a player")))
            if f.committed:
                ai = [seat_name(f, s_) for s_ in range(1, f.aircraft + 1) if s_ not in f.slots]
                if ai:
                    lines.append(f"  AI: {', '.join(ai)}")
        return "\n".join(lines)

    def type_of(self, f: Flight) -> str:
        sq = self.st.squadrons.get(f.squadron_id)
        return sq.aircraft_type if sq else ""

    def can_fly(self, f: Flight) -> bool:
        """The viewer's DCS has the module for the flight's jets (or we don't know what it has)."""
        return self.flyable is None or self.type_of(f) in self.flyable

    def join_button(self, f: Flight) -> dict[str, Any] | None:
        """The join button for a flight: {label, key, ok}; None if players can't fly it."""
        if not f.player_preferred:
            return None
        gid = f"f:{f.id}"
        seat = seat_of(f, self.me) if self.me else None
        if seat is None and not self.can_fly(f):
            return {"label": f"{f.callsign}: needs the {module_for(self.type_of(f))} module", "key": "", "ok": False}
        if seat is not None:
            return {"label": f"Leave {f.callsign} (you're {f.callsign}-{seat})", "key": f"leave:{gid}", "ok": True}
        if f.state is not FlightState.PLANNED:
            return {"label": f"{f.callsign} has taken off", "key": "", "ok": False}
        free = len(free_seats(f))
        if free <= 0:
            why = grow_block(self.st, f, self.max_flight)
            if why:
                return {"label": why, "key": "", "ok": False}
            return {"label": f"Join {f.callsign} as {seat_name(f, f.aircraft + 1)} (adds a jet)", "key": f"join:{gid}",
                    "ok": True}
        return {"label": f"Join {f.callsign} ({free} of {f.aircraft} seats free)", "key": f"join:{gid}", "ok": True}

    def action_button(self, f: Flight) -> dict[str, Any] | None:
        """The second button, for a player seated in the selected flight: Commit (its lead, once
        everyone's in: builds the session mission) or, once committed, Fly (from FLY_OPEN_S before
        take-off: into the seat's jet). {label, key, ok}."""
        seat = seat_of(f, self.me) if f.player_preferred else None
        if seat is None:
            return None
        gid = f"f:{f.id}"
        me = seat_name(f, seat)
        if f.state not in CAN_GET_IN or not f.committed and f.state is not FlightState.PLANNED:
            return {"label": f"{f.callsign} has taken off", "key": "", "ok": False}
        if not f.committed:
            if f.state is not FlightState.PLANNED:
                return None
            if seat == 1:
                return {"label": f"Commit {f.callsign} (restarts the mission)", "key": f"commit:{gid}", "ok": True}
            return {"label": f"Waiting for {seat_name(f, 1)} to commit", "key": "", "ok": False}
        if not self.can_fly(f):
            return {"label": f"{me}: needs the {module_for(self.type_of(f))} module (leave it)", "key": "", "ok": False}
        if not f.slots:             # committed just now: its mission is being built, or about to load
            return {"label": "Waiting for the mission to restart", "key": "", "ok": False}
        if seat not in f.slots:
            return {"label": f"{me} has no jet in this mission", "key": "", "ok": False}
        opens = f.takeoff_time - FLY_OPEN_S - self.st.clock
        if opens > 0:
            return {"label": f"Fly {me} from {hhmm(f.takeoff_time - FLY_OPEN_S + self.off)}", "key": f"fly:{gid}", "ok": False}
        return {"label": f"Fly {me}" + (" (in the air, where DCS stopped)" if f.mid_air else ""), "key": f"fly:{gid}", "ok": True}

    def _status(self) -> list[str]:
        """The day and time, god view, and the weather; first of all how the war ended."""
        st = self.st
        # The campaign's day; the time of day as DCS has it.
        status = [f"Day {int(st.clock) // 86400 + 1}  {hhmm(st.clock + self.off)}" + ("   GOD VIEW" if self.god else "")]
        if self.ended:
            status.insert(0, self.ended[0].upper())
        if self.weather:
            status.append(self.weather[:1].upper() + self.weather[1:])
        if self.forecast:
            status.append(self.forecast)
        return status

    def _war(self, seen: int) -> list[str]:
        """Who holds what, the battles, the enemy in contact (``seen``: so many formations) and the air goal."""
        st = self.st
        war = list(self.ended[1:]) + ([""] if self.ended else []) + [f"{self.name(Side.BLUE)} {len(self.held(Side.BLUE))} objectives, "
               f"{self.name(Side.RED)} {len(self.held(Side.RED))}"]
        battles = sorted(st.battles.values(), key=lambda b: -b.hours)
        for b in battles[:4]:
            if b.at in self.th.objectives:
                war.append(f"{self.th.objectives[b.at].name}: {self.name(b.attacker)} attacking, {b.hours} h")
        if len(battles) > 4:
            war.append(f"and {len(battles) - 4} more battles")
        if not battles:
            war.append("No battles")
        if seen:
            war.append(f"{seen} enemy formations in contact")
        if goal := self.goal_line():
            war.append(goal)
        return war
