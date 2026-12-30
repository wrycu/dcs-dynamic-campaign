"""The push test tool (tools/push_test.py), against a made-up DCS."""
import logging
import unittest
from unittest import mock

from campaign.air_bubble import fly
from campaign.comms import presets
from campaign.model import FlightState, SpawnState
from tools import push_test as pt
from tools.damage_test import make


class PushTestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.t = make("A-10C_2", None, pt.PushTest, (), mission_call=mock.AsyncMock(return_value={}), hooks_call=mock.AsyncMock(
            return_value=[{"id": 1, "ucid": "abc"}]))
        self.said = []
        self.t.say = lambda text, ok=None: self.said.append((ok, text))
        await self.t.new_flight()
        f = self.f = self.t.flight
        f.spawn, f.state, f.client_group, f.pos = SpawnState.SPAWNED, FlightState.TAXI, "grp", self.t.start()[0]
        self.t.e.air.client.add(f.id)
        self.t.e.pushes.say = self.texts = mock.AsyncMock()

    async def step(self, key):
        st, p = self.t.st, self.t.e.pushes

        async def sleep(s):     # DCS and the engine meanwhile
            for _ in range(max(1, int(s) // 3)):
                t0, st.clock = st.clock, st.clock + 3
                for f in [f for f in st.flights.values() if "_push_ai_" in f.id]:
                    f.spawn = SpawnState.SPAWNED
                    fly(f, t0, st.clock, 230.0)
                p.advance(t0, st.clock)
                await p.tick()
        p.reroute = mock.AsyncMock()
        with mock.patch.object(pt.asyncio, "sleep", sleep):
            await self.t.run(key)

    async def test_on_time(self):
        plan, pkg = list(self.f.waypoints), self.f.package_id
        self.t.e.comms.assign(self.t.st)
        self.assertIn("PACKAGE", [p.name for p in presets(self.t.st, self.f)])      # before anything's picked
        await self.step("pt_time")
        self.assertNotIn(False, [ok for ok, _ in self.said], self.said)
        self.assertEqual(self.t.e.pushes.reroute.await_count, 2)
        self.assertEqual([c.args[1] for c in self.texts.await_args_list], ["push."])
        self.assertEqual((self.f.waypoints, self.f.package_id), (plan, pkg))
        self.said.clear()
        await self.step("pt_late")                  # and another in the same package
        self.assertNotIn(False, [ok for ok, _ in self.said], self.said)

    async def test_one_late(self):
        await self.step("pt_late")
        self.assertNotIn(False, [ok for ok, _ in self.said], self.said)
        self.assertIn("waits for", self.texts.await_args_list[0].args[1])


if __name__ == "__main__":
    unittest.main()
