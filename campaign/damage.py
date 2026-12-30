"""Lasting damage (backlog item 15): bridges and the buildings of industrial sites (factories,
refineries, power plants, substations, fuel depots, dams) destroyed stay destroyed until repaired.

**What's kept:** each objective's ``ObjectiveState.feature_damage`` (feature id -> 0 whole .. 1
destroyed). A bridge has one feature, its span; a site has its main buildings (the theater's
``Feature``s, each a DCS map object by its id). A feature destroyed in DCS (the bridge's
``scenery_destroyed``) is put at 1; an AI strike out of DCS does the same (campaign/air_war.py
``_bomb_bridge``, ``_bomb_site``). Damage is repaired by the hour (``REPAIR_H``, by the
objective's type; ``repair``): a feature counts as destroyed until it's back to 0.

**What it does:** a bridge down cuts the road links over it (campaign/ground_war.py
``Graph.set_cut``): formations go round, or can't get there; one on a cut road turns back. A
site's damage is its ``ObjectiveState.function`` down: fewer new vehicles, less fuel for the airfields,
slower runway repairs (campaign/industry.py).

**In DCS:** the map's objects come back whole in each mission, so those still destroyed are blown
up again when a player is first within the bubble's ground spawn distance of them (once a
mission, nearest first, in the background): small blasts first, bigger for those still standing
(``BLAST_KG``), so DCS shows its own wreck with as little else hit as can be. Our own blasts'
kills aren't counted (``quiet``).

**Runways:** an airbase's runway damage (AI strikes: campaign/air_war.py) shows as craters, set
off the same way (``craters``): more of them the worse it is, the same ones each mission, fewer as
it's repaired. The first are all on one side of the centre line, so a runway that's still partly
open can be used down the other; a badly damaged one has them down the middle too. None is set off
close to an aircraft, vehicle or static. **Bombs in DCS** (a player's or an AI jet's) that land on a
runway damage it by their explosive (``bomb_damage``; the bridge's ``impact``). The next mission's
craters are the usual ones for that much damage, not where the bombs fell.

A campaign flight's kill there is a strike on the objective for its side's intel.
"""
from __future__ import annotations

import asyncio
import logging
import math
import random
import time
from typing import TYPE_CHECKING, Any

from . import industry
from .bridge import BridgeError
from .bubble import BubbleConfig, nearest
from .model import CampaignState, Feature, Flight, ObjectiveDef, ObjectiveType, Pos, Side
from .protocol import PREFIX_FLIGHT, as_list, parse_dcs_name

if TYPE_CHECKING:
    from .server import Engine

log = logging.getLogger("campaign")

# Damage repaired per hour, by the objective's type (a feature at 1 is back in 1/rate hours).
# Airbases' runways: campaign/air_war.py RUNWAY_REPAIR_H.
REPAIR_H: dict[ObjectiveType, float] = {
    ObjectiveType.BRIDGE: 1 / 48,        # two days: a temporary bridge, or the span patched
    ObjectiveType.SUBSTATION: 1 / 48,
    ObjectiveType.FUEL_DEPOT: 1 / 96,
    ObjectiveType.FACTORY: 1 / 96,
    ObjectiveType.REFINERY: 1 / 96,
    ObjectiveType.POWER_PLANT: 1 / 96,
    ObjectiveType.DAM: 1 / 240,
}
LASTING = frozenset(REPAIR_H)            # the objectives whose damage is shown in DCS

SHOWN = LASTING | {ObjectiveType.AIRBASE}   # and airbases' runways, as craters

# The blasts that put a destroyed map object back down, smallest first (kg). 250 kg dropped
# a two-lane road bridge (the crater probe, 2026-12-22); the rest are for bigger ones.
BLAST_KG = {"building": (25.0, 75.0, 200.0, 500.0), "bridge": (250.0, 500.0, 1000.0, 2000.0, 4000.0)}
BLAST_WAIT_S = 2.0       # after a round of blasts, before looking at what's still standing
QUIET_S = 10.0           # kills this soon after our own blasts are theirs, not a player's
SEARCH_M = {"building": 1500.0, "bridge": 150.0}   # how far from the objective's middle its objects are looked for

