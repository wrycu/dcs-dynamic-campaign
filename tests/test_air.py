import math
import unittest

from campaign.air import AirConfig, AirSpawner
from campaign.air_bubble import fly
from campaign.flight_spawn import BLUE_NUMBERS, Takeoff, assign_number, build_flight_spawn, callsign_of
from campaign.model import (CampaignState, Flight, FlightState, Pos, Side, SpawnState, Squadron, StartMode,
                            Waypoint)
from campaign.payloads import UnknownPayload, dcs_payload
from campaign.protocol import Hello


def flight(fid="f1", start=StartMode.AIR, n=2, mission="CAP", loadout="R-73*4,R-27R*2,Fuel-1500", wps=None):
    wps = wps or [Waypoint(Pos(0, 0), 6_000), Waypoint(Pos(40_000, 0), 6_000, action="ORBIT",
                                                         params={"duration_s": 600}),
                  Waypoint(Pos(100_000, 0), 6_000, action="EXIT")]
    return Flight(id=fid, package_id="p", squadron_id="sq", callsign="Ivan 1", mission=mission, aircraft=n,
                  loadout=loadout, waypoints=wps, takeoff_time=0, start=start)


TAKEOFF = Takeoff(airdrome_id=18, pos=Pos(0, 0), elev_m=700,
                  parking=[(11, Pos(10, 10)), (12, Pos(20, 10)), (13, Pos(30, 10))])


