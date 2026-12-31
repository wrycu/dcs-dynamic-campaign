"""The ride back from the jet to the briefing room (campaign/ride_home.py, backlog item 70)."""
import asyncio
import math
from unittest import mock

from campaign import ride as plan_ride, ride_home as rh
from campaign.model import Pos, Side
from campaign.roster import Viewer
from tests import test_rides as tr


class RideHomeTests(tr.unittest.IsolatedAsyncioTestCase):
    """Uzi 4-1 shut down at (1000, 0), its player (1) in it; the room is slot 4."""
    tearDown = tr.RideTests.tearDown
    mission = tr.RideTests.mission

    async def settle(self):
        """The rides over, and each one's own task too: it lets go of the map after its ride is off the list."""
        tasks = [h.task for h in self.homes.homes.values() if h.task is not None]
        await tr.RideTests.settle(self)
        tasks += [t for t in asyncio.all_tasks() if t.get_coro().__name__ in ("_home", "_fetch", "_gone")]
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 2)

    def setUp(self):
        tr.RideTests.setUp(self)
        p = mock.patch.multiple(rh, SETTLE_S=0.01, ROOM_S=0.0, POS_S=0.001, SPAWN_WAIT_S=0.0, CLEAR_S=0.0, FETCH_WAIT_S=0.0, OUT_WAIT_S=0.0)
        p.start()
        self.addCleanup(p.stop)
        self.e.roster.viewers[1] = Viewer(1, version=57)
        self.e.roster.ucids[1] = "abc"
        self.s.rides.hellos[1] = 49
        self.s.room.slot = "4"
        self.s.room.send = mock.AsyncMock()
        self.s.room.measure = mock.AsyncMock()
        self.homes = self.s.homes
        self.e.players = [{"name": "Uzi 4-1"}]
        self.slot = "41"
        plain = self.e.hooks_call

        async def hooks(op, data):
            if op == "force_slot" and self.e.force_ok:
                self.slot = data["slot"]
            self.e.dcs_players = [{"id": 1, "slot": self.slot, "side": 2}]
            return await plain(op, data)
        self.e.hooks_call = self.s.rides.e.hooks_call = hooks

        self.s.rides.theatre = "Syria"
        self.s.rides.starts.add("Syria", "Base", Pos(1000.0, -400.0))

    def ready(self, unit="Uzi 4-1", ucid="abc"):
        return self.homes.ready(unit, "Uzi 4 BAI", ucid, "FA-18C_hornet", Pos(1000.0, 0.0), 0.0, "Base", Side.BLUE)

    async def there(self):
        for _ in range(200):
            await asyncio.sleep(0.002)
            if all(h.task.done() for h in self.homes.homes.values()):
                return
        self.fail("it never got there")

    async def put_down(self):
        """The Humvee's planned its way, and is there."""
        for _ in range(1000):
            if self.cars():
                return
            await asyncio.sleep(0.002)
        self.fail("no Humvee")

    def rpc(self, method):
        return [d["args"] for d in self.e.hooks("client_rpc") if d["method"] == method]

    def cars(self):
        return [d["group"]["units"][0] for d in self.mission("spawn_group") if d["group"]["name"] == "Ride home Uzi 4-1"]

    async def test_out_to_the_jet_and_back_to_the_room(self):
        self.assertTrue(self.ready())
        await self.there()
        (car,) = self.cars()
        self.assertEqual((car["x"], car["y"]), (1000.0, -400.0))
        self.assertLess(math.hypot(self.e.car[0] - 1000, self.e.car[1]), 40)        # by its nose
        self.assertEqual(self.rpc("campaignRideSoon"), [[rh.MAP_SHUT_S]])           # the map stays shut as they get out
        menu = self.mission("menu")[-1]
        self.assertEqual((menu["audience"], menu["items"][0]["key"]), ("group:Uzi 4 BAI", "home:Uzi 4-1"))
        self.assertEqual(self.rpc("campaignRide"), [])
        by_jet = self.e.car
        self.s.on_event({"kind": "menu_select", "key": "home:Uzi 4-1", "group": "Uzi 4 BAI"})
        await self.settle()
        again = self.cars()[1]
        self.assertAlmostEqual(math.dist((again["x"], again["y"]), by_jet), 0.0, delta=1)
        self.assertLess(math.cos(again["heading"] - math.radians(270)), 1.01)
        (spec,) = self.rpc("campaignRide")[0]
        self.assertEqual((spec["unit"], spec["home"], spec["in_jet"]), ("Ride home Uzi 4-1-1", True, True))
        last = [d for d in self.mission("set_route") if d["group"] == "Ride home Uzi 4-1"][-1]["points"][-1]
        self.assertEqual((last["x"], last["y"]), (1000.0, -400.0))
        self.assertEqual([d["slot"] for d in self.e.hooks("force_slot")], ["", "4"])
        self.assertEqual(self.rpc("campaignRideStop"), [])
        self.assertEqual(self.rpc("campaignRideSoon")[-1], [0])
        self.assertEqual((self.homes.homes, self.s.rides.rides), ({}, {}))
        self.assertNotIn("Ride home Uzi 4-1", self.e.cars)

    async def test_room_in_the_chat_is_the_ride(self):
        self.ready()
        await self.there()
        await self.s.room.enter(1)
        await self.settle()
        self.assertEqual(len(self.rpc("campaignRide")), 1)
        self.assertEqual(self.slot, "4")

    def sent(self, way_in, **kw):
        """Landed, its stand (1000, 0) facing north; ``way_in``: how it taxis there."""
        return self.homes.send("Uzi 4-1", "Uzi 4 BAI", "abc", "FA-18C_hornet", Pos(1000.0, 0.0), 0.0, "Base", Side.BLUE, way_in, **kw)

    async def waiting(self):
        """The Humvee's where it waits for the jet."""
        h = self.homes.homes["Uzi 4-1"]
        for _ in range(300):
            await asyncio.sleep(0.002)
            if (h.waits or h.held_m) and math.dist(self.e.car, self.was) < 0.1:
                return h
            self.was = self.e.car
        self.fail("it isn't waiting")

    async def test_sent_at_landing_it_waits_beside_the_stand(self):
        self.was = (0, 0)
        way = [Pos(9000.0, 3000.0), Pos(1100.0, 3000.0), Pos(1100.0, 0.0), Pos(1000.0, 0.0)]     # a long taxi, in from the north
        self.assertTrue(self.sent(way))
        h = await self.waiting()
        self.assertGreaterEqual(plan_ride.off_way(Pos(*self.e.car), way), plan_ride.WAY_IN_M - 6)
        self.assertLess(math.dist(self.e.car, (1015, 0)), 60)
        # Nothing for the player yet: no menu, no ride, the map as always.
        self.assertEqual((self.mission("menu"), self.homes.ask(1), self.rpc("campaignRideSoon"), h.there), ([], False, [], False))
        self.homes.stopped("Uzi 4-1", Pos(1001.0, 0.0), 0.0)
        await self.there()
        self.assertTrue(h.there)
        self.assertLess(math.dist(self.e.car, (1015, 0)), 8)       # up to the nose
        await self.homes.tick()
        self.assertFalse(h.boarded)                                # not till it's shut down
        self.assertTrue(self.ready())
        await self.homes.tick()
        self.assertFalse(h.boarded)                                # a moment for the last switches
        with mock.patch.object(rh, "BOARD_S", 0.0):
            await self.homes.tick()
        await self.settle()
        self.assertEqual((self.slot, self.homes.homes, len(self.cars())), ("4", {}, 2))

    async def test_a_jet_that_could_meet_it_keeps_it_clear(self):
        self.was = (0, 0)
        self.sent([Pos(1000.0, -200.0), Pos(1000.0, 0.0)])         # up the Humvee's own way, and close
        h = await self.waiting()
        self.assertIsNone(h.waits)
        self.assertLess(self.e.car[1], -200 - plan_ride.WAY_IN_M + 6)
        self.ready()                                               # stopped and shut down
        await self.there()
        self.assertLess(math.dist(self.e.car, (1015, 0)), 40)

    async def test_parked_somewhere_else(self):
        self.was = (0, 0)
        self.sent([Pos(9000.0, 3000.0), Pos(1100.0, 3000.0), Pos(1100.0, 0.0), Pos(1000.0, 0.0)])
        await self.waiting()
        self.homes.ready("Uzi 4-1", "Uzi 4 BAI", "abc", "FA-18C_hornet", Pos(1300.0, 200.0), 0.0, "Base", Side.BLUE)
        await self.there()
        self.assertLess(math.dist(self.e.car, (1315, 200)), 40)

    WAY = [Pos(9000.0, 3000.0), Pos(1100.0, 3000.0), Pos(1100.0, 0.0), Pos(1000.0, 0.0)]

    async def test_the_jet_parks_the_other_way_round(self):
        """2026-12-30: the Humvee turned round through the jet, with its pilot in it."""
        self.was = (0, 0)
        self.sent(self.WAY)
        h = await self.waiting()
        n = len(self.mission("set_route"))
        self.homes.stopped("Uzi 4-1", Pos(1000.0, 0.0), math.pi)
        await self.there()
        self.assertTrue(h.there)
        jet = tr.drive.jet_outline(Pos(1000.0, 0.0), math.pi)
        for d in self.mission("set_route")[n:]:
            pts = [Pos(p["x"], p["y"]) for p in d["points"]]
            self.assertGreater(min(jet.distance(p) for p in pts), 2.0)
            self.assertLessEqual(max(p["speed"] for p in d["points"]), rh.BY_JET_MS)       # somebody's in it
        self.assertLess(math.dist(self.e.car, (985, 0)), 25)
        self.assertLess(math.dist((h.back.points[0].x, h.back.points[0].y), self.e.car), 2)

    async def test_no_room_to_turn_it_stays_where_it_waits(self):
        self.was = (0, 0)
        self.sent(self.WAY)
        h = await self.waiting()
        n, at = len(self.mission("set_route")), self.e.car
        with mock.patch.object(rh.drive, "turn_round", return_value=None):
            self.homes.stopped("Uzi 4-1", Pos(1000.0, 0.0), 0.0)
            await self.there()
        self.assertEqual((h.there, len(self.mission("set_route")), self.e.car), (True, n, at))
        self.ready()
        self.homes.ask(1)
        await self.settle()
        again = self.cars()[-1]
        self.assertLess(math.dist((again["x"], again["y"]), at), 2)        # its pilot gets in there
        self.assertEqual(self.slot, "4")

    async def test_out_of_the_jet_before_its_parked(self):
        self.was = (0, 0)
        self.sent([Pos(9000.0, 3000.0), Pos(1100.0, 3000.0), Pos(1100.0, 0.0), Pos(1000.0, 0.0)])
        await self.waiting()
        self.homes.on_player({"kind": "player_slot", "player_id": 1, "slot": ""})
        await self.settle()
        self.assertEqual((self.homes.homes, self.rpc("campaignRide")), ({}, []))
        self.assertNotIn("Ride home Uzi 4-1", self.e.cars)

    async def riding(self):
        """On the way, the Humvee held where it is."""
        self.ready()
        await self.there()
        self.e.stuck = True
        self.assertTrue(self.homes.ask(1))
        for _ in range(100):
            await asyncio.sleep(0.002)
            if self.rpc("campaignRide"):
                break
        await asyncio.sleep(0.03)
        return self.homes.homes["Uzi 4-1"]

    async def test_the_jet_stays_till_theyre_at_the_room(self):
        with mock.patch.multiple(tr.rides, STUCK_GIVE_UP_S=9.0, STUCK_S=9.0):
            await self.riding()
            self.assertEqual((self.slot, self.e.hooks("force_slot")), ("41", []))
            await self.s.room.enter(1)                 # -room on the way: straight there
            await self.settle()
        self.assertEqual([d["slot"] for d in self.e.hooks("force_slot")], ["", "4"])
        self.assertEqual((self.slot, self.homes.homes, self.s.rides.rides), ("4", {}, {}))

    async def test_spectators_picked_on_the_way(self):
        with mock.patch.multiple(tr.rides, STUCK_GIVE_UP_S=9.0, STUCK_S=9.0):
            await self.riding()
            self.slot = ""
            self.homes.on_player({"kind": "player_slot", "player_id": 1, "slot": ""})
            await self.settle()
        self.assertEqual((self.slot, self.homes.homes), ("4", {}))

    async def test_dcs_wont_let_them_out(self):
        with mock.patch.multiple(tr.rides, STUCK_GIVE_UP_S=9.0, STUCK_S=9.0):
            await self.riding()
            self.e.force_ok = False
            self.homes.ask(1)
            await self.settle()
        self.assertEqual(self.slot, "41")
        self.assertEqual(self.rpc("campaignRideStop"), [["DCS kept them in the jet"]])
        self.assertEqual((self.homes.homes, self.s.rides.rides), ({}, {}))

    async def test_an_older_client_script_leaves_the_jet_first(self):
        p = mock.patch.object(rh, "IN_JET_VERSION", 58)   # every script with the room is newer than the real one
        p.start()
        self.addCleanup(p.stop)
        self.ready()
        await self.there()
        self.homes.ask(1)
        for _ in range(100):
            await asyncio.sleep(0.002)
            if self.rpc("campaignRide"):
                break
        self.assertFalse(self.rpc("campaignRide")[0][0]["in_jet"])
        await self.settle()
        self.assertEqual(self.slot, "4")

    async def test_out_before_its_there(self):
        self.e.stuck = True
        self.ready()
        await asyncio.sleep(0.005)
        self.e.stuck = False
        self.slot = ""
        self.homes.on_player({"kind": "player_slot", "player_id": 1, "slot": ""})
        await self.settle()
        x = self.cars()[-1]
        self.assertLess(math.hypot(x["x"] - 1000, x["y"]), 40)      # it's by the jet all the same
        self.assertEqual(self.slot, "4")

    async def test_out_without_a_word_from_the_hooks(self):
        self.ready()
        await self.there()
        self.e.players, self.slot = [], ""
        await self.homes.tick()
        await self.settle()
        self.assertEqual(self.slot, "4")

    async def test_a_route_dcs_dropped_is_given_again(self):
        # Home test, 2026-12-28: the Humvee never moved from where it was put down.
        self.e.stuck = True
        with mock.patch.multiple(tr.rides, STUCK_GIVE_UP_S=5.0, STUCK_S=5.0), mock.patch.object(rh, "NUDGE_S", 0.02):
            self.ready()
            await self.put_down()
            self.assertLess(self.e.car[1], -300)
            for _ in range(200):          # stuck till it's been told again
                if len(self.mission("set_route")) >= 2:
                    break
                await asyncio.sleep(0.01)
            self.e.stuck = False
            await self.there()
        self.assertLess(math.hypot(self.e.car[0] - 1000, self.e.car[1]), 40)
        self.assertGreaterEqual(len(self.mission("set_route")), 2)

    async def test_the_route_waits_till_the_humvee_is_there(self):
        with mock.patch.object(rh, "FETCH_WAIT_S", 0.05):
            self.ready()
            await self.put_down()
            self.assertEqual((len(self.cars()), self.mission("set_route")), (1, []))
            await self.there()
        self.assertTrue(self.mission("set_route"))

    async def test_another_jet_instead(self):
        self.ready()
        await self.there()
        self.s.on_player({"kind": "player_slot", "player_id": 1, "slot": "77"})
        await self.settle()
        self.assertEqual((self.homes.homes, self.rpc("campaignRide")), ({}, []))
        self.assertNotIn("Ride home Uzi 4-1", self.e.cars)
        self.assertEqual(self.e.hooks("force_slot"), [])

    async def test_no_way_there_straight_to_the_room(self):
        async def none(*a):
            raise ValueError("no start")
        self.s.rides.route = none
        self.ready()
        await self.there()
        self.assertTrue(self.homes.ask(1))
        await self.settle()
        self.assertEqual(self.slot, "4")

    async def test_the_field_stays_alive_round_the_rider(self):
        self.ready()
        await self.there()
        self.assertEqual(self.s.rides.waiting_players(), [])        # they're in their jet: they count themselves
        h = self.homes.homes["Uzi 4-1"]
        h.boarded = True
        (p,) = self.s.rides.waiting_players()
        self.assertLess(math.hypot(p["pos"]["x"] - 1000, p["pos"]["y"]), 40)
        h.boarded = False
        self.homes.call_off(h, "test")
        await self.settle()

    async def test_nobody_without_the_room_or_the_script(self):
        self.s.room.slot = None
        self.assertFalse(self.ready())
        self.s.room.slot = "4"
        self.assertFalse(self.ready(ucid="else"))
        self.assertFalse(self.homes.ask(1))

    def test_the_way_back(self):
        a, b, c = Pos(0, 0), Pos(100, 0), Pos(100, 50)
        back = rh.reversed_leg(plan_ride.Leg(c, [a, b, c], 0))
        self.assertEqual((back.points, back.to, back.jet), ([c, b, a], a, None))


if __name__ == "__main__":
    tr.unittest.main()
