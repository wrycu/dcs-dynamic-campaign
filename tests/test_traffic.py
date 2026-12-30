"""AI flights on the radio at an airfield (campaign/traffic.py)."""
import unittest
from types import SimpleNamespace

from campaign import traffic as tr
from campaign.air import _Live
from campaign.model import FlightState, Pos, SpawnState, Waypoint
from campaign.rides import BaseInfo
from campaign.taxinet import Edge, TaxiNet
from tests import test_dressing as td
from tests.test_departures import way, wind

NM = tr.NM


class TrafficTests(unittest.IsolatedAsyncioTestCase):
    """An AI flight, "Uzi 4", at "Base": its runway, 09 one way and 27 the other, along x = 3000."""
    tearDown = td.DressingTests.tearDown

    def setUp(self):
        td.DressingTests.setUp(self)
        self.addCleanup(self.patch.stop)
        self.e.airbase_pos = lambda name: Pos(1000.0, 0.0)
        self.e.session, self.e.weather, self.e.speed = self.s, wind(90, 10), 1
        self.said = []
        self.e.radio = SimpleNamespace(on=True, chatter=lambda name, mhz, parts, about="": self.said.append((name, parts)))
        self.s.rides.bases["Base"] = BaseInfo(TaxiNet([
            Edge(1, 1, 1, 2, way((900, 60), (2900, 60))), Edge(2, 1, 2, 3, way((2900, 60), (3000, -100))),
            Edge(3, 3, 3, 4, way((3000, -100), (3000, 2900)), runway=True)]))
        self.t = self.s.traffic
        self.s.departures.towers["Base"] = (251.3,)
        self.e.players = [{"name": "Colt 1-1", "pos": {"x": 1000, "y": 50}, "spd": 0}]
        f = self.f
        f.callsign, f.spawn, f.state, f.aircraft = "Uzi 4", SpawnState.SPAWNED, FlightState.TAXI, 2
        self.live = self.e.air.live[f.id] = _Live(names=["a#1", "a#2"], spawned_at=0.0, started_at=0.0, dead=set(), landed=set(), shutdown=set())

    async def at(self, x, y, spd, hdg=0.0, alt=0.0):
        self.f.pos, self.f.speed_ms, self.f.hdg, self.f.alt_m = Pos(x, y), spd, hdg, alt
        self.said.clear()
        await self.t.tick()
        return [p.text for _, parts in self.said for p in parts]

    def home(self):
        self.live.took_off = True
        self.f.waypoints = [Waypoint(Pos(1000.0, 0.0), 0.0, action="LAND", params={"base": self.sq.base_id})]
        self.f.next_wp, self.f.state = 0, FlightState.EGRESS

    async def test_out(self):
        self.assertEqual(await self.at(1000, 0, 0), [])
        call, answer = await self.at(1100, 60, 6)
        self.assertIn("Uzi 4, flight of two", call)
        self.assertTrue(answer.startswith("Uzi 4, Ground. Taxi") and "wind 090 at 10" in answer, answer)
        ((name, parts),) = self.said
        self.assertEqual((name, parts[0].name, parts[1].name, parts[1].speaker), ("Base Ground", "Uzi 4", "", None))
        self.assertIn(parts[0].speaker, tr.CROWD)
        self.assertEqual(await self.at(1200, 60, 6), [])                         # once
        self.assertEqual(await self.at(3000, 500, 40, hdg=90), ["Uzi 4, flight of two, runway 09, rolling."])
        self.live.took_off = True
        self.f.waypoints, self.f.next_wp = [Waypoint(Pos(90000.0, 0.0), 0.0), *self.f.waypoints], 0
        self.assertEqual(await self.at(3000, 5000, 120, hdg=90, alt=300), [])     # just off, not coming in

    async def test_home(self):
        self.home()
        self.assertEqual(await self.at(1000, 13 * NM, 150, hdg=270, alt=2000), [])
        call, answer = await self.at(1000, 10 * NM, 150, hdg=270, alt=2000)
        self.assertEqual(call, "Ground, Uzi 4, flight of two, ten miles east, inbound.")
        self.assertTrue(answer.startswith("Uzi 4, Ground") and "Wind 090 at 10." in answer, answer)
        self.assertEqual(await self.at(3000, 2900 + 3 * NM, 90, hdg=180, alt=300), [])         # on its way round
        self.assertEqual(await self.at(3000, 2900 + 3 * NM, 90, hdg=270, alt=300), ["Uzi 4, flight of two, three miles, final, runway 27."])
        self.live.landed.add("a#1")
        self.assertEqual(await self.at(3000, 1500, 50, hdg=270), [])
        self.assertEqual(await self.at(3000, 400, 10, hdg=270), [])               # on it still
        call, answer = await self.at(2900, 60, 8, hdg=180)
        self.assertIn("Uzi 4-1", call)
        self.assertIn("clear of the runway", call)
        self.assertTrue(answer.startswith("Uzi 4-1, Ground."), answer)

    async def test_on_final_at_once_it_isnt_inbound_after(self):
        self.home()
        self.assertEqual(len(await self.at(3000, 2900 + 4 * NM, 90, hdg=270, alt=300)), 1)
        self.assertEqual(await self.at(3000, 2900 + 3.8 * NM, 90, hdg=200, alt=300), [])

    async def test_who_doesnt_call(self):
        self.e.players[0]["pos"]["x"] = 1000 + 20 * NM                            # nobody there to hear it, nor later on
        self.assertEqual(await self.at(1100, 60, 6), [])
        self.e.players[0]["pos"]["x"] = 1000
        self.assertEqual(await self.at(1200, 60, 6), [])
        self.t.on_mission()
        self.e.air.client.add(self.f.id)                                          # players'
        self.assertEqual(await self.at(1200, 60, 6), [])
        self.e.air.client.clear()
        self.e.speed = 4                                                          # fast time
        self.assertEqual(await self.at(1200, 60, 6), [])
        self.e.speed = 1
        self.t.on_mission()
        self.e.radio.on = False
        self.assertEqual(await self.at(1200, 60, 6), [])


if __name__ == "__main__":
    unittest.main()
