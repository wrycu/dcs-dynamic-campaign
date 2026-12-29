"""tools/miz/patch_mission.lua run for real (needs luajit) on a minimal template."""
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from tools.build_test_missions import build

TEMPLATE_MISSION = """
mission = {
  ["coalition"] = {
    ["blue"] = { ["country"] = { [1] = { ["id"] = 2, ["name"] = "USA", ["plane"] = { ["group"] = { [1] = {
      ["groupId"] = 1, ["name"] = "Player", ["x"] = 0, ["y"] = 0, ["task"] = "CAP",
      ["route"] = { ["points"] = { [1] = { ["x"] = 0, ["y"] = 0, ["alt"] = 0, ["type"] = "TakeOffParking",
                                            ["action"] = "From Parking Area" } } },
      ["units"] = { [1] = {
        ["unitId"] = 1, ["name"] = "Player-1", ["type"] = "FA-18C_hornet", ["skill"] = "Client",
        ["x"] = 0, ["y"] = 0, ["heading"] = 3.0454, ["psi"] = -3.0454, ["callsign"] = { [1] = 1, [2] = 1, [3] = 1, ["name"] = "Enfield11" },
        ["datalinks"] = { ["Link16"] = {
          ["network"] = { ["donors"] = { [1] = { ["missionUnitId"] = 1 } },
                          ["teamMembers"] = { [1] = { ["missionUnitId"] = 1 } } },
          ["settings"] = { ["AIC_Channel"] = 1 } } },
      } },
    } } } } } },
    ["red"] = { ["country"] = {} },
  },
  ["weather"] = { ["atmosphere_type"] = 0, ["qnh"] = 760, ["season"] = { ["temperature"] = 20 },
                  ["clouds"] = { ["preset"] = "Preset8", ["base"] = 2000, ["density"] = 0, ["thickness"] = 200 },
                  ["wind"] = { ["atGround"] = { ["speed"] = 3, ["dir"] = 90 } } },
}
"""


