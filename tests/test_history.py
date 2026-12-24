"""campaign/history.py: the war day by day (backlog item 16)."""
import asyncio
import json
import unittest

from campaign import history as mod
from campaign.history import History
from campaign.intel import Intel
from campaign.model import Battle, Feature, GroundRole, Side
from campaign.victory import DAY_S, Victory, WinRule
from campaign.warmap import Viewer, WarMap
from tests.test_warmap import World

NAMES = {Side.BLUE: "Coalition", Side.RED: "Syria"}


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.w = World()
        self.st = self.w.state
        self.st.clock = 3600.0
        self.tanks = self.w.unit("blue_tanks", Side.BLUE, 0, -20_000, {"M-1 Abrams": 10}, GroundRole.ARMOR)
        self.t72 = self.w.unit("red_tanks", Side.RED, 0, 20_000, {"T-72B": 30}, GroundRole.ARMOR)
        self.intel = Intel(self.st, self.w.theater)
        self.victory = Victory(self.st, self.w.theater, {Side.BLUE: WinRule(hold=["red_ab"])}, side_names=NAMES)
        self.h = self.make()
        self.step()

    def make(self):
        return History(self.st, self.w.theater, intel=self.intel, victory=self.victory, side_names=NAMES)

    def step(self, s=60):
        self.st.clock += s
        self.h.advance(self.st.clock - s, self.st.clock)

    def text(self, side=Side.BLUE, day=None, **kw):
        return "\n".join(self.h.page(side, day, **kw)["lines"])


