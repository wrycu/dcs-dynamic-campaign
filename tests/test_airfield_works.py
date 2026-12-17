"""An airfield's works (campaign/airfield_works.py): where they go and what they're made of."""
import math
import unittest
from unittest import mock

from campaign import airfield_works as aw
from campaign.model import Pos, Side
from campaign.ride import Footprint


def ground(buildings=()):
    """A 3 km runway along x, a parallel taxiway 300 m off it with a row of stands beyond."""
    rwy = [(Pos(0, 0), Pos(1500, 0)), (Pos(1500, 0), Pos(3000, 0))]
    taxi = [(Pos(x, 300), Pos(x + 250, 300)) for x in range(0, 3000, 250)]
    taxi += [(Pos(0, 0), Pos(0, 300)), (Pos(3000, 0), Pos(3000, 300))]
    stands = [Pos(x, 360) for x in range(1000, 2000, 40)]
    return aw.Ground(taxi, rwy, stands, list(buildings))


class PlanTests(unittest.TestCase):
    def test_every_work_clear_of_everything(self):
        g = ground()
        works = aw.plan(g, Side.RED, "s", "ab")
        self.assertGreaterEqual(len(works), 10)
        for w in works:
            r = aw.KINDS[w.kind].radius
            self.assertTrue(aw.fits(g, w.pos, r), w.kind)
            for o in works:
                if o is not w:
                    self.assertGreaterEqual(math.dist((w.pos.x, w.pos.y), (o.pos.x, o.pos.y)),
                                            r + aw.KINDS[o.kind].radius + aw.WORK_GAP_M - 1e-6)
            for it in w.items:   # every part within its work's ground
                self.assertLessEqual(math.dist((it.pos.x, it.pos.y), (w.pos.x, w.pos.y)), r + 6, (w.kind, it.type))

    def test_kinds_in_their_places(self):
        g = ground()
        works = {w.kind: w for w in aw.plan(g, Side.BLUE, "s", "ab")}
        stand = lambda p: min(math.dist((p.x, p.y), (s.x, s.y)) for s in g.stands)
        self.assertGreaterEqual(stand(works["fuel farm"].pos), aw.AWAY_M)
        self.assertGreaterEqual(stand(works["ammunition dump"].pos), aw.AWAY_M)
        self.assertLess(abs(works["fire station"].pos.x - 1500), 600)   # by the runway's middle

    def test_buildings_kept_clear(self):
        free = aw.plan(ground(), Side.RED, "s", "ab")
        blocked = [Footprint(w.pos, radius=10) for w in free]
        g = ground(blocked)
        for w in aw.plan(g, Side.RED, "s", "ab"):
            for b in blocked:
                self.assertGreaterEqual(b.distance(w.pos), aw.KINDS[w.kind].radius + aw.BUILDING_CLEAR_M)

    def test_sides_and_seeds(self):
        g = ground()
        red = {it.type for w in aw.plan(g, Side.RED, "s", "ab") for it in w.items}
        blue = {it.type for w in aw.plan(g, Side.BLUE, "s", "ab") for it in w.items}
        self.assertIn("Infantry AK", red)
        self.assertNotIn("Infantry AK", blue)
        self.assertIn("Soldier M4", blue)
        a = [(w.kind, round(w.pos.x), round(w.pos.y)) for w in aw.plan(g, Side.RED, "s", "ab")]
        self.assertEqual(a, [(w.kind, round(w.pos.x), round(w.pos.y)) for w in aw.plan(ground(), Side.RED, "s", "ab")])
        others = {tuple((w.kind, round(w.pos.x), round(w.pos.y)) for w in aw.plan(ground(), Side.RED, s, "ab"))
                  for s in ("a", "b", "c", "d")}
        self.assertGreater(len(others), 1)

    def test_a_wall_is_one_type(self):
        g = ground()
        for w in aw.plan(g, Side.RED, "s", "ab", kinds=["camp"] * 3):
            walls = {it.type for it in w.items if it.type.startswith("HESCO_wallperimeter")}
            self.assertLessEqual(len(walls), 1)

    def test_stores(self):
        works = aw.plan(ground(), Side.RED, "s", "ab")
        self.assertEqual({w.store for w in works if w.store}, {"fuel", "ammo"})

    def test_every_type_known(self):
        for kind in aw.KINDS.values():
            for v in kind.variants:
                for p in v():
                    for t in p.types:
                        if t.startswith("@"):
                            self.assertIn(t, aw.SIDE_TYPES)
                        else:
                            self.assertIn(t, aw.TYPES)
        for opts in aw.SIDE_TYPES.values():
            for ts in opts.values():
                for t in ts:
                    self.assertIn(t, aw.TYPES)


if __name__ == "__main__":
    unittest.main()