@unittest.skipUnless(shutil.which("luajit"), "needs luajit")
class PatchMissionTest(unittest.TestCase):
    def test_client_group_datalinks_name_its_own_units(self):
        # After Run 41: each seat's datalinks were the template unit's, naming unitId 1 as the only
        # team member; going back to DCS's menu crashed its Link16 init on the second Hornet and
        # left a black screen.
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            template = t / "template.miz"
            with zipfile.ZipFile(template, "w") as z:
                z.writestr("mission", TEMPLATE_MISSION)
                z.writestr("warehouses", "warehouses = { airports = { [24] = {} }, warehouses = {} }\n")
            cg = {"name": "Colt 4 SEAD", "x": 100.0, "y": 100.0, "airdrome_id": 24, "start": "hot", "units": [
                {"name": f"Colt 4-{i}", "skill": "Client" if i == 1 else "High", "type": "FA-18C_hornet",
                 "x": 100.0, "y": 100.0 + 20 * i, "heading": 0.0, "parking": i} for i in (1, 2, 3)]}
            p = build(template, t / "out", "s.miz", "lua/mission/campaign_bridge.lua", "", "x", None, True, None,
                      {"client_groups": [cg], "drop_players": True}, {}, None, False)
            with zipfile.ZipFile(p) as z:
                (t / "mission").write_bytes(z.read("mission"))
            check = t / "check.lua"
            check.write_text("""
local f = assert(loadfile(arg[1])); f()
for _, c in pairs(mission.coalition.blue.country) do for _, g in pairs((c.plane or {}).group or {}) do
  for _, u in ipairs(g.units) do
    local ids, net = {}, u.datalinks.Link16.network
    for k, v in ipairs(net.teamMembers) do ids[k] = v.missionUnitId end
    local all = {}
    for k, v in ipairs(g.units) do all[k] = v.unitId end
    print(u.name, table.concat(ids, ","), table.concat(all, ","), #net.donors)
  end
end end
""")
            out = subprocess.run(["luajit", str(check), str(t / "mission")], capture_output=True, text=True, check=True)
            rows = [line.split("\t") for line in out.stdout.strip().splitlines()]
            self.assertEqual(len(rows), 3)
            for name, members, units, donors in rows:
                self.assertEqual(members, units, name)   # the group's own units, in seat order
                self.assertEqual(donors, "0", name)

    def test_an_air_start_puts_the_jets_in_the_air(self):
        # Test aid [server] air_start (campaign/session.py air_start).
        import math
        from campaign.model import Pos
        from campaign.session import air_start
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            template = t / "template.miz"
            with zipfile.ZipFile(template, "w") as z:
                z.writestr("mission", TEMPLATE_MISSION)
                z.writestr("warehouses", "warehouses = { airports = { [24] = {} }, warehouses = {} }\n")
            cg = {"name": "Colt 4 SEAD", "x": 100.0, "y": 100.0, "airdrome_id": 24, "start": "hot",
                  "points": [{"x": 100.0, "y": 100.0, "alt": 0, "type": "TakeOffParkingHot",
                              "action": "From Parking Area Hot", "airdromeId": 24, "speed": 0},
                             {"x": 9000.0, "y": 100.0, "alt": 3000, "type": "Turning Point",
                              "action": "Turning Point", "speed": 220}],
                  "units": [{"name": f"Colt 4-{i}", "skill": "Client", "type": "FA-18C_hornet",
                             "x": 100.0, "y": 100.0, "heading": 0.0, "parking": i} for i in (1, 2)]}
            air_start(cg, Pos(50_000, 20_000), 1829.0, math.pi / 2)
            p = build(template, t / "out", "s.miz", "lua/mission/campaign_bridge.lua", "", "x", None, True, None,
                      {"client_groups": [cg], "drop_players": True}, {}, None, False)
            with zipfile.ZipFile(p) as z:
                (t / "mission").write_bytes(z.read("mission"))
            check = t / "check.lua"
            check.write_text("""
local f = assert(loadfile(arg[1])); f()
for _, c in pairs(mission.coalition.blue.country) do for _, g in pairs((c.plane or {}).group or {}) do
  local p = g.route.points[1]
  print("P", p.type, p.action, p.x, p.y, p.alt, p.speed, tostring(p.airdromeId), #g.route.points)
  for _, u in ipairs(g.units) do print("U", u.x, u.y, u.alt, u.speed, tostring(u.parking), u.heading, u.psi) end
end end
""")
            out = subprocess.run(["luajit", str(check), str(t / "mission")], capture_output=True, text=True, check=True)
            rows = [line.split("\t") for line in out.stdout.strip().splitlines()]
            self.assertEqual(rows[0], ["P", "Turning Point", "Turning Point", "50000", "20000", "1829", "150", "nil", "2"])
            (_, x1, y1, a1, s1, p1, h1, psi1), (_, x2, y2, a2, s2, p2, _, psi2) = rows[1:]
            self.assertAlmostEqual(float(h1), math.pi / 2, places=4)
            for psi in (psi1, psi2):     # a client in the air flies psi: not the template jet's (home test, 2026-12-28)
                self.assertAlmostEqual(float(psi), -math.pi / 2, places=4)
            self.assertEqual((x1, y1, a1, s1, p1), ("50000", "20000", "1829", "150", "nil"))
            self.assertEqual((a2, s2, p2), ("1829", "150", "nil"))
            self.assertLess(float(y2), 20_000)   # heading east: the wingman behind (west), and to the right (south)
            self.assertLess(float(x2), 50_000)

    def test_weather_merges_but_clouds_are_replaced(self):
        # Item 12: a clear sky has no preset, so the template's must go, not be merged into.
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            template = t / "template.miz"
            with zipfile.ZipFile(template, "w") as z:
                z.writestr("mission", TEMPLATE_MISSION)
                z.writestr("warehouses", "warehouses = { airports = { [24] = {} }, warehouses = {} }\n")
            wx = {"clouds": {"base": 2500, "density": 0, "thickness": 200, "iprecptns": 0},
                  "wind": {"atGround": {"speed": 6}}, "qnh": 752}
            p = build(template, t / "out", "s.miz", "lua/mission/campaign_bridge.lua", "", "x", None, True, None,
                      {"weather": wx}, {}, None, False)
            with zipfile.ZipFile(p) as z:
                (t / "mission").write_bytes(z.read("mission"))
            check = t / "check.lua"
            check.write_text("""
local f = assert(loadfile(arg[1])); f()
local w = mission.weather
print(tostring(w.clouds.preset), w.clouds.base, w.wind.atGround.speed, w.wind.atGround.dir, w.qnh,
      w.season.temperature)
""")
            out = subprocess.run(["luajit", str(check), str(t / "mission")], capture_output=True, text=True, check=True)
            self.assertEqual(out.stdout.split(), ["nil", "2500", "6", "90", "752", "20"])


if __name__ == "__main__":
    unittest.main()