class HistoryTests(Base):
    async def test_a_quiet_day(self):
        self.assertIn("Objectives: Coalition 2, Syria 3\n", self.text())
        self.assertIn("Coalition: 0 vehicles and 0 aircraft lost, 10 vehicles left\n\nNothing to report", self.text())

    async def test_captures_and_failed_attacks(self):
        self.st.battles["east_town"] = Battle("east_town", Side.BLUE, self.st.clock, hours=6)
        self.step()
        self.st.battles.clear()
        self.st.objectives["east_town"].owner = Side.BLUE
        self.st.battles["west_town"] = Battle("west_town", Side.RED, self.st.clock, hours=9)
        self.step()
        self.st.battles.clear()
        self.step()
        for side in (Side.BLUE, Side.RED):     # everyone knows
            self.assertIn("Coalition takes East Town", self.text(side))
            self.assertIn("Syria's attack on West Town fails after 9 h", self.text(side))
            self.assertIn("Coalition 3 (+1), Syria 2 (-1)", self.text(side))
        self.assertNotIn("Coalition's attack", self.text())

    async def test_our_losses_are_ours_to_see(self):
        self.tanks.composition = {"M-1 Abrams": 7}
        self.t72.composition = {}
        self.st.squadrons["blue_sq"].lose([1])
        self.st.squadrons["red_sq"].lose([1, 2])
        self.step()
        self.tanks.composition = {"M-1 Abrams": 9}   # two replacements: not two fewer lost
        self.step()
        text = self.text()
        self.assertIn("Coalition: 3 vehicles and 1 aircraft lost, 9 vehicles left", text)
        self.assertNotIn("Syria:", text)
        self.assertNotIn("red tanks", text)
        self.assertIn("red tanks destroyed as a unit (ours)", self.text(Side.RED))
        text = self.text(truth=True)                 # god view
        self.assertIn("Syria: 30 vehicles and 2 aircraft lost", text)
        self.assertIn("red tanks destroyed as a unit (Syria's)", text)

    async def test_a_runway_and_a_depot_knocked_out(self):
        self.w.theater.objectives["blue_ab"].features[:] = [Feature("rw", "1", 1.0)]
        os_ = self.st.objectives["blue_ab"]
        for down in (0.3, 0.8, 0.9):
            os_.feature_damage["rw"] = down
            self.step()
        self.st.objectives["red_depot"].stores["supply"] = 0.7
        self.step()
        self.assertEqual(self.text().count("Blue Ab's runway: 80% out (ours)"), 1)
        self.assertNotIn("Depot", self.text())
        self.assertIn("Red Depot's stock: 70% destroyed (ours)", self.text(Side.RED))

    async def test_what_we_believe_of_the_enemy(self):
        s = self.intel.strike(Side.BLUE, "red_depot", "f1", "Colt 4")
        self.assertIsNotNone(s)
        self.step()
        self.assertIn("Nothing to report", self.text())      # not known yet
        self.intel.reported(Side.BLUE, "red_depot", "destroyed", "f1", "Colt 4", self.st.clock, {"stock": 1.0})
        self.step()
        self.assertIn("Red Depot: all destroyed (pilot report)", self.text())    # though it still stands
        self.assertNotIn("Red Depot", self.text(Side.RED))
        self.intel.reported(Side.BLUE, "red_depot", "damaged", "f1", "Colt 4", self.st.clock, {"stock": 1.0})
        self.step()
        self.assertIn("some destroyed", self.text())         # the day's latest word on it only
        self.assertNotIn("all destroyed", self.text())

    async def test_days_and_a_save(self):
        self.st.objectives["east_town"].owner = Side.BLUE
        self.step()
        self.step(DAY_S)
        self.st.objectives["east_town"].owner = Side.RED
        saved = json.loads(json.dumps(self.h.export()))
        self.h = self.make()
        self.h.restore(saved)
        await self.h.tick()                                   # what changed while it was off isn't today's news
        self.step()
        self.assertEqual([d.n for d in self.h.days], [1, 2])
        self.assertIn("Coalition takes East Town", self.text(day=1))
        self.assertIn("Coalition 3 (+1)", self.text(day=1))
        p = self.h.page(Side.BLUE)
        self.assertEqual(p["title"], "Campaign history: day 2")
        self.assertEqual([(b["label"], b["key"], b["ok"]) for b in p["buttons"]],
                         [("Earlier", "history:1:0", True), ("Later", "", False), ("Latest", "history:2:0", True)])

    async def test_from_a_campaign_already_going(self):
        self.st.clock = 5 * DAY_S + 60
        h = self.make()
        self.h = h
        self.assertEqual(h.page(Side.BLUE)["title"], "Campaign history: day 6 (kept from day 6)")

    async def test_a_busy_day_takes_more_pages_and_every_line_fits(self):
        for i in range(30):
            self.h.add(self.h.days[-1], f"Coalition takes a town with quite a long name, long enough to wrap, number {i}")
        keys, seen, p = set(), "", self.h.page(Side.BLUE, 1, 0)
        while True:
            self.assertEqual(len(p["lines"]), mod.PAGE_LINES)
            self.assertLessEqual(max(map(len, p["lines"])), mod.PAGE_CHARS)
            seen += "\n".join(p["lines"][3:]) + "\n"
            later = p["buttons"][1]
            if not later["ok"]:
                break
            self.assertNotIn(later["key"], keys)
            keys.add(later["key"])
            _, day, part = later["key"].split(":")
            p = self.h.page(Side.BLUE, int(day), int(part))
        self.assertIn("number 29", " ".join(seen.split()))
        self.assertEqual(seen.count("takes"), 30)
        self.assertEqual(self.h.page(Side.BLUE, 99, 0)["title"][:23], "Campaign history: day 1")

    async def test_the_wars_end_tells_all(self):
        self.t72.composition = {"T-72B": 10}
        self.st.objectives["red_ab"].owner = Side.BLUE
        self.victory.check(self.st.clock)
        self.step()
        self.assertIn("Campaign over: Coalition wins", self.text())
        self.assertIn("Syria: 20 vehicles", self.text())


class MapTests(Base):
    async def test_the_button_and_the_window(self):
        calls, tasks = [], []

        async def hooks(op, data):
            calls.append(data)
            return {}
        m = WarMap(self.st, self.w.theater, hooks)
        m.history = self.h
        m.viewers = {1: Viewer(1, version=42), 2: Viewer(2, version=41)}
        self.assertTrue(m.spec(show=True, keep_view=True, player_id=1)["history"])
        self.assertNotIn("history", m.spec(show=True, keep_view=True, player_id=2))
        for key in ("history", "history:1:0", "history:x:y"):
            self.assertTrue(m.on_player({"kind": "client_click", "player_id": 1, "ucid": "abc", "key": key}, tasks.append))
        await asyncio.gather(*tasks)
        self.assertEqual([c["method"] for c in calls], ["campaignWindow"] * 3)
        self.assertEqual(calls[0]["args"][0]["title"], "Campaign history: day 1")


if __name__ == "__main__":
    unittest.main()
