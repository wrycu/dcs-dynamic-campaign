"""The comms plan (campaign/comms.py): blue's frequencies, a player flight's presets, the jets'
radios in the session mission and the kneeboard's COMMS page."""
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from campaign import airframes, comms
from campaign.model import Battle, FlightState, Package, Pos, Side, SideState, Waypoint
from campaign.navaids import Airfield
from tests.test_patch_mission import TEMPLATE_MISSION
from tests.test_picture import World
from tools.build_test_missions import build


def world():
    w = World()
    w.state.sides[Side.BLUE] = SideState(Side.BLUE, {})
    w.state.sides[Side.RED] = SideState(Side.RED, {})
    return w


def khzs(values):
    return {comms.khz(v) for v in values}


class AssignTests(unittest.TestCase):
    def setUp(self):
        self.w = world()
        self.a = self.w.flight("a", "blue_sq", FlightState.PLANNED)
        self.b = self.w.flight("b", "blue_sq", FlightState.ENROUTE)
        self.red = self.w.flight("r", "red_sq", FlightState.PLANNED)
        self.w.state.packages["p_r"].side = Side.RED
        self.awacs = self.w.flight("aw", "blue_sq", FlightState.PLANNED, mission="AWACS")
        self.awacs.waypoints = [Waypoint(Pos(0, -50_000), 9000, action="ORBIT",
                                         params={"support": "AWACS", "freq_mhz": 251.0})]
        self.c = comms.Comms(self.w.state, seed="one", towers=lambda: (250.1,))

    def test_every_flight_package_and_track_its_own(self):
        self.c.assign(self.w.state)
        st = self.w.state
        flights = [self.a.freq_mhz, self.b.freq_mhz]
        packages = [st.packages["p_a"].freq_mhz, st.packages["p_b"].freq_mhz]
        support = list(st.sides[Side.BLUE].support_freqs.values())
        self.assertEqual(sorted(st.sides[Side.BLUE].support_freqs), ["AWACS", "TANKER basket", "TANKER boom"])
        every = flights + packages + support
        self.assertEqual(len(khzs(every)), 7)                           # all different
        for m in every:
            self.assertTrue(225 <= m <= 399.975, m)
            self.assertEqual(comms.khz(m) % 25, 0)                    # 25 kHz steps
        self.assertFalse(khzs(every) & khzs([243.0, 250.1, 124.0, 125.0, 126.0]))   # guard, a tower, red support
        self.assertEqual(self.red.freq_mhz, 0.0)                        # red: none
        self.assertEqual(st.packages["p_r"].freq_mhz, 0.0)
        # The AWACS flies its track's, and its station says so (its spawn and the kneeboard read it).
        self.assertEqual(self.awacs.freq_mhz, st.sides[Side.BLUE].support_freqs["AWACS"])
        self.assertEqual(self.awacs.waypoints[0].params["freq_mhz"], self.awacs.freq_mhz)
        self.assertEqual(st.packages["p_aw"].freq_mhz, self.awacs.freq_mhz)

    def test_kept_and_each_campaign_its_own(self):
        self.c.assign(self.w.state)
        first = self.a.freq_mhz
        self.assertEqual(self.c.assign(self.w.state), 0)                # nothing new to give
        self.assertEqual(self.a.freq_mhz, first)
        other = world()
        a2 = other.flight("a", "blue_sq", FlightState.PLANNED)
        comms.Comms(other.state, seed="two", towers=lambda: ()).assign(other.state)
        self.assertNotEqual(a2.freq_mhz, first)                         # another campaign: another

    def test_a_finished_flights_is_free_again(self):
        self.c.assign(self.w.state)
        used = comms.in_use(self.w.state)
        self.assertIn(comms.khz(self.b.freq_mhz), used)
        self.b.state = FlightState.LANDED
        used = comms.in_use(self.w.state)
        self.assertNotIn(comms.khz(self.b.freq_mhz), used)
        self.assertNotIn(comms.khz(self.w.state.packages["p_b"].freq_mhz), used)   # its package's too

    def test_our_troops_in_a_battle(self):
        st, ss = self.w.state, self.w.state.sides[Side.BLUE]
        self.a.mission, self.a.target_id = "CAS", "red_ab"
        self.c.assign(st)
        mhz = ss.battle_freqs["red_ab"]                        # it's going there: before there's a battle, or between two
        self.assertIn(comms.khz(mhz), comms.in_use(st))
        last = comms.flight_presets(st, self.w.theater, self.a)[-1]
        self.assertEqual((last.name, last.who, last.mhz), ("TROOPS", f"Troops at {self.w.theater.objectives['red_ab'].name}", mhz))
        self.a.state = FlightState.LANDED
        st.battles["red_ab"] = Battle("red_ab", Side.RED, 0.0)
        self.c.assign(st)
        self.assertEqual(ss.battle_freqs, {"red_ab": mhz})
        del st.battles["red_ab"]
        self.c.assign(st)
        self.assertEqual(ss.battle_freqs, {"red_ab": mhz})        # for a last word
        st.clock += comms.OVER_S
        self.c.assign(st)
        self.assertEqual(ss.battle_freqs, {})

    def test_a_vipers_flight_is_on_vhf(self):
        st = self.w.state
        self.a.freq_mhz = 300.0                                  # from before
        st.squadrons["blue_sq"].aircraft_type = "F-16C_50"
        self.c.assign(st)
        self.assertTrue(138 <= self.a.freq_mhz < 152, self.a.freq_mhz)
        self.assertEqual(self.c.assign(st), 0)
        pre = comms.presets(st, self.a, [("Tower", 252.95)])
        self.assertEqual([(p.radio, p.channel, p.name) for p in pre],
                         [(2, 1, "FLIGHT"), (1, 1, "PACKAGE"), (1, 2, "AWACS"), (1, 3, "BOOM"), (1, 4, "BASKET"), (1, 5, "TOWER")])
        self.b.freq_mhz, self.b.committed = 300.0, True          # its jets have that one already
        self.c.assign(st)
        self.assertEqual((self.b.freq_mhz, comms.presets(st, self.b)[0].radio), (300.0, 1))

    def test_the_presets(self):
        self.c.assign(self.w.state)
        st = self.w.state
        self.a.waypoints.append(Waypoint(Pos(0, 100_000), 0, action="LAND", params={"base": "red_ab"}))
        for oid, name in (("blue_ab", "Blue AB"), ("red_ab", "Red AB")):
            self.w.theater.objectives[oid].dcs_airbase = name
        fields = {64: Airfield(252.95, 122.6), 65: Airfield(None, 118.1)}
        ab = {"Blue AB": {"id": 64}, "Red AB": {"id": 65}}
        pre = comms.flight_presets(st, self.w.theater, self.a, fields, ab)
        self.assertEqual([(p.channel, p.name) for p in pre],
                         [(1, "FLIGHT"), (2, "PACKAGE"), (3, "AWACS"), (4, "BOOM"), (5, "BASKET"), (6, "TOWER")])
        self.assertEqual((pre[0].mhz, pre[1].mhz), (self.a.freq_mhz, st.packages["p_a"].freq_mhz))
        self.assertEqual((pre[5].who, pre[5].mhz), ("Blue Ab tower", 252.95))   # the recovery field has no UHF


