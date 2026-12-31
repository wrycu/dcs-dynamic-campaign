"""The ride back: from a jet shut down on its stand to the briefing room (backlog item 70).

The ride out (campaign/rides.py) the other way round, for a player with the client script whose mission has the briefing
room:

1. **Landed, with a stand** (campaign/arrivals.py): a Humvee sets off from where that field's rides start, to wait beside the stand, off the
   jet's way in, on the side its nose will be: it taxies in the other way round than it left. If the jet could meet it on the way, it goes only as
   far as it's clear of the jet's way. Once the jet has stopped on its stand it drives slowly up to the nose, wherever that is by then, if it can
   get there, turning round if it must, well clear of the jet; else it stays where it waits. (No stand to give: it comes at shutdown.)
2. **The player gets out** by themselves once the jet's shut down and the Humvee's there (``BOARD_S``); before that by the group's F10 menu, by ``-room`` in the chat, or by picking spectators in DCS's own slot list. With the
   first two only their view leaves (client script 49): DCS takes a player's jet away the moment they leave its slot, so they keep it
   till they're at the briefing room, and the jet stays on its stand; the squadron's own aircraft takes its place then. The
   Humvee is put down again where it stands (at the jet's nose, if it hadn't got there), facing home: the client's view finds the newest
   vehicle first, and nobody's looking just then. The player's view goes into its front seat.
3. **Back** the way it came. At the end the player goes into the briefing room. If anything goes wrong on the way, they go straight there.

Taking another slot, or ``-room`` on the way, ends the ride. A rider counts as a player where the Humvee is, so the field stays alive
round them.
"""
from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import drive
from . import ride as plan_ride
from .bridge import BridgeError
from .catalog import COUNTRY_FOR_SIDE
from .model import Pos, Side
from .protocol import as_list
from .rides import debug_of, CLEAR_S, KMH, POS_S, SHELTER_LOOK_M, SPAWN_WAIT_S, VEHICLE, Ride, RideJet, Rider, Route, eye_for

if TYPE_CHECKING:
    from .room import BriefingRoom
    from .rides import Rides
    from .server import Engine

log = logging.getLogger("campaign")

IN_JET_VERSION = 49        # the client script's first version that rides back with its player still in the jet's slot
OUT_WAIT_S, OUT_TRIES = 0.5, 6   # out of the jet's slot at the end: DCS's player list agrees within this
KEY = "home:"              # the menu's keys: this and the jet's name
MAP_SHUT_S = 3600.0        # the map doesn't open by itself for this long, waiting for its player to get out
FETCH_WAIT_S = 3.0         # a Humvee that's just been put down gets its route this much later: DCS dropped one given at once
                           # (home test, 2026-12-28: it never moved)
BOARD_S = 8.0              # shut down this long, and the Humvee's there: into it
JET_MS = 13.0              # no jet taxis in faster than this (25 kt)
OFF_S = 15.0               # the Humvee's on its way this long after it's sent for, at the latest
AS_PLANNED_M, AS_PLANNED_DEG = 8.0, 30.0   # a jet this near where it was to stop: the way that was planned
HELD_M = 15.0              # held this close to where it was to wait: on from there
BESIDE_M = 60.0           # waiting this near the jet, it needn't come nearer
BY_JET_MS = 4.0           # no faster than this there: somebody's in the jet
NUDGE_S, NUDGES = 6.0, 4   # still where it started after this long: the route again, this many times
MOVED_M = 3.0
SETTLE_S = 10.0            # the view gets this long to get out of the jet and settle in the seat before it drives off
ROOM_S = 3.0               # in the room this long before the map's let go
FAILED = (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError, IndexError)


