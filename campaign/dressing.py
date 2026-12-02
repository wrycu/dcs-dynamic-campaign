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

Each static is one of the squadron's airframes (campaign/model.py ``Airframe``, backlog item 9):
its tail on it as its board number, which DCS ignores on a static (Run 60). Parking is kept, not owned: one that stays on the ground
keeps its spot from mission to mission (``Airframe.stand``), but once it leaves the spot is free, and
whatever lands next may get it. The damaged go first, in the shelters (or, without one, on the
farthest spots);
a flight starting from parked spots takes those spots' airframes (``airframes_at``, ``take``).
Damaged aircraft go in the airfield's maintenance hangars first (campaign/bays.py: bays inside
them, nose to the taxiway), then shelters, then the farthest spots; once repaired one leaves its bay
for the line. Each parked jet's crew is its airframe's state (``crew_for``): a turnaround's fuelling,
then arming, then checks; a repair crew, light or heavy by its damage; and about CREW_PARKED of the
ready ones a "parked" set. The crew changes as the state does (``tick``).

The statics stay for the whole mission (cheap), so the line is still there when the flight comes
home. Statics are named ``st:<squadron id>#<n>``. Needs the ride's jets (``Rides.jets``): only with
``ride_to_jet``.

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

from . import bays as bays_mod
from . import ground_crew as gc
from . import model_boxes
from . import ride as plan_ride
from .bridge import BridgeError
from .catalog import COUNTRY_FOR_SIDE
from .model import ON_BASE, TURNAROUND_S, AirframeState, FlightState, Pos, SpawnState
from .parking import MATCH_M, SHELTER, stand_name, usable_spots
from .protocol import PREFIX_STATIC, as_list, parse_dcs_name, unit_name
from .seats import seat_name

if TYPE_CHECKING:
    from .rides import Rides
    from .server import Engine

log = logging.getLogger("campaign")

SHELTER_NEAR_M = 1000.0   # shelters this close to the jets come before the ramp
BAY_LOOK_M = 3000.0       # hangars for the damaged this close to the squadron's line (the airfield, near enough)
BAY_CLEAR_M = 15.0        # not a bay this close to a parking spot or a flight's jet (a hangar with spots inside)
TURN_FUEL_S = 40 * 60     # a turnaround: fuelled for this long after it lands...
TURN_ARM_S = 60 * 60      # ...then armed for this long, then checked until it's ready
HEAVY_DAMAGE = 0.25       # from this much damage, a heavy repair crew
CREW_PARKED = 0.6         # this share of the squadron's ready parked jets have crew round them
BAY_TYPE = -1             # a Spot's type for a hangar bay (not one of DCS's Term_Types)
MOVED_M = 3.0             # a jet this far from its spot is taxiing: its crew goes
TAXI_LOOK_M = 80.0        # taxiways this close to a jet are kept clear by its crew
LOOK_M = 60.0             # buildings this close to a jet are kept clear of (or it's in one: a shelter)
# A jet that will taxi (a flight's): the way its wings go too, from just ahead of them on out
# (the user, after Run 60: a toolbox cart beside the nose, where the wing would hit it). A parked
# jet that isn't going anywhere keeps no lane (its crew may block its own way out: bigger kit fits),
# but every crew keeps off the taxiways the others use (taxinet ``through``).
SWEEP = tuple((f, gc.HORNET_SPAN / 2 + 0.8) for f in (2.0, 6.0, 10.0, 14.0, 18.0, 22.0))
NIGHT = (6.5, 18.5)       # hours of day: the night variants outside these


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


