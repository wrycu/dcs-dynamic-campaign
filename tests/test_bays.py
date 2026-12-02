"""campaign/bays.py: bays for the damaged in an airfield's maintenance hangars."""
import math
import unittest

from campaign import bays
from campaign.model import Pos
from campaign.ride import Footprint


def box(x, y, length, width, kind):
    l, w = length / 2, width / 2
    return Footprint(Pos(x, y), [Pos(x - l, y - w), Pos(x + l, y - w), Pos(x + l, y + w), Pos(x - l, y + w)], type=kind)


class BayTests(unittest.TestCase):
    def test_which_buildings_are_hangars(self):
        for t in ("OPEN_HANGAR_SMALL", "HANGAR_COVER", "HANGAR_TYPE_1", "open_hangar_big"):
            self.assertTrue(bays.is_hangar(t), t)
        for t in ("HANGARCOVERED3", "HANGARCOVERED2", "open_hangar_big_crash", "tankhangar", "hatzerim_hangar_6arch",
                  "AIRBASE_AIRPORT_TBILISI_HANGAR_01", "HANGAR_AKROTIRI"):   # closed: a jet inside isn't seen
            self.assertFalse(bays.is_hangar(t), t)

    def test_as_many_as_fit_nose_to_the_taxiway(self):
        # A Hornet (17.1 x 11.8) in a 48 (north-south) x 41 m hangar: three abreast across the 48 m,
        # noses along the 41 m; the taxiway to the west, so they face west.
        got = bays.bays([box(0, 0, 48.0, 41.2, "HANGAR_TYPE_1")], 17.1, 11.8, toward=lambda p: Pos(0, -200))
        self.assertEqual(len(got), 3)
        for b in got:
            self.assertAlmostEqual(b.heading, 3 * math.pi / 2)       # facing west, out of the door
        self.assertAlmostEqual(abs(got[0].pos.x - got[1].pos.x), 11.8 + bays.GAP_M)
        self.assertEqual(len({b.key for b in got}), 3)
        # A hangar only 17.6 m deep: three, tails to the back wall, noses out the front.
        shallow = bays.bays([box(0, 0, 17.6, 47.5, "OPEN_HANGAR_SMALL")], 17.1, 11.8,
                            toward=lambda p: Pos(200, 0))
        self.assertEqual(len(shallow), 3)
        for b in shallow:
            self.assertAlmostEqual(b.heading, 0.0)                    # north, out of the front
            self.assertAlmostEqual(b.pos.x - 17.1 / 2, -8.8 + bays.WALL_M)   # the tail a metre off the back
        # A hangar cover (15.4 m wide): one. Too short, and not a hangar: none.
        self.assertEqual(len(bays.bays([box(0, 0, 25.5, 15.4, "HANGAR_COVER")], 17.1, 11.8)), 1)
        self.assertEqual(bays.bays([box(0, 0, 13.6, 14.0, "HANGAR_TYPE_2"),
                                    box(0, 0, 30.2, 38.3, "HANGARCOVERED3")], 17.1, 11.8), [])


if __name__ == "__main__":
    unittest.main()
