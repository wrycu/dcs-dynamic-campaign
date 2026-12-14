"""Victory and defeat (backlog item 19): campaign/victory.py, the scenario's [victory], and the
server stopping the war at its end."""
import asyncio
import json
import unittest

from campaign.model import FlightState, GroundRole, Side
from campaign.persist import dumps, loads
from campaign.scenario_file import ScenarioError, build_state
from campaign.victory import Start, Victory, WinRule
from campaign.warmap import WarMap
from tests.test_scenario_file import THEATER, TOML, Geography, load
from tests import test_server
from tests.test_warmap import Hooks, World

DAY = 86400.0


def tanks(w, uid, side, n, role=GroundRole.ARMOR):
    return w.unit(uid, side, 0, 0, {"T-72B": n}, role)


class VictoryTests(unittest.TestCase):
    def setUp(self):
        self.w = World()   # blue holds blue_ab and west_town; red east_town, red_ab, red_depot
        self.blue = tanks(self.w, "blue_tanks", Side.BLUE, 10)
        self.red = tanks(self.w, "red_tanks", Side.RED, 20)
        tanks(self.w, "red_sam", Side.RED, 6, GroundRole.SAM)   # not part of the army
        self.ended = []

    def test_holding_the_objectives_wins(self):
        v = Victory(self.w.state, self.w.theater, {Side.BLUE: WinRule(hold=["east_town", "red_ab"])},
                    side_names={Side.BLUE: "Coalition"}, on_end=self.ended.append)
        self.w.state.objectives["east_town"].owner = Side.BLUE
        self.assertIsNone(v.check(3600))                  # one of two: not yet
        self.w.state.objectives["red_ab"].owner = Side.BLUE
        r = v.check(7200)
        self.assertEqual((r.winner, r.why, r.t), (Side.BLUE, "Coalition holds East Town and Red Ab", 7200))
        self.assertEqual(self.ended, [r])
        self.w.state.objectives["red_ab"].owner = Side.RED
        self.assertIs(v.check(9000), r)                   # it stays won, and is told once
        self.assertEqual(len(self.ended), 1)

    def test_a_broken_army_and_the_time_limit(self):
        v = Victory(self.w.state, self.w.theater, {Side.RED: WinRule(enemy_army_below=0.4, after_days=30)},
                    side_names={Side.BLUE: "Coalition", Side.RED: "Syria"})
        self.blue.composition["T-72B"] = 4                # 40%: not below
        self.assertIsNone(v.check(DAY))
        self.assertEqual(v.goals(), ["Syria wins: Coalition's army below 40% (now 40%); or hold out 30 days (day 2 now)"])
        self.blue.composition["T-72B"] = 3
        self.assertEqual(v.check(DAY).why, "Coalition's army is broken: 3 of its 10 vehicles left")
        v2 = Victory(self.w.state, self.w.theater, {Side.RED: WinRule(after_days=30)}, side_names={Side.RED: "Syria"})
        self.assertIsNone(v2.check(30 * DAY - 1))
        self.assertEqual(v2.check(30 * DAY).why, "Syria held out for 30 days")

    def test_the_start_is_kept_in_the_save(self):
        v = Victory(self.w.state, self.w.theater, {Side.RED: WinRule(enemy_army_below=0.5)},
                    start=Start({Side.BLUE: 30, Side.RED: 20}, {Side.BLUE: 2, Side.RED: 3}))
        self.assertAlmostEqual(v.share(Side.BLUE), 10 / 30)
        again = Victory(self.w.state, self.w.theater, v.rules)   # its own start would be 10
        again.restore(json.loads(json.dumps(v.export())))   # through the save's JSON
        self.assertEqual(again.start_army[Side.BLUE], 30)
        self.assertEqual(again.check(5.0).winner, Side.RED)
        back = Victory(self.w.state, self.w.theater, {})
        back.restore(again.export())
        self.assertTrue(back.over)
        self.assertEqual(back.result.why, again.result.why)

    def test_the_summary(self):
        self.w.state.squadrons["red_sq"].lose([1, 2])
        v = Victory(self.w.state, self.w.theater, {Side.BLUE: WinRule(hold=["east_town"])},
                    side_names={Side.BLUE: "Coalition", Side.RED: "Syria"})
        self.assertEqual(v.summary(), [])
        self.w.state.objectives["east_town"].owner = Side.BLUE
        self.red.composition["T-72B"] = 5
        v.check(3 * DAY + 60)
        self.assertEqual(v.summary(), [
            "Campaign over: Coalition wins on day 4",
            "Coalition holds East Town",
            "Objectives: Coalition 3 (started with 2), Syria 2 (3)",
            "Army left: Coalition 10 of 10 vehicles, Syria 5 of 20",
            "Aircraft lost: Coalition 0, Syria 2"])
        self.assertEqual(v.status_lines(), v.summary())


