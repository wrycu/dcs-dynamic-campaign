"""Test aid: see the lasting damage (backlog item 15: Runs 84, 85 and 86) without flying a mission.

    python3 -m tools.damage_test [--jet A-10C_2|F-16C_50|FA-18C_hornet|F-15ESE]

Runs the campaign server on a war of its own (build/saves/damage_test.json, new each time: your
campaign's save isn't touched), so stop the usual server first. Have any mission running in DCS as
the host. It loads a mission with a jet for each player connected, in the air near King Abdullah II,
and puts them in it (as soon as they've picked blue). Then F10 > Other > Damage test:

    Bomb the runway         AI bombers, red and blue, from 20 nm out (real bombs: they're tracked)
    Blow up vehicles        six of the airfield's garrison
    Blow up a parked jet
    Blow up the factory     half its buildings, and the power plant near it
    Load the next mission   everything should still be destroyed there; you're put in a new jet

Each says on screen, and in the log (DAMAGE-TEST), where to look and whether the campaign noticed: OK or FAILED.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import math
import random
import signal
import uuid
from pathlib import Path
from typing import Any

from campaign import damage, industry
from campaign.bridge import BridgeError
from campaign.flight_spawn import assign_number, build_flight_spawn
from campaign.model import Flight, FlightState, GroundRole, ObjectiveType, Pos, Side, SpawnState, StartMode, Waypoint
from campaign.planner import pick_loadout
from campaign.protocol import as_list
from campaign.seats import FLY_OPEN_S, seat_of
from campaign.server import DEFAULT_CONFIG, Engine, load_scenario
from campaign.session import AIR_START_MS, air_start
from campaign.settings import load_settings
from campaign.spawner import strength
from campaign.wrecks import leaves_wreck

log = logging.getLogger("campaign.damage_test")
NM, FT = 1852.0, 0.3048
SEED = "b2"                    # a war whose A-10s are based at BASE: jets parked there to blow up
BASE = "ab_king_abdullah_ii"
SAVE = Path("build/saves/damage_test.json")
START_NM, START_FT = 4.0, 7000
BOMBER_NM, BOMBER_WAIT_S = 20.0, 400
# One of each type's strikes, just as the campaign sends them from its 22,000 ft (Run 84 settled their heights, bombs and
# how many a pass: flight_spawn.BOMB_ALT, EXPEND). Another bomb or DCS "expend" can be tried here.
BOMBERS = [(f"{side.name.lower()} {type_}", side, type_, pick_loadout(type_, "STRIKE"), 22_000, None)
           for side, type_ in ((Side.BLUE, "F-16C_50"), (Side.BLUE, "F-15ESE"), (Side.RED, "Su-24M"), (Side.RED, "Su-17M4"))]
VEHICLES = 6
MENU = [("dt_runway", "Bomb the runway"), ("dt_vehicles", "Blow up vehicles"), ("dt_jet", "Blow up a parked jet"),
        ("dt_site", "Blow up the factory"), ("dt_next", "Load the next mission")]


def toward(a: Pos, b: Pos) -> float:
    return math.atan2(b.y - a.y, b.x - a.x)


def off(p: Pos, heading: float, m: float) -> Pos:
    return Pos(p.x + m * math.cos(heading), p.y + m * math.sin(heading))


def dist(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def immortal(spawn: dict[str, Any], invisible: bool = True) -> None:
    """A spawn_group payload whose aircraft can't be shot down (nor, if ``invisible``, are shot at)."""
    tasks = spawn["group"]["route"]["points"][0]["task"]["params"]["tasks"]
    for n, command in enumerate(("SetImmortal", "SetInvisible")[:2 if invisible else 1]):
        tasks.insert(n, {"number": 0, "auto": False, "enabled": True, "id": "WrappedAction",
                         "params": {"action": {"id": command, "params": {"value": True}}}})
    for n, task in enumerate(tasks, start=1):
        task["number"] = n