# Craters on a damaged runway: 250 kg each (seen 2026-12-22: visible, and they rock a jet taking off).
CRATERS = 6              # on a runway that's closed (damage 1)
CRATERS_ASIDE = 4        # the first this many are beside the centre line, all on one side; the rest on it
CRATER_ASIDE = 0.15      # of the runway's width from the centre line (0.3 was out of the way: Run 82)
CRATER_KG = 250.0
CRATER_CLEAR_M = 150.0         # none this close to a unit (an aircraft taxiing, a guard)
CRATER_CLEAR_STATIC_M = 60.0   # nor to a static
CRATER_TRIES, CRATER_WAIT_S = 3, 10.0   # those left out for that are tried again

# A bomb on a runway in DCS: its damage grows with its explosive. A Mk-82 does 0.1, a Mk-84 about 0.25
# (an AI strike out of DCS: 0.15 an aircraft); those made for runways twice that.
BOMB_DAMAGE, BOMB_KG, BOMB_POWER, BOMB_MAX = 0.1, 90.0, 0.6, 0.5
RUNWAY_BOMBS = ("durandal", "blu-107", "blu_107", "betab")
RUNWAY_EDGE_M = 5.0      # a hit this far off its edge still counts
ATTACK_S = 6.0           # no more hits for this long: the attack is over, and in the news


def crater_slots(damage: float, key: str) -> list[tuple[float, float]]:
    """A runway's craters for its damage (0..1): each (along, across), the share of the runway's
    length from its middle and of its width from the centre line. ``key`` picks them: the same runway
    has the same ones, the first few of them when it's partly repaired."""
    rng = random.Random(key)
    side = rng.choice((-1, 1)) * CRATER_ASIDE
    slots = list(range(CRATERS))
    rng.shuffle(slots)
    out = [(-0.4 + 0.8 * (slot + rng.uniform(0.2, 0.8)) / CRATERS, side if i < CRATERS_ASIDE else 0.0)
           for i, slot in enumerate(slots)]
    return out[:max(0, math.ceil(min(damage, 1.0) * CRATERS - 1e-9))]


def craters(rw: dict[str, Any], damage: float, key: str) -> list[Pos]:
    """Where a runway's craters are (``rw``: DCS's runway: pos, course, length, width), for its
    damage (0..1): ``crater_slots`` on the ground."""
    p, course, length = rw.get("pos"), rw.get("course"), float(rw.get("length") or 0)
    if not isinstance(p, dict) or not isinstance(course, (int, float)) or length <= 0 or damage <= 0:
        return []
    ux, uy = math.cos(-course), math.sin(-course)   # DCS's course is the negative of the true heading
    width = float(rw.get("width") or 45)
    return [Pos(p["x"] + ux * a * length - uy * c * width, p["y"] + uy * a * length + ux * c * width)
            for a, c in crater_slots(damage, key)]


def bomb_damage(weapon: str, kg: float) -> float:
    """How much of a runway a bomb puts out, by its explosive."""
    k = 2.0 if any(w in weapon.lower() for w in RUNWAY_BOMBS) else 1.0
    return min(BOMB_MAX, k * BOMB_DAMAGE * (max(kg, 0.0) / BOMB_KG) ** BOMB_POWER)


def on_runway(rw: dict[str, Any], at: Pos) -> bool:
    """Is ``at`` on the runway (``rw``: DCS's, as ``craters``)?"""
    p, course, length = rw.get("pos"), rw.get("course"), float(rw.get("length") or 0)
    if not isinstance(p, dict) or not isinstance(course, (int, float)) or length <= 0:
        return False
    ux, uy = math.cos(-course), math.sin(-course)
    dx, dy = at.x - p["x"], at.y - p["y"]
    return (abs(dx * ux + dy * uy) <= length / 2 + RUNWAY_EDGE_M
            and abs(dy * ux - dx * uy) <= float(rw.get("width") or 45) / 2 + RUNWAY_EDGE_M)


def down(os_: Any, feat: Feature) -> bool:
    return os_.feature_damage.get(feat.id, 0.0) > 0


def cut_bridges(state: CampaignState, objs: dict[str, ObjectiveDef]) -> set[str]:
    """The bridges that are down (their span not yet repaired)."""
    return {oid for oid, os_ in state.objectives.items()
            if oid in objs and objs[oid].type is ObjectiveType.BRIDGE and os_.feature_damage.get("span", 0.0) > 0}


