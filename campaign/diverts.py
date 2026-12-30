"""Diverts (backlog item 24): something urgent comes up, and a flight already in the air is sent to it.

``Diverts`` is an Engine system for one side (the players'). Once a minute it looks for what can't wait for
the planner's next flights:

- troops in contact: a battle where our own are attacked, or losing, with no CAS due there soon;
- an enemy supply column on the road, with nobody on it, far enough from its end to be caught;
- enemy fighters our AWACS (or GCI) sees going for one of our flights with no fighters by it.

The best placed flight is sent: near enough, with the fuel, the right weapons, and a way there clear of the
SAMs known. AI flights just go (one in DCS gets its new route there). AI flights give up only what's worth
less: for troops in contact a BAI, for a column a target that's gone, for fighters a CAP's station (which it
goes back to; the tankers' own cover stays). Players are asked, and their flight counts as somewhat nearer than it is (``PLAYER_NEAR``); if they decline, or don't
answer in ``OFFER_S``, the next best flight is, or nobody goes. Declining costs nothing.

What a flight is sent to is in its waypoints from then on, so the map, the air war, the debrief and the
planner (which won't plan a second flight for it) follow by themselves. A jet's own waypoints and its
kneeboard can't be changed in the air: players get the place in words, a mark on the F10 map, and "say
again" for where it is now. With SRS (campaign/radio.py) OPS asks by voice too, on the flight's own frequency, and
takes the answer there (campaign/calls.py): the same choices as the menu's, by the same way (``Diverts.answer``).
"""
from __future__ import annotations

import copy
import logging
import math
import random
import re
import time
import zlib
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from . import calls, geo, routing
from .air_war import AIRBORNE, ATTACK_ACTIONS, FIGHTER_MISSIONS, NM
from .bubble import strength
from .catalog import combat_radius_m, flight_cruise_ms
from .comms import GUARD_MHZ
from .flight_spawn import ATTACK_RADIUS_M, ORBIT_DEFAULT_S
from .model import CampaignState, Flight, FlightState, GroundRole, ObjectiveType, Pos, Side, SpawnState, Waypoint
from .payloads import stores
from .radio import CROWD, OPS_SPEAKER, Part, spelled

log = logging.getLogger(__name__)

STEP_S = 60.0              # how often it looks
OFFER_S = 180.0            # players answer within this long
REACH_M = 60 * NM          # a flight is sent this far at most...
AIR_REACH_M = 50 * NM      # ...and to help against fighters
PLAYER_NEAR = 0.6          # players' distance counts as this much of it
HOME_M = 10 * NM           # not a flight this close to its base: just off, or about to land
AGAIN_S = 45 * 60.0        # the same need isn't put to anyone again for this long
FLIGHT_AGAIN_S = 15 * 60.0   # nor another one to the same flight
CAS_SOON_S = 25 * 60.0     # troops in contact have help coming if it's this near
CATCH_S = 5 * 60.0         # a column must be on the road this long after the flight gets to it
RANGE_SHARE = 0.9          # of what a type can fly in a sortie, all it may have flown when it's home
MIN_FUEL = 0.4             # and a flight in DCS has at least this much internal fuel
MAX_EXPOSURE = 0.06        # SAM exposure on the way (campaign/routing.py)
EGRESS_M = 15_000.0
STAYS_S = 60.0             # on the radio after a call that asks for nothing: for "say again"
HELP_S = 600.0             # a CAP stays this long where it was sent
THREAT_M = 100_000.0       # enemy fighters this near one of ours, and going to where it is
MGRS_TYPES = ("A-10C", "A-10C_2")   # take a grid; the rest latitude and longitude
CAS_WEAPONS = ("AGM-65", "MK-8", "MK8", "MK 8", "GBU", "CBU", "ROCKEYE", "HYDRA", "LAU", "BRM", "LS-6", "GB-6", "C-701", "APKWS", "MK-20",
               "CLUSTER", "BAP", "BOMB")


@dataclass
class Need:
    key: str           # "tic:town_x", "convoy:unit", "air:flight"
    kind: str          # "tic", "convoy", "air"
    score: float
    target: str        # objective, unit or flight id
    pos: Pos


@dataclass
class Offer:
    need: Need
    flight_id: str
    until: float
    sent: bool = False


@dataclass
class Active:
    """A flight on its way to what it was sent to."""
    need: Need
    flight_id: str
    before: dict[str, Any]     # what it was doing (``_keep``), to give it back
    asked: bool = False        # players took it
    told: bool = True          # DCS has its new route (an AI flight in DCS)


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _enemy(side: Side) -> Side:
    return Side.RED if side is Side.BLUE else Side.BLUE


