"""The player's airfield, busy around the ride (backlog item 49; item 44's airbase part).

**The rest of the squadron** (built first): when the session mission loads, each committed flight's
squadron parks the aircraft it has at home and isn't flying as statics on its base's parking, near
the flight's jets (hardened shelters within SHELTER_NEAR_M first, then the rest, nearest first), so the players ride past
their own squadron. The number is the campaign's: aircraft ready, turning round and damaged, less
the committed flights' own jets (their stand-ins are those), at most ``[server] squadron_statics``.
It follows the squadron through the mission:

- an AI flight of the squadron starting on the ramp takes its squadron's spots first: the statics
  there go just before it spawns (``Engine.takeoff_for`` asks ``take``), so it starts up where
  its aircraft were parked;
- which of the parked aircraft a flight takes, AI or players' (committed; ``Engine.takeoff_for``'s
  ``anywhere``), is random: the lead's, and the wingmen's beside it, so it isn't the same jets
  every time; the next session mission parks the squadron round a player flight's again;
- any other flight short of parking can have a dressing spot too (that static goes);
- aircraft coming home (recovered) are parked again; aircraft lost elsewhere go;
- a static destroyed costs the squadron that aircraft. Its wreck stays, and its spot stays taken,
  so losses show as empty spots.

Each parked jet is one of the squadron's airframes (campaign/model.py ``Airframe``, backlog item 9),
an uncontrolled AI aircraft, engines off, on its parking spot (``park``): so its tail shows as its
board number, which DCS ignores on a static (Run 60). One DCS won't make is a static. Parking is
kept, not owned: one that stays on the ground keeps its spot from mission to mission
(``Airframe.stand``), but once it leaves the spot is free, and whatever lands next may get it. The
damaged are parked first, in a shelter, or, with none free, on the open tarmac (the farthest spot);
a flight starting from parked spots takes those spots' airframes (``airframes_at``, ``take``). (Run
64 put them in hangars, on the ground there; the user: on parking spots instead, as aircraft.)
Each parked jet's crew is its airframe's state (``crew_for``): a turnaround's fuelling,
then arming, then checks; a repair crew, light or heavy by its damage; and about CREW_PARKED of the
ready ones a "parked" set. The crew changes as the state does (``tick``).

The statics stay for the whole mission (cheap), so the line is still there when the flight comes
home. Statics are named ``st:<squadron id>#<n>``.

**Every airfield near players** (backlog item 53): every other squadron with aircraft at home
is parked the same way at its airfield while a player (or one waiting at their jet) is within
``[server] parked_nm`` of it (``near``), on the spots its type fits (an E-3 or a KC-135 only
on big ones), grouped round the best free one. The aircraft go once every player is
``PARKED_OUT_M`` further off (never at a base with the players' jets on it); the line stays
(its wrecks, and the stands kept), and the aircraft come back when a player does. Flights from there take their parked airframes' spots as
the players' squadron's do. Ground crew where the players' own jets are, and at every other base
while a player is within ``[server] crew_nm`` of it (10 nm: close enough to see them), going once
they're all ``CREW_OUT_M`` further off (the object count).

The players' squadrons' lines need the ride's jets (``Rides.jets``): only with ``ride_to_jet``.

**Ground crew** (campaign/ground_crew.py; the sets were tried in Runs 51 and 52 with
tools/crew_mockup.py): round each of the committed flights' jets a set for a jet getting ready
("before start", "arming" or "fuelling"), and round about CREW_PARKED of the squadron's parked
jets a "parked" set, and round each jet of an AI flight held on the ramp before its take-off
(campaign/air_bubble.py, ``dress_flight``) a "ready" set. A jet inside a building (a hardened shelter) gets the "shelter" set, kept off
its walls; every item keeps off other buildings, the jets and each other, and out of a lane ahead
of every jet's nose (the ride's Humvee stops there and drives along the row, and the jets taxi out
that way). A seat's crew goes once its jet has moved MOVED_M, all of a flight's once it has taken
off or gone to the AI; a parked jet's goes with its static. Crew statics are named
``st:crew_<flight>_<seat>#<n>`` and ``st:crew_<squadron>_<spot>#<n>``.
"""
from __future__ import annotations

import asyncio
import logging
import math
import random
import zlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import ground_crew as gc
from . import model_boxes
from . import ride as plan_ride
from .bridge import BridgeError
from .bubble import nearest
from .catalog import COUNTRY_FOR_SIDE
from .damage import hit_news
from .model import ON_BASE, TURNAROUND_S, AirframeState, FlightState, Pos, SpawnState
from .parking import FIGHTER_SPOTS, MATCH_M, SHELTER, stand_name, usable_spots
from .payloads import UnknownPayload, dcs_payload
from .protocol import PREFIX_STATIC, as_list, group_name, parse_dcs_name, unit_name
from .seats import seat_name
from .wrecks import clear_of, wreck_at

if TYPE_CHECKING:
    from .rides import Rides
    from .server import Engine

log = logging.getLogger("campaign")

SHELTER_NEAR_M = 1000.0   # shelters this close to the jets come before the ramp
TURN_FUEL_S = 40 * 60     # a turnaround: fuelled for this long after it lands...
TURN_ARM_S = 60 * 60      # ...then armed for this long, then checked until it's ready
HEAVY_DAMAGE = 0.25       # from this much damage, a heavy repair crew
CREW_PARKED = 0.6         # this share of the squadron's ready parked jets have crew round them
CREW_OUT_M = 5 * 1852.0   # crew at a base not the players' goes once they're all this much beyond ``crew_nm``
OLD_PARKED = 4            # after an engine restart, parked aircraft up to this times the cap are looked for
MOVED_M = 3.0             # a jet this far from its spot is taxiing: its crew goes
TAXI_LOOK_M = 80.0        # taxiways this close to a jet are kept clear by its crew
LOOK_M = 60.0             # buildings this close to a jet are kept clear of (or it's in one: a shelter)
# A jet that will taxi (a flight's): the way its wings go too, from just ahead of them on out
# (the user, after Run 60: a toolbox cart beside the nose, where the wing would hit it). A parked
# jet that isn't going anywhere keeps no lane (its crew may block its own way out: bigger kit fits),
# but every crew keeps off the taxiways the others use (taxinet ``through``).
SWEEP = tuple((f, gc.HORNET_SPAN / 2 + 0.8) for f in (2.0, 6.0, 10.0, 14.0, 18.0, 22.0))
NIGHT = (6.5, 18.5)       # hours of day: the night variants outside these
NM = 1852.0
KEPT_M = 20.0             # a jet shut down this close to a spot was on it
HANDOVER_TICKS = 12       # its crew waits this long for the squadron's own aircraft to stand there instead
KEPT_MORE = 4             # this many jets come home beyond the cap are parked where they stopped
PARKED_OUT_M = 10 * NM    # a base's parked aircraft go once every player is this much beyond parked_nm
RETRY_S = 300.0           # a line DCS couldn't give parking for is tried again after this (campaign clock)


