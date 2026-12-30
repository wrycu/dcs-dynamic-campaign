"""The battle test tool (tools/battle_test.py), against a made-up DCS."""
import logging
import unittest
from unittest import mock

from campaign.bubble import strength
from campaign.model import FlightState, SpawnState
from tools import battle_test as bt
from tools.damage_test import dist, make


class BattleTestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.t = make("A-10C_2", None, bt.BattleTest, (), mission_call=self.mission, hooks_call=mock.AsyncMock(
            return_value=[{"id": 1, "ucid": "abc"}]))
        self.said, self.calls = [], []
        self.t.say = lambda text, ok=None: self.said.append((ok, text))
        await self.t.new_flight()
        f = self.f = self.t.flight
        f.spawn, f.state, f.client_group, f.dcs_group = SpawnState.SPAWNED, FlightState.TAXI, "grp", "grp"
        self.t.e.air.client.add(f.id)
        self.t.e.air._name_client(f, "grp", [bt.seat_name(f, 1)])
        ours = self.t.link()[0]
        f.pos = bt.off(self.t.objs[ours].pos, 0.0, 5 * bt.NM)
        self.t.e.reactions.say = self.texts = mock.AsyncMock()

    async def mission(self, op, data, timeout=None):
        self.calls.append((op, data))
        if op == "query" and data["what"] == "group":
            u = next(u for u in self.t.st.ground_units.values() if u.dcs_group == data["group"])
            return {"units": [{"pos": {"x": u.pos.x + 30 * i, "y": u.pos.y}} for i in range(strength(u))]}
        if op == "crater":       # it kills one of them
            u = self.t.red
            t = max(u.composition, key=lambda t: u.composition[t])
            u.composition[t] -= 1
            return {"done": 1}
        return {}

    async def step(self, key):
        t, gw = self.t, self.t.gw

        async def sleep(s):
            t0, t.st.clock = t.st.clock, t.st.clock + 2
            for u in t.st.ground_units.values():
                if u.id.startswith("battle_test_") and strength(u):
                    u.spawn, u.dcs_group = SpawnState.SPAWNED, f"gu:{u.id}"
            gw._live()
            await gw._halts()
            await t.e.reactions.tick()
            if t.red is not None and t.red.spawn is SpawnState.SPAWNED and not t.e.reactions.on:
                t.e.reactions.check_in(self.f, t.link()[0])
        with mock.patch("tools.damage_test.asyncio.sleep", sleep):
            await t.run(key)

    async def test_the_whole_battle(self):
        at, _, _ = self.t.start()
        self.assertAlmostEqual(dist(at, self.t.objs[self.t.link()[0]].pos), bt.START_NM * bt.NM, delta=1)
        for key in ("bt_attack", "bt_hit", "bt_break"):
            await self.step(key)
        self.assertNotIn(False, [ok for ok, _ in self.said], self.said)
        self.assertGreaterEqual([ok for ok, _ in self.said].count(True), 4)
        self.assertTrue([d for op, d in self.calls if op == "set_command"])
        self.assertTrue(self.texts.await_count)

    async def test_whats_at_the_front(self):
        g = self.t.gw.garrison(self.t.link()[1])
        self.t.gw.front_ad.hour()

        async def sleep(s):
            g.spawn = SpawnState.SPAWNED
            self.t.gw.front_ad.reported[g.location_id] = 1.0
        with mock.patch("tools.damage_test.asyncio.sleep", sleep):
            await self.t.run("bt_front")
        self.assertEqual(self.said[-1][0], True, self.said)
        self.assertIn(bt.MANPADS[bt.Side.RED], g.composition)


if __name__ == "__main__":
    unittest.main()
