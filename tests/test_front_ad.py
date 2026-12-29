"""Light flak and MANPADS along the front (campaign/front_ad.py, backlog item 8)."""
import unittest
from unittest import mock

from campaign import combat, front_ad as fa
from campaign.bubble import strength
from campaign.catalog import THREAT_RANGE_M
from campaign.model import GroundUnit, ObjectiveType, Pos, Side, SpawnState
from campaign.persist import decode, encode
from campaign.templates import TEMPLATES
from tests.test_ground_war import World

HOUR = 3600.0


class KitTests(unittest.TestCase):
    def test_each_places_own_and_the_same_all_campaign(self):
        for side in (Side.RED, Side.BLUE):
            kits = [fa.kit_for(f"t{i}", side, False, 1) for i in range(60)]
            self.assertEqual(kits, [fa.kit_for(f"t{i}", side, False, 1) for i in range(60)])
            some = sum(1 for k in kits if fa.MANPADS[side] in k)
            self.assertTrue(25 < some < 55, some)                    # not all of them
            lo, hi = fa.GUN_COUNT[side]
            for k in kits:
                self.assertTrue(lo <= sum(n for t, n in k.items() if t != fa.MANPADS[side]) <= hi, k)
                self.assertTrue(all(t in THREAT_RANGE_M and t in combat.GROUND_TYPES for t in k))

    def test_an_airbase_has_its_own_guns(self):
        for i in range(20):
            self.assertTrue(set(fa.kit_for(f"ab{i}", Side.RED, True, 1)) <= {fa.MANPADS[Side.RED]})

    def test_formations_have_a_gun_truck_not_soldiers(self):
        for name in ("red_old_tank_bn", "red_mech_bn", "red_art_bn"):
            comp = TEMPLATES[name].composition
            self.assertEqual(comp["Ural-375 ZU-23"], 1)
            self.assertNotIn(fa.MANPADS[Side.RED], comp)


class FrontTests(unittest.TestCase):
    """home (blue) - mid (blue) - front (red) - deep (red)."""

    def setUp(self):
        self.w = World(garrisons=True)
        self.patch = mock.patch.object(fa, "MANPADS_CHANCE", 1.0)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.war = self.w.war(blue="defend")

    def g(self, oid):
        return self.war.garrison(oid)

    def test_only_the_places_at_the_front_and_from_the_start(self):
        before = {o: dict(self.g(o).composition) for o in ("home", "mid", "front", "deep")}
        self.w.run(self.war, 0.1)
        self.assertEqual(self.g("home").composition, before["home"])
        self.assertEqual(self.g("deep").composition, before["deep"])
        self.assertIn(fa.MANPADS[Side.RED], self.g("front").composition)
        self.assertIn(fa.MANPADS[Side.BLUE], self.g("mid").composition)
        f = self.g("front")
        self.assertEqual(f.full, strength(f))
        self.assertEqual(sum(f.kit.values()), strength(f) - sum(before["front"].values()))
        self.assertFalse(f.sited)

    def test_a_new_place_at_the_front_gets_it_later_and_the_old_one_loses_it(self):
        self.w.run(self.war, 0.1)
        self.war._capture("front", Side.BLUE)
        self.w.run(self.war, 1.5)
        self.assertEqual((self.g("mid").kit, self.g("mid").kit_at), ({}, 0.0))
        self.assertNotIn(fa.MANPADS[Side.BLUE], self.g("mid").composition)
        self.assertEqual(self.g("mid").full, strength(self.g("mid")))
        self.assertEqual((self.g("front").kit, self.g("deep").kit), ({}, {}))
        self.w.run(self.war, 4)
        self.assertIn(fa.MANPADS[Side.BLUE], self.g("front").composition)
        self.assertIn(fa.MANPADS[Side.RED], self.g("deep").composition)

    def test_losses_are_made_up_a_day_later(self):
        self.w.run(self.war, 0.1)
        g = self.g("front")
        del g.composition[fa.MANPADS[Side.RED]]
        self.w.run(self.war, 12)
        self.assertNotIn(fa.MANPADS[Side.RED], g.composition)
        self.w.run(self.war, 14)
        self.assertEqual(g.composition[fa.MANPADS[Side.RED]], g.kit[fa.MANPADS[Side.RED]])

    def test_never_while_its_in_dcs(self):
        self.g("front").spawn = SpawnState.SPAWNED
        before = dict(self.g("front").composition)
        self.w.run(self.war, 5)
        self.assertEqual(self.g("front").composition, before)

    def test_the_garrisons_own_guns_stay_when_the_kit_leaves(self):
        g = self.g("front")
        own = g.composition["ZU-23 Emplacement"]
        self.war.front_ad._add(g, {"ZU-23 Emplacement": 2}, 10.0)
        g.composition["ZU-23 Emplacement"] -= 1
        self.war.front_ad._leave(g)
        self.assertEqual(g.composition["ZU-23 Emplacement"], own)

    def test_a_save_keeps_it(self):
        self.w.run(self.war, 0.1)
        g = self.g("front")
        comp = dict(g.composition)
        self.w.state.ground_units[g.id] = decode(GroundUnit, encode(g))
        data = self.war.export()
        again = self.w.war(blue="defend")
        again.restore(data)
        self.assertEqual(again.garrison("front").composition, comp)   # not taken for an old save's MANPADS
        self.w.run(again, 2)
        self.assertEqual(again.garrison("front").composition, comp)

    def test_a_launch_is_reported_once(self):
        self.w.run(self.war, 0.1)
        g = self.g("front")
        shot = {"kind": "shot", "shooter": {"name": f"gu:{g.id}#3", "type": fa.MANPADS[Side.RED]}}
        self.w.news.clear()
        self.war.on_event(shot)
        self.war.on_event(shot)
        self.assertEqual(self.w.news, ["shoulder-launched missile fired near Front: stay above 12,000 ft there"])
        self.war.on_event({"kind": "shot", "shooter": {"name": f"gu:{g.id}#4", "type": "Strela-10M3"}})
        self.assertEqual(len(self.w.news), 1)


class WordsTests(unittest.TestCase):
    def test_the_places_near_the_route(self):
        w = World()
        route = [Pos(0, 0), Pos(38_000, 5_000)]
        self.assertEqual(fa.front_places(w.state, w.theater, Side.BLUE), ["front"])
        self.assertEqual(fa.low_places(w.state, w.theater, Side.BLUE, route), ["Front"])
        self.assertEqual(fa.low_places(w.state, w.theater, Side.BLUE, [Pos(0, 0), Pos(10_000, 0)]), [])
        self.assertIs(w.theater.objectives["plant"].type, ObjectiveType.POWER_PLANT)

    def test_the_line(self):
        self.assertEqual(fa.low_text([]), "")
        self.assertTrue(fa.low_text(["A", "B", "C", "D"], 2).endswith("below 12,000 ft near A, B and 2 more"))


if __name__ == "__main__":
    unittest.main()
