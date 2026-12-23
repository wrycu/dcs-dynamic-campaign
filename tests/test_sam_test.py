"""The SAM site test tool (tools/sam_test.py), against a made-up DCS."""
import logging
import unittest
from unittest import mock

from campaign.payloads import loadouts
from tools import sam_test as st
from tools.damage_test import dist, make


class World:
    """Pairs that fire a weapon each time they're looked at once near; the first destroys a vehicle."""

    def __init__(self):
        self.calls, self.sites, self.flights, self.looks, self.t = [], {}, {}, {}, None

    async def mission(self, op, d, timeout=None):
        self.calls.append((op, d))
        if op == "spawn_group":
            name = d["group"]["name"]
            (self.sites if d["category"] == "ground" else self.flights)[name] = d
            return {"group": name, "units": [u["name"] for u in d["group"]["units"]]}
        if op == "despawn_group":
            self.sites.pop(d["group"], None)
            self.flights.pop(d["group"], None)
        if op == "query" and d["what"] == "group":
            name = d["group"]
            if name in self.sites:
                units = self.sites[name]["group"]["units"]
                return {"exists": True, "id": 42, "units": [{"name": u["name"], "type": u["type"]} for u in units]}
            if name in self.flights:
                n = self.looks[name] = self.looks.get(name, 0) + 1
                site = name.replace("flight", "site")
                if n == 3:
                    dead = self.sites[site]["group"]["units"].pop()
                    self.t.e.on_event({"kind": "kill", "killer": {"name": name + "-2"}, "victim": dead, "weapon": "X"})
                    at = self.sites[site]["group"]["units"][0]
                    self.t.e.on_event({"kind": "impact", "shooter": {"name": name + "-1"}, "weapon": "KAB_500",
                                       "explosive": 200, "pos": {"x": at["x"], "y": at["y"]}})
                if n in (2, 4):   # each jet fires one, at the same look its load says so; the last is dumped
                    for u in self.flights[name]["group"]["units"][:2 if n == 2 else 1]:
                        self.t.e.on_event({"kind": "release", "shooter": {"name": u["name"]}, "weapon": "weapons.missiles.X_1",
                                           "target": {"type": "Hawk tr"}})
                left = max(0, 2 - n // 2)
                return {"exists": True, "id": 43, "units": [
                    {"name": u["name"], "pos": {"x": u["x"], "y": u["y"]}, "alt": 6000, "hdg": 0,
                     "arms": {"weapons.missiles.X_1": left} if left else []}
                    for u in self.flights[name]["group"]["units"]]}
        return {}


def attack(points):
    return [[t["id"] for t in p.get("task", {}).get("params", {}).get("tasks", [])
             if t["id"] in ("EngageTargetsInZone", "AttackGroup")] for p in points]


class SamTestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.w = World()
        real = st.asyncio.sleep
        patcher = mock.patch.object(st.asyncio, "sleep", lambda s: real(0))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.t = self.w.t = make("A-10C_2", None, st.SamTest, (), mission_call=self.w.mission, hooks_call=mock.AsyncMock())
        self.said = []
        self.t.e.say = mock.Mock()
        self.t.say = lambda text, ok=None: self.said.append((ok, text))

    async def test_every_theory_at_once(self):
        await self.t.run("st_all")
        n, behind = len(st.CASES), sum(c.sead for c in st.CASES)
        self.assertEqual([ok for ok, _ in self.said if ok is not None], [True] * n)
        self.assertTrue(any("fired 3 of 4 X_1 (and dumped 1 X_1), first at " in text for _, text in self.said))
        self.assertEqual((len(self.w.sites), len(self.w.flights)), (n, n + behind))
        summary = [c.args[0] for c in self.t.e.say.call_args_list if "all done" in c.args[0]]
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0].count("fired 3 of 4, dumped 1, 1 killed itself, 1 of "), n)

        for r in self.t.runs:
            c, points = r.case, self.w.flights[r.group]["group"]["route"]["points"]
            (i,) = [i for i, ids in enumerate(attack(points)) if ids]
            self.assertEqual(attack(points)[i], ["AttackGroup" if c.task == st.GROUP else "EngageTargetsInZone"])
            away = dist(st.Pos(points[i]["x"], points[i]["y"]), r.at) / st.NM
            self.assertAlmostEqual(away, 40 if c.mission == "SEAD" or c.task == st.FAR else 16.2, delta=0.1)
            script = [t["params"]["action"]["params"]["command"] for t in points[i]["task"]["params"]["tasks"]
                      if t["id"] == "WrappedAction"]
            self.assertEqual(script, [f'CampaignBridge.attack_group("{r.group}", "{r.site}")'] if c.mission == "DEAD"
                             and c.task != st.GROUP else [])
            if c.task == st.GROUP:
                self.assertEqual(points[i]["task"]["params"]["tasks"][0]["params"]["groupId"], 42)
            options = {t["params"]["action"]["params"]["name"]: t["params"]["action"]["params"]["value"]
                       for t in points[0]["task"]["params"]["tasks"]
                       if t["id"] == "WrappedAction" and t["params"]["action"]["id"] == "Option"}
            self.assertEqual((options.get(15), options.get(1)), (True, 1 if c.steady else None))
            self.assertEqual("route" in self.w.sites[r.site]["group"], c.quiet)
            self.assertEqual({self.w.sites[r.site]["country"], self.w.flights[r.group]["country"]}, {80, 81})
            if c.sead:   # 2 minutes ahead, the same way
                lead, first = self.w.flights[r.ahead]["group"]["units"][0], points[0]
                self.assertAlmostEqual(dist(st.Pos(lead["x"], lead["y"]), st.Pos(first["x"], first["y"])) / st.NM, 16, delta=0.1)
        # Again: the last ones go first.
        await self.t.run("st_all")
        self.assertEqual((len(self.w.sites), len(self.w.flights)), (n, n + behind))

    async def test_every_load_is_real(self):
        self.assertEqual([k for k, _ in self.t.MENU], list(self.t.steps()))
        for c in st.CASES:
            self.assertIn(c.load, loadouts(c.type), c.label)

    async def test_the_lanes_dont_disturb_each_other(self):
        lanes = self.t.lanes
        self.assertEqual(len({(p.x, p.y) for _, p, _ in lanes}), len(st.CASES))
        sams = [u for u in self.t.st.ground_units.values() if u.role in (st.GroundRole.SAM, st.GroundRole.AAA)]
        for i, (c, at, _) in enumerate(lanes):
            self.assertGreater(min(dist(u.pos, at) for u in sams if u.side is st.Side.RED), 50 * st.NM)
            for d, q, _ in lanes[:i]:   # a SAM fires only at the other side
                self.assertGreater(dist(at, q), 23 * st.NM if c.side is d.side else 11 * st.NM)


if __name__ == "__main__":
    unittest.main()
