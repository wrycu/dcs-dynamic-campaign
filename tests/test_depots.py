"""Depot yards (campaign/depots.py): laid near players, their stock the depot's, wrecks for what's short."""
import math
import unittest
from types import SimpleNamespace

from campaign import airfield_works as aw
from campaign import depots as dp
from campaign.bubble import BubbleConfig, Observer
from campaign.model import ObjectiveState, ObjectiveType, Pos, Side


class PieceTests(unittest.TestCase):
    def test_every_part_is_a_known_type_within_its_piece(self):
        for piece in dp.PIECES:
            for v in piece.variants:
                for side in (Side.BLUE, Side.RED):
                    for it in aw.lay(v(), Pos(0, 0), 0.0, side, aw.variety.rng("s", "k"), full=True):
                        self.assertIn(it.type, aw.TYPES)
                        self.assertLessEqual(math.hypot(it.pos.x, it.pos.y), piece.radius + 2, (piece.name, it.type))

    def test_wrecks_destroyed_first_then_by_the_depot(self):
        names = [f"n{i}" for i in range(10)]
        self.assertEqual(dp.shown_dead(names, 0.0, [], "d"), set())
        dead = dp.shown_dead(names, 0.3, ["n7"], "d")
        self.assertEqual(len(dead), 3)
        self.assertIn("n7", dead)
        self.assertEqual(dead, dp.shown_dead(names, 0.3, ["n7"], "d"))
        self.assertEqual(dp.shown_dead(names, 1.0, [], "d"), set(names))

    def test_candidates_start_at_the_middle(self):
        c = dp.candidates(Pos(100, 200), "s", "d")
        self.assertEqual(c[0], Pos(100, 200))
        self.assertEqual(len(c), 1 + 8 + 12 + 16 + 20 + 24 + 28)
        self.assertEqual([dp.ring_of(Pos(100, 200), p) for p in (c[0], c[1], c[-1])], [0, 1, 6])


class DepotsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls, self.news = [], []
        objs = {"dep": SimpleNamespace(type=ObjectiveType.DEPOT, pos=Pos(0, 0), name="SAA 1st Bde"),
                "town": SimpleNamespace(type=ObjectiveType.CITY, pos=Pos(0, 0), name="Town")}
        state = SimpleNamespace(seed="s", objectives={"dep": ObjectiveState("dep", Side.RED),
                                                      "town": ObjectiveState("town", Side.RED)},
                                flights={}, squadrons={})

        async def mission_call(op, data, timeout=None):
            self.calls.append((op, data))
            if op == "query" and data["what"] == "clear_spots":
                p = data["points"][0]
                return {"spots": [{"x": p["x"], "y": p["y"]}]}
            return {}
        self.e = SimpleNamespace(state=state, scenario=SimpleNamespace(theater=SimpleNamespace(objectives=objs)),
                                 settings=SimpleNamespace(server=SimpleNamespace(depot_yards=True), bubble=BubbleConfig()),
                                 mission_call=mission_call, air_bubble=SimpleNamespace(observers=[]),
                                 news=self.news.append)
        self.d = dp.Depots(self.e)

    async def tick(self):
        await self.d.tick()
        if self.d.task is not None:
            await self.d.task

    def spawned(self):
        return [d["static"] for op, d in self.calls if op == "spawn_static"]

    async def test_laid_near_a_player_and_gone_when_they_leave_or_it_changes_hands(self):
        await self.tick()
        self.assertEqual(self.spawned(), [])
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        await self.tick()
        st = self.spawned()
        self.assertGreater(len(st), 60)
        self.assertTrue(all(s["name"].startswith("st:depot_dep_") for s in st))
        self.assertFalse(any(s.get("dead") for s in st))
        yard = self.d.yards["dep"]
        self.assertEqual(len({s["name"].split("#")[0] for s in st}), len(dp.PIECES))   # every piece fits
        self.assertGreater(len(yard.stock), 15)
        self.e.air_bubble.observers = [Observer(Pos(30 * 1852, 0))]
        await self.tick()
        self.assertEqual(len([1 for op, _ in self.calls if op == "remove_static"]), len(st))
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        await self.tick()
        self.assertIs(self.d.yards["dep"].side, Side.RED)
        removed = len([1 for op, _ in self.calls if op == "remove_static"])
        self.e.state.objectives["dep"].owner = Side.BLUE
        await self.tick()                 # red's goes, blue's is laid
        self.assertEqual(len([1 for op, _ in self.calls if op == "remove_static"]), removed + len(st))
        self.assertIs(self.d.yards["dep"].side, Side.BLUE)
        self.assertEqual(self.calls[-1][1]["country"], 80)   # CJTF Blue

    async def test_its_stock_short_shows_as_wrecks_and_a_hit_costs_it(self):
        os_ = self.e.state.objectives["dep"]
        os_.stores["supply"] = 0.5
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        await self.tick()
        yard = self.d.yards["dep"]
        dead = [s for s in self.spawned() if s.get("dead")]
        self.assertEqual(len(dead), round(0.5 * len(yard.stock)))
        whole = next(n for n in yard.stock if n not in {s["name"] for s in dead})
        self.d.on_event({"kind": "unit_killed", "unit": {"name": whole}})
        self.assertAlmostEqual(os_.stores["supply"], 0.5 + 1 / len(yard.stock))
        self.assertEqual(os_.wrecks, [whole])
        self.d.on_event({"kind": "unit_killed", "unit": {"name": whole}})   # once
        self.assertAlmostEqual(os_.stores["supply"], 0.5 + 1 / len(yard.stock))
        self.assertEqual(self.news, [])                        # the enemy's: not news
        other = next(n for n, t in yard.names.items() if n not in yard.stock)
        self.d.on_event({"kind": "unit_killed", "unit": {"name": other}})   # not stock
        self.assertAlmostEqual(os_.stores["supply"], 0.5 + 1 / len(yard.stock))

    async def test_a_campaign_flights_kill_there_is_a_strike_on_the_depot(self):
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        await self.tick()
        struck, strike = [], SimpleNamespace(hits=False)
        self.e.warmap = SimpleNamespace(intel=SimpleNamespace(strike=lambda *a: struck.append(a) or strike))
        self.e.state.flights = {"f1": SimpleNamespace(id="f1", squadron_id="sq", callsign="Colt 4")}
        self.e.state.squadrons = {"sq": SimpleNamespace(side=Side.BLUE)}
        name = self.d.yards["dep"].stock[0]
        self.d.on_event({"kind": "kill", "victim": {"name": name}, "killer": {"name": "fl:f1#1"}})
        self.assertEqual(struck, [(Side.BLUE, "dep", "f1", "Colt 4")])
        self.assertTrue(strike.hits)

    async def test_pieces_without_ground_are_left_out(self):
        async def mission_call(op, data, timeout=None):
            self.calls.append((op, data))
            if op == "query" and data["what"] == "clear_spots":
                return {"spots": [{"none": True}]}
            return {}
        self.e.mission_call = mission_call
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        await self.tick()
        self.assertEqual(self.spawned(), [])
        checks = sum(1 for op, d in self.calls if op == "query")
        self.assertLessEqual(checks, dp.TRIES * len(dp.PIECES))

    async def test_a_crowded_middle_sends_the_pieces_out_to_open_ground(self):
        # Run 80: a real base's middle is buildings and roads (Netafim: 2 of 8 pieces).
        async def mission_call(op, data, timeout=None):
            self.calls.append((op, data))
            if op == "query" and data["what"] == "clear_spots":
                p = data["points"][0]
                return {"spots": [{"none": True} if math.hypot(p["x"], p["y"]) < 300 else {"x": p["x"], "y": p["y"]}]}
            return {}
        self.e.mission_call = mission_call
        self.e.air_bubble.observers = [Observer(Pos(10_000, 0))]
        await self.tick()
        self.assertEqual(len({s["name"].split("#")[0] for s in self.spawned()}), len(dp.PIECES))


if __name__ == "__main__":
    unittest.main()
