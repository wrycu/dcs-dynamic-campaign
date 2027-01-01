"""The briefing room (backlog item 41): a 3D room in DCS with the war on its screen.

The room is the VNAO Ready Room mod (README.md, Credits), changed on the player's PC by
tools/room_install.py so its screen draws a live map. There's one in every
mission the server builds: it's where players see the war, join flights and brief. A player takes its slot from the slot list or types ``-room``; their client
script (version ROOM_VERSION) writes what this module sends to the files the screen reads:

- ``static``: what's drawn as the room loads: land by holder, water, borders, roads, the front,
  airbases and towns. Sent when it changes; seen at the next visit.
- ``live``: units, flights, air defence, the player's flight's route, and the text on the whiteboard.
  Every ``LIVE_S`` while they're in the room, so it moves.

Both come from the side's picture of the war (picture.Picture): what the player's side believes. The view
(which part of the war) is chosen as a mission loads and stays for that mission, so both agree.

Screen coordinates: metres from the middle of the screen (SCREEN), all of it map. The text is on the
whiteboard left of it.

A player in the room isn't in the war: their unit is kept out of the telemetry and the events
(``strip``, ``is_ours``), so nothing spawns round the room and the war can still run fast.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import time
import textwrap
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .bridge import BridgeError
from .bubble import strength
from .combat import SAM_LAUNCHERS, radar_types
from .flight_spawn import ATTACK_RADIUS_M
from .geography import Geography, load_geography
from .kneeboard import runway_in_use, short_type, weather_lines
from .messages import Precedence
from .model import Flight, FlightState, GroundRole, ObjectiveType, Pos, Side, SpawnState
from .payloads import STATIONS as STATIONS_BY_TYPE
from .payloads import KIND_NAMES, allowed, can_change, dcs_payload, kind, options, picture, pylons_of, station_list, store_label, store_name
from .protocol import as_list
from .settings import saved_games
from .seats import FLY_OPEN_S, free_seats, grow_block, seat_name, seat_of
from .support import RECEIVER_KIND, racetrack, stations
from .theater import theater_dir
from .picture import DONE, MARGIN_M, NM, PANEL_AHEAD_S, SUPPORT_AHEAD_S, TRACK_HALF_M, TYPE_WORD, WP_WORD, YELLOW, Picture, about, few, hhmm, sam_name, t_minus, target_point, territory

if TYPE_CHECKING:
    from .server import Engine

log = logging.getLogger("campaign")

ROOM_VERSION = 57            # the client script that has the briefing room, its map in pieces (campaign/parts.py)
MAP_WAIT_S = 10.0            # for a player's PC to say it has the map, before they go in: it's only read as the room loads
LIVE_S, AWAY_S = 3.0, 30.0   # real seconds between updates for a player in the room (the war moves once per telemetry, every 3 s), and for the others,
                             # who could walk in from the slot list
ROOM_TYPE = "VNAO_Ready_Room"
GROUP = "Briefing room"
# Its seats (the first is slot "5", the others "5_2" ...), in the order they're given out: the front row from the middle, then the rows
# behind it. The room only exists while somebody's in the first. A dedicated server sits there itself (``front``), and the sixth, which
# looks out from the same chair (tools/room_install.py), is the players' first; else a player has to have the first, and nobody the sixth.
# The 25th is the podium, facing the chairs.
OTHERS = (7, 8, 5, 9, 4, 3, 2, 14, 15, 16, 13, 17, 12, 11, 10, 21, 20, 19, 18, 22, 23, 24, 25)
SEATS, SERVER_SEATS = (1, *OTHERS), (6, *OTHERS)
FRONT_S, FRONT_SPAWN_S = 1.5, 4.0     # the server in the first seat: from its slot to spawning, and until others can come in
FRONT_CRASH_S = 20.0                  # DCS gone this soon after: that crashed it
SEATED_TRIES, SEATED_S = 10, 0.2   # DCS's player list agrees within this that somebody's in their seat
PUT_BACK_S, PUT_BACKS = 30.0, 3   # put back in at most this often in this long: then DCS means it
PUT_OUT_S = 4.0              # out of it this soon after the first seat was left, or after sitting down: DCS did that
# Where the room stands: flat open ground, well behind the front (x, y, elevation in metres). Syria: the grass
# at King Abdullah II, 43 m from anything paved, 94 m from buildings, 312 m to the side of the runway's line.
SPOTS = {"syria": (-334540.0, 19935.0, 700.0)}
TICK_SLACK_S = 0.5   # ticks come every 3 s, a hair less at times: without this every other one was missed
INSIDE_M = -40               # its inside is drawn this far north of the unit (tools/room_install.py)

SCREEN = (1.8, 1.2)          # metres
ROWS = 150                   # strips the ground is painted in
VIEW_NM = (100, 240)         # the least and most the map shows from bottom to top
VIEW_DEFAULT_NM = 140
MAX_TOWNS = 15
DOT_GAP = 0.02               # between a route's dots, at least
ROUTE_DOTS = 100
OWN_DOTS = 60                # for the player's own flight while they look at another
MATE_DOTS, MATE_EACH = 120, 40   # for the package's other flights: together, and at most each
WATER_CELLS = 3              # less water than this across (km) is a speck
CHAR_W = 0.6                 # a letter's width, of its height (NARROW in the room's Lua)
CHARS, LINES = 62, 22        # what fits on the whiteboard, under its tabs
TABS = ("news", "packages", "details", "weather", "utility")   # the first is open to start with
SUBS = {"overview": "OVERVIEW", "yours": "YOUR FLIGHT", "loadout": "LOADOUT"}   # the details tab's own, on the second line

GROUND = {"tank", "ifv", "apc", "artillery", "truck", "hq"}
AIR = {"fighter", "attack", "helo", "awacs", "tanker"}
# Symbols the screen has, by kind (campaign_room_page.lua has the same): more than these aren't drawn.
POOL = {"ground_blue": 50, "ground_red": 50, "sam_blue": 16, "sam_red": 30, "air_blue": 30, "air_red": 20,
        "air_player": 10, "battle": 10, "route": ROUTE_DOTS,
        "mate": MATE_DOTS, "target": 1, "own": OWN_DOTS, "bridge": 10, "nose_blue": 80, "nose_red": 40}
PICK_NONE = "none"
NOSE = (0.015, 0.021)        # dots ahead of an aircraft, the way it's heading
LABELS = 60
DETAIL_MORE = 1.5            # this much wider a view than the picture's detail_scale still has room for every ring
RINGS = 60                   # air defence sites whose reach can be shown
SCALE_NM = (1, 2, 5, 10, 20, 25, 50, 100)
SCALE_MAX = 0.35             # the scale bar's length at most
BODY = LINES - 3             # the lines a tab can fill; then two for the answer to a click, and one for Commit
STATION_STEP, STATIONS = 0.082, 15   # the loadout tab's row of stations (CAMPAIGN_ROOM_STATIONS in campaign_room_pool.lua)
JET_PICTURES = ("A-10C_2", "F-15ESE", "F-16C_50", "FA-18C_hornet")   # over it, for these (CAMPAIGN_ROOM_FRAMES there)
STATION_LINES = 6            # the lines they cover, under the pilot's name
MENU = 8                     # lines for what fits on a station
GREY, OWN = 2, 5             # a line's colour (campaign_room_board.lua): not to be flown; the player's flight, green
FORECAST_H, FORECASTS, RUNWAYS = 12, 5, 5   # on the weather tab
PACKAGES = 10                # with flights to join, on the whiteboard
ANSWER_S = 30                # how long a click's answer stays there
CLICKS = ("join", "leave", "commit", "fly")
# The map's zoom, for everyone in the room: the times it's enlarged. All are drawn as the room loads, as far as the first
# one shows, and moved about; ``wide``: how many screens that is.
ZOOMS = (0.5, 1.0, 2.0, 4.0)
ZOOM_START = 1
PAN = 1 / 3                  # of the screen, a click
# What can be clicked on the map: cells, numbered from the top left, row by row (campaign_room_clicks.lua). The last
# ones of the bottom row are its buttons (campaign_room_page.lua draws them in this order).
CELL = 0.06
COLS, CELL_ROWS = round(SCREEN[0] / CELL), round(SCREEN[1] / CELL)
MAP_BUTTONS = (("zoom:in", "Zoom in, for everyone"), ("zoom:out", "Zoom out, for everyone"), ("pan:left", "West"),
               ("pan:up", "North"), ("pan:down", "South"), ("pan:right", "East"))


class View:
    """Map positions to the screen. ``tall_m``: how much it shows from bottom to top. ``wide``: how many screens it goes on for."""

    def __init__(self, center: Pos, tall_m: float, wide: float = 1.0) -> None:
        self.c, self.tall, self.wide = center, tall_m, wide
        self.k = SCREEN[1] / tall_m
        self.key = f"{center.x:.0f},{center.y:.0f},{tall_m:.0f}"

    def __call__(self, x: float, y: float) -> tuple[float, float]:
        return (y - self.c.y) * self.k, (x - self.c.x) * self.k

    def inside(self, u: float, v: float, margin: float = 0.0) -> bool:
        return abs(u) <= SCREEN[0] / 2 * self.wide - margin and abs(v) <= SCREEN[1] / 2 * self.wide - margin

    @property
    def box(self) -> tuple[float, float, float, float]:
        u, v = SCREEN[0] / 2 * self.wide, SCREEN[1] / 2 * self.wide
        return -u, -v, u, v

    def at_zoom(self, level: int, center: Pos | None = None) -> "View":
        """This view enlarged, round ``center``, no further out than what's drawn (ZOOMS)."""
        f = ZOOMS[level]
        far = 1 / ZOOMS[0] - 1 / f
        du, dv = self(center.x, center.y) if center is not None else (0.0, 0.0)
        du = min(max(du, -far * SCREEN[0] / 2), far * SCREEN[0] / 2)
        dv = min(max(dv, -far * SCREEN[1] / 2), far * SCREEN[1] / 2)
        return View(Pos(self.c.x + dv / self.k, self.c.y + du / self.k), self.tall / f)


def choose_view(center: Pos | None, routes: list[list[Pos]]) -> View:
    """The committed flights' routes with the middle of the fighting; without flights, the fighting."""
    pts = [p for r in routes for p in r]
    if not pts:
        return View(center or Pos(0, 0), VIEW_DEFAULT_NM * NM)
    if center is not None:
        pts.append(center)
    x0, x1 = min(p.x for p in pts), max(p.x for p in pts)
    y0, y1 = min(p.y for p in pts), max(p.y for p in pts)
    tall = max(x1 - x0, (y1 - y0) * SCREEN[1] / SCREEN[0]) * 1.25
    return View(Pos((x0 + x1) / 2, (y0 + y1) / 2), min(max(tall, VIEW_NM[0] * NM), VIEW_NM[1] * NM))


