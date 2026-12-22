import unittest
from unittest import mock

from campaign import combat
from campaign.air_war import AirWar
from campaign.ground_war import GroundWar, SideOrders
from campaign.model import (Battle, CampaignState, Feature, Flight, FlightState, GroundOrder, GroundRole, GroundUnit,
                            Link, ObjectiveDef, ObjectiveState, ObjectiveType, Pos, Side, SpawnState, Squadron,
                            StartMode, Theater, Waypoint)
from campaign.persist import decode, encode
from campaign.planner import LEAD_S, Planner

KM = 1000.0


def obj(oid, x, t=ObjectiveType.CITY, country="Jordan", feats=()):
    return ObjectiveDef(oid, oid.title(), t, Pos(x, 0), list(feats), 2, country=country)


class Sky:
    """Blue airbase (bab) - home (blue town) - front (red town) - red airbase (rab), along x."""

    def __init__(self):
        rwy = [Feature("rwy_0", "1", 1.0)]
        objs = [obj("bab", -60 * KM, ObjectiveType.AIRBASE, feats=rwy), obj("home", 0),
                obj("front", 40 * KM, country="Syria"), obj("rab", 100 * KM, ObjectiveType.AIRBASE, "Syria", rwy)]
        self.theater = Theater("Syria", {o.id: o for o in objs}, [
            Link("bab", "home", "road", length_m=60 * KM), Link("home", "front", "road", length_m=40 * KM),
            Link("front", "rab", "road", length_m=60 * KM)])
        self.state = CampaignState("Syria", 0.0, {})
        for o in objs:
            self.state.objectives[o.id] = ObjectiveState(o.id, Side.BLUE if o.id in ("bab", "home") else Side.RED)
        sq = self.state.squadrons
        sq["vipers"] = Squadron("vipers", Side.BLUE, "Vipers", "F-16C_50", "bab", {"CAP", "SEAD", "CAS", "STRIKE"},
                                12, 0, 12, True)
        sq["hogs"] = Squadron("hogs", Side.BLUE, "Hogs", "A-10C_2", "bab", {"CAS"}, 8, 0, 8, True)
        sq["eagles"] = Squadron("eagles", Side.BLUE, "Eagles", "F-15C", "bab", {"CAP"}, 8, 0, 8, False)
        sq["fulcrums"] = Squadron("fulcrums", Side.RED, "Fulcrums", "MiG-29A", "rab", {"CAP"}, 8, 0, 8, False)
        self.air = AirWar(self.state, self.theater, {Side.BLUE: "offensive", Side.RED: "defensive"})

    def unit(self, uid, side, x, comp, role=GroundRole.ARMOR, at=None):
        u = GroundUnit(uid, side, uid, role, dict(comp), Pos(x, 0), at, GroundOrder.DEFEND)
        self.state.ground_units[uid] = u
        return u

    def flight(self, fid, squadron, mission, wps, n=2, pos=None, pkg="p1"):
        f = Flight(fid, pkg, squadron, fid.upper(), mission, n, "", wps, 0.0, start=StartMode.AIR)
        f.state, f.pos = FlightState.ENROUTE, pos or wps[0].pos
        self.state.flights[fid] = f
        return f


