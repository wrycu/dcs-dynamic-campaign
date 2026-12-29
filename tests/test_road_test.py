"""The road test tool (tools/road_test.py), against a made-up DCS."""
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from campaign.model import Pos
from campaign import rides as rides_
from campaign.rides import RideJet
from tools import road_test as rt
from tools.damage_test import make

START, JET = Pos(0.0, 0.0), Pos(300.0, 0.0)


class RoadTestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        for p in (mock.patch.multiple(rt, OUT=self.out, SETTLE_S=0.0, SEE_S=0.0, POLL_S=0.001, NEVER_S=0.05, HALT_S=0.05, MOST_S=5.0),):
            p.start()
            self.addCleanup(p.stop)
        self.ops, self.cars, self.goes, self.players = [], {}, 1.0, [{"id": 1, "ucid": "abc", "side": 2, "slot": ""}]
        self.t = make("A-10C_2", None, rt.RoadTest, (), mission_call=self.mission, hooks_call=self.hooks)
        self.said = []
        self.t.say = lambda text, ok=None: self.said.append((ok, text))
        await self.t.new_flight()
        f, rides = self.t.flight, self.t.s.rides
        f.slots = {1: "7"}
        rides.jets[f.id] = [RideJet(1, "Tester 1-1", "7", "A-10C_2", JET, 0.0)]
        rides.base = mock.AsyncMock(return_value=rides_.BaseInfo(None))
        rides.theatre, rides._starts = "Syria", mock.Mock(at=lambda *a: [START])

    async def hooks(self, op, d, timeout=None):
        self.ops.append((op, d))
        return self.players if op == "players" else {}

    async def mission(self, op, d, timeout=None):
        """The Humvee drives ``goes`` of the way to the end of its route, in ten steps."""
        self.ops.append((op, d))
        if op == "spawn_group":
            u = d["group"]["units"][0]
            self.cars[d["group"]["name"]] = [(u["x"], u["y"])]
        elif op == "set_route":
            pts = [Pos(p["x"], p["y"]) for p in d["points"]]
            total = rt.plan_ride.route_length(pts)
            ends = [rt.plan_ride.cut(pts, max(0.01, total * self.goes * k / 10))[-1] for k in range(11)]
            self.cars[d["group"]] = [(p.x, p.y) for p in ends]
        elif op == "despawn_group":
            self.cars.pop(d["group"], None)
        elif op == "query" and d["what"] == "surface_grid":
            return {"rows": ["5" * d["ny"]] * d["nx"]}
        elif op == "query" and d.get("placed_only"):
            return {"found": [{"name": n, "type": "truck", "pos": {"x": w[0][0], "y": w[0][1]}} for n, w in self.cars.items()]}
        elif op == "query" and d["what"] == "group":
            way = self.cars.get(d["group"])
            if not way:
                return {"exists": False}
            x, y = way.pop(0) if len(way) > 1 else way[0]
            return {"exists": True, "units": [{"pos": {"x": x, "y": y}, "hdg": 0, "spd": 5}]}
        return {}

    def told(self):
        return next(d["points"] for op, d in reversed(self.ops) if op == "set_route")

    def ends(self):
        return Pos(self.told()[0]["x"], self.told()[0]["y"]), Pos(self.told()[-1]["x"], self.told()[-1]["y"])

    async def test_out_and_back(self):
        await self.t.run("rt_out")
        self.assertEqual(self.ends()[0], START)
        self.assertLess(rt.dist(self.ends()[1], JET), 25)
        self.assertIn(True, [ok for ok, _ in self.said], self.said)
        self.assertNotIn(False, [ok for ok, _ in self.said], self.said)
        methods = [d["method"] for op, d in self.ops if op == "client_rpc"]
        self.assertEqual((methods[0], methods[-1]), ("campaignRide", "campaignRideStop"))
        self.assertFalse(self.cars or self.t.s.rides.rides)     # cleared away, to go again
        saved = json.loads((self.out / "road_test_out.json").read_text())
        self.assertGreater(len(saved["track"]), 5)
        self.assertTrue(saved["placed"] and saved["paving"][0]["rows"])
        await self.t.run("rt_back")
        self.assertEqual(self.ends()[1], START)

    async def test_a_truck_in_the_way(self):
        await self.t.run("rt_block")
        self.assertIn((True, "it sees the truck in its way"), self.said)
        self.assertNotIn(False, [ok for ok, _ in self.said], self.said)
        truck = next(d["group"]["units"][0] for op, d in self.ops if op == "spawn_group" and d["group"]["name"] == rt.TRUCK)
        self.assertGreater(rt.plan_ride.off_way(Pos(truck["x"], truck["y"]), [Pos(p["x"], p["y"]) for p in self.told()]), 3)

    async def test_it_says_when_it_does_not_get_there(self):
        for goes, words in ((0.5, "short of the end"), (0.0, "never moved")):
            self.goes = goes
            await self.t.run("rt_out")
            self.assertIn(words, next(text for ok, text in reversed(self.said) if ok is False))

    async def test_chat_and_nobody_in_the_jet(self):
        t, ran = self.t, []
        t.run = mock.AsyncMock(side_effect=lambda key: ran.append(key))
        t.e.background = lambda c: c.close() if c.cr_frame is None else self.tasks.append(c)
        self.tasks = []
        t.s.on_player({"kind": "chat_command", "id": 1, "text": "back"})
        for c in self.tasks:
            await c
        self.assertEqual(ran, ["rt_back"])
        self.assertTrue(t.e.settings.server.ride_to_jet and not t.e.settings.server.air_start)
        self.assertGreater(t.flight.takeoff_time - t.st.clock, 3600)

    async def test_in_a_jet_is_not_a_spectator(self):
        self.players = [{"id": 1, "ucid": "abc", "side": 2, "slot": "7"}]
        await self.t.run("rt_out")
        self.assertIn("spectator", self.said[-1][1])


if __name__ == "__main__":
    unittest.main()