class ScenarioVictoryTests(unittest.TestCase):
    def test_read_and_checked(self):
        sd = load(TOML + '[victory.blue]\nhold = ["town_big"]\n[victory.red]\nafter_days = 30\nenemy_army_below = 0.4\n')
        self.assertEqual(sd.victory[Side.BLUE], WinRule(hold=["town_big"]))
        self.assertEqual(sd.victory[Side.RED], WinRule(enemy_army_below=0.4, after_days=30.0))
        build_state(sd, THEATER, Geography())
        self.assertEqual(load(TOML).victory, {})          # no [victory]: never ends

    def test_errors(self):
        for text, err in [('[victory.green]\nafter_days = 3\n', "blue or red"),
                          ('[victory.red]\nafter = 3\n', "unknown keys"),
                          ('[victory.red]\nenemy_army_below = 40\n', "between 0 and 1"),
                          ('[victory.red]\nafter_days = 0\n', "above 0"),
                          ('[victory.red]\n', "no way to win"),
                          ('[victory.blue]\nhold = "town_big"\n', "list of objective ids")]:
            with self.subTest(text), self.assertRaisesRegex(ScenarioError, err):
                load(TOML + text)
        sd = load(TOML + '[victory.blue]\nhold = ["far_away"]\n')
        with self.assertRaisesRegex(ScenarioError, "far_away.*isn't an objective in play"):
            build_state(sd, THEATER, Geography())


class EndTests(unittest.IsolatedAsyncioTestCase):
    """The server once a side has won: the clock holds, no fast time, everyone told, kept in the save."""
    make, connect, report = (test_server.EngineTests.make, test_server.EngineTests.connect,
                             test_server.EngineTests.report)

    def scenario(self, after_s):
        class Ends(test_server.TestScenario):
            def systems(self, engine):
                return [Victory(engine.state, None, {Side.RED: WinRule(after_days=after_s / DAY)},
                                side_names={Side.RED: "Syria"}, on_end=engine.war_over)]
        return Ends()

    async def test_the_war_stops(self):
        e = self.make(self.scenario(60))
        await self.connect(e)
        far = ({"x": 0, "y": 0},)
        await self.report(e, 0, far)
        await self.report(e, 30, far)
        self.assertFalse(e.over)
        with self.assertLogs("campaign", "INFO") as logs:
            await self.report(e, 63, far)
        self.assertTrue(e.over)
        self.assertEqual(e.state.clock, 63)
        self.assertTrue(any("CAMPAIGN OVER" in line and "Syria held out" in line for line in logs.output))
        for _ in range(5):
            await asyncio.sleep(0)
        self.assertTrue(any("Campaign over: Syria wins" in m for m in self.dcs.messages))
        await self.report(e, 600, far)
        self.assertEqual(e.state.clock, 63)              # the clock holds
        self.assertEqual(e.speed_block(), "the war is over")
        self.assertTrue(e.set_speed(4).startswith("The war stays at real time: the war is over"))
        self.assertIn("Campaign over: Syria wins on day 1", e.status_text())
        again = self.make(self.scenario(60), loads(dumps(e.snapshot())))   # a restart keeps it over
        self.assertTrue(again.over)

    async def test_status_says_what_ends_it(self):
        e = self.make(self.scenario(30 * DAY))
        await self.connect(e)
        self.assertIn("Syria wins: hold out 30 days (day 1 now)", e.status_text())


class WarMapEndTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.w = World()
        self.w.state.objectives["east_town"].owner = Side.BLUE
        self.v = Victory(self.w.state, self.w.theater, {Side.BLUE: WinRule(hold=["east_town"])},
                         side_names={Side.BLUE: "Coalition"})

    def test_the_panel_shows_the_summary_and_no_flights(self):
        self.w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=self.w.state.clock + 1800,
                      player=True)
        self.assertEqual(len(self.w.picture()["flights"]), 1)
        self.v.check(self.w.state.clock)
        spec = self.w.picture(ended=self.v.summary())
        self.assertEqual(spec["status"][0], "CAMPAIGN OVER: COALITION WINS ON DAY 2")
        self.assertEqual(spec["tabs"]["war"][0], "Coalition holds East Town")
        self.assertEqual(spec["flights"], [])
        self.assertEqual(spec["flights_none"], "none: the war is over")

    def test_nobody_joins_a_flight(self):
        f = self.w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=self.w.state.clock + 1800,
                          player=True)
        m = WarMap(self.w.state, self.w.theater, Hooks())
        m.victory = self.v
        m.ucids[3] = "abc"
        self.assertTrue(m.join(3, "join", "bai2").startswith("You're BAI2-1"))
        self.v.check(self.w.state.clock)
        m.join(3, "leave", "bai2")
        self.assertEqual(m.join(3, "join", "bai2"), "The war is over: no more flights")
        self.assertEqual(f.player_seats.get(1), None)


if __name__ == "__main__":
    unittest.main()
