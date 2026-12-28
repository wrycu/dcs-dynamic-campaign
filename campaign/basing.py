"""Squadrons and cratered runways (backlog item 15).

A damaged runway has craters (campaign/damage.py ``crater_slots``: the ones players see in DCS). An
aircraft can take off if the longest stretch of the runway without one is long enough for it
(``TAKEOFF_M``, loaded). Of several runways, the best one counts; an undamaged one always does.

A squadron that can't take off:
- flies no new sorties, and its planned ones are cancelled with the rest of their packages (not
  one with players in it), until enough of the craters are filled (``AirWar`` repairs runways by
  the hour);
- if that's ``FERRY_MIN_H`` or more away, ferries to the nearest airbase of its side that suits it
  (``refuge``), if its aircraft can get off empty (``FERRY_SHARE`` of the loaded run). Its ready
  aircraft go as FERRY flights, two at a time, real ones in DCS near players; once they're off,
  the squadron is based there (``Squadron.base_id``). Those being turned round or repaired follow
  without a flight. It goes home (``Squadron.home_id``) when its own runway is whole again.
"""
from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Any, Callable

from . import industry, support
from .air_war import RUNWAY_REPAIR_H
from .damage import crater_slots
from .flight_spawn import assign_number, callsign_of
from .model import (Flight, FlightState, ObjectiveType, Package, Pos, Side, SpawnState, Squadron, StartMode, Waypoint)

if TYPE_CHECKING:
    from .planner import Planner

log = logging.getLogger(__name__)

# Runway needed to take off loaded for a mission, metres (approximate, with some margin).
TAKEOFF_M: dict[str, float] = {
    "F-16C_50": 1000, "FA-18C_hornet": 1000, "F-15C": 900, "F-15ESE": 1300, "A-10C": 1200, "A-10C_2": 1200,
    "AV8BNA": 500, "M-2000C": 1000, "F-4E-45MC": 1400, "F-5E-3": 1200, "F-14A-135-GR": 1200, "F-14B": 1000, "JF-17": 1000,
    "MiG-29A": 800, "MiG-29S": 800, "MiG-23MLD": 1000, "MiG-21Bis": 1100, "Su-27": 900, "Su-24M": 1400,
    "Su-17M4": 1300, "Su-25": 1000, "Su-25T": 1000, "MiG-25PD": 1400, "MiG-31": 1300,
    "E-3A": 2400, "A-50": 2200, "KJ-2000": 2200, "KC-135": 2400, "KC135MPRS": 2400, "IL-78M": 2200,
    "KC130": 1300, "C-130": 1300, "E-2C": 900, "S-3B Tanker": 1000,
}
DEFAULT_TAKEOFF_M = 1200.0
FERRY_SHARE = 0.5            # an empty jet's take-off run, of a loaded one's
CRATER_KEEP_M = 25.0         # a take-off keeps this far from a crater
DEFAULT_RUNWAY_M = 2500.0    # a runway whose length DCS hasn't told yet
MIN_FUNCTION = 0.2           # nothing flies from an airbase worse off than this
FERRY_MIN_H = 4.0            # closed for less than this: it waits
MAX_SQUADRONS = 4            # at one airbase, with the one coming
ENEMY_CLEAR_M = 25 * 1852.0  # a refuge is this far from the enemy's ground
FERRY_LEAD_S = 900.0         # the first pair is off this long after the decision...
FERRY_SPACING_S = 300.0      # ...and the next ones this far apart
FERRY_ALT_M = 6000.0


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def clear_m(length: float, damage: float, key: str) -> float:
    """The longest stretch of a runway without a crater, metres."""
    if damage <= 0:
        return length
    at = [-0.5 * length] + sorted(a * length for a, _ in crater_slots(damage, key)) + [0.5 * length]
    n = len(at)
    return max(b - a - CRATER_KEEP_M * ((i > 0) + (i < n - 2)) for i, (a, b) in enumerate(zip(at, at[1:])))


