import asyncio
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from campaign.air import AirSpawner
from campaign.air_bubble import AirBubble
from campaign.flight_spawn import Takeoff
from campaign.model import FlightState, Pos, SpawnState
from campaign.pilots import PilotRecords
from campaign.seats import FLY_OPEN_S, LATE_S, free_seats
from campaign.session import Session, client_group, mission_now
from campaign.settings import ServerConfig
from campaign.messages import Messenger
from campaign.picture import Picture
from campaign.roster import Roster
from tests import over_the_network
from tests.test_picture import World

TAKEOFF = Takeoff(airdrome_id=12, pos=Pos(0, -60_000), elev_m=400,
                  parking=[(31, Pos(10, -60_010)), (32, Pos(20, -60_020))])


class FakeEngine:
    def __init__(self, w: World):
        self.state = w.state
        self.settings = SimpleNamespace(server=ServerConfig(missions_dir=""))
        self.calls = []
        self.players = []
        self.said = []
        self.newsl = []
        self.tasks = []
        self.client_groups = []
        self.air = AirSpawner(self.state, self.mission_call)
        self.roster = Roster(self.state, w.theater, self.hooks_call)
        self.roster.pilots["abc"] = "Viper"
        self.messages = Messenger(self.hooks_call, self.mission_call, lambda: self.state.clock,
                                  background=self.background)
        self.roster.wire(self.messages)
        self.force_ok = True

    async def mission_call(self, op, data):
        self.calls.append(("mission", op, data))
        if op == "message":   # DCS's message area (message traffic for everyone)
            self.said.append(data["text"])
        if op == "query" and data.get("what") == "mission":
            return {"date": {"Year": 2024, "Month": 6, "Day": 1}, "abs": 26 * 3600 + 300, "theatre": "Syria"}
        if op == "query" and data.get("what") == "type_size":
            return {"span": 11.8, "length": 17.1, "height": 5.5, "fuel_max": 4900.0}
        if op == "query" and data.get("what") == "client_groups":
            return {"groups": self.client_groups}
        return {}

    async def hooks_call(self, op, data):
        over_the_network(op, data)
        self.calls.append(("hooks", op, data))
        if op == "force_slot":
            return {"ok": self.force_ok}
        return {}

    async def takeoff_for(self, f, skip=(), take_dressing=True, anywhere=False):
        self.takeoff_anywhere = anywhere
        return TAKEOFF

    def prepare_flight(self, f):
        pass

    def background(self, coro):
        self.tasks.append(asyncio.ensure_future(coro))

    def say(self, text, **kw):
        self.said.append(text)

    def news(self, text):
        self.newsl.append(text)

    def save_if_due(self, force=False):
        pass

    def hooks(self, op):
        return [d for src, o, d in self.calls if src == "hooks" and o == op]


