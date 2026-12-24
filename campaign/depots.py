"""Supply depots you can see (backlog item 44): each army depot near players (a ``DEPOT``
objective: the map's military bases) has its yard laid round it as statics of the side holding
it: rows of containers, a fuel farm, an ammunition dump, a truck park, guard posts.

**Its stock counts** (``STOCK``: the containers, the fuel tanks and pens, the ammunition dumps and
bunkers, the trucks). A depot's stock is its ``ObjectiveState.stores["supply"]`` short (0: full):
the ground war resupplies the formations round it less well while it's short
(campaign/ground_war.py ``supplier``), and it restocks by itself (campaign/air_war.py,
``STORES_RESTOCK_H``). Laid, as many of its stock as it's short of are wrecks (DCS's ``dead``):
those destroyed in DCS first (``ObjectiveState.wrecks``), then others by the seed. One destroyed
in DCS is 1/N of the stock gone (N: the yard's whole stock), and a campaign flight's kill there a
strike on the depot for its side's intel (struck, result unknown). AI strikes out of DCS take
their share of the stock too (campaign/air_war.py ``_bomb_depot``).

**When:** while a player is within the bubble's ground spawn distance of it; gone once every
player is past the despawn distance, or when it changes hands. Laid one at a time, nearest a
player first, in the background.

**Where:** the yard's pieces (``PIECES``, the biggest first) on rings round the depot's middle,
each clear of the others and checked by DCS (``clear_spots``: no road, building, unit, water or
slope), facing the middle (the guard posts face out). A piece that finds no clear ground in
``TRIES`` checks is left out.

Statics are named ``st:depot_<objective id>_<n>#<k>``.
"""
from __future__ import annotations

import asyncio
import logging
import math
import random
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from . import airfield_works as aw
from . import variety
from .airfield_works import BIG_NETS, CARGO, Part, box_wall, lay
from .bridge import BridgeError
from .bubble import BubbleConfig, nearest
from .catalog import COUNTRY_FOR_SIDE
from .damage import hit_news
from .ground_war import DEPOT_STORE
from .model import ObjectiveType, Pos, Side
from .protocol import PREFIX_FLIGHT, PREFIX_STATIC, as_list, parse_dcs_name, unit_name

if TYPE_CHECKING:
    from .server import Engine

log = logging.getLogger("campaign")

# Where pieces are tried, round the depot's middle: out to 560 m, as a real base is crowded with
# buildings and roads (Run 80: Netafim got 2 of 8 pieces with rings to 290 m and 6 checks each).
RINGS_M = (0.0, 110.0, 200.0, 290.0, 380.0, 470.0, 560.0)
PIECE_GAP_M = 15.0                     # pieces keep this far apart
TRIES = 12                             # ground checks a piece gets before it's left out...
TRIES_PER_RING = 2                     # ...at most this many on each ring, so it gets out to the open ground
CHECK_MOVE_M = 100.0                   # DCS may move a piece this far to clear ground

# What counts as the depot's stock (see the module docstring).
STOCK = frozenset(aw.STOCK["fuel"] | aw.STOCK["ammo"] | {"Container_20ft", "Container_40ft", "M 818", "Ural-375",
                                                          "M978 HEMTT Tanker", "r11_volvo", "ATZ-10"})


def _container_yard() -> list[Part]:
    """Two rows of containers behind T-walls (4 x 3 sections), crates under a net in front, a
    truck at the gate."""
    parts, d, w, _ = box_wall(aw.TWALLS[0], 4, 3)
    f = d / 2
    parts += [Part(("Container_40ft",), -6, r, 90) for r in (-6, 7)]
    parts += [Part(("Container_20ft",), 2, r, 0) for r in (-12, -8, -4)]
    parts += [Part(("Container_20ft",), 2, r, 0, chance=0.8) for r in (4, 8, 12)]
    parts += [Part(("@truck",), f + 8, -6, 90), Part(("@soldier",), f + 3, 5, 0)]
    return parts


