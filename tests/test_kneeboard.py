import io
import unittest
from types import SimpleNamespace

from PIL import Image

from campaign import geo, kneeboard, navaids
from campaign.model import FlightState, Pos, Waypoint
from campaign.navaids import Airfield, Navaid
from tests.test_session import SessionTests
from tests.test_warmap import World

RADIO = """
	{
		-- Prince_Hassan
		radioId = 'airfield64_0';
		role = {"ground", "tower", "approach"};
		callsign = {{["common"] = {_("PrinceHassan"), "PrinceHassan"}}};
		frequency = {[HF] = {MODULATIONTYPE_AM, 4300000.000000}, [UHF] = {MODULATIONTYPE_AM, 252950000.000000}, [VHF_HI] = {MODULATIONTYPE_AM, 122600000.000000}, [VHF_LOW] = {MODULATIONTYPE_AM, 41400000.000000}};
		sceneObjects = {'t:23675115'};
	};
"""
BEACONS = """
	{
		display_name = _('Akrotiri');
		beaconId = 'airfield64_2';
		type = BEACON_TYPE_TACAN;
		callsign = 'AKR';
		frequency = 116000000.000000;
		channel = 107;
		position = { -36624.153826, 20.984020, -266665.539958 };
		direction = -17.825354;
	};
	{
		display_name = _('');
		beaconId = 'airfield64_0';
		type = BEACON_TYPE_ILS_LOCALIZER;
		callsign = 'IADA';
		frequency = 108700000.000000;
		direction = -124.199000;
	};
	{
		display_name = _('BANIAS');
		beaconId = 'world_0';
		type = BEACON_TYPE_AIRPORT_HOMER;
		callsign = 'BAN';
		frequency = 304000.000000;
	};
"""


class NavaidTests(unittest.TestCase):
    def test_tower_tacan_and_ils_by_airdrome(self):
        a = navaids.parse_beacons(BEACONS, navaids.parse_radio(RADIO))
        self.assertEqual(list(a), [64])   # the world beacon isn't an airfield's
        self.assertEqual((a[64].uhf_mhz, a[64].vhf_mhz), (252.95, 122.6))
        tacan, ils = a[64].navaids
        self.assertEqual((tacan.kind, tacan.channel, tacan.ident), ("TACAN", 107, "AKR"))
        self.assertEqual((ils.kind, ils.freq_mhz, ils.ident), ("ILS", 108.7, "IADA"))
        self.assertAlmostEqual(ils.course, 235.801)


class FormatTests(unittest.TestCase):
    def test_coordinates_round_trip_and_ddm(self):
        p = geo.ll_to_xy("Syria", 32.1693, 37.1382)
        lat, lon = geo.xy_to_ll("Syria", p)
        self.assertAlmostEqual(lat, 32.1693, places=6)
        self.assertAlmostEqual(lon, 37.1382, places=6)
        self.assertEqual(kneeboard.ddm(32.1693, 37.1382), "N32 10.158 E037 08.292")
        self.assertEqual(kneeboard.ddm(-1.5, -0.25), "S01 30.000 W000 15.000")

    def test_magnetic_bearing_and_distance(self):
        self.assertEqual(kneeboard.bearing_nm(Pos(0, 0), Pos(0, 1852 * 10), magvar=5.0), "085/10")
        self.assertEqual(kneeboard.bearing_nm(Pos(0, 0), Pos(1852, 0), magvar=-5.0), "005/1")

    def test_waypoint_names(self):
        wps = [Waypoint(Pos(0, 0), 1), Waypoint(Pos(0, 0), 1), Waypoint(Pos(0, 0), 1, action="BOMB"),
               Waypoint(Pos(0, 0), 1), Waypoint(Pos(0, 0), 0, action="LAND")]
        self.assertEqual(kneeboard.labels(wps), ["CLIMB", "IP", "TGT", "EGRESS", "LAND"])
        cap = [Waypoint(Pos(0, 0), 1), Waypoint(Pos(0, 0), 1, action="ORBIT"), Waypoint(Pos(0, 0), 0, action="LAND")]
        self.assertEqual(kneeboard.labels(cap), ["CLIMB", "CAP", "LAND"])


