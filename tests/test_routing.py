"""campaign/routing.py: routes round SAM rings."""
import unittest

from campaign import routing
from campaign.model import Pos

KM = 1000.0


class RoutingTests(unittest.TestCase):
    def test_exposure_is_the_share_of_the_ring_flown_through(self):
        th = routing.Threats([routing.Ring(Pos(0, 0), 10 * KM, 0.05, "a")])
        self.assertAlmostEqual(th.exposure([Pos(-20 * KM, 0), Pos(20 * KM, 0)]), 0.05, places=3)   # through the middle
        self.assertAlmostEqual(th.exposure([Pos(-20 * KM, 0), Pos(0, 0)]), 0.025, places=3)        # halfway in
        self.assertEqual(th.exposure([Pos(-20 * KM, 20 * KM), Pos(20 * KM, 20 * KM)]), 0.0)         # past it
        self.assertEqual(th.without(["a"]).exposure([Pos(-20 * KM, 0), Pos(20 * KM, 0)]), 0.0)

    def test_through_the_gap_in_a_wall(self):
        # SA-10-like rings along x = 0, a gap between y -70 km and +10 km.
        th = routing.Threats([routing.Ring(Pos(0, y * KM), 60 * KM, 0.07, str(y)) for y in (-260, -130, 70)])
        a, b = Pos(-150 * KM, -100 * KM), Pos(150 * KM, -100 * KM)
        way = routing.Field(b, th, [a]).path(a)
        self.assertGreater(th.exposure([a, b]), 0.05)
        self.assertEqual(th.exposure(way), 0.0)
        self.assertEqual((way[0], way[-1]), (a, b))
        self.assertLessEqual(len(way), 5)                                  # a few turn points, not the grid
        self.assertLess(routing.length(way), 1.1 * routing.length([a, b]))

    def test_the_weakest_crossing_when_there_is_no_gap(self):
        th = routing.Threats([routing.Ring(Pos(0, y * KM), 60 * KM, 0.07, str(y)) for y in range(-300, 301, 100)])
        a, b = Pos(-150 * KM, 0), Pos(150 * KM, 0)
        way = routing.Field(b, th, [a]).path(a)
        self.assertLess(th.exposure(way), th.exposure([a, b]))

    def test_ground_is_the_nearest_objectives_side(self):
        g = routing.Ground([Pos(0, 0)], [Pos(100 * KM, 0)])
        self.assertAlmostEqual(g.depth(Pos(22.5 * KM, 2.5 * KM)), 27.5 * KM, delta=0.5 * KM)   # 27.5 km behind the front
        self.assertLess(g.depth(Pos(70 * KM, 0)), 0)                                         # theirs
        self.assertAlmostEqual(g.enemy_m([Pos(0, 0), Pos(100 * KM, 0)]), 50 * KM, delta=5 * KM)
        self.assertEqual(routing.Ground([], [Pos(0, 0)]).depth(Pos(5 * KM, 0)), float("-inf"))

    def test_the_way_goes_round_through_our_side(self):
        # Item 55: the front along y = 0 (ours south), with an enemy salient south of it round
        # (0, -40 km), 100 km across. Straight from a to b crosses it; round it is not much longer.
        ours = [Pos(x * KM, -50 * KM) for x in range(-300, 301, 50) if abs(x) > 50] + [Pos(0, -160 * KM)]
        theirs = [Pos(x * KM, 50 * KM) for x in range(-300, 301, 50)] + [Pos(0, -40 * KM)]
        g = routing.Ground(ours, theirs)
        a, b = Pos(-150 * KM, -60 * KM), Pos(150 * KM, -60 * KM)
        th = routing.Threats([])
        self.assertEqual(routing.Field(b, th, [a]).path(a), [a, b])           # without: straight across
        way = routing.Field(b, th, [a], g).path(a)
        self.assertGreater(g.enemy_m([a, b]), 20 * KM)
        self.assertEqual(g.enemy_m(way), 0.0)
        self.assertLess(routing.length(way), 1.1 * routing.length([a, b]))

    def test_along_a_path(self):
        path = [Pos(0, 0), Pos(10 * KM, 0), Pos(10 * KM, 10 * KM)]
        self.assertEqual(routing.back_along(path, 5 * KM), Pos(10 * KM, 5 * KM))
        self.assertEqual(routing.back_along(path, 15 * KM), Pos(5 * KM, 0))
        head, tail = routing.cut_at(path, Pos(10 * KM, 4 * KM))
        self.assertEqual(head, [Pos(0, 0), Pos(10 * KM, 0), Pos(10 * KM, 4 * KM)])
        self.assertEqual(tail, [Pos(10 * KM, 4 * KM), Pos(10 * KM, 10 * KM)])


if __name__ == "__main__":
    unittest.main()
