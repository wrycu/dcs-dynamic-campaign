"""The campaign's voices over SRS (campaign/radio.py, campaign/srs, backlog item 66)."""
import asyncio
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from campaign import radio as rd
from campaign import calls
from campaign.calls import OPS_WORDS, WORDS, answer, parse
from campaign.flight_spawn import CALLSIGN_NAMES
from campaign.radio import CROWD, CampaignRadio, Part, Station, spoken
from campaign.settings import SettingsError, server_config
from campaign.srs import Radio, SrsClient, VoicePacket

GUID = "ufYS_WlLVkmFPjqCgxz6GA"


class PacketTests(unittest.TestCase):
    def test_srs_test_vector(self):
        """From SRS 2.3.8.2 DCS-SR-CommonTests/Network/UDPVoicePacketTests.cs::EncodeInitialVoicePacket."""
        packet = VoicePacket(audio=bytes(range(6)), frequencies=(100.0,), modulations=(4,), encryptions=(0,), unit_id=1, packet_number=1,
                             client_guid=GUID, retransmission_count=4)
        want = bytes([79, 0, 6, 0, 10, 0, 0, 1, 2, 3, 4, 5, 0, 0, 0, 0, 0, 0, 89, 64, 4, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 4]) + GUID.encode() * 2
        self.assertEqual(packet.encode(), want)
        self.assertEqual(VoicePacket.decode(want).audio, bytes(range(6)))


class SpokenTests(unittest.TestCase):
    def test_a_clearance(self):
        self.assertEqual(
            spoken("Uzi 4-1, Ground. Taxi to runway 27, wind 090 at 10: left, then 3,800 ft to the hold. Cross runway 15/33. Hold short of runway 27."),
            "Oozie four one, Ground. Taxi to runway two seven, wind zero niner zero at one zero. Left, then three thousand eight hundred feet to "
            "the hold. Cross runway one five three three. Hold short of runway two seven.")

    def test_the_rest(self):
        for text, want in {"runway 26L.": "runway two six left.", "keep left after 400 ft": "keep left after four hundred feet",
                           "then 1.5 nm to the hold": "then one point five miles to the hold", "Backtrack 2,000 ft": "Backtrack two thousand feet",
                           "Take-off 13:45.": "Takeoff one three four five.", "stand B12: left": "stand bravo one two. Left", "Stand 12C, on the F10 map.\nClear": "Stand one two charlie, on your map. Clear",
                           "Cross runway 15L/33R.": "Cross runway one five left three three right.", "Uzi 4 flight, wind calm": "Oozie four flight, wind calm"}.items():
            self.assertEqual(spoken(text), want)


    def test_a_divert(self):
        for text, want in {"Known SAM sites reach it. 040 for 22 miles, elevation 2,300 ft.":
                           "Known Sam sites reach it. zero four zero for twenty-two miles, elevation two thousand three hundred feet.",
                           "about 10 enemy vehicles, in about 12 minutes": "about ten enemy vehicles, in about twelve minutes",
                           "08:42, 3 min later": "zero eight four two, three minutes later", "in about 1 minutes, 100 miles": "in about one minute, one zero zero miles"}.items():
            self.assertEqual(spoken(text), want)
        self.assertEqual(rd.spelled("37S BT 0189"), "three seven sierra, bravo tango, zero one eight niner")
        self.assertEqual(rd.spelled("N32 10.158"), "november three two, one zero point one five eight")


class SettingTests(unittest.TestCase):
    def test_addresses(self):
        self.assertEqual(server_config({}).srs, "")
        self.assertFalse(CampaignRadio("", "v", Path(".")).on)
        r = CampaignRadio(server_config({"srs": "192.168.1.5:5003"}).srs, "v", Path("."))
        self.assertEqual((r.on, r.host, r.port), (True, "192.168.1.5", 5003))
        self.assertEqual(CampaignRadio("127.0.0.1", "v", Path(".")).port, 5002)
        for bad in ({"srs": "a b"}, {"srs": "host:port"}, {"srs_voice": "../joe"}):
            with self.assertRaises(SettingsError):
                server_config(bad)