@dataclass
class Home:
    """One player's ride back."""
    jet: RideJet
    dcs_group: str                    # the jet's group: its menu
    pid: int
    ucid: str
    airbase: str
    side: Side
    ride: Ride
    way_in: list[Pos] = field(default_factory=list)      # the jet's, to its stand
    parked: list[Pos] = field(default_factory=list)      # the aircraft parked round it
    start: tuple[Pos, str] | None = None
    way: Route | None = None
    out: plan_ride.Leg | None = None  # to the jet
    planned_at: RideJet | None = None   # the jet as ``out`` has it
    mouth: float | None = None        # it's in a shelter, whose way out is this way (radians), however the jet faces
    waits: Pos | None = None          # beside the stand
    held_m: float = 0.0               # or this far along ``out``
    stopped: asyncio.Event = field(default_factory=asyncio.Event)   # the jet's where it stays: ``jet`` is right
    there: bool = False               # the Humvee's by its nose
    down_at: float | None = None      # shut down (the loop's clock)
    asked: bool = False               # taken out of it by itself, once
    back: plan_ride.Leg | None = None
    left_at: float = -math.inf        # when it left the start (the loop's clock)
    boarded: bool = False
    in_jet: bool = False              # riding with only their view: still in the jet's slot
    skip: bool = False                # -room on the way: straight there
    task: asyncio.Task | None = None


def reversed_leg(leg: plan_ride.Leg) -> plan_ride.Leg:
    """The same way back."""
    pts = list(reversed(leg.points))
    return plan_ride.Leg(pts[-1], pts, None)


def _heading(pts: list[Pos]) -> float:
    return math.atan2(pts[1].y - pts[0].y, pts[1].x - pts[0].x) if len(pts) > 1 else 0.0


