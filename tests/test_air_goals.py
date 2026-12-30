"""How an offensive side divides its sorties, its shared strike packages, and its air goals."""
import unittest
from collections import defaultdict
from unittest import mock

from campaign import air_goals, planner as planner_mod
from campaign.model import (AirGoal, CampaignState, Feature, FlightState, ObjectiveState, ObjectiveType, Pos, Side,
                            Squadron, Waypoint)
from campaign.persist import decode, encode
from campaign.planner import SLOT_S, Planner, Task
from campaign.picture import Picture
from tests import test_air_war
from tests.test_air_war import KM, obj

B = Side.BLUE


class Base(unittest.TestCase):
    """Sky (tests/test_air_war.py) with a squadron of F-15Es, which fly strikes and nothing else."""

    def setUp(self):
        pt = test_air_war.PlannerTests()
        pt.setUp()
        self.s, self.p, self.gw = pt.s, pt.planner, pt.gw
        self.st = self.s.state
        self.st.squadrons["eagles_e"] = Squadron("eagles_e", B, "Strike Eagles", "F-15ESE", "bab", {"STRIKE"}, 12, 0, 12, True)

    def place(self, oid, x, y, kind):
        o = obj(oid, x, kind, feats=[Feature(f"{oid}_f", "1", 1.0)])
        o.pos = Pos(x, y)
        self.s.theater.objectives[oid] = self.p.objs[oid] = o
        self.st.objectives[oid] = ObjectiveState(oid, Side.RED)
        return o

    def strike(self, oid, score=5.0):
        return Task(score, "STRIKE", self.p.objs[oid].pos, oid)

    def fly(self, task, budget=20.0, borrow=0.0):
        self.assertGreater(self.p._package(B, task, 1000.0, self.p.reserved(), budget, borrow), 0)
        pkg = list(self.st.packages.values())[-1]
        return pkg, [self.st.flights[i] for i in pkg.flight_ids]


class ShareTests(Base):
    def test_shares_add_up(self):
        for table in (planner_mod.SHARES, planner_mod.OPENING_SHARES):
            for shares in table.values():
                self.assertAlmostEqual(sum(shares.values()), 1.0)
                self.assertEqual(set(shares), set(planner_mod.KINDS.values()))

    def test_strikes_save_up_their_share_and_go(self):
        # Better scored work every hour doesn't take it: today's fault, strikes last in every hour.
        flown = []
        real = self.p._package

        def package(side, task, *a):
            n = real(side, task, *a)
            if n and side is B:
                flown.append((task.mission, n))
            return n
        with mock.patch.object(self.p, "_package", package):
            for h in range(12):
                self.st.flights.clear()     # they've all come home
                self.st.packages.clear()
                self.p.plan_slot(B, h * SLOT_S, (h + 1) * SLOT_S)
        by = defaultdict(int)
        for m, n in flown:
            by[planner_mod.KINDS[m]] += n
        self.assertGreater(by["strike"], 0)
        self.assertGreater(by["air"], 0)
        self.assertGreater(by["ground"], 0)
        earned = 12 * 2.5 / 24 * sum(self.p.size(q) for q in self.st.squadrons.values() if q.side is B)
        self.assertLessEqual(sum(by.values()), earned + 10)     # the total is as before: what's earned, and what may be borrowed

    def test_a_defensive_side_has_one_purse(self):
        self.p.plan_slot(Side.RED, 0.0, SLOT_S)
        self.assertEqual(set(self.p.carry[Side.RED]), {"all"})

    def test_saves(self):
        self.p.carry[B] = {"air": 1.0, "ground": 2.0, "strike": 3.0, "recon": 0.5}
        self.p.goals.past = [("BLUE", "airbase", "rab", 5.0)]
        p2 = Planner(self.st, self.s.theater, self.p.postures, self.gw, self.s.air)
        p2.restore(decode(dict, encode(self.p.export()), "x"))
        self.assertEqual((p2.carry[B], p2.goals.past), (self.p.carry[B], self.p.goals.past))
        p2.restore({"carry": {"BLUE": 4.0, "RED": -2.0}})        # from before the shares
        self.assertAlmostEqual(sum(p2.carry[B].values()), 4.0)
        self.assertEqual(p2.carry[Side.RED], {"all": -2.0})

    def test_a_cancelled_flight_goes_back_to_its_kind(self):
        self.p.refund(B, "STRIKE", 2)
        self.p.refund(Side.RED, "CAP", 2)
        self.assertEqual((self.p.carry[B], self.p.carry[Side.RED]), ({"strike": 2.0}, {"all": 2.0}))


