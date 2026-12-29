"""What stands on a map, from the terrain's scene file (campaign/scene.py): a small one made here."""
import math
import struct
import tempfile
import unittest
from pathlib import Path

from campaign import scene

MODELS = [("wall", (-0.2, 0, -2.5, 0.2, 5, 2.5)), ("van", (-3, 0, -1, 3, 2, 1)), ("kerb", (-5, 0, -1, 5, 0.1, 1)), ("van@light_omni", (-3, 0, -3, 3, 3, 3)),
          ("bridge", (-9, 6, -9, 9, 9, 9)), ("orange", (-4, 0, -4, 4, 6, 4)), ("container", (-6, 0, -1.2, 6, 2.6, 1.2))]


def way(deg):
    """A direction as the file has it."""
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    u, v = (max(-32767, min(32767, int(-math.copysign((1 - abs(a)) * 32768, a)))) for a in (c, s))
    return struct.pack("<6h", u, -32768, v, -v, -32768, u)


def group(at, origin, things):
    """One group: [(x, y, model, degrees)] from its origin; its record and its tables, which start at ``at``."""
    n = len(things)
    tables = [b"".join(struct.pack("<3f", x, 700, y) for x, y, *_ in things), b"".join(struct.pack("<HH", k, 48) for *_, k, _ in things),
              bytes(4 * n), b"".join(way(d) for *_, d in things)]
    ends, o = [], at
    for t in tables:
        ends.append(struct.pack("<Q", len(t)) + o.to_bytes(6, "little"))
        o += len(t)
    xs, ys = [origin[0] + t[0] for t in things], [origin[1] + t[1] for t in things]
    matrix = [1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, origin[0], 0, origin[1], 1.0]
    head = struct.pack("<16d", *matrix) + bytes(4) + struct.pack("<6f", min(xs) - 9, 0, min(ys) - 9, max(xs) + 9, 9, max(ys) + 9)
    head += struct.pack("<6I", 0, 2, n, 4, 1, 1) + b"\x50\x02\0\x0c\0\0\0\0\0" + ends[0] + b"\x01\0\0\0\x0c\0\0\0"
    return (head + b"TYPE_OPTIONS" + b"\x04\0\x04\0\0\0\0\0" + ends[1] + b"\0\x01\0\0\0\x0a\0\0\0" + b"SEED_SCALE" + b"\x04\0\x04\0\0\0\0\0" + ends[2]
            + b"\0\x01\0\0\0\x04\0\0\0" + b"AXIS" + b"\x06\0\x0c\0\0\0\0\0" + ends[3] + bytes(60)), b"".join(tables)


def terrain(root, groups, version=9, kind=scene.KIND):
    o = kind + struct.pack("<2I", version, len(MODELS)) + b"".join(struct.pack("<I", len(n)) + n.encode() for n, _ in MODELS)
    o += struct.pack("<I", len(MODELS)) + b"".join(struct.pack("<6f", *b) for _, b in MODELS)
    data = b""
    for origin, things in groups:
        rec, tables = group(len(data), origin, things)
        o, data = o + rec, data + tables
    d = Path(root) / "Mods" / "terrains" / "Map"
    (d / "Scenes").mkdir(parents=True, exist_ok=True)
    (d / "surfaceDetails").mkdir(exist_ok=True)
    (d / "surfaceDetails" / "Orange.ref").touch()
    (d / "Scenes" / "Map.scn5").write_bytes(struct.pack("<2IQ", 2, 48, 0x20 + len(o)) + bytes(16) + o + data)


class SceneTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)

    def near(self):
        return scene.near(self.dir, "Map", 900, 1100, -100, 100)

    def test_what_stands_there(self):
        terrain(self.dir, [((1000.0, 0.0), [(0, 0, 0, 0), (10, 5, 1, 90), (20, 0, 6, 210), (30, 0, 5, 0), (500, 0, 1, 0)]),
                           ((5000.0, 0.0), [(0, 0, 0, 0)])])
        f = {x.type: x for x in self.near()}
        self.assertEqual(sorted(f), ["container", "orange", "van", "wall"])        # not the van 500 m on, nor the group far off
        self.assertEqual((f["van"].pos.x, f["van"].pos.y), (1010, 5))
        xs, ys = [c.x for c in f["van"].corners], [c.y for c in f["van"].corners]
        self.assertAlmostEqual(max(xs) - min(xs), 2, delta=0.01)                    # turned to lie east and west
        self.assertAlmostEqual(max(ys) - min(ys), 6, delta=0.01)
        a, b = f["container"].corners[:2]
        self.assertAlmostEqual(math.degrees(math.atan2(b.y - a.y, b.x - a.x)) % 360, 210, delta=0.1)
        self.assertEqual((f["orange"].corners, f["orange"].radius), (None, scene.TREE_M))      # a trunk, not its crown

    def test_what_a_humvee_drives_over_or_under(self):
        terrain(self.dir, [((1000.0, 0.0), [(0, 0, 2, 0), (10, 5, 3, 0), (20, 0, 4, 0)])])
        self.assertEqual(self.near(), [])

    def test_a_file_we_dont_know(self):
        with self.assertLogs("campaign", "WARNING"):
            terrain(self.dir, [((1000.0, 0.0), [(0, 0, 0, 0)])], version=10)
            self.assertIsNone(self.near())
            terrain(self.dir, [((1000.0, 0.0), [(0, 0, 0, 0)])], kind=b"\x16\0\0\0landscape6::Scene6File")
            self.assertIsNone(self.near())
        self.assertIsNone(scene.near(self.dir, "Elsewhere", 0, 1, 0, 1))


if __name__ == "__main__":
    unittest.main()
