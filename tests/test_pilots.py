"""campaign/pilots.py: what each player has flown (backlog item 16)."""
import asyncio
import json
import unittest

from campaign import pilots as mod
from campaign.model import FlightState, Side
from campaign.pilots import PilotRecords
from campaign.warmap import Viewer, WarMap
from tests.test_debrief import Base as DebriefBase


class Base(DebriefBase):
    def setUp(self):
        super().setUp()
        self.p = self.records()
        self.mig = self.w.flight("mig1", "red_sq", FlightState.ENROUTE)
        self.step(0)

    def records(self):
        return PilotRecords(self.st, debriefs=self.d, intel=self.intel, air_start=lambda: self.air)

    def ev(self, kind, seat=1, f=None, **more):
        super().ev(kind, seat, f, **more)
        f = f or self.f
        self.p.on_event({"kind": kind, "unit": {"name": f"{f.callsign}-{seat}", "group": f.client_group, **more}})

    def step(self, s=60):
        self.later(s)
        self.p.advance(self.st.clock - s, self.st.clock)

    def kill(self, victim="fl:mig1#1", killer="fl:dead1#1", type_="MiG-29A"):
        self.p.on_event({"kind": "kill", "killer": {"name": killer}, "victim": {"name": victim, "type": type_}})

    def text(self, ucid="abc", where=""):
        return "\n".join(self.p.page(Side.BLUE, ucid, where)["lines"])


class SortieTests(Base):
    async def test_a_sortie(self):
        self.up()
        self.step(3600)
        self.assertIn("1 sortie, 1.0 h, 0 landings, 0 jets lost", self.text())
        self.assertIn("1.0 h, flying now", self.text())
        self.ev("land")
        self.ev("takeoff")                 # a bounce: the same landing
        self.step(5)
        self.ev("land")
        self.ev("land")                    # told twice
        self.step(1800)                    # taxiing isn't flying
        self.assertIn("on the ground", self.text())
        self.ev("player_leave_unit")
        self.assertIn("1 sortie, 1.0 h, 1 landing, 0 jets lost", self.text())
        self.assertIn("Colt 4-1 DEAD", self.text())
        self.assertIn("1.0 h, landed", " ".join(self.text().split()))

    async def test_rearmed_and_up_again_is_one_sortie(self):
        self.up()
        for _ in range(2):
            self.step(1800)
            self.ev("land")
            self.step(600)
            self.ev("takeoff")
        self.step(1800)
        self.ev("land")
        self.assertIn("1 sortie, 1.5 h, 3 landings", self.text())

    async def test_a_jet_is_lost_once(self):
        self.up()
        self.step(600)
        self.ev("ejection")
        self.ev("unit_killed")
        self.ev("pilot_dead")
        self.ev("player_leave_unit")
        self.assertIn("0 landings, 1 jet lost", self.text())

    async def test_ways_out_of_a_jet_in_the_air(self):
        self.up(1, 2)
        self.step(600)
        self.p.on_player({"kind": "player_slot", "ucid": "abc", "slot": "41"})    # their own jet
        self.assertIn("flying now", self.text())
        self.p.on_player({"kind": "player_disconnect", "ucid": "abc"})
        self.assertIn("left the jet in the air", " ".join(self.text().split()))
        self.p.on_hello(None, False)
        self.assertIn("flying now", self.text("def"))      # the server restarted, not the mission
        self.p.on_hello(None, True)
        self.assertNotIn("flying now", self.text("def"))
        self.assertIn("0 jets lost", self.text("def"))

    async def test_never_took_off(self):
        self.ev("birth", player="Pilot 1")
        self.ev("player_leave_unit")
        self.assertEqual(self.p.sorties, [])
        self.assertIn("You haven't flown", self.text())

    async def test_an_air_start(self):
        self.air = True
        self.ev("birth", player="Pilot 1")
        self.ev("birth", player="Pilot 1")
        self.ev("land")                    # DCS sends one as it's born
        self.step(3600)
        self.assertIn("1 sortie, 1.0 h, 0 landings", self.text())
        self.ev("land")
        self.assertIn("1 landing,", self.text())

    async def test_the_flight_is_over_without_a_word(self):
        self.up(1, 2)
        self.step(600)
        self.f.state = FlightState.LOST
        await self.p.tick()
        self.assertIn("1 jet lost", self.text())
        self.assertEqual(self.p.flying(), [])

    async def test_a_save(self):
        self.up()
        self.kill()
        self.step(1800)
        saved = json.loads(json.dumps(self.p.export()))
        self.p = self.records()
        self.p.restore(saved)
        self.step(1800)
        self.ev("land")                    # still flying it when the server was back
        self.kill()                        # counted already
        self.assertIn("1 sortie, 1.0 h, 1 landing", self.text())
        self.assertIn("Air-to-air kills: 1 (1 MiG-29A)", self.text())


class KillTests(Base):
    async def test_air_to_air_kills(self):
        self.up(1, 2)
        self.kill()
        self.kill()                        # told twice
        self.kill("fl:mig1#2", type_="Su-24M")
        self.assertIn("Air-to-air kills: 2 (1 MiG-29A, 1 Su-24M)", self.text())
        self.assertIn("Shot down: MiG-29A, Su-24M", self.text())
        self.assertIn("Air-to-air kills: 0", self.text("def"))

    async def test_a_missile_outlives_who_fired_it(self):
        self.up()
        self.ev("unit_killed")
        self.kill()
        self.assertIn("Air-to-air kills: 1", self.text())

    async def test_what_isnt_an_air_to_air_kill(self):
        self.up()
        self.w.flight("ramp", "red_sq", FlightState.PLANNED)
        self.w.flight("ours", "blue_sq", FlightState.ENROUTE)
        self.step()
        self.st.flights["ramp"].state = FlightState.LOST     # the kill comes after its loss
        self.kill("fl:ramp#1")                               # on the ground: a strike's result, not told
        self.kill("fl:ours#1")
        self.kill("gu:red_sa6#1")
        self.kill(killer="fl:mig1#1", victim="fl:dead1#1")
        self.assertIn("Air-to-air kills: 0", self.text())


