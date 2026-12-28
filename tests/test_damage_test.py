"""The damage test tool (tools/damage_test.py), against a made-up DCS: every step says OK, in both missions."""
import logging
import unittest
from unittest import mock

from campaign import damage
from campaign.model import FlightState, SpawnState, VehicleWreck
from tools import damage_test as dt

COURSE = 0.5


class World:
    """Buildings, the garrison and a bomber; explosions kill what's within 12 m and tell the engine."""

    def __init__(self):
        self.calls, self.groups, self.buildings, self.dead, self.t = [], {}, {}, set(), None

    def load(self, t):
        self.t, e = t, t.e
        self.base = t.base.pos
        for o in (t.factory, t.power):
            for i, f in enumerate(o.features):
                self.buildings[f.dcs_ref] = (o.pos.x + 60 * i, o.pos.y)
        self.home = e.dcs_airbase(dt.BASE)

    async def mission(self, op, d, timeout=None):
        self.calls.append((op, d))
        e = self.t.e
        if op == "query" and d["what"] == "airbases":
            return {"airbases": [{"name": self.home, "id": 65, "pos": {"x": self.base.x, "y": self.base.y}, "alt": 700,
                                  "runways": [{"name": "31", "pos": {"x": self.base.x, "y": self.base.y}, "course": COURSE,
                                               "length": 2500, "width": 45}]}]}
        if op == "query" and d["what"] == "mission":   # at the campaign's time, with its marker
            return {"campaign": e.campaign_id, "abs": 28800.0, "date": {"Year": 2024, "Month": 6, "Day": 1}}
        if op == "query" and d["what"] == "client_groups":
            g = self.t.flight
            return {"groups": [{"name": g.client_group, "units": [
                {"name": dt_seat(g, 1), "id": 7, "skill": "Client"}]}]} if g and g.client_group else {}
        if op == "query" and d["what"] == "group":
            return {"exists": True, "units": self.groups.get(d["group"], [])}
        if op == "destroy_scenery":
            at = self.buildings.get(d["id"])
            if at is None:
                return {"found": False}
            if d["how"] == "explode":
                self.dead.add(d["id"])
            return {"found": True, "x": at[0], "y": at[1], "life_before": 0 if d["id"] in self.dead else 100}
        if op == "crater":
            for line in e.session.dressing.lines.values():   # not on top of a parked jet, as DCS sees it
                if any(abs(s.pos.x - p["x"]) < 11 and abs(s.pos.y - p["y"]) < 11 for s in line.spots for p in d["points"]):
                    return {"done": 0, "blocked": [1]}
            for p in d["points"]:
                for ref, at in self.buildings.items():
                    if ref not in self.dead and abs(at[0] - p["x"]) < 12 and at[1] == p["y"] and d["power"] >= 75:
                        self.dead.add(ref)
                        e.on_event({"kind": "scenery_destroyed", "object": {"name": ref}})
                for units in self.groups.values():
                    for u in list(units):
                        if abs(u["pos"]["x"] - p["x"]) < 5 and abs(u["pos"]["y"] - p["y"]) < 5:
                            units.remove(u)
                            e.on_event({"kind": "unit_killed", "unit": {**u, "heading": 0.1}})
                for line in e.session.dressing.lines.values():
                    for s in line.spots:
                        if s.static and not s.wreck and abs(s.pos.x - p["x"]) < 15 and abs(s.pos.y - p["y"]) < 15 \
                                and d["power"] >= 1000:
                            e.on_event({"kind": "unit_killed", "unit": {"name": s.static, "type": line.type,
                                                                        "pos": {"x": s.pos.x, "y": s.pos.y}}})
            return {"done": len(d["points"]), "blocked": {}}
        if op == "spawn_group" and "bomber" in d["group"]["name"]:
            for i in (0, 20):
                e.on_event({"kind": "impact", "shooter": {"name": d["group"]["units"][0]["name"]}, "weapon": "GBU-31",
                            "explosive": 428, "pos": {"x": self.base.x + i, "y": self.base.y}})
            return {"group": d["group"]["name"], "units": []}
        return {}

    async def hooks(self, op, d, timeout=None):
        self.calls.append((op, d))
        if op == "players":
            return [{"id": 1, "name": "server", "ucid": "u1", "side": 2, "slot": getattr(self, "slot", "")}]
        if op == "force_slot":
            self.slot = d["slot"]
            return {"ok": True}
        return {}


def dt_seat(f, n):
    from campaign.seats import seat_name
    return seat_name(f, n)


class DamageTestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.w = World()
        real = dt.asyncio.sleep
        patcher = mock.patch.object(dt.asyncio, "sleep", lambda s: real(0))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.t = dt.make("A-10C_2", None, mission_call=self.w.mission, hooks_call=self.w.hooks)
        self.w.load(self.t)
        self.said = []
        self.t.e.cache_airbases = lambda: None   # not over the real ones
        self.t.say = lambda text, ok=None: self.said.append((ok, text))

        async def build(name=None):
            self.t.flight.client_group = "jets"
            return "m.miz"
        self.t.s.build = build
        self.t.s.dressing.on_mission = mock.AsyncMock()

    async def mission(self, run):
        """A mission connects. The first is the campaign's own to host, right down to its marker and time (as it was in
        DCS on 2026-12-28, when it was taken for the test's): it's still replaced, by the one with the jets."""
        e = self.t.e
        await e.mission_connected(mock.Mock(run_id=run or "0", map="Syria", spawned=[]), True)
        for _ in range(30):
            await dt.asyncio.sleep(0)

    async def test_the_mission_to_host_is_left_alone(self):
        self.t.s.build_first = mock.AsyncMock()
        await self.t.e.refresh_first()
        self.t.s.build_first.assert_not_called()
        self.assertFalse(self.t.e.settings.server.briefing_room)

    async def test_every_step_is_noticed_and_there_in_the_next_mission(self):
        t = self.t
        await self.mission("")
        self.assertTrue(t.flight.committed)
        # The mission it found sends its old menu choices again: nothing starts.
        t.e.on_event({"kind": "menu_select", "key": "dt_runway"})
        for kind in ("birth", "takeoff", "land"):   # nor is the new flight taken for flown
            t.e.on_event({"kind": kind, "unit": {"name": dt_seat(t.flight, 1), "type": "A-10C_2", "player": "server"}})
        self.assertIs(t.flight.state, FlightState.PLANNED)
        self.assertFalse(t.up)
        for _ in range(5):
            await dt.asyncio.sleep(0)
        self.assertEqual(t.busy, set())
        self.assertFalse([d for op, d in self.w.calls if op == "menu" and d.get("root") == "Damage test"])
        # A step still under way when its mission goes is dropped.
        stuck = dt.asyncio.Event()
        with mock.patch.object(t, "jet", stuck.wait):
            old = dt.asyncio.ensure_future(t.run("dt_jet"))
            await dt.asyncio.sleep(0)
            self.assertEqual(t.busy, {"dt_jet"})
            await self.mission("1")
        self.assertTrue(old.cancelled())
        self.assertTrue(t.up)
        self.assertEqual(t.busy, set())
        self.assertEqual(self.w.slot, "7")
        menus = [d for op, d in self.w.calls if op == "menu" and d.get("root") == "Damage test"]
        self.assertEqual([i["key"] for i in menus[0]["items"]], [k for k, _ in dt.MENU])

        u = next(u for u in t.st.ground_units.values() if u.role is dt.GroundRole.GARRISON
                 and dt.dist(u.pos, t.base.pos) < 3 * dt.NM)
        u.spawn, u.dcs_group = SpawnState.SPAWNED, "gu:" + u.id
        self.w.groups[u.dcs_group] = [{"name": f"gu:{u.id}#{i}", "type": "M-1 Abrams",
                                       "pos": {"x": u.pos.x + 30 * i, "y": u.pos.y}} for i in range(1, 9)]
        self.w.groups[u.dcs_group].insert(0, {"name": f"gu:{u.id}#20", "type": "Soldier M4", "pos": {"x": t.base.pos.x,
                                                                                                    "y": t.base.pos.y}})
        for key, _ in dt.MENU[:2]:
            await t.run(key)
        spot = mock.Mock(static="st:blue_hogs#1", wreck=False, pos=dt.Pos(1.0, 2.0), heading=0.0, airframe=None, term=3)
        spot.name = "A3"
        t.s.dressing.lines["blue_hogs"] = mock.Mock(airbase=self.w.home, spots=[spot], type="A-10C_2",
                                                    squadron_id="blue_hogs", heading=0.0)

        await t.run("dt_jet")
        t.s.dressing.lines.clear()
        await t.run("dt_site")
        self.assertEqual([x for x in self.said if x[0] is False], [])
        self.assertEqual(sum(ok is True for ok, _ in self.said), 6)
        self.assertLess(t.function(dt.BASE), 1)
        bombers = [d["group"]["route"]["points"] for op, d in self.w.calls
                   if op == "spawn_group" and "bomber" in d["group"]["name"]]
        tasks = [[[k for k in p.get("task", {}).get("params", {}).get("tasks", []) if k["id"] == "Bombing"]
                  for p in points] for points in bombers]
        self.assertEqual([[len(p) for p in b] for b in tasks], [[0, 1, 0, 0]] * len(dt.BOMBERS))
        b = tasks[0][1][0]["params"]
        self.assertEqual((b["x"], b["y"]), (t.base.pos.x, t.base.pos.y))   # as mission files give it, not only ``point``
        self.assertEqual(t.function(t.power.id), 0)
        self.assertAlmostEqual(t.function(t.factory.id), 0.5, delta=0.1)
        self.assertEqual(len(t.st.vehicle_wrecks), 7)

        # the next mission: another flight, everything put back
        self.said.clear()
        self.w.dead.clear()
        first = t.flight
        await t.run("dt_next")
        self.assertIsNot(t.flight, first)
        self.assertFalse(first.committed)
        t.e.players = [{"pos": {"x": 0, "y": 0}}]
        t.s.damage.done |= set(t.wanted)
        t.s.on_mission = mock.AsyncMock()
        for oid in (t.factory.id, t.power.id):
            self.w.dead |= {f.dcs_ref for f in t.objs[oid].features if damage.down(t.st.objectives[oid], f)}
        t.s.wrecks.laid = {w.n: w for w in t.st.vehicle_wrecks}
        await t.check_next()
        self.assertEqual([ok for ok, _ in self.said if ok is not None], [True] * 4)


if __name__ == "__main__":
    unittest.main()
