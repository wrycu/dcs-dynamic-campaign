"""The planner (ATO, backlog item 2, docs/planner.md): each side's flights, planned from the war.

- **Rolling plan.** Each side plans its flights an hour at a time, ``HORIZON_S`` ahead: on the first
  call, the next three hours; then each hour, the hour that has come into the horizon. Nothing
  is planned to take off sooner than ``LEAD_S`` from now, except at the start.
- **The opening (backlog item 59).** The war's start is planned already (its leaders have planned
  it for a long time): the first call plans from now, with no ``LEAD_S``, so nothing is airborne
  at the start but the first take-offs are within minutes. Support first: the AWACS and tankers
  take off at the start, and the side's *H-hour* (``h_hour``) is when the last of them is on
  station; no package reaches its target before it (CAPs aren't held: they go out ahead). The
  first hour flies ``OPENING_EXTRA_H`` more hours' sorties by posture (the opening strike). Then
  the usual rhythm.
- **Size.** Each squadron flies ``SORTIES_PER_DAY`` sorties per aircraft per day for its side's air
  posture, scaled by its base's runway and (for a side that fights by attrition) by how well its
  trade with the enemy is going (``AirWar.attrition_ok``).
- **Shares.** An offensive side divides those sorties between the kinds of work (``SHARES``: air defence,
  ground attack, strikes, recon). Each kind saves what it doesn't fly (up to ``CARRY``; what's over that
  goes to the best of the rest). Strikes save up for a big package, and are planned first when they've enough.
- **What.** Missions are scored and, in each kind, the best flown while it has sorties:
  - offensive (blue here): CAP over the front, CAS over battles and ahead of its own attacks,
    interdiction of enemy columns moving up and of formations massed at the front, strikes on
    enemy airbases, and DEAD against air defences near the front and those that stopped a
    package (``blocked``: the DEAD that opens the way first, backlog items 45 and 51);
  - defensive (red here): CAP over its main bases and its capital, CAS and a forward CAP for its
    own counterattacks, and attacks on exposed enemy formations on its ground (no escort near).
    Its intercepts are launched as they happen (campaign/air_war.py), from fighters kept back.
- **Packages.** A package is a target and a time on target: the main flight, SEAD (offensive side)
  if a SAM site covers its way in or its target, and an escort if enemy fighters can reach it.
  SEAD (anti-radiation missiles) only flies with a package, to keep the sites' heads down while
  it passes; a DEAD package (guided bombs) goes after one site to destroy it, with its own SEAD
  against that site, which doesn't count against its way in (backlog item 51). A strike package takes up
  to ``STRIKE_FLIGHTS`` strike flights with the one SEAD flight and escort, on its target and those near it.
- **Goals.** An offensive side's strikes work towards one thing for days (campaign/air_goals.py).
- **Routes (backlog items 45, 46):** round the enemy's SAM rings (campaign/routing.py). The IP,
  ``IP_M`` from the target, is on the side the way in is least exposed from; the package meets at
  a rendezvous (RV) ``RV_BACK_M`` back along that way, clear of the rings and over our ground
  (``RV_DEPTH_M`` behind the front, backlog item 55), and its flights fly the same way from there:
  RV, IP, the target, an egress point, back to the RV. Each flight's way between its base and the
  RV is its own, round the rings and through our side where that's not much longer; its squadron is the best for the job
  whose way there is clear (``ROUTE_MAX``) and whose whole sortie is within twice its combat radius
  (catalog.COMBAT_RADIUS_NM), the cheapest way first among equals: a closer, lesser one only when
  the best can't make it. No clear way for the main flight, no squadron in range, or a target area
  too dangerous even with SEAD (``MAX_RISK``): no package.
- **Each campaign its own (campaign/variety.py):** every task's score leans by up to ``LEAN``
  either way, by the campaign's seed and the target, the same all campaign: the kind of work keeps
  its place (CAS over battles before strikes on airbases), but which of the similar targets goes
  first (which SAM site, which airbase, which column) differs from one campaign to the next.
- **What it believes (backlog item 28, campaign/intel.py):** a target it has struck is "result
  unknown" until it's assessed: it isn't struck again (``Intel.held``, for ``BDA_BLIND_H``; then
  blind, on what was last known) and a RECON flight goes to look (``recon_tasks``, by squadrons
  with the RECON role), reporting when it's back. The enemy's air defence is what the side
  believes (``enemy_sites``): the threat rings it routes round and the DEAD it plans. A site
  believed destroyed that isn't still shoots (campaign/air_war.py goes by the truth).
"""
from __future__ import annotations

import logging
import math
import random
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from . import air_goals, airframes, combat, industry, replacements, routing, support, variety
from .basing import Basing
from .air_war import AIRBORNE, AirWar, seg_dist
from .bubble import strength
from .catalog import combat_radius_m, cruise_ms
from .flight_spawn import assign_number, callsign_of
from .ground_war import MANEUVER, GroundWar
from .model import (CampaignState, Flight, FlightState, GroundRole, GroundUnit, ObjectiveType, Package, Pos, Side, SpawnState,
                    Squadron, StartMode, Theater, Waypoint)
from .payloads import air_to_air_score, loadouts
from .push import HOLD_S

log = logging.getLogger(__name__)

NM = 1852.0
FT = 0.3048
SLOT_S = 3600
HORIZON_S = 3 * 3600
LEAD_S = 900                 # nothing is planned to take off sooner than this
SPACING_S = 900              # takeoffs in a slot are this far apart (then they wrap round)
IP_M = 30_000
EGRESS_M = 15_000
ALERT = 2                    # a defensive side keeps this many fighters per CAP squadron for intercepts
BORROW = 2                   # aircraft a package may take from the next hour's share
LEAN = 0.2                   # a task's score leans this share either way, per campaign (variety.lean)
DEAD_PER_SLOT = 2            # DEAD packages against the front's air defence per hour (and those in the way)
DEAD_RADIUS_M = 3_000        # a DEAD flight attacks the site's units this close to it
ESCORT_REACH_M = 250_000
RV_BACK_M = 40_000          # the rendezvous: this far back from the IP along the way in, clear of the rings
HOLD_APART_M = 1_000 * FT   # flights holding at the RV are this far apart in height
RV_DEPTH_M = 5 * NM         # ... and at least this far behind the front, on our side (item 55)
IP_DIRECTIONS = 8           # IPs tried round the target
ROUTE_MAX = 0.03            # a flight's way to the RV (or the package's to the IP) exposed more than this: not flown
RISK_WEIGHT = 8.0            # a task's score is divided by 1 + this x its SAM risk
MAX_RISK = 0.15              # tasks riskier than this (summed shot-down chances) aren't flown     # enemy fighters based this close to a target can reach it
SORTIES_PER_DAY = {"offensive": 2.5, "defensive": 2.0, "cautious": 1.2}
# The opening's first hour has this many more hours' sorties to fly (planned and saved up for).
OPENING_EXTRA_H = {"offensive": 2.0, "defensive": 1.0, "cautious": 0.0}
# How an offensive side divides its sorties between the kinds of work (docs/planner.md): each kind earns its
# share every hour, and what it doesn't fly it saves. Without shares the best scored tasks take everything, and
# strikes, whose targets can wait, came last every hour. A side not listed has one purse for it all.
KINDS = {"CAP": "air", "CAS": "ground", "BAI": "ground", "STRIKE": "strike", "DEAD": "strike", "RECON": "recon"}
SHARES = {"offensive": {"air": 0.46, "ground": 0.22, "strike": 0.25, "recon": 0.07}}
OPENING_SHARES = {"offensive": {"air": 0.35, "ground": 0.12, "strike": 0.48, "recon": 0.05}}
CARRY = {"strike": 8.0}      # the most a kind saves up, in aircraft (4 for the rest); what's over it any kind may fly
STRIKE_FROM = 4              # strikes go once this much is saved...
STRIKE_BORROW = 4            # ... and may take this much of the hours to come: a big package now and then, not a small one often
STRIKE_FLIGHTS = 3           # the most strike flights in one package, sharing its SEAD and escort
STRIKE_NEAR_M = 25_000.0     # their targets are this near its first one's
STRIKE_APART_S = 120.0       # and they're on target this far apart
ALT_M = {"CAP": 26_000 * FT, "ESCORT": 24_000 * FT, "CAS": 16_000 * FT, "BAI": 16_000 * FT,
         "STRIKE": 22_000 * FT, "SEAD": 20_000 * FT, "DEAD": 20_000 * FT, "RECON": 18_000 * FT}
ROLE = {"CAP": "CAP", "ESCORT": "CAP", "CAS": "CAS", "BAI": "CAS", "STRIKE": "STRIKE", "SEAD": "SEAD", "DEAD": "STRIKE",
        "RECON": "RECON"}
