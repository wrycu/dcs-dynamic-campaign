"""What each side believes about the enemy targets it has struck (backlog item 28: BDA).

A strike's result isn't known to its side until someone looks. From a strike on, the target is
"struck, result unknown": the side believes what it last saw (``Belief.seen``, from before the
first strike since then) until an assessment (a ``Look``) says what's there now:

- a RECON flight over it (``overflown``), reported when the flight is back (it lands), as of the
  overflight;
- ground contact: one of the side's formations within ``CONTACT_M``, rough (``about``);
- a SAM site that fires is alive and can fire (at once);
- a player's debrief (``reported``, campaign/debrief.py): the state they say it's in, right or wrong.

The AI's strike flights report what they think they hit when they're back (``Strike.claim``): rough
and biased high, as pilots' claims are. A claim isn't an assessment; a flight that doesn't come
back reports nothing.

While a target's result is unknown the planner doesn't strike it again (``held``) but sends recon,
for ``BDA_BLIND_H``; after that it strikes blind, on what it last knew.

Only struck targets have a belief; for anything else the side knows what it knew before item 28.
A belief goes ``INTEL_CATCHUP_H`` after its last strike or look: general intel catches up (a
stand-in for item 10, what each side knows).

Kinds and what's measured (``measure``):
- ``sam``: launchers, radars, can it fire (``sam_class``);
- ``airbase``: the runway (``ObjectiveState.function``), aircraft on the ground, its fuel and
  ammunition stores (item 43: what's left, when short);
- ``formation``: vehicles.
"""
from __future__ import annotations

import logging
import math
import random
from dataclasses import dataclass, field
from typing import Any, Callable

from . import combat
from .bubble import strength
from .ground_war import DEPOT_STORE
from .protocol import PREFIX_FLIGHT, PREFIX_GROUND, parse_dcs_name
from .model import CampaignState, FlightState, GroundRole, GroundUnit, ObjectiveType, Side, Theater

log = logging.getLogger(__name__)

NM = 1852.0
CONTACT_M = 8 * NM         # our formations this close to an enemy one see it (as the war map)
INTEL_CATCHUP_H = 12.0     # a belief goes this long after its last strike or look
CLAIM_LOW, CLAIM_HIGH = 0.8, 1.8   # a claim is the truth times about this (pilots overclaim)
PHANTOM_HITS = 0.3         # a strike that killed nothing: the chance its pilots claim hits all the same
ABOUT_ROUND = 5            # ground contact counts to the nearest this
BDA_BLIND_H = 10.0         # struck, unknown this long: the planner may strike it again without BDA (6 h: half went blind)

SAM, AIRBASE, FORMATION, DEPOT = "sam", "airbase", "formation", "depot"
# What a player is asked of their target (campaign/debrief.py), and their answers as buttons and in text:
# "destroyed", "damaged", "working". By kind; the rest are groups of vehicles.
ASK = {"airbase": "what state is the runway in?", "bridge": "what state is it in?",
       "depot": "how much of it did you destroy?", "site": "how much of it did you destroy?"}
ASK_VEHICLES = "how many of the vehicles did you destroy?"
ANSWERS = {"airbase": ("Closed", "Damaged", "Open"), "bridge": ("Down", "Damaged", "Standing")}
ANSWERS_AMOUNT = ("All", "Some", "None")
REPORTED = {"airbase": ("runway closed", "runway damaged", "runway open"),
            "bridge": ("down", "damaged, still standing", "standing")}
REPORTED_AMOUNT = ("all destroyed", "some destroyed", "none destroyed")
BRIDGE, SITE = "bridge", "site"   # item 15: a bridge (down or not), an industrial site (its damage)
PLACES = (AIRBASE, DEPOT, BRIDGE, SITE)   # targets that are places, not formations
STORES = {"fuel": "fuel", "ammo": "ammunition"}   # an airbase's stores (ObjectiveState.stores), as said


@dataclass
class Look:
    """An assessment: what was there at ``t``."""
    t: float
    source: str                 # "recon", "contact", "fired", "pilot"
    values: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"t": self.t, "source": self.source, "values": self.values}

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Look":
        return Look(float(d["t"]), str(d["source"]), dict(d.get("values") or {}))