class ClientGroupTests(unittest.TestCase):
    def test_players_seats_are_client_the_rest_ai(self):
        w = World()
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        f.callsign, f.number, f.loadout = "Uzi 4", 22, ""
        f.player_seats = {1: "abc"}
        group, files = client_group(f, "FA-18C_hornet", w.state.squadrons["blue_sq"].side, TAKEOFF, fuel_kg=4900.0)
        self.assertEqual(group["name"], "Uzi 4 BAI")
        self.assertEqual((group["airdrome_id"], group["start"], group["task"]), (12, "hot", "CAS"))
        self.assertEqual(group["points"][0]["type"], "TakeOffParkingHot")
        u1, u2 = group["units"]
        self.assertEqual((u1["name"], u1["skill"], u2["name"], u2["skill"]), ("Uzi 4-1", "Client", "Uzi 4-2", "High"))
        self.assertEqual((u1["parking"], u2["parking"]), (31, 32))
        self.assertEqual(u1["callsign"]["name"], "Uzi41")
        self.assertEqual(u1["payload"]["fuel"], 4900.0)
        # A cartridge for the player's seat only, named for it, set on the unit.
        self.assertEqual(list(files), ["DTC/uzi_4_1.dtc"])
        self.assertEqual(u1["dtc"], "uzi_4_1")
        self.assertNotIn("dtc", u2)
        self.assertEqual(json.loads(files["DTC/uzi_4_1.dtc"])["data"]["terrain"], "Syria")
        # A DEAD flight's: the AI's point 16 or 40 nm before the site isn't one of its steerpoints.
        n = len(group["points"])
        with mock.patch.object(f, "mission", "DEAD"), mock.patch.object(f.waypoints[-1], "action", "DEAD"):
            dead, _ = client_group(f, "FA-18C_hornet", w.state.squadrons["blue_sq"].side, TAKEOFF)
        self.assertEqual(len(dead["points"]), n)
        cold, _ = client_group(f, "FA-18C_hornet", w.state.squadrons["blue_sq"].side, TAKEOFF, cold=True)
        self.assertEqual((cold["start"], cold["points"][0]["type"]), ("cold", "TakeOffParking"))

    def test_a_flight_grown_to_four(self):
        # Three players grew it to a 4-ship (campaign/seats.py); seat 3 left: the AI's.
        w = World()
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        f.callsign, f.number, f.loadout, f.aircraft, f.planned_size = "Uzi 4", 22, "", 4, 2
        f.player_seats = {1: "a", 2: "b", 3: None, 4: "d"}
        four = Takeoff(airdrome_id=12, pos=Pos(0, -60_000), elev_m=400,
                       parking=[(30 + i, Pos(10 * i, -60_000 - 10 * i)) for i in range(1, 5)])
        group, files = client_group(f, "FA-18C_hornet", w.state.squadrons["blue_sq"].side, four,
                                    tails=["101", "102", "103", "104"])
        self.assertEqual([(u["name"], u["skill"], u["parking"], u["onboard_num"]) for u in group["units"]], [
            ("Uzi 4-1", "Client", 31, "101"), ("Uzi 4-2", "Client", 32, "102"),
            ("Uzi 4-3", "High", 33, "103"), ("Uzi 4-4", "Client", 34, "104")])
        self.assertEqual(sorted(files), ["DTC/uzi_4_1.dtc", "DTC/uzi_4_2.dtc", "DTC/uzi_4_4.dtc"])
        self.assertEqual([u.get("dtc") for u in group["units"]], ["uzi_4_1", "uzi_4_2", None, "uzi_4_4"])

    def test_the_cartridge_has_the_route_as_sequence_1(self):
        # The flight's waypoints in the jet as sequence 1, at their planned altitudes and speed; an
        # attack steerpoint at ground level.
        from campaign import kneeboard
        w = World()
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        f.callsign, f.number, f.loadout = "Uzi 4", 22, ""
        f.player_seats = {1: "abc"}
        from campaign.model import Pos, Waypoint
        f.waypoints = [Waypoint(Pos(-300_000, 90_000), 6000.0), Waypoint(Pos(-280_000, 60_000), 6000.0, action="CAS"),
                       Waypoint(Pos(-300_000, 90_000), 4000.0)]
        attack = 1
        ground = {kneeboard.ground_key(f.waypoints[attack].pos): 412.0}
        _, files = client_group(f, "FA-18C_hornet", w.state.squadrons["blue_sq"].side, TAKEOFF, cruise_ms=200.0,
                                ground_m=ground)
        wypt = json.loads(files["DTC/uzi_4_1.dtc"])["data"]["WYPT"]
        pts, seq = wypt["NAV_PTS"], wypt["NAV_ROUTE"][0]
        self.assertEqual(len(pts), len(f.waypoints))
        self.assertTrue(all(p["R1"] for p in pts))
        self.assertEqual([p["R1_order"] for p in pts], list(range(1, len(pts) + 1)))
        self.assertEqual(sorted(seq), sorted(f"STPT{n}" for n in range(1, len(pts) + 1)))
        self.assertEqual(pts[attack]["alt"], 412.0)                                  # the target: on the ground
        self.assertEqual(seq[f"STPT{attack + 1}"]["alt"], f.waypoints[attack].alt_m)  # flown at its altitude
        self.assertEqual(seq["STPT1"]["speed"], 720.0)                               # 200 m/s
        self.assertEqual(pts[0]["alt"], f.waypoints[0].alt_m)
        # named as the kneeboard names them; a waypoint only for the route keeps its number
        self.assertEqual([p["note"] for p in pts], ["CLIMB", "TGT", "EGRESS"])

    def test_waypoints_named_as_the_kneeboard_names_them(self):
        from campaign import kneeboard
        from campaign.model import Pos, Waypoint
        wps = [Waypoint(Pos(0, 0), 6000.0), Waypoint(Pos(0, 1), 6000.0), Waypoint(Pos(0, 2), 6000.0),
               Waypoint(Pos(0, 3), 6000.0, action="BOMB"), Waypoint(Pos(0, 4), 6000.0),
               Waypoint(Pos(0, 5), 6000.0), Waypoint(Pos(0, 6), 600.0, action="LAND")]
        self.assertEqual(kneeboard.steerpoint_names(wps), ["CLIMB", "WP2", "IP", "TGT", "EGRESS", "WP6", "LAND"])
        w = World()
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        f.callsign, f.number, f.loadout = "Uzi 4", 22, ""
        f.player_seats = {1: "abc"}
        f.waypoints = wps[:-1]
        group, _ = client_group(f, "F-16C_50", w.state.squadrons["blue_sq"].side, TAKEOFF)   # any type
        self.assertEqual([p.get("name") for p in group["points"][1:]], ["CLIMB", "WP2", "IP", "TGT", "EGRESS", "WP6"])

    def test_mission_starts_where_the_last_one_is_now(self):
        self.assertEqual(mission_now({"date": {"Year": 2024, "Month": 6, "Day": 1}, "abs": 26 * 3600 + 65}),
                         {"date": {"Year": 2024, "Month": 6, "Day": 2}, "start_time": 2 * 3600 + 65})
        # Fast time ran the war 3 h ahead of DCS: the new mission starts at the campaign's time.
        self.assertEqual(mission_now({"date": {"Year": 2024, "Month": 6, "Day": 1}, "abs": 26 * 3600 + 65}, 3 * 3600),
                         {"date": {"Year": 2024, "Month": 6, "Day": 2}, "start_time": 5 * 3600 + 65})


class SessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.w = World()
        self.e = FakeEngine(self.w)
        self.s = Session(self.e)
        self.e.roster.session = self.s
        self.f = self.w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI",
                               takeoff=self.w.state.clock + 1800, player=True)
        self.f.callsign = "Uzi 4"
        self.f.player_seats = {1: "abc"}

    async def settle(self):
        while self.e.tasks:
            t, self.e.tasks = self.e.tasks, []
            await asyncio.gather(*t)

    async def commit(self):
        with mock.patch("tools.build_test_missions.build", return_value=Path("out.miz")) as build:
            reply = self.s.commit(1, "abc", "bai2")
            await self.settle()
        return reply, build

    async def test_commit_builds_and_loads_the_session_mission(self):
        reply, build = await self.commit()
        self.assertEqual(reply, "Building the mission with player flights in it")
        self.assertTrue(self.f.committed)
        self.assertEqual(self.f.client_group, "Uzi 4 BAI")
        args = build.call_args.args
        self.assertEqual(args[2], "campaign-session-a.miz")
        extra = args[9]
        self.assertTrue(extra["drop_players"])
        self.assertEqual(extra["start_time"], 2 * 3600 + 300)
        self.assertEqual([g["name"] for g in extra["client_groups"]], ["Uzi 4 BAI"])
        # Its jets are two of the squadron's airframes, held for it, with their tails.
        sq = self.w.state.squadrons["blue_sq"]
        self.assertEqual(len(self.f.airframes), 2)
        self.assertEqual([u["onboard_num"] for u in extra["client_groups"][0]["units"]],
                         [sq.tail(n) for n in self.f.airframes])
        self.assertEqual(sq.aircraft_ready, 10)                    # still ready until they fly
        self.assertEqual((args[11], args[12]), (None, False))   # no test airbase, the player group not moved
        self.assertEqual(self.e.hooks("load_mission"), [{"file": "campaign-dev\\campaign-session-a.miz", "delay": 15}])
        self.assertEqual(self.w.state.session_builds, 1)
        self.assertIn("Uzi 4 BAI is committed", self.e.said[0])

    async def test_the_cartridge_has_the_sa_page(self):
        # A Hornet's cartridge carries the enemy's air defence as the side believes it, and the front.
        from campaign.model import GroundRole, Side
        self.e.scenario = SimpleNamespace(theater=self.w.theater, magvar=0.0)
        self.w.unit("red_sa6", Side.RED, 0, 40_000, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        with mock.patch.object(self.s, "kneeboard_pages", mock.AsyncMock(return_value={})):
            _, build = await self.commit()
        files = build.call_args.args[10]
        sa = json.loads(files["DTC/uzi_4_1.dtc"])["data"]["SA"]
        self.assertEqual([(t["text"], t["threat_type"]) for t in sa["MEZ_THRTS"]], [("6", "SAM SA-6 'Gainful'")])
        self.assertTrue(sa["FAOR_FLOT"]["FLOT"])

    async def test_a_vipers_cartridge_has_the_threats(self):
        # The same picture as threat points on the HSD, the front cut to the Viper's lines (untested in DCS).
        from campaign.model import GroundRole, Side
        self.e.scenario = SimpleNamespace(theater=self.w.theater, magvar=0.0)
        self.w.unit("red_sa6", Side.RED, 0, 40_000, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        self.w.state.squadrons[self.f.squadron_id].aircraft_type = "F-16C_50"
        with mock.patch.object(self.s, "kneeboard_pages", mock.AsyncMock(return_value={})):
            _, build = await self.commit()
        files = build.call_args.args[10]
        mpd = json.loads(files["DTC/uzi_4_1.dtc"])["data"]["MPD"]
        self.assertEqual([(t["text"], t["def_num"]) for t in mpd["THREAT_PTS"]], [("6", 16)])
        self.assertTrue(mpd["GEO_LINES"])
        self.assertLessEqual(len(mpd["GEO_LINES"]), 25)

    async def test_who_cant_commit(self):
        f = self.f
        f.player_seats = {1: "lead", 2: "abc"}
        self.assertEqual(self.s.commit(1, "abc", "bai2"), "Only Uzi 4-1, the lead, can commit Uzi 4")
        f.player_seats = {1: "abc"}
        self.e.players = [{"player": "Goose", "name": "Colt 2-1"}]
        self.assertEqual(self.s.commit(1, "abc", "bai2"),
                         "Can't restart the mission while Goose (Colt 2-1) is flying: commit once they're out of their jets")
        self.e.players = []
        f.committed = True
        self.assertEqual(self.s.commit(1, "abc", "bai2"), "Uzi 4 is committed already")
        f.committed, f.state = False, FlightState.ENROUTE
        self.assertEqual(self.s.commit(1, "abc", "bai2"), "Uzi 4 has taken off")
        self.assertEqual(self.e.tasks, [])

    async def test_a_failed_build_puts_the_flight_back(self):
        with mock.patch("tools.build_test_missions.build", side_effect=SystemExit("patch failed")):
            self.s.commit(1, "abc", "bai2")
            with self.assertLogs("campaign", "WARNING"):
                await self.settle()
        self.assertFalse(self.f.committed)
        self.assertIn("Commit failed: patch failed", self.e.hooks("chat_to")[-1]["text"])
        self.assertFalse(self.s.building)

    async def loaded(self, wing="High"):
        """Committed, and the session mission loaded with its group."""
        await self.commit()
        self.e.client_groups = [{"name": "Uzi 4 BAI", "units": [{"name": "Uzi 4-1", "id": "41", "skill": "Client"},
                                                                {"name": "Uzi 4-2", "id": "42", "skill": wing}]}]
        await self.s.on_mission()

    async def test_the_loaded_mission_gives_the_slots_and_the_rules(self):
        await self.loaded()
        self.assertEqual(self.f.slots, {1: "41"})
        self.assertEqual(free_seats(self.f), [])   # seat 2 is AI now: nobody can join it
        rules = self.e.hooks("slot_rules")[-1]["slots"]
        self.assertEqual(rules, {"41": {"reason": "Uzi 4-1 opens at 02:15, 20 min before take-off"}})
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S + 1
        await self.s.tick()
        self.assertEqual(self.e.hooks("slot_rules")[-1]["slots"],
                         {"41": {"owner": "abc", "reason": "Uzi 4-1 is Viper's seat"}})
        n = len(self.e.hooks("slot_rules"))
        await self.s.tick()
        self.assertEqual(len(self.e.hooks("slot_rules")), n)   # sent only when they change
        self.f.player_seats = {1: None}   # left: free for anyone
        await self.s.seats_changed()
        self.assertEqual(self.e.hooks("slot_rules")[-1]["slots"], {})

    async def test_the_rules_go_out_before_the_slow_extras(self):
        """Run 79: the last mission's closed slots stayed in the Hooks for the ~12 s the stand-ins,
        dressing and works took, refusing the player's own seat ("has gone to the AI")."""
        self.s.closed = {"41": "Uzi 4 has gone to the AI"}   # the last mission's
        seen = []

        async def rides(*_a, **_k):
            seen.append(self.e.hooks("slot_rules")[-1]["slots"] if self.e.hooks("slot_rules") else None)
        with mock.patch.object(self.s.rides, "on_mission", side_effect=rides):
            await self.loaded()
        self.assertEqual(seen, [{"41": {"reason": "Uzi 4-1 opens at 02:15, 20 min before take-off"}}])

    async def test_a_mission_without_its_group_sends_it_to_the_ai(self):
        await self.commit()
        self.e.client_groups = []
        await self.s.on_mission()
        self.assertFalse(self.f.committed)
        self.assertEqual(self.f.player_seats, {})
        self.assertIn("goes to the AI: this mission doesn't have its jets", self.e.newsl[0])

    async def test_fly(self):
        await self.loaded()
        self.assertEqual(await self.s.fly(1, "abc", "bai2"), "Fly opens at 02:15, 20 min before take-off")
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        self.assertEqual(await self.s.fly(1, "abc", "bai2"), "Into Uzi 4-1: BAI, take-off 02:35")
        self.assertEqual(self.e.hooks("force_slot"), [{"player_id": 1, "side": 2, "slot": "41"}])
        self.assertEqual(self.e.hooks("client_rpc")[-1]["method"], "campaignEnter")
        self.e.force_ok = False
        self.assertIn("pick blue in the slot list first", await self.s.fly(1, "abc", "bai2"))
        self.assertEqual(await self.s.fly(1, "zzz", "bai2"), "You aren't in that flight")

    async def test_fly_from_the_briefing_room_goes_by_humvee(self):
        await self.loaded()
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        self.s.rides.jets = {"bai2": [SimpleNamespace(seat=1, slot="41", term=None)]}
        self.s.rides.can_ride = lambda pid: True
        self.s.rides.run = mock.AsyncMock()
        self.s.rides.slot_of[1] = "4_1"
        self.s.room.inside.add(1)
        self.assertIn("by Humvee", await self.s.fly(1, "abc", "bai2"))
        self.assertEqual(self.e.hooks("force_slot"), [{"player_id": 1, "side": 0, "slot": ""}])
        self.assertNotIn(1, self.s.room.inside)
        # DCS won't let them out: straight to the jet, as before.
        self.s.rides.rides, self.e.calls = {}, []
        self.s.rides.slot_of[1] = "4_1"
        self.s.room.inside.add(1)
        with mock.patch.object(self.s.room, "leave", mock.AsyncMock(return_value=False)), \
                mock.patch.object(self.s.rides, "check_spot", mock.AsyncMock()), \
                mock.patch.object(self.s.rides, "clear_stands", mock.AsyncMock()), \
                mock.patch.object(self.s.rides, "getting_in", mock.AsyncMock()):
            self.assertIn("Into Uzi 4-1", await self.s.fly(1, "abc", "bai2"))
            await self.settle()

    async def test_the_jet_born_is_the_flight_and_the_ai_doesnt_fly_it(self):
        await self.loaded()
        bubble = AirBubble(self.w.state, self.e.air, base_pos=lambda sq: Pos(0, -60_000), takeoff_for=self.e.takeoff_for)
        self.w.state.clock = self.f.takeoff_time + 60
        plan = bubble.plan()
        self.assertNotIn("bai2", plan.launch_virtual + plan.launch_dcs)   # waiting for its players
        ready = self.w.state.squadrons["blue_sq"].aircraft_ready
        self.s.on_event({"kind": "birth", "unit": {"name": "Uzi 4-1", "group": "Uzi 4 BAI", "player": "Viper"}})
        self.assertEqual((self.f.spawn, self.f.state, self.f.dcs_group), (SpawnState.SPAWNED, FlightState.TAXI, "Uzi 4 BAI"))
        self.assertEqual(self.w.state.squadrons["blue_sq"].aircraft_ready, ready - 2)
        self.e.air.on_event({"kind": "takeoff", "unit": {"name": "Uzi 4-1"}})
        self.assertEqual(self.f.state, FlightState.ENROUTE)
        self.assertEqual(bubble.plan().aggregate, [])   # never taken out of DCS
        # Telemetry by the group's own name.
        self.e.air.on_telemetry({"groups": [{"id": "Uzi 4 BAI", "pos": {"x": 5.0, "y": -40_000.0}, "alt": 7000}]})
        self.assertEqual(self.f.pos, Pos(5.0, -40_000.0))
        # Landed and shut down: recovered without despawning the players' jets.
        for n in ("Uzi 4-1", "Uzi 4-2"):
            self.e.air.on_event({"kind": "land", "unit": {"name": n}})
            self.e.air.on_event({"kind": "engine_shutdown", "unit": {"name": n}})
        await self.e.air.tick()
        self.assertEqual(self.f.state, FlightState.LANDED)
        sq = self.w.state.squadrons["blue_sq"]
        self.assertEqual((sq.aircraft_ready, len(sq.aircraft_turning)), (ready - 2, 2))   # turning round
        self.assertFalse(any(op == "despawn_group" for _, op, _ in self.e.calls))
        await self.s.tick()
        self.assertFalse(self.f.committed)
        self.assertEqual(self.e.hooks("slot_rules")[-1]["slots"], {"41": {"reason": "Uzi 4 has flown its mission"}})

    async def two_seats(self):
        """Uzi 4 with players in both seats, Fly open; "abc" is in the air in 4-1."""
        self.f.player_seats = {1: "abc", 2: "xyz"}
        await self.loaded("Client")
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        self.s.on_event({"kind": "birth", "unit": {"name": "Uzi 4-1", "group": "Uzi 4 BAI", "player": "Viper"}})
        self.event("birth", 1)
        self.event("takeoff", 1)

    def event(self, kind, seat):
        self.e.air.on_event({"kind": kind, "unit": {"name": f"Uzi 4-{seat}", "group": "Uzi 4 BAI"}})

    async def test_a_late_wingman_can_still_get_in(self):
        await self.two_seats()
        self.assertEqual(self.f.state, FlightState.ENROUTE)
        self.assertIn("Into Uzi 4-2", await self.s.fly(2, "xyz", "bai2"))
        self.assertEqual(self.e.hooks("force_slot")[-1], {"player_id": 2, "side": 2, "slot": "42"})
        self.event("birth", 2)
        self.event("unit_removed", 2)       # their connection went: back in, too
        self.assertIn("Into Uzi 4-2", await self.s.fly(2, "xyz", "bai2"))

    async def test_a_lost_jet_isnt_replaced(self):
        await self.two_seats()
        self.event("birth", 2)
        self.event("unit_killed", 2)
        self.assertEqual(await self.s.fly(2, "xyz", "bai2"), "Uzi 4-2 was lost: join another flight")
        self.assertEqual(self.s.slot_rules()["42"], {"reason": "Uzi 4-2 was lost: join another flight"})
        self.assertEqual(self.s.slot_rules()["41"]["owner"], "abc")

    async def test_landed_without_those_who_arent_in_it(self):
        for name, events in (("never got in", []), ("left in the air", [("birth", 2), ("takeoff", 2), ("unit_removed", 2)])):
            with self.subTest(name):
                self.setUp()
                await self.two_seats()
                for kind, seat in events:
                    self.event(kind, seat)
                self.event("land", 1)
                self.assertEqual(self.f.state, FlightState.LANDED)
                self.event("engine_shutdown", 1)
                await self.e.air.tick()
                self.assertEqual(self.f.spawn, SpawnState.AGGREGATED)

    async def test_not_landed_while_one_is_still_flying(self):
        for last in ("unit_removed", "unit_killed", "land"):
            with self.subTest(last):
                self.setUp()
                await self.two_seats()
                self.event("birth", 2)
                self.event("land", 1)
                self.assertEqual(self.f.state, FlightState.ENROUTE)
                saved = self.e.air.export()
                self.e.air.restore(saved)
                self.event(last, 2)
                self.assertEqual(self.f.state, FlightState.LANDED)

    async def test_empty_seats_are_kept_in_the_save(self):
        await self.two_seats()
        self.e.air.restore(json.loads(json.dumps(self.e.air.export())))
        self.event("land", 1)
        self.assertEqual(self.f.state, FlightState.LANDED)

    async def test_nothing_else_while_a_mission_is_about_to_load(self):
        g = self.w.flight("cap9", "blue_sq", FlightState.PLANNED, mission="CAP", takeoff=self.w.state.clock + 1800, player=True)
        g.callsign, g.player_seats = "Colt 1", {1: "xyz"}
        await self.commit()
        first = self.s.paths()[2]
        self.assertIn("about to load", self.s.commit(2, "xyz", "cap9"))
        self.assertFalse(g.committed)
        self.f.slots = {1: "41"}
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        self.assertIn("about to restart", await self.s.fly(1, "abc", "bai2"))
        self.assertEqual(self.s.slot_rules()["41"], {"reason": "The mission is about to restart"})
        self.s.on_player({"kind": "mission_load", "stage": "begin", "file": "C:\\x\\campaign-session-a.miz"})
        self.assertEqual(self.s.rebuild_block(), "")
        self.assertEqual((first, self.s.paths()[2]), ("campaign-session-b.miz", "campaign-session-b.miz"))

    async def test_no_commit_under_a_humvee(self):
        from campaign.rides import Ride, Rider
        rider = Rider(2, "abc", 1, 0)
        self.s.rides.rides["x"] = Ride("x", "Ride", key="x", label="x", riders={2: rider})
        self.assertIn("Viper is in a Humvee", self.s.commit(1, "abc", "bai2"))
        rider.dropped = True
        self.assertEqual(self.s.rebuild_block(), "")

    async def test_a_ride_goes_on_when_the_first_ones_are_off(self):
        from campaign.rides import Ride, Rider
        await self.two_seats()
        rider = Rider(2, "xyz", 2, 0)
        self.s.rides.jets = {"bai2": []}
        self.s.rides.rides["x"] = Ride("bai2", "Ride", key="x", label="x", riders={2: rider})
        self.s.rides.tick()
        self.assertIn("bai2", self.s.rides.jets)
        rider.dropped = True
        self.s.rides.tick()
        self.assertNotIn("bai2", self.s.rides.jets)

    async def test_a_dedicated_server_takes_no_pictures(self):
        for side, want in ((0, False), (2, True)):
            with mock.patch.object(self.e, "hooks_call", mock.AsyncMock(return_value=[{"id": 1, "side": side, "slot": ""}])):
                self.assertEqual(await self.s.host_draws(), want)

    async def test_players_leaving_in_the_air_are_home(self):
        await self.loaded()
        self.s.on_event({"kind": "birth", "unit": {"name": "Uzi 4-1", "group": "Uzi 4 BAI", "player": "Viper"}})
        self.e.air.on_event({"kind": "takeoff", "unit": {"name": "Uzi 4-1"}})
        ready = self.w.state.squadrons["blue_sq"].aircraft_ready
        for _ in range(3):
            self.e.air.on_telemetry({"groups": []})
        self.assertEqual(self.f.state, FlightState.LANDED)
        self.assertEqual(len(self.w.state.squadrons["blue_sq"].aircraft_turning), 2)   # home, turning round
        self.assertEqual(self.f.spawn, SpawnState.AGGREGATED)

    async def crash(self, up=True):
        """DCS stops with Viper in Uzi 4-1 (``up``: in the air), and a new mission is built and loaded. Its Client group."""
        from campaign.server import Engine
        await self.loaded()
        self.f.player_seats = {1: "abc", 2: None}
        self.records = PilotRecords(self.w.state)
        born = {"kind": "birth", "unit": {"name": "Uzi 4-1", "group": "Uzi 4 BAI", "player": "Viper"}}
        self.s.on_event(born)
        self.records.on_event(born)
        if up:
            off = {"kind": "takeoff", "unit": {"name": "Uzi 4-1"}}
            self.e.air.on_event(off)
            self.records.on_event(off)
            self.e.air.on_telemetry({"groups": [{"id": "Uzi 4 BAI", "pos": {"x": 5.0, "y": -40_000.0}, "alt": 7000,
                                                 "hdg": 90.0, "spd": 220.0, "fuel": 0.5}]})
        self.ready = self.w.state.squadrons["blue_sq"].aircraft_ready
        engine = SimpleNamespace(session=self.s, over=False, pilots=self.records, state=self.w.state, air=self.e.air,
                                 lost_jets=False, save_if_due=lambda force: None)
        Engine.interrupted(engine)
        self.e.air.on_hello(SimpleNamespace(spawned=[]), True)
        self.records.on_hello(None, True)
        self.assertTrue(engine.lost_jets)
        self.records.on_player({"kind": "player_slot", "ucid": "abc", "slot": ""})     # back on the server
        with mock.patch("tools.build_test_missions.build", return_value=Path("out.miz")) as build:
            await self.s.build()
        for i, u in enumerate(self.e.client_groups[0]["units"]):
            u.update({"x": 10.0 + i, "y": -60_010.0, "heading": 0.0, "parking": 31 + i, "type": "FA-18C_hornet"})
        await self.s.on_mission()
        return build.call_args.args[9]["client_groups"][0]

    async def test_dcs_crashes_with_a_player_in_the_air(self):
        g = await self.crash()
        lead = g["units"][0]
        self.assertEqual((lead["x"], lead["y"], lead["alt"], lead["speed"]), (5.0, -40_000.0, 7000, 220.0))
        self.assertAlmostEqual(lead["heading"], 1.5708, places=3)
        self.assertAlmostEqual(lead["payload"]["fuel"], 2450.0)
        self.assertNotIn("parking", lead)
        self.assertEqual(g["points"][0]["type"], "Turning Point")
        self.assertEqual((self.f.state, self.f.committed, self.f.mid_air, self.f.slots), (FlightState.PLANNED, True, True, {1: "41"}))
        self.assertEqual(self.w.state.squadrons["blue_sq"].aircraft_ready, self.ready)     # its jets aren't home
        self.assertNotIn("bai2", self.s.rides.jets)                                        # no Humvee to a jet in the air
        self.e.roster.ucids[1] = "abc"
        self.e.said.clear()
        await self.s.tell_back(1)
        text = str(self.e.calls[-1])
        self.assertIn("in the air where you were", text)
        self.assertEqual(await self.s.fly(1, "abc", "bai2"), "Into Uzi 4-1: BAI, in the air")   # though it left early
        born = {"kind": "birth", "unit": {"name": "Uzi 4-1", "group": "Uzi 4 BAI", "player": "Viper"}}
        self.s.on_event(born)
        self.records.on_event(born)
        self.assertEqual((self.f.state, self.f.resume, self.f.spawn), (FlightState.ENROUTE, None, SpawnState.SPAWNED))
        self.assertEqual(self.w.state.squadrons["blue_sq"].aircraft_ready, self.ready)
        self.assertEqual([s.out for s in self.records.sorties], [None])                    # the same sortie, still flying

    async def test_nobody_comes_back_after_a_crash(self):
        await self.crash()
        self.w.state.clock = self.f.resume.by - 1
        await self.s.tick()
        self.assertTrue(self.f.committed)
        self.w.state.clock += 2
        await self.s.tick()
        self.assertEqual((self.f.committed, self.f.state, self.f.resume, self.f.pos),
                         (False, FlightState.ENROUTE, None, Pos(5.0, -40_000.0)))          # the AI flies on from there

    async def test_dcs_crashes_on_the_ground(self):
        g = await self.crash(up=False)
        self.assertEqual((g["units"][0]["parking"], g["points"][0]["type"]), (31, "TakeOffParkingHot"))
        self.assertEqual((self.f.state, self.f.mid_air, self.f.committed), (FlightState.PLANNED, False, True))
        self.assertEqual(self.w.state.squadrons["blue_sq"].aircraft_ready, self.ready + 2)   # held for it again
        self.assertIn("bai2", self.s.rides.jets)                                           # the ride goes there

    async def test_a_lead_shot_down_before_the_crash(self):
        await self.loaded()
        self.f.player_seats = {1: "abc", 2: "def"}
        self.s.on_event({"kind": "birth", "unit": {"name": "Uzi 4-1", "group": "Uzi 4 BAI", "player": "Viper"}})
        for n in ("Uzi 4-1", "Uzi 4-2"):
            self.e.air.on_event({"kind": "takeoff", "unit": {"name": n}})
        self.e.air.on_telemetry({"groups": [{"id": "Uzi 4 BAI", "pos": {"x": 5.0, "y": -40_000.0}, "alt": 7000}]})
        self.e.air.on_event({"kind": "unit_killed", "unit": {"name": "Uzi 4-1"}})
        self.assertTrue(self.e.air.interrupt(self.f, self.w.state.clock + 600))
        self.assertEqual((self.f.aircraft, self.f.player_seats), (1, {1: "def"}))

    async def test_a_crash_is_kept_in_the_save(self):
        from campaign import persist
        await self.crash()
        f = persist.loads(persist.dumps(persist.Snapshot(self.w.state, runs={}, extra={}))).state.flights["bai2"]
        self.assertEqual((f.mid_air, f.resume), (True, self.f.resume))

    async def test_nobody_in_by_the_deadline_the_ai_flies_it(self):
        await self.loaded()
        self.w.state.clock = self.f.takeoff_time + LATE_S + 1
        await self.s.tick()
        self.assertFalse(self.f.committed)
        self.assertEqual(self.e.hooks("slot_rules")[-1]["slots"], {"41": {"reason": "Uzi 4 has gone to the AI"}})
        self.assertIn("nobody got in by 02:45", self.e.newsl[0])

    async def test_a_grown_flight_the_ai_flies_goes_back_to_its_planned_size(self):
        self.f.aircraft, self.f.planned_size = 3, 2
        self.f.player_seats[3] = "xyz"
        three = Takeoff(airdrome_id=12, pos=Pos(0, -60_000), elev_m=400,
                        parking=TAKEOFF.parking + [(33, Pos(30, -60_030))])
        with mock.patch.object(self.e, "takeoff_for", mock.AsyncMock(return_value=three)):
            await self.loaded()
        self.assertTrue(self.f.committed)
        self.assertEqual(len(self.f.airframes), 3)
        self.w.state.clock = self.f.takeoff_time + LATE_S + 1
        await self.s.tick()
        self.assertEqual((self.f.aircraft, self.f.planned_size, len(self.f.airframes)), (2, 0, 2))

    async def test_a_free_seat_taken_from_the_slot_list_is_theirs(self):
        self.f.player_seats = {1: "abc"}
        self.f.aircraft = 2
        self.f.player_seats[2] = "other"
        await self.commit()
        self.e.client_groups = [{"name": "Uzi 4 BAI", "units": [{"name": "Uzi 4-1", "id": "41", "skill": "Client"},
                                                                {"name": "Uzi 4-2", "id": "42", "skill": "Client"}]}]
        await self.s.on_mission()
        self.f.player_seats[2] = None   # its player left: seat 2 is free
        self.s.on_player({"kind": "player_slot", "ucid": "new", "name": "Ice", "slot": "42"})
        self.assertEqual(self.f.player_seats[2], "new")
        self.s.on_player({"kind": "player_slot", "ucid": "thief", "slot": "41"})   # held: not theirs
        self.assertEqual(self.f.player_seats[1], "abc")

    async def test_the_boards_buttons(self):
        m = self.e.roster
        m.ucids[1] = "abc"
        def pic():
            return Picture(self.e.state, m.th, me="abc")
        self.assertEqual(pic().action_button(self.f),
                         {"label": "Commit Uzi 4 (restarts the mission)", "key": "commit:f:bai2", "ok": True})
        await self.loaded()
        self.assertEqual(pic().action_button(self.f), {"label": "Fly Uzi 4-1 from 02:15", "key": "fly:f:bai2", "ok": False})
        self.assertEqual(pic().join_button(self.f)["label"], "Leave Uzi 4 (you're Uzi 4-1)")
        info = next(o["info"] for o in pic().build()["objects"] if o.get("select") == "f:bai2")
        self.assertIn("1 of 2 seats taken, committed", info)
        self.assertIn("AI: Uzi 4-2", info)
        # A wingman who isn't the lead waits for the lead's commit.
        self.f.committed, self.f.player_seats = False, {1: "lead", 2: "abc"}
        self.assertEqual(pic().action_button(self.f), {"label": "Waiting for Uzi 4-1 to commit", "key": "", "ok": False})


if __name__ == "__main__":
    unittest.main()
