import asyncio
import json
import math
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace

from campaign import payloads, room, seats
from campaign.geography import Geography, WaterGrid
from campaign.intel import Intel
from campaign.messages import Message, Precedence, Station
from campaign.model import Battle, FlightState, GroundRole, Pos, Side, Squadron, Waypoint
from campaign.room import BriefingRoom, View, choose_view, clip, dots, live_picture, static_picture
from campaign.settings import server_config
from campaign.picture import NM, Picture, territory
from campaign.parts import parts
from tests import over_the_network
from tests.test_session import FakeEngine
from tests.test_picture import World
from tools import room_install
from tools.build_test_missions import lua_value

ROOT = Path(__file__).resolve().parents[1]
LUAJIT = shutil.which("luajit")
K = 1000
FLIGHT = room.Board("details")   # the whiteboard with a flight's details
YOURS = room.Board("details", sub="yours")


def picture(w, me=None):
    st, th = w.state, w.theater
    pos = lambda side: [th.objectives[o].pos for o, s in st.objectives.items() if s.owner is side]
    pic = Picture(st, th, Side.BLUE, side_names={Side.BLUE: "Coalition"}, me=me,
                  terrain=territory(pos(Side.BLUE), pos(Side.RED)))
    return pic, pic.build()


def area(flat):
    return sum((flat[i + 2] - flat[i]) * (flat[i + 3] - flat[i + 1]) for i in range(0, len(flat), 4))


def slab_area(flat, box):
    """Trapezoids' (v0, left, right, v1, left, right), as far as they're in the box's sides."""
    out = 0.0
    for i in range(0, len(flat), 6):
        v0, l0, r0, v1, l1, r1 = flat[i:i + 6]
        cut = lambda t: max(0.0, min(r0 + (r1 - r0) * t, box[2]) - max(l0 + (l1 - l0) * t, box[0]))
        out += (v1 - v0) * sum(cut((k + 0.5) / 50) for k in range(50)) / 50
    return out


