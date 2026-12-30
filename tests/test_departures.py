"""Players' jets out to the runway (campaign/departures.py, backlog item 66)."""
import unittest

from campaign import arrivals as ar
from campaign import departures as dp
from campaign.model import FlightState, Pos, SpawnState
from campaign.rides import BaseInfo
from campaign.taxinet import Edge, TaxiNet
from tests import test_dressing as td
from tests.test_taxi_brief import wind


def way(*pts):
    return [Pos(float(x), float(y)) for x, y in pts]


class OutTests(unittest.IsolatedAsyncioTestCase):
    """Uzi 4-1 (Viper) on its stand at "Base", 1000 m north of the field's corner. A taxiway along the stands, y = 60, to the end of
    the runway (09/27, 3 km, along x = 3000) at y = 0."""
    mission = td.DressingTests.mission

    def setUp(self):
        td.DressingTests.setUp(self)
        self.addCleanup(self.patch.stop)
        self.e.airbase_pos = lambda name: Pos(1000.0, 0.0)
        self.e.model_t = 100.0
        self.e.session = self.s
        self.e.weather = wind(90, 10)
        self.net = TaxiNet([Edge(1, 1, 1, 2, way((900, 60), (2900, 60))), Edge(2, 1, 2, 3, way((2900, 60), (3000, -100))),
                            Edge(3, 3, 3, 4, way((3000, -100), (3000, 2900)), runway=True)])
        self.d = self.s.departures

    async def start(self, seats=("Uzi 4-1",)):
        f = self.f
        f.spawn, f.dcs_group = SpawnState.SPAWNED, "Uzi 4 BAI"
        self.e.air._name_client(f, "Uzi 4 BAI", ["Uzi 4-1", "Uzi 4-2"])
        self.e.air.client.add(f.id)
        self.s.rides.bases["Base"] = BaseInfo(self.net)
        self.e.calls.clear()
        self.at(1000, 0, spd=0, names=seats)
        await self.d.tick()

    def at(self, x, y, spd=8.0, hdg=0.0, names=("Uzi 4-1",)):
        self.e.players = [{"name": n, "pos": {"x": x, "y": y + 40 * i}, "spd": spd, "hdg": hdg, "player": n} for i, n in enumerate(names)]

    def texts(self):
        return [d["text"] for d in self.mission("message") if d["audience"] == "group:Uzi 4 BAI"]

    async def test_it_waits_to_be_asked(self):
        await self.start()
        self.assertEqual(self.texts(), [])
        (menu,) = self.mission("menu")
        self.assertEqual((menu["root"], menu["audience"]), ("Ground", "group:Uzi 4 BAI"))
        self.assertEqual([i["key"] for i in menu["items"]], [f"ground:{k}:Uzi 4-1" for k in ("taxi", "again", "runway", "lost")])
        await self.d.tick()
        self.assertEqual(len(self.mission("menu")), 1)      # once

    async def test_the_clearance(self):
        await self.start()
        await self.d.request("Uzi 4-1", "taxi")
        (text,) = self.texts()
        self.assertTrue(text.startswith("GROUND: Uzi 4-1, taxi to runway 09, wind 090 at 10: "), text)
        self.assertIn("to the hold. Hold short of runway 09.", text)
        self.assertNotIn("stand", text)

    async def test_on_the_radio(self):
        """With SRS, the same on the tower's frequencies; the station's up before anything's said."""
        class Air:
            on, opened, said = True, [], []

            def open(self, *a):
                self.opened.append(a)

            def say(self, *a, **k):
                self.said.append((a, k))
        self.e.radio = Air()
        self.d.towers["Base"] = (251.3, 118.6)
        await self.start()
        self.assertEqual(self.e.radio.opened[0], ("Base Ground", (251.3, 118.6)))
        await self.d.request("Uzi 4-1", "runway")
        self.assertEqual(self.e.radio.said, [(("Base Ground", (251.3, 118.6), "Uzi 4-1, Ground. Runway 09, wind 090 at 10."),
                                              {"about": "Uzi 4-1", "urgent": False})])
        self.assertEqual(len(self.texts()), 1)

    async def test_asked_by_voice(self):
        await self.start()
        asked = []

        class Air:
            on = True
            open = staticmethod(lambda *a: None)
            say = staticmethod(lambda name, mhz, text, **k: asked.append(text))
        self.e.radio = Air()
        self.d.towers["Base"] = (251.3,)

        async def said(text):
            n = len(self.texts())
            asked.clear()
            await self.d.on_heard("Base Ground", "Somebody", text)
            return [t.removeprefix("GROUND: Uzi 4-1, ") for t in self.texts()[n:]]
        self.assertEqual((await said("uzi four one ready to taxi"), asked), ([], []))     # not to GROUND, as far as it knows
        (clear,) = await said("ground uzi four one ready to taxi")
        self.assertTrue(clear.startswith("taxi to runway 09"), clear)
        self.assertEqual(await said("runway zero niner uzi four one"), [])                # read back
        self.assertEqual(await said("runway two seven uzi four one"), ["negative, runway 09. Hold short of runway 09."])
        self.assertEqual(await said("uzi four one say again"), [clear])                   # it's just been spoken to
        self.assertEqual(await said("uzi four one which runway"), ["runway 09, wind 090 at 10."])
        self.assertEqual(await said("uzi [unk] lost nine"), [])                           # chatter
        self.assertEqual(await said("ground uzi four one radio check"), ["loud and clear."])
        self.assertEqual(await said("ground [unk] uzi four one"), ["say again?"])
        # Without a callsign, or with nobody's.
        for text in ("ground say again", "ground colt one one ready to taxi"):
            self.assertEqual(await said(text), [])
            self.assertIn(asked[0], dp.WHO)
        was = asked[0]
        self.assertEqual(await said("four two four"), [])                                 # still no callsign
        self.assertIn(asked[0], set(dp.WHO) - {was})
        (text,) = await said("uzi four one")                                              # that's who: it's what they asked for
        self.assertTrue(text.startswith("taxi to runway 09"), text)
        self.assertEqual(await said("ground uzi four one"), ["go ahead."])
        self.d.jets["Uzi 4-1"].spoken_at = -1e9
        self.assertEqual(await said("uzi four one"), [])                                  # nobody's asked them now
        for text in ("say again", "copy", "ground copy", "runway two seven"):
            self.assertEqual((await said(text), asked), ([], []), text)

    async def test_whose_call_it_is(self):
        await self.start(seats=("Uzi 4-1", "Uzi 4-2"))
        unit = lambda *a: getattr(self.d._called(*a), "unit", None)
        self.assertEqual(unit("Base", "Uzi 4-2"), "Uzi 4-2")
        for a in (("Base", "Uzi 4"), ("Base", ""), ("Base", "Uzi 4-3"), ("Elsewhere", "Uzi 4-1")):
            self.assertIsNone(unit(*a), a)
        del self.d.jets["Uzi 4-2"]
        self.assertEqual(unit("Base", "Uzi 4"), "Uzi 4-1")

    async def test_the_menu_asks(self):
        await self.start()
        asked = []
        self.e.background = lambda c: asked.append(c)
        self.d.on_event({"kind": "menu_select", "key": "ground:runway:Uzi 4-1"})
        self.d.on_event({"kind": "menu_select", "key": "ground:runway:Colt 1-1"})    # not here
        self.assertEqual(len(asked), 1)
        await asked[0]
        self.assertEqual(self.texts(), ["GROUND: Uzi 4-1, runway 09, wind 090 at 10."])

    async def test_called_when_its_late(self):
        await self.start()
        clock = self.w.state.clock = self.f.takeoff_time - dp.LATE_CALL_S - 1
        await self.d.tick()
        self.assertEqual(self.texts(), [])
        self.w.state.clock = clock + 2
        await self.d.tick()
        self.assertEqual(len(self.texts()), 1)
        await self.d.tick()
        self.assertEqual(len(self.texts()), 1)

    async def test_a_player_just_in_the_jet_is_let_be(self):
        self.w.state.clock = self.f.takeoff_time - 60
        await self.start()
        self.assertEqual(self.texts(), [])
        self.w.state.clock += dp.SETTLE_S
        await self.d.tick()
        self.assertEqual(len(self.texts()), 1)

    async def test_at_the_hold_the_runway_is_theirs_once(self):
        await self.start()
        await self.d.request("Uzi 4-1", "taxi")
        hold = self.d.jets["Uzi 4-1"].out.hold
        self.assertGreater(3000 - hold.x, 60)
        self.at(hold.x - 10, hold.y)
        await self.d.tick()
        await self.d.tick()
        self.assertEqual(len(self.texts()), 2)
        self.assertIn("runway 09 is yours when it's clear", self.texts()[-1])
        self.assertIn(f"Take-off {self.s.tod(self.f.takeoff_time)}", self.texts()[-1])
        await self.d.request("Uzi 4-1", "again")
        self.assertIn("is yours", self.texts()[-1])

    async def test_say_again_from_where_it_is(self):
        await self.start()
        await self.d.request("Uzi 4-1", "taxi")
        self.at(2000, 60)
        await self.d.request("Uzi 4-1", "again")             # its position's the last tick's: told of the whole way
        await self.d.tick()
        await self.d.request("Uzi 4-1", "again")
        self.assertLess(ar.length(self.d.jets["Uzi 4-1"].way), 1000)
        self.assertTrue(self.texts()[-1].startswith("GROUND: Uzi 4-1, taxi to runway 09"))

    async def test_another_way_when_it_strays(self):
        await self.start()
        await self.d.request("Uzi 4-1", "taxi")
        self.at(2000, 400)
        await self.d.tick()
        self.assertEqual(len(self.texts()), 1)               # not again so soon
        self.e.model_t += 60
        await self.d.tick()
        self.assertEqual(len(self.texts()), 2)

    async def test_two_players_one_clearance(self):
        await self.start(seats=("Uzi 4-1", "Uzi 4-2"))
        self.assertEqual([i["label"] for i in self.mission("menu")[-1]["items"]], ["Uzi 4-1", "Uzi 4-2"])
        self.w.state.clock = self.f.takeoff_time - 60
        await self.d.request("Uzi 4-1", "taxi")
        await self.d.tick()                                   # late, but the flight has asked
        (text,) = self.texts()
        self.assertTrue(text.startswith("GROUND: Uzi 4 flight, taxi to"), text)

    async def test_gone_once_its_off(self):
        await self.start()
        self.s.on_event({"kind": "takeoff", "unit": {"name": "Uzi 4-1", "group": "Uzi 4 BAI"}})
        self.at(3000, 800, spd=5)
        await self.d.tick()
        self.assertEqual((self.d.jets, self.mission("menu")[-1]["items"]), ({}, []))

    async def test_no_taxiways_known(self):
        self.net = None
        await self.start()
        await self.d.request("Uzi 4-1", "taxi")
        self.assertEqual(self.texts(), ["GROUND: Uzi 4-1, taxi at your discretion."])

    async def test_a_jet_in_the_air_isnt_grounds(self):
        self.f.state = FlightState.ENROUTE
        await self.start()
        self.d.on_mission()
        self.at(1000, 0, spd=150)
        await self.d.tick()
        self.assertEqual(self.d.jets, {})


if __name__ == "__main__":
    unittest.main()
