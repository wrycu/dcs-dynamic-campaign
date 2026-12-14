"""The campaign's base mission: campaign/base_mission.py, the patcher's base parameters, and the
server setting a new campaign's mission up."""
import datetime as dt
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from campaign import base_mission
from campaign.model import (CampaignState, ObjectiveDef, ObjectiveState, ObjectiveType, Pos, Side, Theater)
from campaign.persist import dumps, loads
from tests import test_server, test_session
from tests.test_patch_mission import TEMPLATE_MISSION
from tests.test_scenario_file import TOML, load
from tools.build_test_missions import build


def world():
    objs = {o.id: o for o in [
        ObjectiveDef("ab_blue", "Blue AB", ObjectiveType.AIRBASE, Pos(0, 0), [], 3, dcs_airbase="Mafraq"),
        ObjectiveDef("ab_red", "Red AB", ObjectiveType.AIRBASE, Pos(0, 50_000), [], 3, dcs_airbase="Khalkhalah"),
        ObjectiveDef("ab_gone", "Captured", ObjectiveType.AIRBASE, Pos(0, 30_000), [], 3, dcs_airbase="Tha'lah"),
        ObjectiveDef("town", "Town", ObjectiveType.CITY, Pos(0, 10_000), [], 2)]}
    st = CampaignState("Syria", 0.0, {})
    for oid, side in (("ab_blue", Side.BLUE), ("ab_red", Side.RED), ("ab_gone", Side.BLUE), ("town", Side.RED)):
        st.objectives[oid] = ObjectiveState(oid, side)
    return st, Theater("Syria", objs, [])


IDS = {"Mafraq": 30, "Khalkhalah": 18, "Tha'lah": 5, "Unused": 7}


class ParamsTests(unittest.TestCase):
    def test_the_base(self):
        st, th = world()
        p = base_mission.params(st, th, {Side.BLUE: ["Jordan", "Israel"], Side.RED: ["Syria", "Atlantis"]},
                                airdromes=IDS, bullseye=Pos(1, 2), title="Southern Syria", description="A war.")
        self.assertEqual(p["coalitions"], {"blue": [2, 15, 59, 80], "red": [47, 81]})   # Atlantis: no DCS country
        self.assertEqual(p["airbase_coalitions"], {30: "BLUE", 18: "RED", 5: "BLUE"})     # who holds each
        self.assertEqual(p["forced_options"], {"labels": 0, "optionsView": "optview_onlyallies"})
        self.assertEqual(p["bullseye"], {"blue": {"x": 1, "y": 2}, "red": {"x": 1, "y": 2}})
        self.assertEqual(p["texts"]["sortie"], "Southern Syria")
        self.assertEqual(base_mission.marker("abc"), 'CAMPAIGN_ID = "abc"\n')

    def test_airdrome_ids_from_dcs_or_the_cache(self):
        live = {"Mafraq": {"id": 30, "category": 0}, "FARP 1": {"id": 900, "category": 1}}
        self.assertEqual(base_mission.airdrome_ids(live, "Syria"), {"Mafraq": 30})
        with self.assertLogs("campaign", "WARNING"):   # tests have no cache (tests/__init__.py)
            self.assertEqual(base_mission.airdrome_ids({}, "Syria"), {})

    def test_the_scenario_start(self):
        self.assertEqual(load(TOML).start, dt.datetime(2024, 6, 1, 8, 0))
        self.assertEqual(load('start = 2024-01-10T05:30:00\n' + TOML).start, dt.datetime(2024, 1, 10, 5, 30))
        self.assertEqual(load('start = 2024-01-10\n' + TOML).start, dt.datetime(2024, 1, 10, 8, 0))


SKELETON_DICT = '''dictionary = {
  ["DictKey_sortie_5"] = "",
  ["DictKey_descriptionText_1"] = "",
  ["DictKey_descriptionBlueTask_3"] = "",
  ["DictKey_descriptionRedTask_2"] = "",
}
'''


