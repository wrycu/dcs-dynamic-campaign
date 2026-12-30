"""campaign/sa_page.py: the SA page's threat rings and front line for a jet's cartridge."""
import json
import unittest

from campaign import sa_page
from campaign.model import FlightState, GroundRole, Pos, Side
from campaign.session import client_group
from campaign.picture import Picture
from tests.test_session import TAKEOFF
from tests.test_picture import World

NM = 1852.0
SA6 = {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}


class ThreatTests(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.near = self.w.unit("red_sa6", Side.RED, 0, 40_000, dict(SA6), GroundRole.SAM)
        self.far = self.w.unit("red_sa8", Side.RED, 150_000, 100_000, {"Osa 9A33 ln": 2}, GroundRole.SAM)
        self.route = [Pos(0, -60_000), Pos(0, 30_000)]

    def ad(self, **kw):
        pic = Picture(self.w.state, self.w.theater, Side.BLUE, **kw)
        pic.build()
        return pic.enemy_ad

    def test_closest_rings_first_as_the_hornet_names_them(self):
        got = sa_page.threats(self.ad(), self.route)
        self.assertEqual([(t.text, t.threat_type) for t in got], [("6", "SAM SA-6 'Gainful'"), ("8", "SAM SA-8 'Gecko'")])
        self.assertEqual(got[0].pos, self.near.pos)
        self.assertGreater(got[0].radius_nm, 5)
        self.assertEqual([t.text for t in sa_page.threats(self.ad(), self.route, limit=1)], ["6"])

    def test_a_site_believed_dead_is_left_out(self):
        from campaign.intel import Intel
        intel = Intel(self.w.state, self.w.theater)
        intel.strike(Side.BLUE, "red_sa6", "x", "Colt 4")
        self.near.composition = {"Kub 2P25 ln": 4}             # its radar gone, and recon saw it
        intel.looked(Side.BLUE, "red_sa6", "recon")
        self.assertEqual([t.text for t in sa_page.threats(self.ad(intel=intel), self.route)], ["8"])
        # god view: the truth (it can't fire either way)
        self.assertEqual([t.text for t in sa_page.threats(self.ad(intel=intel, god_view=True), self.route)], ["8"])

    def test_names_not_in_the_hornets_list(self):
        self.assertEqual(sa_page.mez_type("SA-18"), ("Custom", "18"))
        self.assertEqual(sa_page.mez_type("ZU-23"), ("Custom", "A"))
        self.assertEqual(sa_page.mez_type("ZSU-23-4"), ("SPAAA ZSU-23-4", "A"))


class ViperTests(unittest.TestCase):
    def test_the_hornets_rings_as_the_vipers_threat_points(self):
        mez = [sa_page.MezThreat(Pos(1, 2), "6", "SAM SA-6 'Gainful'", 13.0),
               sa_page.MezThreat(Pos(3, 4), "18", "Custom", 2.0)] + [sa_page.MezThreat(Pos(0, 0), "2", "SAM SA-2 'Guideline'", 20.0)] * 20
        got = sa_page.viper(mez)
        self.assertEqual(len(got), 15)
        self.assertEqual((got[0].name, got[0].def_num, got[0].alt_m, got[0].text), ("SAM SA-6 'Gainful'", 16, 14000, "6"))
        self.assertAlmostEqual(got[0].radius_m, 13.0 * NM)
        self.assertEqual((got[1].name, got[1].def_num, got[1].text), ("Custom", 1, "18"))

    def test_every_viper_def_is_a_hornet_name(self):
        hornet = {name for name, _ in sa_page.HORNET_MEZ_TYPES.values()}
        self.assertEqual(set(sa_page.VIPER_THREAT_DEFS), hornet)


class FlotTests(unittest.TestCase):
    def test_the_front_near_the_route_in_the_hornets_limits(self):
        wiggly = [{"x": i * 5_000.0, "y": (3_000.0 if i % 2 else 0.0)} for i in range(-60, 61)]  # 600 km north-south
        short = [{"x": 0.0, "y": 20_000.0}, {"x": 10_000.0, "y": 20_000.0}]
        faraway = [{"x": 0.0, "y": 900_000.0}, {"x": 10_000.0, "y": 900_000.0}]
        lines = sa_page.flot([short, wiggly, faraway], [Pos(0, -60_000), Pos(0, 30_000)])
        self.assertEqual(len(lines), 2)                               # the far one isn't near the route
        self.assertLessEqual(len(lines[0]), 7)
        self.assertGreater(lines[0][-1].x - lines[0][0].x, 300_000)   # the long one first, cut to 100 nm each way
        self.assertLess(lines[0][-1].x, 100 * NM + 5_000)
        self.assertEqual(sa_page.flot([wiggly], []), [])


class CartridgeTests(unittest.TestCase):
    def test_the_players_cartridge_has_them(self):
        w = World()
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        f.callsign, f.number, f.loadout = "Uzi 4", 22, ""
        f.player_seats = {1: "abc"}
        sa = ([sa_page.MezThreat(Pos(1, 2), "6", "SAM SA-6 'Gainful'", 13.0)], [[Pos(0, 0), Pos(5, 5)]])
        _, files = client_group(f, "FA-18C_hornet", Side.BLUE, TAKEOFF, sa=sa)
        data = json.loads(files["DTC/uzi_4_1.dtc"])["data"]
        self.assertEqual(data["SA"]["MEZ_THRTS"][0]["text"], "6")
        self.assertEqual(len(data["SA"]["FAOR_FLOT"]["FLOT"]), 1)
        _, files = client_group(f, "FA-18C_hornet", Side.BLUE, TAKEOFF)
        self.assertNotIn("SA", json.loads(files["DTC/uzi_4_1.dtc"])["data"])

    def test_a_viper_players_cartridge_has_them(self):
        # Untested in DCS. Only the threats and the front: the steerpoints stay the mission's.
        w = World()
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        f.callsign, f.number, f.loadout = "Uzi 4", 22, ""
        f.player_seats = {1: "abc"}
        sa = ([sa_page.MezThreat(Pos(1, 2), "6", "SAM SA-6 'Gainful'", 13.0)], [[Pos(0, 0), Pos(5, 5)]])
        group, files = client_group(f, "F-16C_50", Side.BLUE, TAKEOFF, sa=sa)
        data = json.loads(files["DTC/uzi_4_1.dtc"])["data"]
        self.assertEqual(data["MPD"]["THREAT_PTS"][0]["def_num"], 16)
        self.assertEqual(len(data["MPD"]["GEO_LINES"]), 2)
        self.assertEqual(group["units"][0]["dtc"], "uzi_4_1")
        self.assertEqual(set(files), {"DTC/uzi_4_1.dtc"})          # the AI wingman has none
        group, files = client_group(f, "F-16C_50", Side.BLUE, TAKEOFF)   # nothing known: no cartridge
        self.assertEqual(files, {})
        self.assertNotIn("dtc", group["units"][0])
