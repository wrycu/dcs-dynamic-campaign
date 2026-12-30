"""Home again: from the landing roll to the jet left on its stand (backlog item 70).

A players' jet that lands at one of the airfields is looked after to the end, each by itself:

1. **Slow enough to listen** (``SLOW_MS``): GROUND says which side to leave the runway (``way_off``), and to ask for taxi once it's
   clear. It has a stand by then, but its number waits for the taxi instructions: it's no use on the landing roll. The one it left from if that's free
   (its ground crew knows it), else the free one its type fits nearest its flight's others, or its squadron's parked
   aircraft. The stand is marked on the F10 map for its group, and its ground crew comes out: a crewman
   beyond it, waving the jet in, the rest beside it, clear of the wings (ground_crew.py "arrival").
2. **Off the runway, and asked** (by voice or F10; asked before that, as soon as it's off): the way there, the next few turns (``TURNS``) at a time as it gets to them, along DCS's own taxiways (taxinet.py), and drawn on the F10 map
   (for its side: DCS can't draw a line for one group). Somewhere else than the way it was given: the way from there.
3. **Shut down**: the crew's word about what's next for the jet (its turnaround, or repairs), the marks go, and the crew that waited
   sets to work: it's the one with the fuel and the weapons (Dressing.crew_home). A Humvee comes to take the player back to
   the briefing room (campaign/ride_home.py).
4. **The player leaves it**: DCS takes the jet away, and the squadron's own aircraft of that number is parked on the
   same spot in its place (Dressing.kept), turning round as it does, with the same crew.

While the player is still in the jet, its airframe isn't parked anywhere else (``sitting``), and nothing else of the
campaign's takes a stand it has given out, or the one a flight still flying left from (``held``). DCS's own AI parks where it likes.

GROUND says it on the radio too, and answers there (``request``), with campaign/departures.py's voice and ears; the crew chief isn't on the
radio. How the sortie went is never said here: players judge that themselves (item 57).
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import ride as plan_ride
from .bridge import BridgeError
from .catalog import COUNTRY_FOR_SIDE
from .ground_crew import HORNET_SPAN
from .model import MINOR_DAMAGE, REPAIR_S_PER_DAMAGE, TURNAROUND_S, FlightState, Pos, Side, SpawnState
from .seats import seat_name
from .taxi_brief import runways
from .taxinet import KEEP_DEG, TaxiNet, simplify

if TYPE_CHECKING:
    from .dressing import Dressing, Spot
    from .server import Engine

log = logging.getLogger("campaign")

SLOW_MS = 18.0            # 35 kt: rolling out, a hand free for the map
CLEAR_M = 45.0            # this far from every runway's centre line: off it
AT_FIELD_M = 6000.0       # a landing without a place's name: at an airfield this close
ON_STAND_M = 20.0         # a jet this close to a spot is on it
ASTRAY_M = 70.0           # this far from the way it was given: the way from here instead
AGAIN_S = 20.0            # at least this long between two ways (DCS's clock)
PARKED_M, PARKED_MS, PARKED_TICKS = 6.0, 0.5, 2   # this close to its spot's middle and this slow, this many times: it's parked
GONE_TICKS = 3            # its player out of the telemetry this many times: they've left it
TURN_DEG = 40.0           # a bend sharper than this is a turn to tell
WIGGLE_M, BEND_M = 12.0, 60.0
AHEAD_M = 40.0            # the way a jet sets off: this far along
ABOUT_DEG = 130.0         # the way starts behind the jet
ONTO_M = 8.0              # further than this from the taxiways, a jet has to turn on to one
ONE_TURN_M = 60.0          # onto the taxiway, and a turn the same way this soon: one turn
ROUND_M = 120.0           # the first turn's further off than this: which way the taxiway goes till then is told
NOSE_M = 10.0             # a jet faces the way it came these last metres
PASSED_M = 15.0           # on its way, a junction this near is one it's in already
TURNS = 4                 # this many told at a time
EXIT_S, EXIT_M = 6.0, 60.0   # an exit nearer than this (at the jet's speed; at least so far) comes too soon, if there's another
EXIT_LOOK_M = 250.0       # a taxiway that isn't CLEAR_M from the runway's centre line by then isn't a way off it
HARD_DEG, HARD_COST_M = 120.0, 1500.0   # an exit that turns back this far is worth this much more taxiing to avoid
BACK_COST_M = 3000.0      # and so is one whose way to the stand goes back over the runway
LAST_M = 90.0             # a turn this near the end is the one into the stand
MARK_ID, LINE_ID = 6200, 6600   # marks and lines on the F10 map: these plus the jet's place
LINE_MAX = 30             # lines for one jet's way, at most
PLACES = 40
STAND_TEXT_S, WAY_TEXT_S, CREW_TEXT_S = 25, 40, 25
FT, NM = 0.3048, 1852.0
COLOR = [1.0, 0.75, 0.1, 0.9]
NO_STAND = "no parking to give you: park where there's room."
PARKING = "marked on the F10 map"
POINTS = ("north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west")


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _brg(a: Pos, b: Pos) -> float:
    return math.degrees(math.atan2(b.y - a.y, b.x - a.x)) % 360


def _turn(a: float, b: float) -> float:
    """From heading ``a`` to ``b``: -180 to 180, right positive."""
    return (b - a + 180) % 360 - 180


def _off(p: Pos, way: list[Pos]) -> float:
    """How far ``p`` is from the way."""
    def one(a: Pos, b: Pos) -> float:
        dx, dy = b.x - a.x, b.y - a.y
        t = max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy or 1.0)))
        return math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy)
    return min((one(a, b) for a, b in zip(way, way[1:])), default=math.inf)


def feet(m: float) -> str:
    """A distance on the ground: "400 ft", "1.2 nm"."""
    return f"{m / NM:.1f} nm" if m >= 0.95 * NM else f"{max(100, round(m / FT / 100) * 100):,} ft"


def turns(way: list[Pos]) -> tuple[list[tuple[float, float]], float]:
    """The way's turns, (how far along it, degrees: right positive), and its length. DCS's taxiways bend in many short
    pieces and wiggle: wiggles under WIGGLE_M go first, then bends the same way within BEND_M of each other are one."""
    pts = simplify(way, WIGGLE_M)
    bends: list[list[tuple[float, float]]] = []
    at = 0.0
    for a, b, c in zip(pts, pts[1:], pts[2:]):
        at += _d(a, b)
        t = _turn(_brg(a, b), _brg(b, c))
        if bends and at - bends[-1][-1][0] <= BEND_M and t * bends[-1][-1][1] > 0:
            bends[-1].append((at, t))
        else:
            bends.append([(at, t)])
    found = [(sum(x * abs(t) for x, t in b) / (sum(abs(t) for _, t in b) or 1.0), sum(t for _, t in b)) for b in bends]
    return [(x, t) for x, t in found if abs(t) >= TURN_DEG], length(pts)


def rest_of(way: list[Pos], p: Pos) -> list[Pos]:
    """The way from ``p`` on, from the point of it nearest."""
    i = min(range(len(way) - 1), key=lambda i: _off(p, way[i:i + 2]))
    return [p, *way[i + 1:]]


def heading_in(way: list[Pos], other: float) -> float:
    """The way a jet faces that has taxied in along the way and stopped at its end (radians); ``other`` if it can't be told."""
    end = way[-1]
    back = next((p for p in reversed(way) if _d(p, end) >= NOSE_M), way[0])
    return math.radians(_brg(back, end)) if _d(back, end) > 1.0 else other


