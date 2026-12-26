import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from campaign import ride as plan_ride
from campaign import rides
from campaign.messages import MESSAGES_VERSION
from campaign.model import FlightState, SpawnState
from campaign.seats import FLY_OPEN_S
from campaign.session import Session
from campaign.warmap import Viewer
from tests.test_session import FakeEngine
from tests.test_warmap import World

FAST = dict(STUCK_GIVE_UP_S=0.05, STUCK_S=0.02, GATHER_S=0.05, DROP_S=0.01, POS_S=0.001, SPAWN_WAIT_S=0.0, SETTLE_POLL_S=0.001, NEWEST_GAP_S=0.0, PARK_S=0.0, ENTER_S=0.0, CLEAR_POLL_S=0.001,
            CLEAR_WAIT_S=0.005, SPOT_WAIT_S=0.0)


class RideEngine(FakeEngine):
    """The Humvee goes straight to the end of each route it's given."""

    def __init__(self, w):
        super().__init__(w)
        self.car = None
        self.dcs_players = []
        self.stuck = False   # the Humvee never moves

    async def hooks_call(self, op, data):
        if op == "players":
            self.calls.append(("hooks", op, data))
            return self.dcs_players
        return await super().hooks_call(op, data)

    async def mission_call(self, op, data):
        cars = self.__dict__.setdefault("cars", {})   # by group: a flight can have two Humvees
        if op == "spawn_group":
            u = data["group"]["units"][0]
            self.car = cars[data["group"]["name"]] = (u["x"], u["y"])
        elif op == "set_route" and not self.stuck:
            p = data["points"][-1]
            self.car = cars[data["group"]] = (p["x"], p["y"])
        elif op == "despawn_group":
            cars.pop(data["group"], None)
            self.car = None
        elif op == "query" and data.get("what") == "group":
            self.calls.append(("mission", op, data))
            car = cars.get(data["group"])
            if car is None:
                return {"exists": False}
            return {"exists": True, "units": [{"pos": {"x": car[0], "y": car[1]}, "hdg": 0, "spd": 5}]}
        return await super().mission_call(op, data)


class RideTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.patch = mock.patch.multiple(rides, **FAST)
        self.patch.start()
        self.w = World()
        self.e = RideEngine(self.w)
        self.e.settings.server.squadron_statics = 0   # the squadron's statics and crew: tests/test_dressing.py
        self.e.settings.server.ground_crew = False
        self.e.settings.server.armed_stand_ins = False   # tests/test_dressing.py's ArmedStandInTests
        self.s = Session(self.e)
        self.s.rides.dcs_dir = Path("/nonexistent")   # no taxiways: straight lines
        self.tmp = tempfile.TemporaryDirectory()
        self.s.rides.starts_path = Path(self.tmp.name) / "ride_starts.json"
        # not over the last real ride's replay files in build/rides
        self.debug = mock.patch.multiple(rides, RIDE_DEBUG_PATH=Path(self.tmp.name) / "last_ride.json",
                                         DEBUG_PATH=Path(self.tmp.name) / "last_start.json")
        self.debug.start()
        self.e.airbases = {"Base": {"name": "Base", "pos": {"x": 1000.0, "y": 0.0}, "category": 0},
                           "Far": {"name": "Far", "pos": {"x": 90_000.0, "y": 0.0}, "category": 0}}
        self.e.warmap.session = self.s
        self.f = self.w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI",
                               takeoff=self.w.state.clock + 1800, player=True)
        self.f.callsign, self.f.aircraft, self.f.committed = "Uzi 4", 2, True
        self.f.player_seats = {1: "abc"}
        self.f.client_group = "Uzi 4 BAI"
        self.e.client_groups = [{"name": "Uzi 4 BAI", "units": [
            {"name": "Uzi 4-1", "id": "41", "skill": "Client", "type": "FA-18C_hornet", "x": 1000.0, "y": 0.0,
             "heading": 0.0},
            {"name": "Uzi 4-2", "id": "42", "skill": "High", "type": "FA-18C_hornet", "x": 1000.0, "y": 40.0,
             "heading": 0.0}]}]

    def tearDown(self):
        self.patch.stop()
        self.debug.stop()
        self.tmp.cleanup()

    def mission(self, op):
        return [d for src, o, d in self.e.calls if src == "mission" and o == op]

    async def settle(self):
        for _ in range(200):
            await asyncio.sleep(0.005)
            if not self.s.rides.rides and all(t.done() for t in self.e.tasks):
                return
        self.fail("the ride didn't finish")

    async def test_the_stands_are_free_before_the_player_goes_in(self):
        """2026-12-26: DCS parked the jet a mile from its stand. Busy stands: the ground crews go too."""
        await self.s.on_mission()
        r = self.s.rides
        for j, term in zip(r.jets["bai2"], (47, 76)):
            j.term = term
        gone = []
        async def undress(key):
            gone.append(key)
            self.s.dressing.crews.pop(key)
        free, plain = [{"term": 5}, {"term": 76}], self.e.mission_call
        async def call(op, data):
            if op == "query" and data.get("what") == "parking":
                return {"spots": free + ([{"term": 47}] if gone else [])}
            return await plain(op, data)
        self.s.dressing.crews = {"c1": SimpleNamespace(flight_id="bai2"), "other": SimpleNamespace(flight_id="x")}
        self.e.session = self.s
        with mock.patch.object(self.e, "mission_call", call), mock.patch.object(self.s.dressing, "undress", undress):
            self.assertEqual(await r.busy_stands(self.f, r.jets["bai2"]), [47])
            await r.clear_stands(self.f)
            self.assertEqual(gone, ["c1"])
            self.assertEqual(await r.busy_stands(self.f, r.jets["bai2"]), [])

    async def test_a_jet_parked_elsewhere_is_reported(self):
        await self.s.on_mission()
        jet, plain = self.s.rides.jets["bai2"][0], self.e.mission_call
        for off, said in ((2.0, 0), (1815.0, 1)):
            async def call(op, data, off=off):
                if op == "query" and data.get("what") == "group":
                    return {"units": [{"name": jet.unit, "pos": {"x": jet.pos.x + off, "y": jet.pos.y}}]}
                return await plain(op, data)
            with mock.patch.object(self.e, "mission_call", call), mock.patch.object(rides, "SPOT_WAIT_S", 5.0), \
                    mock.patch.object(self.s.rides, "reply", mock.AsyncMock()) as reply:
                await self.s.rides.check_spot(self.f, 1, 1)
            self.assertEqual(reply.await_count, said)

    async def test_stand_ins_on_every_spot(self):
        await self.s.on_mission()
        statics = [d["static"]["name"] for d in self.mission("spawn_static")]
        self.assertEqual(statics, ["Stand-in Uzi 4-1", "Stand-in Uzi 4-2"])

    async def test_fly_rides_to_the_jet(self):
        await self.s.on_mission()
        self.e.warmap.viewers[1] = Viewer(1, version=24)
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        reply = await self.s.fly(1, "abc", "bai2")
        self.assertIn("To Uzi 4-1 by Humvee: front passenger seat", reply)
        self.assertEqual(self.e.hooks("force_slot"), [])   # not yet: the ride first
        await self.settle()
        rpcs = [d["method"] for d in self.e.hooks("client_rpc")]
        self.assertEqual(rpcs[0], "campaignRide")
        self.assertEqual(self.e.hooks("client_rpc")[0]["args"][0]["unit"], "Ride Uzi 4-1")
        self.assertIn("campaignRidePos", rpcs)
        self.assertEqual(rpcs[-1], "campaignEnter")
        self.assertEqual(self.e.hooks("force_slot"), [{"player_id": 1, "side": 2, "slot": "41"}])
        # Both stand-ins went before the player was put in: theirs, and the AI wingman's.
        removed = [d["name"] for d in self.mission("remove_static")[2:]]
        self.assertEqual(sorted(removed), ["Stand-in Uzi 4-1", "Stand-in Uzi 4-2"])
        self.assertIsNone(self.e.car)   # driven off and removed
        # The ride's progress to its rider, till they're out of it (the chat: an older client script).
        strip = [d["text"] for d in self.e.hooks("chat_to") if d.get("player_id") == 1]
        self.assertEqual([t.split(". ")[0] if "ferrying" in t else t for t in strip], [
            "> CREW: Uzi 4's ride: waiting for pilots to embark (0 s).",
            "> CREW: Uzi 4's ride: ferrying 2 pilots, stopping at Uzi 4-1 (Viper), then Uzi 4-2 (AI)",
            "> CREW: Uzi 4's ride: en route to Uzi 4-1 (Viper). Next: Uzi 4-2 (AI).",
            "> CREW: Uzi 4's ride: at Uzi 4-1, waiting for Viper to disembark."])

    async def test_the_new_client_script_gets_the_strip(self):
        await self.s.on_mission()
        self.e.warmap.viewers[1] = Viewer(1, version=MESSAGES_VERSION)
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        await self.s.fly(1, "abc", "bai2")
        await self.settle()
        self.assertEqual(self.e.hooks("chat_to"), [])
        strip = [d["args"][0] for d in self.e.hooks("client_rpc") if d["method"] == "campaignStrip"]
        self.assertEqual(strip[0], {"station": "CREW", "header": "IMMEDIATE · CREW · 02:15L",
                                    "text": "Uzi 4's ride: waiting for pilots to embark (0 s)."})
        self.assertEqual(strip[-1], None)   # gone at the jet
        self.assertEqual(len(strip), 5)     # waiting, ferrying, en route, at the jet, gone

    async def test_four_players_ride_in_two_humvees(self):
        self.f.aircraft = 4
        self.f.player_seats = {1: "a", 2: "b", 3: "c", 4: "d"}
        self.e.client_groups[0]["units"] = [
            {"name": f"Uzi 4-{i}", "id": f"4{i}", "skill": "Client", "type": "FA-18C_hornet", "x": 1000.0,
             "y": 40.0 * (i - 1), "heading": 0.0} for i in range(1, 5)]
        await self.s.on_mission()
        self.assertEqual(sorted(self.f.slots), [1, 2, 3, 4])
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        replies = {}
        for pid, ucid in ((1, "a"), (2, "b"), (3, "c"), (4, "d")):
            self.e.warmap.viewers[pid] = Viewer(pid, version=24)
            self.e.warmap.pilots[ucid] = ucid.upper()
            replies[pid] = await self.s.fly(pid, ucid, "bai2")
        self.assertIn("Uzi 4's first ride (for Uzi 4-1 and Uzi 4-2)", replies[1])
        self.assertIn("To Uzi 4-4 by Humvee: back seat, right, Uzi 4's second ride (for Uzi 4-3 and Uzi 4-4)",
                      replies[4])
        self.assertIn("after the first has left", replies[3])
        with mock.patch.object(rides, "CLEAR_S", 0.0):
            await self.settle()
        spawned = [d["group"]["name"] for d in self.mission("spawn_group")]
        self.assertEqual(spawned, ["Ride Uzi 4", "Ride Uzi 4 #2"])
        self.assertEqual(sorted(d["slot"] for d in self.e.hooks("force_slot")), ["41", "42", "43", "44"])
        told = [(d["player_id"], d["text"].split(". ")[0]) for d in self.e.hooks("chat_to") if "ferrying" in d["text"]]
        self.assertIn((2, "> CREW: Uzi 4's first ride: ferrying 2 pilots, stopping at Uzi 4-1 (A), then Uzi 4-2 (B)"),
                      told)
        self.assertIn((4, "> CREW: Uzi 4's second ride: ferrying 2 pilots, stopping at Uzi 4-3 (C), then Uzi 4-4 (D)"),
                      told)
        # Each rider's camera went to their own Humvee.
        views = {d["player_id"]: d["args"][0]["unit"] for d in self.e.hooks("client_rpc") if d["method"] == "campaignRide"}
        self.assertEqual(views, {1: "Ride Uzi 4-1", 2: "Ride Uzi 4-1", 3: "Ride Uzi 4 #2-1", 4: "Ride Uzi 4 #2-1"})

    def test_three_players_share_one_humvee(self):
        self.f.aircraft, self.f.slots = 4, {1: "41", 2: "42", 3: "43"}
        self.assertEqual(rides.ride_for(self.f, 3), ("bai2", "Ride Uzi 4", None, "Uzi 4's ride"))
        self.f.slots[4] = "44"
        self.assertEqual(rides.ride_for(self.f, 2)[:3], ("bai2#1", "Ride Uzi 4", frozenset({1, 2})))
        self.assertEqual(rides.ride_for(self.f, 3)[:3], ("bai2#2", "Ride Uzi 4 #2", frozenset({3, 4})))

    async def test_waiting_blue_spectators_ride_by_themselves_once_fly_opens(self):
        await self.s.on_mission()
        self.e.warmap.viewers[1] = Viewer(1, version=24)
        self.e.dcs_players = [{"id": 1, "ucid": "abc", "side": 0, "slot": ""}]
        await self.s.tick()   # still on the slot screen
        self.assertEqual(self.e.hooks("chat_to"), [])
        self.e.dcs_players[0]["side"] = 2
        await self.s.tick()   # blue spectator, too early: told when
        self.assertIn("Your ride to Uzi 4-1 comes at 02:15", self.e.hooks("chat_to")[0]["text"])
        self.assertEqual(self.s.rides.rides, {})
        await self.s.tick()
        self.assertEqual(len(self.e.hooks("chat_to")), 1)   # told once
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        await self.s.tick()
        self.assertIn("To Uzi 4-1 by Humvee", self.e.hooks("chat_to")[-1]["text"])
        await self.settle()
        self.assertEqual(self.e.hooks("force_slot"), [{"player_id": 1, "side": 2, "slot": "41"}])
        n = len(self.e.hooks("force_slot"))
        await self.s.tick()   # boarded once only, not again after getting in
        self.assertEqual(len(self.e.hooks("force_slot")), n)

    def mark(self, idx, text, x, y, change="added"):
        self.s.on_event({"kind": "mark", "change": change, "idx": idx, "text": text, "pos": {"x": x, "y": y}})

    async def test_mapping_ride_starts_with_f10_marks(self):
        await self.s.on_mission()
        self.mark(1, "", 900.0, 300.0)                        # a new mark: no text yet
        self.mark(1, "Ride start", 900.0, 300.0, "changed")   # typed in
        await asyncio.gather(*self.e.tasks)
        self.assertEqual("SERVER: Ride start saved for Base (1 there now). Rides there start at the one nearest "
                         "their jets. You can delete your mark.", self.e.said[-1])
        self.mark(2, "ride start", 1100.0, -300.0)
        saved = json.loads(self.s.rides.starts_path.read_text())
        self.assertEqual([(s["x"], s["y"]) for s in saved["Syria"]["Base"]], [(900.0, 300.0), (1100.0, -300.0)])
        self.mark(1, "ride start, by the ops building", 900.0, 300.0, "changed")   # edited: still one
        self.assertEqual(len(self.s.rides.starts.at("Syria", "Base")), 2)
        self.mark(3, "ride start delete", 1110.0, -290.0)
        self.assertEqual(len(self.s.rides.starts.at("Syria", "Base")), 1)
        self.mark(4, "ride start", 50_000.0, 0.0)
        await asyncio.gather(*self.e.tasks)
        self.assertIn("No airbase within", self.e.said[-1])
        self.mark(5, "SAM here", 900.0, 0.0)                  # other marks: ignored
        self.assertEqual(len(self.s.rides.starts.at("Syria", "Base")), 1)
        await asyncio.gather(*self.e.tasks)
        drawn = self.mission("draw")[-1]
        self.assertEqual((drawn["shape"], drawn["text"]), ("mark", "Ride start (Base, saved)"))

    async def test_the_ride_starts_at_the_mapped_start(self):
        self.s.rides.starts.add("Syria", "blue_ab", rides.Pos(700.0, 20.0))
        self.s.rides.starts.add("Syria", "blue_ab", rides.Pos(5000.0, 0.0))
        await self.s.on_mission()
        self.e.warmap.viewers[1] = Viewer(1, version=24)
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        await self.s.fly(1, "abc", "bai2")
        await self.settle()
        car = self.mission("spawn_group")[0]["group"]["units"][0]
        self.assertEqual((car["x"], car["y"]), (700.0, 20.0))

    async def test_the_start_is_on_the_road_by_the_admin_building(self):
        # Run 33: walls aren't in DCS's object search, so the start is on the building's road, and
        # the ride follows DCS's road route towards the jets before the taxiways.
        calls = []

        async def call(op, data):
            calls.append(data.get("what"))
            w = data.get("what")
            if w == "scenery":
                return {"found": [{"type": "AIRFIELDS_BUILDING_13", "pos": {"x": 600.0, "y": 300.0}}]}
            if w == "road_point":
                p = data["pos"]
                return {"found": True, "pos": {"x": p["x"], "y": p["y"] - 30.0}}
            if w == "road_path":
                return {"points": [data["from"], {"x": 800.0, "y": 270.0}, data["to"]]}
            return {}
        p, what, note, way, road = await rides.find_start(call, None, [rides.Pos(1000.0, 0.0)])
        self.assertTrue(road)
        self.assertEqual((p.x, p.y, what), (600.0, 270.0, "AIRFIELDS_BUILDING_13"))
        self.assertIn("on the road beside", note)
        self.assertEqual([(q.x, q.y) for q in way], [(600.0, 270.0), (800.0, 270.0), (1000.0, -30.0)])
        self.assertNotIn("footprints", calls)   # no grid search needed

    async def test_no_start_on_a_road_nearer_a_hangar_than_the_office(self):
        # Run 57: the road nearest an office was 100 m off it and 60 m from a hangar; the ride
        # started at the hangar. The next admin building with its road beside it is the start.
        async def call(op, data):
            w = data.get("what")
            if w == "scenery":
                return {"found": [{"type": "AIRFIELDS_BUILDING_7", "pos": {"x": 900.0, "y": 300.0}},     # office, near
                                  {"type": "HANGAR_TYPE_1", "pos": {"x": 900.0, "y": 380.0}},
                                  {"type": "AIRFIELDS_BUILDING_13", "pos": {"x": 100.0, "y": 300.0}}]}   # briefing, far
            if w == "road_point":
                p = data["pos"]
                if (p["x"], p["y"]) == (900.0, 300.0):   # the office's road: by the hangar
                    return {"found": True, "pos": {"x": 900.0, "y": 400.0}}
                return {"found": True, "pos": {"x": p["x"], "y": p["y"] - 20.0}}
            if w == "road_path":
                return {"points": [data["from"], data["to"]]}
            return {}
        p, what, note, way, road = await rides.find_start(call, None, [rides.Pos(1000.0, 0.0)])
        ranked = rides.plan_ride.rank_admin((await call("query", {"what": "scenery"}))["found"], None,
                                            [rides.Pos(1000.0, 0.0)])
        self.assertEqual(ranked[0]["type"], "AIRFIELDS_BUILDING_7")   # the office is the better one by distance
        self.assertEqual((what, road), ("AIRFIELDS_BUILDING_13", True))
        self.assertEqual((p.x, p.y), (100.0, 280.0))

    async def test_the_humvee_waits_for_the_ground_bubble(self):
        # Run 67: the base's garrison spawned in the same second as the Humvee, and F7 (newest
        # first) walked its 44 soldiers instead. The Humvee comes after the bubble has caught up.
        class Ground:
            checks = 0
            def settling(self):
                self.checks += 1
                return self.checks <= 3
        self.e.ground = ground = Ground()
        spawned_after = []
        orig = self.e.mission_call
        async def call(op, data):
            if op == "spawn_group" and data["group"]["name"].startswith("Ride"):
                spawned_after.append(ground.checks)
            return await orig(op, data)
        self.e.mission_call = call
        await self.s.on_mission()
        self.e.warmap.viewers[1] = Viewer(1, version=24)
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        await self.s.fly(1, "abc", "bai2")
        await self.settle()
        self.assertEqual(len(spawned_after), 1)
        self.assertGreaterEqual(spawned_after[0], 4)   # not while it was still settling

    async def test_the_way_off_is_along_the_road_beside(self):
        # Run 57: the way off went across the dirt and through things with a road beside it. With a
        # road 60 m off the last stop, it drives there and on along it "On Road" (DCS's driver).
        last = plan_ride.Leg(rides.Pos(200.0, 0.0), [rides.Pos(0.0, 0.0), rides.Pos(200.0, 0.0)], None)

        async def call(op, data):
            if data["what"] == "road_point":
                p = data["pos"]
                return {"found": True, "pos": {"x": p["x"], "y": 60.0}}   # the road: y = 60
            if data["what"] == "road_path":
                return {"points": [data["from"], data["to"]]}
            return {}
        leg = await rides.road_away(call, None, last, [rides.Pos(0.0, -30.0)])
        self.assertEqual(leg.road_from, rides.Pos(0.0, 60.0))
        self.assertEqual(leg.points[0], rides.Pos(0.0, 0.0))
        self.assertTrue(all(abs(p.y - 60.0) < 0.01 for p in leg.points[1:]))   # then along the road
        actions = [w["action"] for w in plan_ride.waypoints(leg.points, 14.0, None, leg.road_from)]
        self.assertEqual(actions[0], "Off Road")
        self.assertEqual(set(actions[1:]), {"On Road"})
        # No road near: the way off as planned.

        async def far(op, data):
            return {"found": True, "pos": {"x": 0.0, "y": 900.0}} if data["what"] == "road_point" else {}
        self.assertIs(await rides.road_away(far, None, last, [rides.Pos(0.0, -30.0)]), last)

    async def test_road_queries_answered_from_dcs_road_file(self):
        # With the roads round the base cached (campaign/roadnet.py), road queries don't go to DCS;
        # everything else still does. Without them, all go to DCS.
        from campaign import roadnet
        road = roadnet.Road(1, "primary", 0, 1, [rides.Pos(0.0, 0.0), rides.Pos(0.0, 1000.0)], {}, [(10, [(11, 900)]), (11, [(10, 900)])])
        base = rides.BaseInfo(None, roads=roadnet.RoadNet([road]))
        call = self.s.rides.road_call(base)
        self.assertEqual(await call("query", {"what": "road_point", "pos": {"x": 30.0, "y": 400.0}}),
                         {"found": True, "pos": {"x": 0.0, "y": 400.0}})
        self.assertFalse([d for src, o, d in self.e.calls if d.get("what") == "road_point"])
        await call("query", {"what": "scenery", "center": {"x": 0, "y": 0}, "radius": 10})
        self.assertTrue([d for src, o, d in self.e.calls if d.get("what") == "scenery"])
        self.assertEqual(self.s.rides.road_call(rides.BaseInfo(None)), self.e.mission_call)

    def test_beside(self):
        office = {"type": "AIRFIELDS_BUILDING_7", "pos": {"x": 0.0, "y": 0.0}}
        hangar = {"type": "HANGAR_TYPE_1", "pos": {"x": 0.0, "y": 140.0}}
        self.assertTrue(rides.plan_ride.beside(rides.Pos(0.0, 30.0), office, [office, hangar]))
        self.assertFalse(rides.plan_ride.beside(rides.Pos(0.0, 100.0), office, [office, hangar]))

    async def test_a_stuck_humvee_is_given_up_on_and_the_ride_goes_on(self):
        self.e.stuck = True
        await self.s.on_mission()
        self.e.warmap.viewers[1] = Viewer(1, version=24)
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        await self.s.fly(1, "abc", "bai2")
        with self.assertLogs("campaign", "WARNING") as logs:
            await self.settle()
        self.assertTrue(any("gave up on Uzi 4-1" in m and "(stuck)" in m for m in logs.output))
        self.assertEqual(len(self.e.hooks("force_slot")), 1)   # put in all the same

    async def test_the_map_is_kept_shut_for_a_ride_on_its_way(self):
        # Run 34: the map opened by itself before the ride. The hello comes before the mission's jets.
        self.e.warmap.ucids[1] = "abc"
        self.e.warmap.ucids[2] = "abc"
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S - 30   # Fly opens in 30 s: coming
        self.s.on_player({"kind": "client_hello", "player_id": 1, "version": 25})
        self.s.on_player({"kind": "client_hello", "player_id": 2, "version": 24})   # too old for it
        await asyncio.gather(*self.e.tasks)
        self.assertEqual(self.e.hooks("client_rpc"), [])   # no jets known yet
        await self.s.on_mission()
        soon = [d for d in self.e.hooks("client_rpc") if d["method"] == "campaignRideSoon"]
        self.assertEqual([(d["player_id"], d["args"]) for d in soon], [(1, [30 + rides.SOON_HOLD_S])])
        # Run 68: told before the taxiways and stand-ins (they took 2 s; the map opened meanwhile)
        order = [(o, d.get("method")) for src, o, d in self.e.calls if o in ("client_rpc", "spawn_static")]
        self.assertEqual(order[0], ("client_rpc", "campaignRideSoon"))
        self.assertIn(("spawn_static", None), order)
        # Run 43: 10 min before Fly, after the mission reload, the map opened all the same. Any ride
        # to come keeps it shut, until Fly opens and SOON_HOLD_S more.
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S - 600
        self.s.on_player({"kind": "client_hello", "player_id": 1, "version": 25})
        await asyncio.gather(*self.e.tasks)
        soon = [d for d in self.e.hooks("client_rpc") if d["method"] == "campaignRideSoon"]
        self.assertEqual(soon[-1]["args"], [600 + rides.SOON_HOLD_S])

    async def test_told_at_hello_when_the_flight_has_its_slot_already(self):
        # Run 68: the client's hello comes once the session mission is loaded, before the mission's
        # own hello (which reads the jets); the map opens 1 s after the player joins blue.
        self.e.warmap.ucids[1] = "abc"
        self.f.slots = {1: "41"}
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S - 30
        self.s.on_player({"kind": "client_hello", "player_id": 1, "version": 25})
        await asyncio.gather(*self.e.tasks)
        soon = [d for d in self.e.hooks("client_rpc") if d["method"] == "campaignRideSoon"]
        self.assertEqual([d["player_id"] for d in soon], [1])

    async def test_a_seat_from_the_save_lets_the_map_open_when_the_mission_hasnt_its_jets(self):
        # 2026-12-07: the save had Pontiac 9's slots from the last session mission; DCS loaded the
        # campaign's own mission. The hold came at hello; the flight went to the AI 6 s later, and
        # the map stayed shut till the hotkey.
        self.e.warmap.ucids[1] = "abc"
        self.f.slots = {1: "41"}
        self.f.client_group = "Uzi 4 BAI (an older mission)"
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S - 30
        self.s.on_player({"kind": "client_hello", "player_id": 1, "version": 25})
        await asyncio.gather(*self.e.tasks)
        await self.s.on_mission()
        await asyncio.gather(*self.e.tasks)
        soon = [d["args"] for d in self.e.hooks("client_rpc") if d["method"] == "campaignRideSoon"]
        self.assertEqual(soon, [[30 + rides.SOON_HOLD_S], [0]])
        self.assertEqual(self.s.rides.held, {})

    async def test_the_road_leads_to_where_it_meets_the_tarmac(self):
        # Run 37: the road point nearest the jets was a dead end short of the paving. Here roads
        # meet the bottom taxiway (y 0) only at x 500; the road nearest the jets ends at (300, -100).
        from campaign import taxinet
        from tests.test_taxinet import SQUARE, P, rn5
        net = taxinet.parse(rn5(SQUARE))
        building, jets = P(500, -400), P(300, -40)
        join = P(500, 3)

        async def call(op, data):
            w = data.get("what")
            if w == "road_point":
                q = rides.Pos(data["pos"]["x"], data["pos"]["y"])
                if rides._dist(q, building) < 1:
                    r = P(500, -380)
                elif rides._dist(q, join) < 30:
                    r = join
                else:
                    r = P(300, -100)   # the dead end
                return {"found": True, "pos": {"x": r.x, "y": r.y}}
            if w == "road_path":
                return {"points": [data["from"], data["to"]]}
            return {}
        rp, way, note = await rides.road_start(call, building, jets, net)
        self.assertEqual((way[-1].x, way[-1].y), (join.x, join.y))
        self.assertIn("where the road meets the tarmac", note)

    async def test_the_road_leads_to_where_it_meets_the_open_apron(self):
        # Run 38: the road met an open apron, 200 m from any taxiway centreline. DCS's paving
        # (its runway surface type) shows the apron, and the road route goes to where it meets it.
        from campaign import taxinet
        from tests.test_taxinet import SQUARE, P, X0, Y0, rn5, apron_rows
        net = taxinet.parse(rn5(SQUARE))
        building, jets = P(500, -500), P(200, -150)
        join = P(200, -205)   # the apron's west edge is y -200
        asked = []

        async def call(op, data):
            w = data.get("what")
            if w == "surface_grid":
                asked.append(data)
                return {"rows": apron_rows(data["x0"] - X0, data["y0"] - Y0, data["nx"], data["ny"])}
            if w == "road_point":
                q = rides.Pos(data["pos"]["x"], data["pos"]["y"])
                r = P(500, -480) if rides._dist(q, building) < 1 else join if rides._dist(q, join) < 30 else P(200, -300)
                return {"found": True, "pos": {"x": r.x, "y": r.y}}
            if w == "road_path":
                return {"points": [data["from"], data["to"]]}
            return {}
        grid = await rides.fetch_paving(call, net, jets, radius=400)
        self.assertEqual(len(grid["rows"]), 161)
        self.assertEqual(len(asked), 4)   # 50 rows a query
        rp, way, note = await rides.road_start(call, building, jets, net)
        self.assertEqual((way[-1].x, way[-1].y), (join.x, join.y))
        self.assertIn("where the road meets the tarmac", note)

    async def test_a_road_passing_near_the_paving_doesnt_meet_it(self):
        # Run 39: a road 23 m from a paved strip counted as meeting the tarmac, and the Humvee
        # crossed the dirt. Here one road runs 20 m off the apron's north end (x 320) and is
        # nearer the jets; another reaches its west edge (y -200). The one that reaches it wins.
        from campaign import ride, taxinet
        from tests.test_taxinet import SQUARE, P, X0, Y0, rn5, apron_rows, APRON_GRID
        net = taxinet.parse(rn5(SQUARE))
        ride.add_paving(net, X0 + APRON_GRID[0], Y0 + APRON_GRID[1], apron_rows(*APRON_GRID))
        building, jets = P(500, -500), P(280, -150)
        near, touch = P(320, -150), P(200, -203)

        async def call(op, data):
            w = data.get("what")
            if w == "road_point":
                q = rides.Pos(data["pos"]["x"], data["pos"]["y"])
                if rides._dist(q, building) < 1:
                    r = P(500, -480)
                elif q.x > X0 + 290:
                    r = near
                elif q.y < Y0 - 180:
                    r = touch
                else:
                    r = P(0, -600)
                return {"found": True, "pos": {"x": r.x, "y": r.y}}
            if w == "road_path":
                return {"points": [data["from"], data["to"]]}
            return {}
        rp, way, note = await rides.road_start(call, building, jets, net)
        self.assertEqual((way[-1].x, way[-1].y), (touch.x, touch.y))

    def test_halted_short_counts_only_near_the_stop(self):
        self.assertLess(rides.halted_near(56), 20)       # Run 39: the 56 m between two jets
        self.assertEqual(rides.halted_near(1500), rides.HALTED_M)
        self.assertEqual(rides.halted_near(10), rides.ARRIVE_M)

    async def test_waiting_players_count_as_at_their_jets(self):
        # Backlog item 48: a player waiting for their ride (or riding it) is an observer at their jet
        # for the bubbles, until their jet is in telemetry, they leave, or the flight takes off.
        await self.s.on_mission()
        self.assertEqual(self.s.rides.waiting_players(), [])          # not connected
        self.e.warmap.ucids[1] = "abc"
        self.assertEqual(self.s.rides.waiting_players(),
                         [{"name": "WAITING Uzi 4-1", "waiting": True, "pos": {"x": 1000.0, "y": 0.0}}])
        data = self.s.rides.inject({"players": [{"name": "someone", "pos": {"x": 5.0, "y": 5.0}}], "groups": []})
        self.assertEqual([p["name"] for p in data["players"]], ["someone", "WAITING Uzi 4-1"])
        # Run 70: in its slot, the flight in DCS, but not (yet) in its jet's telemetry: still counted,
        # whatever's keeping them out of it (no module, the briefing screen, a slow load).
        self.s.rides.slot_of[1] = "41"
        self.f.spawn, self.f.state = SpawnState.SPAWNED, FlightState.TAXI
        self.assertEqual(len(self.s.rides.waiting_players()), 1)
        data = self.s.rides.inject({"players": [{"name": "Uzi 4-1", "pos": {"x": 1000.0, "y": 0.0}}], "groups": []})
        self.assertEqual([p["name"] for p in data["players"]], ["Uzi 4-1"])   # in its jet: that counts instead
        self.f.state = FlightState.ENROUTE                              # taken off
        self.assertEqual(self.s.rides.waiting_players(), [])
        self.s.rides.slot_of[1] = ""
        self.f.spawn, self.f.state = SpawnState.AGGREGATED, FlightState.PLANNED
        self.e.warmap.on_player({"kind": "player_disconnect", "player_id": 1}, lambda c: None)
        self.assertEqual(self.s.rides.waiting_players(), [])          # gone

    async def test_an_old_client_script_goes_straight_in(self):
        await self.s.on_mission()
        self.e.warmap.viewers[1] = Viewer(1, version=23)
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        self.assertEqual(await self.s.fly(1, "abc", "bai2"), "Into Uzi 4-1: BAI, take-off 02:35")
        self.assertEqual(len(self.e.hooks("force_slot")), 1)

    async def test_ride_off_in_settings_goes_straight_in(self):
        self.e.settings.server.ride_to_jet = False
        await self.s.on_mission()
        self.assertEqual(self.mission("spawn_static"), [])
        self.e.warmap.viewers[1] = Viewer(1, version=24)
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        self.assertEqual(await self.s.fly(1, "abc", "bai2"), "Into Uzi 4-1: BAI, take-off 02:35")

    async def test_taking_the_slot_from_the_list_clears_the_stand_ins(self):
        await self.s.on_mission()
        self.s.on_player({"kind": "player_slot", "player_id": 3, "ucid": "abc", "slot": "41", "name": "Viper"})
        await asyncio.gather(*self.e.tasks)
        self.assertEqual(sorted(d["name"] for d in self.mission("remove_static")[2:]),
                         ["Stand-in Uzi 4-1", "Stand-in Uzi 4-2"])

    async def test_stand_ins_go_when_the_flight_goes_to_the_ai(self):
        await self.s.on_mission()
        self.s.release(self.f, "test")
        await asyncio.gather(*self.e.tasks)
        self.assertEqual(len(self.mission("remove_static")), 4)
        self.assertEqual(self.s.rides.jets, {})

    async def test_spawned_flight_gets_no_stand_ins(self):
        self.f.spawn = SpawnState.SPAWNED
        await self.s.on_mission()
        self.assertEqual(self.mission("spawn_static"), [])


class RideChatTests(unittest.TestCase):
    def test_only_the_last_failed_try_is_told(self):
        retry = ("focus: F7 didn't reach the Humvee in 10 presses (camera ...); pressed F11 (command 16); "
                 "pressed all units (command 26); pressed F7 (command 10)")
        last = ("focus: F7 didn't reach the Humvee in 10 presses (camera ...); 4 view keys tried; pressed cycle "
                "forward (command 181); pressed all units (command 26); placing the camera instead; pressed F4 "
                "(command 359)")
        self.assertIsNone(rides.ride_chat(retry))
        self.assertIn("Couldn't get the view onto the Humvee", rides.ride_chat(last))
        self.assertIn("Can't see the Humvee", rides.ride_chat(
            "native: the vehicle isn't in this PC's world objects; placing the camera instead; pressed F4"))
        self.assertIn("look around", rides.ride_chat("focus: mounted at the seat: DCS follows the Humvee"))


if __name__ == "__main__":
    unittest.main()
