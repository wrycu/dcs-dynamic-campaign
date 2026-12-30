"""Players' jets home again (campaign/arrivals.py, backlog item 70)."""
import math
import unittest
from types import SimpleNamespace
from unittest import mock

from campaign import arrivals as ar
from campaign.air import _Live
from campaign.bubble import Observer
from campaign.model import AirframeState, FlightState, Pos, SpawnState
from campaign.rides import BaseInfo
from campaign.taxinet import Edge, TaxiNet
from tests import test_dressing as td


def way(*pts):
    return [Pos(float(x), float(y)) for x, y in pts]


class WordsTests(unittest.TestCase):
    def test_turns_with_their_distances(self):
        w = way((0, 0), (300, 0), (300, 600), (900, 600), (900, 640))    # north, right, left, right into the stand
        self.assertEqual(ar.directions(w, 0.0), ("right after 1,000 ft, left after 2,000 ft, right after 2,000 ft into your parking", 0.0))

    def test_a_curve_of_short_pieces_is_one_turn(self):
        bend = [(200 + 60 * math.sin(a), 60 - 60 * math.cos(a)) for a in (i * math.pi / 16 for i in range(9))]
        w = way((0, 0), *bend, (260, 500))
        self.assertEqual(len(ar.turns(w)[0]), 1)
        self.assertIn("right after", ar.directions(w, 0.0)[0])

    def test_a_wiggle_isnt_told(self):
        w = way((0, 0), (300, 0), (330, 11), (900, 11))
        self.assertEqual(ar.directions(w, 0.0)[0], "ahead 3,000 ft to your parking")

    def test_the_first_turn_is_from_the_way_the_jet_faces(self):
        w = way((0, 0), (900, 0))
        self.assertTrue(ar.directions(w, 90.0)[0].startswith("left, then"))
        self.assertTrue(ar.directions(w, 180.0)[0].startswith("it's behind you, turn round"))

    def test_a_jet_faces_the_way_it_came_in(self):
        self.assertAlmostEqual(ar.heading_in(way((0, 0), (300, 0), (300, 50)), 0.0), math.pi / 2)
        self.assertEqual(ar.heading_in(way((300, 50), (300, 50)), 1.5), 1.5)

    def test_a_taxiway_that_goes_round(self):
        net = TaxiNet([Edge(1, 1, 1, 2, way((0, 0), (200, 0), (200, -600))), Edge(2, 1, 2, 3, way((200, -600), (260, -600))),
                       Edge(3, 1, 2, 4, way((200, -600), (200, -900)))])
        self.assertTrue(ar.directions(net.route(Pos(0, 0), Pos(260, -600)), 0.0, net=net, lead=True)[0]
                        .startswith("follow the taxiway round to the left, then right after 2,600 ft"))

    def test_only_the_next_few_turns(self):
        pts, x, y = [(0, 0)], 0, 0
        for i in range(8):
            x, y = (x + 300, y) if i % 2 == 0 else (x, y + 300)
            pts.append((x, y))
        text, left = ar.directions(way(*pts), 0.0)
        self.assertEqual(text.count("after"), ar.TURNS)
        self.assertTrue(text.endswith("more when you're there"))
        self.assertAlmostEqual(left, 8 * 300 - ar.TURNS * 300, delta=20)