def length(way: list[Pos]) -> float:
    return sum(_d(a, b) for a, b in zip(way, way[1:]))


def directions(way: list[Pos], heading: float | None, to: str = "your parking", last: str = " into your parking",
               net: TaxiNet | None = None, pockets: bool = True, lead: bool = False) -> tuple[str, float]:
    """The way in words, for a jet at its start facing ``heading`` (degrees true), as far as the next TURNS turns: "left,
    right after 1,200 ft, left after 600 ft into the stand"; and how much of the way is left after them (0: all told). ``to``: what's
    at its end; ``last``: what a turn just before that is. With the taxiways (``net``) only the places it could go wrong are told
    (TaxiNet.choices, ``pockets``), not every bend (2026-12-29: five turns told where there was one fork);
    ``lead``: and which way the taxiway goes round before the first."""
    if len(way) < 2:
        return "", 0.0
    if net is not None:
        found, total = net.choices(way, pockets, PASSED_M if heading is None else 0.0, heading), length(way)
    else:
        found, total = turns(way)
    left = 0.0
    if len(found) > TURNS:
        found = found[:TURNS]
        left = total - found[-1][0]
    ahead = next((p for p in way[1:] if _d(way[0], p) >= AHEAD_M), way[-1])
    first = _turn(heading, _brg(way[0], ahead)) if heading is not None else 0.0
    parts = []
    if abs(first) >= ABOUT_DEG:
        parts.append("it's behind you, turn round")
    elif abs(first) >= TURN_DEG and (net is None or net.nearest(way[0])[3] > ONTO_M):
        parts.append(("right" if first > 0 else "left") + (" onto the taxiway" if net is not None else ""))
        if net is not None and found and found[0][0] <= ONE_TURN_M and found[0][1] * first > 0:
            found = found[1:]       # the same turn
    if lead and net is not None and heading is not None and not parts and (d := found[0][0] if found else length(way)) >= ROUND_M:
        # a long taxiway with nowhere to go wrong on it, but not where the jet's looking
        on = _turn(heading, _brg(*ride_out)) if len(ride_out := plan_ride.cut(way, d)[-2:]) > 1 else 0.0
        if TURN_DEG <= abs(on) <= ABOUT_DEG:
            parts.append(f"follow the taxiway round to the {'right' if on > 0 else 'left'}" + (", then" if found else ""))
    at = 0.0
    into = False
    for d, t in found:
        gap = d - at
        side = "right" if t > 0 else "left"
        if net is not None and abs(t) < KEEP_DEG:
            side = f"keep {side}"
        into = bool(last) and not left and total - d <= LAST_M
        parts.append((f"{side} after {feet(gap)}" if gap >= 50 else f"then {side}" if parts else side) + (last if into else ""))
        at = d
    if left:
        parts.append("more when you're there")
    elif not into:
        ahead_ = "follow the taxiway" if net is not None else "ahead"
        parts.append(f"{ahead_ if not parts else 'then'} {feet(total - at)} to {to}")
    return ", ".join(parts).replace("then, ", "then "), left


