import math
import random
import unittest

from campaign import ground_crew as gc
from campaign.model import Pos
from campaign.ride import Footprint


def box(cx, cy, length, width):
    """A north-facing rectangle centred on (cx, cy)."""
    hl, hw = length / 2, width / 2
    return Footprint(Pos(cx, cy), [Pos(cx - hl, cy - hw), Pos(cx + hl, cy - hw), Pos(cx + hl, cy + hw),
                                   Pos(cx - hl, cy + hw)], type="HANGARCOVERED3")


def rel(p, jet=Pos(0, 0)):
    """(forward, right) of a placed item from a jet at the origin facing north."""
    return p.pos.x - jet.x, p.pos.y - jet.y


class GroundCrewTests(unittest.TestCase):
    def test_every_type_is_known(self):
        for s in gc.SETS.values():
            for it in s.items:
                for t in it.types + ((it.night,) if it.night else ()):
                    self.assertIn(t, gc.TYPES, f"{s.name}: {t}")

    def test_every_item_clears_its_own_jet(self):
        for s in gc.SETS.values():
            for it in s.items:
                one = gc.CrewSet("t", (gc.Item(it.types, it.fwd, it.right, it.turn),))
                for seed in range(100):
                    placed = gc.layout(one, Pos(0, 0), 0.0, random.Random(seed),
                                       taken=[gc.jet_footprint("j", Pos(0, 0), 0.0)])
                    self.assertEqual(len(placed), 1, f"{s.name}: {it.types[0]} seed {seed}")

    def test_a_shelter_set_reads_as_what_its_doing(self):
        # In a hardened shelter (Prince Hassan's, 30 x 38 m): fuelling has its truck out at the
        # mouth, the rest inside; arming has the bomb lift and its pallets.
        from campaign.ride import Footprint
        sh = Footprint(Pos(0, 0), [Pos(-15.1, -19.15), Pos(15.1, -19.15), Pos(15.1, 19.15), Pos(-15.1, 19.15)],
                       type="HANGARCOVERED3")
        jet = gc.jet_footprint("j", Pos(0, 0), 0.0)
        fuel = gc.layout(gc.pick(random.Random(1), "fuelling", shelter=True), Pos(0, 0), 0.0, random.Random(1),
                         taken=[jet], buildings=[sh], shelter=sh)
        trucks = [p for p in fuel if p.type in ("M978 HEMTT Tanker", "r11_volvo")]
        self.assertTrue(trucks)
        self.assertTrue(all(sh.distance(c) > 0 for t in trucks for c, _ in t.circles))      # outside
        self.assertTrue(all(sh.distance(p.pos) == 0 for p in fuel if p not in trucks))      # the rest in
        arm = gc.layout(gc.pick(random.Random(2), "arming", shelter=True), Pos(0, 0), 0.0, random.Random(2),
                        taken=[gc.jet_footprint("j", Pos(0, 0), 0.0)], buildings=[sh], shelter=sh)
        self.assertTrue({"MJ-1_01", "MJ-1_02"} & {p.type for p in arm})
        self.assertIn("m117_cargo", {p.type for p in arm})

    def test_off_the_taxiways(self):
        # A taxiway 12 m ahead of the jet, across it: nothing within TAXIWAY_CLEAR_M of it.
        way = [(Pos(12.0, -50.0), Pos(12.0, 50.0))]
        for name in ("fuelling", "arming", "repair heavy", "parked"):
            for k in range(30):
                items = gc.layout(gc.SETS[name], Pos(0, 0), 0.0, random.Random(k),
                                  taken=[gc.jet_footprint("j", Pos(0, 0), 0.0)], taxiways=way)
                for it in items:
                    for c, r in it.circles:
                        self.assertGreaterEqual(abs(c.x - 12.0), r + gc.TAXIWAY_CLEAR_M - 1e-6, (name, it.type))

    def test_no_soldiers_inside_a_building(self):
        # DCS puts a static soldier on the roof of the building it's in (Run 63): none inside.
        from campaign.ride import Footprint
        sh = Footprint(Pos(0, 0), [Pos(-15.1, -19.15), Pos(15.1, -19.15), Pos(15.1, 19.15), Pos(-15.1, 19.15)],
                       type="HANGARCOVERED3")
        for name in ("fuelling", "arming", "checks", "repair heavy"):
            for k in range(20):
                items = gc.layout(gc.pick(random.Random(k), name, shelter=True), Pos(0, 0), 0.0, random.Random(k),
                                  taken=[gc.jet_footprint("j", Pos(0, 0), 0.0)], buildings=[sh], shelter=sh)
                self.assertNotIn("Soldier M4", {p.type for p in items}, name)

    def test_seeded(self):
        a = gc.layout(gc.SETS["arming"], Pos(0, 0), 1.0, random.Random(7))
        b = gc.layout(gc.SETS["arming"], Pos(0, 0), 1.0, random.Random(7))
        self.assertEqual(a, b)

    def test_mirrored_puts_the_power_cart_on_the_other_side(self):
        one = gc.CrewSet("t", (gc.Item(("AM32a-60_01",), 1.0, -8.5),))
        left = gc.layout(one, Pos(0, 0), 0.0, random.Random(1), mirror=False)[0]
        right = gc.layout(one, Pos(0, 0), 0.0, random.Random(1), mirror=True)[0]
        self.assertLess(rel(left)[1], -7)
        self.assertGreater(rel(right)[1], 7)

    def test_follows_the_jets_heading(self):
        one = gc.CrewSet("t", (gc.Item(("Cone01",), -10.0, 0.0),))
        east = gc.layout(one, Pos(0, 0), math.pi / 2, random.Random(1), mirror=False)[0]
        self.assertLess(east.pos.y, -9)            # behind a jet facing east: to the west
        self.assertAlmostEqual(east.pos.x, 0, delta=1)

    def test_night_light(self):
        crew = gc.CrewSet("t", (gc.Item(("NF-2_LightOff01",), 9.0, 7.5, night="NF-2_LightOn"),))
        self.assertEqual(gc.layout(crew, Pos(0, 0), 0.0, random.Random(1), night=True)[0].type, "NF-2_LightOn")
        self.assertEqual(gc.layout(crew, Pos(0, 0), 0.0, random.Random(1))[0].type, "NF-2_LightOff01")

    def test_neighbours_dont_overlap(self):
        jets = [gc.jet_footprint("j", Pos(0, 0), 0.0), gc.jet_footprint("j", Pos(0, 22), 0.0)]
        for seed in range(30):
            taken = list(jets)
            placed = gc.layout(gc.SETS["fuelling"], Pos(0, 0), 0.0, random.Random(seed), mirror=False, taken=taken)
            placed += gc.layout(gc.SETS["before start"], Pos(0, 22), 0.0, random.Random(seed), taken=taken)
            for i, a in enumerate(placed):
                for b in placed[i + 1:]:
                    self.assertFalse(gc.touches(a, b))

    def test_no_room_between_close_jets_no_truck(self):
        # Wingtips 6 m apart (jets 18 m apart): no fuel truck between them.
        jets = [gc.jet_footprint("j", Pos(0, 0), 0.0), gc.jet_footprint("j", Pos(0, 18), 0.0)]
        truck = gc.layout(gc.CrewSet("t", (gc.Item(("M978 HEMTT Tanker",), 1.0, 12.5),)), Pos(0, 0), 0.0,
                          random.Random(1), mirror=False, taken=list(jets))
        self.assertEqual(truck, [])

    def test_shelters_get_the_small_set(self):
        self.assertEqual(gc.pick(random.Random(1), shelter=True).name, "shelter")
        names = {gc.pick(random.Random(s), "ready").name for s in range(50)}
        self.assertEqual(names, {"before start", "arming", "fuelling"})

    def test_a_long_item_is_a_row_of_circles(self):
        c = gc.outline(Pos(0, 0), 0.0, 10.0, 2.4)
        self.assertEqual(len(c), 5)
        self.assertAlmostEqual(c[0][0].x, -4.0)


