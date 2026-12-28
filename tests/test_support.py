import math
import unittest
from unittest import mock

from campaign import support
from campaign.model import FlightState, ObjectiveState, Pos, Side, SpawnState, Squadron, Waypoint
from campaign.planner import SLOT_S, Task
from tests import test_air_war
from tests.test_air_war import KM


class SupportTests(unittest.TestCase):
    """Sky (tests/test_air_war.py): blue base at x -60 km, the front at +40 km, red's base at +100 km.
    Blue's receivers are F-16s, F-15Cs and A-10s: boom only."""

    def setUp(self):
        pt = test_air_war.PlannerTests()
        pt.setUp()
        self.s, self.planner = pt.s, pt.planner
        sq = self.s.state.squadrons
        sq["sentries"] = Squadron("sentries", Side.BLUE, "Sentries", "E-3A", "bab", {"AWACS"}, 8, 0, 8, False)
        sq["kc135"] = Squadron("kc135", Side.BLUE, "Stratotankers", "KC-135", "bab", {"TANKER"}, 8, 0, 8, False)
        sq["mprs"] = Squadron("mprs", Side.BLUE, "MPRS", "KC135MPRS", "bab", {"TANKER"}, 8, 0, 8, False)
        self.sup = self.planner.support

    def flights(self, mission):
        return sorted((f for f in self.s.state.flights.values() if f.mission == mission), key=lambda f: f.takeoff_time)

    def test_tracks_behind_the_front_for_what_the_side_has(self):
        tracks = self.sup.tracks(Side.BLUE)
        self.assertEqual(set(tracks), {"AWACS", "TANKER boom"})        # no basket receivers: no MPRS track
        front = self.planner.front_line()
        self.assertLess(tracks["AWACS"].center.x, tracks["TANKER boom"].center.x)   # AWACS further back
        self.assertLess(tracks["TANKER boom"].center.x, front.x - 30 * support.NM)
        t = tracks["AWACS"]
        self.assertAlmostEqual(abs(t.a.y - t.b.y), support.TRACK_LEG_M, delta=1)   # across the way to the enemy
        self.assertEqual(self.sup.tracks(Side.RED), {})                # red has none

    def test_a_track_moves_back_clear_of_the_sams(self):
        from campaign.model import GroundRole
        before = self.sup.tracks(Side.BLUE)["TANKER boom"].center
        self.s.unit("sa10", Side.RED, before.x, {"S-300PS 5P85C ln": 4, "S-300PS 40B6M tr": 1}, GroundRole.SAM)
        self.s.state.ground_units["sa10"].pos = Pos(before.x + 60 * KM, 0)
        after = self.sup.tracks(Side.BLUE)["TANKER boom"]
        from campaign import combat
        ring = combat.SAM_TYPES["SA-10"].range_m + support.SAM_MARGIN_M
        self.assertLess(after.center.x, before.x)
        self.assertGreater(before.x + 60 * KM - after.center.x, ring - 1)

    def test_tracks_are_manned_around_the_clock(self):
        for h in range(24):
            self.planner.advance(h * 3600.0, (h + 1) * 3600.0)
        for mission, key in (("AWACS", "AWACS"), ("TANKER", "TANKER boom")):
            windows = [self.sup.window(f) for f in self.flights(mission)]
            self.assertTrue(windows, mission)
            self.assertTrue(all(f.aircraft == 1 and f.player_preferred is False for f in self.flights(mission)))
            for (a0, a1), (b0, b1) in zip(windows, windows[1:]):
                self.assertLessEqual(b0, a1)                       # the next is there before the last leaves
                self.assertGreater(b1, a1)
            self.assertGreater(windows[-1][1], 24 * 3600.0)
        self.assertEqual(self.flights("AWACS")[0].callsign, "Overlord 1")
        self.assertEqual(self.flights("TANKER")[0].callsign, "Texaco 1")

    def test_the_opening_support_first(self):
        # Item 59: the war's start is planned already: support takes off at once, nothing earlier
        # than now, and no package is on target before all of it is on station (H-hour).
        self.planner.advance(0.0, 60.0)
        aw, tk = self.flights("AWACS")[0], self.flights("TANKER")[0]
        self.assertEqual((aw.takeoff_time, tk.takeoff_time), (60.0, 60.0))
        h = self.planner.h_hour[Side.BLUE]
        self.assertEqual(h, max(self.sup.window(aw)[0], self.sup.window(tk)[0]))
        pkgs = [p for p in self.s.state.packages.values() if p.side is Side.BLUE and p.flight_ids
                and self.s.state.flights[p.flight_ids[0]].mission not in ("AWACS", "TANKER", "CAP")]
        self.assertTrue(pkgs)
        self.assertTrue(all(p.tot >= h for p in pkgs))
        self.assertTrue(all(f.takeoff_time >= 60.0 for f in self.s.state.flights.values()))
        self.assertNotIn(Side.RED, self.planner.h_hour)               # no support: no H-hour

    def test_after_the_opening_the_lead_as_before(self):
        self.planner.planned_until = {Side.BLUE: 60.0 + 900, Side.RED: 60.0 + 900}   # not the start
        self.planner.advance(0.0, 60.0)
        self.assertEqual(self.planner.h_hour, {})
        self.assertTrue(all(f.takeoff_time >= 60.0 + 900 for f in self.flights("AWACS")))

    def test_status_lists_whats_on_station(self):
        self.planner.advance(0, 60)
        self.assertIn("Support on station, blue: none", self.planner.status_lines())   # still on the way
        aw = self.flights("AWACS")[0]
        aw.state = FlightState.ON_STATION
        self.planner.state.clock = self.sup.window(aw)[0] + 60
        line = next(l for l in self.planner.status_lines() if l.startswith("Support on station, blue"))
        self.assertIn("Overlord 1 AWACS 251.000 FL300, until T+", line)
        self.assertTrue(line.endswith("escort none"), line)

    def test_one_shot_down_leaves_a_gap_until_the_next_plan(self):
        self.planner.advance(0, 60)
        first = self.flights("AWACS")[0]
        first.state, first.aircraft = FlightState.LOST, 0
        self.planner.plan_slot(Side.BLUE, 4 * 3600.0, 5 * 3600.0)
        new = [f for f in self.flights("AWACS") if f is not first and f.takeoff_time >= 4 * 3600.0]
        self.assertEqual(new[0].takeoff_time, 4 * 3600.0)          # straight away, in this slot

    def test_a_tanker_on_the_way_gives_range(self):
        # F-15Es 1,200 km back are out of reach (test_a_closer_one_goes_when_the_best_cant)...
        from campaign.model import Feature, ObjectiveType
        from tests.test_air_war import obj
        far = obj("far", -1200 * KM, ObjectiveType.AIRBASE, feats=[Feature("rwy_0", "1", 1.0)])
        self.s.theater.objectives["far"] = self.planner.objs["far"] = far
        self.s.state.objectives["far"] = ObjectiveState("far", Side.BLUE)
        self.s.state.squadrons["strike_eagles"] = Squadron("strike_eagles", Side.BLUE, "Strike Eagles", "F-15ESE",
                                                           "far", {"STRIKE"}, 8, 0, 8, False)
        # ...but with a boom tanker on station on their way out, they make it.
        self.sup.plan(Side.BLUE, 0.0, 3600.0, self.planner.reserved())
        tanker = self.flights("TANKER")[0]
        takeoff = self.sup.window(tanker)[0]
        task = Task(5.0, "STRIKE", Pos(150 * KM, 0), "x", n=2)
        self.assertGreater(self.planner._package(Side.BLUE, task, takeoff, self.planner.reserved(), 20.0), 0)
        pkg = next(p for p in self.s.state.packages.values() if p.target_id == "x")
        f = self.s.state.flights[pkg.flight_ids[0]]
        self.assertEqual((f.squadron_id, f.tanker), ("strike_eagles", tanker.id))

    def test_no_tanker_for_a_receiver_of_the_other_kind(self):
        self.sup.plan(Side.BLUE, 0.0, 3600.0, self.planner.reserved())
        t = self.sup.window(self.flights("TANKER")[0])[0]
        hornets = Squadron("h", Side.BLUE, "H", "FA-18C_hornet", "bab", {"CAP"}, 4, 0, 4, False)
        path = [Pos(-60 * KM, 0), Pos(150 * KM, 0)]
        self.assertIsNone(self.sup.tanker_for(hornets, path, t))
        self.assertIsNotNone(self.sup.tanker_for(self.s.state.squadrons["vipers"], path, t))

    def test_awacs_only_while_one_is_up(self):
        air = self.s.air
        over_red = Pos(160 * KM, 0)                 # past red's base: red's ground, far from blue's
        self.assertFalse(air.awacs(Side.BLUE, over_red))
        self.assertTrue(air.awacs(Side.RED, Pos(100 * KM, 0)))       # GCI over its own ground
        aw = self.s.flight("aw", "sentries", "AWACS", [Waypoint(Pos(-60 * KM, 0), 9000)], n=1)
        self.assertTrue(air.awacs(Side.BLUE, over_red))             # 220 km: within the E-3's 200 nm
        self.assertFalse(air.awacs(Side.BLUE, Pos(400 * KM, 0)))
        aw.state = FlightState.LANDED
        self.assertFalse(air.awacs(Side.BLUE, over_red))

    def test_red_goes_after_an_unguarded_awacs_over_blue_ground(self):
        self.s.flight("aw", "sentries", "AWACS", [Waypoint(Pos(-20 * KM, 0), 9000)], n=1)
        self.s.air._scramble(Side.RED, 0.0)
        self.assertTrue([f for f in self.s.state.flights.values() if f.mission == "INTERCEPT"])

    def test_not_when_its_guarded(self):
        self.s.flight("aw", "sentries", "AWACS", [Waypoint(Pos(-20 * KM, 0), 9000)], n=1)
        self.s.flight("cap", "eagles", "CAP", [Waypoint(Pos(30 * KM, 0), 8000, action="ORBIT")], pos=Pos(30 * KM, 0))
        self.s.air._scramble(Side.RED, 0.0)
        self.assertFalse([f for f in self.s.state.flights.values() if f.mission == "INTERCEPT"])

    def test_its_escort_takes_the_fight(self):
        aw = self.s.flight("aw", "sentries", "AWACS", [Waypoint(Pos(-20 * KM, 0), 9000)], n=1)
        self.s.flight("esc", "eagles", "ESCORT", [Waypoint(Pos(-20 * KM, 0), 8400)], pos=Pos(-20 * KM, 0))
        self.s.flight("int", "fulcrums", "INTERCEPT", [Waypoint(Pos(-20 * KM, 0), 7000)], pos=Pos(-15 * KM, 0))
        self.s.air._engagements(0.0)
        self.assertNotIn(aw.id, self.s.air.cooldown)                # the escort was jumped, not the AWACS

    def test_no_intercept_sent_at_an_escorted_awacs(self):
        self.s.flight("aw", "sentries", "AWACS", [Waypoint(Pos(-20 * KM, 0), 9000)], n=1)
        self.s.flight("esc", "eagles", "ESCORT", [Waypoint(Pos(-20 * KM, 0), 8400)], pos=Pos(-20 * KM, 0))
        self.s.air._scramble(Side.RED, 0.0)
        self.assertFalse([f for f in self.s.state.flights.values() if f.mission == "INTERCEPT"])

    def test_its_cap_guards_it(self):
        aw = self.s.flight("aw", "sentries", "AWACS", [Waypoint(Pos(-20 * KM, 0), 9000)], n=1)
        self.s.flight("int", "fulcrums", "INTERCEPT", [Waypoint(Pos(-20 * KM, 0), 7000)], pos=Pos(-5 * KM, 0))
        self.s.air._engagements(0.0)
        self.assertIn(aw.id, self.s.air.cooldown)                   # alone: jumped
        del self.s.air.cooldown[aw.id], self.s.air.cooldown["int"]
        aw.aircraft = 1
        # A CAP 50 km off (twice the usual escort distance): red (fighting by attrition) leaves it.
        self.s.flight("cap", "eagles", "CAP", [Waypoint(Pos(30 * KM, 0), 8000)], pos=Pos(30 * KM, 0))
        self.s.air._engagements(0.0)
        self.assertNotIn(aw.id, self.s.air.cooldown)

    def test_a_cap_covers_the_tracks_every_other_hour(self):
        self.planner.carry[Side.BLUE]["air"] = 4.0     # so small a side saves up for one
        self.planner.plan_slot(Side.BLUE, 0.0, SLOT_S)
        cover = [p for p in self.s.state.packages.values() if p.target_id == "support_cover"]
        self.assertEqual(len(cover), 1)
        f = self.s.state.flights[cover[0].flight_ids[0]]
        orbit = next(w for w in f.waypoints if w.action == "ORBIT")
        self.assertEqual(orbit.params["duration_s"], support.COVER_S)
        self.assertEqual(self.sup.cover_tasks(Side.BLUE, SLOT_S), [])          # still there next hour
        self.assertTrue(self.sup.cover_tasks(Side.BLUE, 2 * SLOT_S))            # the hour after, another

    def awacs(self):
        return next(f for f in self.flights("AWACS"))

    def test_the_awacs_is_escorted_in_turns(self):
        from campaign import planner as planner_mod
        # Nothing flies here, so every jet planned stays reserved: a big squadron for seven hours of it.
        self.s.state.squadrons["many"] = Squadron("many", Side.BLUE, "Many", "F-15C", "bab", {"CAP"}, 60, 0, 60, False)
        with mock.patch.dict(planner_mod.SORTIES_PER_DAY, {"offensive": 20.0}):
            for h in range(7):
                self.planner.plan_slot(Side.BLUE, h * SLOT_S, (h + 1) * SLOT_S)
        aw = self.awacs()
        t0, t1 = self.sup.window(aw)
        escorts = sorted(self.sup.escorts(aw), key=lambda e: self.sup.escort_window(e)[0])
        self.assertGreaterEqual(len(escorts), 3)
        wins = [self.sup.escort_window(e) for e in escorts]
        self.assertLessEqual(wins[0][0], t0 + 1800)                        # there about when it is
        for (a0, a1), (b0, b1) in zip(wins, wins[1:]):
            self.assertLessEqual(b0, a1)                                   # relieved before it leaves
        self.assertGreaterEqual(wins[-1][1], min(t1, 6 * SLOT_S))
        e = escorts[0]
        orbit, mine = next(w for w in e.waypoints if w.action == "ORBIT"), support.orbit_of(aw)[1]
        self.assertEqual((e.mission, e.aircraft, orbit.params["escort_of"]), ("ESCORT", 2, aw.id))
        self.assertEqual((orbit.pos, orbit.params["race_to"]), (mine.pos, mine.params["race_to"]))
        self.assertAlmostEqual(orbit.alt_m, mine.alt_m - support.ESCORT_BELOW_M)

    def test_the_escort_is_skipped_when_the_jets_are_needed_first(self):
        from campaign import planner as planner_mod
        with mock.patch.dict(planner_mod.SORTIES_PER_DAY, {"offensive": 1.0}), \
                self.assertLogs("campaign.planner", "INFO") as logs:
            self.planner.plan_slot(Side.BLUE, 0.0, SLOT_S)
        self.assertEqual(self.sup.escorts(self.awacs()), [])
        self.assertTrue(any("Overlord 1's escort skipped" in m for m in logs.output))

    def test_no_escort_where_no_enemy_fighter_reaches(self):
        del self.s.state.squadrons["fulcrums"]
        self.planner.plan_slot(Side.BLUE, 0.0, SLOT_S)
        self.assertEqual(self.sup.escort_tasks(Side.BLUE, 0.0, SLOT_S), [])

    def test_the_cover_cap_is_for_the_tankers(self):
        for q in ("kc135", "mprs"):
            del self.s.state.squadrons[q]
        self.planner.plan_slot(Side.BLUE, 0.0, SLOT_S)
        self.assertTrue(self.flights("AWACS"))
        self.assertEqual(self.sup.cover_tasks(Side.BLUE, 2 * SLOT_S), [])   # the AWACS has its escort

    def test_support_squadrons_dont_count_as_enemy_air(self):
        for q in ("fulcrums",):
            del self.s.state.squadrons[q]
        self.s.state.squadrons["a50"] = Squadron("a50", Side.RED, "A-50", "A-50", "rab", {"AWACS"}, 2, 0, 2, False)
        self.assertFalse(self.planner.enemy_air(Side.BLUE))


