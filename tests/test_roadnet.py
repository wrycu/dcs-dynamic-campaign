"""campaign/roadnet.py: DCS's road file read, and road questions answered from it as DCS would."""
import math
import struct
import tempfile
import unittest
from pathlib import Path

from campaign import roadnet
from campaign.model import Pos

TYPES = ["track", "secondary", "primary", "rail_main"]


def s(text: str) -> bytes:
    b = text.encode()
    return struct.pack("<i", len(b)) + b


def rn4(roads: list[tuple[int, int, int, list[tuple[float, float]], dict[str, str]]],
        ends: list[tuple[int, int, list[tuple[int, int]]]]) -> bytes:
    """A road file: ``roads`` (type index, junction a, junction b, points (x, y), properties) in
    order, ``ends`` (junction, road, links (end, cost)) in order, two per road. Each road's points
    are followed by filler (DCS's per-point data, not read)."""
    out = struct.pack("<4i", 2, 48, 0, 0) + bytes(16)
    out += s("landscape4::lRoadNetwork") + struct.pack("<i", 5)
    out += struct.pack("<i", len(TYPES)) + b"".join(s(t) for t in TYPES)
    out += struct.pack("<i", len(ends))
    for junction, road, links in ends:
        out += struct.pack("<4i", 1, junction, road, len(links))
        out += b"".join(struct.pack("<ii", e, c) for e, c in links)
    out += struct.pack("<i", len(roads))
    for kind, a, b, pts, props in roads:
        out += struct.pack("<ihiii", 6, (kind << 8) | 2, a, b, len(props))
        out += b"".join(s(k) + s(v) for k, v in props.items())
        out += struct.pack("<i", len(pts)) + b"".join(struct.pack("<3d", x, 500.0, y) for x, y in pts)
        out += struct.pack("<i", len(pts)) + bytes(24 * len(pts)) + struct.pack("<f", 1.0)
    return out


# Two ways from junction 0 (x 0, y 0) to junction 2 (x 0, y 2000): straight along y on a track
# (road 0, 2000 m), or round by x 600 on primaries (roads 1 and 2, 2 x 1300 m). The links cost the
# track three times its length, so DCS goes round, as the shortest way doesn't. A railway (road 3)
# is left out. Each road overlaps the next by 30 m where they meet, as DCS's do.
ROADS = [
    (0, 0, 2, [(0, 0), (0, 1000), (0, 2000)], {}),
    (2, 0, 1, [(0, -30), (300, 500), (600, 1000)], {}),
    (2, 1, 2, [(620, 970), (300, 1500), (0, 2030)], {"oneway": "true"}),
    (3, 0, 1, [(-50, 0), (-50, 1000)], {}),
]
ENDS = [
    (0, 0, [(1, 6000), (2, 50)]),        # end 0: road 0 at junction 0
    (2, 0, [(0, 6000), (5, 50)]),        # end 1: road 0 at junction 2
    (0, 1, [(3, 1300), (0, 50)]),        # end 2: road 1 at junction 0
    (1, 1, [(2, 1300), (4, 50)]),        # end 3: road 1 at junction 1
    (1, 2, [(5, 1300), (3, 50)]),        # end 4: road 2 at junction 1
    (2, 2, [(4, 1300), (1, 50)]),        # end 5: road 2 at junction 2
    (0, 3, [(7, 1000)]),
    (1, 3, [(6, 1000)]),
]


class RoadNetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "Test.rn4"
        self.path.write_bytes(rn4(ROADS, ENDS))

    def tearDown(self):
        self.tmp.cleanup()

    def test_reads_the_roads_not_the_railways(self):
        types, roads = roadnet.read(self.path)
        self.assertEqual(types, TYPES)
        self.assertEqual([(r.id, r.type, r.a, r.b) for r in roads], [(0, "track", 0, 2), (1, "primary", 0, 1),
                                                                     (2, "primary", 1, 2)])
        self.assertEqual(roads[0].points[1], Pos(0, 1000))           # (x, z): the mission's x north, y east
        self.assertEqual(roads[2].props, {"oneway": "true"})
        self.assertEqual([e for e, _ in roads[1].ends], [2, 3])        # junction 0's end at its first point
        # only near a place
        _, near = roadnet.read(self.path, [Pos(600, 1000)], radius=100)
        self.assertEqual([r.id for r in near], [1, 2])

    def test_cache_round_trip(self):
        _, roads = roadnet.read(self.path)
        out = Path(self.tmp.name) / "cache" / "test.json"
        roadnet.save(roads, out)
        again = roadnet.load("Test", out.parent)
        self.assertEqual([(r.id, r.points, r.ends) for r in again], [(r.id, r.points, r.ends) for r in roads])

    def test_answers_as_dcs_routes(self):
        _, roads = roadnet.read(self.path)
        net = roadnet.RoadNet(roads)
        self.assertEqual(net.road_point(Pos(10, 700)), Pos(0, 700))
        way = net.road_path(Pos(0, 10), Pos(0, 1990))
        self.assertGreater(max(p.x for p in way), 500)                # round by the primaries, not the track
        # no doubling back where the roads overlap (no turn sharper than 120 degrees)
        for a, b, c in zip(way, way[1:], way[2:]):
            v, w = (b.x - a.x, b.y - a.y), (c.x - b.x, c.y - b.y)
            nv, nw = math.hypot(*v), math.hypot(*w)
            if nv > 1 and nw > 1:
                self.assertGreater((v[0] * w[0] + v[1] * w[1]) / (nv * nw), -0.5, (a, b, c))
        self.assertLess(roadnet._length(way), 2700)
        reply = roadnet.answer(net, "road_path", {"from": {"x": 0, "y": 10}, "to": {"x": 0, "y": 1990}})
        self.assertEqual(len(reply["points"]), len(way))
        self.assertEqual(roadnet.answer(net, "road_point", {"pos": {"x": 10, "y": 700}}),
                         {"found": True, "pos": {"x": 0.0, "y": 700.0}})


if __name__ == "__main__":
    unittest.main()