BRIDGE_SCORE = 3.0       # a bridge strike's worth, before the enemy formations that need it (item 15)
CONVOY_BAI_MIN_S = 4 * 3600   # a supply column is struck only if it's on the road this much longer (the plan's lead)
CONVOY_SCORE = 3.5       # BAI on a supply column on the road, plus 10 x its load (item 44)
DEPOT_SCORE = 3.5        # a depot strike's worth, before the formations it supplies (item 44)
DEPOT_MIN_STOCK = 0.35   # a depot believed to have less stock than this isn't worth a strike (item 44)
SITE_SCORE = 2.5         # an industrial site's strike, before what the enemy gets from it (item 15)
SITE_MIN = 0.4           # one believed to work less than this isn't worth another
RECON_SCORE = {"sam": 7.0, "airbase": 6.0, "formation": 5.0, "depot": 4.0, "bridge": 4.0, "site": 3.0}   # a struck target's recon (item 28), by its kind
ON_STATION_S = {"CAP": 3600}

# Loadout names (data/payloads.json) are scored by these words; the best name is used.
AA_WORDS = ("AIM-120", "AIM-7", "AIM-9", "R-27", "R-24", "R-73", "R-60", "R-3", "Fuel", "FUEL")
AG_WORDS = ("AGM-65", "Mk-82", "MK-82", "MK82", "Mk82", "GBU-12", "GBU-38", "CBU", "B-8", "FAB-250", "FAB-100",
            "S-8", "S-24", "BetAB", "Hard targets", "CLUSTERS")
STRIKE_WORDS = ("GBU-10", "GBU-31", "Mk-84", "MK-84", "FAB-500", "FAB-1500", "BetAB", "KAB", "BOMBS", "GBU-12")
RECON_WORDS = ("TGP", "ATFLIR", "LITENING", "Fuel", "FUEL")   # a pod to look with, the range to get home
SEAD_WORDS = ("AGM-88", "HARM", "Kh-58", "Kh58", "Kh-25MP", "Kh25MP", "Kh-31P", "Kh31P", "ALARM")
# DEAD (item 51): what each type typically carries against a SAM site, from data/payloads.json or
# data/custom_payloads.json; other types by DEAD_WORDS.
# - F-16C: 2 AGM-154A JSOW. JSOW-A's bomblets are made for soft, spread-out targets such as SAM
#   sites, from outside an SA-6's reach; USAF Vipers used JDAMs and WCMD cluster bombs the same way.
#   For players: AI Vipers get GBU-12s, AI Hornets GBU-38s and GBU-12s (flight_spawn.AI_LOADOUT).
# - F/A-18C: 4 AGM-154A: the Navy's DEAD weapon (its first combat use was by Hornets against
#   Iraqi air defence sites, 1998-99).
# - F-15E: 4 GBU-12 and 3 CBU-103 on its CFTs: lasers for the radars, wind-corrected cluster
#   bombs for the launchers (Desert Storm's GBU-12 and CBU-87 load, with the later WCMD tail).
# - A-10C: Mavericks for the radars and launchers, cluster bombs for the rest.
# - Su-24M: 2 Kh-29T, TV-guided, with R-60Ms. In DCS the AI's never fired its laser-guided Kh-29Ls, and its
#   KAB-500Ls missed; all 8 Kh-29Ts hit (tools/sam_test.py).
# - Su-17M4 (Su-22): 2 Kh-29T too; its laser-guided Kh-25MLs were only fired from 1-2 nm, its Kh-29Ls never.
DEAD_LOADOUT = {
    "F-16C_50": "AIM-120C*2, AIM-9X*2, AGM-154A*2, FUEL*2, ECM, TGP",
    "FA-18C_hornet": "AIM-9X*2, AIM-120C-5*1, AGM-154A*4, ATFLIR, FUEL",
    "F-15ESE": "AIM-120C x 2, AIM-9M x 2, GBU-12 x 4, CBU-103 x 3, TGP, NVP, Fuel Tank x 2",
    "A-10C_2": "AGM-65D*4, CBU-97*2, CBU-87*2, TGP, ECM, AIM-9*2",
    "Su-24M": "Kh-29T*2,R-60M*2",
    "Su-17M4": "Kh-29T*2,R-60M*2,Fuel*2",
}
# DEAD for other types: guided bombs, stand-off and guided missiles, and a pod to aim them.
DEAD_WORDS = ("GBU-38", "GBU-31", "GBU-12", "GBU-54", "AGM-154", "CBU-97", "CBU-105", "AGM-65", "Kh-29", "Kh-25ML",
              "KAB-500", "TGP", "ATFLIR")


# Strikes: a Su-24's FAB-500s fell nearer than its BetAB-500s (Run 84), and do for any target.
STRIKE_LOADOUT = {"Su-24M": "FAB-500*4,R-60M*2"}


def pick_loadout(aircraft_type: str, mission: str) -> str:
    frame = airframes.BY_TYPE.get(aircraft_type)
    chosen = frame.loadouts.get("CAP" if mission in ("ESCORT", "INTERCEPT") else "CAS" if mission == "BAI" else mission) if frame else None
    if chosen in loadouts(aircraft_type):
        return chosen
    if mission == "STRIKE" and STRIKE_LOADOUT.get(aircraft_type) in loadouts(aircraft_type):
        return STRIKE_LOADOUT[aircraft_type]
    if mission == "DEAD" and DEAD_LOADOUT.get(aircraft_type) in loadouts(aircraft_type):
        return DEAD_LOADOUT[aircraft_type]
    words = {"CAP": AA_WORDS, "ESCORT": AA_WORDS, "INTERCEPT": AA_WORDS, "CAS": AG_WORDS, "BAI": AG_WORDS,
             "STRIKE": STRIKE_WORDS, "SEAD": SEAD_WORDS, "DEAD": DEAD_WORDS, "RECON": RECON_WORDS}.get(mission, AG_WORDS)
    if mission in ("CAP", "ESCORT", "INTERCEPT"):   # by what's on the pylons, not the name
        return max(loadouts(aircraft_type), key=lambda n: air_to_air_score(aircraft_type, n), default="")
    best, best_score = "", -math.inf
    for name in loadouts(aircraft_type):
        score = sum(1 for w in words if w in name)
        if mission == "DEAD":   # not the SEAD jets' missiles
            score -= 2 * sum(1 for w in SEAD_WORDS if w in name)
        if score > best_score:
            best, best_score = name, score
    return best


@dataclass
class Task:
    """A mission worth flying, before it has aircraft."""
    score: float
    mission: str          # CAP, CAS, BAI, STRIKE, DEAD, RECON
    target: Pos
    target_id: str
    n: int = 2
    sead: bool = False    # may need SEAD (offensive side)
    escort: bool = False
    params: dict = field(default_factory=dict)
    near: list["Task"] = field(default_factory=list)   # the other strikes its package may take on as well
    lead_s: float = 0.0   # want the time on target at least this long after takeoff slot start


@dataclass
class Ingress:
    """A package's way in and out (Planner.ingress)."""
    ip: Pos
    field: routing.Field                 # the way to the IP from anywhere
    way: list[Pos]                       # from the best base to the IP
    rv: Pos = Pos(0, 0)                  # the rendezvous
    shared: list[Pos] = field(default_factory=list)   # RV ... IP: flown together
    rv_field: routing.Field | None = None   # the way to the RV from anywhere (each flight's)
    egress: Pos = Pos(0, 0)
    out: list[Pos] = field(default_factory=list)      # egress ... RV


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _enemy(side: Side) -> Side:
    return Side.RED if side is Side.BLUE else Side.BLUE


def _mean(ps: list[Pos]) -> Pos:
    return Pos(sum(p.x for p in ps) / len(ps), sum(p.y for p in ps) / len(ps))


