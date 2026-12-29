"""campaign/messages.py: message traffic (backlog item 52)."""
import asyncio
import unittest

from campaign.bridge import BridgeError
from campaign.messages import (LOG_KEPT, MESSAGES_VERSION, STRIP, Message, Messenger, Precedence as P,
                               Station as S)
from campaign.model import Side


class Calls:
    def __init__(self):
        self.hooks, self.mission = [], []
        self.fail = False

    async def hook(self, op, data):
        if self.fail:
            raise BridgeError("down")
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

    def test_a_buttons_result_is_kept_for_the_map(self):
        run(self.m.send(Message(P.IMMEDIATE, S.OPS, "Committing Colt 4...", players=(1,), key="act:f:1")))
        run(self.m.send(Message(P.IMMEDIATE, S.OPS, "Commit failed: no jets", players=(1,), key="act:f:1", ok=False)))
        self.assertEqual(self.m.results_for(1), {"act:f:1": {"text": "Commit failed: no jets", "ok": False}})
        self.assertEqual(self.c.rpcs(1), [])
        self.m.on_hello(None, new_run=True)   # a new mission: new player ids
        self.assertEqual(self.m.results_for(1), {})

    def test_priority_is_starred_in_the_log_until_the_map_is_opened(self):
        run(self.m.send(Message(P.PRIORITY, S.OPS, "Your ride to Colt 4-1 comes at 08:00", players=(1,))))
        run(self.m.send(Message(P.ROUTINE, S.WING, "Colt 4 is committed", side=Side.BLUE)))
        self.assertEqual(self.m.unread(1), 1)
        self.assertEqual(self.c.rpcs(1), [])                # no MSG light (client script 34)
        traffic = self.m.traffic_for(1)
        self.assertEqual([t["text"] for t in traffic], ["Colt 4 is committed", "Your ride to Colt 4-1 comes at 08:00"])
        self.assertEqual(traffic[1]["header"], "PRIORITY · OPS · 08:03L")
        run(self.m.mark_read(1))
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
        run(self.m.mark_read(1))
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


class WarMapTests(unittest.TestCase):
    """The war map with message traffic (client version 33)."""

    def setUp(self):
        from campaign.warmap import Viewer, WarMap
        from tests.test_warmap import World
        self.c = Calls()
        w = World()
        self.wm = WarMap(w.state, w.theater, self.c.hook)
        self.m = messenger(self.c)
        self.m.version_of = lambda pid: v.version if (v := self.wm.viewers.get(pid)) else None
        self.wm.messages = self.m
        self.wm.viewers[1] = Viewer(1, version=MESSAGES_VERSION)
        self.wm.viewers[2] = Viewer(2, version=MESSAGES_VERSION - 1)
        self.wm.add_news("battle at Tafas")
        run(self.m.send(Message(P.PRIORITY, S.OPS, "Your ride comes at 08:00", players=(1,))))
        run(self.m.send(Message(P.FLASH, S.SERVER, "The mission restarts in 15 s")))
        run(self.m.send(Message(P.IMMEDIATE, S.OPS, "Commit failed: no jets", players=(1,), key="f:1", ok=False)))

    def test_traffic_replaces_news_for_the_new_script(self):
        new = self.wm.spec(show=True, keep_view=False, player_id=1)
        panel = new["panel"]
        traffic = panel[panel.index("TRAFFIC") + 1:]
        self.assertEqual(traffic[:2], ["* 08:03L FLASH SERVER: The mission restarts in 15 s",
                                       "* 08:03L OPS: Your ride comes at 08:00"])
        self.assertNotIn("NEWS", panel)
        self.assertEqual(new["results"], {"f:1": {"text": "Commit failed: no jets", "ok": False}})
        old = self.wm.spec(show=True, keep_view=False, player_id=2)
        self.assertIn("NEWS", old["panel"])
        self.assertNotIn("TRAFFIC", old["panel"])
        self.assertNotIn("results", old)

    def test_the_traffic_tab_has_it_whole(self):
        long = "Ford 9 back: claims 1 launcher or radar destroyed at Al-Dumayr, and more besides"
        run(self.m.send(Message(P.ROUTINE, S.WING, long)))
        spec = self.wm.spec(show=True, keep_view=False, player_id=1)
        log = spec["tabs"]["log"]
        self.assertEqual(log[0], f"* 08:03L WING: {long}")            # not cut: the client wraps it
        self.assertTrue(log[1].startswith("* 08:03L FLASH SERVER"))
        cut = [l for l in spec["panel"] if "Ford 9" in l][0]          # the one-text panel still cuts it
        self.assertTrue(cut.endswith("..."))

    def test_opening_the_map_reads_the_traffic(self):
        tasks = []
        self.assertTrue(self.wm.on_player({"kind": "client_web", "player_id": 1, "stage": "map_read"}, tasks.append))
        run(tasks[0])
        self.assertEqual(self.m.unread(1), 0)
        panel = self.wm.spec(show=True, keep_view=False, player_id=1)["panel"]
        self.assertIn("  08:03L OPS: Your ride comes at 08:00", panel)

    def test_loading_in_sends_no_msg_light(self):
        self.c.hooks.clear()
        run(self.wm._hello(1))
        self.assertNotIn("campaignMsgLight", [m for m, _ in self.c.rpcs(1)])


