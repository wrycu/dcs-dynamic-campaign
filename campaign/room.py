"""The briefing room (backlog item 41): a 3D room in DCS with the war on its screen.

The room is the VNAO Ready Room mod (README.md, Credits), changed on the player's PC by
tools/room_install.py so its screen draws a live map. ``[server] briefing_room`` puts one in every
mission the server builds. A player takes its slot from the slot list or types ``-room``; their client
script (version ROOM_VERSION) writes what this module sends to the files the screen reads:

- ``static``: what's drawn as the room loads: land by holder, water, borders, roads, the front,
  airbases and towns. Sent when it changes; seen at the next visit.
- ``live``: units, flights, air defence, the player's flight's route, and the text on the whiteboard.
  Every ``map_live_s`` while they're in the room, so it moves.

Both come from the war map's picture (warmap.Picture): what the player's side believes. The view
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
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .bridge import BridgeError
from .geography import Geography, load_geography
from .model import FlightState, ObjectiveType, Pos, Side, SpawnState
from .protocol import as_list
from .seats import FLY_OPEN_S, seat_name, seat_of
from .theater import theater_dir
from .warmap import MARGIN_M, NM, WP_WORD, YELLOW, Picture, hhmm, territory

if TYPE_CHECKING:
    from .server import Engine

log = logging.getLogger("campaign")

ROOM_VERSION = 44            # the client script that has the briefing room
ROOM_TYPE = "VNAO_Ready_Room"
GROUP = "Briefing room"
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
ROUTE_DOTS = 60
WATER_CELLS = 3              # less water than this across (km) is a speck
CHAR_W = 0.6                 # a letter's width, of its height (NARROW in the room's Lua)
CHARS, LINES = 62, 24        # what fits on the whiteboard

GROUND = {"tank", "ifv", "apc", "artillery", "truck", "hq"}
AIR = {"fighter", "attack", "helo", "awacs", "tanker"}
# Symbols the screen has, by kind (campaign_room_page.lua has the same): more than these aren't drawn.
POOL = {"ground_blue": 50, "ground_red": 50, "sam_blue": 16, "sam_red": 30, "air_blue": 30, "air_red": 20,
        "air_player": 10, "battle": 10, "route": ROUTE_DOTS, "target": 1}
LABELS = 30
FLIGHTS = 10                 # to join, on the whiteboard
ANSWER_S = 30                # how long a click's answer stays there
CLICKS = ("join", "leave", "commit", "fly")


class View:
    """Map positions to the screen. ``tall_m``: how much it shows from bottom to top."""

    def __init__(self, center: Pos, tall_m: float) -> None:
        self.c, self.tall = center, tall_m
        self.k = SCREEN[1] / tall_m
        self.key = f"{center.x:.0f},{center.y:.0f},{tall_m:.0f}"

    def __call__(self, x: float, y: float) -> tuple[float, float]:
        return (y - self.c.y) * self.k, (x - self.c.x) * self.k

    def inside(self, u: float, v: float, margin: float = 0.0) -> bool:
        return abs(u) <= SCREEN[0] / 2 - margin and abs(v) <= SCREEN[1] / 2 - margin

    @property
    def box(self) -> tuple[float, float, float, float]:
        return -SCREEN[0] / 2, -SCREEN[1] / 2, SCREEN[0] / 2, SCREEN[1] / 2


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


def _lines(view: View, lines: list[list[tuple[float, float]]], least: float = 0.004) -> list[float]:
    """Polylines (map x, y) as the segments on the screen, flat; points closer than ``least`` are skipped."""
    out = []
    for ln in lines:
        pts = [view(x, y) for x, y in ln]
        last = pts[0] if pts else None
        for i, p in enumerate(pts[1:], 1):
            if i < len(pts) - 1 and math.hypot(p[0] - last[0], p[1] - last[1]) < least:
                continue
            seg = clip(last, p, view.box)
            if seg is not None and (seg[0], seg[1]) != (seg[2], seg[3]):
                out.append(seg)
            last = p
    return _flat(out)


def _strips(view: View, polys: list[list[tuple[float, float]]]) -> list[float]:
    """Polygons (map x, y) painted as horizontal strips: rectangles u0, v0, u1, v1, flat."""
    u_min, v_min, u_max, _ = view.box
    h = SCREEN[1] / ROWS
    rings = [[view(x, y) for x, y in p] for p in polys]
    out: list[tuple[float, ...]] = []
    for row in range(ROWS):
        v = v_min + (row + 0.5) * h
        for ring in rings:
            xs = sorted(u0 + (u1 - u0) * (v - v0) / (v1 - v0)
                        for (u0, v0), (u1, v1) in zip(ring, ring[1:] + ring[:1]) if (v0 > v) != (v1 > v))
            for a, b in zip(xs[::2], xs[1::2]):
                a, b = max(a, u_min), min(b, u_max)
                if b - a > 1e-4:
                    out.append((a, v - h / 2, b, v + h / 2))
    return _flat(_stack(out))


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
    for row in range(ROWS):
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
    """Who holds the ground, as far as the screen shows: the war map's stops MARGIN_M past the last objective."""
    if not pic.terrain:
        return pic.terrain
    half_x, half_y = SCREEN[1] / 2 / view.k, SCREEN[0] / 2 / view.k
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