class Planner:
    """A ``server.System``: plans both sides' flights into the campaign state."""
    name = "planner"

    def __init__(self, state: CampaignState, theater: Theater, postures: dict[Side, str], gw: GroundWar, air: AirWar,
                 *, seed: int = 1) -> None:
        self.state = state
        self.objs = theater.objectives
        self.postures = postures
        self.gw = gw
        self.air = air
        self.seed = seed
        self.planned_until: dict[Side, float] = {}
        # What each kind of work (SHARES; "all": a side without) has saved, in aircraft.
        self.carry: dict[Side, dict[str, float]] = defaultdict(dict)
        self.h_hour: dict[Side, float] = {}       # the opening's: no package on target before it
        self.counter = 0
        self.support = support.Support(self)
        self.goals = air_goals.AirGoals(self)     # what its strikes work towards
        self.basing = Basing(self)                # cratered runways: who can fly, who moves
        air.can_fly = self.basing.can_fly
        # Per side: enemy SAM sites that stopped a package (too dangerous, no way in), and the
        # score of what they stopped: their DEAD comes first (offensive_tasks).
        self.blocked: dict[Side, dict[str, float]] = defaultdict(dict)
        self._ground: dict[Side, tuple[tuple, routing.Ground]] = {}

    # ---------- System ----------

    def export(self) -> dict[str, Any]:
        return {"planned_until": {s.name: t for s, t in self.planned_until.items()},
                "carry": {s.name: dict(c) for s, c in self.carry.items()}, "counter": self.counter,
                "goals": self.goals.export(),
                "h_hour": {s.name: t for s, t in self.h_hour.items()}}

    def restore(self, data: dict[str, Any]) -> None:
        self.planned_until = {Side[k]: float(v) for k, v in (data.get("planned_until") or {}).items()}
        self.carry = defaultdict(dict)
        for k, v in (data.get("carry") or {}).items():
            side = Side[k]
            if not isinstance(v, dict):   # a save from before the shares: one number for it all
                v = {kind: float(v) * share for kind, share in self.shares(side).items()}
            self.carry[side] = {str(kind): float(c) for kind, c in v.items()}
        self.goals.restore(data.get("goals"))
        self.counter = int(data.get("counter", 0))
        self.h_hour = {Side[k]: float(v) for k, v in (data.get("h_hour") or {}).items()}

    def on_hello(self, hello, new_run: bool) -> None:
        pass

    def on_event(self, data: dict[str, Any]) -> None:
        pass

    async def tick(self) -> None:
        pass

    def advance(self, t0: float, t1: float) -> None:
        for sq in self.state.squadrons.values():   # turned round or repaired: ready to plan again
            sq.turned(t1)
        self.basing.step()
        replacements.deliver(self.state, t0, t1, self.runway)   # new aircraft
        for side in self.postures:
            until = self.planned_until.get(side)
            opening = until is None            # the war's start: planned already, no LEAD_S
            if opening:
                until = self.planned_until[side] = t1
            while until < t1 + HORIZON_S:
                self.plan_slot(side, until, until + SLOT_S, opening=opening)
                opening = False
                until = self.planned_until[side] = until + SLOT_S

    # ---------- aircraft ----------

    def base_pos(self, sq: Squadron) -> Pos:
        return self.objs[sq.base_id].pos

    def runway(self, sq: Squadron) -> float:
        os_ = self.state.objectives.get(sq.base_id)
        return os_.function(self.objs[sq.base_id]) if os_ and sq.base_id in self.objs else 1.0

    def supplies(self, sq: Squadron) -> float:
        """Its base's fuel and ammunition (the works' stores: campaign/base_works.py)."""
        os_ = self.state.objectives.get(sq.base_id)
        return os_.supplies() if os_ is not None else 1.0

    def reserved(self) -> dict[str, int]:
        out: dict[str, int] = defaultdict(int)
        for f in self.state.flights.values():
            if f.state is FlightState.PLANNED and not f.mid_air:
                out[f.squadron_id] += f.aircraft
        return out

    def size(self, sq: Squadron) -> int:
        out = sum(f.aircraft for f in self.state.flights.values() if f.squadron_id == sq.id
                  and (f.mid_air or f.state not in (FlightState.PLANNED, FlightState.LANDED, FlightState.LOST)))
        return sq.aircraft_ready + len(sq.aircraft_turning) + out

    def available(self, sq: Squadron, reserved: dict[str, int]) -> int:
        keep = ALERT if self.postures.get(sq.side) == "defensive" and "CAP" in sq.roles else 0
        return max(0, sq.aircraft_ready - reserved[sq.id] - keep)

    def shares(self, side: Side, opening: bool = False) -> dict[str, float]:
        return (OPENING_SHARES if opening else SHARES).get(self.postures.get(side, ""), {"all": 1.0})

    def kind(self, side: Side, mission: str) -> str:
        """The kind of work whose sorties a package of this main mission flies."""
        kind = KINDS.get(mission, "air")
        return kind if kind in self.shares(side) else "all"

    def refund(self, side: Side, mission: str, n: int) -> None:
        """``n`` aircraft of a package (its main ``mission``) didn't go: theirs to fly another way."""
        purse, kind = self.carry[side], self.kind(side, mission)
        purse[kind] = purse.get(kind, 0.0) + n

    def squadron_for(self, side: Side, mission: str, target: Pos, n: int, reserved: dict[str, int],
                     ing: "Ingress | None" = None, when: float | None = None,
                     only: Squadron | None = None) -> Squadron | None:
        """The best squadron for the mission with ``n`` aircraft free that can fly the whole sortie
        on its fuel (``sortie_m`` within twice its type's combat radius). With ``ing`` (the
        package's way in), only one whose own way to the RV is clear enough (``ROUTE_MAX``): the
        best fit first, then the cheapest way to the RV; so the best aircraft for the job goes
        when it can join the package, and a closer one when it can't. Without, the nearest.
        With ``when`` (its takeoff), a tanker of its kind on its way out (campaign/support.py)
        gives it ``support.TANKER_FACTOR`` times the range. ``only``: that squadron or none."""
        role = ROLE[mission]

        def fit(sq: Squadron) -> float:
            t = combat.atype(sq.aircraft_type)
            if mission == "RECON":   # in and out fast
                return cruise_ms(sq.aircraft_type) / 100
            return {"CAP": t.a2a, "ESCORT": t.a2a, "SEAD": t.sead, "DEAD": t.dead}.get(mission, t.cas_kills)

        options = [sq for sq in self.state.squadrons.values() if sq.side is side and role in sq.roles
                   and only in (None, sq) and self.available(sq, reserved) >= n and self.basing.can_fly(sq, when)
                   and (mission != "SEAD" or combat.atype(sq.aircraft_type).sead > 0)
                   and (mission != "DEAD" or combat.atype(sq.aircraft_type).dead > 0)]
        if ing is not None:
            th = ing.rv_field.threats
            options = [sq for sq in options if th.exposure(ing.rv_field.path(self.base_pos(sq))) <= ROUTE_MAX]
        reach = [sq for sq in options if self.sortie_m(sq, target, ing) <= 2 * combat_radius_m(sq.aircraft_type)
                 * self.support.range_factor(sq, self.way_out(sq, target, ing), when)]
        if not reach:
            return None
        if ing is not None:
            best = max(reach, key=lambda sq: (round(fit(sq), 1), -ing.rv_field.route_cost(self.base_pos(sq)), sq.id))
        else:
            best = max(reach, key=lambda sq: (round(fit(sq), 1), -_d(self.base_pos(sq), target), sq.id))
        short = [sq for sq in options if sq not in reach and round(fit(sq), 1) > round(fit(best), 1)]
        if short:
            log.debug("PLAN %s %s: %s out of range (%.0f nm sortie), %s goes", side.name.lower(), mission,
                      short[0].id, self.sortie_m(short[0], target, ing) / 1852, best.id)
        return best

    def sortie_m(self, sq: Squadron, target: Pos, ing: "Ingress | None" = None) -> float:
        """How far a flight from ``sq`` flies: out to the RV its own way, the package's way in, the
        target, the egress and back to the RV, then home the way it came (``_flight``'s route);
        without a package's way in, straight there and back."""
        base = self.base_pos(sq)
        if ing is None:
            return 2 * _d(base, target)
        to_rv = routing.length(ing.rv_field.path(base))
        return (2 * to_rv + routing.length(ing.shared) + _d(ing.ip, target) + _d(target, ing.egress)
                + routing.length(ing.out))

    def way_out(self, sq: Squadron, target: Pos, ing: "Ingress | None" = None) -> list[Pos]:
        """A flight's way from its base towards the target: to the RV, or straight there."""
        base = self.base_pos(sq)
        return ing.rv_field.path(base) if ing is not None else [base, target]

    def threats(self, side: Side) -> routing.Threats:
        """The enemy's SAM sites the side believes can fire, as rings (campaign/routing.py)."""
        return routing.Threats(routing.Ring(u.pos, combat.SAM_TYPES[cls].range_m, combat.SAM_TYPES[cls].pk, u.id)
                               for u, cls in self.enemy_sites(side))

    @property
    def intel(self):
        """What each side believes of what it struck (campaign/intel.py); None: the truth."""
        return getattr(self.air, "intel", None)

    def enemy_sites(self, side: Side) -> list[tuple[GroundUnit, str]]:
        """The enemy's SAM sites ``side`` believes can fire, with their class: what it last knew of
        those it struck, the truth for the rest."""
        intel = self.intel
        if intel is None:
            return self.air.sam_sites(_enemy(side))
        out = []
        for u in self.state.ground_units.values():
            if u.side is not _enemy(side) or u.role is not GroundRole.SAM:
                continue
            seen = intel.believed(side, u.id)
            if seen is None:
                cls = combat.sam_class(u.composition) if strength(u) > 0 else None
            else:
                cls = seen.get("cls") if seen.get("can_fire") else None
            if cls in combat.SAM_TYPES:
                out.append((u, cls))
        return out

    def held(self, side: Side, target_id: str) -> bool:
        """Struck, the result unknown: not again yet (``Intel.held``), but for a goal's depot (``AirGoals.presses``)."""
        return self.intel is not None and not self.goals.presses(side, target_id) and self.intel.held(side, target_id)

    def recon_tasks(self, side: Side) -> list[Task]:
        """A look at each struck target whose result is unknown (item 28), if the side has
        squadrons for it, and none is on its way or back with the film."""
        intel = self.intel
        if intel is None or not any(sq.side is side and "RECON" in sq.roles for sq in self.state.squadrons.values()):
            return []
        going = {self.state.packages[f.package_id].target_id for f in self.state.flights.values()
                 if f.mission == "RECON" and f.state not in (FlightState.LANDED, FlightState.LOST)
                 and f.package_id in self.state.packages}
        tasks = []
        for b in intel.unknown(side):
            if b.target_id in going or intel.recon_out(side, b.target_id):
                continue
            pos = self.objs[b.target_id].pos if b.target_id in self.objs else \
                self.state.ground_units[b.target_id].pos if b.target_id in self.state.ground_units else None
            if pos is None:
                continue
            tasks.append(Task(RECON_SCORE.get(b.kind, 5.0), "RECON", pos, b.target_id, sead=True,
                              escort=bool(self.enemy_fighters(side)), params={"target_id": b.target_id}))
        return tasks

    def ground(self, side: Side) -> routing.Ground:
        """Whose ground is where, for ``side`` (campaign/routing.py ``Ground``): worked out again only
        when an objective changes hands."""
        key = tuple(sorted((oid, o.owner.name) for oid, o in self.state.objectives.items()))
        got = self._ground.get(side)
        if got is None or got[0] != key:
            held = defaultdict(list)
            for oid, o in self.state.objectives.items():
                if oid in self.objs:
                    held[o.owner].append(self.objs[oid].pos)
            got = self._ground[side] = (key, routing.Ground(held[side], held[_enemy(side)]))
        return got[1]

    # ---------- the plan ----------

    def plan_slot(self, side: Side, s0: float, s1: float, *, opening: bool = False) -> None:
        posture = self.postures[side]
        rate = SORTIES_PER_DAY.get(posture, 2.0)
        reserved = self.reserved()
        manned = self.support.plan(side, s0, s1, reserved)   # support first, outside the budget
        if manned:
            log.info("PLAN %s T+%dh support: %s", side.name.lower(), int(s0 // 3600), ", ".join(manned))
        if opening:
            h = self.support.all_on_station(side)
            if h is not None:
                self.h_hour[side] = h
                log.info("PLAN %s opening: H-hour T+%d:%02d, when its support is on station", side.name.lower(),
                         int(h - s0) // 3600, int(h - s0) % 3600 // 60)
        squadrons = [sq for sq in self.state.squadrons.values() if sq.side is side and not support.is_support(sq)]
        if not squadrons:
            return
        factor = 1.0 if posture == "offensive" else self.air.attrition_ok(side)
        hourly = factor * sum(self.size(sq) * rate / 24 * self.runway(sq) * self.supplies(sq) for sq in squadrons
                              if self.basing.can_fly(sq, s0))
        shares = self.shares(side, opening)
        earned = hourly * (1 + (OPENING_EXTRA_H.get(posture, 0.0) if opening else 0.0))
        purse = self.carry[side]
        for kind, share in shares.items():
            purse[kind] = purse.get(kind, 0.0) + earned * share
        tasks = self.offensive_tasks(side) if posture == "offensive" else self.defensive_tasks(side)
        tasks += self.recon_tasks(side)
        tasks += self.support.cover_tasks(side, s0)
        tasks += self.support.escort_tasks(side, s0, s1)
        sites = self.enemy_sites(side)
        if "strike" in shares:
            goal = self.goals.step(side, tasks, lambda t: self.risk(side, t, sites))
            for t in tasks:   # before its risk: what's in the goal's way is worth as much (``block``)
                if goal is not None and t.mission in ("STRIKE", "RECON") and t.target_id in goal.targets:
                    t.score += air_goals.GOAL_SCORE
        for t in tasks:
            r = self.risk(side, t, sites)
            if r > MAX_RISK and t.mission != "DEAD":
                self.block(side, t, sites)
            t.score = -1 if r > MAX_RISK else t.score / (1 + RISK_WEIGHT * r) * self.lean(side, t)
        tasks = sorted((t for t in tasks if t.score > 0), key=lambda t: (-t.score, t.mission, t.target_id))
        if "strike" in shares:
            self._pair(side, tasks)
            # The support's cover, then the strikes that have saved up enough: their SEAD and escort come from
            # the squadrons that fly everything else, so the hour's other work goes round them.
            tasks.sort(key=lambda t: 0 if t.score >= support.COVER_SCORE / 2 and t.target_id == "support_cover"
                       else 1 if KINDS.get(t.mission) == "strike" else 2)
        flown: list[str] = []
        skipped: list[str] = []
        waiting: list[Task] = []
        struck: set[str] = set()     # a shared package took them on
        k = 0

        def fly(task: Task, budget: float, borrow: float) -> int:
            nonlocal k
            n0 = set(self.state.flights)
            used = self._package(side, task, s0 + (k * SPACING_S) % SLOT_S, reserved, budget, borrow)
            if used:
                k += 1
                flown.append(f"{'ESCORT' if 'escort_of' in task.params else task.mission} {self._name(task)}")
                if task.mission == "STRIKE":
                    for f in [self.state.flights[i] for i in self.state.flights.keys() - n0]:
                        if f.mission == "STRIKE":
                            struck.add(self.state.target_id(f))
                            self.goals.struck(side, self.state.target_id(f))
            return used

        for task in tasks:
            if task.mission == "STRIKE" and task.target_id in struck:
                continue
            kind = self.kind(side, task.mission)
            strike = kind == "strike"
            if purse[kind] < (STRIKE_FROM if strike else 2):
                waiting.append(task)
                continue
            used = fly(task, purse[kind], STRIKE_BORROW if strike else BORROW)
            purse[kind] -= used
            if not used and "escort_of" in task.params:
                skipped.append(self._name(task))
        # What a kind has saved beyond its limit goes to the best of what's left, whatever kind it is.
        spare = 0.0
        for kind in shares:
            over = max(0.0, purse[kind] - CARRY.get(kind, 4.0))
            purse[kind] -= over
            spare += over
        if len(shares) == 1:
            spare = 0.0
        for task in sorted(waiting, key=lambda t: (-t.score, t.mission, t.target_id)):
            used = fly(task, spare, 0) if spare >= 2 and task.target_id not in struck else 0
            spare -= used
            if not used and "escort_of" in task.params:
                skipped.append(self._name(task))
        for kind in shares:
            purse[kind] = max(-float(STRIKE_BORROW if kind == "strike" else BORROW), purse[kind])
        if spare > 0 and "strike" in shares:     # nothing else could fly it now: it's not lost
            purse["ground"] = min(purse["ground"] + spare, 2 * CARRY.get("ground", 4.0))
        if flown:
            log.info("PLAN %s T+%dh: %s", side.name.lower(), int(s0 // 3600), ", ".join(flown))
        if skipped:
            log.info("PLAN %s T+%dh: %s skipped (the fighters went to higher tasks, or none could go)",
                     side.name.lower(), int(s0 // 3600), ", ".join(skipped))

    def _pair(self, side: Side, tasks: list[Task]) -> None:
        """What else each strike's package may take on: the strikes near its target, best first, that no SAM site
        covers but those over its own (its SEAD is for one place)."""
        strikes = [t for t in tasks if t.mission == "STRIKE"]
        th = self.threats(side)
        rings = {t.target_id: {r.id for r in th.covering([t.target])} for t in strikes}
        for t in strikes:
            t.near = [x for x in strikes if x is not t and _d(x.target, t.target) <= STRIKE_NEAR_M
                      and rings[x.target_id] <= rings[t.target_id]]

    def lean(self, side: Side, task: Task) -> float:
        """This campaign's preference for a task's target (the same all campaign), as a factor."""
        return 1 + variety.lean(self.state.seed, f"plan:{side.name}:{task.mission}:{task.target_id}", LEAN)

    def _name(self, task: Task) -> str:
        if "escort_of" in task.params:
            aw = self.state.flights.get(task.params["escort_of"])
            return f"{aw.callsign if aw else task.params['escort_of']}'s escort"
        o = self.objs.get(task.target_id)
        if o is not None:
            return o.name
        u = self.state.ground_units.get(task.target_id)
        return u.name if u else task.target_id

    # ---------- what's worth doing ----------

    def enemy_fighters(self, side: Side) -> list[Squadron]:
        return [sq for sq in self.state.squadrons.values() if sq.side is _enemy(side) and "CAP" in sq.roles
                and self.size(sq) > 0]

    def front_line(self) -> Pos | None:
        pts = [self.objs[o].pos for a, b in self.gw.front_links() for o in (a, b)]
        return _mean(pts) if pts else None

    def battle_targets(self, side: Side, at: str) -> list[GroundUnit]:
        """The enemy formations fighting a battle at ``at``, from ``side``'s point of view."""
        b = self.state.battles[at]
        enemy = _enemy(side)
        if b.attacker is enemy:
            return [u for u in self.gw.units(enemy) if u.battle == at and u.role is not GroundRole.ARTILLERY]
        return [u for u in self.gw.at(at, enemy) if u.role in MANEUVER or u.role is GroundRole.GARRISON]

    def offensive_tasks(self, side: Side) -> list[Task]:
        enemy = _enemy(side)
        tasks: list[Task] = []
        front = self.front_line()
        if front is not None and self.enemy_fighters(side):
            tasks.append(Task(9, "CAP", self.clear_of_sams(side, front), "front",
                              params={"duration_s": ON_STATION_S["CAP"]}))
        for at in sorted(self.state.battles):
            us = self.battle_targets(side, at)
            if us:
                power = sum(self.gw.fighter(u).power() for u in us)
                tasks.append(Task(10 + min(5, power / 100), "CAS", _mean([u.pos for u in us]), at, sead=True))
        # Ahead of its own attacks: the objective they're driving to.
        for oid in sorted({u.route[-1] for u in self.gw.maneuver(side) if u.route and u.order.name == "ATTACK"
                           and self.gw.owner(u.route[-1]) is enemy} - set(self.state.battles)):
            if self.gw.at(oid, enemy):
                tasks.append(Task(7, "CAS", self.objs[oid].pos, oid, sead=True))
        # Interdiction: enemy columns moving up, then formations massed at the front.
        front_objs = set(self.gw.front(enemy))   # ours, next to theirs
        for u in self.gw.maneuver(enemy):
            if self.held(side, u.id):
                continue
            if u.route and (u.route[-1] in self.gw.front(side) or u.route[-1] in front_objs or u.route[-1] in
                            self.state.battles):
                tasks.append(Task(6 + min(4, self.gw.fighter(u).power() / 100), "BAI", u.pos, u.id, sead=True,
                                  params={"moving": True}))
            elif not u.route and u.location_id in self.gw.front(side) and u.battle is None:
                tasks.append(Task(5.5 + min(3, self.gw.fighter(u).power() / 100), "BAI", u.pos, u.id, sead=True))
        tasks += self.convoy_tasks(side)
        # Their airbases with aircraft: worth more the more aircraft there are.
        by_base: dict[str, int] = defaultdict(int)
        for sq in self.state.squadrons.values():
            if sq.side is enemy and sq.aircraft_ready > 0 and self.runway(sq) > 0.4:
                by_base[sq.base_id] += sq.aircraft_ready
        if self.intel is not None:   # what it saw of the bases it struck (item 28)
            for b in {sq.base_id for sq in self.state.squadrons.values() if sq.side is enemy}:
                seen = self.intel.believed(side, b)
                if seen is not None:
                    n = int(seen.get("aircraft", 0)) if float(seen.get("runway", 1.0)) > 0.4 else 0
                    if n > 0:
                        by_base[b] = n
                    else:
                        by_base.pop(b, None)
        for b, n in by_base.items():
            if self.held(side, b):
                continue
            tasks.append(Task(3 + min(3, n / 4), "STRIKE", self.objs[b].pos, b, n=2, sead=True,
                              escort=bool(self.enemy_fighters(side))))
        tasks += self.depot_tasks(side)
        tasks += self.bridge_tasks(side)
        tasks += self.site_tasks(side)
        # DEAD: the air defences that stopped a package (worth what they stopped, and first), then
        # those covering the front: the most dangerous few.
        live = {u.id: (u, cls) for u, cls in self.enemy_sites(side)}
        blocked = self.blocked[side]
        for sid in [k for k in blocked if k not in live]:
            del blocked[sid]   # destroyed or out of action meanwhile
        escort = bool(self.enemy_fighters(side))
        dead = [(blocked[sid] + 1, u) for sid, (u, cls) in live.items() if sid in blocked]
        if front is not None:
            dead += [(4 + combat.SAM_TYPES[cls].pk * 20, u) for u, cls in live.values()
                     if u.id not in blocked and _d(u.pos, front) <= combat.SAM_TYPES[cls].range_m + 20_000]
        dead = [(score * self.lean(side, Task(score, "DEAD", u.pos, u.id)), u) for score, u in dead
                if not self.held(side, u.id)]
        for score, u in sorted(dead, key=lambda p: (-p[0], p[1].id))[:DEAD_PER_SLOT]:
            tasks.append(Task(score, "DEAD", u.pos, u.id, sead=True, escort=escort,
                              params={"site": u.id, "radius_m": DEAD_RADIUS_M}))
        return self._dedupe(tasks, side)

    def convoy_tasks(self, side: Side, near_only: bool = False) -> list[Task]:
        """BAI on the enemy's supply columns on the road (item 44), worth what they carry, if they'll
        still be on it by the time on target (``near_only``: only those over the side's own ground).
        Most are on the road an hour or two: targets of opportunity, not of plans."""
        tasks = []
        for c in self.state.ground_units.values():
            if c.side is side or c.role is not GroundRole.SUPPLY or not c.route or strength(c) <= 0 \
                    or self.held(side, c.id) or (near_only and self.air.owner_near(c.pos) is not side) \
                    or self.gw.eta(c) < CONVOY_BAI_MIN_S:   # it'd be there before the strike
                continue
            tasks.append(Task(CONVOY_SCORE + 10 * c.load, "BAI", c.pos, c.id, sead=not near_only,
                              params={"moving": True}))
        return tasks

    def bridge_tasks(self, side: Side, defending: bool = False) -> list[Task]:
        """STRIKEs on the bridges the enemy needs (item 15): on the roads its formations are
        marching, and on its supply roads to formations supplied by road. Each worth the
        formations that need it, while the side believes it's standing. ``defending``: only those
        on its marching formations' roads, over the side's own ground (to slow an attack)."""
        enemy = _enemy(side)
        need: dict[str, float] = defaultdict(float)

        def over(path: list[str], power: float) -> None:
            for a, b in zip(path, path[1:]):
                ln = self.gw.g.links.get((a, b)) or self.gw.g.links.get((b, a))
                for br in (ln.via if ln else ()):
                    need[br] += power
        sources = self.gw.sources(enemy)
        for u in self.gw.units(enemy):
            if u.role not in MANEUVER:
                continue
            power = self.gw.fighter(u).power()
            if u.route and u.leg_from:
                over([u.leg_from] + u.route, power)
            elif u.location_id and not defending:
                src, _ = self.gw.supplier(u.location_id, sources)
                if self.gw.by_road(u, src):
                    over(self.gw.path(src, u.location_id, enemy) or [], power / 2)
        tasks = []
        for oid in sorted(need):
            if oid not in self.state.objectives or oid not in self.objs or self.held(side, oid) \
                    or (defending and self.air.owner_near(self.objs[oid].pos) is not side):
                continue
            seen = self.intel.believed(side, oid) if self.intel is not None else None
            down = bool(seen.get("down")) if seen is not None else oid in self.gw.g.cut
            if down:
                continue
            tasks.append(Task(BRIDGE_SCORE + min(3.0, need[oid] / 150), "STRIKE", self.objs[oid].pos, oid, n=2,
                              sead=True, escort=bool(self.enemy_fighters(side))))
        return tasks

    def supply_bridges(self, side: Side, depot: str) -> list[str]:
        """The bridges on the enemy's supply roads from a depot to the formations it supplies, the most needed first."""
        enemy = _enemy(side)
        sources = self.gw.sources(enemy)
        need: dict[str, float] = defaultdict(float)
        for u in self.gw.maneuver(enemy):
            if not u.location_id or u.route or self.gw.supplier(u.location_id, sources)[0] != depot or not self.gw.by_road(u, depot):
                continue
            path = self.gw.path(depot, u.location_id, enemy) or []
            for a, b in zip(path, path[1:]):
                ln = self.gw.g.links.get((a, b)) or self.gw.g.links.get((b, a))
                for br in (ln.via if ln else ()):
                    need[br] += self.gw.fighter(u).power()
        return sorted(need, key=lambda b: (-need[b], b))

    def site_tasks(self, side: Side) -> list[Task]:
        """STRIKEs on the enemy's industry (item 15, campaign/industry.py): each worth what the enemy gets
        from it, as much of it as the side believes still works."""
        tasks = []
        for oid, worth in sorted(industry.worth(self.state, self.objs, _enemy(side)).items()):
            seen = self.intel.believed(side, oid) if self.intel is not None else None
            works = 1 - float(seen.get("damage", 0.0)) if seen is not None \
                else self.state.objectives[oid].function(self.objs[oid])
            if works < SITE_MIN or self.held(side, oid):
                continue
            tasks.append(Task((SITE_SCORE + min(2.0, 10 * worth)) * works, "STRIKE", self.objs[oid].pos, oid, n=2,
                              sead=True, escort=bool(self.enemy_fighters(side))))
        return tasks

    def depot_tasks(self, side: Side) -> list[Task]:
        """STRIKEs on the enemy's supply depots (item 44): each worth the formations it supplies
        (those it's the best source for), while the side believes it has stock left."""
        enemy = _enemy(side)
        sources = self.gw.sources(enemy)
        fed: dict[str, float] = defaultdict(float)
        for u in self.gw.maneuver(enemy):
            if u.location_id and not u.route:
                src, _ = self.gw.supplier(u.location_id, sources)
                if src is not None and self.objs[src].type is ObjectiveType.DEPOT:
                    fed[src] += self.gw.fighter(u).power()
        for oid, os_ in self.state.objectives.items():   # hurt, its formations go to the next one: a goal's is kept down
            if os_.owner is enemy and self.goals.presses(side, oid):
                fed[oid] += 0.0
        tasks = []
        for oid in sorted(fed):
            seen = self.intel.believed(side, oid) if self.intel is not None else None
            stock = float(seen.get("stock", 1.0)) if seen is not None else self.gw.stock(oid)
            if stock < DEPOT_MIN_STOCK or self.held(side, oid):
                continue
            tasks.append(Task((DEPOT_SCORE + min(2.0, fed[oid] / 150)) * stock, "STRIKE", self.objs[oid].pos, oid, n=2,
                              sead=True, escort=bool(self.enemy_fighters(side))))
        return tasks

    def block(self, side: Side, task: Task, sites: list, ring: "routing.Ring | None" = None) -> None:
        """A package wasn't flown because of the enemy's air defence: the site to DEAD first
        (``ring``'s, or the most dangerous covering the target), remembered with the task's score."""
        if ring is not None:
            sid = ring.id
        else:
            cover = [(u, cls) for u, cls in sites if _d(u.pos, task.target) <= combat.SAM_TYPES[cls].range_m]
            if not cover:
                return
            sid = max(cover, key=lambda p: (combat.SAM_TYPES[p[1]].pk, p[0].id))[0].id
        if task.score > self.blocked[side].get(sid, -math.inf):
            self.blocked[side][sid] = task.score
            log.info("PLAN %s %s %s stopped by %s: its DEAD first", side.name.lower(), task.mission, self._name(task),
                     self.state.ground_units[sid].name if sid in self.state.ground_units else sid)

    def defensive_tasks(self, side: Side) -> list[Task]:
        enemy = _enemy(side)
        tasks: list[Task] = []
        # The core: CAP over what matters most, the side's main base and what the enemy is driving at.
        goal = self.gw.sides.get(enemy).goal if self.gw.sides.get(enemy) else None
        bases = sorted({sq.base_id for sq in self.state.squadrons.values() if sq.side is side},
                       key=lambda b: (-sum(self.size(sq) for sq in self.state.squadrons.values() if sq.base_id == b), b))
        cover = [self.objs[goal].pos] if goal in self.objs and self.gw.owner(goal) is side else []
        cover += [self.objs[b].pos for b in bases[:1]]
        if self.enemy_air(side):
            for i, p in enumerate(cover[:2]):
                tasks.append(Task(9 - i, "CAP", p, f"cap{i}", params={"duration_s": ON_STATION_S["CAP"]}))
        own = self.gw.sides[side].countries if side in self.gw.sides else frozenset()
        for at in sorted(self.state.battles):
            b = self.state.battles[at]
            us = self.battle_targets(side, at)
            if not us:
                continue
            where = _mean([u.pos for u in us])
            if b.attacker is side:
                # Its own counterattack: the main surge.
                tasks.append(Task(9, "CAS", where, at, escort=True))
                tasks.append(Task(8, "CAP", self.objs[at].pos, f"fwd_{at}", params={"duration_s": 2400}))
            elif not own or self.objs[at].country in own:
                exposed = not self.covered(enemy, where)
                tasks.append(Task(6 if exposed else 3, "CAS", where, at, escort=not exposed))
        tasks += [t for t in self.convoy_tasks(side, near_only=True)]
        tasks += self.bridge_tasks(side, defending=True)
        for u in self.gw.maneuver(enemy):
            if self.held(side, u.id):
                continue
            if u.route and self.air.owner_near(u.pos) is side:
                exposed = not self.covered(enemy, u.pos)
                tasks.append(Task(5 if exposed else 2, "BAI", u.pos, u.id, escort=not exposed, params={"moving": True}))
        return self._dedupe(tasks, side)

    def risk(self, side: Side, task: Task, sites: list) -> float:
        """Summed SAM shot-down chances on the way to a task's target and there, from the side's
        nearest base. A SEAD flight with the package (or the task's own target site) counts less."""
        bases = [self.base_pos(sq) for sq in self.state.squadrons.values() if sq.side is side]
        if not bases or task.mission == "CAP":
            return 0.0
        base = min(bases, key=lambda b: _d(b, task.target))
        cfg = combat.SamConfig()
        total = 0.0
        at_target = set()
        for u, cls in sites:
            st = combat.SAM_TYPES[cls]
            if u.id == task.target_id:
                total += st.pk * cfg.sead_factor
                at_target.add(u.id)
            elif _d(u.pos, task.target) <= st.range_m:
                total += st.pk * (cfg.sead_factor if task.sead else 1.0)
                at_target.add(u.id)
        # On the way there: the way round the other sites, not the straight line (items 45, 46).
        others = self.threats(side).without(at_target)
        if others.rings:
            total += others.exposure(routing.Field(task.target, others, [base]).path(base))
        return total

    def clear_of_sams(self, side: Side, pos: Pos) -> Pos:
        """Move a CAP station back towards its own side until no known enemy SAM covers it."""
        home = [self.base_pos(sq) for sq in self.state.squadrons.values() if sq.side is side]
        if not home:
            return pos
        to = min(home, key=lambda b: _d(b, pos))
        d = _d(to, pos) or 1.0
        sites = [(u.pos, combat.SAM_TYPES[cls].range_m + 5_000) for u, cls in self.enemy_sites(side)]
        p = pos
        for k in range(0, int(d), 5_000):
            p = Pos(pos.x + (to.x - pos.x) * k / d, pos.y + (to.y - pos.y) * k / d)
            if all(_d(p, s) > r for s, r in sites):
                return p
        return p

    def enemy_air(self, side: Side) -> bool:
        return any(self.size(sq) > 0 for sq in self.state.squadrons.values() if sq.side is _enemy(side)
                   and not support.is_support(sq))

    def covered(self, side: Side, pos: Pos) -> bool:
        """Is there a ``side`` CAP planned or flying within reach of pos?"""
        for f in self.state.flights.values():
            if f.mission == "CAP" and f.state not in (FlightState.LANDED, FlightState.LOST) \
                    and self.state.squadrons[f.squadron_id].side is side:
                station = next((w.pos for w in f.waypoints if w.action == "ORBIT"), None)
                if station and _d(station, pos) <= 60_000:
                    return True
        return False

    def _dedupe(self, tasks: list[Task], side: Side) -> list[Task]:
        """At most one task per target and mission; skip targets already planned for in the horizon."""
        planned = set()
        for f in self.state.flights.values():
            # A strike until it's been: once it has struck, the target's ``held`` until someone has looked.
            going = f.state not in (FlightState.EGRESS, FlightState.LANDED, FlightState.LOST) \
                if f.mission in ("STRIKE", "DEAD") else f.state is FlightState.PLANNED
            if going:
                planned.add((self.state.target_id(f), f.mission))
        out, seen = [], set()
        for t in sorted(tasks, key=lambda t: -t.score):
            key = (t.target_id, t.mission)
            if key in seen:
                continue
            seen.add(key)
            # Already planned: still worth a second one only for a CAP, and a goal's depot.
            if key in planned and t.mission != "CAP" and not self.goals.presses(side, t.target_id):
                continue
            out.append(t)
        return out

    # ---------- building a package ----------

    def ingress(self, side: Side, target: Pos, bases: list[Pos], th: routing.Threats,
                ground: routing.Ground | None = None) -> "Ingress | None":
        """The package's way in (items 45, 46): the IP (of IP_DIRECTIONS round the target) whose way
        in from the best of ``bases`` is least exposed, then shortest; the RV ``RV_BACK_M`` back
        along it, moved back clear of the rings and, with ``ground`` (item 55), to ``RV_DEPTH_M``
        behind the front: the package meets on our side and crosses the front together. A way in
        that never gets that deep (an enclave) keeps the first point clear of the rings. Each
        flight's way to the RV and home goes through our side where that's not much longer
        (routing.Field with ``ground``). None if no way in is clear enough."""
        best: tuple[tuple[float, float], Ingress] | None = None
        for k in range(IP_DIRECTIONS):
            a = 2 * math.pi * k / IP_DIRECTIONS
            ip = Pos(target.x + IP_M * math.cos(a), target.y + IP_M * math.sin(a))
            fld = routing.Field(ip, th, [*bases, target])
            base = min(bases, key=fld.route_cost)
            way = fld.path(base)
            exposure = th.exposure(way)
            if exposure > ROUTE_MAX:
                continue
            ing = Ingress(ip, fld, way)
            key = (round(exposure + th.exposure([ip, target]), 3), routing.length(way))
            if best is None or key < best[0]:
                best = (key, ing)
        if best is None:
            return None
        ing = best[1]
        ing.rv = rv = self._rv(ing.way, th, ground)
        ing.shared = routing.cut_at(ing.way, rv)[1]
        ing.rv_field = routing.Field(rv, th, [*bases, target], ground)
        # Egress: off to the side least exposed on the way back to the RV.
        options = []
        for k in range(IP_DIRECTIONS):
            a = 2 * math.pi * k / IP_DIRECTIONS
            e = Pos(target.x + EGRESS_M * math.cos(a), target.y + EGRESS_M * math.sin(a))
            if _d(e, ip) < EGRESS_M * 0.75:
                continue   # not back the way in
            out = ing.rv_field.path(e)
            options.append(((round(th.exposure([target, *out]), 3), routing.length(out)), e, out))
        _, ing.egress, ing.out = min(options, key=lambda t: t[0])
        return ing

    @staticmethod
    def _rv(way: list[Pos], th: routing.Threats, ground: routing.Ground | None) -> Pos:
        """The RV on the way in (base ... IP): ``RV_BACK_M`` back from the IP, then on back in 5 km
        steps to the first point clear of the rings and ``RV_DEPTH_M`` on our side; if none is that
        deep, the first clear of the rings (today's rule before item 55)."""
        total = routing.length(way)
        first = None
        back = RV_BACK_M
        while True:
            rv = routing.back_along(way, back)
            if th.pk_at(rv) == 0:
                if first is None:
                    first = rv
                if ground is None or ground.depth(rv) >= RV_DEPTH_M:
                    return rv
            if back >= total:
                return first if first is not None else rv
            back = min(total, back + 5000.0)

    def _package(self, side: Side, task: Task, takeoff: float, reserved: dict[str, int], budget: float,
                 borrow: float = BORROW) -> int:
        th_all = self.threats(side)
        # A DEAD package's own SEAD keeps its target's head down: its ring isn't in the way.
        # So does a RECON package's over the site it looks at.
        th = th_all.without([task.target_id]) if task.mission in ("DEAD", "RECON") else th_all
        role = ROLE[task.mission]
        bases = [self.base_pos(sq) for sq in self.state.squadrons.values() if sq.side is side and role in sq.roles
                 and self.available(sq, reserved) >= task.n and self.basing.can_fly(sq, takeoff)
                 and _d(self.base_pos(sq), task.target) <= combat_radius_m(sq.aircraft_type)
                 * self.support.range_factor(sq, [self.base_pos(sq), task.target], takeoff)]   # within reach
        if not bases:
            return 0
        ing = self.ingress(side, task.target, bases, th, self.ground(side)) if task.mission != "CAP" else None
        if task.mission != "CAP" and ing is None:
            log.info("PLAN %s %s %s: no way in clear of the air defence: not flown", side.name.lower(), task.mission,
                     self._name(task))
            if task.mission != "DEAD":
                near = min(bases, key=lambda b: _d(b, task.target))
                rings = th.covering([near, task.target])
                if rings:
                    self.block(side, task, [], max(rings, key=lambda r: (r.pk, r.id)))
            return 0
        main_sq = self.squadron_for(side, task.mission, task.target, task.n, reserved, ing, takeoff)
        if main_sq is None:
            log.info("PLAN %s %s %s: no squadron in range with a clear way to the RV: not flown", side.name.lower(),
                     task.mission, self._name(task))
            return 0
        # SEAD: SAM sites covering the package's way in from the RV, or its target.
        sead_site, site_cls = None, {}
        if task.sead and task.mission != "SEAD" and ing is not None:
            ids = {r.id for r in th.covering([*ing.shared, task.target])}
            if task.mission in ("DEAD", "RECON"):
                ids.add(task.target_id)
            sites = [(u, cls) for u, cls in self.enemy_sites(side) if u.id in ids]
            site_cls = dict((u.id, cls) for u, cls in sites)
            if sites:
                sead_site = max(sites, key=lambda p: (p[0].id == task.target_id and task.mission in ("DEAD", "RECON"),
                                                      combat.SAM_TYPES[p[1]].pk, -_d(p[0].pos, task.target), p[0].id))[0]
        escort = task.escort
        # Short of aircraft this hour: the escort goes first, then SEAD (and then maybe the package).
        # A package may borrow up to ``borrow`` aircraft from the next hours.
        if escort and task.n + (2 if sead_site else 0) + 2 > budget + borrow:
            escort = False
        sead_short = sead_site is not None and task.n + 2 > budget + borrow
        reserved_try = defaultdict(int, reserved)
        reserved_try[main_sq.id] += task.n
        sead_sq = self.squadron_for(side, "SEAD", sead_site.pos, 2, reserved_try, ing, takeoff) if sead_site else None
        if sead_sq:
            reserved_try[sead_sq.id] += 2
        esc_sq = self.squadron_for(side, "ESCORT", task.target, 2, reserved_try, ing, takeoff) if escort else None
        if esc_sq:
            reserved_try[esc_sq.id] += 2
        if sead_site is not None and (sead_sq is None or sead_short):
            sead_sq = None
            cls = site_cls.get(sead_site.id, "")
            if combat.SAM_TYPES.get(cls, combat.SamType(0, 0)).pk >= 0.04:
                if task.mission != "DEAD" and sead_site.id != task.target_id:
                    self.block(side, task, [], routing.Ring(sead_site.pos, 0, 0, sead_site.id))
                return 0   # too dangerous without SEAD
        more = self._more_strikes(side, task, main_sq, reserved_try, ing, takeoff,
                                  budget + borrow - task.n - 2 * bool(sead_sq) - 2 * bool(esc_sq))
        self.counter += 1
        pid = f"pkg_{side.name.lower()}_{self.counter}"
        pkg = Package(pid, side, task.target_id, 0.0, [])
        self.state.packages[pid] = pkg
        mission = "ESCORT" if "escort_of" in task.params else task.mission
        flights = [self._flight(pkg, main_sq, mission, task.target, task.n, task.params, ing)]
        for t in more:
            f = self._flight(pkg, main_sq, "STRIKE", t.target, t.n, t.params, ing)
            f.target_id = t.target_id if t.target_id != task.target_id else ""
            flights.append(f)
        if sead_sq:
            flights.append(self._flight(pkg, sead_sq, "SEAD", sead_site.pos, 2, {"radius_m": 15_000}, ing))
        if esc_sq:
            flights.append(self._flight(pkg, esc_sq, "ESCORT", task.target, 2, {}, ing))
        # Times: the slowest flight sets the package's speed; SEAD arrives 2 minutes early.
        speed = min(cruise_ms(self.state.squadrons[f.squadron_id].aircraft_type) for f in flights)
        tot = takeoff + self._to_target(flights[0], speed)
        if task.params.get("arrive_at") is not None:   # an AWACS's escort: there as the last one leaves
            tot = float(task.params["arrive_at"])
        elif task.mission != "CAP":                     # the opening: not on target before H-hour
            tot = max(tot, self.h_hour.get(side, tot))
        hold = HOLD_S if ing is not None and len(flights) > 1 else 0.0   # at the RV, for the others (campaign/push.py)
        tot += hold
        for i, f in enumerate(flights):
            early = 120 if f.mission == "SEAD" else -STRIKE_APART_S * i if 0 < i <= len(more) else 0
            f.takeoff_time = tot - early - self._to_target(f, speed) - hold
        shift = max(0.0, self.state.clock + LEAD_S / 3 - min(f.takeoff_time for f in flights))
        if task.params.get("moving"):
            self._aim_moving(flights[0], task, tot)
        stack: set[float] = set()      # the heights taken in the hold: they circle the same point
        for f in flights:
            f.takeoff_time += shift
            if hold:
                rv = next(w for w in f.waypoints if w.params.get("tag") == "RV")
                while any(abs(rv.alt_m - a) < HOLD_APART_M - 1 for a in stack):
                    rv.alt_m += HOLD_APART_M
                stack.add(rv.alt_m)
                rv.params["push"] = f.takeoff_time + self._to_rv(f, speed) + hold
            reserved[f.squadron_id] += f.aircraft
            sq = self.state.squadrons[f.squadron_id]
            tk = self.support.tanker_for(sq, self.way_out(sq, task.target, ing), f.takeoff_time)
            f.tanker = tk.id if tk else ""
        pkg.tot = tot + shift
        return sum(f.aircraft for f in flights)

    def _more_strikes(self, side: Side, task: Task, sq: Squadron, reserved: dict[str, int], ing: "Ingress | None",
                      takeoff: float, room: float) -> list[Task]:
        """The other strike flights of a shared package, from the same squadron, for ``room`` aircraft: all on the
        same target if it's the air goal's, else a second one on an airbase (two jets don't close a
        runway), then the targets near it (``Task.near``), then the same one again."""
        if task.mission != "STRIKE" or KINDS["STRIKE"] not in self.shares(side) or ing is None:
            return []
        same = [task] * (STRIKE_FLIGHTS - 1)
        o = self.objs.get(task.target_id)
        goal = self.state.air_goals.get(side)
        first = len(same) if goal is not None and task.target_id in goal.targets \
            else 1 if o is not None and o.type is ObjectiveType.AIRBASE else 0
        if o is not None and o.type is ObjectiveType.BRIDGE:
            same, first = same[:1], min(first, 1)
        out: list[Task] = []
        for t in same[:first] + task.near + same[first:]:
            if len(out) >= STRIKE_FLIGHTS - 1 or room < t.n:
                break
            if self.squadron_for(side, "STRIKE", t.target, t.n, reserved, ing, takeoff, only=sq) is None:
                continue
            reserved[sq.id] += t.n
            room -= t.n
            out.append(t)
        return out

    def _aim_moving(self, f: Flight, task: Task, tot: float) -> None:
        u = self.state.ground_units.get(task.target_id)
        if u is None:
            return
        p = self.gw.predict(u, tot - self.state.clock)
        for w in f.waypoints:
            if w.action in ("CAS", "BOMB"):
                w.pos = p

    def _to_rv(self, f: Flight, speed: float) -> float:
        way = [self.base_pos(self.state.squadrons[f.squadron_id])]
        for w in f.waypoints:
            way.append(w.pos)
            if w.params.get("tag") == "RV":
                break
        return routing.length(way) / speed

    def _to_target(self, f: Flight, speed: float) -> float:
        sq = self.state.squadrons[f.squadron_id]
        here, t = self.base_pos(sq), 0.0
        for w in f.waypoints:
            t += _d(here, w.pos) / speed
            here = w.pos
            if w.action in ("CAS", "BOMB", "SEAD", "DEAD", "RECON", "ORBIT") or (f.mission == "ESCORT" and w.params.get("target")):
                return t
        return t

    def _flight(self, pkg: Package, sq: Squadron, mission: str, target: Pos, n: int, params: dict,
                ing: "Ingress | None" = None) -> Flight:
        base = self.base_pos(sq)
        alt = ALT_M.get(mission, 20_000 * FT)
        land = Waypoint(base, 0, action="LAND", params={"base": sq.base_id})
        action = {"CAS": "CAS", "BAI": "CAS", "STRIKE": "BOMB", "SEAD": "SEAD", "DEAD": "DEAD", "RECON": "RECON"}.get(mission)
        p = {k: v for k, v in params.items() if k != "moving"}
        escorting = "escort_of" in params    # an AWACS's escort (support.escort_tasks): on its track
        if mission == "ESCORT" and not escorting:
            p["target"] = True
        if mission == "CAP" or escorting or ing is None:
            dx, dy = target.x - base.x, target.y - base.y
            d = math.hypot(dx, dy) or 1.0
            ux, uy = dx / d, dy / d
            climb = Pos(base.x + ux * min(20_000, d * 0.3), base.y + uy * min(20_000, d * 0.3))
            if escorting:
                alt = float(params.get("alt_m", alt))
                wps = [Waypoint(climb, alt), Waypoint(target, alt, action="ORBIT", params={
                    "duration_s": params.get("duration_s", 3600), "escort_of": params["escort_of"],
                    **({"race_to": params["race_to"]} if "race_to" in params else {})}), land]
            elif mission == "CAP":
                wps = [Waypoint(climb, alt), Waypoint(target, alt, action="ORBIT",
                                                       params={"duration_s": params.get("duration_s", 3600)}), land]
            else:
                back = min(IP_M, d * 0.5)
                ip = Pos(target.x - ux * back, target.y - uy * back)
                side_sign = 1 if random.Random(f"{self.seed}:{pkg.id}").random() < 0.5 else -1
                egress = Pos(ip.x - uy * EGRESS_M * side_sign, ip.y + ux * EGRESS_M * side_sign)
                wps = [Waypoint(climb, alt), Waypoint(ip, alt), Waypoint(target, alt, action=action, params=p),
                       Waypoint(egress, alt), land]
        else:
            # Its own way to the RV, the package's way in, the target, the egress, back to the RV, home.
            to_rv = ing.rv_field.path(base)
            climb = routing.back_along(list(reversed(to_rv)), min(20_000, routing.length(to_rv) * 0.3))
            nav = [Waypoint(q, alt) for q in to_rv[1:-1] if _d(q, climb) > 5_000]
            wps = [Waypoint(climb, alt), *nav, Waypoint(ing.rv, alt, params={"tag": "RV"}),
                   *[Waypoint(q, alt) for q in ing.shared[1:-1]], Waypoint(ing.ip, alt),
                   Waypoint(target, alt, action=action, params=p), Waypoint(ing.egress, alt),
                   *[Waypoint(q, alt) for q in ing.out[1:]],
                   *[Waypoint(q, alt) for q in list(reversed(to_rv))[1:-1]], land]
        self.counter += 1
        side = sq.side
        fid = f"{side.name.lower()}_{mission.lower()}_{self.counter}"
        f = Flight(fid, pkg.id, sq.id, f"{mission} {self.counter}", mission, n, pick_loadout(sq.aircraft_type, mission),
                   wps, takeoff_time=0.0, start=StartMode.RAMP_HOT,
                   player_preferred=sq.player_flyable and mission != "RECON")   # flyable recon: item 56
        f.number = assign_number(self.state, side, fid)
        f.callsign = callsign_of(side, f.number)
        self.state.flights[fid] = f
        pkg.flight_ids.append(fid)
        return f

    # ---------- reporting ----------

    def status_lines(self) -> list[str]:
        planned = defaultdict(int)
        for f in self.state.flights.values():
            if f.state is FlightState.PLANNED:
                planned[self.state.squadrons[f.squadron_id].side] += 1
        lines = [f"Planned flights: blue {planned[Side.BLUE]}, red {planned[Side.RED]}"]
        now = self.state.clock
        for side in (Side.BLUE, Side.RED):
            up = [s for s in support.stations(self.state, side, now, now) if s.flight.state in AIRBORNE]
            if up:
                lines.append(f"Support on station, {side.name.lower()}: " + "; ".join(
                    f"{s.flight.callsign} {s.short} {s.radio()} {s.flight_level()}, until "
                    f"T+{int(s.t1) // 3600}:{int(s.t1) // 60 % 60:02d}"
                    + ((", escort " + (", ".join(e.text() for e in s.escorts_between(now, now)) or "none"))
                       if s.mission == "AWACS" else "") for s in up))
            else:
                lines.append(f"Support on station, {side.name.lower()}: none")
        return lines
