import json
import unittest

from campaign import payloads
from campaign.planner import DEAD_LOADOUT, pick_loadout


class DeadLoadoutTests(unittest.TestCase):
    """Item 51: each type's DEAD load (campaign/planner.py DEAD_LOADOUT), some from
    data/custom_payloads.json."""

    def test_each_type_gets_its_dead_load(self):
        for t, name in DEAD_LOADOUT.items():
            with self.subTest(t):
                self.assertEqual(pick_loadout(t, "DEAD"), name)
                self.assertTrue(payloads.dcs_payload(t, name)["pylons"])

    def test_jsow_for_the_vipers_and_hornets(self):
        viper = payloads.dcs_payload("F-16C_50", pick_loadout("F-16C_50", "DEAD"))["pylons"]
        hornet = payloads.dcs_payload("FA-18C_hornet", pick_loadout("FA-18C_hornet", "DEAD"))["pylons"]
        self.assertEqual(sorted(k for k, v in viper.items() if v["CLSID"] == "{AGM-154A}"), ["3", "7"])
        self.assertEqual(sorted(k for k, v in hornet.items() if v["CLSID"] == "{AGM-154A}"), ["2", "3", "7", "8"])
        self.assertIn("AGM-88", pick_loadout("F-16C_50", "SEAD"))   # SEAD keeps its HARMs

    def test_the_kneeboard_names_every_custom_store(self):
        custom = json.loads(payloads.CUSTOM_JSON.read_text())
        for t, los in custom.items():
            if t.startswith("_"):
                continue
            for name in los:
                with self.subTest(t=t, loadout=name):
                    self.assertIsNotNone(payloads.stores(t, name))

    def test_custom_loadouts_are_stock_ones_with_pylons_changed(self):
        stock = json.loads(payloads.PAYLOADS_JSON.read_text())
        custom = json.loads(payloads.CUSTOM_JSON.read_text())
        for t, los in custom.items():
            if t.startswith("_"):
                continue
            for name, lo in los.items():
                with self.subTest(t=t, loadout=name):
                    self.assertNotIn(name, stock[t])          # not shadowing a stock one
                    self.assertIn(lo["from"], stock[t])
                    self.assertEqual(set(lo["pylons"]), set(stock[t][lo["from"]]["pylons"]))


class AirToAirLoadoutTests(unittest.TestCase):
    def test_fighters_carry_air_to_air_missiles_not_ground_stores(self):
        # The Hornet's CAPs and escorts flew with 4 Harpoons (its "AIM-120C-5*1, AGM-84D*4" load scored as
        # air to air by its name), the MiG-21's with its AEROBATIC smoke pods, the F-15E's with BLU-107s.
        for t, want in (("FA-18C_hornet", "AIM-120"), ("F-15ESE", "AIM-120"), ("MiG-29A", "R-27R"),
                        ("Su-27", "R-27ER"), ("MiG-21Bis", "Patrol")):
            with self.subTest(t):
                name = pick_loadout(t, "CAP")
                self.assertIn(want, name)
                self.assertEqual(pick_loadout(t, "ESCORT"), name)
                self.assertFalse([s for s, _ in payloads.stores(t, name) or []
                                  if any(w in s.lower() for w in ("agm", "blu", "gbu", "smoke", "kh-"))], name)


if __name__ == "__main__":
    unittest.main()