class AtTargetTests(unittest.TestCase):
    def test_sam_on_the_way_shoots_once_per_site(self):
        s = Sky()
        s.unit("sa6", Side.RED, 40 * KM, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        f = s.flight("cas1", "vipers", "CAS", [Waypoint(Pos(0, 0), 5000), Waypoint(Pos(80 * KM, 0), 5000),
                                               Waypoint(Pos(-60 * KM, 0), 0, action="LAND")])
        with mock.patch.dict(combat.SAM_TYPES, {"SA-6": combat.SamType(1.0, 22_000)}):
            s.air.on_waypoint(f, 1)      # flew through the SA-6's range
        self.assertLess(f.aircraft, 2)
        n = f.aircraft
        with mock.patch.dict(combat.SAM_TYPES, {"SA-6": combat.SamType(1.0, 22_000)}):
            s.air.on_waypoint(f, 2)      # back through it: already faced
        self.assertEqual(f.aircraft, n)

    def test_a_site_without_its_radar_doesnt_shoot(self):
        s = Sky()
        s.unit("sa6", Side.RED, 40 * KM, {"Kub 2P25 ln": 4}, GroundRole.SAM)
        self.assertEqual(s.air.sam_sites(Side.RED), [])

    def test_cas_kills_the_biggest_formation_in_the_zone(self):
        s = Sky()
        small = s.unit("r1", Side.RED, 41 * KM, {"BTR-80": 2})
        big = s.unit("r2", Side.RED, 39 * KM, {"T-72B": 10})
        f = s.flight("cas1", "hogs", "CAS", [Waypoint(Pos(40 * KM, 0), 5000, action="CAS")])
        with mock.patch.object(combat, "cas_kills", return_value={"T-72B": 3}):
            s.air.on_waypoint(f, 0)
        self.assertEqual(big.composition, {"T-72B": 7})
        self.assertEqual(small.composition, {"BTR-80": 2})
        self.assertEqual(s.air.killed[Side.BLUE], 3)

    def test_sead_takes_out_a_radar_and_covers_the_package(self):
        s = Sky()
        site = s.unit("sa6", Side.RED, 40 * KM, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        f = s.flight("sead1", "vipers", "SEAD", [Waypoint(Pos(40 * KM, 0), 6000, action="SEAD")], pkg="pk")
        with mock.patch.object(combat, "sead_kills", return_value=True), \
                mock.patch.object(combat, "sam_losses", return_value=[]):
            s.air.on_waypoint(f, 0)
        self.assertNotIn("Kub 1S91 str", site.composition)
        self.assertGreater(s.air.suppressed["pk"], s.state.clock)
        self.assertEqual(s.air.sam_sites(Side.RED), [])

    def test_dead_destroys_the_sites_launchers_and_radars(self):
        s = Sky()
        site = s.unit("sa6", Side.RED, 40 * KM, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1, "Ural-375": 3}, GroundRole.SAM)
        other = s.unit("sa6b", Side.RED, 41 * KM, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        f = s.flight("dead1", "vipers", "DEAD", [Waypoint(Pos(40 * KM, 0), 6000, action="DEAD",
                                                          params={"site": "sa6", "radius_m": 3000})], pkg="pk")
        with mock.patch.object(combat, "sam_losses", return_value=[]), \
                mock.patch.object(combat, "shorad_losses", return_value=[]), \
                mock.patch.object(combat, "poisson", return_value=3):
            s.air.on_waypoint(f, 0)
        # Two aircraft, three hits each: the radar and the four launchers before the trucks.
        self.assertEqual(site.composition, {"Ural-375": 2})
        self.assertEqual(other.composition, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1})   # the site it was sent at
        self.assertEqual([u.id for u, _ in s.air.sam_sites(Side.RED)], ["sa6b"])
        self.assertEqual(s.air.killed[Side.BLUE], 6)

    def test_dead_faces_the_sites_short_range_defence_first(self):
        s = Sky()
        site = s.unit("sa6", Side.RED, 40 * KM, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        s.unit("aaa", Side.RED, 40.5 * KM, {"ZSU-23-4 Shilka": 2}, GroundRole.AAA)
        f = s.flight("dead1", "vipers", "DEAD", [Waypoint(Pos(40 * KM, 0), 6000, action="DEAD")], pkg="pk")
        with mock.patch.object(combat, "sam_losses", return_value=[]), \
                mock.patch.object(combat, "shorad_losses", return_value=[0, 1]):
            s.air.on_waypoint(f, 0)
        self.assertEqual(f.aircraft, 0)
        self.assertEqual(site.composition, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1})

    def test_strike_on_an_airbase_closes_the_runway_for_a_while(self):
        s = Sky()
        f = s.flight("str1", "vipers", "STRIKE", [Waypoint(Pos(100 * KM, 0), 7000, action="BOMB")], n=4)
        s.air.on_waypoint(f, 0)
        rab = s.state.objectives["rab"]
        self.assertAlmostEqual(rab.function(s.theater.objectives["rab"]), 0.4)
        # Its stores too (item 43): fewer sorties until restocked.
        self.assertTrue(0.1 <= rab.stores["fuel"] <= 0.3 and 0.1 <= rab.stores["ammo"] <= 0.3, rab.stores)
        for h in range(1, 4):
            s.state.clock = h * 3600.0
            s.air.advance(s.state.clock - 3600, s.state.clock)
        self.assertGreater(rab.function(s.theater.objectives["rab"]), 0.5)


class AirToAirTests(unittest.TestCase):
    def test_cap_jumps_a_strike_flight_that_then_goes_home(self):
        s = Sky()
        cap = s.flight("cap", "eagles", "CAP", [Waypoint(Pos(20 * KM, 0), 8000, action="ORBIT")], pos=Pos(20 * KM, 0))
        red = s.flight("rbai", "fulcrums", "BAI", [Waypoint(Pos(0, 0), 5000, action="CAS"),
                                                   Waypoint(Pos(100 * KM, 0), 0, action="LAND")], pos=Pos(25 * KM, 0))
        with mock.patch.object(combat, "air_battle", return_value=([], [0])):
            s.air.advance(0, 60)
        self.assertEqual(red.aircraft, 1)
        self.assertEqual(red.next_wp, 1)            # jettisoned, on its way home
        self.assertEqual(cap.aircraft, 2)

    def test_defensive_side_leaves_a_stronger_escort_alone(self):
        s = Sky()
        s.flight("rcap", "fulcrums", "CAP", [Waypoint(Pos(30 * KM, 0), 8000, action="ORBIT")], pos=Pos(30 * KM, 0))
        s.flight("hog", "hogs", "CAS", [Waypoint(Pos(40 * KM, 0), 5000, action="CAS")], pos=Pos(35 * KM, 0))
        s.flight("esc", "eagles", "ESCORT", [Waypoint(Pos(40 * KM, 0), 8000)], pos=Pos(36 * KM, 0))
        with mock.patch.object(combat, "air_battle", return_value=([], [])) as fight:
            with mock.patch("campaign.air_war.EVADE_CHANCE", 0.0):
                s.air._engagements(60)
        # Only the Eagles' own attack on the MiGs: the MiGs didn't go for the Hogs past the escort.
        for call in fight.call_args_list:
            self.assertNotIn("A-10C_2", call.args[1].aircraft + call.args[0].aircraft)

    def test_red_scrambles_at_unescorted_flights_over_its_ground_only(self):
        s = Sky()
        hog = s.flight("hog", "hogs", "CAS", [Waypoint(Pos(40 * KM, 0), 5000, action="CAS")], pos=Pos(45 * KM, 0))
        s.air.advance(0, 60)
        ints = [f for f in s.state.flights.values() if f.mission == "INTERCEPT"]
        self.assertEqual(len(ints), 1)
        self.assertEqual(ints[0].waypoints[0].pos, hog.waypoints[0].pos)
        # Covered by an F-15 CAP: left alone.
        s2 = Sky()
        s2.flight("hog", "hogs", "CAS", [Waypoint(Pos(40 * KM, 0), 5000, action="CAS")], pos=Pos(45 * KM, 0))
        s2.flight("cap", "eagles", "CAP", [Waypoint(Pos(40 * KM, 0), 8000, action="ORBIT")], pos=Pos(40 * KM, 0))
        s2.air.advance(0, 60)
        self.assertFalse([f for f in s2.state.flights.values() if f.mission == "INTERCEPT"])

    def test_state_survives_a_save(self):
        s = Sky()
        s.air.suppressed["p"] = 99.0
        s.air.losses.append((10.0, Side.RED, "SAM"))
        data = decode(dict, encode(s.air.export()), "x")
        a2 = AirWar(s.state, s.theater, {})
        a2.restore(data)
        self.assertEqual((a2.suppressed, a2.losses), ({"p": 99.0}, [(10.0, Side.RED, "SAM")]))


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.s = Sky()
        st = self.s.state
        self.blue = self.s.unit("b1", Side.BLUE, 37 * KM, {"M-1 Abrams": 10}, at=None)
        self.red = self.s.unit("r1", Side.RED, 40 * KM, {"T-72B": 10}, at="front")
        self.blue.battle = "front"
        st.battles["front"] = Battle("front", Side.BLUE, 0.0)
        self.gw = GroundWar(st, self.s.theater, {Side.BLUE: SideOrders("attack", "rab", "Coalition"),
                                                 Side.RED: SideOrders("defend", None, "Syria", frozenset({"Syria"}))})
        self.planner = Planner(st, self.s.theater, {Side.BLUE: "offensive", Side.RED: "defensive"}, self.gw, self.s.air)

    def test_plans_three_hours_of_flights_within_the_sortie_rate(self):
        self.planner.advance(0, 60)
        blue = [f for f in self.s.state.flights.values() if self.s.state.squadrons[f.squadron_id].side is Side.BLUE]
        self.assertTrue(blue)
        self.assertTrue(all(f.takeoff_time >= LEAD_S / 3 for f in blue))
        self.assertTrue(all(f.takeoff_time < 60 + 3 * 3600 + 3600 for f in blue))
        # 28 aircraft at 2.5 sorties a day: about 3 an hour, so at most about 10 over 3 hours (+ carry).
        self.assertLessEqual(sum(f.aircraft for f in blue), 14)
        self.assertIn("CAS", {f.mission for f in blue})
        cas = next(f for f in blue if f.mission == "CAS")
        self.assertEqual(cas.waypoints[-1].action, "LAND")
        self.assertTrue(cas.player_preferred)
        self.assertTrue(cas.loadout)

    def test_sead_goes_with_a_package_a_sam_covers(self):
        self.s.unit("sa6", Side.RED, 45 * KM, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        self.planner.advance(0, 60)
        pkgs = [p for p in self.s.state.packages.values() if p.target_id == "front"]
        missions = {self.s.state.flights[i].mission for p in pkgs for i in p.flight_ids}
        self.assertIn("SEAD", missions)
        p = next(p for p in pkgs if len(p.flight_ids) > 1)
        main, sead = (self.s.state.flights[i] for i in p.flight_ids[:2])
        self.assertLess(sead.takeoff_time, main.takeoff_time + 1)   # SEAD gets there first

    def test_front_sams_get_a_dead_package_not_sead(self):
        # Item 51: the front's dangerous sites get DEAD (with its own SEAD at the site); SEAD alone isn't planned.
        self.s.unit("sa6", Side.RED, 45 * KM, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        tasks = self.planner.offensive_tasks(Side.BLUE)
        self.assertNotIn("SEAD", {t.mission for t in tasks})
        dead = next(t for t in tasks if t.mission == "DEAD")
        self.assertEqual((dead.target_id, dead.sead, dead.params["site"]), ("sa6", True, "sa6"))
        used = self.planner._package(Side.BLUE, dead, 1000.0, self.planner.reserved(), 20.0)
        self.assertGreater(used, 0)
        pkg = next(p for p in self.s.state.packages.values() if p.target_id == "sa6")
        flights = {self.s.state.flights[i].mission: self.s.state.flights[i] for i in pkg.flight_ids}
        self.assertEqual(set(flights) - {"ESCORT"}, {"DEAD", "SEAD"})
        wp = next(w for w in flights["DEAD"].waypoints if w.action == "DEAD")
        self.assertEqual((wp.pos, wp.params["site"]), (Pos(45 * KM, 0), "sa6"))
        sead_wp = next(w for w in flights["SEAD"].waypoints if w.action == "SEAD")
        self.assertEqual(sead_wp.pos, Pos(45 * KM, 0))                       # SEAD on the same site
        self.assertNotIn("AGM-88", flights["DEAD"].loadout)                  # bombs, not HARMs
        self.assertIn("AGM-88", flights["SEAD"].loadout)
        self.assertLess(flights["SEAD"].takeoff_time, flights["DEAD"].takeoff_time + 1)

    def test_dead_squadrons_need_guided_weapons(self):
        self.s.state.squadrons["vipers"].roles = {"CAP"}   # only the Hogs and Eagles left: Eagles can't
        self.s.state.squadrons["eagles"].roles = {"CAP", "STRIKE"}
        self.assertIsNone(self.planner.squadron_for(Side.BLUE, "DEAD", Pos(45 * KM, 0), 2, self.planner.reserved()))

    def test_a_site_that_stops_a_package_gets_its_dead_first(self):
        # Item 45's "the DEAD that opens the way first": an SA-10 over the target and no SEAD jets.
        from campaign.planner import Task
        self.s.unit("sa10", Side.RED, 80 * KM, {"S-300PS 5P85C ln": 4, "S-300PS 40B6M tr": 1}, GroundRole.SAM)
        self.s.state.squadrons["vipers"].roles = {"CAP", "CAS", "STRIKE"}
        task = Task(5.0, "STRIKE", Pos(100 * KM, 0), "rab", sead=True)
        self.assertEqual(self.planner._package(Side.BLUE, task, 1000.0, self.planner.reserved(), 20.0), 0)
        self.assertEqual(self.planner.blocked[Side.BLUE], {"sa10": 5.0})
        dead = next(t for t in self.planner.offensive_tasks(Side.BLUE) if t.mission == "DEAD")
        self.assertEqual((dead.target_id, dead.score), ("sa10", 6.0))
        self.s.state.ground_units["sa10"].composition.pop("S-300PS 40B6M tr")   # out of action: no more
        self.assertFalse([t for t in self.planner.offensive_tasks(Side.BLUE) if t.mission == "DEAD"])
        self.assertEqual(self.planner.blocked[Side.BLUE], {})

    def test_a_package_goes_round_the_sams_together(self):
        # Items 45, 46: an SA-10 on the straight line from the base to the target, with a way round:
        # the package goes round it, and its flights meet at one RV and fly one way in.
        from campaign import routing
        from campaign.planner import ROUTE_MAX, Task
        self.s.unit("sa10", Side.RED, 60 * KM, {"S-300PS 5P85C ln": 4, "S-300PS 40B6M tr": 1}, GroundRole.SAM)
        target = Pos(200 * KM, 0)
        task = Task(5.0, "STRIKE", target, "x", n=2, escort=True)
        used = self.planner._package(Side.BLUE, task, 1000.0, self.planner.reserved(), 20.0)
        self.assertGreater(used, 0)
        pkg = next(p for p in self.s.state.packages.values() if p.target_id == "x")
        flights = [self.s.state.flights[i] for i in pkg.flight_ids]
        self.assertEqual({f.mission for f in flights}, {"STRIKE", "ESCORT"})
        th = self.planner.threats(Side.BLUE)
        base = self.planner.base_pos(self.s.state.squadrons[flights[0].squadron_id])
        self.assertGreater(th.exposure([base, target]), 0.05)                 # straight there: through it
        for f in flights:
            route = [self.planner.base_pos(self.s.state.squadrons[f.squadron_id]), *(w.pos for w in f.waypoints)]
            self.assertLessEqual(th.exposure(route), ROUTE_MAX + 0.001)
        rvs = {next(w.pos for w in f.waypoints if w.params.get("tag") == "RV") for f in flights}
        self.assertEqual(len(rvs), 1)                                         # one rendezvous
        ips = {f.waypoints[next(i for i, w in enumerate(f.waypoints) if w.action == "BOMB" or w.params.get("target")) - 1].pos
               for f in flights}
        self.assertEqual(len(ips), 1)                                         # one way in

    def test_the_package_meets_on_our_side(self):
        # Item 55: a strike deep in red's ground (front at x = 20 km): the RV isn't 40 km short of
        # the IP over red's ground but behind the front, and the flights fly there over ours.
        from campaign.planner import RV_DEPTH_M, Task
        task = Task(5.0, "STRIKE", Pos(200 * KM, 0), "x", n=2, escort=True)
        self.assertGreater(self.planner._package(Side.BLUE, task, 1000.0, self.planner.reserved(), 20.0), 0)
        pkg = next(p for p in self.s.state.packages.values() if p.target_id == "x")
        g = self.planner.ground(Side.BLUE)
        for f in (self.s.state.flights[i] for i in pkg.flight_ids):
            rvi = next(i for i, w in enumerate(f.waypoints) if w.params.get("tag") == "RV")
            rv = f.waypoints[rvi].pos
            self.assertLess(rv.x, 20 * KM - RV_DEPTH_M + 3 * KM)
            self.assertGreaterEqual(g.depth(rv), RV_DEPTH_M)
            to_rv = [self.planner.base_pos(self.s.state.squadrons[f.squadron_id]), *(w.pos for w in f.waypoints[:rvi + 1])]
            self.assertEqual(g.enemy_m(to_rv), 0.0)

    def test_an_enclave_keeps_the_rv_clear_of_the_rings(self):
        # Item 55: a way in that never gets onto our ground: the first point clear of the rings.
        from campaign import routing
        from campaign.planner import RV_BACK_M
        way = [Pos(0, 0), Pos(200 * KM, 0)]
        th = routing.Threats([routing.Ring(Pos(200 * KM, 0), 50 * KM, 0.05, "a")])
        ground = routing.Ground([], [Pos(0, 0)])
        rv = Planner._rv(way, th, ground)
        self.assertEqual(th.pk_at(rv), 0)
        self.assertGreater(rv.x, 200 * KM - 50 * KM - 5 * KM - 1)
        self.assertEqual(Planner._rv(way, routing.Threats([]), ground), Pos(200 * KM - RV_BACK_M, 0))

    def test_no_package_without_a_way_in(self):
        # SA-10s all round the target: no way in clear of them, so no package.
        import math
        from campaign.planner import Task
        target = Pos(250 * KM, 0)
        for k in range(10):
            a = 2 * math.pi * k / 10
            self.s.unit(f"sa10_{k}", Side.RED, 0, {"S-300PS 5P85C ln": 4, "S-300PS 40B6M tr": 1}, GroundRole.SAM)
            self.s.state.ground_units[f"sa10_{k}"].pos = Pos(target.x + 90 * KM * math.cos(a), 90 * KM * math.sin(a))
        task = Task(5.0, "STRIKE", target, "x", n=2)
        self.assertEqual(self.planner._package(Side.BLUE, task, 1000.0, self.planner.reserved(), 20.0), 0)
        self.assertFalse([p for p in self.s.state.packages.values() if p.target_id == "x"])

    def _strike_eagles_at(self, x):
        # A better strike squadron (F-15E) at a far base: x along the line.
        from campaign.model import Feature
        from campaign.planner import Task
        far = obj("far", x, ObjectiveType.AIRBASE, feats=[Feature("rwy_0", "1", 1.0)])
        self.s.theater.objectives["far"] = self.planner.objs["far"] = far
        self.s.state.objectives["far"] = ObjectiveState("far", Side.BLUE)
        self.s.state.squadrons["strike_eagles"] = Squadron("strike_eagles", Side.BLUE, "Strike Eagles", "F-15ESE",
                                                           "far", {"STRIKE"}, 8, 0, 8, False)
        task = Task(5.0, "STRIKE", Pos(150 * KM, 0), "x", n=2)
        self.assertGreater(self.planner._package(Side.BLUE, task, 1000.0, self.planner.reserved(), 20.0), 0)
        pkg = next(p for p in self.s.state.packages.values() if p.target_id == "x")
        return self.s.state.flights[pkg.flight_ids[0]].squadron_id

    def test_the_best_aircraft_goes_when_it_can_make_it(self):
        # F-15Es 400 km behind the Vipers: a 1,100 km sortie, within their reach: they go.
        self.assertEqual(self._strike_eagles_at(-460 * KM), "strike_eagles")

    def test_a_closer_one_goes_when_the_best_cant(self):
        # F-15Es 1,200 km back: out of their reach (600 nm radius), so the Vipers go instead.
        from campaign.catalog import combat_radius_m
        self.assertEqual(self._strike_eagles_at(-1200 * KM), "vipers")
        sq = self.s.state.squadrons["vipers"]
        f = next(f for f in self.s.state.flights.values() if f.squadron_id == "vipers")
        route = [self.planner.base_pos(sq), *(w.pos for w in f.waypoints)]
        from campaign import routing
        self.assertLessEqual(routing.length(route), 2 * combat_radius_m(sq.aircraft_type))

    def test_aircraft_home_are_turned_round_before_they_fly_again(self):
        from campaign.model import TURNAROUND_S
        sq = self.s.state.squadrons["vipers"]
        out = sq.take(10)                         # 2 left ready
        sq.home(out[:4], 1000.0)                   # 4 back at 1000 s, being turned round
        self.assertEqual(self.planner.available(sq, self.planner.reserved()), 2)   # not the ones turning round
        self.assertEqual(self.planner.size(sq), 6)                                  # but they're the squadron's
        self.planner.advance(0, 1000.0 + TURNAROUND_S - 1)
        self.assertEqual(len(sq.aircraft_turning), 4)
        self.planner.advance(1000.0 + TURNAROUND_S - 1, 1000.0 + TURNAROUND_S)
        self.assertEqual(sq.aircraft_turning, [])
        self.assertEqual(sq.aircraft_ready, 6)                                      # the same airframes

    def test_parked_aircraft_lost_ready_ones_first(self):
        from campaign.model import AirframeState, Squadron
        sq = Squadron("s", Side.BLUE, "S", "F-16C_50", "bab", {"CAP"}, 1, 1)
        sq.add_airframe(AirframeState.TURNING, 5.0)
        sq.add_airframe(AirframeState.TURNING, 9.0)
        self.assertEqual(sorted(sq.lose_on_base(3)), [1, 3, 4])                 # the ready one, then the turning
        self.assertEqual((sq.aircraft_ready, sq.aircraft_turning, sq.aircraft_damaged), (0, [], 1))
        self.assertEqual(sq.lose_on_base(5), [2])
        self.assertEqual(sq.on_base(), 0)
        self.assertEqual(len(sq.airframes), 4)                                   # kept, lost, for the record

    def test_airframes_lost_in_the_air_war_are_the_flights_own(self):
        from campaign.model import AirframeState
        sq = self.s.state.squadrons["vipers"]
        f = self.s.flight("cas1", "vipers", "CAS", [Waypoint(Pos(0, 0), 5000)], n=2)
        f.airframes = sq.take(2, prefer=[5, 9])
        self.assertEqual(f.airframes, [5, 9])
        with mock.patch("campaign.air_war.DAMAGE_SHARE", 0.0):
            self.s.air._lose(f, [1], "SAM")
        self.assertEqual((f.airframes, f.aircraft), ([5], 1))
        self.assertIs(sq.airframe(9).state, AirframeState.LOST)
        self.assertIs(sq.airframe(5).state, AirframeState.FLYING)

    def test_damaged_aircraft_fly_home_and_are_repaired(self):
        # Hit, but only damaged: it flies on with the flight, and once home it's repaired for its
        # damage before it's ready again; one too damaged is written off.
        from campaign.model import MINOR_DAMAGE, REPAIR_S_PER_DAMAGE, TURNAROUND_S, WRITE_OFF, AirframeState
        sq = self.s.state.squadrons["vipers"]
        f = self.s.flight("cas1", "vipers", "CAS", [Waypoint(Pos(0, 0), 5000)], n=2)
        f.airframes = sq.take(2)
        a, b = f.airframes
        with mock.patch("campaign.air_war.DAMAGE_SHARE", 1.0):
            self.s.air._lose(f, [0], "SAM")
        self.assertEqual((f.airframes, f.aircraft), ([a, b], 2))           # still with the flight
        dmg = sq.airframe(a).damage
        self.assertTrue(MINOR_DAMAGE <= dmg < WRITE_OFF)
        sq.hurt(b, 0.9)
        sq.home([a, b], 100.0)
        self.assertIs(sq.airframe(a).state, AirframeState.DAMAGED)
        self.assertIs(sq.airframe(b).state, AirframeState.LOST)            # written off
        ready_at = 100.0 + TURNAROUND_S + dmg * REPAIR_S_PER_DAMAGE
        self.assertAlmostEqual(sq.airframe(a).ready_at, ready_at)
        self.assertEqual(sq.turned(ready_at - 1), 0)
        self.assertEqual(sq.turned(ready_at), 1)
        self.assertEqual((sq.airframe(a).state, sq.airframe(a).damage), (AirframeState.READY, 0.0))

    def test_a_strike_on_a_base_damages_some_parked_aircraft(self):
        from campaign.model import AirframeState
        sq = self.s.state.squadrons["fulcrums"]
        f = self.s.flight("str1", "vipers", "STRIKE", [Waypoint(Pos(100 * KM, 0), 5000, action="BOMB",
                                                                 params={"target": "rab"})], n=4)
        wrecked = []
        self.s.air.wrecked = lambda q, a: wrecked.append((q.id, a.n, a.stand))
        for a in sq.airframes:
            a.stand = ("Rab", a.n)
        with mock.patch("campaign.air_war.STRIKE_PARKED", 1.0), mock.patch("campaign.air_war.DAMAGE_SHARE", 0.5):
            self.s.air.on_waypoint(f, 0)
        self.assertEqual(sorted(wrecked), [("fulcrums", a.n, ("Rab", a.n)) for a in sq.airframes
                                           if a.state is AirframeState.LOST])   # their wrecks, where they stood
        states = [a.state for a in sq.airframes]
        self.assertIn(AirframeState.DAMAGED, states)
        self.assertIn(AirframeState.LOST, states)
        self.assertTrue(all(a.ready_at for a in sq.airframes if a.state is AirframeState.DAMAGED))

    def test_defender_keeps_cap_at_home_and_fighters_back(self):
        self.planner.advance(0, 60)
        red = [f for f in self.s.state.flights.values() if self.s.state.squadrons[f.squadron_id].side is Side.RED]
        self.assertTrue(any(f.mission == "CAP" for f in red))
        self.assertLessEqual(sum(f.aircraft for f in red), 8 - 2)   # 2 kept for intercepts

    def test_the_opening_hour_flies_more(self):
        # Item 59: the first hour flies OPENING_EXTRA_H more hours' sorties (offensive: 2), from now.
        def first_hour(p):
            return sum(f.aircraft for f in self.s.state.flights.values()
                       if self.s.state.squadrons[f.squadron_id].side is Side.BLUE and f.takeoff_time < 60 + 3600 + 900)
        self.planner.advance(0, 60)
        opening = first_hour(self.planner)
        self.assertTrue(any(f.takeoff_time < 60 + LEAD_S for f in self.s.state.flights.values()))
        self.setUp()
        self.planner.planned_until = {Side.BLUE: 60 + LEAD_S, Side.RED: 60 + LEAD_S}   # an hour like any other
        self.planner.advance(0, 60)
        self.assertGreater(opening, first_hour(self.planner))

    def test_plan_and_flights_survive_a_save(self):
        self.planner.advance(0, 60)
        st = decode(CampaignState, encode(self.s.state), "state")
        self.assertEqual(set(st.flights), set(self.s.state.flights))
        p2 = Planner(st, self.s.theater, {}, self.gw, self.s.air)
        p2.restore(decode(dict, encode(self.planner.export()), "x"))
        self.assertEqual(p2.planned_until, self.planner.planned_until)
        self.planner.h_hour[Side.BLUE] = 1234.0
        p2.restore(decode(dict, encode(self.planner.export()), "x"))
        self.assertEqual(p2.h_hour, {Side.BLUE: 1234.0})


class BdaPlannerTests(unittest.TestCase):
    """Item 28: the planner on what its side believes (campaign/intel.py)."""

    def setUp(self):
        from campaign.intel import Intel
        self.s = Sky()
        st = self.s.state
        self.s.state.squadrons["vipers"].roles |= {"RECON"}
        self.gw = GroundWar(st, self.s.theater, {Side.BLUE: SideOrders("attack", "rab", "Coalition"),
                                                 Side.RED: SideOrders("defend", None, "Syria", frozenset({"Syria"}))})
        self.s.air.intel = self.intel = Intel(st, self.s.theater)
        self.planner = Planner(st, self.s.theater, {Side.BLUE: "offensive", Side.RED: "defensive"}, self.gw, self.s.air)
        self.sa6 = self.s.unit("sa6", Side.RED, 45 * KM, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)

    def test_a_site_believed_alive_is_still_a_threat(self):
        self.intel.strike(Side.BLUE, "sa6", "dead1", "Colt 4")
        self.sa6.composition.pop("Kub 1S91 str")                      # it worked; blue doesn't know
        self.assertEqual(self.s.air.sam_sites(Side.RED), [])          # the truth: can't fire
        self.assertEqual([r.id for r in self.planner.threats(Side.BLUE).rings], ["sa6"])
        self.intel.looked(Side.BLUE, "sa6", "recon")                  # now it does
        self.assertEqual(self.planner.threats(Side.BLUE).rings, [])

    def test_a_struck_target_gets_recon_not_another_strike_until_blind(self):
        from campaign.intel import BDA_BLIND_H
        self.intel.strike(Side.BLUE, "sa6", "dead1", "Colt 4")
        tasks = self.planner.offensive_tasks(Side.BLUE)
        self.assertNotIn("sa6", [t.target_id for t in tasks if t.mission == "DEAD"])
        recon = [t for t in self.planner.recon_tasks(Side.BLUE)]
        self.assertEqual([(t.mission, t.target_id) for t in recon], [("RECON", "sa6")])
        self.s.state.clock += BDA_BLIND_H * 3600 + 60                 # no recon came: strike blind
        self.assertIn("sa6", [t.target_id for t in self.planner.offensive_tasks(Side.BLUE) if t.mission == "DEAD"])

    def test_a_recon_package_and_its_film(self):
        self.intel.strike(Side.BLUE, "sa6", "dead1", "Colt 4")
        task = self.planner.recon_tasks(Side.BLUE)[0]
        self.assertGreater(self.planner._package(Side.BLUE, task, 1000.0, self.planner.reserved(), 20.0), 0)
        pkg = next(p for p in self.s.state.packages.values() if p.target_id == "sa6")
        recon = next(self.s.state.flights[i] for i in pkg.flight_ids if self.s.state.flights[i].mission == "RECON")
        self.assertFalse(recon.player_preferred)                      # item 56
        self.assertIn("SEAD", {self.s.state.flights[i].mission for i in pkg.flight_ids})   # the site's head down
        self.assertEqual(self.planner.recon_tasks(Side.BLUE), [])     # one's on its way
        idx = next(i for i, w in enumerate(recon.waypoints) if w.action == "RECON")
        self.sa6.composition["Kub 2P25 ln"] = 1
        recon.state = FlightState.ENROUTE
        self.s.air.on_waypoint(recon, idx)
        self.assertTrue(self.intel.recon_out(Side.BLUE, "sa6"))
        b = self.intel.belief(Side.BLUE, "sa6")                       # it shot at them: alive, no more
        self.assertEqual((b.look.source, b.seen["launchers"]), ("fired", 4))
        recon.state = FlightState.LANDED
        self.intel.advance(0, 60)
        b = self.intel.belief(Side.BLUE, "sa6")
        self.assertFalse(b.unknown)
        self.assertEqual((b.look.source, b.seen["launchers"]), ("recon", 1))

    def test_a_base_believed_empty_isnt_struck(self):
        self.s.state.squadrons["fulcrums"].roles = {"CAP"}
        self.intel.strike(Side.BLUE, "rab", "strike1", "Colt 4")
        self.intel.looked(Side.BLUE, "rab", "recon", {"runway": 1.0, "aircraft": 0})
        self.assertNotIn("rab", [t.target_id for t in self.planner.offensive_tasks(Side.BLUE) if t.mission == "STRIKE"])


class DepotTests(unittest.TestCase):
    """Item 44: a supply depot's stock, struck, feeds its side's formations less well."""

    def setUp(self):
        from campaign.intel import Intel
        self.s = Sky()
        th, st = self.s.theater, self.s.state
        th.objectives["dep"] = obj("dep", 55 * KM, ObjectiveType.DEPOT, "Syria")
        th.links.append(Link("front", "dep", "road", length_m=15 * KM))
        st.objectives["dep"] = ObjectiveState("dep", Side.RED)
        self.s.air.objs = th.objectives
        self.gw = GroundWar(st, th, {Side.BLUE: SideOrders("attack", "rab", "Coalition"),
                                     Side.RED: SideOrders("defend", None, "Syria", frozenset({"Syria"}))})
        self.s.air.intel = self.intel = Intel(st, th)
        self.planner = Planner(st, th, {Side.BLUE: "offensive", Side.RED: "defensive"}, self.gw, self.s.air)
        self.red = self.s.unit("r1", Side.RED, 40 * KM, {"T-72B": 10}, at="front")

    def test_an_ai_strike_destroys_its_stock_and_it_restocks(self):
        f = self.s.flight("str1", "vipers", "STRIKE", [Waypoint(Pos(55 * KM, 0), 7000, action="BOMB")], n=4)
        self.s.air.on_waypoint(f, 0)
        short = self.s.state.objectives["dep"].stores["supply"]
        self.assertTrue(0.15 <= short <= 0.5, short)
        self.assertEqual(self.intel.belief(Side.BLUE, "dep").kind, "depot")
        self.assertAlmostEqual(self.gw.stock("dep"), 1 - short)
        self.s.state.clock = 3600.0
        self.s.air.advance(0, 3600)
        self.assertLess(self.s.state.objectives["dep"].stores["supply"], short)

    def test_resupply_from_the_best_source_and_less_from_a_struck_one(self):
        src, q = self.gw.supplier("front", self.gw.sources(Side.RED))
        self.assertEqual(src, "dep")   # nearer than the airbase
        self.s.state.objectives["dep"].stores["supply"] = 0.9
        src2, q2 = self.gw.supplier("front", self.gw.sources(Side.RED))
        self.assertEqual(src2, "rab")  # the depot's nearly empty: the airbase is better now
        self.assertLess(q2, q)
        self.red.supply = 0.5
        self.gw._recover()
        self.assertAlmostEqual(self.red.supply, 0.5 + 0.03 * q2)

    def test_the_planner_strikes_a_depot_feeding_the_front_while_it_believes_its_stocked(self):
        task = next(t for t in self.planner.offensive_tasks(Side.BLUE) if t.target_id == "dep")
        self.assertEqual((task.mission, task.target), ("STRIKE", Pos(55 * KM, 0)))
        self.intel.strike(Side.BLUE, "dep", "str1", "Colt 4")
        self.assertNotIn("dep", [t.target_id for t in self.planner.offensive_tasks(Side.BLUE)])   # held for BDA
        self.intel.looked(Side.BLUE, "dep", "recon", {"stock": 0.2})
        self.assertNotIn("dep", [t.target_id for t in self.planner.offensive_tasks(Side.BLUE)])   # not worth it
        self.assertEqual(self.intel.seen_text(self.intel.belief(Side.BLUE, "dep")), "stock 20%")

    def test_a_depot_feeding_nobody_isnt_struck(self):
        self.red.location_id = "rab"
        self.assertNotIn("dep", [t.target_id for t in self.planner.offensive_tasks(Side.BLUE)])


class ConvoyTests(unittest.TestCase):
    """Item 44: supply by road, in supply columns."""

    def setUp(self):
        from campaign.intel import Intel
        self.s = Sky()
        th, st = self.s.theater, self.s.state
        th.objectives["dep"] = obj("dep", 55 * KM, ObjectiveType.DEPOT, "Syria")
        th.links.append(Link("front", "dep", "road", length_m=15 * KM))
        st.objectives["dep"] = ObjectiveState("dep", Side.RED)
        self.s.air.objs = th.objectives
        self.gw = GroundWar(st, th, {Side.BLUE: SideOrders("attack", "rab", "Coalition"),
                                     Side.RED: SideOrders("defend", None, "Syria", frozenset({"Syria"}))}, convoys=True)
        self.s.air.intel = Intel(st, th)
        self.planner = Planner(st, th, {Side.BLUE: "offensive", Side.RED: "defensive"}, self.gw, self.s.air)
        self.red = self.s.unit("r1", Side.RED, 40 * KM, {"T-72B": 10}, at="front")
        self.red.order = GroundOrder.HOLD
        self.red.supply = 0.5

    def columns(self):
        return [u for u in self.s.state.ground_units.values() if u.role is GroundRole.SUPPLY]

    def test_a_column_takes_its_supply_by_road(self):
        self.gw._recover()
        self.assertEqual(self.red.supply, 0.5)          # 15 km from its depot: by road, not at once
        self.gw._convoys(1)
        self.assertEqual(self.columns(), [])             # every 6 h
        self.gw._convoys(6)
        c, = self.columns()
        self.assertEqual((c.convoy_for, c.side, c.route, c.composition), ("r1", Side.RED, ["front"],
                                                                          {"Ural-375": 4, "ATZ-10": 1}))
        self.assertAlmostEqual(c.load, 0.03 * self.gw.supplier("front", self.gw.sources(Side.RED))[1] * 6, 3)
        self.assertAlmostEqual(self.gw.eta(c), 2160)     # 15 km at 25 km/h
        self.gw._convoys(12)
        self.assertEqual(len(self.columns()), 1)         # one on its way: no other
        load = c.load
        self.gw._move(self.gw.eta(c) + 60)
        self.assertAlmostEqual(self.red.supply, 0.5 + load, 3)
        self.assertEqual(c.composition, {})
        self.gw._convoys(13)
        self.assertEqual(self.columns(), [])             # gone

    def test_trucks_lost_are_supply_lost(self):
        self.gw._convoys(6)
        c, = self.columns()
        load = c.load
        c.composition = {"Ural-375": 2}                  # 3 of 5 trucks destroyed
        self.gw._move(self.gw.eta(c) + 60)
        self.assertAlmostEqual(self.red.supply, 0.5 + load * 2 / 5, 3)

    def test_near_its_source_its_resupplied_at_once(self):
        self.red.location_id, self.red.pos = "dep", Pos(55 * KM, 0)
        self.gw._recover()
        self.assertGreater(self.red.supply, 0.5)
        self.gw._convoys(6)
        self.assertEqual(self.columns(), [])

    def test_a_column_is_a_target_while_its_on_the_road_long_enough(self):
        self.gw._convoys(6)
        c, = self.columns()
        self.assertEqual([t for t in self.planner.convoy_tasks(Side.BLUE)], [])   # there within the hour
        self.s.theater.links[-1].length_m = 150 * KM                            # a long way
        self.gw = GroundWar(self.s.state, self.s.theater, self.gw.sides, convoys=True)
        self.planner.gw = self.gw
        t, = self.planner.convoy_tasks(Side.BLUE)
        self.assertEqual((t.mission, t.target_id, t.params), ("BAI", c.id, {"moving": True}))


class WaypointHookTests(unittest.TestCase):
    def test_air_bubble_reports_each_waypoint_reached(self):
        from campaign.air import AirSpawner
        from campaign.air_bubble import AirBubble
        s = Sky()
        f = s.flight("f", "vipers", "CAS", [Waypoint(Pos(10 * KM, 0), 5000), Waypoint(Pos(20 * KM, 0), 5000),
                                             Waypoint(Pos(-60 * KM, 0), 0, action="LAND")], pos=Pos(0, 0))

        async def call(op, data):
            return {}
        bubble = AirBubble(s.state, AirSpawner(s.state, call), base_pos=lambda sq: None, takeoff_for=call)
        seen = []
        bubble.on_waypoint = lambda fl, i: seen.append(i)
        bubble.advance(20 * KM / 200)
        self.assertEqual(seen[:2], [0, 1])


class ReproducibleTests(unittest.TestCase):
    def test_same_seed_same_war_whatever_the_hash_seed(self):
        """Iterating a set of strings changes order with PYTHONHASHSEED; the war mustn't."""
        import os
        import subprocess
        import sys
        code = ("from campaign.scenario_file import *; from campaign.war import build\n"
                "sd = load_scenario_def(scenario_path('southern_syria')); b = build_state(sd); w = build(sd, b)\n"
                "for _ in range(5 * 60): w.step(60.0)\n"
                "print(sorted((f.id, f.aircraft, f.state.name, round(f.takeoff_time)) for f in b.state.flights.values()))\n"
                "print(sorted((u.id, sum(u.composition.values())) for u in b.state.ground_units.values()))")
        outs = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                               env={**os.environ, "PYTHONHASHSEED": h}).stdout for h in ("1", "2")}
        self.assertEqual(len(outs), 1)


if __name__ == "__main__":
    unittest.main()