class CallSiteTests(unittest.TestCase):
    """Step 3: the campaign's messages go through the Messenger."""

    def setUp(self):
        from campaign.warmap import Viewer, WarMap
        from tests.test_warmap import World
        from campaign.model import FlightState
        self.c = Calls()
        self.w = World()
        self.wm = WarMap(self.w.state, self.w.theater, self.c.hook)
        self.wm.wire(Messenger(self.c.hook, self.c.miss, lambda: self.w.state.clock))
        self.wm.viewers[1] = Viewer(1, version=MESSAGES_VERSION)
        self.wm.viewers[2] = Viewer(2, version=MESSAGES_VERSION - 1)
        self.w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=self.w.state.clock + 1800,
                      player=True)

    def click(self, pid, key):
        tasks = []
        self.wm.on_player({"kind": "client_click", "player_id": pid, "ucid": f"u{pid}", "name": f"P{pid}",
                           "key": key}, tasks.append)
        for t in tasks:
            run(t)

    def last_spec(self, pid):
        return [a for m, a in self.c.rpcs(pid) if m == "campaignMap"][-1]

    def test_a_join_answers_under_the_button(self):
        self.click(1, "join:f:bai2")
        self.assertEqual(self.c.chats(), [])
        self.assertEqual(self.last_spec(1)["results"]["f:bai2"]["ok"], True)
        self.assertIn("You're BAI2-1", self.last_spec(1)["results"]["f:bai2"]["text"])
        self.click(1, "commit:f:bai2")   # no session here: it can't
        self.assertEqual(self.last_spec(1)["results"]["f:bai2"],
                         {"text": "Getting into the jet isn't available on this server", "ok": False})

    def test_an_older_script_still_gets_the_chat(self):
        self.click(2, "join:f:bai2")
        self.assertEqual(len(self.c.chats()), 1)
        self.assertTrue(self.c.chats()[0][1].startswith("> OPS: You're BAI2-1"))

    def test_a_late_failure_refreshes_the_map(self):
        run(self.wm.result_later(1, "f:bai2", "Commit failed: no jets", ok=False))
        self.assertEqual(self.last_spec(1)["results"]["f:bai2"], {"text": "Commit failed: no jets", "ok": False})
        self.assertFalse(self.last_spec(1)["show"])

    def test_the_hint_is_traffic_not_chat(self):
        self.wm.ucids[1] = "u1"   # player_connect
        run(self.wm._hello(1))
        run(self.wm._hello(1))
        self.assertEqual(self.c.chats(), [])
        hints = [e for e in self.wm.messages.entries if e.key == "hint"]
        self.assertEqual(len(hints), 1)   # once, however often they load in

    def test_fly_with_the_ride_goes_to_the_strip(self):
        run(self.wm._answer(1, "fly", "bai2", "To BAI2-1 by Humvee: front passenger seat"))
        run(self.wm._answer(1, "fly", "bai2", "Fly opens at 02:15"))
        self.assertEqual([m for m, _ in self.c.rpcs(1)], ["campaignStrip", "campaignNotice"])
        self.assertEqual(self.c.rpcs(1)[1][1]["precedence"], "flash")