class SharedPackageTests(Base):
    def setUp(self):
        super().setUp()
        self.place("depot1", 90 * KM, 60 * KM, ObjectiveType.FACTORY)
        self.place("depot2", 95 * KM, 65 * KM, ObjectiveType.FACTORY)

    def strikers(self, flights):
        return [f for f in flights if f.mission == "STRIKE"]

    def test_strikes_near_each_other_share_an_escort(self):
        t = self.strike("depot1")
        t.escort, t.near = True, [self.strike("depot2")]
        pkg, flights = self.fly(t)
        mine = self.strikers(flights)
        self.assertEqual([self.st.target_id(f) for f in mine], ["depot1", "depot2", "depot1"])
        self.assertEqual(sum(f.mission == "ESCORT" for f in flights), 1)
        self.assertEqual({f.squadron_id for f in mine}, {"eagles_e"})
        for f in mine:
            w = next(w for w in f.waypoints if w.action == "BOMB")
            self.assertEqual(w.pos, self.p.objs[self.st.target_id(f)].pos)
        # One after the other over the target, not on top of each other.
        speed = planner_mod.cruise_ms("F-15ESE")
        tots = [f.takeoff_time + self.p._to_target(f, speed) for f in mine]
        self.assertGreaterEqual(tots[1] - tots[0], 100)
        self.assertGreaterEqual(tots[2] - tots[1], 100)

    def test_no_more_than_theres_an_allowance_for(self):
        t = self.strike("depot1")
        t.near = [self.strike("depot2")]
        self.assertEqual(len(self.strikers(self.fly(t, budget=4.0)[1])), 2)
        self.assertEqual(len(self.strikers(self.fly(t, budget=2.0)[1])), 1)

    def test_the_goals_target_gets_them_all(self):
        self.st.air_goals[B] = AirGoal("industry", ["depot1"], "Knock out it", 0.0)
        t = self.strike("depot1")
        t.near = [self.strike("depot2")]
        self.assertEqual([self.st.target_id(f) for f in self.strikers(self.fly(t)[1])], ["depot1"] * 3)

    def test_each_flight_has_its_own_target_on_the_map(self):
        t = self.strike("depot1")
        t.near = [self.strike("depot2")]
        pkg, flights = self.fly(t)
        pic = Picture(self.st, self.s.theater)
        other = self.strikers(flights)[1]
        self.assertEqual(pic.own_target(other, pkg), (self.p.objs["depot2"].pos, self.p.objs["depot2"].name))

    def test_whats_on_its_way_isnt_struck_twice(self):
        t = self.strike("depot1")
        t.near = [self.strike("depot2")]
        for f in self.strikers(self.fly(t)[1]):
            f.state = FlightState.ENROUTE
        tasks = [self.strike("depot1"), self.strike("depot2"), self.strike("rab")]
        self.assertEqual([x.target_id for x in self.p._dedupe(tasks, B)], ["rab"])
        self.st.air_goals[B] = AirGoal("supply", ["depot1"], "x", 0.0)      # but a supply goal's depot: again and again
        self.assertEqual({x.target_id for x in self.p._dedupe(tasks, B)}, {"rab", "depot1"})

    def test_only_neighbours_the_same_sead_covers(self):
        far = self.place("far", 90 * KM, 200 * KM, ObjectiveType.FACTORY)
        a, b, c = self.strike("depot1"), self.strike("depot2"), self.strike("far")
        self.p._pair(B, [a, b, c])
        self.assertEqual([x.target_id for x in a.near], ["depot2"])
        self.assertEqual(c.near, [])
        self.assertIsNotNone(far)

    def test_bombs_fall_on_its_own_target_of_two_side_by_side(self):
        # A refinery and its fuel depot: the first one listed got every bomb, and the other was struck for ever.
        self.place("next_door", 90 * KM, 60 * KM + 900, ObjectiveType.REFINERY)
        for oid in ("next_door", "depot1"):
            f = self.s.flight(f"s_{oid}", "eagles_e", "STRIKE",
                              [Waypoint(self.p.objs[oid].pos, 5000, action="BOMB")], n=2)
            f.target_id = oid
            with mock.patch.object(self.s.air, "_bomb_site") as bomb:
                self.s.air._bomb(f, f.waypoints[0], self.s.air.rng("x"))
            self.assertEqual(bomb.call_args.args[1], oid)