@dataclass
class Strike:
    """A flight's attack on the target; ``claim`` (what its pilots think they did) once it's back."""
    t: float
    flight_id: str
    callsign: str
    killed: int = 0                       # the truth: vehicles (or aircraft on the ground) destroyed
    hits: bool = False                    # it hit something (a runway, a radar)
    claim: dict[str, Any] | None = None   # reported: {"killed": n, "hits": bool}

    def to_dict(self) -> dict[str, Any]:
        return {"t": self.t, "flight_id": self.flight_id, "callsign": self.callsign, "killed": self.killed,
                "hits": self.hits, "claim": self.claim}

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Strike":
        return Strike(float(d["t"]), str(d["flight_id"]), str(d.get("callsign") or ""), int(d.get("killed") or 0),
                      bool(d.get("hits")), d.get("claim"))


@dataclass
class Belief:
    """A side's picture of one struck target."""
    side: Side
    target_id: str
    kind: str
    name: str
    seen: dict[str, Any]                 # what the side last knew (before the strikes, or the last look)
    seen_t: float
    look: Look | None = None             # the latest assessment
    strikes: list[Strike] = field(default_factory=list)   # since the latest look

    @property
    def unknown(self) -> bool:
        """Struck since the side last looked."""
        return bool(self.strikes)

    @property
    def changed_t(self) -> float:
        return max([self.seen_t] + [s.t for s in self.strikes] + ([self.look.t] if self.look else []))

    def to_dict(self) -> dict[str, Any]:
        return {"side": self.side.name, "target_id": self.target_id, "kind": self.kind, "name": self.name,
                "seen": self.seen, "seen_t": self.seen_t, "look": self.look.to_dict() if self.look else None,
                "strikes": [s.to_dict() for s in self.strikes]}

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Belief":
        return Belief(Side[d["side"]], str(d["target_id"]), str(d["kind"]), str(d.get("name") or d["target_id"]),
                      dict(d.get("seen") or {}), float(d.get("seen_t") or 0.0),
                      Look.from_dict(d["look"]) if d.get("look") else None,
                      [Strike.from_dict(s) for s in d.get("strikes") or []])


def plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def about(n: int) -> int:
    """A rough count, as ground contact gives it."""
    return 0 if n <= 0 else max(ABOUT_ROUND, int(round(n / ABOUT_ROUND)) * ABOUT_ROUND)


