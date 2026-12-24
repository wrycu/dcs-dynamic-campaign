"""Field camps (backlog item 44, its army part): each formation standing in DCS near players has
its camp behind it, as statics: tents, a command post, supply trucks, fuel and ammunition.

**Who:** manoeuvre formations (armour, mechanised, infantry, artillery) and SAM batteries
(``CAMP_ROLES``), while they're in DCS (spawned), standing (no route), with a player within the
bubble's ground spawn distance; the camp goes when the formation leaves DCS or moves off, or once
every player is past the ground despawn distance. Garrisons have none (an airbase's live in its
works, campaign/base_works.py), nor do the AAA sections.

**Where:** behind the formation, clear of its vehicles: away from the objective it's attacking;
for one deployed on its objective's edge (``GroundUnit.post``), back towards the objective's
middle; else a way picked by the campaign's seed. DCS checks the ground (``clear_spots``: no road, building, unit, water or slope);
another way is tried (half right, half left, right, left) when there's none there.

**What** (``LAYOUTS``): a few small scenes in the airfield works' terms (campaign/airfield_works.py
``Part``, laid by ``lay``), each side with its own trucks, cars and soldiers. Their faces turn to
the formation.

**Its supplies count.** The camp's stock (``STOCK``: the fuel pens, the ammunition dump, the trucks
and fuel trucks) is the formation's supply (``GroundUnit.supply``, the ground war's: a formation
short of it can't attack and fights worse): only as much is laid as it has (a formation at half
supply shows half its stock), and each one destroyed costs it 1/N of its supply (N: the full
stock). A campaign flight hitting it is a strike on the formation for its side's intel
(campaign/intel.py: struck, result unknown).

Statics are named ``st:camp_<formation id>#<n>``.
"""
from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from . import airfield_works as aw
from . import variety
from .airfield_works import BIG_NETS, CARGO, LONG_TENTS, SMALL_NETS, WIDE_TENTS, Part, lay
from .bridge import BridgeError
from .bubble import BubbleConfig, nearest, strength
from .catalog import COUNTRY_FOR_SIDE
from .damage import hit_news
from .ground_crew import Placed
from .model import GroundRole, GroundUnit, Pos, Side, SpawnState
from .protocol import PREFIX_FLIGHT, PREFIX_STATIC, as_list, parse_dcs_name, unit_name
from .wrecks import wreck_at

if TYPE_CHECKING:
    from .server import Engine

log = logging.getLogger("campaign")

CAMP_ROLES = frozenset({GroundRole.ARMOR, GroundRole.MECH, GroundRole.INFANTRY, GroundRole.ARTILLERY,
                        GroundRole.SAM})
BACK_M = 80.0            # the camp's edge this far beyond the formation's outermost vehicle
SPREAD_M = 120.0         # a formation's reach round its middle when its spots aren't known
MOVED_M = 300.0          # a formation whose middle moves this far has its camp laid again
CHECK_MOVE_M = 150.0     # DCS may move a camp this far to clear ground
TURNS = (0.0, 45.0, -45.0, 90.0, -90.0)   # the ways tried, degrees off straight back

# The camp's stock (see the module docstring): these types.
STOCK = frozenset({"FARP Fuel Depot", "FARP Ammo Dump Coating", "M 818", "Ural-375", "M978 HEMTT Tanker",
                   "r11_volvo", "ATZ-10"})


def _command_post() -> list[Part]:
    """Tents in the back, the command post and its generator in the middle, a car under a net;
    supply trucks and a fuel truck in front on the left, fuel pens and the ammunition dump on the
    right (``fwd`` is towards the formation)."""
    return [Part(WIDE_TENTS, -18, -12, 90, same="tent"), Part(WIDE_TENTS, -18, 8, 90, same="tent"),
            Part(("@cp",), 0, -14, 90), Part(("Container_generator",), 0, 0, 90),
            Part(SMALL_NETS, 0, 14, 0), Part(("@car",), 0, 14, 0),
            Part(("@truck",), 16, -21, 0), Part(("@truck",), 16, -16, 0), Part(("@fueller",), 16, -11, 0),
            Part(("FARP Fuel Depot",), 16, 4, 0), Part(("FARP Fuel Depot",), 16, 11, 0),
            Part(("FARP Ammo Dump Coating",), 15, 22, 0),
            Part(CARGO, 6, 19), Part(CARGO, 6, 20.5), Part(("ammo_cargo",), 6, 23, chance=0.7),
            Part(("Oil Barrel",), 9, 1), Part(("Oil Barrel",), 9, 1.9, chance=0.7),
            Part(("@soldier",), 8, -4, 0), Part(("@soldier",), 8, -1, 30, chance=0.7),
            Part(("@soldier",), -8, -2, 90)]


