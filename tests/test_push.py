"""Packages that hold at the rendezvous and push together (campaign/push.py)."""
import unittest
from unittest import mock

from campaign import kneeboard
from campaign.air_bubble import fly
from campaign.catalog import flight_cruise_ms
from campaign.flight_spawn import build_flight_spawn
from campaign.model import Flight, FlightState, Package, Pos, Side, SpawnState, StartMode, Waypoint
from campaign.persist import dumps, loads
from campaign.planner import STRIKE_APART_S, Task
from campaign.push import HOLD_S, WAIT_S, rv_index
from campaign.server import Engine, load_scenario
from campaign.picture import Picture
from tests import test_air_war
from tests.test_server import FakeMission, settings

KM = test_air_war.KM
RV, TARGET = Pos(0, 0), Pos(70_000, 0)


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dcs = FakeMission()
        self.e = Engine(settings(), load_scenario("southern_syria"), mission_call=self.dcs.call, hooks_call=mock.AsyncMock())
        self.st, self.p = self.e.state, self.e.pushes
        self.st.clock = 7200.0
        self.p.say = mock.AsyncMock()
        self.pkg = self.st.packages["p"] = Package("p", Side.BLUE, "x", 8100.0, [])

    def flight(self, fid, push, away=0.0, mission="STRIKE", there=False, players=False, spawned=False, squadron="blue_hornets"):
        """``away``: metres short of the RV. ``push``: seconds from now."""
        sq = self.st.squadrons[squadron]
        action = {"STRIKE": "BOMB", "SEAD": "SEAD"}.get(mission)
        f = Flight(fid, "p", sq.id, fid.title(), mission, 2, "AIM-9X*2, AIM-120C-5*1, GBU-38*4, GBU-12*4, ATFLIR, FUEL",
                   [Waypoint(Pos(-90_000, 0), 6000), Waypoint(RV, 6000, params={"tag": "RV", "push": self.st.clock + push}),
                    Waypoint(Pos(40_000, 0), 6000), Waypoint(TARGET, 6000, action=action), Waypoint(RV, 6000),
                    Waypoint(Pos(-90_000, 0), 0, action="LAND", params={"airdrome_id": 1})],
                   takeoff_time=self.st.clock - 600, state=FlightState.ENROUTE, pos=Pos(-away, 0), alt_m=6000, next_wp=1,
                   start=StartMode.AIR)
        if there:
            f.hold_until = self.st.clock + push
        if spawned or players:
            f.spawn, f.dcs_group = SpawnState.SPAWNED, f"fl:{fid}"
        if players:
            f.committed, f.client_group = True, f"{fid} grp"
            self.e.air.client.add(fid)
        self.st.flights[fid] = f
        self.pkg.flight_ids.append(fid)
        return f

    async def go(self, seconds):
        t0, self.st.clock = self.st.clock, self.st.clock + seconds
        self.p.advance(t0, self.st.clock)
        await self.p.tick()

    def push(self, f):
        return f.waypoints[1].params["push"]

    def told(self, f):
        return [c.args[1] for c in self.p.say.await_args_list if c.args[0] is f]


