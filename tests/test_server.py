import asyncio
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock
from pathlib import Path

from campaign.bubble import NM
from campaign.model import Flight, FlightState, GroundRole, Pos, Side, SpawnState
from campaign.persist import dumps, loads
from campaign.protocol import Hello
from campaign.scenarios.khalkhalah import Khalkhalah
from campaign.server import Engine, Scenario, System, WarClock, load_scenario
from campaign.session import Session
from campaign.settings import SettingsError, load_settings, server_config
from tests.test_spawner import FakeDCS

ROOT = Path(__file__).resolve().parent.parent
HOME = {"x": -216085.3, "y": 52697.5}
FAR = {"x": HOME["x"] - 100 * NM, "y": HOME["y"]}   # exactly 100 nm south: the far base


class FakeMission(FakeDCS):
    """The mission bridge as the server uses it: spawning, plus queries, drawings and messages."""

    def __init__(self):
        super().__init__()
        self.messages: list[str] = []

    async def call(self, op, data):
        if op in ("spawn_group", "despawn_group"):
            return await super().call(op, data)
        self.calls.append((op, data))
        if op == "query" and data["what"] == "airbases":
            return {"airbases": [{"name": "Khalkhalah", "id": 18, "pos": HOME, "alt": 700},
                                 {"name": "Mafraq", "id": 30, "pos": FAR, "alt": 600}]}
        if op == "query" and data["what"] == "parking":
            return {"spots": [{"term": i, "type": 68, "pos": HOME, "dist_rw": i} for i in range(1, 5)]}
        if op == "message":
            self.messages.append(data["text"])
        return None


def settings():
    s = load_settings(ROOT / "config" / "campaign.example.toml")
    s.squadrons = {}   # the scenarios' own, whatever this PC's operator picked
    return s


def player_at(pos, t):
    return {"players": [{"pos": dict(pos)}], "groups": []}


class Recorder(System):
    name = "recorder"

    def __init__(self, log):
        self.log = log

    def advance(self, t0, t1):
        self.log.append(("advance", t0, t1))

    async def tick(self):
        self.log.append(("tick",))


class Broken(System):
    name = "broken"

    async def tick(self):
        raise RuntimeError("boom")


class TestScenario(Khalkhalah):
    def __init__(self, extra=()):
        super().__init__()
        self.extra = list(extra)
        self.setups = 0

    def systems(self, engine):
        return self.extra

    async def setup(self, engine):
        self.setups += 1
        await super().setup(engine)


class SettingsTests(unittest.TestCase):
    def test_shipped_config(self):
        s = settings()
        self.assertEqual((s.server.port, s.server.slot_sides, s.server.player_start), (7341, [0, 2], "hot"))
        self.assertEqual(s.bubble.ground_spawn, 20 * NM)

    def test_defaults_without_a_file(self):
        self.assertEqual(load_settings(None).server.save, "build/saves/campaign.json")
        self.assertEqual(load_settings(None).server.player_start, "hot")
        self.assertEqual(server_config({"player_start": "cold"}).player_start, "cold")

    def test_errors(self):
        for bad in ({"prot": 1}, {"port": "7341"}, {"port": 0}, {"slot_sides": [3]}, {"autosave_s": True},
                    {"player_start": "warm"}, {"player_start": 1}):
            with self.assertRaises(SettingsError, msg=bad):
                server_config(bad)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text("[sever]\nport = 1\n")
            with self.assertRaises(SettingsError):
                load_settings(p)


class ClockTests(unittest.TestCase):
    def test_steps(self):
        c = WarClock()
        self.assertEqual(c.step(100), 0)    # first report: nothing to measure from
        self.assertEqual(c.step(103), 3)
        self.assertEqual(c.step(1000), 120)  # a stall or pause is capped
        self.assertEqual(c.step(5), 0)      # a new mission run restarts model time
        c.reset()
        self.assertEqual(c.step(50), 0)


