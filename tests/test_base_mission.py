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


VIPER_TEMPLATE = """      [2] = {
        ["groupId"] = 2, ["name"] = "Client template F-16", ["x"] = 0, ["y"] = 0, ["task"] = "CAP",
        ["route"] = { ["points"] = { [1] = { ["x"] = 0, ["y"] = 0, ["alt"] = 0, ["type"] = "TakeOffParking",
                                              ["action"] = "From Parking Area" } } },
        ["units"] = { [1] = { ["unitId"] = 2, ["name"] = "V-1", ["type"] = "F-16C_50", ["skill"] = "Client",
                              ["x"] = 0, ["y"] = 0, ["Radio"] = { [1] = { ["channels"] = { [1] = 305 } } } } },
      },
"""


@unittest.skipUnless(shutil.which("luajit"), "needs luajit")
class TypeTemplateTests(unittest.TestCase):
    def test_each_type_from_its_own_template(self):
        mission = TEMPLATE_MISSION.replace('["skill"] = "Client",\n',
                                           '["skill"] = "Client", ["Radio"] = { [1] = { ["channels"] = { [1] = 251 } } },\n', 1)
        mission = mission.replace("    } } } } } },\n    [\"red\"]", "    },\n" + VIPER_TEMPLATE + "    } } } } },\n    [\"red\"]")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            template = t / "template.miz"
            with zipfile.ZipFile(template, "w") as z:
                z.writestr("mission", mission)
                z.writestr("warehouses", "warehouses = { airports = { [18] = {} }, warehouses = {} }\n")
            groups = [{"name": n, "airdrome_id": 18, "x": 0, "y": 0,
                       "units": [{"name": n + "-1", "skill": "Client", "type": ty}]}
                      for n, ty in (("Viper", "F-16C_50"), ("Hornet", "FA-18C_hornet"), ("Mudhen", "F-15ESE"))]
            p = build(template, t / "out", "s.miz", "lua/mission/campaign_bridge.lua", "", "x", None, True, None,
                      {"client_groups": groups, "drop_players": True}, {}, None, False)
            with zipfile.ZipFile(p) as z:
                (t / "mission").write_bytes(z.read("mission"))
            check = t / "check.lua"
            check.write_text("""local f = assert(loadfile(arg[1])); f()
for _, g in ipairs(mission.coalition.blue.country[1].plane.group) do
  local u = g.units[1]
  print(g.name, u.type, u.Radio and u.Radio[1].channels[1] or "none")
end""")
            out = subprocess.run(["luajit", str(check), str(t / "mission")], capture_output=True, text=True, check=True)
            self.assertEqual(out.stdout.splitlines(), [
                "Viper\tF-16C_50\t305",           # the Viper template's radio
                "Hornet\tFA-18C_hornet\t251",     # the Hornet's
                "Mudhen\tF-15ESE\tnone",          # no template: the first one's, its radios dropped
            ])            # and both templates gone


# The start trigger as DCS runs it: DO SCRIPT and DO SCRIPT FILE, the bridge stubbed (it records
# that it ran, and skips itself once loaded, as the real one does).
RUN_TRIGGER = r"""
local mission = (function() local f = assert(loadfile(arg[1])); f(); return mission end)()
local mapResource = (function() local f = assert(loadfile(arg[2])); f(); return mapResource end)()
local dir, ran = arg[3], {}
env = { info = function(m) print(m) end, error = function(m) print("ERROR " .. m) end }
trigger = { action = { outText = function(m) print("OUT " .. m) end } }
local real_loadfile = loadfile
loadfile = function(path)
  if arg[4] == "repo" and path:find("campaign_bridge.lua", 1, true) then
    return function() if not CB then CB = true; print("bridge ran from the repo") end end
  end
  return nil, "no such file " .. path
end
function a_do_script(text) assert(loadstring(text))() end
function getValueResourceByKey(key) return dir .. "/" .. mapResource[key] end
function a_do_script_file(path)
  local f = assert(io.open(path)); local src = f:read("*a"); f:close()
  assert(src:find("CampaignBridge.loaded", 1, true), "not the bridge")
  if not CB then CB = true; print("bridge ran from the mission") end
end
assert(loadstring(mission.trig.actions[1]))()
print("campaign " .. tostring(CAMPAIGN_ID), #mission.trigrules[1].actions, mission.trigrules[1].actions[2].predicate)
"""


