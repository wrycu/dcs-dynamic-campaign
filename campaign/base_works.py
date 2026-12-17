"""The works at every airfield near players (backlog item 43): camps, guard towers, gun pits, the
fuel farm, the ammunition dump, the fire station, the motor pool (campaign/airfield_works.py), as
statics of the side that holds the base, so it looks like a base at war.

The same bubble as the parked aircraft (campaign/dressing.py): a base's works are laid while a
player (or one waiting at their jet) is within ``[server] parked_nm`` of it, and go once every
player is ``dressing.PARKED_OUT_M`` further off. A base that changes hands gets its new owner's.
Where they go is the campaign's (its seed) and the base's: the same each time, mission to
mission. Bases are laid one at a time, nearest a player first (each is a hundred-odd statics),
in the background: the war goes on meanwhile.

What a base is made of comes from DCS: its taxiways from DCS's files (taxinet), its parking from
the mission bridge, its buildings from a ``footprints`` query (once per base, then from the cache,
build/cache/airfield_buildings/<theatre>/<base>.json: scenery doesn't move). Each work's ground is
checked by DCS (``clear_spots``: no road, building, unit, water or slope under it), moved a little
to clear ground, or left out.

**The stores count** (asked for 2026-12-16): the fuel farm's tanks or fuel pens and the
ammunition dump's dumps or bunkers (``airfield_works.STOCK``), and the airfield's own fuel tanks
and ammunition bunkers on DCS's map (``airfield_works.SCENERY_STOCK``), are the base's stores. One
destroyed is its share of them gone (``ObjectiveState.stores``), and the base's squadrons fly fewer sorties
(``ObjectiveState.supplies``, the planner's sortie rate) until they're restocked
(``air_war.STORES_RESTOCK_H``). Anything of the works destroyed stays a wreck
(``ObjectiveState.wrecks``): laid again as one (DCS's ``dead``) while the stores are short. The
map's own come back whole in the next mission, so one destroyed before is blown up again before
the works are laid (``destroy_scenery``, ``airfield_works.SCENERY_BLAST_KG``): DCS then shows its
own wreck, the mound of a bunker. No script can spawn the map's models, whole or wrecked, and a
DCS static in its place looked nothing like it (2026-12-16). A blast also damages what's near it:
nothing of ours is there yet, and the base's own stores destroyed meanwhile by it don't count.

Statics are named ``st:works_<base>_<n>#<k>`` (the base's DCS name, spaces and odd characters as
``_``).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import airfield_works as aw
from . import model_boxes
from . import ride as plan_ride
from . import taxinet
from .bridge import BridgeError
from .bubble import nearest
from .catalog import COUNTRY_FOR_SIDE
from .dressing import NM, PARKED_OUT_M
from .ground_crew import Placed
from .model import ObjectiveType, Pos, Side
from .protocol import PREFIX_STATIC, as_list, unit_name

if TYPE_CHECKING:
    from .rides import Rides
    from .server import Engine

log = logging.getLogger("campaign")

GROUNDS_M = 4000.0      # a base's buildings are looked for this far round its middle
CHECK_MOVE_M = 60.0     # a work moves at most this far to clear ground (DCS's check), else it's left out
CACHE = Path(__file__).resolve().parent.parent / "build" / "cache" / "airfield_buildings"


@dataclass
class Laid:
    """A base's works in DCS now."""
    side: Side
    oid: str = ""
    names: list[str] = field(default_factory=list)
    types: dict[str, tuple[str, str | None]] = field(default_factory=dict)   # name -> its type, its work's store
    works: list[aw.Work] = field(default_factory=list)


