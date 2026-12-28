"""Flights sent to something urgent in the air (campaign/diverts.py)."""
import unittest
from types import SimpleNamespace
from unittest import mock

from campaign import diverts as dv, geo
from campaign.debrief import Debrief, Debriefs, Pilot, Target
from campaign.diverts import Desk, Diverts, Need
from campaign.model import Battle, Flight, FlightState, GroundRole, Package, Pos, Side, SpawnState, StartMode, Waypoint
from campaign.persist import dumps, loads
from campaign.server import Engine, load_scenario
from tests.test_server import FakeMission, settings

B, R, NM = Side.BLUE, Side.RED, 1852.0


class Base(unittest.IsolatedAsyncioTestCase):
    """A new Southern Syria war with nothing planned: flights and trouble as each test puts them."""

    def setUp(self):
        self.dcs = FakeMission()
        self.e = Engine(settings(), load_scenario("southern_syria"), mission_call=self.dcs.call, hooks_call=mock.AsyncMock())
        self.st, self.d = self.e.state, self.e.diverts
        self.st.clock = 7200.0
        for u in [u for u in self.st.ground_units.values() if u.role is GroundRole.SAM]:
            del self.st.ground_units[u.id]
        self.objs = self.e.scenario.theater.objectives
        self.town = next(i for i, o in sorted(self.objs.items()) if i in self.st.objectives and self.st.objectives[i].owner is R
                         and self.d.gw.at(i, R) and o.type.name == "CITY")
        self.at = self.objs[self.town].pos
        self.far = Pos(self.at.x, self.at.y + 200_000)

    def battle(self, attacker=R):
        self.st.battles[self.town] = Battle(self.town, attacker, 0.0)
        if attacker is R:   # its attackers: whoever's there
            for u in self.d.gw.at(self.town, R):
                u.battle = self.town
            self.d.planner.battle_targets = lambda side, at: self.d.gw.at(at, R)

    def flight(self, fid, nm, mission="BAI", squadron="blue_hornets", players=False, station=False):
        pos = Pos(self.at.x - nm * NM, self.at.y)
        sq = self.st.squadrons[squadron]
        base = self.objs[sq.base_id].pos
        wp = Waypoint(self.far, 5000, action="ORBIT", params={"duration_s": 3600}) if station else Waypoint(self.far, 5000, action="CAS")
        self.st.packages[f"p_{fid}"] = Package(f"p_{fid}", sq.side, "old", self.st.clock + 600, [fid])
        f = Flight(fid, f"p_{fid}", sq.id, fid.title(), mission, 2, "AIM-9X*2, AIM-120C-5*1, GBU-38*4, GBU-12*4, ATFLIR, FUEL",
                   [Waypoint(pos, 5000), wp, Waypoint(base, 0, action="LAND", params={"base": sq.base_id})],
                   takeoff_time=self.st.clock - 600, state=FlightState.ENROUTE, pos=pos, next_wp=1, start=StartMode.AIR)
        if players:
            f.committed, f.client_group, f.spawn, f.player_seats = True, f"{fid} grp", SpawnState.SPAWNED, {1: "abc"}
            f.dcs_group = f.client_group
            self.e.air.client.add(fid)
        self.st.flights[fid] = f
        return f

    async def go(self, seconds=60.0):
        self.st.clock += seconds
        self.d.advance(self.st.clock - seconds, self.st.clock)
        await self.d.tick()
        await self.settle()

    async def settle(self):
        while self.e.tasks:
            await __import__("asyncio").gather(*list(self.e.tasks))

    def ops(self, op):
        return [d for o, d in self.dcs.calls if o == op]