def repair(state: CampaignState, objs: dict[str, ObjectiveDef], hours: float = 1.0, default: float = 0.0) -> list[str]:
    """An hour's repairs (``default``: the rate for objectives not in REPAIR_H, runways, with power:
    campaign/industry.py).
    Returns the objectives that were damaged and are now whole."""
    whole = []
    for oid, os_ in state.objectives.items():
        if not os_.feature_damage:
            continue
        o = objs.get(oid)
        rate = REPAIR_H.get(o.type) if o is not None else default
        if rate is None:
            rate = default * industry.power(state, objs, oid)
        for k in list(os_.feature_damage):
            os_.feature_damage[k] = max(0.0, os_.feature_damage[k] - rate * hours)
            if os_.feature_damage[k] < 1e-9:   # whole (not a rounding error short of it)
                del os_.feature_damage[k]
        if not os_.feature_damage:
            whole.append(oid)
    return whole


def destroy(state: CampaignState, objs: dict[str, ObjectiveDef], oid: str, feat_id: str) -> bool:
    """A feature destroyed (or again: its repair starts over). True if it was standing."""
    os_ = state.objectives.get(oid)
    if os_ is None:
        return False
    was = os_.feature_damage.get(feat_id, 0.0) > 0
    os_.feature_damage[feat_id] = 1.0
    return not was


def kind(o: ObjectiveDef) -> str:
    return "bridge" if o.type is ObjectiveType.BRIDGE else "building"


def what_happened(o: ObjectiveDef, os_: Any) -> str:
    """The news: ``Bridge 1234 destroyed: the road over it is cut`` or ``Cement works: 30% destroyed``."""
    if o.type is ObjectiveType.BRIDGE:
        return f"{o.name} destroyed: the road over it is cut"
    return f"{o.name}: {100 * (1 - os_.function(o)):.0f}% destroyed"


def hit_news(e: Any, owner: Side, text: str) -> None:
    """News of damage done in DCS to something of ``owner``'s. The enemy's is only logged: the players
    learn it from a debrief or recon (campaign/intel.py), unless the server's in god view."""
    roster = getattr(e, "roster", None)
    if owner is getattr(roster, "side", Side.BLUE) or getattr(roster, "god_view", False):
        e.news(text)
    else:
        log.info("NEWS held back (the enemy's): %s", text)