class PageTests(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.f = self.w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=self.w.state.clock + 1800)
        self.f.callsign = "Uzi 4"
        self.f.waypoints = [Waypoint(Pos(0, -40_000), 6000), Waypoint(Pos(0, 10_000), 6000, action="CAS"),
                            Waypoint(Pos(0, -60_000), 0, action="LAND", params={"base": "blue_ab"})]
        ab = {"blue_ab": {"name": "blue_ab", "id": 64, "alt": 600.0, "runways": [{"name": "13", "length": 3000}]}}
        self.ctx = kneeboard.Context(self.w.state, self.w.theater, "Syria", magvar=5.0, airbases=ab,
                                     navaids={64: Airfield(252.95, 122.6, [Navaid("TACAN", "PHA", 115.9, 106)])})

    def test_four_pages_for_the_type_named_for_the_flight(self):
        pages = kneeboard.Kneeboard(self.ctx).pages(self.f, "FA-18C_hornet")
        self.assertEqual(sorted(pages), [f"KNEEBOARD/FA-18C_hornet/IMAGES/campaign_uzi_4_{n}.png"
                                         for n in ("1_route", "2_map", "3_target", "4_airfields")])
        for data in pages.values():
            self.assertEqual(Image.open(io.BytesIO(data)).size, (768, 1024))

    def test_a_package_page_before_the_airfields_with_others(self):
        mate = self.w.flight("esc", "blue_sq", FlightState.PLANNED, mission="ESCORT", takeoff=self.f.takeoff_time)
        self.w.state.packages.pop(mate.package_id)
        mate.package_id = self.f.package_id
        self.w.state.packages[self.f.package_id].flight_ids.append("esc")
        pages = kneeboard.Kneeboard(self.ctx).pages(self.f, "FA-18C_hornet")
        self.assertEqual(sorted(pages), [f"KNEEBOARD/FA-18C_hornet/IMAGES/campaign_uzi_4_{n}.png"
                                         for n in ("1_route", "2_map", "3_target", "4_package", "5_airfields")])

    def test_package_times_ip_target_egress(self):
        self.f.waypoints.insert(1, Waypoint(Pos(0, -10_000), 6000))   # climb, IP, target, egress, land
        self.f.waypoints.insert(3, Waypoint(Pos(0, -20_000), 6000))
        ts = kneeboard.Kneeboard(self.ctx).times(self.f)
        self.assertEqual(list(ts), ["IP", "TGT", "EGRESS"])
        self.assertLess(ts["IP"], ts["TGT"])
        self.assertLess(ts["TGT"], ts["EGRESS"])

    def test_attacks_at_ground_level(self):
        kb = kneeboard.Kneeboard(self.ctx)
        self.assertIn(Pos(0, 10_000), kb.ground_points(self.f))
        self.ctx.ground_m[kneeboard.ground_key(Pos(0, 10_000))] = 300.0
        self.assertEqual(kb.ground(Pos(0, 10_000)), 300.0)

    def test_enemy_fighters_expected_and_likely(self):
        kb = kneeboard.Kneeboard(self.ctx)
        plan = kb.pic._plan(self.f)
        expected, likely = kb.air_threats(plan, Pos(0, 10_000))
        self.assertEqual(expected, [])
        self.assertEqual(len(likely), 1)            # the MiG-29s at red_ab, 60 km past the target
        self.assertIn("MiG-29A", likely[0])
        self.assertIn("Red Ab", likely[0])
        cap = self.w.flight("rcap", "red_sq", FlightState.PLANNED, mission="CAP", takeoff=self.f.takeoff_time)
        cap.waypoints = [Waypoint(Pos(0, 20_000), 7000, action="ORBIT", params={"duration_s": 3600})]
        expected, _ = kb.air_threats(plan, Pos(0, 10_000))
        self.assertEqual(len(expected), 1)
        self.assertTrue(expected[0].startswith("CAP 2x MiG-29A near East Town"))
        cap.takeoff_time = self.f.takeoff_time + 6 * 3600    # long after: not expected
        self.assertEqual(kb.air_threats(plan, Pos(0, 10_000))[0], [])


class MapTests(unittest.TestCase):
    def test_shared_legs_merge_colours(self):
        from campaign.kneeboard_map import shared_legs
        a, b, c = Pos(0, 0), Pos(0, 50_000), Pos(30_000, 50_000)
        legs = shared_legs([("own", [a, b, c]), ("esc", [Pos(500, 0), Pos(0, 50_500)]), ("cap", [c, b])])
        self.assertEqual([cols for _, _, cols in legs], [["own", "esc"], ["own", "cap"]])


class SessionKneeboardTests(unittest.IsolatedAsyncioTestCase):
    """The session mission carries the committed flight's pages."""
    setUp, settle, commit = SessionTests.setUp, SessionTests.settle, SessionTests.commit

    async def test_commit_puts_the_flights_pages_in_the_mission(self):
        self.e.scenario = SimpleNamespace(theater=self.w.theater, magvar=5.0)
        reply, build = await self.commit()
        files = build.call_args.args[10]
        self.assertEqual(sorted(k for k in files if k.startswith("KNEEBOARD/")),
                         [f"KNEEBOARD/FA-18C_hornet/IMAGES/campaign_uzi_4_{n}.png"
                          for n in ("1_route", "2_map", "3_target", "4_airfields")])


if __name__ == "__main__":
    unittest.main()
