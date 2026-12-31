"""campaign/messages.py: message traffic (backlog item 52)."""
import asyncio
import unittest

from campaign.bridge import BridgeError
from campaign.messages import (LOG_KEPT, MESSAGES_VERSION, STRIP, Message, Messenger, Precedence as P,
                               Station as S)
from campaign.model import Side
from tests import over_the_network


class Calls:
    def __init__(self):
        self.hooks, self.mission = [], []
        self.fail = False

    async def hook(self, op, data):
        if self.fail:
            raise BridgeError("down")
        over_the_network(op, data)
        self.hooks.append((op, data))

    async def miss(self, op, data):
        self.mission.append((op, data))

    def rpcs(self, pid=None):
        return [(d["method"], d["args"][0]) for op, d in self.hooks
                if op == "client_rpc" and (pid is None or d["player_id"] == pid)]

    def chats(self):
        return [(d.get("player_id"), d["text"]) for op, d in self.hooks if op == "chat_to"]


def messenger(c, **kw):
    # Player 1 has the client script (new enough), 2 an older one, 3 none.
    versions = {1: MESSAGES_VERSION, 2: MESSAGES_VERSION - 1}
    ucids = {1: "u1", 2: "u2", 3: "u3"}
    clock = kw.pop("clock", lambda: 8 * 3600 + 180)
    return Messenger(c.hook, c.miss, clock, version_of=versions.get, ucid_of=ucids.get,
                     side_of=lambda pid: Side.BLUE, viewers=lambda: [1, 2], **kw)