@unittest.skipUnless(shutil.which("luajit"), "needs luajit")
class EmbedTests(unittest.TestCase):
    def run_trigger(self, where):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            template = t / "template.miz"
            with zipfile.ZipFile(template, "w") as z:
                z.writestr("mission", TEMPLATE_MISSION)
                z.writestr("warehouses", "warehouses = { airports = {}, warehouses = {} }\n")
                z.writestr("l10n/DEFAULT/mapResource", 'mapResource = { ["ResKey_advancedFile_3"] = "other.lua" }\n')
            p = build(template, t / "out", "s.miz", "lua/mission/campaign_bridge.lua", base_mission.marker("c1"), "x",
                      None, True, None, {"drop_players": True}, {}, None, False, embed=True)
            x = t / "x"
            with zipfile.ZipFile(p) as z:
                z.extractall(x)
            (t / "run.lua").write_text(RUN_TRIGGER)
            out = subprocess.run(["luajit", str(t / "run.lua"), str(x / "mission"), str(x / "l10n/DEFAULT/mapResource"),
                                  str(x / "l10n/DEFAULT"), where], capture_output=True, text=True, check=True)
            res = (x / "l10n/DEFAULT/mapResource").read_text()
            self.assertIn('"ResKey_advancedFile_4"', res)    # after the template's own
            self.assertIn('"other.lua"', res)
            self.assertEqual((x / "l10n/DEFAULT/campaign_bridge.lua").read_bytes(),
                             (Path(__file__).parent.parent / "lua/mission/campaign_bridge.lua").read_bytes())
            return [line for line in out.stdout.splitlines() if not line.startswith("[loader] running")]

    def test_the_repos_copy_runs_where_there_is_one(self):
        self.assertEqual(self.run_trigger("repo"), ["bridge ran from the repo", "campaign c1\t2\ta_do_script_file"])

    def test_the_missions_copy_runs_without_the_repo(self):
        lines = self.run_trigger("none")
        self.assertEqual(lines[1:], ["bridge ran from the mission", "campaign c1\t2\ta_do_script_file"])
        self.assertIn("no repo here", lines[0])

    def test_test_missions_are_for_any_campaign(self):
        from tools.build_test_missions import ANY_CAMPAIGN, loader
        self.assertEqual(ANY_CAMPAIGN, 'CAMPAIGN_ID = "any"\n')
        self.assertNotIn("DO SCRIPT FILE", loader("x.lua"))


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

    async def test_built_without_the_committed_flights_when_dcs_is_not_there(self):
        self.e.calendar = lambda: dt.datetime(2024, 6, 1, 9, 0)
        self.e.scenario = mock.Mock(name="sc", theater_map="Syria")
        self.e.scenario.name = "southern_syria"
        self.e.scenario.base_mission.return_value = {}
        f = self.f
        f.committed, f.client_group = True, "before"
        self.assertEqual(self.s.waiting(), [f])
        with mock.patch("tools.build_test_missions.build", return_value=Path("out.miz")) as b:
            await self.s.build_first()
        self.assertEqual((b.call_args.args[2], b.call_args.args[9]["client_groups"]), ("campaign-southern_syria.miz", []))
        self.assertFalse([c for c in self.e.calls if c[1] == "query"])
        self.assertEqual((f.client_group, f.committed, self.s.building), ("before", True, False))

    async def test_never_built_over_the_mission_dcs_has_loaded(self):
        self.assertEqual(self.s.paths()[2], "campaign-session-a.miz")
        self.s.on_player({"kind": "mission_load", "stage": "end",
                          "file": "C:\\users\\steamuser\\Saved Games\\DCS\\Missions\\campaign-dev\\Campaign-Session-A.miz"})
        self.assertEqual(self.s.loaded_file, "Campaign-Session-A.miz")
        self.assertEqual(self.s.paths()[2], "campaign-session-b.miz")   # not the one running
        self.w.state.session_builds = 1
        self.assertEqual(self.s.paths()[2], "campaign-session-b.miz")
        self.s.on_player({"kind": "mission_load", "stage": "requested", "path": "x.miz"})   # not loaded yet
        self.assertEqual(self.s.loaded_file, "Campaign-Session-A.miz")