class BuildTests(unittest.TestCase):
    def test_air_start(self):
        spec = build_flight_spawn(flight(), "MiG-29A", Side.RED)
        g = spec.data["group"]
        self.assertEqual(spec.data["category"], "airplane")
        self.assertEqual(g["name"], "fl:f1")
        self.assertEqual(spec.unit_names, ["fl:f1#1", "fl:f1#2"])
        self.assertEqual(g["task"], "CAP")
        u1, u2 = g["units"]
        self.assertEqual((u1["x"], u1["y"], u1["alt"]), (0, 0, 6_000))
        self.assertAlmostEqual(u1["heading"], 0.0)  # toward the orbit point, due north
        self.assertLess(u2["x"], u1["x"])           # wingman behind
        self.assertEqual(u1["payload"]["pylons"]["4"]["CLSID"], "{2BEC576B-CDF5-4B7F-961F-B0FA4312B841}")
        p1, p2, p3 = g["route"]["points"]
        ids = [t["id"] for t in p1["task"]["params"]["tasks"]]
        self.assertEqual(ids, ["WrappedAction", "WrappedAction", "EngageTargets"])
        orbit = p2["task"]["params"]["tasks"][0]
        self.assertEqual(orbit["id"], "ControlledTask")
        self.assertEqual(orbit["params"]["stopCondition"]["duration"], 600)
        self.assertNotIn("task", p3)

    def test_resume_in_the_air(self):
        f = flight()
        f.pos, f.alt_m, f.hdg, f.speed_ms, f.fuel, f.next_wp = Pos(20_000, 5_000), 5_500, 90.0, 200.0, 0.4, 1
        g = build_flight_spawn(f, "MiG-29A", Side.RED).data["group"]
        u1 = g["units"][0]
        self.assertEqual((u1["x"], u1["y"], u1["alt"], u1["speed"]), (20_000, 5_000, 5_500, 200.0))
        self.assertAlmostEqual(u1["heading"], math.pi / 2)
        self.assertEqual(u1["payload"]["fuel_fraction"], 0.4)
        pts = g["route"]["points"]
        self.assertEqual(len(pts), 3)  # where it is, then the orbit and the exit
        self.assertEqual((pts[0]["x"], pts[1]["x"]), (20_000, 40_000))

    def bombing(self, wps, **more):
        f = flight(mission="STRIKE", loadout="", wps=wps)
        for k, v in more.items():
            setattr(f, k, v)
        pts = build_flight_spawn(f, "FA-18C_hornet", Side.BLUE).data["group"]["route"]["points"]
        return pts, [i for i, p in enumerate(pts) for t in (p.get("task") or {}).get("params", {}).get("tasks", [])
                     if t["id"] == "Bombing"]

    def test_bombers_have_their_task_before_the_target(self):
        """DCS starts a point's tasks once it's there: over the target, they don't drop (Run 84)."""
        target = Waypoint(Pos(90_000, 0), 6_000, action="BOMB")
        pts, at = self.bombing([Waypoint(Pos(0, 0), 6_000), Waypoint(Pos(60_000, 0), 6_000), target,
                                Waypoint(Pos(90_000, 20_000), 6_000)])
        self.assertEqual((len(pts), at), (4, [1]))
        b = pts[1]["task"]["params"]["tasks"][0]
        self.assertEqual((b["number"], b["params"]["x"], b["params"]["y"]), (1, 90_000, 0))
        # Put back in DCS on its run in: not on the first point either, which DCS ignores.
        for x, want in ((70_000, 75_500), (86_000, 88_000)):
            pts, at = self.bombing([target], pos=Pos(x, 0), alt_m=6_000)
            self.assertEqual((at, [p["x"] for p in pts]), ([1], [x, want, 90_000]))

    def test_unguided_bombers_run_in_at_the_height_they_drop_from(self):
        """A Su-17 low above the ground; a Su-24 at 15,000 ft, two bombs (Run 84)."""
        wps = [Waypoint(Pos(x, 0), 6_700, action=a) for x, a in ((30_000, None), (60_000, None), (90_000, "BOMB"), (120_000, None))]
        for type_, run_in, expend in (("Su-17M4", (1_450, "RADIO"), "All"), ("Su-24M", (4_572, "BARO"), "Two"),
                                      ("F-15ESE", (6_700, "BARO"), "All")):
            f = flight(start=StartMode.AIR, mission="STRIKE", loadout="", wps=wps)
            f.pos, f.alt_m = Pos(0, 0), 6_700
            pts = build_flight_spawn(f, type_, Side.RED).data["group"]["route"]["points"]
            self.assertEqual([(p["alt"], p["alt_type"]) for p in pts][-4:], [(6_700, "BARO"), run_in, run_in, (6_700, "BARO")])
            self.assertEqual([t["params"]["expend"] for p in pts for t in p.get("task", {}).get("params", {}).get("tasks", [])
                              if t["id"] == "Bombing"], [expend])

    def test_ramp_start_and_land(self):
        wps = [Waypoint(Pos(30_000, 0), 4_500, action="CAS"), Waypoint(Pos(0, 0), 700, action="LAND",
                                                                       params={"airdrome_id": 18})]
        f = flight(start=StartMode.RAMP_COLD, mission="CAS", loadout="", wps=wps)
        g = build_flight_spawn(f, "FA-18C_hornet", Side.BLUE, takeoff=TAKEOFF, uncontrolled=True).data["group"]
        self.assertTrue(g["uncontrolled"])
        first, cas, land = g["route"]["points"]
        self.assertEqual((first["type"], first["action"], first["airdromeId"]),
                         ("TakeOffParking", "From Parking Area", 18))
        self.assertEqual([u["parking"] for u in g["units"]], [11, 12])
        self.assertEqual((g["units"][1]["x"], g["units"][1]["y"]), (20, 10))
        self.assertEqual(cas["task"]["params"]["tasks"][0]["id"], "EngageTargetsInZone")
        self.assertEqual((land["type"], land["airdromeId"]), ("Land", 18))
        self.assertEqual(g["units"][0]["payload"]["pylons"], {})

    def test_dead_attacks_the_sites_units(self):
        # Item 51: a DEAD flight bombs the site's units (3 km), not SEAD's air defence in 30 km.
        wps = [Waypoint(Pos(30_000, 0), 6_000, action="DEAD", params={"site": "sa6", "radius_m": 3_000})]
        g = build_flight_spawn(flight(mission="DEAD", loadout="", wps=wps), "F-16C_50", Side.BLUE).data["group"]
        self.assertEqual(g["task"], "Ground Attack")
        (t,) = [t for pt in g["route"]["points"] for t in pt.get("task", {}).get("params", {}).get("tasks", [])
                if t["id"] == "EngageTargetsInZone"]
        self.assertEqual((t["id"], t["params"]["zoneRadius"], t["params"]["targetTypes"]),
                         ("EngageTargetsInZone", 3_000, ["Air Defence"]))

    def test_sead_and_dead_have_their_task_well_before_the_site(self):
        """At the site they fired nothing: it fired first (tools/sam_test.py). Never on the first point."""
        def engage(mission, loadout, xs, **more):
            action = mission
            wps = [Waypoint(Pos(x, 0), 6_000) for x in xs[:-1]] + [
                Waypoint(Pos(xs[-1], 0), 6_000, action=action, params={"radius_m": 15_000 if mission == "SEAD" else 3_000}),
                Waypoint(Pos(xs[-1], 20_000), 6_000)]
            f = flight(mission=mission, loadout=loadout, wps=wps)
            f.pos, f.alt_m = Pos(0, 0), 6_000
            g = build_flight_spawn(f, "F-16C_50", Side.BLUE, **more).data["group"]["route"]["points"]
            self.assertIn(15, [t["params"]["action"]["params"].get("name") for t in g[0]["task"]["params"]["tasks"]
                               if t["id"] == "WrappedAction"])   # no dumping the load when fired at
            return len(g), [round(p["x"]) for p in g for t in (p.get("task") or {}).get("params", {}).get("tasks", [])
                            if t["id"] == "EngageTargetsInZone"]
        gbu, jsow = "AIM-120C*2, AIM-9X*2, GBU-12*4, FUEL*2, ECM, TGP", "AIM-120C*2, AIM-9X*2, AGM-154A*2, FUEL*2, ECM, TGP"
        route = (20_000, 100_000, 170_000, 200_000)
        self.assertEqual(engage("SEAD", "", route), (7, [125_920]))
        self.assertEqual(engage("DEAD", jsow, route), (7, [125_920]))
        self.assertEqual(engage("DEAD", gbu, (20_000, 200_000)), (5, [170_000]))
        self.assertEqual(engage("SEAD", "", (50_000,)), (4, [5_500]))   # back in DCS nearer than that
        # A DEAD flight's site is its target by name, looked up once it's there; its area is still searched after.
        f = flight(mission="DEAD", loadout=gbu, wps=[Waypoint(Pos(100_000, 0), 6_000),
                                                     Waypoint(Pos(200_000, 0), 6_000, action="DEAD", params={"site": "red_sa6_1"})])
        f.pos, f.alt_m = Pos(0, 0), 6_000
        g = build_flight_spawn(f, "F-16C_50", Side.BLUE).data["group"]
        script, zone = g["route"]["points"][2]["task"]["params"]["tasks"]
        self.assertEqual(script["params"]["action"], {"id": "Script", "params": {
            "command": f'CampaignBridge.attack_group("{g["name"]}", "gu:red_sa6_1")'}})
        self.assertEqual((script["number"], zone["number"], zone["id"]), (1, 2, "EngageTargetsInZone"))
        # Players' steerpoints are the flight's waypoints, no others.
        self.assertEqual(engage("SEAD", "", route, players=True), (6, [200_000]))

    def test_ferry_holds_fire(self):
        g = build_flight_spawn(flight(mission="FERRY", loadout=""), "MiG-29A", Side.RED).data["group"]
        first = g["route"]["points"][0]["task"]["params"]["tasks"]
        roe = [t["params"]["action"]["params"]["value"] for t in first
               if t["id"] == "WrappedAction" and t["params"]["action"]["params"]["name"] == 0]
        self.assertEqual((roe, g["units"][0]["payload"]["pylons"]), ([4], {}))

    def test_roe_by_mission(self):
        def roe(mission):
            g = build_flight_spawn(flight(mission=mission, loadout=""), "MiG-29A", Side.RED).data["group"]
            return [t["params"]["action"]["params"]["value"] for t in g["route"]["points"][0]["task"]["params"]["tasks"]
                    if t["id"] == "WrappedAction" and t["params"]["action"]["params"]["name"] == 0]
        # Fighters weapons free; CAS etc. only what their tasks name (Run 15: CAS went after an SA-6).
        self.assertEqual((roe("BARCAP"), roe("CAS"), roe("SEAD"), roe("FERRY")), ([0], [2], [2], [4]))

    def test_errors(self):
        with self.assertRaises(ValueError):
            build_flight_spawn(flight(start=StartMode.RAMP_HOT), "MiG-29A", Side.RED)  # no airbase
        with self.assertRaises(ValueError):
            build_flight_spawn(flight(start=StartMode.RAMP_HOT, n=4), "MiG-29A", Side.RED, takeoff=TAKEOFF)
        with self.assertRaises(ValueError):
            build_flight_spawn(flight(), "MiG-29A", Side.RED, uncontrolled=True)
        with self.assertRaises(UnknownPayload):
            dcs_payload("MiG-29A", "no such loadout")


