"""Keep DCS in step with campaign flights: spawn, track, recover, aggregate.

The air spawner owns a ``Flight``'s DCS projection:
- ``spawn`` puts it in DCS (a ramp, runway or air start). Its aircraft leave the squadron the
  first time it launches.
- events move it through TAXI -> ENROUTE -> LANDED, and losses reduce ``Flight.aircraft``
  (once per DCS unit name per spawn);
- once every surviving aircraft has landed and shut down, it is despawned and the survivors go
  back to the squadron ("recovered");
- ``aggregate`` takes an airborne flight out of DCS, keeping position, altitude, heading, speed and
  fuel, so a later ``spawn`` (air start) resumes it where it was;
- reaching an ``EXIT`` waypoint counts as getting home (bases off the map);
- watchdogs abort a ramp flight that never takes off (taxi deadlocks) and recover a landed
  flight that never shuts down;
- ``adopt`` takes on a players' flight: its Client group, built into the session mission
  (campaign/session.py), is the flight once its first unit is born. It's never despawned or taken
  out of DCS (players sit in it): landed, it's recovered without despawning; players leaving it on
  the ground give it back to the base, still waiting for them; leaving it in the air counts as
  coming home (aborted).

Talks to DCS through an injected ``call(op, data)`` coroutine, like the ground spawner.
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field, replace
from typing import Any, Awaitable, Callable

from .catalog import flight_cruise_ms
from .comms import ai_radio
from .flight_spawn import (ATTACK_RADIUS_M, ESCORT_POS, ORBIT_DEFAULT_S, Takeoff, ai_loadout, build_flight_spawn, escort_orbit,
                           flight_number_hint)
from .model import CampaignState, Flight, FlightState, Pos, Resume, Side, SpawnState, StartMode
from .protocol import PREFIX_FLIGHT, Hello, Op, as_list, group_name, parse_dcs_name, unit_name

log = logging.getLogger(__name__)

Call = Callable[[str, dict[str, Any]], Awaitable[Any]]
Notify = Callable[[Flight, str], None]


@dataclass
class AirConfig:
    taxi_timeout_s: float = 900.0      # ramp/runway flight that hasn't taken off by then is aborted
    shutdown_timeout_s: float = 600.0  # landed flight that hasn't shut down by then is recovered anyway
    wp_reached_m: float = 9_000.0      # a waypoint counts as passed within this distance
    missing_ticks: int = 2             # telemetry reports without the group before it counts as gone


@dataclass
class _Live:
    """Per-spawn bookkeeping for a flight that is in DCS."""
    names: list[str]
    spawned_at: float
    started_at: float | None          # when it was told to start (None while held uncontrolled)
    dead: set[str]
    landed: set[str]
    shutdown: set[str]
    landed_at: float | None = None
    took_off: bool = False
    missing: int = 0
    busy: bool = False
    number: int = 0                   # callsign/board-number flight number
    out: set[str] = field(default_factory=set)        # players' jets nobody is in now: not waited for to land
    frames: list[int] = field(default_factory=list)   # the airframe (Airframe.n) in each unit, as ``names``
    jets: list[tuple[int, float, float, float, float]] = field(default_factory=list)   # each in the air: which, x, y, altitude, heading


class AirSpawner:
    def __init__(self, state: CampaignState, call: Call, cfg: AirConfig | None = None,
                 clock: Callable[[], float] = time.monotonic, notify: Notify | None = None) -> None:
        self.state = state
        self.call = call
        self.cfg = cfg or AirConfig()
        self.clock = clock
        self.notify = notify
        self.live: dict[str, _Live] = {}
        self.orphans: set[str] = set()
        # Players' flights in DCS (adopt): DCS group or unit name -> (flight id, unit index or None).
        self.client_names: dict[str, tuple[str, int | None]] = {}
        self.client: set[str] = set()     # ids of the flights flown in a Client group
        # A flight in DCS passing waypoint i (``_track_route``): the air war's RECON overflight (item 28).
        self.on_passed: Callable[[Flight, int], None] | None = None

    # ---------- save / load ----------

    def export(self) -> dict[str, Any]:
        """Bookkeeping for flights in DCS, for the save file. Times are stored as ages."""
        now = self.clock()
        age = lambda t: None if t is None else now - t  # noqa: E731
        return {fid: {"names": live.names, "age": age(live.spawned_at), "started_age": age(live.started_at),
                      "landed_age": age(live.landed_at), "dead": sorted(live.dead),
                      "landed": sorted(live.landed), "shutdown": sorted(live.shutdown),
                      "took_off": live.took_off, "number": live.number, "client": fid in self.client, "out": sorted(live.out),
                      "frames": live.frames}
                for fid, live in self.live.items()}

    def restore(self, data: dict[str, Any]) -> None:
        """Undo ``export`` after a load, before the mission reconnects."""
        now = self.clock()
        at = lambda a: None if a is None else now - float(a)  # noqa: E731
        self.live = {}
        for fid, d in data.items():
            f = self.state.flights.get(fid)
            if f is None or f.spawn is not SpawnState.SPAWNED:
                continue
            spawned = at(d.get("age"))
            self.live[fid] = _Live(names=list(d["names"]), spawned_at=now if spawned is None else spawned,
                                   started_at=at(d.get("started_age")), dead=set(d.get("dead", ())),
                                   landed=set(d.get("landed", ())), shutdown=set(d.get("shutdown", ())),
                                   landed_at=at(d.get("landed_age")), took_off=bool(d.get("took_off")),
                                   number=int(d.get("number", 0)), out=set(d.get("out", ())),
                                   frames=[int(n) for n in d.get("frames", f.airframes)])
            if d.get("client"):
                self._name_client(f, f.dcs_group or "", list(d["names"]))
        # A flight saved as spawned without bookkeeping (shouldn't happen) is adopted with what we know.
        for f in self.state.flights.values():
            if f.spawn is SpawnState.SPAWNED and f.id not in self.live:
                names = [f"{f.dcs_group}#{i}" for i in range(1, f.aircraft + 1)]
                self.live[f.id] = _Live(names=names, spawned_at=now, started_at=now, dead=set(), landed=set(),
                                        shutdown=set(), took_off=f.state is not FlightState.TAXI,
                                        frames=list(f.airframes))

    # ---------- commands ----------

    async def spawn(self, flight: Flight, *, takeoff: Takeoff | None = None, uncontrolled: bool = False) -> None:
        if flight.spawn is SpawnState.SPAWNED:
            raise ValueError(f"{flight.id} is already spawned")
        sq = self.state.squadrons[flight.squadron_id]
        first_launch = flight.state is FlightState.PLANNED
        if first_launch and sq.aircraft_ready < flight.aircraft:
            raise ValueError(f"{sq.name} has {sq.aircraft_ready} aircraft ready, {flight.id} needs {flight.aircraft}")
        # Its own number (given when planned: its callsign); older saves' flights get a free one.
        number = flight.number or self._free_number(flight, sq.side)
        self._beside_awacs(flight)
        orbit_left = None
        if flight.hold_until is not None and flight.start is StartMode.AIR:
            orbit_left = max(0.0, flight.hold_until - self.state.clock)
        frames = (sq.hold(flight.aircraft, self.state.held(sq.id, flight.id), flight.airframes) if first_launch
                  else list(flight.airframes))
        if first_launch:   # flown by the AI after all: what works for it
            flight.loadout = ai_loadout(sq.aircraft_type, flight.mission, flight.loadout)
            flight.pylons = None
        spec = build_flight_spawn(flight, sq.aircraft_type, sq.side, takeoff=takeoff, uncontrolled=uncontrolled,
                                  number=number, orbit_left_s=orbit_left,
                                  speed_ms=flight_cruise_ms(self.state, flight),
                                  tails=[sq.tail(n) for n in frames] or None,
                                  radio_mhz=ai_radio(self.state, flight), now=self.state.clock)
        await self.call(Op.SPAWN_GROUP, spec.data)
        for cmd in spec.after:   # e.g. a tanker's TACAN: an extra, the flight is in DCS without it
            try:
                await self.call(Op.SET_COMMAND, cmd)
            except Exception as e:  # noqa: BLE001
                log.warning("%s: %s failed: %s", flight.id, cmd["command"].get("id"), e)
        now = self.clock()
        if first_launch:
            flight.airframes = sq.take(flight.aircraft, self.state.held(sq.id, flight.id), frames)
            frames = flight.airframes
        flight.spawn = SpawnState.SPAWNED
        flight.dcs_group = spec.data["group"]["name"]
        airborne = flight.start is StartMode.AIR
        flight.state = FlightState.ENROUTE if airborne else FlightState.TAXI
        self.live[flight.id] = _Live(names=spec.unit_names, spawned_at=now,
                                     started_at=None if uncontrolled else now,
                                     dead=set(), landed=set(), shutdown=set(), took_off=airborne,
                                     number=number, frames=list(frames))
        self._notify(flight, "held on the ramp" if uncontrolled else "spawned")

    def _beside_awacs(self, flight: Flight) -> None:
        """An AWACS's escort coming into DCS in the air while its AWACS is there starts beside it
        (ESCORT_POS: behind, below, to its right), on its heading at its speed: Run 71's, started on
        the AWACS's track, found it 12 nm on and took minutes to catch up."""
        st = escort_orbit(flight)
        aw = self.state.flights.get(st.params["escort_of"]) if st is not None else None
        if (aw is None or flight.start is not StartMode.AIR or aw.spawn is not SpawnState.SPAWNED
                or aw.pos is None or aw.hdg is None):
            return
        h = math.radians(aw.hdg)
        fwd, right = (math.cos(h), math.sin(h)), (-math.sin(h), math.cos(h))
        back, up, side = ESCORT_POS["x"], ESCORT_POS["y"], ESCORT_POS["z"]
        flight.pos = Pos(aw.pos.x + fwd[0] * back + right[0] * side, aw.pos.y + fwd[1] * back + right[1] * side)
        flight.alt_m = (aw.alt_m if aw.alt_m is not None else st.alt_m) + up
        flight.hdg, flight.speed_ms = aw.hdg, aw.speed_ms or flight.speed_ms
        log.info("%s spawns beside %s, its AWACS", flight.id, aw.id)

    def adopt(self, flight: Flight, group: str, unit_names: list[str]) -> None:
        """A players' flight is in DCS: its Client group ``group`` (units ``unit_names``, seat order)
        from the session mission, whose first unit was just born."""
        if flight.spawn is SpawnState.SPAWNED:
            raise ValueError(f"{flight.id} is already in DCS")
        sq = self.state.squadrons[flight.squadron_id]
        back, flight.resume = flight.resume if flight.mid_air else None, None
        if flight.state is FlightState.PLANNED and back is None:
            if sq.aircraft_ready < flight.aircraft:
                log.warning("%s: %s has %d aircraft ready for %d seats; flying anyway", flight.id, sq.name,
                            sq.aircraft_ready, flight.aircraft)
            # The airframes held for it in the session mission (their tails on the jets), if still ready.
            flight.airframes = sq.take(flight.aircraft, self.state.held(sq.id, flight.id), flight.airframes)
        flight.spawn = SpawnState.SPAWNED
        flight.dcs_group = group
        flight.state = FlightState.TAXI if back is None else back.state
        # started_at None: no taxi watchdog, the players take off when they're ready.
        self.live[flight.id] = _Live(names=list(unit_names), spawned_at=self.clock(), started_at=None,
                                     dead=set(), landed=set(), shutdown=set(), number=flight.number,
                                     took_off=back is not None, frames=list(flight.airframes),
                                     out={unit_names[s - 1] for s in flight.slots if s <= len(unit_names)})   # till each is born
        self._name_client(flight, group, unit_names)
        self._notify(flight, "in DCS: players in its jets")

    def _name_client(self, flight: Flight, group: str, unit_names: list[str]) -> None:
        self.client.add(flight.id)
        self.client_names[group] = (flight.id, None)
        for i, n in enumerate(unit_names, 1):
            self.client_names[n] = (flight.id, i)

    def ident(self, name: str | None) -> tuple[str, int | None] | None:
        """(flight id, unit index or None for the group) for a DCS name of a campaign flight."""
        if name in self.client_names:
            return self.client_names[name]
        parsed = parse_dcs_name(name)
        if parsed and parsed.prefix == PREFIX_FLIGHT:
            return parsed.model_id, parsed.unit_index
        return None

    def campaign_names(self, data: dict[str, Any]) -> dict[str, Any]:
        """An event with its players' jets (``Enfield 1-1``) under their campaign names
        (``fl:blue_bai_11#1``), as the AI's have: who struck, who was shot at (campaign/intel.py and others)."""
        out = dict(data)
        for role in ("killer", "victim", "shooter", "target"):
            unit = data.get(role)
            who = self.client_names.get(unit.get("name")) if isinstance(unit, dict) else None
            if who is not None and who[1] is not None:
                out[role] = {**unit, "name": unit_name(PREFIX_FLIGHT, *who)}
        return out

    async def reroute(self, flight: Flight) -> None:
        """An AI flight in the air in DCS flies its waypoints as they are now (campaign/diverts.py)."""
        if flight.spawn is not SpawnState.SPAWNED or flight.id in self.client or flight.pos is None:
            raise ValueError(f"{flight.id} isn't an AI flight in the air in DCS")
        sq = self.state.squadrons[flight.squadron_id]
        spec = build_flight_spawn(replace(flight, start=StartMode.AIR), sq.aircraft_type, sq.side, number=flight.number or None,
                                  speed_ms=flight_cruise_ms(self.state, flight), radio_mhz=ai_radio(self.state, flight),
                                  now=self.state.clock)
        await self.call(Op.SET_ROUTE, {"group": flight.dcs_group, "points": spec.data["group"]["route"]["points"]})
        self._notify(flight, "has a new route")

    async def start(self, flight: Flight) -> None:
        """Start an uncontrolled (held) flight: it starts up, taxis and flies its route."""
        live = self._live(flight)
        await self.call(Op.SET_COMMAND, {"group": flight.dcs_group, "command": {"id": "Start", "params": {}}})
        live.started_at = self.clock()
        self._notify(flight, "starting up")

    async def aggregate(self, flight: Flight) -> None:
        """Take an airborne flight out of DCS, keeping where it was and how much fuel it had."""
        live = self._live(flight)
        if flight.id in self.client:
            raise ValueError(f"{flight.id} is flown by players: it stays in DCS")
        res = await self._despawn(flight, live) or {}
        if res.get("gone"):
            self._gone(flight)
            return
        alive = as_list(res.get("alive"))
        self._health(flight, live, res.get("health"))
        if alive:
            self._keep(flight, live, alive)
        pos = res.get("pos")
        if isinstance(pos, dict):
            flight.pos = Pos(float(pos["x"]), float(pos["y"]))
        for attr, key in (("alt_m", "alt"), ("hdg", "hdg"), ("speed_ms", "spd"), ("fuel", "fuel")):
            if isinstance(res.get(key), (int, float)):
                setattr(flight, attr, float(res[key]))
        flight.start = StartMode.AIR
        self._detach(flight)
        self._notify(flight, "aggregated in the air")

    def launch_aggregated(self, flight: Flight, pos: Pos | None) -> None:
        """Take off without DCS: the flight is airborne at ``pos`` (its base) or its first waypoint."""
        if flight.state is not FlightState.PLANNED or flight.spawn is SpawnState.SPAWNED:
            raise ValueError(f"{flight.id} is not waiting to take off")
        sq = self.state.squadrons[flight.squadron_id]
        if sq.aircraft_ready < flight.aircraft:
            raise ValueError(f"{sq.name} has {sq.aircraft_ready} aircraft ready, {flight.id} needs {flight.aircraft}")
        flight.airframes = sq.take(flight.aircraft, self.state.held(sq.id, flight.id), flight.airframes)
        flight.start = StartMode.AIR
        flight.state = FlightState.ENROUTE
        flight.pos = pos or flight.waypoints[flight.next_wp].pos
        flight.alt_m = flight.waypoints[flight.next_wp].alt_m
        self._notify(flight, "took off (not in DCS)")

    def arrive_aggregated(self, flight: Flight, action: str) -> None:
        """A flight that isn't in DCS reached its LAND or EXIT waypoint: its aircraft are home."""
        self._home(flight)
        flight.state = FlightState.LANDED
        self._notify(flight, f"{'landed' if action == 'LAND' else 'left the map'} (not in DCS): "
                             f"{flight.aircraft} aircraft back to the squadron")

    def _home(self, flight: Flight) -> None:
        """The flight's aircraft are back from the sortie: ready again after their turnaround."""
        self.state.squadrons[flight.squadron_id].home(flight.airframes, self.state.clock)

    def _health(self, flight: Flight, live: _Live, health: Any) -> None:
        """DCS's health (life against full life, 0 to 1) of the flight's units, by name: their
        airframes' damage."""
        if not isinstance(health, dict):
            return
        sq = self.state.squadrons[flight.squadron_id]
        for name, h in health.items():
            n = self._frame(live, str(name))
            if n is not None and isinstance(h, (int, float)):
                sq.hurt(n, 1.0 - float(h))

    def _keep(self, flight: Flight, live: _Live, alive: list[str]) -> None:
        """Only the units ``alive`` are left of the flight in DCS: the others' airframes are lost."""
        gone = [live.frames[i] for i, n in enumerate(live.names) if n not in alive and i < len(live.frames)]
        self.state.squadrons[flight.squadron_id].lose(gone)
        flight.airframes = [a for a in flight.airframes if a not in gone]
        flight.aircraft = len(alive)

    def _frame(self, live: _Live, name: str) -> int | None:
        i = live.names.index(name) if name in live.names else -1
        return live.frames[i] if 0 <= i < len(live.frames) else None

    async def recover(self, flight: Flight, why: str = "recovered") -> None:
        """Despawn a flight that is home (landed, or left the map) and return its aircraft."""
        live = self._live(flight)
        if flight.id in self.client:   # players are in it: not despawned, they leave when they like
            res = {"alive": [n for n in live.names if n not in live.dead]}
        else:
            res = await self._despawn(flight, live) or {}
        alive = [] if res.get("gone") else [str(n) for n in as_list(res.get("alive"))]
        self._health(flight, live, res.get("health"))
        self._keep(flight, live, alive)
        survivors = flight.aircraft
        if not live.took_off:   # never flew (aborted on the ground): ready now
            self.state.squadrons[flight.squadron_id].back(flight.airframes)
        else:
            self._home(flight)
        flight.state = FlightState.LANDED if survivors else FlightState.LOST
        self._detach(flight)
        self._notify(flight, f"{why}: {survivors} aircraft back to the squadron")

    # ---------- inputs ----------

    def on_hello(self, hello: Hello, new_run: bool) -> None:
        live_groups = set(hello.spawned)
        if new_run:   # a new mission: no Client group is in DCS until a player gets in again
            live_groups -= set(self.client_names)
        for f in self.state.flights.values():
            if f.spawn is not SpawnState.SPAWNED:
                continue
            if new_run or f.dcs_group not in live_groups:
                self._vanished(f)
        known = {f.dcs_group for f in self.state.flights.values() if f.spawn is SpawnState.SPAWNED}
        for name in live_groups - known:
            parsed = parse_dcs_name(name)
            if parsed and parsed.prefix == PREFIX_FLIGHT:
                self.orphans.add(name)
        for live in self.live.values():
            live.busy = False

    def on_telemetry(self, data: dict[str, Any]) -> list[Flight]:
        """Update spawned flights from telemetry. Returns flights that reached an EXIT waypoint."""
        seen: set[str] = set()
        exits: list[Flight] = []
        for g in as_list(data.get("groups")):
            if not isinstance(g, dict):
                continue
            who = self.ident(g.get("id"))
            if who is None:
                continue
            f = self.state.flights.get(who[0])
            if f is None or f.spawn is not SpawnState.SPAWNED:
                continue
            seen.add(f.id)
            pos = g.get("pos")
            if isinstance(pos, dict):
                f.pos = Pos(float(pos["x"]), float(pos["y"]))
            for attr, key in (("alt_m", "alt"), ("hdg", "hdg"), ("speed_ms", "spd"), ("fuel", "fuel")):
                if isinstance(g.get(key), (int, float)):
                    setattr(f, attr, float(g[key]))
            if (live := self.live.get(f.id)) is not None:
                live.jets = [(who[1], float(j["pos"]["x"]), float(j["pos"]["y"]), float(j.get("alt") or 0.0), float(j.get("hdg") or 0.0))
                             for j in as_list(g.get("jets")) if (who := self.ident(j.get("name"))) is not None and who[1] is not None]
            if f.pos is not None and g.get("in_air", True):
                self._track_route(f, exits)
        for fid, live in list(self.live.items()):  # _vanished() removes entries
            f = self.state.flights[fid]
            if fid in seen or live.busy:
                live.missing = 0
                continue
            live.missing += 1
            if live.missing >= self.cfg.missing_ticks:
                log.info("%s vanished from DCS telemetry", fid)
                self._vanished(f)
        return exits

    def _track_route(self, f: Flight, exits: list[Flight]) -> None:
        """Advance ``next_wp`` from a telemetry position.

        Near any upcoming waypoint, everything before it is passed (telemetry is sparse, so a
        waypoint can be skipped between reports). An ORBIT waypoint stays the next one until its
        time is up, measured on the campaign clock from when the flight first got there, so a
        flight taken out of DCS mid-orbit comes back for the rest of it. An attack waypoint (CAS,
        SEAD, DEAD, BOMB) is never skipped: it is passed only by reaching it, nor is a RECON one (the
        film: ``on_passed``). A LAND waypoint is never
        passed by flying near it, only by landing: a flight overhead or in the pattern hasn't
        landed, and taken out of DCS there it must still fly to the field and land. Nor does being near it
        count before the flight's been to its ORBIT: it's just left (2026-12-30: an AWACS put in DCS by its own
        airfield was taken for one going home, so nobody had an AWACS).
        """
        now = self.state.clock
        for j in range(f.next_wp, len(f.waypoints)):
            wp = f.waypoints[j]
            if math.dist((f.pos.x, f.pos.y), (wp.pos.x, wp.pos.y)) > self.cfg.wp_reached_m:
                if float(wp.params.get("push", 0.0)) > now:
                    break   # nor a hold: the way home from the rendezvous is near it
                if wp.action in ATTACK_RADIUS_M or wp.action == "RECON":
                    break   # never skip an attack (or a look): a later point near the route doesn't mean it's done
                continue
            if wp.action == "LAND":
                if any(w.action == "ORBIT" and (i != f.next_wp or f.hold_until is None)
                       for i, w in enumerate(f.waypoints[f.next_wp:j], f.next_wp)):
                    break
                f.next_wp, f.hold_until = j, None
            elif wp.action == "ORBIT":
                if f.next_wp != j or f.hold_until is None:
                    f.next_wp, f.hold_until = j, now + float(wp.params.get("duration_s", ORBIT_DEFAULT_S))
                elif now >= f.hold_until:
                    f.next_wp, f.hold_until = j + 1, None
            elif float(wp.params.get("push", 0.0)) > now:   # holding at the rendezvous (campaign/push.py)
                f.next_wp, f.hold_until = j, float(wp.params["push"])
            else:
                f.next_wp, f.hold_until = j + 1, None
                if wp.action == "EXIT":
                    exits.append(f)
                if self.on_passed is not None:
                    self.on_passed(f, j)
            return
        if f.hold_until is not None and now >= f.hold_until:
            # Orbit over and the flight has left the area for its next leg.
            f.next_wp, f.hold_until = f.next_wp + 1, None

    def on_event(self, data: dict[str, Any]) -> None:
        kind = data.get("kind")
        unit = data.get("unit") or {}
        name = unit.get("name")
        who = self.ident(name)
        if who is None or who[1] is None:
            return
        f = self.state.flights.get(who[0])
        live = self.live.get(who[0])
        if f is None or live is None:
            return
        if kind in ("birth", "takeoff"):
            live.out.discard(name)
        if kind == "takeoff":
            if not live.took_off:
                live.took_off = True
                f.state = FlightState.ENROUTE
                self._notify(f, f"took off from {data.get('place') or 'the airbase'}")
        elif kind == "land":
            live.landed.add(name)
            if isinstance(data.get("health"), (int, float)):   # how hurt it came home
                self._health(f, live, {name: data["health"]})
            self._landed(f, live, f"landed at {data.get('place') or 'an airbase'}")
        elif kind == "engine_shutdown":
            live.shutdown.add(name)
        elif kind == "unit_killed":
            if name in live.dead:
                return
            live.dead.add(name)
            f.aircraft = max(0, f.aircraft - 1)
            n = self._frame(live, name)
            if n is not None:
                self.state.squadrons[f.squadron_id].lose([n])
                f.airframes = [a for a in f.airframes if a != n]
            self._notify(f, f"lost {unit.get('type') or 'an aircraft'}: {f.aircraft} left")
            if f.aircraft == 0:
                f.state = FlightState.LOST
                self._detach(f)  # DCS removes a group whose last unit dies
                self._notify(f, "destroyed")
            else:
                self._landed(f, live, "landed")     # it may have been the last one still up
        elif kind == "unit_removed" and f.id in self.client and name not in live.landed and name not in live.dead:
            live.out.add(name)      # its player left it
            self._landed(f, live, "landed")

    def _landed(self, f: Flight, live: _Live, what: str) -> None:
        """Home, once every one of its jets still flying is down."""
        if f.state is not FlightState.LANDED and self._all(live, live.landed):
            f.state = FlightState.LANDED
            live.landed_at = self.clock()
            self._notify(f, what)

    # ---------- loop ----------

    def due(self) -> list[tuple[Flight, str]]:
        """Flights whose watchdog or landing calls for action now: (flight, "recover" | "abort")."""
        now = self.clock()
        out: list[tuple[Flight, str]] = []
        for fid, live in self.live.items():
            f = self.state.flights[fid]
            if live.busy:
                continue
            if f.state is FlightState.LANDED and live.landed_at is not None:
                if self._all(live, live.shutdown) or now - live.landed_at >= self.cfg.shutdown_timeout_s:
                    out.append((f, "recover"))
            elif not live.took_off and live.started_at is not None \
                    and now - live.started_at >= self.cfg.taxi_timeout_s:
                out.append((f, "abort"))
        return out

    async def tick(self, exits: list[Flight] | None = None) -> None:
        for name in list(self.orphans):
            try:
                await self.call(Op.DESPAWN_GROUP, {"group": name})
                self.orphans.discard(name)
            except Exception as e:  # noqa: BLE001
                log.warning("removing orphan %s failed: %s", name, e)
        for f in exits or []:
            if f.id in self.live:
                await self._try(self.recover(f, "left the map"), f)
        for f, what in self.due():
            if what == "recover":
                await self._try(self.recover(f), f)
            else:
                log.warning("%s never took off; aborting (taxi deadlock?)", f.id)
                await self._try(self.recover(f, "aborted, never took off"), f)

    # ---------- internals ----------

    def _live(self, flight: Flight) -> _Live:
        live = self.live.get(flight.id)
        if live is None or flight.spawn is not SpawnState.SPAWNED:
            raise ValueError(f"{flight.id} is not spawned")
        return live

    def _all(self, live: _Live, names: set[str]) -> bool:
        alive = [n for n in live.names if n not in live.dead and n not in live.out]
        return bool(alive) and all(n in names for n in alive)

    async def _despawn(self, flight: Flight, live: _Live) -> dict | None:
        live.busy = True
        try:
            return await self.call(Op.DESPAWN_GROUP, {"group": flight.dcs_group})
        finally:
            live.busy = False

    def _free_number(self, flight: Flight, side: Side) -> int:
        """A flight number (callsign/board number) no other spawned flight on this side is using."""
        used = {live.number for fid, live in self.live.items()
                if self.state.squadrons[self.state.flights[fid].squadron_id].side is side}
        n = flight_number_hint(flight.id)
        for k in range(89):
            cand = (n - 1 + k) % 89 + 1
            if cand not in used:
                return cand
        return n

    async def _try(self, coro, flight: Flight) -> None:
        try:
            await coro
        except Exception as e:  # noqa: BLE001 - retried on the next tick
            log.warning("%s: %s", flight.id, e)

    def _vanished(self, f: Flight) -> None:
        """The group is gone from DCS without us despawning it (mission restart, or removed)."""
        live = self.live.get(f.id)
        if f.id in self.client and live is not None and live.took_off and f.state is not FlightState.LANDED:
            # Players left their jets in the air (or the mission ended under them): they're home.
            self._home(f)
            f.state = FlightState.LANDED
            self._detach(f)
            self._notify(f, f"players left in the air: counted as back at base ({f.aircraft} aircraft)")
            return
        if f.state in (FlightState.PLANNED, FlightState.TAXI) or (live and not live.took_off):
            # Never got airborne: the aircraft are still at the base (held for it again).
            self.state.squadrons[f.squadron_id].back(f.airframes)
            f.state = FlightState.PLANNED
        elif f.state is FlightState.LANDED:
            self._home(f)
        else:
            f.start = StartMode.AIR  # resume in the air where it was last seen
        early = (live is not None and not live.took_off and self.clock() - live.spawned_at < 60
                 and f.id not in self.client)
        self._detach(f)
        if early:
            sq = self.state.squadrons[f.squadron_id]
            self._notify(f, f"removed by DCS right after spawning; check the airbase warehouse has "
                            f"{f.aircraft} {sq.aircraft_type}")
        else:
            self._notify(f, "no longer in DCS")

    def interrupt(self, f: Flight, by: float) -> bool:
        """DCS stopped under a players' flight: it waits for them (until ``by``), in the air where it was last seen or at
        its base. False if it had landed: nothing to go back to."""
        live = self.live.get(f.id)
        if f.spawn is not SpawnState.SPAWNED or f.id not in self.client or live is None or f.state in (
                FlightState.LANDED, FlightState.LOST):
            return False
        if live.took_off and f.pos is not None:
            left = [i for i, n in enumerate(live.names, 1) if n not in live.dead]
            f.player_seats = {new: f.player_seats.get(old) for new, old in enumerate(left, 1)}   # closed up, as its jets are
            f.resume, f.start = Resume(by, f.state), StartMode.AIR
            f.takeoff_time = min(f.takeoff_time, self.state.clock)   # it has gone: Fly is open, however early it left
        else:
            self.state.squadrons[f.squadron_id].back(f.airframes)
            f.resume, f.fuel = Resume(by), 1.0
        f.state = FlightState.PLANNED
        self._detach(f)
        self._notify(f, "DCS stopped with players in it: waiting for them " + ("in the air" if f.mid_air else "at its base"))
        return True

    def _gone(self, f: Flight) -> None:
        self.state.squadrons[f.squadron_id].lose(f.airframes)
        f.airframes = []
        f.aircraft = 0
        f.state = FlightState.LOST
        self._detach(f)

    def _detach(self, f: Flight) -> None:
        f.spawn = SpawnState.AGGREGATED
        f.dcs_group = None
        self.live.pop(f.id, None)
        if f.id in self.client:
            self.client.discard(f.id)
            for n in [n for n, (fid, _) in self.client_names.items() if fid == f.id]:
                del self.client_names[n]

    def _notify(self, f: Flight, what: str) -> None:
        log.info("%s %s", f.id, what)
        if self.notify:
            try:
                self.notify(f, what)
            except Exception:  # noqa: BLE001
                log.exception("notify failed for %s", f.id)
