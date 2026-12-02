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
its tail on it (the static's board number). Parking is kept, not owned: one that stays on the ground
keeps its spot from mission to mission (``Airframe.stand``), but once it leaves the spot is free, and
whatever lands next may get it. The damaged go first, in the shelters (or, without one, on the
farthest spots);
a flight starting from parked spots takes those spots' airframes (``airframes_at``, ``take``).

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

from . import ground_crew as gc
from . import model_boxes
from . import ride as plan_ride
from .bridge import BridgeError
from .catalog import COUNTRY_FOR_SIDE
from .model import ON_BASE, AirframeState, FlightState, Pos, SpawnState
from .parking import MATCH_M, SHELTER, usable_spots
from .protocol import PREFIX_STATIC, as_list, parse_dcs_name, unit_name
from .seats import seat_name

if TYPE_CHECKING:
    from .rides import Rides
    from .server import Engine

log = logging.getLogger("campaign")

SHELTER_NEAR_M = 1000.0   # shelters this close to the jets come before the ramp
CREW_PARKED = 0.6         # this share of the squadron's parked jets have crew round them
MOVED_M = 3.0             # a jet this far from its spot is taxiing: its crew goes
LOOK_M = 60.0             # buildings this close to a jet are kept clear of (or it's in one: a shelter)
LANE = ((11.0, 3.5), (15.0, 3.5), (19.0, 3.5), (23.0, 3.5))   # (ahead of the jet's centre, radius): kept clear
NIGHT = (6.5, 18.5)       # hours of day: the night variants outside these


@dataclass
class Crew:
    """The ground crew round one jet."""
    names: list[str]
    pos: Pos                      # the jet's spot
    flight_id: str | None = None  # a flight's jet, or a parked one (None)
    unit: str | None = None       # the jet's DCS unit, watched for taxiing
    ride: bool = False            # a committed flight's jet (the ride's): its crew goes when the ride's done with it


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
                self.outlines[self.jet_key(fid, j.seat)] = self.jet_outline(j.type, j.pos, j.heading)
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
            self.lines[sq_id] = Line(sq_id, airbase, sq.aircraft_type, jets[0].heading, spots,
                                     base.net if base is not None else None)
            await self.clear_old(sq_id)
            await self.sync(sq_id)
            log.info("DRESS %s at %s: %d of %d aircraft parked (%d spots, %d shelters)", sq.name, airbase,
                     self.lines[sq_id].shown, sq.on_base(), len(spots),
                     sum(1 for s in spots if s.type == SHELTER))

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
            out.append(Spot(int(s["term"]), int(s["type"]), p, float(s.get("dist_rw") or 0.0)))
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
        for spot in [s for s in line.spots if s.static and not s.wreck and s.airframe not in keep]:
            await self.unpark(spot)
        shown = {s.airframe for s in line.spots if s.static and not s.wreck}
        todo = [a for a in want if a.n not in shown]
        if not todo:
            return
        free = await self.free_terms(line.airbase)
        open_ = [s for s in line.spots if not s.static and not s.wreck and s.term in free]
        todo.sort(key=lambda a: (a.state is not AirframeState.DAMAGED, a.n))   # the damaged into the shelters first
        for a in todo:
            if not open_:
                break
            spot = next((s for s in open_ if a.stand == (line.airbase, s.term)), None)
            # Not another's own spot, while there's another.
            others = {b.stand[1] for b in todo if b is not a and b.stand and b.stand[0] == line.airbase}
            mine = [s for s in open_ if s.term not in others] or open_
            if spot is None and a.state is AirframeState.DAMAGED:
                spot = next((s for s in mine if s.type == SHELTER), mine[-1])
            spot = spot or mine[0]
            if not await self.park(line, spot, a.n):
                break
            open_.remove(spot)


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
        h = plan_ride.parked_heading(line.net, spot.pos)
        static = {"name": name, "type": line.type, "category": "Planes", "x": spot.pos.x, "y": spot.pos.y,
                  "heading": line.heading if h is None else h, "livery_id": ""}
        if airframe is not None:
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
        self.outlines[key] = self.jet_outline(line.type, spot.pos, heading)
        if random.Random(zlib.crc32(key.encode())).random() < CREW_PARKED:
            await self.dress(key, line.type, spot.pos, heading, "parked", COUNTRY_FOR_SIDE[sq.side])
        spot.crew = key
        return True

    async def unpark(self, spot: Spot) -> None:
        if spot.crew is not None:
            await self.undress(spot.crew)
            self.outlines.pop(spot.crew, None)
            spot.crew = None
        name, spot.static, spot.airframe = spot.static, None, None
        if name is None:
            return
        try:
            await self.e.mission_call("remove_static", {"name": name})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DRESS removing %s: %s", name, e)

    async def tick(self) -> None:
        for sq_id in list(self.lines):
            await self.sync(sq_id)
        await self.crew_off()

    # ----- ground crew -----

    @staticmethod
    def jet_key(flight_id: str, seat: int) -> str:
        return f"crew_{flight_id}_{seat}"

    @staticmethod
    def jet_outline(kind: str, pos: Pos, heading: float) -> list[gc.Placed]:
        """A jet and the lane ahead of it, for spacing the crew."""
        fx, fy = math.cos(heading), math.sin(heading)
        lane = tuple((Pos(pos.x + fx * f, pos.y + fy * f), r) for f, r in LANE)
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
        items = gc.layout(crew, pos, heading, rng, night=self.night, taken=taken, buildings=buildings, shelter=shelter)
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
            self.outlines[self.jet_key(f.id, i)] = self.jet_outline(sq.aircraft_type, p, h)
        for i, name, p, h in jets:
            await self.dress(self.jet_key(f.id, i), sq.aircraft_type, p, h, "ready", COUNTRY_FOR_SIDE[sq.side],
                             f.id, name)

    async def crew_off(self) -> None:
        """A flight's crew goes jet by jet as they start to taxi, and all of it once the flight is
        gone from the ramp (taken off, gone to the AI, or out of DCS)."""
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
        """A parked aircraft destroyed: the squadron has lost it."""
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
