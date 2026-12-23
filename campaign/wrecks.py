"""Wrecked vehicles (backlog item 15): a campaign vehicle destroyed in DCS leaves its wreck where it
died, for the missions after.

**Which:** every vehicle of a campaign formation killed in DCS (not infantry). Near an airfield, an
industrial site or an army depot (``MAJOR``) its wreck always stays, but it's cleared away after
``MAJOR_H``; anywhere else it stays with a chance of ``OPEN_CHANCE``, for ``OPEN_H``. Vehicles lost in
fights outside DCS leave none: where each one died isn't known.

**Trucks and cars laid as statics**, too: an airfield's works', its ground crews', a formation's camp's
(not a depot's: campaign/depots.py keeps its own). Where one's wreck lies, no new one is laid (``wreck_at``),
and a formation's survivors don't take the dead one's place (campaign/ground_spawn.py ``avoid``). An airfield's
wrecks wait for its works: DCS finds no clear ground for those with a wreck there (``BaseWorks.pending``).

**Aircraft** destroyed on the ground at an airfield, too, for ``MAJOR_H``: a parked one (campaign/dressing.py)
on its spot, a flight's before its take-off or after its landing where it was. One lost in a strike outside
DCS (campaign/air_war.py) goes on the spot it was last parked on, or a free one it fits, picked when a player's
near (``place``). A spot with a wreck on it is nobody's until it's cleared (``clear_of``).

**In DCS:** the mission it died in has DCS's own wreck. In later ones it's a static of its type, laid
dead (burnt out), when a player is within the bubble's ground spawn distance, and gone when they're all
past the despawn distance. It lies exactly where it died, on a road or a runway too; if something alive
is on the spot, it waits (``RETRY_S``). One whose time is up goes when nobody's close enough to see it.

Statics are named ``st:wreck_<n>#1``. Kept in the save (``CampaignState.vehicle_wrecks``).
"""
from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import TYPE_CHECKING, Any, Iterable

from . import ride as plan_ride
from . import variety
from .bridge import BridgeError
from .bubble import BubbleConfig, nearest
from .catalog import COUNTRY_FOR_SIDE
from .model import Airframe, ObjectiveType, Pos, Side, Squadron, VehicleWreck
from .parking import MATCH_M, usable_spots
from .protocol import PREFIX_GROUND, PREFIX_STATIC, as_list, parse_dcs_name, unit_name

if TYPE_CHECKING:
    from .server import Engine

log = logging.getLogger("campaign")

# The places kept tidy, and how far round them (m).
MAJOR: dict[ObjectiveType, float] = {
    ObjectiveType.AIRBASE: 5000.0, ObjectiveType.DEPOT: 2000.0, ObjectiveType.FACTORY: 2000.0,
    ObjectiveType.REFINERY: 2000.0, ObjectiveType.POWER_PLANT: 2000.0, ObjectiveType.FUEL_DEPOT: 2000.0,
    ObjectiveType.SUBSTATION: 1000.0, ObjectiveType.DAM: 1000.0, ObjectiveType.PORT: 2000.0,
}
MAJOR_H = 24.0           # campaign hours until it's cleared, near one; and any aircraft's
OPEN_H = 120.0           # ...and anywhere else
OPEN_CHANCE = 0.5        # that it stays at all, anywhere else
KEPT_MAX = 400           # in the save; the oldest go first
LAID_MAX = 80            # in DCS at once, the nearest to players
BATCH = 10               # laid each tick
SEEN_M = 5000.0          # one whose time is up isn't taken away with a player this close
CLEAR_M = 6.0            # nothing alive within this of where it's laid
RETRY_S = 30.0
# The vehicles laid as statics that aren't in DCS's Unarmed category: their own.
TRUCKS = {"r11_volvo": "Fortifications", "P20_01": "Fortifications", "TugHarlan": "Fortifications",
          "AS32-32A": "ADEquipment", "AS32-p25": "ADEquipment", "CV_59_MD3": "ADEquipment"}