@dataclass
class Spot:
    term: int
    type: int
    pos: Pos
    dist_rw: float = 0.0
    static: str | None = None     # its static's name while one stands there
    wreck: bool = False           # its static was destroyed: the spot stays taken
    crew: str | None = None       # its ground crew's key (Dressing.crews) while it has one
    airframe: int | None = None   # the squadron's airframe its static is (Airframe.n)
    heading: float | None = None  # the way its jet faces (radians from north): a bay's, or as parked
    bay: str | None = None        # a hangar bay for the damaged (campaign/bays.py), not a DCS parking spot
    crew_set: str | None = None   # the crew set round it now (by its airframe's state: ``crew_for``)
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
        self.landed: dict[str, tuple[str, int]] = {}   # players' jets shut down after landing: unit -> (flight, seat)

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
        home = [a for a in sq.parked() if a.n not in held]
        # A waiting flight without its airframes yet (held when the mission is built) will have ready ones.
        missing = sum(max(0, f.aircraft - len(f.airframes)) for f in waiting)
        ready = [a.n for a in home if a.state is AirframeState.READY]
        drop = set(ready[len(ready) - missing:]) if missing else set()
        home = [a for a in home if a.n not in drop]
        line = self.lines.get(sq_id)
        shown = {s.airframe for s in line.spots if s.static and not s.wreck} if line else set()
        # Those parked now stay; then the damaged (being repaired: worth seeing), then by number.
        home.sort(key=lambda a: (a.n not in shown, a.state is not AirframeState.DAMAGED, a.n))
        return home[:self.cap]

    # ----- the mission -----

    async def on_mission(self) -> None:
        """The session mission is loaded and the rides know its jets: each committed flight's
        squadron's line."""
        self.lines, self.crews, self.outlines = {}, {}, {}
        if not self.rides.jets:
            return
        await self.time_of_day()
        for fid, jets in self.rides.jets.items():   # the flights' jets first: they're there anyway
            for j in jets:
                self.outlines[self.jet_key(fid, j.seat)] = self.jet_outline(j.type, j.pos, j.heading, taxis=True)
        if self.cap > 0:
            await self.park_lines()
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
        every_jet = [j.pos for jets in self.rides.jets.values() for j in jets]
        taken: set[int] = set()
        for sq_id, jets in jets_by_sq.items():
            sq = self.st.squadrons.get(sq_id)
            if sq is None:
                continue
            f = next(f for fid in self.rides.jets if (f := self.st.flights.get(fid)) and f.squadron_id == sq_id)
            airbase = self.rides.airbase(f)
            if not airbase:
                continue
            try:
                spots = await self.spots_for(airbase, sq.aircraft_type, every_jet, taken)
            except (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as e:
                log.warning("DRESS no parking for %s at %s: %s", sq.name, airbase, e)
                continue
            base = self.rides.bases.get(airbase)
            c = Pos(sum(j.pos.x for j in jets) / len(jets), sum(j.pos.y for j in jets) / len(jets))
            spots.sort(key=lambda s: (not (s.type == SHELTER and _d(s.pos, c) <= SHELTER_NEAR_M), _d(s.pos, c)))
            spots = spots[:2 * self.cap]   # room for wrecks and spots taken by flights
            taken.update(s.term for s in spots)
            bays = await self.bays_for(airbase, c, sq.aircraft_type, base.net if base is not None else None,
                                       [s.pos for s in spots] + every_jet, taken)
            spots += bays
            taken.update(s.term for s in bays)
            self.lines[sq_id] = Line(sq_id, airbase, sq.aircraft_type, jets[0].heading, spots,
                                     base.net if base is not None else None)
            await self.clear_old(sq_id)
            await self.sync(sq_id)
            log.info("DRESS %s at %s: %d of %d aircraft parked (%d spots, %d shelters)", sq.name, airbase,
                     self.lines[sq_id].shown, sq.on_base(), len(spots),
                     sum(1 for s in spots if s.type == SHELTER))

    async def bays_for(self, airbase: str, centre: Pos, aircraft_type: str, net: Any, clear_of: list[Pos],
                       taken: set[int]) -> list[Spot]:
        """Bays for the damaged in the maintenance hangars near the line (campaign/bays.py), as spots
        (a stable negative ``term`` each, from the bay's key), nearest first."""
        try:
            res = await self.e.mission_call("query", {"what": "footprints", "center": {"x": centre.x, "y": centre.y},
                                                      "radius": BAY_LOOK_M, "scenery_only": True,
                                                      "match": list(bays_mod.HANGAR_WORDS)})   # just those: not cut off
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DRESS hangars at %s unknown: %s", airbase, e)
            return []
        if self.boxes is None:
            theatre = self.rides.theatre
            self.boxes = model_boxes.load(model_boxes.path_for(theatre)) if theatre else {}
        fps = plan_ride.footprints((o for o in as_list((res or {}).get("found")) if isinstance(o, dict)), self.boxes)
        size = await self.e.type_size(aircraft_type) if hasattr(self.e, "type_size") else None
        length, span = (size.length, size.span) if size is not None else (gc.HORNET_LENGTH, gc.HORNET_SPAN)
        toward = (lambda p: net.nearest(p)[2]) if net is not None and getattr(net, "edges", None) else (lambda p: None)
        out = []
        for b in bays_mod.bays(fps, length, span, toward):
            term = -(zlib.crc32(b.key.encode()) % 1_000_000_000 + 1)
            if term in taken or any(_d(b.pos, q) < BAY_CLEAR_M for q in clear_of):
                continue
            out.append(Spot(term, BAY_TYPE, b.pos, heading=b.heading, bay=b.key))
        out.sort(key=lambda s: _d(s.pos, centre))
        if out:
            log.info("DRESS %s: %d bays for the damaged in %s", airbase, len(out),
                     ", ".join(sorted({s.bay.split("@")[0] for s in out if s.bay})))
        return out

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
        for s in usable_spots(as_list((res or {}).get("spots")), stands, size):
            p = Pos(float(s["pos"]["x"]), float(s["pos"]["y"]))
            if s.get("term") in taken or any(_d(p, j) < MATCH_M for j in jets):
                continue
            out.append(Spot(int(s["term"]), int(s["type"]), p, float(s.get("dist_rw") or 0.0),
                            name=stand_name(p, stands)))
        return out

    async def clear_old(self, sq_id: str) -> None:
        """Statics of this squadron left from before the engine restarted (same mission)."""
        for n in range(1, self.cap + 1):
            try:
                await self.e.mission_call("remove_static", {"name": unit_name(PREFIX_STATIC, sq_id, n)})
            except (BridgeError, asyncio.TimeoutError):
                return

    # ----- keeping it in step -----

    async def sync(self, sq_id: str) -> None:
        """A static for each airframe at home (``wanted_frames``), and none for the rest: on its own
        spot from last time if that's free; a damaged one in a shelter (or on the farthest spot),
        the others on the best free spots."""
        line = self.lines.get(sq_id)
        if line is None:
            return
        want = self.wanted_frames(sq_id)
        keep = {a.n for a in want}
        sq = self.st.squadrons[sq_id]
        for spot in [s for s in line.spots if s.static and not s.wreck and (
                s.airframe not in keep or (s.bay and not self._damaged(sq, s.airframe)))]:   # repaired: out of the hangar
            await self.unpark(spot)
        shown = {s.airframe for s in line.spots if s.static and not s.wreck}
        todo = [a for a in want if a.n not in shown]
        if not todo:
            return
        free = await self.free_terms(line.airbase) if any(not s.bay for s in line.spots) else set()
        open_ = [s for s in line.spots if not s.static and not s.wreck and (s.bay or s.term in free)]
        todo.sort(key=lambda a: (a.state is not AirframeState.DAMAGED, a.n))   # the damaged into the shelters first
        for a in todo:
            if not open_:
                break
            damaged = a.state is AirframeState.DAMAGED
            fits = [s for s in open_ if damaged or not s.bay]   # bays are for the damaged
            if not fits:
                continue
            spot = next((s for s in fits if a.stand == (line.airbase, s.term)), None)
            # Not another's own spot, while there's another.
            others = {b.stand[1] for b in todo if b is not a and b.stand and b.stand[0] == line.airbase}
            mine = [s for s in fits if s.term not in others] or fits
            if damaged and spot is not None and not spot.bay:   # a bay before its spot from last time
                spot = next((s for s in mine if s.bay), spot)
            if spot is None and damaged:   # a hangar, a shelter, or out of the way
                spot = next((s for s in mine if s.bay), None) or next((s for s in mine if s.type == SHELTER), None) \
                    or [s for s in mine if not s.bay][-1]
            spot = spot or mine[0]
            if not await self.park(line, spot, a.n):
                break
            open_.remove(spot)


    @staticmethod
    def _damaged(sq: Any, n: int | None) -> bool:
        a = sq.airframe(n) if n is not None else None
        return a is not None and a.state is AirframeState.DAMAGED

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
        return {int(s["term"]) for s in as_list((res or {}).get("spots")) if isinstance(s, dict) and "term" in s}

    async def park(self, line: Line, spot: Spot, airframe: int | None = None) -> bool:
        sq = self.st.squadrons[line.squadron_id]
        name = unit_name(PREFIX_STATIC, line.squadron_id, line.next_n)
        line.next_n += 1
        h = spot.heading if spot.bay else plan_ride.parked_heading(line.net, spot.pos)
        static = {"name": name, "type": line.type, "category": "Planes", "x": spot.pos.x, "y": spot.pos.y,
                  "heading": line.heading if h is None else h, "livery_id": ""}
        if airframe is not None:   # DCS ignores it on a static (Run 60: the livery's own numbers show)
            static["onboard_num"] = sq.tail(airframe)
        try:
            await self.e.mission_call("spawn_static", {"country": COUNTRY_FOR_SIDE[sq.side], "static": static})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DRESS parking a %s at %s spot %d: %s", line.type, line.airbase, spot.term, e)
            return False
        spot.static, spot.airframe = name, airframe
        a = sq.airframe(airframe) if airframe is not None else None
        if a is not None:
            a.stand = (line.airbase, spot.term)
        key = f"crew_{line.squadron_id}_{spot.term}"
        heading = line.heading if h is None else h
        spot.heading = heading
        self.outlines[key] = self.jet_outline(line.type, spot.pos, heading)
        spot.crew = key
        await self.recrew(line, spot)
        a = sq.airframe(airframe) if airframe is not None else None
        log.info("DRESS %s %s: %s, at %s (spot %d)%s", sq.name, sq.tail(airframe) if airframe is not None else "?",
                 self.state_text(a), f"a bay in {spot.bay.split('@')[0]}" if spot.bay else f"stand {spot.name or '?'}",
                 spot.term, f", {spot.crew_set} crew" if spot.crew_set else "")
        return True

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
        want = self.crew_for(line.squadron_id, spot)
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
        name, spot.static, spot.airframe, spot.crew_set = spot.static, None, None, None
        if name is None:
            return
        try:
            await self.e.mission_call("remove_static", {"name": name})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DRESS removing %s: %s", name, e)

    async def tick(self) -> None:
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
                    flight_id: str | None = None, unit: str | None = None, ride: bool = False) -> None:
        """A crew set round the jet at ``pos``: picked and laid out the same way each time for ``key``."""
        await self.undress(key)
        if not getattr(self.e.settings.server, "ground_crew", False):
            return
        buildings = await self.buildings(pos)
        shelter = gc.shelter_of(pos, buildings)
        rng = random.Random(zlib.crc32(key.encode()))
        crew = gc.pick(rng, why, shelter=shelter is not None)
        taken = [p for k, ps in self.outlines.items() if k != key for p in ps] + self.outlines.get(key, [])[:2]
        items = gc.layout(crew, pos, heading, rng, night=self.night, taken=taken, buildings=buildings, shelter=shelter,
                          taxiways=self.taxiways(pos))
        names = []
        for k, it in enumerate(items, 1):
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
        for name, (fid, seat) in list(self.landed.items()):
            del self.landed[name]
            f = self.st.flights.get(fid)
            group = f.client_group or f.dcs_group if f is not None else None
            if not group:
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
            if f is not None and who[1] and f.id in self.e.air.client and live is not None and name in live.landed:
                self.landed[name] = (f.id, who[1])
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
        spot.wreck = True
        sq = self.st.squadrons[line.squadron_id]
        a = sq.airframe(spot.airframe) if spot.airframe is not None else None
        if a is not None and a.state in ON_BASE:
            sq.lose([a.n])
        else:
            sq.lose_on_base(1)
        log.info("DRESS %s's parked %s at %s destroyed: %d ready, %d turning round, %d damaged", sq.name, line.type,
                 line.airbase, sq.aircraft_ready, len(sq.aircraft_turning), sq.aircraft_damaged)
        self.e.news(f"{sq.name} lost a parked {line.type} at {line.airbase}")

    # ----- parking for flights -----

    def reserved(self, airbase: str) -> dict[int, tuple[str, Spot]]:
        """The dressing's spots at the airbase with a static or a wreck: term -> (squadron id, spot)."""
        return {s.term: (sq_id, s) for sq_id, line in self.lines.items() if line.airbase == airbase
                for s in line.spots if s.static or s.wreck}

    def flyable(self, squadron_id: str, spot: Spot) -> bool:
        """A static of the squadron's that a flight could fly: not a wreck, and its airframe ready
        (not being turned round or repaired)."""
        if not spot.static or spot.wreck or spot.bay:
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