class HomeTests(unittest.IsolatedAsyncioTestCase):
    """Uzi 4-1 home at "Base": its squadron parked in a row, a runway to the west, a taxiway between."""
    tearDown = td.DressingTests.tearDown
    mission = td.DressingTests.mission
    parked = td.DressingTests.parked

    def setUp(self):
        td.DressingTests.setUp(self)
        self.e.settings.server.ground_crew = True
        self.e.airbase_pos = lambda name: Pos(1000.0, 0.0)
        self.e.model_t = 100.0
        self.e.air_bubble = SimpleNamespace(observers=[Observer(Pos(1000.0, 0.0))])
        for u, term in zip(self.e.client_groups[0]["units"], (31, 32)):
            u["parking"] = term
        # The runway along y = -500, an exit from its middle to a taxiway at y = 60 along the stands.
        self.net = TaxiNet([Edge(1, 3, 1, 2, way((0, -500), (3000, -500))), Edge(2, 1, 2, 3, way((3000, -500), (3000, 60))),
                            Edge(3, 1, 3, 4, way((3000, 60), (900, 60))),
                            Edge(4, 1, 3, 5, way((3000, 60), (4500, 60)))])        # the other way, where it turns

    async def fly(self):
        """In the air, both jets, its stands empty behind it."""
        await self.s.on_mission()
        f = self.f
        f.airframes = self.sq.take(2)
        f.state, f.spawn, f.dcs_group = FlightState.EGRESS, SpawnState.SPAWNED, "Uzi 4 BAI"
        names = ["Uzi 4-1", "Uzi 4-2"]
        self.e.air._name_client(f, "Uzi 4 BAI", names)
        self.e.air.client.add(f.id)
        self.e.air.live[f.id] = _Live(names=names, spawned_at=0.0, started_at=None, dead=set(), landed=set(), shutdown=set(),
                                      took_off=True, frames=list(f.airframes))
        self.s.rides.done_with(f)
        self.s.rides.bases["Base"] = BaseInfo(self.net)
        self.frame = f.airframes[0]
        self.e.calls.clear()

    def at(self, x, y, spd=8.0, hdg=0.0, name="Uzi 4-1"):
        self.e.players = [{"name": name, "pos": {"x": x, "y": y}, "spd": spd, "hdg": hdg, "player": "Viper"}]

    def event(self, kind, name="Uzi 4-1", x=1500.0, y=-500.0, **more):
        d = {"kind": kind, "unit": {"name": name, "group": "Uzi 4 BAI", "player": "Viper", "pos": {"x": x, "y": y}}, **more}
        self.s.on_event(d)
        self.e.air.on_event(d)

    def texts(self):
        return [d["text"] for d in self.mission("message") if d["audience"] == "group:Uzi 4 BAI"]

    async def land(self):
        await self.fly()
        self.event("land", place="Base")
        self.at(2000, -500, spd=60)
        await self.s.tick()

    async def test_nothing_is_said_while_it_rolls_fast(self):
        await self.land()
        self.assertEqual(self.texts(), [])

    async def test_it_gets_the_stand_it_left_and_its_crew(self):
        await self.land()
        self.at(2800, -500)
        await self.s.tick()
        a = self.s.arrivals.jets["Uzi 4-1"]
        self.assertEqual(a.spot.term, 31)
        (text,) = self.texts()
        self.assertIn("where you left from", text)
        self.assertIn("Welcome back. Exit right when able, then stop and request taxi.".lower(), text.lower())
        self.assertNotIn("stand", text.lower())
        mark = next(d for d in self.mission("draw") if d["shape"] == "mark")
        self.assertEqual((mark["pos"], mark["audience"]), ({"x": 1000.0, "y": 0.0}, "group:Uzi 4 BAI"))
        crew = [d["static"] for d in self.mission("spawn_static") if d["static"]["name"].startswith("st:crew_bai2_arrival_1#")]
        self.assertIn("Soldier M4", [c["type"] for c in crew])
        for c in crew:   # nobody where the wings go
            self.assertGreater(math.hypot(c["x"] - 1000, c["y"]), 8.0, c)

    async def test_the_way_once_off_the_runway(self):
        await self.land()
        self.at(2990, -500)
        await self.s.tick()
        await self.s.tick()
        self.assertEqual(len(self.texts()), 1)        # still on it
        self.at(3000, -300, hdg=90.0)
        await self.s.tick()
        self.assertEqual(len(self.texts()), 1)        # not till it's asked
        await self.s.arrivals.request("Uzi 4-1", "taxi")
        self.assertEqual(len(self.texts()), 2)
        self.assertIn("taxi to your parking: ", self.texts()[1])
        self.assertIn("right after 1,200 ft", self.texts()[1])
        lines = [i for d in self.mission("draw_batch") for i in d["items"]]
        self.assertTrue(lines)
        self.assertEqual({i["audience"] for i in lines}, {"coalition:blue"})
        await self.s.tick()
        self.assertEqual(len(self.texts()), 2)        # once

    async def test_asked_on_the_runway_its_told_once_clear(self):
        await self.land()
        self.at(2800, -500)
        await self.s.tick()
        await self.s.arrivals.request("Uzi 4-1", "taxi")
        self.assertTrue(self.texts()[-1].endswith("exit right when able. I'll have your taxi instructions when you're clear."), self.texts())
        self.at(3000, -300, hdg=90.0)
        await self.s.tick()
        self.assertIn("taxi to your parking: ", self.texts()[-1])

    async def test_the_stands_number_waits_for_the_taxi_instructions(self):
        await self.land()
        self.at(2800, -500)
        await self.s.tick()
        self.assertNotIn("stand", self.texts()[-1].lower())
        self.s.arrivals.jets["Uzi 4-1"].spot.name = "04"
        self.at(3000, -300, hdg=90.0)
        await self.s.tick()
        await self.s.arrivals.request("Uzi 4-1", "taxi")
        self.assertIn("taxi to stand 04: ", self.texts()[-1])

    async def test_asked_while_still_fast(self):
        await self.land()
        await self.s.arrivals.request("Uzi 4-1", "taxi")
        self.at(2800, -500)
        await self.s.tick()
        self.assertTrue(self.texts()[-1].endswith("I'll have your taxi instructions when you're clear."), self.texts())
        self.assertNotIn("request taxi", self.texts()[-1])

    async def test_which_side_to_leave_the_runway(self):
        stand = Pos(1000.0, 0.0)
        off = lambda x, hdg, spd=15.0, net=self.net, y=-500: ar.way_off(net, Pos(x, y), hdg, spd, stand)
        self.assertEqual(off(1000, 0.0), ("right", False))        # north along it, the exit to the east
        self.assertEqual(off(2000, 3.0), ("right", False))
        self.assertEqual(off(2000, 180.0), ("right", True))       # nothing ahead: round, and then it's on the right
        self.assertEqual(off(2960, 0.0), ("right", False))        # soon, but the only one
        self.assertIsNone(off(3000, 90.0, y=-300))                # off it
        # A way off to the other side sooner, but it's back over the runway from there: not that one.
        both = TaxiNet([Edge(1, 3, 1, 6, way((0, -500), (1500, -500))), Edge(7, 3, 6, 2, way((1500, -500), (3000, -500))), *self.net.edges[1:],
                        Edge(5, 1, 6, 7, way((1500, -500), (1500, -900)))])
        self.assertEqual(off(1000, 0.0, net=both), ("right", False))
        # As long as it's the only one's side, left it is.
        self.assertEqual(off(1000, 0.0, net=TaxiNet([both.edges[0], both.edges[1], both.edges[-1]])), ("left", False))

    async def test_another_way_when_it_strays(self):
        await self.land()
        self.at(2990, -500)
        await self.s.tick()
        self.at(3000, -300, hdg=90.0)
        await self.s.tick()
        await self.s.arrivals.request("Uzi 4-1", "taxi")
        self.at(3200, 60)
        await self.s.tick()
        self.assertEqual(len(self.texts()), 2)        # not again so soon
        self.e.model_t += 60
        await self.s.tick()
        self.assertIn("from there to your parking", self.texts()[-1])

    async def test_on_the_radio_and_asked_there(self):
        said = []

        class Air:
            on = True
            open = staticmethod(lambda *a: None)
            say = staticmethod(lambda name, mhz, text, about="", urgent=False: said.append((name, text, urgent)))
        self.e.radio, out = Air(), self.s.departures
        out.towers["Base"] = (251.3,)

        async def hears(text):
            said.clear()
            await out.on_heard("Base Ground", "Viper", text)
            return [t for _, t, _ in said]
        await self.land()
        self.assertEqual(await hears("ground uzi four one where am i going"), ["Uzi 4-1, Ground. Slow down first, then I'll have your taxi instructions."])
        self.at(2800, -500)
        said.clear()
        await self.s.tick()
        ((name, text, _),) = said
        self.assertEqual(name, "Base Ground")
        self.assertTrue(text.startswith("Uzi 4-1, Ground. Welcome back. Exit right when able. I'll have your taxi"), text)
        (text,) = await hears("ground uzi four one where am i going")             # still on the runway
        self.assertIn("Exit right when able. I'll have your taxi instructions when you're clear.", text)
        self.at(3000, -300, hdg=90.0)
        await self.s.tick()
        (text,) = await hears("uzi four one say again")
        self.assertIn("Ground. To your parking: right after 1,200 ft", text)
        self.assertEqual(await hears("ground uzi four one radio check"), ["Uzi 4-1, Ground. Loud and clear."])
        self.assertEqual(await hears("ground uzi four one"), ["Uzi 4-1, Ground. Go ahead."])
        self.at(3200, 60)                                                         # another way, asked before it's told
        (text,) = await hears("ground uzi four one lost") if await self.s.arrivals.tick() is None else ("",)
        self.assertIn("From there to your parking", text)
        self.assertTrue(said[-1][2])
        # The crew chief isn't on the radio; nor does GROUND answer for a jet that's shut down.
        self.at(1002, 1, spd=0)
        self.e.groups = {"Uzi 4 BAI": [("Uzi 4-1", 1002.0, 1.0)]}
        said.clear()
        self.event("engine_shutdown", x=1002.0, y=1.0)
        await self.s.tick()
        self.assertEqual(said, [])
        self.assertIsNone(out._called("Base", "Uzi 4-1"))

    async def test_its_menu(self):
        await self.land()
        self.at(2800, -500)
        await self.s.tick()
        menus = [m for m in self.mission("menu") if m["root"] == "Ground"]
        self.assertEqual([i["key"] for i in menus[-1]["items"]], ["ground:taxi:Uzi 4-1", "ground:again:Uzi 4-1", "ground:lost:Uzi 4-1"])
        asked = []
        self.e.background = asked.append
        self.s.departures.on_event({"kind": "menu_select", "key": "ground:lost:Uzi 4-1"})
        n = len(self.texts())
        await asked[0]
        self.assertEqual(len(self.texts()), n + 1)

    async def test_down_the_crew_takes_it_and_the_marks_go(self):
        await self.land()
        self.at(2800, -500)
        await self.s.tick()
        self.at(1002, 1, spd=0)
        waiting = list(self.s.dressing.crews["crew_bai2_arrival_1"].names)
        self.e.calls.clear()
        self.e.groups = {"Uzi 4 BAI": [("Uzi 4-1", 1002.0, 1.0)]}
        self.event("engine_shutdown", x=1002.0, y=1.0)
        await self.s.tick()
        self.assertTrue(self.texts()[-1].startswith("CREW CHIEF: Uzi 4-1, we have the jet. Fuel, weapons and checks"))
        self.assertIn(ar.MARK_ID, [i for d in self.mission("undraw") for i in d["ids"]])
        # The crew that waited has it: nobody comes, nobody goes.
        self.assertEqual(self.s.dressing.crews["crew_bai2_arrival_1"].names, waiting)
        self.assertNotIn("crew_bai2_home_1", self.s.dressing.crews)
        gone = {d["name"] for d in self.mission("remove_static")}
        self.assertFalse(gone & set(waiting))
        self.assertFalse([d for d in self.mission("spawn_static") if "crew_bai2" in d["static"]["name"]])
        n = len(self.texts())
        await self.s.tick()
        self.assertEqual(len(self.texts()), n)

    async def test_its_ride_is_sent_at_landing_and_told_when_its_parked(self):
        homes = self.s.arrivals.homes = mock.Mock()
        homes.ready.return_value = True
        await self.land()
        homes.send.assert_not_called()                 # no stand yet
        self.at(2800, -500)
        await self.s.arrivals.tick()
        (unit, _, _, _, pos, _, base, _, way, parked), _ = homes.send.call_args
        self.assertEqual((unit, pos, base, way[-1]), ("Uzi 4-1", Pos(1000.0, 0.0), "Base", Pos(1000.0, 0.0)))
        self.assertNotIn(pos, parked)
        for x, spd, n in ((1010, 0, 0), (1003, 4, 0), (1003, 0, 0), (1003, 0, 1), (1003, 0, 1)):   # short of it, rolling, stopped: once
            self.at(x, 0, spd=spd)
            await self.s.arrivals.tick()
            self.assertEqual(homes.stopped.call_count, n, (x, spd))
        homes.ready.assert_not_called()
        self.event("engine_shutdown", x=1003.0, y=0.0)
        await self.s.arrivals.tick()
        homes.ready.assert_called_once()
        self.assertIn("as soon as it's here", self.texts()[-1])

    async def test_a_hurt_jet_goes_to_repair(self):
        await self.land()
        self.at(1002, 1, spd=0)
        await self.s.tick()
        self.sq.hurt(self.frame, 0.25)
        self.event("engine_shutdown", x=1002.0, y=1.0)
        await self.s.tick()
        self.assertIn("is hurt: about 14 hours to repair it", self.texts()[-1])

    async def test_its_aircraft_stays_where_it_stopped(self):
        await self.land()
        self.at(2800, -500)
        await self.s.tick()
        self.at(1002, 1, spd=0)
        waiting = list(self.s.dressing.crews["crew_bai2_arrival_1"].names)
        self.e.groups = {"Uzi 4 BAI": [("Uzi 4-1", 1002.0, 1.0)]}
        self.event("engine_shutdown", x=1002.0, y=1.0)
        await self.s.tick()
        # The whole flight is home, its players still in their jets: not parked a second time.
        self.sq.home(self.f.airframes, self.w.state.clock)
        self.f.state = FlightState.LANDED
        await self.s.tick()
        line = self.s.dressing.lines["blue_sq"]
        self.assertNotIn(self.frame, [s.airframe for s in line.spots if s.static])
        self.e.players, self.e.groups = [], {}         # the player leaves it
        for _ in range(ar.GONE_TICKS):
            await self.s.tick()
        spot = next(s for s in line.spots if s.airframe == self.frame)
        self.assertEqual((spot.term, spot.crew_set), (31, "fuelling"))
        self.assertEqual(self.s.dressing.crews[spot.crew].names, waiting)      # the same crew, still at it
        self.assertFalse({d["name"] for d in self.mission("remove_static")} & set(waiting))
        self.assertIs(self.sq.airframe(self.frame).state, AirframeState.TURNING)
        self.assertEqual(self.s.arrivals.jets, {})
        # It flies again: its spot's anyone's.
        a = self.sq.airframe(self.frame)
        a.state, a.stand = AirframeState.FLYING, None
        await self.s.dressing.tick()
        self.assertEqual(self.s.dressing.kept, {})

    async def test_the_last_player_gone_its_there_next_time(self):
        await self.land()
        self.at(1002, 1, spd=0)
        await self.s.tick()
        self.event("engine_shutdown", x=1002.0, y=1.0)
        self.sq.home(self.f.airframes, self.w.state.clock)
        self.f.state = FlightState.LANDED
        self.e.players, self.e.air_bubble.observers = [], []
        for _ in range(ar.GONE_TICKS):
            await self.s.tick()
        self.assertEqual(self.parked(), [])            # nobody near: the line's put away
        self.assertEqual(self.sq.airframe(self.frame).stand, ("Base", 31))

    async def test_the_stand_of_a_flight_still_flying_is_kept_free(self):
        await self.fly()
        self.assertEqual(self.s.arrivals.held("Base"), {31, 32})
        self.assertEqual(self.s.arrivals.given("Base"), set())
        self.f.spawn = SpawnState.AGGREGATED
        self.assertEqual(self.s.arrivals.held("Base"), set())

    async def test_a_taken_stand_means_another_near_its_squadron(self):
        self.e.spots += [td.spot(60, 5000.0, 0.0)]
        await self.fly()
        self.e.spots = [s for s in self.e.spots if s["term"] in (18, 60)]
        self.event("land", place="Base")
        self.at(5200, -500)                            # nearest to 60, its squadron by 18
        await self.s.tick()
        self.assertEqual(self.s.arrivals.jets["Uzi 4-1"].spot.term, 18)
        self.assertNotIn("where you left from", self.texts()[0])

    async def test_a_touch_and_go_gives_it_up(self):
        await self.land()
        self.at(2800, -500)
        await self.s.tick()
        self.event("takeoff")
        self.assertEqual(self.s.arrivals.jets, {})
        self.assertEqual(self.s.arrivals.given("Base"), set())

    async def test_an_ai_flights_landing_isnt_ours(self):
        await self.fly()
        self.s.on_event({"kind": "land", "place": "Base", "unit": {"name": "fl:cap1#1", "pos": {"x": 0, "y": 0}}})
        self.assertEqual(self.s.arrivals.jets, {})

    async def test_an_ai_jet_stays_where_it_stopped(self):
        await self.s.on_mission()
        ai = self.w.flight("cap1", "blue_sq", FlightState.LANDED, takeoff=self.w.state.clock)
        ai.airframes = self.sq.take(2)
        n = ai.airframes[0]
        self.e.air.live["cap1"] = _Live(names=["fl:cap1#1", "fl:cap1#2"], spawned_at=0.0, started_at=None, dead=set(),
                                        landed={"fl:cap1#1", "fl:cap1#2"}, shutdown=set(), took_off=True, frames=list(ai.airframes))
        self.s.on_event({"kind": "engine_shutdown", "unit": {"name": "fl:cap1#1", "pos": {"x": 1000.0 + 30 * 8, "y": 104.0}}})
        await self.s.dressing.tick()                   # it stopped on spot 18
        self.assertEqual(self.s.dressing.kept, {("blue_sq", n): ("Base", 18)})
        self.sq.home(ai.airframes, self.w.state.clock)
        await self.s.dressing.tick()
        self.assertEqual(next(s.term for s in self.s.dressing.lines["blue_sq"].spots if s.airframe == n), 18)


if __name__ == "__main__":
    unittest.main()