def run(coro):
    return asyncio.run(coro)


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.c = Calls()
        self.m = messenger(self.c)

    def test_flash_to_a_player_is_a_notice_with_the_script_and_chat_without(self):
        for pid in (1, 2, 3):
            run(self.m.send(Message(P.FLASH, S.OPS, "DCS didn't move you in: pick blue first", players=(pid,))))
        self.assertEqual(self.c.rpcs(1), [("campaignNotice", {
            "precedence": "flash", "station": "OPS", "header": "FLASH · OPS · 08:03L",
            "text": "DCS didn't move you in: pick blue first", "duration": 6})])
        self.assertEqual(self.c.chats(), [(2, "> OPS: DCS didn't move you in: pick blue first"),
                                          (3, "> OPS: DCS didn't move you in: pick blue first")])
        self.assertEqual(self.c.mission, [])

    def test_the_ride_strip_updates_in_place_and_goes(self):
        run(self.m.send(Message(P.IMMEDIATE, S.CREW, "Colt 4's ride → Colt 4-2 (Smith) 0.6 nm", players=(1, 3),
                                key=STRIP)))
        run(self.m.clear_strip(1))
        run(self.m.clear_strip(3))   # no script: nothing to clear
        self.assertEqual(self.c.rpcs(1), [("campaignStrip", {"station": "CREW", "header": "IMMEDIATE · CREW · 08:03L",
                                                              "text": "Colt 4's ride → Colt 4-2 (Smith) 0.6 nm"}),
                                          ("campaignStrip", None)])
        self.assertEqual(self.c.chats(), [(3, "> CREW: Colt 4's ride → Colt 4-2 (Smith) 0.6 nm")])
        self.assertEqual(self.m.entries, type(self.m.entries)([], maxlen=LOG_KEPT))   # not in the log

    def test_priority_is_unread_until_the_news_is_looked_at(self):
        run(self.m.send(Message(P.PRIORITY, S.OPS, "Your ride to Colt 4-1 comes at 08:00", players=(1,))))
        run(self.m.send(Message(P.ROUTINE, S.WING, "Colt 4 is committed", side=Side.BLUE)))
        self.assertEqual(self.m.unread(1), 2)
        self.assertEqual(self.c.rpcs(1), [])
        traffic = self.m.traffic_for(1)
        self.assertEqual([t["text"] for t in traffic], ["Colt 4 is committed", "Your ride to Colt 4-1 comes at 08:00"])
        self.assertEqual(traffic[1]["header"], "PRIORITY · OPS · 08:03L")
        self.m.mark_read(1)
        self.assertEqual(self.m.unread(1), 0)
        self.assertFalse(any(t["unread"] for t in self.m.traffic_for(1)))

    def test_a_pilots_traffic_is_theirs_and_their_sides(self):
        run(self.m.send(Message(P.PRIORITY, S.OPS, "for 1", players=(1,))))
        run(self.m.send(Message(P.ROUTINE, S.INTEL, "for red", side=Side.RED)))
        run(self.m.send(Message(P.ROUTINE, S.WING, "for everyone")))
        self.assertEqual([t["text"] for t in self.m.traffic_for(1)], ["for everyone", "for 1"])
        self.assertEqual([t["text"] for t in self.m.traffic_for(3)], ["for everyone"])

    def test_broadcasts_go_to_dcss_message_area_by_precedence(self):
        run(self.m.send(Message(P.FLASH, S.SERVER, "The mission restarts in 15 s")))
        run(self.m.send(Message(P.PRIORITY, S.WING, "Colt 4 is committed", side=Side.BLUE, duration=10)))
        run(self.m.send(Message(P.ROUTINE, S.WING, "Battle at Tafas")))   # the log only
        self.assertEqual(self.c.mission, [
            ("message", {"audience": "all", "text": "SERVER: The mission restarts in 15 s", "duration": 15}),
            ("message", {"audience": "coalition:blue", "text": "WING: Colt 4 is committed", "duration": 10})])
        self.assertEqual(self.c.chats(), [])
        self.assertEqual(self.c.rpcs(), [])                # PRIORITY: the log (no MSG light)
        self.assertEqual(len(self.m.entries), 3)

    def test_messages_to_chat_copies_everything(self):
        m = messenger(self.c, to_chat=True)
        run(m.send(Message(P.FLASH, S.OPS, "now", players=(1,))))
        run(m.send(Message(P.ROUTINE, S.WING, "news")))
        self.assertEqual(self.c.chats(), [(1, "> OPS: now"), (None, "> WING: news")])
        self.assertEqual([r[0] for r in self.c.rpcs(1)], ["campaignNotice"])

    def test_a_keyed_entry_replaces_the_one_before(self):
        run(self.m.send(Message(P.PRIORITY, S.OPS, "ride at 08:00", players=(1,), key="ride:f:1")))
        run(self.m.send(Message(P.PRIORITY, S.OPS, "ride at 08:10", players=(1,), key="ride:f:1")))
        self.assertEqual([t["text"] for t in self.m.traffic_for(1)], ["ride at 08:10"])

    def test_the_log_survives_a_save(self):
        run(self.m.send(Message(P.PRIORITY, S.OPS, "for 1", players=(1,))))
        self.m.mark_read(1)
        run(self.m.send(Message(P.ROUTINE, S.WING, "news", side=Side.BLUE)))
        again = messenger(Calls())
        again.restore(self.m.export())
        self.assertEqual(again.traffic_for(1), self.m.traffic_for(1))
        self.assertEqual(again.seq, 2)
        self.assertEqual(again.read, {"u1": 1})

    def test_a_failed_delivery_doesnt_raise(self):
        self.c.fail = True
        with self.assertLogs("campaign.messages", "WARNING"):
            run(self.m.send(Message(P.FLASH, S.OPS, "x", players=(1, 3))))
        self.assertEqual(len(self.m.entries), 2)   # still in each pilot's log