class Basing:
    """Which squadrons can take off, and where the ones that can't go. Run by the planner."""

    def __init__(self, planner: "Planner") -> None:
        self.p = planner
        self.state = planner.state
        self.objs = planner.objs
        self.lengths: dict[str, dict[str, float]] = {}   # airbase objective -> runway name -> metres
        self.notify: Callable[[str], None] | None = None
        self.moved: Callable[[Squadron], None] | None = None   # it's based somewhere else now

    def learn(self, airbases: dict[str, dict[str, Any]]) -> None:
        """The runways' lengths, from DCS's airbases (``Engine.airbases``)."""
        for oid, o in self.objs.items():
            ab = airbases.get(o.dcs_airbase or "")
            rws = ab.get("runways") if ab else None
            if isinstance(rws, list):
                self.lengths[oid] = {str(r.get("name")): float(r["length"]) for r in rws
                                     if isinstance(r, dict) and r.get("length")}

    # ---------- can it take off ----------

    def clear(self, oid: str, hours: float = 0.0) -> float:
        """The longest usable stretch at an airbase, after ``hours`` more repairs."""
        o, os_ = self.objs[oid], self.state.objectives[oid]
        hours *= industry.power(self.state, self.objs, oid)   # repairs are slower without power
        best = 0.0
        for f in o.features:
            length = self.lengths.get(oid, {}).get(f.dcs_ref, DEFAULT_RUNWAY_M)
            dmg = max(0.0, os_.feature_damage.get(f.id, 0.0) - hours * RUNWAY_REPAIR_H)
            best = max(best, clear_m(length, dmg, f"{oid}/{f.id}"))
        return best

    def usable(self, sq: Squadron, hours: float = 0.0, share: float = 1.0) -> bool:
        """Can its aircraft take off from its base, ``hours`` from now?"""
        o, os_ = self.objs.get(sq.base_id), self.state.objectives.get(sq.base_id)
        if o is None or os_ is None or not o.features:
            return True
        if not os_.feature_damage:
            return True
        done = hours * RUNWAY_REPAIR_H * industry.power(self.state, self.objs, sq.base_id)
        dmg = [max(0.0, os_.feature_damage.get(f.id, 0.0) - done) for f in o.features]
        if min(dmg) < 1e-9:
            return True   # an undamaged runway is long enough: it's based there
        if share == 1.0 and 1 - sum(f.value * d for f, d in zip(o.features, dmg)) <= MIN_FUNCTION:
            return False
        return self.clear(sq.base_id, hours) >= share * TAKEOFF_M.get(sq.aircraft_type, DEFAULT_TAKEOFF_M)

    def can_fly(self, sq: Squadron, when: float | None = None) -> bool:
        """Can it fly a sortie taking off at ``when`` (campaign time; now if None)?"""
        if sq.moving_to:
            return False
        return self.usable(sq, max(0.0, (when if when is not None else self.state.clock) - self.state.clock) / 3600)

    def closed_h(self, sq: Squadron) -> float:
        """Hours until it can take off again."""
        return next((h for h in range(int(1 / RUNWAY_REPAIR_H / industry.UNPOWERED) + 2) if self.usable(sq, h)), 0)

    # ---------- where to go ----------

    def refuge(self, sq: Squadron) -> str | None:
        """The nearest airbase of its side it can operate from."""
        gw, here = self.p.gw, self.objs[sq.base_id].pos
        enemy = [self.objs[o].pos for o in gw.g.adj if gw.owner(o) not in (sq.side, Side.NEUTRAL)]
        need = TAKEOFF_M.get(sq.aircraft_type, DEFAULT_TAKEOFF_M)
        options = []
        for oid, os_ in self.state.objectives.items():
            o = self.objs.get(oid)
            if (o is None or oid == sq.base_id or o.type is not ObjectiveType.AIRBASE or os_.owner is not sq.side
                    or not any(f.id.startswith("rwy") for f in o.features) or os_.feature_damage
                    or self.clear(oid) < need
                    or any(_d(o.pos, e) < ENEMY_CLEAR_M for e in enemy)
                    or sum(1 for s in self.state.squadrons.values() if oid in (s.base_id, s.moving_to)
                           ) >= MAX_SQUADRONS):
                continue
            options.append((_d(o.pos, here), oid))
        return min(options)[1] if options else None

    # ---------- each step ----------

    def step(self) -> None:
        for sq in self.state.squadrons.values():
            if sq.base_id not in self.objs or sq.base_id not in self.state.objectives:
                continue
            if sq.moving_to:
                self._moving(sq)
                continue
            if sq.home_id:
                home = self.state.objectives.get(sq.home_id)
                if home is None or home.owner is not sq.side or sq.home_id == sq.base_id:
                    sq.home_id = ""   # lost, or it's back
                elif not home.feature_damage and self.usable(sq, share=FERRY_SHARE):
                    self._move(sq, sq.home_id, f"{sq.name} goes home to {self.name(sq.home_id)}: its runway is repaired")
                    continue
            if self.usable(sq):
                sq.grounded = False
                continue
            hours = self.closed_h(sq)
            to = self.refuge(sq) if hours >= FERRY_MIN_H and sq.alive() and self.usable(sq, share=FERRY_SHARE) else None
            if to is not None:
                sq.home_id = sq.home_id or sq.base_id
                self._move(sq, to, f"{sq.name} moves to {self.name(to)}: {self.name(sq.base_id)}'s runway is cratered")
            elif not sq.grounded:
                sq.grounded = True
                self._say(sq, f"{sq.name} can't take off: {self.name(sq.base_id)}'s runway is cratered "
                              f"(enough repaired for them in about {hours:.0f} h)")
        self._cancel()

    def _move(self, sq: Squadron, to: str, text: str) -> None:
        sq.moving_to, sq.grounded = to, False
        self._cancel()               # its planned sorties
        self._redirect(sq, to)       # those out now land there
        ready = sq.aircraft_ready - self.p.reserved()[sq.id]
        size = 1 if support.is_support(sq) else 2
        start = self.state.clock + FERRY_LEAD_S
        n = 0
        while ready > 0:
            k = min(size, ready)
            self._ferry(sq, to, k, start + n * FERRY_SPACING_S)
            ready -= k
            n += 1
        self._say(sq, text)

    def _ferry(self, sq: Squadron, to: str, k: int, takeoff: float) -> None:
        a, b = self.objs[sq.base_id].pos, self.objs[to].pos
        self.p.counter += 1
        side = sq.side.name.lower()
        fid, pid = f"{side}_ferry_{self.p.counter}", f"pkg_{side}_{self.p.counter}"
        self.state.packages[pid] = Package(pid, sq.side, to, takeoff, [fid])
        wps = [Waypoint(Pos((a.x + b.x) / 2, (a.y + b.y) / 2), FERRY_ALT_M),
               Waypoint(b, 0, action="LAND", params={"base": to})]
        f = Flight(fid, pid, sq.id, "", "FERRY", k, "", wps, takeoff_time=takeoff, start=StartMode.RAMP_HOT)
        f.number = assign_number(self.state, sq.side, fid)
        f.callsign = callsign_of(sq.side, f.number)
        self.state.flights[fid] = f

    def _moving(self, sq: Squadron) -> None:
        """Based there once its last flight is off the old runway."""
        to = self.state.objectives.get(sq.moving_to)
        if to is None or to.owner is not sq.side or sq.moving_to == sq.base_id:   # lost on the way
            sq.moving_to = ""
            for f in self._waiting(sq):
                if f.mission == "FERRY":
                    self.p.air._drop(f)
            self._redirect(sq, sq.base_id)
            return
        if any(f.squadron_id == sq.id and f.state in (FlightState.PLANNED, FlightState.TAXI)
               for f in self.state.flights.values()):
            return
        sq.base_id, sq.moving_to = sq.moving_to, ""
        if sq.base_id == sq.home_id:
            sq.home_id = ""
        log.info("AIR %s is based at %s", sq.name, self.name(sq.base_id))
        if self.moved is not None:
            self.moved(sq)

    def _waiting(self, sq: Squadron) -> list[Flight]:
        """Its flights not off yet that no player has a hand in."""
        return [f for f in self.state.flights.values() if f.squadron_id == sq.id and self._idle(f)]

    @staticmethod
    def _idle(f: Flight) -> bool:
        return (f.state is FlightState.PLANNED and f.spawn is SpawnState.AGGREGATED and not f.committed
                and not any(f.player_seats.values()))

    def _cancel(self) -> None:
        """Planned flights that can't take off, with the rest of their packages."""
        bad = set()
        for f in self.state.flights.values():
            sq = self.state.squadrons.get(f.squadron_id)
            if sq is not None and f.mission != "FERRY" and self._idle(f) and not self.can_fly(sq, f.takeoff_time):
                bad.add(f.package_id)
        mains = {p.id: self.state.flights[p.flight_ids[0]].mission for p in self.state.packages.values()
                 if p.id in bad and p.flight_ids and p.flight_ids[0] in self.state.flights}
        for f in [f for f in self.state.flights.values() if f.package_id in bad and self._idle(f)]:
            sq = self.state.squadrons[f.squadron_id]
            log.info("AIR %s %s cancelled: %s", f.callsign, f.mission,
                     "its runway is cratered" if not self.can_fly(sq, f.takeoff_time) else "its package can't go")
            if not support.is_support(sq):
                self.p.refund(sq.side, mains.get(f.package_id, f.mission), f.aircraft)   # to fly another way
            self.p.air._drop(f)

    def _redirect(self, sq: Squadron, to: str) -> None:
        for f in self.state.flights.values():
            if (f.squadron_id != sq.id or f.spawn is not SpawnState.AGGREGATED or f.committed
                    or f.state in (FlightState.LANDED, FlightState.LOST)):
                continue
            for w in f.waypoints[f.next_wp:]:
                if w.action == "LAND":
                    w.pos, w.params = self.objs[to].pos, {"base": to}

    def name(self, oid: str) -> str:
        return self.objs[oid].name

    def _say(self, sq: Squadron, text: str) -> None:
        log.info("AIR %s", text)
        if self.notify is not None and sq.side is Side.BLUE:   # the enemy's moves aren't the players' news
            self.notify(text)
