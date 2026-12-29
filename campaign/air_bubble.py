"""The flight bubble: which AI flights exist in DCS, and moving the rest along their routes.

Rules:
- An airborne flight is spawned (air start, where it is) once a player is within ``air_spawn``,
  and taken back out of DCS once every player is beyond ``air_despawn``, it has been in DCS for
  ``air_min_dwell`` and it hasn't been in a fight for ``PIN_S``.
- A flight due to take off (``takeoff_time`` reached on the campaign clock) starts in DCS on the
  ramp or runway if a player is within ``air_spawn`` of its base (an AWACS: any player in the
  mission; a tanker: within ``SUPPORT_SPAWN_M``; see ``departs_in_dcs``); otherwise, or if DCS can't
  start it there (no parking it fits), it takes off without DCS. Flights with an AIR start, or no
  base, begin at their first waypoint.
- Flights that aren't in DCS fly their route at their cruise speed (``catalog.flight_cruise_ms``), orbit for the ORBIT waypoint's
  duration, and are home when they reach LAND or EXIT.
- Support flights (campaign/support.py) are wanted further out: an AWACS whenever any player is in
  the mission (so its datalink picture is real), a tanker while a player is within
  ``SUPPORT_SPAWN_M`` of it or its track (out again beyond ``SUPPORT_DESPAWN_M``). They're first
  in line under ``max_flights``.
- Flights on the ground in DCS (taxiing, landed) are left to ``AirSpawner``: it recovers them.
- A flight due off within ``air_early_s`` from a base with a player within ``air_early`` (a waiting
  player counts, at their jet: campaign/rides.py) is put in DCS early, parked and held: an
  uncontrolled cold start, engines off, with its weapons on, on its squadron's spots. It's told to
  start ``air_start_lead`` before its take-off time, so the ramp round the players is busy with real
  jets getting ready (backlog item 49). The taxi watchdog counts from the start.
- At most ``max_flights`` campaign flights are in DCS; flights due off or airborne first, the
  closest to a player first, then the held ones.
- A committed flight (players have its Client group in the session mission: campaign/session.py)
  waits for them: it isn't launched while it's committed, and once players are in it, it's never
  taken out of DCS.

Time is DCS model time from telemetry, so time acceleration speeds the whole war up and a paused
mission stops it. The campaign clock (``CampaignState.clock``) advances by the same amount.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .air import AirSpawner
from .bubble import BubbleConfig, Observer, nearest, observer_from_telemetry
from .catalog import flight_cruise_ms
from .flight_spawn import CRUISE_MS, ORBIT_DEFAULT_S, Takeoff
from .model import CampaignState, Flight, FlightState, Pos, SpawnState, Squadron, StartMode
from .protocol import PREFIX_FLIGHT, as_list, parse_dcs_name

log = logging.getLogger(__name__)

MAX_STEP_S = 120.0   # largest model-time jump applied at once (a stalled or paused mission)
PIN_S = 300.0        # a flight stays in DCS this long after it kills, is hit or loses an aircraft
FAIL_BACKOFF_S = 60.0
AIRBORNE = (FlightState.ENROUTE, FlightState.ON_STATION, FlightState.EGRESS)
NM = 1852.0
SUPPORT_SPAWN_M = 100 * NM
SUPPORT_DESPAWN_M = 120 * NM


def fly(f: Flight, t0: float, t1: float, cruise: float = CRUISE_MS) -> str | None:
    """Move an aggregated flight along its route from campaign time ``t0`` to ``t1``, at ``cruise``
    (m/s) or the leg's own speed (``Waypoint.speed_ms``).

    Returns "LAND" or "EXIT" when the flight reaches such a waypoint (it's home), else None.
    """
    t = t0
    while f.next_wp < len(f.waypoints):
        wp = f.waypoints[f.next_wp]
        if f.pos is None:
            f.pos, f.alt_m = wp.pos, wp.alt_m
        if f.hold_until is not None:  # orbiting at wp
            if f.hold_until > t1:
                return None
            t = max(t, f.hold_until)
            f.hold_until = None
            f.next_wp += 1
            continue
        dx, dy = wp.pos.x - f.pos.x, wp.pos.y - f.pos.y
        dist = math.hypot(dx, dy)
        if dist > 0:
            f.hdg = math.degrees(math.atan2(dy, dx)) % 360
        speed = wp.speed_ms or cruise
        f.speed_ms = speed
        reach = speed * (t1 - t)
        if reach < dist:
            k = reach / dist
            f.pos = Pos(f.pos.x + dx * k, f.pos.y + dy * k)
            f.alt_m = (f.alt_m if f.alt_m is not None else wp.alt_m) * (1 - k) + wp.alt_m * k
            return None
        t += dist / speed
        f.pos, f.alt_m = wp.pos, wp.alt_m
        if wp.action == "ORBIT":
            f.hold_until = t + float(wp.params.get("duration_s", ORBIT_DEFAULT_S))
            continue
        if float(wp.params.get("push", 0.0)) > t:   # early at the rendezvous (campaign/push.py)
            f.hold_until = float(wp.params["push"])
            continue
        f.next_wp += 1
        if wp.action in ("LAND", "EXIT"):
            return wp.action
    return "EXIT"  # ran out of route: treat as gone home


@dataclass
class AirPlan:
    launch_dcs: list[str] = field(default_factory=list)     # due flights to start on the ramp/runway
    launch_virtual: list[str] = field(default_factory=list)  # due flights to take off without DCS
    spawn: list[str] = field(default_factory=list)           # airborne flights to put into DCS
    aggregate: list[str] = field(default_factory=list)       # airborne flights to take out of DCS
    hold: list[str] = field(default_factory=list)            # flights due off soon to put in DCS, held
    start: list[str] = field(default_factory=list)           # held flights to start now


class AirBubble:
    def __init__(self, state: CampaignState, air: AirSpawner, cfg: BubbleConfig | None = None, *,
                 base_pos: Callable[[Squadron], Pos | None],
                 takeoff_for: Callable[[Flight], Awaitable[Takeoff]]) -> None:
        """``base_pos`` gives a squadron's airbase position (None: off-map or unknown).
        ``takeoff_for`` gets the DCS takeoff details (airbase id, parking) for a ramp/runway start."""
        self.state = state
        self.air = air
        self.cfg = cfg or BubbleConfig()
        self.base_pos = base_pos
        self.takeoff_for = takeoff_for
        self.observers: list[Observer] = []
        self.fast = False   # the war runs faster than DCS (Engine.speed): what's due off doesn't taxi there
        self.last_t: float | None = None
        self.spawned_at: dict[str, float] = {}    # flight id -> campaign clock it entered DCS
        self.pinned_until: dict[str, float] = {}
        self.backoff_until: dict[str, float] = {}
        self.busy: set[str] = set()
        # Called when a flight not in DCS reaches a waypoint: (flight, waypoint index). The air war
        # (campaign/air_war.py) resolves what happens there.
        self.on_waypoint: Callable[[Flight, int], None] | None = None
        # Called before a flight is spawned in DCS, to fill in what only DCS knows (e.g. the
        # airdrome id of its LAND waypoint). May raise ValueError: the spawn is tried again later.
        self.prepare: Callable[[Flight], None] | None = None
        # Called once a flight is in DCS held on the ramp (the ground crew round it: campaign/dressing.py).
        self.on_held: Callable[[Flight], Awaitable[None]] | None = None

    # ---------- save / load (all times are on the campaign clock, which is saved) ----------

    def export(self) -> dict[str, Any]:
        return {"spawned_at": self.spawned_at, "pinned_until": self.pinned_until}

    def restore(self, data: dict[str, Any]) -> None:
        self.spawned_at = {k: float(v) for k, v in (data.get("spawned_at") or {}).items()}
        self.pinned_until = {k: float(v) for k, v in (data.get("pinned_until") or {}).items()}

    # ---------- inputs ----------

    def on_telemetry(self, t: float | None, data: dict[str, Any]) -> None:
        """Players from telemetry, and the campaign clock from its DCS model time ``t``.

        For a standalone air bubble. The campaign server calls ``observe`` and ``advance`` itself,
        so the clock moves once per tick for every part of the war."""
        self.observe(data)
        if t is not None:
            self.advance_to(float(t))

    def observe(self, data: dict[str, Any]) -> None:
        """Players from a telemetry report."""
        self.observers = [o for o in (observer_from_telemetry(p, self.cfg.lookahead_s)
                                      for p in as_list(data.get("players")) if isinstance(p, dict)) if o]

    def on_new_run(self) -> None:
        """The mission restarted: its model time starts again from 0."""
        self.last_t = None
        self.busy.clear()

    def advance_to(self, t: float) -> None:
        if self.last_t is None or t < self.last_t:
            self.last_t = t
            return
        self.advance(min(t - self.last_t, MAX_STEP_S))
        self.last_t = t

    def advance(self, dt: float) -> None:
        """Run the war for ``dt`` seconds: the campaign clock, and every flight not in DCS."""
        t0 = self.state.clock
        self.state.clock = t1 = t0 + dt
        for f in list(self.state.flights.values()):
            if f.spawn is SpawnState.AGGREGATED and f.state in AIRBORNE and f.aircraft > 0:
                before = f.next_wp
                arrived = fly(f, t0, t1, flight_cruise_ms(self.state, f))
                if self.on_waypoint is not None:
                    for i in range(before, min(f.next_wp, len(f.waypoints))):
                        self.on_waypoint(f, i)
                        if f.aircraft <= 0:
                            break
                if f.aircraft <= 0:
                    f.state = FlightState.LOST
                elif arrived:
                    self.air.arrive_aggregated(f, arrived)

    def on_event(self, data: dict[str, Any]) -> None:
        names = []
        if data.get("kind") == "unit_killed":
            names.append((data.get("unit") or {}).get("name"))
        elif data.get("kind") in ("kill", "hit"):
            names += [(data.get(k) or {}).get("name") for k in ("killer", "victim", "target", "shooter")]
        for name in names:
            parsed = parse_dcs_name(name)
            if parsed and parsed.prefix == PREFIX_FLIGHT:
                self.pinned_until[parsed.model_id] = self.state.clock + PIN_S

    # ---------- planning ----------

    def plan(self) -> AirPlan:
        now = self.state.clock
        cfg = self.cfg
        plan = AirPlan()
        in_dcs = sum(1 for f in self.state.flights.values() if f.spawn is SpawnState.SPAWNED)
        wanted: list[tuple[int, float, str]] = []   # (0 due or airborne, 1 held early; distance; flight)
        for f in self.state.flights.values():
            if f.id in self.busy or self.backoff_until.get(f.id, -math.inf) > now or f.aircraft <= 0:
                continue
            if f.committed and f.spawn is SpawnState.AGGREGATED and f.state is FlightState.PLANNED:
                continue   # waiting for its players (the session releases it to the AI if they don't come)
            if f.id in self.air.client:
                continue   # players are flying it: it stays in DCS
            live = self.air.live.get(f.id)
            if self.fast and f.spawn is SpawnState.SPAWNED and f.state is FlightState.TAXI:
                if now >= f.takeoff_time:
                    plan.aggregate.append(f.id)
                continue
            if (f.spawn is SpawnState.SPAWNED and f.state is FlightState.TAXI and live is not None
                    and live.started_at is None and now >= f.takeoff_time - cfg.air_start_lead):
                plan.start.append(f.id)
                continue
            if f.spawn is SpawnState.AGGREGATED and f.state is FlightState.PLANNED and f.takeoff_time <= now:
                base = self.base_pos(self.state.squadrons[f.squadron_id])
                if f.start is not StartMode.AIR and base is not None and self.departs_in_dcs(f, base):
                    wanted.append((0, nearest(base, self.observers), f.id))
                else:
                    plan.launch_virtual.append(f.id)
            elif (f.spawn is SpawnState.AGGREGATED and f.state is FlightState.PLANNED and f.start is not StartMode.AIR
                  and f.takeoff_time - now <= cfg.air_early_s):
                base = self.base_pos(self.state.squadrons[f.squadron_id])
                if base is not None and nearest(base, self.observers) <= cfg.air_early:
                    wanted.append((1, nearest(base, self.observers), f.id))
            elif f.spawn is SpawnState.AGGREGATED and f.state in AIRBORNE and f.pos is not None:
                sup = self.support_distance(f)
                d = nearest(f.pos, self.observers) if sup is None else sup
                if d <= (cfg.air_spawn if sup is None else SUPPORT_SPAWN_M):
                    # Support first; an AWACS before its escort, which spawns beside it (campaign/air.py).
                    wanted.append((0, d if sup is None else (-0.5 if f.mission == "ESCORT" else -1.0), f.id))
            elif f.spawn is SpawnState.SPAWNED and f.state in AIRBORNE and f.pos is not None:
                live = self.air.live.get(f.id)
                if live is None or not live.took_off:
                    continue
                sup = self.support_distance(f)
                if ((nearest(f.pos, self.observers) > cfg.air_despawn if sup is None else sup > SUPPORT_DESPAWN_M)
                        and now - self.spawned_at.get(f.id, -math.inf) >= cfg.air_min_dwell
                        and self.pinned_until.get(f.id, -math.inf) <= now):
                    plan.aggregate.append(f.id)
        room = max(0, cfg.max_flights - in_dcs + len(plan.aggregate))
        for early, _, fid in sorted(wanted)[:room]:
            f = self.state.flights[fid]
            (plan.hold if early else plan.launch_dcs if f.state is FlightState.PLANNED else plan.spawn).append(fid)
        # Due flights that can't get into DCS (cap reached) still take off, without DCS; early ones wait.
        for early, _, fid in sorted(wanted)[room:]:
            if not early and self.state.flights[fid].state is FlightState.PLANNED:
                plan.launch_virtual.append(fid)
        return plan

    def departs_in_dcs(self, f: Flight, base: Pos) -> bool:
        """A flight due off starts in DCS at its base: an AWACS whenever a player is in (it'd be
        wanted in DCS on station anyway), a tanker with a player within ``SUPPORT_SPAWN_M`` of its
        base, any other with one within ``air_spawn`` (backlog item 53)."""
        d = nearest(base, self.observers)
        if f.mission == "AWACS":
            return bool(self.observers)
        return d <= (SUPPORT_SPAWN_M if f.mission == "TANKER" else self.cfg.air_spawn)

    def support_distance(self, f: Flight) -> float | None:
        """For a support flight on its way to its station or on it: 0 for an AWACS while any player is
        in, else the nearest player's distance from it or its track; None for any other flight. An
        AWACS's escort (its ORBIT's ``escort_of``, campaign/support.py) is in DCS whenever its AWACS
        is: else the AWACS would be there alone, and a fighter spawned near it would find it unguarded."""
        if f.mission == "ESCORT":
            i, w = next(((i, w) for i, w in enumerate(f.waypoints) if w.action == "ORBIT" and "escort_of" in w.params),
                        (None, None))
            aw = self.state.flights.get(w.params["escort_of"]) if w is not None else None
            if aw is None or f.next_wp > i or aw.state in (FlightState.LANDED, FlightState.LOST):
                return None
            return self.support_distance(aw)
        if f.mission not in ("AWACS", "TANKER"):
            return None
        i, w = next(((i, w) for i, w in enumerate(f.waypoints) if w.action == "ORBIT" and "support" in w.params),
                    (None, None))
        if w is None or f.next_wp > i:
            return None    # going home: an ordinary flight
        if not self.observers:
            return math.inf
        if f.mission == "AWACS":
            return 0.0
        return min(nearest(f.pos, self.observers), nearest(w.pos, self.observers))

    async def tick(self) -> AirPlan:
        plan = self.plan()
        for fid in plan.launch_virtual:
            f = self.state.flights[fid]
            try:
                self.air.launch_aggregated(f, self.base_pos(self.state.squadrons[f.squadron_id]))
            except ValueError as e:
                log.warning("%s can't launch: %s", fid, e)
                self.backoff_until[fid] = self.state.clock + FAIL_BACKOFF_S
        for fid in plan.aggregate:
            await self._run(fid, self._aggregate)
        for fid in plan.launch_dcs:   # due off: one that can't start in DCS (no parking it fits) goes without
            if not await self._run(fid, self._spawn):
                f = self.state.flights[fid]
                if f.spawn is SpawnState.AGGREGATED and f.state is FlightState.PLANNED:
                    try:
                        self.air.launch_aggregated(f, self.base_pos(self.state.squadrons[f.squadron_id]))
                        self.backoff_until.pop(fid, None)
                        log.info("%s takes off without DCS instead", fid)
                    except ValueError as e:
                        log.warning("%s can't launch: %s", fid, e)
        for fid in plan.spawn:
            await self._run(fid, self._spawn)
        for fid in plan.hold:
            await self._run(fid, self._hold)
        for fid in plan.start:
            await self._run(fid, self.air.start)
        return plan

    async def _run(self, fid: str, op: Callable[[Flight], Awaitable[None]]) -> bool:
        f = self.state.flights[fid]
        self.busy.add(fid)
        try:
            await op(f)
            return True
        except Exception as e:  # noqa: BLE001 - back off and try again later
            log.warning("%s: %s failed: %s", fid, op.__name__.strip("_"), e)
            self.backoff_until[fid] = self.state.clock + FAIL_BACKOFF_S
            return False
        finally:
            self.busy.discard(fid)

    async def _spawn(self, f: Flight) -> None:
        if self.prepare is not None:
            self.prepare(f)
        takeoff = None
        if f.state is FlightState.PLANNED and f.start is not StartMode.AIR:
            takeoff = await self.takeoff_for(f)
        await self.air.spawn(f, takeoff=takeoff)
        self.spawned_at[f.id] = self.state.clock

    async def _hold(self, f: Flight) -> None:
        """Into DCS early, parked cold and held until it's told to start."""
        if self.prepare is not None:
            self.prepare(f)
        f.start = StartMode.RAMP_COLD
        await self.air.spawn(f, takeoff=await self.takeoff_for(f), uncontrolled=True)
        self.spawned_at[f.id] = self.state.clock
        if self.on_held is not None:
            try:
                await self.on_held(f)
            except Exception as e:  # noqa: BLE001 - the crew is an extra
                log.warning("%s: crew round the held flight failed: %s", f.id, e)

    async def _aggregate(self, f: Flight) -> None:
        taxiing = f.state is FlightState.TAXI
        await self.air.aggregate(f)
        if taxiing and f.state is FlightState.TAXI and f.spawn is SpawnState.AGGREGATED:   # fast time: off without DCS
            f.state, f.alt_m, f.speed_ms = FlightState.ENROUTE, f.waypoints[f.next_wp].alt_m, None
        self.spawned_at.pop(f.id, None)
