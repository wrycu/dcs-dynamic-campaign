"""The voice of blue's AWACS (campaign/skyeye.py, item 72): what it's told, and when it's there."""
import asyncio
import hashlib
import io
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from campaign import skyeye as sky
from campaign.air import _Live
from campaign.bridge import BridgeError
from campaign.model import Flight, FlightState, Pos, Side, SpawnState, StartMode, Waypoint
from campaign.server import Engine, load_scenario
from tests.test_server import FakeMission, settings

NM = 1852.0
FAKE = """#!{python}
import signal, sys, time
print(sys.argv[1:], flush=True)
signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
time.sleep({seconds})
"""


class Client:
    """One of SRS's, as far as it's used."""
    there: list = []
    connected = True

    def __init__(self, host, port, name, coalition, radios, on_voice):
        self.me = (name, radios[0].frequency_mhz)

    async def connect(self, timeout):
        self.there.append(self.me)

    async def close(self):
        self.there.remove(self.me)


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        cfg = settings()
        cfg.server.srs, cfg.server.awacs_voice, cfg.server.srs_awacs_password = "srs.example:5003", True, "secret"
        self.e = Engine(cfg, load_scenario("southern_syria"), mission_call=FakeMission().call, hooks_call=mock.AsyncMock())
        self.st = self.e.state
        self.st.clock = 7200.0
        self.st.flights.clear()
        self.s = sky.SkyEye(self.e, self.folder, self.folder / "skyeye.log")
        self.addAsyncCleanup(self.s.close)
        self.at = self.e.scenario.theater.objectives[self.e.scenario.sd.center].pos
        self.awacs = self.flight("aw", "Magic 1", "blue_awacs", 0, "AWACS", 1)
        self.awacs.waypoints = [Waypoint(self.at, 9000, action="ORBIT", params={"support": "AWACS", "from": 0.0, "until": 20_000.0})]
        self.awacs.freq_mhz = 251.0

    def squadron(self, kind, side=Side.BLUE):
        return next(q.id for q in self.st.squadrons.values() if q.side is side and q.aircraft_type == kind)

    def flight(self, fid, callsign, squadron, nm, mission="CAP", aircraft=2):
        squadron = squadron if squadron in self.st.squadrons else self.squadron({"blue_awacs": "E-3A"}.get(squadron, squadron),
                                                                               Side.RED if squadron.startswith("MiG") else Side.BLUE)
        f = Flight(fid, "", squadron, callsign, mission, aircraft, "", [Waypoint(self.at, 5000)], takeoff_time=0.0, state=FlightState.ENROUTE,
                   start=StartMode.AIR, pos=Pos(self.at.x + nm * NM, self.at.y), alt_m=6000.0, hdg=90.0)
        self.st.flights[fid] = f
        return f

    def seen(self):
        return self.s.contacts(self.awacs)


class WhatItSees(Base):
    async def test_in_range_and_in_the_air(self):
        self.flight("near", "1", "MiG-29A", 150)
        self.flight("far", "2", "MiG-29A", 250)
        self.flight("ramp", "3", "MiG-29A", 20).state = FlightState.PLANNED
        got = [c for c in self.seen() if c.side is Side.RED]
        self.assertEqual([(c.type, c.name, c.alt_m) for c in got], [("MiG-29A", "", 6000.0)] * 2)      # nor what red calls them
        self.assertEqual(len({(c.lat, c.lon) for c in got}), 2)
        self.assertEqual([c.id for c in got], [c.id for c in self.seen() if c.side is Side.RED])

    async def test_names(self):
        self.flight("ai", "Colt 2", "F-16C_50", 10, aircraft=1)
        self.flight("tk", "Texaco 1", "KC-135", 10, "TANKER", 1)
        f = self.flight("pl", "Pontiac 6", "F-16C_50", 10)
        f.spawn = SpawnState.SPAWNED
        self.e.air.client.add("pl")
        self.e.air.client_names["Pontiac 6-2"] = ("pl", 2)
        self.e.players = [{"name": "Pontiac 6-2", "pos": {"x": self.at.x, "y": self.at.y}, "alt": 3000.0, "hdg": 10.0}, {"name": "somebody", "pos": {"x": 0, "y": 0}}]
        self.assertEqual([c.name for c in self.seen()], ["[Magic 1-1]", "[Colt 2-1]", "Texaco 1-1", "Pontiac 6-2"])

    async def test_each_jet_in_dcs(self):
        f = self.flight("mig", "1", "MiG-29A", 50)
        f.spawn = SpawnState.SPAWNED
        self.e.air.live["mig"] = _Live(["fl:mig#1", "fl:mig#2"], 0.0, 0.0, set(), set(), set())
        x, y = self.at.x, self.at.y
        self.e.air.on_telemetry({"groups": [{"id": "fl:mig", "pos": {"x": x, "y": y}, "alive": 1, "in_air": True,
                                             "jets": [{"name": "fl:mig#2", "pos": {"x": x, "y": y}, "alt": 4000.0, "hdg": 45.0}]}]})
        c, = [c for c in self.seen() if c.side is Side.RED]
        self.assertEqual((c.id, c.alt_m, c.hdg), (self.s.ids[("mig", 2)], 4000.0, 45.0))