class Holding(Base):
    def test_early_flights_hold_without_dcs_and_leave_on_time(self):
        f = self.flight("one", 300, away=20_000)
        self.assertIsNone(fly(f, 7200, 7400, 200.0))
        self.assertEqual((f.pos, f.next_wp, f.hold_until), (RV, 1, 7500.0))
        self.assertIsNone(fly(f, 7400, 7600, 200.0))
        self.assertEqual((f.pos, f.next_wp, f.hold_until), (Pos(20_000, 0), 2, None))

    def test_late_ones_fly_straight_on(self):
        f = self.flight("one", 50, away=20_000)
        fly(f, 7200, 7400, 200.0)
        self.assertEqual((f.pos, f.next_wp), (Pos(20_000, 0), 2))

    def test_an_ai_flight_circles_in_dcs_until_its_sent_on(self):
        f = self.flight("one", 300, away=20_000)
        pts = build_flight_spawn(f, "FA-18C_hornet", Side.BLUE, now=self.st.clock).data["group"]["route"]["points"]
        tasks = pts[1]["task"]["params"]["tasks"]
        self.assertEqual(tasks[0]["params"]["task"]["id"], "Orbit")
        self.assertGreaterEqual(tasks[0]["params"]["stopCondition"]["duration"], HOLD_S + WAIT_S)
        self.assertIsNone(f.waypoints[1].action)          # the plan's own waypoint is as it was
        for kw in ({"now": self.st.clock + 400}, {"now": self.st.clock, "players": True}, {}):
            pts = build_flight_spawn(f, "FA-18C_hornet", Side.BLUE, **kw).data["group"]["route"]["points"]
            self.assertNotIn("task", pts[1], kw)

    def test_sead_doesnt_attack_from_the_hold(self):
        # 70 km from its site at the RV: within the 40 nm its attack starts from.
        f = self.flight("one", 300, away=20_000, mission="SEAD")
        pts = build_flight_spawn(f, "FA-18C_hornet", Side.BLUE, now=self.st.clock).data["group"]["route"]["points"]
        at = next(i for i, p in enumerate(pts) if any(t["id"] == "EngageTargetsInZone" for t in
                                                     p.get("task", {}).get("params", {}).get("tasks", [])))
        self.assertGreater(at, 1)
        self.assertGreater(pts[at]["x"], 0)

    def test_tracking_a_flight_in_dcs(self):
        f = self.flight("one", 300, away=20_000, spawned=True)
        air = self.e.air
        air._track_route(f, [])
        self.assertEqual((f.next_wp, f.hold_until), (1, None))
        f.pos = Pos(-5_000, 0)
        air._track_route(f, [])
        self.assertEqual((f.next_wp, f.hold_until), (1, 7500.0))
        f.pos = Pos(39_000, 0)         # wide of it, over a later waypoint: still holding
        air._track_route(f, [])
        self.assertEqual(f.next_wp, 1)
        self.st.clock = 7501
        air._track_route(f, [])
        self.assertGreater(f.next_wp, 1)