class TargetTests(Base):
    async def flown(self):
        self.up()
        self.step(600)
        self.site.composition = {}         # what really happened
        self.ev("land")
        self.ev("player_leave_unit")
        self.step()

    async def test_only_what_was_reported(self):
        await self.flown()
        self.assertIn("Targets: 1 given, 0 reported hit, 0 of those seen hit by recon", self.text())
        self.assertIn("not reported yet", self.text())
        self.report("working")
        self.step()
        self.assertIn("none destroyed (reported)", " ".join(self.text().split()))
        self.assertIn("0 reported hit", self.text())

    async def test_the_same_flight_flown_again_has_its_own_report(self):
        await self.flown()
        self.report("destroyed")
        self.step()
        self.d.all[-1].over = True
        await self.flown()
        self.assertEqual([s.targets[0]["state"] for s in self.p.sorties], ["destroyed", None])
        self.report("working")
        self.step()
        self.assertEqual([s.targets[0]["state"] for s in self.p.sorties], ["destroyed", "working"])

    async def test_recon_since(self):
        await self.flown()
        self.report("destroyed")
        self.step()
        self.assertIn("1 reported hit, 0 of those seen", self.text())
        self.intel.looked(Side.BLUE, "red_sa6", "recon")
        self.step()
        self.assertIn("1 reported hit, 1 of those seen hit by recon", self.text())
        self.assertIn("Recon since: destroyed", " ".join(self.text().split()))

    async def test_recon_that_saw_it_whole(self):
        await self.flown()
        self.report("destroyed")
        self.site.composition = {"Kub 2P25 ln": 4, "Kub 1S91 str": 1}
        self.intel.looked(Side.BLUE, "red_sa6", "recon")
        self.step()
        self.assertIn("1 reported hit, 0 of those seen hit by recon", self.text())
        self.assertIn("Recon since: working", " ".join(self.text().split()))


class PageTests(Base):
    async def test_everyone_and_the_next_pilot(self):
        self.up(1, 2)
        p = self.p.page(Side.BLUE, "abc")
        self.assertEqual(p["title"], "Pilot record: Pilot 1")
        self.assertEqual([(b["label"], b["key"], b["ok"]) for b in p["buttons"]],
                         [("Back", "", False), ("More", "", False), ("Next pilot", "pilots:1:0", True),
                          ("Everyone", "pilots:all:0", True)])
        self.assertEqual(self.p.page(Side.BLUE, "abc", "1:0")["title"], "Pilot record: Pilot 2")
        self.assertEqual(self.p.page(Side.BLUE, "abc", "1:0")["buttons"][2]["key"], "pilots:0:0")   # round again
        everyone = self.text(where="all:0")
        self.assertIn("Pilot 1: 1 sortie", everyone)
        self.assertIn("Pilot 2: 1 sortie", everyone)
        self.assertNotIn("abc", json.dumps(self.p.page(Side.BLUE, "abc", "all:0")))      # nobody's id is sent
        self.assertIn("Nobody has flown yet", "\n".join(self.p.page(Side.RED, "abc", "all:0")["lines"]))
        for odd in ("9:9", "x", ":", "all:x", "0:99"):
            self.assertEqual(len(self.p.page(Side.BLUE, "abc", odd)["lines"]), mod.PAGE_LINES)

    async def test_many_sorties_take_pages_and_every_line_fits(self):
        for i in range(25):
            self.up()
            self.kill(f"fl:mig1#{i + 1}")
            self.step(3600)
            self.ev("land")
            self.ev("player_leave_unit")
            self.d.all[-1].over = True
        self.step()
        p, seen, n = self.p.page(Side.BLUE, "abc"), 0, 0
        while True:
            n += 1
            self.assertEqual(len(p["lines"]), mod.PAGE_LINES)
            self.assertLessEqual(max(map(len, p["lines"])), mod.PAGE_CHARS)
            self.assertIn("25 sorties, 25.0 h, 25 landings", p["lines"][0])
            seen += sum(line.startswith("Day ") for line in p["lines"])
            if not p["buttons"][1]["ok"]:
                break
            p = self.p.page(Side.BLUE, "abc", p["buttons"][1]["key"].partition(":")[2])
        self.assertEqual(seen, 25)
        self.assertGreater(n, 3)


class MapTests(Base):
    async def test_the_button_and_the_window(self):
        calls, tasks = [], []

        async def hooks(op, data):
            calls.append(data)
            return {}
        m = WarMap(self.st, self.w.theater, hooks)
        m.records = self.p
        m.viewers = {1: Viewer(1, version=43), 2: Viewer(2, version=42)}
        self.assertTrue(m.spec(show=True, keep_view=True, player_id=1)["pilots"])
        self.assertNotIn("pilots", m.spec(show=True, keep_view=True, player_id=2))
        self.up()
        for key in ("pilots", "pilots:all:0"):
            self.assertTrue(m.on_player({"kind": "client_click", "player_id": 1, "ucid": "abc", "key": key}, tasks.append))
        await asyncio.gather(*tasks)
        self.assertEqual([(c["method"], c["args"][0]["title"]) for c in calls],
                         [("campaignWindow", "Pilot record: Pilot 1"), ("campaignWindow", "Pilot records: everyone")])


if __name__ == "__main__":
    unittest.main()