class IdentityTests(unittest.TestCase):
    def test_blue_callsigns_and_board_numbers(self):
        f = flight(loadout="AIM-9X*2, AIM-120C-5*6, FUEL*3")
        g = build_flight_spawn(f, "FA-18C_hornet", Side.BLUE, number=13).data["group"]
        self.assertEqual([u["callsign"] for u in g["units"]],
                         [{1: 2, 2: 4, 3: 1, "name": "Springfield41"}, {1: 2, 2: 4, 3: 2, "name": "Springfield42"}])
        self.assertEqual([u["onboard_num"] for u in g["units"]], ["131", "132"])

    def test_a_flights_callsign_is_its_units(self):
        self.assertEqual(callsign_of(Side.BLUE, 13), "Springfield 4")   # its units: Springfield41, 42
        self.assertEqual(callsign_of(Side.BLUE, 72), "Pontiac 9")
        self.assertEqual(callsign_of(Side.RED, 1), "11")                # its units: 111, 112

    def test_numbers_are_unique_on_a_side_while_flying(self):
        st = CampaignState(theater_map="Syria", clock=0, sides={})
        st.squadrons["b"] = Squadron("b", Side.BLUE, "VFA", "FA-18C_hornet", "x", {"CAP"}, 99, 0, 99, True)
        numbers = []
        for i in range(BLUE_NUMBERS):
            f = flight(fid=f"f{i}")
            f.squadron_id = "b"
            f.number = assign_number(st, Side.BLUE, f.id)
            st.flights[f.id] = f
            numbers.append(f.number)
        self.assertEqual(sorted(numbers), list(range(1, BLUE_NUMBERS + 1)))   # every callsign once
        st.flights["f0"].state = FlightState.LANDED                          # its number is free again
        self.assertEqual(assign_number(st, Side.BLUE, "new"), st.flights["f0"].number)

    def test_callsigns_differ_from_run_to_run(self):
        # The same flight (its id is the same every run) doesn't always get the same callsign: both
        # the name and the digit vary.
        st = CampaignState(theater_map="Syria", clock=0, sides={})
        got = {callsign_of(Side.BLUE, assign_number(st, Side.BLUE, "blue_sead_5")) for _ in range(200)}
        self.assertGreater(len({c.split()[0] for c in got}), 4)
        self.assertGreater(len({c.split()[1] for c in got}), 4)

    def test_red_numeric_callsigns(self):
        g = build_flight_spawn(flight(), "MiG-29A", Side.RED, number=1).data["group"]
        self.assertEqual([(u["callsign"], u["onboard_num"]) for u in g["units"]], [(111, "011"), (112, "012")])


