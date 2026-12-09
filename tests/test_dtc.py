import json
import tempfile
import unittest
from pathlib import Path

from campaign.dtc import DtcWaypoint, MezThreat, hornet_dtc, write_dtc
from campaign.model import Pos


class HornetDtcTests(unittest.TestCase):
    def test_structure(self):
        dtc = hornet_dtc("t", "Syria", [DtcWaypoint(Pos(1, 2), 300, "a"), DtcWaypoint(Pos(3, 4), 10)])
        self.assertEqual(dtc["type"], "FA-18C_hornet")
        wypt = dtc["data"]["WYPT"]
        self.assertFalse(wypt["mirror_NAV_PTS"])
        self.assertEqual(dtc["data"]["terrain"], "Syria")
        # Partitions present replace the jet's defaults; stubs crash the importer.
        self.assertEqual(set(dtc["data"]), {"type", "name", "terrain", "WYPT"})
        p1, p2 = wypt["NAV_PTS"]
        self.assertEqual((p1["wypt_num"], p1["x"], p1["y"], p1["alt"], p1["note"]), (1, 1, 2, 300, "a"))
        self.assertEqual((p2["R1"], p2["id"]), (False, "STPT2"))  # no sequence, like the editor
        self.assertNotIn("R1_order", p2)
        self.assertNotIn("NAV_ROUTE", wypt)

    def test_route_sequence(self):
        dtc = hornet_dtc("t", "Syria", [DtcWaypoint(Pos(1, 2), 300), DtcWaypoint(Pos(3, 4), 10)], route=2)
        wypt = dtc["data"]["WYPT"]
        p2 = wypt["NAV_PTS"][1]
        self.assertEqual((p2["R2"], p2["R2_order"], p2["R1"]), (True, 2, False))
        r1, r2, r3 = wypt["NAV_ROUTE"]
        self.assertEqual((r1, r3), ({}, {}))
        self.assertEqual(r2["STPT2"]["wypt_num"], 2)
        self.assertEqual(r2["STPT2"]["route_num"], 2)

    def test_limits(self):
        with self.assertRaises(ValueError):
            hornet_dtc("t", "Syria", [])

    def test_sa_page(self):
        # Threat rings and the front for the SA page, in the records the DTC editor makes; the
        # editor's "Do not upload tab data" off; FAOR_FLOT with both its lists.
        wp = [DtcWaypoint(Pos(0, 0), 0)]
        dtc = hornet_dtc("t", "Syria", wp, threats=[MezThreat(Pos(5, 6), "6", "SAM SA-6 'Gainful'", 13.04)],
                         flot=[[Pos(0, 0), Pos(1, 1), Pos(2, 2)], [Pos(9, 9)]])
        sa = dtc["data"]["SA"]
        self.assertFalse(sa["mirror_MEZ_THRTS"])
        # The jet's defaults show a MEZ level and a FLOT line; the template's NONE shows nothing.
        self.assertEqual((sa["Default_MEZ_THRTS_Level"], sa["Default_FLOT_Line"]), (1, 1))
        self.assertEqual(sa["MEZ_THRTS"], [{"id": "MEZ_THRTS_1", "num": 1, "x": 5, "y": 6, "text": "6",
                                            "threat_type": "SAM SA-6 'Gainful'", "threat_ring_radius": 13.0,
                                            "threat_level": 1}])
        self.assertEqual(sa["FAOR_FLOT"]["FAOR"], [])
        (line,) = sa["FAOR_FLOT"]["FLOT"]                       # a one-point line is no line
        self.assertEqual((line["id"], line["num"], [(p["id"], p["x"]) for p in line["points"]]),
                         ("FLOT_1", 1, [("FLOT_1_PT_1", 0), ("FLOT_1_PT_2", 1), ("FLOT_1_PT_3", 2)]))
        self.assertNotIn("SETTINGS", sa)                         # the jet's: rings, names and FLOT shown
        self.assertNotIn("FAOR_FLOT", hornet_dtc("t", "Syria", wp, threats=[MezThreat(Pos(5, 6), "6", "x", 1)])["data"]["SA"])
        with self.assertRaises(ValueError):
            hornet_dtc("t", "Syria", wp, threats=[MezThreat(Pos(0, 0), "6", "x", 1)] * 41)
        with self.assertRaises(ValueError):
            hornet_dtc("t", "Syria", wp, flot=[[Pos(i, i) for i in range(8)]])

    def test_write(self):
        with tempfile.TemporaryDirectory() as d:
            path = write_dtc(Path(d) / "DTC", hornet_dtc("x", "Syria", [DtcWaypoint(Pos(0, 0), 0)]))
            self.assertEqual(path.name, "x.dtc")
            self.assertEqual(json.loads(path.read_text())["name"], "x")


if __name__ == "__main__":
    unittest.main()
