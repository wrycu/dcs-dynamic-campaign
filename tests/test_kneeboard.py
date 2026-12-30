import io
import unittest
from types import SimpleNamespace
from unittest import mock

from PIL import Image

from campaign import geo, kneeboard, navaids
from campaign.model import FlightState, Pos, Side, Waypoint
from campaign.navaids import Airfield, Navaid
from tests.test_session import SessionTests
from tests.test_picture import World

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
                                         for n in ("1_package", "2_comms", "3_map", "4_route", "5_target", "6_airfields", "7_support")])
        for data in pages.values():
            self.assertEqual(Image.open(io.BytesIO(data)).size, (768, 1024))

    def test_the_taxi_page_comes_after_the_package(self):
        from campaign import taxi_brief, taxinet
        from tests.test_taxinet import SQUARE, P, rn5
        net = taxinet.parse(rn5(SQUARE))
        pl = taxi_brief.plan(net, "Test", [P(500, -30), P(530, -30)], None, magvar=5)
        self.ctx.taxi = (net, pl, ["Uzi 4-1 (lead), AI", "Uzi 4-2, AI"])
        pages = kneeboard.Kneeboard(self.ctx).pages(self.f, "FA-18C_hornet")
        self.assertEqual([k.rsplit("_", 2)[-2:] for k in pages][:3], [["1", "package.png"], ["2", "taxi.png"],
                                                                       ["3", "comms.png"]])

    def test_dcs_store_names_shortened_to_the_weapon(self):
        from campaign.payloads import short_name
        self.assertEqual(short_name("TER-9/A - 2 x GBU-12 - 500lb Laser Guided Bomb"), "GBU-12")
        self.assertEqual(short_name("LAU-117 - AGM-65D - Maverick D (IIR ASM)"), "AGM-65D")
        self.assertEqual(short_name("BDU-50LGB * 2"), "BDU-50LGB")
        self.assertEqual(short_name("6x Mk-82 - 500lb GP Bomb LD (MER)"), "Mk-82")
        self.assertEqual(short_name("AN/AAQ-28 LITENING - Targeting Pod"), "AN/AAQ-28 LITENING")

    def test_payload_as_a_pilot_reads_it(self):
        self.assertEqual(kneeboard.payload_lines("AIM-9X*2, AIM-120C-5*2, AGM-88C*2, FUEL", 99),
                         ["2x AIM-9X, 2x AIM-120C-5, 2x AGM-88C, fuel tank"])
        self.assertEqual(kneeboard.payload_lines("AIM-120C x 2, GBU-12 x 4, TGP, FUel Tank x 2", 22),
                         ["2x AIM-120C, 4x GBU-12,", "TGP, 2x fuel tanks"])
        self.assertEqual(kneeboard.payload_lines(""), [])

    def test_the_target_page_has_the_last_bda(self):
        from unittest import mock
        from campaign.intel import Intel
        from campaign.model import GroundRole, Side
        tanks = self.w.unit("red_tanks", Side.RED, 0, 10_000, {"T-72B": 30}, GroundRole.ARMOR)
        self.w.state.packages[self.f.package_id].target_id = "red_tanks"
        intel = Intel(self.w.state, self.w.theater)
        intel.strike(Side.BLUE, "red_tanks", "x", "Colt 4")
        tanks.composition["T-72B"] = 12
        self.ctx.intel = intel
        said = []
        real = kneeboard.Page.line
        with mock.patch.object(kneeboard.Page, "line", lambda pg, text, *a, **k: said.append(text) or real(pg, text, *a, **k)):
            kneeboard.Kneeboard(self.ctx).target(self.f)
        self.assertIn("Struck 02:05 (Colt 4): result unknown", said)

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


