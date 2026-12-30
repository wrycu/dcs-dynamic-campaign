import io
import math
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from campaign import kneeboard, taxi_brief, taxinet
from campaign.model import Pos
from campaign.rides import BaseInfo
from tests.test_session import SessionTests
from tests.test_taxinet import SQUARE, P, rn5

KT = 0.514444


def wind(frm_true: float, kt: float) -> dict:
    """A mission's weather with this surface wind (a mission stores where it blows to)."""
    return {"wind_ground": {"dir": (frm_true + 180) % 360, "speed": kt * KT}}


class TaxiBriefTests(unittest.TestCase):
    """The SQUARE's runway runs from its south-west corner (node 0) to the north-east (node 2): 045
    true, 040 magnetic with a variation of 5."""

    def setUp(self):
        self.net = taxinet.parse(rn5(SQUARE))
        self.spots = [P(500, -30), P(530, -30)]   # beside the west taxiway

    def test_the_runway_end_into_the_wind(self):
        rw, how = taxi_brief.in_use(self.net, wind(45, 10), magvar=5)
        self.assertEqual(rw.name, "04")
        self.assertLess(abs(rw.threshold.x - P(0, 0).x) + abs(rw.threshold.y - P(0, 0).y), 20)
        self.assertEqual(how, "wind 040/10: 10 kt head, 0 kt cross")
        rw, _ = taxi_brief.in_use(self.net, wind(225, 10), magvar=5)
        self.assertEqual(rw.name, "22")

    def test_calm_or_unknown_takes_the_end_nearest_the_jets(self):
        rw, how = taxi_brief.in_use(self.net, None, magvar=5, near=P(0, 0))
        self.assertEqual((rw.name, how), ("04", "wind unknown"))
        rw, how = taxi_brief.in_use(self.net, wind(45, 0.5), magvar=5, near=P(1000, 1000))
        self.assertEqual((rw.name, how), ("22", "wind calm"))

    def test_routes_to_the_threshold_and_the_hold_short(self):
        pl = taxi_brief.plan(self.net, "Test", self.spots, wind(45, 10), magvar=5, takeoff="08:30")
        self.assertEqual(len(pl.routes), 2)
        lead = pl.routes[0]
        self.assertEqual((lead[0].x, lead[0].y), (self.spots[0].x, self.spots[0].y))
        self.assertLess(abs(lead[-1].x - pl.runway.threshold.x) + abs(lead[-1].y - pl.runway.threshold.y), 1)
        # down the west taxiway (y = 0), holding short of the runway near the corner
        self.assertIsNotNone(pl.hold)
        self.assertLess(pl.hold.x - P(0, 0).x, 120)
        self.assertLess(taxi_brief.route_length(lead, pl.hold), taxi_brief.route_length(lead))

    def test_the_kneeboard_page(self):
        pl = taxi_brief.plan(self.net, "Test", self.spots, wind(45, 10), magvar=5, takeoff="08:30")
        png = taxi_brief.page(self.net, pl, ["Uzi 4-1 (lead), Wrycu", "Uzi 4-2, AI"])
        self.assertEqual(Image.open(io.BytesIO(png)).size, (768, 1024))   # a kneeboard page

    def test_runways_from_the_network(self):
        (a, b), = taxi_brief.runways(self.net)
        self.assertGreater(taxi_brief._d(a, b), 1350)
        self.assertEqual(sorted(e.name for e in taxi_brief.ends(self.net, 5)), ["04", "22"])