def static_picture(pic: Picture, view: View, g: Geography | None) -> dict[str, Any]:
    """What's drawn as the room loads. ``fills`` and ``lines``: lists of {color, v}, in drawing order."""
    def ring(poly: list[dict[str, float]]) -> list[tuple[float, float]]:
        return [(p["x"], p["y"]) for p in poly]
    terr = ground(pic, view)
    fills = [{"color": "blue", "v": _strips(view, [ring(p) for p in terr.blue])},
             {"color": "red", "v": _strips(view, [ring(p) for p in terr.red])}] if terr else []
    lines = []
    if g is not None:
        fills.append({"color": "water", "v": _water(view, g)})
        lines.append({"color": "border", "v": _lines(view, [r + r[:1] for c in g.countries for p in c.polygons
                                                             for r in p[:1]])})
    lines.append({"color": "road", "v": _lines(view, [[(p.x, p.y) for p in ln.route] for ln in pic.th.links
                                                      if ln.kind == "road" and len(ln.route) > 1], 0.008)})
    if terr:
        lines.append({"color": "front", "v": _lines(view, [ring(p) for p in terr.front])})
    bases, labels = {Side.BLUE: [], Side.RED: [], Side.NEUTRAL: []}, []

    def label(name: str, u: float, v: float, big: bool) -> bool:
        """The name there, unless it would run into another or off the map."""
        size = 0.022 if big else 0.018
        half = len(name) * size * CHAR_W / 2
        if not (view.inside(u - half, v) and view.inside(u + half, v, 0.0)) or any(
                abs(u - q["u"]) < half + q["half"] and abs(v - q["v"]) < 0.024 for q in labels):
            return False
        labels.append({"t": name, "u": round(u, 4), "v": round(v, 4), "half": half, **({"big": True} if big else {})})
        return True
    for oid, os_ in pic.st.objectives.items():
        o = pic.th.objectives.get(oid)
        if o is None or o.type is not ObjectiveType.AIRBASE:
            continue
        u, v = view(o.pos.x, o.pos.y)
        if view.inside(u, v, 0.02):
            bases[os_.owner] += [round(u, 4), round(v, 4)]
            _ = label(o.name, u, v - 0.026, True) or label(o.name, u, v + 0.026, True)
    towns = sorted((o for o in pic.th.objectives.values() if o.type is ObjectiveType.CITY), key=lambda o: -o.priority)
    shown = 0
    for o in towns:
        u, v = view(o.pos.x, o.pos.y)
        if shown < MAX_TOWNS and label(o.name, u, v, False):
            shown += 1
    for q in labels:
        del q["half"]
    return {"view": view.key, "fills": [f for f in fills if f["v"]], "lines": [ln for ln in lines if ln["v"]],
            "bases": [{"color": c, "v": bases[s]} for s, c in
                      ((Side.BLUE, "base_blue"), (Side.RED, "base_red"), (Side.NEUTRAL, "base_none")) if bases[s]],
            "labels": labels}