class WhoGoes(Base):
    async def test_the_nearest_ai_flight_goes_to_troops_in_contact(self):
        near, far = self.flight("near", 25), self.flight("far", 45)
        self.battle()
        await self.go()
        self.assertEqual((near.mission, self.st.target_id(near)), ("CAS", self.town))
        self.assertLess(dv._d(near.waypoints[near.next_wp].pos, self.at), 9000)
        self.assertEqual(near.waypoints[-1].action, "LAND")
        self.assertIsNone(far.waypoints[1].params.get("divert"))
        await self.go(120)         # help's on its way: nobody else is sent
        self.assertNotIn("far", self.d.active)

    async def test_who_cant(self):
        self.battle()
        home, out, spent, strike, low = (self.flight(n, 25) for n in ("home", "out", "spent", "strike", "low"))
        home.pos = self.objs[self.st.squadrons["blue_hornets"].base_id].pos
        out.pos = Pos(self.at.x - 70 * NM, self.at.y)
        spent.next_wp = 2                              # it has attacked
        strike.mission = "STRIKE"
        low.takeoff_time -= 6 * 3600                   # no fuel left for it
        await self.go()
        self.assertEqual(self.d.active, {})

    async def test_not_through_sam_cover(self):
        from campaign import routing
        self.flight("near", 25)
        self.battle()
        self.d.planner.threats = lambda side: routing.Threats([routing.Ring(self.at, 40_000, 0.5, "x")])
        await self.go()
        self.assertEqual(self.d.active, {})

    async def test_a_cas_flight_for_a_fight_isnt_taken_off_it(self):
        f = self.flight("near", 25, "CAS")
        self.battle()
        self.d.air._targets = lambda *a: ["somebody"]
        await self.go()
        self.assertEqual(self.d.active, {})
        self.d.air._targets = lambda *a: []            # nothing left there: it goes
        await self.go()
        self.assertIn(f.id, self.d.active)

    async def test_our_winning_attack_needs_nobody(self):
        self.flight("near", 25)
        self.battle(attacker=B)
        self.d.gw.strengths = lambda b: (0.9, 0.4)
        self.assertEqual(self.d._contacts(), [])
        self.d.gw.strengths = lambda b: (0.3, 0.4)
        self.assertEqual([n.kind for n in self.d._contacts()], ["tic"])

    async def test_fighters_going_for_the_awacs(self):
        cap = self.flight("cap", 30, "CAP", station=True)
        cap.pos = self.far
        cap.hold_until = self.st.clock + 1000
        aw = self.flight("magic", 0, "AWACS", "blue_sentries")
        aw.pos = Pos(self.far.x - 40 * NM, self.far.y)
        red = next(q for q in self.st.squadrons.values() if q.side is R)
        g = self.flight("bandit", 0, "INTERCEPT", red.id)
        g.pos, g.waypoints[1].pos = Pos(aw.pos.x, aw.pos.y + 70_000), aw.pos
        self.st.packages["p_cap"].target_id = "support_cover"     # guarding the tankers: it stays
        await self.go()
        self.assertEqual(self.d.active, {})
        self.st.packages["p_cap"].target_id = "front"
        await self.go()
        w = cap.waypoints[cap.next_wp]
        self.assertEqual((w.action, w.params["divert"], cap.mission), ("ORBIT", True, "CAP"))
        self.assertAlmostEqual(dv._d(w.pos, aw.pos), 10_000, delta=1)
        back = cap.waypoints[cap.next_wp + 1]          # then what was left of its time on station
        self.assertEqual((back.pos, back.params["duration_s"]), (self.far, 880))

    async def test_an_ai_flight_in_dcs_gets_its_route_there(self):
        f = self.flight("near", 25)
        f.spawn, f.dcs_group, f.hdg, f.alt_m, f.speed_ms = SpawnState.SPAWNED, "f:near", 0.0, 5000.0, 200.0
        self.battle()
        home = self.objs[self.st.squadrons["blue_hornets"].base_id]
        self.e.airbases = {home.dcs_airbase: {"name": home.dcs_airbase, "id": 42, "pos": {"x": 0, "y": 0}}}
        await self.go()
        (sent,) = self.ops("set_route")
        self.assertEqual(sent["group"], "f:near")
        self.assertTrue(any(dv._d(Pos(p["x"], p["y"]), self.at) < 9000 for p in sent["points"]))
        # DCS can't: it goes on with what it was doing.
        g = self.flight("other", 25)
        g.spawn, g.dcs_group = SpawnState.SPAWNED, "f:other"
        self.d.reroute = mock.AsyncMock(side_effect=RuntimeError("gone"))
        self.d.send(g, Need("tic:x", "tic", 1, self.town, self.at))
        await self.d.tick()
        self.assertEqual((g.mission, g.waypoints[1].pos), ("BAI", self.far))

    async def test_saved(self):
        self.flight("near", 25)
        self.battle()
        await self.go()
        again = Engine(settings(), load_scenario("southern_syria"), loads(dumps(self.e.snapshot())), mission_call=self.dcs.call)
        self.assertEqual(set(again.diverts.active), {"near"})
        self.assertEqual(again.diverts.active["near"].need.pos, self.d.active["near"].need.pos)
        self.assertEqual(again.diverts.asked, self.d.asked)