VIPER = '''      [2] = {
        ["groupId"] = 2, ["name"] = "Client template F-16", ["x"] = 0, ["y"] = 0, ["task"] = "CAP",
        ["route"] = { ["points"] = { [1] = { ["x"] = 0, ["y"] = 0, ["alt"] = 0, ["type"] = "TakeOffParking",
                                              ["action"] = "From Parking Area" } } },
        ["units"] = { [1] = { ["unitId"] = 2, ["name"] = "V-1", ["type"] = "F-16C_50", ["skill"] = "Client",
                              ["x"] = 0, ["y"] = 0, ["Radio"] = {
                                [1] = { ["channels"] = { [1] = 305, [2] = 264, [3] = 265 }, ["modulations"] = { [1] = 0 } },
                                [2] = { ["channels"] = { [1] = 127, [2] = 135, [3] = 136 }, ["modulations"] = { [1] = 0 } },
                              } } },
      },
'''


@unittest.skipUnless(shutil.which("luajit"), "needs luajit")
class RadioTests(unittest.TestCase):
    def test_the_presets_go_in_the_uhf_radios(self):
        out = self.run_patch()
        self.assertEqual(out[0], "287.35\t0")                          # the jets start on the flight's
        for line in out[1:]:   # UHF: ours first, the template's after; VHF untouched
            self.assertEqual(line, "287.35\t311.775\t265\tnil\tnil\t127\t135\tnil")

    def test_a_vipers_vhf_radio_has_its_flight(self):
        for line in self.run_patch(vhf=[{"mhz": 141.5, "name": "FLIGHT"}])[1:]:
            self.assertTrue(line.startswith("287.35\t311.775\t265\tnil\tnil\t141.5\t135\t"), line)
        lines = self.run_patch(kind="A-10C_2", vhf=[{"mhz": 141.5, "name": "FLIGHT"}], check="""
print(mission.coalition.blue.country[1].plane.group[1].units[1].Radio[3].channels[1])""")
        self.assertEqual(lines, ["31.5"])                            # FM: left alone

    def run_patch(self, viper=VIPER, kind="F-16C_50", check=None, vhf=None):
        mission = TEMPLATE_MISSION.replace("    } } } } } },\n    [\"red\"]", "    },\n" + viper + "    } } } } },\n    [\"red\"]")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            template = t / "template.miz"
            with zipfile.ZipFile(template, "w") as z:
                z.writestr("mission", mission)
                z.writestr("warehouses", "warehouses = { airports = { [18] = {} }, warehouses = {} }\n")
            group = {"name": "Viper", "airdrome_id": 18, "x": 0, "y": 0, "frequency": 287.35,
                     "presets": [{"mhz": 287.35, "name": "FLIGHT"}, {"mhz": 311.775, "name": "PACKAGE"}],
                     "presets2": [{"mhz": 311.775, "name": "PACKAGE"}, {"mhz": 287.35, "name": "FLIGHT"}],
                     "units": [{"name": "Viper-1", "skill": "Client", "type": kind, "radios": comms.jet_radios(kind)},
                               {"name": "Viper-2", "skill": "Client", "type": kind, "radios": comms.jet_radios(kind)}]}
            if vhf:
                group["presets_vhf"] = vhf
            p = build(template, t / "out", "s.miz", "lua/mission/campaign_bridge.lua", "", "x", None, True, None,
                      {"client_groups": [group], "drop_players": True}, {}, None, False)
            with zipfile.ZipFile(p) as z:
                (t / "mission").write_bytes(z.read("mission"))
            (t / "check.lua").write_text("local f = assert(loadfile(arg[1])); f()\n" + (check or """
local g = mission.coalition.blue.country[1].plane.group[1]
print(g.frequency, g.modulation)
for _, u in ipairs(g.units) do
  local r1, r2 = u.Radio[1], u.Radio[2]
  print(r1.channels[1], r1.channels[2], r1.channels[3], r1.channelsNames[1], r1.channelsNames[2],
        r2.channels[1], r2.channels[2], r2.channelsNames)
end"""))
            return subprocess.run(["luajit", str(t / "check.lua"), str(t / "mission")], capture_output=True,
                                  text=True, check=True).stdout.splitlines()

    def test_a_jet_of_another_type_than_the_template(self):
        """The A-10C flew with DCS's own presets (2026-12-29): the template's a Viper."""
        def radios(kind):
            lines = self.run_patch(kind=kind, check="""
for i, r in ipairs(mission.coalition.blue.country[1].plane.group[1].units[2].Radio) do
  print(#r.channels, #r.modulations, r.channels[1], r.channels[2], r.channels[3], r.modulations[1], r.channelsNames[1], #r.channelsNames, r.channelsNames[25])
end""")
            return [line.split("\t") for line in lines]
        self.assertEqual(radios("A-10C_2"), [["25", "25", "287.35", "311.775", "265", "0", "FLIGHT", "25", "Channel  25"],   # a name for each, as the Mission Editor
                                             ["20", "20", "311.775", "287.35", "265", "0", "nil", "0", "nil"],
                                             ["20", "20", "31.5", "45.7", "57", "1", "nil", "0", "nil"]])
        self.assertEqual([r[2] for r in radios("F-15ESE")], ["287.35", "311.775", "287.35"])    # its second starts with VHF presets
        self.assertEqual([r[2] == "287.35" for r in radios("F-4E-45MC")], [True, False])                # its AUX has only 265-285 MHz

    def test_every_players_airframe_has_its_radios(self):
        for a in airframes.AIRFRAMES:
            self.assertEqual(bool(comms.jet_radios(a.type)), a.type != "F-15C", a.type)

    def test_a_second_uhf_radio_starts_on_the_package(self):
        out = self.run_patch(kind="FA-18C_hornet")
        for line in out[1:]:   # radio 2 too: the package's first, so it starts on it
            self.assertTrue(line.startswith("287.35\t311.775\t265\tnil\tnil\t311.775\t287.35\ttable:"), line)