def clip(a: tuple[float, float], b: tuple[float, float], box: tuple[float, float, float, float]) \
        -> tuple[float, float, float, float] | None:
    """The part of a segment in the box (Liang-Barsky), or None."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - box[0]), (dx, box[2] - a[0]), (-dy, a[1] - box[1]), (dy, box[3] - a[1])):
        if p == 0:
            if q < 0:
                return None
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return None
    return a[0] + t0 * dx, a[1] + t0 * dy, a[0] + t1 * dx, a[1] + t1 * dy


def _flat(items: list[tuple[float, ...]]) -> list[float]:
    return [round(n, 4) for it in items for n in it]


def _lines(view: View, lines: list[list[tuple[float, float]]], least: float = 0.004) -> list[list[float]]:
    """Polylines (map x, y) as far as the view goes, each flat; points closer than ``least`` are skipped."""
    out: list[list[float]] = []
    for ln in lines:
        pts = [view(x, y) for x, y in ln]
        last = pts[0] if pts else None
        run: list[float] = []
        for i, p in enumerate(pts[1:], 1):
            if i < len(pts) - 1 and math.hypot(p[0] - last[0], p[1] - last[1]) < least:
                continue
            seg = clip(last, p, view.box)
            if seg is not None and (seg[0], seg[1]) != (seg[2], seg[3]):
                a, b = _flat([seg[:2]]), _flat([seg[2:]])
                if run[-2:] != a:
                    run = list(a)
                    out.append(run)
                run += b
            last = p
    return out


def _slabs(view: View, polys: list[list[tuple[float, float]]]) -> list[float]:
    """Polygons (map x, y) as the trapezoids between their corners' heights: v0, left, right, v1, left, right, flat.
    Exact, so their edges are straight however far the map is enlarged; they may go on past the view's sides."""
    _, low, _, high = view.box
    out: list[tuple[float, ...]] = []
    for poly in polys:
        ring = [view(x, y) for x, y in poly]
        edges = [(a, b) if a[1] < b[1] else (b, a) for a, b in zip(ring, ring[1:] + ring[:1]) if a[1] != b[1]]
        levels = [low, *sorted(v for _, v in ring if low < v < high), high]
        at = lambda e, v: e[0][0] + (e[1][0] - e[0][0]) * (v - e[0][1]) / (e[1][1] - e[0][1])
        open_: dict[tuple[int, int], list[float]] = {}   # the edges either side -> from, to
        for v0, v1 in zip(levels, levels[1:]):
            if v1 - v0 < 1e-5:
                continue
            mid = (v0 + v1) / 2
            across = sorted((at(e, mid), i) for i, e in enumerate(edges) if e[0][1] <= mid < e[1][1])
            now = {}
            for (_, i), (_, j) in zip(across[::2], across[1::2]):
                s = open_.get((i, j))
                now[i, j] = [s[0] if s else v0, v1]
            out += [(*s, *k) for k, s in open_.items() if k not in now]
            open_ = now
        out += [(*s, *k) for k, s in open_.items()]
        out = [o if len(o) == 6 else (o[0], at(edges[o[2]], o[0]), at(edges[o[3]], o[0]),
                                      o[1], at(edges[o[2]], o[1]), at(edges[o[3]], o[1])) for o in out]
    return _flat(out)


def _stack(rects: list[tuple[float, ...]]) -> list[tuple[float, ...]]:
    """Strips one above the other with the same ends, as one."""
    open_: dict[tuple[float, float], list[float]] = {}
    out = []
    for a, v0, b, v1 in rects:
        key = (round(a, 4), round(b, 4))
        r = open_.get(key)
        if r is not None and abs(r[3] - v0) < 1e-6:
            r[3] = v1
            continue
        open_[key] = r = [a, v0, b, v1]
        out.append(r)
    return [tuple(r) for r in out]


def _water(view: View, g: Geography) -> list[float]:
    """The sea and lakes, from DCS's own grid."""
    w = g.water
    if w is None:
        return []
    u_min, v_min, u_max, _ = view.box
    h = SCREEN[1] / ROWS
    out: list[tuple[float, ...]] = []
    for row in range(round(ROWS * view.wide)):
        v = v_min + (row + 0.5) * h
        i = round((view.c.x + v / view.k - w.x0) / w.cell_m)
        if not 0 <= i < len(w.rows):
            continue
        k, wet = 0, False
        for run in w.rows[i]:
            if wet:
                a = max(view(0, w.y0 + (k - 0.5) * w.cell_m)[0], u_min)
                b = min(view(0, w.y0 + (k + run - 0.5) * w.cell_m)[0], u_max)
                if run >= WATER_CELLS and b - a > 1e-4:
                    out.append((a, v - h / 2, b, v + h / 2))
            k += run
            wet = not wet
    return _flat(_stack(out))


def ground(pic: Picture, view: View) -> Any:
    """Who holds the ground, as far as the screen shows: the picture's stops MARGIN_M past the last objective."""
    if not pic.terrain:
        return pic.terrain
    half_x, half_y = view.box[3] / view.k, view.box[2] / view.k
    sides = {s: [pic.th.objectives[oid].pos for oid, o in pic.st.objectives.items()
                 if o.owner is s and oid in pic.th.objectives] for s in (Side.BLUE, Side.RED)}
    pos = sides[Side.BLUE] + sides[Side.RED]
    if not pos:
        return pic.terrain
    beyond = max(min(p.x for p in pos) - (view.c.x - half_x), view.c.x + half_x - max(p.x for p in pos),
                 min(p.y for p in pos) - (view.c.y - half_y), view.c.y + half_y - max(p.y for p in pos))
    if beyond <= MARGIN_M:
        return pic.terrain
    return territory(sides[Side.BLUE], sides[Side.RED], margin=beyond)


def ring_slots(spec: dict[str, Any], view: View, slots: dict[tuple[Any, ...], int]) -> list[int]:
    """The reach of air defence, as the side knows it: long range sites always, the others on the player's
    route (their flight's group) or once zoomed in. The rings are drawn as the room loads and only switched on and off then, so each
    gets a number that lasts the mission (``slots``). Returns the numbers of ``spec``'s rings, each with its flights."""
    for o in spec["objects"]:
        if o["kind"] == "ring" and len(slots) < RINGS:
            slots.setdefault(_ring_key(o, view), len(slots) + 1)
    return sorted(slots.values())


def _ring_key(o: dict[str, Any], view: View) -> tuple[Any, ...]:
    u, v = view(o["x"], o["y"])
    r, g, b = o["color"][:3]
    return (round(u, 2), round(v, 2), round(o["r"] * view.k, 3), "ring_grey" if r == b else "ring_red" if r > b else "ring_blue",
            o["style"] != "solid2")


def scale_bar(view: View) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The longest round distance that fits, at the bottom left, and its label."""
    nm = max((n for n in SCALE_NM if n * NM * view.k <= SCALE_MAX), default=SCALE_NM[0])
    long, u, v = nm * NM * view.k, -SCREEN[0] / 2 + 0.04, -SCREEN[1] / 2 + 0.04
    rect = lambda *r: [round(x, 4) for x in r]
    return ([{"color": "back", "v": rect(u - 0.02, v - 0.02, u + long + 0.13, v + 0.02)},
             {"color": "front", "v": rect(u, v - 0.003, u + long, v + 0.003) + rect(u, v - 0.01, u + 0.003, v + 0.01) +
              rect(u + long - 0.003, v - 0.01, u + long, v + 0.01)}],
            {"t": f"{nm} nm", "u": round(u + long + 0.065, 4), "v": round(v, 4), "big": True})


def static_picture(pic: Picture, base: View, g: Geography | None, spec: dict[str, Any] | None = None,
                   slots: dict[tuple[Any, ...], int] | None = None) -> dict[str, Any]:
    """What's drawn as the room loads, in drawing order. The ground, lines, bases, marks and rings are in the
    ``base`` view's places (not enlarged) as far as the widest zoom shows; ``zooms`` has each one's own: how much
    it enlarges, its names and its scale bar."""
    def ring(poly: list[dict[str, float]]) -> list[tuple[float, float]]:
        return [(p["x"], p["y"]) for p in poly]
    view = View(base.c, base.tall, 1 / ZOOMS[0])
    terr = ground(pic, view)
    held = [{"color": "blue", "v": _slabs(view, [ring(p) for p in terr.blue])},
            {"color": "red", "v": _slabs(view, [ring(p) for p in terr.red])}] if terr else []
    fills, lines = [], []
    if g is not None:
        fills.append({"color": "water", "v": _water(view, g)})
        lines.append({"color": "border", "v": _lines(view, [r + r[:1] for c in g.countries for p in c.polygons
                                                             for r in p[:1]], 0.006)})
    lines.append({"color": "road", "v": _lines(view, [[(p.x, p.y) for p in ln.route] for ln in pic.th.links
                                                      if ln.kind == "road" and len(ln.route) > 1], 0.006)})
    if terr:
        lines.append({"color": "front", "v": _lines(view, [ring(p) for p in terr.front], 0.001)})
    bases: dict[Side, list[float]] = {Side.BLUE: [], Side.RED: [], Side.NEUTRAL: []}
    marks: dict[tuple[str, str], list[float]] = {}   # depots; factories and power plants
    for o in spec["objects"] if spec else ():
        if o["kind"] == "icon" and o["sym"] in ("depot", "building"):
            u, v = view(o["x"], o["y"])
            if view.inside(u, v):
                r, _, b = o["color"][:3]
                marks.setdefault((o["sym"], "base_red" if r > b else "base_blue"), []).extend((round(u, 4), round(v, 4)))
    rings = [{"i": i, "u": k[0], "v": k[1], "r": k[2], "color": k[3], "dash": k[4]} for k, i in (slots or {}).items()]
    airbases = [(pic.th.objectives[oid], os_.owner) for oid, os_ in pic.st.objectives.items()
                if oid in pic.th.objectives and pic.th.objectives[oid].type is ObjectiveType.AIRBASE]
    for o, owner in airbases:
        u, v = view(o.pos.x, o.pos.y)
        if view.inside(u, v, 0.02):
            bases[owner] += [round(u, 4), round(v, 4)]
    towns = sorted((o for o in pic.th.objectives.values() if o.type is ObjectiveType.CITY), key=lambda o: -o.priority)
    zooms = []
    for f in ZOOMS:
        top, bar = scale_bar(View(base.c, base.tall / f))
        zooms.append({"f": f, "top": top, "bar": bar,
                      "names": _names(View(base.c, base.tall / f, f / ZOOMS[0]), [o for o, _ in airbases], towns)})
    return {"view": base.key, "ground": [f for f in held if f["v"]], "fills": [f for f in fills if f["v"]],
            "lines": [ln for ln in lines if ln["v"]],
            "bases": [{"color": c, "v": bases[s]} for s, c in
                      ((Side.BLUE, "base_blue"), (Side.RED, "base_red"), (Side.NEUTRAL, "base_none")) if bases[s]],
            "rings": rings, "marks": [{"shape": s, "color": c, "v": v} for (s, c), v in marks.items()], "zooms": zooms}


def _names(view: View, airbases: list[Any], towns: list[Any]) -> list[dict[str, Any]]:
    """The names on the map at one zoom, clear of each other: every airbase's that fits, then the biggest towns'."""
    out: list[dict[str, Any]] = []

    def label(name: str, u: float, v: float, big: bool) -> bool:
        half = name_half(name, big)
        if not (view.inside(u - half, v) and view.inside(u + half, v)) or any(
                abs(u - q["u"]) < half + name_half(q["t"], q.get("big")) and abs(v - q["v"]) < 0.024 for q in out):
            return False
        out.append({"t": name, "u": round(u, 4), "v": round(v, 4), **({"big": True} if big else {})})
        return True
    for o in airbases:
        u, v = view(o.pos.x, o.pos.y)
        _ = label(o.name, u, v - 0.026, True) or label(o.name, u, v + 0.026, True)
    most = len(out) + MAX_TOWNS * min(view.wide, 4)
    for o in towns:
        if len(out) < most:
            label(o.name, *view(o.pos.x, o.pos.y), False)
    return out


def name_half(name: str, big: Any) -> float:
    return len(name) * (0.022 if big else 0.018) * CHAR_W / 2


def _kind(o: dict[str, Any]) -> str | None:
    """The screen's kind of symbol for an icon (its colour tells the side), or None."""
    r, _, b = o["color"][:3]
    if r == b:   # grey: believed out of action
        return None
    red, sym = r > b, o["sym"]
    if sym in GROUND:
        return "ground_red" if red else "ground_blue"
    if sym.startswith("sam"):
        return "sam_red" if red else "sam_blue"
    if sym in AIR:
        if o["color"][1] > 0.8:   # yellow: a players' flight
            return "air_player"
        return "air_red" if red else "air_blue"
    if sym == "target" and "groups" not in o:   # a side's colour: a bridge that's down
        return "battle" if o["color"] == YELLOW else "bridge"
    return None


def dots(route: list[tuple[float, float]], n: int, box: tuple[float, float, float, float] | None = None) \
        -> list[tuple[float, float]]:
    """At most n points evenly along a line, or along what's in the box of it: DOT_GAP apart if n is enough for that."""
    legs = [s for a, b in zip(route, route[1:]) if (s := clip(a, b, box) if box else (*a, *b)) is not None]
    size = [math.hypot(c - a, d - b) for a, b, c, d in legs]
    total = sum(size)
    if total <= 0 or n < 2:
        return route[:1] if not box else []
    n = min(n, max(2, round(total / DOT_GAP) + 1)) if box else n
    out, i, gone = [], 0, 0.0
    for k in range(n):
        d = total * k / (n - 1)
        while i < len(legs) - 1 and gone + size[i] < d:
            gone += size[i]
            i += 1
        t = min(1.0, (d - gone) / size[i]) if size[i] else 0.0
        a, b, c, e = legs[i]
        out.append((a + (c - a) * t, b + (e - b) * t))
    return out