def way_off(net: TaxiNet, pos: Pos, heading: float, speed_ms: float, stand: Pos) -> tuple[str, bool] | None:
    """Which side a jet rolling out leaves the runway it's on ("left", "right"), and whether it has to turn round first (nothing
    ahead of it any more; the side's as it'll face then). By the exit with the least taxiing to its stand. None: it isn't on a
    runway, or no way off is known."""
    line = min(runways(net), key=lambda ln: _off(pos, list(ln)), default=None)
    if line is None or _off(pos, list(line)) >= CLEAR_M:
        return None
    a, b = line if abs(_turn(heading, _brg(*line))) <= 90 else line[::-1]
    size, course = _d(a, b) or 1.0, _brg(a, b)
    ux, uy = (b.x - a.x) / size, (b.y - a.y) / size

    def place(p: Pos) -> tuple[float, float]:       # along the runway from the jet, and off its centre line (right positive)
        return (p.x - pos.x) * ux + (p.y - pos.y) * uy, (p.y - a.y) * ux - (p.x - a.x) * uy

    def back_over(way: list[Pos]) -> bool:
        return any(_off(Pos(p.x + (q.x - p.x) * k / n, p.y + (q.y - p.y) * k / n), [a, b]) < CLEAR_M / 2
                   for p, q in zip(way, way[1:]) for n in (max(1, int(_d(p, q) / 10)),) for k in range(n + 1))
    exits: list[tuple[int, float, str]] = []         # 0 ahead, 1 ahead but soon, 2 behind; its cost; its side
    for e in net.edges:
        if e.runway:
            continue
        for n in {e.a, e.b}:
            if _off(net.nodes[n], [a, b]) > ONTO_M:
                continue
            line_ = net._on(e, n, EXIT_LOOK_M)
            clear = next((p for p in line_ if _off(p, [a, b]) >= CLEAR_M), None)
            if clear is None:
                continue
            try:
                way = net.route(clear, stand)
            except ValueError:
                continue
            along, off = place(net.nodes[n])[0], place(clear)[1]
            behind = along < ONTO_M
            when = 2 if behind else 1 if along < max(EXIT_M, speed_ms * EXIT_S) else 0
            bend = abs(_turn((course + 180) % 360 if behind else course, _brg(net.nodes[n], clear)))
            cost = abs(along) + length(way) + (HARD_COST_M if bend > HARD_DEG else 0.0) + (BACK_COST_M if back_over(way) else 0.0)
            exits.append((when, cost, "right" if (off > 0) != behind else "left"))
    if not exits:
        return None
    when, _, side = min(exits)
    return side, when == 2