class TheFeed(unittest.IsolatedAsyncioTestCase):
    async def test_a_client(self):
        feed = sky.Feed()
        await feed.open()
        self.addAsyncCleanup(feed.close)
        feed.bullseye = (33.0, 36.0)
        a, b = (sky.Contact(i, "MiG-29A", Side.RED, "", 33.5, 36.5, 6000.0, 200.0) for i in (0x100, 0x101))
        us = sky.Contact(0x102, "A-10C_2", Side.BLUE, "Pontiac 6-1", 33.0, 36.0, 3000.0, 20.0)
        feed.publish(10.0, [a, us])
        r, w = await asyncio.open_connection("127.0.0.1", feed.port)
        self.assertTrue((await r.readuntil(b"\0")).startswith(b"XtraLib.Stream.0\nTacview.RealTimeTelemetry.0\n"))
        w.write(b"XtraLib.Stream.0\nTacview.RealTimeTelemetry.0\nMagic\n0\0")

        async def until(t):
            return (await asyncio.wait_for(r.readuntil(f"\n{t}\n".encode()), 2)).decode().splitlines()

        async def lines(n):
            return [(await asyncio.wait_for(r.readline(), 2)).decode().strip() for _ in range(n)]
        head = await until("#10.00")
        self.assertIn("0,ReferenceTime=2026-06-01T12:00:00Z", head)
        self.assertIn("1,T=36.000000|33.000000|0,Type=Navaid+Static+Bullseye,Coalition=Enemies", await lines(1))
        self.assertEqual(await lines(4), ["2,T=36.000000|33.000000|0,Type=Navaid+Static+Bullseye,Coalition=Allies", "#10.00",
                                          "100,T=36.500000|33.500000|6000|0|0|200.0|||200.0,Type=Air+FixedWing,Name=MiG-29A,Coalition=Allies",
                                          "102,T=36.000000|33.000000|3000|0|0|20.0|||20.0,Type=Air+FixedWing,Name=A-10C_2,Coalition=Enemies,Pilot=Pontiac 6-1"])
        feed.publish(13.0, [b, us])
        self.assertEqual(await lines(4), ["#13.00", "101,T=36.500000|33.500000|6000|0|0|200.0|||200.0,Type=Air+FixedWing,Name=MiG-29A,Coalition=Allies",
                                          "102,T=36.000000|33.000000|3000|0|0|20.0|||20.0", "-100"])
        w.close()
        for _ in range(50):
            await asyncio.sleep(0.01)
        self.assertEqual(feed.told, {})


