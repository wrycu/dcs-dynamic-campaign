"""The debrief test tool (tools/debrief_test.py): into the briefing room, with two sorties to debrief."""
import asyncio
import logging
import unittest
from unittest import mock

from campaign.model import FlightState, Side
from campaign.roster import Viewer
from tools.damage_test import make
from tools import debrief_test as dt


class DebriefTestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

        async def mission(op, data, timeout=None):
            return {}

        async def hooks(op, data):
            return {"list": [{"id": 1, "ucid": "u1", "name": "Viper", "side": 2}]} if op == "players" else {}
        self.t = make("A-10C_2", None, test=dt.DebriefTest, mission_call=mission, hooks_call=hooks)
        await self.t.new_flight()
        self.t.up, self.said = True, []
        self.t.say = lambda text, ok=None: self.said.append((ok, text))
        self.t.s.room.slot = "4"

        async def quick(check, seconds):
            for _ in range(200):
                if check():
                    return True
                await asyncio.sleep(0.001)
            return bool(check())
        self.t.until = quick

    async def test_in_the_room_with_two_debriefs(self):
        t = self.t

        async def enter(pid):
            self.assertEqual(t.e.debriefs.form("u1")["waiting"], 2)      # there before the player is, as after a sortie
            t.s.room.inside.add(pid)
            t.s.on_player({"kind": "client_web", "stage": "map", "detail": "debrief: window open", "player_id": pid})
        t.s.room.enter = enter
        with mock.patch.object(t.s, "fly", mock.AsyncMock()) as fly:
            step = asyncio.ensure_future(t.seat())
            targets = []
            for state in ("destroyed", "damaged"):
                while (form := t.e.debriefs.form("u1")) is None:
                    await asyncio.sleep(0.001)
                targets.append(form["targets"][0]["answers"][0])
                self.assertTrue(t.e.debriefs.file("u1", {"id": form["id"], "marks": [{"state": state}]})[0])
            await step
        fly.assert_not_called()                                          # nobody's put in a jet
        self.assertIs(t.flight.state, FlightState.LANDED)
        self.assertNotEqual(targets[0], targets[1])                      # two kinds of question
        self.assertEqual([ok for ok, _ in self.said], [None, True, True, True], self.said)
        self.assertIsNone(t.e.debriefs.form("u1"))
        unit = next(p.target_id for p in t.st.packages.values() if p.target_id in t.st.ground_units and p.id.startswith("pkg_blue_debrief"))
        self.assertEqual(t.e.roster.intel.believed(Side.BLUE, unit)["vehicles"], 0)

    async def test_the_form_is_sent_at_once(self):
        """Not at the next tick: DCS can hold that up for half a minute while it spawns things."""
        e = self.t.e
        e.roster.ucids[1], e.roster.viewers[1] = "u1", Viewer(1, version=56)
        with mock.patch.object(e.roster, "hooks_call", mock.AsyncMock()) as hooks:
            self.t.flown({"u1": "Viper"})
            for _ in range(20):
                await asyncio.sleep(0)
        specs = [c.args[1]["args"][0] for c in hooks.call_args_list if c.args[1].get("method") == "campaignDebrief"]
        self.assertEqual((specs[-1]["debrief"]["waiting"], specs[-1]["show"]), (2, False))

    async def test_it_says_when_the_window_doesnt_open(self):
        async def enter(pid):
            self.t.s.room.inside.add(pid)
        self.t.s.room.enter = enter
        await self.t.seat()
        self.assertIn((False, "the debrief window didn't open (client script 56?)"), self.said)


if __name__ == "__main__":
    unittest.main()