def _kind(o: dict[str, Any]) -> str | None:
    """The screen's kind of symbol for a war map icon (its colour tells the side), or None."""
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
    if sym == "target" and o["color"] == YELLOW and "groups" not in o:   # not a bridge that's down
        return "battle"
    return None


def dots(route: list[tuple[float, float]], n: int) -> list[tuple[float, float]]:
    """At most n points evenly along a line."""
    legs = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(route, route[1:])]
    total = sum(legs)
    if total <= 0 or n < 2:
        return route[:1]
    out, i, gone = [], 0, 0.0
    for k in range(n):
        d = total * k / (n - 1)
        while i < len(legs) - 1 and gone + legs[i] < d:
            gone += legs[i]
            i += 1
        t = min(1.0, (d - gone) / legs[i]) if legs[i] else 0.0
        a, b = route[i], route[i + 1]
        out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def live_picture(pic: Picture, spec: dict[str, Any], view: View, answer: str = "") -> dict[str, Any]:
    """What moves: ``symbols`` (kind -> u, v, flat), ``labels`` and the ``text`` for the whiteboard with its ``buttons``, from
    the picture's war map ``spec`` (Picture.build)."""
    symbols: dict[str, list[float]] = {k: [] for k in POOL}
    labels: list[dict[str, Any]] = []

    def put(kind: str, u: float, v: float) -> bool:
        if not view.inside(u, v, 0.01) or len(symbols[kind]) >= 2 * POOL[kind]:
            return False
        symbols[kind] += [round(u, 4), round(v, 4)]
        return True

    def label(text: str, u: float, v: float) -> None:
        if len(labels) < LABELS and view.inside(u, v, 0.03):
            labels.append({"t": text, "u": round(u, 4), "v": round(v, 4)})

    mine = next((f for f in pic.st.flights.values() if pic.me and seat_of(f, pic.me) is not None), None)
    if mine is not None:
        gid = f"f:{mine.id}"
        plan = pic._plan(mine)
        for u, v in dots([view(p.x, p.y) for p, _, _ in plan], ROUTE_DOTS) if len(plan) > 1 else []:
            put("route", u, v)
        for i, (p, _, w) in enumerate(plan[1:], 1):
            u, v = view(p.x, p.y)
            label(WP_WORD.get(w.action or "", f"#{i}"), u, v + 0.025)   # never a bare number: see wrap
        tgt = next((o for o in spec["objects"] if o["kind"] == "icon" and o["sym"] == "target"
                    and gid in (o.get("groups") or ())), None)
        if tgt is not None:
            put("target", *view(tgt["x"], tgt["y"]))
    for o in spec["objects"]:
        if o["kind"] != "icon":
            continue
        kind = _kind(o)
        if kind is None or (o.get("groups") is not None and not o.get("detail")
                            and not (mine is not None and f"f:{mine.id}" in o["groups"])):
            continue
        u, v = view(o["x"], o["y"])
        if put(kind, u, v) and (kind == "air_player" or (kind == "sam_red" and "detail" not in o)):
            label(str(o.get("label") or ""), u, v + 0.03)
    text, buttons = briefing(pic, spec, mine, answer)
    return {"view": view.key, "symbols": {k: v for k, v in symbols.items() if v}, "labels": labels,
            "text": text, "buttons": buttons}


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


