"""Vehicle wrecks (campaign/wrecks.py): what stays, for how long, and laid near players in later missions."""
import unittest
from types import SimpleNamespace
from unittest import mock

from campaign import wrecks as wr
from campaign.bubble import BubbleConfig, Observer
from campaign.model import CampaignState, ObjectiveType, Pos, Side
from campaign.persist import Snapshot, dumps, loads
from tests.test_air_war import KM, obj

HOUR = 3600.0


class WrecksTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls, self.blocked, self.busy = [], set(), False
        self.st = CampaignState("Syria", 0.0, {}, seed="s")
        self.st.ground_units["r1"] = SimpleNamespace(side=Side.RED)
        objs = {"ab": obj("ab", 0, ObjectiveType.AIRBASE, "Syria")}

        async def mission_call(op, data, timeout=None):
            self.calls.append((op, data))
            return {"blocked": True} if data.get("static", {}).get("name") in self.blocked else {}
        self.e = SimpleNamespace(state=self.st, scenario=SimpleNamespace(theater=SimpleNamespace(objectives=objs)),
                                 settings=SimpleNamespace(server=SimpleNamespace(vehicle_wrecks=True), bubble=BubbleConfig()),
                                 mission_call=mission_call, air_bubble=SimpleNamespace(observers=[]), mission_run="1",
                                 ground=SimpleNamespace(settling=lambda: self.busy))
        self.w = wr.Wrecks(self.e)

    def kill(self, n, x, type_="T-72B", name=None):
        self.w.on_event({"kind": "unit_killed", "unit": {"name": name or f"gu:r1#{n}", "type": type_, "heading": 1.5, "coalition": 1,
                                                         "pos": {"x": x, "y": 7.0}}})

    async def tick(self):
        await self.w.tick()
        if self.w.task is not None:
            await self.w.task

    async def new_mission(self, run="2"):
        self.e.mission_run = run
        await self.w.on_mission()
        self.calls.clear()

    def spawned(self):
        return [d["static"] for op, d in self.calls if op == "spawn_static"]

    def removed(self):
        return [d["name"] for op, d in self.calls if op == "remove_static"]

    def test_trucks_laid_as_statics_too(self):
        self.kill(1, 0, "M978 HEMTT Tanker", name="st:works_King_Abdullah_II_2#8")
        self.kill(2, 0, "r11_volvo", name="st:crew_blue_hogs_99#3")
        self.kill(3, 0, "Twall_x6", name="st:works_King_Abdullah_II_4#1")
        self.kill(4, 0, "M978 HEMTT Tanker", name="st:depot_d1_2#4")   # a depot keeps its own
        self.kill(5, 0, "M978 HEMTT Tanker", name="st:wreck_7#1")
        self.assertEqual([(w.type, wr.category(w.type)) for w in self.st.vehicle_wrecks],
                         [("M978 HEMTT Tanker", "Unarmed"), ("r11_volvo", "Fortifications")])
        self.assertTrue(wr.wreck_at(self.st, "Hummer", Pos(2, 7)))
        self.assertFalse(wr.wreck_at(self.st, "Hummer", Pos(20, 7)))
        self.assertFalse(wr.wreck_at(self.st, "Twall_x6", Pos(0, 7)))

    async def test_they_wait_for_the_airfields_works(self):
        self.kill(1, 0)
        await self.new_mission()
        self.e.air_bubble.observers = [Observer(Pos(0, 0))]
        waiting = [True]
        self.e.session = SimpleNamespace(works=SimpleNamespace(pending=lambda p: waiting[0]))
        await self.tick()
        self.assertEqual(self.spawned(), [])
        waiting[0] = False
        await self.tick()
        self.assertEqual(len(self.spawned()), 1)

    def test_survivors_dont_take_a_dead_ones_place(self):
        from campaign.ground_spawn import build_ground_spawn
        from campaign.model import GroundOrder, GroundRole, GroundUnit
        u = GroundUnit("g", Side.BLUE, "g", GroundRole.GARRISON, {"Hummer": 2, "M-1 Abrams": 2}, Pos(0, 0), None,
                       GroundOrder.DEFEND)
        u.posts = {"Hummer": [Pos(0, 0), Pos(50, 0), Pos(100, 0)]}
        u.sited, u.spots = True, [Pos(0, 200 + 50 * i) for i in range(6)]
        dead = [Pos(0, 0), Pos(0, 300)]
        at = {(x["type"], x["x"], x["y"]) for x in build_ground_spawn(u, avoid=dead).data["group"]["units"]}
        self.assertEqual({(x, y) for t, x, y in at if t == "Hummer"}, {(50, 0), (100, 0)})
        self.assertTrue(all(abs(y - 300) > 8 for t, _, y in at if t != "Hummer"))

    def test_all_stay_a_day_near_an_airfield_and_some_longer_elsewhere(self):
        for n in range(20):
            self.kill(n, 3 * KM)
        self.assertEqual([w.until for w in self.st.vehicle_wrecks], [24 * HOUR] * 20)
        self.st.vehicle_wrecks.clear()
        for n in range(200):
            self.kill(n, 50 * KM)
        self.assertTrue(70 < len(self.st.vehicle_wrecks) < 130)
        self.assertEqual({w.until for w in self.st.vehicle_wrecks}, {120 * HOUR})

    def test_only_campaign_vehicles(self):
        self.kill(1, 0, "Soldier M4")
        self.kill(2, 0, "Infantry AK")
        self.kill(3, 0, name="st:depot_x#1")
        self.kill(4, 0, name="fl:f1#1")
        self.assertEqual(self.st.vehicle_wrecks, [])
        with mock.patch.object(wr, "KEPT_MAX", 3):
            for n in range(5):
                self.kill(n, 0)
        self.assertEqual([w.n for w in self.st.vehicle_wrecks], [3, 4, 5])   # the oldest went

    async def test_laid_in_the_next_mission_where_it_died(self):
        self.kill(1, 100)
        self.e.air_bubble.observers = [Observer(Pos(8 * KM, 0))]
        await self.tick()
        self.assertEqual(self.calls, [])            # DCS's own wreck is there
        await self.new_mission()
        self.busy = True
        await self.tick()
        self.assertEqual(self.calls, [])            # the formations first
        self.busy = False
        await self.tick()
        await self.tick()
        st, = self.spawned()                        # once
        self.assertEqual((st["type"], st["x"], st["y"], st["heading"], st["dead"], st["name"]),
                         ("T-72B", 100, 7.0, 1.5, True, "st:wreck_1#1"))
        self.e.air_bubble.observers = [Observer(Pos(500 * KM, 0))]
        await self.tick()
        self.assertEqual(self.removed(), ["st:wreck_1#1"])
        self.assertEqual(len(self.st.vehicle_wrecks), 1)   # still there for the next time

    async def test_not_on_top_of_something_alive(self):
        self.kill(1, 0)
        await self.new_mission()
        self.e.air_bubble.observers = [Observer(Pos(0, 0))]
        self.blocked = {"st:wreck_1#1"}
        await self.tick()
        await self.tick()
        self.assertEqual(len(self.spawned()), 1)    # not again at once
        self.blocked = set()
        with mock.patch.object(wr.time, "monotonic", return_value=wr.time.monotonic() + wr.RETRY_S + 1):
            await self.tick()
        self.assertEqual(list(self.w.laid), [1])

    async def test_cleared_when_nobody_is_looking(self):
        self.kill(1, 0)
        await self.new_mission()
        self.e.air_bubble.observers = [Observer(Pos(1 * KM, 0))]
        await self.tick()
        self.st.clock = 25 * HOUR
        await self.tick()
        self.assertEqual(self.removed(), [])
        self.e.air_bubble.observers = [Observer(Pos(9 * KM, 0))]
        await self.tick()
        self.assertEqual((self.removed(), self.st.vehicle_wrecks, self.w.laid), (["st:wreck_1#1"], [], {}))

    async def test_no_more_than_so_many_and_the_nearest_first(self):
        for n in range(30):
            self.kill(n, n * 100)
        await self.new_mission()
        self.e.air_bubble.observers = [Observer(Pos(0, 0))]
        with mock.patch.object(wr, "LAID_MAX", 15):
            for _ in range(4):
                await self.tick()
        self.assertEqual([s["x"] for s in self.spawned()], [n * 100 for n in range(15)])

    def test_a_flights_jet_on_the_ground_at_an_airfield(self):
        self.st.flights["f1"] = SimpleNamespace(squadron_id="sq")
        self.st.squadrons["sq"] = SimpleNamespace(aircraft_type="A-10C_2", side=Side.BLUE, name="Hogs")
        live = SimpleNamespace(took_off=False, landed=set())
        self.e.air = SimpleNamespace(ident=lambda n: ("f1", 1) if n == "Enfield 1-1" else None, live={"f1": live})
        self.kill(0, 1 * KM, "A-10C_2", name="Enfield 1-1")     # taxiing
        w, = self.st.vehicle_wrecks
        self.assertEqual((w.type, w.pos, w.plane, w.until), ("A-10C_2", Pos(1 * KM, 7.0), True, 24 * HOUR))
        live.took_off = True
        self.kill(0, 1 * KM, "A-10C_2", name="Enfield 1-1")     # shot down over it
        self.assertEqual(len(self.st.vehicle_wrecks), 1)
        live.landed.add("Enfield 1-1")
        self.kill(0, 90 * KM, "A-10C_2", name="Enfield 1-1")    # down, but not at an airfield
        self.assertEqual(len(self.st.vehicle_wrecks), 1)
        self.kill(0, 1 * KM, "A-10C_2", name="Enfield 1-1")
        self.assertEqual(len(self.st.vehicle_wrecks), 2)

    def test_a_spot_with_a_wreck_is_taken(self):
        self.kill(1, 100)
        spots = [{"term": 1, "pos": {"x": 104, "y": 7}}, {"term": 2, "pos": {"x": 140, "y": 7}}]
        self.assertEqual([s["term"] for s in wr.clear_of(self.st.vehicle_wrecks, spots)], [2])
        self.st.vehicle_wrecks[0].placed = False
        self.assertEqual(len(wr.clear_of(self.st.vehicle_wrecks, spots)), 2)

    def test_saved(self):
        self.st.ground_units.clear()
        self.w.on_event({"kind": "unit_killed", "unit": {"name": "gu:gone#1", "type": "Ural-375", "coalition": 1,
                                                         "pos": {"x": 1, "y": 2}}})
        again = loads(dumps(Snapshot(state=self.st))).state
        self.assertEqual(again.vehicle_wrecks, self.st.vehicle_wrecks)
        self.assertEqual(again.vehicle_wrecks[0].side, Side.RED)

    def test_categories(self):
        self.assertEqual([wr.category(t) for t in ("T-72B", "Ural-375", "Ural-375 ZU-23", "Grad-URAL", "ZSU-23-4 Shilka",
                                                   "Osa 9A33 ln", "M1043 HMMWV Armament")],
                         ["Armor", "Unarmed", "Air Defence", "Artillery", "Air Defence", "Air Defence", "Armor"])


if __name__ == "__main__":
    unittest.main()
