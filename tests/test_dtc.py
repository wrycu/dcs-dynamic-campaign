import json
import tempfile
import unittest
from pathlib import Path

from campaign.dtc import DtcWaypoint, MezThreat, ViperThreat, hornet_dtc, viper_dtc, write_dtc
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


class ViperDtcTests(unittest.TestCase):
    # Untested in DCS: the records are the ones F-16C/DTC/MPD/THREAT_PTS.lua and GEO_LINES.lua make.
    def test_threats_and_lines_only(self):
        t = ViperThreat(Pos(5, 6), "6", "SAM SA-6 'Gainful'", 16, 24_150.4, 14_000)
        dtc = viper_dtc("v", "Syria", threats=[t], lines=[[Pos(0, 0), Pos(1, 1)], [Pos(9, 9)], [Pos(2, 2), Pos(3, 3)]])
        self.assertEqual((dtc["type"], dtc["data"]["type"], dtc["data"]["terrain"]), ("F-16C_50", "F-16C_50", "Syria"))
        mpd = dtc["data"]["MPD"]
        self.assertEqual(set(dtc["data"]), {"type", "name", "terrain", "MPD"})
        self.assertEqual(mpd["terrain"], "Syria")                 # else the importer drops the MPD data
        # The mission's steerpoints and DEST points stay; the threats and lines are uploaded.
        self.assertEqual((mpd["mirror_NAV_PTS"], mpd["mirror_DEST"], mpd["mirror_THREAT_PTS"], mpd["mirror_GEO_LINES"]),
                         (True, True, False, False))
        self.assertEqual(mpd["THREAT_PTS"], [{"number": 1, "id": "THREAT_PTS56", "x": 5, "y": 6,
                                              "threatName": "SAM SA-6 'Gainful'", "radius": 24150, "alt": 14000,
                                              "elev": 0, "text": "6", "ring": True, "def_num": 16}])
        geo = mpd["GEO_LINES"]                                    # a one-point line is no line
        self.assertEqual([(g["number"], g["id"], g["L1"], g["L2"]) for g in geo],
                         [(1, "GEO_LINES31", True, False), (2, "GEO_LINES32", True, False),
                          (3, "GEO_LINES33", False, True), (4, "GEO_LINES34", False, True)])
        self.assertFalse(any(g["L3"] or g["L4"] for g in geo))

    def test_nothing_to_upload(self):
        mpd = viper_dtc("v", "Syria")["data"]["MPD"]
        self.assertEqual((mpd["mirror_THREAT_PTS"], mpd["mirror_GEO_LINES"], mpd["THREAT_PTS"]), (True, True, []))

    def test_limits(self):
        t = ViperThreat(Pos(5, 6), "6", "Custom", 1, 1, 1)
        with self.assertRaises(ValueError):
            viper_dtc("v", "Syria", threats=[t] * 16)
        with self.assertRaises(ValueError):
            viper_dtc("v", "Syria", lines=[[Pos(0, 0)] * 9] * 3)   # 27 points
        with self.assertRaises(ValueError):
            viper_dtc("v", "Syria", lines=[[Pos(0, 0)] * 2] * 5)