class FakeClient:
    """An SRS server that's there, or not."""
    there, sent, by = True, [], []

    def __init__(self, host, port, name, coalition, radios, on_voice):
        self.guid, self.on_voice, self.connected, self.name = GUID if on_voice else name, on_voice, False, name
        self.clients = {"x" * 22: {"Name": "Viper Pilot"}}

    async def connect(self, timeout):
        if not FakeClient.there:
            raise ConnectionRefusedError("refused")
        self.connected = True

    async def transmit(self, frames):
        await asyncio.sleep(0.02)
        FakeClient.sent.append(frames[0].decode())
        FakeClient.by.append(self.name)

    async def close(self):
        self.connected = False


class StationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        FakeClient.there, FakeClient.sent, FakeClient.by = True, [], []
        p = mock.patch.object(rd, "SrsClient", FakeClient)
        p.start()
        self.addCleanup(p.stop)

        async def words(text, speaker=None):
            return [text.encode()]
        self.s = Station("Base Ground", (251.0, 118.6), "h", 1, words)
        self.addAsyncCleanup(self.s.close)

    async def test_urgent_first_and_only_the_newest_about_a_jet(self):
        self.s.say("one", "Uzi 4-1")
        self.s.say("two", "Colt 1-1")
        self.s.say("one again", "Uzi 4-1")
        self.s.say("astray", "Dodge 2-1", urgent=True)
        self.s.say("astray too", "Dodge 2-2", urgent=True)
        await asyncio.sleep(0.2)
        self.assertEqual(FakeClient.sent, ["astray", "astray too", "two", "one again"])

    def packet(self, hz):
        return VoicePacket(b"x", (hz,), (0,), (0,), 1, 1, "x" * 22)

    async def test_it_waits_for_a_gap(self):
        await asyncio.sleep(0.02)
        with mock.patch.object(rd, "GAP_S", 0.15):
            self.s.client.on_voice(self.packet(118.6e6), time.perf_counter())
            self.s.say("hello")
            await asyncio.sleep(0.08)
            self.assertEqual(FakeClient.sent, [])
            await asyncio.sleep(0.2)
        self.assertEqual(FakeClient.sent, ["hello"])

    async def test_a_transmission_is_handed_over_when_it_ends(self):
        await asyncio.sleep(0.02)
        got = []

        async def heard(*a):
            got.append(a)
        self.s.on_heard = heard
        with mock.patch.object(rd, "END_GAP_S", 0.05):
            for _ in range(3):                       # a click
                self.s.client.on_voice(self.packet(251e6), time.perf_counter())
            await asyncio.sleep(0.25)
            self.assertEqual(got, [])
            for hz in [251e6] * 10 + [252e6]:
                self.s.client.on_voice(self.packet(hz), time.perf_counter())
            await asyncio.sleep(0.25)
        self.assertEqual(got, [("Base Ground", "Viper Pilot", [b"x"] * 10)])

    async def test_chatter_waits_for_quiet_and_goes_last(self):
        with mock.patch.multiple(rd, GAP_S=0.02, CHATTER_GAP_S=0.15, PART_GAP_S=0.01):
            self.s.chatter([Part("inbound", "Colt 2", 7), Part("copy")], "traffic")
            self.s.say("your taxi instructions", "Uzi 4-1")
            await asyncio.sleep(0.1)
            self.assertEqual(FakeClient.sent, ["your taxi instructions"])
            self.s.client.on_voice(self.packet(251e6), time.perf_counter())      # they answer
            await asyncio.sleep(0.1)
            self.s.say("say again?", "Uzi 4-1")                                   # while it waits
            await asyncio.sleep(0.6)
        self.assertEqual(FakeClient.sent, ["your taxi instructions", "say again?", "inbound", "copy"])
        self.assertEqual(FakeClient.by, ["Base Ground"] * 2 + ["Colt 2", "Base Ground"])

    async def test_the_short_way_if_its_busy(self):
        def long():
            self.s.chatter([Part("the long way", "Colt 2", 7, "the short way")])
        with mock.patch.multiple(rd, GAP_S=0.02, CHATTER_GAP_S=0.05, BUSY_S=0.5):
            await asyncio.sleep(0.02)
            for _ in range(3):                                                    # a click isn't a message
                self.s.client.on_voice(self.packet(251e6), time.perf_counter())
            long()
            await asyncio.sleep(0.12)
            long()                                                                # one message just before: not busy
            await asyncio.sleep(0.12)
            long()                                                                # two
            await asyncio.sleep(0.7)
            long()                                                                # a while ago
            await asyncio.sleep(0.1)
            for _ in range(rd.SHORTEST):                                          # and a player's
                self.s.client.on_voice(self.packet(251e6), time.perf_counter())
            long()
            self.s.chatter([Part("no short way", "Colt 2", 7)])
            await asyncio.sleep(0.3)
        self.assertEqual(FakeClient.sent, ["the long way", "the long way", "the short way", "the long way", "the short way", "no short way"])

    async def test_a_warning_is_short_if_its_busy_and_never_late(self):
        with mock.patch.multiple(rd, GAP_S=0.1, BUSY_S=5):
            for text in ("one", "two"):
                self.s.say(text)
            await asyncio.sleep(0.05)
            self.s.say("the long way", urgent=True, who="Colt 2", speaker=7, short="break!", good_for=5)
            await asyncio.sleep(0.05)
            self.s.client.on_voice(self.packet(251e6), time.perf_counter())
            self.s.say("too late", urgent=True, good_for=0.02)
            await asyncio.sleep(0.2)
        self.assertEqual(FakeClient.sent, ["one", "two", "break!"])

    async def test_sam_types_are_spelled(self):
        self.assertEqual(rd.spoken("Uzi 4-1, magnum, SA-6."), "Oozie four one, magnum, S, A, six.")
        self.assertEqual(rd.spoken("Uzi 4-1, magnum, SA-8."), "Oozie four one, magnum, S, A. - eight.")
        self.assertEqual(rd.spoken("SAM launch, SA-11, 080 for 8 miles."), "Sam launch, S, A. - eleven, zero eight zero for eight miles.")

    async def test_a_flight_joins_before_it_listens_for_quiet(self):
        join = FakeClient.connect

        async def slow(client, timeout):
            if client.name == "Colt 2":
                await asyncio.sleep(0.1)
                self.s.client.on_voice(self.packet(251e6), time.perf_counter())      # somebody starts as it joins
            await join(client, timeout)
        with mock.patch.multiple(rd, CHATTER_GAP_S=0.2), mock.patch.object(FakeClient, "connect", slow):
            self.s.chatter([Part("inbound", "Colt 2", 7)])
            await asyncio.sleep(0.2)
            self.assertEqual(FakeClient.sent, [])
            await asyncio.sleep(0.3)
        self.assertEqual(FakeClient.sent, ["inbound"])

    async def talk_after_the_call(self, seconds):
        """A player talks between a flight's call and its answer."""
        self.s.chatter([Part("inbound", "Colt 2", 7), Part("copy")])
        while not FakeClient.sent:
            await asyncio.sleep(0.005)
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.s.client.on_voice(self.packet(251e6), time.perf_counter())
            self.assertEqual(FakeClient.sent, ["inbound"])
            await asyncio.sleep(0.01)

    async def test_the_answer_waits_for_a_player(self):
        with mock.patch.multiple(rd, GAP_S=0.08, PART_GAP_S=0.05):
            await self.talk_after_the_call(0.25)
            await asyncio.sleep(0.2)
        self.assertEqual(FakeClient.sent, ["inbound", "copy"])

    async def test_the_answer_is_never_said_over_a_player(self):
        with mock.patch.multiple(rd, GAP_S=0.08, PART_GAP_S=0.05, GAP_MAX_S=0.15):
            await self.talk_after_the_call(0.4)
            await asyncio.sleep(0.2)
        self.assertEqual(FakeClient.sent, ["inbound"])

    async def test_old_chatter_isnt_said(self):
        with mock.patch.multiple(rd, CHATTER_GAP_S=0.3, CHATTER_STALE_S=0.1):
            self.s.spoke_at = time.perf_counter()
            self.s.chatter([Part("final", "Colt 2", 7)])
            await asyncio.sleep(0.5)
        self.assertEqual((FakeClient.sent, list(self.s.lines)), ([], []))

    async def test_a_guest_isnt_taken_for_a_player_and_leaves(self):
        heard = mock.AsyncMock()
        self.s.on_heard = heard
        self.s.chatter([Part("inbound", "Colt 2", 7)])
        await asyncio.sleep(0.1)
        self.assertEqual(list(self.s.guests), ["Colt 2"])
        for _ in range(12):
            self.s.client.on_voice(VoicePacket(b"x", (251e6,), (0,), (0,), 1, 1, "Colt 2"), time.perf_counter())
        with mock.patch.object(rd, "END_GAP_S", 0.05):
            await asyncio.sleep(0.25)
        heard.assert_not_called()
        with mock.patch.object(rd, "GUEST_IDLE_S", 0.0):
            self.s.wake.set()
            await asyncio.sleep(0.05)
        self.assertEqual(self.s.guests, {})

    async def test_other_frequencies_dont_matter(self):
        await asyncio.sleep(0.02)
        self.s.client.on_voice(self.packet(252e6), time.perf_counter())
        self.s.say("hello")
        await asyncio.sleep(0.1)
        self.assertEqual(FakeClient.sent, ["hello"])

    async def test_without_srs_nothing_is_kept_for_later(self):
        FakeClient.there = False
        self.s.client = None
        await asyncio.sleep(0.02)
        with self.assertLogs("campaign", "WARNING") as logs:
            self.s.wake.set()
            await asyncio.sleep(0.02)
            self.s.say("hello")
            await asyncio.sleep(0.05)
        self.assertEqual(len(logs.records), 1)
        self.assertFalse(self.s.lines)
        FakeClient.there, self.s.failed_at = True, None
        self.s.say("there now")
        await asyncio.sleep(0.1)
        self.assertEqual(FakeClient.sent, ["there now"])


class CampaignRadioTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        FakeClient.sent, FakeClient.by, FakeClient.there = [], [], True
        patch = mock.patch.object(rd, "SrsClient", FakeClient)
        patch.start()
        self.addCleanup(patch.stop)
        self.r = CampaignRadio("h", "v", Path("."))
        self.r.ears.text = mock.AsyncMock(side_effect=lambda frames, words: f"heard with {words}")
        self.asked = []

        async def frames(text, speaker):
            self.asked.append((text, speaker))
            return [text.encode()]
        self.r._frames = frames
        self.addAsyncCleanup(self.r.close)

    async def test_each_station_has_its_own_words_and_voice(self):
        self.r.words, self.r.on_heard, ops = "ground's", mock.AsyncMock(), mock.AsyncMock()
        self.r.open("Base Ground", (251.0,))
        self.r.open("OPS Colt 1", (300.0,), 632, "ops's", ops)
        for name in ("Base Ground", "OPS Colt 1"):
            await self.r._heard(name, "Viper", [])
            self.r.say(name, (1.0,), "hello")
        self.r.on_heard.assert_awaited_once_with("Base Ground", "Viper", "heard with ground's")
        ops.assert_awaited_once_with("OPS Colt 1", "Viper", "heard with ops's")
        await asyncio.sleep(0.1)
        self.assertEqual(sorted(self.asked, key=str), [("hello", 632), ("hello", None)])

    async def test_it_leaves_when_its_said_what_it_had_to(self):
        self.r.say("OPS Colt 1", (300.0,), "disregard")
        self.r.leave("OPS Colt 1")
        self.assertTrue(self.r.talked("OPS Colt 1", 1) or self.r.stations["OPS Colt 1"].lines)
        await asyncio.sleep(0.4)
        self.assertEqual((FakeClient.sent, self.r.stations), (["disregard"], {}))

    async def test_somebody_else_on_its_frequency(self):
        self.r.say("OPS Colt 1", (300.0,), "they've stopped", who="Haifa garrison", speaker=45)
        await asyncio.sleep(0.2)
        self.assertEqual((self.asked, list(self.r.stations["OPS Colt 1"].guests)), ([("they've stopped", 45)], ["Haifa garrison"]))

    async def test_a_deaf_one_hears_nothing(self):
        self.assertIsNone(self.r.open("Package 265.500", (265.5,), deaf=True).on_heard)
        self.assertIsNotNone(self.r.open("Base Ground", (251.0,)).on_heard)

    async def test_opened_again_it_stays(self):
        station = self.r.open("OPS Colt 1", (300.0,))
        station.busy = True
        self.r.leave("OPS Colt 1")
        await asyncio.sleep(0.02)
        self.assertIs(self.r.open("OPS Colt 1", (300.0,)), station)
        station.busy = False
        await asyncio.sleep(0.3)
        self.assertIs(self.r.stations.get("OPS Colt 1"), station)