class ClientScriptTests(unittest.TestCase):
    def test_the_client_script_has_message_traffic(self):
        from pathlib import Path
        lua = (Path(__file__).resolve().parents[1] / "lua" / "client" / "campaign_client.lua").read_text()
        import re
        from campaign.room import ROOM_VERSION
        from campaign.warmap import GOD_VERSION, LIVE_VERSION, TABS_VERSION
        version = int(re.search(r"^local VERSION = (\d+)$", lua, re.M).group(1))
        from campaign.darkroom import CLIENT_VERSION as PHOTO_VERSION
        self.assertEqual(version, ROOM_VERSION + 9)         # the latest: the debrief as a clipboard, in the briefing room (items 16, 70)
        self.assertLessEqual(PHOTO_VERSION, version)    # the darkroom's photos (item 50)
        self.assertGreater(PHOTO_VERSION, LIVE_VERSION)  # then: says when the map is shut
        self.assertGreater(LIVE_VERSION, TABS_VERSION)
        self.assertGreater(TABS_VERSION, GOD_VERSION)
        self.assertIn('"map_hidden"', lua)
        for key in ("spec.status", "spec.tabs", "spec.flights_more"):
            self.assertIn(key, lua)
        self.assertGreaterEqual(version, MESSAGES_VERSION)
        self.assertIn('to_server("campaignClick", "god")', lua)
        for method in ("campaignNotice", "campaignStrip"):
            self.assertIn(f"function RPC.method.{method}(", lua)
        self.assertNotIn("campaignMsgLight", lua)           # dropped in version 34
        self.assertIn('"map_read"', lua)
        self.assertIn("map_spec.results", lua)


class EngineTests(unittest.TestCase):
    def test_the_engine_has_a_messenger_wired_to_the_war_map(self):
        from campaign.persist import dumps, loads
        from campaign.server import Engine, load_scenario
        from campaign.warmap import Viewer
        from tests.test_server import FakeMission, settings
        e = Engine(settings(), load_scenario("southern_syria"), mission_call=FakeMission().call)
        self.assertIn(e.messages, e.systems)
        e.warmap.viewers[7] = Viewer(7, version=MESSAGES_VERSION)
        e.warmap.ucids[7] = "u7"
        e.warmap.tod_offset = 6 * 3600
        self.assertTrue(e.messages.has_script(7))
        self.assertFalse(e.messages.has_script(8))
        self.assertEqual((e.messages.ucid_of(7), e.messages.side_of(7), list(e.messages.viewers())),
                         ("u7", Side.BLUE, [7]))
        self.assertEqual(e.messages.header(Message(P.ROUTINE, S.WING, "x"), 3600), "ROUTINE · WING · 07:00L")
        e.messages._log(Message(P.ROUTINE, S.WING, "kept"))
        e.news("battle at Tafas")   # no event loop: only logged
        self.assertIs(e.warmap.messages, e.messages)
        snap = loads(dumps(e.snapshot()))
        self.assertEqual([x["text"] for x in snap.extra["systems"]["messages"]["entries"]],
                         ["kept", "Battle at Tafas"])


if __name__ == "__main__":
    unittest.main()
