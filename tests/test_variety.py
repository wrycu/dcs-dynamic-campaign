"""Each campaign unlike the last (campaign/variety.py): staging areas, bases, deployments, and
which targets go first."""
import unittest

from campaign import variety
from campaign.geography import Geography
from campaign.model import GroundRole, Side
from campaign.scenario_file import ScenarioError, build_state, load_scenario_def, scenario_path
from tests.test_scenario_file import THEATER, TOML, load

SEEDS = [f"seed{i}" for i in range(12)]

STAGING = TOML.replace('at = "town_jordan"\nbrg_nm = [0, 2]', 'name = "1st BCT"\nat = ["town_jordan", "town_border"]') \
    .replace('base = "ab_blue"', 'base = ["ab_blue", "ab_blue2"]')


def theater():
    from tests.test_scenario_file import obj
    from campaign.model import ObjectiveType, Theater
    objs = dict(THEATER.objectives)
    objs["ab_blue2"] = obj("ab_blue2", -45, 5, ObjectiveType.AIRBASE, "Jordan")
    return Theater(THEATER.map, objs, THEATER.links)


def build(text, seed=""):
    return build_state(load(text), theater(), Geography(), seed=seed)


class PickTests(unittest.TestCase):
    def test_no_seed_the_first(self):
        self.assertEqual(variety.pick("", "k", ["a", "b", "c"]), "a")
        self.assertEqual(variety.pick("", "k", ["a", "b", "c"], avoid={"a"}), "b")
        self.assertEqual(variety.sample("", "k", ["a", "b", "c"], 2), ["a", "b"])
        self.assertEqual(variety.lean("", "k", 1.0), 0.0)

    def test_a_seed_its_own_and_the_same_each_time(self):
        picks = {variety.pick(s, "k", ["a", "b", "c"]) for s in SEEDS}
        self.assertEqual(picks, {"a", "b", "c"})
        self.assertEqual(variety.pick("x", "k", ["a", "b", "c"]), variety.pick("x", "k", ["a", "b", "c"]))
        for s in SEEDS:
            self.assertNotEqual(variety.pick(s, "k", ["a", "b"], avoid={"a"}), "a")
            self.assertLessEqual(abs(variety.lean(s, "k", 0.2)), 0.2)


class ScenarioTests(unittest.TestCase):
    def test_unseeded_takes_the_first(self):
        st = build(STAGING).state
        self.assertEqual(st.squadrons["vipers"].base_id, "ab_blue")
        bct = [u for u in st.ground_units.values() if u.name.startswith("1st BCT")]
        self.assertEqual({u.location_id for u in bct}, {"town_jordan"})

    def test_seeds_stage_and_base_differently(self):
        where, bases = set(), set()
        for s in SEEDS:
            st = build(STAGING, s).state
            self.assertEqual(st.seed, s)
            bct = [u for u in st.ground_units.values() if u.name.startswith("1st BCT")]
            self.assertEqual(len({u.location_id for u in bct}), 1)   # the formation together
            where.add(bct[0].location_id)
            bases.add(st.squadrons["vipers"].base_id)
        self.assertEqual(where, {"town_jordan", "town_border"})
        self.assertEqual(bases, {"ab_blue", "ab_blue2"})

    def test_formations_spread_over_their_options(self):
        two = STAGING.replace('[rules]', '''[[formations]]
name = "2nd BCT"
side = "blue"
at = ["town_jordan", "town_border"]
templates = ["blue_tank_bn"]
[rules]''')
        for s in SEEDS:
            st = build(two, s).state
            at = {u.name.split(":")[0]: u.location_id for u in st.ground_units.values() if "BCT" in u.name}
            self.assertNotEqual(at["1st BCT"], at["2nd BCT"], s)

    def test_staging_only_on_own_ground(self):
        bad = STAGING.replace('["town_jordan", "town_border"]', '["town_jordan", "town_big"]')
        with self.assertRaisesRegex(ScenarioError, "doesn't hold"):
            build(bad, "x")
        bad = STAGING.replace('["ab_blue", "ab_blue2"]', '["ab_blue", "ab_red"]')
        with self.assertRaisesRegex(ScenarioError, "belongs to red"):
            build(bad, "x")

    def test_deployments(self):
        text = TOML + '''
[[deployments]]
side = "red"
count = 1
to = ["town_big", "ab_red"]
'''
        moved = set()
        for s in SEEDS:
            st = build(text, s).state
            army = [u for u in st.ground_units.values() if u.side is Side.RED
                    and u.role in (GroundRole.ARMOR, GroundRole.MECH)]
            out = [u for u in army if u.location_id != "mil_div"]
            self.assertEqual(len(out), 1)
            moved.add(out[0].location_id)
        self.assertEqual(moved, {"town_big", "ab_red"})
        with self.assertRaisesRegex(ScenarioError, "doesn't hold"):
            build(text.replace('"ab_red"]', '"town_jordan"]'), "x")

    def test_southern_syria(self):
        sd = load_scenario_def(scenario_path("southern_syria"))
        plain = build_state(sd)
        self.assertEqual(plain.state.squadrons["blue_vipers"].base_id, "ab_muwaffaq_salti")
        bases = {build_state(sd, plain.theater, seed=s).state.squadrons["blue_vipers"].base_id for s in SEEDS[:6]}
        self.assertGreater(len(bases), 1)


class LeanTests(unittest.TestCase):
    def test_the_ground_commander_leans(self):
        from campaign.ground_war import LEAN, GroundWar
        sd = load_scenario_def(scenario_path("southern_syria"))
        b = build_state(sd)
        gw = GroundWar(b.state, b.theater, {}, in_play=b.in_play)
        self.assertEqual(gw.lean(Side.BLUE, "town_el_taebah"), 0.0)   # no seed: none
        b.state.seed = "x"
        leans = {gw.lean(Side.BLUE, o) for o in ("town_el_taebah", "town_khan_arnabeh", "town_khirbet_ghazaleh")}
        self.assertEqual(len(leans), 3)
        self.assertTrue(all(abs(v) <= LEAN for v in leans))


if __name__ == "__main__":
    unittest.main()
