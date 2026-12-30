"""campaign/debrief.py: players say what they saw (backlog item 16)."""
import asyncio
import json
import unittest

from campaign import debrief as mod
from campaign.debrief import Debriefs
from campaign.intel import Intel
from campaign.model import FlightState, GroundRole, Side, Waypoint
from campaign.picture import Picture
from campaign.roster import Roster, Viewer
from tests.test_picture import World

SA6 = {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.w = World()
        self.st = self.w.state
        self.bda, self.claims, self.told, self.air = [], [], [], False
        self.intel = Intel(self.st, self.w.theater, report=lambda side, kind, text:
                           (self.claims if kind == "claim" else self.bda).append(text))
        self.d = self.make()
        self.site = self.w.unit("red_sa6", Side.RED, 0, 40_000, dict(SA6), GroundRole.SAM)
        self.f = self.fly("dead1", "Colt 4", "DEAD", "red_sa6")

    def make(self):
        return Debriefs(self.st, intel=self.intel, tell=lambda u, t: self.told.append((u, t)),
                        name_of=lambda f: (Picture(self.st, self.w.theater, Side.BLUE).own_target(
                            f, self.st.packages.get(f.package_id)) or (None, ""))[1], air_start=lambda: self.air)

    def fly(self, fid, callsign, mission, target):
        f = self.w.flight(fid, "blue_sq", FlightState.PLANNED, mission=mission, player=True)
        f.callsign, f.committed, f.client_group = callsign, True, f"{callsign} {mission}"
        f.player_seats, f.slots = {1: "abc", 2: "def"}, {1: "41", 2: "42"}
        self.st.packages[f.package_id].target_id = target
        action = {"DEAD": "DEAD", "BAI": "CAS", "CAS": "CAS", "STRIKE": "BOMB"}.get(mission)
        if action:
            u = self.st.ground_units.get(target)
            pos = u.pos if u else self.w.theater.objectives[target].pos
            f.waypoints = [Waypoint(pos, 7000, action=action, params={"site": target} if mission == "DEAD" else {})]
        return f

    def ev(self, kind, seat=1, f=None, **more):
        f = f or self.f
        self.d.on_event({"kind": kind, "unit": {"name": f"{f.callsign}-{seat}", "group": f.client_group, **more}})

    def up(self, *seats, f=None):
        for s in seats or (1,):
            self.ev("birth", s, f, player=f"Pilot {s}")
            self.ev("takeoff", s, f)

    def later(self, s=600):
        self.st.clock += s
        self.intel.advance(self.st.clock - s, self.st.clock)

    def report(self, state="", ucid="abc", fid="dead1"):
        return self.d.file(ucid, {"id": fid, "marks": [{"state": state}]})


class SortieTests(Base):
    async def test_landing_asks_for_the_debrief_once(self):
        self.up()
        self.assertIsNone(self.d.form("abc"))          # still flying
        self.later()
        self.ev("land")
        self.ev("player_leave_unit")
        self.assertEqual(self.told, [("abc", "Colt 4: debrief waiting (also on the briefing room's UTILITY tab)")])
        form = self.d.form("abc")
        self.assertEqual((form["id"], form["waiting"], len(form["targets"])), ("dead1", 1, 1))
        self.assertRegex("\n".join(form["head"]), r"^Colt 4-1 DEAD\ntook off \d\d:\d\dL, landed \d\d:\d\dL$")
        self.assertIsNone(self.d.form("def"))          # never flew

    async def test_the_form_says_nothing_of_the_result(self):
        self.up()
        self.d.on_event({"kind": "kill", "killer": {"name": "fl:dead1#1"}, "victim": {"name": "gu:red_sa6#1"}})
        before = json.dumps([t.before for t in self.d.all[0].targets])
        self.site.composition = {}
        self.ev("land")
        self.assertEqual(json.dumps([t.before for t in self.d.all[0].targets]), before)
        self.assertEqual(set(self.d.form("abc")), {"id", "waiting", "head", "targets"})
        self.assertNotRegex(json.dumps(self.d.form("abc")), "(?i)kill|destroyed|hit")

    async def test_shot_down_and_the_flights_losses(self):
        self.up(1, 2)
        self.ev("unit_killed", 2)
        self.assertEqual([u for u, _ in self.told], ["def"])   # the other still flies
        self.f.state = FlightState.LOST
        self.f.committed, self.f.player_seats = False, {}      # the session's done with it
        await self.d.tick()
        self.assertEqual({p.ucid: p.how for p in self.d.all[0].pilots.values()}, {"abc": "lost", "def": "lost"})
        self.assertIn("Lost: Colt 4-2", self.d.form("abc")["head"])

    async def test_leaving_in_the_air_or_the_server(self):
        self.up(1, 2)
        self.ev("player_leave_unit", 1)
        self.d.on_player({"kind": "player_slot", "ucid": "def", "slot": "42"})    # their own jet
        self.assertIsNone(self.d.form("def"))
        self.d.on_player({"kind": "player_disconnect", "ucid": "def"})
        self.assertIn("left the jet", self.d.form("abc")["head"][1])
        self.assertIsNotNone(self.d.form("def"))

    async def test_never_took_off(self):
        self.ev("birth", player="Pilot 1")
        self.ev("player_leave_unit")
        self.assertIsNone(self.d.form("abc"))
        self.assertFalse(self.d.has("dead1"))
        self.f.committed = False
        await self.d.tick()
        self.assertEqual(self.d.all, [])

    async def test_an_air_start(self):
        self.air = True
        self.ev("birth", player="Pilot 1")
        self.later(25)
        self.ev("land")                       # DCS sends one: not a landing
        self.assertIsNone(self.d.form("abc"))
        self.ev("player_leave_unit")
        self.assertIsNotNone(self.d.form("abc"))

    async def test_rearmed_and_off_again(self):
        self.up()
        self.ev("land")
        self.ev("takeoff")
        self.assertIsNone(self.d.form("abc"))
        self.ev("land")
        self.assertEqual(len(self.told), 1)

    async def test_a_save_and_another_mission(self):
        self.up()
        saved = json.loads(json.dumps(self.d.export()))
        self.d = self.make()
        self.d.restore(saved)
        self.d.on_hello(None, False)
        self.assertIsNone(self.d.form("abc"))          # a server restart: still in the jet
        self.d.on_hello(None, True)
        self.assertIsNotNone(self.d.form("abc"))       # the mission changed under them
        saved = json.loads(json.dumps(self.d.export()))
        saved["debriefs"][0]["pilots"][0]["other"] = "a save of the first form's"
        self.d.restore(saved)
        self.assertTrue(self.report("destroyed")[0])
        self.assertEqual(len(self.told), 1)

    async def test_what_the_targets_are(self):
        self.w.unit("red_tanks", Side.RED, 0, 30_000, {"T-72B": 30}, GroundRole.ARMOR)
        t = lambda m, target: [(x.id, x.name) for x in self.d.targets(self.fly("x", "Ford 1", m, target), Side.BLUE)]  # noqa: E731
        self.assertEqual(t("BAI", "red_tanks")[0][0], "red_tanks")
        self.assertEqual(t("STRIKE", "red_depot"), [("red_depot", "Red Depot")])
        self.assertEqual(t("CAS", "east_town"), [("", "enemy forces at East Town")])   # not the town
        self.assertEqual(t("CAP", "east_town"), [])

    async def test_no_target_no_debrief(self):
        f = self.fly("cap1", "Ford 1", "CAP", "east_town")
        self.up(f=f)
        self.ev("land", f=f)
        self.assertEqual((self.told, self.d.form("abc")), ([], None))
        self.assertTrue(self.d.has("cap1"))            # still no claims made up for it

    async def test_the_question_fits_the_target(self):
        def asked(mission, target):
            self.d.all.clear()
            f = self.fly("x", "Ford 1", mission, target)
            self.up(f=f)
            self.ev("land", f=f)
            t = self.d.form("abc")["targets"][0]
            return t["ask"].split(": ")[-1], t["answers"]
        many = "how many of the vehicles did you destroy?"
        self.assertEqual(asked("DEAD", "red_sa6"), (many, ["All", "Some", "None", "Can't tell"]))
        self.assertEqual(asked("CAS", "east_town")[0], many)
        self.assertEqual(asked("STRIKE", "red_depot")[0], "how much of it did you destroy?")
        base = next(o.id for o in self.w.theater.objectives.values() if self.intel.kind_of(o.id) == "airbase")
        self.assertEqual(asked("STRIKE", base), ("what state is the runway in?", ["Closed", "Damaged", "Open", "Can't tell"]))
        self.assertEqual([Intel.report_text("bridge", s) for s in ("destroyed", "working", "unknown", "")],
                         ["down", "standing", "couldn't tell", ""])


class ReportTests(Base):
    def land(self):
        self.up(1, 2)
        s = self.intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4")
        self.later()
        self.ev("land", 1)
        self.later(60)
        self.ev("land", 2)
        self.f.state = FlightState.LANDED
        self.later(60)
        return s

    async def test_a_wrong_report_is_believed(self):
        self.land()
        self.assertEqual(self.claims, [])                     # no claim made up for players
        self.assertTrue(self.intel.belief(Side.BLUE, "red_sa6").unknown)
        self.assertEqual(self.report("destroyed"), (True, "Colt 4 debrief filed"))
        b = self.intel.belief(Side.BLUE, "red_sa6")
        self.assertFalse(b.unknown)
        self.assertFalse(b.seen["can_fire"])                  # though all of it still stands
        self.assertRegex(self.bda[-1], r"^BDA .*: all destroyed \(pilot report, Colt 4\)$")
        self.intel.fired(Side.BLUE, self.site)                # until it gives itself away
        self.assertTrue(self.intel.belief(Side.BLUE, "red_sa6").seen["can_fire"])
        self.assertIn("fired on our aircraft", self.bda[-1])

    async def test_damaged_or_working_never_shows_whats_really_there(self):
        self.land()
        self.site.composition = {"Kub 2P25 ln": 1}            # it can't fire any more
        for state, said in (("damaged", "some destroyed"), ("working", "none destroyed")):
            self.d.all[0].pilots["abc"].filed = None
            self.report(state)
            b = self.intel.belief(Side.BLUE, "red_sa6")
            self.assertEqual((b.seen["launchers"], b.seen["can_fire"]), (4, True))
            self.assertIn(f": {said} (pilot report", self.bda[-1])

    async def test_blank_or_couldnt_tell_leaves_it_unknown(self):
        self.land()
        self.assertTrue(self.report("unknown")[0])
        self.assertTrue(self.d.file("def", {"id": "dead1", "marks": {}})[0])   # an empty Lua table
        self.assertTrue(self.intel.belief(Side.BLUE, "red_sa6").unknown)
        self.assertEqual(self.bda, [])
        self.assertIn("  Nothing reported", self.d.reports(Side.BLUE))

    async def test_the_last_report_counts_and_both_are_kept(self):
        self.land()
        self.report("working", ucid="def")
        self.report("destroyed", ucid="abc")                  # who landed first, filed last
        self.assertFalse(self.intel.belief(Side.BLUE, "red_sa6").seen["can_fire"])
        text = "\n".join(self.d.reports(Side.BLUE))
        self.assertIn("none destroyed", text)
        self.assertIn("all destroyed", text)
        self.assertEqual(self.d.reports(Side.RED), [])

    async def test_newer_intel_stands(self):
        self.land()
        self.intel.looked(Side.BLUE, "red_sa6", "recon")
        ok, text = self.report("destroyed")
        self.assertTrue(ok and "newer look" in text, text)
        self.assertTrue(self.intel.belief(Side.BLUE, "red_sa6").seen["can_fire"])

    async def test_a_target_never_hit_can_be_reported(self):
        self.up()
        self.later()
        self.ev("land")
        self.assertIsNone(self.intel.belief(Side.BLUE, "red_sa6"))
        self.report("damaged")
        self.assertEqual(self.intel.belief(Side.BLUE, "red_sa6").look.source, "pilot")

    async def test_too_old_to_matter_is_only_kept(self):
        self.land()
        self.intel.beliefs.clear()
        self.st.clock += 13 * 3600
        self.assertEqual(self.report("destroyed"), (True, "Colt 4 debrief filed"))
        self.assertIsNone(self.intel.belief(Side.BLUE, "red_sa6"))

    async def test_once_and_only_ones_own(self):
        self.land()
        self.assertFalse(self.report("destroyed", ucid="zzz")[0])
        self.assertFalse(self.report("destroyed", fid="other")[0])
        self.assertFalse(self.d.file("abc", "nonsense")[0])
        self.assertTrue(self.report("nonsense")[0])
        p = self.d.all[0].pilots["abc"]
        self.assertEqual(p.marks, [{"state": ""}])
        self.assertFalse(self.report("destroyed")[0])         # filed already


class WindowTests(Base):
    async def test_the_form_and_the_file_button(self):
        calls, tasks = [], []

        async def hooks(op, data):
            calls.append(data)
            return {}
        m = Roster(self.st, self.w.theater, hooks)
        m.debriefs = self.d
        m.ucids = {1: "abc", 2: "def"}
        m.viewers = {1: Viewer(1, version=mod.DEBRIEF_VERSION), 2: Viewer(2, version=mod.DEBRIEF_VERSION - 1)}
        await m.send_debrief(1)
        self.up()
        self.ev("land")
        await m.send_debrief(1)
        await m.send_debrief(2)                        # an older script: nothing
        self.assertEqual([(c["player_id"], c["method"], c["args"][0]["debrief"].get("waiting"), c["args"][0]["show"]) for c in calls],
                         [(1, "campaignDebrief", None, False), (1, "campaignDebrief", 1, False)])
        await m.open_debrief(1)                        # the whiteboard's button
        self.assertTrue(calls[-1]["args"][0]["show"])
        text = json.dumps({"id": "dead1", "marks": [{"state": "destroyed"}]})
        self.assertTrue(m.on_player({"kind": "client_click", "player_id": 1, "ucid": "abc", "key": "debrief:" + text},
                                    lambda c: tasks.append(c)))
        await asyncio.gather(*tasks)
        self.assertEqual(calls[-1]["args"][0], {"debrief": {}, "show": False})
        m.on_player({"kind": "client_click", "player_id": 1, "key": "reports"}, tasks.append)
        await tasks[-1]
        self.assertEqual((calls[-1]["method"], calls[-1]["args"][0]["title"]), ("campaignWindow", "Debriefs filed"))
        self.assertIn("all destroyed", "\n".join(calls[-1]["args"][0]["lines"]))

    def test_the_filed_ones_page_by_page(self):
        self.d.reports = lambda side: [f"line {i}" for i in range(40)]
        first, last = self.d.page(Side.BLUE), self.d.page(Side.BLUE, 9)
        self.assertEqual((first["title"], first["lines"][0]), ("Debriefs filed, page 1 of 3", "line 0"))
        self.assertEqual([(b["key"], b["ok"]) for b in first["buttons"]], [("", False), ("reports:1", True)])
        self.assertEqual((last["lines"][:5], len(last["lines"])), (["line 36", "line 37", "line 38", "line 39", ""], mod.PAGE_LINES))
        self.d.reports = lambda side: []
        self.assertEqual(self.d.page(Side.BLUE)["lines"][0], "Nobody has filed one yet")


class EngineTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_engine_keeps_them(self):
        from campaign.scenarios.southern_syria import make
        from campaign.server import Engine
        from campaign.settings import load_settings

        async def call(op, data):
            return {}
        e = Engine(load_settings(None), make(), mission_call=call, hooks_call=call)
        self.assertIs(e.roster.debriefs, e.debriefs)
        self.assertIs(e.debriefs.intel, e.roster.intel)
        self.assertEqual(e.roster.intel.debriefed("x"), False)
        self.assertIn("debriefs", e.snapshot().extra["systems"])
        e.roster.ucids[3] = "abc"
        e.roster.viewers[3] = Viewer(3)
        e.tell_pilot("abc", "Colt 4: debrief waiting")
        await asyncio.gather(*e.tasks)
        self.assertIn("version 56", e.messages.entries[-1].text)   # they have no client script
        self.assertEqual(e.messages.entries[-1].ucid, "abc")


if __name__ == "__main__":
    unittest.main()