@dataclass
class Crew:
    """The ground crew round one jet."""
    names: list[str]
    pos: Pos                      # the jet's spot
    flight_id: str | None = None  # a flight's jet, or a parked one (None)
    unit: str | None = None       # the jet's DCS unit, watched for taxiing
    ride: bool = False            # a committed flight's jet (the ride's): its crew goes when the ride's done with it
    home: bool = False            # round a player's jet back from its sortie: goes when the jet moves or is gone
    group: str | None = None      # that jet's DCS group
    gone: int = 0                 # that jet out of DCS this many ticks: its player's left it


@dataclass
class Spot:
    term: int
    type: int
    pos: Pos
    dist_rw: float = 0.0
    static: str | None = None     # its jet's unit name while one stands there (a static's, or a parked aircraft's)
    group: str | None = None      # its parked aircraft's group (an uncontrolled AI aircraft), not a static
    wreck: bool = False           # its static was destroyed: the spot stays taken
    crew: str | None = None       # its ground crew's key (Dressing.crews) while it has one
    airframe: int | None = None   # the squadron's airframe its static is (Airframe.n)
    heading: float | None = None  # the way its jet faces (radians from north), as parked
    crew_set: str | None = None   # the crew set round it now (by its airframe's state: ``crew_for``)
    shut: bool = False            # nothing's parked here: the rides' only way to a stand goes past (``make_way``)
    name: str | None = None       # its stand's name as DCS shows it ("HS03"), if known

    def as_dict(self) -> dict[str, Any]:
        return {"term": self.term, "type": self.type, "pos": {"x": self.pos.x, "y": self.pos.y},
                "dist_rw": self.dist_rw}


@dataclass
class Line:
    """One squadron's parked aircraft at its base."""
    squadron_id: str
    airbase: str
    type: str
    heading: float                                    # fallback heading (radians) without taxiways
    spots: list[Spot] = field(default_factory=list)   # the spots it may use, best first
    net: Any = None                                   # the base's taxiways (headings)
    next_n: int = 1
    crew: bool = True                                 # ground crew round them (the players' bases; others' while a player is close)
    active: bool = True                               # parked now (a player near); else its aircraft are gone

    @property
    def shown(self) -> int:
        return sum(1 for s in self.spots if s.static and not s.wreck)


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