class EngineTests(unittest.IsolatedAsyncioTestCase):
    def make(self, scenario=None, snap=None):
        self.dcs = FakeMission()
        self.hooks = []

        async def hooks_call(op, data):
            self.hooks.append((op, data))

        return Engine(settings(), scenario or TestScenario(), snap, mission_call=self.dcs.call, hooks_call=hooks_call)

    async def connect(self, e, new_run=True, spawned=()):
        await e.mission_connected(Hello(run_id="r1", map="Syria", spawned=list(spawned)), new_run)

    async def report(self, e, t, players=(HOME,)):
        data = self.dcs.telemetry([(p["x"], p["y"]) for p in players])
        e.on_telemetry(t, data)
        await e.tick()

    async def test_first_connection_sets_up_the_scenario_once(self):
        e = self.make()
        await self.connect(e)
        self.assertTrue(e.ready)
        self.assertEqual(sorted(e.state.ground_units), ["armor1", "blue1", "mech1", "near1", "sa6"])
        self.assertEqual(sorted(e.state.flights), ["blucas", "bluferry", "redferry"])
        self.assertEqual(e.state.squadrons["blue_far"].base_id, "Mafraq")
        await self.connect(e, new_run=True)
        self.assertEqual(e.scenario.setups, 1)
        ops = [op for op, _ in self.dcs.calls]
        self.assertIn("warehouse_set", ops)
        self.assertIn("menu", ops)

    async def test_clock_follows_model_time(self):
        e = self.make()
        await self.connect(e)
        await self.report(e, 1000, players=({"x": 0, "y": 0},))
        self.assertEqual(e.state.clock, 0)
        await self.report(e, 1003, players=({"x": 0, "y": 0},))
        await self.report(e, 1063, players=({"x": 0, "y": 0},))
        self.assertEqual(e.state.clock, 63)

    async def test_ground_bubble_spawns_around_the_player(self):
        e = self.make()
        await self.connect(e)
        await self.report(e, 0)
        spawned = sorted(u.id for u in e.state.ground_units.values() if u.spawn is SpawnState.SPAWNED)
        self.assertEqual(spawned, ["armor1", "blue1", "near1"])  # within 20 nm; the SA-6 is 32 nm out

    async def test_flights_fly_without_dcs_when_nobody_is_near(self):
        e = self.make()
        await self.connect(e)
        far_away = ({"x": HOME["x"], "y": HOME["y"] + 300 * NM},)
        for t in range(0, 400, 3):
            await self.report(e, t, players=far_away)
        cas = e.state.flights["blucas"]
        self.assertEqual((cas.state, cas.spawn), (FlightState.ENROUTE, SpawnState.AGGREGATED))
        self.assertEqual(e.state.squadrons["blue_home"].aircraft_ready, 6)
        self.assertNotIn("spawn_group", [op for op, _ in self.dcs.calls])

    async def test_tick_order_and_a_failing_system(self):
        log = []
        e = self.make(TestScenario([Broken(), Recorder(log)]))
        await self.connect(e)
        with self.assertLogs("campaign", "ERROR") as logs:
            await self.report(e, 0)
            await self.report(e, 3)
        self.assertIn("broken failed this tick", logs.output[0])
        self.assertEqual(log, [("tick",), ("advance", 0.0, 3.0), ("tick",)])
        self.assertTrue(any(u.spawn is SpawnState.SPAWNED for u in e.state.ground_units.values()))

    async def test_save_and_resume(self):
        e = self.make()
        await self.connect(e)
        await self.report(e, 0)
        await self.report(e, 30)
        text = dumps(e.snapshot())
        snap = loads(text)
        self.assertEqual((snap.extra["scenario"], snap.extra["scenario_ready"]), ("khalkhalah", True))
        scenario = TestScenario()
        e2 = self.make(scenario, snap)
        self.assertTrue(e2.ready)
        self.assertEqual(e2.state.clock, 30)
        # The same mission run still has the groups: they are kept, not respawned.
        groups = [u.dcs_group for u in e2.state.ground_units.values() if u.spawn is SpawnState.SPAWNED]
        self.dcs.groups = {g: [{"name": f"{g}#1", "type": "T-72B", "x": 0, "y": 0}] for g in groups}
        await self.connect(e2, new_run=False, spawned=groups)
        self.assertEqual(scenario.setups, 0)
        self.assertEqual(sorted(g for g in groups), sorted(u.dcs_group for u in e2.state.ground_units.values()
                                                           if u.spawn is SpawnState.SPAWNED))

    def cas_in_dcs(self, e, north_nm):
        """Put Blue CAS in DCS, north_nm north of the field (it attacks armor1, 13 nm north)."""
        cas = e.state.flights["blucas"]
        cas.spawn, cas.state, cas.dcs_group = SpawnState.SPAWNED, FlightState.ENROUTE, "fl:blucas"
        self.move_cas(north_nm)
        return cas

    def move_cas(self, north_nm):
        self.dcs.groups["fl:blucas"] = [{"name": "fl:blucas#1", "type": "FA-18C_hornet",
                                         "x": HOME["x"] + north_nm * NM, "y": HOME["y"]}]

    # The player is 40 nm south: too far for armor1 (53 nm) and blue1 (38 nm) to be in DCS, close
    # enough for the CAS flight (45 nm) to stay in DCS.
    SOUTH = ({"x": HOME["x"] - 40 * NM, "y": HOME["y"]},)

    async def test_an_ai_flights_target_stays_in_dcs(self):
        # Run 15: a target left DCS under an inbound AI flight, which found nothing and went home.
        e = self.make()
        await self.connect(e)
        await self.report(e, 0)                          # the player at the field: armor1 spawns
        armor = e.state.ground_units["armor1"]
        self.assertIs(armor.spawn, SpawnState.SPAWNED)
        cas = self.cas_in_dcs(e, 5)
        for t in range(3, 400, 3):                       # the player leaves; the CAS is inbound
            await self.report(e, t, players=self.SOUTH)
        self.assertIs(cas.spawn, SpawnState.SPAWNED)
        self.assertIs(armor.spawn, SpawnState.SPAWNED)
        self.assertIs(e.state.ground_units["blue1"].spawn, SpawnState.AGGREGATED)   # only the target stays
        cas.next_wp = 3                                  # attack over, heading home
        for t in range(400, 600, 3):
            await self.report(e, t, players=self.SOUTH)
        self.assertIs(armor.spawn, SpawnState.AGGREGATED)

    async def test_an_ai_flights_target_spawns_as_it_arrives(self):
        e = self.make()
        await self.connect(e)
        self.cas_in_dcs(e, -20)                          # 33 nm from armor1
        await self.report(e, 0, players=self.SOUTH)
        self.assertIs(e.state.ground_units["armor1"].spawn, SpawnState.AGGREGATED)
        self.move_cas(-5)                                # 18 nm
        await self.report(e, 3, players=self.SOUTH)
        self.assertIs(e.state.ground_units["armor1"].spawn, SpawnState.SPAWNED)

    async def test_ghosts_count_for_the_bubbles_only(self):
        self.dcs = FakeMission()
        e = Engine(settings(), TestScenario(), mission_call=self.dcs.call, ghosts=["000/13"])   # on armor1
        await self.connect(e)
        await self.report(e, 0, players=self.SOUTH)
        self.assertIs(e.state.ground_units["armor1"].spawn, SpawnState.SPAWNED)
        self.assertIs(e.state.ground_units["sa6"].spawn, SpawnState.AGGREGATED)   # 34 nm from the ghost
        self.assertEqual(len(e.players), 1)              # Status still sees only the real player
        self.assertIn(("draw", "GHOST 1 (000/13)"), [(op, d.get("text")) for op, d in self.dcs.calls])

    async def test_players_waiting_for_their_ride_count_for_the_bubbles(self):
        # Backlog item 48: a player waiting for their ride counts as at their jet (here, on armor1).
        from campaign.rides import Rides
        e = self.make()
        await self.connect(e)
        a = e.state.ground_units["armor1"].pos
        rides = Rides(e)   # the real inject; only who's waiting is made up
        rides.waiting_players = lambda seen=(): [{"name": "WAITING Uzi 4-1", "waiting": True, "pos": {"x": a.x, "y": a.y}}]

        class Session:   # this test scenario has no map layer, so no session of its own
            _rules_sent = None

            def __init__(self):
                self.rides = rides

            def on_event(self, data): pass
            def on_player(self, data): pass
            async def tick(self): pass
            async def push_rules(self): pass
            async def on_mission(self): pass

        e.session = Session()
        await self.report(e, 0, players=self.SOUTH)
        self.assertIs(e.state.ground_units["armor1"].spawn, SpawnState.SPAWNED)
        self.assertIs(e.state.ground_units["sa6"].spawn, SpawnState.AGGREGATED)
        self.assertEqual(len(e.players), 1)              # status sees only the real player

    async def test_hooks_get_slot_rules(self):
        e = self.make()

        class Conn:
            src = "hooks"

        await e.on_hello(Conn(), Hello(run_id="h1"), True)
        self.assertEqual(self.hooks, [("slot_rules", {"allowed_sides": [0, 2]})])

    async def test_an_engine_started_mid_mission_learns_whos_there(self):
        players = [{"id": 1, "ucid": "srv", "name": "Server", "side": 0, "slot": ""},
                   {"id": 7, "ucid": "abc", "name": "Viper", "side": 2, "slot": "44", "script": 56, "modules": "FA-18C"}]

        async def hooks_call(op, data):
            return players if op == "players" else {}
        e = Engine(settings(), load_scenario("southern_syria"), mission_call=FakeMission().call, hooks_call=hooks_call)
        up = {"hooks"}
        e.bridge = SimpleNamespace(connected=lambda src: str(getattr(src, "value", src)) in up)
        await e.recall_players()                 # the Hooks first: no mission yet, so slots mean nothing
        self.assertEqual((e.roster.ucids, e.roster.pilots["abc"]), ({7: "abc"}, "Viper"))      # not the dedicated server itself
        self.assertEqual((sorted(e.roster.viewers), e.session.rides.hellos), ([7], {7: 56}))
        self.assertEqual((e.session.rides.slot_of, e.told_players), ({}, False))
        up.add("mission")
        e.session.room.slot = "44"
        await e.recall_players()
        self.assertEqual((e.session.rides.slot_of, e.session.room.inside, e.told_players), ({7: "44"}, {7}, True))
        # 2026-12-31: the server's logged in with the account of one of its players, client script and all
        players[0].update(ucid="abc", script=57)
        await e.recall_players()
        self.assertEqual(e.roster.ucids, {7: "abc"})
        # a player who hosts from DCS, not in a slot yet
        players[:] = [{"id": 1, "ucid": "host", "name": "Host", "side": 0, "slot": "", "script": 57}]
        await e.recall_players()
        self.assertEqual(e.roster.ucids, {7: "abc", 1: "host"})
        await asyncio.gather(*e.tasks, return_exceptions=True)

    async def test_stopped_while_dcs_is_paused(self):
        """2026-12-31: nobody on the server, so DCS paused and didn't answer: 10 s for each static to remove, and no save till then."""
        from campaign import server as mod
        from campaign.bridge import BridgeError
        from tests.test_bridge import FakeClient
        cfg = settings()
        cfg.server.port = 0
        e = Engine(cfg, load_scenario("southern_syria"))
        e.radio = e.skyeye = SimpleNamespace(start=lambda: None, close=mock.AsyncMock())
        e.refresh_first, e.on_hello = mock.AsyncMock(), mock.AsyncMock()
        e.fresh = False
        failed, saved = [], []
        e.save_now = lambda: saved.append(len(failed))

        async def tick():
            async with e.tick_lock:
                for n in range(50):
                    try:
                        await e.mission_call("remove_static", {"name": str(n)})
                    except BridgeError:
                        failed.append(n)
        stop = asyncio.Event()
        with mock.patch.object(mod, "STOP_WAIT_S", 0.1):
            running = asyncio.ensure_future(e.run(stop))
            while e.bridge is None or not e.bridge.port:
                await asyncio.sleep(0.01)
            dcs = FakeClient("mission")
            await dcs.connect(e.bridge.port)
            while not e.bridge.connected("mission"):
                await asyncio.sleep(0.01)
            ticking = asyncio.ensure_future(tick())
            await asyncio.sleep(0.05)
            stop.set()
            await asyncio.wait_for(running, 5)
        await ticking
        self.assertEqual(saved, [50])          # once, after the tick was through

    async def test_a_big_message_to_a_player_goes_in_pieces(self):
        from campaign.parts import PART, PARTS_VERSION
        from campaign.roster import Viewer
        sent = []

        async def hooks_call(op, data):
            sent.append((op, data))
            return {}
        e = Engine(settings(), load_scenario("southern_syria"), mission_call=FakeMission().call, hooks_call=hooks_call)
        e.roster.viewers = {7: Viewer(7, version=PARTS_VERSION), 8: Viewer(8, version=PARTS_VERSION - 1)}
        big = {"map": 'a "quoted" \\ \u00e9\n' * PART}
        for pid, args in ((7, [{"live": 1}]), (8, [big]), (7, [big])):
            await e.hooks_call("client_rpc", {"player_id": pid, "method": "campaignRoom", "args": args})
        self.assertEqual([d["method"] for _, d in sent[:2]], ["campaignRoom"] * 2)      # small; and a script that can't
        cut = [d["args"][0] for _, d in sent[2:]]
        self.assertEqual({(d["player_id"], d["method"]) for _, d in sent[2:]}, {(7, "campaignPart")})
        self.assertEqual([(p["part"], p["parts"], p["method"]) for p in cut], [(i, len(cut), "campaignRoom") for i in range(1, len(cut) + 1)])
        self.assertLessEqual(max(len(p["text"]) for p in cut), PART)
        self.assertEqual(len({p["id"] for p in cut}), 1)
        self.assertEqual(json.loads("".join(p["text"] for p in cut)), [big])

    async def test_a_crash_under_players_gets_a_mission_with_their_jets(self):
        e = self.make()
        real = e.mission_call

        async def call(op, data, **kw):
            if op == "query" and data["what"] == "mission":
                return {"date": {"Year": 1991, "Month": 6, "Day": 1}, "abs": 0.0, "campaign": e.campaign_id}
            return await real(op, data, **kw)
        e.mission_call = call
        await self.connect(e)
        loads = []

        async def catch_up(when):
            loads.append(when)
            return True
        e.session = mock.Mock(catch_up=catch_up, building=False, loading_until=0.0, e=e, loaded_file="")
        e.session.rides.rides = {}
        e.session.rebuild_block = lambda: Session.rebuild_block(e.session)
        e.lost_jets = True
        e.players = [{"player": "Viper", "type": "FA-18C_hornet"}]     # DCS's last report before it stopped
        await self.connect(e)
        self.assertEqual((len(loads), e.lost_jets), (1, False))     # once: the one it loads has them

    async def test_status(self):
        e = self.make()
        await self.connect(e)
        text = e.status_text()
        self.assertIn("CAMPAIGN khalkhalah", text)
        self.assertIn("Blue CAS: 2x CAS FA-18C_hornet from Khalkhalah, takeoff T+0:05", text)
        await self.report(e, 0)
        await asyncio.gather(*e.tasks)
        text = e.status_text()
        self.assertIn("armor1: 8 veh [DCS] 355M 13 nm", text)   # true north, 5° E variation
        self.assertIn("Red Ferry: 2x FERRY enroute [engine] 355M 60 nm 20,000 ft", text)
        self.assertIn("armor1: spawned, 8 vehicles", self.dcs.messages)       # the test scenario announces
        self.assertIn("Red Ferry: took off (not in DCS)", self.dcs.messages)
        e.on_event({"kind": "menu_select", "key": "status"})
        await asyncio.gather(*e.tasks)
        self.assertTrue(any(m.startswith("CAMPAIGN") for m in self.dcs.messages))

    async def test_a_new_campaign_its_own_seed(self):
        e = Engine(settings(), load_scenario("southern_syria"), mission_call=FakeDCS().call)
        self.assertEqual(e.state.seed, e.campaign_id)   # where its units start, which targets go first
        again = Engine(settings(), load_scenario("southern_syria"), loads(dumps(e.snapshot())),
                       mission_call=FakeDCS().call)
        self.assertEqual((again.state.seed, again.campaign_id), (e.state.seed, e.campaign_id))
        self.assertEqual({k: q.base_id for k, q in again.state.squadrons.items()},
                         {k: q.base_id for k, q in e.state.squadrons.items()})

    async def test_scenario_with_its_systems_saves(self):
        e = Engine(settings(), load_scenario("southern_syria"), mission_call=FakeDCS().call)
        snap = loads(dumps(e.snapshot()))
        self.assertIn("ground_war", snap.extra["systems"])

    async def test_scenario_plans_flights_that_land_at_their_dcs_base(self):
        from campaign.model import Waypoint
        sc = load_scenario("southern_syria")
        e = Engine(settings(), sc, mission_call=FakeMission().call)
        self.assertEqual([s.name for s in e.systems], ["ground_war", "air_war", "intel", "planner", "diverts", "pushes", "reactions", "victory", "messages", "weather", "comms",
                                                     "debriefs", "pilots", "history"])
        self.assertIsNotNone(e.air_bubble.on_waypoint)
        e.state.clock = 60.0
        for s in e.systems:
            s.advance(0.0, 60.0)
        planned = [f for f in e.state.flights.values() if f.state is FlightState.PLANNED]
        self.assertTrue(planned)
        f = planned[0]
        base = f.waypoints[-1].params["base"]
        e.airbases = {sc.theater.objectives[base].dcs_airbase: {"name": "x", "id": 42, "pos": {"x": 0, "y": 0}}}
        e.prepare_flight(f)
        self.assertEqual(f.waypoints[-1].params["airdrome_id"], 42)
        # A base DCS doesn't know: fly there instead of landing.
        g = planned[1]
        e.airbases = {}
        e.prepare_flight(g)
        self.assertIsNone(g.waypoints[-1].action)

    async def test_save_file_written(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "c.json"
            e = Engine(settings(), TestScenario(), mission_call=FakeMission().call, save_path=path)
            await self.connect(e)
            self.assertTrue(path.exists())
            self.assertIn('"scenario": "khalkhalah"', path.read_text())

    def test_load_scenario(self):
        self.assertIsInstance(load_scenario("khalkhalah"), Scenario)
        with self.assertRaises(SystemExit):
            load_scenario("nope")



class PlayersStrikes(unittest.IsolatedAsyncioTestCase):
    """A player's jet has its seat's name in DCS (``Enfield 1-1``): what it does is its flight's."""

    async def test_a_players_kills_bombs_and_the_sams_shooting_at_them_reach_intel(self):
        e = Engine(settings(), load_scenario("southern_syria"), mission_call=FakeMission().call)
        st = e.state
        intel = next(s for s in e.systems if s.name == "intel")
        sq = next(s for s in st.squadrons.values() if s.side is Side.BLUE)
        f = st.flights["p1"] = Flight(id="p1", package_id="pkg", squadron_id=sq.id, callsign="Enfield 1",
                                         mission="BAI", aircraft=2, loadout="", waypoints=[], takeoff_time=0.0)
        e.air.adopt(f, "Enfield 1 BAI", ["Enfield 1-1", "Enfield 1-2"])
        jet = {"name": "Enfield 1-1", "player": "Viper", "category": "unit"}
        tanks = next(u for u in st.ground_units.values() if u.side is Side.RED and u.role is not GroundRole.SAM)
        sam = next(u for u in st.ground_units.values() if u.side is Side.RED and u.role is GroundRole.SAM)

        kill = {"kind": "kill", "killer": jet, "victim": {"name": f"gu:{tanks.id}#1"}}
        e.on_event(kill)
        self.assertEqual([(s.flight_id, s.killed) for s in intel.belief(Side.BLUE, tanks.id).strikes], [("p1", 1)])
        self.assertEqual(kill["killer"]["name"], "Enfield 1-1")   # the event itself is left alone

        e.on_event({"kind": "kill", "killer": jet, "victim": {"name": f"gu:{sam.id}#1"}})
        self.assertTrue(intel.belief(Side.BLUE, sam.id).unknown)
        e.on_event({"kind": "shot", "shooter": {"name": f"gu:{sam.id}#2"}, "target": jet})
        self.assertEqual(intel.belief(Side.BLUE, sam.id).look.source, "fired")

        oid, base = next((k, o) for k, o in e.scenario.theater.objectives.items() if k == "ab_khalkhalah")
        e.airbases = {base.dcs_airbase: {"runways": [{"name": ft.dcs_ref, "course": 0.0, "length": 2000, "width": 45,
                                                      "pos": {"x": 0, "y": 0}} for ft in base.features[:1]]}}
        e.on_event({"kind": "impact", "shooter": jet, "weapon": "Mk_82", "explosive": 90, "pos": {"x": 300, "y": 5}})
        self.assertAlmostEqual(st.objectives[oid].feature_damage[base.features[0].id], 0.1)
        b = intel.belief(Side.BLUE, oid)
        self.assertEqual([(s.flight_id, s.hits) for s in b.strikes], [("p1", True)])
        self.assertEqual(b.seen["runway"], 1.0)   # struck, result unknown: they knew it whole


if __name__ == "__main__":
    unittest.main()


class MissionCallTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_long_survey_can_wait_longer(self):
        # Run 78: the base works' surveys passed timeout= and every one failed with a TypeError.
        from unittest import mock
        from campaign.protocol import Src
        e = Engine(settings(), TestScenario())
        e.bridge = mock.Mock(call=mock.AsyncMock(return_value={"ok": 1}))
        self.assertEqual(await e.mission_call("query", {"what": "footprints"}, timeout=180), {"ok": 1})
        e.bridge.call.assert_awaited_with(Src.MISSION, "query", {"what": "footprints"}, timeout=180)
        await e.mission_call("query", {})
        self.assertEqual(e.bridge.call.await_args.kwargs["timeout"], 10.0)


class FastTimeTests(unittest.IsolatedAsyncioTestCase):
    """The time buttons (Engine.set_speed): fast only while nothing of the war is in DCS."""
    make, connect, report = EngineTests.make, EngineTests.connect, EngineTests.report

    async def said(self):
        for _ in range(5):          # Engine.say sends from a background task
            await asyncio.sleep(0)
        return self.dcs.messages

    async def fast(self, n=8):
        e = self.make()
        await self.connect(e)
        await self.report(e, 100, players=())
        self.assertEqual(e.set_speed(n, who="Tim"), f"War at {n}x (Tim)")
        return e

    async def test_the_war_runs_at_the_speed_asked_for(self):
        e = await self.fast(8)
        t0 = e.state.clock
        await self.report(e, 103, players=())
        self.assertEqual(e.state.clock - t0, 24)
        self.assertEqual(e.ahead_s, 21)                       # the next session mission starts that much later
        self.assertIn("SERVER: War at 8x (Tim)", await self.said())
        await self.report(e, 1000, players=())                # after a stall: not hours at once
        self.assertEqual(e.state.clock - t0, 24 + 300)
        again = self.make(snap=loads(dumps(e.snapshot())))    # a server restart mid-mission keeps it
        self.assertEqual((again.ahead_s, again.speed), (e.ahead_s, 1))

    async def test_speeds_up_to_the_servers_max(self):
        e = self.make()
        self.assertEqual(e.speeds(), [1, 2, 4, 8, 16])
        self.assertIn("1x, 2x, 4x, 8x, 16x", e.set_speed(3))
        e.settings.server.max_speed = 1
        self.assertEqual(e.speeds(), [1])
        self.assertEqual(e.speed_block(), "fast time is off on this server")

    async def test_not_while_someone_is_in_dcs(self):
        e = self.make()
        await self.connect(e)
        await self.report(e, 100)                             # a player at Khalkhalah
        self.assertTrue(e.set_speed(4).startswith("The war stays at real time:"))
        self.assertEqual(e.speed, 1)

    async def test_back_to_real_time_when_someone_gets_in(self):
        e = await self.fast(16)
        await self.report(e, 103)
        self.assertEqual(e.speed, 1)
        self.assertIn("SERVER: War at real time: players are at their jets", await self.said())

    async def test_a_committed_flight_can_be_skipped_to(self):
        """2026-12-29: committed 45 min early, its player waiting in the room held the war at 1x."""
        import datetime as dt
        from campaign.rides import Rides
        from campaign.seats import FLY_OPEN_S
        from campaign.server import FLY_RELOAD_S
        e = self.make()
        await self.connect(e)
        f = e.state.flights["blucas"]
        f.player_seats, f.committed = {1: "me"}, True
        f.takeoff_time = e.state.clock + 2700
        opens = f.takeoff_time - FLY_OPEN_S
        rides = Rides(e)
        a = e.state.ground_units["armor1"].pos
        rides.waiting_players = lambda seen=(): [{"name": "WAITING Uzi 3-1", "waiting": True, "pos": {"x": a.x, "y": a.y},
                                                  "early": e.state.clock < opens}]
        loads_ = []

        async def catch_up(when):
            loads_.append(when)

        async def nothing(*_):
            pass
        e.session = mock.Mock(rides=rides, waiting=lambda: [f], rebuild_block=lambda: "", catch_up=catch_up, tick=nothing,
                              push_rules=nothing, building=False)
        e.calendar = lambda t=None: dt.datetime(2024, 6, 1, 8)
        await self.report(e, 100, players=())
        self.assertEqual(len(e.air_bubble.observers), 1)              # the war round their base, at 1x
        self.assertEqual(e.set_speed(16), "War at 16x")
        t = 100
        while e.speed > 1 and t < 400:
            t += 3
            await self.report(e, t, players=())
            self.assertEqual(len(e.air_bubble.observers) > 0, False)  # not in fast time
        self.assertTrue(opens - FLY_RELOAD_S <= e.state.clock < opens, e.state.clock - opens)
        await self.report(e, t + 3, players=())
        await self.report(e, t + 6, players=())
        await self.said()
        self.assertEqual(len(loads_), 1)                              # once, at the campaign's time
        self.assertIn("Fly opens in a moment", e.set_speed(16))

    async def test_it_stops_for_the_players_flight(self):
        from campaign.seats import FLY_OPEN_S
        e = await self.fast(16)
        f = next(iter(e.state.flights.values()))
        f.state, f.player_seats = FlightState.PLANNED, {1: "ucid1"}
        f.takeoff_time = e.state.clock + FLY_OPEN_S + 30      # Fly opens 30 s from now: 10 DCS seconds at 16x
        await self.report(e, 103, players=())
        self.assertEqual(e.speed, 16)
        await self.report(e, 106, players=())
        self.assertEqual(e.speed, 1)
        self.assertIn(f"SERVER: War at real time: Fly is open for {f.callsign}", await self.said())