@unittest.skipUnless(shutil.which("luajit"), "needs luajit")
class PatchTests(unittest.TestCase):
    def test_the_patcher_sets_the_base(self):
        mission = TEMPLATE_MISSION.replace('  ["weather"]', '''  ["sortie"] = "DictKey_sortie_5",
  ["descriptionText"] = "DictKey_descriptionText_1",
  ["descriptionBlueTask"] = "DictKey_descriptionBlueTask_3",
  ["descriptionRedTask"] = "DictKey_descriptionRedTask_2",
  ["coalitions"] = { ["blue"] = { 2, 80 }, ["red"] = { 81 }, ["neutrals"] = { 15, 47, 59 } },
  ["forcedOptions"] = { ["labels"] = 4 },
  ["weather"]''')
        mission = mission.replace('["red"] = { ["country"] = {} },',
                                  '["red"] = { ["country"] = {} }, ["neutrals"] = { ["country"] = {} },')
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            template = t / "template.miz"
            with zipfile.ZipFile(template, "w") as z:
                z.writestr("mission", mission)
                z.writestr("warehouses", 'warehouses = { airports = { [18] = { ["coalition"] = "NEUTRAL" }, '
                                         '[30] = { ["coalition"] = "NEUTRAL" } }, warehouses = {} }\n')
                z.writestr("l10n/DEFAULT/dictionary", SKELETON_DICT)
            st, th = world()
            extra = base_mission.params(st, th, {Side.BLUE: ["Jordan", "Israel"], Side.RED: ["Syria"]},
                                        airdromes=IDS, bullseye=Pos(100, 200), title="Southern Syria",
                                        description="A war.")
            extra["drop_players"] = True
            p = build(template, t / "out", "s.miz", "lua/mission/campaign_bridge.lua", base_mission.marker("c1"), "x",
                      None, True, None, extra, {}, None, False)
            with zipfile.ZipFile(p) as z:
                for name in ("mission", "warehouses", "l10n/DEFAULT/dictionary"):
                    (t / name.split("/")[-1]).write_bytes(z.read(name))
            check = t / "check.lua"
            check.write_text("""
local function get(path, name) local f = assert(loadfile(path)); f(); return _G[name] end
local m = get(arg[1], "mission")
local w = get(arg[2], "warehouses")
local d = get(arg[3], "dictionary")
local function ids(l) table.sort(l) return table.concat(l, ",") end
print(ids(m.coalitions.blue), ids(m.coalitions.red), ids(m.coalitions.neutrals))
print(m.forcedOptions.labels, m.forcedOptions.optionsView, m.coalition.blue.bullseye.x, m.coalition.red.bullseye.y)
print(w.airports[18].coalition, w.airports[30].coalition, d[m.sortie], d[m.descriptionText])
print(#m.coalition.blue.country[1].plane.group, m.trig.actions[1]:find('CAMPAIGN_ID = \\\\"c1\\\\"', 1, true) ~= nil)
""")
            out = subprocess.run(["luajit", str(check), str(t / "mission"), str(t / "warehouses"), str(t / "dictionary")],
                                 capture_output=True, text=True, check=True)
            self.assertEqual(out.stdout.splitlines(), [
                "2,15,59,80\t47,81\t",                         # Jordan and Israel blue, Syria red
                "0\toptview_onlyallies\t100\t200",
                "RED\tBLUE\tSouthern Syria\tA war.",
                "0\ttrue",                                     # the template group dropped; the marker in the loader
            ])


class Session(test_session.SessionTests):
    """The base build: no flights, no DCS (the calendar's time), its own file name."""

    async def test_the_base_needs_no_dcs(self):
        self.e.calendar = lambda: dt.datetime(2024, 6, 1, 8, 0)
        self.e.scenario = mock.Mock(name="sc", theater_map="Syria")
        self.e.scenario.name = "southern_syria"
        self.e.scenario.base_mission.return_value = {"forced_options": {"labels": 0}}
        self.e.campaign_id = "c1"
        with mock.patch("tools.build_test_missions.build", return_value=Path("out.miz")) as b:
            rel = await self.s.build(self.s.base_name())
        self.assertEqual(rel, "campaign-dev\\campaign-southern_syria.miz")
        self.assertFalse([c for c in self.e.calls if c[1] == "query"])   # nothing asked of DCS
        args = b.call_args.args
        self.assertEqual((args[2], args[4]), ("campaign-southern_syria.miz", 'CAMPAIGN_ID = "c1"\n'))
        self.assertEqual(args[9]["forced_options"], {"labels": 0})
        self.assertEqual((args[9]["date"], args[9]["start_time"]), ({"Year": 2024, "Month": 6, "Day": 1}, 8 * 3600))
        self.assertEqual(self.w.state.session_builds, 0)               # the session files' turn unchanged


class Stub:
    def __init__(self):
        self.loaded = []

    def rebuild_block(self):
        return ""

    async def catch_up(self, when):
        self.loaded.append(when)
        return True


class NewCampaignTests(unittest.IsolatedAsyncioTestCase):
    def make(self, snap=None):
        sc = test_server.TestScenario()
        sc.start = dt.datetime(2024, 6, 1, 8, 0)
        e = test_server.EngineTests.make(self, sc, snap)
        e.session = Stub()
        return e

    async def test_a_new_campaign_has_the_scenarios_calendar_and_an_id(self):
        e = self.make()
        self.assertEqual(e.calendar(3600), dt.datetime(2024, 6, 1, 9, 0))
        self.assertTrue(e.fresh)
        again = self.make(loads(dumps(e.snapshot())))
        self.assertEqual((again.campaign_id, again.fresh), (e.campaign_id, False))

    async def test_which_missions_are_ours(self):
        e = self.make()
        self.assertEqual(e.not_ours({"campaign": e.campaign_id}), "")
        self.assertEqual(e.not_ours({"campaign": "other"}), "another campaign's mission")
        self.assertEqual(e.not_ours({}), "not the campaign's mission")       # a new campaign: anything else
        old = self.make(loads(dumps(e.snapshot())))
        self.assertEqual(old.not_ours({}), "")                               # a save: only the time counts

    async def test_a_new_campaign_replaces_the_mission_running(self):
        e = self.make()
        async def mission_call(op, data, real=e._mission_call):
            if op == "query" and data.get("what") == "mission":   # on time, but not ours
                return {"date": {"Year": 2024, "Month": 6, "Day": 1}, "abs": 8 * 3600}
            return await real(op, data)
        e._mission_call = mission_call
        with self.assertLogs("campaign", "INFO") as logs:
            await test_server.EngineTests.connect(self, e)
        self.assertEqual(e.session.loaded, [dt.datetime(2024, 6, 1, 8, 0)])
        self.assertTrue(any("not the campaign's mission" in line for line in logs.output))


def load_tests(loader, tests, pattern):
    """Only this module's own tests (Session inherits the session tests')."""
    suite = unittest.TestSuite()
    for case in (ParamsTests, PatchTests, NewCampaignTests):
        suite.addTests(loader.loadTestsFromTestCase(case))
    suite.addTest(Session("test_the_base_needs_no_dcs"))
    return suite


if __name__ == "__main__":
    unittest.main()