def briefing(pic: Picture, spec: dict[str, Any], mine: Any, answer: str = "") -> tuple[list[str], list[dict[str, Any]]]:
    """The text on the whiteboard: the answer to the last click, then the player's flight or the flights they can
    join, then the war. And its lines that can be clicked: ``n`` (from 1), ``k`` (the war map's button key), ``h`` (hint)."""
    out: list[str] = []
    buttons: list[dict[str, Any]] = []

    def add(text: str, indent: str = "", button: dict[str, Any] | None = None) -> None:
        if button and button["ok"] and button["key"]:
            buttons.append({"n": len(out) + 1, "k": button["key"], "h": button["label"]})
        out.extend(wrap(text, indent))

    now = hhmm(pic.st.clock + pic.off)
    for i, s in enumerate(spec["status"]):   # the clock to the second: it shows that the screen's alive
        add(s.replace(now, f"{now}:{int(pic.st.clock + pic.off) % 60:02d}", 1) if i == 0 else s)
    said = wrap(answer)[:2]   # always two lines, so what's below doesn't move under the pointer
    out += said + [""] * (2 - len(said))
    if mine is not None:
        pkg = pic.st.packages.get(mine.package_id)
        own = pic.own_target(mine, pkg)
        info = pic._flight_info(mine, pic.st.squadrons[mine.squadron_id],
                                own[1] if own else pic.target_name(pkg.target_id) if pkg else "")
        add(f"YOUR FLIGHT: {seat_name(mine, seat_of(mine, pic.me))}")
        for b in (pic.action_button(mine), pic.join_button(mine)):   # Commit or Fly, or why not yet; Leave
            if b is not None:
                add(("> " if b["ok"] else "") + b["label"], " ", b)
        for ln in info.split("\n"):
            add(ln.strip())
        for i, (_, eta, w) in enumerate(pic._plan(mine)[1:], 1):
            add(f"{i} {WP_WORD.get(w.action or '', 'WP'):<5}{hhmm(eta + pic.off)}  {round(w.alt_m / 0.3048, -2):,.0f} ft")
    else:
        joinable = [b for b in spec["flights"] if "takeoff_in" in b]
        add("FLIGHTS TO JOIN: click one" if joinable else "FLIGHTS TO JOIN")
        for b in joinable[:FLIGHTS]:
            f = pic.st.flights.get(b["select"].removeprefix("f:"))
            join = pic.join_button(f) if f is not None else None
            why = f"  ({join['label'].partition(': ')[2] or join['label']})" if join and not join["ok"] else ""
            add(b["label"].removesuffix(" seats") + why, " ", join)
        if not joinable:
            add(spec["flights_none"], " ")
    out += ["", "THE WAR"]
    for ln in spec["tabs"]["war"]:
        add(ln, " ")
    if spec["tabs"]["log"]:
        out += ["", "LATEST"]
        for ln in spec["tabs"]["log"][:4]:
            add(ln, " ")
    if len(out) > LINES:
        out = out[:LINES - 1] + ["..."]
    return out, [b for b in buttons if b["n"] < LINES]