def _key(airbase: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", airbase).strip("_")


class BaseWorks:
    """Owned by the Session, beside the dressing (see the module docstring)."""

    def __init__(self, engine: Engine, rides: Rides) -> None:
        self.e = engine
        self.rides = rides
        self.laid: dict[str, Laid] = {}             # DCS airbase name -> its works in DCS
        self.grounds: dict[str, aw.Ground | None] = {}   # DCS airbase name -> what's there (None: no taxiways known)
        self.scenery_stock: dict[str, dict[str, tuple[str, str]]] = {}   # DCS airbase name -> its own stores: id -> (store, type)
        self.scenery_pos: dict[str, dict[str, dict]] = {}   # ...and where each is: id -> {x, y}
        self.boxes: dict[str, list[float]] | None = None
        self.task: asyncio.Task | None = None       # the base being laid now
        self.blasting: set[str] = set()             # bases whose old wrecks are being blown up: their stores' losses don't count

    @property
    def st(self):
        return self.e.state

    @property
    def on(self) -> bool:
        return bool(getattr(self.e.settings.server, "base_works", False))

    @property
    def reach(self) -> float:
        return float(getattr(self.e.settings.server, "parked_nm", 0) or 0) * NM

    async def on_mission(self) -> None:
        """A new mission: nothing of ours in it yet."""
        if self.task is not None and not self.task.done():
            self.task.cancel()
        self.task = None
        self.laid = {}
        await self.tick()

    def players_near(self) -> list[Any]:
        bubble = getattr(self.e, "air_bubble", None)
        return list(getattr(bubble, "observers", None) or [])

    def bases(self) -> list[tuple[str, Side, Pos, str]]:
        """The airbases held by a side: DCS name, owner, where, objective id."""
        th = self.e.scenario.theater if getattr(self.e, "scenario", None) is not None else None
        if th is None:
            return []
        out = []
        for oid, o in th.objectives.items():
            os_ = self.st.objectives.get(oid)
            if o.type is not ObjectiveType.AIRBASE or not o.dcs_airbase or os_ is None:
                continue
            if os_.owner not in (Side.BLUE, Side.RED):
                continue
            pos = self.e.airbase_pos(o.dcs_airbase)
            if pos is not None:
                out.append((o.dcs_airbase, os_.owner, pos, oid))
        return out

    async def tick(self) -> None:
        """Works laid where a player is near (the nearest base first, one a tick), gone where
        they've all gone well away, and a base that changed hands its new owner's."""
        if not self.on or self.reach <= 0:
            return
        players = self.players_near()
        held = self.bases()
        owner = {name: side for name, side, _, _ in held}
        for name in list(self.laid):   # changed hands, or nobody holds it now
            if owner.get(name) is not self.laid[name].side:
                await self.remove(name)
        todo: list[tuple[float, str, Side, str]] = []
        for name, side, pos, oid in held:
            d = nearest(pos, players)
            if name in self.laid:
                if d > self.reach + PARKED_OUT_M:
                    await self.remove(name)
            elif d <= self.reach:
                todo.append((d, name, side, oid))
        if todo and (self.task is None or self.task.done()):
            _, name, side, oid = min(todo, key=lambda t: t[0])
            self.laid[name] = Laid(side, oid)   # taken now: the next tick leaves it be
            self.task = asyncio.create_task(self.lay(name, side))

    # ----- a base's works -----

    async def lay(self, airbase: str, side: Side) -> None:
        laid = self.laid.setdefault(airbase, Laid(side))
        os_ = self.st.objectives.get(laid.oid)
        try:
            g = await self.ground_of(airbase)
        except (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError, OSError) as e:
            log.warning("WORKS %s: what's there unknown: %s", airbase, e)
            return
        if g is None:
            return
        works = await asyncio.to_thread(aw.plan, g, side, self.st.seed or "1", airbase)
        country = COUNTRY_FOR_SIDE[side]
        key = _key(airbase)
        left_out = 0
        dead = self.shown_dead(os_, works, key, self.scenery_stock.get(airbase, {}))
        await self.blow_up(airbase, dead)
        for i, w in enumerate(works, 1):
            if self.laid.get(airbase) is not laid:
                return   # gone meanwhile (removed, or a new mission)
            if not await self.clear_ground(w):
                left_out += 1
                continue
            laid.works.append(w)
            for k, it in enumerate(w.items, 1):
                name = unit_name(PREFIX_STATIC, f"works_{key}_{i}", k)
                st = {"name": name, "type": it.type, "category": it.category, "x": it.pos.x, "y": it.pos.y,
                      "heading": it.heading}
                if name in dead:
                    st["dead"] = True
                try:
                    await self.e.mission_call("spawn_static", {"country": country, "static": st})
                    laid.names.append(name)
                    laid.types[name] = (it.type, w.store)
                except (BridgeError, asyncio.TimeoutError) as e:
                    log.warning("WORKS %s (%s): %s", name, it.type, e)
        log.info("WORKS %s (%s): %d works, %d statics%s%s", airbase, side.name.lower(), len(laid.works),
                 len(laid.names), f", {len(dead)} wrecked" if dead else "",
                 f"; {left_out} left out (no clear ground)" if left_out else "")

    async def blow_up(self, airbase: str, dead: set[str]) -> None:
        """The airfield's own stores destroyed before, blown up again: small blasts first, bigger
        for those still standing, so DCS shows its own wrecks with as little else hit as can be."""
        own = self.scenery_stock.get(airbase, {})
        left = sorted(i for i in own if i in dead)
        if not left:
            return
        pos = self.scenery_pos.get(airbase, {})
        self.blasting.add(airbase)
        try:
            for kg in aw.SCENERY_BLAST_KG:
                for oid in left:
                    try:
                        await self.e.mission_call("destroy_scenery", {"id": oid, "pos": pos[oid], "how": "explode",
                                                                      "power": kg})
                    except (BridgeError, asyncio.TimeoutError, KeyError) as e:
                        log.warning("WORKS %s's %s (%s) not blown up: %s", airbase, own[oid][1], oid, e)
                await asyncio.sleep(aw.SCENERY_BLAST_WAIT_S)
                standing = []
                for oid in left:
                    try:
                        res = await self.e.mission_call("destroy_scenery", {"id": oid, "pos": pos[oid], "how": "none"})
                    except (BridgeError, asyncio.TimeoutError, KeyError):
                        continue
                    life = (res or {}).get("life_before")
                    if (res or {}).get("found") and (life is None or life > 0):
                        standing.append(oid)
                left = standing
                if not left:
                    break
            if left:
                log.warning("WORKS %s: %d of its stores still standing after %.0f kg", airbase, len(left),
                            aw.SCENERY_BLAST_KG[-1])
        finally:
            self.blasting.discard(airbase)

    @staticmethod
    def shown_dead(os_: Any, works: list[aw.Work], key: str,
                   own: dict[str, tuple[str, str]] | None = None) -> set[str]:
        """The works' statics (and the airfield's own stores, ``own``) to lay as wrecks: those
        destroyed, while the stores are short; of each store's stock, only as many as it's still
        short of (the rest restocked)."""
        if os_ is None or not os_.wrecks:
            return set()
        wrecked = set(os_.wrecks)
        out = set()
        for store in aw.STOCK:
            stock = [unit_name(PREFIX_STATIC, f"works_{key}_{i}", k) for i, w in enumerate(works, 1) if w.store == store
                     for k, it in enumerate(w.items, 1) if it.type in aw.STOCK[store]]
            stock += [i for i, (s, _) in (own or {}).items() if s == store]
            short = round(os_.stores.get(store, 0.0) * len(stock))
            out |= set([n for n in os_.wrecks if n in set(stock)][:short])
            wrecked -= set(stock)
        return out | wrecked

    def on_event(self, data: dict[str, Any]) -> None:
        """A works static or one of the airfield's own stores destroyed: a wreck, and if it was
        stock, its share of the base's stores gone."""
        kind = data.get("kind")
        if kind == "unit_killed":
            name = str((data.get("unit") or {}).get("name") or "")
            if not name.startswith(f"{PREFIX_STATIC}:works_"):
                return
            airbase = next((ab for ab, laid in self.laid.items() if name in laid.types), None)
            if airbase is None:
                return
            t, store = self.laid[airbase].types[name]
            if store is not None and t not in aw.STOCK[store]:
                store = None
        elif kind == "scenery_destroyed":
            name = str((data.get("object") or {}).get("name") or "")
            airbase = next((ab for ab in self.laid if name in self.scenery_stock.get(ab, {})), None)
            if airbase is None or airbase in self.blasting:
                return   # not ours, or hit by our own blasts (an old wreck's neighbour)
            store, t = self.scenery_stock[airbase][name]
        else:
            return
        laid = self.laid[airbase]
        os_ = self.st.objectives.get(laid.oid)
        if os_ is None or name in os_.wrecks:
            return
        os_.wrecks.append(name)
        if store is None:
            return
        stock = [n for n, (tt, ss) in laid.types.items() if ss == store and tt in aw.STOCK[store]]
        stock += [i for i, (ss, _) in self.scenery_stock.get(airbase, {}).items() if ss == store]
        gone = sum(1 for n in stock if n in os_.wrecks)
        before = os_.stores.get(store, 0.0)
        os_.stores[store] = max(before, gone / len(stock))
        what = {"fuel": "fuel", "ammo": "ammunition"}[store]
        log.info("WORKS %s's %s hit (%s): %.0f%% of its %s gone, its sorties x%.2f", airbase, what, t,
                 100 * os_.stores[store], what, os_.supplies())
        if os_.stores[store] > before:
            self.e.news(f"{airbase}'s {what} stores hit: {100 * os_.stores[store]:.0f}% gone")

    async def clear_ground(self, w: aw.Work) -> bool:
        """DCS's check of the ground under ``w``: moved to the nearest clear ground within
        CHECK_MOVE_M (its items with it), or False."""
        r = aw.KINDS[w.kind].radius * 0.8
        try:
            res = await self.e.mission_call("query", {"what": "clear_spots", "no_roads": True, "radius": r,
                                                      "points": [{"x": w.pos.x, "y": w.pos.y}], "spacing": 1,
                                                      "max": CHECK_MOVE_M}, timeout=60)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("WORKS ground check for a %s: %s", w.kind, e)
            return True   # laid where planned
        spot = (as_list((res or {}).get("spots")) or [{"none": True}])[0]
        if not isinstance(spot, dict) or spot.get("none"):
            return False
        dx, dy = float(spot["x"]) - w.pos.x, float(spot["y"]) - w.pos.y
        if math.hypot(dx, dy) > 0.5:
            w.items = [Placed(it.type, it.category, Pos(it.pos.x + dx, it.pos.y + dy), it.heading,
                              tuple((Pos(c.x + dx, c.y + dy), rr) for c, rr in it.circles)) for it in w.items]
            w.pos = Pos(w.pos.x + dx, w.pos.y + dy)
        return True

    async def remove(self, airbase: str) -> None:
        laid = self.laid.pop(airbase, None)
        if laid is None:
            return
        for name in laid.names:
            try:
                await self.e.mission_call("remove_static", {"name": name})
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("WORKS removing %s: %s", name, e)
        log.info("WORKS %s: nobody near, its works go (%d statics)", airbase, len(laid.names))

    # ----- what's at a base -----

    async def ground_of(self, airbase: str) -> aw.Ground | None:
        if airbase in self.grounds:
            return self.grounds[airbase]
        theatre = self.rides.theatre
        centre = self.e.airbase_pos(airbase)
        if not theatre or centre is None:
            raise ValueError("no theatre or airbase position")
        if self.rides.dcs_dir is None:
            from tools.extract_theater import DCS_DIR
            self.rides.dcs_dir = DCS_DIR
        found = await asyncio.to_thread(taxinet.find, self.rides.dcs_dir, theatre, airbase, centre)
        if not found:
            log.warning("WORKS %s: no taxiway network in DCS's files, no works", airbase)
            self.grounds[airbase] = None
            return None
        res = await self.e.mission_call("query", {"what": "parking", "airbase": airbase})
        stands = [Pos(s["pos"]["x"], s["pos"]["y"]) for s in as_list((res or {}).get("spots"))
                  if isinstance(s, dict) and isinstance(s.get("pos"), dict)]
        if self.boxes is None:
            self.boxes = model_boxes.load(model_boxes.path_for(theatre))
        objs = await self.scenery(theatre, airbase, centre)
        blds = plan_ride.footprints(objs, self.boxes)
        self.grounds[airbase] = g = aw.Ground.of(found[0], stands, blds)
        self.scenery_stock[airbase] = own = aw.scenery_stores(g, objs)
        self.scenery_pos[airbase] = {str(o["id"]): o["pos"] for o in objs if str(o.get("id")) in own}
        log.info("WORKS %s: %d parking spots, %d buildings; its own stores: %s", airbase, len(stands), len(blds),
                 ", ".join(f"{t} ({s})" for s, t in sorted(own.values())) or "none known")
        return self.grounds[airbase]

    async def scenery(self, theatre: str, airbase: str, centre: Pos) -> list[dict[str, Any]]:
        """The base's buildings (DCS's ``footprints``), from the cache once asked."""
        path = CACHE / theatre.lower() / f"{_key(airbase)}.json"
        try:
            return [o for o in json.loads(path.read_text())["found"] if isinstance(o, dict)]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        res = await self.e.mission_call("query", {"what": "footprints", "center": {"x": centre.x, "y": centre.y},
                                                  "radius": GROUNDS_M, "scenery_only": True, "keep_unboxed": True,
                                                  "limit": 6000}, timeout=180)
        found = [o for o in as_list((res or {}).get("found")) if isinstance(o, dict)]
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"airbase": airbase, "found": found}))
        except OSError as e:
            log.warning("WORKS can't cache %s's buildings: %s", airbase, e)
        return found