def package_mates(pic: Picture, mine: Any) -> list[Any]:
    """The other flights of the player's package, those still flying or to come."""
    pkg = pic.st.packages.get(mine.package_id) if mine is not None else None
    flights = [pic.st.flights.get(i) for i in (pkg.flight_ids if pkg else []) if i != mine.id]
    return [f for f in flights if f is not None and f.state not in DONE and f.aircraft > 0 and f.squadron_id in pic.st.squadrons]


def cells(u: float, v: float, r: float = 0.0) -> set[int]:
    """The numbers of the map's cells within r of a place on the screen."""
    out = set()
    for du in (-r, 0, r):
        for dv in (-r, 0, r):
            c, row = math.floor((u + du + SCREEN[0] / 2) / CELL), math.floor((SCREEN[1] / 2 - v - dv) / CELL)
            if 0 <= c < COLS and 0 <= row < CELL_ROWS:
                out.add(row * COLS + c + 1)
    return out


def live_picture(pic: Picture, spec: dict[str, Any], base: View, answer: str = "",
                 slots: dict[tuple[Any, ...], int] | None = None, names: list[list[dict[str, Any]]] | None = None,
                 zoom: int = ZOOM_START, center: Pos | None = None, picked: str | None = None,
                 board: "Board | None" = None) -> dict[str, Any]:
    """What moves: ``symbols`` (kind -> u, v, flat), ``labels`` and the ``text`` for the whiteboard with its ``buttons``, from
    the picture's ``spec`` (Picture.build), and what can be clicked on the map (``cells``). ``rings``: the ones
    to show, of ``slots`` (ring_slots). Labels keep clear of each other and of the ``names`` already on the map (each
    zoom's). ``zoom`` and ``center``: what it shows of what's drawn of the ``base`` view; ``pan`` moves that.
    ``board``: what the player has on the whiteboard, ``picked`` the flight they've clicked. That one's route is the
    main one (white, with its times), or their own flight's; the rest of its package is yellow. With a package open on the
    packages tab, all its flights are yellow. Their own is green while it's neither."""
    board = board or Board()
    view = base.at_zoom(zoom, center)
    f0 = ZOOMS[zoom]
    pan = [round(-x * f0, 4) for x in base(view.c.x, view.c.y)]
    symbols: dict[str, list[float]] = {k: [] for k in POOL}
    labels: list[dict[str, Any]] = []

    def put(kind: str, u: float, v: float) -> bool:
        if not view.inside(u, v, 0.01) or len(symbols[kind]) >= 2 * POOL[kind]:
            return False
        symbols[kind] += [round(u, 4), round(v, 4)]
        return True

    half = lambda text: len(text) * 0.02 * CHAR_W / 2
    there = [(q["u"] + pan[0], q["v"] + pan[1], name_half(q["t"], q.get("big"))) for q in (names[zoom] if names else ())]
    there = [q for q in there if view.inside(q[0], q[1], -0.2)]

    def label(text: str, u: float, v: float, must: bool = False) -> None:
        """At u, v, or some lines above or below if something's written there; left out if there's no room, unless it must."""
        if not view.inside(u, v, 0.03):
            return
        free = next((y for y in (v + 0.024 * i for i in ((0, 1, 2, 3, -2, -3, -4, -5) + ((4, 5, 6, -6, -7, -8) if must else ()))) if view.inside(u, y, 0.015) and not any(
            abs(u - a) < half(text) + h and abs(y - b) < 0.0235 for a, b, h in there)), None)
        if len(labels) < LABELS and (free is not None or must):
            y = v if free is None else free
            there.append((u, y, half(text)))
            labels.append({"t": text, "u": round(u, 4), "v": round(y, 4)})

    def route(plan: list[Any], kind: str, n: int) -> None:
        for u, v in dots([view(p.x, p.y) for p, _, _ in plan], n, view.box) if len(plan) > 1 else []:
            put(kind, u, v)

    def times(plan: list[Any]) -> None:
        for i, (p, eta, w) in enumerate(plan[1:], 1):
            u, v = view(p.x, p.y)
            word = WP_WORD.get(w.action or '', f'WP{i}')
            if "push" in w.params:
                word, eta = "PUSH", max(eta, float(w.params["push"]))
            label(f"{word} {hhmm(eta + pic.off)}", u, v + 0.025,
                  must=w.action not in (None, "LAND"))

    mine = next((f for f in pic.st.flights.values() if pic.me and seat_of(f, pic.me) is not None), None)
    pick = live_flight(pic, picked)
    group = [f for i in (pic.st.packages[board.open].flight_ids if board.open in pic.st.packages else ())
             if (f := live_flight(pic, i)) is not None]
    if board.tab != "packages" and (pick is not None or board.tab == "details"):
        group = []
    main = None if group else details_flight(pic, board, pick, mine) or pick or mine
    if main is not None:
        now = pic.st.clock
        tracks = [s for s in stations(pic.st, pic.side, now, now + SUPPORT_AHEAD_S) if s.flight.id == main.id]
        plan = pic._plan(main)
        route(plan, "route", ROUTE_DOTS // 2 if tracks else ROUTE_DOTS)
        for s in tracks[:1]:   # a tanker's or an AWACS's
            oval = racetrack(s.a, s.b, TRACK_HALF_M)
            for u, v in dots([view(p.x, p.y) for p in oval + oval[:1]], ROUTE_DOTS // 2, view.box):
                put("route", u, v)
            label(f"{main.callsign} {s.radio()}", *view(s.center.x, s.center.y), must=True)
        if not tracks:
            times(plan)
    of = main or (group[0] if group else None)
    own = pic.own_target(of, pic.st.packages.get(of.package_id)) if of is not None else None
    if own is not None:
        put("target", *view(own[0].x, own[0].y))
    others = group or package_mates(pic, main)
    if mine is not None and mine is not main and mine not in others:
        route(pic._plan(mine), "own", OWN_DOTS)
    for f in others:   # yellow
        plan = pic._plan(f)
        route(plan, "mate", min(MATE_EACH, MATE_DOTS // len(others)))
        at = target_point(plan)
        if at is not None:
            u, v = view(at[0].x, at[0].y)
            label(f"{f.callsign} {f.mission} {hhmm(at[1] + pic.off)}", u, v + 0.03, must=True)
    chosen = {f"f:{f.id}" for f in (group or [main]) if f is not None}
    close = SCREEN[0] / view.k <= spec["detail_scale"] * DETAIL_MORE   # near enough for every known site's reach
    shown = lambda o: bool(chosen & set(o["groups"])) if o.get("groups") is not None else close or not o.get("detail")
    # Our aircraft and long range sites by name, and battles: before the rest, for the room on the map.
    rings: list[int] = []
    for o in spec["objects"]:
        if o["kind"] == "ring" and (shown(o) or (close and o.get("detail"))) and (i := (slots or {}).get(_ring_key(o, base))):
            rings.append(i)
        elif o["kind"] == "text" and "groups" not in o and o["color"] == YELLOW:   # not the tracks' names
            label(o["text"], *view(o["x"], o["y"]))
    here: dict[int, list[str]] = {}   # cell -> the flights to click there
    for o in spec["objects"]:
        if o["kind"] != "icon":
            continue
        kind = _kind(o)
        if kind is None or (o.get("groups") is not None and not o.get("detail") and not shown(o)):
            continue
        u, v = view(o["x"], o["y"])
        if not put(kind, u, v):
            continue
        if kind.startswith("air") and o.get("heading") is not None:
            a = math.radians(o["heading"])
            for d in NOSE:
                put("nose_red" if kind == "air_red" else "nose_blue", u + d * math.sin(a), v + d * math.cos(a))
        if o.get("label") and (kind in ("air_blue", "air_player", "air_red", "bridge") or (kind == "sam_red" and "detail" not in o)):
            label(str(o["label"]), u, v + 0.03)
        if str(o.get("select") or "").startswith("f:"):
            for n in cells(u, v, 0.012):
                here.setdefault(n, []).append(o["select"].removeprefix("f:"))
    text, buttons = briefing(pic, spec, mine, answer, board, pick)
    first = COLS * CELL_ROWS - len(MAP_BUTTONS) + 1
    clicks = [{"at": first + i, "k": k, "h": h} for i, (k, h) in enumerate(MAP_BUTTONS)]
    for n, ids in sorted(here.items()):
        if n < first:   # several there: one after the other, then none
            nxt = ids[ids.index(picked) + 1:][:1] if picked in ids else ids[:1]
            name = pic.st.flights[nxt[0] if nxt else picked].callsign
            clicks.append({"at": n, "k": f"pick:{nxt[0]}" if nxt else f"pick:{PICK_NONE}",
                           "h": f"{name}: {'show' if nxt else 'hide'} its details"})
    return {"view": view.key, "zoom": zoom + 1, "pan": pan, "symbols": {k: v for k, v in symbols.items() if v},
            "labels": labels, "rings": rings, "cells": clicks, "text": text, "buttons": buttons,
            "tab": TABS.index(board.tab) + 1, "tabs": board_tabs(board.tab, board.unread),
            **({"sub": list(SUBS).index(board.sub) + 1, "subs": board_subs(board.sub)} if board.tab == "details" else {}),
            **({"stations": station_row(pic, seen, board.menu),
                **({"frame": pic.type_of(seen)} if pic.type_of(seen) in JET_PICTURES else {})} if board.tab == "details" and board.sub == "loadout"
               and (seen := details_flight(pic, board, pick, mine)) is not None else {})}


def live_flight(pic: Picture, fid: str | None) -> Any:
    """One of our flights that's still flying or to come, or None."""
    f = pic.st.flights.get(fid) if fid else None
    if f is None or f.state in DONE or f.aircraft <= 0 or f.squadron_id not in pic.st.squadrons \
            or pic.st.squadrons[f.squadron_id].side is not pic.side:
        return None
    return f


def wrap(text: str, indent: str = "") -> list[str]:
    """Lines of at most CHARS, never one with only a number on it ("Syria 140"): that's unclear, and DCS
    crashes on it (campaign_room_device.lua guards against that too)."""
    words: list[str] = []
    for w in text.split(" "):
        if words and w[:1].isdigit() and len(words[-1]) + len(w) < CHARS - 4 and "\xa0" not in words[-1]:
            words[-1] += "\xa0" + w
        else:
            words.append(w)
    lines = textwrap.wrap(" ".join(words), CHARS, initial_indent=indent, subsequent_indent=indent + "  ")
    return [ln.replace("\xa0", " ") for ln in lines] or [""]


@dataclass
class Board:
    """What a player has on the whiteboard: the tab, the package that's open, how much news they haven't seen, and
    the weather tab's text."""
    tab: str = "packages"
    open: str = ""
    unread: int = 0
    weather: list[str] = field(default_factory=list)
    sub: str = "overview"        # on the details tab
    menu: tuple[str, str, int] | None = None   # on its loadout tab: the station whose stores are listed, their kind, the page
    speeds: list[int] = field(default_factory=lambda: [1])   # the utility tab: what the war can run at, what it does, and
    speed: int = 1                                           # why it can't go faster now
    held: str = ""
    god_toggle: bool = False     # the player may switch god view
    to_file: int = 0             # debriefs they have waiting


def objective(pic: Picture, pkg: Any) -> str:
    """What a package is for, from its first flight's mission: "Strike An Nasiriyah airbase"."""
    f = next((pic.st.flights[i] for i in pkg.flight_ids if i in pic.st.flights), None)
    if f is None:
        return "Package"
    own = pic.own_target(f, pkg)
    what = (own[1] if own else "") or pic.target_name(pkg.target_id)
    o = pic.th.objectives.get(pkg.target_id)
    if o is not None and o.type is ObjectiveType.AIRBASE and "air" not in what.lower():
        what += " airbase"
    if pkg.target_id in pic.st.ground_units and own and " near " not in what and pic.near(own[0]):
        what += f" near {pic.near(own[0])}"      # "enemy armour" alone could be anywhere
    if f.mission == "CAP":
        return {"front": "Combat air patrol over the front", "support_cover": "Cover the tankers and AWACS"}.get(
            pkg.target_id, f"Combat air patrol at {what}" if what else "Combat air patrol")
    if f.mission == "ESCORT":
        who = pic.st.flights.get(pkg.target_id.removeprefix("escort_"))
        return f"Escort {who.callsign}" if who is not None else "Escort"
    verb = {"STRIKE": "Strike", "BAI": "Attack", "CAS": "Close air support at", "SEAD": "Suppress", "DEAD": "Destroy",
            "RECON": "Recon of"}.get(f.mission)
    more = {t for i in pkg.flight_ids if (x := pic.st.flights.get(i)) is not None and x.mission == f.mission
            and (t := pic.st.target_id(x)) != pkg.target_id}
    return (f"{verb} {what}" if verb and what else f.mission) + (f" and {len(more)} more" if more else "")


def packages(pic: Picture) -> list[tuple[Any, list[Any]]]:
    """Our packages with flights players can still join, the next to take off first, each with all its flights that are
    still flying or to come."""
    st, out = pic.st, []
    if pic.ended:
        return []
    for pkg in st.packages.values():
        flights = [f for i in pkg.flight_ids if (f := live_flight(pic, i)) is not None]
        first = min((f.takeoff_time for f in flights if f.player_preferred and f.state is FlightState.PLANNED), default=None)
        if first is not None and first <= st.clock + PANEL_AHEAD_S:
            out.append((first, pkg.id, pkg, flights))
    return [(pkg, flights) for _, _, pkg, flights in sorted(out, key=lambda x: x[:2])]


def seats_text(pic: Picture, f: Any) -> str:
    """After a flight in the list: "  2 of 2 free" (seats). Nothing once it's gone: nobody can take them."""
    if not f.player_preferred:
        return "  AI"
    if f.state is not FlightState.PLANNED:
        return ""
    free = len(free_seats(f))
    if free:
        return f"  {free} of {f.aircraft} free"
    return "  full" if grow_block(pic.st, f, pic.max_flight) else "  can add a jet"


def details_flight(pic: Picture, board: Board, pick: Any, mine: Any) -> Any:
    """The flight the details tab is about: the one they've clicked; else of the package that's open, their own or its
    first; else their own. None: nothing's been selected, or it's another tab."""
    if board.tab != "details":
        return None
    if board.sub == "yours" or pick is not None:
        return mine if board.sub == "yours" else pick
    pkg = pic.st.packages.get(board.open)
    flights = [f for i in (pkg.flight_ids if pkg is not None else ()) if (f := live_flight(pic, i)) is not None]
    return mine if mine in flights else flights[0] if flights else mine


def board_tabs(tab: str, unread: int) -> list[dict[str, str]]:
    """The whiteboard's tabs: ``t`` their words, and what clicking one asks for (``k``, not for the one that's open)."""
    return [{"t": name.upper() + (f" ({unread})" if name == "news" and unread and name != tab else ""),
             **({"k": f"tab:{name}", "h": f"Show the {name}"} if name != tab else {})} for name in TABS]


def board_subs(sub: str) -> list[dict[str, str]]:
    """The details tab's own tabs, as board_tabs."""
    return [{"t": words, **({"k": f"sub:{name}", "h": f"Show {words.lower()}"} if name != sub else {})}
            for name, words in SUBS.items()]


def briefing(pic: Picture, spec: dict[str, Any], mine: Any, answer: str = "", board: Board | None = None,
             pick: Any = None) \
        -> tuple[list[str], list[dict[str, Any]]]:
    """The text on the whiteboard: the time (over the tabs), then the tab's: the packages with
    flights they can join, one of them open; the flight they've clicked (``pick``), else their own; the weather; or the war
    and its news, the latest first. At the bottom the answer to the last click, and Commit or Fly. And its lines that can be clicked: ``at`` (from 1; not "n", docs/protocol.md ``client_rpc``), ``k`` (what the click asks for),
    ``h`` (hint), ``c`` 2 if it's grey (a flight they can't fly: the AI's, or one they don't have the module for) and not yellow;
    5 if it's green (the flight they're in); without a ``k`` it's only coloured. 3 and 4: the last line in the middle, yellow and white."""
    board = board or Board()
    out: list[str] = []
    buttons: list[dict[str, Any]] = []

    def add(text: str, indent: str = "", button: dict[str, Any] | None = None, color: int = 0) -> None:
        if button and button["ok"] and button["key"]:
            buttons.append({"at": len(out) + 1, "k": button["key"], "h": button["label"], "c": color or 1})
        elif color:
            buttons.append({"at": len(out) + 1, "c": color})   # only its colour
        out.extend(wrap(text, indent))

    now = hhmm(pic.st.clock + pic.off)
    status = spec["status"][:len(spec["status"]) - bool(pic.weather) - bool(pic.forecast)]   # the weather has its own tab
    clock = next(s for s in status if s.startswith("Day "))
    # The first line is over the tabs: the clock, to the second, which shows that the screen's alive.
    out.append(clock.replace(now, f"{now}:{int(pic.st.clock + pic.off) % 60:02d}", 1)
               + (f"   WAR {board.speed}x" if board.speed > 1 else ""))
    if board.tab == "details":
        out.append("")          # its own tabs are there
    for s in status:
        if s is not clock:      # the war's over
            add(s)
    viewed = details_flight(pic, board, pick, mine)
    if board.tab == "weather":
        for ln in board.weather or ["Not known yet"]:
            add(ln.strip(), " " if ln.startswith(" ") else "")
    elif board.tab == "utility":
        _utility(pic, board, add)
    elif board.tab == "news":
        add("THE WAR")
        for ln in spec["war"]:
            add(ln, " ")
        out += ["", "LATEST"]
        for ln in pic.news[::-1]:
            lines = wrap(ln, " ")
            if len(out) + len(lines) > BODY:   # whole ones only
                break
            out += lines
        if not pic.news:
            add("Nothing yet", " ")
    elif board.tab == "details":
        if viewed is None:
            add(("You're not in a flight. " if board.sub == "yours" else "") + "Select a package on the PACKAGES tab")
        else:
            if board.sub == "loadout":
                _loadout(pic, viewed, add, board.menu)
            else:
                (_own_flight if board.sub == "yours" else _overview)(pic, viewed, add)
    else:
        pkgs = packages(pic)
        if not pkgs:
            add(spec["flights_none"][:1].upper() + spec["flights_none"][1:])
        for pkg, flights in pkgs[:PACKAGES]:
            is_open = pkg.id == board.open
            players = [f for f in flights if f.player_preferred]
            first = min(f.takeoff_time for f in players if f.state is FlightState.PLANNED)
            line = f"{'-' if is_open else '+'} {objective(pic, pkg)}  {t_minus(first - pic.st.clock)}"
            count = f"  {len(flights)} flight{'s' if len(flights) > 1 else ''}"
            add(line + (count if len(line) + len(count) < CHARS else ""), "",
                {"ok": True, "key": "pkg:none" if is_open else f"pkg:{pkg.id}",
                 "label": "Hide its flights" if is_open else "Show its flights"}, 0 if any(pic.can_fly(f) for f in players) else GREY)
            for f in flights if is_open else ():
                what = f"{f.callsign}  {f.mission}  {f.aircraft}x {jet_name(pic.type_of(f))}  "
                what += "waiting in the air" if f.mid_air else t_minus(f.takeoff_time - pic.st.clock) if f.state is FlightState.PLANNED \
                    else f.state.name.lower().replace("_", " ")
                what += seats_text(pic, f)
                add(what, "  ",
                    {"ok": True, "key": f"pick:{f.id}", "label": f"{f.callsign}: details"},
                    OWN if f is mine else 0 if f.player_preferred and pic.can_fly(f) else GREY)
        if len(pkgs) > PACKAGES:
            add(f"+{len(pkgs) - PACKAGES} more in the next {PANEL_AHEAD_S // 3600} h")
    if len(out) > BODY:
        out = out[:BODY - 1] + ["..."]
        buttons = [b for b in buttons if b["at"] < BODY]
    said = wrap(answer)[:2] if answer else []       # always there, so what's over it doesn't move under the pointer
    act = pic.action_button(mine) if viewed is not None and viewed is mine else None
    if said and mine is not None and mine.committed and not mine.slots:
        act = None          # its mission's on the way, which is what's said
    if said or act is not None:
        out += [""] * (BODY - len(out)) + said + [""] * (2 - len(said))
    if act is not None:     # Commit or Fly, or why not yet: in the middle of the last line
        label = act["label"]
        if mine.state is FlightState.PLANNED:    # with the time to take-off
            left = "  " + t_minus(mine.takeoff_time - pic.st.clock) if not mine.mid_air else f"  by {hhmm(mine.resume.by + pic.off)}"
            label += left if len(label) + len(left) <= CHARS else ""
        out.append(label)
        buttons.append({"at": LINES, "k": act["key"], "h": act["label"], "c": 3} if act["ok"] and act["key"]
                       else {"at": LINES, "c": 4})
    return out, buttons


def _utility(pic: Picture, board: Board, add: Any) -> None:
    """How fast the war runs, for everyone, the player's own god view, and the windows with the campaign's records."""
    add("WAR SPEED (for everyone)")
    if len(board.speeds) == 1:
        add("Fast time is off on this server", " ")
    for n in board.speeds if len(board.speeds) > 1 else ():
        words = f"{n}x" + (" (real time)" if n == 1 else "")
        if n == board.speed:
            add(f"  {words}, now", "", None, OWN)
        elif n > 1 and board.held:
            add(f"  {words}", "", None, GREY)
        else:
            add(f"> {words}", "", {"ok": True, "key": f"speed:{n}", "label": f"Run the war at {words}, for everyone"})
    if board.held and len(board.speeds) > 1:
        add(f"Real time for now: {board.held}", " ")
    elif len(board.speeds) > 1:
        add("With a seat in a flight, it's back to real time by itself when Fly opens (20 min before take-off)", " ")
    add("")
    add("GOD VIEW (only for you)")
    add(("On: the map shows the truth" if pic.god else "Off: the map shows what we believe"), " ")
    if board.god_toggle:
        words = "Turn it off" if pic.god else "Turn it on"
        add(f"> {words}", "", {"ok": True, "key": "god:switch", "label": words})
    else:
        add("It can't be switched on this server", " ")
    add("")
    add("CAMPAIGN LOG (each opens a window)")
    for key, words in (("history", "History, day by day"), ("pilots", "Pilot records"), ("reports", "Debriefs filed")):
        add(f"> {words}", "", {"ok": True, "key": f"log:{key}", "label": f"Open: {words.lower()}"})
    if board.to_file:
        words = "File your debrief" + (f" ({board.to_file} waiting)" if board.to_file > 1 else "")
        add(f"> {words}", "", {"ok": True, "key": "log:debrief", "label": words})
    else:
        add("  No debrief to file", "", None, GREY)


def _flight_target(pic: Picture, f: Any) -> str:
    pkg = pic.st.packages.get(f.package_id)
    own = pic.own_target(f, pkg)
    return own[1] if own else pic.target_name(pic.st.target_id(f))


def jet_name(aircraft_type: str) -> str:
    """As pilots write it: "F/A-18C"; and the two A-10Cs apart."""
    return {"FA-18C_hornet": "F/A-18C", "A-10C_2": "A-10C_2"}.get(aircraft_type, short_type(aircraft_type))


def _jets(pic: Picture, f: Any) -> str:
    return f"{f.callsign} - {f.mission} - {jet_name(pic.type_of(f))}"


def _pilot(pic: Picture, ucid: str) -> str:
    return pic.pilots.get(ucid) or ("you" if ucid == pic.me else "a player")


def _package_flights(pic: Picture, f: Any, add: Any) -> None:
    """Its package's flights, "Pontiac 8 - BAI - A-10C_2  > Join", each with its seats and who's in
    them under it; "(AI)" if it's no player: they're flown all the same. A click on
    one joins it. Green: the player's own, a click leaves it; grey: the AI's, or not the module for it; white: no seat to be had."""
    pkg = pic.st.packages.get(f.package_id)
    add("Flights:")
    for x in [x for i in (pkg.flight_ids if pkg is not None else ()) if (x := live_flight(pic, i)) is not None] or [f]:
        own = pic.me is not None and seat_of(x, pic.me) is not None
        b = pic.join_button(x)
        add(_jets(pic, x) + ("  > Leave" if own else "  > Join" if b is not None and b["ok"] else ""), "  ", b,
            OWN if own else 0 if x.player_preferred and pic.can_fly(x) else GREY)
        for seat in range(1, x.aircraft + 1):
            who = x.player_seats.get(seat)
            add(f"{seat_name(x, seat)} {_pilot(pic, who) if who else '(AI)'}", "    ")
    b = pic.join_button(f)
    if b is not None and not b["ok"]:       # why they can't join the one they clicked
        add("")
        add(b["label"])


def _support(pic: Picture, f: Any, add: Any) -> None:
    """Our AWACS and tankers on station while the flight's up, the tankers its package's jets can use."""
    pkg = pic.st.packages.get(f.package_id)
    jets = [x for i in (pkg.flight_ids if pkg is not None else ()) if (x := live_flight(pic, i)) is not None] or [f]
    kinds = {RECEIVER_KIND.get(pic.type_of(x)) for x in jets}
    plan = pic._plan(f)
    t0 = max(pic.st.clock, f.takeoff_time)
    t1 = max([t0] + [eta for _, eta, _ in plan])
    there = [s for s in stations(pic.st, pic.side, t0, t1)
             if s.mission == "AWACS" or s.kind is None or s.kind in kinds]
    add("Support:")
    for s in there:
        name = "AWACS" if s.mission == "AWACS" else f"{s.kind} tanker" if s.kind else "tanker"
        when = f", from {hhmm(s.t0 + pic.off)}" if s.t0 > t0 else f", until {hhmm(s.t1 + pic.off)}" if s.t1 < t1 else ""
        add(f"{s.flight.callsign} {name}: {s.radio()}, {s.flight_level()}{when}", "  ")
    if not there:
        add("None on station", "  ")


# What a pilot calls the vehicles they're sent against (DCS type -> name); others by their DCS type.
UNIT_NAME = {
    "T-72B": "T-72B tank", "T-55": "T-55 tank", "BMP-1": "BMP-1 fighting vehicle", "BMP-2": "BMP-2 fighting vehicle",
    "BTR-80": "BTR-80 troop carrier", "SAU Gvozdika": "2S1 howitzer", "Grad-URAL": "BM-21 rocket launcher",
    "Ural-375": "Ural truck", "Ural-375 ZU-23": "ZU-23 gun truck", "ZSU-23-4 Shilka": "ZSU-23-4 gun (radar)",
    "ZSU_57_2": "ZSU-57-2 gun", "ZU-23 Emplacement": "ZU-23 gun", "ZU-23 Emplacement Closed": "ZU-23 gun",
    "S-60_Type59_Artillery": "S-60 gun", "Strela-1 9P31": "SA-9 launcher", "Strela-10M3": "SA-13 launcher",
    "Osa 9A33 ln": "SA-8 launcher", "S_75M_Volhov": "SA-2 launcher", "SNR_75V": "SA-2 tracking radar",
    "5p73 s-125 ln": "SA-3 launcher", "snr s-125 tr": "SA-3 tracking radar", "p-19 s-125 sr": "P-19 search radar",
    "Kub 2P25 ln": "SA-6 launcher", "Kub 1S91 str": "SA-6 radar", "SA-11 Buk LN 9A310M1": "SA-11 launcher",
    "SA-11 Buk SR 9S18M1": "SA-11 search radar", "SA-11 Buk CC 9S470M1": "SA-11 command post",
    "S-300PS 40B6M tr": "SA-10 tracking radar", "S-300PS 40B6MD sr": "SA-10 low-level search radar", "S-300PS 64H6E sr": "SA-10 search radar",
    "Hawk tr": "Hawk tracking radar", "Hawk sr": "Hawk search radar", "Hawk cwar": "Hawk low-level search radar",
    "1L13 EWR": "1L13 early warning radar", "Infantry AK": "infantry", "Paratrooper AKS-74": "infantry",
    "Soldier RPG": "infantry (RPG)",
}
UNIT_LINES = 7      # a target's types, one on a line; more than that run on


def _units(pic: Picture, units: list[Any], add: Any) -> None:
    """What's in these enemy formations, as well as the side knows it: a rough number of vehicles, and which
    types, the most first. In god view the truth: how many of each. Of one struck lately, what the side believes."""
    count: dict[str, int] = {}
    left = 0
    for u in units:
        b = pic.believed(u.id)
        left += strength(u) if b is None else int(b.seen.get("vehicles", 0))
        for t, n in (u.composition if b is None else u.full_composition or {}).items():   # not what's really left
            if n > 0:
                name = UNIT_NAME.get(t, t)
                count[name] = count.get(name, 0) + n
    rows = sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))
    if pic.god:
        if not rows:
            add("Destroyed", "  ")
        elif len(rows) > UNIT_LINES:
            add(", ".join(f"{n}x {name}" for name, n in rows), "  ")
        else:
            for name, n in rows:
                add(f"{n}x {name}", "  ")
    elif left <= 0:
        add("Believed destroyed", "  ")
    else:
        say = about(left)
        add(f"{say[0].upper()}{say[1:]} vehicles" + (" and troops" if any(n.startswith("infantry") for n in count) else ""), "  ")
        if rows:
            add("Types: " + ", ".join(name for name, _ in rows), "  ")
    for u in units:
        for ln in pic.bda_lines(u.id):
            add(ln, "  ")


def _radars(pic: Picture, u: Any) -> list[str]:
    """Which radars a SAM site has: in god view how many are left, else the types."""
    b = pic.believed(u.id)
    there = u.composition if b is None else u.full_composition or {}      # not what's really left
    out = []
    for t in radar_types(there):
        if there[t] > 0:
            name = "radar on each launcher" if t in SAM_LAUNCHERS else UNIT_NAME.get(t, t)
            out.append(f"{there[t]}x {name}" if pic.god and t not in SAM_LAUNCHERS else name[0].upper() + name[1:])
    return out


def _site(pic: Picture, u: Any, add: Any, sead: bool = False) -> None:
    """A SAM site, as well as the side knows it: which radars it has, roughly how many launchers, whether its radar's up.
    For a SEAD flight without the launchers: the radars are what it's there to shoot at."""
    _, _, up, weapons, n, modelled = pic.site_state(u)
    if not modelled or (pic.god and not sead):
        _units(pic, [u], add)
        return
    if n == 0:
        add("Destroyed" if pic.god else "Believed destroyed", "  ")
    else:
        for line in _radars(pic, u) + ([] if sead else [f"{few(weapons).capitalize()} launchers"]):
            add(line, "  ")
        if n < 0.75 * (u.full or strength(u)):
            add("Damaged" if pic.god else "Reported damaged", "  ")
        add("Radar active" if up else "Radar down", "  ")
    for ln in pic.bda_lines(u.id):
        add(ln, "  ")


def _target(pic: Picture, f: Any, add: Any) -> None:
    """What the flight's to attack, as well as the side knows it: roughly, or in god view exactly."""
    st, pkg = pic.st, pic.st.packages.get(f.package_id)
    wp = next((w for w in f.waypoints if w.action in ("CAS", "BOMB", "SEAD", "DEAD", "RECON")), None)
    if pkg is None or wp is None:
        add("Target: none on the ground")
        return
    _, what = pic.own_target(f, pkg)
    tid = st.target_id(f)
    target = st.ground_units.get(tid)
    dist = lambda u: math.hypot(u.pos.x - wp.pos.x, u.pos.y - wp.pos.y)
    if f.mission in ("SEAD", "DEAD"):
        site = st.ground_units.get(str(wp.params.get("site", "")))
        reach = float(wp.params.get("radius_m", ATTACK_RADIUS_M[f.mission]))
        known = sorted((u for u, *_ in pic.enemy_ad if u.role is GroundRole.SAM and dist(u) <= reach), key=dist)
        sites = [site] if site is not None else known
        if not sites:
            add("Target: no SAM site known there")
            add("Cover the package from what fires at it", "  ")
            return
        for u in sites[:2]:
            near = pic.near(u.pos)
            add(f"Target: {sam_name(u, whole=True)} site" + (f" near {near}" if near else ""))
            _site(pic, u, add, sead=f.mission == "SEAD")
        return
    if target is not None:
        near = pic.near(target.pos)
        add(f"Target: {what}" + (f" near {near}" if near and " near " not in what else ""))
        _units(pic, [target], add)
        return
    if f.mission == "CAS":      # whatever's fighting there, as the AI picks its own (air_war.py)
        reach = float(wp.params.get("radius_m", ATTACK_RADIUS_M["CAS"]))
        there = [u for u in st.ground_units.values() if u.side is pic.enemy and u.role is not GroundRole.SAM
                 and dist(u) <= reach and (strength(u) > 0 or pic.believed(u.id) is not None)]
        add(f"Target: enemy forces at {what}" if what else "Target: enemy forces")
        if there:
            _units(pic, there, add)
        else:
            add("None known there now", "  ")
        return
    add(f"Target: {what}" if what else "Target:")
    o = pic.th.objectives.get(tid)
    kind = o.type if o is not None else None
    if kind is ObjectiveType.AIRBASE:
        add("The runway", "  ")
        there = [sq for sq in st.squadrons.values() if sq.base_id == tid and sq.side is pic.enemy]
        jets = [f"{sq.aircraft_ready} {short_type(sq.aircraft_type)} ready" for sq in there] if pic.god \
            else sorted({short_type(sq.aircraft_type) for sq in there})
        if jets:
            add(("Based there: " if pic.god else "Reported there: ") + ", ".join(jets), "  ")
    elif kind is ObjectiveType.DEPOT:
        add("Supply depot: containers, fuel tanks, ammunition, trucks", "  ")
    elif kind is ObjectiveType.BRIDGE:
        add("The bridge: drop a span", "  ")
    elif kind is not None:
        add(TYPE_WORD[kind].capitalize(), "  ")
    for ln in pic.bda_lines(tid):
        add(ln, "  ")


def _own_flight(pic: Picture, f: Any, add: Any) -> None:
    """Under YOUR FLIGHT: its seats and who's in them, and what it's to attack."""
    add(_jets(pic, f))
    for seat in range(1, f.aircraft + 1):
        who = f.player_seats.get(seat)
        empty = "AI" if f.committed and seat not in f.slots else "free"
        add(f"{seat_name(f, seat)} {_pilot(pic, who) if who else empty}", "  ", None, OWN if who and who == pic.me else 0)
    _target(pic, f, add)


def can_rearm(pic: Picture, f: Any) -> bool:
    """Whether the player can change the flight's loadout: the first player in it, until it's committed."""
    return bool(pic.me) and rearm_refused(f, pic.type_of(f), pic.me) == ""


def rearm_refused(f: Any, aircraft_type: str, ucid: str | None) -> str:
    """Why the player can't change the flight's loadout, or ""."""
    if not can_change(aircraft_type):
        return f"{f.callsign}'s loadout can't be changed here"
    lead = min((n for n, who in f.player_seats.items() if who), default=0)     # the first player in it
    if not lead or not ucid or f.player_seats[lead] != ucid:
        return f"Only {seat_name(f, lead or 1)} can change {f.callsign}'s loadout"
    if f.committed or f.state is not FlightState.PLANNED:
        return f"{f.callsign} is committed: change it in DCS's rearm window"
    return ""


def _menu(pic: Picture, f: Any, menu: tuple[str, str, int], add: Any) -> None:
    """In place of the list: what fits on a station, by kind if it's more than fits the board, some at a time.
    The keys have places in lists, not names: a click's can't have spaces in it (campaign_client.lua)."""
    t = pic.type_of(f)
    station, kind_, page = menu
    on = pylons_of(t, f.loadout, f.pylons)
    name = dict((str(n), x) for n, x in STATIONS_BY_TYPE[t]).get(station, station)
    now = on.get(station, "")
    every = allowed(t, station)
    fits, blocked = options(t, station, on)
    line = lambda key, label: {"ok": True, "key": key, "label": label}
    label, n = store_label(store_name(now))
    add(f"Station {name}: {f'{n}x ' if n > 1 else ''}{label or 'empty'}  < Back", "", line("kind:" if kind_ else "stn:", "Back"))
    kinds = list(dict.fromkeys(kind(c) for c in fits))
    items: list[tuple[str, Any, int]] = []
    if not kind_ or kind_ not in kinds:
        if now:
            items.append(("Empty", line(f"load:{station}.", f"Take it off station {name}"), 0))
    if kind_ not in kinds and len(fits) > MENU - 2:
        items += [(f"{k}...", line(f"kind:{KIND_NAMES.index(k)}", f"Show {k[0].lower()}{k[1:]}"), 0) for k in kinds]
    else:
        items += [(store_name(c)[:CHARS - 4], line(f"load:{station}.{every.index(c)}", f"Load it on station {name}"), OWN if c == now else 0)
                  for c in fits if kind_ not in kinds or kind(c) == kind_]
    if blocked:
        items.append((f"{blocked} more can't go with what's on the other stations", None, GREY))
    pages = 1 if len(items) <= MENU else math.ceil(len(items) / (MENU - 1))
    if pages > 1:
        page %= pages
        items = items[page * (MENU - 1):(page + 1) * (MENU - 1)] + [(f"More ({page + 1} of {pages})", line(f"page:{page + 1}", "Show more"), 0)]
    for text, button, color in items:
        add(text, "  ", button, color)


def _loadout(pic: Picture, f: Any, add: Any, menu: tuple[str, str, int] | None = None) -> None:
    """Under LOADOUT: what each of its jets is to carry, by station (the row of pictures over it is ``station_row``)."""
    add(_jets(pic, f))
    add("Planned loadout" if f.pylons is None else "Changed by its lead", "  ")
    mine = can_rearm(pic, f)
    left = ["Right-click a station", "to change it"] if mine else ["", ""]      # beside the jet's picture
    for ln in left:
        add(ln, "  ")
    if mine and f.pylons is not None:
        add("> Planned loadout", "  ", {"ok": True, "key": "stock:", "label": "Put the planned loadout back"})
    else:
        add("")
    for _ in range(STATION_LINES - 3):
        add("")
    if menu is not None and mine:
        _menu(pic, f, menu, add)
        return
    there: dict[tuple[str, int], list[str]] = {}
    for _, name, store, n in reversed(station_list(pic.type_of(f), f.loadout, f.pylons)):
        if store:
            there.setdefault((store, n), []).append(name)
    for (store, n), names in there.items():
        add(f"{', '.join(names)}: " + (f"{n}x " if n > 1 else "") + store)
    if not there:
        add("Nothing on its stations")
    p = dcs_payload(pic.type_of(f), None, f.fuel)
    add(f"Fuel {round(100 * p['fuel_fraction'])}%, gun {p['gun']}%, chaff {p['chaff']}, flares {p['flare']}")


def station_row(pic: Picture, f: Any, menu: tuple[str, str, int] | None = None) -> list[dict[str, Any]]:
    """The loadout tab's row, as DCS's rearm window: each station's place (``at``, of STATIONS), name and picture, and its click for
    who can change it. The points to click are fixed, so the row is in the middle to the nearest place."""
    row = station_list(pic.type_of(f), f.loadout, f.pylons)[:STATIONS]
    first, mine = (STATIONS - len(row)) // 2 + 1, can_rearm(pic, f)
    out = []
    for n, (number, name, store, many) in enumerate(row, first):
        s: dict[str, Any] = {"at": n, "t": name, "u": round((n - (STATIONS + 1) / 2) * STATION_STEP, 4)}
        if store:
            s["p"] = picture(store)
        if store and many > 1:      # the picture's of one, whatever the rack holds
            s["x"] = f"{many}x"
        if mine:
            s.update(k=f"stn:{number}", h=f"Station {name}: change it", c=3 if menu and menu[0] == str(number) else 2)
        out.append(s)
    return out


def _with_players(pic: Picture, pkg: Any) -> bool:
    """A package with a players' flight in it: not a tanker's or an AWACS's own."""
    return pkg is not None and any(pic.st.flights[i].player_preferred for i in pkg.flight_ids if i in pic.st.flights)


def _overview(pic: Picture, f: Any, add: Any) -> None:
    """Under OVERVIEW: its task, what its package is for, when it departs or what it's doing, the package's
    flights and its support. Its route's on the map."""
    pkg, sq, target = pic.st.packages.get(f.package_id), pic.st.squadrons[f.squadron_id], _flight_target(pic, f)
    players = _with_players(pic, pkg)
    task, takeoff = pic.task_text(f, target), pic.takeoff_text(f, sq)
    add(("Package: " if players else "") + task)
    if players:
        add(objective(pic, pkg), "  ")
    if f.state is FlightState.PLANNED:
        add(takeoff.replace("Takes off", "Departs", 1))
    for ln in pic._flight_info(f, sq, target).split("\n")[1:]:    # the target's damage; where it is
        if ln.startswith("Player flight:"):     # then who's in it
            break
        if ln not in (task, takeoff):
            add(ln.strip())
    now = pic.st.clock
    for s in [s for s in stations(pic.st, pic.side, now, now + SUPPORT_AHEAD_S) if s.flight.id == f.id][:1]:
        add(f"{s.radio()}, {s.flight_level()}, on station {hhmm(s.t0 + pic.off)} to {hhmm(s.t1 + pic.off)}")
    _package_flights(pic, f, add)
    if players:
        _support(pic, f, add)


class BriefingRoom:
    """The room in the missions, who's in it, and what its screen gets."""

    def __init__(self, engine: Engine) -> None:
        self.e = engine
        self.slot: str | None = None        # its slot in the loaded mission
        self.seats: dict[int, int] = {}     # player -> their seat, and since when (time.monotonic)
        self.since: dict[int, float] = {}
        self.backs: dict[int, list[float]] = {}   # player -> when they were put back in
        self.had_front = False              # the server has been in the first seat in this mission
        self.front_at = -math.inf           # when it last spawned there
        self.front_crashes = False          # that crashed DCS: not again
        self.first_left = -math.inf         # when somebody last left the first seat
        self.sitting = asyncio.Lock()       # one at a time: the first seat's has to be taken before the others
        self.inside: set[int] = set()       # the players in it
        self.view: View | None = None
        self.geography: Geography | None = None
        self.sent_static: dict[int, str] = {}   # player -> what their static files hold
        self.has_map: set[int] = set()          # the players whose PC said it has the last one sent
        self.sent_live: dict[int, float] = {}
        self.answers: dict[int, tuple[str, float]] = {}   # player -> their last click's answer, and until when
        self.waiting: set[int] = set()      # joined blue before the mission's slots were known
        self.homes: Any = None              # the rides back from the jets (campaign/ride_home.py): set by the Session
        self.busy = False
        self.warned = False
        self.missing = ""                  # why this mission has none
        self.measured = False               # the ground under it, this mission
        self.slots: dict[tuple[Any, ...], int] = {}     # air defence rings' numbers (ring_slots), this mission
        self.names: list[list[dict[str, Any]]] | None = None   # what's written on the map as it's drawn, each zoom's
        self.drawn: tuple[str, dict[str, Any]] = ("", {})     # the static picture last made, and what it was made from
        self.zoom, self.center = ZOOM_START, None       # what the screen shows: the same for everyone
        self.picked: dict[int, str] = {}                # player -> the flight whose route they've asked for
        self.tab: dict[int, str] = {}                   # player -> the whiteboard's tab
        self.menu: dict[int, tuple[str, str, int]] = {}   # player -> Board.menu, for the flight that's shown
        self.sub: dict[int, str] = {}                   # player -> the details tab's own tab
        self.open: dict[int, str] = {}                  # player -> the package that's open on it

    @property
    def on(self) -> bool:
        return bool(getattr(self.e.settings.server, "briefing_room", False))

    # ----- the mission -----

    def for_mission(self, theater_map: str) -> dict[str, Any] | None:
        """The patcher's ``room`` for a mission being built, or None (off, no spot on this map, or
        the mod isn't here: the mission wouldn't load)."""
        if not self.on:
            return None
        spot = SPOTS.get(theater_map.lower())
        mod = saved_games(self.e.settings.server) / "Mods" / "aircraft" / ROOM_TYPE
        why = f"no spot for it on {theater_map}" if spot is None else f"the mod isn't in {mod}" if not mod.is_dir() else ""
        if why:
            if not self.warned:
                log.error("ROOM no briefing room: %s. Players can't join flights without it (docs/server.md, The briefing room)", why)
            self.warned, self.missing = True, why
            return None
        return {"name": GROUP, "type": ROOM_TYPE, "x": spot[0], "y": spot[1], "alt": spot[2]}

    def on_mission(self, groups: dict[str, list[dict[str, Any]]]) -> None:
        """A mission is loaded, with these Client groups: the room's slot, and the view for it."""
        units = groups.get(GROUP) or []
        self.slot = str(units[0].get("id")) if units and units[0].get("id") is not None else None
        self.inside.clear()
        self.seats.clear()
        self.since.clear()
        self.first_left = -math.inf
        self.had_front = False
        self.measured = False
        self.view = None
        self.sent_static.clear()
        self.slots.clear()
        self.names, self.zoom, self.center = None, ZOOM_START, None
        self.picked.clear()
        self.sent_live.clear()
        if self.slot is not None:
            log.info("ROOM in this mission: slot %s", self.slot)
            for pid in self.waiting:
                self.e.background(self.joined(pid))
        self.waiting.clear()

    @staticmethod
    def is_ours(data: dict[str, Any]) -> bool:
        """An event of the room's own unit: nothing to do with the war."""
        return any(isinstance(u, dict) and u.get("type") == ROOM_TYPE
                   for u in (data.get("unit"), data.get("victim"), data.get("initiator")))

    @staticmethod
    def strip(data: dict[str, Any]) -> dict[str, Any]:
        """Telemetry without the players in the room."""
        players = as_list(data.get("players"))
        keep = [p for p in players if not (isinstance(p, dict) and p.get("type") == ROOM_TYPE)]
        return data if len(keep) == len(players) else {**data, "players": keep}

    # ----- players -----

    def is_slot(self, slot: Any) -> bool:
        """The room's slot, any seat (``<unit>`` or ``<unit>_<seat>``)."""
        return self.slot is not None and str(slot or "").split("_")[0] == self.slot

    def on_player(self, data: dict[str, Any]) -> None:
        kind, pid = data.get("kind"), data.get("player_id")
        if kind == "mission_load" and data.get("stage") == "begin":   # its slots aren't the last one's
            self.slot = None
            self.waiting.clear()
        if not isinstance(pid, int):
            return
        if kind == "player_slot":
            if self.is_slot(data.get("slot")):
                if pid not in self.inside:
                    log.info("ROOM player %s is in (slot %s)", pid, data.get("slot"))
                if self.seats.get(pid) != (seat := self.seat_in(data.get("slot"))):
                    self._left_seat(pid)
                    self.seats[pid], self.since[pid] = seat, time.monotonic()
                self.inside.add(pid)
                self.sent_live.pop(pid, None)
                self.e.background(self.e.roster._safe(self.e.roster.send_debrief(pid)))
            elif pid in self.inside:
                self.inside.discard(pid)
                log.info("ROOM player %s has left", pid)
                seat, since = self.seats.get(pid, 1), self.since.get(pid, -math.inf)
                self._left_seat(pid)
                if seat != 1 and str(data.get("slot") or "") in ("", "0"):
                    self.e.background(self.put_back(pid, seat, since, time.monotonic()))
        elif kind in ("player_disconnect", "client_hello"):
            self.inside.discard(pid)
            self._left_seat(pid)
            self.waiting.discard(pid)
            self.sent_static.pop(pid, None)
            self.sent_live.pop(pid, None)
            self.tab.pop(pid, None)
            self.sub.pop(pid, None)
            self.menu.pop(pid, None)
            self.open.pop(pid, None)
        elif kind == "client_web" and data.get("stage") == "room":
            log.info("ROOM player %s: %s", pid, data.get("detail"))
            if data.get("detail") == "map":
                self.has_map.add(pid)
            elif data.get("detail") == "joined":
                if self.slot is None:
                    self.waiting.add(pid)
                else:
                    self.e.background(self.joined(pid))
            elif data.get("detail") == "no room":
                self.e.background(self.e.roster._safe(self.no_room(pid)))
            elif data.get("detail") == "spectating":
                self.e.background(self.e.roster._safe(self.e.roster.reply(pid, "Type -room to go to the briefing room")))
        elif kind == "client_click" and str(data.get("key") or "").startswith("room:"):
            what, _, gid = str(data["key"]).removeprefix("room:").partition(":")
            if pid in self.inside and what in CLICKS and gid.startswith("f:"):
                self.e.background(self.click(pid, data, what, gid.removeprefix("f:")))
            elif pid in self.inside and what in ("stn", "kind", "page", "load", "stock"):
                self.e.background(self.e.roster._safe(self.rearm(pid, what, gid)))
            elif pid in self.inside and (what == "tab" and gid in TABS or what == "sub" and gid in SUBS or what == "pkg"):
                {"tab": self.tab, "sub": self.sub, "pkg": self.open}[what][pid] = gid
                if what == "pkg" or (gid == "yours" and self.seated(pid)):
                    self.picked.pop(pid, None)   # all its flights alike; or back to their own
                    self.menu.pop(pid, None)
                if gid == "yours" and (own := self.seated(pid)) is not None:
                    self.open[pid] = own.package_id
                log.info("ROOM player %s: %s %s", pid, what, gid)
                self.e.background(self.e.roster._safe(self.send(pid)))
            elif pid in self.inside and what in ("speed", "god", "log") and self.e.roster is not None:
                self.e.background(self.e.roster._safe(self.utility(pid, data, what, gid)))
            elif pid in self.inside and what in ("zoom", "pan", "pick"):
                self.e.background(self.look(pid, what, gid))
        elif kind == "chat_command" and str(data.get("text") or "").lower().split()[:1] == ["room"]:
            n = (str(data["text"]).split() + [""])[1]
            self.e.background(self.enter(pid, chosen=int(n) if n.isdigit() else None))

    async def click(self, pid: int, data: dict[str, Any], what: str, flight_id: str) -> None:
        """A line of the whiteboard clicked: the answer on the board."""
        roster = self.e.roster
        if roster is None:
            return
        roster.known(pid, data)
        log.info("ROOM player %s clicks %s %s", pid, what, flight_id)
        await roster._safe(roster.click(pid, what, flight_id))
        f = self.e.state.flights.get(flight_id)
        if what == "join" and f is not None and roster.ucids.get(pid) and seat_of(f, roster.ucids[pid]) is not None:
            self.picked.pop(pid, None)       # their own now, whichever they were looking at
            self.open[pid] = f.package_id
            self.menu.pop(pid, None)
            self.sub[pid] = "yours"          # who's in it, and Commit
        if pid in self.inside and self.has_script(pid):
            await roster._safe(self.send(pid))   # now, not at the next tick

    async def utility(self, pid: int, data: dict[str, Any], what: str, arg: str) -> None:
        """The utility tab: the war's speed (every board shows it) or the player's own god view,
        or a window with the campaign's history, records or debriefs."""
        roster = self.e.roster
        roster.known(pid, data)
        log.info("ROOM player %s: %s %s", pid, what, arg)
        if what == "log":
            window = {"history": roster._history, "pilots": roster._records, "reports": roster._reports}.get(arg)
            await (window(pid, "") if window is not None else roster.open_debrief(pid))
            return
        await (roster._speed(pid, arg) if what == "speed" else roster._god(pid))
        for p in sorted(self.inside) if what == "speed" else [pid]:
            if p in self.inside and self.has_script(p):
                await roster._safe(self.send(p))

    async def rearm(self, pid: int, what: str, arg: str) -> None:
        """On the loadout tab: a station clicked (what fits there), a kind of store, the next page, or a store to load
        ("<station>.<its place in what's allowed there>", none to empty it) or the planned loadout, for all the flight's jets."""
        st = self.e.state
        f = st.flights.get(self.picked.get(pid, "")) or self.seated(pid)
        if f is None or f.squadron_id not in st.squadrons:
            return
        t = st.squadrons[f.squadron_id].aircraft_type
        station, kind_, page = self.menu.get(pid) or ("", "", 0)
        changed = False
        why = rearm_refused(f, t, self.e.roster.ucids.get(pid))
        if why:
            self.menu.pop(pid, None)
            self.answer(pid, why)
        elif what == "stn":
            if arg != station and arg in {str(n) for n, _ in STATIONS_BY_TYPE[t]}:
                self.menu[pid] = (arg, "", 0)
            else:
                self.menu.pop(pid, None)
        elif what in ("kind", "page"):
            n = int(arg) if arg.isdecimal() and len(arg) < 4 else -1
            if station:
                self.menu[pid] = ((station, KIND_NAMES[n] if 0 <= n < len(KIND_NAMES) else "", 0) if what == "kind"
                                  else (station, kind_, max(n, 0)))
        elif what == "stock":
            changed, f.pylons = f.pylons is not None, None
            self.menu.pop(pid, None)
        else:
            on = dict(pylons_of(t, f.loadout, f.pylons))
            at, _, n = arg.partition(".")
            every, clsid = allowed(t, at), ""
            if n:
                clsid = every[int(n)] if n.isdecimal() and int(n) < len(every) else "?"
            if at not in {str(x) for x, _ in STATIONS_BY_TYPE[t]} or (clsid and clsid not in options(t, at, on)[0]):
                return      # not what we offered
            on.pop(at, None)
            if clsid:
                on[at] = clsid
            changed, f.pylons = True, on
            self.menu.pop(pid, None)
        if changed:
            log.info("ROOM player %s: %s's loadout: %s", pid, f.callsign,
                     "as planned" if f.pylons is None else ", ".join(f"{k} {store_name(v)}" for k, v in f.pylons.items()) or "nothing")
        for p in sorted(self.inside) if changed else [pid]:
            if p in self.inside and self.has_script(p):
                await self.send(p)

    def seated(self, pid: int) -> Any:
        """The flight they have a seat in, or None."""
        ucid = self.e.roster.ucids.get(pid)
        return next((f for f in self.e.state.flights.values() if ucid and seat_of(f, ucid) is not None), None)

    async def look(self, pid: int, what: str, arg: str) -> None:
        """A flight clicked, on the map or the whiteboard (its route and details, for who clicked it), or the map's zoom and move
        buttons (for everyone)."""
        roster = self.e.roster
        if roster is None or self.view is None:
            return
        if what == "pick":
            self.picked.pop(pid, None)
            self.menu.pop(pid, None)
            if arg in self.e.state.flights:
                self.picked[pid] = arg
                self.tab[pid] = "details"        # its details
                if self.sub.get(pid) == "yours":
                    self.sub.pop(pid)
            else:
                self.tab[pid] = "details" if self.seated(pid) else "packages"   # their own, or the list it came from
        else:
            view = self.view.at_zoom(self.zoom, self.center)
            if what == "zoom":
                f = self.e.state.flights.get(self.picked.get(pid, ""))
                self.center = f.pos if arg == "in" and f is not None and f.pos is not None else view.c   # on the one they've clicked
                self.zoom = min(max(self.zoom + {"in": 1, "out": -1}.get(arg, 0), 0), len(ZOOMS) - 1)
            else:
                east, north = {"left": (-1, 0), "right": (1, 0), "up": (0, 1), "down": (0, -1)}.get(arg, (0, 0))
                self.center = Pos(view.c.x + north * PAN * SCREEN[1] / view.k, view.c.y + east * PAN * SCREEN[0] / view.k)
            self.center = self.view.at_zoom(self.zoom, self.center).c   # no further than the map goes
        log.info("ROOM player %s: %s %s", pid, what, arg)
        for p in [pid] if what == "pick" else sorted(self.inside):
            if self.has_script(p):
                await roster._safe(self.send(p))

    def answer(self, pid: int, text: str) -> None:
        """What a player's button came to (Commit, a Join refused ...): on the whiteboard for a while. Not
        that they've joined: YOUR FLIGHT, which opens, shows it."""
        f = self.seated(pid)
        if f is not None and text.startswith(f"You're {seat_name(f, seat_of(f, self.e.roster.ucids.get(pid)))}: "):
            self.answers.pop(pid, None)
        elif pid in self.inside:
            self.answers[pid] = (text, self.e.roster.clock() + ANSWER_S)

    async def tell_flight(self, f: Flight, text: str) -> None:
        """On the whiteboard of each of the flight's players in here, as an answer."""
        roster = self.e.roster
        for p in sorted(self.inside):
            if self.seated(p) is f:
                self.answer(p, text)
                if self.has_script(p):
                    await roster._safe(self.send(p))

    def answered(self, pid: int) -> str:
        text, until = self.answers.get(pid, ("", 0.0))
        return text if self.e.roster.clock() < until else ""

    async def joined(self, pid: int) -> None:
        """Just joined blue, the first time in this mission: into the room
        (the client script asks, version 45). Not with their ride due: that takes them to their jet."""
        ucid = self.e.roster.ucids.get(pid) if self.e.roster is not None else None
        rides = self.e.session.rides
        for f in self.e.state.flights.values():
            if ucid and f.committed and ucid in f.player_seats.values() and f.state is FlightState.PLANNED \
                    and not f.mid_air and f.spawn is not SpawnState.SPAWNED and self.e.state.clock >= f.takeoff_time - FLY_OPEN_S \
                    and rides.can_ride(pid):
                log.info("ROOM player %s: Fly is open for %s, so the ride instead", pid, f.callsign)
                await self.e.roster.reply(pid, f"Fly is open for {f.callsign}: your Humvee is on its way. "
                                               "Getting the airfield ready can take up to a minute.")
                return
        await self.enter(pid)

    async def no_room(self, pid: int) -> None:
        """Their DCS sees no room it can show: tell them what's missing."""
        await self.e.roster.reply(pid, f"This mission has no briefing room: {self.missing or 'it was built without one'}" if self.slot is None else
                                  "The campaign is played from its briefing room, and your PC has no screen for it: run "
                                  "tools/room_install.py (see the README) and restart DCS", Precedence.FLASH)

    async def enter(self, pid: int, chosen: int | None = None, before: int | None = None) -> None:
        """``-room``: a blue spectator into the room, on a seat of their own: the one they ask for (``-room 7``), or the one they had."""
        roster = self.e.roster
        if self.slot is None:
            await self.no_room(pid)
            return
        if not self.has_script(pid):
            await roster.reply(pid, f"The briefing room needs client script {ROOM_VERSION}")
            return
        if pid in self.inside:
            return
        slot = ""
        try:
            slot = await self.slot_of(pid)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("ROOM can't list the players: %s", e)
        if self.is_slot(slot):   # its event is on the way
            return
        if slot not in ("", "0"):
            if self.homes is not None and self.homes.ask(pid):   # home, on its stand: the ride back
                return
            home = self.homes is not None and self.homes.landed(pid)
            await roster.reply(pid, "Park and shut down first: the Humvee takes you from there" if home else "Leave your jet first")
            return
        await self.send(pid)   # what the screen loads with
        await self.map_there(pid)
        if pid in self.inside:   # meanwhile, from the slot list
            return
        try:
            if not await self.sit_down(pid, chosen, before):
                await roster.reply(pid, "DCS didn't let you into the briefing room: pick blue first, or take its slot there")
                return
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("ROOM moving player %s in failed: %s", pid, e)
            return
        await self.measure()

    async def map_there(self, pid: int) -> None:
        """Wait until the player's PC has the map. If it doesn't come they go in all the same, and it's sent again."""
        until = time.monotonic() + MAP_WAIT_S
        while pid not in self.has_map and time.monotonic() < until:
            await asyncio.sleep(0.1)
        if pid not in self.has_map:
            log.warning("ROOM player %s's PC hasn't said it has the map after %.0f s: their screen may be empty or old. "
                        "Sending it again, for the next time they go in", pid, MAP_WAIT_S)
            self.sent_static.pop(pid, None)

    async def slot_of(self, pid: int) -> str:
        """The player's slot as DCS has it now: the rides' own note can be the last mission's."""
        res = await self.e.hooks_call("players", {})
        return next((str(p.get("slot") or "") for p in as_list(res) if isinstance(p, dict) and p.get("id") == pid), "")

    def seat_in(self, slot: Any) -> int:
        """The seat of one of the room's slots."""
        n = str(slot or "").partition("_")[2]
        return int(n) if n.isdigit() else 1

    def _left_seat(self, pid: int) -> None:
        if self.seats.pop(pid, None) == 1:
            self.first_left = time.monotonic()
        self.since.pop(pid, None)

    @staticmethod
    def pick_seat(taken: set[int], chosen: int | None = None, before: int | None = None, front: bool = False) -> int | None:
        """A free seat: the first, without which there's no room (``front``: the server has it); else the one asked for, the one they
        had, or the next. None: it's full."""
        free = [s for s in (SERVER_SEATS if front else SEATS) if s not in taken]
        if front or 1 in taken:
            for seat in (chosen, before):
                if seat in free:
                    return seat
        return free[0] if free else None

    async def sit_down(self, pid: int, chosen: int | None = None, before: int | None = None) -> bool:
        """Into a free seat. False: there's none, or DCS wouldn't."""
        async with self.sitting:
            slots = {p.get("id"): p.get("slot") for p in as_list(await self.e.hooks_call("players", {})) if isinstance(p, dict)}
            if self.is_slot(slots.get(pid)):   # meanwhile
                return True
            taken = {self.seat_in(s) for s in slots.values() if self.is_slot(s)}
            front = 1 not in taken and await self.front()
            seat = self.pick_seat(taken, chosen, before, front)
            if seat is None or self.slot is None:
                return False
            slot = self.slot if seat == 1 else f"{self.slot}_{seat}"
            log.info("ROOM player %s to seat %d", pid, seat)
            if not await self.sit(pid, slot):
                return False
            at = time.monotonic()
            for _ in range(SEATED_TRIES):
                if self.is_slot(await self.slot_of(pid)):
                    return True
                await asyncio.sleep(SEATED_S)
            if pid not in self.inside and seat != 1:     # out again before the Hooks could tell of it
                self.e.background(self.put_back(pid, seat, at, at))
            return True

    async def front_seat(self, **data: Any) -> dict[str, Any]:
        """Ask the Hooks about the server's own seat, or to take it. {}: this server can't (not a dedicated one set up for it)."""
        try:
            res = await self.e.hooks_call("front_seat", data)
        except (BridgeError, asyncio.TimeoutError) as e:     # older Hooks, too
            log.debug("ROOM front seat: %s", e)
            return {}
        return res if isinstance(res, dict) and res.get("ready") else {}

    async def front(self) -> bool:
        """The dedicated server itself in the room's first seat, so that the room stays when a player leaves it. Done when the first
        player comes: with nobody there DCS may be paused."""
        slot, now = self.slot, await self.front_seat()
        if not now or slot is None:
            return False
        if now.get("slot") == slot and now.get("spawned"):
            self.had_front = True
            return True
        if self.front_crashes:
            return False
        if not (await self.front_seat(step="take", slot=slot)).get("ok"):
            log.warning("ROOM the server can't have the first seat: a player gets it")
            return False
        await asyncio.sleep(FRONT_S)
        if self.slot != slot or (await self.front_seat()).get("slot") != slot:
            log.warning("ROOM the server didn't get the first seat: a player gets it")
            return False
        self.front_at = time.monotonic()
        if not (await self.front_seat(step="spawn")).get("ok"):
            log.warning("ROOM the server can't spawn in the first seat: a player gets it")
            await self.front_seat(step="leave")
            return False
        await asyncio.sleep(FRONT_SPAWN_S)
        log.info("ROOM the server has the first seat: the room stays, whoever leaves")
        self.had_front = True
        return self.slot == slot

    def dcs_gone(self) -> None:
        """The Hooks' connection is lost: DCS has stopped, or crashed."""
        if time.monotonic() - self.front_at < FRONT_CRASH_S:
            self.front_crashes = True
            log.error("ROOM DCS stopped right after the server took the room's first seat: not again until the campaign server restarts "
                      "(has DCS been updated, or does tools.room_install --server have to be run again?)")

    async def put_back(self, pid: int, seat: int, since: float, at: float) -> None:
        """DCS puts everybody in an aircraft without a pilot among the spectators (its Scripts/Hooks/multislot.lua), so those in the room
        when the one in its first seat goes to their jet: in again, one of them in the first seat. Not those who left by themselves."""
        await asyncio.sleep(min(1.0, PUT_OUT_S / 4))   # which of the two the Hooks tell first isn't certain
        if self.had_front:      # the server's in the first seat: DCS puts nobody out, unless it has lost it
            now = await self.front_seat()
            if now.get("slot") == self.slot and now.get("spawned"):
                return
        elif abs(at - self.first_left) > PUT_OUT_S and at - since > PUT_OUT_S:
            return
        if self.slot is None or pid in self.inside or self.e.roster is None or pid not in self.e.roster.ucids:
            return
        backs = self.backs[pid] = [t for t in self.backs.get(pid, []) if at - t < PUT_BACK_S] + [at]
        if len(backs) > PUT_BACKS:
            log.warning("ROOM player %s was put out of seat %d by DCS again: left out", pid, seat)
            await self.e.roster._safe(self.e.roster.reply(pid, "DCS keeps putting you out of the briefing room: pick blue, then type -room"))
            return
        log.info("ROOM player %s was put out of seat %d by DCS: in again", pid, seat)
        await self.enter(pid, before=seat)

    async def leave(self, pid: int) -> bool:
        """Out of the room into spectators, where a ride can take them. False if DCS wouldn't."""
        try:
            res = await self.e.hooks_call("force_slot", {"player_id": pid, "side": 0, "slot": ""})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("ROOM player %s can't leave: %s", pid, e)
            return False
        if not (isinstance(res, dict) and res.get("ok")):
            return False
        self.inside.discard(pid)
        self._left_seat(pid)
        log.info("ROOM player %s leaves for their ride", pid)
        return True

    async def sit(self, pid: int, slot: str) -> bool:
        res = await self.e.hooks_call("force_slot", {"player_id": pid, "side": 2, "slot": slot})
        if not (isinstance(res, dict) and res.get("ok")):
            return False
        await self.e.hooks_call("client_rpc", {"player_id": pid, "method": "campaignEnter", "args": []})
        return True

    async def measure(self) -> None:
        """Say in the log how the ground lies under the room, once a mission: it should be level."""
        th = getattr(self.e.scenario, "theater", None)
        spot = SPOTS.get(str(getattr(th, "map", "") or "").lower())
        if self.measured or spot is None:
            return
        self.measured = True
        x, y, alt = spot
        pts = [Pos(x, y), *(Pos(x + INSIDE_M + dx, y + dy) for dx in (-10, 0, 10) for dy in (-7, 7))]
        h = list((await self.e.session.ground_heights(pts)).values())
        if h:
            log.info("ROOM stands at %.0f m; the ground there %.1f m, under its inside %.1f to %.1f m",
                     alt, h[0], min(h[1:] or h), max(h[1:] or h))

    def has_script(self, pid: int) -> bool:
        v = self.e.roster.viewers.get(pid)
        try:
            return v is not None and int(v.version or 0) >= ROOM_VERSION
        except (TypeError, ValueError):
            return False

    # ----- the screen -----

    def picture(self, pid: int) -> tuple[Picture, dict[str, Any]]:
        """The war as the player sees it (their side's beliefs, their flight), and what it built."""
        roster = self.e.roster
        pic = Picture(roster.st, roster.th, roster.side, magvar=roster.magvar, news=roster.news(pid), side_names=roster.side_names,
                      terrain=roster.terrain(), tod_offset=roster.tod_offset, weather=roster.wx_text() or roster.weather,
                      forecast=roster.forecast_text(), me=roster.ucids.get(pid), pilots=roster.pilots, flyable=roster.flyable(pid),
                      max_flight=roster.max_flight, intel=roster.intel, god_view=roster.god_for(pid),
                      ended=roster.victory.summary() if roster.victory is not None else None)
        return pic, pic.build()

    def weather(self, pic: Picture) -> list[str]:
        """The weather tab: the campaign's weather now (the next mission's), the runways in use where the player's flight
        or the ones they can join take off, and what's coming."""
        roster = self.e.roster
        wx = roster.wx if roster.wx is not None and roster.wx.epoch is not None and roster.wx.step >= 0 else None
        now = wx.summary(wx.calendar(pic.st.clock)) if wx is not None else getattr(self.e, "weather", None)
        lines = weather_lines(now, roster.magvar)
        if not lines:
            return []
        out = ["NOW"] + [f" {ln}" for ln in lines]
        mine = [f for f in pic.st.flights.values() if pic.me and seat_of(f, pic.me) is not None]
        flights = mine or [f for _, fl in packages(pic) for f in fl if f.player_preferred]
        rows = []
        for base in dict.fromkeys(pic.st.squadrons[f.squadron_id].base_id for f in flights):
            o = pic.th.objectives.get(base)
            ab = (getattr(self.e, "airbases", None) or {}).get(o.dcs_airbase or base) if o is not None else None
            rwy = runway_in_use(ab, now, roster.magvar) if ab else None
            if rwy is not None:
                rows.append(f" {o.name}: {rwy[0]}, {rwy[1]}")
        if rows:
            out += ["", "RUNWAY IN USE"] + rows[:RUNWAYS]
        if wx is not None:
            changes = wx.forecast(pic.st.clock, hours=FORECAST_H)
            out += ["", f"NEXT {FORECAST_H} HOURS"] + [f" {hhmm(t + pic.off)} {words}" for t, words in changes[:FORECASTS]]
            if not changes:
                out.append(" No change")
        return out

    def message(self, pid: int) -> dict[str, Any]:
        """The next ``campaignRoom`` for the player: ``live``, and ``static`` if theirs is out of date."""
        pic, spec = self.picture(pid)
        if self.view is None:
            routes = [[p for p, _, _ in pic._plan(f)] for f in pic.st.flights.values()
                      if f.committed and f.squadron_id in pic.st.squadrons]
            self.view = choose_view(pic._centre(), routes)
        out: dict[str, Any] = {}
        ring_slots(spec, self.view, self.slots)
        # Only what the static picture depends on: who holds what, and the rings. Drawing it takes a while.
        held = sorted((oid, o.owner.name) for oid, o in pic.st.objectives.items())
        key = hashlib.sha1(json.dumps([self.view.key, held, len(self.slots)]).encode()).hexdigest()
        if self.sent_static.get(pid) != key:
            if self.geography is None:
                self.geography = load_geography(theater_dir(pic.th.map))
            if self.drawn[0] != key:   # the same for everyone
                self.drawn = (key, static_picture(pic, self.view, self.geography, spec, self.slots))
                self.names = [z["names"] for z in self.drawn[1]["zooms"]]
            out["static"] = self.drawn[1]
            self.sent_static[pid] = key
            self.has_map.discard(pid)
        roster = self.e.roster
        tab = self.tab.get(pid, TABS[0])
        if tab == "news" and pid in self.inside and roster.messages is not None:
            roster.messages.mark_read(pid)
        tc = roster.time_control
        unread = min(roster.messages.unread(pid), len(pic.news)) if roster.messages is not None else 0
        out["live"] = live_picture(pic, spec, self.view, self.answered(pid), self.slots, self.names,
                                   self.zoom, self.center, self.picked.get(pid),
                                   Board(tab, self.open.get(pid, ""), unread, self.weather(pic) if tab == "weather" else [],
                                         self.sub.get(pid, "overview"), self.menu.get(pid),
                                         *((tc.speeds(), tc.speed, tc.speed_block()) if tc is not None else ([1], 1, "")),
                                         god_toggle=roster.god_toggle,
                                         to_file=len(roster.debriefs.waiting(roster.ucids.get(pid))) if roster.debriefs is not None else 0))
        return out

    async def send(self, pid: int) -> None:
        msg = self.message(pid)
        self.sent_live[pid] = self.e.roster.clock()
        try:
            await self.e.hooks_call("client_rpc", {"player_id": pid, "method": "campaignRoom", "args": [msg]})
        except (BridgeError, asyncio.TimeoutError):
            self.sent_static.pop(pid, None)
            raise
        if "static" in msg:
            log.info("ROOM sent player %s the screen (%.0f kB)", pid,
                     len(json.dumps(msg, separators=(",", ":"))) / 1000)

    async def tick(self) -> None:
        """Every ``LIVE_S`` for the players in the room, ``AWAY_S`` for the others."""
        if self.slot is None or self.busy or self.e.roster is None:
            return
        now = self.e.roster.clock()
        self.busy = True
        try:
            for pid in list(self.e.roster.viewers):
                every = LIVE_S if pid in self.inside else AWAY_S
                if self.has_script(pid) and now - self.sent_live.get(pid, -math.inf) >= every - TICK_SLACK_S:
                    try:
                        await self.send(pid)
                    except Exception as e:  # noqa: BLE001 - the screen is an extra
                        self.sent_live[pid] = now
                        log.warning("ROOM screen for player %s failed: %s: %s", pid, type(e).__name__, e)
        finally:
            self.busy = False
