"""Item 15: lasting damage. Bridges cut their roads until repaired; destroyed map objects are put
back down in DCS near players."""
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from campaign import damage
from campaign.bubble import BubbleConfig, Observer
from campaign.ground_war import GroundWar, SideOrders
from campaign.intel import Intel
from campaign.model import Feature, GroundOrder, GroundRole, Link, ObjectiveState, ObjectiveType, Pos, Side, Waypoint
from campaign.planner import Planner
from tests.test_air_war import KM, Sky, obj


class BridgeWar(unittest.TestCase):
    """Sky's front - rab road goes over bridge br1; a longer way round goes by alt."""

    def setUp(self):
        self.s = Sky()
        th, st = self.s.theater, self.s.state
        th.objectives["br1"] = obj("br1", 70 * KM, ObjectiveType.BRIDGE, "Syria", [Feature("span", "777", 1.0)])
        th.objectives["alt"] = obj("alt", 75 * KM, country="Syria")
        next(ln for ln in th.links if {ln.a, ln.b} == {"front", "rab"}).via = ["br1"]
        th.links += [Link("front", "alt", "road", length_m=50 * KM), Link("alt", "rab", "road", length_m=50 * KM)]
        st.objectives["br1"] = ObjectiveState("br1", Side.RED)
        st.objectives["alt"] = ObjectiveState("alt", Side.RED)
        self.s.air.objs = th.objectives
        self.news = []
        self.gw = GroundWar(st, th, {Side.BLUE: SideOrders("attack", "rab", "Coalition"),
                                     Side.RED: SideOrders("defend", None, "Syria", frozenset({"Syria"}))},
                            notify=self.news.append)
        self.s.air.intel = self.intel = Intel(st, th)
        self.planner = Planner(st, th, {Side.BLUE: "offensive", Side.RED: "defensive"}, self.gw, self.s.air)

    def drop(self):
        self.s.state.objectives["br1"].feature_damage["span"] = 1.0
        self.gw.bridges()

    def test_a_bridge_down_cuts_its_road_and_the_way_round_is_taken(self):
        self.assertEqual(self.gw.path("rab", "front", Side.RED), ["rab", "front"])
        self.drop()
        self.assertEqual(self.gw.path("rab", "front", Side.RED), ["rab", "alt", "front"])
        damage.repair(self.s.state, self.s.theater.objectives, hours=47)
        self.gw.bridges()
        self.assertEqual(self.gw.path("rab", "front", Side.RED), ["rab", "alt", "front"])   # two days
        self.assertEqual(damage.repair(self.s.state, self.s.theater.objectives, hours=1), ["br1"])
        self.gw.bridges()
        self.assertEqual(self.gw.path("rab", "front", Side.RED), ["rab", "front"])

    def test_a_formation_on_a_cut_road_turns_back_and_goes_round(self):
        u = self.s.unit("r1", Side.RED, 100 * KM, {"T-72B": 10}, at="rab")
        self.gw.order(u, ["rab", "front"], GroundOrder.MOVE)
        self.gw._move(1800)
        self.assertEqual((u.leg_from, u.route), ("rab", ["front"]))
        with self.assertLogs("campaign.ground_war", "INFO") as said:
            self.drop()
        self.assertEqual((u.leg_from, u.route), ("rab", ["alt", "front"]))
        self.assertIn("goes round", said.output[-1])
        self.assertEqual(self.news, [])                        # the enemy's: it would tell us the bridge is down

    def test_a_supply_column_on_a_cut_road_is_lost(self):
        u = self.s.unit("c1", Side.RED, 100 * KM, {"Ural-375": 4}, role=GroundRole.SUPPLY, at="rab")
        u.convoy_for, u.load = "nobody", 0.1
        self.gw.order(u, ["rab", "front"], GroundOrder.MOVE)
        self.gw._move(600)
        self.drop()
        self.assertEqual((u.composition, u.route), ({}, []))

    def test_an_ai_strike_can_drop_a_bridge(self):
        f = self.s.flight("str1", "vipers", "STRIKE", [Waypoint(Pos(70 * KM, 0), 7000, action="BOMB")], n=2)
        with mock.patch("campaign.air_war.STRIKE_BRIDGE", 1.0):
            self.s.air.on_waypoint(f, 0)
        self.assertEqual(self.s.state.objectives["br1"].feature_damage, {"span": 1.0})
        self.assertEqual(self.intel.belief(Side.BLUE, "br1").kind, "bridge")
        self.assertEqual(damage.cut_bridges(self.s.state, self.s.theater.objectives), {"br1"})

    def test_the_planner_strikes_a_bridge_the_enemy_marches_over_while_its_standing(self):
        u = self.s.unit("r1", Side.RED, 100 * KM, {"T-72B": 10}, at="rab")
        self.gw.order(u, ["rab", "front"], GroundOrder.MOVE)
        task = next(t for t in self.planner.offensive_tasks(Side.BLUE) if t.target_id == "br1")
        self.assertEqual((task.mission, task.target), ("STRIKE", Pos(70 * KM, 0)))
        self.drop()
        self.assertNotIn("br1", [t.target_id for t in self.planner.bridge_tasks(Side.BLUE)])

    def test_a_bridge_down_is_on_the_war_map(self):
        from campaign.picture import Picture
        self.drop()
        pic = Picture(self.s.state, self.s.theater, Side.BLUE)
        pic.build()
        b = [o for o in pic.objects if o.get("label") == "bridge down"]
        self.assertEqual(len(b), 1)
        self.assertIn("repaired in about 48 h", b[0]["info"])

    def test_an_enemy_bridge_we_hit_is_on_the_map_as_we_believe_it(self):
        from campaign.picture import Picture

        def shown(**kw):
            pic = Picture(self.s.state, self.s.theater, Side.BLUE, intel=self.intel, **kw)
            pic.build()
            return [(o["label"], o["info"]) for o in pic.objects if str(o.get("label")).startswith("bridge")]
        self.intel.hit(Side.BLUE, "br1")                       # by whom isn't known yet
        self.drop()
        self.assertEqual([x for x, _ in shown()], ["bridge ?"])
        self.assertIn("result unknown", shown()[0][1])
        self.assertEqual([x for x, _ in shown(god_view=True)], ["bridge down"])
        self.intel.strike(Side.BLUE, "br1", "f1", "Colt 4")    # now it is
        self.assertEqual([s.callsign for s in self.intel.belief(Side.BLUE, "br1").strikes], ["Colt 4"])
        self.assertEqual([x for x, _ in shown()], ["bridge ?"])   # still what it was before the hit
        self.intel.reported(Side.BLUE, "br1", "working", "f1", "Colt 4", self.s.state.clock, {"down": False})
        self.assertEqual(shown(), [])                          # their word for it
        self.intel.looked(Side.BLUE, "br1", "recon")
        self.assertEqual([x for x, _ in shown()], ["bridge down"])

    def test_nobody_marching_over_it_no_strike(self):
        self.assertEqual(self.planner.bridge_tasks(Side.BLUE), [])


