"""campaign/roster.py: the players, their seats and their buttons."""
import asyncio
import unittest

from campaign.intel import Intel
from campaign.model import FlightState, GroundRole, Side, Squadron
from campaign.picture import Picture
from campaign.roster import Roster
from campaign.settings import SettingsError, server_config
from tests import over_the_network
from tests.test_picture import World


class Hooks:
    def __init__(self):
        self.calls = []

    async def __call__(self, op, data):
        over_the_network(op, data)
        self.calls.append((op, data))

    def rpcs(self, method):
        return [(d["player_id"], d["args"][0]) for op, d in self.calls if op == "client_rpc" and d["method"] == method]


class RosterTests(unittest.IsolatedAsyncioTestCase):
    def test_an_account_is_one_player(self):
        """2026-12-31: a dedicated server, player 1, with the account of the player on it."""
        for pid in (1, 2):
            self.map.on_player({"kind": "player_connect", "player_id": pid, "ucid": "abc", "name": "Tex"}, self.bg)
        self.assertEqual(self.map.ucids, {2: "abc"})
        self.map.on_player({"kind": "player_disconnect", "player_id": 1}, self.bg)
        self.assertEqual(self.map.ucids, {2: "abc"})

    def setUp(self):
        self.w = World()
        self.hooks = Hooks()
        self.map = Roster(self.w.state, self.w.theater, self.hooks)
        self.tasks = []

    def bg(self, coro):
        self.tasks.append(asyncio.ensure_future(coro))

    async def settle(self):
        await asyncio.gather(*self.tasks)
        self.tasks = []

    def picture(self, pid, **kw):
        return Picture(self.w.state, self.w.theater, me=self.map.ucids.get(pid), flyable=self.map.flyable(pid),
                       intel=self.map.intel, god_view=self.map.god_for(pid), **kw)

    async def test_who_is_here(self):
        self.assertTrue(self.map.on_player({"kind": "client_hello", "player_id": 3, "version": 56}, self.bg))
        self.assertFalse(self.map.on_player({"kind": "chat_command", "player_id": 3, "text": "map"}, self.bg))   # gone
        self.assertFalse(self.map.on_player({"kind": "client_click", "player_id": 3, "key": "join:f:bai2"}, self.bg))
        await self.settle()
        self.assertEqual(self.hooks.calls, [])
        self.assertEqual(self.map.viewers[3].version, 56)
        self.map.on_player({"kind": "player_disconnect", "player_id": 3}, self.bg)
        self.assertEqual(self.map.viewers, {})

    async def test_god_view(self):
        intel = Intel(self.w.state, self.w.theater)
        site = self.w.unit("red_sa6", Side.RED, 0, 40_000, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        self.w.flight("dead1", "blue_sq", FlightState.ON_STATION, mission="DEAD")
        intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4")
        site.composition = {t: 0 for t in site.composition}   # dead, not known yet
        self.map.intel = intel
        self.map.ucids = {1: "u1", 2: "u2"}

        def sam_drawn(pid):
            return any(o.get("sym", "").startswith("sam") for o in self.picture(pid).build()["objects"])
        self.assertTrue(sam_drawn(1))                         # beliefs: the struck site as it was
        await self.map._god(1)
        self.assertFalse(self.map.god_for(1))                 # not allowed here
        self.map.god_toggle = True
        await self.map._god(1)
        self.assertFalse(sam_drawn(1))                        # the truth: dead
        self.assertIn("GOD VIEW", self.picture(1).build()["status"][0])
        self.assertTrue(sam_drawn(2))                         # only theirs
        self.assertTrue(self.map.god_for_ucid("u1"))          # their flight's kneeboards too
        self.assertFalse(self.map.god_for_ucid("u2"))
        await self.map._god(1)
        self.assertFalse(self.map.god_for(1))
        self.map.god_view = True                              # where everyone starts
        self.map.gods.clear()
        self.assertTrue(self.map.god_for(2))

    async def test_a_failing_answer_is_logged_not_raised(self):
        async def broken():
            raise RuntimeError("hooks gone")
        with self.assertLogs("campaign", "WARNING"):
            await self.map._safe(broken())

    async def test_join_and_leave_a_flight(self):
        w = self.w
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        cas = w.flight("cas3", "blue_sq", FlightState.PLANNED, mission="CAS", takeoff=w.state.clock + 3600, player=True)
        self.map.ucids[3] = "abc"
        self.assertEqual(self.picture(3).join_button(f),
                         {"label": "Join BAI2 (2 of 2 seats free)", "key": "join:f:bai2", "ok": True})
        self.assertIn("You're BAI2-1: BAI, take-off 02:35 (T-0:30:00)", self.map.join(3, "join", "bai2"))
        self.assertEqual(f.player_seats, {1: "abc"})
        self.assertEqual(self.picture(3).join_button(f)["label"], "Leave BAI2 (you're BAI2-1)")
        # One flight at a time: joining another leaves the first.
        self.assertIn("You've left BAI2", self.map.join(3, "join", "cas3"))
        self.assertEqual((f.player_seats, cas.player_seats), ({1: None}, {1: "abc"}))
        self.map.join(3, "leave", "cas3")
        self.assertEqual(cas.player_seats, {1: None})

    async def test_only_flights_the_players_dcs_can_fly(self):
        # The host joined an F-16 flight without the F-16 installed: DCS never put them in (Run 70).
        w = self.w
        bai = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        w.state.squadrons["vipers"] = Squadron("vipers", Side.BLUE, "Vipers", "F-16C_50", "blue_ab", {"SEAD"}, 8, 0, 8,
                                               True)
        sead = w.flight("sead5", "vipers", FlightState.PLANNED, mission="SEAD", takeoff=w.state.clock + 1800, player=True)
        self.map.on_player({"kind": "client_hello", "player_id": 3, "version": 31,
                            "modules": "A-10C_2,FA-18C,JF-17,Su-25T,TF-51D"}, self.bg)
        self.map.ucids[3] = "abc"
        self.assertTrue(self.picture(3).join_button(bai)["ok"])                  # a Hornet: yes
        self.assertEqual(self.picture(3).join_button(sead), {"label": "SEAD5: needs the F-16C module", "key": "", "ok": False})
        self.assertIn("your DCS doesn't have the F-16C module", self.map.join(3, "join", "sead5"))
        self.assertNotIn("abc", sead.player_seats.values())
        self.map.on_player({"kind": "client_hello", "player_id": 3, "version": 30}, self.bg)   # says nothing
        self.assertIsNone(self.map.flyable(3))

    def test_who_cant_join(self):
        w = self.w
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        self.assertEqual(self.map.join(3, "join", "bai2"), "Can't tell who you are yet: try again in a moment")
        self.map.on_player({"kind": "player_connect", "player_id": 3, "ucid": "abc", "name": "Viper"}, self.bg)
        f.player_seats, f.committed = {1: "x", 2: "y"}, True
        self.assertEqual(self.map.join(3, "join", "bai2"), "BAI2 is committed: its other seats are AI")
        f.player_seats, f.committed, f.state = {}, False, FlightState.ENROUTE
        self.assertEqual(self.map.join(3, "join", "bai2"), "BAI2 has taken off")
        f.player_preferred = False
        self.assertEqual(self.map.join(3, "join", "bai2"), "That flight isn't one players can fly")

    def test_a_full_flight_grows_for_its_players(self):
        w = self.w
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        for pid, ucid in ((1, "a"), (2, "b"), (3, "c"), (4, "d"), (5, "e")):
            self.map.on_player({"kind": "player_connect", "player_id": pid, "ucid": ucid, "name": ucid.upper()}, self.bg)
        self.map.join(1, "join", "bai2")
        self.map.join(2, "join", "bai2")
        me = Picture(w.state, w.theater, me="c")
        self.assertEqual(me.join_button(f), {"label": "Join BAI2 as BAI2-3 (adds a jet)", "key": "join:f:bai2",
                                             "ok": True})
        self.assertIn("You're BAI2-3", self.map.join(3, "join", "bai2"))
        self.assertIn("a 4-ship now", self.map.join(4, "join", "bai2"))
        self.assertEqual((f.aircraft, f.planned_size), (4, 2))
        self.assertEqual(self.map.join(5, "join", "bai2"), "BAI2 is full (4 jets, the most a flight can have)")
        self.assertEqual(Picture(w.state, w.theater, me="e").join_button(f)["label"],
                         "BAI2 is full (4 jets, the most a flight can have)")
        # Seat 3 leaves: its jet stays (seat 4's behind it), the AI's if nobody takes it.
        self.map.join(3, "leave", "bai2")
        self.assertEqual(f.aircraft, 4)
        self.assertEqual(self.map.join(5, "join", "bai2")[:13], "You're BAI2-3")
        # The last two leave: back to the planned two.
        self.assertEqual(self.map.join(4, "leave", "bai2"), "You've left BAI2: it's back to 3 jets")
        self.assertEqual(self.map.join(5, "leave", "bai2"), "You've left BAI2: it's back to 2 jets")
        self.assertEqual((f.aircraft, f.planned_size, f.player_seats), (2, 0, {1: "a", 2: "b"}))
        # Only from the squadron's spare jets: 10 ready, 2 in this flight, 7 in another.
        w.flight("other", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, aircraft=7)
        self.assertIn("You're BAI2-3", self.map.join(3, "join", "bai2"))
        self.assertEqual(self.map.join(4, "join", "bai2"), "BAI2 is full, and VFA-1 has no more jets ready")
        # Moving to another flight gives the jet back.
        w.flight("cas3", "blue_sq", FlightState.PLANNED, mission="CAS", takeoff=w.state.clock + 3600, player=True)
        self.assertIn("You've left BAI2", self.map.join(3, "join", "cas3"))
        self.assertEqual(f.aircraft, 2)

    def test_max_flight_size_setting(self):
        self.assertEqual(server_config({}).max_flight_size, 4)
        self.assertEqual(server_config({"max_flight_size": 2}).max_flight_size, 2)
        with self.assertRaises(SettingsError):
            server_config({"max_flight_size": 5})
        w = self.w
        f = w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=w.state.clock + 1800, player=True)
        f.player_seats = {1: "x", 2: "y"}
        self.assertEqual(Picture(w.state, w.theater, me="c", max_flight=2).join_button(f)["label"],
                         "BAI2 is full (2 jets, the most a flight can have)")

    def test_territory_cache(self):
        t1 = self.map.terrain()
        self.assertIs(self.map.terrain(), t1)
        self.w.state.objectives["east_town"].owner = Side.BLUE
        self.assertIsNot(self.map.terrain(), t1)

    def test_the_missions_time_of_day(self):
        # DCS says 09:30 (abs) while the campaign clock is at 02:05: players' times follow DCS.
        self.map.set_mission({"abs": 9.5 * 3600, "weather": {"preset": "Preset1"}}, self.w.state.clock)
        self.assertEqual(self.picture(1, tod_offset=self.map.tod_offset, weather=self.map.weather).build()["status"],
                         ["Day 2  09:30", "Few clouds"])   # the campaign's day


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def test_southern_syria_has_a_roster(self):
        from campaign.scenarios.southern_syria import make
        from campaign.server import Engine
        from campaign.settings import load_settings

        async def mission(op, data):
            return {}
        e = Engine(load_settings(None), make(), mission_call=mission, hooks_call=Hooks())
        self.assertEqual((e.roster.intel.name, e.roster.god_view), ("intel", False))   # item 28: beliefs drawn
        self.assertEqual(e.air.on_passed.__name__, "on_dcs_waypoint")   # RECON flights in DCS take their film
        e.on_player({"kind": "client_hello", "player_id": 2, "version": 56})
        e.news("coalition attacks Jabab")
        await asyncio.gather(*e.tasks)
        self.assertIn("Coalition attacks Jabab", e.roster.news(2)[-1])


if __name__ == "__main__":
    unittest.main()