class WayOutTests(unittest.TestCase):
    """Onto the runway where a taxiway meets it, over what's in the way."""

    @staticmethod
    def net(*edges, runway=(((0, 0), (0, 3000)),)):
        """Taxiways and runways as lines of points (x north, y east), joined where they share an end."""
        nodes: dict[tuple, int] = {}
        out = []
        for i, (line, rwy) in enumerate([(e, False) for e in edges] + [(r, True) for r in runway]):
            a, b = (nodes.setdefault(line[k], len(nodes)) for k in (0, -1))
            out.append(taxinet.Edge(i, 0, a, b, [Pos(*p) for p in line], runway=rwy))
        return taxinet.TaxiNet(out)

    def way(self, net, start, name="09"):
        rw = next(e for e in taxi_brief.ends(net, 0.0) if e.name == name)
        return taxi_brief.way_out(net, Pos(*start), rw, 0.0)

    def test_in_at_the_end(self):
        w = self.way(self.net(((200, 1000), (200, 0), (0, 0))), (200, 900))
        self.assertEqual((w.back_m, w.left_m, w.crosses), (0.0, 0.0, []))
        self.assertAlmostEqual(w.hold.x, 75, delta=5)
        self.assertEqual(w.route[-1], Pos(0, 0))
        self.assertEqual(taxi_brief.remarks(w), "")

    def test_backtracks_from_the_only_way_in(self):
        rw = (((0, 0), (0, 1000)), ((0, 1000), (0, 3000)))
        w = self.way(self.net(((300, 1000), (0, 1000)), runway=rw), (300, 1000))
        self.assertAlmostEqual(w.back_m, 1000, delta=1)
        self.assertEqual(taxi_brief.remarks(w), "Backtrack 3,300 ft")
        self.assertEqual(w.route[-1], Pos(0, 0))
        self.assertAlmostEqual(w.hold.x, 75, delta=5)

    def test_no_backtrack_with_runway_enough(self):
        rw = (((0, 0), (0, 500)), ((0, 500), (0, 3000)))
        w = self.way(self.net(((300, 500), (0, 500)), runway=rw), (300, 500))
        self.assertEqual((w.back_m, round(w.left_m)), (0.0, 2500))
        self.assertAlmostEqual(w.route[-1].y, 500, delta=1)

    def test_crosses_another_runway_on_the_way(self):
        rw = (((0, 0), (0, 3000)), ((-1000, -200), (200, -200)), ((200, -200), (1000, -200)))
        w = self.way(self.net(((200, -600), (200, -200)), ((200, -200), (200, 0), (0, 0)), runway=rw), (200, -600))
        self.assertEqual([(c.name, c.along) for c in w.crosses], [("18/36", False)])
        self.assertEqual(taxi_brief.remarks(w), "Cross RWY 18/36")

    def test_crossing_runways_are_two(self):
        # each in two pieces that meet in the middle (Hatzor, Ramat David: read as one, from corner to corner)
        net = self.net(runway=(((0, 0), (0, 1500)), ((0, 1500), (0, 3000)), ((-1200, 1500), (0, 1500)), ((0, 1500), (1200, 1500))))
        self.assertEqual(sorted(e.name for e in taxi_brief.ends(net, 0.0)), ["09", "18", "27", "36"])

    def test_holds_before_the_turn_onto_the_centreline(self):
        # Ramat David's 27 (2026-12-29): the taxiway comes in line with the runway 190 m short of its end
        w = self.way(self.net(((600, -190), (0, -190), (0, 0))), (590, -190))
        self.assertAlmostEqual(w.hold.x, 75, delta=5)
        self.assertEqual(round(w.hold.y), -190)

    def test_the_runways_first_stretch_marked_as_a_taxiway(self):
        """Muwaffaq Salti's 26 (2026-12-29): 250 m of the runway are a taxiway in DCS's file, 4 m short of the rest of it. The jet
        stood at the painted line, and was told 900 ft to the hold."""
        end = ((0, -4), (0, -250), (30, -310), (95, -330), (400, -330))                      # onto it at its real end
        mid = ((400, -330), (400, 100), (60, 100), (0, 0))                                   # and further up
        net = self.net(end, mid)
        net.names = [(Pos(0, 1), "10")]
        line, = taxi_brief.runways(net)
        self.assertEqual(sorted(round(p.y) for p in line), [-250, 3000])
        self.assertEqual(sorted(e.name for e in taxi_brief.ends(net, 0.0)), ["10", "27"])    # its name's where the file has its end
        w = self.way(net, (390, -330), "10")
        self.assertAlmostEqual(w.entry.y, -250, delta=30)
        self.assertEqual(w.back_m, 0.0)
        self.assertAlmostEqual(w.hold.x, 75, delta=5)
        self.assertAlmostEqual(w.hold.y, -324, delta=5)

    def test_crosses_a_runway_on_the_stretch_marked_as_a_taxiway(self):
        rw = (((0, 0), (0, 3000)), ((0, -600), (2000, -600)))
        net = self.net(((-200, -900), (-200, -300), (0, 0)), ((-4, -600), (-500, -600)), runway=rw)
        w = self.way(net, (-200, -890))
        self.assertEqual([c.name for c in w.crosses], ["18/36"])

    def test_named_as_painted(self):
        net = self.net()
        net.names = [(Pos(0, 1), "10"), (Pos(0, 2999), "28"), (Pos(300, 500), "14")]         # the last is a stand
        self.assertEqual(sorted(e.name for e in taxi_brief.ends(net, 0.0)), ["10", "28"])
        rw = {"name": "11", "pos": {"x": 0.0, "y": 1500.0}, "course": -math.pi / 2}
        taxi_brief.name_runways(net, {"runways": [rw]}, 0.0)
        self.assertEqual(kneeboard.runway_ends(rw, 0.0), [("10", 100.0), ("28", 280.0)])
        net.names = [(Pos(0, 1), "28"), (Pos(0, 2999), "10")]                                # the wrong way round
        self.assertEqual(sorted(e.name for e in taxi_brief.ends(net, 0.0)), ["09", "27"])

    def test_the_turn_off_the_stand_is_told(self):
        """2026-12-29, Ramat David: the stand's line only bends left onto the taxiway, whose other way it doesn't join, and the
        words had no turn at all. The tarmac goes both ways."""
        from campaign.arrivals import directions
        stand, join = ((100, 0), (30, 0), (10, 5), (0, 20)), (0, 20)
        net = self.net(stand, (join, (0, 900), (0, 1500)), ((0, -900), join), runway=(((-900, 1500), (900, 1500)),))
        way = [Pos(*p) for p in ((90, 0), (30, 0), (10, 5), (0, 20), (0, 900))]
        words, _ = directions(way, 180.0, "the hold", "", net, pockets=False)       # facing south, then east
        self.assertRegex(words, r"^left after \d+ ft, then [\d,]+ ft to the hold$")
        west = [Pos(*p) for p in ((90, 0), (30, 0), (10, 5), (0, 20), (0, -900))]
        self.assertRegex(directions(west, 180.0, "the hold", "", net, pockets=False)[0], r"^right after")
        on = [Pos(*p) for p in ((0, -300), (0, 20), (0, 900))]                       # already on the taxiway: past a stand
        self.assertEqual(directions(on, 90.0, "the hold", "", net, pockets=False)[0], "follow the taxiway 3,900 ft to the hold")

    def test_only_told_where_it_could_go_wrong(self):
        """2026-12-29, King Hussein: five turns told, of a taxiway that bends, with one fork on it."""
        from campaign.arrivals import directions
        bend = ((0, -900), (0, -600), (200, -600), (200, -300))            # right... and right again: nowhere else to go
        on = ((200, -300), (190, -200), (0, 0))                             # the fork: this one,
        other = ((200, -300), (225, -200), (900, 0))                        # or this
        stand = ((0, -600), (-60, -600))                                    # a stand beside the first bend
        net = self.net(bend[:2], bend[1:], on, other, stand)
        way = [Pos(*p) for p in (*bend, *on[1:])]
        got = net.choices(way, pockets=False)
        self.assertEqual([(round(m), t > 0) for m, t in got], [(800, True)])
        words, left = directions(way, 90.0, "the hold", "", net, pockets=False)
        self.assertEqual((words, left), ("keep right after 2,600 ft, then 1,200 ft to the hold", 0.0))
        self.assertEqual(directions(way, 0.0, "the hold", "", net, pockets=False)[0], words)      # its lead-in's all there is
        self.assertEqual(directions(way[:4], 90.0, "the hold", "", net, pockets=False)[0], "follow the taxiway 2,600 ft to the hold")
        net = self.net(bend[:2], bend[1:], on, other, ((0, -600), (-900, -600)))                  # not a stand: a taxiway
        self.assertEqual(len(net.choices(way, pockets=False)), 2)

    def test_straight_past_the_turnings(self):
        net = self.net(((200, 0), (200, 500)), ((200, 500), (200, 1500)), ((200, 500), (900, 500)), ((200, 500), (0, 500)))
        self.assertEqual(net.choices([Pos(200, 0), Pos(200, 1500)]), [])
        ((m, t),) = net.choices([Pos(200, 0), Pos(200, 500), Pos(900, 500)])
        self.assertEqual((round(m), round(t)), (500, -90))

    def test_parallel_runways(self):
        net = self.net(runway=(((0, 0), (0, 3000)), ((800, 0), (800, 3000))))
        names = {(e.name, e.threshold.x) for e in taxi_brief.ends(net, 0.0)}
        self.assertEqual(names, {("09R", 0), ("09L", 800), ("27L", 0), ("27R", 800)})