def _under_nets() -> list[Part]:
    """Dispersed: the trucks in pairs under two big nets in front, the fuel pens and the
    ammunition dump behind, long tents on the right, the command post at the back."""
    parts = [Part(BIG_NETS, 12, r, 90) for r in (-10, 10)]
    parts += [Part(("@truck",), 12, -12.3, 0), Part(("@truck",), 12, -7.7, 0),
              Part(("@fueller",), 12, 7.7, 0), Part(("@truck",), 12, 12.3, 0, chance=0.8)]
    parts += [Part(("FARP Ammo Dump Coating",), -10, -16, 0), Part(("FARP Fuel Depot",), -10, -4, 0),
              Part(("FARP Fuel Depot",), -10, 3, 0, chance=0.8),
              Part(LONG_TENTS, -8, 22, 0, same="tent"), Part(("@cp",), -24, 4, 90),
              Part(CARGO, -2, -18), Part(CARGO, -2, -16.5), Part(("Pile of Woods",), -22, -14),
              Part(("@car",), -22, 18, 90), Part(("@soldier",), 2, 0, 0), Part(("@soldier",), -16, 10, -60, chance=0.7)]
    return parts


def _battery_camp() -> list[Part]:
    """A SAM battery's: a tent and a generator, its fuel truck and a supply truck, barrels, a guard."""
    return [Part(WIDE_TENTS, -6, -6, 90), Part(("Container_generator",), -6, 9, 90),
            Part(("@fueller",), 10.5, -8, 0), Part(("@truck",), 10.5, -3, 0),
            Part(("Oil Barrel",), 5, 5), Part(("Oil Barrel",), 5, 5.9), Part(("Oil Barrel",), 5.9, 5, chance=0.6),
            Part(("@car",), 9, 10, 0, chance=0.7), Part(("@soldier",), 10, 2, 0)]


@dataclass(frozen=True)
class Layout:
    radius: float                                   # the clear ground it needs round its centre
    variants: tuple[Callable[[], list[Part]], ...]


ARMY = Layout(34.0, (_command_post, _under_nets))
BATTERY = Layout(20.0, (_battery_camp,))


def layout_for(u: GroundUnit) -> Layout:
    return BATTERY if u.role is GroundRole.SAM else ARMY


def stock_kept(items: list[Placed], supply: float, seed: str, key: str) -> tuple[list[Placed], int]:
    """The camp's items with only as much stock as its formation's ``supply`` (0 to 1), which of it
    picked by the seed; and the full stock's size."""
    stock = [i for i, it in enumerate(items) if it.type in STOCK]
    keep = max(0, min(len(stock), round(max(0.0, min(1.0, supply)) * len(stock))))
    rng = variety.rng(seed, f"camp-stock:{key}")
    order = list(stock)
    rng.shuffle(order)
    drop = set(order[keep:])
    return [it for i, it in enumerate(items) if i not in drop], len(stock)


def plan(u: GroundUnit, centre: Pos, back: float, seed: str) -> tuple[list[Placed], str]:
    """The camp of ``u`` laid at ``centre``, its front facing ``back`` + pi (radians from north,
    towards the formation): its items, and its variant's name."""
    lo = layout_for(u)
    rng = variety.rng(seed, f"camp:{u.id}")
    variant = lo.variants[rng.randrange(len(lo.variants))]
    return lay(variant(), centre, (back + math.pi) % (2 * math.pi), u.side, rng), aw.variant_name(variant)


def middle(u: GroundUnit) -> tuple[Pos, float]:
    """Where a formation stands (its spots' middle, else its position), and how far it reaches."""
    pts = u.spots if u.sited and u.spots else []
    if not pts:
        return u.pos, SPREAD_M
    c = Pos(sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts))
    return c, max(40.0, max(math.hypot(p.x - c.x, p.y - c.y) for p in pts))