@dataclass
class Arrival:
    """One players' jet, from its landing till its player has left it."""
    unit: str                         # its name in DCS ("Uzi 4-1"), which is what it's called
    group: str
    flight_id: str
    seat: int
    squadron_id: str
    type: str
    airbase: str
    frame: int | None = None          # its airframe
    ucid: str | None = None           # its player
    hdg: float | None = None          # the way it faces (degrees true)
    phase: str = "landed"             # "landed", "taxi" (it has its stand), "down" (shut down)
    spot: Spot | None = None
    heading: float = 0.0              # of an aircraft parked there (radians)
    way: list[Pos] = field(default_factory=list)
    way_at: float = -math.inf         # when it was given (DCS's clock)
    told_to: float = 0.0              # told as far as this much of the way being left
    pos: Pos | None = None
    missing: int = 0
    still: int = 0                    # stopped on its stand, this many ticks
    place: int = 0                    # its marks' ids
    drawn: int = 0                    # lines on the map
    marked: bool = False
    said_down: bool = False
    asked: bool = False               # for its way to the stand: it's told when it's off the runway
    speed: float = 0.0                # m/s
    spoken_at: float = -math.inf      # when GROUND last spoke to it (time.monotonic)

    @property
    def key(self) -> str:
        return f"crew_{self.flight_id}_arrival_{self.seat}"