class ScreenTests(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.view = View(Pos(0, 0), 200 * K)

    def test_north_is_up_and_the_map_fills_the_screen(self):
        self.assertEqual(self.view(0, 0), (0, 0))
        u, v = self.view(100 * K, 100 * K)   # the north-east corner
        self.assertAlmostEqual(u, 0.6)
        self.assertAlmostEqual(v, 0.6)
        self.assertAlmostEqual(self.view.box[0], -0.9)

    def test_the_view_takes_in_the_flights_and_the_fighting(self):
        v = choose_view(Pos(0, 0), [[Pos(0, -100 * K), Pos(50 * K, 100 * K)]])
        for p in (Pos(0, 0), Pos(0, -100 * K), Pos(50 * K, 100 * K)):
            self.assertTrue(v.inside(*v(p.x, p.y)))
        self.assertEqual(choose_view(Pos(5, 5), []).tall, 140 * NM)
        self.assertEqual(choose_view(None, [[Pos(0, 0)]]).tall, 100 * NM)          # never closer
        self.assertEqual(choose_view(None, [[Pos(0, 0), Pos(0, 2000 * K)]]).tall, 240 * NM)

    def test_clip(self):
        box = (0, 0, 1, 1)
        self.assertEqual(clip((-1, 0.5), (2, 0.5), box), (0, 0.5, 1, 0.5))
        self.assertIsNone(clip((-1, 2), (2, 2), box))
        self.assertEqual(clip((0.2, 0.2), (0.4, 0.4), box), (0.2, 0.2, 0.4, 0.4))

    def test_dots_are_even_and_end_at_the_ends(self):
        d = dots([(0, 0), (1, 0), (1, 1)], 5)
        self.assertEqual([(round(a, 3), round(b, 3)) for a, b in d], [(0, 0), (0.5, 0), (1, 0), (1, 0.5), (1, 1)])

    def test_the_ground_is_painted_by_holder(self):
        pic, _ = picture(self.w)
        g = Geography(water=WaterGrid(-100 * K, -100 * K, 1000, [[150, 51]] * 201))   # water from y = 50 km on
        s = static_picture(pic, View(Pos(10 * K, 0), 20 * K), None)   # inside the shaded ground
        wide = View(Pos(0, 0), 1, 2).box             # as far as the widest zoom shows: twice as far each way
        held = {f["color"]: f["v"] for f in s["ground"]}
        self.assertAlmostEqual(slab_area(held["blue"], wide), 4 * 1.2 * 0.9, delta=0.1)   # the front is in the middle
        self.assertAlmostEqual(slab_area(held["red"], wide), 4 * 1.2 * 0.9, delta=0.1)
        self.assertLess(len(held["blue"]) / 6, 150)
        water = {f["color"]: f["v"] for f in static_picture(pic, self.view, g)["fills"]}["water"]
        self.assertAlmostEqual(area(water), 1.2 * 0.3, delta=0.02)
        self.assertEqual(len(water), 4)    # the same strip all the way: one rectangle
        box = View(Pos(0, 0), 1, 2).box
        for i in range(0, len(water), 4):
            self.assertGreaterEqual(water[i], box[0] - 1e-3)
            self.assertLessEqual(water[i + 2], box[2] + 1e-3)

    def test_the_ground_is_painted_to_the_edges_of_the_screen(self):
        held = static_picture(picture(self.w)[0], View(Pos(0, 0), 240 * NM), None)["ground"]
        wide = View(Pos(0, 0), 1, 2).box
        self.assertAlmostEqual(sum(slab_area(f["v"], wide) for f in held), 4 * room.SCREEN[0] * room.SCREEN[1], delta=0.05)

    def test_what_moves_is_what_the_side_believes(self):
        w = self.w
        w.unit("ours", Side.BLUE, 0, -5 * K, {"M-2 Bradley": 12}, GroundRole.MECH)
        w.unit("seen", Side.RED, 0, 5 * K, {"T-72B": 20}, GroundRole.ARMOR)
        w.unit("unseen", Side.RED, 0, 90 * K, {"T-72B": 20}, GroundRole.ARMOR)
        w.flight("uzi", "blue_sq", FlightState.ENROUTE, Pos(10 * K, -30 * K), player=True)
        pic, spec = picture(w)
        live = live_picture(pic, spec, self.view)
        self.assertEqual({k: len(v) // 2 for k, v in live["symbols"].items()},
                         {"ground_blue": 1, "ground_red": 1, "air_player": 1, "nose_blue": 2})
        nose = live["symbols"]["nose_blue"]   # heading 090: to the right of it
        u, v = live["symbols"]["air_player"]
        self.assertAlmostEqual(nose[0], u + room.NOSE[0], places=3)
        self.assertAlmostEqual(nose[1], v, places=3)
        self.assertIn("UZI", [x["t"] for x in live["labels"]])
        self.w.state.battles["b"] = Battle("east_town", Side.BLUE, 0.0)
        pic, spec = picture(w)
        self.assertEqual(len(live_picture(pic, spec, self.view)["symbols"]["battle"]), 2)

    def test_names_do_not_run_into_each_other(self):
        from tests.test_picture import obj
        from campaign.model import ObjectiveState, ObjectiveType
        for i in range(6):   # airbases 1 km apart, as round Damascus
            self.w.theater.objectives[f"ab{i}"] = obj(f"ab{i}", i * K, -60 * K, ObjectiveType.AIRBASE)
            self.w.state.objectives[f"ab{i}"] = ObjectiveState(f"ab{i}", Side.BLUE)
        s = static_picture(picture(self.w)[0], self.view, None)
        self.assertEqual(sum(len(b["v"]) // 2 for b in s["bases"]), 8)    # all drawn
        for z in s["zooms"]:
            names = z["names"]
            for i, a in enumerate(names):
                for b in names[i + 1:]:
                    self.assertFalse(abs(a["v"] - b["v"]) < 0.0239 and abs(a["u"] - b["u"]) < 0.04, (a, b))
        self.assertGreater(len(s["zooms"][3]["names"]), len(s["zooms"][0]["names"]))   # more room, more names

    def test_a_flight_hours_away_is_briefed_and_airborne_ones_not_offered(self):
        w = self.w
        f = w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 9 * 3600, player=True)
        f.player_seats = {1: "me"}
        w.flight("colt", "blue_sq", FlightState.ENROUTE, Pos(0, -30 * K), player=True)
        pic, spec = picture(w, me="me")
        self.assertTrue(any(t == "  UZI - CAP - F/A-18C  > Leave" for t in live_picture(pic, spec, self.view, board=FLIGHT)["text"]))
        pic, spec = picture(w)
        self.assertFalse(any("COLT" in t for t in live_picture(pic, spec, self.view)["text"]))

    def test_the_rest_of_the_package_is_on_the_map(self):
        """2026-12-26: the room showed only the player's own route."""
        w = self.w
        for fid, x in (("uzi", 40), ("colt", 40), ("dodge", 40), ("ford", 60), ("gone", 60)):
            f = w.flight(fid, "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=fid == "uzi", mission="CAS")
            f.waypoints = [Waypoint(Pos(0, -20 * K), 7000), Waypoint(Pos(x * K, 0), 7000, action="CAS")]
        w.state.flights["gone"].state = FlightState.LOST
        w.state.flights["uzi"].player_seats = {1: "me"}
        pkg = w.state.packages["p_uzi"]
        pkg.flight_ids = ["uzi", "colt", "dodge", "gone"]   # ford is in another
        w.state.flights["colt"].package_id = w.state.flights["dodge"].package_id = "p_uzi"
        live = live_picture(*picture(w, me="me"), self.view, board=FLIGHT)
        self.assertGreater(len(live["symbols"]["mate"]), 2 * 2 * 10)
        self.assertEqual(live["text"][3], "  Close air support at East Town")   # under "Package:"
        flights = live_picture(*picture(w, me="me"), self.view, board=FLIGHT)["text"]
        i = flights.index("Flights:")
        self.assertEqual(flights[i + 1:i + 10], ["  UZI - CAS - F/A-18C  > Leave", "    UZI-1 you", "    UZI-2 (AI)",
                                                 "  COLT - CAS - F/A-18C", "    COLT-1 (AI)", "    COLT-2 (AI)",
                                                 "  DODGE - CAS - F/A-18C", "    DODGE-1 (AI)", "    DODGE-2 (AI)"])
        self.assertFalse(any(t.endswith(": you") for t in live["text"]))
        said = [x for x in live["labels"] if " CAS " in x["t"]]
        self.assertEqual(sorted(x["t"].split()[0] for x in said), ["COLT", "DODGE"])
        for i, a in enumerate(live["labels"]):   # same place, same time: still readable
            for b in live["labels"][i + 1:]:
                self.assertFalse(a["u"] == b["u"] and abs(a["v"] - b["v"]) < 0.02, (a, b))
        pkg.flight_ids = ["uzi"] + ["colt"] * 9   # many: fewer dots each, all of them shown
        self.assertLessEqual(len(live_picture(*picture(w, me="me"), self.view)["symbols"]["mate"]), 2 * room.MATE_DOTS)
        self.assertNotIn("mate", live_picture(*picture(w), self.view)["symbols"])   # no flight, no package

    def test_the_boards_tabs(self):
        w = self.w
        w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        pic, spec = picture(w)
        pic.news = [f"08:{i:02d} Something that takes some words to tell happened near East Town, number {i}" for i in range(30)]
        live = live_picture(pic, spec, self.view, board=room.Board(unread=3))
        self.assertEqual((live["tab"], [t["t"] for t in live["tabs"]]), (2, ["NEWS (3)", "PACKAGES", "DETAILS", "WEATHER", "UTILITY"]))
        self.assertEqual([t.get("k") for t in live["tabs"]], ["tab:news", None, "tab:details", "tab:weather", "tab:utility"])
        self.assertTrue(any(t.startswith("+ ") for t in live["text"]))
        self.assertFalse({"THE WAR", "LATEST"} & set(live["text"]))
        news = live_picture(pic, spec, self.view, board=room.Board("news", unread=3))
        self.assertEqual((news["tab"], [t["t"] for t in news["tabs"]]), (1, ["NEWS", "PACKAGES", "DETAILS", "WEATHER", "UTILITY"]))
        self.assertEqual(news["buttons"], [])
        self.assertIn("THE WAR", news["text"])
        self.assertIn("number 29", " ".join(news["text"][news["text"].index("LATEST") + 1:][:2]))   # the latest first
        self.assertLessEqual(len(news["text"]), room.LINES)
        self.assertRegex(news["text"][-1], r"number \d+$")          # none cut off
        pic.news = []
        self.assertIn(" Nothing yet", live_picture(pic, spec, self.view, board=room.Board("news"))["text"])
        wx = live_picture(pic, spec, self.view, board=room.Board("weather", weather=["NOW", " Clear"]))["text"]
        self.assertEqual(wx[-2:], ["NOW", " Clear"])

    def test_packages_open_to_their_flights(self):
        w = self.w
        t = w.state.clock
        for fid, mission, at, player in (("uzi", "STRIKE", 1800, True), ("colt", "SEAD", 1700, True), ("dodge", "ESCORT", 1500, False),
                                         ("ford", "CAP", 600, True), ("late", "CAP", 5 * 3600, True), ("ai", "CAP", 60, False)):
            f = w.flight(fid, "blue_sq", FlightState.PLANNED, takeoff=t + at, player=player, mission=mission)
            if mission != "CAP":
                f.package_id = "p_uzi"
        w.state.packages["p_uzi"].flight_ids = ["uzi", "colt", "dodge"]
        del w.state.packages["p_colt"], w.state.packages["p_dodge"]
        w.state.packages["p_uzi"].target_id = "red_ab"
        w.state.flights["uzi"].waypoints = [Waypoint(w.theater.objectives["red_ab"].pos, 7000, action="BOMB")]
        w.state.packages["p_ford"].target_id = "front"
        pic, spec = picture(w)
        joined = lambda: live_picture(pic, spec, self.view, board=room.Board(open="p_uzi"))

        def shown(open_=""):
            live = live_picture(pic, spec, self.view, board=room.Board(open=open_))
            text = live["text"]
            return text[1:], {b["k"]: text[b["at"] - 1].strip() for b in live["buttons"]}
        rows, buttons = shown()     # the next to go first, on its first player flight's time; not the AI's or the late one
        name = w.theater.objectives["red_ab"].name
        name += "" if "air" in name.lower() else " airbase"
        self.assertEqual(rows, ["+ Combat air patrol over the front  T-0:10:00  1 flight", f"+ Strike {name}  T-0:28:20  3 flights"])
        self.assertEqual(list(buttons), ["pkg:p_ford", "pkg:p_uzi"])
        rows, buttons = shown("p_uzi")
        self.assertEqual([r.split()[0] for r in rows], ["+", "-", "UZI", "COLT", "DODGE"])
        self.assertTrue(rows[-1].endswith("AI"), rows)
        self.assertEqual(list(buttons), ["pkg:p_ford", "pkg:none", "pick:uzi", "pick:colt", "pick:dodge"])
        self.assertTrue(buttons["pick:colt"].startswith("COLT  SEAD  2x F/A-18C"))
        self.assertEqual(shown("p_gone"), shown())
        # On the map: all of an open package's routes alike; a flight that's been clicked is the main one, whatever's open.
        live = joined()
        self.assertNotIn("route", live["symbols"])
        self.assertEqual(sum(" 0" in x["t"] and x["t"].split()[0] in ("UZI", "COLT", "DODGE") for x in live["labels"]), 1)   # with a way to go
        live = live_picture(pic, spec, self.view, picked="uzi", board=room.Board("details", open="p_uzi"))
        self.assertIn("route", live["symbols"])
        row = lambda live, name: next((b for b in live["buttons"] if live["text"][b["at"] - 1].startswith(f"  {name} - ")), None)
        self.assertEqual([row(live, x).get("k") for x in ("UZI", "COLT", "DODGE")], ["join:f:uzi", "join:f:colt", None])
        self.assertEqual([row(live, x)["c"] for x in ("UZI", "COLT", "DODGE")], [1, 1, 2])   # the AI's: grey, no click
        self.assertEqual([t.split()[0] for t in live["text"] if t.endswith("  > Join")], ["UZI", "COLT"])   # not the AI's
        self.assertTrue(row(live, "UZI")["h"].startswith("Join UZI"))
        pic.flyable = set()
        grey = live_picture(pic, spec, self.view, picked="uzi", board=FLIGHT)
        self.assertEqual([row(grey, x) and row(grey, x).get("k") for x in ("UZI", "COLT")], [None, None])
        self.assertTrue(any("needs the" in t for t in grey["text"]))
        self.assertFalse(any("> Join" in t for t in grey["text"]))
        pic.flyable = None
        # Grey: not the module for it. Its package too, if that goes for all its players' flights.
        self.assertEqual([b["k"] for b in joined()["buttons"] if b["c"] == 2], ["pick:dodge"])   # the AI's
        # Seats: those free.
        row = lambda: next(t for t in joined()["text"] if t.strip().startswith("COLT"))
        colt = w.state.flights["colt"]
        self.assertTrue(row().endswith("  2 of 2 free"), row())
        colt.player_seats = {1: "x"}
        self.assertTrue(row().endswith("  1 of 2 free"), row())
        colt.player_seats = {1: "x", 2: "y"}
        self.assertTrue(row().endswith("  full"), row())      # no more jets ready
        for i in ("late", "ai"):
            del w.state.flights[i]
        self.assertTrue(row().endswith("  can add a jet"), row())
        pic.max_flight = 2
        self.assertTrue(row().endswith("  full"), row())
        # The longest there are still take one line.
        colt.callsign, colt.mission = "Springfield 10", "ESCORT"
        self.assertTrue(any(t.strip().startswith("Springfield 10") and t.endswith("  full") for t in joined()["text"]))
        pic.max_flight = 4
        self.assertTrue(any(t.strip().startswith("Springfield 10") and t.endswith("  can add a jet") for t in joined()["text"]), joined()["text"])
        colt.player_seats = {}
        pic.flyable = set()
        self.assertEqual([(b["k"], b["c"]) for b in joined()["buttons"]],
                         [("pkg:p_ford", 2), ("pkg:none", 2), ("pick:uzi", 2), ("pick:colt", 2), ("pick:dodge", 2)])

    def test_ones_own_flight_while_looking_at_another(self):
        w = self.w
        for fid, y in (("uzi", 20), ("colt", -20)):
            f = w.flight(fid, "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
            f.waypoints = [Waypoint(Pos(y * K, 0), 7000)]
        w.state.flights["uzi"].player_seats = {1: "me"}
        pic, spec = picture(w, me="me")
        live = live_picture(pic, spec, self.view, board=FLIGHT)
        self.assertEqual([(b["k"], b["c"]) for b in live["buttons"] if b.get("k") and b["c"] == room.OWN], [("leave:f:uzi", 5)])
        self.assertNotIn("own", live["symbols"])      # it's the main one
        live = live_picture(pic, spec, self.view, picked="colt", board=FLIGHT)
        self.assertIn("own", live["symbols"])
        self.assertEqual([b["k"] for b in live["buttons"]], ["join:f:colt"])       # and no Commit: it's not theirs
        self.assertIn("UZI - CAP - F/A-18C", live_picture(pic, spec, self.view, picked="colt", board=YOURS)["text"])
        live = live_picture(pic, spec, self.view, board=room.Board(open="p_uzi"))
        self.assertEqual([(b["k"], b["c"]) for b in live["buttons"]][-1], ("pick:uzi", room.OWN))   # and no Commit here

    def test_the_target_under_your_flight(self):
        w = self.w
        tanks = w.unit("tanks", Side.RED, 0, 5 * K, {"T-72B": 9, "Ural-375": 3}, GroundRole.ARMOR,
                       full_composition={"T-72B": 10, "Ural-375": 3})
        w.unit("sam", Side.RED, 0, 20 * K, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        f = w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        f.player_seats = {1: "me"}
        pkg = w.state.packages["p_uzi"]

        def shown(mission, action, target, at, intel=None, god=False, **params):
            f.mission, pkg.target_id = mission, target
            f.waypoints = [Waypoint(at, 7000, action=action, params=params)]
            pic, _ = picture(w, me="me")
            pic.intel, pic.god = intel, god
            text = live_picture(pic, pic_spec, self.view, board=YOURS)["text"]
            i = next(i for i, t in enumerate(text) if t.startswith("Target"))
            return [t.replace("\xa0", " ") for t in text[i:] if t and "Commit" not in t]

        pic_spec = picture(w, me="me")[1]
        here = Pos(0, 5 * K)
        units = ["  About 10 vehicles", "  Types: T-72B tank, Ural truck"]
        exact = ["  9x T-72B tank", "  3x Ural truck"]
        self.assertEqual(shown("BAI", "CAS", "tanks", here), ["Target: enemy armour near East Town"] + units)
        self.assertEqual(shown("CAS", "CAS", "east_town", here), ["Target: enemy forces at East Town"] + units)   # not the SAM
        self.assertEqual(shown("DEAD", "DEAD", "sam", Pos(0, 20 * K), site="sam")[1:], ["  SA-6 radar", "  3 or 4 launchers", "  Radar active"])
        self.assertEqual(shown("BAI", "CAS", "tanks", here, god=True)[1:], exact)      # god view: the truth
        self.assertEqual(shown("DEAD", "DEAD", "sam", Pos(0, 20 * K), god=True, site="sam")[1:],
                         ["  4x SA-6 launcher", "  1x SA-6 radar"])
        # A SEAD flight's targets are the radars.
        at = Pos(0, 20 * K)
        self.assertEqual(shown("SEAD", "SEAD", "sam", at, site="sam")[1:], ["  SA-6 radar", "  Radar active"])
        self.assertEqual(shown("SEAD", "SEAD", "sam", at, god=True, site="sam")[1:], ["  1x SA-6 radar", "  Radar active"])
        sam = w.state.ground_units["sam"]
        was, sam.composition = sam.composition, {"S_75M_Volhov": 6, "SNR_75V": 1, "p-19 s-125 sr": 1}
        self.assertEqual(shown("SEAD", "SEAD", "sam", at, site="sam")[1:], ["  SA-2 tracking radar", "  P-19 search radar", "  Radar active"])
        sam.composition = {"SA-11 Buk LN 9A310M1": 4, "SA-11 Buk SR 9S18M1": 1}
        self.assertEqual(shown("SEAD", "SEAD", "sam", at, site="sam")[1:3], ["  SA-11 search radar", "  Radar on each launcher"])
        sam.composition, sam.full_composition = was, dict(was)
        seen = Intel(w.state, w.theater)
        seen.strike(Side.BLUE, "sam", "ford", "FORD")
        sam.composition = {"Kub 2P25 ln": 4, "Kub 1S91 str": 0}
        got = shown("SEAD", "SEAD", "sam", at, seen, site="sam")     # its result unknown: not given away
        self.assertEqual(got[1:3], ["  SA-6 radar", "  Radar active"])
        sam.composition = was
        self.assertIn("SA-6 site", shown("SEAD", "SEAD", "tanks", Pos(0, 18 * K), radius_m=5 * K)[0])
        self.assertIn("no SAM site known", shown("SEAD", "SEAD", "tanks", Pos(0, 90 * K), radius_m=5 * K)[0])
        self.assertEqual(shown("CAP", "ORBIT", "front", here), ["Target: none on the ground"])
        # Struck, the result unknown: the board doesn't give away what's left.
        intel = Intel(w.state, w.theater)
        intel.strike(Side.BLUE, "tanks", "ford", "FORD")
        tanks.composition = {"T-72B": 1}
        got = shown("BAI", "CAS", "tanks", here, intel)
        self.assertEqual(got[1:3], units)
        self.assertIn("result unknown", " ".join(got))
        self.assertEqual(shown("BAI", "CAS", "tanks", here, intel, god=True)[1], "  1x T-72B tank")

    def test_the_loadout(self):
        w = self.w
        f = w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        f.loadout = "AIM-9X*2, AIM-120C-5*1, AGM-154A*4, ATFLIR, FUEL"
        f.player_seats = {1: "me"}
        pic, spec = picture(w, me="me")
        live = live_picture(pic, spec, self.view, board=room.Board("details", sub="loadout"))
        self.assertEqual(live["sub"], 3)
        self.assertEqual([s["t"] for s in live["stations"]], list("987654321"))      # as DCS: seen from the front
        self.assertEqual(live["stations"][0]["p"], "us_AIM-9X")
        self.assertAlmostEqual(sum(s["u"] for s in live["stations"]), 0)             # in the middle
        text = [t.replace("\xa0", " ") for t in live["text"]]
        self.assertEqual(text[2:7], ["UZI - CAP - F/A-18C", "  Planned loadout", "  Right-click a station", "  to change it", ""])
        self.assertEqual(text[3 + room.STATION_LINES + 1], "1, 9: AIM-9X")
        self.assertTrue(any(t.endswith("AGM-154A") for t in text), text)
        self.assertTrue(any(t.startswith("Fuel 100%") for t in text), text)
        self.assertNotIn("stations", live_picture(pic, spec, self.view, board=YOURS))
        self.assertEqual([(s["at"], s["k"]) for s in live["stations"]][:2], [(4, "stn:9"), (5, "stn:8")])   # the middle 9 of 15 places
        lines = run_screen({"live": live})
        shown = [ln.split()[-1] for ln in lines if ln.startswith("PIC ")]
        first = room.LINES + room.COLS * room.CELL_ROWS + len(room.TABS) + len(room.SUBS)
        self.assertTrue(any(re.match(rf"CLICK {first + 4} room:stn:9 ", ln) for ln in lines), lines)
        other, _ = picture(w, me="you")                                      # not theirs: to look at only
        seen = live_picture(other, spec, self.view, board=room.Board("details", sub="loadout"))
        self.assertFalse([s for s in seen.get("stations", []) if "k" in s])
        self.assertEqual(sorted(shown), sorted(["campaign_jet_FA-18C_hornet.tga"] + [f"campaign_store_{s['p']}.tga" for s in live["stations"] if "p" in s]))
        self.assertFalse([ln for ln in run_screen({"live": dict(live, stations=[], frame="")}) if ln.startswith("PIC ")])

    def test_the_loadouts_pictures_say_how_many(self):
        """2026-12-29: 3x Mk-82 in the list, one in the picture."""
        w = self.w
        f = w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        w.state.squadrons["blue_sq"].aircraft_type = "A-10C_2"
        f.loadout = "AGM-65D*2,AGM-65H*2,GBU-12,GBU-38,MK82*3,MK82AIR*3,MK5*7,TGP,AM-9*2"
        f.player_seats = {1: "me"}
        pic, spec = picture(w, me="me")
        live = live_picture(pic, spec, self.view, board=room.Board("details", sub="loadout"))
        want = {name: f"{n}x" if n > 1 else None for _, name, store, n in payloads.station_list(pic.type_of(f), f.loadout, f.pylons)}
        self.assertEqual({s["t"]: s.get("x") for s in live["stations"]}, want)
        tags = sorted(v for v in want.values() if v)
        self.assertEqual(tags, ["2x", "2x", "2x", "3x", "3x"])
        shown = lambda live: sorted(m[1] for ln in run_screen({"live": live}) if (m := re.search(r"(?<![\w.])(\d+x)$", ln)) and not ln.startswith("CLICK"))
        self.assertEqual(shown(live), tags)
        self.assertEqual(shown(dict(live, stations=[])), [])           # and gone with them

    def test_every_loadout_fits_the_board(self):
        """The players' jets, with any loadout: a name for each store, its picture on the board often enough, all its lines."""
        text = (ROOT / "lua/room/campaign_room_pool.lua").read_text()
        table = text[text.index("CAMPAIGN_ROOM_STORES = {"):]
        copies = {k: int(n) for k, n in re.findall(r'\["([^"]+)"\] = (\d+)', table[:table.index("\n}")])}
        self.assertEqual(set(copies), {*payloads.PICTURES.values(), payloads.OTHER})
        spot = {k: float(v) for k, v in re.findall(r"(\w+) = ([\d.]+)", re.search(r"CAMPAIGN_ROOM_STATIONS = \{(.*)\}", text).group(1))}
        self.assertEqual((spot["n"], spot["step"]), (room.STATIONS, room.STATION_STEP))
        self.assertLess(((spot["n"] - 1) * spot["step"] + spot["w"]) / 2, 0.656 - 0.03)
        line = lambda n: room_install.BOARD_TOP - (n - 1) * room_install.BOARD_LINE      # between the flight's name and the list
        self.assertGreater(spot["v"] - spot["h"] / 2, line(5 + room.STATION_LINES) + 0.0155)
        frame = {k: float(v) for k, v in re.findall(r"(\w+) = ([\d.]+)", re.search(r"CAMPAIGN_ROOM_FRAME = \{(.*)\}", text).group(1))}
        self.assertAlmostEqual(frame["w"] / frame["h"], room_install.JET_PX[0] / room_install.JET_PX[1], places=2)
        self.assertGreater(frame["v"] - frame["h"] / 2, spot["name"] + 0.012)
        self.assertEqual((spot["n"], spot["v"], spot["step"]), (room_install.STATIONS, room_install.STATION_V, room_install.STATION_STEP))
        names = re.search(r"CAMPAIGN_ROOM_FRAMES = \{(.*)\}", text).group(1)
        self.assertEqual(re.findall(r'"([^"]+)"', names), list(room.JET_PICTURES))
        self.assertEqual(set(room_install.JET_PICTURES), set(room.JET_PICTURES))
        for t in payloads.STATIONS:
            for name in payloads.loadouts(t):
                row = payloads.station_list(t, name)
                self.assertLessEqual(len(row), room.STATIONS)
                self.assertNotIn("Unknown store", [s for _, _, s, _ in row], (t, name))
                used = [p for _, _, s, _ in row if (p := payloads.picture(s))]
                self.assertTrue(all(used.count(p) <= copies[p] for p in used), (t, name, used))
                lines = [s for _, _, s, _ in row if s]
                self.assertLessEqual(5 + room.STATION_LINES + len(set(lines)), room.BODY)
                on = {k for k, v in payloads._catalog()[t][name]["pylons"].items() if v != "<CLEAN>"}
                self.assertEqual(len(lines), len(on), (t, name))       # none on a station we don't show

    def test_everything_that_fits_a_station(self):
        """All DCS allows on the players' jets: named, with a picture there are enough copies of, by kind, and on the board."""
        text = (ROOT / "lua/room/campaign_room_pool.lua").read_text()
        table = text[text.index("CAMPAIGN_ROOM_STORES = {"):]
        copies = {k: int(n) for k, n in re.findall(r'\["([^"]+)"\] = (\d+)', table[:table.index("\n}")])}
        for t, row in payloads.STATIONS.items():
            can = {}
            for n, _ in row:
                ids = [c for c in payloads.allowed(t, str(n)) if c != "<CLEAN>"]
                self.assertTrue(all(payloads.store_name(c) for c in ids), (t, n))
                for p in {payloads.picture(payloads.store_label(payloads.store_name(c))[0]) for c in ids}:
                    can[p] = can.get(p, 0) + 1
                self.assertEqual(len({payloads.store_name(c) for c in ids}), sum((len(x) if isinstance(x, list) else x) for x in payloads.options(t, str(n), {})))
            self.assertTrue(all(copies[p] >= k for p, k in can.items()), (t, can))
            f = SimpleNamespace(loadout=payloads.loadouts(t)[0], pylons=None)
            for n, _ in row:                                         # every page of every list
                for k in ["", *payloads.KIND_NAMES]:
                    for page in range(4):
                        lines = []
                        room._menu(SimpleNamespace(type_of=lambda _: t), f, (str(n), k, page), lambda *a: lines.append(a[0]))
                        self.assertLessEqual(4 + room.STATION_LINES + len(lines), room.BODY)
                        self.assertTrue(all(len(x) <= room.CHARS - 2 for x in lines), lines)
            for name in payloads.loadouts(t):
                self.assertEqual(payloads.conflicts(t, payloads.pylons_of(t, name)), set(), (t, name))   # DCS's own go together

    def test_stores_that_cannot_go_together(self):
        pod, tgp = "{A111396E-D3E8-4b9c-8AC9-2432489304D5}", "{AAQ-28_LEFT}"      # the Hornet's: one targeting pod at a time
        self.assertIn(pod, payloads.options("FA-18C_hornet", "5", {})[0])
        ids, blocked = payloads.options("FA-18C_hornet", "5", {"4": tgp})
        self.assertNotIn(pod, ids)
        self.assertEqual(blocked, 1)

    def test_a_stores_name(self):
        for dcs, want in {"BRU-42 - 3 x Mk-82 - 500lb GP Bomb LD": ("Mk-82", 3), "GBU-12 * 4": ("GBU-12", 4),
                          "CBU-97 - 10 x SFW Cluster Bomb": ("CBU-97", 1), "Fuel tank 370 gal": ("Fuel tank, 370 gal", 1),
                          "LAU-131 - 7 x UnGd Rkts, 70 mm Hydra 70 M151 HE": ("LAU-131 rockets, M151 HE", 1),
                          "LAU-115: 2 x LAU-127 - 2 x AIM-120C AMRAAM - Active Radar AAM": ("AIM-120C", 2),
                          "AN/AAQ-28 LITENING - Targeting Pod": ("AAQ-28 LITENING", 1)}.items():
            self.assertEqual(payloads.store_label(dcs), want)

    def test_what_a_package_is_for(self):
        w = self.w
        w.unit("tanks", Side.RED, 0, 5 * K, {"T-72B": 20}, GroundRole.ARMOR)
        f = w.flight("uzi", "blue_sq", FlightState.PLANNED, player=True)
        aim = w.flight("overlord", "blue_sq", FlightState.ENROUTE, Pos(0, 0), mission="AWACS")
        pic, _ = picture(w)
        pkg = w.state.packages["p_uzi"]
        for mission, action, target, want in (
                ("CAS", "CAS", "east_town", "Close air support at East Town"), ("CAP", "ORBIT", "front", "Combat air patrol over the front"),
                ("CAP", "ORBIT", "support_cover", "Cover the tankers and AWACS"), ("ESCORT", "ORBIT", f"escort_{aim.id}", "Escort OVERLORD"),
                ("BAI", "CAS", "tanks", "Attack enemy armour near East Town")):
            f.mission, pkg.target_id = mission, target
            f.waypoints = [Waypoint(Pos(0, 10 * K), 7000, action=action)]
            self.assertEqual(room.objective(pic, pkg), want)

    def test_waypoints_are_on_the_map_not_the_board(self):
        w = self.w
        f = w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        f.waypoints = [Waypoint(Pos(i * K, -20 * K), 7000) for i in range(15)]
        f.player_seats = {1: "me"}
        text = live_picture(*picture(w, me="me"), self.view, board=FLIGHT)["text"]
        self.assertLessEqual(len(text), room.LINES)
        self.assertFalse(any("WP" in t or t.startswith("1 ") for t in text), text)

    def test_who_is_in_a_flight(self):
        w = self.w
        for fid in ("uzi", "colt"):
            f = w.flight(fid, "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
            f.package_id = "p_uzi"
        w.state.packages["p_uzi"].flight_ids = ["uzi", "colt"]
        w.state.flights["colt"].player_seats = {1: "a", 2: "b"}
        w.state.flights["uzi"].player_seats = {1: None, 2: "me"}
        pic, spec = picture(w, me="me")
        pic.pilots = {"a": "Tex", "b": "Ace", "me": "Joe"}
        live = live_picture(pic, spec, self.view, board=FLIGHT)
        self.assertEqual((live["sub"], [s.get("k") for s in live["subs"]]), (1, [None, "sub:yours", "sub:loadout"]))
        text = live["text"][live["text"].index("Flights:") + 1:]
        self.assertEqual(text[:6], ["  UZI - CAP - F/A-18C  > Leave", "    UZI-1 (AI)", "    UZI-2 Joe", text[3], "    COLT-1 Tex", "    COLT-2 Ace"])
        self.assertTrue(text[3].startswith("  COLT - CAP - F/A-18C"))
        yours = live_picture(pic, spec, self.view, picked="colt", board=YOURS)
        self.assertEqual(yours["text"][2:5], ["UZI - CAP - F/A-18C", "  UZI-1 free", "  UZI-2 Joe"])
        self.assertIn({"at": 5, "c": room.OWN}, yours["buttons"])
        w.state.flights["uzi"].player_seats = {}
        self.assertTrue(any("not in a flight" in t for t in live_picture(*picture(w, me="me"), self.view, board=YOURS)["text"]))
        self.assertNotIn("sub", live_picture(pic, spec, self.view))      # only on that tab

    def test_what_the_details_are_of(self):
        w = self.w
        for fid in ("uzi", "colt", "ford"):
            w.flight(fid, "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        st = w.state
        st.flights["colt"].package_id = "p_uzi"
        st.packages["p_uzi"].flight_ids = ["uzi", "colt"]
        pic, spec = picture(w, me="me")
        of = lambda pick=None, mine=None, **b: getattr(room.details_flight(
            pic, room.Board("details", **b), st.flights.get(pick), st.flights.get(mine)), "id", None)
        self.assertEqual(of(), None)
        self.assertEqual(of(open="p_uzi"), "uzi")                      # a package that's been opened is selected
        self.assertEqual(of(open="p_uzi", mine="colt"), "colt")
        self.assertEqual(of(open="p_uzi", mine="ford"), "uzi")
        self.assertEqual(of(open="p_uzi", pick="colt"), "colt")
        self.assertEqual(of(open="none", mine="ford"), "ford")
        self.assertEqual(of(open="p_uzi", mine="ford", sub="yours"), "ford")
        self.assertIn("Select a package on the PACKAGES tab", live_picture(pic, spec, self.view, board=FLIGHT)["text"])
        live = live_picture(pic, spec, self.view, board=room.Board("details", open="p_uzi"))
        self.assertTrue(any(t.startswith("Package:") for t in live["text"]))

    def test_the_support_that_is_up_with_the_flight(self):
        w = self.w
        st, h = w.state, 3600
        f = w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=st.clock + h, player=True)
        f.waypoints = [Waypoint(Pos(0, 0), 7000, action="CAS")]
        text = lambda: live_picture(*picture(w), self.view, board=room.Board("details", open="p_uzi"))["text"]
        t = text()
        self.assertEqual(t[t.index("Support:") + 1], "  None on station")

        def up(fid, sq, mission, kind, t0, hours):
            st.squadrons[sq] = Squadron(sq, Side.BLUE, sq, "E-3A" if mission == "AWACS" else "KC135MPRS", "blue_ab", {mission}, 3, 0, 3, False)
            x = w.flight(fid, sq, FlightState.PLANNED, takeoff=t0, mission=mission, aircraft=1)
            x.waypoints = [Waypoint(Pos(0, -45 * K), 6400, action="ORBIT", params={
                "duration_s": hours * h, "support": f"{mission} {kind or ''}".strip(), "from": t0, "until": t0 + hours * h, "kind": kind, "freq_mhz": 251.0,
                "tacan": None if mission == "AWACS" else [42, "Y"], "race_to": {"x": 50 * K, "y": -45 * K}})]
        up("awacs", "s1", "AWACS", None, st.clock, 9)
        up("basket", "s2", "TANKER", "basket", st.clock, 9)
        up("boom", "s3", "TANKER", "boom", st.clock, 9)             # a Hornet can't use it
        up("gone", "s4", "TANKER", "basket", st.clock - 3 * h, 2)   # home before it takes off
        t = text()
        got = t[t.index("Support:") + 1:]
        self.assertEqual([x.split()[0] for x in got], ["AWACS", "BASKET"], got)
        self.assertTrue(got[1].startswith("  BASKET basket tanker: 251.000, TACAN 42Y, FL"), got)
        up("basket", "s2", "TANKER", "basket", st.clock + h + 60, 9)
        self.assertRegex(text()[-1], r"BASKET .*, from \d\d:\d\d$")

    def test_the_clock_is_first_on_every_tab(self):
        pic, spec = picture(self.w)
        over, _ = picture(self.w)
        over.ended = ["Blue has won", "All taken"]
        spec2 = over.build()
        for tab in room.TABS:
            for p, s in ((pic, spec), (over, spec2)):
                self.assertRegex(live_picture(p, s, self.view, board=room.Board(tab))["text"][0], r"^Day \d+  \d\d:\d\d:\d\d$")
            self.assertIn("BLUE HAS WON", live_picture(over, spec2, self.view, board=room.Board(tab))["text"])

    def test_the_scale_bar_is_as_long_as_it_says(self):
        for tall in (100, 140, 240):
            view = View(Pos(0, 0), tall * NM)
            s = static_picture(picture(self.w)[0], view, None)
            for zoom, z in enumerate(s["zooms"]):
                at = view.at_zoom(zoom)
                nm, bar = int(z["bar"]["t"].removesuffix(" nm")), z["top"][1]["v"]
                self.assertAlmostEqual(bar[2] - bar[0], at(0, nm * NM)[0] - at(0, 0)[0], places=3)
                self.assertGreater(bar[2] - bar[0], 0.1)

    def test_air_defence_rings(self):
        w = self.w
        view = View(Pos(0, 0), 100 * NM)
        w.unit("sa2", Side.RED, 0, 40 * K, {"S_75M_Volhov": 6, "SNR_75V": 1}, GroundRole.SAM)
        w.unit("sa6", Side.RED, 20 * K, 30 * K, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        f = w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        f.waypoints = [Waypoint(Pos(0, -20 * K), 7000), Waypoint(Pos(20 * K, 30 * K), 7000, action="CAS")]
        slots = {}
        for me, n in ((None, 1), ("me", 2)):   # the long range one always, the other when it's on your route
            f.player_seats = {1: me} if me else {}
            pic, spec = picture(w, me=me)
            numbers = room.ring_slots(spec, view, slots)
            self.assertEqual(numbers, [1, 2])         # both drawn at once: the page isn't drawn again when you join
            s = static_picture(pic, view, None, spec, slots)
            live = live_picture(pic, spec, view, "", slots, [z["names"] for z in s["zooms"]])
            self.assertEqual(len(live["rings"]), n)
            if LUAJIT:
                bare = {**live, "rings": []}
                red = lambda m: sum(ln.startswith("TRI 200 70 50 ") for ln in run_screen({"static": s, "live": m}))
                self.assertEqual(red(bare), 0)
                self.assertGreater(red(live), 40 * n)

    def test_a_track_and_a_route_only_once_clicked(self):
        """2026-12-26: "it should not show the flight paths of support assets all the time"."""
        w = self.w
        f = w.flight("tex", "blue_sq", FlightState.ENROUTE, Pos(10 * K, -30 * K), mission="TANKER")
        f.waypoints = [Waypoint(Pos(20 * K, -20 * K), 7000, action="ORBIT", params={"race_to": {"x": 20 * K, "y": 20 * K}})]
        g = w.flight("cap", "blue_sq", FlightState.ENROUTE, Pos(10.2 * K, -30 * K))
        pic, spec = picture(w)
        live = live_picture(pic, spec, self.view)
        self.assertNotIn("route", live["symbols"])
        cell = next(iter(room.cells(*self.view(f.pos.x, f.pos.y))))
        at = lambda live: next((c["k"] for c in live["cells"] if c["at"] == cell), None)
        self.assertEqual(at(live), "pick:tex")
        live = live_picture(pic, spec, self.view, picked="tex", board=FLIGHT)
        self.assertGreater(len(live["symbols"]["route"]), 20)
        self.assertTrue(any(t.startswith("  TEX - TANKER - ") for t in live_picture(pic, spec, self.view, picked="tex", board=FLIGHT)["text"]))
        self.assertEqual(at(live), "pick:cap")         # two in one place: a click each, then none
        self.assertEqual(at(live_picture(pic, spec, self.view, picked="cap")), "pick:none")
        g.state = FlightState.LANDED
        pic, spec = picture(w)
        self.assertNotIn("route", live_picture(pic, spec, self.view, picked="cap")["symbols"])

    def test_everything_moves_with_the_zoom(self):
        """What's drawn as the room loads (enlarged and moved by the screen) and what the server places meet at every zoom."""
        w = self.w
        w.flight("uzi", "blue_sq", FlightState.ENROUTE, Pos(40 * K, 30 * K))
        pic, spec = picture(w)
        for zoom, f in enumerate(room.ZOOMS):
            for center in (None, Pos(40 * K, 30 * K), Pos(900 * K, -900 * K)):
                live = live_picture(pic, spec, self.view, zoom=zoom, center=center)
                shown = self.view.at_zoom(zoom, center)
                for x, y in ((40 * K, 30 * K), (-10 * K, 5 * K)):
                    u, v = self.view(x, y)
                    for a, b, p in zip(shown(x, y), (u, v), live["pan"]):
                        self.assertAlmostEqual(a, b * f + p, places=3)
                self.assertLessEqual(abs(live["pan"][0]) + 0.9, 0.9 * f / room.ZOOMS[0] + 1e-3)   # never past what's drawn
        self.assertIn("air_blue", live_picture(pic, spec, self.view, zoom=3, center=Pos(40 * K, 30 * K))["symbols"])

    def test_one_line_while_the_mission_restarts(self):
        """2026-12-29: "Committing ..." with "Pontiac 6-1 has no jet in this mission" under it."""
        w = World()
        f = w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=3600, player=True)
        f.player_seats, f.committed, f.slots = {1: "abc"}, True, {}
        pic, spec = picture(w, me="abc")
        said = "The mission will restart in 15 seconds with player flights in it"
        def bottom(answer):
            lines = room.briefing(pic, spec, f, answer, YOURS, f"f:{f.id}")[0]
            return " ".join(x.strip() for x in lines[room.BODY:] if x.strip())
        self.assertEqual(bottom(said), said)
        self.assertIn("Waiting for the mission to restart", bottom(""))      # the answer's gone by then
        f.slots = {2: "9"}
        self.assertIn("no jet in this mission", bottom(""))

    def test_the_players_flight_is_briefed(self):
        w = self.w
        f = w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        f.player_seats = {1: "me"}
        pic, spec = picture(w, me="me")
        live = live_picture(pic, spec, self.view, board=FLIGHT)
        self.assertGreater(len(live["symbols"]["route"]), 2 * 5)
        self.assertLessEqual(len(live["symbols"]["route"]), 2 * room.ROUTE_DOTS)
        self.assertFalse(any("FLIGHT:" in t for t in live["text"]))
        self.assertEqual([(b["k"], live["text"][b["at"] - 1]) for b in live["buttons"]],
                         [("leave:f:uzi", "  UZI - CAP - F/A-18C  > Leave"), ("commit:f:uzi", "Commit UZI (restarts the mission)  T-1:00:00")])
        self.assertEqual((live["buttons"][-1]["at"], live["buttons"][-1]["c"]), (room.LINES, 3))   # the last line, in the middle
        self.assertTrue(all(len(t) <= room.CHARS for t in live["text"][1:]))
        base = w.theater.objectives[w.state.squadrons["blue_sq"].base_id].name
        self.assertTrue(re.fullmatch(r"Day \d+  \d\d:\d\d:\d\d", live["text"][0]), live["text"][0])
        self.assertEqual(live["text"][4], f"Departs 03:05 from {base}")
        self.assertTrue(live["text"][2].startswith("Package: CAP"), live["text"][2])
        self.assertEqual(live["text"][1], "")                        # its own tabs are there
        self.assertEqual(live["text"][room.BODY:room.BODY + 2], ["", ""])     # an answer's place
        self.assertFalse(any(t.startswith("Player flight") for t in live["text"]))
        self.assertEqual(sum("Takes off" in t or "Departs" in t for t in live["text"]), 1)
        self.assertLessEqual(len(live["text"]), room.LINES)
        pic, spec = picture(w)
        self.assertTrue(any(t.startswith("Select a package") for t in live_picture(pic, spec, self.view, board=FLIGHT)["text"]))

    @unittest.skipUnless(LUAJIT, "luajit not installed")
    def test_the_pointer_reaches_every_clickable_line(self):
        """2026-12-26: yellow, but no hand cursor: DCS's own reach is 2 m."""
        code = ("LockOn_Options = { script_path = arg[1] .. '/' }; class_type = { BTN = 1 }; devices = { PROJECTION_SCREEN = 2 }; "
                "elements = {}; dofile(arg[1] .. '/campaign_room_clicks.lua'); local n = 0; "
                "for name, e in pairs(elements) do n = n + 1; assert(#e.box_min_max == 6 and e.device == 2); if name:match('STATION') then assert(#e.action == 2 and e.action[1] == e.action[2] and #e.class == 2) end end; print(n, arm_length)")
        with tempfile.NamedTemporaryFile("w", suffix=".lua") as f:
            f.write(code)
            f.flush()
            out = subprocess.run([LUAJIT, f.name, str(ROOT / "lua/room")], capture_output=True, text=True, check=True).stdout
        n, reach = out.split()
        self.assertEqual(int(n), room.LINES + room.COLS * room.CELL_ROWS + len(room.TABS) + len(room.SUBS) + room.STATIONS)
        chair, (x, y, z) = (3.324, 1.161, 2.546), room_install.BOARD_AT   # its eye (Views.lua), and the board's far corners
        far = max(math.dist(chair, (x, y + dy, z + dz)) for dy in (-0.55, 0.55) for dz in (-0.66, 0.66))
        self.assertGreater(float(reach), far + 1)

    def test_flights_to_join_are_buttons_and_the_answer_moves_nothing(self):
        w = self.w
        w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        pic, spec = picture(w)
        live = live_picture(pic, spec, self.view, picked="uzi", board=FLIGHT)
        (b,) = live["buttons"]
        self.assertEqual(b["k"], "join:f:uzi")
        self.assertTrue(live["text"][b["at"] - 1].strip().startswith("UZI - "))
        told = live_picture(pic, spec, self.view, "You've left UZI. " * 20, picked="uzi", board=FLIGHT)
        self.assertEqual(told["text"][:len(live["text"])], live["text"])
        self.assertEqual(told["buttons"], live["buttons"])
        self.assertTrue(any("You've left UZI" in t for t in told["text"]))
        pic.flyable = set()   # without its module: shown, with why, and no button
        live = live_picture(pic, spec, self.view, picked="uzi", board=FLIGHT)
        self.assertEqual([b.get("k") for b in live["buttons"]], [None])      # only grey
        self.assertTrue(any("needs the" in t for t in live["text"]))

    def test_the_clickable_points_are_on_the_boards_lines(self):
        board = (ROOT / "lua/room/campaign_room_board.lua").read_text()
        self.assertIn("local W, H = 0.656, 0.545 ", board)
        self.assertIn("LEFT, TOP, LINE, SIZE = -W + 0.035, H - 0.136, 0.043, 0.031", board)
        self.assertEqual((room_install.BOARD_LINES, room_install.BOARD_LINE), (room.LINES, 0.043))
        self.assertAlmostEqual(room_install.BOARD_TOP, 0.545 - 0.136)

    def test_a_number_is_not_left_on_a_line_of_its_own(self):
        for n in range(1, 60):
            lines = room.wrap("x" * n + " objectives, Syria 140", " ")
            self.assertFalse([ln for ln in lines if ln.strip().isdigit()], lines)
            self.assertTrue(all(len(ln) <= room.CHARS for ln in lines))
            self.assertIn("Syria 140", " ".join(ln.strip() for ln in lines))

    def test_no_more_than_the_screen_has(self):
        for i in range(80):
            self.w.unit(f"u{i}", Side.BLUE, i * 500, -5 * K, {"M-2 Bradley": 12}, GroundRole.MECH)
        pic, spec = picture(self.w)
        self.assertEqual(len(live_picture(pic, spec, self.view)["symbols"]["ground_blue"]), 2 * room.POOL["ground_blue"])

    def test_the_screens_pools_are_the_servers(self):
        text = (ROOT / "lua/room/campaign_room_pool.lua").read_text()
        self.assertEqual({k: int(n) for k, n in re.findall(r'kind = "(\w+)", n = (\d+)', text)}, room.POOL)
        self.assertIn(f"CAMPAIGN_ROOM_LABELS = {room.LABELS}\n", text)
        self.assertIn(f"CAMPAIGN_ROOM_LINES = {room.LINES}\n", text)
        self.assertIn(f"CAMPAIGN_ROOM_RINGS = {room.RINGS}\n", text)
        self.assertRegex(text, rf"CAMPAIGN_ROOM_TABS = {len(room.TABS)} ")
        tab = {k: float(v) for k, v in re.findall(r"(\w+) = (-?[\d.]+)", re.search(r"CAMPAIGN_ROOM_TAB = \{(.*)\}", text).group(1))}
        self.assertEqual((tab["u"], tab["v"], tab["step"], len(room.TABS)), (*room_install.TAB_AT, room_install.TAB_STEP, room_install.TABS))
        self.assertEqual(room_install.BOARD_LINES, room.LINES)
        own = {k: float(v) for k, v in re.findall(r"(\w+) = (-?[\d.]+)", re.search(r"CAMPAIGN_ROOM_SUB = \{(.*)\}", text).group(1))}
        self.assertRegex(text, rf"CAMPAIGN_ROOM_SUBS = {len(room.SUBS)} ")
        self.assertEqual((own["u"], own["v"], own["step"], len(room.SUBS)), (*room_install.SUB_AT, room_install.SUB_STEP, room_install.SUBS))
        self.assertLess(own["v"] + own["h"] / 2, tab["v"] - tab["h"] / 2)          # between the tabs and the third line
        self.assertGreater(own["v"] - own["h"] / 2, room_install.BOARD_TOP - 1.5 * room_install.BOARD_LINE)
        self.assertGreater(tab["v"] - tab["h"] / 2, room_install.BOARD_TOP - room_install.BOARD_LINE / 2)   # clear of the line under them
        self.assertLess(tab["v"] + tab["h"] / 2, tab["clock"] - 0.031 / 2 + 1e-9)          # and of the clock over them
        self.assertEqual(tab["clock"], room_install.CLOCK_V)
        self.assertLess(tab["clock"] + 0.031 / 2, 0.545)
        self.assertRegex(text, rf"CAMPAIGN_ROOM_CELL = {room.CELL} ")
        self.assertRegex(text, rf"CAMPAIGN_ROOM_CELLS = {room.COLS * room.CELL_ROWS} ")
        self.assertEqual(re.findall(r'"(\w+)"', re.search(r"CAMPAIGN_ROOM_BUTTONS = \{(.*)\}", text).group(1)),
                         [k.partition(":")[2] for k, _ in room.MAP_BUTTONS])
        self.assertEqual((room_install.MAP_CELL, room_install.MAP_COLS, room_install.MAP_ROWS), (room.CELL, room.COLS, room.CELL_ROWS))

    def test_a_cell_is_where_its_point_is(self):
        """The points in the 3D model (seen from the chairs, right is towards smaller z) and the cells the server names."""
        at = dict(room_install.points())
        for u, v in ((-0.87, 0.57), (0.87, -0.57), (0.03, 0.03), (-0.4, 0.2)):
            (n,) = room.cells(u, v)
            _, y, z = at[f"CAMPAIGN_MAP_{n}"]
            self.assertLessEqual(abs(y - 1.62 - v), room.CELL / 2 + 1e-9)
            self.assertLessEqual(abs(2.65 - z - u), room.CELL / 2 + 1e-9)


class RoomEngine(FakeEngine):
    def __init__(self, w):
        super().__init__(w)
        self.w = w
        self.settings.server.briefing_room = True
        self.scenario = None
        self.now = 0.0
        self.roster.clock = lambda: self.now
        self.session = SimpleNamespace(rides=SimpleNamespace(slot_of={}))

    players: list = []

    async def hooks_call(self, op, data):
        if op == "players":
            return self.players
        if op == "force_slot":
            self.players = [{"id": data["player_id"], "side": 2, "slot": data["slot"]}]
        return await super().hooks_call(op, data)

    def rpcs(self):
        return [d["args"][0] for _, op, d in self.calls if op == "client_rpc" and d["method"] == "campaignRoom"]


class RoomTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.e = RoomEngine(World())
        self.r = BriefingRoom(self.e)
        self.r.geography = Geography()
        self.hello(room.ROOM_VERSION)
        self.r.on_mission({"Briefing room": [{"id": "44", "skill": "Client"}]})

    def hello(self, version):
        from campaign.roster import Viewer
        self.e.roster.viewers[7] = Viewer(7, version=version)
        self.e.roster.ucids[7] = "abc"

    async def test_sent_often_only_to_those_inside(self):
        await self.r.tick()
        self.assertIn("static", self.e.rpcs()[0])
        self.e.now = 5
        await self.r.tick()
        self.assertEqual(len(self.e.rpcs()), 1)          # outside: every 30 s
        self.r.on_player({"kind": "player_slot", "player_id": 7, "slot": "44_3"})   # any seat
        await self.r.tick()
        self.e.now = 8
        await self.r.tick()
        self.assertEqual(len(self.e.rpcs()), 3)
        self.assertNotIn("static", self.e.rpcs()[-1])    # as before: not again
        self.e.now = 10.9
        await self.r.tick()                              # a tick a hair early isn't missed
        self.assertEqual(len(self.e.rpcs()), 4)
        self.assertRegex(self.e.rpcs()[-1]["live"]["text"][0], r"^Day \d+  \d\d:\d\d:\d\d")   # to the second
        self.e.state.objectives["east_town"].owner = Side.BLUE
        self.e.now = 14
        await self.r.tick()
        self.assertIn("static", self.e.rpcs()[-1])       # the front has moved
        self.r.on_player({"kind": "player_slot", "player_id": 7, "slot": "12"})
        self.assertEqual(self.r.inside, set())

    async def test_in_once_their_pc_has_the_map(self):
        """2026-12-31, a remote player: the map never came, the room loaded without it, and nothing said so."""
        with mock.patch.object(room, "MAP_WAIT_S", 5.0):
            going = asyncio.ensure_future(self.r.enter(7))
            await asyncio.sleep(0.15)
            self.assertIn("static", self.e.rpcs()[0])
            self.assertNotIn("force_slot", [op for _, op, _ in self.e.calls])
            self.r.on_player({"kind": "client_web", "player_id": 7, "stage": "room", "detail": "map"})
            await asyncio.wait_for(going, 2)
        self.assertIn("force_slot", [op for _, op, _ in self.e.calls])
        await self.r.send(7)
        self.assertNotIn("static", self.e.rpcs()[-1])
        # one whose PC doesn't say: in all the same, logged, and the map sent again
        self.r.has_map.clear()
        self.r.inside.clear()
        self.e.players = []
        with self.assertLogs("campaign", "WARNING") as logs:
            await self.r.enter(7)
        self.assertIn("hasn't said it has the map", "".join(logs.output))
        await self.r.send(7)
        self.assertIn("static", self.e.rpcs()[-1])

    async def test_a_click_on_the_board(self):
        w = self.e.w
        f = w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        self.e.roster.session = self.e.session
        self.e.session.room = self.r
        async def nothing():
            pass
        self.e.session.seats_changed = nothing
        click = {"kind": "client_click", "player_id": 7, "ucid": "abc", "name": "Tex", "key": "room:join:f:uzi"}
        async def go():
            self.r.on_player(click)
            while self.e.tasks:
                t, self.e.tasks = self.e.tasks, []
                await asyncio.gather(*t)
        await go()
        self.assertEqual(f.player_seats, {})   # not in the room
        self.r.on_player({"kind": "player_slot", "player_id": 7, "slot": "44"})
        self.r.tab[7] = "details"              # where the button is
        await go()
        self.assertEqual(f.player_seats, {1: "abc"})
        live = self.e.rpcs()[-1]["live"]       # the board at once
        self.assertFalse(any("You're UZI-1" in t for t in live["text"]), live["text"])     # it shows who's in it
        self.assertIn("commit:f:uzi", [b.get("k") for b in live["buttons"]])
        self.assertEqual((live["sub"], live["text"][3]), (2, "  UZI-1 Tex"))     # to YOUR FLIGHT, by itself
        self.r.sub[7] = "overview"
        click["key"] = "room:join:f:nonsense"      # no seat: they stay where they were
        await go()
        self.assertEqual(self.r.sub[7], "overview")
        self.assertTrue(self.r.answered(7))        # why not
        self.e.now += room.ANSWER_S + 1
        self.assertEqual(self.r.answered(7), "")
        f.pylons = None
        await self.r.look(7, "pick", "uzi")
        self.r.menu[7] = ("2", "", 0)
        await self.r.look(7, "pick", "uzi")        # another flight clicked: nothing of the last one's listed
        self.assertNotIn(7, self.r.menu)
        click["key"] = "room:nonsense:8"
        self.r.on_player(click)
        self.assertEqual(self.e.tasks, [])     # only the board's own buttons

    async def test_changing_the_loadout(self):
        w, r = self.e.w, self.r
        f = w.flight("rearm", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        f.loadout = "AIM-9X*2, AIM-120C-5*1, AGM-154A*4, ATFLIR, FUEL"
        planned = payloads.pylons_of("FA-18C_hornet", f.loadout)
        f.player_seats = {1: "abc", 2: None}
        r.on_player({"kind": "player_slot", "player_id": 7, "slot": "44"})
        r.tab[7], r.sub[7], r.picked[7] = "details", "loadout", "rearm"

        async def click(key):
            """Its board after: text, and the keys of its lines."""
            r.on_player({"kind": "client_click", "player_id": 7, "key": f"room:{key}"})
            tasks, self.e.tasks = self.e.tasks, []
            await asyncio.gather(*tasks)
            live = self.e.rpcs()[-1]["live"]
            keys = [b.get("k", "") for b in live["buttons"]]
            self.assertFalse([k for k in keys + [s.get("k", "") for s in live["stations"]] if re.search(r"\s", k)])   # the client passes none on
            return [t.replace("\xa0", " ").strip() for t in live["text"]], keys
        text, keys = await click("stn:2")
        self.assertIn("Guided bombs...", text)
        self.assertIn("load:2.", keys)                                    # Empty
        text, keys = await click(f"kind:{payloads.KIND_NAMES.index('Guided bombs')}")
        at = next(i for i, x in enumerate(text) if x.startswith("GBU-12"))
        key = next(k for k in keys if k.startswith("load:2.") and payloads.allowed("FA-18C_hornet", "2")[int(k[7:])] == next(
            c for c in payloads.options("FA-18C_hornet", "2", planned)[0] if payloads.store_name(c)[:room.CHARS - 4] == text[at]))
        text, _ = await click(key)
        self.assertEqual(payloads.store_label(payloads.store_name(f.pylons["2"]))[0], "GBU-12")
        self.assertEqual({k: v for k, v in f.pylons.items() if k != "2"}, {k: v for k, v in planned.items() if k != "2"})
        self.assertIn("Changed by its lead", text)
        self.assertEqual(payloads._catalog()["FA-18C_hornet"][f.loadout]["pylons"], planned)     # the stock one as it was
        changed = dict(f.pylons)
        for bad in ("load:2.9999", "load:2.x", "load:10.0", "load:99.1", "load:", "stn:99", "kind:77", "page:-1"):
            await click(bad)
            self.assertEqual(f.pylons, changed, bad)
        await click("load:2.")
        self.assertNotIn("2", f.pylons)
        text, _ = await click("stock:")
        self.assertIsNone(f.pylons)
        self.assertIn("Planned loadout", text)
        f.player_seats = {1: "someone", 2: "abc"}                         # not the first player in it
        await click(key)
        self.assertIsNone(f.pylons)
        f.player_seats = {1: None, 2: "abc"}                              # now they are
        await click(key)
        self.assertIsNotNone(f.pylons)
        f.committed = True
        await click("stock:")
        self.assertIsNotNone(f.pylons)
        f.committed = False
        seats.leave_seat(f, 2)                                            # nobody's any more
        self.assertIsNone(f.pylons)

    async def test_ones_own_tab_and_what_is_new_on_the_other(self):
        self.r.on_player({"kind": "player_slot", "player_id": 7, "slot": "44"})
        def news(text):
            self.e.messages._log(Message(Precedence.ROUTINE, Station.WING, text))
        news("East town has fallen")

        async def tabs(key=None):
            if key:
                self.r.on_player({"kind": "client_click", "player_id": 7, "key": f"room:{key}"})
                tasks, self.e.tasks = self.e.tasks, []
                await asyncio.gather(*tasks)
            else:
                await self.r.send(7)
            live = self.e.rpcs()[-1]["live"]
            return live["tab"], live["tabs"][0]["t"], live["text"]
        n, name, text = await tabs()              # open to start with
        self.assertEqual((n, name), (1, "NEWS"))
        self.assertTrue(any("East town has fallen" in t for t in text))
        news("A bridge is down")           # read as it comes, with the tab open
        await tabs()
        self.assertEqual((await tabs("tab:packages"))[:2], (2, "NEWS"))
        news("Another")
        self.assertEqual((await tabs())[:2], (2, "NEWS (1)"))
        self.assertEqual((await tabs("tab:nonsense"))[0], 2)

    async def test_the_campaign_log(self):
        """The history, the records and the debriefs, in windows of their own, from the utility tab."""
        page = lambda title: SimpleNamespace(page=lambda *a, **kw: {"title": title})
        roster = self.e.roster
        roster.history, roster.records = page("history"), page("records")
        roster.debriefs = SimpleNamespace(page=lambda *a: {"title": "filed"}, waiting=lambda ucid: [1, 2],
                                          form=lambda ucid: {"id": "x"})
        roster.session, self.e.session.room = self.e.session, self.r
        self.hello(room.ROOM_VERSION)
        self.r.on_player({"kind": "player_slot", "player_id": 7, "slot": "44"})

        async def click(key):
            self.r.on_player({"kind": "client_click", "player_id": 7, "key": f"room:{key}"})
            tasks, self.e.tasks = self.e.tasks, []
            await asyncio.gather(*tasks)
            return [(d["method"], d["args"][0]) for _, op, d in self.e.calls if op == "client_rpc"][-1]
        method, message = await click("tab:utility")
        self.assertIn(("campaignDebrief", {"debrief": {"id": "x"}, "show": False}),      # as they came in
                      [(d["method"], d["args"][0]) for _, op, d in self.e.calls if op == "client_rpc"])
        self.assertIn("> File your debrief (2 waiting)", message["live"]["text"])
        for key, title in (("history", "history"), ("pilots", "records"), ("reports", "filed")):
            self.assertEqual(await click(f"log:{key}"), ("campaignWindow", {"title": title}))
        self.assertEqual(await click("log:debrief"), ("campaignDebrief", {"debrief": {"id": "x"}, "show": True}))
        roster.debriefs.waiting = lambda ucid: []
        self.assertIn("You have no debrief to file", (await click("log:debrief"))[1]["live"]["text"])
        self.assertIn("  No debrief to file", self.r.message(7)["live"]["text"])

    async def test_told_why_theres_no_room(self):
        async def said(detail):
            self.r.on_player({"kind": "client_web", "player_id": 7, "stage": "room", "detail": detail})
            tasks, self.e.tasks = self.e.tasks, []
            await asyncio.gather(*tasks)
            return [d["args"][0]["text"] for _, op, d in self.e.calls if op == "client_rpc" and d["method"] == "campaignNotice"][-1]
        self.assertIn("tools/room_install.py", await said("no room"))     # it's this PC
        self.assertIn("-room", await said("spectating"))
        self.r.slot = None
        self.assertIsNone(self.r.for_mission("Caucasus"))
        self.assertIn("no spot for it on Caucasus", await said("no room"))

    async def test_the_utility_tab(self):
        """2026-12-29: no way to speed the war up from the room, with a flight 45 minutes off."""
        class Time:   # the Engine's side
            speed, why = 1, ""

            def speeds(self):
                return [1, 2, 4, 8, 16]

            def speed_block(self):
                return self.why

            def set_speed(self, n, who=""):
                if self.why and n > 1:
                    return f"The war stays at real time: {self.why}"
                self.speed = n
                return f"War at {n}x ({who})"
        roster = self.e.roster
        tc = Time()
        roster.time_control, roster.god_toggle, roster.session = tc, True, self.e.session
        self.e.session.room = self.r
        self.hello(room.ROOM_VERSION)
        for pid in (7, 8):
            roster.viewers[pid] = roster.viewers[7]
            self.r.on_player({"kind": "player_slot", "player_id": pid, "slot": "44"})
        async def click(key):
            self.r.on_player({"kind": "client_click", "player_id": 7, "ucid": "abc", "name": "Tex", "key": f"room:{key}"})
            while self.e.tasks:
                t, self.e.tasks = self.e.tasks, []
                await asyncio.gather(*t)
            return self.r.message(7)["live"]
        keys = lambda live: [b["k"] for b in live["buttons"] if "k" in b]
        live = await click("tab:utility")
        self.assertEqual((live["tab"], keys(live)), (5, ["speed:2", "speed:4", "speed:8", "speed:16", "god:switch", "log:history", "log:pilots", "log:reports"]))
        n = len(self.e.rpcs())
        live = await click("speed:16")
        self.assertEqual((tc.speed, len(self.e.rpcs()) - n), (16, 2))      # on everyone's board at once
        self.assertRegex(live["text"][0], r"^Day .*   WAR 16x$")
        self.assertIn("War at 16x (Tex)", live["text"])
        self.assertIn("speed:1", keys(live))
        live = await click("god:switch")
        self.assertTrue(roster.god_for(7))
        self.assertFalse(roster.god_for_ucid("another"))
        self.assertIn("> Turn it off", live["text"])
        tc.speed, tc.why, roster.god_toggle = 1, "Fly is open for Uzi", False
        live = self.r.message(7)["live"]
        self.assertEqual(keys(live), ["log:history", "log:pilots", "log:reports"])
        self.assertIn(" Real time for now: Fly is open for Uzi", live["text"])
        self.assertLessEqual(len(live["text"]), room.LINES)
        live = await click("speed:nonsense")
        self.assertEqual(tc.speed, 1)

    async def test_the_weather_tab(self):
        import datetime as dt
        from campaign.weather import CampaignWeather, climate_for
        w, roster = self.e.w, self.e.roster
        w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        self.r.on_player({"kind": "player_slot", "player_id": 7, "slot": "44"})
        self.r.tab[7] = "weather"
        base = w.state.squadrons["blue_sq"].base_id
        ab = w.theater.objectives[base].dcs_airbase or base
        self.e.airbases = {ab: {"name": ab, "runways": [{"name": "13-31", "length": 3000}]}}
        self.e.weather = {"preset": "", "visibility": 80000, "qnh": 760, "temperature": 24, "wind_ground": {"speed": 5, "dir": 130}}
        text = self.r.message(7)["live"]["text"]    # the mission's, with no campaign weather
        self.assertIn("NOW", text)
        self.assertTrue(any("QNH 29.92" in t for t in text), text)
        self.assertTrue(any(t.startswith(f" {w.theater.objectives[base].name}: 31, wind") for t in text), text)
        self.assertFalse(any("HOURS" in t for t in text))
        roster.wx = CampaignWeather(climate_for("Syria"), 3)
        roster.wx.set_epoch({"Year": 2016, "Month": 1, "Day": 10}, 0.0)
        roster.wx.advance(0.0, w.state.clock)
        text = self.r.message(7)["live"]["text"]
        self.assertIn("NEXT 12 HOURS", text)
        self.assertLessEqual(len(text), room.LINES)
        self.r.tab[7] = "details"
        text = self.r.message(7)["live"]["text"]
        self.assertFalse(any("visibility" in t.lower() or t.startswith("Later") for t in text), text)

    async def test_the_zoom_is_everyones_and_a_click_on_an_aircraft_ones_own(self):
        from campaign.roster import Viewer
        w = self.e.w
        w.flight("uzi", "blue_sq", FlightState.ENROUTE, Pos(10 * K, -30 * K))
        self.e.roster.viewers[8] = Viewer(8, version=room.ROOM_VERSION)
        for pid in (7, 8):
            self.r.on_player({"kind": "player_slot", "player_id": pid, "slot": "44"})
        await self.r.tick()

        async def click(key):
            self.e.calls.clear()
            self.r.on_player({"kind": "client_click", "player_id": 7, "key": f"room:{key}"})
            tasks, self.e.tasks = self.e.tasks, []
            await asyncio.gather(*tasks)
            return {d["player_id"]: d["args"][0]["live"] for _, op, d in self.e.calls if op == "client_rpc"}
        got = await click("zoom:in")
        self.assertEqual({p: m["zoom"] for p, m in got.items()}, {7: 3, 8: 3})
        got = await click("pick:uzi")
        self.assertEqual(set(got), {7})
        self.assertIn("route", got[7]["symbols"])
        self.assertEqual(got[7]["tab"], 3)      # to its details, by itself
        got = await click("zoom:in")            # on the one they've clicked
        self.assertEqual({p: m["zoom"] for p, m in got.items()}, {7: 4, 8: 4})
        u, v = got[8]["symbols"]["air_blue"]
        self.assertLess(math.hypot(u, v), 0.01)
        self.assertNotIn("route", got[8]["symbols"])
        self.assertEqual(got[8]["tab"], 1)
        self.assertNotEqual((await click("pan:left"))[8]["pan"], got[8]["pan"])
        for _ in range(9):
            got = await click("zoom:out")
        self.assertEqual((got[8]["zoom"], [abs(x) for x in got[8]["pan"]]), (1, [0, 0]))   # all there is
        self.assertEqual(await click("sub:nonsense"), {})
        self.assertEqual((await click("sub:yours"))[7]["sub"], 2)
        self.assertEqual((await click("pick:none"))[7]["tab"], 2)
        got = await click("pick:uzi")           # not left on YOUR FLIGHT: it isn't theirs
        self.assertEqual((got[7]["tab"], got[7]["sub"]), (3, 1))
        got = await click("tab:packages")
        self.assertEqual(got[7]["tab"], 2)      # and back
        self.assertNotIn("route", (await click("pick:none"))[7]["symbols"])
        await click("pick:uzi")
        await click("tab:packages")
        got = await click("pkg:p_uzi")          # its package: all alike
        self.assertNotIn("route", got[7]["symbols"])
        self.r.on_mission({"Briefing room": [{"id": "44"}]})
        self.assertEqual((self.r.zoom, self.r.center), (room.ZOOM_START, None))

    async def test_an_old_client_script_gets_nothing(self):
        self.hello(43)
        await self.r.tick()
        self.assertEqual(self.e.rpcs(), [])
        await self.r.enter(7)
        self.assertFalse(any(op == "force_slot" for _, op, _ in self.e.calls))

    async def test_walking_in(self):
        self.e.session.rides.slot_of[7] = "3"   # their jet in the mission before this one: no matter
        await self.r.enter(7)
        ops = [(op, d.get("slot") or d.get("method")) for _, op, d in self.e.calls]
        self.assertEqual(ops, [("client_rpc", "campaignRoom"), ("front_seat", None), ("force_slot", "44"), ("client_rpc", "campaignEnter")])
        self.e.calls.clear()
        self.e.players = [{"id": 7, "side": 2, "slot": "12"}]
        await self.r.enter(7)       # not out of a jet
        self.assertFalse(any(op == "force_slot" for _, op, _ in self.e.calls))

    def crew(self, server=None):
        """Players 7, 8 and 9 on a server whose DCS keeps multislot.lua's rule. ``server``: a dedicated one's own seat."""
        from campaign.roster import Viewer
        slots = {}
        for p in (7, 8, 9):
            self.e.roster.viewers[p], self.e.roster.ucids[p] = Viewer(p, version=room.ROOM_VERSION), f"u{p}"
        plain = FakeEngine.hooks_call

        def put(pid, slot):
            before, slots[pid] = slots.get(pid, ""), slot
            if before != slot:
                if "44" not in slots.values() and not (server and server["slot"] == "44"):
                    for p in [p for p, s in slots.items() if s.startswith("44_")]:
                        put(p, "")       # before the one who left is told of, as it may be
                self.r.on_player({"kind": "player_slot", "player_id": pid, "slot": slots[pid]})     # as it is by then

        async def hooks(op, data):
            if op == "players":
                return [{"id": p, "slot": s, "side": 2 if s else 0} for p, s in slots.items()]
            if op == "front_seat" and server is not None:
                step = data.get("step")
                if step:
                    server["steps"].append(step)
                if step == "take":
                    server.update(slot=data["slot"] if server["can"] else "", spawned=False)
                elif step == "spawn":
                    server["spawned"] = True
                return {"ready": True, "ok": server["can"], "slot": server["slot"], "spawned": server["spawned"]}
            if op == "force_slot":
                await asyncio.sleep(0)
                if data["slot"] and (data["slot"] in slots.values() or server and data["slot"] == server["slot"]):
                    return {"ok": False}
                put(data["player_id"], data["slot"])
            return await plain(self.e, op, data)
        self.e.hooks_call = hooks
        p = mock.patch.multiple(room, PUT_OUT_S=0.04, SEATED_S=0.001, FRONT_S=0.0, FRONT_SPAWN_S=0.0)
        p.start()
        self.addCleanup(p.stop)
        return slots, put

    async def settled(self):
        while self.e.tasks:
            t, self.e.tasks = self.e.tasks, []
            await asyncio.gather(*t)

    async def test_everyone_gets_a_seat(self):
        slots, put = self.crew()
        await asyncio.gather(*(self.r.enter(p) for p in (7, 8, 9)))          # all at once, as after a commit
        self.assertEqual(slots, {7: "44", 8: "44_7", 9: "44_8"})
        self.assertEqual(self.r.inside, {7, 8, 9})
        await asyncio.sleep(0.06)
        await self.r.leave(7)                     # Fly: DCS puts the other two out
        await self.settled()
        first = next(p for p in (8, 9) if slots[p] == "44")     # one of them has the first seat now, the other the one they had
        other = 17 - first
        self.assertEqual((slots[7], slots[other]), ("", f"44_{other - 1}"))
        self.assertEqual(self.r.inside, {8, 9})
        await self.r.enter(7)
        self.assertEqual(slots[7], f"44_{15 - int(slots[other][3:])}")
        await asyncio.sleep(0.06)
        put(other, "")                            # by themselves: they stay out
        await self.settled()
        self.assertEqual(slots[other], "")
        put(first, "")                            # the first seat's, from DCS's own slot list
        await self.settled()
        self.assertEqual(slots, {7: "44", first: "", other: ""})

    async def test_the_seat_asked_for(self):
        slots, put = self.crew()
        for p, seat in ((7, "44"), (8, "44_3"), (9, "44_7")):     # the first has to be taken; then it's theirs; taken
            self.r.on_player({"kind": "chat_command", "player_id": p, "text": "room 3"})
            await self.settled()
            self.assertEqual(slots[p], seat)

    async def test_not_put_back_for_ever(self):
        slots, put = self.crew()
        slots[8] = "44"
        sit = self.r.sit

        async def out_at_once(pid, slot):
            ok = await sit(pid, slot)
            put(pid, "")
            return ok
        self.r.sit = out_at_once
        with mock.patch.object(room, "SEATED_S", 0.0), self.assertLogs("campaign", "WARNING") as logs:
            await self.r.enter(7)
            await self.settled()
        self.assertIn("left out", "".join(logs.output))

    def test_which_seat(self):
        pick = BriefingRoom.pick_seat
        self.assertEqual((pick(set()), pick({1}), pick({1, 7, 5}), pick({1, 2}, before=5), pick({2}, before=5)), (1, 7, 8, 5, 1))
        self.assertEqual(pick(set(room.SEATS) - {room_install.PODIUM}), room_install.PODIUM)      # the podium last
        self.assertEqual((pick(set(), front=True), pick({6}, front=True), pick({6}, chosen=3, front=True), pick(set(), chosen=1, front=True)),
                         (room_install.SEAT, 7, 3, 6))
        self.assertIsNone(pick(set(room.SEATS)))
        self.assertEqual((pick(set(), chosen=3), pick({1}, chosen=3), pick({1, 3}, chosen=3)), (1, 3, 7))
        self.assertEqual(pick({1}, chosen=6), 7)      # the first's chair again
        self.assertEqual((set(room.SEATS), set(room.SERVER_SEATS)), ({*range(1, 26)} - {6}, {*range(2, 26)}))

    async def test_the_server_in_the_first_seat(self):
        server = {"slot": "", "spawned": False, "steps": [], "can": True}
        slots, put = self.crew(server)
        await asyncio.gather(*(self.r.enter(p) for p in (7, 8, 9)))
        self.assertEqual((slots, server["steps"]), ({7: "44_6", 8: "44_7", 9: "44_8"}, ["take", "spawn"]))      # once
        await self.r.leave(7)                     # Fly: nobody else is moved
        await self.settled()
        self.assertEqual(slots, {7: "", 8: "44_7", 9: "44_8"})
        put(8, "")                                # out by themselves, right after sitting down too
        await self.settled()
        self.assertEqual(slots[8], "")
        await self.r.enter(8, chosen=3)
        self.assertEqual(slots[8], "44_3")
        server.update(slot="", spawned=False)     # it has lost its seat: again, and the others too
        put(9, "")
        await self.settled()
        self.assertEqual((server["slot"], slots[8], slots[9]), ("44", "44_3", "44_8"))
        self.assertEqual(server["steps"], ["take", "spawn"] * 2)

    async def test_the_server_cant_have_the_first_seat(self):
        server = {"slot": "", "spawned": False, "steps": [], "can": False}
        slots, put = self.crew(server)
        with self.assertLogs("campaign", "WARNING"):
            await self.r.enter(7)
        await self.r.enter(8)
        self.assertEqual((slots, server["steps"]), ({7: "44", 8: "44_7"}, ["take"]))

    async def test_the_server_crashed_in_the_first_seat(self):
        server = {"slot": "", "spawned": False, "steps": [], "can": True}
        slots, put = self.crew(server)
        self.r.dcs_gone()                         # long before: an ordinary stop
        self.assertFalse(self.r.front_crashes)
        await self.r.front()
        with self.assertLogs("campaign", "ERROR"):
            self.r.dcs_gone()
        server.update(slot="", spawned=False, steps=[])
        self.r.on_mission({"Briefing room": [{"id": "44"}]})
        await self.r.enter(7)                     # a player has it, and DCS stays up
        self.assertEqual((slots, server["steps"]), ({7: "44"}, []))

    async def test_the_ground_under_it_is_logged_once(self):
        async def heights(pts):
            asked.append(pts)
            return {i: 700.0 + i / 10 for i, _ in enumerate(pts)}
        asked = []
        self.e.session.ground_heights = heights
        self.e.scenario = SimpleNamespace(theater=SimpleNamespace(map="Syria"))
        with self.assertLogs("campaign", "INFO") as logs:
            await self.r.enter(7)
            await self.r.enter(7)
        self.assertEqual(len(asked), 1)
        self.assertIn("the ground there 700.0 m, under its inside 700.1 to 700.6 m", "\n".join(logs.output))

    async def test_joining_blue_goes_to_the_room(self):
        asks = {"kind": "client_web", "player_id": 7, "stage": "room", "detail": "joined"}
        groups = {"Briefing room": [{"id": "44", "skill": "Client"}]}
        forced = lambda: [d["slot"] for _, op, d in self.e.calls if op == "force_slot"]

        async def settle():
            await asyncio.gather(*self.e.tasks)
            self.e.players = []     # and out of it again
        self.r.on_player(asks)
        await settle()
        self.assertEqual(forced(), ["44"])
        self.r.on_player({"kind": "mission_load", "stage": "begin"})   # the next mission: asked before its slots are known
        self.r.on_player(asks)
        await settle()
        self.assertEqual(forced(), ["44"])
        self.r.on_mission({"Briefing room": [{"id": "9"}]})
        await settle()
        self.assertEqual(forced(), ["44", "9"])
        f = self.e.w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=self.e.state.clock + 3600, player=True)
        f.committed, f.player_seats = True, {1: "abc"}
        self.e.session.rides.can_ride = lambda pid: True
        self.r.on_player(asks)            # an hour to go: the room to wait in
        await settle()
        self.assertEqual(forced(), ["44", "9", "9"])
        f.takeoff_time = self.e.state.clock + 60
        self.r.on_player(asks)            # Fly is open: the ride
        await settle()
        self.assertEqual(forced(), ["44", "9", "9"])
        self.r.on_mission({})             # a mission without the room
        self.r.on_player(asks)
        self.r.on_mission(groups)

    def test_the_room_is_not_in_the_war(self):
        me = {"type": room.ROOM_TYPE, "name": "Briefing room-1", "player": "Tim"}
        jet = {"type": "FA-18C_hornet", "name": "Uzi 4-1", "player": "Al"}
        self.assertEqual(BriefingRoom.strip({"players": [me, jet], "groups": []}), {"players": [jet], "groups": []})
        self.assertTrue(BriefingRoom.is_ours({"kind": "birth", "unit": me}))
        self.assertFalse(BriefingRoom.is_ours({"kind": "birth", "unit": jet}))
        self.assertFalse(BriefingRoom.is_ours({"kind": "menu_select", "key": "status"}))

    def test_only_where_it_can_be(self):
        self.assertTrue(server_config({"briefing_room": False, "map_live_s": 3}).briefing_room)   # no settings any more
        from campaign.settings import saved_games
        from tools.build_test_missions import SAVED_GAMES
        self.assertEqual(saved_games(server_config({})), SAVED_GAMES)
        self.assertEqual(saved_games(server_config({"saved_games": "/elsewhere/DCS"})), Path("/elsewhere/DCS"))
        self.e.settings.server.briefing_room = False
        self.assertIsNone(self.r.for_mission("Syria"))
        self.e.settings.server.briefing_room = True
        self.assertIsNone(self.r.for_mission("Caucasus"))   # no spot there yet




MODEL = (b"EDM\n" + room_install.NODES + b"nodes" + struct.pack("<24i", -1, *[0] * 23) + room_install.CONNECTORS + b"rest")
SCREEN = "{sx_l =  -0.78,\r\n sy_l =  1.62,\r\n sz_l =  2.65,\r\n ry_l =  180}"


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sg = Path(self.tmp.name)
        self.own = {}
        for rel, (needs, _) in room_install.CHANGES.items():
            (self.sg / rel).parent.mkdir(parents=True, exist_ok=True)
            self.own[rel] = f"-- the mod's\r\n{SCREEN if rel.name == 'device_init.lua' else needs}".encode()
        self.own[room_install.MODEL] = MODEL
        for rel, own in self.own.items():
            (self.sg / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.sg / rel).write_bytes(own)

    def files(self):
        return sorted(p.relative_to(self.sg) for p in self.sg.rglob("*") if p.is_file())

    def test_install_again_and_undo(self):
        room_install.install(self.sg, self.sg / "dcs")
        first = {f: (self.sg / f).read_bytes() for f in self.files()}
        room_install.install(self.sg, self.sg / "dcs")
        self.assertEqual({f: (self.sg / f).read_bytes() for f in self.files()}, first)
        for rel, own in self.own.items():
            if rel not in (*room_install.REPLACE, room_install.MODEL):
                self.assertTrue((self.sg / rel).read_bytes().startswith(own + b"\r\n" + room_install.MARK.encode()))
        self.assertIn(b"{1e12, 1e12, 1e12, 100}", (self.sg / room_install.MOD / "entry.lua").read_bytes())
        model = (self.sg / room_install.MODEL).read_bytes()
        self.assertEqual((model[:4], model[-4:], len(model)), (b"EDM\n", b"rest", len(MODEL) + 128 + sum(144 + 4 + 24 + len(n) for n, _ in room_install.points())))
        self.assertIn(struct.pack("<3I", 3, 329, 2 + len(room_install.points())), model)
        self.assertEqual(model.count(b"CAMPAIGN_LINE_"), 22)
        room_install.undo(self.sg)
        self.assertEqual({f: (self.sg / f).read_bytes() for f in self.files()}, self.own)

    def test_a_dedicated_server(self):
        devices, plugins = self.sg / room_install.DEVICES, self.sg / room_install.PLUGINS
        room_install.install(self.sg, self.sg / "dcs")
        self.assertFalse(plugins.exists())
        for server in (True, False):              # once one, it stays one
            room_install.install(self.sg, self.sg / "dcs", server)
            self.assertEqual(devices.read_text().split("\n")[-4:], [room_install.SERVER_MARK, "indicators = {}", "creators = {}", ""])
            self.assertEqual(plugins.read_text(), 'pluginsEnabled = \n{\n\t["VoiceChat"] = false,\n}\n')     # as it was tried in DCS
        room_install.undo(self.sg)
        self.assertEqual({f: (self.sg / f).read_bytes() for f in self.files()}, self.own)
        plugins.write_text('pluginsEnabled = \n{\n\t["VoiceChat"] = true,\n\t["Other"] = false,\n}\n')
        room_install.install(self.sg, self.sg / "dcs", True)
        self.assertEqual(plugins.read_text(), 'pluginsEnabled = \n{\n\t["VoiceChat"] = false,\n\t["Other"] = false,\n}\n')
        room_install.undo(self.sg)
        self.assertEqual(plugins.read_text(), 'pluginsEnabled = \n{\n\t["Other"] = false,\n}\n')

    def test_whose_folders(self):
        from tools.build_test_missions import SAVED_GAMES
        from tools.extract_payloads import DEFAULT_DCS as DCS_DIR
        config, a, b = self.sg / "campaign.toml", Path("/a"), Path("/b")
        self.assertEqual(room_install.folders(None, None, config), (SAVED_GAMES, DCS_DIR))       # no such file
        config.write_text('[server]\nsaved_games = "/x/Saved Games/DCS.server1"\n')
        self.assertEqual(room_install.folders(None, None, config), (Path("/x/Saved Games/DCS.server1"), DCS_DIR))
        config.write_text('[server]\nsaved_games = "/x/SG"\ndcs_dir = "/x/DCS"\n')
        self.assertEqual(room_install.folders(None, None, config), (Path("/x/SG"), Path("/x/DCS")))
        self.assertEqual(room_install.folders(a, None, config), (a, Path("/x/DCS")))
        config.write_text("[server\n")
        self.assertEqual(room_install.folders(a, b, config), (a, b))
        with self.assertRaises(SystemExit):
            room_install.folders(a, None, config)

    def test_after_the_probe(self):
        for rel, own in list(self.own.items())[:2]:   # the probe's changes in, the originals beside them
            shutil.copy(self.sg / rel, room_install.original(self.sg / rel))
            (self.sg / rel).write_bytes(own + b"\r\n-- Room probe (item 41)\r\n")
        room_install.install(self.sg, self.sg / "dcs")
        for rel, own in self.own.items():
            self.assertNotIn(b"Room probe", (self.sg / rel).read_bytes())
            self.assertEqual(room_install.original(self.sg / rel).read_bytes(), own)

    def test_another_version_is_left_alone(self):
        rel = list(self.own)[1]
        (self.sg / rel).write_bytes(b"something else")
        with self.assertRaises(SystemExit):
            room_install.install(self.sg, self.sg / "dcs")
        self.assertEqual(len(self.files()), len(self.own))   # nothing written


    @unittest.skipUnless(LUAJIT, "luajit not installed")
    def test_the_pilots_seat_is_a_chair_facing_the_screen(self):
        """The eye, the slide screen and the model are turned round together, and the first seat is a front-row chair."""
        room_install.install(self.sg, self.sg / "dcs")
        lua = """ViewSettings, SnapViews = {Cockpit = {}}, {}
        for s = 1, 25 do
          ViewSettings.Cockpit[s] = {CockpitLocalPointAzimuth = s > 1 and 180 or 0}
          SnapViews[s] = {[13] = {x_trans = s > 1 and 3.324 or 0.97, z_trans = s == 6 and 2.546 or 4.9}}
        end
        """ + room_install.VIEWS + """
        for _, s in ipairs({1, 25, 6}) do
          print(ViewSettings.Cockpit[s].CockpitLocalPointAzimuth, SnapViews[s][13].x_trans, SnapViews[s][13].z_trans)
        end"""
        out = subprocess.run([LUAJIT, "-e", lua], capture_output=True, text=True, check=True).stdout.split()
        chair, podium, again = ([float(v) for v in out[i:i + 3]] for i in (0, 3, 6))
        self.assertEqual(again, chair)        # the players' first with a server in the first seat
        m = struct.unpack("<5I16dI", room_install.TURNED)[5:21]
        turned = lambda x, z: (round(x * m[0] + m[12], 3), round(z * m[10] + m[14], 3))    # as DCS moves the model's points
        self.assertEqual((chair[0], tuple(chair[1:])), (0, turned(3.324, 2.546)))          # azimuth 0: looks along +x
        self.assertEqual((podium[0], tuple(podium[1:])), (180, turned(0.97, 4.9)))
        screen = (self.sg / room_install.SCRIPTS / "device_init.lua").read_text()
        num = lambda k: float(re.search(k + r"_l =\s+([-\d.]+)", screen).group(1))
        self.assertEqual((round(1 + num("sx"), 2), num("sz")), turned(0.22, 2.65))           # on the projector screen
        self.assertGreater(1 + num("sx"), chair[1])                                       # which is in front

    def test_what_an_earlier_version_changed_is_put_back(self):
        for rel in room_install.EARLIER:
            (self.sg / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.sg / rel).write_bytes(b"changed")
            room_install.original(self.sg / rel).write_bytes(b"theirs")
        room_install.install(self.sg, self.sg / "dcs")
        for rel in room_install.EARLIER:
            self.assertEqual((self.sg / rel).read_bytes(), b"theirs")
            self.assertFalse(room_install.original(self.sg / rel).exists())


def run_screen(message, client=ROOT / "lua/client/campaign_client.lua"):
    """What the room's screen shows for a campaignRoom message: tests/lua/test_room.lua's lines."""
    over_the_network("client_rpc", {"method": "campaignRoom", "args": [message]})
    with tempfile.TemporaryDirectory() as tmp:
        scripts = Path(tmp) / room_install.SCRIPTS
        (scripts / "SlideScreen/Indicator").mkdir(parents=True)
        (scripts / "SlideScreen/Indicator/definitions.lua").write_text(
            "screenHalfSize = 0.6\nscreenHalfSizeX = 0.9\nfunction AddElement(o) Add(o) end\n")
        for name in room_install.OURS:
            shutil.copy(ROOT / "lua/room" / name, scripts)
        msg = Path(tmp) / "message.lua"
        cut = [d["args"][0] for d in parts({"player_id": 7, "method": "campaignRoom", "args": [message]}) if d["method"] == "campaignPart"]
        msg.write_text("return " + lua_value(message) + ", " + lua_value({"json": json.dumps([message], separators=(",", ":")), "cut": cut[::-1]}))
        r = subprocess.run([LUAJIT, str(ROOT / "tests/lua/test_room.lua"), tmp, str(msg), str(client)],
                           capture_output=True, text=True, timeout=30)
        if r.returncode:
            raise AssertionError(r.stdout[-2000:] + r.stderr)
        return r.stdout.splitlines()


@unittest.skipUnless(LUAJIT, "luajit not installed")
class EndToEndTests(unittest.TestCase):
    def test_text_that_is_a_number_does_not_crash_dcs(self):
        """2026-12-26: "Syria 140" wrapped, a line of its own for "140": DCS kept it as a number and drew it with %s."""
        live = {"view": "x", "symbols": {}, "text": ["   140", "0x10", " 1e5 ", "nan", "", "fine"],
                "labels": [{"t": "3", "u": 0, "v": 0}, {"t": "TGT", "u": 0, "v": 0.1}]}
        text = "\n".join(run_screen({"live": live}))
        for want in ("   140", "fine", "TGT"):
            self.assertIn(want, text)

    def test_items_that_came_empty_do_not_stop_the_tabs(self):
        """2026-12-31, a remote player: the board stopped at the first empty button, before the tabs."""
        live = {"view": "x", "symbols": {}, "text": ["Day 1"], "buttons": [{}, {"at": 1, "k": "tab:news", "h": "News"}], "cells": [{}],
                "stations": [{}], "tab": 2, "tabs": [{"t": "NEWS", "k": "tab:news", "h": "Show the news"}, {"t": "PACKAGES"}]}
        out = "\n".join(run_screen({"live": live}))
        self.assertNotIn("read failed", out)
        self.assertIn("PACKAGES", out)
        self.assertEqual(out.count("CLICK "), 2)

    def test_the_screen_shows_what_the_server_sent(self):
        w = World()
        w.unit("ours", Side.BLUE, 0, -5 * K, {"M-2 Bradley": 12}, GroundRole.MECH)
        f = w.flight("uzi", "blue_sq", FlightState.PLANNED, takeoff=w.state.clock + 3600, player=True)
        f.player_seats = {1: "me"}
        w.theater.objectives["west_town"].name = 'A "quoted"\nname \\ here'
        pic, spec = picture(w, me="me")
        view = View(Pos(0, 0), 200 * K)
        lines = run_screen({"static": static_picture(pic, view, Geography()), "live": live_picture(pic, spec, view, board=FLIGHT)})
        text = "\n".join(lines)
        self.assertNotIn("failed", text)
        self.assertRegex(text, r"CLICK 22 room:commit:f:uzi \| Commit UZI")   # clicked, and at the client script's end
        self.assertRegex(text, r"CLICK \d+ room:leave:f:uzi")
        self.assertRegex(text, r"CLICK 623 room:tab:news")
        self.assertRegex(text, r"CLICK 629 room:sub:yours \| Show your flight")
        self.assertRegex(text, r"TEXT \S+ \S+ \S+ CenterCenter YOUR FLIGHT\n")
        self.assertRegex(text, r"TEXT \S+ \S+ \S+ CenterCenter DETAILS\n")
        self.assertIn("UZI - CAP - F/A-18C  > Leave", text)
        self.assertIn("Blue Ab", text)
        self.assertIn(' here', text)
        cut = lines.index("BOARD")
        self.assertFalse([ln for ln in lines[:cut] if "YOUR FLIGHT" in ln])   # the briefing is on the whiteboard
        for ln in lines[cut + 1:]:
            if ln.startswith("TEXT "):
                _, u, v, size, align, words = ln.split(" ", 5)
                wide = len(words) * float(size) * room.CHAR_W
                left = float(u) - (wide / 2 if align == "CenterCenter" else 0)
                self.assertGreaterEqual(left, -0.65, words)
                self.assertLess(left + wide, 0.65, words)
        lowest = room_install.BOARD_TOP - (room.LINES - 1) * room_install.BOARD_LINE   # the last line's middle, inside the board
        self.assertGreater(lowest - 0.0155, -0.545)
        ours = [ln.split() for ln in lines if ln.startswith("TRI 70 145 255 ")]
        self.assertEqual(len(ours), 2)   # one square: two triangles, where the formation is
        us = [float(x) for t in ours for x in t[4::2]]
        self.assertAlmostEqual((min(us) + max(us)) / 2, view(0, -5 * K)[0], places=3)


@unittest.skipUnless(LUAJIT, "luajit not installed")
class MissionTests(unittest.TestCase):
    def test_the_room_goes_in_the_mission(self):
        from campaign import base_mission
        from tools.build_test_missions import build
        with tempfile.TemporaryDirectory() as tmp:
            spec = {"name": room.GROUP, "type": room.ROOM_TYPE, "x": 1.5, "y": 2.5, "alt": 700.0}
            path = build(base_mission.skeleton_for("Syria"), Path(tmp), "r.miz", "lua/mission/campaign_bridge.lua", "", "x",
                         None, True, None, {"drop_players": True, "room": spec}, {}, None, False, embed=True)
            import zipfile
            text = zipfile.ZipFile(path).read("mission").decode()
        self.assertEqual(text.count('["type"] = "VNAO_Ready_Room"'), 1)
        self.assertIn('["VNAO_Ready_Room"] = "VNAO_Ready_Room"', text)
        self.assertIn('["name"] = "Briefing room"', text)


if __name__ == "__main__":
    unittest.main()
