"""What industrial sites do for the war (campaign/industry.py)."""
import unittest

from campaign import damage, industry
from campaign.ground_war import GroundWar, SideOrders
from campaign.intel import Intel
from campaign.model import Feature, ObjectiveState, ObjectiveType as T, Side, SideState
from campaign.planner import Planner
from tests.test_air_war import KM, Sky, obj


class IndustryTests(unittest.TestCase):
    """Sky, with red sites: two factories (one with a power plant near), a refinery, two fuel depots."""

    def setUp(self):
        self.s = Sky()
        self.st, self.objs = self.s.state, self.s.theater.objectives
        for oid, x, t in (("fac1", 100, T.FACTORY), ("fac2", 400, T.FACTORY), ("pow", 110, T.POWER_PLANT),
                          ("ref", 200, T.REFINERY), ("fuel1", 210, T.FUEL_DEPOT), ("fuel2", 220, T.FUEL_DEPOT)):
            self.objs[oid] = obj(oid, x * KM, t, "Syria", [Feature("a", oid + "a", 0.5), Feature("b", oid + "b", 0.5)])
            self.st.objectives[oid] = ObjectiveState(oid, Side.RED)

    def hit(self, oid, *feats):
        for f in feats or ("a", "b"):
            damage.destroy(self.st, self.objs, oid, f)

    def vehicles(self, side=Side.RED):
        return industry.vehicles(self.st, self.objs, side)

    def fuel(self, side=Side.RED):
        return industry.fuel(self.st, self.objs, side)

    def test_factories_make_vehicles(self):
        self.assertEqual((self.vehicles(), self.vehicles(Side.BLUE)), (1.0, 1.0))
        self.hit("fac2", "a")
        self.assertAlmostEqual(self.vehicles(), 1 - 0.6 / 4)
        self.hit("fac1")
        self.hit("fac2")
        self.assertAlmostEqual(self.vehicles(), industry.IMPORTED)
        self.assertEqual(self.vehicles(Side.BLUE), 1.0)

    def test_power_feeds_whats_near(self):
        self.hit("pow")
        self.assertAlmostEqual(industry.power(self.st, self.objs, "fac1"), 0.5)
        self.assertEqual(industry.power(self.st, self.objs, "fac2"), 1.0)   # its own generators
        self.assertAlmostEqual(self.vehicles(), 0.4 + 0.6 * 0.75)

    def test_a_site_taken_is_nobodys_loss(self):
        self.hit("fac2")
        self.st.objectives["fac2"].owner = Side.BLUE
        self.assertEqual(self.vehicles(), 1.0)

    def test_fuel(self):
        self.hit("ref")
        self.assertAlmostEqual(self.fuel(), 0.25 + 0.75 / 2)
        self.hit("fuel1")
        self.hit("fuel2")
        self.assertAlmostEqual(self.fuel(), 0.25)
        rab, bab = self.st.objectives["rab"], self.st.objectives["bab"]
        rab.stores = {"fuel": 0.5, "ammo": 0.5}
        bab.stores = {"fuel": 0.5}
        self.s.air._hour()
        self.assertAlmostEqual(rab.stores["fuel"], 0.5 - 0.02 * 0.25, places=3)
        self.assertAlmostEqual(rab.stores["ammo"], 0.48)
        self.assertAlmostEqual(bab.stores["fuel"], 0.48)

    def test_runways_are_repaired_slower_without_power(self):
        self.st.objectives["rab"].feature_damage["rwy_0"] = 0.6
        self.hit("pow")
        self.s.air._hour()
        self.assertAlmostEqual(self.st.objectives["rab"].feature_damage["rwy_0"], 0.58, places=3)
        self.assertAlmostEqual(self.st.objectives["pow"].feature_damage["a"], 1 - 1 / 96)   # a site's own repairs: as before

    def war(self):
        gw = GroundWar(self.st, self.s.theater, {Side.BLUE: SideOrders("attack", "rab", "Coalition"),
                                                 Side.RED: SideOrders("defend", None, "Syria", frozenset({"Syria"}))})
        self.s.air.objs = self.objs
        self.s.air.intel = Intel(self.st, self.s.theater)
        return Planner(self.st, self.s.theater, {Side.BLUE: "offensive", Side.RED: "defensive"}, gw, self.s.air)

    def test_new_vehicles_come_slower(self):
        p = self.war()
        self.st.sides[Side.RED] = SideState(Side.RED, {}, vehicles_per_day=24)
        self.hit("fac1")
        self.hit("fac2")
        p.gw._replace()
        self.assertAlmostEqual(self.st.sides[Side.RED].vehicles_due, industry.IMPORTED)

    def test_a_squadron_waits_longer_for_its_runway_without_power(self):
        p = self.war()
        sq = self.st.squadrons["fulcrums"]
        self.st.objectives["rab"].feature_damage["rwy_0"] = 1.0
        h = p.basing.closed_h(sq)
        self.hit("pow")
        self.assertGreater(h, 0)
        self.assertAlmostEqual(p.basing.closed_h(sq), 2 * h, delta=1)

    def test_the_planner_strikes_sites_it_believes_working(self):
        p = self.war()
        tasks = {t.target_id: t.score for t in p.site_tasks(Side.BLUE)}
        self.assertEqual(set(tasks), {"fac1", "fac2", "pow", "ref", "fuel1", "fuel2"})
        self.assertGreater(tasks["fac1"], tasks["fuel1"])
        self.assertEqual(p.site_tasks(Side.RED), [])            # blue has none
        s = p.intel.strike(Side.BLUE, "ref", "f1", "Colt 1")
        self.assertIsNotNone(s)
        self.hit("ref")
        self.assertNotIn("ref", {t.target_id for t in p.site_tasks(Side.BLUE)})   # held: its result isn't known yet
        p.intel.looked(Side.BLUE, "ref", "recon")
        self.assertNotIn("ref", {t.target_id for t in p.site_tasks(Side.BLUE)})   # seen destroyed


if __name__ == "__main__":
    unittest.main()