class Pushing(Base):
    async def test_they_push_at_their_own_times(self):
        sead = self.flight("sead", 60, mission="SEAD", there=True, spawned=True)
        strike = self.flight("strike", 180, there=True)
        await self.go(59)
        self.assertEqual((sead.next_wp, [o for o, _ in self.dcs.calls if o == "set_route"]), (1, []))
        await self.go(2)
        self.assertEqual((sead.next_wp, sead.hold_until, strike.next_wp), (2, None, 1))
        routes = [d for o, d in self.dcs.calls if o == "set_route"]
        self.assertEqual([d["group"] for d in routes], ["fl:sead"])
        self.assertNotIn("Orbit", str(routes[0]))
        await self.go(120)
        self.assertEqual(strike.next_wp, 2)
        self.assertEqual(len([d for o, d in self.dcs.calls if o == "set_route"]), 1)    # the other isn't in DCS; one order each

    async def test_a_failed_order_is_given_again(self):
        self.flight("one", 1, there=True, spawned=True)
        self.p.reroute = mock.AsyncMock(side_effect=[RuntimeError("busy"), None])
        await self.go(2)
        self.assertEqual(self.p.orders, ["one"])
        await self.go(3)
        self.assertEqual((self.p.orders, self.p.reroute.await_count), ([], 2))

    async def test_the_package_waits_for_a_late_one(self):
        lead = self.flight("lead", 120, there=True, players=True)
        late = self.flight("late", 120, away=100_000)
        before, tot = self.push(lead), self.pkg.tot
        await self.go(1)
        moved = self.push(lead) - before
        self.assertGreaterEqual(self.push(late), self.p.eta(late, 1) - 45)
        self.assertEqual((moved % 60, self.push(late) - before, self.pkg.tot - tot, lead.hold_until), (0, moved, moved, self.push(lead)))
        self.assertLessEqual(moved, WAIT_S)
        self.assertIn("waits for Late", self.told(lead)[0])
        await self.go(3)
        self.assertEqual(self.push(lead) - before, moved)      # decided once, not every tick

    async def test_not_for_one_thats_far_too_late_or_not_coming(self):
        lead = self.flight("lead", 120, there=True, players=True)
        self.flight("late", 120, away=400_000)
        home = self.flight("home", 120, away=100_000)
        home.state = FlightState.EGRESS
        before = self.push(lead)
        await self.go(1)
        await self.go(3)
        self.assertEqual(self.push(lead), before)
        self.assertEqual(len(self.told(lead)), 1)
        self.assertIn("goes without Late", self.told(lead)[0])
        await self.go(120)
        self.assertEqual((lead.next_wp, self.told(lead)[-1]), (2, "push."))

    async def test_the_wait_has_a_limit_in_all(self):
        lead = self.flight("lead", 120, there=True)
        late = self.flight("late", 120, away=60_000)
        before = self.push(lead)
        for _ in range(60):         # it never gets any nearer
            await self.go(30)
        self.assertLessEqual(self.push(lead) - before, WAIT_S)
        self.assertEqual((lead.next_wp, late.next_wp), (2, 1))

    async def test_nobody_waits_once_one_has_pushed(self):
        self.flight("sead", 1, there=True, mission="SEAD")
        strike = self.flight("strike", 120, there=True)
        await self.go(2)
        self.flight("late", 120, away=100_000)
        before = self.push(strike)
        await self.go(3)
        self.assertEqual(self.push(strike), before)

    async def test_one_that_came_and_went_in_a_step_isnt_late(self):
        # Its push time fell in the step it flew past the RV in: it was taken for late, a minute at a time.
        f = self.flight("sead", 10, away=1_000, mission="SEAD")
        strike = self.flight("strike", 120, there=True)
        fly(f, 7200, 7260, 200.0)
        before = self.push(strike)
        await self.go(60)
        self.assertEqual((f.next_wp, self.push(strike), self.p.counts["pushed"]), (2, before, 1))

    async def test_push_times_dont_creep(self):
        lead = self.flight("lead", 120, there=True, players=True)
        late = self.flight("late", 120, away=60_000)
        for _ in range(60):
            await self.go(30)
        self.assertLessEqual(len([t for t in self.told(lead) if "waits" in t]), 5)
        self.assertEqual(late.next_wp, 1)

    async def test_a_late_players_flight_is_told(self):
        self.flight("sead", 100, there=True, mission="SEAD")
        me = self.flight("me", 100, away=100_000, players=True)
        await self.go(1)
        self.assertIn("waits for you", self.told(me)[0])

    async def test_saved_and_loaded(self):
        self.flight("lead", 120, there=True)
        self.flight("late", 120, away=100_000)
        await self.go(1)
        e = Engine(settings(), load_scenario("southern_syria"), snap=loads(dumps(self.e.snapshot())),
                   mission_call=self.dcs.call, hooks_call=mock.AsyncMock())
        self.assertEqual(e.pushes.export(), self.p.export())
        self.assertEqual(self.push(e.state.flights["lead"]), self.push(self.st.flights["lead"]))


