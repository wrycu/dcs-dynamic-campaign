import math
import struct
import unittest

from campaign import ride, taxinet
from campaign.model import Pos

TAXI, RUNWAY = 1, taxinet.RUNWAY


def record(eid: int, etype: int, a: int, b: int, pts: list[tuple[float, float]]) -> bytes:
    """One edge as DCS writes it (see campaign/taxinet.py), with some trailing data."""
    head = struct.pack("<9i", 0, eid, etype, a, 0, b, 1, 0, len(pts))
    body = b"".join(struct.pack("<ddd", x, 0.0, z) for x, z in pts)
    return head + body + struct.pack("<5i", 5, 7, 0, 3, 1) + b"\x00" * 13


TYPES = (b"taxiway_15m", b"taxiway_24m", b"taxiway_34m", b"runway_45m")


def rn5(edges: list[tuple[int, int, int, int, list[tuple[float, float]]]], types: tuple[bytes, ...] = TYPES) -> bytes:
    """A file as DCS writes it: at byte 32 the length of "t5::rn5file" and it, 4 bytes, the segment
    type names (a count, then each with its length), then the edges."""
    names = struct.pack("<i", len(types)) + b"".join(struct.pack("<i", len(n)) + n for n in types)
    return struct.pack("<4i", 2, 48, 0, 0) + b"\x00" * 16 + struct.pack("<i", 11) + b"t5::rn5file" + b"\x00" * 4 + \
        names + struct.pack("<i", len(edges)) + b"".join(record(*e) for e in edges)


#   A square of taxiways with a runway as the short cut across it. Nodes: 0 (0,0), 1 (0,1000),
#   2 (1000,1000), 3 (1000,0). Edges stop 10 m short of their junctions, as DCS's do.
X0 = -200_000.0
Y0 = 50_000.0


def p(x: float, y: float) -> tuple[float, float]:
    return (X0 + x, Y0 + y)


SQUARE = [
    (0, TAXI, 0, 1, [p(0, 10), p(0, 500), p(0, 990)]),
    (1, TAXI, 1, 2, [p(10, 1000), p(500, 1000), p(990, 1000)]),
    (2, TAXI, 2, 3, [p(1000, 990), p(1000, 500), p(1000, 10)]),
    (3, TAXI, 3, 0, [p(990, 0), p(500, 0), p(10, 0)]),
    (4, RUNWAY, 0, 2, [p(7, 7), p(500, 500), p(993, 993)]),
]


def P(x: float, y: float) -> Pos:
    return Pos(X0 + x, Y0 + y)


def apron_rows(x0: float, y0: float, nx: int, ny: int) -> list[str]:
    """A surface_grid answer (cells of ride.PAVED_CELL_M from X0 + x0, Y0 + y0) for the SQUARE with
    DCS's paving on its bottom taxiway (y 0) and an open apron west of it, x 100 to 300, y -200 to 0:
    "5" (runway surface) there, "1" (land) elsewhere."""
    c = ride.PAVED_CELL_M
    rows = []
    for i in range(nx):
        x = x0 + i * c
        rows.append("".join("5" if (abs(y) <= 10 and 0 <= x <= 1000) or (100 <= x <= 300 and -200 <= y <= 0)
                            else "1" for y in (y0 + j * c for j in range(ny))))
    return rows


APRON_GRID = (0.0, -400.0, 201, 101)