class Damage:
    """Session system: destroyed map objects recorded, and put back down in DCS near players."""

    def __init__(self, engine: "Engine") -> None:
        self.e = engine
        self._index: dict[str, tuple[str, Feature]] | None = None
        self.done: set[str] = set()          # objectives put back down this mission
        self.pos: dict[str, Pos] = {}        # a map object's position, once DCS has found it
        self.quiet: dict[str, float] = {}    # objective -> until when kills there are our blasts'
        self.task: asyncio.Task | None = None
        self.attacks: dict[tuple[str, str], list[float]] = {}   # (airbase, by whom) -> [bombs on its runway, last]

    @property
    def st(self) -> CampaignState:
        return self.e.state

    @property
    def objs(self) -> dict[str, ObjectiveDef]:
        sc = getattr(self.e, "scenario", None)
        return sc.theater.objectives if sc is not None else {}

    @property
    def cfg(self) -> BubbleConfig:
        return getattr(self.e.settings, "bubble", None) or BubbleConfig()

    def index(self) -> dict[str, tuple[str, Feature]]:
        """Map object id -> (objective, feature), for the objectives whose damage lasts."""
        if self._index is None:
            self._index = {f.dcs_ref: (oid, f) for oid, o in self.objs.items() if o.type in LASTING
                           for f in o.features if f.dcs_ref}
        return self._index

    def players_near(self) -> list[Any]:
        bubble = getattr(self.e, "air_bubble", None)
        return list(getattr(bubble, "observers", None) or [])

    async def on_mission(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
        self.task, self.done = None, set()

    async def tick(self) -> None:
        self.attacks_over()
        if self.task is not None and not self.task.done():
            return
        players = self.players_near()
        if not players:
            return
        todo = []
        for oid, os_ in self.st.objectives.items():
            o = self.objs.get(oid)
            if oid in self.done or o is None or o.type not in SHOWN or not os_.feature_damage:
                continue
            d = nearest(o.pos, players)
            if d <= self.cfg.ground_spawn:
                todo.append((d, oid))
        if todo:
            _, oid = min(todo)
            self.done.add(oid)
            airbase = self.objs[oid].type is ObjectiveType.AIRBASE
            self.task = asyncio.create_task(self.crater(oid) if airbase else self.put_back(oid))

    def runways(self, o: ObjectiveDef) -> dict[str, dict[str, Any]]:
        """DCS's runways there, by name (a ``Feature.dcs_ref``)."""
        ab = (getattr(self.e, "airbases", None) or {}).get(o.dcs_airbase or o.name) or {}
        return {str(r.get("name")): r for r in as_list(ab.get("runways")) if isinstance(r, dict)}

    async def crater(self, oid: str) -> None:
        """An airbase's damaged runways cratered (``craters``)."""
        o, os_ = self.objs[oid], self.st.objectives[oid]
        rws = self.runways(o)
        left = [p for f in o.features if f.dcs_ref in rws
                for p in craters(rws[f.dcs_ref], os_.feature_damage.get(f.id, 0.0), f"{oid}/{f.id}")]
        if not left:
            return   # a dirt strip or helipad: DCS has no runway there
        n = len(left)
        for i in range(CRATER_TRIES):
            if i:
                await asyncio.sleep(CRATER_WAIT_S)
            res = await self.call("crater", {"points": [{"x": p.x, "y": p.y} for p in left], "power": CRATER_KG,
                                             "clear": CRATER_CLEAR_M, "clear_static": CRATER_CLEAR_STATIC_M})
            if res is None:
                break
            left = [left[int(k) - 1] for k in as_list(res.get("blocked"))]
            if not left:
                break
        log.info("DAMAGE %s: runway %.0f%% down, %d of %d craters%s", o.name, 100 * (1 - os_.function(o)),
                 n - len(left), n, f" ({len(left)} left out: something close by, or DCS didn't answer)" if left else "")

    async def put_back(self, oid: str) -> None:
        """Blow up again what's still destroyed at ``oid``: small blasts first, bigger for those
        still standing."""
        o, os_ = self.objs[oid], self.st.objectives[oid]
        k = kind(o)
        feats = [f for f in o.features if f.dcs_ref and down(os_, f)]
        self.quiet[oid] = float("inf")
        try:
            left = []
            for f in feats:   # where each is, and whether it's standing
                res = await self.look(f.dcs_ref, self.pos.get(f.dcs_ref) or o.pos,
                                      30.0 if f.dcs_ref in self.pos else SEARCH_M[k])
                if res is None:
                    log.warning("DAMAGE %s: its %s (%s) not found in DCS", o.name, f.id, f.dcs_ref)
                elif res[1]:
                    left.append(f)
            for kg in BLAST_KG[k]:
                if not left:
                    break
                for f in left:
                    await self.call("destroy_scenery", {"id": f.dcs_ref, "pos": self.xy(f), "how": "explode",
                                                        "power": kg, "radius": 30})
                await asyncio.sleep(BLAST_WAIT_S)
                standing = []
                for f in left:
                    res = await self.look(f.dcs_ref, self.pos[f.dcs_ref], 30.0)
                    if res is not None and res[1]:
                        standing.append(f)
                left = standing
            log.info("DAMAGE %s: %d of %d destroyed put back down%s", o.name, len(feats) - len(left), len(feats),
                     f" ({len(left)} still standing after {BLAST_KG[k][-1]:.0f} kg)" if left else "")
        finally:
            self.quiet[oid] = time.monotonic() + QUIET_S

    def xy(self, f: Feature) -> dict[str, float]:
        p = self.pos[f.dcs_ref]
        return {"x": p.x, "y": p.y}

    async def call(self, op: str, data: dict[str, Any]) -> dict[str, Any] | None:
        try:
            res = await self.e.mission_call(op, data)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DAMAGE %s %s: %s", op, data.get("id"), e)
            return None
        return res if isinstance(res, dict) else None

    async def look(self, ref: str, near: Pos, radius: float) -> tuple[Pos, bool] | None:
        """Where map object ``ref`` is, and whether it's standing; None if DCS can't find it."""
        res = await self.call("destroy_scenery", {"id": ref, "pos": {"x": near.x, "y": near.y}, "how": "none",
                                                  "radius": radius})
        if not res or not res.get("found"):
            return None
        if "x" in res:
            self.pos[ref] = Pos(float(res["x"]), float(res["y"]))
        else:
            self.pos.setdefault(ref, near)
        life = res.get("life_before")
        return self.pos[ref], life is None or life > 0

    def on_event(self, data: dict[str, Any]) -> None:
        kind_ = data.get("kind")
        if kind_ == "kill":
            hit = self.index().get(str((data.get("victim") or {}).get("name") or ""))
            if hit is not None:
                self.struck(hit[0], data.get("killer"))
        elif kind_ == "impact":
            self.impact(data)
        elif kind_ == "scenery_destroyed":
            ref = str((data.get("object") or {}).get("name") or "")
            hit = self.index().get(ref)
            if hit is None:
                return
            oid, feat = hit
            if time.monotonic() < self.quiet.get(oid, 0.0):
                return   # our own blasts
            o, os_ = self.objs[oid], self.st.objectives.get(oid)
            if os_ is None:
                return
            if not os_.feature_damage:
                self.done.add(oid)   # nothing from before to put back; it's already down in this mission
            intel = getattr(getattr(self.e, "roster", None), "intel", None)
            if intel is not None and os_.owner in (Side.BLUE, Side.RED):   # before the damage; DCS may not say whose hit
                intel.hit(Side.RED if os_.owner is Side.BLUE else Side.BLUE, oid)
            fresh = destroy(self.st, self.objs, oid, feat.id)
            log.info("DAMAGE %s's %s (%s) destroyed%s", o.name, feat.id, ref, "" if fresh else " again")
            if fresh:
                hit_news(self.e, os_.owner, what_happened(o, os_))

    def flight_of(self, unit: dict[str, Any] | None) -> Flight | None:
        """The campaign flight an aircraft in an event belongs to."""
        p = parse_dcs_name((unit or {}).get("name"))
        return self.st.flights.get(p.model_id) if p is not None and p.prefix == PREFIX_FLIGHT else None

    def struck(self, oid: str, by: dict[str, Any] | None) -> None:
        """A campaign flight's hit there: a strike on the objective for its side's intel. Before the
        damage is done, if it can be: what the side knew is taken then."""
        f = self.flight_of(by)
        intel = getattr(getattr(self.e, "roster", None), "intel", None)
        sq = self.st.squadrons.get(f.squadron_id) if f is not None else None
        os_ = self.st.objectives.get(oid)
        if intel is None or sq is None or os_ is None or sq.side is os_.owner:
            return
        s = intel.strike(sq.side, oid, f.id, f.callsign or f.id)
        if s is not None:
            s.hits = True

    def impact(self, data: dict[str, Any]) -> None:
        """A bomb landed by an airfield: damage, if it's on a runway."""
        p = data.get("pos") or {}
        if "x" not in p or "y" not in p:
            return
        at, weapon = Pos(float(p["x"]), float(p["y"])), str(data.get("weapon") or "")
        for oid, os_ in self.st.objectives.items():
            o = self.objs.get(oid)
            if o is None or o.type is not ObjectiveType.AIRBASE:
                continue
            rws = self.runways(o)
            hit = [ft for ft in o.features if ft.dcs_ref in rws and on_runway(rws[ft.dcs_ref], at)]
            if not hit:
                continue
            self.struck(oid, data.get("shooter"))
            if not os_.feature_damage:
                self.done.add(oid)   # its craters are the real ones, this mission
            for ft in hit:
                os_.feature_damage[ft.id] = min(1.0, os_.feature_damage.get(ft.id, 0.0)
                                                + bomb_damage(weapon, float(data.get("explosive") or 0)))
            f = self.flight_of(data.get("shooter"))
            who = (f.callsign or f.id) if f is not None else str((data.get("shooter") or {}).get("player") or "")
            log.info("DAMAGE %s on %s's runway (%s): %.0f%% down", weapon, o.name, who or "?",
                     100 * (1 - os_.function(o)))
            a = self.attacks.setdefault((oid, who), [0, 0.0])
            a[0], a[1] = a[0] + 1, time.monotonic()
            return

    def runway_h(self, oid: str) -> float:
        """Hours until all of an airbase's runways are whole again."""
        from .air_war import RUNWAY_REPAIR_H
        o, os_ = self.objs[oid], self.st.objectives[oid]
        worst = max((os_.feature_damage.get(f.id, 0.0) for f in o.features), default=0.0)
        return worst / (RUNWAY_REPAIR_H * industry.power(self.st, self.objs, oid))

    def attacks_over(self) -> None:
        """The news of each attack on a runway, once its last bomb is down."""
        for (oid, who), (n, last) in list(self.attacks.items()):
            if time.monotonic() - last < ATTACK_S:
                continue
            del self.attacks[(oid, who)]
            o, os_ = self.objs[oid], self.st.objectives[oid]
            hit_news(self.e, os_.owner, f"{o.name}'s runway hit by {int(n)} bomb{'' if n == 1 else 's'}"
                     + (f" from {who}" if who else "") + f": {100 * (1 - os_.function(o)):.0f}% down, "
                     f"fully repaired in about {self.runway_h(oid):.0f} h")
