"""The player's airfield, busy around the ride (backlog item 49; item 44's airbase part).

**The rest of the squadron** (built first): when the session mission loads, each committed flight's
squadron parks the aircraft it has at home and isn't flying as statics on its base's parking, near
the flight's jets (hardened shelters within SHELTER_NEAR_M first, then the rest, nearest first), so the players ride past
their own squadron. The number is the campaign's: ``aircraft_ready`` and ``aircraft_damaged``, less
the committed flights' own jets (their stand-ins are those), at most ``[server] squadron_statics``.
It follows the squadron through the mission:

- an AI flight of the squadron starting on the ramp takes its squadron's spots first: the statics
  there go just before it spawns (``Engine.takeoff_for`` asks ``take``), so it starts up where
  its aircraft were parked;
- any other flight short of parking can have a dressing spot too (that static goes);
- aircraft coming home (recovered) are parked again; aircraft lost elsewhere go;
- a static destroyed costs the squadron that aircraft (from ready first, then damaged). Its wreck
  stays, and its spot stays taken, so losses show as empty spots.

The statics stay for the whole mission (cheap), so the line is still there when the flight comes
home. Statics are named ``st:<squadron id>#<n>``. Needs the ride's jets (``Rides.jets``): only with
``ride_to_jet``.
"""
from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import ride as plan_ride
from .bridge import BridgeError
from .catalog import COUNTRY_FOR_SIDE
from .model import FlightState, Pos, SpawnState
from .parking import MATCH_M, SHELTER, usable_spots
from .protocol import PREFIX_STATIC, as_list, parse_dcs_name, unit_name

if TYPE_CHECKING:
    from .rides import Rides
    from .server import Engine

log = logging.getLogger("campaign")

SHELTER_NEAR_M = 1000.0   # shelters this close to the jets come before the ramp


@dataclass
class Spot:
    term: int
    type: int
    pos: Pos
    dist_rw: float = 0.0
    static: str | None = None     # its static's name while one stands there
    wreck: bool = False           # its static was destroyed: the spot stays taken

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

    @property
    def st(self):
        return self.e.state

    @property
    def cap(self) -> int:
        return int(getattr(self.e.settings.server, "squadron_statics", 0) or 0)

    # ----- how many -----

    def wanted(self, sq_id: str) -> int:
        """The squadron's aircraft at home and not in a flight in DCS or waiting for its players."""
        sq = self.st.squadrons.get(sq_id)
        if sq is None:
            return 0
        waiting = sum(f.aircraft for f in self.st.flights.values()
                      if f.squadron_id == sq_id and f.committed and f.state is FlightState.PLANNED
                      and f.spawn is SpawnState.AGGREGATED)
        return max(0, min(self.cap, sq.aircraft_ready + sq.aircraft_damaged - waiting))

    # ----- the mission -----

    async def on_mission(self) -> None:
        """The session mission is loaded and the rides know its jets: each committed flight's
        squadron's line."""
        self.lines = {}
        if self.cap <= 0 or not self.rides.jets:
            return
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
                     self.lines[sq_id].shown, sq.aircraft_ready + sq.aircraft_damaged, len(spots),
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
        """As many statics as the squadron has aircraft at home: added on the best free spots,
        removed from the worst."""
        line = self.lines.get(sq_id)
        if line is None:
            return
        want = self.wanted(sq_id)
        if line.shown < want:
            free = await self.free_terms(line.airbase)
            for spot in [s for s in line.spots if not s.static and not s.wreck and s.term in free]:
                if line.shown >= want or not await self.park(line, spot):
                    break
        while line.shown > want:
            spot = next(s for s in reversed(line.spots) if s.static and not s.wreck)
            await self.unpark(spot)

    async def free_terms(self, airbase: str) -> set[int]:
        """The spots DCS has free now (a flight may have parked on one since)."""
        try:
            res = await self.e.mission_call("query", {"what": "parking", "airbase": airbase, "free_only": True})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DRESS parking at %s unknown: %s", airbase, e)
            return set()
        return {int(s["term"]) for s in as_list((res or {}).get("spots")) if isinstance(s, dict) and "term" in s}

    async def park(self, line: Line, spot: Spot) -> bool:
        sq = self.st.squadrons[line.squadron_id]
        name = unit_name(PREFIX_STATIC, line.squadron_id, line.next_n)
        line.next_n += 1
        h = plan_ride.parked_heading(line.net, spot.pos)
        try:
            await self.e.mission_call("spawn_static", {"country": COUNTRY_FOR_SIDE[sq.side], "static": {
                "name": name, "type": line.type, "category": "Planes", "x": spot.pos.x, "y": spot.pos.y,
                "heading": line.heading if h is None else h, "livery_id": ""}})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DRESS parking a %s at %s spot %d: %s", line.type, line.airbase, spot.term, e)
            return False
        spot.static = name
        return True

    async def unpark(self, spot: Spot) -> None:
        name, spot.static = spot.static, None
        if name is None:
            return
        try:
            await self.e.mission_call("remove_static", {"name": name})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DRESS removing %s: %s", name, e)

    async def tick(self) -> None:
        for sq_id in list(self.lines):
            await self.sync(sq_id)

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
        if sq.aircraft_ready > 0:
            sq.aircraft_ready -= 1
        elif sq.aircraft_damaged > 0:
            sq.aircraft_damaged -= 1
        log.info("DRESS %s's parked %s at %s destroyed: %d ready, %d damaged", sq.name, line.type, line.airbase,
                 sq.aircraft_ready, sq.aircraft_damaged)
        self.e.news(f"{sq.name} lost a parked {line.type} at {line.airbase}")

    # ----- parking for flights -----

    def reserved(self, airbase: str) -> dict[int, tuple[str, Spot]]:
        """The dressing's spots at the airbase with a static or a wreck: term -> (squadron id, spot)."""
        return {s.term: (sq_id, s) for sq_id, line in self.lines.items() if line.airbase == airbase
                for s in line.spots if s.static or s.wreck}

    def offer(self, airbase: str, squadron_id: str, free: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The spots a flight of ``squadron_id`` may start from, best first: its own squadron's
        parked aircraft's spots, then ``free`` (the usable free spots, best first) without the
        dressing's, then the other squadrons' dressing spots that are in ``free`` (so the type is
        known to fit). Wrecks are never offered."""
        mine = self.reserved(airbase)
        own = [s.as_dict() for sq_id, s in mine.values() if sq_id == squadron_id and s.static and not s.wreck]
        rest = [s for s in free if s.get("term") not in mine]
        others = [s for s in free if s.get("term") in mine and mine[s["term"]][0] != squadron_id
                  and not mine[s["term"]][1].wreck]
        return own + rest + others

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