class Diverts:
    name = "diverts"

    def __init__(self, state: CampaignState, planner: Any, gw: Any, air: Any, side: Side = Side.BLUE) -> None:
        self.st, self.planner, self.gw, self.air, self.side = state, planner, gw, air, side
        self.next = 0.0
        self.asked: dict[str, float] = {}      # need key or "f:<flight>" -> not again before
        self.refused: dict[str, set[str]] = {}   # need key -> flights that said no
        self.offers: dict[str, Offer] = {}     # flight -> its open offer
        self.active: dict[str, Active] = {}    # flight -> what it was sent to
        self.counts: dict[str, int] = {}       # "tic ai", "convoy player"... since the start, for the tests and tools
        # Wired by the engine; without it (the war offline) no players, and nothing in DCS.
        self.flown: Callable[[Flight], bool] = lambda f: False                     # players are in it, in DCS
        self.busy: Callable[[Flight], bool] = lambda f: False                      # players at work with our troops (campaign/reactions.py)
        self.desk: Any = None                                                      # what talks to players (``Desk``)
        self.reroute: Callable[[Flight], Awaitable[None]] | None = None            # an AI flight's route in DCS

    # ---------- System ----------

    def export(self) -> dict[str, Any]:
        return {"next": self.next, "asked": dict(self.asked), "counts": dict(self.counts),
                "active": [{"flight": a.flight_id, "asked": a.asked, "need": {**vars(a.need), "pos": [a.need.pos.x, a.need.pos.y]}}
                           for a in self.active.values()]}

    def restore(self, data: dict[str, Any]) -> None:
        self.next = float(data.get("next") or 0.0)
        self.asked = {str(k): float(v) for k, v in (data.get("asked") or {}).items()}
        self.counts = {str(k): int(v) for k, v in (data.get("counts") or {}).items()}
        for d in data.get("active") or []:
            n = {**d["need"], "pos": Pos(*d["need"]["pos"])}
            self.active[d["flight"]] = Active(Need(**n), d["flight"], {}, bool(d.get("asked")))

    def on_hello(self, hello: Any, new_run: bool) -> None:
        if new_run:     # a new mission: no jets in it yet to ask
            self.offers.clear()
            for a in self.active.values():
                a.told = True     # an AI flight spawns with its route as it is

    def on_event(self, data: dict[str, Any]) -> None:
        if data.get("kind") != "menu_select" or not str(data.get("key") or "").startswith("divert:"):
            return
        group = data.get("group")
        f = next((f for f in self.st.flights.values() if group and f.client_group == group), None)
        if f is not None:
            self.answer(f, str(data["key"]).partition(":")[2])

    def advance(self, t0: float, t1: float) -> None:
        if t1 < self.next:
            return
        self.next = t1 + STEP_S
        for o in list(self.offers.values()):
            f = self.st.flights.get(o.flight_id)
            if f is None or f.state not in AIRBORNE or f.aircraft <= 0 or not self.flown(f):
                self.offers.pop(o.flight_id)
            elif not self.stands(o.need):
                self._withdraw(o, "that tasking's gone: disregard")
            elif t1 >= o.until:
                self._withdraw(o, "no answer, so disregard. Continue as planned")
                self.refused.setdefault(o.need.key, set()).add(f.id)
        self._follow()
        for need in sorted(self.needs(), key=lambda n: (-n.score, n.key)):
            if self.asked.get(need.key, -math.inf) > t1 or any(o.need.key == need.key for o in self.offers.values()):
                continue
            f = self.best(need)
            if f is None:
                if self.refused.pop(need.key, None):    # whoever could, wouldn't
                    self.asked[need.key] = t1 + AGAIN_S
                continue
            self.asked["f:" + f.id] = t1 + FLIGHT_AGAIN_S
            if self.flown(f):
                self.offers[f.id] = Offer(need, f.id, t1 + OFFER_S)
                log.info("DIVERT %s asked: %s", f.callsign, need.key)
            else:
                self.send(f, need)
        for k in [k for k, t in self.asked.items() if t < t1]:
            del self.asked[k]

    async def tick(self) -> None:
        for a in list(self.active.values()):
            if a.told:
                continue
            f, a.told = self.st.flights.get(a.flight_id), True
            if f is None or f.spawn is not SpawnState.SPAWNED or self.reroute is None:
                continue    # it left DCS meanwhile: it flies its new route as it is
            try:
                await self.reroute(f)
            except Exception as e:  # noqa: BLE001 - it goes on with what it was doing
                log.warning("DIVERT %s can't be given its new route: %s", f.callsign, e)
                self._put_back(f, a)
        if self.desk is not None:
            for o in list(self.offers.values()):
                if not o.sent and (f := self.st.flights.get(o.flight_id)) is not None:
                    o.sent = True
                    await self.desk.offer(f, o)
            self.desk.on_air()

    # ---------- what's needed ----------

    def needs(self) -> list[Need]:
        return self._contacts() + self._columns() + self._fighters()

    def _contacts(self) -> list[Need]:
        out = []
        for at, b in sorted(self.st.battles.items()):
            us = self.planner.battle_targets(self.side, at)
            if not us:
                continue
            attacked = b.attacker is not self.side
            ours, theirs = self.gw.strengths(b) if not attacked else reversed(self.gw.strengths(b))
            if not attacked and ours >= theirs:
                continue
            pos = Pos(sum(u.pos.x for u in us) / len(us), sum(u.pos.y for u in us) / len(us))
            if not self._helped(pos):
                out.append(Need(f"tic:{at}", "tic", 3.0 if attacked else 2.0, at, pos))
        return out

    def _helped(self, pos: Pos) -> bool:
        """CAS of ours is due there soon."""
        for f in self.st.flights.values():
            if self.air.side_of(f) is not self.side or f.aircraft <= 0 or f.state in (FlightState.LANDED, FlightState.LOST, FlightState.EGRESS):
                continue
            i = self.attack(f)
            if i is not None and f.waypoints[i].action == "CAS" and _d(f.waypoints[i].pos, pos) <= ATTACK_RADIUS_M["CAS"] \
                    and self.eta(f, i) <= CAS_SOON_S:
                return True
        return False

    def _columns(self) -> list[Need]:
        going = {self.st.target_id(f) for f in self.st.flights.values() if f.state not in
                 (FlightState.LANDED, FlightState.LOST, FlightState.EGRESS)}
        return [Need(f"convoy:{c.id}", "convoy", 1.0 + c.load, c.id, c.pos) for c in self.st.ground_units.values()
                if c.side is _enemy(self.side) and c.role is GroundRole.SUPPLY and c.route and strength(c) > 0
                and c.id not in going and self.gw.eta(c) > CATCH_S]

    def _fighters(self) -> list[Need]:
        out = []
        up = [f for f in self.st.flights.values() if f.state in AIRBORNE and f.aircraft > 0 and f.pos is not None]
        ours = [f for f in up if self.air.side_of(f) is self.side]
        for g in up:
            if self.air.side_of(g) is self.side or g.mission != "INTERCEPT" or g.state is FlightState.EGRESS \
                    or g.next_wp >= len(g.waypoints) or not self.air.awacs(self.side, g.pos):
                continue
            to = g.waypoints[g.next_wp].pos
            prey = min((f for f in ours if f.mission not in FIGHTER_MISSIONS and _d(f.pos, g.pos) <= THREAT_M),
                       key=lambda f: _d(f.pos, to), default=None)
            if prey is not None and not any(f.mission in FIGHTER_MISSIONS and _d(f.pos, prey.pos) <= 20 * NM for f in ours):
                out.append(Need(f"air:{g.id}", "air", 5.0 if prey.mission in ("AWACS", "TANKER") else 4.0, prey.id, self.between(prey, g)))
        return out

    @staticmethod
    def between(prey: Flight, g: Flight) -> Pos:
        """Where to meet them: 10 km from ours, towards the fighters."""
        d = _d(prey.pos, g.pos) or 1.0
        k = min(1.0, 10_000 / d)
        return Pos(prey.pos.x + (g.pos.x - prey.pos.x) * k, prey.pos.y + (g.pos.y - prey.pos.y) * k)

    def stands(self, need: Need) -> bool:
        """It's still worth going (help on its way, which may be this flight, doesn't end it)."""
        if need.kind == "tic":
            return need.target in self.st.battles and bool(self.planner.battle_targets(self.side, need.target))
        if need.kind == "convoy":
            c = self.st.ground_units.get(need.target)
            return c is not None and strength(c) > 0 and bool(c.route)
        g = self.st.flights.get(need.key.partition(":")[2])
        prey = self.st.flights.get(need.target)
        return (g is not None and g.aircraft > 0 and g.state in AIRBORNE and g.state is not FlightState.EGRESS
                and prey is not None and prey.aircraft > 0 and prey.state in AIRBORNE)

    # ---------- who goes ----------

    def attack(self, f: Flight) -> int | None:
        """Its next attack waypoint's index."""
        return next((i for i in range(f.next_wp, len(f.waypoints)) if f.waypoints[i].action in ATTACK_ACTIONS), None)

    def eta(self, f: Flight, i: int) -> float:
        """Seconds until it's at waypoint ``i``."""
        here = f.pos if f.state in AIRBORNE else None
        t = 0.0 if here is not None else max(0.0, f.takeoff_time - self.st.clock)
        here = here or self.planner.base_pos(self.st.squadrons[f.squadron_id])
        speed = flight_cruise_ms(self.st, f)
        for w in f.waypoints[f.next_wp:i + 1]:
            t += _d(here, w.pos) / (w.speed_ms or speed)
            t = max(t, float(w.params.get("push", 0.0)) - self.st.clock)   # held at the rendezvous (campaign/push.py)
            here = w.pos
        return t

    def free(self, f: Flight, need: Need) -> bool:
        """What it's doing is worth less than ``need``."""
        if self.flown(f) and (self.busy(f) or self.st.target_id(f) == need.target):      # it's there already
            return False
        if need.kind == "air":
            pkg = self.st.packages.get(f.package_id)
            if pkg is not None and pkg.target_id == "support_cover":   # it's guarding the tankers: it stays
                return False
            return f.mission == "CAP" and any(w.action == "ORBIT" for w in f.waypoints[f.next_wp:])
        if f.mission not in ("CAS", "BAI"):
            return False
        i = self.attack(f)
        if self.flown(f):   # they know what they have left; but not off a fight of their own
            mine = self.st.target_id(f) in self.st.battles
            return armed(self.st.squadrons[f.squadron_id].aircraft_type, f) and not (i is not None and mine)
        if i is None:       # it has attacked
            return False
        if need.kind == "tic" and f.mission == "BAI":
            return True
        w = f.waypoints[i]
        return not self.air._targets(self.side, w, float(w.params.get("radius_m", ATTACK_RADIUS_M["CAS"])))

    def best(self, need: Need) -> Flight | None:
        no = self.refused.get(need.key, set())
        reach = AIR_REACH_M if need.kind == "air" else REACH_M
        near = []
        for f in self.st.flights.values():
            if f.id in no or f.id in self.active or f.id in self.offers or f.aircraft <= 0 or f.pos is None \
                    or f.state not in AIRBORNE or f.state is FlightState.EGRESS or self.air.side_of(f) is not self.side \
                    or self.asked.get("f:" + f.id, -math.inf) > self.st.clock or f.id == need.target or not self.free(f, need):
                continue
            sq = self.st.squadrons[f.squadron_id]
            home = self.planner.base_pos(sq)
            d = _d(f.pos, need.pos)
            if d > reach or _d(f.pos, home) < HOME_M:
                continue
            speed = flight_cruise_ms(self.st, f)
            flown = max(0.0, self.st.clock - f.takeoff_time) * speed
            if flown + d + _d(need.pos, home) > 2 * combat_radius_m(sq.aircraft_type) * RANGE_SHARE:
                continue
            if f.spawn is SpawnState.SPAWNED and f.fuel < MIN_FUEL:
                continue
            if need.kind == "convoy" and self.gw.eta(self.st.ground_units[need.target]) < d / speed + CATCH_S:
                continue
            near.append((d * (PLAYER_NEAR if self.flown(f) else 1.0), f.id))
        for _, fid in sorted(near)[:3]:   # the way there, for the nearest few (it takes a while to work out)
            f = self.st.flights[fid]
            if self.planner.threats(self.side).exposure(self.way(f.pos, self.where(need, f))) <= MAX_EXPOSURE:
                return f
        return None

    def way(self, a: Pos, b: Pos) -> list[Pos]:
        """From a to b, round the SAMs known."""
        th = self.planner.threats(self.side)
        if th.exposure([a, b]) <= 0:
            return [a, b]
        return routing.Field(b, th, [a]).path(a)

    def where(self, need: Need, f: Flight) -> Pos:
        """Where it'll be when the flight gets there."""
        if need.kind == "convoy" and (c := self.st.ground_units.get(need.target)) is not None:
            return self.gw.predict(c, _d(f.pos, c.pos) / flight_cruise_ms(self.st, f))
        if need.kind == "air":
            g, prey = self.st.flights.get(need.key.partition(":")[2]), self.st.flights.get(need.target)
            if g is not None and prey is not None and g.pos is not None and prey.pos is not None:
                return self.between(prey, g)
        return need.pos

    # ---------- sending it ----------

    @staticmethod
    def _keep(f: Flight) -> dict[str, Any]:
        return {"waypoints": copy.deepcopy(f.waypoints), "next_wp": f.next_wp, "hold_until": f.hold_until, "mission": f.mission,
                "target_id": f.target_id}

    def _put_back(self, f: Flight, a: Active) -> None:
        self.active.pop(f.id, None)
        for k, v in a.before.items():
            setattr(f, k, v)

    def send(self, f: Flight, need: Need, asked: bool = False) -> None:
        """Its waypoints from here on: there, and home (a CAP: back to its station)."""
        a = self.active[f.id] = Active(need, f.id, self._keep(f), asked, told=f.spawn is not SpawnState.SPAWNED or asked)
        self.asked[need.key] = self.st.clock + AGAIN_S
        self.refused.pop(need.key, None)
        k = f"{need.kind} {'player' if asked else 'ai'}"
        self.counts[k] = self.counts.get(k, 0) + 1
        at, i = self.where(need, f), f.next_wp
        rest = f.waypoints[i:]
        alt = next((w.alt_m for w in f.waypoints if w.action in ("CAS", "ORBIT")), f.alt_m or 5_000.0)
        there = [Waypoint(p, alt) for p in self.way(f.pos, at)[1:-1]]
        if need.kind == "air":
            if f.hold_until is not None and rest and rest[0].action == "ORBIT":   # back for the rest of its time
                left = max(0.0, f.hold_until - self.st.clock)
                rest[0] = Waypoint(rest[0].pos, rest[0].alt_m, rest[0].tot, "ORBIT", {**rest[0].params, "duration_s": left}, rest[0].speed_ms)
            f.waypoints = f.waypoints[:i] + there + [Waypoint(at, alt, action="ORBIT", params={"duration_s": min(HELP_S, ORBIT_DEFAULT_S), "divert": True})] + rest
        else:
            sq = self.st.squadrons[f.squadron_id]
            home = self.planner.base_pos(sq)
            back = self.way(at, home)
            d = _d(at, back[1]) or 1.0
            m = min(EGRESS_M, d / 2)
            out = Pos(at.x + (back[1].x - at.x) * m / d, at.y + (back[1].y - at.y) * m / d)
            land = f.waypoints[-1] if f.waypoints[-1].action == "LAND" else Waypoint(home, 0, action="LAND", params={"base": sq.base_id})
            for w in f.waypoints[:i]:       # what it did before isn't what it's on now
                if w.action in ATTACK_ACTIONS:
                    w.action = None
            f.waypoints = (f.waypoints[:i] + there + [Waypoint(at, alt, action="CAS", params={"divert": True}), Waypoint(out, alt)]
                           + [Waypoint(p, alt) for p in back[1:-1]] + [land])
            f.mission = "CAS" if need.kind == "tic" else "BAI"
            f.target_id = need.target
        f.hold_until = None
        f.state = FlightState.ENROUTE
        log.info("DIVERT %s (%s) to %s, %.0f nm%s", f.callsign, a.before["mission"], need.key, _d(f.pos, at) / NM,
                 " (players)" if asked else "")

    def _follow(self) -> None:
        """Flights on their way: a column moves on; one that's done, or has nothing left to go to."""
        for a in list(self.active.values()):
            f = self.st.flights.get(a.flight_id)
            i = next((i for i, w in enumerate(f.waypoints) if w.params.get("divert")), None) if f is not None else None
            # Players work over it as long as they like: theirs till they're home. The AI has been there once it's past.
            gone = f is None or i is None or f.state not in AIRBORNE or f.aircraft <= 0
            if gone or (f.next_wp > i and (not a.asked or self._home(f))):
                self.active.pop(a.flight_id)
                if a.asked and self.desk is not None and f is not None:
                    self.desk.done(f)
                continue
            if not self.stands(a.need):
                if a.asked:
                    self.active.pop(f.id)
                    if self.desk is not None:
                        self.desk.over(f, a.need)
                continue    # the AI finds nothing there and goes home
            if a.need.kind == "convoy" and f.pos is not None and (a.asked or f.spawn is SpawnState.AGGREGATED):
                f.waypoints[i].pos = self.where(a.need, f)

    def _home(self, f: Flight) -> bool:
        return f.pos is not None and _d(f.pos, self.planner.base_pos(self.st.squadrons[f.squadron_id])) < HOME_M

    # ---------- players ----------

    def answer(self, f: Flight, what: str, remark: str = "") -> None:
        """A choice in the flight's Divert menu, or on the radio (``remark``: what OPS adds to its reply there)."""
        o, a = self.offers.get(f.id), self.active.get(f.id)
        if what == "again" and self.desk is not None and (o or a):
            self.desk.again(f, (o or a).need)
        elif what == "accept" and o is not None:
            del self.offers[f.id]
            if not self.stands(o.need):
                self._withdraw(o, "that tasking's gone: disregard")
                return
            struck = any(w.action in ATTACK_ACTIONS for w in f.waypoints[:f.next_wp])
            self.send(f, o.need, asked=True)
            if self.desk is not None:
                self.desk.accepted(f, o.need, struck, remark)
        elif what == "decline" and o is not None:
            self.refused.setdefault(o.need.key, set()).add(f.id)
            self._withdraw(o, "copy, continue as planned", remark)
            self.next = min(self.next, self.st.clock)
        elif what == "back" and a is not None and a.asked and a.before:
            self._put_back(f, a)
            self.refused.setdefault(a.need.key, set()).add(f.id)
            self.asked.pop(a.need.key, None)
            self.next = min(self.next, self.st.clock)
            if self.desk is not None:
                self.desk.given_back(f, remark)

    def _withdraw(self, o: Offer, why: str, remark: str = "") -> None:
        self.offers.pop(o.flight_id, None)
        f = self.st.flights.get(o.flight_id)
        log.info("DIVERT %s: %s: %s", f.callsign if f else o.flight_id, o.need.key, why)
        if self.desk is not None and f is not None:
            self.desk.closed(f, why, remark)

    def status_lines(self) -> list[str]:
        out = []
        for a in self.active.values():
            f = self.st.flights.get(a.flight_id)
            if f is not None:
                out.append(f"{f.callsign} diverted: {a.need.kind} {a.need.target}")
        return out