class CallTests(unittest.TestCase):
    def test_to_our_troops(self):
        for text, want in {"colt four on station": ("in", "Colt 4"), "checking in": ("in", ""), "colt four": ("hail", "Colt 4"), "radio check": ("check", ""),
                           "say again": ("again", ""), "colt four checking out": ("out", "Colt 4"), "off station": ("out", ""), "affirm": ("yes", ""),
                           "copy": ("ack", ""), "[unk]": ("", ""), "negative": ("no", "")}.items():
            self.assertEqual(calls.to_troops(text), want, text)

    def test_answers_to_ops(self):
        for text, want in {"ops pontiac six one accept": (True, "accept", True), "affirm": (False, "accept", False), "ops wilco": (True, "accept", False),
                           "ops uzi four one unable": (True, "decline", True), "negative say again": (False, "again", False),
                           "affirm say coordinates": (False, "coordinates", False), "ops give it back": (True, "back", False),
                           "cancel tasking": (False, "back", False), "affirm negative": (False, "", False), "copy": (False, "ack", False),
                           "ops [unk] five four accept": (True, "accept", True), "two [unk]": (False, "", True), "ops radio check": (True, "check", False)}.items():
            a = answer(text)
            self.assertEqual((a.ops, a.what, a.named), want, text)

    def test_what_they_ask(self):
        for text, want in {
            "ground pontiac six one ready to taxi": (True, "taxi", "Pontiac 6-1", ()), "ground request taxi": (True, "taxi", "", ()),
            "ground uzi four one clear [unk] runway": (True, "taxi", "Uzi 4-1", ()), "ground request taxi to parking": (True, "taxi", "", ()),
            "ground say again": (True, "again", "", ()), "repeat taxi instructions": (False, "again", "", ()),
            "ground which runway": (True, "runway", "", ()), "ground where am i going": (True, "lost", "", ()), "ground i [unk] lost": (True, "lost", "", ()),
            "ground uzi four one radio check": (True, "check", "Uzi 4-1", ()), "copy": (False, "ack", "", ()), "uzi four one ready": (False, "ready", "Uzi 4-1", ()),
            "taxi to runway two seven cross runway one five three three uzi four": (False, "ack", "Uzi 4", (27, 15, 33)),
            "ground [unk]": (True, "", "", ())}.items():
            c = parse(text)
            self.assertEqual((c.ground, c.ask, c.callsign, c.runways), want, text)

    def test_its_words_are_all_heard(self):
        for name in CALLSIGN_NAMES:
            self.assertIn(name.lower(), WORDS)
            self.assertIn(name.lower(), OPS_WORDS)
            self.assertIn(name.lower(), calls.TROOPS_WORDS)


class SpeakerTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_uv_is_said_once(self):
        speaker = rd.Speaker("en_US-joe-medium", Path("."))
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(rd.shutil, "which", return_value=None):
            with self.assertLogs("campaign", "WARNING") as logs:
                self.assertIsNone(await speaker.frames("hello"))
                self.assertIsNone(await speaker.frames("hello"))
        self.assertEqual(len(logs.records), 1)


@unittest.skipUnless(os.environ.get("SRS_SERVER_BIN"), "SRS_SERVER_BIN (SRS-Server-Commandline) isn't set")
class RealTests(unittest.IsolatedAsyncioTestCase):
    """The real SRS server, on a port of its own, and the real voice."""

    async def test_ground_is_heard_on_either_frequency(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with tempfile.TemporaryDirectory() as folder:
            program = shutil.copy(os.environ["SRS_SERVER_BIN"], folder)     # it writes its log beside itself
            # no proxy there: its update check fails at once, rather than using up GitHub's 60 an hour (the SRS client hangs without them)
            server = subprocess.Popen([program, "--port", str(port)], cwd=folder, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL,
                                      env=os.environ | {"HTTPS_PROXY": "http://127.0.0.1:9"})
            r = CampaignRadio(f"127.0.0.1:{port}", "en_US-joe-medium", Path("build/voices"))
            heard = {251.3: [], 118.6: [], 252.0: []}
            clients = [SrsClient("127.0.0.1", port, radios=(Radio(m),), on_voice=lambda p, t, m=m: heard[m].append((t, p))) for m in heard]
            try:
                for _ in range(100):
                    try:
                        socket.create_connection(("127.0.0.1", port), 0.5).close()
                        break
                    except OSError:
                        await asyncio.sleep(0.2)
                await r.speaker.start()
                for c in clients:
                    await c.connect()
                r.open("Ramat David Ground", (251.3, 118.6))
                await asyncio.sleep(1)
                self.assertIn("Ramat David Ground", [c.get("Name") for c in clients[0].clients.values()])
                r.say("Ramat David Ground", (251.3, 118.6), "Uzi 4-1, Ground. Runway 27.")
                await asyncio.sleep(5)
                self.assertGreater(len(heard[251.3]), 30)
                self.assertEqual([p.audio for _, p in heard[251.3]], [p.audio for _, p in heard[118.6]])
                self.assertEqual(heard[252.0], [])
                said = []

                async def on_heard(*a):
                    said.append(a)
                r.words, r.on_heard = WORDS, on_heard
                await r.ears.start()
                await clients[0].transmit(await r.speaker.frames(spoken("Ground, Pontiac 6-1, ready to taxi.")))
                await asyncio.sleep(1.5)
                self.assertEqual(said, [("Ramat David Ground", "Campaign", "ground pontiac six one ready to taxi")])
                # An AI flight, with a client and a voice of its own, and GROUND's answer: GROUND doesn't take it for a player.
                said.clear()
                heard[251.3].clear()
                await r.crowd.start()
                await asyncio.sleep(4)
                r.chatter("Ramat David Ground", (251.3, 118.6), [Part("Ground, Colt 2, flight of two, ten miles east, inbound.", "Colt 2", CROWD[0]),
                                                                 Part("Colt 2, Ground. Wind calm.")])
                await asyncio.sleep(11)
                names = [clients[0].clients.get(p.client_guid, {}).get("Name") for _, p in heard[251.3]]
                self.assertEqual(list(dict.fromkeys(names)), ["Colt 2", "Ramat David Ground"])
                self.assertEqual(said, [])
                print(f"{len(heard[251.3])} packets of the flight and its answer")
            finally:
                await r.close()
                for c in clients:
                    await c.close()
                server.terminate()
                server.wait(10)