class GoalTests(Base):
    def setUp(self):
        super().setUp()
        self.goals, self.told = self.p.goals, []
        self.goals.told = lambda side, text: self.told.append(text)

    def step(self, tasks=None, risk=0.0):
        tasks = [self.strike("rab")] if tasks is None else tasks
        return self.goals.step(B, tasks, lambda t: risk)

    def test_an_airbase_is_shut_down_and_kept_shut(self):
        g = self.step()
        self.assertEqual((g.kind, g.targets), ("airbase", ["rab"]))
        self.assertTrue(self.told[0].startswith("New air goal: Shut down "))
        self.assertIs(self.step(), g)                                   # the same next hour
        rab = self.st.objectives["rab"]
        rab.feature_damage = {f.id: 1.0 for f in self.p.objs["rab"].features}
        self.st.clock = 3600.0
        self.step()
        self.st.clock += air_goals.HOLD_S - 7200
        self.assertIs(self.step(), g)                                   # not long enough yet
        self.st.clock += 7200
        self.assertIsNone(self.step([]))
        self.assertTrue(self.told[-1].endswith(": done"))
        self.assertIsNone(self.step())                                  # not the same one again at once

    def test_a_base_nobody_flies_from_is_shut(self):
        g = AirGoal("airbase", ["rab"], "x", 0.0)
        self.assertEqual(air_goals.out(self.st, self.p.objs, None, B, g), 0)
        for sq in self.st.squadrons.values():
            if sq.side is Side.RED:
                sq.base_id = "elsewhere"
        self.assertEqual(air_goals.out(self.st, self.p.objs, None, B, g), 1)

    def test_its_what_the_side_believes(self):
        g = AirGoal("airbase", ["rab"], "x", 0.0)
        intel = mock.Mock(believed=lambda side, oid: {"runway": 0.1})
        self.assertEqual(air_goals.out(self.st, self.p.objs, intel, B, g), 1)

    def test_called_off_when_nothing_gets_through(self):
        self.step()
        self.st.clock = air_goals.STALL_S - 1
        self.assertIsNotNone(self.step())
        self.st.clock += 2
        self.step()
        self.assertTrue(any(t.endswith("called off") for t in self.told))

    def test_waiting_for_a_look_isnt_being_stuck(self):
        self.step()
        for h in range(1, 30):      # struck, result unknown: no strike task on it
            self.st.clock = h * 3600.0
            self.assertIsNotNone(self.step([]))

    def test_a_supply_goals_depot_is_pressed(self):
        with mock.patch.object(Planner, "intel", mock.Mock(held=lambda side, oid: True)):
            self.assertTrue(self.p.held(B, "rab"))
            self.st.air_goals[B] = AirGoal("supply", ["rab", "bridge"], "x", 0.0)
            self.assertFalse(self.p.held(B, "rab"))
            self.assertTrue(self.p.held(B, "bridge"))
            self.assertTrue(self.p.held(Side.RED, "rab"))

    def test_a_supply_goals_depot_is_struck_though_nobody_draws_on_it_now(self):
        self.place("dep", 90 * KM, 60 * KM, ObjectiveType.DEPOT)
        self.assertNotIn("dep", [t.target_id for t in self.p.depot_tasks(B)])
        self.st.air_goals[B] = AirGoal("supply", ["dep"], "x", 0.0)
        self.assertIn("dep", [t.target_id for t in self.p.depot_tasks(B)])

    def test_over_when_our_army_has_it(self):
        self.step()
        self.st.objectives["rab"].owner = B
        self.step([])
        self.assertTrue(self.told[-1].endswith("our army has it"))

    def test_not_where_nothing_gets_through(self):
        self.assertIsNone(self.step(risk=0.5))

    def test_its_targets_come_first_and_the_players_are_told(self):
        self.p.plan_slot(B, 0.0, SLOT_S)
        goal = self.st.air_goals[B]
        self.assertNotIn(Side.RED, self.st.air_goals)
        t = self.strike(goal.targets[0])
        pkg, flights = self.fly(t)
        pic = Picture(self.st, self.s.theater)
        strike = next(f for f in flights if f.mission == "STRIKE")
        self.assertTrue(pic.goal_part(strike).startswith("Part of: shut down "))
        self.assertIn(pic.goal_part(strike), pic._flight_info(strike, self.st.squadrons["eagles_e"], "x"))
        self.assertIn("still open", pic.goal_line())
        self.assertEqual(Picture(self.st, self.s.theater, Side.RED).goal_line(), "")     # not the enemy's to know

    def test_survives_a_save(self):
        g = self.step()
        st = decode(CampaignState, encode(self.st), "state")
        self.assertEqual(st.air_goals[B], g)
        raw = encode(self.st)
        del raw["air_goals"]                         # a save from before them
        self.assertEqual(decode(CampaignState, raw, "state").air_goals, {})

    def test_in_our_history_only(self):
        from campaign.history import History
        h = History(self.st, self.s.theater)
        h.goal(B, "New air goal: Shut down X airbase")
        self.assertIn("Shut down X airbase", " ".join(h.lines(h.days[-1], B)[1]))
        self.assertNotIn("(ours)", " ".join(h.lines(h.days[-1], B)[1]))
        self.assertNotIn("airbase", " ".join(h.lines(h.days[-1], Side.RED)[1]))


if __name__ == "__main__":
    unittest.main()