def armed(aircraft_type: str, f: Flight) -> bool:
    """It took off with something for vehicles besides its gun (the A-10's is enough)."""
    if aircraft_type.startswith("A-10"):
        return True
    return any(any(w in name.upper() for w in CAS_WEAPONS) for name, _ in stores(aircraft_type, f.loadout, f.pylons) or [])


# ---------- what players see and hear ----------

DIVERT_DRAW_ID = 6000       # its marks on the F10 map: this plus the flight's number (ghosts 3900 up, tests 4000 to 5300)
QUESTION = "Can you take it?"
OFFER_TEXT_S, INFO_TEXT_S, SHORT_TEXT_S, PUSH_TEXT_S = 45, 45, 12, 25
ASKING = [{"label": "Accept", "key": "divert:accept"}, {"label": "Decline", "key": "divert:decline"},
          {"label": "Say again", "key": "divert:again"}]
ON_IT = [{"label": "Say again (where it is now)", "key": "divert:again"}, {"label": "Give it back", "key": "divert:back"}]


TALKING_S = 40.0            # an answer this soon after OPS has spoken needn't start with "Ops"
MANNERS_ODDS = 1 / 3        # how often a call without a callsign gets a remark
MANNERS = ("Callsigns are free, by the way.", "I'll assume that was you.", "Next time, with a callsign.", "Whoever that was, good enough.",
           "Radio discipline, please.", "Your callsign's on your kneeboard, if you've lost it.")


