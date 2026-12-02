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

    def test_along_a_path(self):
        path = [Pos(0, 0), Pos(10 * KM, 0), Pos(10 * KM, 10 * KM)]
        self.assertEqual(routing.back_along(path, 5 * KM), Pos(10 * KM, 5 * KM))
        self.assertEqual(routing.back_along(path, 15 * KM), Pos(5 * KM, 0))
        head, tail = routing.cut_at(path, Pos(10 * KM, 4 * KM))
        self.assertEqual(head, [Pos(0, 0), Pos(10 * KM, 0), Pos(10 * KM, 4 * KM)])
        self.assertEqual(tail, [Pos(10 * KM, 4 * KM), Pos(10 * KM, 10 * KM)])


if __name__ == "__main__":
    unittest.main()