class CallSiteTests(unittest.TestCase):
    """Step 3: the campaign's messages go through the Messenger."""

    def setUp(self):
        from campaign.roster import Roster, Viewer
        from tests.test_picture import World
        from campaign.model import FlightState
        self.c = Calls()
        self.w = World()
        self.roster = Roster(self.w.state, self.w.theater, self.c.hook)
        self.roster.wire(Messenger(self.c.hook, self.c.miss, lambda: self.w.state.clock))
        self.roster.viewers[1] = Viewer(1, version=MESSAGES_VERSION)
        self.roster.viewers[2] = Viewer(2, version=MESSAGES_VERSION - 1)
        self.w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=self.w.state.clock + 1800,
                      player=True)

    def test_a_result_outside_the_room_is_a_notice(self):
        run(self.roster.result(1, "Commit failed: no jets", ok=False))
        run(self.roster.result(2, "Commit failed: no jets", ok=False))      # an older script: the chat
        self.assertEqual([(m, a["precedence"], a["text"]) for m, a in self.c.rpcs(1)],
                         [("campaignNotice", "flash", "Commit failed: no jets")])
        self.assertEqual(self.c.chats(), [(2, "> OPS: Commit failed: no jets")])

    def test_a_reply_shows_and_isnt_kept(self):
        run(self.roster.reply(1, "Leave your jet first"))
        self.assertEqual([m for m, _ in self.c.rpcs(1)], ["campaignNotice"])
        self.assertEqual(self.roster.news(1), [])

    def test_the_news_is_the_players_traffic(self):
        self.roster.ucids[1] = "u1"
        self.roster.tod_offset = 3600
        send = self.roster.messages.send
        run(send(Message(P.ROUTINE, S.WING, "Coalition takes East Town")))
        run(send(Message(P.PRIORITY, S.OPS, "Colt 4: debrief waiting", players=(1,))))
        run(send(Message(P.ROUTINE, S.INTEL, "theirs", side=Side.RED)))
        self.assertEqual(self.roster.news(1), ["03:05 Coalition takes East Town", "03:05 OPS: Colt 4: debrief waiting"])

    def test_fly_with_the_ride_goes_to_the_strip(self):
        run(self.roster._answer(1, "fly", "To BAI2-1 by Humvee: front passenger seat"))
        run(self.roster._answer(1, "fly", "Fly opens at 02:15"))
        self.assertEqual([m for m, _ in self.c.rpcs(1)], ["campaignStrip", "campaignNotice"])
        self.assertEqual(self.c.rpcs(1)[1][1]["precedence"], "flash")


class ClientScriptTests(unittest.TestCase):
    def test_the_client_script_has_message_traffic(self):
        from pathlib import Path
        lua = (Path(__file__).resolve().parents[1] / "lua" / "client" / "campaign_client.lua").read_text()
        import re
        from campaign.room import ROOM_VERSION
        from campaign.debrief import DEBRIEF_VERSION
        version = int(re.search(r"^local VERSION = (\d+)$", lua, re.M).group(1))
        from campaign.darkroom import CLIENT_VERSION as PHOTO_VERSION
        from campaign.parts import PARTS_VERSION
        self.assertEqual((ROOM_VERSION, PARTS_VERSION), (version, version))   # the latest: the room's map in pieces
        self.assertGreaterEqual(version, DEBRIEF_VERSION)
        self.assertLessEqual(PHOTO_VERSION, version)    # the darkroom's photos (item 50)
        self.assertGreaterEqual(version, MESSAGES_VERSION)
        for method in ("campaignNotice", "campaignStrip", "campaignDebrief", "campaignWindow", "campaignRoom", "campaignPart"):
            self.assertIn(f"function RPC.method.{method}(", lua)
        self.assertNotIn("campaignMap", lua)
        self.assertNotIn("GUIMapView", lua)


class EngineTests(unittest.TestCase):
    def test_the_engine_has_a_messenger_wired_to_the_roster(self):
        from campaign.persist import dumps, loads
        from campaign.server import Engine, load_scenario
        from campaign.roster import Viewer
        from tests.test_server import FakeMission, settings
        e = Engine(settings(), load_scenario("southern_syria"), mission_call=FakeMission().call)
        self.assertIn(e.messages, e.systems)
        e.roster.viewers[7] = Viewer(7, version=MESSAGES_VERSION)
        e.roster.ucids[7] = "u7"
        e.roster.tod_offset = 6 * 3600
        self.assertTrue(e.messages.has_script(7))
        self.assertFalse(e.messages.has_script(8))
        self.assertEqual((e.messages.ucid_of(7), e.messages.side_of(7), list(e.messages.viewers())),
                         ("u7", Side.BLUE, [7]))
        self.assertEqual(e.messages.header(Message(P.ROUTINE, S.WING, "x"), 3600), "ROUTINE · WING · 07:00L")
        e.messages._log(Message(P.ROUTINE, S.WING, "kept"))
        e.news("battle at Tafas")   # no event loop: only logged
        self.assertIs(e.roster.messages, e.messages)
        snap = loads(dumps(e.snapshot()))
        self.assertEqual([x["text"] for x in snap.extra["systems"]["messages"]["entries"]],
                         ["kept", "Battle at Tafas"])


if __name__ == "__main__":
    unittest.main()