@dataclass
class Brief:
    """A tasking, as a flight's told of it."""
    what: str
    care: str = ""                  # what to mind there
    bearing: str = ""               # "040", magnetic, from the jet
    nm: int = 0
    at: str = ""                    # its coordinates, as the jet takes them; "": it's moving in the air
    grid: bool = False
    feet: int | None = None         # its elevation
    sams: bool | None = None        # known ones reach the direct way there
    troops: float = 0.0             # our troops' frequency there, MHz

    def text(self) -> str:
        lines = [f"{self.what} {self.care}".strip()]
        if self.bearing:
            lines.append(f"From you: {self.bearing} magnetic, {self.nm} nm.")
        if self.at:
            lines.append(("Grid " if self.grid else "") + self.at + (f", elevation {self.feet:,.0f} ft." if self.feet is not None else "."))
        if self.sams is not None:
            lines.append("Known SAM sites reach the direct way there: go round them, they're on your map." if self.sams
                         else "No SAM site known on the direct way there.")
        if self.troops:
            lines.append(f"Our troops there: {self.troops:.3f} MHz. Check in when you're on station.")
        return "\n".join(lines)

    def aloud(self) -> str:
        """Shorter, and without the coordinates: they're asked for."""
        out = [self.what]
        if self.bearing:
            out.append(f"{self.bearing} for {self.nm} miles{self._high()}.")
        if self.sams:
            out.append("Known SAM sites reach the direct way there.")
        return " ".join(out)

    def contact(self) -> str:
        """For the flight that takes it."""
        return f"Check in with our troops there on {self.troops:.3f}".rstrip("0").rstrip(".") + "." if self.troops else ""

    def coordinates(self) -> str:
        if not self.at:
            return f"no coordinates, they're moving. {self.bearing} for {self.nm} miles." if self.bearing else "no coordinates, they're moving."
        return f"{'grid ' if self.grid else ''}{spelled(self.at)}{self._high()}."

    def _high(self) -> str:
        if self.feet is None:
            return ""
        high = round(self.feet, -2)
        return f", elevation {abs(high):,.0f} ft{' below sea level' if high < 0 else ''}" if high else ", at sea level"