class BaseWorksTests(unittest.IsolatedAsyncioTestCase):
    """The works laid at bases near players and gone when they've left (campaign/base_works.py)."""

    def setUp(self):
        from types import SimpleNamespace
        from campaign import base_works as bw
        from campaign.bubble import Observer
        from campaign.model import ObjectiveType
        self.bw, self.Observer = bw, Observer
        self.calls = []
        objs = {"ab": SimpleNamespace(type=ObjectiveType.AIRBASE, dcs_airbase="Ab"),
                "far": SimpleNamespace(type=ObjectiveType.AIRBASE, dcs_airbase="Far")}
        from campaign.model import ObjectiveState
        state = SimpleNamespace(seed="s", objectives={"ab": ObjectiveState("ab", Side.RED),
                                                       "far": ObjectiveState("far", Side.BLUE)})
        self.news = []
        pos = {"Ab": Pos(0, 0), "Far": Pos(500_000, 0)}

        async def mission_call(op, data, timeout=None):
            self.calls.append((op, data))
            if op == "query" and data["what"] == "clear_spots":
                p = data["points"][0]
                return {"spots": [{"x": p["x"], "y": p["y"]}]}
            return {}
        self.e = SimpleNamespace(state=state, scenario=SimpleNamespace(theater=SimpleNamespace(objectives=objs)),
                                 settings=SimpleNamespace(server=SimpleNamespace(base_works=True, parked_nm=40)),
                                 airbase_pos=pos.get, mission_call=mission_call,
                                 air_bubble=SimpleNamespace(observers=[]), news=self.news.append)
        self.w = bw.BaseWorks(self.e, SimpleNamespace(theatre="Syria", dcs_dir=None))
        self.w.grounds = {"Ab": ground(), "Far": ground()}

    async def tick(self):
        await self.w.tick()
        if self.w.task is not None:
            await self.w.task

    def spawned(self):
        return [d["static"]["name"] for op, d in self.calls if op == "spawn_static"]

    async def test_laid_near_a_player_and_gone_when_they_leave(self):
        await self.tick()
        self.assertEqual(self.spawned(), [])   # nobody near
        self.e.air_bubble.observers = [self.Observer(Pos(10_000, 0))]
        await self.tick()
        names = self.spawned()
        self.assertGreater(len(names), 50)
        self.assertTrue(all(n.startswith("st:works_Ab_") for n in names))
        self.assertNotIn("Far", self.w.laid)
        self.e.air_bubble.observers = [self.Observer(Pos(45 * 1852, 0))]   # within parked_nm + 10: they stay
        await self.tick()
        self.assertIn("Ab", self.w.laid)
        self.e.air_bubble.observers = [self.Observer(Pos(60 * 1852, 0))]
        await self.tick()
        self.assertNotIn("Ab", self.w.laid)
        removed = [d["name"] for op, d in self.calls if op == "remove_static"]
        self.assertEqual(sorted(removed), sorted(names))

    async def test_the_same_each_time(self):
        self.e.air_bubble.observers = [self.Observer(Pos(0, 0))]
        await self.tick()
        first = [(d["static"]["type"], round(d["static"]["x"], 3)) for op, d in self.calls if op == "spawn_static"]
        await self.w.on_mission()
        if self.w.task is not None:
            await self.w.task
        again = [(d["static"]["type"], round(d["static"]["x"], 3)) for op, d in self.calls if op == "spawn_static"]
        self.assertEqual(again[len(first):], first)

    async def test_a_base_that_changes_hands_gets_its_new_owners(self):
        self.e.air_bubble.observers = [self.Observer(Pos(0, 0))]
        await self.tick()
        reds = [d["country"] for op, d in self.calls if op == "spawn_static"]
        self.e.state.objectives["ab"].owner = Side.BLUE
        await self.tick()
        self.assertEqual(self.w.laid["Ab"].side, Side.BLUE)
        blues = [d["country"] for op, d in self.calls if op == "spawn_static"][len(reds):]
        self.assertTrue(blues and set(blues).isdisjoint(set(reds)))

    def killed(self, name):
        self.w.on_event({"kind": "unit_killed", "unit": {"name": name}})

    async def test_the_stores_count(self):
        self.e.air_bubble.observers = [self.Observer(Pos(0, 0))]
        await self.tick()
        laid = self.w.laid["Ab"]
        fuel = [n for n, (t, st) in laid.types.items() if st == "fuel" and t in aw.STOCK["fuel"]]
        other = next(n for n, (t, st) in laid.types.items() if st is None)
        os_ = self.e.state.objectives["ab"]
        self.killed(other)   # a soldier or a tent: a wreck, no stores
        self.assertEqual(os_.stores, {})
        self.assertEqual(os_.supplies(), 1.0)
        self.killed(fuel[0])
        self.killed(fuel[0])   # once
        self.assertAlmostEqual(os_.stores["fuel"], 1 / len(fuel))
        self.assertLess(os_.supplies(), 1.0)
        self.assertEqual(len(self.news), 1)
        self.assertEqual(os_.wrecks, [other, fuel[0]])
        # Laid again (a new mission): the wrecks are wrecks.
        n0 = len(self.calls)
        await self.w.on_mission()
        if self.w.task is not None:
            await self.w.task
        dead = {d["static"]["name"] for op, d in self.calls[n0:] if op == "spawn_static" and d["static"].get("dead")}
        self.assertEqual(dead, {other, fuel[0]})

    def test_restocked_and_rebuilt(self):
        from campaign.model import ObjectiveState
        works = aw.plan(ground(), Side.RED, "s", "Ab")
        key = "Ab"
        store = next(i for i, w in enumerate(works, 1) if w.store == "fuel")
        w = works[store - 1]
        stock = [f"st:works_{key}_{store}#{k}" for k, it in enumerate(w.items, 1) if it.type in aw.STOCK["fuel"]]
        os_ = ObjectiveState("ab", Side.RED, stores={"fuel": 1.0}, wrecks=list(stock))
        self.assertEqual(self.bw.BaseWorks.shown_dead(os_, works, key), set(stock))
        os_.stores["fuel"] = 0.5   # half restocked: half of them back
        self.assertEqual(len(self.bw.BaseWorks.shown_dead(os_, works, key)), round(0.5 * len(stock)))
        os_.stores.clear()
        self.assertEqual(self.bw.BaseWorks.shown_dead(os_, works, key), set())

    async def test_the_airfields_own_stores_count_too(self):
        self.w.scenery_stock["Ab"] = {"777": ("fuel", "FUEL_STORAGE_TANKS")}
        self.e.air_bubble.observers = [self.Observer(Pos(0, 0))]
        await self.tick()
        laid = self.w.laid["Ab"]
        fuel = [n for n, (t, st) in laid.types.items() if st == "fuel" and t in aw.STOCK["fuel"]]
        os_ = self.e.state.objectives["ab"]
        self.w.on_event({"kind": "scenery_destroyed", "object": {"name": "777", "type": "FUEL_STORAGE_TANKS"}})
        self.assertAlmostEqual(os_.stores["fuel"], 1 / (len(fuel) + 1))
        self.w.on_event({"kind": "scenery_destroyed", "object": {"name": "778", "type": "SYRIA_HOUSE_02"}})
        self.assertEqual(os_.wrecks, ["777"])