if __name__ == "__main__":
    unittest.main()


class SpawnTests(unittest.TestCase):
    def flight(self, mission, callsign, key, **params):
        from campaign.model import Flight, StartMode
        orbit = Waypoint(Pos(0, 0), 7600, action="ORBIT",
                         params={"duration_s": 3600, "support": key, "race_to": {"x": 0, "y": 55_000}, **params})
        return Flight("blue_tanker_1", "p", "kc", callsign, mission, 1, "", [orbit], 0.0, start=StartMode.AIR)

    def test_a_tanker_in_dcs(self):
        from campaign.flight_spawn import build_flight_spawn
        f = self.flight("TANKER", "Arco 2", "TANKER boom", freq_mhz=252.0, tacan=[41, "Y"])
        spec = build_flight_spawn(f, "KC-135", Side.BLUE, number=5)
        g = spec.data["group"]
        self.assertEqual((g["task"], g["frequency"], g["modulation"]), ("Refueling", 252.0, 0))
        first = [t["id"] if t["id"] != "WrappedAction" else t["params"]["action"]["id"]
                 for t in g["route"]["points"][0]["task"]["params"]["tasks"]]
        self.assertEqual(first[:3], ["Option", "Option", "Tanker"])
        self.assertIn("SetFrequency", first)
        orbit = next(t for t in g["route"]["points"][0]["task"]["params"]["tasks"] if t["id"] == "ControlledTask")
        self.assertEqual(orbit["params"]["task"]["params"]["pattern"], "Race-Track")
        self.assertEqual(orbit["params"]["task"]["params"]["point2"], {"x": 0, "y": 55_000})
        self.assertEqual(g["units"][0]["callsign"], {1: 2, 2: 2, 3: 1, "name": "Arco21"})
        beacon = spec.after[0]
        self.assertEqual((beacon["unit"], beacon["command"]["id"]), (spec.unit_names[0], "ActivateBeacon"))
        p = beacon["command"]["params"]
        self.assertEqual((p["channel"], p["modeChannel"], p["system"], p["frequency"], p["callsign"]),
                         (41, "Y", 5, 1_128_000_000, "ARC"))

    def test_an_awacs_in_dcs(self):
        from campaign.flight_spawn import build_flight_spawn
        f = self.flight("AWACS", "Overlord 1", "AWACS")      # planned before the comms plan: the track's
        spec = build_flight_spawn(f, "E-3A", Side.BLUE, number=7)
        g = spec.data["group"]
        tasks = g["route"]["points"][0]["task"]["params"]["tasks"]
        ids = [t["id"] if t["id"] != "WrappedAction" else t["params"]["action"]["id"] for t in tasks]
        self.assertTrue({"AWACS", "EPLRS", "SetFrequency"} <= set(ids))
        self.assertEqual((g["task"], g["frequency"]), ("AWACS", 251.0))
        roe = tasks[0]["params"]["action"]["params"]
        self.assertEqual(roe, {"name": 0, "value": 4})                     # weapons hold
        self.assertEqual(g["units"][0]["callsign"]["name"], "Overlord11")
        self.assertEqual(spec.after, [])

    def test_an_awacs_escort_in_dcs(self):
        from campaign.flight_spawn import build_flight_spawn
        from campaign.model import Flight, StartMode
        orbit = Waypoint(Pos(0, 0), 8500, action="ORBIT",
                         params={"duration_s": 7200, "escort_of": "blue_awacs_3", "race_to": {"x": 0, "y": 55_000}})
        f = Flight("blue_escort_9", "p", "eagles", "Colt 3", "ESCORT", 2, "", [orbit], 0.0, start=StartMode.AIR)
        g = build_flight_spawn(f, "F-15C", Side.BLUE, number=3).data["group"]
        self.assertEqual(g["task"], "Escort")
        self.assertEqual(len(g["route"]["points"]), 1)                 # the station isn't a waypoint
        tasks = g["route"]["points"][0]["task"]["params"]["tasks"]
        ids = [t["id"] if t["id"] != "WrappedAction" else t["params"]["action"]["id"] for t in tasks]
        self.assertNotIn("EngageTargets", ids)                         # Run 70: not after any red it sees
        roe = next(t["params"]["action"]["params"] for t in tasks if t["id"] == "WrappedAction"
                   and t["params"]["action"]["params"].get("name") == 0)
        self.assertEqual(roe["value"], 2)                              # open fire: what its task names
        task = next(t["params"] for t in tasks if t["id"] == "ControlledTask")
        self.assertEqual(task["task"]["id"], "Escort")
        self.assertEqual(task["task"]["params"]["groupName"], "fl:blue_awacs_3")    # the bridge makes it an id
        self.assertEqual(task["fallback"]["params"]["pattern"], "Race-Track")       # if the AWACS isn't in DCS
        self.assertEqual(task["stopCondition"], {"duration": 7200})

    def test_tacan_frequencies(self):
        from campaign.catalog import tacan_hz
        self.assertEqual(tacan_hz(1, "X"), 962_000_000)
        self.assertEqual(tacan_hz(64, "X"), 1151_000_000)
        self.assertEqual(tacan_hz(63, "Y"), 1150_000_000)
        self.assertEqual(tacan_hz(126, "Y"), 1087_000_000)


class BubbleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from campaign.air import AirConfig, AirSpawner
        from campaign.air_bubble import AirBubble
        from campaign.bubble import BubbleConfig
        from campaign.model import CampaignState
        from tests.test_air import TAKEOFF, FakeDCS
        self.dcs = FakeDCS()
        self.state = CampaignState(theater_map="Syria", clock=0, sides={})
        for sid, t, role in (("aw", "E-3A", "AWACS"), ("kc", "KC-135", "TANKER")):
            self.state.squadrons[sid] = Squadron(sid, Side.BLUE, sid, t, "b", {role}, 4, 0, 4, False)
        self.air = AirSpawner(self.state, self.dcs.call, AirConfig(), clock=lambda: self.state.clock)

        async def takeoff_for(f):
            return TAKEOFF

        cfg = BubbleConfig(air_spawn=30 * support.NM, air_despawn=40 * support.NM, air_min_dwell=0, lookahead_s=0)
        self.bubble = AirBubble(self.state, self.air, cfg, base_pos=lambda sq: Pos(0, 0), takeoff_for=takeoff_for)

    def support_flight(self, fid, sq, mission, key, orbit_at):
        from campaign.model import Flight, StartMode
        f = Flight(fid, "p", sq, "Texaco 1" if mission == "TANKER" else "Overlord 1", mission, 1, "",
                   [Waypoint(orbit_at, 7600, action="ORBIT", params={"duration_s": 4 * 3600, "support": key}),
                    Waypoint(Pos(0, 0), 0, action="LAND", params={"airdrome_id": 1})], 0.0, start=StartMode.AIR)
        self.state.flights[fid] = f
        return f

    def players(self, *pos, t=None):
        self.bubble.on_telemetry(t, {"players": [{"pos": {"x": x, "y": y}} for x, y in pos], "groups": []})

    async def test_an_awacs_escort_is_in_dcs_with_its_awacs(self):
        from campaign.model import Flight, StartMode
        self.state.squadrons["ea"] = Squadron("ea", Side.BLUE, "ea", "F-15C", "b", {"CAP"}, 4, 0, 4, False)
        aw = self.support_flight("aw1", "aw", "AWACS", "AWACS", Pos(0, 0))
        esc = Flight("esc1", "p", "ea", "Uzi 4", "ESCORT", 2, "",
                     [Waypoint(Pos(0, 0), 7000, action="ORBIT", params={"duration_s": 7200, "escort_of": "aw1"}),
                      Waypoint(Pos(0, 0), 0, action="LAND", params={"airdrome_id": 1})], 0.0, start=StartMode.AIR)
        self.state.flights["esc1"] = esc
        self.players(t=0)
        await self.bubble.tick()                                  # nobody in: they take off without DCS
        self.players((300 * support.NM, 0), t=10)                 # far beyond air_spawn
        plan = await self.bubble.tick()
        self.assertEqual(sorted(plan.spawn), ["aw1", "esc1"])
        self.assertEqual(self.bubble.support_distance(esc), 0.0)
        aw.state = FlightState.LOST                               # its AWACS gone: an ordinary flight
        self.assertIsNone(self.bubble.support_distance(esc))

    async def test_an_airborne_escort_spawns_beside_its_awacs(self):
        from campaign.model import Flight, StartMode
        self.state.squadrons["ea"] = Squadron("ea", Side.BLUE, "ea", "F-15C", "b", {"CAP"}, 4, 0, 4, False)
        aw = self.support_flight("aw1", "aw", "AWACS", "AWACS", Pos(0, 0))
        esc = Flight("esc1", "p", "ea", "Uzi 4", "ESCORT", 2, "",
                     [Waypoint(Pos(0, 0), 7000, action="ORBIT", params={"duration_s": 7200, "escort_of": "aw1"}),
                      Waypoint(Pos(0, 0), 0, action="LAND", params={"airdrome_id": 1})], 0.0, start=StartMode.AIR)
        self.state.flights["esc1"] = esc
        self.players(t=0)
        await self.bubble.tick()
        aw.pos, aw.hdg, aw.alt_m, aw.speed_ms = Pos(50_000, 20_000), 90.0, 9144.0, 230.0   # heading east
        esc.pos = Pos(0, 0)                                       # the abstract war had it on the track
        self.players((300 * support.NM, 0), t=10)
        await self.bubble.tick()
        spawns = [d for op, d in self.dcs.calls if op == "spawn_group"]
        self.assertEqual([d["group"]["name"] for d in spawns], ["fl:aw1", "fl:esc1"])   # the AWACS first
        a, u = spawns[0]["group"]["units"][0], spawns[1]["group"]["units"][0]
        h = a["heading"]
        dx, dy = u["x"] - a["x"], u["y"] - a["y"]
        along, right = dx * math.cos(h) + dy * math.sin(h), -dx * math.sin(h) + dy * math.cos(h)
        self.assertAlmostEqual(along, -1500, delta=1)              # behind it...
        self.assertAlmostEqual(right, 1500, delta=1)               # ...to its right...
        self.assertAlmostEqual(u["alt"], a["alt"] - 600, delta=1)  # ...below
        self.assertAlmostEqual(u["heading"], h, delta=0.01)

    def due(self, fid, sq, mission):
        from campaign.model import Flight, StartMode
        f = Flight(fid, "p", sq, "Overlord 1", mission, 1, "",
                   [Waypoint(Pos(0, 0), 7600, action="ORBIT", params={"duration_s": 3600, "support": mission}),
                    Waypoint(Pos(0, 0), 0, action="LAND", params={"airdrome_id": 1})], 0.0,
                   start=StartMode.RAMP_HOT)
        self.state.flights[fid] = f
        return f

    async def test_support_departs_from_its_base_in_dcs(self):
        # Item 53: due off, an AWACS starts on its ramp in DCS with any player in, a tanker with one
        # within 100 nm of its base; an ordinary flight only within air_spawn.
        self.due("aw1", "aw", "AWACS")
        self.due("kc1", "kc", "TANKER")
        self.players((300 * support.NM, 0))
        plan = self.bubble.plan()
        self.assertEqual(plan.launch_dcs, ["aw1"])
        self.assertEqual(plan.launch_virtual, ["kc1"])
        self.players((90 * support.NM, 0))
        self.assertEqual(sorted(self.bubble.plan().launch_dcs), ["aw1", "kc1"])
        self.players()
        self.assertEqual(sorted(self.bubble.plan().launch_virtual), ["aw1", "kc1"])   # nobody in

    async def test_no_parking_it_fits_takes_off_without_dcs(self):
        f = self.due("aw1", "aw", "AWACS")

        async def no_parking(f):
            raise ValueError("only 0 free parking spots at b that E-3A fits")
        self.bubble.takeoff_for = no_parking
        self.players((0, 0))
        plan = await self.bubble.tick()
        self.assertEqual(plan.launch_dcs, ["aw1"])
        self.assertNotEqual(f.state, FlightState.PLANNED)
        self.assertEqual(f.spawn, SpawnState.AGGREGATED)

    async def test_awacs_whenever_players_are_in_tankers_when_near(self):
        aw = self.support_flight("aw1", "aw", "AWACS", "AWACS", Pos(0, 0))
        kc = self.support_flight("kc1", "kc", "TANKER", "TANKER boom", Pos(0, 0))
        self.players(t=0)
        await self.bubble.tick()                                  # nobody in: both take off without DCS
        self.assertEqual((aw.spawn, kc.spawn), (SpawnState.AGGREGATED, SpawnState.AGGREGATED))
        self.players((300 * support.NM, 0), t=10)                 # a player 300 nm away
        plan = await self.bubble.tick()
        self.assertEqual(plan.spawn, ["aw1"])                     # the AWACS comes in, the tanker doesn't
        self.players((90 * support.NM, 0), t=20)                  # 90 nm: past air_spawn, within 100 nm
        plan = await self.bubble.tick()
        self.assertEqual(plan.spawn, ["kc1"])
        self.assertEqual(self.dcs.calls[-1][0], "set_command")    # its TACAN
        self.air.on_telemetry(self.dcs.telemetry())
        for f in (aw, kc):
            self.air.live[f.id].took_off = True
        self.players((130 * support.NM, 0), t=30)
        plan = await self.bubble.tick()
        self.assertEqual(plan.aggregate, ["kc1"])                 # the tanker goes; the AWACS stays