def _crate_stacks() -> list[Part]:
    """Crates and ammunition boxes in stacks under two big nets, a forklift (the bomb lift), a car."""
    parts = [Part(BIG_NETS, 0, r, 90) for r in (-9, 9)]
    parts += [Part(CARGO, fw, r + dr) for r in (-9, 9) for fw in (-3, 0, 3) for dr in (-4, -1.5, 1.5, 4)]
    parts += [Part(("ammo_cargo",), 6.5, r) for r in (-9, 9)]
    parts += [Part(("MJ-1_01",), 10, -3, 90), Part(("@car",), 10, 6, 0), Part(("@soldier",), 9, 0, 20)]
    return parts


def _truck_park() -> list[Part]:
    """Two rows of trucks, nose out, with fuel trucks at the end."""
    parts = [Part(("@truck",), 6, r, 0) for r in (-12, -7.5, -3, 1.5, 6)]
    parts += [Part(("@truck",), -8, r, 180, chance=0.8) for r in (-12, -7.5, -3)]
    parts += [Part(("@fueller",), -8, r, 180) for r in (1.5, 6)]
    parts += [Part(("@soldier",), 14, -4, 0), Part(("Oil Barrel",), -8, 11), Part(("Oil Barrel",), -8, 12)]
    return parts


@dataclass(frozen=True)
class Piece:
    name: str
    radius: float
    variants: tuple[Callable[[], list[Part]], ...]
    outward: bool = False      # faces away from the middle (a guard post)


PIECES = (
    Piece("fuel farm", aw.KINDS["fuel farm"].radius, aw.KINDS["fuel farm"].variants),
    Piece("container yard", 28.0, (_container_yard,)),
    Piece("ammunition dump", aw.KINDS["ammunition dump"].radius, aw.KINDS["ammunition dump"].variants),
    Piece("crate stacks", 20.0, (_crate_stacks,)),
    Piece("truck park", 20.0, (_truck_park,)),
    Piece("container yard", 28.0, (_container_yard,)),
    Piece("guard post", aw.KINDS["guard tower"].radius, aw.KINDS["guard tower"].variants, outward=True),
    Piece("guard post", aw.KINDS["guard tower"].radius, aw.KINDS["guard tower"].variants, outward=True),
)


def candidates(centre: Pos, seed: str, key: str) -> list[Pos]:
    """Where pieces are tried: the middle, then round each ring (8, 12, 16, ... places), each
    ring turned by the seed."""
    rng = variety.rng(seed, f"depot-rings:{key}")
    out = []
    for i, r in enumerate(RINGS_M):
        n = 1 if r == 0 else 4 + 4 * i
        start = rng.uniform(0, 2 * math.pi)
        out += [Pos(centre.x + r * math.cos(start + 2 * math.pi * k / n), centre.y + r * math.sin(start + 2 * math.pi * k / n))
                for k in range(n)]
    return out


def ring_of(centre: Pos, p: Pos) -> int:
    """Which of RINGS_M a candidate is on."""
    d = math.hypot(p.x - centre.x, p.y - centre.y)
    return min(range(len(RINGS_M)), key=lambda i: abs(RINGS_M[i] - d))


def shown_dead(names: list[str], short: float, wrecks: list[str], key: str) -> set[str]:
    """Of the stock's statics (``names``), those to lay as wrecks: as many as the depot is
    ``short`` of, those destroyed before first, then others by the depot."""
    k = max(0, min(len(names), round(max(0.0, min(1.0, short)) * len(names))))
    first = [n for n in wrecks if n in set(names)]
    rest = [n for n in names if n not in set(first)]
    random.Random(f"{key}:supply").shuffle(rest)
    return set((first + rest)[:k])


@dataclass
class Yard:
    """A depot's yard in DCS now."""
    oid: str
    side: Side
    names: dict[str, str] = field(default_factory=dict)   # static name -> its type
    stock: list[str] = field(default_factory=list)        # the stock's statics, laid whole or wrecked
    hit: set[str] = field(default_factory=set)


