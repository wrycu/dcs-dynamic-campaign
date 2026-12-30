"""Picking the airframes of players' squadrons (campaign/airframes.py, settings' [squadrons])."""
import tempfile
import unittest
from pathlib import Path

from campaign import airframes, combat
from campaign.basing import TAKEOFF_M
from campaign.catalog import COMBAT_RADIUS_NM, CRUISE_KT, MODULE_TYPES, RECEIVER_KIND
from campaign.payloads import loadouts, stores
from campaign.planner import ROLE, pick_loadout
from campaign.persist import dumps, loads
from campaign.scenario_file import load_scenario_def, scenario_path
from campaign.server import Engine, load_scenario
from campaign.settings import SettingsError, load_settings, squadron_picks
from tests.test_server import FakeDCS, settings

ROOT = Path(__file__).resolve().parent.parent


class Airframes(unittest.TestCase):
    def setUp(self):
        self.qs = load_scenario_def(scenario_path("southern_syria")).squadrons

    def test_names(self):
        for name, kind in (("F-16C", "F-16C_50"), ("f16", "F-16C_50"), ("F/A-18C", "FA-18C_hornet"), ("hornet", "FA-18C_hornet"),
                           ("A-10C", "A-10C_2"), ("F-15E", "F-15ESE"), ("F-15C", "F-15C"), ("JF-17", "JF-17"), ("F-4E-45MC", "F-4E-45MC")):
            self.assertEqual(airframes.find(name).type, kind)
        with self.assertRaisesRegex(ValueError, "no airframe 'F-22'; known: F-16C, F/A-18C"):
            airframes.find("F-22")

    def test_everything_the_war_needs_is_known(self):
        modules = {t for ts in MODULE_TYPES.values() for t in ts} | {"JF-17"}   # its folder has its own name
        for a in airframes.AIRFRAMES:
            for table in (CRUISE_KT, COMBAT_RADIUS_NM, RECEIVER_KIND, TAKEOFF_M, combat.AIR_TYPES, modules):
                self.assertIn(a.type, table)
            t = combat.atype(a.type)
            self.assertLessEqual(set(a.loadouts.values()), set(loadouts(a.type)), a.type)
            self.assertEqual("SEAD" in a.roles, t.sead > 0, a.type)
            if "CAS" in a.roles or "STRIKE" in a.roles:
                self.assertGreater(t.cas_kills, 0, a.type)
            for mission, role in ROLE.items():
                if role in a.roles:
                    self.assertTrue(stores(a.type, pick_loadout(a.type, mission)), (a.type, mission))

    def test_loadouts_carry_the_weapon(self):
        for kind, mission, want in (("JF-17", "SEAD", "LD-10"), ("F-4E-45MC", "SEAD", "AGM-45"), ("F-16C_50", "SEAD", "AGM-88"),
                                    ("JF-17", "BAI", "GBU-12"), ("F-14B", "ESCORT", "AIM-54"), ("F-14B", "RECON", "TARPS")):
            self.assertIn(want, pick_loadout(kind, mission))

    def test_choosing(self):
        out = airframes.choose(self.qs, {1: "JF-17", 3: "F-16C", 4: "F-16C"})
        by = {q["id"]: q for q in out}
        self.assertEqual((by["blue_vipers"]["type"], by["blue_vipers"]["name"]), ("JF-17", "Thunders (JF-17)"))
        self.assertIn("SEAD", by["blue_vipers"]["roles"])
        # Two of a kind have names of their own; bases and strengths stay.
        self.assertEqual([by[i]["name"] for i in ("blue_hogs", "blue_strike_eagles")], ["Vipers (F-16C)", "Vipers 2 (F-16C)"])
        self.assertEqual([(q["id"], q["base"], q["aircraft"]) for q in out], [(q["id"], q["base"], q["aircraft"]) for q in self.qs])
        self.assertEqual([q for q in out if not q.get("player")], [q for q in self.qs if not q.get("player")])
        # The AI's own Eagles keep their name.
        self.assertEqual(airframes.choose(self.qs, {2: "F-15C"})[1]["name"], "Eagles 2 (F-15C)")

    def test_choosing_what_it_has_changes_nothing(self):
        self.assertEqual(airframes.choose(self.qs, {1: "Viper", 2: "F-18", 3: "A-10C", 4: "F-15E"}), self.qs)
        with self.assertRaisesRegex(ValueError, "no squadron_5: this scenario has 4"):
            airframes.choose(self.qs, {5: "F-16C"})

    def test_missing_jobs(self):
        out = airframes.choose(self.qs, {1: "A-10C", 2: "A-10C"})
        self.assertEqual(airframes.missing_jobs(self.qs, out, "blue"), ["suppressing air defences (SEAD)", "reconnaissance"])
        self.assertEqual(airframes.missing_jobs(self.qs, self.qs, "blue"), [])