class GpsPageTests(unittest.TestCase):
    """Backlog item 51: JSOW/JDAM pre-planned targets typed in from the kneeboard."""
    setUp = PageTests.setUp
    DEAD = "AIM-9X*2, AIM-120C-5*1, AGM-154A*4, ATFLIR, FUEL"

    def dead(self):
        from campaign.model import GroundRole
        self.w.unit("sa6", Side.RED, 0, 10_000, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        self.f.mission, self.f.loadout = "DEAD", self.DEAD
        self.f.waypoints[1] = Waypoint(Pos(0, 10_000), 6000, action="DEAD", params={"site": "sa6", "radius_m": 3000})
        return kneeboard.Kneeboard(self.ctx)

    def test_the_hornets_ufc_format(self):
        self.assertEqual(kneeboard.ufc_ll(33.2095999, 36.1180555), ("N33 12 34.56", "E36 07 05.00"))
        self.assertEqual(kneeboard.ufc_ll(-0.5, -1.0), ("S00 30 00.00", "W01 00 00.00"))

    def test_a_dead_pair_puts_a_jsow_on_each_radar_and_launcher(self):
        from campaign.ground_spawn import build_ground_spawn
        kb = self.dead()
        aims = kb.gps_aims(self.f)
        self.assertEqual([(j, st) for j, st, *_ in aims], [(j, st) for j in (0, 1) for st in (2, 3, 7, 8)])
        self.assertEqual([w for *_, w, _ in aims][:5], ["radar"] + ["launcher"] * 4)
        where = {(u["x"], u["y"]) for u in build_ground_spawn(self.w.state.ground_units["sa6"]).data["group"]["units"]}
        self.assertEqual({(p.x, p.y) for *_, p in aims}, where)     # every vehicle, where DCS has it
        for *_, p in aims:
            self.assertIn(p, kb.ground_points(self.f))               # with its elevation asked for
        self.assertIn("6_gps", " ".join(kb.pages(self.f, "FA-18C_hornet")))

    def test_a_sead_pairs_all_go_to_the_radars(self):
        kb = self.dead()
        self.f.mission = "SEAD"
        self.w.state.ground_units["sa6"].composition = {"S_75M_Volhov": 6, "SNR_75V": 1, "p-19 s-125 sr": 1}
        aims = kb.gps_aims(self.f)
        self.assertEqual({w for *_, w, _ in aims}, {"radar"})
        self.assertEqual(len({(p.x, p.y) for *_, p in aims}), 2)

    def test_a_strike_aims_every_station_at_its_target(self):
        self.f.loadout = self.DEAD
        kb = kneeboard.Kneeboard(self.ctx)
        aims = kb.gps_aims(self.f)
        self.assertEqual([st for _, st, *_ in aims], [2, 3, 7, 8])
        self.assertEqual({p for *_, p in aims}, {kb.pic.own_target(self.f, self.w.state.packages[self.f.package_id])[0]})

    def test_no_page_without_gps_weapons_or_for_other_types(self):
        kb = self.dead()
        self.f.loadout = "AIM-9X*2, AIM-120C-5*6, FUEL*3"
        self.assertEqual(kb.gps_aims(self.f), [])
        self.assertNotIn("gps", " ".join(kb.pages(self.f, "FA-18C_hornet")))
        self.f.loadout = self.DEAD
        self.w.state.squadrons["blue_sq"].aircraft_type = "F-16C_50"
        self.assertEqual(kb.gps_aims(self.f), [])


class SupportPageTests(unittest.TestCase):
    """Backlog item 14, step 5: our AWACS and tankers on the kneeboard."""

    def setUp(self):
        from campaign.model import Squadron
        self.w = World()
        st = self.w.state
        self.f = self.w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=st.clock + 1800)
        self.f.callsign = "Uzi 4"
        self.f.waypoints = [Waypoint(Pos(0, -40_000), 6000), Waypoint(Pos(0, 10_000), 6000, action="CAS"),
                            Waypoint(Pos(0, -60_000), 0, action="LAND", params={"base": "blue_ab"})]
        st.squadrons["blue_tk"] = Squadron("blue_tk", Side.BLUE, "Tankers", "KC135MPRS", "blue_ab", {"TANKER"}, 3, 0, 3,
                                           False)
        st.squadrons["blue_boom"] = Squadron("blue_boom", Side.BLUE, "Booms", "KC-135", "blue_ab", {"TANKER"}, 3, 0, 3,
                                             False)
        st.squadrons["blue_aw"] = Squadron("blue_aw", Side.BLUE, "Sentries", "E-3A", "blue_ab", {"AWACS"}, 3, 0, 3,
                                           False)
        self.basket = self.station("tk", "blue_tk", "Texaco 1", "TANKER", "TANKER basket", "basket", 253.0, [42, "Y"])
        self.station("boom", "blue_boom", "Arco 1", "TANKER", "TANKER boom", "boom", 252.0, [41, "Y"], y=-80_000)
        self.station("aw", "blue_aw", "Overlord 1", "AWACS", "AWACS", None, 251.0, None, y=-110_000)
        self.ctx = kneeboard.Context(st, self.w.theater, "Syria", magvar=5.0)

    def station(self, fid, sq, callsign, mission, key, kind, mhz, tacan, y=-45_000):
        st = self.w.state
        params = {"duration_s": 4 * 3600, "support": key, "from": st.clock, "until": st.clock + 4 * 3600,
                  "race_to": {"x": 50_000, "y": y}, "freq_mhz": mhz, **({"kind": kind} if kind else {}),
                  **({"tacan": tacan} if tacan else {})}
        g = self.w.flight(fid, sq, FlightState.ENROUTE, Pos(0, y), mission=mission, aircraft=1)
        g.callsign = callsign
        g.waypoints = [Waypoint(Pos(0, y), 6400, action="ORBIT", params=params),
                       Waypoint(Pos(0, -60_000), 0, action="LAND", params={"base": "blue_ab"})]
        return g

    def text(self, page):
        said = []
        orig = kneeboard.Page.line

        def line(pg, text, *a, **kw):
            said.append(text)
            return orig(pg, text, *a, **kw)
        with mock.patch.object(kneeboard.Page, "line", line):
            getattr(kneeboard.Kneeboard(self.ctx), page)(self.f)
        return said

    def test_support_page_radios_tacan_and_whether_it_fits(self):
        self.f.tanker = "tk"
        said = self.text("support_page")
        self.assertIn("Your tanker: Texaco 1, 253.000, TACAN 42Y", said)
        self.assertIn("E-3A  251.000", said)                       # AWACS first
        self.assertLess(said.index("E-3A  251.000"), said.index("KC135MPRS  253.000, TACAN 42Y"))
        self.assertIn("Basket: fits your jets", said)            # a Hornet
        self.assertIn("Boom: not for your jets", said)
        self.assertTrue(any(t.startswith("Track near") and t.endswith("FL210") for t in said))
        self.assertTrue(any("from your steerpoint" in t for t in said))

    def test_the_awacs_escort(self):
        self.assertIn("Escort: none planned", self.text("support_page"))
        from campaign.model import Package
        st = self.w.state
        e = self.w.flight("esc", "blue_sq", FlightState.ON_STATION, Pos(0, -110_000), mission="ESCORT")
        e.callsign = "Colt 3"
        e.waypoints = [Waypoint(Pos(0, -110_000), 6000, action="ORBIT",
                                params={"duration_s": 7200, "escort_of": "aw"})]
        st.packages[e.package_id] = Package(e.package_id, Side.BLUE, "escort_aw", st.clock, ["esc"])
        said = self.text("support_page")
        self.assertTrue(any(t.startswith("Escort: Colt 3 (2x FA-18C)") for t in said), said)

    def test_none_on_station(self):
        for fid in ("tk", "boom", "aw"):
            self.w.state.flights[fid].state = FlightState.LANDED
        self.assertIn("No AWACS or tankers on station while you're out.", self.text("support_page"))

    def test_the_package_page_names_the_flights_tanker(self):
        self.assertFalse(any(t.startswith("Tanker:") for t in self.text("package")))
        self.f.tanker = "tk"
        self.assertTrue(any(t.startswith("Tanker: Texaco 1 253.000, TACAN 42Y, FL210") for t in self.text("package")))

    def test_tracks_on_the_map(self):
        from campaign import kneeboard_map
        self.f.tanker = "tk"
        drawn = []
        orig = kneeboard_map.Labels.add

        def add(lb, rank, x, y, text, *a, **kw):
            drawn.append(text)
            return orig(lb, rank, x, y, text, *a, **kw)
        with mock.patch.object(kneeboard_map.Labels, "add", add):
            kneeboard_map.map_page(kneeboard.Kneeboard(self.ctx), self.f)
        self.assertIn("Texaco 1 253.000, TACAN 42Y", drawn)

    def test_racetrack_round_the_leg(self):
        from campaign.support import racetrack
        pts = racetrack(Pos(0, 0), Pos(10_000, 0), 1000)
        self.assertAlmostEqual(min(p.x for p in pts), -1000, places=3)
        self.assertAlmostEqual(max(p.x for p in pts), 11_000, places=3)
        self.assertAlmostEqual(max(abs(p.y) for p in pts), 1000, places=3)


