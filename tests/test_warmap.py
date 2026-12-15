import asyncio
import re
import unittest
from pathlib import Path

from campaign import warmap
from campaign.catalog import cruise_ms
from campaign.model import (CampaignState, Battle, Flight, FlightState, GroundOrder, GroundRole, GroundUnit,
                            ObjectiveDef, ObjectiveState, ObjectiveType, Package, Pos, Side, Squadron, Theater,
                            Waypoint)
from campaign.settings import SettingsError, server_config
from campaign.warmap import NM, Picture, WarMap, territory

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "lua" / "client" / "campaign_client.lua"


def area(poly):
    return abs(sum(p["x"] * q["y"] - q["x"] * p["y"] for p, q in zip(poly, poly[1:] + poly[:1]))) / 2


def inside(x, y, poly):
    ring = [(p["x"], p["y"]) for p in poly]
    return warmap._inside(x, y, ring)


class TerritoryTests(unittest.TestCase):
    def test_a_straight_front_halfway_between(self):
        # Blue to the west (small y), red to the east: the front runs north-south at y = 50 km.
        blue = [Pos(x, 0) for x in (0, 40_000, 80_000)]
        red = [Pos(x, 100_000) for x in (0, 40_000, 80_000)]
        t = territory(blue, red)
        self.assertEqual((len(t.blue), len(t.red), len(t.front)), (1, 1, 1))
        for p in t.front[0][1:-1]:
            self.assertAlmostEqual(p["y"], 50_000, delta=200)
        # The two sides tile the box: nothing missing, nothing twice.
        xs = [p["x"] for p in t.blue[0] + t.red[0]]
        ys = [p["y"] for p in t.blue[0] + t.red[0]]
        box = (max(xs) - min(xs)) * (max(ys) - min(ys))
        self.assertAlmostEqual(area(t.blue[0]) + area(t.red[0]), box, delta=box * 1e-6)
        self.assertTrue(inside(40_000, 0, t.blue[0]))
        self.assertTrue(inside(40_000, 100_000, t.red[0]))

    def test_an_east_west_front_is_still_one_polygon_a_side(self):
        # The southern Syria front runs along the grid rows: it must not break into cells.
        blue = [Pos(0, y) for y in range(0, 200_001, 25_000)]
        red = [Pos(60_000 + (y % 50_000) / 5, y) for y in range(0, 200_001, 25_000)]
        t = territory(blue, red)
        self.assertEqual((len(t.blue), len(t.red)), (1, 1))
        self.assertLess(sum(len(p) for p in t.blue + t.red), 120)

    def test_an_enclave_is_a_ring(self):
        blue = [Pos(x, y) for x in (0, 50_000, 100_000) for y in (0, 50_000, 100_000) if (x, y) != (50_000, 50_000)]
        red = [Pos(50_000, 50_000), Pos(200_000, 200_000)]
        t = territory(blue, red)
        rings = [ln for ln in t.front if ln[0] == ln[-1]]
        self.assertEqual(len(rings), 1)
        self.assertTrue(any(inside(50_000, 50_000, p) and area(p) < 60_000 ** 2 for p in t.red))   # its own cell, 50 km a side

    def test_one_side_only(self):
        self.assertEqual(territory([Pos(0, 0)], []).front, [])


def obj(oid, x, y, t=ObjectiveType.CITY):
    return ObjectiveDef(oid, oid.replace("_", " ").title(), t, Pos(x, y), [], 2)


class World:
    """Blue in the west (y < 0), red in the east; the front at y = 0. km."""

    def __init__(self):
        k = 1000
        objs = [obj("blue_ab", 0, -60 * k, ObjectiveType.AIRBASE), obj("west_town", 0, -15 * k),
                obj("east_town", 0, 15 * k), obj("red_ab", 0, 120 * k, ObjectiveType.AIRBASE),
                obj("red_depot", 20 * k, 60 * k, ObjectiveType.DEPOT)]
        self.theater = Theater("Syria", {o.id: o for o in objs}, [])
        self.state = CampaignState("Syria", 3600 * 26 + 60 * 5, {})
        for o in objs:
            self.state.objectives[o.id] = ObjectiveState(o.id, Side.BLUE if o.pos.y < 0 else Side.RED)
        self.state.squadrons = {
            "blue_sq": Squadron("blue_sq", Side.BLUE, "VFA-1", "FA-18C_hornet", "blue_ab", {"CAP"}, 10, 2, 12, True),
            "red_sq": Squadron("red_sq", Side.RED, "1 Sqn", "MiG-29A", "red_ab", {"CAP"}, 8, 0, 8, False)}

    def unit(self, uid, side, x, y, comp, role, **kw):
        u = GroundUnit(uid, side, uid.replace("_", " "), role, comp, Pos(x, y), None, kw.pop("order", GroundOrder.DEFEND),
                       **kw)
        self.state.ground_units[uid] = u
        return u

    def flight(self, fid, sq, state, pos=None, mission="CAP", takeoff=0.0, player=False, aircraft=2):
        f = Flight(fid, f"p_{fid}", sq, fid.upper(), mission, aircraft, "", [Waypoint(Pos(0, -20_000), 7000)],
                   takeoff, state=state, player_preferred=player, pos=pos, alt_m=7900 if pos else None,
                   hdg=90 if pos else None)
        self.state.flights[fid] = f
        self.state.packages[f.package_id] = Package(f.package_id, Side.BLUE, "east_town", 0, [fid])
        return f

    def picture(self, **kw):
        return Picture(self.state, self.theater, Side.BLUE, magvar=5.0, side_names={Side.BLUE: "Coalition"},
                       **kw).build()


