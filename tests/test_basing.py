"""Cratered runways: who can still fly, who moves, who waits (campaign/basing.py)."""
import unittest

from campaign import basing
from campaign.damage import crater_slots
from campaign.ground_war import GroundWar, SideOrders
from campaign.model import Feature, FlightState, Link, ObjectiveState, ObjectiveType, Package, Pos, Side, Waypoint
from campaign.planner import Planner
from tests.test_air_war import KM, Sky, obj


class BasingTests(unittest.TestCase):
    """Sky's bab (blue, 2,500 m) with another blue airbase, safe, behind it."""

    def setUp(self):
        self.s = s = Sky()
        rwy = [Feature("rwy_0", "1", 1.0)]
        s.theater.objectives["back"] = obj("back", -150 * KM, ObjectiveType.AIRBASE, feats=rwy)
        s.theater.links.append(Link("back", "bab", "road", length_m=90 * KM))
        s.state.objectives["back"] = ObjectiveState("back", Side.BLUE)
        gw = GroundWar(s.state, s.theater, {Side.BLUE: SideOrders("attack", "rab", "Coalition"),
                                            Side.RED: SideOrders("defend", None, "Syria", frozenset({"Syria"}))})
        self.p = Planner(s.state, s.theater, {Side.BLUE: "offensive", Side.RED: "defensive"}, gw, s.air)
        self.b = self.p.basing
        self.said = []
        self.b.notify = self.said.append
        self.hogs, self.vipers = s.state.squadrons["hogs"], s.state.squadrons["vipers"]

    def crater(self, damage, oid="bab"):
        self.s.state.objectives[oid].feature_damage = {"rwy_0": damage} if damage else {}

    def ferries(self, sq):
        return [f for f in self.s.state.flights.values() if f.squadron_id == sq.id and f.mission == "FERRY"]

    def planned(self, fid, sq, pkg="p1"):
        f = self.s.flight(fid, sq.id, "CAS", [Waypoint(Pos(40 * KM, 0), 5000, action="CAS"),
                                              Waypoint(Pos(-60 * KM, 0), 0, action="LAND", params={"base": "bab"})], pkg=pkg)
        f.state, f.takeoff_time = FlightState.PLANNED, 600.0
        self.s.state.packages.setdefault(pkg, Package(pkg, Side.BLUE, "front", 0.0, [])).flight_ids.append(fid)
        return f

    def test_clear_stretch_shrinks_with_damage(self):
        got = [basing.clear_m(2500, d, "k") for d in (0, 0.15, 0.3, 0.6, 1.0)]
        self.assertEqual(got[0], 2500)
        self.assertEqual(got, sorted(got, reverse=True))
        self.assertLess(got[-1], 1000)
        self.assertEqual(len(crater_slots(0.6, "k")), 4)

    def test_what_needs_the_length_cant_go_what_doesnt_can(self):
        self.crater(0.3)
        self.b.lengths["bab"] = {"1": 1000 / (self.b.clear("bab") / 2500) * 1.05}   # about 1,050 m clear
        self.assertTrue(self.b.can_fly(self.vipers))     # 1,000 m
        self.assertFalse(self.b.can_fly(self.hogs))      # 1,200 m
        self.assertTrue(self.b.can_fly(self.hogs, when=8 * 3600))   # repaired by then

    def test_an_undamaged_second_runway_will_do(self):
        self.s.theater.objectives["bab"].features = [Feature("rwy_0", "1", 0.5), Feature("rwy_1", "2", 0.5)]
        self.crater(1.0)
        self.assertTrue(self.b.can_fly(self.hogs))

    def test_a_squadron_ferries_out_and_comes_home(self):
        self.crater(0.6)
        self.b.step()
        self.assertEqual((self.hogs.moving_to, self.hogs.home_id, self.hogs.base_id), ("back", "bab", "bab"))
        fs = self.ferries(self.hogs)
        self.assertEqual(sum(f.aircraft for f in fs), 8)
        self.assertTrue(all(f.waypoints[-1].params["base"] == "back" for f in fs))
        self.assertIn("Hogs moves to Back", " ".join(self.said))
        self.assertFalse(self.b.can_fly(self.hogs, when=1e6))   # nothing else meanwhile
        self.b.step()
        self.assertEqual(self.hogs.base_id, "bab")              # its flights aren't off yet
        self.assertEqual(len(self.ferries(self.hogs)), len(fs))
        for f in fs:
            f.state = FlightState.ENROUTE
        self.b.step()
        self.assertEqual((self.hogs.base_id, self.hogs.moving_to), ("back", ""))
        self.assertTrue(self.b.can_fly(self.hogs))
        self.crater(0)
        self.b.step()
        self.assertEqual(self.hogs.moving_to, "bab")
        for f in self.ferries(self.hogs):
            f.state = FlightState.ENROUTE
        self.b.step()
        self.assertEqual((self.hogs.base_id, self.hogs.home_id), ("bab", ""))

    def test_nowhere_to_go_it_waits_for_the_repair(self):
        self.s.state.objectives["back"].owner = Side.RED
        self.crater(0.6)
        self.b.step()
        self.b.step()
        self.assertEqual((self.hogs.moving_to, self.ferries(self.hogs)), ("", []))
        self.assertEqual(sum("Hogs can't take off" in t for t in self.said), 1)
        self.assertIsNone(self.p.squadron_for(Side.BLUE, "CAS", Pos(40 * KM, 0), 2, self.p.reserved()))
        self.crater(0)
        self.b.step()
        self.assertFalse(self.hogs.grounded)
        self.assertIsNotNone(self.p.squadron_for(Side.BLUE, "CAS", Pos(40 * KM, 0), 2, self.p.reserved()))

    def test_planned_flights_go_with_their_package_but_not_a_players(self):
        self.s.state.objectives["back"].owner = Side.RED
        self.planned("a", self.hogs), self.planned("b", self.vipers)
        mine = self.planned("c", self.hogs, pkg="p2")
        mine.committed = True
        self.crater(0.6)
        self.b.step()
        self.assertEqual({f.id for f in self.s.state.flights.values()}, {"c"})

    def test_flights_out_land_at_the_new_base(self):
        f = self.planned("a", self.hogs)
        f.state = FlightState.ENROUTE
        self.crater(0.6)
        self.b.step()
        self.assertEqual((f.waypoints[-1].params, f.waypoints[-1].pos), ({"base": "back"}, Pos(-150 * KM, 0)))

    def test_the_new_base_lost_on_the_way(self):
        self.crater(0.6)
        self.b.step()
        self.s.state.objectives["back"].owner = Side.RED
        self.b.step()
        self.assertEqual((self.hogs.moving_to, self.hogs.base_id, self.ferries(self.hogs)), ("", "bab", []))

    def test_no_scramble_from_a_cratered_runway(self):
        self.assertIsNotNone(self.s.air._interceptors(Side.BLUE, Pos(0, 0)))
        self.crater(1.0)
        self.assertIsNone(self.s.air._interceptors(Side.BLUE, Pos(0, 0)))


if __name__ == "__main__":
    unittest.main()