class StoresTests(unittest.TestCase):
    """The payload is counted from the pylons: the loadout's name can be wrong (Run 56)."""

    def test_counted_from_the_pylons_named_as_the_loadout_spells_them(self):
        from campaign import payloads
        cat = {"FA-18C_hornet": {"HARMs": {"pylons": {"1": "{9X}", "2": "{HARM}", "3": "{HARM}", "4": "{TANK}",
                                                     "7": "{HARM}", "8": "{HARM}", "9": "{9X}", "5": "<CLEAN>"}}}}
        known = {"{9X}": {"name": "AIM-9X"}, "{HARM}": {"name": "LAU-118 + AGM-88"}, "{TANK}": {"name": "Fuel tank"}}
        with mock.patch.object(payloads, "_catalog", lambda: cat), mock.patch.object(payloads, "_stores", lambda: known):
            cat["FA-18C_hornet"]["AIM-9X*2, AGM-88C*2, FUEL"] = cat["FA-18C_hornet"].pop("HARMs")
            self.assertEqual(payloads.stores("FA-18C_hornet", "AIM-9X*2, AGM-88C*2, FUEL"),
                             [("AIM-9X", 2), ("AGM-88C", 4), ("fuel tank", 1)])
            known.pop("{9X}")   # a store not known: None, and the kneeboard uses the name
            self.assertIsNone(payloads.stores("FA-18C_hornet", "AIM-9X*2, AGM-88C*2, FUEL"))
            self.assertEqual(kneeboard.payload_lines("AIM-9X*2, AGM-88C*2, FUEL", 99, "FA-18C_hornet"),
                             ["2x AIM-9X, 2x AGM-88C, fuel tank"])

    def test_racks(self):
        from campaign.payloads import rack_count
        self.assertEqual([rack_count(c) for c in ("{BRU57_2*GBU-38}", "{CFT_L_GBU_12_x_4}", "LAU_88_AGM_65H_3",
                                                  "{F-15E_AAQ-14_LANTIRN}")], [2, 4, 3, 1])