class Planned(unittest.TestCase):
    def test_the_plan_has_the_flights_meet_and_push(self):
        t = test_air_war.PlannerTests("setUp")
        t.setUp()
        st = t.s.state
        t.planner._package(Side.BLUE, Task(5.0, "STRIKE", Pos(200 * KM, 0), "x", n=2, escort=True), 1000.0, t.planner.reserved(), 20.0)
        pkg = next(p for p in st.packages.values() if p.target_id == "x")
        pic = Picture(st, t.s.theater, Side.BLUE)
        flights = [st.flights[i] for i in pkg.flight_ids]
        self.assertGreater(len(flights), 1)
        strikes = [f for f in flights if f.mission == "STRIKE"]
        at = sorted(f.waypoints[rv_index(f)].alt_m for f in flights)
        self.assertTrue(all(b - a > 300 for a, b in zip(at, at[1:])), at)     # stacked in the hold
        for f in flights:
            i, speed = rv_index(f), flight_cruise_ms(st, f)
            push = f.waypoints[i].params["push"]
            tot = pkg.tot + STRIKE_APART_S * (strikes.index(f) if f in strikes else 0)
            self.assertAlmostEqual(push - HOLD_S, f.takeoff_time + t.planner._to_rv(f, speed), delta=1)
            self.assertAlmostEqual(push + t.planner._to_target(f, speed) - t.planner._to_rv(f, speed), tot, delta=1)
            on_map = next(eta for _, eta, w in pic._plan(f)[1:] if w is not None and (w.action == "BOMB" or w.params.get("target")))
            self.assertAlmostEqual(on_map, tot, delta=1)      # the map's time on target has the hold in it

    def test_the_kneeboard_gives_each_flights_height_in_the_hold(self):
        t = test_air_war.PlannerTests("setUp")
        t.setUp()
        st = t.s.state
        t.planner._package(Side.BLUE, Task(5.0, "STRIKE", Pos(200 * KM, 0), "x", n=2, escort=True), 1000.0, t.planner.reserved(), 20.0)
        pkg = next(p for p in st.packages.values() if p.target_id == "x")
        flights = [st.flights[i] for i in pkg.flight_ids]
        kb = kneeboard.Kneeboard(kneeboard.Context(st, t.s.theater, "Syria"))
        lines = []
        with mock.patch.object(kneeboard.Page, "line", lambda self, text, *a, **k: lines.append(text)):
            kb.package(flights[0])
            high = [kneeboard.feet(f.waypoints[rv_index(f)].alt_m) for f in flights]
            self.assertIn(f"Hold at the RV at {high[0]} ft until the push", lines)
            for h in high[1:]:
                self.assertTrue(any(f"holds at {h} ft" in x for x in lines), (h, lines))
            lines.clear()
            kb.route(flights[0])
            self.assertTrue(any(f"hold {high[0]} ft, PUSH" in x for x in lines), lines)

    def test_a_flight_by_itself_doesnt_hold(self):
        t = test_air_war.PlannerTests("setUp")
        t.setUp()
        t.planner._package(Side.BLUE, Task(5.0, "CAS", Pos(60 * KM, 0), "x", n=2), 1000.0, t.planner.reserved(), 20.0)
        pkg = next(p for p in t.s.state.packages.values() if p.target_id == "x")
        self.assertEqual([rv_index(t.s.state.flights[i]) for i in pkg.flight_ids], [None])


class OnThePackagesFrequency(Base):
    def setUp(self):
        super().setUp()
        self.p.chat = mock.Mock()

    def heard(self):
        return [(c.args[0].id, c.args[1].rstrip(".").split()[-1]) for c in self.p.chat.call_args_list]

    async def test_ai_flights_say_they_hold_and_push_once(self):
        self.flight("sead", 300, away=5_000, mission="SEAD", players=True)
        a = self.flight("a", 300, there=True)
        await self.go(5)
        await self.go(5)
        self.assertEqual(self.p.chat.call_count, 1)
        self.assertIn("holding", self.p.chat.call_args.args[1])
        await self.go(300)
        self.assertEqual([c.args for c in self.p.chat.call_args_list][-1], (a, f"{a.callsign}, pushing."))
        self.assertNotIn("sead", {x for x, _ in self.heard()})       # players talk for themselves

    async def test_ops_tells_the_whole_package_at_once(self):
        self.p.announce = mock.Mock()
        self.flight("me", 300, there=True, players=True)
        self.flight("too", 360, there=True, players=True)
        late = self.flight("late", 300, away=100_000)
        await self.go(5)
        (pkg, text, about, urgent), = [c.args for c in self.p.announce.call_args_list]
        self.assertEqual((pkg, about, urgent), ("p", "push", False))
        self.assertIn(f"Waiting for {late.callsign}", text)
        self.assertIn("Me, your push is now", text)
        self.assertIn("Too, your push is now", text)
        self.assertNotIn("Late, your push", text)

    async def test_nobody_to_hear_it(self):
        self.flight("a", 100, there=True)
        await self.go(5)
        await self.go(100)
        self.p.chat.assert_not_called()


if __name__ == "__main__":
    unittest.main()