class RidesHome:
    def __init__(self, engine: Engine, rides: Rides, room: BriefingRoom) -> None:
        self.e, self.rides, self.room = engine, rides, room
        self.homes: dict[str, Home] = {}      # the jet's name -> its player's ride

    def can(self, pid: int) -> bool:
        return self.rides.can_ride(pid) and self.room.slot is not None and self.room.has_script(pid)

    def riding(self, pid: int) -> bool:
        return any(h.pid == pid and h.boarded for h in self.homes.values())

    # ---------- the jet's home ----------

    def send(self, unit: str, dcs_group: str, ucid: str | None, kind: str, pos: Pos, heading: float, airbase: str, side: Side,
             way_in: list[Pos] | None = None, parked: list[Pos] | None = None) -> bool:
        """Its player's ride sets off to meet it at ``pos``, its stand. False: there's none for them."""
        roster = self.e.roster
        pid = next((p for p, u in roster.ucids.items() if ucid and u == ucid), None) if roster is not None else None
        if unit in self.homes:
            return False
        if pid is None or not self.can(pid):
            log.info("RIDE HOME %s: none: %s", unit, "its player isn't on the server" if pid is None else
                     f"player {pid} can't have one (client script, [server] ride_to_jet, or no room in this mission)")
            return False
        ride = Ride("", f"Ride home {unit}", key=f"{KEY}{unit}", label=f"{unit}'s ride back", boarding=False)
        h = Home(RideJet(0, unit, None, kind, pos, heading), dcs_group, pid, ucid, airbase, side, ride)
        ride.pos = pos
        h.way_in, h.parked = list(way_in or []), list(parked or [])
        self.homes[unit] = h
        self.rides.rides[ride.key] = ride
        h.task = asyncio.ensure_future(self._fetch(h))
        return True

    def stopped(self, unit: str, pos: Pos, heading: float) -> None:
        """The jet's on its stand, at ``pos``: the Humvee comes up to its nose."""
        h = self.homes.get(unit)
        if h is not None and not h.stopped.is_set():
            h.jet = RideJet(0, unit, None, h.jet.type, pos, heading)
            h.stopped.set()

    def ready(self, unit: str, dcs_group: str, ucid: str | None, kind: str, pos: Pos, heading: float, airbase: str, side: Side) -> bool:
        """It's shut down: its player's ride comes to the nose, from the start if it wasn't sent for. False: there's none for them."""
        if unit not in self.homes and not self.send(unit, dcs_group, ucid, kind, pos, heading, airbase, side):
            return False
        h = self.homes[unit]
        if h.down_at is not None:
            return False
        self.stopped(unit, pos, heading)
        h.down_at = asyncio.get_running_loop().time()
        self.e.background(self.rides.rpc(h.pid, "campaignRideSoon", MAP_SHUT_S))
        self.e.background(self._menu(dcs_group))
        return True

    async def _menu(self, group: str) -> None:
        items = [{"label": f"{u}: ride back to the briefing room", "key": KEY + u}
                 for u, h in self.homes.items() if h.dcs_group == group and h.down_at is not None and not h.boarded]
        try:
            await self.e.mission_call("menu", {"audience": f"group:{group}", "root": "Briefing room", "items": items})
        except (BridgeError, asyncio.TimeoutError) as e:   # the last of the group is out: it's gone
            log.info("RIDE HOME menu for %s: %s", group, e)

    async def _plan(self, h: Home) -> None:
        """The way from the start to the jet's nose, as the jet stands (or is to stand), and back."""
        base = await self.rides.base_at(h.airbase, [h.jet])
        await self.rides.ground(base, [h.jet])
        at = h.jet.pos
        inside = base.ground is not None and any(math.hypot(b.pos.x - at.x, b.pos.y - at.y) < SHELTER_LOOK_M + 40 and b.distance(at) == 0.0
                                                 for b in base.ground.buildings)
        h.mouth = plan_ride.parked_heading(base.net, at) if inside else None
        jet = self._nose(h)
        h.way = await self.rides.route(h.airbase, base, [jet], h.start[0] if h.start else None, {jet.unit}, away=False)
        h.start = h.start or (h.way.start, h.way.beside)
        h.out = h.way.legs[0]
        h.back, h.planned_at = reversed_leg(h.out), jet

    @staticmethod
    def _nose(h: Home) -> RideJet:
        """The jet, facing the way the Humvee has to come from: its nose, or out of its shelter."""
        return h.jet if h.mouth is None else RideJet(0, h.jet.unit, None, h.jet.type, h.jet.pos, h.mouth)

    async def _space(self, h: Home) -> drive.Space:
        """The ground with what stands on it by now, the jet too."""
        base = await self.rides.base_at(h.airbase, [h.jet])
        try:
            placed = await self.rides.placed(base, [self._nose(h)], {h.jet.unit})
        except (BridgeError, asyncio.TimeoutError):
            return h.way.space
        return await asyncio.to_thread(drive.Space, base.ground, placed.values(), h.way.space.clear)

    def _as_planned(self, h: Home) -> bool:
        p, j = h.planned_at, self._nose(h)
        return p is not None and math.hypot(p.pos.x - j.pos.x, p.pos.y - j.pos.y) <= AS_PLANNED_M \
            and math.cos(p.heading - j.heading) >= math.cos(math.radians(AS_PLANNED_DEG))

    async def _fetch(self, h: Home) -> None:
        """Out to the jet: to wait for it beside its stand, then up to its nose."""
        try:
            await self._plan(h)
            loop = asyncio.get_running_loop()
            while any(o is not h and o.airbase == h.airbase and loop.time() - o.left_at < CLEAR_S for o in self.homes.values()):
                await asyncio.sleep(POS_S)   # not on top of a wingman's
            h.left_at = loop.time()
            log.info("RIDE HOME %s: a Humvee from %s, %.0f m", h.jet.unit, h.start[1], h.out.length)
            await self._put(h, h.out.points[0], _heading(h.out.points))
            await asyncio.sleep(FETCH_WAIT_S)
            if not h.stopped.is_set():
                await self._meet(h)
            await h.stopped.wait()
            await self._to_nose(h)
            h.there = True
            log.info("RIDE HOME %s: waiting by the jet", h.jet.unit)
        except FAILED as e:
            log.warning("RIDE HOME %s: no Humvee out to it: %s %s", h.jet.unit, type(e).__name__, e)

    async def _meet(self, h: Home) -> None:
        """As near the stand as it can be without the jet coming across it."""
        jet, speed, space = self._nose(h), self._speed(), h.way.space
        others = [o.waits for o in self.homes.values() if o is not h and o.waits is not None]
        near = [b for b in space.ground.buildings if math.hypot(b.pos.x - jet.pos.x, b.pos.y - jet.pos.y) < SHELTER_LOOK_M + 40]
        spot = drive.wait_spot(space, jet.pos, jet.heading, plan_ride.out_of_shelter(jet.pos, jet.heading, near), h.way_in,
                               [*h.parked, *others], h.start[0])
        if spot is not None:
            try:
                leg = await asyncio.to_thread(drive.way, space, h.start[0], spot)
            except drive.NoWay:
                leg = None
            if leg is not None and not drive.faults(space, leg.points) \
                    and not (h.way_in and plan_ride.meets(leg.points, speed, h.way_in, JET_MS, OFF_S)):
                h.waits = spot
                log.info("RIDE HOME %s: it waits beside the stand, x %.0f y %.0f", jet.unit, spot.x, spot.y)
                await self._drive(h, leg, f"{jet.unit}'s stand (to wait for it)")
                return
        far = plan_ride.clear_until(h.out.points, h.way_in) if h.way_in else 0.0
        log.info("RIDE HOME %s: %s: it waits %.0f m along its way", jet.unit,
                 "no place to wait beside the stand" if spot is None else "the jet could meet it", far)
        if far >= HELD_M:
            h.held_m = far
            pts = plan_ride.cut(h.out.points, far)
            await self._drive(h, plan_ride.Leg(pts[-1], pts, 0), f"{jet.unit} (held clear of its way)")

    async def _to_nose(self, h: Home) -> None:
        """Up to the jet, whose player's still in it: only on a way that's clear for a Humvee facing as this one does. Without one it stays
        where it is, if that's beside the jet (2026-12-30: the jet had parked the other way round, and it turned round through it)."""
        here = h.ride.pos or h.out.points[0]
        beside = math.hypot(here.x - h.jet.pos.x, here.y - h.jet.pos.y) <= BESIDE_M
        try:
            leg, space = await self._last_leg(h, here)
            points = leg.points if h.ride.hdg is None else await asyncio.to_thread(drive.turn_round, space, here, h.ride.hdg, leg.points)
            why = "no room to turn round for it"
        except drive.NoWay as e:
            if not beside:
                raise
            points, why, space = None, str(e), await self._space(h)
        if points is not None:
            if await self._drive(h, plan_ride.Leg(leg.to, points, 0), f"{h.jet.unit} (to fetch its pilot)", space, [h.jet], beside):
                await self._way_back(h, space, leg.to)
            else:
                await self.e.mission_call("despawn_group", {"group": h.ride.group})     # it's put down again for its rider
            return
        log.info("RIDE HOME %s: it stays where it is, x %.0f y %.0f: %s", h.jet.unit, here.x, here.y, why)
        if beside:
            await self._way_back(h, space, here)

    async def _last_leg(self, h: Home, here: Pos) -> tuple[plan_ride.Leg, drive.Space]:
        """From where it is to the nose of the jet as it stands."""
        planned = self._as_planned(h)
        if not planned:
            await self._plan(h)
        jet, out = self._nose(h), h.out
        base = await self.rides.base_at(h.airbase, [jet])
        leg = None
        if h.waits is None:        # still on its way out: the rest of it
            pts = plan_ride.cut(out.points, h.held_m) if h.held_m else out.points[:1]
            if (planned or not h.held_m) and math.hypot(here.x - pts[-1].x, here.y - pts[-1].y) <= HELD_M:
                leg = plan_ride.Leg(out.to, [pts[-1], *out.points[max(1, len(pts) - 1):]], 0)
        elif h.way.space.line(here, out.to, None):
            leg = plan_ride.Leg(out.to, [here, out.to], 0)
        if leg is None or not await self.rides.still_clear(base, [jet], leg, h.way.space.clear, {jet.unit}):
            leg = (await self.rides.route(h.airbase, base, [jet], here, {jet.unit}, away=False)).legs[0]
        return leg, await self._space(h)

    async def _way_back(self, h: Home, space: drive.Space, here: Pos) -> None:
        """The way back from where it has come to stand."""
        if math.hypot(h.back.points[0].x - here.x, h.back.points[0].y - here.y) < 1.0:
            return
        try:
            h.back = await asyncio.to_thread(drive.way, space, here, h.start[0])
        except drive.NoWay:
            h.back = reversed_leg(h.out)

    async def _put(self, h: Home, at: Pos, heading: float) -> None:
        r = h.ride
        await self.e.mission_call("despawn_group", {"group": r.group})
        await self.e.mission_call("spawn_group", {"category": "ground", "country": COUNTRY_FOR_SIDE[h.side], "group": {
            "name": r.group, "task": "Ground Nothing",
            "units": [{"name": r.unit, "type": VEHICLE, "x": at.x, "y": at.y, "heading": heading, "skill": "Average", "playerCanDrive": False}],
            "route": {"points": drive.waypoints([at], self._speed())}}})
        r.spawned, r.pos = True, at

    def _speed(self) -> float:
        return float(getattr(self.e.settings.server, "ride_kmh", 50.0)) * KMH

    async def _drive(self, h: Home, leg: plan_ride.Leg, what: str, space: drive.Space | None = None, taken: list[RideJet] | None = None,
                     slowly: bool = False) -> bool:
        """False: it came too near the jet (``taken``: somebody's in it). ``slowly``: all of it beside the jet."""
        speed = min(self._speed(), BY_JET_MS) if slowly else self._speed()
        end = BY_JET_MS if taken else None
        space = space or h.way.space
        base = await self.rides.base_at(h.airbase, [h.jet])
        now = debug_of(h.airbase, base, Route(leg.points[0], h.start[1], [leg], space), [h.jet], speed)      # to replay (tools/ride_check.py)
        old = h.ride.debug or {"legs": [], "track": []}
        h.ride.debug = {**now, "home": True, "legs": old["legs"] + now["legs"], "track": old["track"]}
        route = {"group": h.ride.group, "points": drive.waypoints(leg.points, speed, end)}
        await self.rides.retry("set_route", route)
        await self.rides.draw_way(h.ride.key, h.side, [leg])
        nudge = asyncio.ensure_future(self._nudge(h, leg.points[0], route))
        try:
            return await self.rides.drive_leg(h.ride, leg, what, speed, space, taken or (), end)
        finally:
            nudge.cancel()

    async def _nudge(self, h: Home, start: Pos, route: dict[str, Any]) -> None:
        """Its route again while it hasn't set off."""
        for n in range(1, NUDGES + 1):
            await asyncio.sleep(NUDGE_S)
            p = h.ride.pos
            if p is not None and math.hypot(p.x - start.x, p.y - start.y) > MOVED_M:
                return
            log.info("RIDE HOME %s: the Humvee hasn't set off: its route again (%d)", h.jet.unit, n)
            try:
                await self.e.mission_call("set_route", route)
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("RIDE HOME %s: %s", h.jet.unit, e)

    # ---------- its player gets out ----------

    def ask(self, pid: int) -> bool:
        """``-room`` in the jet, or its menu: out of it and into the Humvee; on the way, straight to the room. False: not in a
        jet that's home."""
        h = next((h for h in self.homes.values() if h.pid == pid), None)
        if h is None or h.down_at is None or h.boarded and not h.in_jet:
            return False
        if h.boarded:
            self._skip(h)
        elif self._keeps_jet(pid):
            h.in_jet = True
            self.board(h)
        else:
            self.e.background(self._out(h))
        return True

    def _keeps_jet(self, pid: int) -> bool:
        v = self.e.roster.viewers.get(pid)
        try:
            return v is not None and int(v.version or 0) >= IN_JET_VERSION
        except (TypeError, ValueError):
            return False

    def _skip(self, h: Home) -> None:
        if not h.skip and h.task is not None and not h.task.done():
            h.skip = True
            h.task.cancel()

    async def _out(self, h: Home) -> None:
        try:
            res = await self.e.hooks_call("force_slot", {"player_id": h.pid, "side": 0, "slot": ""})
        except (BridgeError, asyncio.TimeoutError) as e:
            res = {"error": str(e)}
        if isinstance(res, dict) and res.get("ok"):
            self.rides.slot_of[h.pid] = ""
            self.board(h)
        else:
            log.warning("RIDE HOME %s: DCS didn't take player %s out of it: %s", h.jet.unit, h.pid, res)
            await self.rides.reply(h.pid, "DCS didn't let you out: pick spectators in the slot list instead")

    def board(self, h: Home) -> None:
        if h.boarded or self.homes.get(h.jet.unit) is not h:
            return
        h.boarded = True
        h.task = asyncio.ensure_future(self._home(h, h.task))
        self.e.background(self._menu(h.dcs_group))

    async def _back_clear(self, h: Home) -> bool:
        base = await self.rides.base_at(h.airbase, [h.jet])
        return await self.rides.still_clear(base, [h.jet], h.back, h.way.space.clear, {h.jet.unit})

    async def _home(self, h: Home, fetching: asyncio.Task | None) -> None:
        r, over = h.ride, False
        rider = Rider(h.pid, h.ucid, 0, 0)
        try:
            if fetching is not None and not fetching.done():   # not there yet: it's there now
                fetching.cancel()
                await asyncio.gather(fetching, return_exceptions=True)
            if not self._as_planned(h) or not await self._back_clear(h):
                await self._plan(h)
            log.info("RIDE HOME player %s from %s, %.0f m", h.pid, h.jet.unit, h.back.length)
            await self._put(h, h.back.points[0], _heading(h.back.points))
            await asyncio.sleep(SPAWN_WAIT_S)
            r.riders[h.pid] = rider
            rider.viewing = True
            await self.rides.rpc(h.pid, "campaignRide", {"unit": r.unit, "view": "seat", "eye": eye_for(0), "chase": [12, 5],
                                                         "look": True, "native": True, "home": True, "in_jet": h.in_jet})
            await self.rides.announce(r, f"{r.label} to the briefing room: about {max(1, round(h.back.length / self._speed() / 60))} min. "
                                         "Type -room to be there at once.")
            loop = asyncio.get_running_loop()
            until = loop.time() + SETTLE_S
            while loop.time() < until:
                await self.rides.send_pos(r)
                await asyncio.sleep(POS_S)
            await self._drive(h, h.back, "the briefing room", await self._space(h))
        except asyncio.CancelledError:
            if not h.skip:
                over = True
                raise
            log.info("RIDE HOME %s: the rest of the way skipped", h.jet.unit)
        except FAILED as e:
            log.warning("RIDE HOME %s: straight to the room: %s %s", h.jet.unit, type(e).__name__, e)
        finally:
            self.homes.pop(h.jet.unit, None)
            if not over:      # else it's another slot they've taken, or they've gone: call_off tidies up
                await self._arrive(h, rider)

    async def _arrive(self, h: Home, rider: Rider) -> None:
        rider.dropped = True
        await self.e.messages.clear_strip(h.pid)
        if h.in_jet and not await self._leave_jet(h):
            await self.rides.rpc(h.pid, "campaignRideStop", "DCS kept them in the jet")
            await self.rides.reply(h.pid, "DCS didn't let you out of the jet: pick spectators in the slot list, then type -room")
            await self._tidy(h)
            return
        await self.room.enter(h.pid)
        if h.pid not in self.room.inside and not await self._seated(h.pid):
            await self.rides.rpc(h.pid, "campaignRideStop", "no place in the briefing room")
        await self._tidy(h)
        log.info("RIDE HOME player %s is back", h.pid)

    async def _leave_jet(self, h: Home) -> bool:
        """Out of the jet's slot (DCS takes the jet away) into spectators, from where the room takes them."""
        try:
            res = await self.e.hooks_call("force_slot", {"player_id": h.pid, "side": 0, "slot": ""})
            if not (isinstance(res, dict) and res.get("ok")):
                return False
            self.rides.slot_of[h.pid] = ""
            for _ in range(OUT_TRIES):
                if await self.room.slot_of(h.pid) in ("", "0"):
                    return True
                await asyncio.sleep(OUT_WAIT_S)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("RIDE HOME %s: player %s not out of it: %s", h.jet.unit, h.pid, e)
        return False

    async def _seated(self, pid: int) -> bool:
        """In the room by DCS's own word: its event may not have come yet."""
        try:
            return self.room.is_slot(await self.room.slot_of(pid))
        except (BridgeError, asyncio.TimeoutError):
            return False

    async def _tidy(self, h: Home) -> None:
        self.rides.rides.pop(h.ride.key, None)
        try:
            await self.rides.draw_way(h.ride.key, h.side, [])
            await self.e.mission_call("despawn_group", {"group": h.ride.group})
        except (BridgeError, asyncio.TimeoutError):
            pass
        await asyncio.sleep(ROOM_S)
        await self.rides.rpc(h.pid, "campaignRideSoon", 0)

    # ---------- the rest ----------

    def call_off(self, h: Home, why: str) -> None:
        if self.homes.pop(h.jet.unit, None) is None:
            return
        log.info("RIDE HOME %s called off: %s", h.jet.unit, why)
        if h.task is not None and not h.task.done():
            h.task.cancel()
        for x in h.ride.riders.values():
            x.dropped = True
        self.e.background(self._gone(h, why))

    async def _gone(self, h: Home, why: str) -> None:
        if h.boarded:
            await self.e.messages.clear_strip(h.pid)
            await self.rides.rpc(h.pid, "campaignRideStop", why)
        await self._menu(h.dcs_group)
        await self._tidy(h)

    def flying_again(self, unit: str) -> None:
        if (h := self.homes.get(unit)) is not None:
            self.call_off(h, "the jet's gone")

    def on_mission(self) -> None:
        """A new mission: its vehicles went with the last one."""
        for h in self.homes.values():
            if h.task is not None and not h.task.done():
                h.task.cancel()
            self.rides.rides.pop(h.ride.key, None)
        self.homes = {}

    def on_event(self, data: dict[str, Any]) -> None:
        if data.get("kind") == "menu_select" and str(data.get("key") or "").startswith(KEY):
            h = self.homes.get(str(data["key"]).removeprefix(KEY))
            if h is not None:
                self.ask(h.pid)

    def on_player(self, data: dict[str, Any]) -> None:
        pid = data.get("player_id")
        h = next((h for h in self.homes.values() if h.pid == pid), None)
        if h is None:
            return
        if data.get("kind") == "player_disconnect":
            self.call_off(h, "they've left the server")
        elif data.get("kind") == "player_slot":
            if str(data.get("slot") or "") in ("", "0"):
                if h.down_at is None:          # out of it before it was parked
                    self.call_off(h, "its player left it before it was shut down")
                elif h.boarded and h.in_jet:     # out of the jet on the way: DCS has moved their view too
                    self._skip(h)
                else:
                    self.board(h)
            else:
                self.call_off(h, "they've taken another slot")

    def landed(self, pid: int) -> bool:
        """Home, but not shut down yet."""
        return any(h.pid == pid and h.down_at is None for h in self.homes.values())

    async def tick(self) -> None:
        """Shut down, and the Humvee's there: into it. Out of the jet without a word from the Hooks (the host's own slot changes may not be told)."""
        now = asyncio.get_running_loop().time()
        for h in list(self.homes.values()):
            if h.there and not h.boarded and not h.asked and h.down_at is not None and now - h.down_at >= BOARD_S:
                h.asked = True
                self.ask(h.pid)
        there = {str(p.get("name")) for p in self.e.players if isinstance(p, dict)}
        if not (out := [h for h in self.homes.values() if not h.boarded and h.jet.unit not in there]):
            return
        try:
            slots = {p.get("id"): str(p.get("slot") or "") for p in as_list(await self.e.hooks_call("players", {})) if isinstance(p, dict)}
        except (BridgeError, asyncio.TimeoutError):
            return
        for h in out:
            if h.pid not in slots:
                self.call_off(h, "they've left the server")
            elif h.down_at is None:
                if slots[h.pid] in ("", "0"):
                    self.call_off(h, "its player left it before it was shut down")
            elif slots[h.pid] in ("", "0"):
                self.board(h)