class WeatherTests(unittest.TestCase):
    def test_runway_ends_from_names_or_course(self):
        self.assertEqual(kneeboard.runway_ends({"name": "13-31"}, 5), [("13", 130.0), ("31", 310.0)])
        self.assertEqual(kneeboard.runway_ends({"name": "4L"}, 5), [("04L", 40.0), ("22R", 220.0)])
        self.assertEqual([n for n, _ in kneeboard.runway_ends({"course": -1.5708}, 5)], ["09", "27"])

    def test_runway_into_the_wind(self):
        ab = {"runways": [{"name": "09-27", "length": 2500}]}
        # The mission's wind blows to 070 true: from 250 true, 245 magnetic.
        self.assertEqual(kneeboard.runway_in_use(ab, {"wind_ground": {"speed": 6, "dir": 70}}, 5),
                         ("27", "wind 245/12: 11 kt head, 5 kt cross"))
        self.assertEqual(kneeboard.runway_in_use(ab, {"wind_ground": {"speed": 0.5, "dir": 70}}, 5), ("27", "wind calm"))
        self.assertIsNone(kneeboard.runway_in_use(ab, None, 5))
        self.assertIsNone(kneeboard.runway_in_use({}, {"wind_ground": {"speed": 6, "dir": 70}}, 5))

    def test_weather_lines(self):
        lines = kneeboard.weather_lines({"preset": "Preset7", "base": 2500, "visibility": 80_000, "temperature": 20,
                                         "qnh": 760, "wind_ground": {"speed": 3, "dir": 70}}, 5)
        self.assertEqual(lines, ["Scattered clouds at 8,000 ft", "Visibility 10+ nm, 20°C, QNH 29.92 (1013 hPa)",
                                 "Wind SFC 245/6"])
        self.assertEqual(kneeboard.weather_lines(None, 5), [])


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
                          for n in ("1_package", "2_comms", "3_map", "4_route", "5_target", "6_airfields", "7_support")])


if __name__ == "__main__":
    unittest.main()