def dense(route: list[Pos], step: float) -> list[Pos]:
    """The route's points every ``step`` metres or so."""
    out = []
    for a, b in zip(route, route[1:]):
        n = max(1, int(math.dist((a.x, a.y), (b.x, b.y)) // step))
        out += [Pos(a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n) for k in range(n)]
    return out + route[-1:]   # x0, y0, rows, cells: x 0..1000, y -400..100


class TaxiNetTest(unittest.TestCase):
    def setUp(self) -> None:
        self.net = taxinet.parse(rn5(SQUARE))

    def test_runways_by_the_files_type_names(self) -> None:
        self.assertEqual(taxinet.type_names(rn5(SQUARE)), [t.decode() for t in TYPES])
        self.assertEqual([e.runway for e in self.net.edges], [False] * 4 + [True])
        # Prince Hassan's list: the runway is type 2, and type 3 a taxiway
        ph = (b"taxiway_15m", b"taxiway_41m", b"runway_60m", b"taxiway_12_5m")
        net = taxinet.parse(rn5([(0, 3, 0, 1, [p(0, 10), p(0, 990)]), (1, 2, 1, 2, [p(10, 1000), p(990, 1000)])], ph))
        self.assertEqual([e.runway for e in net.edges], [False, True])
        # the Caucasus's and the Persian Gulf's: "vpp" (ВПП)
        for names in ((b"markingforbigair", b"marking_type2", b"vpp"), (b"taxiway_30m", b"taxiway_44m", b"vpp_60")):
            net = taxinet.parse(rn5([(0, 0, 0, 1, [p(0, 10), p(0, 990)]), (1, 2, 1, 2, [p(10, 1000), p(990, 1000)])], names))
            self.assertEqual([e.runway for e in net.edges], [False, True], names)

    def test_parse(self) -> None:
        self.assertEqual([e.id for e in self.net.edges], [0, 1, 2, 3, 4])
        self.assertEqual(self.net.edges[4].type, RUNWAY)
        self.assertAlmostEqual(self.net.edges[0].points[1].x, X0)
        self.assertAlmostEqual(self.net.edges[0].points[1].y, Y0 + 500)
        for n, (x, y) in {0: (0, 0), 1: (0, 1000), 2: (1000, 1000), 3: (1000, 0)}.items():
            self.assertLess(math.dist((self.net.nodes[n].x, self.net.nodes[n].y), (X0 + x, Y0 + y)), 15, n)

    def test_route_keeps_off_the_runway(self) -> None:
        # From near node 0 to near node 2: round the square (2,000 m), not along the runway (1,414 m).
        r = self.net.route(P(-20, 20), P(1020, 980))
        self.assertEqual((r[0].x, r[0].y), (X0 - 20, Y0 + 20))
        self.assertEqual((r[-1].x, r[-1].y), (X0 + 1020, Y0 + 980))
        self.assertGreater(taxinet.route_length(r), 1900)
        for q in r[1:-1]:   # every point on the taxiways, none in the middle of the square
            self.assertTrue(min(abs(q.x - X0), abs(q.x - X0 - 1000), abs(q.y - Y0), abs(q.y - Y0 - 1000)) < 15, q)

    def test_route_along_one_edge(self) -> None:
        r = self.net.route(P(-5, 100), P(-5, 800))
        self.assertLess(taxinet.route_length(r), 720)
        self.assertTrue(all(abs(q.x - X0) < 6 for q in r))

    def test_route_is_continuous(self) -> None:
        r = self.net.route(P(300, -30), P(1030, 700))
        steps = [math.dist((a.x, a.y), (b.x, b.y)) for a, b in zip(r, r[1:])]
        self.assertLess(max(steps), 1000)   # no jump across the square
        self.assertLess(taxinet.route_length(r), 1500)

    def test_find_by_position_when_the_name_differs(self) -> None:
        # After Run 41: "King Hussein Air College" is King_Hussein.rn5; most names match no file.
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            folder = d / "Mods" / "terrains" / "Syria" / "AirfieldsTaxiways"
            folder.mkdir(parents=True)
            (folder / "King_Hussein.rn5").write_bytes(rn5(SQUARE))
            far = [(e[0], e[1], e[2], e[3], [(x + 50_000, y) for x, y in e[4]]) for e in SQUARE]
            (folder / "Elsewhere.rn5").write_bytes(rn5(far))
            (folder / "Strip.rn5").write_bytes(b"\x00" * 64)   # no taxiways
            cache = d / "cache"
            net, file = taxinet.find(d, "Syria", "King Hussein Air College", P(500, 500), cache)
            self.assertEqual(file, "King_Hussein")
            self.assertEqual(len(net.edges), len(SQUARE))
            self.assertEqual(taxinet.find(d, "Syria", "Elsewhere", P(500, 500), cache)[1], "King_Hussein")  # its name, not there
            self.assertEqual(taxinet.find(d, "Syria", "Elsewhere", None, cache)[1], "Elsewhere")
            self.assertIsNone(taxinet.find(d, "Syria", "Strip", P(20_000, 0), cache))
            self.assertTrue((cache / "syria.json").is_file())

    def test_garbage_is_not_a_network(self) -> None:
        with self.assertRaises(ValueError):
            taxinet.parse(b"\x00" * 500)


class RideTest(unittest.TestCase):
    def setUp(self) -> None:
        self.net = taxinet.parse(rn5(SQUARE))

    def test_stop_beside_a_jet(self) -> None:
        jet = P(500, -40)   # parked 40 m off the bottom taxiway
        stop = ride.stop_beside(self.net, jet)
        self.assertAlmostEqual(stop.x, X0 + 500, places=3)
        self.assertAlmostEqual(stop.y, Y0 - 40 + ride.STOP_M, places=3)
        self.assertAlmostEqual(ride.parked_heading(self.net, jet), math.pi / 2, places=3)   # nose east, to the taxiway

    def test_jet_on_its_stand_spoke(self) -> None:
        # A stand as DCS has them: the end of a spoke (edge 5) off junction 0, heading south-west.
        net = taxinet.parse(rn5(SQUARE + [(5, 0, 9, 0, [p(-60, -60), p(-30, -30), p(-7, -7)])]))
        jet = P(-60, -60)
        stop = ride.stop_beside(net, jet)
        k = ride.STOP_M / math.sqrt(2)
        self.assertAlmostEqual(stop.x, X0 - 60 + k, places=3)    # out along the spoke, not on the jet
        self.assertAlmostEqual(stop.y, Y0 - 60 + k, places=3)
        self.assertAlmostEqual(ride.parked_heading(net, jet), math.pi / 4, places=3)   # nose up the spoke
        legs = ride.plan(net, P(-30, 500), [jet])
        self.assertEqual((legs[0].to.x, legs[0].to.y), (stop.x, stop.y))
        self.assertLess(taxinet.route_length(legs[0].points), 700)   # down the left side

    def test_plan_visits_the_nearest_jet_first_then_drives_off(self) -> None:
        start = P(-30, 500)
        jets = [P(1040, 500), P(500, -40)]
        legs = ride.plan(self.net, start, jets)
        self.assertEqual([leg.jet for leg in legs], [1, 0, None])
        self.assertGreater(math.dist((legs[-1].to.x, legs[-1].to.y), (legs[1].to.x, legs[1].to.y)), 100)   # drives away
        self.assertEqual(legs[1].points[0], legs[0].to)   # each leg starts where the last ended
        pts = ride.waypoints(legs[0].points, 5.5)
        self.assertEqual(pts[0]["action"], "Off Road")
        self.assertEqual(pts[-1]["x"], round(legs[0].to.x, 1))

    def test_without_a_network_it_drives_straight(self) -> None:
        legs = ride.plan(None, P(0, 0), [P(100, 0)])
        self.assertTrue(all(abs(q.y - Y0) < 1e-6 for q in legs[0].points))   # one straight line
        self.assertAlmostEqual(legs[0].to.x, X0 + 100 - ride.STOP_M)
        self.assertAlmostEqual(legs[-1].to.x, X0 + 100 - ride.STOP_M + ride.AWAY_M)   # and straight on

    def test_down_the_row_and_away(self) -> None:
        # Run 30's sketch: two jets side by side, facing the bottom taxiway (east); the Humvee comes in
        # along the row in front of their noses, stops beside each, and carries on the same way.
        jets = [P(300, -60), P(360, -60)]
        legs = ride.plan(self.net, P(200, -300), jets, [math.pi / 2, math.pi / 2])
        self.assertEqual([leg.jet for leg in legs], [0, 1, None])
        s0, s1 = legs[0].to, legs[1].to
        self.assertAlmostEqual(s0.x, X0 + 300); self.assertAlmostEqual(s0.y, Y0 - 60 + ride.STOP_M)
        self.assertAlmostEqual(s1.x, X0 + 360); self.assertAlmostEqual(s1.y, Y0 - 60 + ride.STOP_M)
        self.assertEqual(legs[0].points[-2], ride._along(s0, (1.0, 0.0), -ride.IN_M))   # joins the row before it
        self.assertLess(abs(legs[0].points[-3].y - Y0), 1)            # straight off the bottom taxiway
        self.assertEqual(legs[1].points, [s0, s1])                     # straight down the row
        out = legs[2].points[1]                                        # and on, the same way
        self.assertAlmostEqual(out.x, X0 + 360 + ride.APPROACH_M); self.assertAlmostEqual(out.y, s1.y)
        self.assertAlmostEqual(taxinet.route_length(legs[2].points), ride.AWAY_M, places=3)   # gone after 250 m
        self.assertGreater(legs[2].to.x, s1.x + 100)                  # along the bottom taxiway, ahead
        self.assertLess(abs(legs[2].to.y - Y0), 15)

    def test_straight_on_when_the_taxiways_lie_behind(self) -> None:
        # Two jets on a ramp past the end of a taxiway spoke: no way on ahead, so straight on, not back.
        net = taxinet.parse(rn5(SQUARE + [(5, TAXI, 0, 9, [p(-7, -7), p(-100, -100), p(-200, -200)])]))
        jets = [P(-210, -260), P(-250, -300)]
        h = [math.radians(315)] * 2
        legs = ride.plan(net, P(-30, 500), jets, h)
        u = ride._unit(legs[0].to, legs[1].to)
        off = legs[2].points
        self.assertAlmostEqual(taxinet.route_length(off), ride.AWAY_M, places=3)
        for a, b in zip(off, off[1:]):   # every step forward along the row
            v = ride._unit(a, b)
            self.assertGreater(v[0] * u[0] + v[1] * u[1], 0.99)

    def box(self, cx: float, cy: float, hx: float, hy: float, t: str = "hangar") -> dict:
        return {"type": t, "pos": {"x": X0 + cx, "y": Y0 + cy},
                "box": [{"x": X0 + cx + dx, "y": Y0 + cy + dy} for dx, dy in ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy))]}

    def test_a_clear_start_outside_the_building(self):
        # A 60 x 40 m terminal 100 m off the bottom taxiway (y 0): the start is clear of it, on the
        # taxiway side, not 20 m from its centre (Run 31: inside the terminal).
        obs = ride.footprints([self.box(500, -100, 30, 20, "AIRPORT_BUILDING1_TOWER")])
        p, d, way = ride.clear_spot(P(500, -100), self.net, obs)
        self.assertEqual(way[0], p)
        self.assertLess(abs(way[-1].y - Y0), 3)   # ends on the bottom taxiway
        self.assertGreaterEqual(ride.clearance(p, obs), ride.CLEAR_M)
        self.assertLess(ride.clearance(p, obs), ride.CLEAR_M + ride.SEARCH_STEP_M)   # but right beside it
        self.assertGreater(p.y, Y0 - 100 + 20)                                        # the taxiway side
        self.assertAlmostEqual(p.x, X0 + 500, delta=1)

    def test_a_clear_start_round_a_blocked_side(self):
        # A wall of hangars between the terminal and the taxiway: start on a side with a clear way out.
        obs = ride.footprints([self.box(500, -100, 30, 20), self.box(500, -60, 200, 10)])
        p, _, way = ride.clear_spot(P(500, -100), self.net, obs)
        self.assertGreaterEqual(ride.clearance(p, obs), ride.CLEAR_M)
        for a, b in zip(way, way[1:]):   # round the hangars, not through them
            self.assertTrue(ride._line_clear(a, b, obs, ride.WAY_CLEAR_M - 0.6), (a, b))

    def test_out_of_a_walled_compound_through_its_gate(self) -> None:
        # Run 33: an office in a walled compound 200 m from the taxiway, its gate on the far side.
        # The way out goes through the gate and round; a straight line would hit the wall.
        walls = [self.box(500, -185, 45, 0.3, "wall"), self.box(500, -275, 45, 0.3, "wall"),   # north, south
                 self.box(455, -230, 0.3, 45, "wall"),                                          # west
                 self.box(545, -253, 0.3, 22, "wall"), self.box(545, -200, 0.3, 15, "wall")]    # east, gate y -231..-215
        obs = ride.footprints([self.box(500, -230, 10, 8, "AIRFIELDS_BUILDING_7"), *walls])
        p, _, way = ride.clear_spot(P(500, -230), self.net, obs)
        self.assertGreaterEqual(ride.clearance(p, obs), ride.CLEAR_M)
        for a, b in zip(way, way[1:]):
            self.assertTrue(ride._line_clear(a, b, obs, ride.WAY_CLEAR_M - 0.6), (a, b))
        self.assertTrue(any(q.x > X0 + 545 for q in way))      # out through the east side, the gate
        self.assertLess(abs(way[-1].y - Y0), 3)                # onto the bottom taxiway
        legs = ride.plan(self.net, p, [P(500, -40)], lead=way)
        self.assertEqual(legs[0].points[:len(way) - 1], way[:-1])   # the ride starts by that way out

    def test_objects_without_boxes_get_a_radius(self):
        fp = ride.footprints([{"type": "SYRIA_BLOCK_BUILDING_04", "pos": {"x": 0, "y": 0}},
                              {"type": "TRASHCAN_EU_SMALL", "pos": {"x": 50, "y": 0}}])
        self.assertEqual([f.radius for f in fp], [15.0, ride.NO_BOX_DEFAULT_M])
        self.assertEqual(fp[0].distance(Pos(20, 0)), 5.0)

    def test_footprint_from_the_model_box_turned_as_it_stands(self) -> None:
        # A 10 x 4 m model (x forward), facing east: 10 m east-west, 4 m north-south.
        boxes = {"office": [-5.0, 0.0, -2.0, 5.0, 6.0, 2.0]}
        o = {"type": "OFFICE", "pos": {"x": 0.0, "y": 0.0}, "fwd": {"x": 0.0, "y": 1.0}, "right": {"x": -1.0, "y": 0.0}}
        fp = ride.footprints([o], boxes)[0]
        self.assertEqual(fp.distance(Pos(0.0, 4.9)), 0.0)        # inside, along its length
        self.assertAlmostEqual(fp.distance(Pos(3.0, 0.0)), 1.0)   # 2 m half-width
        unturned = ride.footprints([{"type": "office", "pos": {"x": 0.0, "y": 0.0}}], boxes)[0]
        self.assertAlmostEqual(unturned.radius, math.hypot(5, 2))  # facing unknown: a circle round it

    def test_admin_building_by_model_and_distance(self) -> None:
        jets = [P(500, -40)]
        objs = [{"type": "AIRFIELDS_BUILDING_7", "pos": {"x": X0 + 500, "y": Y0 - 80}},     # office, 40 m: 40 + 450
                {"type": "AIRFIELDS_BUILDING_19_2", "pos": {"x": X0 + 600, "y": Y0 - 100}}, # admin block, ~117 m
                {"type": "AIRFIELDS_BUILDING_13", "pos": {"x": X0 + 700, "y": Y0 - 100}},   # briefing, ~209 m
                {"type": "AIRFIELDS_BUILDING_2", "pos": {"x": X0 + 500, "y": Y0 - 3000}}]   # off the grounds
        self.assertEqual(ride.pick_admin(objs, self.net, jets)["type"], "AIRFIELDS_BUILDING_19_2")   # 117 + 50 < 209
        objs[2]["pos"]["x"] = X0 + 620   # the briefing building nearer (~134): it now
        self.assertEqual(ride.pick_admin(objs, self.net, jets)["type"], "AIRFIELDS_BUILDING_13")
        self.assertEqual(ride.pick_admin(objs[:1], self.net, jets)["type"], "AIRFIELDS_BUILDING_7")   # if nothing else
        self.assertIsNone(ride.pick_admin([{"type": "AIRFIELDS_BUILDING_24", "pos": {"x": X0 + 500, "y": Y0 - 80}}],
                                          self.net, jets))

    def test_a_jet_in_a_shelter_is_met_outside_its_mouth(self) -> None:
        # Run 34: a hardened shelter 30 m deep, the jet 10 m in from the back, nose out (east).
        jet = P(500, -60)
        shelter = ride.footprints([self.box(500, -55, 12, 15, "SHELTER")])   # y -70..-40: mouth at y -40
        m = ride.out_of_shelter(jet, math.pi / 2, shelter)
        self.assertAlmostEqual(m, 20 + ride.SHELTER_OUT_M, delta=1.01)        # 20 m to the mouth, then out
        self.assertEqual(ride.out_of_shelter(jet, math.pi / 2, []), ride.STOP_M)
        legs = ride.plan(self.net, P(200, -300), [jet], [math.pi / 2], stop_m=[m])
        self.assertGreater(legs[0].to.y, Y0 - 40)                               # stops outside it

    def test_waypoints_smoothed_one_speed(self) -> None:
        pts = [P(0, 0), P(0, 300), P(3, 302), P(200, 300), P(400, 300), P(400, 330)]
        wp = ride.waypoints(pts, 50 / 3.6)
        # (3, 302) and the straight-on (200, 300) are smoothed away; the AI slows for turns itself
        self.assertEqual([(round(w["x"] - X0), round(w["y"] - Y0)) for w in wp],
                         [(0, 0), (0, 300), (400, 300), (400, 330)])
        self.assertEqual({round(w["speed"] * 3.6) for w in wp}, {50})

    def test_no_u_turns_and_the_road_is_left_where_best(self) -> None:
        self.assertEqual(ride.despike([P(0, 0), P(0, 100), P(0, 60), P(50, 60)]), [P(0, 0), P(0, 60), P(50, 60)])
        # A road along y = -40 past the bottom taxiway's x = 300 to a dead end at x = 700: leave it
        # by x = 300 for a goal there, not drive on to the end and back.
        road = [P(0, -40), P(700, -40)]
        kept, on = ride.leave_road(self.net, road, P(300, 0))
        self.assertLess(kept[-1].x, X0 + 320)
        self.assertLess(taxinet.route_length(kept) + taxinet.route_length(on), 360)
        # A road running 120 m off the taxiway, then bending onto it at x = 600: stay on the road
        # to where it meets the paving, not hop 120 m across the dirt.
        road = [P(0, -120), P(500, -120), P(600, -5), P(700, -5)]
        kept, on = ride.leave_road(self.net, road, P(520, 0))   # the dirt is shorter in metres
        self.assertGreater(kept[-1].x, X0 + 590)

    def test_dcs_paving_the_road_to_the_apron_and_across_it(self) -> None:
        # Run 38: the road met an open apron far from any taxiway centreline, and it left the road
        # early across the dirt to a taxiway instead. With DCS's paving (an apron x 100..300,
        # y -200..0), it keeps the road (south along y -300, then east to the apron at x 200) and
        # drives straight across the apron to the jet.
        x0, y0, nx, ny = APRON_GRID
        found, share = ride.add_paving(self.net, X0 + x0, Y0 + y0, apron_rows(*APRON_GRID))
        self.assertGreater(found, 1000)
        self.assertGreater(share, 0.7)   # less the cells by the runway
        self.assertTrue(ride.is_paved(self.net, P(200, -150)))
        self.assertFalse(ride.is_paved(self.net, P(200, -250)))
        self.assertFalse(ride.is_paved(self.net, P(500, 500)))   # the runway: not for driving across
        road = [P(700, -300), P(200, -300), P(200, -205)]
        goal = P(150, -150)
        kept, on = ride.leave_road(self.net, road, goal)
        self.assertLess(ride._d(kept[-1], P(200, -205)), 1)
        self.assertLess(taxinet.route_length(on), 80)   # 5 m onto it, then straight: 76 m
        # The edge of the paving is where roads can meet it, nearest the centre first.
        edge = ride.paving_edge(self.net, P(200, -150), 300, 40)
        self.assertTrue(any(abs(q.y - (Y0 - 200)) < 5 and X0 + 100 <= q.x <= X0 + 300 for q in edge))
        self.assertLess(ride._d(edge[0], P(200, -150)), 80)

    def test_a_taxiway_line_through_a_building_is_kept_out_of(self) -> None:
        # Run 57: a shelter's own line runs from its back wall out of its mouth; the ride hopped onto
        # it from the road behind the shelter and DCS's driver went round. A building over the
        # bottom taxiway (x 450..550): its line is kept out of by a vehicle (keep_out), not a jet.
        x0, y0, nx, ny = APRON_GRID
        ride.add_paving(self.net, X0 + x0, Y0 + y0, apron_rows(*APRON_GRID))
        shed = ride.Footprint(P(500, 0), [P(450, -15), P(550, -15), P(550, 15), P(450, 15)], type="HANGARCOVERED3")
        ride.carve_paving(self.net, [shed])
        self.assertEqual([e.id for e in self.net.edges if e.inside], [3])
        jet = self.net.route(P(300, -5), P(700, -5))
        self.assertLess(max(q.y for q in jet), Y0 + 50)          # a jet: straight along it
        car = self.net.route(P(300, -5), P(700, -5), keep_out=True)
        self.assertGreater(max(q.y for q in car), Y0 + 900)   # round the square instead
        self.assertEqual(ride.way(self.net, P(300, -5), P(700, -5)), car)

    def test_off_the_road_along_a_side_road_onto_the_taxiway(self) -> None:
        # Run 57: DCS's road route ran 200 m off the taxiway; a side road (x 600) led onto it, and
        # the route hopped across the open ground instead. Road surface counts as paving does.
        x0, y0, nx, ny = APRON_GRID
        rows = [list(r) for r in apron_rows(*APRON_GRID)]
        c = ride.PAVED_CELL_M
        for i in range(nx):
            for j in range(ny):
                x, y = x0 + i * c, y0 + j * c
                if (abs(y + 300) <= 5 and 0 <= x <= 1000) or (abs(x - 600) <= 5 and -300 <= y <= -10):
                    rows[i][j] = ride.SURFACE_ROAD
        rows = ["".join(r) for r in rows]
        for i in range(nx):   # no apron here: land beside the bottom taxiway only
            rows[i] = "".join("1" if ch == "5" and not abs(y0 + j * c) <= 10 else ch for j, ch in enumerate(rows[i]))
        ride.add_paving(self.net, X0 + x0, Y0 + y0, rows)
        road = [P(900, -300), P(100, -300)]
        kept, on = ride.leave_road(self.net, road, P(300, 0))
        self.assertLess(abs(kept[-1].x - (X0 + 600)), 25)                     # off at the side road
        self.assertTrue(any(abs(q.x - (X0 + 600)) < 10 and Y0 - 250 < q.y < Y0 - 50 for q in
                            dense(on, 10)))                                    # up it
        self.assertTrue(all(ride._clear_line(self.net, a, b) for a, b in zip(on, on[1:])))

    def test_scenery_on_the_paving_is_driven_round(self) -> None:
        # Run 39: the straight line across a paved strip went through a shed. A shed on the apron
        # (x 180..220, y -120..-80) is taken out of the paving; lines across the apron go round it,
        # and so does the leg between two stops with it between them.
        x0, y0, nx, ny = APRON_GRID
        ride.add_paving(self.net, X0 + x0, Y0 + y0, apron_rows(*APRON_GRID))
        shed = ride.Footprint(P(200, -100), [P(180, -120), P(220, -120), P(220, -80), P(180, -80)], type="shed")
        self.assertGreater(ride.carve_paving(self.net, [shed]), 50)
        self.assertFalse(ride.is_paved(self.net, P(200, -100)))
        a, b = P(200, -190), P(200, -10)
        self.assertFalse(ride._paved_line(ride._paved_cells(self.net), a, b))
        pts = ride.pull_string(self.net, [a, P(150, -150), P(150, -50), b])
        self.assertGreater(len(pts), 2)   # not straight through it
        self.assertTrue(all(ride._clear_line(self.net, q, r) for q, r in zip(pts, pts[1:])))
        # Small things without a known size (lights) don't riddle the apron.
        ride.carve_paving(self.net, [ride.Footprint(P(150, -150), radius=ride.NO_BOX_DEFAULT_M, type="light")])
        self.assertTrue(ride.is_paved(self.net, P(150, -150)))
        self.assertFalse(ride._clear_line(self.net, a, b))
        self.assertTrue(ride._clear_line(self.net, P(150, -190), P(150, -10)))

    def test_the_road_part_is_driven_on_road(self) -> None:
        # Run 40: straight lines between the road's points ran beside the road. The waypoints
        # before the one where it leaves the road are "On Road"; that one and the rest "Off Road".
        road = [P(0, -300), P(300, -300), P(300, -205)]
        pts = [*road, P(200, -150), P(150, -150)]
        wp = ride.waypoints(pts, 10.0, road_end=road[-1])
        self.assertEqual([w["action"] for w in wp], ["On Road", "On Road", "Off Road", "Off Road", "Off Road"])
        self.assertEqual({w["action"] for w in ride.waypoints(pts, 10.0)}, {"Off Road"})
        legs = ride.plan(self.net, road[0], [P(150, -160)], [math.pi], lead=road)
        self.assertIsNotNone(legs[0].road_end)
        self.assertIsNone(legs[1].road_end)

    def test_a_known_briefing_building_beats_the_models(self) -> None:
        # King Hussein: B39-B41 are its briefing buildings; AIRFIELDS_BUILDING_13 there (B47) is by
        # the HQ, though it's a briefing building at Prince Hassan, and it's nearer the jets.
        objs = [{"type": "AIRFIELDS_BUILDING_13", "id": "94627977", "pos": {"x": X0 + 300, "y": Y0 - 60}},
                {"type": "AIRFIELDS_BUILDING_20", "id": "94627899", "pos": {"x": X0 + 700, "y": Y0 - 60}},
                {"type": "AIRFIELDS_BUILDING_2", "id": "155503039", "pos": {"x": X0 + 800, "y": Y0 - 60}}]
        self.assertEqual(ride.pick_admin(objs, self.net, [P(500, -40)])["id"], "94627899")
        self.assertEqual(ride.pick_admin(objs[:1], self.net, [P(500, -40)])["id"], "94627977")   # elsewhere: by model

    def test_the_way_out_keeps_to_a_road_dcs_has_no_route_for(self) -> None:
        # Run 45: no DCS road was within 120 m of the briefing building, and the way out went
        # straight across the dirt beside the base's street. With DCS's surface types (4: road), it
        # follows the street: north from the building along y -150 to x 700, then east to the taxiway.
        c = ride.PAVED_CELL_M
        x0, y0, nx, ny = 0.0, -400.0, 201, 101
        rows = []
        for i in range(nx):
            x = x0 + i * c
            row = ""
            for j in range(ny):
                y = y0 + j * c
                if abs(y) <= 10 and 0 <= x <= 1000:
                    row += "5"
                elif (abs(y + 150) <= 5 and 480 <= x <= 705) or (abs(x - 700) <= 5 and -155 <= y <= 0):
                    row += "4"
                else:
                    row += "1"
            rows.append(row)
        ride.add_paving(self.net, X0 + x0, Y0 + y0, rows)
        way = ride.WayOut(P(500, -170), self.net, []).path(P(500, -150))
        self.assertIsNotNone(way)
        self.assertGreater(max(q.x for q in way), X0 + 680)            # up the street
        drivable = ride._paved_cells(self.net) | ride._road_cells(self.net)
        self.assertTrue(all(ride._cell(q) in drivable for q in way[1:]))
        self.assertFalse(ride.is_paved(self.net, P(600, -150)))   # a road isn't paving (Run 47)
        # A way out isn't driven "On Road": only DCS's road route is.
        legs = ride.plan(self.net, way[0], [P(300, -40)], [math.pi], lead=way, lead_road=False)
        self.assertIsNone(legs[0].road_end)
        self.assertEqual({w["action"] for w in ride.waypoints(legs[0].points, 10.0, legs[0].road_end)}, {"Off Road"})

    def test_no_start_at_an_aircraft_shelter(self) -> None:
        # Run 43: the nearest "building" was a hardened shelter (HANGARCOVERED3).
        objs = [{"type": "HANGARCOVERED3", "pos": {"x": X0 + 500, "y": Y0 - 30}},
                {"type": "KDP_tower", "pos": {"x": X0 + 300, "y": Y0 - 60}},
                {"type": "AIRFIELDS_BUILDING_43", "pos": {"x": X0 + 100, "y": Y0 - 80}}]
        self.assertEqual(ride.pick_building(objs, self.net, [P(500, -40)])["type"], "AIRFIELDS_BUILDING_43")
        self.assertEqual(ride.pick_building(objs[:2], self.net, [P(500, -40)])["type"], "KDP_tower")
        self.assertIsNone(ride.pick_building(objs[:1], self.net, [P(500, -40)]))
        self.assertIsNone(ride.building_tier("ukrytie_1"))
        self.assertEqual(ride.building_tier("hangar_1"), 2)   # hangars last: no briefings there
        self.assertEqual(ride.building_tier("KDP_tower"), 1)
        self.assertEqual(ride.building_tier("AIRBASE_WAREHOUSE_01"), 2)   # Run 44: not a "house"
        self.assertIsNone(ride.building_tier("SYRIA_CITY_HOUSE_05"))        # the town's
        self.assertEqual(ride.building_tier("AIRFIELDS_BUILDING_7"), 0)

    def test_with_dcs_paving_straight_lines_stay_on_it_and_off_the_jets(self) -> None:
        # Run 43: the straight leg between two jets crossed an unpaved revetment (DCS's driver went
        # round it through a jet), and the drive-off went straight on across the dirt.
        x0, y0, nx, ny = APRON_GRID
        ride.add_paving(self.net, X0 + x0, Y0 + y0, apron_rows(*APRON_GRID))
        self.assertTrue(ride.drivable(self.net, P(150, -150), P(250, -150)))
        self.assertFalse(ride.drivable(self.net, P(150, -150), P(150, -260)))          # off the apron
        self.assertFalse(ride.drivable(self.net, P(150, -150), P(250, -150), [P(200, -145)]))   # a jet
        # Jets facing east on the apron's west edge: straight on (west) is dirt, so it leaves by the
        # paving instead.
        legs = ride.plan(self.net, P(700, 0), [P(150, -190), P(250, -190)], [math.pi / 2, math.pi / 2])
        off = legs[-1].points
        self.assertGreater(len(off), 2)
        self.assertTrue(all(ride.is_paved(self.net, q) or ride.nearest_paving(self.net, q, 10) for q in off[:-1]))

    def test_dcs_paving_ignored_where_it_misses_the_taxiways(self) -> None:
        x0, y0, nx, ny = APRON_GRID
        rows = ["1" * ny for _ in range(nx)]
        rows[40] = "5" * ny   # a stray line, none of it on the taxiway band
        found, share = ride.add_paving(self.net, X0 + x0, Y0 + y0, rows)
        self.assertLess(share, 0.3)
        self.assertFalse(ride.is_paved(self.net, P(200, -150)))

    def test_briefing_point_is_the_building_nearest_the_jets(self) -> None:
        objs = [{"type": "office_1", "pos": {"x": X0 + 520, "y": Y0 - 100}},
                {"type": "KDP_tower", "pos": {"x": X0 + 200, "y": Y0 - 150}},
                {"type": "tree", "pos": {"x": X0 + 500, "y": Y0 - 30}},
                {"type": "far_building", "pos": {"x": X0 + 500, "y": Y0 - 5000}},
                {"type": "hangar_1", "pos": {"x": X0 + 500, "y": Y0 - 60}}]
        p, what = ride.briefing_point(objs, self.net, [P(500, -40)])
        self.assertEqual(what, "office_1")   # not the tower (Run 31), nor the nearer hangar
        self.assertAlmostEqual(p.x, X0 + 520)
        self.assertAlmostEqual(p.y, Y0 - 100 + ride.BESIDE_M)
        p, what = ride.briefing_point(objs[1:], self.net, [P(500, -40)])
        self.assertEqual(what, "KDP_tower")   # before a hangar: briefings aren't given in hangars
        p, what = ride.briefing_point(objs[4:], self.net, [P(500, -40)])
        self.assertEqual(what, "hangar_1")    # a hangar only when there's nothing else
        self.assertIsNone(ride.briefing_point(objs[2:3], self.net, []))



class ThroughTests(unittest.TestCase):
    def test_the_taxiways_aircraft_use_not_stands_or_runways(self):
        from campaign.taxinet import Edge, TaxiNet
        net = TaxiNet([
            Edge(1, 0, 1, 2, [Pos(0, 0), Pos(500, 0)]),            # the taxiway
            Edge(2, 0, 2, 3, [Pos(500, 0), Pos(1000, 0)]),
            Edge(3, 0, 2, 9, [Pos(500, 0), Pos(500, 40)]),          # a stand's lead-in (dead end, short)
            Edge(4, 0, 3, 8, [Pos(1000, 0), Pos(1000, 300)]),       # a long dead end: still a taxiway
            Edge(5, 0, 1, 7, [Pos(0, 0), Pos(0, -60)], runway=True),
        ])
        got = net.through(Pos(500, 30), 400)
        self.assertIn((Pos(0, 0), Pos(500, 0)), got)
        self.assertNotIn((Pos(500, 0), Pos(500, 40)), got)
        self.assertNotIn((Pos(0, 0), Pos(0, -60)), got)
        self.assertIn((Pos(1000, 0), Pos(1000, 300)), net.through(Pos(1000, 100), 50))


if __name__ == "__main__":
    unittest.main()