class SceneryStoreTests(unittest.TestCase):
    def test_which_map_objects_are_stores(self):
        self.assertEqual(aw.scenery_store("FUEL_STORAGE_TANKS"), "fuel")
        self.assertEqual(aw.scenery_store("airbase_tbilisi_tank_01"), "fuel")
        self.assertEqual(aw.scenery_store("BUNKERHILL"), "ammo")
        self.assertIsNone(aw.scenery_store("fuel_storage_crash"))
        self.assertIsNone(aw.scenery_store("TANKER_01"))
        self.assertIsNone(aw.scenery_store("SYRIA_HOUSE_02"))

    def test_only_the_airfields_not_the_towns(self):
        g = ground()
        objs = [{"id": 1, "type": "LIQ_TANK", "pos": {"x": 1500, "y": 700}},     # 400 m off the taxiway
                {"id": 2, "type": "LIQ_TANK", "pos": {"x": 1500, "y": 3000}},    # the town's
                {"id": 3, "type": "BUNKERHILL", "pos": {"x": 500, "y": -400}},
                {"id": 4, "type": "HANGARCOVERED", "pos": {"x": 1500, "y": 500}}]
        self.assertEqual(aw.scenery_stores(g, objs), {"1": ("fuel", "LIQ_TANK"), "3": ("ammo", "BUNKERHILL")})

    async def test_the_airfields_own_stores_destroyed_before_are_blown_up_again(self):
        self.w.scenery_stock["Ab"] = {"777": ("fuel", "FUEL_STORAGE_TANKS"), "888": ("ammo", "BUNKERHILL")}
        self.w.scenery_pos["Ab"] = {"777": {"x": 1500, "y": 700}, "888": {"x": 500, "y": -400}}
        os_ = self.e.state.objectives["ab"]
        os_.stores, os_.wrecks = {"fuel": 0.5}, ["777"]
        real = self.e.mission_call
        hits: dict[str, float] = {}
        events = []

        async def call(op, data, timeout=None):
            if op == "destroy_scenery":
                self.calls.append((op, data))
                if data["how"] == "explode":
                    hits[data["id"]] = hits.get(data["id"], 0) + data["power"]
                    # Its neighbour goes with it: DCS says so, mid-blast.
                    events.append({"kind": "scenery_destroyed", "object": {"name": "888", "type": "BUNKERHILL"}})
                    self.w.on_event(events[-1])
                    return {"found": True}
                return {"found": True, "life_before": 0 if hits.get(data["id"], 0) >= 100 else 50}
            return await real(op, data, timeout)
        self.e.mission_call = call
        self.e.air_bubble.observers = [self.Observer(Pos(0, 0))]
        with mock.patch.object(aw, "SCENERY_BLAST_WAIT_S", 0):
            await self.tick()
        blasts = [(d["id"], d["power"]) for op, d in self.calls if op == "destroy_scenery" and d["how"] == "explode"]
        self.assertEqual(blasts, [("777", 25.0), ("777", 75.0)])   # small first, bigger while it stands
        # Its neighbour, destroyed by our blast, doesn't count.
        self.assertEqual(os_.wrecks, ["777"])
        self.assertNotIn("ammo", os_.stores)
        self.assertEqual(self.w.blasting, set())