class SecondRadioTests(unittest.TestCase):
    def test_package_first_on_the_second_radio(self):
        pre = [comms.Preset(1, "FLIGHT", "Uzi 4", 287.35), comms.Preset(2, "PACKAGE", "Package", 311.775),
               comms.Preset(3, "AWACS", "AWACS", 383.5)]
        self.assertEqual([(p.channel, p.name) for p in comms.second_radio(pre)],
                         [(1, "PACKAGE"), (2, "PACKAGE"), (3, "AWACS")])
        self.assertEqual(comms.second_radio(pre[:1]), pre[:1])    # no package: as it is

    def test_ai_flights_talk_on_their_packages(self):
        w = world()
        a = w.flight("a", "blue_sq", FlightState.PLANNED)
        r = w.flight("r", "red_sq", FlightState.PLANNED)
        aw = w.flight("aw", "blue_sq", FlightState.PLANNED, mission="AWACS")
        aw.waypoints = [Waypoint(Pos(0, -50_000), 9000, action="ORBIT", params={"support": "AWACS"})]
        comms.Comms(w.state, seed="x", towers=lambda: ()).assign(w.state)
        self.assertEqual(comms.ai_radio(w.state, a), w.state.packages["p_a"].freq_mhz)
        self.assertIsNone(comms.ai_radio(w.state, r))             # red: DCS's default
        self.assertIsNone(comms.ai_radio(w.state, aw))            # support: its track's, as before
        from campaign.flight_spawn import build_flight_spawn
        g = build_flight_spawn(a, "FA-18C_hornet", Side.BLUE, radio_mhz=comms.ai_radio(w.state, a)).data["group"]
        self.assertEqual(g["frequency"], w.state.packages["p_a"].freq_mhz)
        tasks = g["route"]["points"][0]["task"]["params"]["tasks"]
        self.assertIn(round(g["frequency"] * 1e6), [t.get("params", {}).get("action", {}).get("params", {})
                                                    .get("frequency") for t in tasks])


class PageTests(unittest.TestCase):
    def test_the_comms_page(self):
        from PIL import Image
        import io
        from campaign import kneeboard
        w = world()
        f = w.flight("a", "blue_sq", FlightState.PLANNED)
        w.flight("b", "blue_sq", FlightState.PLANNED)
        w.state.packages["p_a"].flight_ids.append("b")
        w.state.flights["b"].package_id = "p_a"
        comms.Comms(w.state, seed="x", towers=lambda: ()).assign(w.state)
        kb = kneeboard.Kneeboard(kneeboard.Context(w.state, w.theater, "Syria", magvar=5.0))
        self.assertEqual(Image.open(io.BytesIO(kb.comms(f))).size, (768, 1024))
        self.assertIn("comms", " ".join(kb.pages(f, "FA-18C_hornet")))


if __name__ == "__main__":
    unittest.main()