class Depots:
    """Owned by the Session, beside the camps (see the module docstring)."""

    def __init__(self, engine: Engine) -> None:
        self.e = engine
        self.yards: dict[str, Yard] = {}      # objective id -> its yard in DCS
        self.task: asyncio.Task | None = None

    @property
    def st(self):
        return self.e.state

    @property
    def on(self) -> bool:
        return bool(getattr(self.e.settings.server, "depot_yards", False))

    @property
    def cfg(self) -> BubbleConfig:
        return getattr(self.e.settings, "bubble", None) or BubbleConfig()

    def players_near(self) -> list[Any]:
        bubble = getattr(self.e, "air_bubble", None)
        return list(getattr(bubble, "observers", None) or [])

    def depots(self) -> list[tuple[str, Side, Pos]]:
        th = self.e.scenario.theater if getattr(self.e, "scenario", None) is not None else None
        if th is None:
            return []
        out = []
        for oid, o in th.objectives.items():
            os_ = self.st.objectives.get(oid)
            if o.type is ObjectiveType.DEPOT and os_ is not None and os_.owner in (Side.BLUE, Side.RED):
                out.append((oid, os_.owner, o.pos))
        return out

    async def on_mission(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
        self.task = None
        self.yards = {}

    async def tick(self) -> None:
        if not self.on:
            return
        players = self.players_near()
        held = {oid: (side, pos) for oid, side, pos in self.depots()}
        for oid in list(self.yards):
            got = held.get(oid)
            if got is None or got[0] is not self.yards[oid].side:
                await self.remove(oid, "it changed hands")
            elif nearest(got[1], players) > self.cfg.ground_despawn:
                await self.remove(oid, "nobody near")
        if self.task is not None and not self.task.done():
            return
        todo = [(nearest(pos, players), oid) for oid, (side, pos) in held.items()
                if oid not in self.yards and nearest(pos, players) <= self.cfg.ground_spawn]
        if todo:
            _, oid = min(todo)
            self.yards[oid] = Yard(oid, held[oid][0])   # taken now: the next tick leaves it be
            self.task = asyncio.create_task(self.lay(oid, held[oid][1]))

    async def lay(self, oid: str, centre: Pos) -> None:
        yard = self.yards.get(oid)
        if yard is None:
            return
        seed = self.st.seed or "1"
        rng = variety.rng(seed, f"depot:{oid}")
        spots = candidates(centre, seed, oid)
        placed: list[tuple[Pos, float]] = []
        laid: list[tuple[int, list]] = []
        for i, piece in enumerate(PIECES, 1):
            tries, on_ring = 0, [0] * len(RINGS_M)
            for want in spots:
                if tries >= TRIES:
                    break
                ring = ring_of(centre, want)
                if on_ring[ring] >= TRIES_PER_RING or \
                        any(math.hypot(want.x - p.x, want.y - p.y) < piece.radius + r + PIECE_GAP_M for p, r in placed):
                    continue
                tries += 1
                on_ring[ring] += 1
                at = await self.clear(want, piece.radius)
                if self.yards.get(oid) is not yard:
                    return   # gone meanwhile
                if at is None or any(math.hypot(at.x - p.x, at.y - p.y) < piece.radius + r + PIECE_GAP_M
                                     for p, r in placed):
                    continue
                placed.append((at, piece.radius))
                inward = math.atan2(centre.y - at.y, centre.x - at.x) if math.hypot(centre.x - at.x, centre.y - at.y) > 1 \
                    else rng.uniform(0, 2 * math.pi)
                heading = (inward + math.pi) % (2 * math.pi) if piece.outward else inward
                variant = piece.variants[rng.randrange(len(piece.variants))]
                laid.append((i, lay(variant(), at, heading, yard.side, rng)))
                break
        stock = [unit_name(PREFIX_STATIC, f"depot_{oid}_{i}", k) for i, items in laid
                 for k, it in enumerate(items, 1) if it.type in STOCK]
        os_ = self.st.objectives.get(oid)
        dead = shown_dead(stock, os_.stores.get(DEPOT_STORE, 0.0) if os_ else 0.0, os_.wrecks if os_ else [], oid)
        yard.stock = stock
        country = COUNTRY_FOR_SIDE[yard.side]
        for i, items in laid:
            for k, it in enumerate(items, 1):
                if self.yards.get(oid) is not yard:
                    return
                name = unit_name(PREFIX_STATIC, f"depot_{oid}_{i}", k)
                st = {"name": name, "type": it.type, "category": it.category, "x": it.pos.x, "y": it.pos.y,
                      "heading": it.heading}
                if name in dead:
                    st["dead"] = True
                try:
                    await self.e.mission_call("spawn_static", {"country": country, "static": st})
                    yard.names[name] = it.type
                except (BridgeError, asyncio.TimeoutError) as e:
                    log.warning("DEPOT %s (%s): %s", name, it.type, e)
        name = self.e.scenario.theater.objectives[oid].name
        log.info("DEPOT %s (%s): %d of %d pieces, %d statics, %d of %d stock wrecked", name, yard.side.name.lower(),
                 len(laid), len(PIECES), len(yard.names), len(dead), len(stock))

    async def clear(self, want: Pos, radius: float) -> Pos | None:
        try:
            res = await self.e.mission_call("query", {"what": "clear_spots", "no_roads": True, "radius": radius * 0.8,
                                                      "points": [{"x": want.x, "y": want.y}], "spacing": 1,
                                                      "max": CHECK_MOVE_M}, timeout=60)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("DEPOT ground check: %s", e)
            return want
        spot = (as_list((res or {}).get("spots")) or [{"none": True}])[0]
        if not isinstance(spot, dict) or spot.get("none") or "x" not in spot:
            return None
        return Pos(float(spot["x"]), float(spot["y"]))

    async def remove(self, oid: str, why: str) -> None:
        yard = self.yards.pop(oid, None)
        if yard is None:
            return
        for name in yard.names:
            try:
                await self.e.mission_call("remove_static", {"name": name})
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("DEPOT removing %s: %s", name, e)
        if yard.names:
            log.info("DEPOT %s: %s, its yard goes (%d statics)", oid, why, len(yard.names))

    # ----- hits -----

    def yard_of(self, name: str) -> Yard | None:
        return next((y for y in self.yards.values() if name in y.names), None)

    def on_event(self, data: dict[str, Any]) -> None:
        """A yard's stock destroyed: 1/N of the depot's stock gone; a campaign flight's kill there,
        a strike on the depot for its side."""
        kind = data.get("kind")
        if kind == "kill":
            self.struck(data)
            return
        if kind != "unit_killed":
            return
        name = str((data.get("unit") or {}).get("name") or "")
        yard = self.yard_of(name) if name.startswith(f"{PREFIX_STATIC}:depot_") else None
        if yard is None or name in yard.hit:
            return
        yard.hit.add(name)
        os_ = self.st.objectives.get(yard.oid)
        if os_ is None or name not in yard.stock or name in os_.wrecks:
            return
        os_.wrecks.append(name)
        before = os_.stores.get(DEPOT_STORE, 0.0)
        os_.stores[DEPOT_STORE] = min(1.0, before + 1 / len(yard.stock))
        depot = self.e.scenario.theater.objectives[yard.oid].name
        log.info("DEPOT %s's %s destroyed: %.0f%% of its stock gone", depot, yard.names[name],
                 100 * os_.stores[DEPOT_STORE])
        hit_news(self.e, os_.owner, f"{depot}'s stores hit: {100 * os_.stores[DEPOT_STORE]:.0f}% of its stock gone")

    def struck(self, data: dict[str, Any]) -> None:
        name = str((data.get("victim") or {}).get("name") or "")
        yard = self.yard_of(name)
        killer = parse_dcs_name((data.get("killer") or {}).get("name"))
        intel = getattr(getattr(self.e, "warmap", None), "intel", None)
        if yard is None or killer is None or killer.prefix != PREFIX_FLIGHT or intel is None:
            return
        f = self.st.flights.get(killer.model_id)
        sq = self.st.squadrons.get(f.squadron_id) if f is not None else None
        if sq is None or sq.side is yard.side:
            return
        s = intel.strike(sq.side, yard.oid, f.id, f.callsign or f.id)
        if s is not None:
            s.hits = True
