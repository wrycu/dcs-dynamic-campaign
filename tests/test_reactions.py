"""A battle that reacts to the aircraft over it (campaign/reactions.py, ground_war.py ``_live``; backlog item 68)."""
import unittest
from types import SimpleNamespace
from unittest import mock

from campaign import front_ad, ground_war as gwm, reactions as rx
from campaign.model import Battle, GroundOrder, GroundRole, Pos, Side, SpawnState
from tests.test_ground_war import World, unit

KM = 1000.0


class Case(unittest.IsolatedAsyncioTestCase):
    """Red's r1 attacks mid (blue: a garrison and b1), a players' flight over it."""

    def setUp(self):
        p = mock.patch.object(front_ad, "kit_for", lambda *a: {})
        p.start()
        self.addCleanup(p.stop)
        self.w = World(garrisons=True)
        self.gw = self.w.war(blue="defend")
        st = self.st = self.w.state
        self.r = unit("r1", Side.RED, None, 23 * KM, order=GroundOrder.ATTACK)
        self.b = unit("b1", Side.BLUE, "mid", 21 * KM)
        for u in (self.r, self.b):
            u.full, u.spawn, u.dcs_group = 10, SpawnState.SPAWNED, f"gu:{u.id}"
            st.ground_units[u.id] = u
        self.r.battle, self.r.leg_from, self.r.leg_m, self.b.battle = "mid", "front", 17 * KM, "mid"
        self.st.battles["mid"] = Battle("mid", Side.RED, 0.0, origin={"r1": "front"})
        self.f = SimpleNamespace(id="blue_cas_1", callsign="Uzi 4", squadron_id="sq", client_group="uzi", pos=Pos(22 * KM, 3 * KM))
        st.flights[self.f.id] = self.f
        st.squadrons["sq"] = SimpleNamespace(side=Side.BLUE)
        self.calls, self.said, self.how = [], [], []

        async def call(op, data):
            self.calls.append((op, data))
            if op == "query":
                return {"units": [{"pos": {"x": 23 * KM + 40 * i, "y": 0.0}} for i in range(6)]}
            return {}

        async def say(at, who, text, to, kind):
            self.said.append((who, text))
            self.how.append((at, [f.id for f in to], kind))
        self.gw.call = call
        self.rx = rx.Reactions(st, self.gw, call)
        self.rx.rng = mock.Mock(random=lambda: 0.0, sample=lambda s, n: s[:n], uniform=lambda a, b: 0.0)
        self.rx.flights, self.rx.say = (lambda: [self.f]), say

    async def run_s(self, seconds):
        for _ in range(int(seconds // 5)):
            t0, self.st.clock = self.st.clock, self.st.clock + 5
            self.gw.advance(t0, self.st.clock)
            await self.gw.tick()
            await self.rx.tick()

    def lose(self, u, n):
        (t,) = u.composition
        u.composition[t] -= n

    def struck(self, u, by="blue_cas_1"):
        self.rx.on_event({"kind": "struck", "target": {"name": f"gu:{u.id}#2"}, "shooter": {"name": f"fl:{by}#1"}})

    def ops(self, op):
        return [d for o, d in self.calls if o == op]


class RulesTests(Case):
    async def test_an_attack_hit_hard_stops_then_goes_on(self):
        await self.run_s(10)
        self.lose(self.r, 2)
        await self.run_s(10)
        stop = [d for d in self.ops("set_command")]
        self.assertEqual([(d["group"], d["command"]["params"]["value"]) for d in stop], [("gu:r1", True)])
        self.assertEqual(self.r.battle, "mid")
        await self.run_s(gwm.STALL_S)
        self.assertIs(self.ops("set_command")[-1]["command"]["params"]["value"], False)

    async def test_one_vehicle_doesnt_stop_it(self):
        await self.run_s(10)
        self.lose(self.r, 1)
        await self.run_s(10)
        self.assertEqual(self.ops("set_command"), [])
        self.assertAlmostEqual(self.r.morale, 1 - 0.15)

    async def test_an_attack_that_lost_too_much_turns_back_at_once(self):
        await self.run_s(10)
        self.lose(self.r, 5)
        await self.run_s(5)
        self.assertIsNone(self.r.battle)
        self.assertEqual((self.r.order, self.r.route), (GroundOrder.RETREAT, ["front"]))
        self.assertNotIn("mid", self.st.battles)                       # nobody else is coming: it's failed
        self.assertFalse([n for n in self.w.news if "vehicles left" in n], self.w.news)   # not told what's left of it
        route = [d for d in self.ops("set_route") if d["group"] == "gu:r1"][-1]
        self.assertGreater(route["points"][-1]["x"], 35 * KM)

    async def test_many_small_losses_break_it_too(self):
        self.r.full, self.r.composition = 30, {"T-72B": 30}
        await self.run_s(10)
        self.r.morale = 0.5
        self.lose(self.r, 4)
        await self.run_s(5)
        self.assertIs(self.r.order, GroundOrder.RETREAT)

    async def test_a_worn_one_doesnt_break_for_being_worn(self):
        self.r.composition = {"T-72B": 5}
        await self.run_s(60)
        self.assertEqual(self.r.battle, "mid")

    async def test_a_column_on_its_way_to_attack_turns_round(self):
        del self.st.battles["mid"]
        self.b.battle = self.r.battle = None
        self.r.route, self.r.leg_from, self.r.leg_m, self.r.pos = ["mid"], "front", 5 * KM, Pos(35 * KM, 0)
        await self.run_s(5)
        self.lose(self.r, 5)
        await self.run_s(5)
        self.assertEqual((self.r.leg_from, self.r.route, self.r.order), ("mid", ["front"], GroundOrder.RETREAT))
        self.assertAlmostEqual(self.r.leg_m, 15 * KM, delta=100)

    async def test_out_of_dcs_its_the_hourly_fight(self):
        self.r.spawn = self.b.spawn = SpawnState.AGGREGATED
        await self.run_s(10)
        self.lose(self.r, 5)
        await self.run_s(10)
        self.assertEqual(self.r.battle, "mid")


class UnderFireTests(Case):
    async def test_every_formation_scatters_under_fire(self):
        await self.run_s(10)
        got = [(d["group"], d["id"]) for d in self.ops("set_option")]
        self.assertEqual(sorted(got), [("gu:b1", rx.DISPERSE), ("gu:r1", rx.DISPERSE)])     # once each

    async def test_hit_it_smokes_and_is_on_its_guard(self):
        sam = unit("sam", Side.RED, "mid", 23 * KM, {"Kub 1S91 str": 1}, role=GroundRole.SAM, order=GroundOrder.HOLD)
        sam.spawn, sam.dcs_group = SpawnState.SPAWNED, "gu:sam"
        self.st.ground_units["sam"] = sam
        self.struck(self.r)
        await self.run_s(5)
        self.assertEqual([d["group"] for d in self.ops("set_option") if d["id"] == rx.ALARM], ["gu:r1"])
        self.assertEqual({d["color"] for d in self.ops("smoke")}, {"white"})
        self.assertEqual(len(self.ops("smoke")), rx.PLUMES)
        self.struck(self.r)
        await self.run_s(5)
        self.assertEqual(len(self.ops("smoke")), rx.PLUMES)            # not again so soon


class RadioTests(Case):
    async def on_station(self):
        await self.run_s(5)
        self.rx.check_in(self.f, "mid")
        await self.run_s(60)
        self.assertEqual([k for _, _, k in self.how if k != "ask"], ["hello"])
        self.said.clear(), self.how.clear()

    async def test_they_wait_to_be_called(self):
        self.f.pos = Pos(22 * KM, 15 * KM)
        await self.run_s(60)
        self.lose(self.r, 2)
        self.struck(self.r)
        await self.run_s(60)
        self.assertEqual(self.said, [])
        self.rx.check_in(self.f, "mid")
        await self.rx.talk()                                    # answered at once
        who, text = self.said[0]
        self.assertEqual((who, self.how[0]), ("b1", ("mid", ["blue_cas_1"], "hello")))
        self.assertIn("We're holding Mid", text)
        self.assertIn("360 magnetic from us, 1 nm", text)

    async def test_right_overhead_they_ask_once(self):
        await self.run_s(120)
        self.assertEqual(self.how, [("mid", ["blue_cas_1"], "ask")])

    async def test_the_menu_does_it_too(self):
        await self.run_s(5)
        menu = self.ops("menu")[-1]
        self.assertEqual((menu["audience"], menu["root"], [i["key"] for i in menu["items"]]), ("group:uzi", "Troops", ["troops:in:mid"]))
        pick = lambda what: self.rx.on_event({"kind": "menu_select", "group": "uzi", "key": f"troops:{what}:mid"})
        pick("in")
        await self.run_s(60)
        self.assertEqual([i["key"] for i in self.ops("menu")[-1]["items"]], ["troops:again:mid", "troops:out:mid"])
        self.lose(self.r, 2)
        await self.run_s(60)
        pick("again")
        await self.run_s(5)
        self.assertEqual((self.said[-1][1], self.how[-1][2]), ("they've stopped. Keep at them!", "again"))
        self.assertTrue(self.rx.busy(self.f))
        pick("out")
        await self.run_s(5)
        self.assertEqual((self.how[-1][2], self.rx.busy(self.f)), ("bye", False))

    async def test_a_flight_passing_by(self):
        self.rx.sent = lambda f, at: False
        await self.run_s(60)
        self.assertEqual(self.ops("menu"), [])
        self.struck(self.b)
        await self.rx.tick()
        self.assertEqual(self.how[-1], ("mid", ["blue_cas_1"], "friendly"))      # that it's told

    async def test_two_flights_hear_the_same_call_once(self):
        other = SimpleNamespace(id="blue_cas_2", callsign="Colt 1", squadron_id="sq", pos=self.f.pos, client_group="colt")
        third = SimpleNamespace(id="blue_cas_3", callsign="Dodge 1", squadron_id="sq", pos=self.f.pos, client_group="dodge")
        self.rx.flights = lambda: [self.f, other, third]
        await self.on_station_all(self.f, other)
        self.lose(self.r, 2)
        await self.run_s(60)
        self.assertEqual(self.how, [("mid", ["blue_cas_1", "blue_cas_2"], "stalled")])

    async def on_station_all(self, *flights):
        await self.run_s(5)
        for f in flights:
            self.rx.check_in(f, "mid")
        await self.run_s(120)
        self.said.clear(), self.how.clear()

    async def test_gone_away_is_checked_out(self):
        await self.on_station()
        self.f.pos = Pos(22 * KM, 60 * KM)
        await self.run_s(5)
        self.assertFalse(self.rx.busy(self.f))

    async def test_too_far_to_talk(self):
        self.f.pos = Pos(22 * KM, 40 * KM)
        await self.run_s(60)
        self.assertEqual(self.said, [])

    async def test_an_attack_seen_never_what_it_hit(self):
        await self.on_station()
        self.struck(self.r)
        self.struck(self.r)
        await self.run_s(60)
        self.assertEqual(len(self.said), 1)
        self.assertIn("we saw that go in", self.said[0][1])

    async def test_they_stop_then_turn_back(self):
        await self.on_station()
        self.lose(self.r, 2)
        await self.run_s(60)
        self.assertIn("they've stopped", self.said[0][1])
        self.lose(self.r, 3)
        await self.run_s(60)
        self.assertIn("they're turning back! Thank you", self.said[-1][1])
        self.assertFalse(any(c.isdigit() for _, t in self.said for c in t), self.said)

    async def test_ours_give_way(self):
        await self.on_station()
        self.lose(self.b, 5)
        await self.run_s(5)
        self.assertIn("we can't hold", self.said[0][1])

    async def test_cease_fire_at_once(self):
        await self.run_s(10)
        self.struck(self.b)
        await self.rx.tick()
        self.assertEqual(self.said[-1], ("b1", "cease fire, cease fire! You're hitting us!"))

    async def test_nobody_of_ours_there_nobody_talks(self):
        del self.st.ground_units["b1"]
        self.gw.garrison("mid").composition = {}
        self.rx._battles()
        self.struck(self.r)
        self.assertEqual(self.rx.calls, [])


if __name__ == "__main__":
    unittest.main()
