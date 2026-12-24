"""Field camps (campaign/camps.py): behind formations in DCS near players, their stock their supply."""
import math
import unittest
from types import SimpleNamespace

from campaign import airfield_works as aw
from campaign import camps as cp
from campaign.bubble import BubbleConfig, Observer
from campaign.model import GroundOrder, GroundRole, GroundUnit, Pos, Side, SpawnState


def unit(uid="red_tank_bn_1", role=GroundRole.ARMOR, side=Side.RED, **kw):
    u = GroundUnit(uid, side, "SAA 1st Bde: tank battalion", role, {"T-72B": 10, "BMP-2": 4}, Pos(0, 0), "town",
                   GroundOrder.DEFEND, **kw)
    u.spawn = SpawnState.SPAWNED
    return u


class LayoutTests(unittest.TestCase):
    def test_every_part_is_a_known_type(self):
        for lo in (cp.ARMY, cp.BATTERY):
            for v in lo.variants:
                for side in (Side.BLUE, Side.RED):
                    for it in aw.lay(v(), Pos(0, 0), 0.0, side, aw.variety.rng("s", "k"), full=True):
                        self.assertIn(it.type, aw.TYPES)
                        # within its layout's circle
                        self.assertLessEqual(math.hypot(it.pos.x, it.pos.y), lo.radius + 2, (v.__name__, it.type))

    def test_the_army_camps_have_stock(self):
        for v in cp.ARMY.variants:
            items = aw.lay(v(), Pos(0, 0), 0.0, Side.BLUE, aw.variety.rng("s", "k"), full=True)
            self.assertGreaterEqual(sum(1 for it in items if it.type in cp.STOCK), 5, v.__name__)

    def test_stock_follows_supply(self):
        items = aw.lay(cp._command_post(), Pos(0, 0), 0.0, Side.RED, aw.variety.rng("s", "k"), full=True)
        full = sum(1 for it in items if it.type in cp.STOCK)
        kept, n = cp.stock_kept(items, 1.0, "s", "u")
        self.assertEqual((len(kept), n), (len(items), full))
        kept, n = cp.stock_kept(items, 0.5, "s", "u")
        self.assertEqual(sum(1 for it in kept if it.type in cp.STOCK), round(0.5 * full))
        self.assertEqual(len(kept), len(items) - (full - round(0.5 * full)))   # the rest all there
        self.assertEqual(kept, cp.stock_kept(items, 0.5, "s", "u")[0])        # the same each time
        kept, _ = cp.stock_kept(items, 0.0, "s", "u")
        self.assertFalse(any(it.type in cp.STOCK for it in kept))

    def test_behind_a_deployed_formation(self):
        u = unit(post=Pos(1000, 0))   # on the town's east edge: back is west, towards the town
        self.assertAlmostEqual(cp.back_of(u, Pos(0, 0), "s"), math.pi)
        self.assertAlmostEqual(cp.back_of(u, Pos(0, 0), "s", attacking=Pos(0, 5000)), -math.pi / 2)   # away from it
        u.post = None
        self.assertEqual(cp.back_of(u, Pos(0, 0), "s"), cp.back_of(u, Pos(0, 0), "s"))   # the seed's

    def test_middle_and_reach(self):
        u = unit()
        self.assertEqual(cp.middle(u), (Pos(0, 0), cp.SPREAD_M))
        u.sited, u.spots = True, [Pos(100, 0), Pos(300, 0)]
        self.assertEqual(cp.middle(u), (Pos(200, 0), 100.0))


class CampsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        self.news = []
        self.u = unit()
        self.u.sited, self.u.spots = True, [Pos(1000 + 40 * i, 0) for i in range(5)]
        self.u.post = Pos(1080, 0)
        state = SimpleNamespace(seed="s", ground_units={self.u.id: self.u}, flights={}, squadrons={})
        objs = {"town": SimpleNamespace(pos=Pos(0, 0))}

        async def mission_call(op, data, timeout=None):
            self.calls.append((op, data))
            if op == "query" and data["what"] == "clear_spots":
                p = data["points"][0]
                return {"spots": [{"x": p["x"], "y": p["y"]}]}
            return {}
        self.e = SimpleNamespace(state=state, scenario=SimpleNamespace(theater=SimpleNamespace(objectives=objs)),
                                 settings=SimpleNamespace(server=SimpleNamespace(field_camps=True), bubble=BubbleConfig()),
                                 mission_call=mission_call, air_bubble=SimpleNamespace(observers=[]),
                                 news=self.news.append)
        self.c = cp.Camps(self.e)

    async def tick(self):
        await self.c.tick()
        if self.c.task is not None:
            await self.c.task

    def spawned(self):
        return [d["static"] for op, d in self.calls if op == "spawn_static"]

    def removed(self):
        return [d["name"] for op, d in self.calls if op == "remove_static"]

    async def test_laid_behind_it_near_a_player_and_gone_when_it_moves_off(self):
        await self.tick()
        self.assertEqual(self.spawned(), [])   # nobody near
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        await self.tick()
        st = self.spawned()
        self.assertGreater(len(st), 15)
        self.assertTrue(all(s["name"].startswith("st:camp_red_tank_bn_1#") for s in st))
        cx = sum(s["x"] for s in st) / len(st)
        self.assertLess(cx, 1000 - 80)            # behind it: west, towards the town
        self.assertGreater(cx, 1000 - 80 - 120)   # but not far
        self.assertTrue(any(s["type"] in ("Ural-375", "ATZ-10") for s in st))   # red's trucks
        await self.tick()
        self.assertEqual(len(self.spawned()), len(st))   # once
        self.u.route = ["next"]
        await self.tick()
        self.assertEqual(sorted(self.removed()), sorted(s["name"] for s in st))
        self.assertEqual(self.c.camps, {})

    async def test_gone_when_nobody_is_near_and_with_the_formation(self):
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        await self.tick()
        n = len(self.spawned())
        self.e.air_bubble.observers = [Observer(Pos(30 * 1852, 0))]   # past the despawn distance (25 nm)
        await self.tick()
        self.assertEqual(len(self.removed()), n)
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        await self.tick()
        self.u.spawn = SpawnState.AGGREGATED
        await self.tick()
        self.assertEqual(len(self.removed()), 2 * n)

    async def test_no_camp_for_garrisons_or_aaa(self):
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        for role in (GroundRole.GARRISON, GroundRole.AAA):
            self.u.role = role
            await self.tick()
            self.assertEqual(self.spawned(), [])

    async def test_another_way_when_there_is_no_ground_behind(self):
        tried = []

        async def mission_call(op, data, timeout=None):
            self.calls.append((op, data))
            if op == "query" and data["what"] == "clear_spots":
                p = data["points"][0]
                tried.append(p)
                return {"spots": [{"none": True}]} if len(tried) < 3 else {"spots": [{"x": p["x"], "y": p["y"]}]}
            return {}
        self.e.mission_call = mission_call
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        await self.tick()
        self.assertEqual(len(tried), 3)
        self.assertGreater(len(self.spawned()), 15)

    async def test_its_stock_is_its_supply_and_a_hit_costs_it(self):
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        self.u.supply = 0.5
        await self.tick()
        camp = self.c.camps[self.u.id]
        shown = [n for n, t in camp.names.items() if t in cp.STOCK]
        self.assertEqual(len(shown), round(0.5 * camp.stock))
        self.c.on_event({"kind": "unit_killed", "unit": {"name": shown[0]}})
        self.assertAlmostEqual(self.u.supply, 0.5 - 1 / camp.stock)
        self.c.on_event({"kind": "unit_killed", "unit": {"name": shown[0]}})   # once
        self.assertAlmostEqual(self.u.supply, 0.5 - 1 / camp.stock)
        self.assertEqual(self.news, [])   # the enemy's: not news
        tent = next(n for n, t in camp.names.items() if t not in cp.STOCK)
        self.c.on_event({"kind": "unit_killed", "unit": {"name": tent}})       # not stock: nothing
        self.assertAlmostEqual(self.u.supply, 0.5 - 1 / camp.stock)

    async def test_a_campaign_flights_kill_there_is_a_strike_on_the_formation(self):
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        await self.tick()
        struck, strike = [], SimpleNamespace(hits=False)
        self.e.warmap = SimpleNamespace(intel=SimpleNamespace(strike=lambda *a: struck.append(a) or strike))
        self.e.state.flights = {"f1": SimpleNamespace(id="f1", squadron_id="sq", callsign="Colt 4")}
        self.e.state.squadrons = {"sq": SimpleNamespace(side=Side.BLUE)}
        name = next(iter(self.c.camps[self.u.id].names))
        self.c.on_event({"kind": "kill", "victim": {"name": name}, "killer": {"name": "fl:f1#1"}})
        self.assertEqual(struck, [(Side.BLUE, self.u.id, "f1", "Colt 4")])
        self.assertTrue(strike.hits)

    async def test_a_new_mission_forgets_them(self):
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        await self.tick()
        await self.c.on_mission()
        self.assertEqual(self.c.camps, {})


if __name__ == "__main__":
    unittest.main()
