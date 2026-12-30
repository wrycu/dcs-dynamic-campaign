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

    def test_painted_names(self):
        def point(x, y, name):
            return struct.pack("<ddd", x, 40.0, y) + b"\x00" * 136 + struct.pack("<i", len(name)) + name + b"\x00" * 9
        data = rn5(SQUARE) + point(*p(7, 7), b"04") + point(*p(993, 993), b"1#23R") + point(*p(1, 1), b"1x")
        self.assertEqual(taxinet.parse(data).names, [(P(7, 7), "04"), (P(993, 993), "23R")])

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

    def test_a_splines_ends_are_not_on_the_taxiway(self) -> None:
        # as DCS writes them: n - 3 after the points, the first and last hundreds of metres off, running from node a to node b
        def spline(eid: int, a: int, b: int, pts: list[tuple[float, float]]) -> bytes:
            return struct.pack("<9i", 0, eid, TAXI, a, 0, b, 1, 0, len(pts)) + b"".join(struct.pack("<ddd", x, 0.0, z) for x, z in pts) \
                + struct.pack("<5i", len(pts) - 3, 7, 0, 3, 1) + b"\x00" * 13
        head = rn5([])
        net = taxinet.parse(head + spline(0, 0, 1, [p(0, -400), p(0, 0), p(0, 500), p(0, 1000), p(0, 1600)])
                            + spline(1, 1, 2, [p(-700, 1000), p(0, 1000), p(500, 1000), p(1000, 1000), p(1500, 900)]))
        self.assertEqual(net.edges[0].points, [P(0, 0), P(0, 500), P(0, 1000)])
        self.assertEqual(net.nodes, {0: P(0, 0), 1: P(0, 1000), 2: P(1000, 1000)})
        r = net.route(P(0, 0), P(1000, 1000))
        self.assertAlmostEqual(taxinet.route_length(r), 2000)

    def test_jets_go_round_rather_than_turn_back_on_themselves(self) -> None:
        # From the west to a taxiway that leaves the junction (0) back to the south-west; or by the loop to its far end.
        edges = [taxinet.Edge(0, 1, 9, 0, [P(0, -500), P(0, 0)]), taxinet.Edge(1, 1, 0, 1, [P(0, 0), P(-60, -400)]),
                 taxinet.Edge(2, 1, 0, 2, [P(0, 0), P(0, 400)]),
                 taxinet.Edge(3, 1, 2, 1, [P(0, 400), P(-300, 400), P(-500, 0), P(-300, -400), P(-60, -400)])]
        net = taxinet.TaxiNet(edges)
        self.assertGreater(taxinet.route_length(net.route(P(0, -400), P(-45, -300))), 1500)
        self.assertLess(taxinet.route_length(net.route(P(0, -400), P(-45, -300), keep_out=True)), 750)   # the Humvee can

    def test_two_halves_of_an_apron_are_joined(self) -> None:
        """King Abdullah II (2026-12-30): the taxiways on both sides of an exit bend down to it, and none goes straight on. "It's
        behind you", said GROUND: over the runway and all the way round."""
        def edges():
            return [taxinet.Edge(1, 3, 1, 2, [Pos(-1500, 0), Pos(0, 0)]), taxinet.Edge(2, 3, 2, 3, [Pos(0, 0), Pos(1500, 0)]),        # the runway
                    taxinet.Edge(3, 1, 2, 4, [Pos(0, 0), Pos(0, 80)]),                                                           # the exit
                    taxinet.Edge(4, 1, 4, 5, [Pos(0, 80), Pos(5, 100), Pos(30, 120), Pos(600, 120)]),
                    taxinet.Edge(5, 1, 4, 6, [Pos(0, 80), Pos(-5, 100), Pos(-30, 120), Pos(-600, 120)]),
                    taxinet.Edge(6, 1, 5, 3, [Pos(600, 120), Pos(1500, 0)]), taxinet.Edge(7, 1, 6, 1, [Pos(-600, 120), Pos(-1500, 0)]),
                    taxinet.Edge(8, 1, 6, 7, [Pos(-600, 120), Pos(-600, 160)])]                                                  # a stand
        net = taxinet.TaxiNet(edges())
        a, b = Pos(500, 120), Pos(-600, 160)
        (p, q), *_ = gaps = net.gaps()
        self.assertEqual({round(p.y), round(q.y)}, {120})
        self.assertLess(p.x * q.x, 0)
        for p, q in gaps:
            if net.needs(p, q):
                net.join(p, q)
        way = net.route(a, b)
        self.assertTrue(all(w.y >= 119 for w in way), way)
        self.assertAlmostEqual(taxinet.route_length(way), 1140, delta=5)
        self.assertFalse(any(net.needs(p, q) for p, q in gaps))
        self.assertEqual(len({e.id for e in net.edges}), len(net.edges))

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

    def box(self, cx: float, cy: float, hx: float, hy: float, t: str = "hangar") -> dict:
        return {"type": t, "pos": {"x": X0 + cx, "y": Y0 + cy},
                "box": [{"x": X0 + cx + dx, "y": Y0 + cy + dy} for dx, dy in ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy))]}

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