class Stub:
    def __init__(self):
        self.loaded = []

        self.first, self.building, self.jets, self.loaded_file = 0, False, [], ""

    def rebuild_block(self):
        return ""

    def waiting(self):
        return self.jets

    def base_name(self):
        return "campaign-x.miz"

    async def build_first(self):
        self.first += 1
        return self.base_name()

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
        self.assertEqual(e.not_ours({"campaign": "any"}), "")                # a test mission
        self.assertEqual(e.not_ours({}), "not the campaign's mission")       # built by no campaign
        old = self.make(loads(dumps(e.snapshot())))
        self.assertEqual(old.not_ours({}), "not the campaign's mission")     # from a save too
        e.scenario.start = None
        self.assertEqual(e.not_ours({}), "")                                 # a scenario without a base

    async def refresh(self, e, connected=(), players=()):
        async def hooks(op, data):
            return list(players)
        e.hooks_call = hooks
        e.bridge = mock.Mock(connected=lambda src: src in connected)
        with mock.patch("campaign.server.FIRST_WAIT_S", 0):
            await e.refresh_first()
        return e.session.first

    async def test_the_file_to_host_is_brought_up_to_date_unless_dcs_has_a_mission_open(self):
        from campaign.protocol import Src
        self.assertEqual(await self.refresh(self.make()), 1)                                 # DCS isn't running
        self.assertEqual(await self.refresh(self.make(), {Src.HOOKS}), 1)                    # it's at its menu
        self.assertEqual(await self.refresh(self.make(), {Src.HOOKS}, [{"id": 1}]), 0)       # paused in a mission
        self.assertEqual(await self.refresh(self.make(), {Src.HOOKS, Src.MISSION}), 0)

    async def test_the_file_to_host_is_replaced_if_a_flight_is_committed(self):
        for hosted, loads in (("Campaign-X.miz", 1), ("campaign-session-a.miz", 0)):
            e = self.make()
            e.session.jets = ["uzi"]
            await self.refresh(e)
            e.session.loaded_file = hosted
            async def mission_call(op, data, real=e._mission_call, mark=e.campaign_id):
                if op == "query" and data.get("what") == "mission":
                    return {"date": {"Year": 2024, "Month": 6, "Day": 1}, "abs": 8 * 3600, "campaign": mark}
                return await real(op, data)
            e._mission_call = mission_call
            e.session.on_mission = mock.AsyncMock()
            await test_server.EngineTests.connect(self, e)
            self.assertEqual(len(e.session.loaded), loads, hosted)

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
    for case in (ParamsTests, PatchTests, TypeTemplateTests, EmbedTests, NewCampaignTests):
        suite.addTests(loader.loadTestsFromTestCase(case))
    suite.addTest(Session("test_the_base_needs_no_dcs"))
    suite.addTest(Session("test_built_without_the_committed_flights_when_dcs_is_not_there"))
    suite.addTest(Session("test_never_built_over_the_mission_dcs_has_loaded"))
    return suite


if __name__ == "__main__":
    unittest.main()
