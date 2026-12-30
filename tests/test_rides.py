import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from campaign import ride as plan_ride
from campaign import dressing, drive, rides
from campaign.messages import MESSAGES_VERSION
from campaign.model import FlightState, SpawnState
from campaign.seats import FLY_OPEN_S
from campaign.session import Session
from campaign.roster import Viewer
from tests.test_session import FakeEngine
from tests.test_picture import World

FAST = dict(AROUND_M=200.0, NEAR_M=60.0, STUCK_GIVE_UP_S=0.05, STUCK_S=0.02, GATHER_S=0.05, DROP_S=0.01, POS_S=0.001, SPAWN_WAIT_S=0.0, SETTLE_POLL_S=0.001, NEWEST_GAP_S=0.0, PARK_S=0.0, ENTER_S=0.0, CLEAR_POLL_S=0.001,
            CLEAR_WAIT_S=0.005, SPOT_WAIT_S=0.0)


class RideEngine(FakeEngine):
    """The Humvee goes straight to the end of each route it's given."""

    def __init__(self, w):
        super().__init__(w)
        self.car = None
        self.dcs_players = []
        self.stuck = False   # the Humvee never moves
        self.placed = []     # what's parked there: the bridge's footprints
        self.tarmac = "5"    # DCS's surface type, everywhere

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
        elif op == "remove_static":
            self.placed = [o for o in self.placed if o["name"] != data["name"]]
        elif op == "query" and data.get("what") == "surface_grid":   # tarmac as far as the eye can see
            self.calls.append(("mission", op, data))
            return {"rows": [self.tarmac * data["ny"]] * data["nx"]}
        elif op == "query" and data.get("what") == "footprints" and data.get("placed_only"):
            self.calls.append(("mission", op, data))
            return {"found": self.placed}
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
        self.s.rides.served_path = Path(self.tmp.name) / "ride_stands.json"
        # not over the last real ride's replay files in build/rides
        self.debug = mock.patch.multiple(rides, RIDE_DEBUG_PATH=Path(self.tmp.name) / "last_ride.json")
        self.debug.start()
        self.e.airbases = {"Base": {"name": "Base", "pos": {"x": 1000.0, "y": 0.0}, "category": 0},
                           "Far": {"name": "Far", "pos": {"x": 90_000.0, "y": 0.0}, "category": 0}}
        self.e.roster.session = self.s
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

    async def test_taxiways_are_joined_only_where_its_paved(self):
        from campaign.model import Pos
        from campaign.taxinet import Edge, TaxiNet

        def net():
            return TaxiNet([Edge(1, 3, 1, 2, [Pos(-1500, 0), Pos(0, 0)]), Edge(2, 1, 2, 4, [Pos(0, 0), Pos(0, 80)]),
                            Edge(3, 1, 4, 5, [Pos(0, 80), Pos(5, 100), Pos(30, 120), Pos(600, 120)]), Edge(4, 1, 5, 7, [Pos(600, 120), Pos(700, 120)]),
                            Edge(5, 1, 4, 6, [Pos(0, 80), Pos(-5, 100), Pos(-30, 120), Pos(-600, 120)]), Edge(6, 1, 6, 1, [Pos(-600, 120), Pos(-1500, 0)])])
        for tarmac, more in (("1", False), ("5", True)):
            self.e.tarmac = tarmac
            base = self.s.rides.bases["Joined"] = rides.BaseInfo(net())
            await self.s.rides.base_at("Joined")
            self.assertEqual((base.joined, len(base.net.edges) > 6), (True, more))
            n = len(self.e.calls)
            await self.s.rides.base_at("Joined")          # asked once
            self.assertEqual(len(self.e.calls), n)

    async def test_the_stands_are_free_before_the_player_goes_in(self):
        """2026-12-26: DCS parked the jet a mile from its stand. 2026-12-29: it does whenever a crew's cart is
        by the stand, though it calls the stand free: the flight's crews go first."""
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
            await r.getting_in(self.f, 1)
            self.assertEqual(gone, ["c1"])
            await r.clear_stands(self.f)
            self.assertEqual(await r.busy_stands(self.f, r.jets["bai2"]), [])

    async def test_players_board_before_the_extras(self):
        """2026-12-29: a minute as a spectator with nothing said, while every base near got its parked aircraft."""
        done = []
        with mock.patch.object(self.s.rides, "auto_board", mock.AsyncMock(side_effect=lambda *a: done.append("board"))), \
                mock.patch.object(self.s.dressing, "tick", mock.AsyncMock(side_effect=lambda: done.append("dress"))):
            await self.s.tick()
        self.assertEqual(done, ["board", "dress"])

    async def test_parked_aircraft_come_a_squadron_at_a_time(self):
        import copy
        d, sqs = self.s.dressing, self.w.state.squadrons
        first = next(iter(sqs.values()))
        sqs["far"] = copy.deepcopy(first)
        sqs["far"].id, sqs["far"].base_id = "far", "Far"
        for k in [k for k in sqs if k not in ("far", first.id)]:
            del sqs[k]
        from campaign.model import Pos
        self.e.airbase_pos = lambda n: Pos(0, 5000) if n == "Far" else Pos(0, 0)
        self.e.dcs_airbase = lambda b: b
        self.e.settings.server.parked_nm, self.e.settings.server.parked_aircraft = 20, 4
        d.lines, added = {}, []
        async def add(sq_id, *a, **k):
            added.append(sq_id)
            d.lines[sq_id] = mock.Mock(airbase=sqs[sq_id].base_id, active=True, crew=False)
        with mock.patch.object(d, "add_line", add), mock.patch.object(d, "players_near", lambda: [mock.Mock()]), \
                mock.patch.object(type(d), "cap", 4), mock.patch("campaign.dressing.nearest", lambda p, _: p.y):
            await d.near()
            self.assertEqual(added, [first.id])          # the nearest
            await d.near()
            self.assertEqual(added, [first.id, "far"])

    async def test_off_its_line_it_is_told_the_way_again(self):
        from campaign.model import Pos
        from campaign.ride import Leg
        r = rides.Ride("bai2", "Ride test", key="k", label="The ride", boarding=False)
        at = iter([Pos(0, 0), Pos(50, 12), Pos(60, 3), Pos(100, 0)])
        async def send_pos(_):
            p = next(at)
            return {"pos": {"x": p.x, "y": p.y}}
        told = []
        async def retry(op, data, **_):
            told.append(data["points"])
        with mock.patch.object(self.s.rides, "send_pos", send_pos), mock.patch.object(self.s.rides, "retry", retry), \
                mock.patch.object(rides, "STRAY_S", 0.0):
            self.assertTrue(await self.s.rides.drive_leg(r, Leg(Pos(100, 0), [Pos(0, 0), Pos(100, 0)], None), "away", 10.0))
        self.assertEqual([(w[0]["x"], w[0]["y"], w[-1]["x"], w[-1]["y"]) for w in told], [(50, 12, 100, 0)])

    async def test_it_is_not_told_over_and_over(self):
        """2026-12-29: told every 4 s, it crept round through the player's jet."""
        from campaign.model import Pos
        from campaign.ride import Leg
        r = rides.Ride("bai2", "Ride test", key="k", label="The ride", boarding=False)
        at = iter([Pos(x, 12) for x in range(0, 60, 2)] + [Pos(100, 0)])
        async def send_pos(_):
            p = next(at)
            return {"pos": {"x": p.x, "y": p.y}}
        for again, n in ((12.0, 1), (0.0, rides.STRAY_TIMES)):
            at = iter([Pos(x, 12) for x in range(0, 60, 2)] + [Pos(100, 0)])
            with mock.patch.object(self.s.rides, "send_pos", send_pos), mock.patch.object(self.s.rides, "retry", mock.AsyncMock()) as told, \
                    mock.patch.object(rides, "STRAY_S", 0.0), mock.patch.object(rides, "STRAY_AGAIN_S", again), \
                    mock.patch.object(rides, "POS_S", 0.0):
                self.assertTrue(await self.s.rides.drive_leg(r, Leg(Pos(100, 0), [Pos(0, 0), Pos(100, 0)], None), "away", 10.0))
            self.assertEqual(told.await_count, n)

    async def test_taken_away_before_it_hits_a_jet_with_someone_in_it(self):
        from campaign.model import Pos
        from campaign.ride import Leg
        await self.s.on_mission()
        jet = self.s.rides.jets["bai2"][0]
        r = rides.Ride("bai2", "Ride test", key="k", label="The ride", boarding=False)
        leg = Leg(Pos(jet.pos.x + 100, jet.pos.y), [Pos(jet.pos.x + 15, jet.pos.y), Pos(jet.pos.x + 100, jet.pos.y)], None)
        async def send_pos(_):
            return {"pos": {"x": jet.pos.x + 11, "y": jet.pos.y}}
        with mock.patch.object(self.s.rides, "send_pos", send_pos):
            self.assertFalse(await self.s.rides.drive_leg(r, leg, "away", 10.0, None, [jet]))

    async def test_a_jet_parked_elsewhere_is_reported(self):
        await self.s.on_mission()
        jet, plain = self.s.rides.jets["bai2"][0], self.e.mission_call
        for off, said in ((2.0, 0), (26.0, 1), (1815.0, 1)):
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
        self.e.roster.viewers[1] = Viewer(1, version=24)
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
        self.e.roster.viewers[1] = Viewer(1, version=MESSAGES_VERSION)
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
            self.e.roster.viewers[pid] = Viewer(pid, version=24)
            self.e.roster.pilots[ucid] = ucid.upper()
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
        self.e.roster.viewers[1] = Viewer(1, version=24)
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
        self.e.roster.viewers[1] = Viewer(1, version=24)
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        await self.s.fly(1, "abc", "bai2")
        await self.settle()
        car = self.mission("spawn_group")[0]["group"]["units"][0]
        self.assertEqual((car["x"], car["y"]), (700.0, 20.0))

    async def ride(self):
        self.e.roster.viewers[1] = Viewer(1, version=24)
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        await self.s.fly(1, "abc", "bai2")
        await self.settle()

    def legs(self):
        return [[rides.Pos(p["x"], p["y"]) for p in d["points"]] for d in self.mission("set_route") if d["group"] == "Ride Uzi 4"]

    async def test_no_tarmac_no_ride(self):
        self.e.tarmac = "1"      # open ground all round: never across it
        await self.s.on_mission()
        await self.ride()
        self.assertEqual((self.legs(), self.mission("spawn_group")), ([], []))
        self.assertEqual(self.e.hooks("force_slot"), [{"player_id": 1, "side": 2, "slot": "41"}])

    async def test_round_what_is_parked_there(self):
        self.s.rides.starts.add("Syria", "blue_ab", rides.Pos(1300.0, 0.0))
        truck = rides.Pos(1150.0, 0.0)
        self.e.placed = [{"name": "st_truck", "type": "truck", "pos": {"x": 1150.0, "y": 0.0},
                          "box": [{"x": 1150 + a, "y": b} for a, b in ((-4, -2), (4, -2), (4, 2), (-4, 2))]}]
        await self.s.on_mission()
        await self.ride()
        for leg in self.legs():
            self.assertGreater(plan_ride.off_way(truck, leg), 4)
            for jet in (rides.Pos(1000.0, 0.0), rides.Pos(1000.0, 40.0)):
                self.assertGreater(plan_ride.off_way(jet, leg), 9)

    async def test_round_a_wall_dcs_doesnt_tell_of(self):
        self.s.rides.theatre = "Syria"
        self.s.rides.starts.add("Syria", "blue_ab", rides.Pos(1300.0, 0.0))
        wall = plan_ride.Footprint(rides.Pos(1150.0, 0.0), [rides.Pos(1150 + a, b) for a, b in ((-1, -60), (1, -60), (1, 60), (-1, 60))], type="wall")
        with mock.patch.object(rides.scene, "near", return_value=[wall]) as near:
            await self.s.on_mission()
            await self.ride()
        self.assertTrue(near.called and self.legs())
        for leg in self.legs():
            for a, b in zip(leg, leg[1:]):
                for k in range(11):
                    self.assertGreater(wall.distance(rides.Pos(a.x + (b.x - a.x) * k / 10, a.y + (b.y - a.y) * k / 10)), 1.5)

    async def test_stands_with_a_proper_start_asked_once(self):
        r = self.s.rides
        r.theatre, r.served_path = "Syria", Path(self.tmp.name) / "stands.json"
        spots = [{"term": t, "type": 104, "pos": {"x": 1000.0, "y": 40.0 * t}} for t in range(4)]
        office = drive.Start(rides.Pos(1100.0, 0.0), "AIRFIELDS_BUILDING_2", 500.0)
        with mock.patch.object(r, "_start_places", mock.AsyncMock(return_value=[office])), \
                mock.patch.object(drive, "reached", return_value={1, 2}) as reached:
            self.assertEqual(await r.with_a_start("Base", 2, spots[:1], spots), ([], spots[1:3]))
            self.assertEqual(await r.with_a_start("Base", 3, spots), (spots,))       # too few of them: any
            r.served = None                                                           # the server started again
            self.assertEqual(await r.with_a_start("Base", 2, spots), (spots[1:3],))
            self.assertEqual(reached.call_count, 1)
            r.starts.add("Syria", "Base", rides.Pos(900.0, 0.0))                      # another start marked
            await r.with_a_start("Base", 2, spots)
            self.assertEqual(reached.call_count, 2)
        with mock.patch.object(r, "_start_places", mock.AsyncMock(side_effect=rides.BridgeError("mission"))), \
                self.assertLogs("campaign", "WARNING"):
            self.assertEqual(await r.with_a_start("Elsewhere", 2, spots), (spots,))   # it can't be told

    async def test_the_way_is_on_the_f10_map_while_it_drives(self):
        await self.s.on_mission()
        await self.ride()
        lines = self.mission("draw_batch")[0]["items"]
        self.assertEqual({(x["audience"], x["shape"]) for x in lines}, {("coalition:blue", "line")})
        self.assertEqual((lines[0]["from"]["x"], lines[0]["from"]["y"]), (self.legs()[0][0].x, self.legs()[0][0].y))
        self.assertEqual({tuple(x["color"]) for x in lines}, {tuple(rides.WAY_COLOUR), tuple(rides.OFF_COLOUR)})
        self.assertEqual({i for d in self.mission("undraw") for i in d["ids"]} & {x["id"] for x in lines}, {x["id"] for x in lines})
        self.assertEqual(self.s.rides.ways, {})

    async def test_something_parked_in_the_way_after_it_was_planned(self):
        self.s.rides.starts.add("Syria", "blue_ab", rides.Pos(1300.0, 0.0))
        await self.s.on_mission()
        plain = self.s.rides.still_clear

        async def then(*a):
            self.e.placed = [{"name": "st_late", "type": "truck", "pos": {"x": 1150.0, "y": 5.0}},
                             {"name": "Ride Uzi 4-1", "type": "Hummer", "pos": {"x": 1300.0, "y": 0.0}}]      # itself: not in its own way
            return await plain(*a)
        with mock.patch.object(self.s.rides, "still_clear", then), mock.patch.dict(plan_ride.NO_BOX_M, {"truck": 30.0}):
            await self.ride()
        self.assertGreater(plan_ride.off_way(rides.Pos(1150.0, 5.0), self.legs()[0]), 30)
        self.assertEqual(self.e.hooks("force_slot"), [{"player_id": 1, "side": 2, "slot": "41"}])

    async def test_our_own_kit_goes_if_theres_no_other_way(self):
        await self.s.on_mission()
        d = self.s.dressing = dressing.Dressing(self.e, self.s.rides)
        self.e.session = self.s
        d.crews["crew_x"] = dressing.Crew(["st_cart", "st_ladder"], rides.Pos(1000.0, 0.0))
        self.e.placed = [{"name": n, "type": n, "pos": {"x": 1000.0, "y": y}} for n, y in (("st_cart", 0.0), ("st_ladder", 900.0))]
        with mock.patch.dict(plan_ride.NO_BOX_M, {"cart": 120.0}):     # all round both jets
            await self.ride()
        self.assertEqual(d.crews["crew_x"].names, ["st_ladder"])
        self.assertIn({"name": "st_cart"}, self.mission("remove_static"))
        self.assertTrue(self.legs())

    async def test_the_humvee_waits_for_the_ground_bubble(self):
        # Run 67: the base's garrison spawned in the same second as the Humvee, and F7 (newest
        # first) walked its 44 soldiers instead. The Humvee comes after the bubble has caught up.
        class Ground:
            checks = 0
            def settling(self):
                self.checks += 1
                return self.checks <= 3
            def hold(self, seconds):
                held.append((self.checks, seconds, len(spawned_after)))
        self.e.ground = ground = Ground()
        spawned_after, held = [], []
        orig = self.e.mission_call
        async def call(op, data):
            if op == "spawn_group" and data["group"]["name"].startswith("Ride"):
                spawned_after.append(ground.checks)
            return await orig(op, data)
        self.e.mission_call = call
        await self.s.on_mission()
        self.e.roster.viewers[1] = Viewer(1, version=24)
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        await self.s.fly(1, "abc", "bai2")
        await self.settle()
        self.assertEqual(len(spawned_after), 1)
        self.assertGreaterEqual(spawned_after[0], 4)   # not while it was still settling
        self.assertEqual([(s, n) for _, s, n in held], [(rides.NEWEST_S, 0)])    # and nothing comes after it, from before it's out

    async def test_a_stuck_humvee_is_given_up_on_and_the_ride_goes_on(self):
        self.e.stuck = True
        await self.s.on_mission()
        self.e.roster.viewers[1] = Viewer(1, version=24)
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        await self.s.fly(1, "abc", "bai2")
        with self.assertLogs("campaign", "WARNING") as logs:
            await self.settle()
        self.assertTrue(any("gave up on Uzi 4-1" in m and "(stuck)" in m for m in logs.output))
        self.assertEqual(len(self.e.hooks("force_slot")), 1)   # put in all the same

    async def test_the_map_is_kept_shut_for_a_ride_on_its_way(self):
        # Run 34: the map opened by itself before the ride. The hello comes before the mission's jets.
        self.e.roster.ucids[1] = "abc"
        self.e.roster.ucids[2] = "abc"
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
        self.e.roster.ucids[1] = "abc"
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
        self.e.roster.ucids[1] = "abc"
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

    def test_halted_short_counts_only_near_the_stop(self):
        self.assertLess(rides.halted_near(56), 20)       # Run 39: the 56 m between two jets
        self.assertEqual(rides.halted_near(1500), rides.HALTED_M)
        self.assertEqual(rides.halted_near(10), rides.ARRIVE_M)

    async def test_waiting_players_count_as_at_their_jets(self):
        # Backlog item 48: a player waiting for their ride (or riding it) is an observer at their jet
        # for the bubbles, until their jet is in telemetry, they leave, or the flight takes off.
        await self.s.on_mission()
        self.assertEqual(self.s.rides.waiting_players(), [])          # not connected
        self.e.roster.ucids[1] = "abc"
        self.assertEqual(self.s.rides.waiting_players(),
                         [{"name": "WAITING Uzi 4-1", "waiting": True, "pos": {"x": 1000.0, "y": 0.0}, "early": True}])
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
        self.e.roster.on_player({"kind": "player_disconnect", "player_id": 1}, lambda c: None)
        self.assertEqual(self.s.rides.waiting_players(), [])          # gone

    async def test_an_old_client_script_goes_straight_in(self):
        await self.s.on_mission()
        self.e.roster.viewers[1] = Viewer(1, version=23)
        self.w.state.clock = self.f.takeoff_time - FLY_OPEN_S
        self.assertEqual(await self.s.fly(1, "abc", "bai2"), "Into Uzi 4-1: BAI, take-off 02:35")
        self.assertEqual(len(self.e.hooks("force_slot")), 1)

    async def test_ride_off_in_settings_goes_straight_in(self):
        self.e.settings.server.ride_to_jet = False
        await self.s.on_mission()
        self.assertEqual(self.mission("spawn_static"), [])
        self.e.roster.viewers[1] = Viewer(1, version=24)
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