LAID_BY = ("works_", "crew_", "camp_")   # whose statics these are (their names, after the prefix)
SAME_M = 4.0             # a wreck this close to a truck's place is that truck's
INFANTRY = ("infantry", "soldier", "paratrooper", "manpad", "stinger", "jtac")


def leaves_wreck(type_: str) -> bool:
    return bool(type_) and not any(w in type_.lower() for w in INFANTRY)


# A static's category, as the mission editor has it, by what's in its type's name; the rest are armour.
CATEGORIES = (
    ("Air Defence", ("zu-23", "zsu", "strela", "avenger", "vulcan", "gepard", "chaparral", "quadmount", "bofors", "s-60",
                     "osa", "s-125", "kub", "s_75", "snr", "hawk", "buk", "ewr", "tor ", "s-300", "patriot", "p-19")),
    ("Artillery", ("sau ", "grad", "m-109", "smerch", "uragan", "mlrs")),
    ("Unarmed", ("ural", "zil", "kamaz", "gaz-", "uaz", "m 818", "hemtt", "atz", "hummer", "truck")),
)


def category(type_: str) -> str:
    return TRUCKS.get(type_) or next((c for c, words in CATEGORIES if any(w in type_.lower() for w in words)), "Armor")


def is_truck(type_: str) -> bool:
    """Is a static of this type a vehicle?"""
    return category(type_) == "Unarmed" or type_ in TRUCKS


def wreck_at(state: Any, type_: str, at: Pos) -> bool:
    """A truck or car to be laid at ``at``: is its wreck there?"""
    return is_truck(type_) and any(w.placed and math.hypot(w.pos.x - at.x, w.pos.y - at.y) <= SAME_M
                                   for w in getattr(state, "vehicle_wrecks", ()))