class SpeedTests(unittest.TestCase):
    def test_support_orbits_at_their_own_speed(self):
        from campaign.catalog import KT, ORBIT_KT
        from campaign.flight_spawn import build_flight_spawn
        from campaign.model import Flight, StartMode
        for t, mission in (("E-3A", "AWACS"), ("KC135MPRS", "TANKER")):
            orbit = Waypoint(Pos(0, 0), 9000, action="ORBIT", params={"duration_s": 3600, "support": mission})
            f = Flight("f", "p", "s", "Overlord 1", mission, 1, "", [orbit], 0.0, start=StartMode.AIR)
            g = build_flight_spawn(f, t, Side.BLUE, number=1).data["group"]
            task = next(x for x in g["route"]["points"][0]["task"]["params"]["tasks"] if x["id"] == "ControlledTask")
            self.assertAlmostEqual(task["params"]["task"]["params"]["speed"], ORBIT_KT[t] * KT)


class RespawnTests(unittest.TestCase):
    def test_a_flight_already_on_its_orbit_starts_at_its_orbit_speed(self):
        from campaign.catalog import KT, ORBIT_KT
        from campaign.flight_spawn import ORBIT_SPEED, build_flight_spawn
        from campaign.model import Flight, StartMode
        for t, mission, expect in (("E-3A", "AWACS", ORBIT_KT["E-3A"] * KT), ("F-16C_50", "CAP", None)):
            orbit = Waypoint(Pos(0, 0), 9000, action="ORBIT", params={"duration_s": 3600, "support": mission}
                             if mission == "AWACS" else {"duration_s": 3600})
            f = Flight("f", "p", "s", "Overlord 1", mission, 1, "", [orbit], 0.0, start=StartMode.AIR)
            f.pos, f.alt_m, f.hdg, f.speed_ms, f.hold_until = Pos(0, 0), 9000, 90.0, 185.0, 5000.0   # its transit speed
            g = build_flight_spawn(f, t, Side.BLUE, number=1, speed_ms=240.0).data["group"]
            self.assertAlmostEqual(g["units"][0]["speed"], expect or 240.0 * ORBIT_SPEED)
            self.assertAlmostEqual(g["route"]["points"][0]["speed"], expect or 240.0 * ORBIT_SPEED)
