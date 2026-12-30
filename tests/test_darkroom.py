import asyncio
import json
import math
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image

from campaign import darkroom as dr
from campaign.model import FlightState, GroundRole, Pos, Side, Waypoint
from campaign.session import Session
from tests.test_session import FakeEngine
from tests.test_picture import World


class GeometryTests(unittest.TestCase):
    def test_overhead_looks_down_with_the_run_in_up(self):
        t = dr.Target("f", "x", Pos(1000, 2000), 90.0, 0.0, Side.RED, ground=500.0)
        over, runin = dr.shots_for(t)
        self.assertEqual(over["p"], (1000, 500 + dr.OVERHEAD_M, 2000))
        self.assertAlmostEqual(over["x"][1], -1.0)                 # looking straight down
        self.assertAlmostEqual(over["y"][2], 1.0)                  # the picture's top is east: the run-in
        # Each camera's axes: z (right) is x (looking) cross y (up), as LoSetCameraPosition has them.
        for s in (over, runin):
            z = dr._cross(s["x"], s["y"])
            for a, b in zip(z, s["z"]):
                self.assertAlmostEqual(a, b)
        # The run-in shot is 1 nm short of the target along the heading (east): west of it, looking east.
        self.assertAlmostEqual(runin["p"][2], 2000 - dr.RUNIN_NM * dr.NM)
        self.assertGreater(runin["x"][2], 0.9)

    def test_a_point_lands_in_the_middle_of_the_crop(self):
        t = dr.Target("f", "x", Pos(0, 0), 0.0, 0.0, Side.RED)
        over = dr.shots_for(t)[0]
        cam = dr.Camera(over, 3440, 1440, 80, (440, 0, 3000, 1440), dr.PIC_W)
        x, y = cam.at(Pos(0, 0), 0.0)
        self.assertAlmostEqual(x, dr.PIC_W / 2, delta=1)
        self.assertAlmostEqual(y, 1440 / 2 * dr.PIC_W / 2560, delta=1)
        # North is up (heading 0): a point north of the target is higher in the picture.
        self.assertLess(cam.at(Pos(50, 0), 0.0)[1], y)


class DarkroomTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.w = World()
        self.e = FakeEngine(self.w)
        self.e.scenario = SimpleNamespace(theater=self.w.theater, magvar=0.0)
        self.e.calendar = lambda t=None: None
        self.s = Session(self.e)
        self.d = self.s.darkroom
        sam = self.w.unit("red_sa6", Side.RED, 0, 40_000, {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}, GroundRole.SAM)
        self.f = self.w.flight("dead1", "blue_sq", FlightState.PLANNED, mission="DEAD",
                               takeoff=self.w.state.clock + 1800, player=True)
        self.f.callsign = "Colt 1"
        self.f.waypoints = [Waypoint(Pos(0, 20_000), 7000), Waypoint(sam.pos, 7000, action="DEAD",
                                                                     params={"site": "red_sa6"})]

    def test_who_gets_photos(self):
        self.assertIn("no client script", self.d.wanted(self.f))
        self.s.rides.hellos[1] = 36
        self.assertIn("version 36", self.d.wanted(self.f))
        self.s.rides.hellos[1] = 37
        self.assertEqual(self.d.wanted(self.f), "")
        self.f.mission = "CAP"
        self.assertEqual(self.d.wanted(self.f), "a CAP flight")
        self.f.mission = "DEAD"
        self.e.settings.server.darkroom = False
        self.assertIn("off", self.d.wanted(self.f))

    def test_the_target_is_the_site_as_it_will_be_spawned(self):
        t = self.d.target(self.f)
        self.assertEqual(t.pos, Pos(0, 40_000))
        self.assertAlmostEqual(t.heading, 90.0)            # from the steerpoint before it: due east
        self.assertEqual(t.side, Side.RED)
        self.assertEqual(sorted(v.type for v in t.vehicles), ["Kub 1S91 str"] + ["Kub 2P25 ln"] * 4)
        g = t.group()
        self.assertEqual((g["side"], g["country"]), ("red", 81))
        self.assertEqual(len(g["units"]), 5)

    async def test_develop_photographs_and_adds_the_page(self):
        self.s.rides.hellos[1] = 37
        with tempfile.TemporaryDirectory() as tmp:
            saved = Path(tmp) / "Saved Games" / "DCS"
            (saved / "Screenshots").mkdir(parents=True)
            (saved / "Missions" / "campaign-dev").mkdir(parents=True)
            session = saved / "Missions" / "campaign-dev" / "campaign-session-a.miz"
            stem = "colt_1"
            with zipfile.ZipFile(session, "w") as z:
                z.writestr("mission", "mission = {}")
                z.writestr(f"KNEEBOARD/FA-18C_hornet/IMAGES/{stem}_5_target.png", b"png")
            self.e.settings.server.save = str(Path(tmp) / "saves" / "campaign.json")

            async def hooks_call(op, data):
                self.e.calls.append(("hooks", op, data))
                if op == "load_mission":
                    asyncio.get_running_loop().call_soon(self.d.on_player, {"kind": "mission_load", "stage": "end",
                                                                             "file": "campaign-darkroom.miz"})
                if op == "client_rpc" and data["method"] == "campaignPhoto":
                    for i, shot in enumerate(data["args"][0]["shots"], 1):
                        name = f"Screen_{i}.jpg"
                        Image.new("RGB", (3440, 1440), (150, 120, 80)).save(saved / "Screenshots" / name)
                        self.d.on_player({"kind": "client_web", "stage": "photo", "player_id": 1, "detail": json.dumps(
                            {"step": "taken", "i": i, "name": shot["name"], "file": name,
                             "dir": "C:\\users\\x\\Saved Games\\DCS\\Screenshots"})})
                    self.d.on_player({"kind": "client_web", "stage": "photo", "player_id": 1,
                                      "detail": json.dumps({"step": "done", "why": "all shots"})})
                return {}

            async def mission_call(op, data):
                if op == "query" and data.get("what") == "heights":
                    return {"heights": [700.0] * len(data["points"])}
                return await FakeEngine.mission_call(self.e, op, data)

            self.e.hooks_call, self.e.mission_call = hooks_call, mission_call
            with mock.patch("tools.build_test_missions.SAVED_GAMES", saved), \
                    mock.patch("tools.build_test_missions.build", return_value=Path("dr.miz")) as build, \
                    mock.patch("campaign.kneeboard.file_stem", return_value=stem):
                ok = await self.d.develop(self.f, self.d.plan(self.f), "campaign-dev\\campaign-session-a.miz")
            self.assertTrue(ok)
            # The darkroom mission: the site's group, at the time on target, labels off.
            extra = build.call_args.args[9]
            self.assertEqual(build.call_args.args[2], "campaign-darkroom.miz")
            self.assertEqual(len(extra["ground_groups"][0]["units"]), 5)
            self.assertEqual(extra["forced_options"]["labels"], 0)
            self.assertEqual(self.e.hooks("load_mission")[0]["file"], "campaign-dev\\campaign-darkroom.miz")
            # The page went in after the target page; the screenshots moved to the save's darkroom folder.
            with zipfile.ZipFile(session) as z:
                self.assertIn(f"KNEEBOARD/FA-18C_hornet/IMAGES/{stem}_5b_photos.png", z.namelist())
            self.assertEqual(list((saved / "Screenshots").iterdir()), [])
            kept = sorted(p.name for p in (Path(tmp) / "saves" / "darkroom").iterdir())
            self.assertEqual(kept, ["dead1.json", "dead1_overhead.jpg", "dead1_run-in.jpg"])

    async def test_commit_develops_before_loading_the_session(self):
        order = []

        async def develop(f, t, rel):
            order.append(("develop", f.id, rel))
            return True

        async def hooks_call(op, data):
            if op == "load_mission":
                order.append(("load", data["file"]))
            return {}

        self.s.rides.hellos[1] = 37
        self.e.messages.send = mock.AsyncMock(side_effect=lambda m: order.append(("say", m.text)))

        self.f.player_seats = {1: "abc"}
        self.e.hooks_call = hooks_call
        with mock.patch.object(self.d, "develop", develop), \
                mock.patch("tools.build_test_missions.build", return_value=Path("out.miz")), \
                mock.patch.object(self.s, "kneeboard_pages", mock.AsyncMock(return_value={})):
            self.s.commit(1, "abc", "dead1")
            while self.e.tasks:
                t, self.e.tasks = self.e.tasks, []
                await asyncio.gather(*t)
        # Said before the darkroom (it has no mission for DCS's messages, Run 78), then the photos, then the load.
        self.assertEqual([o[0] for o in order], ["say", "develop", "load"])
        self.assertIn("restarts into the darkroom", order[0][1])
        self.assertEqual(order[1], ("develop", "dead1", "campaign-dev\\campaign-session-a.miz"))
        self.assertEqual(order[2], ("load", "campaign-dev\\campaign-session-a.miz"))

    def test_the_run_in_picture_has_one_ring(self):
        # Far off the numbers pile up (Run 78): one ring round the target there, numbered overhead.
        t = self.d.target(self.f)
        for v in t.vehicles:
            v.ground = 0.0
        over, runin = dr.shots_for(t)
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "raw.png"
            Image.new("RGB", (3440, 1440), (0, 0, 0)).save(raw)
            yellow = lambda img: sum(1 for p in img.getdata() if p[0] > 200 and p[1] > 180 and p[2] < 120)
            ring = dr.picture(raw, runin, t, 80, "", numbered=False)
            numbered = dr.picture(raw, runin, t, 80, "", numbered=True)
        self.assertGreater(yellow(ring), 0)
        self.assertLess(yellow(ring), yellow(numbered))

    async def test_no_pictures_no_page_and_no_exception(self):
        self.s.rides.hellos[1] = 37

        async def hooks_call(op, data):
            if op == "load_mission":
                raise asyncio.TimeoutError()
            return {}

        async def mission_call(op, data):
            return {"heights": [0.0] * len(data.get("points", []))}

        self.e.hooks_call, self.e.mission_call = hooks_call, mission_call
        with mock.patch("tools.build_test_missions.build", return_value=Path("dr.miz")), \
                self.assertLogs("campaign", "WARNING"):
            self.assertFalse(await self.d.develop(self.f, self.d.plan(self.f), "campaign-dev\\campaign-session-a.miz"))
        self.assertFalse(self.d.active)


if __name__ == "__main__":
    unittest.main()
