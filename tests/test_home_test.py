"""The home test tool (tools/home_test.py), against a made-up DCS."""
import asyncio
import logging
import math
import unittest
from types import SimpleNamespace
from unittest import mock

from campaign.model import FlightState, Pos, SpawnState
from campaign.taxi_brief import RunwayEnd
from tools import home_test as ht
from tools.damage_test import make


class HomeTestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.t = make("A-10C_2", None, ht.HomeTest, (), mission_call=mock.AsyncMock(return_value={}), hooks_call=mock.AsyncMock(
            return_value=[{"id": 1, "ucid": "abc"}]))
        self.said = []
        self.t.say = lambda text, ok=None: self.said.append((ok, text))
        self.t.end = RunwayEnd("36", Pos(0, 0), Pos(3000, 0), 0.0)
        await self.t.new_flight()

    async def test_only_the_debrief_unless_told_to_fly(self):
        for args, flies in ((["x"], False), (["x", "--fly", "--jet", "F-15ESE"], True)):
            with mock.patch("sys.argv", args), mock.patch.object(ht, "serve") as fly, mock.patch.object(ht.debrief_test, "serve") as debrief:
                ht.main()
                self.assertNotIn("--fly", args)
            self.assertEqual((fly.called, debrief.called), (flies, not flies))

    async def test_it_starts_on_final(self):
        at, alt, way = self.t.start()
        self.assertAlmostEqual(at.x, -ht.FINAL_NM * ht.NM, delta=1)
        self.assertAlmostEqual(math.cos(way), 1.0)
        self.assertGreater(alt, 300)

    async def test_both_radios_start_on_ground(self):
        P = ht.comms.Preset
        usual = [P(1, "FLIGHT", "Uzi 1", 230.0), P(2, "PACKAGE", "Package", 240.0), P(3, "TOWER", "Home tower", 251.3)]
        got = ht.tower_first(usual)
        for radio in (got, ht.comms.second_radio(got)):
            self.assertEqual([p.mhz for p in radio], [251.3, 251.3, 230.0, 240.0])
            self.assertEqual([p.channel for p in radio], [1, 2, 3, 4])
        self.assertEqual(ht.tower_first(usual[:2]), usual[:2])
        mine = P(1, "FLIGHT", "Uzi 1", 141.5, 2)                 # a Viper's, on its VHF radio
        got = ht.tower_first([mine, *usual[1:]])
        self.assertEqual(([p.mhz for p in got], got[-1]), ([251.3, 251.3, 240.0, 141.5], mine))

    async def test_the_whole_way_home(self):
        t, f = self.t, self.t.flight
        f.spawn = SpawnState.SPAWNED
        t.e.air.live[f.id] = SimpleNamespace(took_off=False)
        a = SimpleNamespace(unit="Tester 1-1", flight_id=f.id, spot=None, phase="landed", pos=Pos(0, 0), frame=1)
        homes = t.s.arrivals

        def land(): homes.jets[a.unit] = a
        def stand(): a.spot = SimpleNamespace(name="HS03", term=3, pos=Pos(5, 0))
        def down():
            a.phase = "down"
        def leave():
            t.s.room.inside.add(1)
            homes.jets.clear()
            t.s.dressing.lines[t.squadron.id] = SimpleNamespace(spots=[SimpleNamespace(static="x", airframe=1)])
        def ride(): t.s.homes.homes[a.unit] = SimpleNamespace(pid=1)
        todo = [land, stand, down, ride, leave]      # the ride's sent for a tick after the shutdown

        t.flight.hdg = math.degrees(t.start()[2])

        async def sleep(s):
            if todo:
                todo.pop(0)()
        with mock.patch("tools.damage_test.asyncio.sleep", sleep):
            await asyncio.wait_for(t.run("home"), 5)
        self.assertNotIn(False, [ok for ok, _ in self.said], self.said)
        self.assertEqual([ok for ok, _ in self.said].count(True), 3)
        self.assertTrue(t.e.settings.server.briefing_room)
        self.assertIs(f.state, FlightState.ENROUTE)

    async def test_a_pair_comes_home(self):
        t, sq = self.t, self.t.squadron

        async def sleep(s):
            f = next(f for f in t.st.flights.values() if "_home_ai_" in f.id)
            if f.spawn is SpawnState.AGGREGATED and f.state is FlightState.EGRESS:
                f.spawn = SpawnState.SPAWNED
            elif f.spawn is SpawnState.SPAWNED:
                spots = []
                for i, n in enumerate(f.airframes):
                    t.s.dressing.kept[(sq.id, n)] = ("King Abdullah II", i)
                    spots.append(SimpleNamespace(static="x", airframe=n, term=i))
                t.s.dressing.lines[sq.id] = SimpleNamespace(spots=spots)
                f.spawn, f.state = SpawnState.AGGREGATED, FlightState.LANDED
        with mock.patch("tools.damage_test.asyncio.sleep", sleep):
            await asyncio.wait_for(t.run("ht_pair"), 5)
        self.assertEqual(self.said[-1][0], True, self.said)


if __name__ == "__main__":
    unittest.main()
