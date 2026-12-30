"""Where the rides' Humvee drives (campaign/drive.py)."""
import math
import unittest

from campaign import drive, ride
from campaign.model import Pos
from campaign.ride import Footprint, Leg, off_way


def box(x, y, half_x, half_y, kind="HANGAR_X"):
    return Footprint(Pos(x, y), [Pos(x + a * half_x, y + b * half_y) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))], type=kind)


def ground(*strips, road=()):
    """Tarmac in boxes (x0, x1, y0, y1)."""
    g = drive.Ground(None, road)
    for x0, x1, y0, y1 in strips:
        g.add_rows(x0, y0, ["5" * (int((y1 - y0) / 5) + 1)] * (int((x1 - x0) / 5) + 1))
    return g


APRON = (0, 400, 0, 200)
JET = drive.Jet(Pos(50, 100), 0.0)      # nose north, up the apron


class DriveTests(unittest.TestCase):
    def clean(self, space, legs):
        for leg in legs:
            self.assertEqual(drive.faults(space, leg.points), [])

    def test_round_a_hangar_to_the_nose(self):
        g = ground(APRON)
        g.add_buildings([box(220, 100, 30, 60)])
        space = drive.Space(g, [drive.jet_outline(JET.pos, JET.heading)])
        p = drive.plan(space, [JET], here=Pos(390, 100))
        self.assertEqual(p.start, Pos(390, 100))
        self.assertAlmostEqual(math.dist((p.legs[0].to.x, p.legs[0].to.y), (65, 100)), 0, delta=1)
        self.assertGreater(p.legs[0].length, 340)      # not through it
        self.clean(space, p.legs)
        self.assertIsNone(p.legs[-1].jet)              # and off

    def test_never_across_the_grass(self):
        with self.assertRaises(drive.NoWay):
            drive.plan(drive.Space(ground(APRON, (500, 600, 0, 200))), [JET], here=Pos(550, 100))
        joined = drive.Space(ground(APRON, (500, 600, 0, 200), road=[[Pos(380, 20), Pos(520, 20)]]))
        p = drive.plan(joined, [JET], here=Pos(550, 100))
        self.assertLess(off_way(Pos(450, 20), p.legs[0].points), 3)       # by the road
        self.clean(joined, p.legs)

    def test_the_start_has_a_way(self):
        # The briefing building stands by tarmac that's cut off; an office farther down the list isn't.
        space = drive.Space(ground(APRON, (0, 100, 300, 400)))
        starts = drive.starts_from([{"type": "AIRFIELDS_BUILDING_13", "pos": {"x": 50, "y": 350}},
                                    {"type": "AIRFIELDS_BUILDING_7", "pos": {"x": 390, "y": 215}},
                                    {"type": "HANGARCOVERED3", "pos": {"x": 200, "y": 100}}], [JET.pos])
        self.assertEqual([s.what for s in starts], ["AIRFIELDS_BUILDING_13", "AIRFIELDS_BUILDING_7"])
        self.assertEqual(drive.plan(space, [JET], starts).beside, "AIRFIELDS_BUILDING_7")
        self.assertEqual(drive.plan(space, [JET], []).beside, "the tarmac")
        mark = drive.starts_from([], [JET.pos], [Pos(200, 50)])
        self.assertEqual(drive.plan(space, [JET], starts + mark).start, Pos(200, 50))    # the user's own comes first

    def test_the_start_is_in_sight_of_its_building(self):
        office = box(200, 215, 12, 12, "AIRFIELDS_BUILDING_2")
        fence = box(200, 195, 60, 0.2, "fence")                     # along the front of it
        for things, shut in (([office], False), ([office, fence], True)):
            g = ground(APRON)
            g.add_buildings(things)
            p = drive.plan(drive.Space(g), [JET], drive.starts_from([{"type": office.type, "pos": {"x": 200, "y": 215}}], [JET.pos]))
            self.assertEqual(p.beside, "AIRFIELDS_BUILDING_2")
            off = office.distance(p.start)
            self.assertLess(off, 45 if shut else 8)
            self.assertFalse(shut and 140 < p.start.x < 260 and p.start.y < 195, "behind the fence")

    def test_no_start_at_a_shed(self):
        g = ground(APRON)
        g.add_buildings([box(380, 205, 11, 3.5, "AIRFIELDS_BUILDING_24")])
        p = drive.plan(drive.Space(g), [JET], drive.starts_from([{"type": "AIRFIELDS_BUILDING_24", "pos": {"x": 380, "y": 205}}], [JET.pos]))
        self.assertEqual(p.beside, "the tarmac")

    def test_both_jets_and_the_stop_moves_for_a_cart(self):
        two = [JET, drive.Jet(Pos(50, 60), 0.0)]
        cart = box(66, 100, 1.5, 1.5, "cart")
        space = drive.Space(ground(APRON), [cart, *(drive.jet_outline(j.pos, j.heading) for j in two)])
        p = drive.plan(space, two, here=Pos(380, 190))
        self.assertEqual((sorted(leg.jet for leg in p.legs[:2]), p.legs[2].jet), ([0, 1], None))
        by = next(leg.to for leg in p.legs if leg.jet == 0)
        self.assertGreater(cart.distance(by), 2)
        self.assertLess(math.dist((by.x, by.y), (50, 100)), 35)
        self.clean(space, p.legs)

    def test_shut_in(self):
        wall = [box(90, 100, 2, 110, "wall")]
        with self.assertRaises(drive.NoWay):
            drive.plan(drive.Space(ground(APRON), wall), [JET], here=Pos(380, 100))

    def test_faults_finds_what_the_old_planner_did(self):
        g = ground(APRON)
        g.add_buildings([box(220, 100, 30, 30)])
        space = drive.Space(g, [drive.jet_outline(Pos(320, 100), 0.0)])
        bad = drive.faults(space, [Pos(390, 100), Pos(100, 100), Pos(100, 260)])
        self.assertTrue(any("HANGAR_X" in x for x in bad) and any("jet" in x for x in bad) and any("off the tarmac" in x for x in bad), bad)
        self.assertEqual([f.type for f in drive.hits(space, [Pos(390, 100), Pos(100, 100)], [*space.placed, box(200, 10, 2, 2, "far")])], ["jet"])

    def test_a_corner_of_the_grid_is_no_fault(self):
        space = drive.Space(ground(APRON))
        self.assertEqual(drive.faults(space, [Pos(100, 100), Pos(100, 202.5)]), [])
        self.assertEqual(drive.faults(space, [Pos(100, 100), Pos(100, 220)]), ["19 m off the tarmac and roads"])

    def test_which_stands_a_proper_building_reaches(self):
        g = ground(APRON, (0, 200, 400, 600))                       # two aprons, grass between
        g.add_buildings([box(200, 215, 12, 12, "AIRFIELDS_BUILDING_2"), box(100, 615, 12, 12, "HANGAR_X")])
        jets = [JET, drive.Jet(Pos(50, 500), 0.0)]
        starts = drive.starts_from([{"type": "AIRFIELDS_BUILDING_2", "pos": {"x": 200, "y": 215}},
                                    {"type": "HANGAR_X", "pos": {"x": 100, "y": 615}}], [JET.pos])
        self.assertEqual(drive.reached(drive.Space(g), jets, starts), {0})
        self.assertEqual(drive.reached(drive.Space(g), jets, drive.starts_from([], [JET.pos], [Pos(150, 550)])), {1})      # the user's mark
        self.assertEqual(drive.reached(drive.Space(g), jets, []), set())

    def test_buildings_pilots_come_out_of(self):
        self.assertTrue(ride.proper_start("AIRFIELDS_BUILDING_2") and ride.proper_start("the mapped start"))
        self.assertTrue(ride.proper_start("AIRFIELDS_BUILDING_20"))          # one the user picked out
        self.assertFalse(any(map(ride.proper_start, ("AIRFIELDS_BUILDING_24", "OPEN_HANGAR_BIG", "the tarmac", ""))))
        self.assertEqual([ride.building_tier(t) for t in ("AIRFIELDS_BUILDING_7", "KDP_tower", "AIRBASE_WAREHOUSE_01", "ukrytie_1", "SYRIA_CITY_HOUSE_05")],
                         [0, 1, 2, None, None])

    def test_out_of_a_shelters_mouth(self):
        shelter = box(50, 100, 25, 12, "SHELTER")
        self.assertGreater(ride.out_of_shelter(JET.pos, 0.0, [shelter]), 25)
        self.assertEqual(ride.out_of_shelter(JET.pos, 0.0, []), ride.STOP_M)

    def test_not_along_the_runway(self):
        from campaign.taxinet import Edge, TaxiNet
        net = TaxiNet([Edge(1, 0, 1, 2, [Pos(200, -200), Pos(200, 400)], runway=True)])
        g = drive.Ground(net)
        g.add_rows(0, 0, ["5" * 41] * 81)
        with self.assertRaises(drive.NoWay):
            drive.plan(drive.Space(g), [JET], here=Pos(390, 100))

    def test_dcs_gets_a_point_often(self):
        pts = [Pos(p["x"], p["y"]) for p in drive.waypoints([Pos(0, 0), Pos(140, 0), Pos(140, 10)], 10.0)]
        self.assertEqual((pts[0], pts[-1]), (Pos(0, 0), Pos(140, 10)))
        self.assertIn(Pos(140, 0), pts)
        self.assertLessEqual(max(math.dist((a.x, a.y), (b.x, b.y)) for a, b in zip(pts, pts[1:])), drive.PIN_M)
        self.assertEqual(len(drive.waypoints([Pos(0, 0)], 10.0)), 1)

    def test_slow_round_the_corners(self):
        def told(*pts, speed=14.0):
            return [(w["x"], w["y"], w["speed"]) for w in drive.waypoints([Pos(*p) for p in pts], speed)]
        self.assertEqual({v for *_, v in told((0, 0), (200, 0), (400, 10))}, {14.0})      # hardly a bend
        way = told((0, 0), (100, 0), (100, 100))                                    # Ramat David's junction, 2026-12-29
        at = {(x, y): v for x, y, v in way}
        self.assertLess(at[(100, 0)], 6)
        self.assertEqual(at[(0, 0)], 14.0)
        self.assertTrue(all(v < 9 for x, y, v in way if math.dist((x, y), (100, 0)) < 20))
        two = told((0, 0), (100, 0), (106, 6), (106, 100))                          # in two bends: one corner
        self.assertLess(max(v for x, y, v in two if (x, y) in ((100, 0), (106, 6))), 6)
        self.assertGreater(min(v for *_, v in told((0, 0), (100, 0), (200, 100))), 6)     # half of it isn't as slow

    def test_back_to_its_line(self):
        line = [Pos(0, 0), Pos(100, 0), Pos(100, 100)]
        self.assertEqual(drive.rejoin(Pos(50, 8), line), [Pos(50, 8), Pos(60, 0), Pos(100, 0), Pos(100, 100)])
        self.assertEqual(drive.rejoin(Pos(97, -9), line), [Pos(97, -9), Pos(100, 7), Pos(100, 100)])
        self.assertEqual(drive.rejoin(Pos(104, 98), line), [Pos(104, 98), Pos(100, 100)])

    def test_an_s_bend_is_eased(self):
        """2026-12-30: DCS's driver went straight on at the second bend of one, into a wall."""
        g = ground((0, 200, 0, 20), (185, 200, 0, 60), (185, 400, 45, 60))
        pts = [Pos(100, 10), Pos(188, 10), Pos(192, 18), Pos(192, 52), Pos(300, 52)]
        s_bend = [Pos(0, 10), Pos(100, 10), Pos(107, 17), Pos(114, 10), Pos(190, 10)]
        space = drive.Space(g)
        self.assertTrue([1 for _, t, n in drive._bends(s_bend) if n > 1 and t > math.radians(60)])
        got = space.ease(s_bend)
        self.assertEqual((got[0], got[-1]), (s_bend[0], s_bend[-1]))
        self.assertFalse([1 for _, t, n in drive._bends(got) if n > 1 and t > math.radians(60)])
        self.assertEqual(space.ease(pts)[-1], pts[-1])
        lamp = drive.Space(g, [box(107, 9, 1.0, 1.0, "lamp")])          # something in the bend: not through it
        self.assertGreater(off_way(Pos(107, 9), lamp.ease(s_bend)), 3.0)

    def test_strayed_beside_a_wall(self):
        """Straight back to its line was through the wall: round its end, or not at all."""
        line = [Pos(20, 100), Pos(300, 100)]
        wall = box(120, 106, 30, 0.5, "WALL")
        space = drive.Space(ground(APRON), [wall])
        here = Pos(110, 115)
        self.assertFalse(drive.unhurt(space, here, drive.rejoin(here, line)))
        got = drive.back_to(space, here, 0.0, line)
        self.assertEqual((got[0], got[-1]), (here, line[-1]))
        self.assertTrue(drive.unhurt(space, here, got))
        shut = drive.Space(ground(APRON), [box(110, 115 + s * 5, 8, 0.5, "WALL") for s in (1, -1)] + [box(110 + s * 5, 115, 0.5, 8, "WALL") for s in (1, -1)])
        self.assertIsNone(drive.back_to(shut, here, 0.0, line))

    def test_slow_at_the_end(self):
        w = drive.waypoints([Pos(0, 0), Pos(100, 0)], 13.9, 4.0)
        self.assertEqual((w[0]["speed"], w[-1]["speed"]), (13.9, 4.0))

    def test_turning_round_clear_of_the_jet(self):
        """2026-12-29: from the stop by the nose the way on was behind it, and it turned through the jet."""
        space = drive.Space(ground(APRON), [drive.jet_outline(JET.pos, JET.heading)])
        stop = Pos(JET.pos.x + 15, JET.pos.y)
        on = [stop, Pos(stop.x + 5, stop.y - 40), Pos(stop.x + 5, stop.y - 80)]
        self.assertEqual(drive.turn_round(space, stop, -math.pi / 2, on), on)      # ahead of it already
        got = drive.turn_round(space, stop, math.pi / 2, on)
        self.assertEqual((got[0], got[-1]), (stop, on[-1]))
        self.assertEqual(drive.faults(space, got), [])
        self.assertGreater(min(math.hypot(p.x - JET.pos.x, p.y - JET.pos.y) for p in got), 12)
        first = math.atan2(got[1].y - stop.y, got[1].x - stop.x)
        self.assertLess(abs(first - math.pi / 2), math.radians(15))                # sets off the way it faces
        walls = [drive.Footprint(Pos(stop.x, stop.y + 7), radius=4.0, type="wall")]
        self.assertIsNone(drive.turn_round(drive.Space(ground(APRON), [drive.jet_outline(JET.pos, JET.heading), *walls]),
                                           stop, math.pi / 2, on))

    def test_waiting_for_a_jet(self):
        space = drive.Space(ground(APRON))
        way_in = [Pos(300, 100), Pos(50, 100)]
        p = drive.wait_spot(space, JET.pos, 0.0, 15.0, way_in, [], Pos(380, 190))
        self.assertGreaterEqual(off_way(p, way_in), 20)
        self.assertGreater(p.y, 100)                   # the side it comes from
        leg = drive.way(space, Pos(380, 190), p)
        self.assertIsInstance(leg, Leg)
        self.clean(space, [leg])


if __name__ == "__main__":
    unittest.main()