class Settings(unittest.TestCase):
    def test_picks(self):
        self.assertEqual(squadron_picks({"squadron_1": "JF-17", "squadron_2": "", "squadron_3": " "}), {1: "JF-17"})
        for bad in ({"squadron_1": "F-22"}, {"squadron1": "JF-17"}, {"squadron_0": "JF-17"}, {"squadron_1": 16}):
            with self.assertRaises(SettingsError):
                squadron_picks(bad)

    def test_files(self):
        load_settings(ROOT / "config" / "campaign.example.toml")   # the shipped file has the section
        self.assertEqual(load_settings(None).squadrons, {})
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text('[squadrons]\nsquadron_2 = "Tomcat"\n')
            self.assertEqual(load_settings(p).squadrons, {2: "Tomcat"})


class Campaign(unittest.IsolatedAsyncioTestCase):
    def engine(self, picks, snap=None, scenario="southern_syria"):
        s = settings()
        s.squadrons = picks
        return Engine(s, load_scenario(scenario), snap, mission_call=FakeDCS().call)

    async def test_a_new_campaign_has_them_and_a_save_keeps_them(self):
        e = self.engine({1: "JF-17", 4: "F-14B"})
        types = {k: q.aircraft_type for k, q in e.state.squadrons.items()}
        self.assertEqual((types["blue_vipers"], types["blue_hornets"], types["blue_strike_eagles"]), ("JF-17", "FA-18C_hornet", "F-14B"))
        self.assertEqual(e.state.squadrons["blue_vipers"].strength, 16)
        self.assertTrue(e.state.squadrons["blue_vipers"].player_flyable)
        flown: set[str] = set()
        while not flown & {"JF-17", "F-14B"} and e.state.clock < 6 * 3600:   # its first flights come when the war needs them
            t0, e.state.clock = e.state.clock, e.state.clock + 60.0
            for s in e.systems:
                s.advance(t0, e.state.clock)
            flown |= {e.state.squadrons[f.squadron_id].aircraft_type for f in e.state.flights.values()}
        self.assertTrue(flown & {"JF-17", "F-14B"})   # which goes first is each war's own
        snap = dumps(e.snapshot())
        with self.assertLogs("campaign", "WARNING") as logs:      # other settings since: said, and nothing changes
            again = self.engine({1: "F-16C"}, loads(snap))
        self.assertIn("this one keeps squadron 1, Thunders (JF-17)", "\n".join(logs.output))
        self.assertEqual({k: q.aircraft_type for k, q in again.state.squadrons.items()}, types)
        plain = self.engine({}, loads(snap))                       # nor with none
        self.assertEqual({k: q.aircraft_type for k, q in plain.state.squadrons.items()}, types)

    async def test_a_scenario_without_squadrons_says_so(self):
        with self.assertLogs("campaign", "WARNING") as logs:
            self.engine({1: "JF-17"}, scenario="khalkhalah")
        self.assertIn("no squadrons to choose", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