class Intel:
    """Each side's beliefs about the enemy targets it struck. A ``server.System``; also in the
    offline war (campaign/war.py). ``report(side, text)``: a claim to tell the side's players."""
    name = "intel"

    def __init__(self, state: CampaignState, theater: Theater, *, seed: int = 1,
                 report: Callable[[Side, str, str], None] | None = None) -> None:
        """``report(side, kind, text)``: news for the side's players, kind "claim" or "bda"."""
        self.state = state
        self.objs = theater.objectives
        self.seed = seed
        self.report = report or (lambda side, kind, text: None)
        self.beliefs: dict[tuple[Side, str], Belief] = {}
        # Strikes whose flights aren't back yet: (side, target id, kind, name, strike). Apart from the
        # beliefs: a look or the belief going doesn't stop a flight reporting when it's back.
        self.pending: list[tuple[Side, str, str, str, Strike]] = []
        # Recon overflights whose flights aren't back yet: (side, target id, flight id, callsign, t, values).
        self.films: list[tuple[Side, str, str, str, float, dict[str, Any]]] = []
        # DCS unit names whose loss is already off their formation (``unit_killed``): a ``kill``
        # after it measures what was there before with the unit put back.
        self.dead_names: dict[str, str] = {}
        # Whether players flew a flight (campaign/debrief.py): they say what they saw, it claims nothing.
        self.debriefed: Callable[[str], bool] = lambda flight_id: False

    # ---------- System ----------

    def export(self) -> dict[str, Any]:
        return {"beliefs": [b.to_dict() for b in self.beliefs.values()],
                "pending": [[side.name, tid, kind, name, st.to_dict()] for side, tid, kind, name, st in self.pending],
                "films": [[side.name, tid, fid, cs, t, v] for side, tid, fid, cs, t, v in self.films]}

    def restore(self, data: dict[str, Any]) -> None:
        self.beliefs = {}
        for d in data.get("beliefs") or []:
            b = Belief.from_dict(d)
            self.beliefs[(b.side, b.target_id)] = b
        self.pending = [(Side[sd], str(tid), str(kind), str(name), Strike.from_dict(st))
                        for sd, tid, kind, name, st in data.get("pending") or []]
        self.films = [(Side[sd], str(tid), str(fid), str(cs), float(t), dict(v))
                      for sd, tid, fid, cs, t, v in data.get("films") or []]

    def on_hello(self, hello, new_run: bool) -> None:
        pass

    def on_event(self, data: dict[str, Any]) -> None:
        """From DCS:
        - ``kill``: a campaign flight killing a vehicle of a campaign formation: its strike (exact;
          the flight claims it when it's back). What was there before is taken at its first kill,
          with the victim put back if its loss came first (``unit_killed``).
        - ``shot``: a campaign SAM site firing at a campaign flight: it's alive (``fired``)."""
        kind = data.get("kind")
        if kind == "unit_killed":
            unit = data.get("unit") or {}
            p = parse_dcs_name(unit.get("name"))
            if p and p.prefix == PREFIX_GROUND and unit.get("type"):
                self.dead_names[str(unit["name"])] = str(unit["type"])
                if len(self.dead_names) > 500:
                    self.dead_names.pop(next(iter(self.dead_names)))
            return
        if kind == "shot":
            shooter = parse_dcs_name((data.get("shooter") or {}).get("name"))
            target = parse_dcs_name((data.get("target") or {}).get("name"))
            if not (shooter and target and shooter.prefix == PREFIX_GROUND and target.prefix == PREFIX_FLIGHT):
                return
            u = self.state.ground_units.get(shooter.model_id)
            f = self.state.flights.get(target.model_id)
            sq = self.state.squadrons.get(f.squadron_id) if f is not None else None
            if u is not None and sq is not None and u.side is not sq.side and u.role is GroundRole.SAM:
                self.fired(sq.side, u)
            return
        if kind != "kill":
            return
        victim_d = data.get("victim") or {}
        killer = parse_dcs_name((data.get("killer") or {}).get("name"))
        victim = parse_dcs_name(victim_d.get("name"))
        if not (killer and victim and killer.prefix == PREFIX_FLIGHT and victim.prefix == PREFIX_GROUND):
            return
        f = self.state.flights.get(killer.model_id)
        sq = self.state.squadrons.get(f.squadron_id) if f is not None else None
        u = self.state.ground_units.get(victim.model_id)
        if sq is None or u is None or u.side is sq.side:
            return
        gone = self.dead_names.get(str(victim_d.get("name")))
        s = self.strike(sq.side, u.id, f.id, f.callsign or f.id, put_back=gone)
        if s is not None:
            s.killed += 1

    async def tick(self) -> None:
        pass

    def advance(self, t0: float, t1: float) -> None:
        self._claims()
        self._films()
        self._contact(t1)
        for k, b in list(self.beliefs.items()):
            if t1 - b.changed_t > INTEL_CATCHUP_H * 3600:
                del self.beliefs[k]
                log.info("INTEL %s: %s %s forgotten (general intel has caught up)", b.side.name.lower(), b.kind,
                         b.name)

    # ---------- what's there (the truth) ----------

    def kind_of(self, target_id: str) -> str | None:
        if target_id in self.objs and target_id in self.state.objectives:
            t = self.objs[target_id].type
            if t is ObjectiveType.DEPOT:
                return DEPOT
            if t is ObjectiveType.BRIDGE:
                return BRIDGE
            return AIRBASE if t is ObjectiveType.AIRBASE else SITE
        u = self.state.ground_units.get(target_id)
        if u is None:
            return None
        return SAM if u.role is GroundRole.SAM else FORMATION

    def measure(self, target_id: str, put_back: str | None = None) -> dict[str, Any]:
        """The target as it is now; ``put_back``: with one more of that type (a DCS loss already
        taken off it, measured as before the kill)."""
        if put_back:
            u = self.state.ground_units.get(target_id)
            if u is not None:
                was = dict(u.composition)
                u.composition[put_back] = u.composition.get(put_back, 0) + 1
                try:
                    return self.measure(target_id)
                finally:
                    u.composition = was
        kind = self.kind_of(target_id)
        if kind == BRIDGE:
            return {"down": self.state.objectives[target_id].feature_damage.get("span", 0.0) > 0}
        if kind == SITE:
            return {"damage": round(1 - self.state.objectives[target_id].function(self.objs[target_id]), 2)}
        if kind == DEPOT:
            return {"stock": round(max(0.0, 1 - self.state.objectives[target_id].stores.get(DEPOT_STORE, 0.0)), 2)}
        if kind == AIRBASE:
            os_ = self.state.objectives[target_id]
            parked = sum(len(sq.parked()) for sq in self.state.squadrons.values()
                         if sq.base_id == target_id and sq.side is os_.owner)
            out = {"runway": round(os_.function(self.objs[target_id]), 2), "aircraft": parked}
            for store in STORES:   # its fuel and ammunition stores, shown short (item 43)
                if os_.stores.get(store, 0.0) >= 0.005:
                    out[store] = round(1 - os_.stores[store], 2)
            return out
        u = self.state.ground_units.get(target_id)
        if u is None:
            return {}
        if kind == SAM:
            launchers = sum(n for t, n in u.composition.items() if t in combat.SAM_LAUNCHERS)
            radars = sum(n for t, n in u.composition.items() if any(t in r for r in combat.SAM_RADARS.values()))
            cls = combat.sam_class(u.composition)
            return {"launchers": launchers, "radars": radars, "can_fire": cls is not None, "cls": cls,
                    "vehicles": strength(u)}
        return {"vehicles": strength(u)}

    def _name(self, target_id: str) -> str:
        if target_id in self.objs:
            return self.objs[target_id].name
        u = self.state.ground_units.get(target_id)
        return u.name if u else target_id

    # ---------- strikes ----------

    def strike(self, side: Side, target_id: str, flight_id: str, callsign: str = "",
               put_back: str | None = None) -> Strike | None:
        """Call before the attack does its damage (what the side knew is taken then; ``put_back``:
        see ``measure``); set the returned ``Strike``'s ``killed``/``hits`` after. None for a target
        that isn't one."""
        kind = self.kind_of(target_id)
        if kind is None:
            return None
        now = self.state.clock
        b = self.beliefs.get((side, target_id))
        if b is None:
            b = Belief(side, target_id, kind, self._name(target_id), self.measure(target_id, put_back), now)
            self.beliefs[(side, target_id)] = b
        s = next((p[4] for p in self.pending if p[0] is side and p[1] == target_id and p[4].flight_id == flight_id),
                 None)
        if s is None:   # one strike per flight and target (a DCS flight's kills add up in it)
            s = Strike(now, flight_id, callsign or flight_id)
            self.pending.append((side, target_id, kind, b.name, s))
            log.info("INTEL %s: %s struck by %s: result unknown", side.name.lower(), b.name, s.callsign)
        b.strikes = [x for x in b.strikes if x.flight_id]   # now it's known who (``hit``)
        if s not in b.strikes:
            b.strikes.append(s)
        return s

    def hit(self, side: Side, target_id: str) -> None:
        """A place of the enemy's is about to be damaged, by whom isn't known (yet): the result is
        unknown to ``side``, as after a flight's strike, but nobody claims it."""
        kind = self.kind_of(target_id)
        b = self.beliefs.get((side, target_id))
        if kind is None or (b is not None and b.unknown):
            return
        now = self.state.clock
        if b is None:
            b = self.beliefs[(side, target_id)] = Belief(side, target_id, kind, self._name(target_id),
                                                         self.measure(target_id), now)
        b.strikes.append(Strike(now, "", "by whom unknown"))
        log.info("INTEL %s: %s hit: result unknown", side.name.lower(), b.name)

    def _claims(self) -> None:
        """Flights that are back report what they think they hit."""
        kept = []
        for side, tid, kind, name, s in self.pending:
            f = self.state.flights.get(s.flight_id)
            state = f.state if f is not None else FlightState.LANDED   # gone: long since back
            if state is FlightState.LOST:
                s.claim = {"lost": True}   # nobody back to say
                continue
            if state is not FlightState.LANDED:
                kept.append((side, tid, kind, name, s))
                continue
            if self.debriefed(s.flight_id):
                continue
            s.claim = self._claim(tid, kind, s)
            b = self.beliefs.get((side, tid))
            text = self.claim_text(kind, name, s, pending=b is not None and b.unknown)
            log.info("INTEL %s: %s", side.name.lower(), text)
            self.report(side, "claim", text)
        self.pending = kept

    def _claim(self, target_id: str, kind: str, s: Strike) -> dict[str, Any]:
        rng = random.Random(f"{self.seed}:claim:{target_id}:{s.flight_id}:{round(s.t)}")
        if s.killed > 0:
            return {"killed": max(1, round(s.killed * rng.uniform(CLAIM_LOW, CLAIM_HIGH))), "hits": True}
        if s.hits:
            return {"killed": 0, "hits": True}
        if rng.random() < PHANTOM_HITS:
            return {"killed": rng.randint(1, 3) if kind not in PLACES else 0, "hits": True}
        return {"killed": 0, "hits": False}

    @staticmethod
    def claim_text(kind: str, name: str, s: Strike, pending: bool) -> str:
        c = s.claim or {}
        n = int(c.get("killed") or 0)
        what = {SAM: ("launcher or radar", "launchers and radars"), AIRBASE: ("aircraft on the ground",) * 2,
                FORMATION: ("vehicle", "vehicles"), DEPOT: ("stores", "stores"), BRIDGE: ("span", "spans"),
                SITE: ("building", "buildings")}[kind][n != 1]
        if n:
            said = f"claims {n} {what} destroyed at {name}"
        elif c.get("hits"):
            said = f"claims hits on {name}"
        else:
            said = f"saw no hits on {name}"
        return f"{s.callsign} back: {said}" + (". BDA pending" if pending else "")

    # ---------- assessments ----------

    def looked(self, side: Side, target_id: str, source: str, values: dict[str, Any] | None = None,
               t: float | None = None, by: str = "") -> Belief | None:
        """An assessment of a struck target: what was there at ``t`` (now), ``values`` or measured
        exactly. Strikes after ``t`` keep it unknown."""
        b = self.beliefs.get((side, target_id))
        if b is None:
            return None
        t = self.state.clock if t is None else t
        if b.look is not None and b.look.t > t:
            return b   # a newer look already
        values = self.measure(target_id) if values is None else values
        b.look = Look(t, source, values)
        b.seen, b.seen_t = dict(values), t
        b.strikes = [s for s in b.strikes if s.t > t]   # their claims still come when they're back (``pending``)
        text = self.bda_text(b, by)
        log.info("INTEL %s: %s", side.name.lower(), text)
        if source != "contact":   # contact is the battle going on: on the map, not news
            self.report(side, "bda", text)
        return b

    def reported(self, side: Side, target_id: str, state: str, flight_id: str, callsign: str, t: float,
                 before: dict[str, Any]) -> bool | None:
        """A player's debrief on their target, as they left it at ``t``: "destroyed", "damaged" or
        "working". What the side believes comes from that and from what it knew ``before`` the flight,
        never from what's really there (a damaged target counts as working). False: intel has a newer
        look at it; None: nothing left to say of it. The last report of a flight's pilots counts."""
        kind = self.kind_of(target_id)
        if kind is None or self.state.clock - t > INTEL_CATCHUP_H * 3600:
            return None
        b = self.beliefs.get((side, target_id))
        if b is not None and b.look is not None:
            if b.look.source == "pilot" and b.look.values.get("flight") == flight_id:
                t = max(t, b.look.t)
            elif b.look.t > t:
                return False
        if b is None:
            b = self.beliefs[(side, target_id)] = Belief(side, target_id, kind, self._name(target_id), dict(before), t)
        values = dict(before, report=state, flight=flight_id)
        if state == "destroyed":
            values.update({SAM: {"launchers": 0, "radars": 0, "can_fire": False, "cls": None, "vehicles": 0},
                           AIRBASE: {"runway": 0.0}, DEPOT: {"stock": 0.0}, BRIDGE: {"down": True},
                           SITE: {"damage": 1.0}, FORMATION: {"vehicles": 0}}[kind])
        elif kind == SAM:
            values["can_fire"] = True
        elif kind == BRIDGE:
            values["down"] = False
        self.looked(side, target_id, "pilot", values, t=t, by=callsign)
        return True

    @staticmethod
    def report_text(kind: str, state: str) -> str:
        """A player's answer in words: ``some destroyed``."""
        words = dict(zip(("destroyed", "damaged", "working"), REPORTED.get(kind, REPORTED_AMOUNT)))
        return words.get(state, "couldn't tell" if state == "unknown" else "")

    @staticmethod
    def bda_text(b: Belief, by: str = "") -> str:
        """``BDA Shayrat: runway 60% out, 3 aircraft on the ground (recon, Ford 7)``."""
        src = b.look.source if b.look else ""
        how = {"recon": "recon", "contact": "ground contact", "fired": "", "pilot": "pilot report"}.get(src, src)
        how = ", ".join(x for x in (how, by) if x)
        return f"BDA {b.name}: {Intel.seen_text(b)}" + (f" ({how})" if how else "")

    @staticmethod
    def seen_text(b: Belief, stores: bool = True) -> str:
        """What the side last saw there: ``runway 60% out, 3 aircraft on the ground`` (and an
        airbase's stores short, unless not ``stores``)."""
        v, src = b.seen, (b.look.source if b.look else "")
        if src == "pilot":   # as they said it: no numbers
            return Intel.report_text(b.kind, str(v.get("report")))
        if b.kind == SAM:
            if src == "fired":
                what = "fired on our aircraft: working"
            elif v.get("can_fire"):
                what = f"working: {plural(v.get('launchers', 0), 'launcher')}, {plural(v.get('radars', 0), 'radar')}"
            else:
                what = (f"can't fire: {plural(v.get('launchers', 0), 'launcher')}, "
                        f"{plural(v.get('radars', 0), 'radar')} left" if v.get("vehicles") else "destroyed")
        elif b.kind == BRIDGE:
            what = "down" if v.get("down") else "standing"
        elif b.kind == SITE:
            what = f"{round(100 * float(v.get('damage', 0.0)))}% destroyed"
        elif b.kind == DEPOT:
            what = f"stock {round(100 * float(v.get('stock', 1.0)))}%"
        elif b.kind == AIRBASE:
            out = round(100 * (1 - float(v.get("runway", 1.0))))
            what = (f"runway {out}% out" if out else "runway open") + f", {v.get('aircraft', 0)} aircraft on the ground"
            if stores:
                what += "".join(f", {STORES[k]} stores {round(100 * (1 - float(v[k])))}% gone" for k in STORES if k in v)
        else:
            n = int(v.get("vehicles", 0))
            what = "destroyed" if n <= 0 else (f"about {n} vehicles" if src == "contact" else plural(n, "vehicle"))
        return what

    def overflown(self, side: Side, target_id: str, flight_id: str, callsign: str = "") -> None:
        """A recon flight over the target: what's there now, for when it's back."""
        if self.kind_of(target_id) is None:
            return
        self.films.append((side, target_id, flight_id, callsign or flight_id, self.state.clock,
                           self.measure(target_id)))
        log.info("INTEL %s: %s over %s (BDA when it's back)", side.name.lower(), callsign or flight_id,
                 self._name(target_id))

    def _films(self) -> None:
        kept = []
        for side, tid, fid, cs, t, values in self.films:
            f = self.state.flights.get(fid)
            state = f.state if f is not None else FlightState.LANDED
            if state is FlightState.LOST:
                continue   # the film went down with it
            if state is not FlightState.LANDED:
                kept.append((side, tid, fid, cs, t, values))
                continue
            self.looked(side, tid, "recon", values, t=t, by=cs)
        self.films = kept

    def fired(self, side: Side, site: GroundUnit) -> None:
        """``site`` fired at ``side``'s aircraft: it's alive and can fire."""
        b = self.beliefs.get((side, site.id))
        if b is None:
            return
        if b.unknown or not b.seen.get("can_fire", True):
            self.looked(side, site.id, "fired", dict(b.seen, can_fire=True))

    def _contact(self, now: float) -> None:
        """Our formations near a struck enemy formation or site see roughly what's left."""
        for (side, tid), b in list(self.beliefs.items()):
            if b.kind in PLACES or not (b.unknown or (b.look is not None and b.look.source == "pilot")):
                continue
            u = self.state.ground_units.get(tid)
            if u is None:
                continue
            if any(o.side is side and strength(o) > 0 and math.dist((o.pos.x, o.pos.y), (u.pos.x, u.pos.y)) <= CONTACT_M
                   for o in self.state.ground_units.values()):
                values = {k: v for k, v in self.measure(tid).items()}
                values["vehicles"] = about(values.get("vehicles", 0))
                self.looked(side, tid, "contact", values)

    # ---------- what the side believes ----------

    def belief(self, side: Side, target_id: str) -> Belief | None:
        return self.beliefs.get((side, target_id))

    def believed(self, side: Side, target_id: str) -> dict[str, Any] | None:
        """What the side believes is there; None: it has no belief (it knows, as before item 28)."""
        b = self.beliefs.get((side, target_id))
        return dict(b.seen) if b is not None else None

    def held(self, side: Side, target_id: str) -> bool:
        """Struck, the result unknown, and not for long (``BDA_BLIND_H``): not to strike again yet."""
        b = self.beliefs.get((side, target_id))
        return b is not None and b.unknown and self.state.clock - b.strikes[0].t < BDA_BLIND_H * 3600

    def recon_out(self, side: Side, target_id: str) -> bool:
        """A recon flight has been over it and isn't back yet."""
        return any(s is side and tid == target_id for s, tid, *_ in self.films)

    def unknown(self, side: Side) -> list[Belief]:
        """The side's struck targets with the result unknown, oldest strike first."""
        return sorted((b for b in self.beliefs.values() if b.side is side and b.unknown),
                      key=lambda b: (b.strikes[0].t, b.target_id))