class SessionTaxiTests(unittest.IsolatedAsyncioTestCase):
    """The session mission carries a taxi picture per seat, as mission resources."""
    setUp, settle, commit = SessionTests.setUp, SessionTests.settle, SessionTests.commit

    async def test_commit_puts_the_taxi_page_on_the_kneeboard(self):
        net = taxinet.parse(rn5(SQUARE))
        with mock.patch.object(self.s.rides, "base", mock.AsyncMock(return_value=BaseInfo(net))), \
                mock.patch.object(self.s, "paths", return_value=(Path("/nonexistent.miz"), Path("out"),
                                                                 "campaign-session-a.miz", "campaign-dev\\x.miz")):
            with mock.patch.object(self.s, "kneeboard_pages", mock.AsyncMock(return_value={})) as pages:
                reply, build = await self.commit()
        self.assertEqual(build.call_args.args[2], "campaign-session-a.miz")   # the mission keeps its name
        self.assertTrue(self.e.takeoff_anywhere)   # a player flight: not the same jets every time
        net_, pl, seats = pages.call_args.args[3]
        self.assertIs(net_, net)
        self.assertEqual(len(pl.spots), self.f.aircraft)
        self.assertIsNotNone(pl.runway)
        self.assertEqual(seats[0].split(",")[0], "Uzi 4-1 (lead)")
        self.assertFalse([k for k in build.call_args.args[10] if k.startswith("l10n/")])


if __name__ == "__main__":
    unittest.main()