class ShelterTests(unittest.TestCase):
    def test_a_jet_inside_a_building_is_in_a_shelter(self):
        sh = box(0, 0, 30, 24)
        self.assertIs(gc.shelter_of(Pos(2, 0), [box(100, 0, 10, 10), sh]), sh)
        self.assertIsNone(gc.shelter_of(Pos(50, 0), [sh]))

    def test_items_stay_off_the_shelters_walls(self):
        # Run 51: a crewman on the roof, crates on the wall. A Syria shelter: 30 m deep, 38 m wide; the
        # jet faces out of it (north), so the side walls are 19 m off, the mouth 15 m ahead.
        sh = box(0, 0, 30, 38)
        crew = gc.CrewSet("t", (gc.Item(("Soldier M4",), 0.0, 12.0), gc.Item(("Toolbox01",), 0.0, 8.0),
                                gc.Item(("Cone01",), 13.0, 0.0), gc.Item(("Cone01",), 16.0, 0.0)))
        placed = gc.layout(crew, Pos(0, 0), 0.0, random.Random(1), mirror=False, buildings=[sh], shelter=sh)
        self.assertEqual([p.type for p in placed], ["Toolbox01", "Cone01"])
        self.assertLess(placed[1].pos.x, 14)

    def test_the_shelter_set_fits_a_shelter(self):
        sh = box(0, 0, 30, 38)
        for seed in range(50):
            placed = gc.layout(gc.SETS["shelter"], Pos(0, 0), 0.0, random.Random(seed), buildings=[sh], shelter=sh,
                               taken=[gc.jet_footprint("j", Pos(0, 0), 0.0)])
            self.assertTrue(placed)
            for p in placed:
                self.assertTrue(gc.fits_among(p, [sh], sh, 0.0))
            types = {p.type for p in placed}
            self.assertTrue(types & {"AM32a-60_01", "AM32a-60_02"}, f"seed {seed}: no power cart")

    def test_items_keep_off_buildings(self):
        hut = box(1.0, -9.0, 4, 4)   # where the power cart would go
        crew = gc.CrewSet("t", (gc.Item(("AM32a-60_01",), 1.0, -8.5), gc.Item(("Cone01",), -1.5, 8.0)))
        placed = gc.layout(crew, Pos(0, 0), 0.0, random.Random(1), mirror=False, buildings=[hut])
        self.assertEqual([p.type for p in placed], ["Cone01"])


class ArrivalTests(unittest.TestCase):
    def test_fuel_and_weapons_wait_clear_of_an_a10s_wings(self):
        import random
        span = 17.5
        for seed in range(40):
            items = gc.layout(gc.SETS["arrival"], Pos(0.0, 0.0), 0.0, random.Random(seed), out_m=(span - gc.HORNET_SPAN) / 2)
            kinds = {i.type for i in items}
            self.assertTrue(kinds & {"M978 HEMTT Tanker", "r11_volvo"})
            self.assertTrue(kinds & set(gc.LIFTS))
            for i in items:
                for c, r in i.circles:
                    if c.x > -15:       # but the one waving it in, beyond the stand
                        self.assertGreater(abs(c.y) - r, span / 2 + 1.5, i.type)


if __name__ == "__main__":
    unittest.main()