class Players(Base):
    async def asyncSetUp(self):
        self.f = self.flight("colt", 30, players=True)
        self.ai = self.flight("ai", 25)              # nearer, but players count as nearer still
        self.battle()
        await self.go()

    def pick(self, what):
        self.d.on_event({"kind": "menu_select", "key": f"divert:{what}", "audience": "group:colt grp", "group": "colt grp"})

    async def test_theyre_asked_first(self):
        self.assertEqual(set(self.d.offers), {"colt"})
        self.assertEqual(self.d.active, {})
        text = self.dcs.messages[-1]
        for want in ("Colt, can you take a new tasking?", self.objs[self.town].name, "From you: ", "30 nm", "N3", "No SAM site known", "within 3 minutes"):
            self.assertIn(want, text)
        menu = self.ops("menu")[-1]
        self.assertEqual((menu["audience"], [i["label"] for i in menu["items"]]), ("group:colt grp", ["Accept", "Decline", "Say again"]))

    async def test_accepting(self):
        self.pick("accept")
        await self.settle()
        self.assertEqual((self.f.mission, self.st.target_id(self.f)), ("CAS", self.town))
        self.assertEqual(self.ops("set_route"), [])           # nobody flies their jet for them
        self.assertEqual(self.ops("draw")[-1]["audience"], "group:colt grp")
        self.assertIn("it's yours", self.dcs.messages[-1])
        self.assertEqual(self.e.target_name(self.f), self.objs[self.town].name)
        await self.go()
        self.assertEqual(self.ai.mission, "BAI")
        # Over the target, and round it: still theirs.
        self.f.next_wp += 1
        await self.go()
        self.assertIn("colt", self.d.active)
        del self.st.battles[self.town]
        await self.go()
        self.assertIn("the fight's over", self.dcs.messages[-1])
        self.assertEqual((self.d.active, self.ops("menu")[-1]["items"]), ({}, []))

    async def test_declining(self):
        self.pick("decline")
        await self.settle()
        self.assertEqual((self.f.mission, self.f.waypoints[1].pos), ("BAI", self.far))
        self.assertEqual(self.ops("menu")[-1]["items"], [])
        await self.go()
        self.assertEqual(self.st.target_id(self.ai), self.town)     # the next best
        self.assertEqual(self.d.offers, {})

    async def test_no_answer(self):
        await self.go(120)
        self.assertIn("colt", self.d.offers)
        await self.go(120)
        self.assertEqual((self.d.offers, set(self.d.active)), ({}, {"ai"}))

    async def test_giving_it_back(self):
        self.pick("accept")
        self.pick("back")
        await self.settle()
        self.assertEqual((self.f.mission, self.f.waypoints[1].pos, self.f.target_id), ("BAI", self.far, ""))
        await self.go()
        self.assertEqual(set(self.d.active), {"ai"})

    async def test_gone_before_they_answer(self):
        del self.st.battles[self.town]
        await self.go()
        self.assertIn("disregard", self.dcs.messages[-1])
        self.pick("accept")                                         # too late
        self.assertEqual(self.d.active, {})

    async def test_another_groups_menu_is_ignored(self):
        self.d.on_event({"kind": "menu_select", "key": "divert:accept", "group": "somebody else"})
        self.assertEqual(self.d.active, {})

    async def test_the_debrief_asks_about_the_new_target(self):
        deb = self.e.debriefs
        deb.all.append(Debrief("colt", "Colt", "BAI", B, 0.0, [Target("old one", "old")], {"abc": Pilot("abc", "A", 1, 0.0)}))
        self.pick("accept")
        self.assertEqual([t.name for t in deb.all[0].targets], [f"enemy forces at {self.objs[self.town].name}"])
        self.assertEqual(deb.all[0].mission, "CAS")

    async def test_it_had_attacked_already(self):
        deb = self.e.debriefs
        deb.all.append(Debrief("colt", "Colt", "BAI", B, 0.0, [Target("old one", "old")], {"abc": Pilot("abc", "A", 1, 0.0)}))
        self.f.next_wp = 2
        self.pick("accept")
        self.assertEqual([t.name for t in deb.all[0].targets], ["old one", f"enemy forces at {self.objs[self.town].name}"])
        self.assertEqual(self.e.target_name(self.f), self.objs[self.town].name)   # the map: what it's on now


class Words(unittest.TestCase):
    def test_grids(self):
        self.assertEqual(geo.mgrs(38.8977, -77.0365, 5), "18S UJ 23394 07395")     # the White House
        self.assertEqual(geo.mgrs(38.8977, -77.0365), "18S UJ 2339 0739")
        self.assertEqual(geo.mgrs(-33.8568, 151.2153)[:6], "56H LH")               # Sydney
        self.assertTrue(geo.mgrs(33.5, 36.3).startswith("37S BT "))                # Damascus

    def test_about(self):
        self.assertEqual([dv.about(n) for n in (3, 6, 23)], ["a few", "about 5", "about 25"])

    def test_armed(self):
        f = SimpleNamespace(loadout="AIM-9X*2, AIM-120C-5*6, FUEL*3", pylons=None)
        self.assertFalse(dv.armed("FA-18C_hornet", f))
        self.assertTrue(dv.armed("A-10C_2", f))


if __name__ == "__main__":
    unittest.main()
