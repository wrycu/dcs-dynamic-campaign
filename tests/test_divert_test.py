"""The divert test tool (tools/divert_test.py), against a made-up DCS."""
import logging
import unittest
from unittest import mock

from campaign.model import FlightState, SpawnState
from tools import divert_test as vt
from tools.damage_test import make


class DivertTestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.t = make("A-10C_2", None, vt.DivertTest, (), mission_call=mock.AsyncMock(return_value={}), hooks_call=mock.AsyncMock(
            return_value=[{"id": 1, "ucid": "abc"}]))
        self.said = []
        self.t.say = lambda text, ok=None: self.said.append((ok, text))
        await self.t.new_flight()
        f = self.f = self.t.flight
        f.spawn, f.state, f.client_group, f.pos = SpawnState.SPAWNED, FlightState.TAXI, "grp", self.t.start()[0]
        self.t.e.air.client.add(f.id)

    async def step(self, key, answer):
        d = self.t.e.diverts

        async def sleep(s):
            if d.offers:
                d.answer(self.f, answer)
        with mock.patch.object(vt.asyncio, "sleep", sleep):
            await self.t.run(key)

    async def test_contact_and_column(self):
        await self.step("vt_tic", "accept")
        self.assertEqual(self.said[-1][0], True)
        self.assertEqual(self.f.mission, "CAS")
        await self.step("vt_column", "accept")
        self.assertEqual((self.said[-1][0], "one at a time" in self.said[-1][1]), (False, True))
        self.t.e.diverts.answer(self.f, "back")
        await self.step("vt_column", "accept")
        self.assertEqual((self.said[-1][0], self.f.mission), (True, "BAI"))

    async def test_an_ai_pair(self):
        d, seen = self.t.e.diverts, []

        async def sleep(s):
            f = next(f for f in self.t.st.flights.values() if "_ai_" in f.id)
            f.spawn = SpawnState.SPAWNED
            if s == vt.TURN_S:
                seen.append(d.active[f.id].told)      # DCS is still to be given its route: the engine's tick does
                f.pos = f.waypoints[f.next_wp].pos
        with mock.patch.object(vt.asyncio, "sleep", sleep):
            await self.t.run("vt_ai")
        self.assertEqual((seen, self.said[-1][0]), ([False], True))


if __name__ == "__main__":
    unittest.main()