class BriefingRoom:
    """The room in the missions, who's in it, and what its screen gets."""

    def __init__(self, engine: Engine) -> None:
        self.e = engine
        self.slot: str | None = None        # its slot in the loaded mission
        self.inside: set[int] = set()       # the players in it
        self.view: View | None = None
        self.geography: Geography | None = None
        self.sent_static: dict[int, str] = {}   # player -> what their static files hold
        self.sent_live: dict[int, float] = {}
        self.answers: dict[int, tuple[str, float]] = {}   # player -> their last click's answer, and until when
        self.waiting: set[int] = set()      # joined blue before the mission's slots were known
        self.busy = False
        self.warned = False
        self.measured = False               # the ground under it, this mission

    @property
    def on(self) -> bool:
        return bool(getattr(self.e.settings.server, "briefing_room", False))

    # ----- the mission -----

    def for_mission(self, theater_map: str) -> dict[str, Any] | None:
        """The patcher's ``room`` for a mission being built, or None (off, no spot on this map, or
        the mod isn't here: the mission wouldn't load)."""
        if not self.on:
            return None
        from tools.build_test_missions import SAVED_GAMES
        spot = SPOTS.get(theater_map.lower())
        mod = Path(SAVED_GAMES) / "Mods" / "aircraft" / ROOM_TYPE
        why = f"no spot for it on {theater_map}" if spot is None else f"the mod isn't in {mod}" if not mod.is_dir() else ""
        if why:
            if not self.warned:
                log.warning("ROOM no briefing room: %s", why)
            self.warned = True
            return None
        return {"name": GROUP, "type": ROOM_TYPE, "x": spot[0], "y": spot[1], "alt": spot[2]}

    def on_mission(self, groups: dict[str, list[dict[str, Any]]]) -> None:
        """A mission is loaded, with these Client groups: the room's slot, and the view for it."""
        units = groups.get(GROUP) or []
        self.slot = str(units[0].get("id")) if units and units[0].get("id") is not None else None
        self.inside.clear()
        self.measured = False
        self.view = None
        self.sent_static.clear()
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
                self.inside.add(pid)
                self.sent_live.pop(pid, None)
            elif pid in self.inside:
                self.inside.discard(pid)
                log.info("ROOM player %s has left", pid)
        elif kind in ("player_disconnect", "client_hello"):
            self.inside.discard(pid)
            self.waiting.discard(pid)
            self.sent_static.pop(pid, None)
            self.sent_live.pop(pid, None)
        elif kind == "client_web" and data.get("stage") == "room":
            log.info("ROOM player %s: %s", pid, data.get("detail"))
            if data.get("detail") == "joined":
                if self.slot is None:
                    self.waiting.add(pid)
                else:
                    self.e.background(self.joined(pid))
        elif kind == "client_click" and str(data.get("key") or "").startswith("room:"):
            what, _, gid = str(data["key"]).removeprefix("room:").partition(":")
            if pid in self.inside and what in CLICKS and gid.startswith("f:"):
                self.e.background(self.click(pid, data, what, gid.removeprefix("f:")))
        elif kind == "chat_command" and str(data.get("text") or "").lower().split()[:1] == ["room"]:
            self.e.background(self.enter(pid))

    async def click(self, pid: int, data: dict[str, Any], what: str, flight_id: str) -> None:
        """A line of the whiteboard clicked: the war map's button of that name, the answer on the board."""
        wm = self.e.warmap
        if wm is None:
            return
        if data.get("ucid"):
            wm.ucids[pid] = str(data["ucid"])
            if data.get("name"):
                wm.pilots[str(data["ucid"])] = str(data["name"])
        log.info("ROOM player %s clicks %s %s", pid, what, flight_id)
        await wm._safe(wm._join(pid, what, flight_id, show=False))
        if pid in self.inside and self.has_script(pid):
            await wm._safe(self.send(pid))   # now, not at the next tick

    def answer(self, pid: int, text: str) -> None:
        """What a player's button came to (Join, Commit ...): on the whiteboard for a while."""
        if pid in self.inside:
            self.answers[pid] = (text, self.e.warmap.clock() + ANSWER_S)

    def answered(self, pid: int) -> str:
        text, until = self.answers.get(pid, ("", 0.0))
        return text if self.e.warmap.clock() < until else ""

    async def joined(self, pid: int) -> None:
        """Just joined blue, the first time in this mission: into the room, where the map would have opened
        (the client script asks, version 45). Not with their ride due: that takes them to their jet."""
        ucid = self.e.warmap.ucids.get(pid) if self.e.warmap is not None else None
        rides = self.e.session.rides
        for f in self.e.state.flights.values():
            if ucid and f.committed and ucid in f.player_seats.values() and f.state is FlightState.PLANNED \
                    and f.spawn is not SpawnState.SPAWNED and self.e.state.clock >= f.takeoff_time - FLY_OPEN_S \
                    and rides.can_ride(pid):
                log.info("ROOM player %s: Fly is open for %s, so the ride instead", pid, f.callsign)
                return
        await self.enter(pid)

    async def enter(self, pid: int) -> None:
        """``-room``: a blue spectator into the room."""
        wm = self.e.warmap
        if self.slot is None:
            await wm.reply(pid, "There's no briefing room in this mission")
            return
        if not self.has_script(pid):
            await wm.reply(pid, f"The briefing room needs client script {ROOM_VERSION}")
            return
        if pid in self.inside:
            return
        slot = ""
        try:
            slot = await self.slot_of(pid)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("ROOM can't list the players: %s", e)
        if slot not in ("", "0"):
            await wm.reply(pid, "Leave your jet first")
            return
        await self.send(pid)   # what the screen loads with
        try:
            if not await self.sit(pid, self.slot):     # the first seat: a chair facing the screen (room_install)
                await wm.reply(pid, "DCS didn't let you into the briefing room: pick blue first, or take its slot there")
                return
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("ROOM moving player %s in failed: %s", pid, e)
            return
        await self.measure()

    async def slot_of(self, pid: int) -> str:
        """The player's slot as DCS has it now: the rides' own note can be the last mission's."""
        res = await self.e.hooks_call("players", {})
        return next((str(p.get("slot") or "") for p in as_list(res) if isinstance(p, dict) and p.get("id") == pid), "")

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
        v = self.e.warmap.viewers.get(pid)
        try:
            return v is not None and int(v.version or 0) >= ROOM_VERSION
        except (TypeError, ValueError):
            return False

    # ----- the screen -----

    def picture(self, pid: int) -> tuple[Picture, dict[str, Any]]:
        """The player's war map picture (their beliefs, their flight), and its spec."""
        wm = self.e.warmap
        pic = Picture(wm.st, wm.th, wm.side, magvar=wm.magvar, title=wm.title, news=wm.news, side_names=wm.side_names,
                      terrain=wm.terrain(), tod_offset=wm.tod_offset, weather=wm.wx_text() or wm.weather,
                      forecast=wm.forecast_text(), me=wm.ucids.get(pid), pilots=wm.pilots, flyable=wm.flyable(pid),
                      max_flight=wm.max_flight, intel=wm.intel, god_view=wm.god_for(pid),
                      ended=wm.victory.summary() if wm.victory is not None else None)
        return pic, pic.build()

    def message(self, pid: int) -> dict[str, Any]:
        """The next ``campaignRoom`` for the player: ``live``, and ``static`` if theirs is out of date."""
        pic, spec = self.picture(pid)
        if self.view is None:
            routes = [[p for p, _, _ in pic._plan(f)] for f in pic.st.flights.values()
                      if f.committed and f.squadron_id in pic.st.squadrons]
            self.view = choose_view(pic._centre(), routes)
        out = {"live": live_picture(pic, spec, self.view, self.answered(pid))}
        # Only what the static picture depends on: who holds what. Drawing it takes a while.
        held = sorted((oid, o.owner.name) for oid, o in pic.st.objectives.items())
        key = hashlib.sha1(json.dumps([self.view.key, held]).encode()).hexdigest()
        if self.sent_static.get(pid) != key:
            if self.geography is None:
                self.geography = load_geography(theater_dir(pic.th.map))
            out["static"] = static_picture(pic, self.view, self.geography)
            self.sent_static[pid] = key
        return out

    async def send(self, pid: int) -> None:
        msg = self.message(pid)
        self.sent_live[pid] = self.e.warmap.clock()
        try:
            await self.e.hooks_call("client_rpc", {"player_id": pid, "method": "campaignRoom", "args": [msg]})
        except (BridgeError, asyncio.TimeoutError):
            self.sent_static.pop(pid, None)
            raise
        if "static" in msg:
            log.info("ROOM sent player %s the screen (%.0f kB)", pid,
                     len(json.dumps(msg, separators=(",", ":"))) / 1000)

    async def tick(self) -> None:
        """Every ``map_live_s`` for the players in the room, ``map_refresh_s`` for the others who
        could walk in from the slot list."""
        if self.slot is None or self.busy or self.e.warmap is None:
            return
        cfg = self.e.settings.server
        now = self.e.warmap.clock()
        self.busy = True
        try:
            for pid in list(self.e.warmap.viewers):
                every = cfg.map_live_s if pid in self.inside else cfg.map_refresh_s
                if self.has_script(pid) and now - self.sent_live.get(pid, -math.inf) >= every - TICK_SLACK_S:
                    try:
                        await self.send(pid)
                    except Exception as e:  # noqa: BLE001 - the screen is an extra
                        self.sent_live[pid] = now
                        log.warning("ROOM screen for player %s failed: %s: %s", pid, type(e).__name__, e)
        finally:
            self.busy = False