class FakeDCS:
    def __init__(self):
        self.groups: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []

    async def call(self, op, data):
        self.calls.append((op, data))
        if op == "spawn_group":
            g = data["group"]
            self.groups[g["name"]] = {"units": [u["name"] for u in g["units"]], "pos": g["units"][0]}
            return {"group": g["name"], "units": self.groups[g["name"]]["units"]}
        if op == "despawn_group":
            g = self.groups.pop(data["group"], None)
            if g is None:
                return {"survivors": {}, "gone": True}
            return {"survivors": {"MiG-29A": len(g["units"])}, "alive": g["units"],
                    "pos": {"x": 1_000.0, "y": 2_000.0}, "alt": 5_000.0, "hdg": 45.0, "spd": 210.0, "fuel": 0.55}
        if op == "set_command":
            return None
        raise AssertionError(op)

    def kill(self, group, name):
        self.groups[group]["units"].remove(name)
        if not self.groups[group]["units"]:
            del self.groups[group]
        return {"kind": "unit_killed", "unit": {"name": name, "type": "MiG-29A"}}

    def telemetry(self, **extra):
        return {"players": [], "groups": [dict({"id": n, "pos": {"x": 0, "y": 0}, "alive": len(g["units"])}, **extra)
                                          for n, g in self.groups.items()]}


class AirSpawnerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 0.0
        self.dcs = FakeDCS()
        self.state = CampaignState(theater_map="Syria", clock=0, sides={})
        self.state.squadrons["sq"] = Squadron(id="sq", side=Side.RED, name="1st", aircraft_type="MiG-29A",
                                              base_id="b", roles={"CAP"}, aircraft=6, damaged=0,
                                              pilots=6, player_flyable=False)
        self.notes = []
        self.air = AirSpawner(self.state, self.dcs.call, AirConfig(taxi_timeout_s=600, shutdown_timeout_s=300),
                              clock=lambda: self.now, notify=lambda f, w: self.notes.append(w))
        self.sq = self.state.squadrons["sq"]

    def add(self, f):
        self.state.flights[f.id] = f
        return f

    async def test_ramp_flight_full_cycle(self):
        f = self.add(flight(start=StartMode.RAMP_HOT))
        await self.air.spawn(f, takeoff=TAKEOFF)
        self.assertEqual((f.state, f.spawn, self.sq.aircraft_ready), (FlightState.TAXI, SpawnState.SPAWNED, 4))
        self.air.on_event({"kind": "takeoff", "unit": {"name": "fl:f1#1"}, "place": "Khalkhalah"})
        self.air.on_event({"kind": "takeoff", "unit": {"name": "fl:f1#2"}})
        self.assertIs(f.state, FlightState.ENROUTE)
        self.air.on_event(self.dcs.kill("fl:f1", "fl:f1#2"))
        self.air.on_event({"kind": "unit_killed", "unit": {"name": "fl:f1#2"}})  # duplicate
        self.assertEqual(f.aircraft, 1)
        self.air.on_event({"kind": "land", "unit": {"name": "fl:f1#1"}, "place": "Khalkhalah"})
        self.assertIs(f.state, FlightState.LANDED)
        self.assertEqual(self.air.due(), [])  # still taxiing in
        self.air.on_event({"kind": "engine_shutdown", "unit": {"name": "fl:f1#1"}})
        await self.air.tick()
        self.assertEqual((f.spawn, f.state, self.sq.on_base()), (SpawnState.AGGREGATED, FlightState.LANDED, 5))
        self.assertNotIn("fl:f1", self.dcs.groups)

    async def test_the_same_airframes_from_sortie_to_sortie(self):
        # Each jet is one of the squadron's airframes, its tail on it; the one shot down is lost, the
        # other comes home and is turned round, and the flight held on the ground gets its own back.
        from campaign.model import AirframeState
        self.state.number_squadrons()
        f = self.add(flight(start=StartMode.RAMP_HOT))
        f.airframes = [4, 2]                       # held for it (its jets in the session mission)
        await self.air.spawn(f, takeoff=TAKEOFF)
        units = self.dcs.calls[-1][1]["group"]["units"]
        self.assertEqual([u["onboard_num"] for u in units], ["104", "102"])
        self.assertEqual(f.airframes, [4, 2])
        self.assertIs(self.sq.airframe(4).state, AirframeState.FLYING)
        self.air.on_event({"kind": "takeoff", "unit": {"name": "fl:f1#1"}})
        self.air.on_event(self.dcs.kill("fl:f1", "fl:f1#1"))
        self.assertIs(self.sq.airframe(4).state, AirframeState.LOST)
        self.assertEqual((f.airframes, f.aircraft), ([2], 1))
        self.air.on_event({"kind": "land", "unit": {"name": "fl:f1#2"}})
        self.air.on_event({"kind": "engine_shutdown", "unit": {"name": "fl:f1#2"}})
        await self.air.tick()
        self.assertIs(self.sq.airframe(2).state, AirframeState.TURNING)
        self.assertEqual((self.sq.aircraft_ready, self.sq.on_base()), (4, 5))

    async def test_a_jet_that_lands_hurt_is_repaired(self):
        # DCS says how hurt each jet is when it lands (life against full life): 60% left is 40%
        # damage, repaired before it flies again; the other is only turned round.
        from campaign.model import REPAIR_S_PER_DAMAGE, TURNAROUND_S, AirframeState
        f = self.add(flight(start=StartMode.RAMP_HOT))
        await self.air.spawn(f, takeoff=TAKEOFF)
        a, b = f.airframes
        for n in ("fl:f1#1", "fl:f1#2"):
            self.air.on_event({"kind": "takeoff", "unit": {"name": n}})
        self.air.on_event({"kind": "land", "unit": {"name": "fl:f1#1"}, "health": 0.6})
        self.air.on_event({"kind": "land", "unit": {"name": "fl:f1#2"}, "health": 1.0})
        for n in ("fl:f1#1", "fl:f1#2"):
            self.air.on_event({"kind": "engine_shutdown", "unit": {"name": n}})
        self.state.clock = 500.0
        await self.air.tick()
        self.assertIs(self.sq.airframe(a).state, AirframeState.DAMAGED)
        self.assertAlmostEqual(self.sq.airframe(a).ready_at, 500.0 + TURNAROUND_S + 0.4 * REPAIR_S_PER_DAMAGE)
        self.assertIs(self.sq.airframe(b).state, AirframeState.TURNING)

    async def test_a_flight_that_never_took_off_keeps_its_airframes_ready(self):
        from campaign.model import AirframeState
        f = self.add(flight(start=StartMode.RAMP_COLD))
        await self.air.spawn(f, takeoff=TAKEOFF)
        frames = list(f.airframes)
        self.now = 10_000
        await self.air.tick()                      # never took off: aborted
        self.assertEqual(f.airframes, frames)
        self.assertTrue(all(self.sq.airframe(n).state is AirframeState.READY for n in frames))

    async def test_landed_without_shutdown_is_recovered_after_timeout(self):
        f = self.add(flight())
        await self.air.spawn(f)
        for n in ("fl:f1#1", "fl:f1#2"):
            self.air.on_event({"kind": "land", "unit": {"name": n}})
        self.now = 299
        self.assertEqual(self.air.due(), [])
        self.now = 300
        await self.air.tick()
        self.assertEqual((f.spawn, self.sq.on_base()), (SpawnState.AGGREGATED, 6))

    async def test_stuck_on_ramp_is_aborted(self):
        f = self.add(flight(start=StartMode.RAMP_COLD))
        await self.air.spawn(f, takeoff=TAKEOFF, uncontrolled=True)
        self.now = 10_000
        self.assertEqual(self.air.due(), [])  # held uncontrolled: no watchdog yet
        await self.air.start(f)
        self.assertEqual(self.dcs.calls[-1], ("set_command", {"group": "fl:f1", "command": {"id": "Start", "params": {}}}))
        self.now += 600
        await self.air.tick()
        self.assertEqual((f.spawn, self.sq.aircraft_ready), (SpawnState.AGGREGATED, 6))
        self.assertIn("aborted, never took off: 2 aircraft back to the squadron", self.notes)

    async def test_removed_by_dcs_right_after_spawn(self):
        # DCS 2.9: a ramp start at a warehouse without the type makes an empty group that never shows up.
        f = self.add(flight(start=StartMode.RAMP_HOT))
        await self.air.spawn(f, takeoff=TAKEOFF)
        self.dcs.groups.clear()
        self.now = 6
        self.air.on_telemetry(self.dcs.telemetry())
        self.air.on_telemetry(self.dcs.telemetry())  # used to raise "dictionary changed size during iteration"
        self.assertEqual((f.spawn, f.state, self.sq.aircraft_ready), (SpawnState.AGGREGATED, FlightState.PLANNED, 6))
        self.assertIn("removed by DCS right after spawning; check the airbase warehouse has 2 MiG-29A", self.notes)

    async def test_spawned_flights_get_distinct_numbers(self):
        a = self.add(flight(fid="a"))
        b = self.add(flight(fid="b"))
        await self.air.spawn(a)
        await self.air.spawn(b)
        boards = [u["onboard_num"] for op, d in self.dcs.calls if op == "spawn_group" for u in d["group"]["units"]]
        self.assertEqual(len(set(boards)), 4)

    async def test_a_planned_number_is_the_spawned_callsign(self):
        f = self.add(flight())
        f.number = 13
        await self.air.spawn(f)
        units = self.dcs.calls[-1][1]["group"]["units"]
        self.assertEqual([u["callsign"] for u in units], [231, 232])   # red: callsign_of(RED, 13) == "23"

    async def test_aggregate_and_resume_in_the_air(self):
        f = self.add(flight())
        await self.air.spawn(f)
        await self.air.aggregate(f)
        self.assertEqual((f.spawn, f.state, f.start), (SpawnState.AGGREGATED, FlightState.ENROUTE, StartMode.AIR))
        self.assertEqual((f.pos, f.alt_m, f.hdg, f.speed_ms, f.fuel), (Pos(1_000, 2_000), 5_000, 45.0, 210.0, 0.55))
        await self.air.spawn(f)
        self.assertEqual(self.sq.aircraft_ready, 4)  # not taken from the squadron twice
        unit = self.dcs.calls[-1][1]["group"]["units"][0]
        self.assertEqual((unit["x"], unit["alt"], unit["payload"]["fuel_fraction"]), (1_000, 5_000, 0.55))

    async def test_exit_waypoint_recovers(self):
        f = self.add(flight())
        await self.air.spawn(f)
        self.air.on_telemetry({"groups": [{"id": "fl:f1", "pos": {"x": 40_000, "y": 0}, "in_air": True}]})
        self.assertEqual((f.next_wp, f.hold_until), (1, 600))  # in the orbit
        exits = self.air.on_telemetry({"groups": [{"id": "fl:f1", "pos": {"x": 99_000, "y": 0}, "in_air": True}]})
        self.assertEqual(exits, [f])
        await self.air.tick(exits)
        self.assertEqual((f.spawn, f.state, self.sq.on_base()), (SpawnState.AGGREGATED, FlightState.LANDED, 6))

    def tele(self, x):
        return self.air.on_telemetry({"groups": [{"id": "fl:f1", "pos": {"x": x, "y": 0}, "in_air": True}]})

    async def test_passing_over_the_landing_field_is_not_landing(self):
        land = Waypoint(Pos(60_000, 0), 500, action="LAND", params={"airdrome_id": 18})
        f = self.add(flight(wps=[Waypoint(Pos(0, 0), 6_000), Waypoint(Pos(30_000, 0), 6_000), land]))
        await self.air.spawn(f)
        self.tele(58_000)  # overhead the field, still airborne: earlier waypoints passed, LAND still ahead
        self.assertEqual(f.next_wp, 2)
        await self.air.aggregate(f)
        self.assertEqual(fly(f, 0, 1), None)  # flies on to the field
        self.assertEqual(fly(f, 1, 600), "LAND")

    async def test_an_attack_waypoint_is_never_skipped(self):
        # Run 15: Blue CAS's egress point was near its ingress, so the attack was marked done early.
        attack = Waypoint(Pos(30_000, 0), 4_000, action="CAS")
        f = self.add(flight(wps=[Waypoint(Pos(0, 0), 4_000), attack, Waypoint(Pos(0, 5_000), 4_000)]))
        await self.air.spawn(f)
        self.tele(1_000)            # near the ingress and the egress point, attack still ahead
        self.assertEqual(f.next_wp, 1)
        self.tele(29_000)           # at the target
        self.assertEqual(f.next_wp, 2)

    async def test_orbit_tracked_on_campaign_clock(self):
        f = self.add(flight())
        await self.air.spawn(f)
        self.tele(36_000)
        self.assertEqual((f.next_wp, f.hold_until), (1, 600))
        self.state.clock = 300
        self.tele(44_000)  # still circling
        self.assertEqual((f.next_wp, f.hold_until), (1, 600))
        self.state.clock = 600
        self.tele(41_000)
        self.assertEqual((f.next_wp, f.hold_until), (2, None))

    def test_leaving_home_isnt_coming_home(self):
        home = Pos(0, 0)
        f = flight(mission="AWACS", wps=[Waypoint(Pos(20_000, 0), 9000), Waypoint(Pos(90_000, 0), 9000, action="ORBIT", params={"duration_s": 600}),
                                         Waypoint(home, 0, action="LAND")])
        def at(x):
            f.pos = Pos(x, 0)
            self.air._track_route(f, [])
            return f.next_wp
        self.assertEqual([at(5_000), at(20_000), at(50_000), at(90_000)], [0, 1, 1, 1])
        self.assertIsNotNone(f.hold_until)
        self.assertEqual(at(5_000), 2)      # it's been there, and went home early

    async def test_orbit_done_while_leaving_the_area(self):
        f = self.add(flight())
        await self.air.spawn(f)
        self.tele(40_000)
        self.state.clock = 700
        self.tele(60_000)  # between waypoints, orbit time is up
        self.assertEqual((f.next_wp, f.hold_until), (2, None))

    async def test_respawn_mid_orbit_gets_the_rest_of_it(self):
        f = self.add(flight())
        await self.air.spawn(f)
        self.tele(40_000)
        self.state.clock = 400
        await self.air.aggregate(f)
        await self.air.spawn(f)
        points = self.dcs.calls[-1][1]["group"]["route"]["points"]
        orbit = [t for p in points for t in (p.get("task") or {}).get("params", {}).get("tasks", [])
                 if t["id"] == "ControlledTask"]
        self.assertEqual([t["params"]["stopCondition"]["duration"] for t in orbit], [200])

    async def test_launch_and_arrive_without_dcs(self):
        f = self.add(flight())
        self.air.launch_aggregated(f, Pos(5, 5))
        self.assertEqual((f.state, f.spawn, f.pos, f.start, self.sq.aircraft_ready),
                         (FlightState.ENROUTE, SpawnState.AGGREGATED, Pos(5, 5), StartMode.AIR, 4))
        with self.assertRaises(ValueError):
            self.air.launch_aggregated(f, None)
        self.air.arrive_aggregated(f, "EXIT")
        self.assertEqual((f.state, self.sq.aircraft_ready, len(self.sq.aircraft_turning)), (FlightState.LANDED, 4, 2))
        self.assertIn("left the map (not in DCS): 2 aircraft back to the squadron", self.notes)

    async def test_destroyed(self):
        f = self.add(flight())
        await self.air.spawn(f)
        self.air.on_event(self.dcs.kill("fl:f1", "fl:f1#1"))
        self.air.on_event(self.dcs.kill("fl:f1", "fl:f1#2"))
        self.assertEqual((f.state, f.spawn, f.aircraft, self.sq.aircraft_ready),
                         (FlightState.LOST, SpawnState.AGGREGATED, 0, 4))

    async def test_restart_resumes_airborne_and_returns_parked(self):
        a = self.add(flight("a"))
        b = self.add(flight("b", start=StartMode.RAMP_HOT))
        await self.air.spawn(a)
        await self.air.spawn(b, takeoff=TAKEOFF)
        self.air.on_telemetry(self.dcs.telemetry(alt=4_000.0, hdg=10.0))
        self.air.on_hello(Hello(run_id="r2", spawned=[]), new_run=True)
        self.assertEqual((a.spawn, a.start, a.alt_m), (SpawnState.AGGREGATED, StartMode.AIR, 4_000.0))
        self.assertEqual((b.spawn, b.state), (SpawnState.AGGREGATED, FlightState.PLANNED))
        self.assertEqual(self.sq.aircraft_ready, 4)  # b's two are back; a's are still out

    async def test_orphans_removed(self):
        self.air.on_hello(Hello(run_id="r1", spawned=["fl:ghost", "gu:x", "Player"]), new_run=False)
        self.assertEqual(self.air.orphans, {"fl:ghost"})
        self.dcs.groups["fl:ghost"] = {"units": ["fl:ghost#1"], "pos": {}}
        await self.air.tick()
        self.assertEqual(self.air.orphans, set())


if __name__ == "__main__":
    unittest.main()
