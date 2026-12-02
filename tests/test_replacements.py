"""campaign/replacements.py: new aircraft for the squadrons furthest below strength."""
import unittest

from campaign import replacements
from campaign.model import AirframeState, CampaignState, ObjectiveState, Side, SideState, Squadron

DAY = 86400.0


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        self.st = CampaignState("Syria", 0.0, {Side.BLUE: SideState(Side.BLUE, {}, aircraft_per_day=4.0),
                                               Side.RED: SideState(Side.RED, {})})
        for oid, side in (("a", Side.BLUE), ("b", Side.BLUE), ("r", Side.RED)):
            self.st.objectives[oid] = ObjectiveState(oid, side)
        self.vipers = Squadron("vipers", Side.BLUE, "Vipers", "F-16C_50", "a", {"CAS"}, 12)
        self.hogs = Squadron("hogs", Side.BLUE, "Hogs", "A-10C_2", "b", {"CAS"}, 8)
        self.migs = Squadron("migs", Side.RED, "MiGs", "MiG-29A", "r", {"CAP"}, 8)
        for sq in (self.vipers, self.hogs, self.migs):
            self.st.squadrons[sq.id] = sq
        self.st.number_squadrons()
        self.runway = {"vipers": 1.0, "hogs": 1.0, "migs": 1.0}

    def deliver(self, t0, t1):
        return replacements.deliver(self.st, t0, t1, lambda sq: self.runway[sq.id])

    def test_to_the_squadrons_furthest_below_strength(self):
        self.vipers.lose([1, 2, 3])          # 9 of 12: 75%
        self.hogs.lose([1, 2, 3, 4])         # 4 of 8: 50%
        got = self.deliver(0.0, DAY / 2)     # 2 a half day
        self.assertEqual([(sq.id, n) for sq, n in got], [("hogs", 9), ("hogs", 10)])
        self.assertEqual(self.hogs.airframe(9).state, AirframeState.READY)
        self.assertEqual(self.hogs.tail(9), "209")
        self.deliver(DAY / 2, DAY)           # 2 more: both at 75%, so one each
        self.assertEqual((self.vipers.alive(), self.hogs.alive()), (10, 7))
        self.deliver(2 * DAY, 10 * DAY)      # never over strength
        self.assertEqual((self.vipers.alive(), self.hogs.alive()), (12, 8))
        self.assertLessEqual(self.st.sides[Side.BLUE].aircraft_due, replacements.BANK)
        self.assertEqual(self.migs.alive(), 8)   # red's rate is 0

    def test_built_up_hour_by_hour(self):
        self.hogs.lose([1])
        for h in range(5):                   # 4 a day: one every 6 hours
            self.assertEqual(self.deliver(h * 3600, (h + 1) * 3600), [])
        self.assertEqual(len(self.deliver(5 * 3600, 6 * 3600)), 1)

    def test_not_to_a_base_lost_or_closed(self):
        self.vipers.lose([1, 2, 3, 4, 5, 6])
        self.hogs.lose([1])
        self.runway["vipers"] = 0.2           # its runway's cratered
        got = self.deliver(0.0, DAY / 4)
        self.assertEqual([sq.id for sq, _ in got], ["hogs"])
        self.st.objectives["b"].owner = Side.RED   # the hogs' base is taken (they've no other)
        self.assertEqual(self.deliver(DAY / 4, DAY / 2), [])

    def test_a_squadron_out_flying_is_not_short(self):
        self.vipers.take(6)                  # out on sorties: still the squadron's
        self.assertEqual(self.deliver(0.0, DAY), [])


if __name__ == "__main__":
    unittest.main()