def clear_of(wrecks: Iterable[VehicleWreck], spots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The parking query's spots without a wreck on them."""
    at = [w.pos for w in wrecks if w.placed]
    return [s for s in spots if not at or not isinstance(s.get("pos"), dict)
            or all(math.hypot(p.x - s["pos"]["x"], p.y - s["pos"]["y"]) > MATCH_M for p in at)]


class Wrecks:
    """Owned by the Session, beside the lasting damage (see the module docstring)."""

    def __init__(self, engine: "Engine") -> None:
        self.e = engine
        self.laid: dict[int, VehicleWreck] = {}
        self.retry: dict[int, float] = {}      # wreck -> when to try again: something was on its spot
        self.task: asyncio.Task | None = None

    @property
    def st(self):
        return self.e.state

    @property
    def on(self) -> bool:
        return bool(getattr(self.e.settings.server, "vehicle_wrecks", False))

    @property
    def cfg(self) -> BubbleConfig:
        return getattr(self.e.settings, "bubble", None) or BubbleConfig()

    @property
    def run(self) -> str:
        """The DCS mission running now."""
        return str(getattr(self.e, "mission_run", ""))

    def major(self, p: Pos, types: Iterable[ObjectiveType] = MAJOR) -> bool:
        sc = getattr(self.e, "scenario", None)
        return sc is not None and any(math.hypot(o.pos.x - p.x, o.pos.y - p.y) <= MAJOR[o.type]
                                      for o in sc.theater.objectives.values() if o.type in types)

    # ----- a vehicle destroyed -----

    def on_event(self, data: dict[str, Any]) -> None:
        if not self.on or data.get("kind") != "unit_killed":
            return
        d = data.get("unit") or {}
        if self.flights_jet(d):
            return
        name, type_, p = parse_dcs_name(d.get("name")), str(d.get("type") or ""), d.get("pos")
        if name is None or not isinstance(p, dict):
            return
        if name.prefix == PREFIX_STATIC:
            if not name.model_id.startswith(LAID_BY) or not is_truck(type_):
                return
        elif name.prefix != PREFIX_GROUND or not leaves_wreck(type_):
            return
        u = self.st.ground_units.get(name.model_id)
        side = u.side if u is not None else {1: Side.RED, 2: Side.BLUE}.get(d.get("coalition"))
        if side is None:
            return
        at, now = Pos(float(p["x"]), float(p["y"])), self.st.clock
        major = self.major(at)
        if not major and variety.rng(self.st.seed, f"wreck:{d['name']}:{now:.0f}").random() >= OPEN_CHANCE:
            return
        self.add(type_, side, at, float(d.get("heading") or 0.0), MAJOR_H if major else OPEN_H, run=self.run)
        log.info("WRECK %s (%s) stays %.0f h%s", d["name"], type_, MAJOR_H if major else OPEN_H,
                 ": near a major site" if major else "")

    def add(self, type_: str, side: Side, at: Pos, heading: float, hours: float, **more: Any) -> None:
        n = 1 + max((w.n for w in self.st.vehicle_wrecks), default=0)
        self.st.vehicle_wrecks.append(VehicleWreck(n, type_, side, at, heading, self.st.clock + 3600 * hours, **more))
        del self.st.vehicle_wrecks[:-KEPT_MAX]

    def flights_jet(self, d: dict[str, Any]) -> bool:
        """A campaign flight's aircraft destroyed: a wreck if it was on the ground at an airfield. False
        if it isn't a flight's."""
        air = getattr(self.e, "air", None)
        who = air.ident(d.get("name")) if air is not None else None
        if who is None:
            return False
        f, live, p = self.st.flights.get(who[0]), air.live.get(who[0]), d.get("pos")
        if f is None or live is None or not isinstance(p, dict) or (live.took_off and d["name"] not in live.landed):
            return True
        at, sq = Pos(float(p["x"]), float(p["y"])), self.st.squadrons.get(f.squadron_id)
        if sq is not None and self.major(at, (ObjectiveType.AIRBASE,)):
            self.parked(sq, at, float(d.get("heading") or 0.0))
        return True

    def parked(self, sq: Squadron, at: Pos, heading: float) -> None:
        """An aircraft destroyed in DCS on the ground at an airfield, at ``at``."""
        if self.on:
            self.add(sq.aircraft_type, sq.side, at, heading, MAJOR_H, run=self.run, plane=True)
            log.info("WRECK a %s of %s on the ground stays %.0f h", sq.aircraft_type, sq.name, MAJOR_H)

    def struck(self, sq: Squadron, a: Airframe) -> None:
        """A parked aircraft lost in a strike outside DCS (call before ``Squadron.lose``: its spot)."""
        airbase = self.e.dcs_airbase(sq.base_id)
        at = self.e.airbase_pos(airbase)
        if self.on and at is not None:
            term = a.stand[1] if a.stand and a.stand[0] == airbase else None
            self.add(sq.aircraft_type, sq.side, at, 0.0, MAJOR_H, plane=True, airbase=airbase, term=term, placed=False)
            log.info("WRECK a %s of %s lost at %s stays %.0f h", sq.aircraft_type, sq.name, airbase, MAJOR_H)

    # ----- in DCS -----

    async def place(self, w: VehicleWreck) -> bool:
        """A spot for an aircraft lost in a strike outside DCS: the one it was parked on, or one it fits
        that's free (of jets, the players' too, and wrecks)."""
        session = getattr(self.e, "session", None)
        res = await self.call("query", {"what": "parking", "airbase": w.airbase, "free_only": True})
        ab = (getattr(self.e, "airbases", None) or {}).get(w.airbase) or {}
        if not res or "id" not in ab:
            return False
        spots = usable_spots(as_list(res.get("spots")), await self.e.stands_at(int(ab["id"])),
                             await self.e.type_size(w.type))
        spots, net, heading = clear_of(self.st.vehicle_wrecks, spots), None, 0.0
        if session is not None:
            taken = session.dressing.reserved(w.airbase)
            jets = [j.pos for js in session.rides.jets.values() for j in js]
            spots = [s for s in spots if s["term"] not in taken
                     and all(math.hypot(j.x - s["pos"]["x"], j.y - s["pos"]["y"]) > MATCH_M for j in jets)]
            lines = [ln for ln in session.dressing.lines.values() if ln.airbase == w.airbase]
            base = session.rides.bases.get(w.airbase)
            net = base.net if base is not None else next((ln.net for ln in lines if ln.net is not None), None)
            heading = next((ln.heading for ln in lines), 0.0)
        if not spots:
            return False
        spot = next((s for s in spots if s["term"] == w.term), None) \
            or variety.rng(self.st.seed, f"wreck-spot:{w.n}").choice(spots)
        w.pos = Pos(float(spot["pos"]["x"]), float(spot["pos"]["y"]))
        h = plan_ride.parked_heading(net, w.pos)
        w.heading, w.term, w.placed = heading if h is None else h, int(spot["term"]), True
        return True

    async def on_mission(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
        self.task, self.laid, self.retry = None, {}, {}
        self.st.vehicle_wrecks = [w for w in self.st.vehicle_wrecks if self.st.clock < w.until]

    async def tick(self) -> None:
        players = [] if not self.on else list(getattr(getattr(self.e, "air_bubble", None), "observers", None) or [])
        now = self.st.clock
        self.st.vehicle_wrecks = [w for w in self.st.vehicle_wrecks
                                  if now < w.until or (w.n in self.laid and nearest(w.pos, players) <= SEEN_M)]
        if self.task is not None and not self.task.done():
            return
        kept = {w.n for w in self.st.vehicle_wrecks}
        gone = [w for n, w in self.laid.items()
                if n not in kept or nearest(w.pos, players) > self.cfg.ground_despawn]
        near = sorted((nearest(w.pos, players), w.n, w) for w in self.st.vehicle_wrecks
                      if w.n not in self.laid and w.run != self.run and self.retry.get(w.n, 0.0) <= time.monotonic())
        room = max(0, LAID_MAX - len(self.laid) + len(gone))
        todo = [w for d, _, w in near if d <= self.cfg.ground_spawn][:min(BATCH, room)]
        works = getattr(getattr(self.e, "session", None), "works", None)
        if works is not None:
            todo = [w for w in todo if not works.pending(w.pos)]
        ground = getattr(self.e, "ground", None)
        if todo and ground is not None and ground.settling():
            todo = []   # formations first: a survivor may be put where one of them died
        if gone or todo:
            self.task = asyncio.create_task(self.change(gone, todo))

    async def change(self, gone: list[VehicleWreck], todo: list[VehicleWreck]) -> None:
        for w in gone:
            if await self.call("remove_static", {"name": self.name(w)}) is not None:
                self.laid.pop(w.n, None)
        laid = 0
        for w in todo:
            if not w.placed and not await self.place(w):
                self.retry[w.n] = time.monotonic() + RETRY_S
                continue
            st = {"name": self.name(w), "type": w.type, "category": "Planes" if w.plane else category(w.type), "x": w.pos.x, "y": w.pos.y,
                  "heading": w.heading, "dead": True}
            res = await self.call("spawn_static", {"country": COUNTRY_FOR_SIDE[w.side], "static": st,
                                                   "clear_units": CLEAR_M})
            if res is None or res.get("blocked"):
                self.retry[w.n] = time.monotonic() + RETRY_S
                continue
            self.laid[w.n] = w
            laid += 1
        log.info("WRECK %d laid, %d waiting, %d taken away: %d in DCS", laid, len(todo) - laid, len(gone), len(self.laid))

    @staticmethod
    def name(w: VehicleWreck) -> str:
        return unit_name(PREFIX_STATIC, f"wreck_{w.n}", 1)

    async def call(self, op: str, data: dict[str, Any]) -> dict[str, Any] | None:
        try:
            res = await self.e.mission_call(op, data)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("WRECK %s: %s", op, e)
            return None
        return res if isinstance(res, dict) else {}