class Arrivals:
    """Owned by the Dressing's Session; ticks just before the Dressing."""

    def __init__(self, engine: Engine, dressing: Dressing) -> None:
        self.e, self.dressing = engine, dressing
        self.homes: Any = None                             # the rides back (campaign/ride_home.py): set by the Session
        self.ground: Any = None                            # GROUND's voice (campaign/departures.py): set by it
        self.jets: dict[str, Arrival] = {}                 # unit -> it
        self.starts: dict[str, tuple[str, str, int]] = {}  # unit -> (its flight, airbase, the spot it left from)

    @property
    def st(self):
        return self.e.state

    # ---------- what the rest asks ----------

    def sitting(self, sq_id: str) -> set[int]:
        """The squadron's airframes whose players are home but still in them: there already, not to be parked again."""
        return {a.frame for a in self.jets.values() if a.squadron_id == sq_id and a.frame is not None}

    def given(self, airbase: str) -> set[int]:
        """The stands given out there."""
        return {a.spot.term for a in self.jets.values() if a.spot is not None and a.airbase == airbase}

    def held(self, airbase: str) -> set[int]:
        """The stands not to park anything on: given out, or left by a players' flight that's still flying."""
        out = self.given(airbase)
        for unit, (fid, at, term) in self.starts.items():
            f = self.st.flights.get(fid)
            if at == airbase and unit not in self.jets and f is not None and f.spawn is SpawnState.SPAWNED:
                out.add(term)
        return out

    # ---------- inputs ----------

    def on_mission(self) -> None:
        """A new mission: nobody in it has landed; where its players' jets are parked."""
        self.jets = {}
        rides = self.dressing.rides
        self.starts = {}
        for fid, jets in rides.jets.items():
            f = self.st.flights.get(fid)
            for j in jets:
                if f is not None and j.term is not None:
                    self.starts[j.unit] = (fid, rides.airbase(f), int(j.term))

    def on_event(self, data: dict[str, Any]) -> None:
        kind, unit = data.get("kind"), data.get("unit") or {}
        name = str(unit.get("name") or "")
        if kind == "land":
            self._landed(name, unit, data.get("place"))
            return
        a = self.jets.get(name)
        if a is None:
            return
        if kind == "engine_shutdown":
            a.phase = "down"
        elif kind in ("takeoff", "unit_killed"):   # a touch and go; or it's a wreck
            self._drop(a)

    def _landed(self, name: str, unit: dict[str, Any], place: Any) -> None:
        who = self.e.air.ident(name)
        f = self.st.flights.get(who[0]) if who else None
        if f is None or not who[1] or f.id not in self.e.air.client or name in self.jets or not unit.get("player"):
            return
        p = unit.get("pos")
        airbase = self._airbase(place, Pos(float(p["x"]), float(p["y"])) if isinstance(p, dict) else None)
        if airbase is None:
            log.info("HOME %s landed, but not at an airfield", name)
            return
        live = self.e.air.live.get(f.id)
        used = {a.place for a in self.jets.values()}
        sq = self.st.squadrons[f.squadron_id]
        self.jets[name] = Arrival(name, str(unit.get("group") or f.client_group or f.dcs_group), f.id, who[1], sq.id,
                                  sq.aircraft_type, airbase, self.e.air._frame(live, name) if live is not None else None,
                                  ucid=f.player_seats.get(who[1]),
                                  place=next((i for i in range(PLACES) if i not in used), 0))
        log.info("HOME %s landed at %s", name, airbase)

    def _airbase(self, place: Any, pos: Pos | None) -> str | None:
        fields = {n: Pos(float(ab["pos"]["x"]), float(ab["pos"]["y"])) for n, ab in (self.e.airbases or {}).items()
                  if not ab.get("category") and isinstance(ab.get("pos"), dict)}
        if place in fields:
            return str(place)
        near = min(fields, key=lambda n: _d(fields[n], pos), default=None) if pos is not None else None
        return near if near is not None and _d(fields[near], pos) <= AT_FIELD_M else None

    # ---------- the tick ----------

    async def tick(self) -> None:
        now = {str(p.get("name")): p for p in self.e.players if isinstance(p, dict) and isinstance(p.get("pos"), dict)}
        for a in list(self.jets.values()):
            p = now.get(a.unit)
            if p is None:
                a.missing += 1
                if a.missing >= GONE_TICKS:
                    await self._left(a)
                continue
            a.missing, a.pos = 0, Pos(float(p["pos"]["x"]), float(p["pos"]["y"]))
            hdg = a.hdg = float(p["hdg"]) if isinstance(p.get("hdg"), (int, float)) else None
            a.speed = float(p.get("spd") or 0.0)
            if a.phase == "landed" and a.speed <= SLOW_MS:
                await self._give(a)
            elif a.phase == "taxi":
                await self._guide(a, hdg)
                if a.spot is not None and self.homes is not None:
                    on = _d(a.pos, a.spot.pos) <= PARKED_M and float(p.get("spd") or 0.0) <= PARKED_MS
                    a.still = a.still + 1 if on else 0
                    if a.still == PARKED_TICKS:
                        self.homes.stopped(a.unit, a.pos, math.radians(hdg) if hdg is not None else a.heading)
            elif a.phase == "down" and not a.said_down:
                await self._down(a)

    async def _net(self, a: Arrival) -> TaxiNet | None:
        return (await self.dressing.rides.base_at(a.airbase)).net

    async def _give(self, a: Arrival) -> None:
        """Its stand, told and marked, and the crew out to it."""
        a.phase = "taxi"
        a.spot = await self._stand(a)
        if a.spot is None:
            log.info("HOME no stand free for %s at %s", a.unit, a.airbase)
            await self._say(a, NO_STAND, STAND_TEXT_S)
            return
        s = a.spot
        h = plan_ride.parked_heading(await self._net(a), s.pos)
        a.heading = h if h is not None else 0.0
        mine = self.starts.get(a.unit)
        back = ", where you left from" if mine is not None and mine[1:] == (a.airbase, s.term) else ""
        log.info("HOME %s: stand %s (spot %d) at %s", a.unit, s.name or "?", s.term, a.airbase)
        off = await self._exit(a)
        off = f"{off[:1].upper()}{off[1:]}"
        if a.asked:
            await self._say(a, f"welcome back. {off}. I'll have your taxi instructions when you're clear.", STAND_TEXT_S)
        else:
            await self._say(a, f"welcome back. {off}, then stop and request taxi.\nBy voice (\"Ground, {a.unit}, request taxi\") or F10 > Other > Ground. "
                               f"Your parking{back} is {PARKING}.", STAND_TEXT_S,
                            aloud=f"welcome back. {off}, then stop and request taxi.")
        a.marked = True
        await self._call("draw", {"id": MARK_ID + a.place, "audience": f"group:{a.group}", "shape": "mark", "read_only": True,
                                  "pos": {"x": s.pos.x, "y": s.pos.y}, "text": f"{a.unit}: {self._name(a)}"})
        d, sq = self.dressing, self.st.squadrons[a.squadron_id]
        d.outlines[a.key] = d.jet_outline(a.type, s.pos, a.heading, taxis=True)
        size = await self.e.type_size(a.type) if hasattr(self.e, "type_size") else None
        wide = max(0.0, (size.span - HORNET_SPAN) / 2) if size is not None else 0.0
        await d.dress(a.key, a.type, s.pos, a.heading, "arrival", COUNTRY_FOR_SIDE[sq.side], out_m=wide)
        await self._send_ride(a)

    @staticmethod
    def _name(a: Arrival) -> str:
        return f"stand {a.spot.name}" if a.spot is not None and a.spot.name else "your parking"

    def _where(self, a: Arrival) -> str:
        return f"{feet(_d(a.pos, a.spot.pos))} {POINTS[round(_brg(a.pos, a.spot.pos) / 45) % 8]} of you"

    async def _exit(self, a: Arrival) -> str:
        """How to leave the runway: "exit right when able"."""
        net = await self._net(a)
        if net is None or not net.edges:
            return "exit the runway when able"
        if a.pos is not None and all(_off(a.pos, [p, q]) >= CLEAR_M for p, q in runways(net)):
            return "keep clear of the runway"
        side = way_off(net, a.pos, a.hdg, a.speed, a.spot.pos) if a.hdg is not None and a.spot is not None else None
        log.info("HOME %s: off the runway: %s", a.unit, side)
        if side is None:
            return "exit the runway when able"
        return f"turn round when able, then exit {side[0]}" if side[1] else f"exit {side[0]} when able"

    async def request(self, unit: str, what: str) -> None:
        """A player's call to GROUND (departures.ASKS), about their jet: whatever they ask, it's the way to their stand they need. "again":
        what's left of the one they have; else the way from where they are, or once they're off the runway."""
        a = self.jets.get(unit)
        if a is None or a.phase == "down":
            return
        log.info("HOME %s asks: %s", unit, what)
        a.asked = True
        stand = self._name(a)
        if a.phase == "landed" or a.pos is None:
            await self._say(a, "slow down first, then I'll have your taxi instructions.", STAND_TEXT_S)
        elif a.spot is None:
            await self._say(a, NO_STAND, STAND_TEXT_S)
        elif _d(a.pos, a.spot.pos) <= ON_STAND_M:
            await self._say(a, f"you're at {stand}.", STAND_TEXT_S)
        elif what in ("again", "runway") and a.way and _off(a.pos, a.way) <= ASTRAY_M:
            words, a.told_to = directions(rest_of(a.way, a.pos), a.hdg, net=await self._net(a))
            await self._say(a, f"to {stand}: {words}.", WAY_TEXT_S)
        elif not await self._way(a, a.hdg):      # on a runway still, or there's no way known
            net = await self._net(a)
            if net is not None and net.edges and any(_off(a.pos, [p, q]) < CLEAR_M for p, q in runways(net)):
                await self._say(a, f"{await self._exit(a)}. I'll have your taxi instructions when you're clear.", STAND_TEXT_S)
            else:
                await self._say(a, f"taxi at your discretion. {stand[:1].upper()}{stand[1:]} is {self._where(a)}, {PARKING}.", STAND_TEXT_S)

    async def _send_ride(self, a: Arrival) -> None:
        """The Humvee that takes its player to the briefing room sets off to meet it."""
        if self.homes is None:
            return
        net, d = await self._net(a), self.dressing
        try:
            way = net.route(a.pos, a.spot.pos) if net is not None and net.edges else [a.pos, a.spot.pos]
        except ValueError:
            way = [a.pos, a.spot.pos]
        parked = [s.pos for line in d.lines.values() if line.airbase == a.airbase for s in line.spots if s.static]
        parked += [j.pos for js in d.rides.jets.values() for j in js if _d(j.pos, a.spot.pos) > PARKED_M]
        parked += [b.spot.pos for b in self.jets.values() if b is not a and b.spot is not None and b.airbase == a.airbase]
        self.homes.send(a.unit, a.group, a.ucid, a.type, a.spot.pos, heading_in(way, a.heading), a.airbase, self._side(a), way, parked)

    async def _stand(self, a: Arrival) -> Spot | None:
        """The one it left from, else the free one nearest its flight's others, its squadron's aircraft, or itself."""
        d = self.dressing
        jets = [j.pos for js in d.rides.jets.values() for j in js]
        mine = self.starts.get(a.unit)
        own = mine[2] if mine is not None and mine[1] == a.airbase else None
        try:
            spots = await d.spots_for(a.airbase, a.type, jets, (self.held(a.airbase) | set(d.reserved(a.airbase))) - {own})
        except (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as e:
            log.warning("HOME no parking known at %s: %s", a.airbase, e)
            return None
        spots = [s for s in spots if s.term != own or own not in self.given(a.airbase)]
        if not spots:
            return None
        if (left := next((s for s in spots if s.term == own), None)) is not None:
            return left
        near = [b.spot.pos for b in self.jets.values() if b is not a and b.flight_id == a.flight_id and b.airbase == a.airbase and b.spot]
        line = d.lines.get(a.squadron_id)
        if not near and line is not None and line.airbase == a.airbase:
            near = [s.pos for s in line.spots if s.static and not s.wreck]
        c = Pos(sum(p.x for p in near) / len(near), sum(p.y for p in near) / len(near)) if near else a.pos
        return min(spots, key=lambda s: _d(s.pos, c))

    async def _guide(self, a: Arrival, hdg: float | None) -> None:
        """Off the runway, and asked for: the way to its stand; again if it's gone another way."""
        if not a.asked or a.spot is None or _d(a.pos, a.spot.pos) <= ON_STAND_M:
            return
        t = self.e.model_t or 0.0
        if a.way and _off(a.pos, a.way) <= ASTRAY_M:
            rest = rest_of(a.way, a.pos)
            if a.told_to and length(rest) <= a.told_to:   # round the last turn it was told of
                words, a.told_to = directions(rest, None, net=await self._net(a))   # it's in that turn now
                await self._say(a, f"{words}.", WAY_TEXT_S)
            return
        if t - a.way_at >= AGAIN_S:
            await self._way(a, hdg)

    async def _way(self, a: Arrival, hdg: float | None) -> bool:
        """The way from where it is, told and drawn; False if there's none, or it's on a runway."""
        net = await self._net(a)
        if net is None or not net.edges or any(_off(a.pos, [p, q]) < CLEAR_M for p, q in runways(net)):
            return False
        try:
            way = net.route(a.pos, a.spot.pos)
        except ValueError:
            return False
        again, a.way, a.way_at = bool(a.way), way, self.e.model_t or 0.0
        words, a.told_to = directions(way, hdg, net=net, lead=True)
        log.info("HOME %s: %s: %s", a.unit, "another way" if again else "the way", words)
        await self._say(a, f"{'from there' if again else 'taxi'} to {self._name(a)}: {words}.",
                        WAY_TEXT_S, urgent=again)
        await self._draw(a)
        return True

    async def _down(self, a: Arrival) -> None:
        """Shut down: the crew has it from here."""
        a.said_down = True
        await self._unmark(a)
        sq = self.st.squadrons.get(a.squadron_id)
        frame = sq.airframe(a.frame) if sq is not None and a.frame is not None else None
        if not self._at_home(a) or frame is None:
            text = "we have the jet. Welcome back."
        elif frame.damage >= MINOR_DAMAGE:
            h = (TURNAROUND_S + frame.damage * REPAIR_S_PER_DAMAGE) / 3600
            text = f"we have the jet. {sq.tail(frame.n)} is hurt: about {f'{h / 24:.0f} days' if h >= 36 else f'{h:.0f} hours'} to repair it. Welcome back."
        else:
            text = f"we have the jet. Fuel, weapons and checks: {sq.tail(frame.n)} flies again in {TURNAROUND_S / 3600:.0f} hours. Welcome back."
        if self.homes is not None and self.homes.ready(a.unit, a.group, a.ucid, a.type, a.pos,
                                                       math.radians(a.hdg) if a.hdg is not None else a.heading, a.airbase, self._side(a)):
            text += "\nA Humvee takes you to the briefing room as soon as it's here. Not waiting for it: F10 > Other > Briefing room, or type -room."
        await self._say(a, text, CREW_TEXT_S, who="CREW CHIEF")

    async def _left(self, a: Arrival) -> None:
        """Its player is out of it, and DCS has taken it away: the squadron's aircraft stands there instead."""
        self.jets.pop(a.unit, None)
        self.starts.pop(a.unit, None)
        await self._clear(a)
        f = self.st.flights.get(a.flight_id)
        if a.pos is None or a.frame is None or not self._at_home(a) or f is None or f.state is FlightState.LOST:
            return
        await self.dressing.keep(a.squadron_id, a.frame, a.airbase, a.pos)

    def _at_home(self, a: Arrival) -> bool:
        sq = self.st.squadrons.get(a.squadron_id)
        return sq is not None and self.e.dcs_airbase(sq.base_id) == a.airbase

    def _side(self, a: Arrival) -> Any:
        sq = self.st.squadrons.get(a.squadron_id)
        return sq.side if sq is not None else Side.BLUE

    # ---------- to DCS ----------

    async def _call(self, op: str, data: dict[str, Any]) -> None:
        try:
            await self.e.mission_call(op, data)
        except (BridgeError, asyncio.TimeoutError) as e:   # they've left, or DCS has stopped
            log.warning("HOME %s failed: %s", op, e)

    async def _say(self, a: Arrival, text: str, seconds: int, who: str = "GROUND", urgent: bool = False, aloud: str = "") -> None:
        """``aloud``: what's said on the radio, if it's not the whole text."""
        await self._call("message", {"audience": f"group:{a.group}", "text": f"{who}: {a.unit}, {text}", "duration": seconds})
        if who == "GROUND" and self.ground is not None:
            a.spoken_at = time.monotonic()
            await self.ground.on_air(a.airbase, a.unit, a.unit, aloud or text, urgent)

    async def _draw(self, a: Arrival) -> None:
        """The way on the F10 map: thinned until it's few enough lines."""
        tol, pts = 4.0, a.way
        while len(pts) - 1 > LINE_MAX:
            pts, tol = simplify(a.way, tol), tol * 2
        side = self.st.squadrons[a.squadron_id].side.name.lower()
        ids = LINE_ID + a.place * LINE_MAX
        n, was = len(pts) - 1, a.drawn
        a.drawn = n
        await self._call("draw_batch", {"items": [
            {"id": ids + i, "audience": f"coalition:{side}", "shape": "line", "from": {"x": p.x, "y": p.y}, "to": {"x": q.x, "y": q.y},
             "color": COLOR} for i, (p, q) in enumerate(zip(pts, pts[1:]))]})
        if was > n:
            await self._call("undraw", {"ids": [ids + i for i in range(n, was)]})

    async def _clear(self, a: Arrival) -> None:
        """Its marks off the map, and the crew that waited for it off the stand, if it never came in."""
        await self._unmark(a)
        c = self.dressing.crews.get(a.key)
        if c is None or not c.home:
            await self.dressing.undress(a.key)
            self.dressing.outlines.pop(a.key, None)

    async def _unmark(self, a: Arrival) -> None:
        ids = [LINE_ID + a.place * LINE_MAX + i for i in range(a.drawn)] + ([MARK_ID + a.place] if a.marked else [])
        a.drawn, a.marked = 0, False
        if ids:
            await self._call("undraw", {"ids": ids})

    def _drop(self, a: Arrival) -> None:
        self.jets.pop(a.unit, None)
        if self.homes is not None:
            self.homes.flying_again(a.unit)
        self.e.background(self._clear(a))