class Dressing:
    """The squadrons parked round the players' airfields (see the module docstring); owned by the
    Session, beside the rides."""

    def __init__(self, engine: Engine, rides: Rides) -> None:
        self.e = engine
        self.rides = rides
        self.lines: dict[str, Line] = {}   # squadron id -> its line in this mission
        self.crews: dict[str, Crew] = {}   # its model id (crew_<flight>_<seat>, crew_<squadron>_<spot>) -> crew
        self.outlines: dict[str, list[gc.Placed]] = {}   # jets, lanes and crew already there, by the same keys
        self.night = False
        self.boxes: dict[str, list[float]] | None = None
        # Players' jets shut down after landing: unit -> (flight, seat, DCS group).
        self.landed: dict[str, tuple[str, int, str]] = {}
        self.arrivals: Any = None              # campaign/arrivals.py: set by the Session
        # Aircraft home from a sortie, parked where they stopped: (squadron id, airframe) -> (airbase, spot's term).
        self.kept: dict[tuple[str, int], tuple[str, int]] = {}
        self.home_at: list[tuple[str, int, Pos]] = []   # AI aircraft shut down after landing: (squadron id, airframe, where)
        self.retry_at: dict[str, float] = {}   # squadron id -> when to try its line again (no parking known)

    @property
    def st(self):
        return self.e.state

    @property
    def cap(self) -> int:
        return int(getattr(self.e.settings.server, "squadron_statics", 0) or 0)

    # ----- how many -----

    def wanted(self, sq_id: str) -> int:
        """The squadron's aircraft at home and not in a flight in DCS or waiting for its players."""
        return len(self.wanted_frames(sq_id))

    def wanted_frames(self, sq_id: str) -> list[Any]:
        """The squadron's airframes to park: at home and not waiting for their players (a committed
        flight's own jets), at most ``cap``: those parked now first, then by number."""
        sq = self.st.squadrons.get(sq_id)
        if sq is None:
            return []
        waiting = [f for f in self.st.flights.values() if f.squadron_id == sq_id and f.committed
                   and f.state is FlightState.PLANNED and f.spawn is SpawnState.AGGREGATED]
        held = {n for f in waiting for n in f.airframes}
        if self.arrivals is not None:   # home, but its player's still in it: it's there already
            held |= self.arrivals.sitting(sq_id)
        home = [a for a in sq.parked() if a.n not in held]
        # A waiting flight without its airframes yet (held when the mission is built) will have ready ones.
        missing = sum(max(0, f.aircraft - len(f.airframes)) for f in waiting)
        ready = [a.n for a in home if a.state is AirframeState.READY]
        drop = set(ready[len(ready) - missing:]) if missing else set()
        home = [a for a in home if a.n not in drop]
        line = self.lines.get(sq_id)
        shown = {s.airframe for s in line.spots if s.static and not s.wreck} if line else set()
        # Those parked now stay; then those just home, where they stopped; then the damaged (being repaired: worth
        # seeing), then by number.
        kept = {n for s, n in self.kept if s == sq_id}
        home.sort(key=lambda a: (a.n not in shown, a.n not in kept, a.state is not AirframeState.DAMAGED, a.n))
        return home[:self.cap + min(KEPT_MORE, sum(1 for a in home if a.n in kept))]

    # ----- the mission -----

    async def on_mission(self) -> None:
        """The session mission is loaded and the rides know its jets: each committed flight's
        squadron's line."""
        self.lines, self.crews, self.outlines, self.retry_at = {}, {}, {}, {}
        self.kept, self.home_at, self.landed = {}, [], {}
        await self.time_of_day()
        if not self.rides.jets:
            await self.near()
            return
        for fid, jets in self.rides.jets.items():   # the flights' jets first: they're there anyway
            for j in jets:
                self.outlines[self.jet_key(fid, j.seat)] = self.jet_outline(j.type, j.pos, j.heading, taxis=True)
        if self.cap > 0:
            await self.park_lines()
            await self.near()
        for fid, jets in self.rides.jets.items():
            f = self.st.flights.get(fid)
            if f is None or f.spawn is SpawnState.SPAWNED:
                continue
            for j in jets:
                await self.dress(self.jet_key(fid, j.seat), j.type, j.pos, j.heading, "ready",
                                 COUNTRY_FOR_SIDE[self.st.squadrons[f.squadron_id].side], fid,
                                 seat_name(f, j.seat), ride=True)
        log.info("DRESS ground crew: %d jets, %d statics", len(self.crews), sum(len(c.names) for c in self.crews.values()))

    async def park_lines(self) -> None:
        jets_by_sq: dict[str, list[Any]] = {}
        for fid, jets in self.rides.jets.items():
            f = self.st.flights.get(fid)
            if f is not None:
                jets_by_sq.setdefault(f.squadron_id, []).extend(jets)
        for sq_id, jets in jets_by_sq.items():
            if sq_id not in self.st.squadrons:
                continue
            f = next(f for fid in self.rides.jets if (f := self.st.flights.get(fid)) and f.squadron_id == sq_id)
            airbase = self.rides.airbase(f)
            if not airbase:
                continue
            c = Pos(sum(j.pos.x for j in jets) / len(jets), sum(j.pos.y for j in jets) / len(jets))
            await self.add_line(sq_id, airbase, c, jets[0].heading, crew=True)

    def ride_bases(self) -> set[str]:
        """The airbases with the players' jets on them."""
        return {self.rides.airbase(f) for fid in self.rides.jets if (f := self.st.flights.get(fid)) is not None}

    async def add_line(self, sq_id: str, airbase: str, around: Pos | None, heading: float, crew: bool) -> Line | None:
        """The squadron's line at ``airbase``: the free spots its type fits, shelters within
        SHELTER_NEAR_M of ``around`` first, then nearest it (without ``around``: round the base's
        best free spot), not those of other lines there or the players' jets; and its aircraft
        parked."""
        sq = self.st.squadrons[sq_id]
        every_jet = [j.pos for jets in self.rides.jets.values() for j in jets]
        taken = {s.term for line in self.lines.values() if line.airbase == airbase for s in line.spots}
        try:
            spots = await self.spots_for(airbase, sq.aircraft_type, every_jet, taken)
        except (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as e:
            log.warning("DRESS no parking for %s at %s: %s", sq.name, airbase, e)
            self.retry_at[sq_id] = self.st.clock + RETRY_S
            return None
        if around is None and spots:
            best = min(spots, key=lambda s: (FIGHTER_SPOTS.index(s.type) if s.type in FIGHTER_SPOTS else 9,
                                             s.dist_rw))
            around = best.pos
        if around is not None:
            c = around
            spots.sort(key=lambda s: (not (s.type == SHELTER and _d(s.pos, c) <= SHELTER_NEAR_M), _d(s.pos, c)))
        spots = spots[:2 * self.cap]   # room for wrecks and spots taken by flights
        base = self.rides.bases.get(airbase)
        line = self.lines[sq_id] = Line(sq_id, airbase, sq.aircraft_type, heading, spots,
                                        base.net if base is not None else None, crew=crew)
        await self.clear_old(sq_id)
        await self.sync(sq_id)
        log.info("DRESS %s at %s: %d of %d aircraft parked (%d spots, %d shelters)", sq.name, airbase,
                 line.shown, sq.on_base(), len(spots), sum(1 for s in spots if s.type == SHELTER))
        return line

    def players_near(self) -> list[Any]:
        """Where the players are (and those waiting at their jets): the air bubble's observers."""
        bubble = getattr(self.e, "air_bubble", None)
        return list(getattr(bubble, "observers", None) or [])

    async def near(self) -> None:
        """Every squadron's line at its airfield while a player is within ``parked_nm`` of it, its
        aircraft gone once they're all ``PARKED_OUT_M`` further off (see the module docstring). One line put out at a
        time, the nearest first: each takes seconds, and the war waits for it (2026-12-29: 46 s for seven)."""
        reach = float(getattr(self.e.settings.server, "parked_nm", 0) or 0) * NM
        if self.cap <= 0 or reach <= 0:
            return
        players = self.players_near()
        crew_at = self.ride_bases()
        crew_reach = float(getattr(self.e.settings.server, "crew_nm", 0) or 0) * NM
        at = []
        for sq in self.st.squadrons.values():
            airbase = self.e.dcs_airbase(sq.base_id) if hasattr(self.e, "dcs_airbase") else sq.base_id
            pos = self.e.airbase_pos(airbase) if hasattr(self.e, "airbase_pos") else None
            if pos is not None:   # else off the map, or not a DCS airbase
                at.append((nearest(pos, players), sq, airbase))
        busy = False
        for d, sq, airbase in sorted(at, key=lambda x: x[0]):
            line = self.lines.get(sq.id)
            if line is not None and line.airbase != airbase:
                continue   # the players' line, elsewhere (it moved base): leave it
            if line is not None and airbase not in crew_at:   # crew while a player is close (``tick`` dresses them)
                if d <= crew_reach:
                    line.crew = True
                elif d > crew_reach + CREW_OUT_M:
                    line.crew = False
            if d <= reach:
                if line is None:
                    if not busy and sq.on_base() and self.retry_at.get(sq.id, -math.inf) <= self.st.clock:
                        busy = True
                        await self.add_line(sq.id, airbase, None, 0.0, crew=airbase in crew_at or d <= crew_reach)
                elif not line.active and not busy:
                    busy = True
                    await self.wake(line)
            elif (line is not None and line.active and d > reach + PARKED_OUT_M
                  and airbase not in crew_at):   # the players' jets are there: they'll be back
                await self.sleep(line)

    async def sleep(self, line: Line) -> None:
        """Nobody near: the line's aircraft and crew go (its spots, wrecks and stands are kept)."""
        for spot in [s for s in line.spots if s.static and not s.wreck]:
            await self.unpark(spot)
        line.active = False
        log.info("DRESS %s at %s: nobody near, its parked aircraft go", self.st.squadrons[line.squadron_id].name,
                 line.airbase)

    async def wake(self, line: Line) -> None:
        """A player near again: the line's free spots looked for again (flights may have taken some),
        its aircraft parked."""
        sq = self.st.squadrons[line.squadron_id]
        every_jet = [j.pos for jets in self.rides.jets.values() for j in jets]
        taken = {s.term for other in self.lines.values() if other is not line and other.airbase == line.airbase
                 for s in other.spots}
        have = {s.term for s in line.spots}
        try:
            fresh = await self.spots_for(line.airbase, sq.aircraft_type, every_jet, taken | have)
        except (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as e:
            log.warning("DRESS no parking for %s at %s: %s", sq.name, line.airbase, e)
            fresh = []
        if line.spots and fresh:
            c = line.spots[0].pos
            fresh.sort(key=lambda s: _d(s.pos, c))
        line.spots += fresh[:max(0, 2 * self.cap - sum(1 for s in line.spots if not s.wreck))]
        line.active = True
        await self.sync(line.squadron_id)
        log.info("DRESS %s at %s: a player near, %d of %d aircraft parked", sq.name, line.airbase, line.shown,
                 sq.on_base())

    async def spots_for(self, airbase: str, aircraft_type: str, jets: list[Pos], taken: set[int]) -> list[Spot]:
        """The airbase's free spots the type fits (as for ramp starts), away from the players' jets."""
        res = await self.e.mission_call("query", {"what": "parking", "airbase": airbase, "free_only": True})
        stands = size = None
        ab = (getattr(self.e, "airbases", None) or {}).get(airbase)
        if ab is not None and "id" in ab and hasattr(self.e, "stands_at"):
            stands = await self.e.stands_at(int(ab["id"]))
        if hasattr(self.e, "type_size"):
            size = await self.e.type_size(aircraft_type)
        out = []
        for s in usable_spots(clear_of(self.st.vehicle_wrecks, as_list((res or {}).get("spots"))), stands, size):
            p = Pos(float(s["pos"]["x"]), float(s["pos"]["y"]))
            if s.get("term") in taken or any(_d(p, j) < MATCH_M for j in jets):
                continue
            out.append(Spot(int(s["term"]), int(s["type"]), p, float(s.get("dist_rw") or 0.0),
                            name=stand_name(p, stands)))
        return out

    async def clear_old(self, sq_id: str) -> None:
        """Parked jets of this squadron left from before the engine restarted (same mission):
        statics, and aircraft (spots are re-parked during a mission, so their numbers run on)."""
        for n in range(1, OLD_PARKED * self.cap + 1):
            try:
                if n <= self.cap:
                    await self.e.mission_call("remove_static", {"name": unit_name(PREFIX_STATIC, sq_id, n)})
                await self.e.mission_call("despawn_group", {"group": group_name(PREFIX_STATIC, f"{sq_id}_parked{n}")})
            except (BridgeError, asyncio.TimeoutError):
                return

    # ----- keeping it in step -----

    async def sync(self, sq_id: str) -> None:
        """A static for each airframe at home (``wanted_frames``), and none for the rest: on its own
        spot from last time if that's free; a damaged one in a shelter (or on the farthest spot),
        the others on the best free spots."""
        line = self.lines.get(sq_id)
        if line is None or not line.active:
            return
        want = self.wanted_frames(sq_id)
        keep = {a.n for a in want}
        sq = self.st.squadrons[sq_id]
        for spot in [s for s in line.spots if s.static and not s.wreck and s.airframe not in keep]:
            await self.unpark(spot)
        shown = {s.airframe for s in line.spots if s.static and not s.wreck}
        todo = [a for a in want if a.n not in shown]
        if not todo:
            return
        free = await self.free_terms(line.airbase)
        # Not where a players' jet is coming back to, nor where another has just stopped.
        held = self.arrivals.held(line.airbase) if self.arrivals is not None else set()
        held |= {t for (s, n), (at, t) in self.kept.items() if at == line.airbase and (s, n) not in {(sq_id, a.n) for a in todo}}
        open_ = [s for s in line.spots if not s.static and not s.wreck and not s.shut and s.term in free and s.term not in held]
        todo.sort(key=lambda a: (a.state is not AirframeState.DAMAGED, a.n))   # the damaged into the shelters first
        for a in todo:
            if not open_:
                break
            spot = next((s for s in open_ if a.stand == (line.airbase, s.term)), None)
            # Not another's own spot, while there's another.
            others = {b.stand[1] for b in todo if b is not a and b.stand and b.stand[0] == line.airbase}
            mine = [s for s in open_ if s.term not in others] or open_
            if spot is None and a.state is AirframeState.DAMAGED:   # a shelter, or out of the way on the tarmac
                spot = next((s for s in mine if s.type == SHELTER), mine[-1])
            spot = spot or mine[0]
            if not await self.park(line, spot, a.n):
                break
            open_.remove(spot)


    def crew_for(self, sq_id: str, spot: Spot) -> str | None:
        """The crew set round a parked jet, by its airframe's state: turning round, its step
        (fuelling, arming, checks); damaged, a repair crew (heavy from HEAVY_DAMAGE); ready, a
        "parked" set round about CREW_PARKED of them (the same ones each time); else none."""
        sq = self.st.squadrons.get(sq_id)
        a = sq.airframe(spot.airframe) if sq is not None and spot.airframe is not None else None
        now = self.st.clock
        if a is not None and a.state is AirframeState.TURNING:
            done = TURNAROUND_S - max(0.0, (a.ready_at or now) - now)
            return "fuelling" if done < TURN_FUEL_S else "arming" if done < TURN_FUEL_S + TURN_ARM_S else "checks"
        if a is not None and a.state is AirframeState.DAMAGED:
            return "repair heavy" if a.damage >= HEAVY_DAMAGE else "repair light"
        key = f"crew_{sq_id}_{spot.term}"
        return "parked" if random.Random(zlib.crc32(key.encode())).random() < CREW_PARKED else None

    async def free_terms(self, airbase: str) -> set[int]:
        """The spots DCS has free now (a flight may have parked on one since)."""
        try:
            res = await self.e.mission_call("query", {"what": "parking", "airbase": airbase, "free_only": True})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DRESS parking at %s unknown: %s", airbase, e)
            return set()
        spots = [s for s in as_list((res or {}).get("spots")) if isinstance(s, dict) and "term" in s]
        return {int(s["term"]) for s in clear_of(self.st.vehicle_wrecks, spots)}

    async def park(self, line: Line, spot: Spot, airframe: int | None = None) -> bool:
        sq = self.st.squadrons[line.squadron_id]
        n = line.next_n
        name = unit_name(PREFIX_STATIC, line.squadron_id, n)
        line.next_n += 1
        h = plan_ride.parked_heading(line.net, spot.pos)
        heading = line.heading if h is None else h
        tail = sq.tail(airframe) if airframe is not None else None
        group: str | None = group_name(PREFIX_STATIC, f"{line.squadron_id}_parked{n}")   # an aircraft: its tail shows
        try:
            await self.e.mission_call("spawn_group", self.parked_aircraft(line, spot, group, name, heading, tail))
        except (BridgeError, asyncio.TimeoutError, KeyError, ValueError) as e:
            log.warning("DRESS a parked %s at %s spot %d as an aircraft: %s; a static instead", line.type,
                        line.airbase, spot.term, e)
            group = None
        if group is None:
            static = {"name": name, "type": line.type, "category": "Planes", "x": spot.pos.x, "y": spot.pos.y,
                      "heading": heading, "livery_id": ""}
            try:
                await self.e.mission_call("spawn_static", {"country": COUNTRY_FOR_SIDE[sq.side], "static": static})
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("DRESS parking a %s at %s spot %d: %s", line.type, line.airbase, spot.term, e)
                return False
        spot.static, spot.group, spot.airframe = name, group, airframe
        a = sq.airframe(airframe) if airframe is not None else None
        if a is not None:
            a.stand = (line.airbase, spot.term)
        key = f"crew_{line.squadron_id}_{spot.term}"
        heading = line.heading if h is None else h
        spot.heading = heading
        self.outlines[key] = self.jet_outline(line.type, spot.pos, heading)
        spot.crew = key
        self.take_over(key, spot)
        await self.recrew(line, spot)
        a = sq.airframe(airframe) if airframe is not None else None
        log.info("DRESS %s %s: %s, at %s (spot %d)%s", sq.name, sq.tail(airframe) if airframe is not None else "?",
                 self.state_text(a), f"stand {spot.name or '?'}" + (" (a shelter)" if spot.type == SHELTER else ""),
                 spot.term, f", {spot.crew_set} crew" if spot.crew_set else "")
        return True

    def take_over(self, key: str, spot: Spot) -> None:
        """The crew already round the jet its player has just left there: it carries on with the aircraft in its place."""
        old = next((k for k, c in self.crews.items() if c.home and c.gone and _d(c.pos, spot.pos) <= KEPT_M), None)
        if old is None:
            return
        c = self.crews.pop(old)
        c.home, c.unit, c.group, c.pos = False, None, None, spot.pos
        self.crews[key] = c
        self.outlines[key].extend(self.outlines.pop(old, [])[2:])
        spot.crew_set = "fuelling"

    def parked_aircraft(self, line: Line, spot: Spot, group: str, unit: str, heading: float,
                        tail: str | None) -> dict[str, Any]:
        """The ``spawn_group`` for a parked jet: one uncontrolled aircraft, engines off, clean, on
        its parking spot (DCS faces it as the spot does)."""
        sq = self.st.squadrons[line.squadron_id]
        ab = (getattr(self.e, "airbases", None) or {})[line.airbase]
        elev = float(ab.get("alt") or 0.0)
        try:
            payload = dcs_payload(line.type, "", 1.0)
        except UnknownPayload:
            payload = {"pylons": {}, "fuel_fraction": 1.0, "flare": 0, "chaff": 0, "gun": 100}
        u = {"name": unit, "type": line.type, "skill": "Average", "x": spot.pos.x, "y": spot.pos.y, "alt": elev,
             "alt_type": "BARO", "speed": 0, "heading": heading, "parking": spot.term, "payload": payload}
        if tail:
            u["onboard_num"] = tail
        point = {"x": ab["pos"]["x"], "y": ab["pos"]["y"], "alt": elev, "alt_type": "BARO", "speed": 0,
                 "type": "TakeOffParking", "action": "From Parking Area", "airdromeId": int(ab["id"])}
        return {"category": "airplane", "country": COUNTRY_FOR_SIDE[sq.side],
                "group": {"name": group, "task": "Nothing", "uncontrolled": True, "start_time": 0,
                          "route": {"points": [point]}, "units": [u]}}

    def state_text(self, a: Any) -> str:
        """An airframe's state for the log: "turning round, ready in 47 min", "damaged 50%, ready in 25 h"."""
        if a is None:
            return "?"
        if a.ready_at is None or a.state not in (AirframeState.TURNING, AirframeState.DAMAGED):
            return a.state.name.lower()
        m = max(0.0, a.ready_at - self.st.clock) / 60
        left = f"{m / 60:.0f} h" if m >= 90 else f"{m:.0f} min"
        what = "turning round" if a.state is AirframeState.TURNING else f"damaged {a.damage:.0%}"
        return f"{what}, ready in {left}"

    async def recrew(self, line: Line, spot: Spot) -> None:
        """The crew round a parked jet its airframe's state calls for now (``crew_for``)."""
        want = self.crew_for(line.squadron_id, spot) if line.crew else None
        if spot.crew is None or want == spot.crew_set:
            return
        sq = self.st.squadrons[line.squadron_id]
        if want is None:
            await self.undress(spot.crew)
        else:
            await self.dress(spot.crew, line.type, spot.pos, spot.heading or line.heading, want,
                             COUNTRY_FOR_SIDE[sq.side])
        spot.crew_set = want

    async def unpark(self, spot: Spot) -> None:
        if spot.crew is not None:
            await self.undress(spot.crew)
            self.outlines.pop(spot.crew, None)
            spot.crew = None
        name, group = spot.static, spot.group
        spot.static, spot.group, spot.airframe, spot.crew_set = None, None, None, None
        if name is None:
            return
        try:
            if group is not None:
                await self.e.mission_call("despawn_group", {"group": group})
            else:
                await self.e.mission_call("remove_static", {"name": name})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DRESS removing %s: %s", name, e)

    async def keep(self, sq_id: str, n: int, airbase: str, pos: Pos) -> None:
        """Airframe ``n`` stopped at ``pos`` after its sortie: once it's back with the squadron (``sync``), it's parked on
        that spot, so it stays where everybody saw it stop. Not on a spot: it's parked like any other."""
        line, sq = self.lines.get(sq_id), self.st.squadrons.get(sq_id)
        a = sq.airframe(n) if sq is not None else None
        if a is None or line is None or line.airbase != airbase:   # a line put away (nobody near) has it there next time
            return
        spot = min(line.spots, key=lambda s: _d(s.pos, pos), default=None)
        if spot is None or _d(spot.pos, pos) > KEPT_M:   # one the line doesn't use
            try:
                res = await self.e.mission_call("query", {"what": "parking", "airbase": airbase, "free_only": False})
                ab = (getattr(self.e, "airbases", None) or {}).get(airbase) or {}
                stands = await self.e.stands_at(int(ab["id"])) if "id" in ab and hasattr(self.e, "stands_at") else None
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("DRESS parking at %s unknown: %s", airbase, e)
                return
            every = [Spot(int(s["term"]), int(s["type"]), Pos(float(s["pos"]["x"]), float(s["pos"]["y"])),
                          float(s.get("dist_rw") or 0.0)) for s in as_list((res or {}).get("spots")) if isinstance(s, dict) and "term" in s]
            spot = min(every, key=lambda s: _d(s.pos, pos), default=None)
            if spot is None or _d(spot.pos, pos) > KEPT_M or spot.term in self.reserved(airbase):
                return
            spot.name = stand_name(spot.pos, stands)
            for other in self.lines.values():   # one line's only
                if other.airbase == airbase:
                    other.spots = [s for s in other.spots if s.term != spot.term]
            line.spots.insert(0, spot)
        if spot.static or spot.wreck:
            return
        a.stand = (airbase, spot.term)
        self.kept[(sq_id, n)] = a.stand
        log.info("DRESS %s %s stopped at stand %s (spot %d): it stays there", sq.name, sq.tail(n), spot.name or "?", spot.term)

    async def keep_home(self) -> None:
        """The AI's aircraft shut down after their sorties, kept where they stopped; and those gone flying again forgotten."""
        todo, self.home_at = self.home_at, []
        for sq_id, n, pos in todo:
            line = self.lines.get(sq_id)
            if line is not None:
                await self.keep(sq_id, n, line.airbase, pos)
        for sq_id, n in list(self.kept):
            sq = self.st.squadrons.get(sq_id)
            a = sq.airframe(n) if sq is not None else None
            if a is None or a.stand != self.kept[(sq_id, n)]:   # flying again, lost, or parked elsewhere
                del self.kept[(sq_id, n)]

    async def tick(self) -> None:
        await self.near()
        await self.keep_home()
        for sq_id in list(self.lines):
            await self.sync(sq_id)
            line = self.lines[sq_id]
            for spot in [s for s in line.spots if s.static and not s.wreck]:   # the crew as the state moves on
                await self.recrew(line, spot)
        await self.crew_home()
        await self.crew_off()

    # ----- ground crew -----

    @staticmethod
    def jet_key(flight_id: str, seat: int) -> str:
        return f"crew_{flight_id}_{seat}"

    @staticmethod
    def jet_outline(kind: str, pos: Pos, heading: float, taxis: bool = False) -> list[gc.Placed]:
        """A jet and the lane ahead of it, for spacing the crew; for one that will taxi (``taxis``),
        the lane is as wide as its wings."""
        fx, fy = math.cos(heading), math.sin(heading)
        lane = tuple((Pos(pos.x + fx * f, pos.y + fy * f), r) for f, r in SWEEP) if taxis else ()
        return [gc.jet_footprint(kind, pos, heading), gc.Placed("lane", "", pos, heading, lane)]

    async def time_of_day(self) -> None:
        try:
            info = await self.e.mission_call("query", {"what": "mission"})
            hour = float((info or {}).get("abs") or 43200) % 86400 / 3600
            self.night = not NIGHT[0] <= hour < NIGHT[1]
        except (BridgeError, asyncio.TimeoutError, TypeError, ValueError):
            self.night = False

    async def buildings(self, pos: Pos) -> list[Any]:
        if self.boxes is None:
            theatre = self.rides.theatre
            self.boxes = model_boxes.load(model_boxes.path_for(theatre)) if theatre else {}
        try:
            res = await self.e.mission_call("query", {"what": "footprints", "center": {"x": pos.x, "y": pos.y},
                                                      "radius": LOOK_M, "scenery_only": True})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DRESS buildings round %s unknown: %s", pos, e)
            return []
        return plan_ride.footprints((o for o in as_list((res or {}).get("found")) if isinstance(o, dict)), self.boxes)

    async def dress(self, key: str, kind: str, pos: Pos, heading: float, why: str, country: Any,
                    flight_id: str | None = None, unit: str | None = None, ride: bool = False, out_m: float = 0.0) -> None:
        """A crew set round the jet at ``pos``: picked and laid out the same way each time for ``key``. ``out_m``: ground_crew.layout."""
        await self.undress(key)
        if not getattr(self.e.settings.server, "ground_crew", False):
            return
        buildings = await self.buildings(pos)
        shelter = gc.shelter_of(pos, buildings)
        rng = random.Random(zlib.crc32(key.encode()))
        crew = gc.pick(rng, why, shelter=shelter is not None)
        taken = [p for k, ps in self.outlines.items() if k != key for p in ps] + self.outlines.get(key, [])[:2]
        items = gc.layout(crew, pos, heading, rng, night=self.night, taken=taken, buildings=buildings, shelter=shelter,
                          taxiways=self.taxiways(pos), out_m=0.0 if shelter else out_m)
        names = []
        for k, it in enumerate(items, 1):
            if wreck_at(self.st, it.type, it.pos):
                continue
            name = unit_name(PREFIX_STATIC, key, k)
            try:
                await self.e.mission_call("spawn_static", {"country": country, "static": {
                    "name": name, "type": it.type, "category": it.category, "x": it.pos.x, "y": it.pos.y,
                    "heading": it.heading}})
                names.append(name)
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("DRESS crew %s (%s): %s", name, it.type, e)
        self.crews[key] = Crew(names, pos, flight_id, unit, ride)
        self.outlines.setdefault(key, []).extend(items)
        log.info("DRESS %s: %s%s, %d items", key, crew.name, f" in {shelter.type}" if shelter else "", len(names))

    def taxiways(self, pos: Pos) -> list[tuple[Pos, Pos]]:
        """The taxiway segments near ``pos`` that aircraft taxi along (its base's network, from the
        rides), for the crew to keep off."""
        for base in self.rides.bases.values():
            net = getattr(base, "net", None)
            if net is not None and net.edges and net.nearest(pos, keep_off_runway=False)[3] < TAXI_LOOK_M:
                return net.through(pos, TAXI_LOOK_M)
        return []

    async def undress(self, key: str) -> None:
        c = self.crews.pop(key, None)
        if c is None:
            return
        for name in c.names:
            try:
                await self.e.mission_call("remove_static", {"name": name})
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("DRESS removing %s: %s", name, e)
        jet = self.outlines.get(key)
        if jet:
            self.outlines[key] = jet[:2]   # the jet and its lane stay while it's there

    def movable(self) -> list[set[str]]:
        """What can go if it's in a ride's only way (campaign/rides.py): the crews' kit, and the parked aircraft."""
        return [{n for c in self.crews.values() for n in c.names},
                {s.static for line in self.lines.values() for s in line.spots if s.static and not s.wreck}]

    async def make_way(self, names: list[str]) -> None:
        """These go; an aircraft's spot stays empty."""
        for spot in [s for line in self.lines.values() for s in line.spots if s.static in names and not s.wreck]:
            spot.shut = True
            await self.unpark(spot)
        for c in self.crews.values():
            for name in [n for n in c.names if n in names]:
                c.names.remove(name)
                try:
                    await self.e.mission_call("remove_static", {"name": name})
                except (BridgeError, asyncio.TimeoutError) as e:
                    log.warning("DRESS removing %s: %s", name, e)

    async def dress_flight(self, f: Any) -> None:
        """An AI flight held on the ramp before its take-off (campaign/air_bubble.py): a "ready" set
        round each of its jets, where DCS parked them."""
        try:
            res = await self.e.mission_call("query", {"what": "group", "group": f.dcs_group})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DRESS %s's jets unknown: %s", f.id, e)
            return
        sq = self.st.squadrons[f.squadron_id]
        units = [u for u in as_list((res or {}).get("units")) if isinstance(u, dict) and isinstance(u.get("pos"), dict)]
        jets = [(i, str(u.get("name")), Pos(float(u["pos"]["x"]), float(u["pos"]["y"])),
                 math.radians(float(u.get("hdg") or 0.0))) for i, u in enumerate(units, 1)]
        for i, _, p, h in jets:
            self.outlines[self.jet_key(f.id, i)] = self.jet_outline(sq.aircraft_type, p, h, taxis=True)
        for i, name, p, h in jets:
            await self.dress(self.jet_key(f.id, i), sq.aircraft_type, p, h, "ready", COUNTRY_FOR_SIDE[sq.side],
                             f.id, name)

    async def crew_home(self) -> None:
        """A fuelling crew round each player's jet shut down after its sortie (``on_event``), as
        long as the jet stays where it is (players leaving it take it away)."""
        for name, (fid, seat, group) in list(self.landed.items()):
            del self.landed[name]
            f = self.st.flights.get(fid)
            if f is None or not group:
                continue
            try:
                res = await self.e.mission_call("query", {"what": "group", "group": group})
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("DRESS %s's jets unknown: %s", fid, e)
                continue
            u = next((u for u in as_list((res or {}).get("units")) if isinstance(u, dict) and u.get("name") == name
                      and isinstance(u.get("pos"), dict)), None)
            if u is None:
                continue
            p, h = Pos(float(u["pos"]["x"]), float(u["pos"]["y"])), math.radians(float(u.get("hdg") or 0.0))
            key = f"crew_{fid}_home_{seat}"
            waited = f"crew_{fid}_arrival_{seat}"
            if key in self.crews or (waited in self.crews and self.crews[waited].home):   # told twice
                continue
            if waited in self.crews and _d(self.crews[waited].pos, p) <= KEPT_M:   # the crew that waited for it is the one
                c = self.crews[waited]
                c.unit, c.home, c.group, c.pos = name, True, group, p
                log.info("DRESS %s is in: the crew that waited has it", name)
                continue
            await self.undress(waited)     # it stopped somewhere else
            self.outlines.pop(waited, None)
            sq = self.st.squadrons[f.squadron_id]
            self.outlines[key] = self.jet_outline(sq.aircraft_type, p, h)
            await self.dress(key, sq.aircraft_type, p, h, "fuelling", COUNTRY_FOR_SIDE[sq.side])
            if key in self.crews:
                self.crews[key].unit, self.crews[key].home = name, True
                self.crews[key].group = group

    async def crew_off(self) -> None:
        """A flight's crew goes jet by jet as they start to taxi, and all of it once the flight is
        gone from the ramp (taken off, gone to the AI, or out of DCS). A crew round a player's jet
        home from its sortie goes when the jet moves or is gone."""
        for key, c in [(k, c) for k, c in self.crews.items() if c.home]:
            try:
                res = await self.e.mission_call("query", {"what": "group", "group": c.group})
            except (BridgeError, asyncio.TimeoutError):
                continue
            u = next((u for u in as_list((res or {}).get("units")) if isinstance(u, dict) and u.get("name") == c.unit), None)
            p = u.get("pos") if u else None
            c.gone = 0 if u else c.gone + 1
            if u is None and c.gone <= HANDOVER_TICKS:
                continue
            if not isinstance(p, dict) or math.hypot(float(p["x"]) - c.pos.x, float(p["y"]) - c.pos.y) > MOVED_M:
                log.info("DRESS %s has gone or moved: its crew goes", c.unit)
                await self.undress(key)
                self.outlines.pop(key, None)
        by_flight: dict[str, list[str]] = {}
        for key, c in self.crews.items():
            if c.flight_id is not None:
                by_flight.setdefault(c.flight_id, []).append(key)
        for fid, keys in by_flight.items():
            f = self.st.flights.get(fid)
            ride = any(self.crews[k].ride for k in keys)
            gone = (f is None or f.state not in (FlightState.PLANNED, FlightState.TAXI)
                    or (fid not in self.rides.jets if ride else f.spawn is not SpawnState.SPAWNED))
            if gone:
                for key in keys:
                    await self.undress(key)
                    self.outlines.pop(key, None)
                continue
            if f.spawn is not SpawnState.SPAWNED or not f.dcs_group:
                continue
            try:
                res = await self.e.mission_call("query", {"what": "group", "group": f.dcs_group})
            except (BridgeError, asyncio.TimeoutError):
                continue
            where = {str(u.get("name")): u.get("pos") for u in as_list((res or {}).get("units")) if isinstance(u, dict)}
            for key in keys:
                c = self.crews[key]
                p = where.get(c.unit or "")
                if isinstance(p, dict) and math.hypot(float(p["x"]) - c.pos.x, float(p["y"]) - c.pos.y) > MOVED_M:
                    log.info("DRESS %s is taxiing: its crew goes", c.unit)
                    await self.undress(key)

    def on_event(self, data: dict[str, Any]) -> None:
        """A parked aircraft destroyed: the squadron has lost it. A player's jet shut down after its
        sortie: a fuelling crew comes out to it (at the next ``tick``)."""
        if data.get("kind") == "engine_shutdown":
            name = str((data.get("unit") or {}).get("name") or "")
            who = self.e.air.ident(name) if hasattr(self.e, "air") else None
            f = self.st.flights.get(who[0]) if who else None
            live = self.e.air.live.get(f.id) if f is not None else None
            if f is not None and who[1] and live is not None and name in live.landed:
                if f.id in self.e.air.client:
                    self.landed[name] = (f.id, who[1], str((data.get("unit") or {}).get("group") or f.client_group or f.dcs_group or ""))
                    return
                n, p = self.e.air._frame(live, name), (data.get("unit") or {}).get("pos")
                if n is not None and isinstance(p, dict):
                    self.home_at.append((f.squadron_id, n, Pos(float(p["x"]), float(p["y"]))))
            return
        if data.get("kind") != "unit_killed":
            return
        name = (data.get("unit") or {}).get("name")
        parsed = parse_dcs_name(name)
        if parsed is None or parsed.prefix != PREFIX_STATIC or parsed.model_id not in self.lines:
            return
        line = self.lines[parsed.model_id]
        spot = next((s for s in line.spots if s.static == name and not s.wreck), None)
        if spot is None:
            return
        sq = self.st.squadrons[line.squadron_id]
        spot.wreck = True
        session = getattr(self.e, "session", None)
        if session is not None:   # and in the missions after
            session.wrecks.parked(sq, spot.pos, spot.heading if spot.heading is not None else line.heading)
        a = sq.airframe(spot.airframe) if spot.airframe is not None else None
        if a is not None and a.state in ON_BASE:
            sq.lose([a.n])
        else:
            sq.lose_on_base(1)
        log.info("DRESS %s's parked %s at %s destroyed: %d ready, %d turning round, %d damaged", sq.name, line.type,
                 line.airbase, sq.aircraft_ready, len(sq.aircraft_turning), sq.aircraft_damaged)
        hit_news(self.e, sq.side, f"{sq.name} lost a parked {line.type} at {line.airbase}")

    # ----- parking for flights -----

    def reserved(self, airbase: str) -> dict[int, tuple[str, Spot]]:
        """The dressing's spots at the airbase with a static or a wreck: term -> (squadron id, spot)."""
        return {s.term: (sq_id, s) for sq_id, line in self.lines.items() if line.airbase == airbase
                for s in line.spots if s.static or s.wreck}

    def flyable(self, squadron_id: str, spot: Spot) -> bool:
        """A static of the squadron's that a flight could fly: not a wreck, and its airframe ready
        (not being turned round or repaired)."""
        if not spot.static or spot.wreck:
            return False
        sq = self.st.squadrons.get(squadron_id)
        a = sq.airframe(spot.airframe) if sq is not None and spot.airframe is not None else None
        return a is None or a.state is AirframeState.READY

    def parked(self, airbase: str, squadron_id: str) -> list[dict[str, Any]]:
        """The spots of the squadron's aircraft parked at the airbase now that could fly (statics,
        not wrecks, ready), as the parking query gives spots: a player flight's jets are picked
        from these."""
        return [s.as_dict() for sq_id, s in self.reserved(airbase).values()
                if sq_id == squadron_id and self.flyable(sq_id, s)]

    def offer(self, airbase: str, squadron_id: str, free: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The spots a flight of ``squadron_id`` may start from, best first: its own squadron's
        parked aircraft's spots, then ``free`` (the usable free spots, best first) without the
        dressing's, then the other squadrons' dressing spots that are in ``free`` (so the type is
        known to fit). Wrecks are never offered."""
        mine = self.reserved(airbase)
        own = [s.as_dict() for sq_id, s in mine.values() if sq_id == squadron_id and self.flyable(sq_id, s)]
        rest = [s for s in free if s.get("term") not in mine]
        others = [s for s in free if s.get("term") in mine and mine[s["term"]][0] != squadron_id
                  and not mine[s["term"]][1].wreck]
        return own + rest + others

    def airframes_at(self, airbase: str, squadron_id: str, terms: list[int]) -> list[int]:
        """The squadron's airframes parked on these spots, in their order (a flight starting there
        flies them)."""
        line = self.lines.get(squadron_id)
        if line is None or line.airbase != airbase:
            return []
        by_term = {s.term: s.airframe for s in line.spots if s.static and not s.wreck and s.airframe is not None}
        return [by_term[t] for t in terms if t in by_term]

    async def take(self, airbase: str, terms: list[int]) -> None:
        """A flight starts on these spots: the dressing gives them up (their statics go first)."""
        for line in self.lines.values():
            if line.airbase != airbase:
                continue
            for spot in [s for s in line.spots if s.term in terms]:
                if spot.static:
                    log.info("DRESS %s spot %d to a flight: %s goes", airbase, spot.term, spot.static)
                    await self.unpark(spot)
                line.spots.remove(spot)