class DamageInDcs(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls, self.news, self.life = [], [], 100.0
        objs = {"br1": obj("br1", 0, ObjectiveType.BRIDGE, "Syria", [Feature("span", "777", 1.0)]),
                "fac": obj("fac", 30 * KM, ObjectiveType.FACTORY, "Syria",
                           [Feature("obj_1", "1", 0.5), Feature("obj_2", "2", 0.5)])}
        state = SimpleNamespace(objectives={"br1": ObjectiveState("br1", Side.BLUE), "fac": ObjectiveState("fac", Side.BLUE)},
                                flights={}, squadrons={})

        async def mission_call(op, data, timeout=None):
            self.calls.append((op, data))
            if op == "destroy_scenery":
                if data["how"] == "explode" and data["power"] >= 1000:
                    self.life = 0.0
                return {"found": True, "life_before": self.life, "x": 5.0, "y": 6.0}
            return {}
        self.e = SimpleNamespace(state=state, scenario=SimpleNamespace(theater=SimpleNamespace(objectives=objs)),
                                 settings=SimpleNamespace(bubble=BubbleConfig()), mission_call=mission_call,
                                 air_bubble=SimpleNamespace(observers=[]), news=self.news.append)
        self.d = damage.Damage(self.e)

    async def test_the_enemys_damage_isnt_news_unless_in_god_view(self):
        for o in self.e.state.objectives.values():
            o.owner = Side.RED
        hits = []
        intel = SimpleNamespace(hit=lambda side, oid: hits.append((side, oid, dict(self.e.state.objectives[oid].feature_damage))))
        self.e.roster = SimpleNamespace(side=Side.BLUE, god_view=False, intel=intel)
        self.d.on_event({"kind": "scenery_destroyed", "object": {"name": "777"}})
        self.assertEqual(self.news, [])
        self.assertEqual(hits, [(Side.BLUE, "br1", {})])       # the result's unknown, from before the damage
        self.e.roster.god_view = True
        self.d.on_event({"kind": "scenery_destroyed", "object": {"name": "1"}})
        self.assertEqual(self.news, ["Fac: 50% destroyed"])
        self.e.roster.god_view = False
        self.e.state.objectives["fac"].owner = Side.BLUE       # ours: we know
        self.d.on_event({"kind": "scenery_destroyed", "object": {"name": "2"}})
        self.assertEqual(self.news[1:], ["Fac: 100% destroyed"])

    async def test_a_bridge_destroyed_in_dcs_is_kept_and_put_back_down_near_players(self):
        self.d.on_event({"kind": "scenery_destroyed", "object": {"name": "777"}})
        self.assertEqual(self.e.state.objectives["br1"].feature_damage, {"span": 1.0})
        self.assertEqual(self.news, ["Br1 destroyed: the road over it is cut"])
        await self.d.on_mission()   # the next mission: it's whole again in DCS
        await self.d.tick()
        self.assertEqual(self.calls, [])                       # nobody near
        self.e.air_bubble.observers = [Observer(Pos(10 * KM, 0))]
        with mock.patch.object(damage, "BLAST_WAIT_S", 0):
            await self.d.tick()
            await self.d.task
        blasts = [d["power"] for op, d in self.calls if d.get("how") == "explode"]
        self.assertEqual(blasts, [250.0, 500.0, 1000.0])       # bigger until it's down
        self.assertTrue(all(d["pos"] == {"x": 5.0, "y": 6.0} for op, d in self.calls if d.get("how") == "explode"))
        self.calls.clear()
        await self.d.tick()
        self.assertEqual(self.calls, [])                       # once a mission

    async def test_whats_destroyed_this_mission_isnt_put_back_down_in_it(self):
        self.e.air_bubble.observers = [Observer(Pos(30 * KM, 0))]
        self.d.on_event({"kind": "scenery_destroyed", "object": {"name": "1"}})
        await self.d.tick()
        self.assertIsNone(self.d.task)
        self.d.on_event({"kind": "scenery_destroyed", "object": {"name": "2"}})   # the next bomb counts too
        self.assertEqual(self.e.state.objectives["fac"].feature_damage, {"obj_1": 1.0, "obj_2": 1.0})

    async def test_a_damaged_runway_is_cratered_once_a_mission(self):
        base = obj("ab", 0, ObjectiveType.AIRBASE, "Syria", [Feature("rwy_0", "31", 1.0)])
        base.dcs_airbase = "Ab"
        self.e.scenario.theater.objectives["ab"] = base
        os_ = self.e.state.objectives["ab"] = ObjectiveState("ab", Side.RED, feature_damage={"rwy_0": 0.3})
        rw = {"name": "31", "course": 0.8, "length": 2000, "width": 45, "pos": {"x": 0, "y": 0}}
        self.e.airbases = {"Ab": {"runways": [rw]}}
        self.e.air_bubble.observers = [Observer(Pos(10 * KM, 0))]
        sent = []

        async def mission_call(op, data, timeout=None):
            sent.append((op, data["points"]))
            return {"done": 1, "blocked": [2] if len(sent) == 1 else {}}   # a jet by the second one, then gone
        self.e.mission_call = mission_call
        with mock.patch.object(damage, "CRATER_WAIT_S", 0):
            await self.d.tick()
            await self.d.task
        self.assertEqual([(op, len(p)) for op, p in sent], [("crater", 2), ("crater", 1)])
        self.assertEqual(sent[1][1][0], sent[0][1][1])
        await self.d.tick()
        self.assertEqual(len(sent), 2)
        self.assertEqual(os_.feature_damage, {"rwy_0": 0.3})   # shown, not added to

    def runway(self, **damaged):
        """Red airbase ``ab``: a 2 km runway 45 m wide, 0.8 rad west of north; and a point on it."""
        import math
        base = obj("ab", 0, ObjectiveType.AIRBASE, "Syria", [Feature("rwy_0", "31", 1.0)])
        base.dcs_airbase = "Ab"
        self.e.scenario.theater.objectives["ab"] = base
        os_ = self.e.state.objectives["ab"] = ObjectiveState("ab", Side.RED, feature_damage=damaged)
        self.e.airbases = {"Ab": {"runways": [{"name": 31, "course": 0.8, "length": 2000, "width": 45,
                                               "pos": {"x": 100, "y": 200}}]}}
        ux, uy = math.cos(-0.8), math.sin(-0.8)

        def bomb(along, across, kg=90.0, weapon="weapons.bombs.Mk_82", shooter=None):
            self.d.on_event({"kind": "impact", "weapon": weapon, "explosive": kg, "shooter": shooter,
                             "pos": {"x": 100 + along * ux - across * uy, "y": 200 + along * uy + across * ux}})
        return os_, bomb

    async def test_bombs_on_a_runway_damage_it(self):
        os_, bomb = self.runway()
        for along, across in ((0, 40), (0, -40), (1050, 0), (-1050, 0)):
            bomb(along, across)
        self.assertEqual(os_.feature_damage, {})               # beside it, and off its ends
        bomb(-900, 20)
        bomb(900, -20)
        self.assertAlmostEqual(os_.feature_damage["rwy_0"], 0.2)
        self.e.air_bubble.observers = [Observer(Pos(0, 0))]
        await self.d.tick()
        self.assertIsNone(self.d.task)                         # its craters are there: no more this mission
        self.assertEqual(self.news, [])                        # more may be falling
        with mock.patch.object(damage, "ATTACK_S", 0):
            await self.d.tick()
            await self.d.tick()
        self.assertEqual(self.news, [])                        # the enemy's: a debrief or recon tells
        os_.owner = Side.BLUE
        bomb(900, -20)
        with mock.patch.object(damage, "ATTACK_S", 0):
            await self.d.tick()
        self.assertEqual(self.news, ["Ab's runway hit by 1 bomb: 30% down, fully repaired in about 8 h"])
        for _ in range(12):
            bomb(0, 0)
        self.assertEqual(os_.feature_damage, {"rwy_0": 1.0})

    def test_bigger_bombs_do_more_and_runway_bombs_most(self):
        mk82, mk84 = damage.bomb_damage("Mk_82", 90), damage.bomb_damage("Mk_84", 430)
        self.assertAlmostEqual(mk82, 0.1)
        self.assertTrue(0.2 < mk84 < 0.3)
        self.assertAlmostEqual(damage.bomb_damage("weapons.bombs.Durandal", 90), 0.2)
        self.assertEqual(damage.bomb_damage("big", 1e6), damage.BOMB_MAX)

    async def test_a_players_bombs_on_a_runway_are_a_strike_for_intel(self):
        os_, bomb = self.runway()
        seen = []

        def strike(side, target, fid, callsign):
            seen.append((side, target, fid, dict(os_.feature_damage)))
            return SimpleNamespace(hits=False)
        self.e.roster = SimpleNamespace(intel=SimpleNamespace(strike=strike))
        self.e.state.flights["f1"] = SimpleNamespace(id="f1", squadron_id="hogs", callsign="Enfield 1")
        self.e.state.squadrons["hogs"] = SimpleNamespace(side=Side.BLUE)
        bomb(0, 0, shooter={"name": "fl:f1#1", "player": "Viper"})
        self.assertEqual(seen, [(Side.BLUE, "ab", "f1", {})])  # what the side knew: before the damage
        with mock.patch.object(damage, "ATTACK_S", 0):
            await self.d.tick()
        self.assertEqual(self.news, [])                        # theirs to say
        self.e.state.objectives["fac"].owner = Side.RED
        self.d.on_event({"kind": "kill", "killer": {"name": "fl:f1#1"}, "victim": {"name": "1"}})
        self.assertEqual(seen[-1][1:3], ("fac", "f1"))         # and a site's building
        os_.owner = Side.BLUE
        bomb(0, 0, shooter={"name": "fl:f1#1"})            # its own side's: damage, not a strike
        self.assertEqual(len(seen), 2)
        self.assertAlmostEqual(os_.feature_damage["rwy_0"], 0.2)

    def test_craters_leave_half_the_runway_until_its_nearly_closed(self):
        import math
        rw = {"course": 0.8, "length": 2000, "width": 45, "pos": {"x": 100, "y": 200}}
        ux, uy = math.cos(-0.8), math.sin(-0.8)

        def place(p):
            return (p.x - 100) * ux + (p.y - 200) * uy, -(p.x - 100) * uy + (p.y - 200) * ux
        full = [place(p) for p in damage.craters(rw, 1.0, "k")]
        self.assertEqual(len(full), damage.CRATERS)
        self.assertTrue(all(abs(a) <= 800 for a, _ in full))
        self.assertEqual(len({round(o, 3) for _, o in full[:4]}), 1)
        self.assertAlmostEqual(abs(full[0][1]), 45 * damage.CRATER_ASIDE)
        self.assertTrue(all(abs(o) < 1e-6 for _, o in full[4:]))
        self.assertEqual(damage.craters(rw, 0.3, "k"), damage.craters(rw, 1.0, "k")[:2])   # repaired: fewer, the same
        self.assertEqual(damage.craters(rw, 0.0, "k"), [])

    async def test_our_own_blasts_kills_dont_count(self):
        self.d.quiet["fac"] = time.monotonic() + 10
        self.d.on_event({"kind": "scenery_destroyed", "object": {"name": "1"}})
        self.assertEqual(self.e.state.objectives["fac"].feature_damage, {})
        self.d.quiet.clear()
        self.d.on_event({"kind": "scenery_destroyed", "object": {"name": "1"}})
        self.assertEqual(self.e.state.objectives["fac"].feature_damage, {"obj_1": 1.0})
        self.assertEqual(self.news, ["Fac: 50% destroyed"])


if __name__ == "__main__":
    unittest.main()