class DamageTest:
    """The players in the air near what's tested, and a menu of steps. tools/sam_test.py is another of these."""
    START_MS = AIR_START_MS
    TITLE, MENU = "Damage test", MENU

    def __init__(self, engine: Engine, jet: str) -> None:
        self.e, self.st, self.s = engine, engine.state, engine.session
        self.objs = engine.scenario.theater.objectives
        self.base = self.objs[BASE]
        self.squadron = next(q for q in self.st.squadrons.values() if q.side is Side.BLUE and q.aircraft_type == jet)
        self.factory = self.nearest(ObjectiveType.FACTORY, self.base.pos)
        self.power = self.nearest(ObjectiveType.POWER_PLANT, self.factory.pos)
        self.flight: Flight | None = None
        self.n = self.bombers = 0
        self.impacts: dict[str, list[tuple[str, Pos]]] = {}   # who dropped it -> (bomb, where it landed)
        self.wanted: dict[str, float] = {}     # what should still be down in the next mission
        self.busy: set[str] = set()
        self.tasks: set[asyncio.Task] = set()  # the steps under way
        self.loading = self.up = False         # its own mission: on its way, and running (not the one it found)
        self.serial = random.randrange(100, 900)   # its flights' names aren't an earlier run's: DCS still knows those
        self.wrap()

    def nearest(self, type_: ObjectiveType, p: Pos) -> Any:
        return min((o for i, o in self.objs.items() if o.type is type_ and i in self.st.objectives
                    and self.st.objectives[i].owner is Side.BLUE), key=lambda o: dist(o.pos, p))

    def wrap(self) -> None:
        """This test's own steps round the engine's: jets before a mission is built, the menu after it loads."""
        e, s = self.e, self.s
        e.fresh = False                       # no mission of its own to host: it takes over the running one
        e.settings.server.ride_to_jet = False
        e.settings.server.air_start = "test"  # place_air_start, below
        catch_up, connected, on_event, not_ours = s.catch_up, e.mission_connected, e.on_event, e.not_ours

        async def leave_it() -> None:
            """The mission to host stays the campaign's. (Built for the test's war, and then hosted, it was taken for
            the test's own mission: no jets, no menu.)"""

        def replace(info: dict[str, Any]) -> str:
            """Whatever's running is replaced, till it's the one with the players' jets."""
            return not_ours(info) if self.up else "not the test's mission"

        async def with_jets(when: Any) -> bool:
            await self.new_flight()
            self.loading = await catch_up(when)
            return self.loading

        async def then_menu(hello: Any, new_run: bool) -> None:
            if new_run:   # steps under way were the last mission's
                self.up, self.loading = self.loading, False
                for t in list(self.tasks):
                    t.cancel()
                self.tasks.clear()
                self.busy.clear()
            await connected(hello, new_run)
            if self.up and self.flight is not None and self.flight.slots:
                await self.call("menu", {"audience": "coalition:blue", "root": self.TITLE,
                                         "items": [{"label": t, "key": k} for k, t in self.MENU]})
                if new_run:
                    e.background(self.seat())
                    if self.n > 1:
                        e.background(self.check_next())

        def event(data: dict[str, Any]) -> None:
            if not self.up:
                # After a restart DCS sends the last mission's events again: menu choices, and a take-off that
                # had the new flight down as flown, so it got no jets.
                return
            on_event(data)
            if data.get("kind") == "impact" and isinstance(data.get("pos"), dict):
                self.impacts.setdefault(str((data.get("shooter") or {}).get("name")), []).append(
                    (str(data.get("weapon")), Pos(data["pos"]["x"], data["pos"]["y"])))
            if data.get("kind") == "menu_select" and str(data.get("key")) in dict(self.MENU):
                e.background(self.run(str(data["key"])))

        def place(group: dict[str, Any], base: Pos) -> None:
            air_start(group, *self.start(), self.START_MS)

        s.catch_up, e.mission_connected, e.on_event, s.place_air_start = with_jets, then_menu, event, place
        e.refresh_first, e.not_ours = leave_it, replace

    def start(self) -> tuple[Pos, float, float]:
        """Where the players' jets start: the position, height (m) and heading (radians)."""
        back = toward(self.factory.pos, self.base.pos)   # the airfield ahead, the factory beyond it
        return off(self.base.pos, back, START_NM * NM), START_FT * FT, (back + math.pi) % (2 * math.pi)

    def route(self) -> list[Pos]:
        """Their waypoints, before their base."""
        return [self.base.pos, self.factory.pos]

    def steps(self) -> dict[str, Any]:
        return {"dt_runway": self.runway, "dt_vehicles": self.vehicles, "dt_jet": self.jet, "dt_site": self.site,
                "dt_next": self.next}

    def say(self, text: str, ok: bool | None = None) -> None:
        text = ("" if ok is None else "OK: " if ok else "FAILED: ") + text
        log.info("DAMAGE-TEST %s", text)
        self.e.say(f"{self.TITLE.upper()}  {text}", duration=25, log_it=False)

    async def call(self, op: str, data: dict[str, Any], hooks: bool = False) -> dict[str, Any]:
        try:
            res = await (self.e.hooks_call if hooks else self.e.mission_call)(op, data)
        except (BridgeError, asyncio.TimeoutError) as err:
            log.warning("DAMAGE-TEST %s failed: %s", op, err)
            return {}
        return res if isinstance(res, dict) else {"list": res} if isinstance(res, list) else {}

    # ----- the players' jets -----

    async def new_flight(self) -> None:
        if self.flight is not None:   # the last mission's: done with
            self.flight.state, self.flight.spawn = FlightState.LANDED, SpawnState.AGGREGATED
            self.flight.committed, self.flight.slots, self.flight.client_group = False, {}, None
            self.flight.player_seats = {}
        res = await self.call("players", {}, hooks=True)
        ucids = [str(p["ucid"]) for p in as_list(res.get("list", res)) if isinstance(p, dict) and p.get("ucid")][:4]
        if not ucids:
            self.say("no players found: is the Hooks script connected? No jet in this mission.", ok=False)
            return
        self.n += 1
        fid = f"blue_{self.TITLE.lower().replace(' ', '_')}_{self.serial + self.n}"
        number = assign_number(self.st, Side.BLUE, fid)
        alt = self.start()[1]
        f = Flight(id=fid, package_id="", squadron_id=self.squadron.id, callsign=f"Tester {self.serial + self.n}", mission="CAS",
                   aircraft=len(ucids), loadout=pick_loadout(self.squadron.aircraft_type, "CAS"),
                   waypoints=[*(Waypoint(p, alt) for p in self.route()),
                              Waypoint(self.objs[self.squadron.base_id].pos, 0.0, action="LAND",
                                       params={"base": self.squadron.base_id})],
                   takeoff_time=self.st.clock + FLY_OPEN_S / 2, start=StartMode.RAMP_HOT, player_preferred=True,
                   number=number)
        f.player_seats = {i: u for i, u in enumerate(ucids, start=1)}
        f.committed = True
        self.st.flights[fid] = self.flight = f

    async def seat(self) -> None:
        """Each player into their jet, once DCS lets it (they've picked blue)."""
        f, seated, told = self.flight, set(), False
        for _ in range(120):
            res = await self.call("players", {}, hooks=True)
            for p in as_list(res.get("list", res)):
                ucid = str(p.get("ucid") or "") if isinstance(p, dict) else ""
                if ucid in seated or seat_of(f, ucid) is None or not isinstance(p.get("id"), int):
                    continue
                if str(p.get("slot") or "") == f.slots.get(seat_of(f, ucid)):
                    seated.add(ucid)
                elif p.get("side") == 2:
                    log.info("DAMAGE-TEST seat: %s", await self.s.fly(p["id"], ucid, f.id))
                elif not told:
                    told = True
                    self.say("pick blue: you go straight into a jet in the air")
            if self.flight is not f or all(u in seated for u in f.player_seats.values()):
                return
            await asyncio.sleep(3)

    # ----- the steps -----

    async def run(self, key: str) -> None:
        if key in self.busy:
            return self.say("already on it")
        self.busy.add(key)
        me = asyncio.current_task()
        self.tasks.add(me)
        try:
            await self.steps()[key]()
        except Exception as err:  # noqa: BLE001 - say it, keep the server up
            log.exception("DAMAGE-TEST %s", key)
            self.say(f"{key[3:]} broke: {err}", ok=False)
        finally:
            if me in self.tasks:   # else a new mission has begun, and may have the same step under way
                self.tasks.discard(me)
                self.busy.discard(key)

    def function(self, oid: str) -> float:
        return self.st.objectives[oid].function(self.objs[oid])

    async def blast(self, points: list[Pos], kg: float, smoke: bool = True, near: float = 3.0) -> int:
        """An explosion beside each point, from ``near`` m off: the bridge's craters aren't set off on top of a
        unit or a static, and tell by its whole size, not its middle (an A-10 at 10 m: nothing went off)."""
        done = 0
        for p in points:
            for away, k in ((a, k) for a in (near, near + 3, near + 7, near + 12) for k in range(8)):
                q = off(p, k * math.pi / 4, away)
                res = await self.call("crater", {"points": [{"x": q.x, "y": q.y}], "power": kg,
                                                 "clear": 0.5, "clear_static": 0.5})
                if res.get("done"):
                    done += 1
                    log.info("DAMAGE-TEST blast: %.0f kg, %.0f m from the target", kg, away)
                    if smoke and done == 1:
                        await self.call("smoke", {"pos": {"x": p.x, "y": p.y}, "color": "orange"})
                    break
            else:
                log.warning("DAMAGE-TEST no clear spot for a blast near %.0f %.0f", p.x, p.y)
        return done

    async def until(self, check: Any, seconds: float) -> bool:
        for _ in range(int(seconds)):
            if check():
                return True
            await asyncio.sleep(1)
        return bool(check())

    async def runway(self) -> None:
        rws = self.e.session.damage.runways(self.base)
        rw = next((rws[f.dcs_ref] for f in self.base.features if f.dcs_ref in rws), None)
        if rw is None:
            return self.say(f"DCS gives no runway for {self.base.name}", ok=False)
        mid = Pos(rw["pos"]["x"], rw["pos"]["y"])
        along, before = -float(rw["course"]), self.function(BASE)
        self.impacts.clear()
        names: dict[str, str] = {}
        load: dict[str, list[int]] = {}   # each one's bombs, first and last seen
        for k, (label, side, type_, loadout, ft, expend) in enumerate(BOMBERS):
            self.bombers += 1
            start, alt = off(mid, along + math.pi, (BOMBER_NM + 4 + 1.5 * k) * NM), ft * FT
            f = Flight(id=f"tester{self.bombers}", package_id="", squadron_id="", callsign="Bomber", mission="STRIKE",
                       aircraft=1, loadout=loadout, waypoints=[Waypoint(off(mid, along, -30_000), alt),
                                                               Waypoint(mid, alt, action="BOMB"),
                                                               Waypoint(off(mid, along, 40 * NM), alt)],
                       takeoff_time=0.0, pos=start, alt_m=alt, hdg=math.degrees(along) % 360)
            spawn = build_flight_spawn(f, type_, side, number=80 + self.bombers % 9).data
            points = spawn["group"]["route"]["points"]
            for task in (t for p in points for t in p.get("task", {}).get("params", {}).get("tasks", [])):
                if expend and task["id"] == "Bombing":
                    task["params"]["expend"] = expend
            immortal(spawn)   # nothing shoots it down on the way
            name = f"Damage test bomber {self.bombers}"   # not a campaign flight's name: nobody's strike
            spawn["group"]["name"], spawn["group"]["units"][0]["name"] = name, name + "-1"
            if await self.call("spawn_group", spawn):
                names[name] = label
        if not names:
            return self.say("no bomber spawned (see the log)", ok=False)
        self.say(f"{len(names)} bombers (red ones too, nothing can shoot them down) {BOMBER_NM:.0f} nm out are running in on "
                 f"{self.base.name}'s runway: about 6 minutes")
        for step in range(BOMBER_WAIT_S // 10):
            for name in names:
                u = next(iter(as_list((await self.call("query", {"what": "group", "group": name})).get("units"))), None)
                if u is not None and u.get("bombs") is not None:
                    load.setdefault(name, [int(u["bombs"])] * 2)[1] = int(u["bombs"])
                if u is not None and step % 2 == 0:
                    p = Pos(u["pos"]["x"], u["pos"]["y"])
                    log.info("DAMAGE-TEST %s (%s): %.1f nm from the runway, %.0f ft, heading %s", name, names[name],
                             dist(p, mid) / NM, u.get("alt", 0) / FT, u.get("hdg"))
            if load and all(name in load and load[name][1] == 0 for name in names):
                break
            await asyncio.sleep(10)
        await asyncio.sleep(40)   # the last of their bombs still falling
        self.wanted[BASE] = self.function(BASE)
        for name, label in names.items():
            hits = self.impacts.get(name + "-1", [])
            had, left = load.get(name, [0, 0])
            log.info("DAMAGE-TEST bomber result: %s: dropped %d of %d, %d seen landing by the airfield%s", label, had - left, had, len(hits),
                     "".join(f"; {w} {dist(at, mid):.0f} m from the runway's middle" for w, at in hits))
            await self.call("despawn_group", {"group": name})
        hit = self.function(BASE) < before
        dropped = []
        for name, label in names.items():
            had, left = load.get(name, [0, 0])
            near = min((dist(at, mid) for _, at in self.impacts.get(name + "-1", [])), default=None)
            dropped.append(f"{label} {had - left} of {had}" + (f", nearest {near:.0f} m" if near is not None else ""))
        self.say((f"{self.base.name}'s runway is {100 * (1 - self.function(BASE)):.0f}% down" if hit else
                  "no bomb counted on the runway") + f". Bombs dropped: {'; '.join(dropped)}", hit)

    async def vehicles(self) -> None:
        units: list[tuple[float, Pos]] = []
        for u in self.st.ground_units.values():
            if u.spawn is not SpawnState.SPAWNED or not u.dcs_group or u.role is not GroundRole.GARRISON \
                    or dist(u.pos, self.base.pos) > 3 * NM or not strength(u):
                continue
            res = await self.call("query", {"what": "group", "group": u.dcs_group})
            for x in as_list(res.get("units")):
                if not leaves_wreck(str(x.get("type") or "")):
                    continue   # soldiers
                p = Pos(x["pos"]["x"], x["pos"]["y"])
                units.append((dist(p, self.base.pos), p))
        if not units:
            return self.say("the garrison isn't in DCS yet: try again in a moment")
        near = [p for _, p in sorted(units, key=lambda t: t[0])[:VEHICLES]]
        before = len(self.st.vehicle_wrecks)
        await self.blast(near, 500)
        await self.until(lambda: len(self.st.vehicle_wrecks) >= before + len(near), 10)
        n = len(self.st.vehicle_wrecks) - before
        self.say(f"{n} vehicles destroyed and recorded as wrecks (aimed at {len(near)}): orange smoke by one of them", n > 0)

    async def jet(self) -> None:
        spots = [s for line in self.s.dressing.lines.values() if line.airbase == self.e.dcs_airbase(BASE)
                 for s in line.spots if s.static and not s.wreck]
        if not spots:
            return self.say(f"no parked jets at {self.base.name} in DCS yet: try again in a moment")
        spot = random.choice(spots)
        before = sum(w.plane for w in self.st.vehicle_wrecks)
        ok, went_off = False, 0
        for kg in (300, 1000, 2000):
            went_off += await self.blast([spot.pos], kg, smoke=not went_off, near=6.0)
            ok = await self.until(lambda: sum(w.plane for w in self.st.vehicle_wrecks) > before, 5)
            if ok:
                break
        self.say(f"parked jet on stand {spot.name or spot.term}: "
                 + ("destroyed and recorded as a wreck (orange smoke)" if ok else
                    f"no wreck recorded ({went_off} blasts went off)"), ok)

    async def site(self) -> None:
        rate = industry.vehicles(self.st, self.objs, Side.BLUE)
        for o, share in ((self.factory, 0.5), (self.power, 1.0)):
            os_ = self.st.objectives[o.id]
            feats = [f for f in o.features if f.dcs_ref and not damage.down(os_, f)]
            feats = feats[:math.ceil(len(feats) * share)]
            aimed = 0
            left = feats
            for kg in damage.BLAST_KG[damage.kind(o)]:
                spots = []
                for f in left:
                    at = await self.s.damage.look(f.dcs_ref, self.s.damage.pos.get(f.dcs_ref) or o.pos,
                                                  damage.SEARCH_M[damage.kind(o)])
                    if at is not None and at[1]:
                        spots.append(at[0])
                if not spots:
                    break
                aimed = max(aimed, len(spots))
                await self.blast(spots, kg, smoke=aimed == len(spots))
                await asyncio.sleep(4)
                left = [f for f in left if not damage.down(os_, f)]
            self.wanted[o.id] = self.function(o.id)
            self.say(f"{o.name}: {len(feats) - len(left)} of {aimed} buildings destroyed, working at "
                     f"{self.function(o.id):.0%}", len(left) < len(feats))
        now = industry.vehicles(self.st, self.objs, Side.BLUE)
        self.say(f"our new vehicles: {rate:.0%} of the usual before, {now:.0%} now. Click both sites on the war map", now < rate)

    async def next(self) -> None:
        self.say("the next mission loads in 15 s")
        if not await self.s.catch_up(self.e.calendar()):
            self.say("it couldn't be built (see the log)", ok=False)

    async def check_next(self) -> None:
        """In the next mission: is it all put back?"""
        now = {w.n for w in self.st.vehicle_wrecks}
        await self.until(lambda: bool(self.e.players), 300)
        dmg = self.s.damage
        await self.until(lambda: now <= set(self.s.wrecks.laid) and set(self.wanted) <= dmg.done
                         and (dmg.task is None or dmg.task.done()), 120)
        laid = len(now & set(self.s.wrecks.laid))
        self.say(f"{laid} of {len(now)} wrecks laid at {self.base.name}", laid == len(now))
        for oid, was in self.wanted.items():
            o, os_ = self.objs[oid], self.st.objectives[oid]
            if oid == BASE:
                self.say(f"{o.name}'s runway: {100 * (1 - self.function(oid)):.0f}% down ({100 * (1 - was):.0f}% before), "
                         "cratered again: go and look", oid in dmg.done)
                continue
            gone = [f for f in o.features if f.dcs_ref and damage.down(os_, f)]
            up = 0
            for f in gone:
                at = await dmg.look(f.dcs_ref, dmg.pos.get(f.dcs_ref) or o.pos, damage.SEARCH_M[damage.kind(o)])
                up += at is None or at[1]
            self.say(f"{o.name}: {len(gone) - up} of its {len(gone)} destroyed buildings are down in this mission too, "
                     f"working at {self.function(oid):.0%}", bool(gone) and not up)


def make(jet: str, save: Path | None = SAVE, test: type[DamageTest] = DamageTest,
         ghosts: tuple[str, ...] = ("King Abdullah II",), **more: Any) -> Any:
    """The server on a new war of its own, and the test on it."""
    settings = load_settings(DEFAULT_CONFIG if DEFAULT_CONFIG.exists() else None)
    settings.server.see_all = True
    settings.server.briefing_room = False   # straight into the jets
    settings.squadrons = {}   # its jets are the scenario's
    scenario = load_scenario("southern_syria")
    new_state = scenario.new_state
    scenario.new_state = lambda seed="": new_state(seed=SEED)
    # A ghost player at the airfield: its garrison and jets stay in DCS wherever the players fly.
    engine = Engine(settings, scenario, None, save_path=save, ghosts=list(ghosts), **more)
    engine.campaign_id = uuid.uuid4().hex[:12]   # whatever mission is running isn't its: it loads one
    return test(engine, jet)


def serve(about: str, save: Path, log_file: str, **more: Any) -> None:
    """The command line: the server with the test on it, until it's stopped."""
    ap = argparse.ArgumentParser(description=about)
    ap.add_argument("--jet", default="A-10C_2", choices=["A-10C_2", "F-16C_50", "FA-18C_hornet", "F-15ESE"])
    args = ap.parse_args()
    Path("build").mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname).1s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(), logging.FileHandler(log_file, encoding="utf-8")])
    test = make(args.jet, save, **more)

    async def run() -> None:
        stop, loop = asyncio.Event(), asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        await test.e.run(stop)
    asyncio.run(run())


def main() -> None:
    serve(__doc__.split("\n\n")[0], SAVE, "build/damage_test.log")


if __name__ == "__main__":
    main()