@unittest.skipIf(sys.platform == "win32", "the stand-in program is a script")
class WhenItsThere(Base):
    def setUp(self):
        super().setUp()
        self.program("60")
        self.e.players = [{"name": "somebody"}]
        Client.there = []
        patch = mock.patch.object(sky, "SrsClient", Client)
        patch.start()
        self.addCleanup(patch.stop)

    def program(self, seconds):
        p = self.folder / "skyeye"
        p.write_text(FAKE.format(python=sys.executable, seconds=seconds))
        p.chmod(0o755)
        self.s.files = (p, self.folder / "model.bin")

    async def test_with_the_awacs(self):
        await self.s.tick()
        first = self.s.proc
        for _ in range(100):
            await asyncio.sleep(0.02)
            if said := self.s.log_file.read_text():
                break
        for want in ("'--telemetry-update-interval', '5s'", "'srs.example:5003'", "'251.000AM'", "'Magic'"):
            self.assertIn(want, said)
        self.assertNotIn("secret", said)                    # nor in the list of what's running
        await self.s.tick()
        self.assertIs(self.s.proc, first)
        relief = self.flight("aw2", "Wizard 1", "blue_awacs", 5, "AWACS", 1)
        relief.waypoints, relief.freq_mhz = self.awacs.waypoints, 251.0
        await self.s.tick()
        self.assertIs(self.s.proc, first)                   # both there: it stays the first's
        self.awacs.state, self.awacs.aircraft = FlightState.LOST, 0
        await self.s.tick()
        self.assertEqual((first.returncode is None, self.s.flight), (False, "aw2"))
        relief.state = FlightState.LANDED
        await self.s.tick()
        self.assertIsNone(self.s.proc)

    async def test_only_while_somebodys_flying(self):
        self.e.players = []
        await self.s.tick()
        self.assertIsNone(self.s.proc)
        self.e.players = [{"name": "somebody"}]
        await self.s.tick()
        self.assertIsNotNone(self.s.proc)
        self.e.players = []
        await self.s.tick()
        self.assertIsNotNone(self.s.proc)                   # they may be back
        self.s.seen_player -= sky.LINGER_S + 1
        await self.s.tick()
        self.assertIsNone(self.s.proc)

    async def test_it_stops_by_itself(self):
        self.program("0")
        await self.s.tick()
        await self.s.proc.wait()
        with self.assertLogs("campaign", "WARNING"):
            await self.s.tick()
        self.assertIsNone(self.s.proc)                      # not at once again
        self.s.failed_at -= sky.RETRY_S + 1
        await self.s.tick()
        self.assertIsNotNone(self.s.proc)

    async def test_dcss_own_awacs_is_quiet_meanwhile(self):
        sent, fail = [], [True]

        async def call(op, data):
            sent.append((op, data["group"], data["id"], data["value"]))
            if fail.pop() if fail else False:
                raise BridgeError("not now")
        live = lambda: _Live(["x#1"], 0.0, 0.0, set(), set(), set())
        self.e._mission_call = call
        self.awacs.dcs_group = "fl:aw"
        await self.s.tick()
        self.assertEqual(sent, [])                          # not in DCS
        self.awacs.spawn, self.e.air.live["aw"] = SpawnState.SPAWNED, live()
        off, on = ("set_option", "fl:aw", 7, True), ("set_option", "fl:aw", 7, False)
        with self.assertLogs("campaign", "WARNING"):
            await self.s.tick()
        for _ in range(2):
            await self.s.tick()
        self.assertEqual(sent, [off, off])                  # again after it failed, then no more
        self.e.air.live["aw"] = live()
        await self.s.tick()
        self.assertEqual(sent, [off] * 3)                   # put in DCS again: it talks there
        self.e.players, self.s.seen_player = [], -1e9
        await self.s.tick()
        await self.s.tick()
        self.assertEqual(sent, [off] * 3 + [on])            # SkyEye has gone

    async def test_players_callsigns_are_on_its_frequency(self):
        self.flight("ai", "Colt 2", "F-16C_50", 10)
        f = self.flight("pl", "Pontiac 6", "F-16C_50", 10)
        f.spawn = SpawnState.SPAWNED
        self.e.air.client.add("pl")
        self.e.air.client_names["Pontiac 6-2"] = ("pl", 2)
        self.e.players = [{"name": "Pontiac 6-2", "pos": {"x": self.at.x, "y": self.at.y}}]
        for _ in range(2):
            await self.s.tick()
            await self.s.tuning
        self.assertEqual(Client.there, [("Pontiac 6-2", 251.0)])
        f.state = FlightState.LANDED
        await self.s.tick()
        await self.s.tuning
        self.assertEqual((Client.there, self.s.tuned), ([], {}))

    async def test_off_unless_asked_for(self):
        self.e.settings.server.awacs_voice = False
        self.assertFalse(sky.SkyEye(self.e, self.folder, self.folder / "x.log").on)


@unittest.skipIf(sys.platform == "win32", "the archive there is another")
class Installing(unittest.TestCase):
    def test_downloaded_checked_and_unpacked(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            archive, model = d / "skyeye.tar.gz", d / "model"
            with tarfile.open(archive, "w:gz") as t:
                info = tarfile.TarInfo("skyeye-linux/skyeye")
                info.size = 7
                t.addfile(info, io.BytesIO(b"program"))
            model.write_bytes(b"model")
            sha = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (archive, model)}
            with mock.patch.multiple(sky, PROGRAMS={sys.platform: (archive.as_uri(), sha[archive])}, MODEL_FROM=(model.as_uri(), sha[model])):
                program, m = sky.install(d / "to")
            self.assertEqual((program.read_bytes(), m.read_bytes(), os.access(program, os.X_OK)), (b"program", b"model", True))
            self.assertEqual(sorted(p.name for p in (d / "to").iterdir()), [sky.MODEL, sky.VERSION])
            with mock.patch.multiple(sky, PROGRAMS={sys.platform: (archive.as_uri(), "0" * 64)}):
                with self.assertRaises(OSError):
                    sky.install(d / "other")
            self.assertEqual(list((d / "other").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