def back_of(u: GroundUnit, objective: Pos | None, seed: str, attacking: Pos | None = None) -> float:
    """The way back from a formation (radians from north): away from the objective it's
    ``attacking``; from its post towards its objective's middle when it's deployed on the edge;
    else the seed's."""
    if attacking is not None:
        dx, dy = u.pos.x - attacking.x, u.pos.y - attacking.y
        if math.hypot(dx, dy) > 1:
            return math.atan2(dy, dx)
    if u.post is not None and objective is not None:
        dx, dy = objective.x - u.post.x, objective.y - u.post.y
        if math.hypot(dx, dy) > 1:
            return math.atan2(dy, dx)
    return variety.rng(seed, f"camp-way:{u.id}").uniform(0, 2 * math.pi)


@dataclass
class Camp:
    """A formation's camp in DCS now."""
    uid: str
    at: Pos                                   # the formation's middle when it was laid
    names: dict[str, str] = field(default_factory=dict)   # static name -> its type
    stock: int = 0                            # the full stock's size (N)
    centre: Pos | None = None
    hit: set[str] = field(default_factory=set)


class Camps:
    """Owned by the Session, beside the base works (see the module docstring)."""

    def __init__(self, engine: Engine) -> None:
        self.e = engine
        self.camps: dict[str, Camp] = {}      # formation id -> its camp in DCS
        self.task: asyncio.Task | None = None

    @property
    def st(self):
        return self.e.state

    @property
    def on(self) -> bool:
        return bool(getattr(self.e.settings.server, "field_camps", False))

    @property
    def cfg(self) -> BubbleConfig:
        return getattr(self.e.settings, "bubble", None) or BubbleConfig()

    def players_near(self) -> list[Any]:
        bubble = getattr(self.e, "air_bubble", None)
        return list(getattr(bubble, "observers", None) or [])

    async def on_mission(self) -> None:
        """A new mission: nothing of ours in it yet."""
        if self.task is not None and not self.task.done():
            self.task.cancel()
        self.task = None
        self.camps = {}

    def wanted(self, u: GroundUnit, players: list[Any]) -> bool:
        return (u.role in CAMP_ROLES and u.spawn is SpawnState.SPAWNED and not u.route and strength(u) > 0
                and nearest(middle(u)[0], players) <= self.cfg.ground_spawn)

    async def tick(self) -> None:
        """Camps laid for formations that want one (the nearest a player first, one at a time, in
        the background), gone for those that don't any more or have moved."""
        if not self.on:
            return
        players = self.players_near()
        far = self.cfg.ground_despawn
        for uid in list(self.camps):
            u = self.st.ground_units.get(uid)
            if u is None or u.spawn is not SpawnState.SPAWNED or u.route or strength(u) <= 0:
                await self.remove(uid, "its formation has gone or moved off")
                continue
            here, _ = middle(u)
            camp = self.camps[uid]
            if math.hypot(here.x - camp.at.x, here.y - camp.at.y) > MOVED_M:
                await self.remove(uid, "its formation has moved")
            elif nearest(here, players) > far:
                await self.remove(uid, "nobody near")
        if self.task is not None and not self.task.done():
            return
        todo = [(nearest(middle(u)[0], players), u.id) for u in self.st.ground_units.values()
                if u.id not in self.camps and self.wanted(u, players)]
        if todo:
            _, uid = min(todo)
            u = self.st.ground_units[uid]
            self.camps[uid] = Camp(uid, middle(u)[0])   # taken now: the next tick leaves it be
            self.task = asyncio.create_task(self.lay(uid))

    async def lay(self, uid: str) -> None:
        camp = self.camps.get(uid)
        u = self.st.ground_units.get(uid)
        if camp is None or u is None:
            return
        seed = self.st.seed or "1"
        here, reach = middle(u)
        objs = self.e.scenario.theater.objectives if getattr(self.e, "scenario", None) is not None else {}
        obj = objs.get(u.location_id) if u.location_id else None
        att = objs.get(u.battle) if u.battle and u.battle != u.location_id else None
        back = back_of(u, obj.pos if obj is not None else None, seed, att.pos if att is not None else None)
        lo = layout_for(u)
        centre = None
        for turn in TURNS:
            way = back + math.radians(turn)
            off = reach + BACK_M + lo.radius
            want = Pos(here.x + off * math.cos(way), here.y + off * math.sin(way))
            centre = await self.clear(want, lo.radius)
            if centre is not None:
                back = way
                break
        if self.camps.get(uid) is not camp:
            return   # gone meanwhile
        if centre is None:
            log.info("CAMP %s: no clear ground behind it, no camp", u.name)
            return
        items, _ = plan(u, centre, back, seed)
        items, camp.stock = stock_kept(items, u.supply, seed, uid)
        camp.centre = centre
        country = COUNTRY_FOR_SIDE[u.side]
        for k, it in enumerate(items, 1):
            if self.camps.get(uid) is not camp:
                return
            if wreck_at(self.st, it.type, it.pos):
                continue
            name = unit_name(PREFIX_STATIC, f"camp_{uid}", k)
            try:
                await self.e.mission_call("spawn_static", {"country": country, "static": {
                    "name": name, "type": it.type, "category": it.category, "x": it.pos.x, "y": it.pos.y,
                    "heading": it.heading}})
                camp.names[name] = it.type
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("CAMP %s (%s): %s", name, it.type, e)
        shown = sum(1 for t in camp.names.values() if t in STOCK)
        log.info("CAMP %s: %d statics, %d of %d stock (supply %.0f%%)", u.name, len(camp.names), shown,
                 camp.stock, 100 * u.supply)

    async def clear(self, want: Pos, radius: float) -> Pos | None:
        """Clear ground for a camp this big at ``want`` or within CHECK_MOVE_M (DCS's check)."""
        try:
            res = await self.e.mission_call("query", {"what": "clear_spots", "no_roads": True, "radius": radius * 0.8,
                                                      "points": [{"x": want.x, "y": want.y}], "spacing": 1,
                                                      "max": CHECK_MOVE_M}, timeout=60)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("CAMP ground check: %s", e)
            return want   # laid where planned
        spot = (as_list((res or {}).get("spots")) or [{"none": True}])[0]
        if not isinstance(spot, dict) or spot.get("none") or "x" not in spot:
            return None
        return Pos(float(spot["x"]), float(spot["y"]))

    async def remove(self, uid: str, why: str) -> None:
        camp = self.camps.pop(uid, None)
        if camp is None:
            return
        for name in camp.names:
            try:
                await self.e.mission_call("remove_static", {"name": name})
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("CAMP removing %s: %s", name, e)
        if camp.names:
            log.info("CAMP %s: %s, its camp goes (%d statics)", uid, why, len(camp.names))

    # ----- hits -----

    def camp_of(self, name: str) -> Camp | None:
        return next((c for c in self.camps.values() if name in c.names), None)

    def on_event(self, data: dict[str, Any]) -> None:
        """A camp's stock destroyed: its formation's supply down by its share; a campaign flight's
        kill there, a strike on the formation for its side."""
        kind = data.get("kind")
        if kind == "kill":
            self.struck(data)
            return
        if kind != "unit_killed":
            return
        name = str((data.get("unit") or {}).get("name") or "")
        camp = self.camp_of(name) if name.startswith(f"{PREFIX_STATIC}:camp_") else None
        if camp is None or name in camp.hit:
            return
        camp.hit.add(name)
        u = self.st.ground_units.get(camp.uid)
        t = camp.names[name]
        if u is None or t not in STOCK or camp.stock <= 0:
            return
        before = u.supply
        u.supply = max(0.0, u.supply - 1 / camp.stock)
        log.info("CAMP %s's %s destroyed: supply %.0f%% -> %.0f%%", u.name, t, 100 * before, 100 * u.supply)
        if before > 0:
            hit_news(self.e, u.side, f"{u.name}'s supplies hit: {100 * u.supply:.0f}% left")

    def struck(self, data: dict[str, Any]) -> None:
        name = str((data.get("victim") or {}).get("name") or "")
        camp = self.camp_of(name)
        killer = parse_dcs_name((data.get("killer") or {}).get("name"))
        intel = getattr(getattr(self.e, "warmap", None), "intel", None)
        if camp is None or killer is None or killer.prefix != PREFIX_FLIGHT or intel is None:
            return
        f = self.st.flights.get(killer.model_id)
        sq = self.st.squadrons.get(f.squadron_id) if f is not None else None
        u = self.st.ground_units.get(camp.uid)
        if sq is None or u is None or sq.side is u.side:
            return
        s = intel.strike(sq.side, u.id, f.id, f.callsign or f.id)
        if s is not None:
            s.hits = True
