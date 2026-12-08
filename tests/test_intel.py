"""campaign/intel.py: what each side believes of the targets it struck (backlog item 28, BDA)."""
import random
import unittest

from campaign import intel as intel_mod
from campaign.air_war import AirWar
from campaign.intel import Intel
from campaign.model import FlightState, GroundRole, Side
from tests.test_warmap import World

SA6 = {"Kub 2P25 ln": 4, "Kub 1S91 str": 1, "ZSU-23-4 Shilka": 2}


class IntelTests(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.said, self.bda = [], []
        self.intel = Intel(self.w.state, self.w.theater, report=lambda side, kind, text: self.said.append((side, text)) if kind == "claim" else self.bda.append(text))
        self.site = self.w.unit("red_sa6", Side.RED, 0, 40_000, dict(SA6), GroundRole.SAM)
        self.tanks = self.w.unit("red_tanks", Side.RED, 0, 30_000, {"T-72B": 30}, GroundRole.ARMOR)
        self.f = self.w.flight("dead1", "blue_sq", FlightState.ON_STATION, mission="DEAD")

    def advance(self, dt=60.0):
        t0 = self.w.state.clock
        self.w.state.clock += dt
        self.intel.advance(t0, self.w.state.clock)

    def test_struck_is_unknown_and_believed_as_before(self):
        s = self.intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4")
        self.site.composition["Kub 2P25 ln"] = 0            # it worked
        s.killed = 4
        b = self.intel.belief(Side.BLUE, "red_sa6")
        self.assertTrue(b.unknown)
        self.assertEqual(self.intel.believed(Side.BLUE, "red_sa6"),
                         {"launchers": 4, "radars": 1, "can_fire": True, "cls": "SA-6", "vehicles": 7})
        self.assertIsNone(self.intel.believed(Side.RED, "red_sa6"))   # their own: no belief
        self.assertIsNone(self.intel.believed(Side.BLUE, "red_tanks"))   # not struck: known as before
        self.assertEqual([x.target_id for x in self.intel.unknown(Side.BLUE)], ["red_sa6"])

    def test_the_flight_claims_when_its_back(self):
        s = self.intel.strike(Side.BLUE, "red_tanks", "dead1", "Colt 4")
        s.killed = 6
        self.advance()
        self.assertEqual(self.said, [])                     # still out there
        self.f.state = FlightState.LANDED
        self.advance()
        self.advance()
        self.assertEqual(len(self.said), 1)                 # once
        side, text = self.said[0]
        self.assertIs(side, Side.BLUE)
        self.assertRegex(text, r"^Colt 4 back: claims \d+ vehicles destroyed at red tanks\. BDA pending$")
        claimed = s.claim["killed"]
        self.assertTrue(6 * intel_mod.CLAIM_LOW - 1 <= claimed <= 6 * intel_mod.CLAIM_HIGH + 1)
        self.assertTrue(self.intel.belief(Side.BLUE, "red_tanks").unknown)   # a claim isn't BDA

    def test_a_flight_lost_says_nothing(self):
        self.intel.strike(Side.BLUE, "red_tanks", "dead1", "Colt 4").killed = 3
        self.f.state = FlightState.LOST
        self.advance()
        self.assertEqual(self.said, [])
        self.assertEqual(self.intel.pending, [])
        self.assertTrue(self.intel.belief(Side.BLUE, "red_tanks").unknown)

    def test_ground_contact_sees_roughly(self):
        self.intel.strike(Side.BLUE, "red_tanks", "dead1", "Colt 4")
        self.tanks.composition["T-72B"] = 23
        self.advance()
        self.assertTrue(self.intel.belief(Side.BLUE, "red_tanks").unknown)   # nobody near
        self.w.unit("blue_mech", Side.BLUE, 0, 30_000 - 10_000, {"M-2 Bradley": 12}, GroundRole.MECH)
        self.advance()
        b = self.intel.belief(Side.BLUE, "red_tanks")
        self.assertFalse(b.unknown)
        self.assertEqual((b.look.source, b.seen["vehicles"]), ("contact", 25))   # about 25, not 23

    def test_a_site_that_fires_is_alive(self):
        self.intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4")
        self.intel.fired(Side.BLUE, self.site)
        b = self.intel.belief(Side.BLUE, "red_sa6")
        self.assertFalse(b.unknown)
        self.assertEqual((b.look.source, b.seen["can_fire"]), ("fired", True))
        self.intel.fired(Side.BLUE, self.tanks)            # not struck: nothing to learn

    def test_recon_after_the_strike_and_the_claim_still_comes(self):
        self.intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4").killed = 4
        self.site.composition["Kub 2P25 ln"] = 0
        b = self.intel.looked(Side.BLUE, "red_sa6", "recon")
        self.assertEqual(b.seen["can_fire"], False)
        self.assertFalse(b.unknown)
        self.f.state = FlightState.LANDED
        self.advance()
        self.assertEqual(len(self.said), 1)
        self.assertNotIn("BDA pending", self.said[0][1])   # it's been looked at

    def test_beliefs_go_once_general_intel_catches_up(self):
        self.intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4")
        self.advance(intel_mod.INTEL_CATCHUP_H * 3600 - 120)
        self.assertIsNotNone(self.intel.belief(Side.BLUE, "red_sa6"))
        self.advance(240)
        self.assertIsNone(self.intel.belief(Side.BLUE, "red_sa6"))

    def test_the_beliefs_survive_a_save(self):
        self.intel.strike(Side.BLUE, "red_ab", "dead1", "Colt 4").hits = True
        self.intel.strike(Side.BLUE, "red_tanks", "dead1", "Colt 4").killed = 2
        self.intel.looked(Side.BLUE, "red_tanks", "recon")
        other = Intel(self.w.state, self.w.theater)
        other.restore(self.intel.export())
        self.assertEqual(other.export(), self.intel.export())
        self.assertEqual(other.belief(Side.BLUE, "red_ab").kind, intel_mod.AIRBASE)
        self.assertEqual(other.belief(Side.BLUE, "red_ab").seen, {"runway": 1.0, "aircraft": 8})

    def test_a_dcs_kill_is_a_strike(self):
        f = self.w.flight("cas2", "blue_sq", FlightState.ON_STATION, mission="CAS")
        for n in (1, 2):
            self.intel.on_event({"kind": "kill", "killer": {"name": "fl:cas2#1"}, "victim": {"name": f"gu:red_tanks#{n}"},
                                 "weapon": "Mk-82"})
        self.intel.on_event({"kind": "kill", "killer": {"name": "gu:red_tanks#3"}, "victim": {"name": "fl:cas2#2"}})
        b = self.intel.belief(Side.BLUE, "red_tanks")
        self.assertEqual([(s.flight_id, s.killed) for s in b.strikes], [("cas2", 2)])   # one strike, both kills
        self.assertEqual(f.callsign, b.strikes[0].callsign)

    def test_the_air_war_out_of_dcs_records_its_strikes(self):
        air = AirWar(self.w.state, self.w.theater, {})
        air.intel = self.intel
        self.w.state.ground_units.pop("red_sa6")   # nothing shooting back
        air._hit(self.f, self.tanks, random.Random(3))
        b = self.intel.belief(Side.BLUE, "red_tanks")
        self.assertEqual(b.seen["vehicles"], 30)          # before the bombs
        self.assertEqual(b.strikes[0].killed, 30 - self.tanks.composition.get("T-72B", 0))


if __name__ == "__main__":
    unittest.main()
