"""An airfield's works (campaign/airfield_works.py): where they go and what they're made of."""
import math
import unittest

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