def infos(spec):
    return [o.get("info") or "" for o in spec["objects"]]


class IntelTests(unittest.TestCase):
    def setUp(self):
        self.w = World()

    def test_what_blue_knows_of_red_ground(self):
        w, k = self.w, 1000
        w.unit("far_tanks", Side.RED, 0, 90 * k, {"T-72B": 30}, GroundRole.ARMOR)
        w.unit("near_tanks", Side.RED, 5 * k, 6 * k, {"T-72B": 23}, GroundRole.ARMOR)
        w.unit("our_mech", Side.BLUE, 0, -5 * k, {"M-2 Bradley": 12}, GroundRole.MECH, full=15)
        text = "\n".join(infos(w.picture()))
        self.assertEqual(text.count("Enemy armour"), 1)
        self.assertIn("about 25 vehicles", text)           # a rough count, not 23
        self.assertNotIn("far tanks", text)                # nor its name
        self.assertIn("our mech\nDefending\n12 of 15 vehicles", text)

    def air_defence(self):
        w, k = self.w, 1000
        w.unit("far_sa10", Side.RED, 0, 110 * k, {"S-300PS 5P85C ln": 4, "S-300PS 40B6M tr": 1}, GroundRole.SAM,
               full=8)
        w.unit("far_sa6", Side.RED, 25 * k, 100 * k, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        w.unit("far_shilka", Side.RED, 0, 100 * k, {"ZSU-23-4 Shilka": 2}, GroundRole.AAA)
        w.unit("near_shilka", Side.RED, 0, 3 * k, {"ZSU-23-4 Shilka": 2}, GroundRole.AAA)
        w.unit("our_hawk", Side.BLUE, 0, -50 * k, {"Hawk ln": 3, "Hawk sr": 1, "Hawk tr": 1}, GroundRole.SAM)
        w.unit("our_avenger", Side.BLUE, 0, -10 * k, {"M1097 Avenger": 2}, GroundRole.SAM)

    @staticmethod
    def sites(spec):
        """Each air defence icon's (label, y in km) -> its layer fields."""
        return {(o["label"], round(o["y"] / 1000)): {key: o[key] for key in ("detail", "groups") if key in o}
                for o in spec["objects"] if o["kind"] == "icon" and o["sym"].startswith(("sam", "aaa"))}

    def test_air_defence_layers(self):
        self.air_defence()
        spec = self.w.picture()
        sites = self.sites(spec)
        self.assertEqual(sites[("SA-10", 110)], {})                 # long range: always
        self.assertEqual(sites[("SA-6", 100)], {"detail": True})    # radiates: known, zoomed in
        self.assertEqual(sites[("ZSU-23-4", 3)], {"detail": True})  # the one near our ground
        self.assertEqual(sites[("Hawk", -50)], {"detail": True})    # ours, not long range
        self.assertEqual(sites[("Avenger", -10)], {"detail": True})
        self.assertEqual(len(sites), 5)     # the far Shilka is on nobody's route: not sent
        self.assertEqual(spec["detail_scale"], round(40 * warmap.NM))
        text = "\n".join(infos(spec))
        self.assertIn("SA-10 (red)\n3 or 4 launchers\nReported damaged\nRadar active", text)
        self.assertIn("our hawk\nHawk: 3 launchers, 5 of 5 vehicles\nRadar active", text)
        self.assertIn("our avenger\nAvenger: 2 launchers, 2 of 2 vehicles", text)
        self.assertNotIn("Avenger, 2 of 2 vehicles\nRadar", text)   # no radar we model
        rings = [o for o in spec["objects"] if o["kind"] == "ring"]
        self.assertEqual(len(rings), 5)
        self.assertFalse(any("info" in o for o in rings))  # clicks go to what's inside
        self.assertEqual([o for o in rings if "detail" not in o][0]["r"], 75_000)
        self.assertNotIn("KNOWN THREATS", spec["panel"])   # no summary: the map shows them

    def test_a_selected_flight_shows_the_air_defence_on_its_route(self):
        self.air_defence()
        w, k = self.w, 1000
        f = w.flight("strike", "blue_sq", FlightState.PLANNED, mission="STRIKE", takeoff=w.state.clock + 600,
                     player=True)
        f.waypoints = [Waypoint(Pos(0, 50 * k), 7000), Waypoint(Pos(0, 101 * k), 7000)]
        spec = w.picture()
        sites = self.sites(spec)
        self.assertEqual(sites[("ZSU-23-4", 100)], {"groups": ["f:strike"]})  # 1 km off the route: sent now
        self.assertEqual(sites[("SA-6", 100)], {"detail": True, "groups": ["f:strike"]})  # 25 km off, reaches 22 + 3 nm
        self.assertEqual(sites[("SA-10", 110)], {})        # shown anyway
        ring = next(o for o in spec["objects"] if o["kind"] == "ring" and o["r"] == 2500 and o.get("groups") == ["f:strike"])
        self.assertEqual(ring["groups"], ["f:strike"])     # the ring goes with its site
        route = next(o for o in spec["objects"] if o["kind"] == "line" and o.get("select") == "f:strike")
        self.assertIn("Air defence on the route: ZSU-23-4 x2, SA-10, SA-6", route["info"])  # and the near one

    def test_airbases_and_targets(self):
        text = "\n".join(infos(self.w.picture()))
        self.assertIn("Blue Ab (Coalition)\nVFA-1: 10 FA-18C_hornet ready, 2 damaged: 11 (14 h), 12 (14 h)", text)   # (unnumbered squadron: no prefix)
        self.assertIn("Red Ab (red)\nReported here: MiG-29A", text)
        self.assertNotIn("1 Sqn", text)          # the enemy's squadron details aren't known
        self.assertIn("Red Depot: depot (red)", text)

    def test_our_infrastructure_too(self):
        w = self.w
        o = obj("blue_depot", 10_000, -40_000, ObjectiveType.DEPOT)
        w.theater.objectives[o.id] = o
        w.state.objectives[o.id] = ObjectiveState(o.id, Side.BLUE)
        self.assertIn("Blue Depot: depot (Coalition)", "\n".join(infos(w.picture())))

    def test_flights(self):
        w, k = self.w, 1000
        w.flight("cap1", "blue_sq", FlightState.ENROUTE, Pos(0, -30 * k), player=True)
        w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        w.flight("later", "blue_sq", FlightState.PLANNED, mission="CAS", takeoff=w.state.clock + 4 * 3600, player=True)
        w.flight("seen", "red_sq", FlightState.ENROUTE, Pos(0, 60 * k))       # 65 km from our airbase
        w.flight("unseen", "red_sq", FlightState.ENROUTE, Pos(0, 170 * k))    # 230 km
        spec = w.picture()
        text = "\n".join(infos(spec))
        self.assertIn("CAP1: 2x FA-18C_hornet\nCAP at East Town\nenroute, 25,919 ft, heading 085M", text)
        self.assertIn("Player flight: 0 of 2 seats taken", text)
        self.assertEqual(text.count("Enemy fighters"), 1)
        self.assertIn("Heading 085M at 26,000 ft", text)
        routes = [o for o in spec["objects"] if o["kind"] == "line" and o["style"] != "boundary" and "groups" not in o]
        self.assertEqual(routes, [])        # routes only while their flight is selected
        self.assertIn("Day 2  02:05", spec["panel"])
        self.assertEqual([b["label"] for b in spec["flights"]],   # the panel's buttons; "later" is 4 h out
                         ["CAP1  CAP  enroute  0/2 seats", "BAI2  BAI  T-0:30:00  0/2 seats"])

    def test_a_flight_button_selects_its_plan(self):
        w, k = self.w, 1000
        f = w.flight("cas3", "blue_sq", FlightState.PLANNED, mission="CAS", takeoff=w.state.clock + 2 * 3600,
                     player=True)
        f.waypoints = [Waypoint(Pos(0, 50 * k), 7000, action="CAS")]
        w.unit("shilka", Side.RED, 0, 40 * k, {"ZSU-23-4 Shilka": 2}, GroundRole.AAA)
        spec = w.picture()
        [button] = spec["flights"]
        self.assertEqual(button["label"], "CAS3  CAS  T-2:00:00  0/2 seats")
        self.assertEqual((button["name"], button["takeoff_in"], button["tail"]), ("CAS3  CAS", 7200, "0/2 seats"))
        self.assertEqual(warmap.t_minus(-75), "T+0:01:15")
        self.assertEqual(button["select"], "f:cas3")
        self.assertIn("Air defence on the route: ZSU-23-4", button["info"])
        # The whole plan in view: from the airbase (y -60 km) to its waypoint (y 50).
        self.assertEqual(button["fit"], [0, -60_000, 0, 50_000])
        in_group = [o for o in spec["objects"] if o.get("groups") == ["f:cas3"]]
        kinds = sorted(o["kind"] + ":" + o.get("sym", o.get("style", "")) for o in in_group)
        # Only while selected: its route (white), its waypoints' times, its target and the Shilka.
        self.assertEqual(kinds, ["icon:aaa", "icon:target", "line:solid2", "ring:dash", "text:"])
        route = next(o for o in in_group if o["kind"] == "line")
        self.assertEqual((route["color"], route["select"]), (warmap.WHITE, "f:cas3"))
        target = next(o for o in in_group if o.get("sym") == "target")
        self.assertEqual((target["y"], target["info"]), (50_000, "CAS3's target: East Town"))   # its attack point
        # 110 km at the Hornet's cruise speed after take-off at 04:05.
        leg = 110_000 / cruise_ms("FA-18C_hornet")
        eta = w.state.clock + 2 * 3600 + leg
        text = next(o for o in in_group if o["kind"] == "text")["text"]
        self.assertEqual(text, f"TGT {warmap.hhmm(eta)} +{int(leg) // 3600}:{int(leg) // 60 % 60:02d}")

    def test_a_sead_flights_target_is_its_sam_site(self):
        # Run 27: Colt 4, the SEAD of a CAS package, had its marker on the CAS's target, 21 km away.
        w, k = self.w, 1000
        cas = w.flight("cas1", "blue_sq", FlightState.PLANNED, mission="CAS", takeoff=w.state.clock + 600,
                       player=True)
        cas.waypoints = [Waypoint(Pos(0, 15 * k), 7000, action="CAS")]
        sead = w.flight("sead2", "blue_sq", FlightState.PLANNED, mission="SEAD", takeoff=w.state.clock + 500,
                        player=True)
        sead.waypoints = [Waypoint(Pos(0, 36 * k), 7000, action="SEAD")]
        sead.package_id = cas.package_id
        w.state.packages[cas.package_id].flight_ids.append("sead2")
        w.unit("sa6", Side.RED, 2 * k, 37 * k, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        spec = w.picture()
        targets = {o["groups"][0]: (o["x"], o["y"], o["info"]) for o in spec["objects"] if o.get("sym") == "target"}
        self.assertEqual(targets["f:sead2"], (2_000, 37_000, "SEAD2's target: SA-6 site"))   # the site itself
        self.assertEqual(targets["f:cas1"], (0, 15_000, "CAS1's target: East Town"))
        info = next(b["info"] for b in spec["flights"] if b["select"] == "f:sead2")
        self.assertIn("SEAD at SA-6 site", info)

    def test_a_selected_flight_shows_its_package_in_yellow(self):
        w, k = self.w, 1000
        sead = w.flight("sead1", "blue_sq", FlightState.PLANNED, mission="SEAD", takeoff=w.state.clock + 600,
                        player=True)
        strike = w.flight("strike2", "blue_sq", FlightState.PLANNED, mission="STRIKE",
                          takeoff=w.state.clock + 900, player=True)
        strike.waypoints = [Waypoint(Pos(0, 10 * k), 7000, action="BOMB", tot=w.state.clock + 3600)]
        strike.package_id = sead.package_id
        w.state.packages[sead.package_id].flight_ids.append("strike2")
        spec = w.picture()
        yellow = [o for o in spec["objects"] if o["kind"] == "line" and o["color"] == warmap.YELLOW]
        # Each one's route in yellow while the other is selected.
        self.assertEqual(sorted(tuple(o["groups"]) for o in yellow), [("f:sead1",), ("f:strike2",)])
        self.assertEqual(spec["packages"], {"f:sead1": sead.package_id, "f:strike2": sead.package_id})
        label = next(o for o in spec["objects"] if o["kind"] == "text" and o["groups"] == ["f:sead1"]
                     and o["color"] == warmap.YELLOW)
        self.assertEqual(label["text"], "STRIKE2 STRIKE 03:05")     # its time on target
        tgt = next(o for o in spec["objects"] if o["kind"] == "text" and o["groups"] == ["f:strike2"]
                   and o["color"] == warmap.WHITE)
        self.assertEqual(tgt["text"], "TGT 03:05 +0:45")

    def test_time_of_day_and_weather(self):
        w = self.w
        spec = Picture(w.state, w.theater, Side.BLUE, tod_offset=8 * 3600,
                       weather="scattered clouds at 8,000 ft, wind 12 kt").build()
        self.assertEqual(spec["panel"][:2], ["Day 2  10:05", "Scattered clouds at 8,000 ft, wind 12 kt"])

    def test_weather_text(self):
        self.assertEqual(warmap.weather_text({"preset": "Preset5", "base": 2500, "visibility": 80_000,
                                              "wind_ground": {"speed": 6, "dir": 90}, "temperature": 18.4}),
                         "scattered clouds at 8,000 ft, visibility 10+ nm, wind 12 kt, 18°C")
        self.assertEqual(warmap.weather_text({"visibility": 5000, "fog": True, "wind_ground": {"speed": 0.5}}),
                         "clear, fog, visibility 3 nm, calm")
        self.assertEqual(warmap.weather_text({"preset": "RainyPreset2", "base": 900}), "overcast and rain at 3,000 ft")
        self.assertEqual(warmap.weather_text(None), "")

    def test_battles_and_news(self):
        w = self.w
        w.state.battles["east_town"] = Battle("east_town", Side.BLUE, 0.0, hours=3)
        spec = w.picture(news=["02:00 Coalition attacks East Town"])
        self.assertIn("Battle of East Town", [o.get("text") for o in spec["objects"]])
        self.assertIn("  East Town: Coalition attacking, 3 h", spec["panel"])
        self.assertIn("  02:00 Coalition attacks East Town", spec["panel"])
        town = w.theater.objectives["east_town"].pos
        self.assertEqual((spec["center"]["x"], spec["center"]["y"]), (round(town.x), round(town.y)))


class SupportTests(unittest.TestCase):
    """Backlog item 14, step 5: our AWACS and tanker tracks on the war map and its panel."""

    def test_tracks_drawn_and_listed(self):
        w = World()
        st = w.state
        st.squadrons["blue_tk"] = Squadron("blue_tk", Side.BLUE, "Tankers", "KC135MPRS", "blue_ab", {"TANKER"}, 3, 0, 3,
                                           False)
        params = {"duration_s": 4 * 3600, "support": "TANKER basket", "from": st.clock - 600,
                  "until": st.clock + 4 * 3600, "race_to": {"x": 50_000, "y": -45_000}, "kind": "basket",
                  "freq_mhz": 253.0, "tacan": [42, "Y"]}
        tk = w.flight("tk", "blue_tk", FlightState.ON_STATION, Pos(0, -45_000), mission="TANKER", aircraft=1)
        tk.callsign = "Texaco 1"
        tk.waypoints = [Waypoint(Pos(0, -45_000), 6400, action="ORBIT", params=params),
                        Waypoint(Pos(0, -60_000), 0, action="LAND", params={"base": "blue_ab"})]
        spec = w.picture()
        self.assertIn("Texaco 1 253.000, TACAN 42Y", [o.get("text") for o in spec["objects"]])
        track = next(o for o in spec["objects"] if o["kind"] == "line" and o.get("info", "").startswith("Texaco 1"))
        self.assertEqual(track["style"], "dash")
        self.assertEqual(track["points"][0], track["points"][-1])   # closed
        self.assertIn("  Texaco 1 tanker (basket): 253.000, TACAN 42Y, FL210", spec["panel"])
        tk.state = FlightState.LOST     # gone: neither
        spec = w.picture()
        self.assertNotIn("SUPPORT", spec["panel"])
        self.assertNotIn("Texaco 1 253.000, TACAN 42Y", [o.get("text") for o in spec["objects"]])
        # An AWACS says who's escorting it.
        st.squadrons["blue_aw"] = Squadron("blue_aw", Side.BLUE, "Sentries", "E-3A", "blue_ab", {"AWACS"}, 3, 0, 3,
                                           False)
        aw = w.flight("aw", "blue_aw", FlightState.ON_STATION, Pos(0, -80_000), mission="AWACS", aircraft=1)
        aw.callsign = "Overlord 1"
        aw.waypoints = [Waypoint(Pos(0, -80_000), 9100, action="ORBIT", params={
            **params, "support": "AWACS", "kind": None, "freq_mhz": 251.0, "tacan": None,
            "race_to": {"x": 50_000, "y": -80_000}})]
        self.assertIn("  Overlord 1 AWACS: 251.000, FL300, no escort", w.picture()["panel"])
        e = w.flight("esc", "blue_sq", FlightState.ON_STATION, Pos(0, -80_000), mission="ESCORT")
        e.callsign = "Colt 3"
        e.waypoints = [Waypoint(Pos(0, -80_000), 8500, action="ORBIT", params={"duration_s": 7200, "escort_of": "aw"})]
        st.packages[e.package_id].tot = st.clock - 60
        self.assertIn("  Overlord 1 AWACS: 251.000, FL300, escort Colt 3", w.picture()["panel"])


class SymbolTests(unittest.TestCase):
    def test_the_client_knows_every_symbol(self):
        lua = CLIENT.read_text()
        table = lua[lua.index("local SYMBOLS = {"):]
        table = table[:table.index("\n}")]
        known = set(re.findall(r"(\w+) = \"", table))
        used = (set(warmap.ROLE_SYM.values()) | set(warmap.INFRA_SYM.values())
                | {"airbase", "farp", "target", "sam_long", "sam_medium", "sam_short", "aaa", "helo", "awacs",
                   "tanker", "fighter", "attack"})
        self.assertEqual(used - known, set())
        self.assertIn("spec.show == false", lua)


class Hooks:
    def __init__(self):
        self.calls = []

    async def __call__(self, op, data):
        self.calls.append((op, data))

    def maps(self):
        return [(d["player_id"], d["args"][0]["show"], d["args"][0]["keep_view"]) for op, d in self.calls
                if op == "client_rpc" and d["method"] == "campaignMap"]


class WarMapTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.w = World()
        self.hooks = Hooks()
        self.now = 1000.0
        self.map = WarMap(self.w.state, self.w.theater, self.hooks, refresh_s=30, clock=lambda: self.now)
        self.tasks = []

    def bg(self, coro):
        self.tasks.append(asyncio.ensure_future(coro))

    async def settle(self):
        await asyncio.gather(*self.tasks)
        self.tasks = []

    async def test_hello_preloads_hidden_and_refreshes(self):
        self.assertTrue(self.map.on_player({"kind": "client_hello", "player_id": 3, "version": 4}, self.bg))
        await self.settle()
        self.assertEqual(self.hooks.maps(), [(3, False, False)])
        self.assertIn("Ctrl+Shift+F8", self.hooks.calls[-1][1]["text"])
        self.now += 10
        await self.map.tick()
        self.assertEqual(len(self.hooks.maps()), 1)
        self.now += 25
        await self.map.tick()
        self.assertEqual(self.hooks.maps()[-1], (3, False, True))   # kept view, not popped open
        self.map.on_player({"kind": "player_disconnect", "player_id": 3}, self.bg)
        self.now += 60
        await self.map.tick()
        self.assertEqual(len(self.hooks.maps()), 2)

    async def test_an_open_map_refreshes_live(self):
        # Client script 36 says when the map is on screen (map_read) and shut (map_hidden): open,
        # it's refreshed every live_s (5 s) so flights move; shut, every refresh_s. Older: refresh_s.
        for pid, version in ((1, warmap.LIVE_VERSION), (2, warmap.LIVE_VERSION - 1)):
            self.map.on_player({"kind": "client_hello", "player_id": pid, "version": version}, self.bg)
            self.map.on_player({"kind": "client_web", "player_id": pid, "stage": "map_read"}, self.bg)
        await self.settle()
        start = len(self.hooks.maps())
        for _ in range(4):
            self.now += 6
            await self.map.tick()
        sent = [p for p, *_ in self.hooks.maps()[start:]]
        self.assertEqual(sent, [1, 1, 1, 1])               # 24 s: player 2 waits for 30
        self.map.on_player({"kind": "client_web", "player_id": 1, "stage": "map_hidden"}, self.bg)
        for _ in range(3):
            self.now += 6
            await self.map.tick()
        self.assertEqual([p for p, *_ in self.hooks.maps()[start + 4:]], [2])   # 1 shut: back to 30 s

    async def test_map_command_shows_it(self):
        self.assertTrue(self.map.on_player({"kind": "chat_command", "player_id": 5, "text": "map"}, self.bg))
        self.assertFalse(self.map.on_player({"kind": "chat_command", "player_id": 5, "text": "status"}, self.bg))
        await self.settle()
        self.assertEqual(self.hooks.maps(), [(5, True, False)])
        # Never said hello (a restarted server, or no client script): say what it needs.
        self.assertIn("client script", self.hooks.calls[-1][1]["text"])

    async def test_god_view_button(self):
        from campaign.intel import Intel
        intel = Intel(self.w.state, self.w.theater)
        site = self.w.unit("red_sa6", Side.RED, 0, 40_000, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        self.w.flight("dead1", "blue_sq", FlightState.ON_STATION, mission="DEAD")
        intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4")
        site.composition = {t: 0 for t in site.composition}   # dead, not known yet
        self.map.intel = intel
        for pid, version in ((1, warmap.GOD_VERSION), (2, warmap.GOD_VERSION - 1)):
            self.map.on_player({"kind": "client_hello", "player_id": pid, "version": version}, self.bg)
            self.map.ucids[pid] = f"u{pid}"
        await self.settle()

        def spec(pid):
            return self.map.spec(show=False, keep_view=True, player_id=pid)

        def sam_drawn(sp):
            return any(o.get("sym", "").startswith("sam") for o in sp["objects"])
        self.assertNotIn("god", spec(1))                      # off: no button
        self.assertTrue(sam_drawn(spec(1)))                   # beliefs: the struck site as it was
        self.map.on_player({"kind": "client_click", "player_id": 1, "key": "god", "ucid": "u1"}, self.bg)
        await self.settle()
        self.assertFalse(self.map.god_for(1))                 # not allowed here
        self.map.god_toggle = True
        self.assertEqual(spec(1)["god"], {"on": False})
        self.assertNotIn("god", spec(2))                      # an older script has no button
        self.map.on_player({"kind": "client_click", "player_id": 1, "key": "god", "ucid": "u1"}, self.bg)
        await self.settle()
        sp = spec(1)
        self.assertEqual(sp["god"], {"on": True})
        self.assertFalse(sam_drawn(sp))                       # the truth: dead
        self.assertIn("GOD VIEW", sp["panel"][0])
        self.assertTrue(sam_drawn(spec(2)))                   # only theirs
        self.assertEqual(self.hooks.maps()[-1][0], 1)         # sent them a fresh map
        self.assertTrue(self.map.god_for_ucid("u1"))          # their flight's kneeboards too
        self.assertFalse(self.map.god_for_ucid("u2"))
        self.map.on_player({"kind": "client_click", "player_id": 1, "key": "god", "ucid": "u1"}, self.bg)
        await self.settle()
        self.assertFalse(self.map.god_for(1))
        self.map.god_view = True                              # where everyone starts
        self.map.gods.clear()
        self.assertTrue(self.map.god_for(2))

    async def test_time_buttons(self):
        class Time:   # the Engine's side (campaign/server.py: set_speed)
            speed, why, asked = 1, "", []

            def speeds(self):
                return [1, 2, 4, 8, 16]

            def speed_block(self):
                return self.why

            def set_speed(self, n, who=""):
                self.asked.append((n, who))
                self.speed = n
                return f"War at {n}x"
        tc = self.map.time_control = Time()
        spec = self.map.spec(show=False, keep_view=True)
        self.assertEqual(spec["speeds"], {"options": [1, 2, 4, 8, 16], "now": 1, "why": ""})
        self.assertTrue(self.map.on_player({"kind": "client_click", "player_id": 3, "key": "speed:8",
                                            "ucid": "u3", "name": "Tim"}, self.bg))
        await self.settle()
        self.assertEqual(tc.asked, [(8, "Tim")])
        self.assertEqual(self.hooks.maps(), [(3, True, True)])       # the fresh map: its buttons
        spec = self.map.spec(show=False, keep_view=True)
        self.assertEqual((spec["speed"], spec["speeds"]["now"]), (8, 8))
        self.assertIn("WAR 8x", spec["panel"][0])
        tc.speed, tc.why = 1, "Tim is in DCS"
        self.assertEqual(self.map.spec(show=False, keep_view=True)["panel"][1], "Real time: Tim is in DCS")

    async def test_a_failing_send_is_logged_not_raised(self):
        async def broken(op, data):
            raise RuntimeError("hooks gone")
        m = WarMap(self.w.state, self.w.theater, broken, clock=lambda: self.now)
        m.on_player({"kind": "client_hello", "player_id": 3}, self.bg)
        with self.assertLogs("campaign", "WARNING"):
            await self.settle()

    async def test_join_and_leave_a_flight(self):
        w = self.w
        w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        w.flight("cas3", "blue_sq", FlightState.PLANNED, mission="CAS", takeoff=w.state.clock + 3600, player=True)
        self.map.on_player({"kind": "client_hello", "player_id": 3, "version": 14}, self.bg)
        await self.settle()
        joins = self.hooks.calls[0][1]["args"][0]["joins"]
        self.assertEqual(joins["f:bai2"], {"label": "Join BAI2 (2 of 2 seats free)", "key": "join:f:bai2", "ok": True})

        def click(key):
            return self.map.on_player({"kind": "client_click", "player_id": 3, "ucid": "abc", "name": "Viper",
                                       "key": key}, self.bg)
        self.assertTrue(click("join:f:bai2"))
        await self.settle()
        self.assertEqual(w.state.flights["bai2"].player_seats, {1: "abc"})
        self.assertIn("You're BAI2-1: BAI, take-off 02:35 (T-0:30:00)", self.hooks.calls[-2][1]["text"])
        spec = self.hooks.calls[-1][1]["args"][0]           # sent again at once, the view kept
        self.assertEqual((spec["show"], spec["keep_view"]), (True, True))
        self.assertEqual(spec["joins"]["f:bai2"]["label"], "Leave BAI2 (you're BAI2-1)")
        button = next(b for b in spec["flights"] if b["select"] == "f:bai2")
        self.assertEqual(button["tail"], "1/2 seats")
        self.assertIn("BAI2-1: you", button["info"])
        # One flight at a time: joining another leaves the first.
        click("join:f:cas3")
        await self.settle()
        self.assertEqual((w.state.flights["bai2"].player_seats, w.state.flights["cas3"].player_seats),
                         ({1: None}, {1: "abc"}))
        self.assertIn("You've left BAI2", self.hooks.calls[-2][1]["text"])
        click("leave:f:cas3")
        await self.settle()
        self.assertEqual(w.state.flights["cas3"].player_seats, {1: None})

    async def test_only_flights_the_players_dcs_can_fly(self):
        # The host joined an F-16 flight without the F-16 installed: DCS never put them in (Run 70).
        w = self.w
        w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        w.state.squadrons["vipers"] = Squadron("vipers", Side.BLUE, "Vipers", "F-16C_50", "blue_ab", {"SEAD"}, 8, 0, 8,
                                               True)
        w.flight("sead5", "vipers", FlightState.PLANNED, mission="SEAD", takeoff=w.state.clock + 1800, player=True)
        self.map.on_player({"kind": "client_hello", "player_id": 3, "version": 31,
                            "modules": "A-10C_2,FA-18C,JF-17,Su-25T,TF-51D"}, self.bg)
        await self.settle()
        joins = self.hooks.calls[0][1]["args"][0]["joins"]
        self.assertTrue(joins["f:bai2"]["ok"])                                   # a Hornet: yes
        self.assertEqual(joins["f:sead5"], {"label": "SEAD5: needs the F-16C module", "key": "", "ok": False})
        self.map.on_player({"kind": "client_click", "player_id": 3, "ucid": "abc", "name": "Viper",
                            "key": "join:f:sead5"}, self.bg)
        await self.settle()
        self.assertNotIn("abc", w.state.flights["sead5"].player_seats.values())
        self.assertIn("your DCS doesn't have the F-16C module", self.hooks.calls[-2][1]["text"])
        # A seat taken before (or an old client script, which doesn't say): Fly says what's wrong.
        w.state.flights["sead5"].player_seats = {1: "abc"}
        w.state.flights["sead5"].committed = True
        self.map.on_player({"kind": "client_click", "player_id": 3, "ucid": "abc", "key": "fly:f:sead5"}, self.bg)
        await self.settle()
        self.assertIn("Leave it and join another flight", self.hooks.calls[-2][1]["text"])
        self.map.on_player({"kind": "client_hello", "player_id": 3, "version": 30}, self.bg)   # says nothing
        self.assertIsNone(self.map.flyable(3))

    def test_who_cant_join(self):
        w = self.w
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        self.assertEqual(self.map.join(3, "join", "bai2"), "Can't tell who you are yet: try again in a moment")
        self.map.on_player({"kind": "player_connect", "player_id": 3, "ucid": "abc", "name": "Viper"}, self.bg)
        f.player_seats, f.committed = {1: "x", 2: "y"}, True
        self.assertEqual(self.map.join(3, "join", "bai2"), "BAI2 is committed: its other seats are AI")
        f.player_seats, f.committed, f.state = {}, False, FlightState.ENROUTE
        self.assertEqual(self.map.join(3, "join", "bai2"), "BAI2 has taken off")
        f.player_preferred = False
        self.assertEqual(self.map.join(3, "join", "bai2"), "That flight isn't one players can fly")

    def test_a_full_flight_grows_for_its_players(self):
        w = self.w
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        for pid, ucid in ((1, "a"), (2, "b"), (3, "c"), (4, "d"), (5, "e")):
            self.map.on_player({"kind": "player_connect", "player_id": pid, "ucid": ucid, "name": ucid.upper()}, self.bg)
        self.map.join(1, "join", "bai2")
        self.map.join(2, "join", "bai2")
        me = Picture(w.state, w.theater, me="c")
        self.assertEqual(me.join_button(f), {"label": "Join BAI2 as BAI2-3 (adds a jet)", "key": "join:f:bai2",
                                             "ok": True})
        self.assertIn("You're BAI2-3", self.map.join(3, "join", "bai2"))
        self.assertIn("a 4-ship now", self.map.join(4, "join", "bai2"))
        self.assertEqual((f.aircraft, f.planned_size), (4, 2))
        self.assertEqual(self.map.join(5, "join", "bai2"), "BAI2 is full (4 jets, the most a flight can have)")
        self.assertEqual(Picture(w.state, w.theater, me="e").join_button(f)["label"],
                         "BAI2 is full (4 jets, the most a flight can have)")
        # Seat 3 leaves: its jet stays (seat 4's behind it), the AI's if nobody takes it.
        self.map.join(3, "leave", "bai2")
        self.assertEqual(f.aircraft, 4)
        self.assertEqual(self.map.join(5, "join", "bai2")[:13], "You're BAI2-3")
        # The last two leave: back to the planned two.
        self.assertEqual(self.map.join(4, "leave", "bai2"), "You've left BAI2: it's back to 3 jets")
        self.assertEqual(self.map.join(5, "leave", "bai2"), "You've left BAI2: it's back to 2 jets")
        self.assertEqual((f.aircraft, f.planned_size, f.player_seats), (2, 0, {1: "a", 2: "b"}))
        # Only from the squadron's spare jets: 10 ready, 2 in this flight, 7 in another.
        w.flight("other", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, aircraft=7)
        self.assertIn("You're BAI2-3", self.map.join(3, "join", "bai2"))
        self.assertEqual(self.map.join(4, "join", "bai2"), "BAI2 is full, and VFA-1 has no more jets ready")
        # Moving to another flight gives the jet back.
        w.flight("cas3", "blue_sq", FlightState.PLANNED, mission="CAS", takeoff=w.state.clock + 3600, player=True)
        self.assertIn("You've left BAI2", self.map.join(3, "join", "cas3"))
        self.assertEqual(f.aircraft, 2)

    def test_max_flight_size_setting(self):
        self.assertEqual(server_config({}).max_flight_size, 4)
        self.assertEqual(server_config({"max_flight_size": 2}).max_flight_size, 2)
        with self.assertRaises(SettingsError):
            server_config({"max_flight_size": 5})
        w = self.w
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        f.player_seats = {1: "x", 2: "y"}
        self.assertEqual(Picture(w.state, w.theater, me="c", max_flight=2).join_button(f)["label"],
                         "BAI2 is full (2 jets, the most a flight can have)")

    def test_news_and_territory_cache(self):
        self.map.add_news("coalition takes East Town")
        self.assertEqual(list(self.map.news), ["02:05 Coalition takes East Town"])
        t1 = self.map.terrain()
        self.assertIs(self.map.terrain(), t1)
        self.w.state.objectives["east_town"].owner = Side.BLUE
        self.assertIsNot(self.map.terrain(), t1)


    def test_the_missions_time_of_day(self):
        # DCS says 09:30 (abs) while the campaign clock is at 02:05: map times follow DCS.
        self.map.set_mission({"abs": 9.5 * 3600, "weather": {"preset": "Preset1"}}, self.w.state.clock)
        self.map.add_news("coalition takes East Town")
        self.assertEqual(list(self.map.news), ["09:30 Coalition takes East Town"])
        panel = self.map.spec(show=True, keep_view=False)["panel"]
        self.assertEqual(panel[:2], ["Day 2  09:30", "Few clouds"])   # the campaign's day

    def test_the_panels_tabs(self):
        # Client version 35: the status above the tabs, a tab each for the war, support and traffic.
        self.map.set_mission({"abs": 9.5 * 3600, "weather": {"preset": "Preset1"}}, self.w.state.clock)
        self.map.add_news("coalition takes East Town")
        spec = self.map.spec(show=True, keep_view=False)
        self.assertEqual(spec["status"], ["Day 2  09:30", "Few clouds"])
        self.assertEqual(set(spec["tabs"]), {"war", "support", "log"})
        self.assertEqual(spec["tabs"]["war"], ["blue 2 objectives, red 3", "No battles"])   # no FRONT heading, no indent
        self.assertEqual(spec["tabs"]["log"], ["09:30 Coalition takes East Town"])   # news, newest first
        self.assertEqual(spec["flights_more"], "")
        self.assertNotIn("UPCOMING FLIGHTS", "\n".join(spec["panel"]))

class SettingTests(unittest.TestCase):
    def test_map_refresh(self):
        self.assertEqual(server_config({}).map_refresh_s, 30)
        self.assertEqual(server_config({"map_refresh_s": 10}).map_refresh_s, 10)
        self.assertEqual(server_config({}).map_live_s, 3)
        for bad in ({"map_live_s": 1}, {"map_live_s": 40}):
            with self.assertRaises(SettingsError):
                server_config(bad)
        for bad in ({"map_refresh_s": 1}, {"map_refresh_s": "30"}):
            with self.assertRaises(SettingsError):
                server_config(bad)


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_southern_syria_has_a_war_map(self):
        from campaign.scenarios.southern_syria import make
        from campaign.server import Engine
        from campaign.settings import load_settings
        hooks = Hooks()

        async def mission(op, data):
            return {}
        e = Engine(load_settings(None), make(), mission_call=mission, hooks_call=hooks)
        self.assertIsNotNone(e.warmap)
        self.assertEqual((e.warmap.intel.name, e.warmap.god_view), ("intel", False))   # item 28: beliefs drawn
        self.assertEqual(e.air.on_passed.__name__, "on_dcs_waypoint")   # RECON flights in DCS take their film
        e.on_player({"kind": "client_hello", "player_id": 2, "version": 4})
        await asyncio.gather(*e.tasks)
        (pid, show, keep), = hooks.maps()
        spec = hooks.calls[0][1]["args"][0]
        self.assertEqual((pid, show), (2, False))
        self.assertIn("Coalition", "\n".join(spec["panel"]))
        self.assertLess(len(spec["objects"]), 400)
        e.news("coalition attacks Jabab")
        self.assertIn("Coalition attacks Jabab", e.warmap.news[-1])


if __name__ == "__main__":
    unittest.main()