def about(n: int) -> str:
    """How many vehicles, as somebody on the radio would know it."""
    return "a few" if n < 5 else f"about {5 * round(n / 5)}"


ORDINALS = {"1st": "First", "2nd": "Second", "3rd": "Third", "4th": "Fourth", "5th": "Fifth", "6th": "Sixth", "7th": "Seventh", "8th": "Eighth",
            "9th": "Ninth", "10th": "Tenth"}


def unit_aloud(name: str) -> str:
    """A formation's name on the radio: "1st BCT: mechanised battalion (Bradley)" is "First Brigade, mechanised battalion"."""
    name = re.sub(r"\s*\([^)]*\)", "", name).replace("BCT", "Brigade").replace(":", ",")
    return re.sub(r"\b\d+(?:st|nd|rd|th)\b", lambda m: ORDINALS.get(m[0], m[0]), name)


class Desk:
    """OPS talking to a players' flight: its text and radio menu (F10 > Divert) are its DCS group's, so everybody in it
    has them and anybody in it answers for it."""

    def __init__(self, engine: Any) -> None:
        self.e, self.st = engine, engine.state
        self.stations: dict[str, str] = {}      # OPS's on the radio -> the flight it's there for
        self.last: dict[str, tuple[float, str]] = {}    # OPS's station on a package's frequency -> that, and its last call, to say again
        self.others: dict[str, float] = {}      # the packages' stations, and those on guard -> till when
        self.battles: dict[str, str] = {}       # our troops' stations -> the battle
        self.manners = ""                       # the last remark

    # ---------- calls from Diverts ----------

    async def offer(self, f: Flight, o: Offer) -> None:
        b = await self.brief(f, o.need)
        self._aloud(f, f"{b.aloud()} {QUESTION}")
        await self._say(f, f"{f.callsign}, can you take a new tasking? {b.text()}\n"
                           f"Answer in the radio menu within {OFFER_S / 60:.0f} minutes: F10 > Divert > Accept or Decline.", OFFER_TEXT_S)
        await self._menu(f, ASKING)

    def accepted(self, f: Flight, need: Need, struck: bool = False, remark: str = "") -> None:
        """``struck``: it had attacked what it had before."""
        self.e.debriefs.retask(f, keep=struck)

        async def go() -> None:
            b = await self.brief(f, need)
            self._aloud(f, f"it's yours. Marked on your map. {b.care} {b.contact()} {remark}")
            await self._say(f, f"{f.callsign}, it's yours. {b.text()}\n"
                               "It's marked on the F10 map; your jet's own waypoints haven't changed.", INFO_TEXT_S)
            await self._menu(f, ON_IT)
            await self._mark(f, need)
        self.e.background(go())

    def again(self, f: Flight, need: Need) -> None:
        async def go() -> None:
            b = await self.brief(f, need)
            self._aloud(f, f"{b.aloud()} {QUESTION if f.id in self.e.diverts.offers else b.contact()}")
            await self._say(f, b.text(), INFO_TEXT_S, log_it=False)
            if f.id in self.e.diverts.active:
                await self._mark(f, need)
        self.e.background(go())

    def closed(self, f: Flight, why: str, remark: str = "") -> None:
        """Not theirs (any more)."""
        self._aloud(f, f"{why}. {remark}")      # at once: OPS leaves their frequency next

        async def go() -> None:
            await self._say(f, f"{f.callsign}, {why}.", SHORT_TEXT_S)
            await self._clear(f)
        self.e.background(go())

    def given_back(self, f: Flight, remark: str = "") -> None:
        self.e.debriefs.retask(f)
        self.closed(f, "copy, continue as planned", remark)

    def over(self, f: Flight, need: Need) -> None:
        what = {"tic": "the fight's over", "convoy": "that column's gone: destroyed, or where it was going",
                "air": "those fighters are down or gone home"}[need.kind]
        after = "Back to your station" if need.kind == "air" else "Nothing else for you: home when you're ready"
        self.closed(f, f"{what}. {after}")

    def done(self, f: Flight) -> None:
        """They're home, or lost."""
        self.e.background(self._clear(f))

    # ---------- the words ----------

    async def brief(self, f: Flight, need: Need) -> Brief:
        """What, where from the jet, and where on the map."""
        d: Diverts = self.e.diverts
        pos = d.where(need, f) if need.kind != "convoy" else self.st.ground_units[need.target].pos if need.target in self.st.ground_units else need.pos
        b = Brief(self.what(need))
        if need.kind == "tic":
            b.care = "Our own are close, so make sure of your target."
            b.troops = self._battle_mhz(need.target)
        elif need.kind == "air":
            b.care = "Get between them, then go back to your station."
        if f.pos is not None:
            brg = (math.degrees(math.atan2(pos.y - f.pos.y, pos.x - f.pos.x)) - self.e.scenario.magvar) % 360
            b.bearing, b.nm = f"{round(brg) or 360:03d}", round(_d(f.pos, pos) / NM)
        if need.kind == "air":
            return b
        theatre = self.e.scenario.theater_map
        if theatre in geo.TERRAINS:
            from .kneeboard import ddm, ground_key
            lat, lon = geo.xy_to_ll(theatre, pos)
            b.grid = self.st.squadrons[f.squadron_id].aircraft_type in MGRS_TYPES
            b.at = geo.mgrs(lat, lon) if b.grid else ddm(lat, lon)
            high = (await self.e.session.ground_heights([pos])).get(ground_key(pos)) if self.e.session is not None else None
            b.feet = round(high / 0.3048, -1) if high is not None else None
        if f.pos is not None:
            b.sams = bool(d.planner.threats(d.side).covering([f.pos, pos]))
        return b

    def what(self, need: Need) -> str:
        objs = self.e.scenario.theater.objectives
        if need.kind == "tic":
            b, us = self.st.battles.get(need.target), self.e.diverts.planner.battle_targets(self.e.diverts.side, need.target)
            n = about(sum(strength(u) for u in us))
            where = objs[need.target].name if need.target in objs else "the front"
            how = "Our troops are under attack" if b is None or b.attacker is not self.e.diverts.side else "Our attack is in trouble"
            return f"Troops in contact at {where}. {how}: {n} enemy vehicles around it."
        if need.kind == "convoy":
            c = self.st.ground_units.get(need.target)
            if c is None:
                return "An enemy supply column."
            near = self.near(c.pos)
            left = self.e.diverts.gw.eta(c)
            to = objs[c.route[-1]].name if c.route and c.route[-1] in objs else ""
            return (f"An enemy supply column on the road{f' near {near}' if near else ''}: {about(strength(c))} vehicles"
                    + (f", going to {to}" if to else "") + f". It's there in about {max(1, round(left / 60))} minutes.")
        g, prey = self.st.flights.get(need.key.partition(":")[2]), self.st.flights.get(need.target)
        who = f"{prey.callsign} ({ {'AWACS': 'AWACS', 'TANKER': 'tanker'}.get(prey.mission, prey.mission)})" if prey is not None else "one of ours"
        n = f"{g.aircraft} enemy fighter{'s' if g.aircraft != 1 else ''}" if g is not None else "Enemy fighters"
        return f"{n} going for {who}, with nobody covering."

    def near(self, pos: Pos) -> str:
        objs = [o for o in self.e.scenario.theater.objectives.values() if o.type is not ObjectiveType.BRIDGE]
        o = min(objs, key=lambda o: _d(o.pos, pos), default=None)
        return o.name if o is not None and _d(o.pos, pos) <= 15_000 else ""

    # ---------- on the radio ----------

    def _radio(self) -> Any:
        radio = getattr(self.e, "radio", None)
        return radio if radio is not None and radio.on else None

    @staticmethod
    def _station(f: Flight) -> str:
        return f"OPS {f.callsign}"

    def on_air(self) -> None:
        """OPS is on the flights' own frequencies while it has something for them, and leaves when that's over."""
        radio, d = self._radio(), self.e.diverts
        if radio is None:
            return
        now = time.monotonic()
        want = {fid for fid in (*d.offers, *(a.flight_id for a in d.active.values() if a.asked))
                if (f := self.st.flights.get(fid)) is not None and d.flown(f)}
        for fid in want:
            self._open(self.st.flights[fid])
        for name in [n for n, fid in self.stations.items() if fid not in want]:
            del self.stations[name]
            radio.leave(name)
        for name in [n for n, t in self.others.items() if t <= now]:
            del self.others[name]
            self.last.pop(name, None)
            radio.leave(name)
        rx = getattr(self.e, "reactions", None)
        near = {at for at in self.st.battles if self._battle_mhz(at) and rx.near(at)} if rx is not None else set()
        for at in near:
            self._open_battle(at, self._battle_mhz(at))
        for name in [n for n, at in self.battles.items() if at not in near]:
            del self.battles[name]
            radio.leave(name)

    def _open(self, f: Flight) -> bool:
        radio = self._radio()
        if radio is None or not f.freq_mhz:
            return False
        self.stations[self._station(f)] = f.id
        return radio.open(self._station(f), (f.freq_mhz,), OPS_SPEAKER, calls.OPS_WORDS, self.on_heard) is not None

    def _aloud(self, f: Flight, text: str) -> None:
        if self._open(f):
            text = " ".join(text.split())
            self._radio().say(self._station(f), (f.freq_mhz,), f"{f.callsign}, Ops. {text[:1].upper()}{text[1:]}", about=f.id)

    # ---------- our troops, on their battle's frequency ----------

    def _battle_mhz(self, at: str) -> float:
        return self.st.sides[Side.BLUE].battle_freqs.get(at, 0.0)

    def _battle_name(self, at: str) -> str:
        o = self.e.scenario.theater.objectives.get(at)
        return f"Troops {o.name if o is not None else at}"

    def _troops_aloud(self, at: str, who: str, text: str, to: list[Flight], kind: str) -> None:
        radio, mhz = self._radio(), self._battle_mhz(at)
        if radio is None or self.e.diverts is None:
            return
        whom = "Aircraft overhead" if kind == "ask" else ", ".join(f.callsign for f in to)      # they don't know who it is yet
        said = {"text": f"{whom}, {unit_aloud(who)}. {text[:1].upper()}{text[1:]}", "about": f"{kind} {whom}", "who": who, "speaker": self._voice(who)}
        if kind == "friendly":
            name, on = f"Guard {self._battle_name(at)}" if mhz else "Guard", (GUARD_MHZ, *([mhz] if mhz else []))
            if radio.open(name, on, deaf=True) is not None:
                self.others[name] = time.monotonic() + STAYS_S
                radio.say(name, on, urgent=True, **said)
        elif mhz and self._open_battle(at, mhz):
            radio.say(self._battle_name(at), (mhz,), urgent=kind == "out", **said)

    @staticmethod
    def _voice(who: str) -> int:
        return CROWD[zlib.crc32(who.encode()) % len(CROWD)]

    def _open_battle(self, at: str, mhz: float) -> bool:
        name = self._battle_name(at)
        self.battles[name] = at
        return self._radio().open(name, (mhz,), words=calls.TROOPS_WORDS, on_heard=self.on_battle) is not None

    async def on_battle(self, station: str, who: str, text: str) -> None:
        """What a player says on a battle's frequency: they check in, and out."""
        at, rx, (what, callsign) = self.battles.get(station, ""), self.e.reactions, calls.to_troops(text)
        near = rx.near(at) if at in self.st.battles else []
        f = next((f for f in near if callsign and f.callsign == callsign.partition("-")[0]), near[0] if len(near) == 1 else None)
        log.info("TROOPS hear %s (%s): %r: %s, %s", who or "somebody", station, text, what or "unclear", f.callsign if f else callsign or "nobody known")
        if not near or what in ("", "ack", "no") or not (us := rx.speaker(at, near[0])):
            return
        mhz, on = self._battle_mhz(at), f is not None and (f.id, at) in rx.on
        if f is None or what == "check":
            reply = f"{f.callsign}, {unit_aloud(us)}. Loud and clear." if f is not None else "Station calling, say your callsign."
            self._radio().say(station, (mhz,), reply, who=us, speaker=self._voice(us))
            return
        if what == "in" or not on and (what == "hail" or what == "yes" and (f.id, at, "ask") in rx.told):
            rx.check_in(f, at)
        elif what == "again":
            rx.again(f, at)
        elif what == "out":
            rx.check_out(f, at)
        await rx.talk()

    # ---------- a package, on its frequency (campaign/push.py) ----------

    def _open_package(self, pid: str) -> tuple[str, float] | None:
        """OPS there, for as long as there's something to say and a while after."""
        radio, pkg = self._radio(), self.st.packages.get(pid)
        if radio is None or self.e.diverts is None or pkg is None or not pkg.freq_mhz:
            return None
        name = f"OPS package {pkg.freq_mhz:.3f}"
        if radio.open(name, (pkg.freq_mhz,), OPS_SPEAKER, calls.OPS_WORDS, self.on_package) is None:
            return None
        self.others[name] = time.monotonic() + STAYS_S
        return name, pkg.freq_mhz

    def package(self, f: Flight, text: str, must: bool = False, short: str = "", about: str = "", good_for: float | None = None) -> None:
        """An AI flight to the others. ``must``: it's said even if there's no quiet moment for it. ``short``: said instead if the
        frequency's busy. ``about``: a newer call of the flight's about the same replaces one still waiting. ``good_for``: a warning, ahead of
        everything else, and of no use later than this (seconds)."""
        if (on := self._open_package(f.package_id)) is None:
            return
        voice = CROWD[zlib.crc32(f.id.encode()) % len(CROWD)]
        if good_for is not None:
            self._radio().say(on[0], on[1:], text, urgent=True, who=f.callsign, speaker=voice, short=short, good_for=good_for)
        elif must:
            self._radio().say(on[0], on[1:], text, who=f.callsign, speaker=voice)
        else:
            self._radio().chatter(on[0], on[1:], [Part(text, f.callsign, voice, short)], about=f"package {f.id} {about}")

    def to_package(self, pid: str, text: str, about: str, urgent: bool = False) -> None:
        """OPS to all of them."""
        if (on := self._open_package(pid)) is not None:
            self.last[on[0]] = (on[1], text)
            self._radio().say(on[0], on[1:], text, about=about, urgent=urgent)

    async def on_package(self, station: str, who: str, text: str) -> None:
        """What a player says there: to each other, unless it's to OPS, or right after it has spoken."""
        a = calls.answer(text)
        to_us = a.ops or "[unk]" not in text and a.what and self._radio().talked(station, TALKING_S)
        log.info("OPS hears %s (%s): %r: %s", who or "somebody", station, text, (a.what or "unclear") if to_us else "not to it")
        mhz, last = self.last.get(station, (0.0, ""))
        if to_us and mhz and a.what in ("again", "check"):
            self._radio().say(station, (mhz,), last if a.what == "again" else "Ops, loud and clear.", about="answer")

    async def on_heard(self, station: str, who: str, text: str) -> None:
        """What a player (``who``, in SRS) says on their flight's frequency while OPS is there. OPS called them, so it doesn't ask who they
        are. Without "Ops" it's to each other, unless OPS has just spoken and all of it was words it knows."""
        f, d, a = self.st.flights.get(self.stations.get(station, "")), self.e.diverts, calls.answer(text)
        to_us = a.ops or "[unk]" not in text and a.what and self._radio().talked(station, TALKING_S)
        log.info("OPS hears %s (%s): %r: %s", who or "somebody", f.callsign if f else station, text, (a.what or "unclear") if to_us else "not to it")
        if f is None or not to_us:
            return
        offer, active = d.offers.get(f.id), d.active.get(f.id)
        if offer is None and active is None:
            return
        what = "decline" if a.what == "back" and offer is not None else a.what
        if what == "check":
            self._aloud(f, "loud and clear.")
        elif what == "coordinates":
            b = await self.brief(f, (offer or active).need)
            self._aloud(f, f"{b.coordinates()} {QUESTION if f.id in d.offers else ''}")
        elif what == "again":
            d.answer(f, what)
        elif offer is not None:
            if what in ("accept", "decline"):
                d.answer(f, what, self._remark(a))
            else:
                self._aloud(f, "is that a yes? Say accept or decline." if what == "ack" else "say again? Accept or decline.")
        elif what == "back":
            d.answer(f, what, self._remark(a))
        elif what == "decline":
            self._aloud(f, "it's yours already. Say cancel tasking to give it back.")
        elif not what:
            self._aloud(f, "say again?")

    def _remark(self, a: calls.Answer) -> str:
        """Now and then, on how they talk on the radio."""
        if a.named or random.random() >= MANNERS_ODDS:
            return ""
        self.manners = random.choice([m for m in MANNERS if m != self.manners])     # not the same twice running
        return self.manners

    # ---------- to DCS ----------

    async def _call(self, op: str, data: dict[str, Any]) -> None:
        try:
            await self.e.mission_call(op, data)
        except Exception as e:  # noqa: BLE001 - they've left, or DCS has stopped: the war goes on
            log.warning("DIVERT %s failed: %s", op, e)

    async def push(self, f: Flight, text: str) -> None:
        """About its package's push, as text (campaign/push.py)."""
        await self._say(f, f"{f.callsign}, {text}", SHORT_TEXT_S if len(text) < 20 else PUSH_TEXT_S)

    async def troops(self, at: str, who: str, text: str, to: list[Flight], kind: str) -> None:
        """Our troops in a battle, to flights there (campaign/reactions.py)."""
        self._troops_aloud(at, who, text, to, kind)
        mhz = self._battle_mhz(at)
        voice = f'Say "on station" on {mhz:.3f}, or ' if mhz and self._radio() is not None else ""
        for f in to:
            if kind == "ask" and not self.e.reactions.sent(f, at):
                continue            # just passing by
            how = f"\n{voice}F10 > Other > Troops > Check in." if kind == "ask" else ""
            await self._say(f, f"{f.callsign}, {text}{how}", INFO_TEXT_S if len(text) > 90 else SHORT_TEXT_S,
                            who=f"{who} ({mhz:.3f})" if mhz else who, key="troops")

    async def _say(self, f: Flight, text: str, seconds: int, log_it: bool = True, who: str = "OPS", key: str = "divert") -> None:
        """On the group's screens for as long as it takes to read and write down, and in its pilots' traffic."""
        await self._call("message", {"audience": f"group:{f.client_group}", "text": f"{who}: {text}", "duration": seconds})
        if log_it and self.e.roster is not None:
            from .messages import Message, Precedence, Station
            seats = {u for u in f.player_seats.values() if u}
            pids = tuple(p for p, u in self.e.roster.ucids.items() if u in seats and self.e.messages.has_script(p))
            if pids:    # without the client script it'd be a second copy, in the chat
                await self.e.messages.send(Message(Precedence.PRIORITY, Station.OPS, " ".join(((f"{who}: " if who != "OPS" else "") + text).split("\n")), players=pids,
                                                   key=f"{key}:{f.id}"))

    async def _menu(self, f: Flight, items: list[dict[str, str]]) -> None:
        await self._call("menu", {"audience": f"group:{f.client_group}", "root": "Divert", "items": items})

    def _id(self, f: Flight) -> int:
        return DIVERT_DRAW_ID + (f.number or 0)

    async def _mark(self, f: Flight, need: Need) -> None:
        d: Diverts = self.e.diverts
        pos = self.st.ground_units[need.target].pos if need.target in self.st.ground_units else d.where(need, f)
        name = {"tic": "troops in contact", "convoy": "supply column (now)", "air": "enemy fighters (now)"}[need.kind]
        await self._call("draw", {"id": self._id(f), "audience": f"group:{f.client_group}", "shape": "mark", "read_only": True,
                                  "pos": {"x": pos.x, "y": pos.y}, "text": f"{f.callsign}: {name}"})

    async def _clear(self, f: Flight) -> None:
        await self._menu(f, [])
        await self._call("undraw", {"id": self._id(f)})
