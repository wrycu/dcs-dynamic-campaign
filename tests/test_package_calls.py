"""What a package's AI flights say in a fight (campaign/package_calls.py)."""
import random
import unittest
from types import SimpleNamespace
from unittest import mock

from campaign import package_calls as pc
from campaign.model import FlightState, GroundOrder, GroundRole, GroundUnit, Pos, Side, SpawnState

NM = pc.NM


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        def flight(fid, callsign, x):
            return SimpleNamespace(id=fid, callsign=callsign, package_id="p", spawn=SpawnState.SPAWNED, state=FlightState.ENROUTE, aircraft=2, pos=Pos(x, 0.0), hdg=0.0)
        self.me, self.ai, self.other = flight("me", "Colt 4", 0.0), flight("ai", "Uzi 4", NM), flight("other", "Ford 1", 2 * NM)
        self.st = SimpleNamespace(clock=1000.0, flights={f.id: f for f in (self.me, self.ai, self.other)},
                                  packages={"p": SimpleNamespace(id="p", flight_ids=["me", "ai", "other"])}, ground_units={
            "sam": GroundUnit("sam", Side.RED, "Tha'lah: SA-6 battery", GroundRole.SAM, {}, Pos(0.0, 8 * NM), "x", GroundOrder.HOLD)})
        self.live = {f.id: SimpleNamespace(jets=[(1, f.pos.x, f.pos.y, 6000.0, 0.0)]) for f in self.st.flights.values()}
        self.said, self.ops, self.short, self.good_for = [], [], [], []
        self.server = SimpleNamespace(ai_sam_warnings=False, ai_missile_warnings=False)
        desk = SimpleNamespace(package=lambda f, text, must=False, short="", about="", good_for=None: (
            self.said.append((f.id, text, must)), self.short.append(short), self.good_for.append(good_for)),
                               to_package=lambda pid, text, about: self.ops.append(text))
        names = {f"fl:{f}#{n}": (f, n) for f in self.st.flights for n in (1, 2)}
        self.e = SimpleNamespace(state=self.st, air=SimpleNamespace(client={"me"}, ident=names.get, live=self.live), settings=SimpleNamespace(server=self.server), diverts=SimpleNamespace(desk=desk),
                                 scenario=SimpleNamespace(magvar=5.0, sd=SimpleNamespace(center="mid"),
                                     theater=SimpleNamespace(objectives={"mid": SimpleNamespace(pos=Pos(0.0, 0.0))})))
        self.c = pc.PackageCalls(self.e)
        self.enterContext(mock.patch.object(random, "random", return_value=0.0))
        self.enterContext(mock.patch.object(random, "choice", lambda x: x[0]))

    def fires(self, call, who="fl:ai#1", target=None):
        self.c.on_event({"kind": "launch", "shooter": {"name": who}, "call": call, "target": {"name": target} if isinstance(target, str) else target})

    def shot(self, target, shooter="gu:sam#3"):
        self.c.on_event({"kind": "shot", "shooter": {"name": shooter}, "target": {"name": target}})

    def texts(self):
        return [t for _, t, _ in self.said]

    async def test_missiles(self):
        self.fires("arm", target="gu:sam#1")
        self.fires("arm", target="gu:sam#1")                    # its second right after: the same call
        self.fires("arm", who="fl:ai#2")
        self.fires("fox3")
        self.st.clock += 30
        self.fires("fox2")
        self.st.clock += pc.FIGHT_S
        self.fires("fox1")
        self.assertEqual(self.texts(), ["Uzi 4-1, magnum, SA-6.", "Uzi 4-2, magnum.", "Uzi 4-1, engaging bandit, fox three.", "Uzi 4-1, fox two.",
                                        "Uzi 4-1, engaging bandit, fox one."])

    async def test_whom_it_engages(self):
        self.fires("fox3", target={"name": "fl:x#1", "type": "MiG-29A", "pos": {"x": 30 * NM, "y": 30 * NM}, "alt": 5500.0})
        self.assertEqual(self.texts(), ["Uzi 4-1, engaging Fulcrum, bullseye 040 for 42 miles, 18,000 ft, fox three."])
        self.assertEqual(self.short, ["Uzi 4-1, engaging, fox three."])
        for type_, want in (("Su-27", "Flanker, "), ("MiG-23MLD", "Flogger, "), ("F-14A", "bandit, "), ("", "bandit, ")):
            self.assertEqual(self.c.bandit({"type": type_}), want)
        self.assertEqual(self.c.bandit({"type": "Su-24M", "pos": {"x": 9.0, "y": 0.0}, "alt": 30.0}), "Fencer, at the bullseye, 1,000 ft, ")

    async def test_players_talk_for_themselves_and_only_to_players(self):
        self.fires("fox3", who="fl:me#1")
        self.me.state = FlightState.LANDED
        self.fires("fox3")
        self.shot("fl:ai#1")
        self.assertEqual(self.said, [])

    async def test_a_loss_waits_for_the_chute(self):
        for kind in ("unit_killed", "unit_killed", "ejection"):
            self.c.on_event({"kind": kind, "unit": {"name": "fl:ai#2"}})
        await self.c.tick()
        self.assertEqual(self.said, [])
        self.st.clock += pc.CHUTE_S
        await self.c.tick()
        await self.c.tick()
        self.assertEqual(self.said, [("ai", "Uzi 4, Uzi 4-2 is down, one chute.", True)])

    async def test_who_says_it(self):
        self.c.on_event({"kind": "unit_killed", "unit": {"name": "fl:ai#1"}})
        self.ai.state = FlightState.LOST
        self.st.clock += pc.CHUTE_S
        await self.c.tick()
        self.assertEqual(self.said, [("other", "Ford 1, Uzi 4-1 is down, no chute seen.", True)])
        self.c.on_event({"kind": "unit_killed", "unit": {"name": "fl:other#1"}})
        self.other.state = FlightState.LOST
        self.st.clock += pc.CHUTE_S
        await self.c.tick()
        self.assertEqual(self.ops, ["Package, Ops. Ford 1-1 is down, no chute seen."])

    async def test_a_sam_launch(self):
        self.shot("fl:ai#2")
        self.shot("fl:ai#1")                                    # the same salvo
        self.shot("fl:me#1")
        self.assertEqual(self.texts(), ["Uzi 4-2, SAM launch, SA-6, defending.",
                                        "Colt 4-1, Uzi 4. SAM launch, SA-6, 080 for 8 miles, go defensive!"])
        self.assertEqual(self.short, ["Uzi 4-2, defending.", "Colt 4-1, go defensive!"])
        self.assertEqual(self.good_for, [pc.WARN_S] * 2)

    async def test_warning_each_other_of_sams(self):
        self.server.ai_sam_warnings = True
        self.shot("fl:ai#2")
        self.st.clock += pc.SITE_AGAIN_S
        self.live["ai"].jets = [(2, NM, 0.0, 6000.0, 0.0)]       # alone
        self.live["other"].jets = [(1, 60 * NM, 0.0, 6000.0, 0.0)]    # too far to see it
        self.shot("fl:ai#2")
        self.assertEqual(self.said, [("ai", "Uzi 4-2, SAM launch, SA-6, 090 for 8 miles, go defensive!", False),
                                     ("ai", "Uzi 4-2, SAM launch, SA-6, defending.", False)])

    def missile(self, target, miles=12, call="fox1", type_="MiG-29A", name="red#1"):
        self.c.on_event({"kind": "launch", "shooter": {"name": name, "type": type_, "coalition": 1, "pos": {"x": 0.0, "y": miles * NM}},
                         "call": call, "target": {"name": target}})

    async def test_an_enemy_aircrafts_missile(self):
        self.missile("fl:me#1")
        self.missile("fl:me#1")                                 # its second
        self.missile("fl:ai#1")                                 # not called unless asked for
        self.assertEqual(self.said, [("ai", "Colt 4-1, Uzi 4. Missile launch, Fulcrum, 080 for 12 miles, go defensive!", False)])
        self.said.clear()
        self.missile("fl:me#1", miles=3, name="red#2")          # no time for more
        self.missile("fl:me#1", call="fox2", name="red#3")      # a heat-seeker, too far off to be seen
        self.assertEqual(self.texts(), ["Colt 4-1, go defensive!"])
        self.said.clear()
        self.server.ai_missile_warnings = True
        self.missile("fl:ai#1", name="red#4", type_="F-14A")
        self.assertEqual(self.said, [("other", "Uzi 4-1, Ford 1. Missile launch, 090 for 12 miles, go defensive!", False)])

    async def test_a_wingman_calls_it(self):
        self.server.ai_missile_warnings = True
        self.live["other"].jets = []
        self.live["ai"].jets = [(1, 0.0, 0.0, 6000.0, 90.0), (2, NM, 0.0, 6000.0, 90.0)]
        self.missile("fl:ai#1")
        self.live["ai"].jets = [(1, 0.0, 0.0, 6000.0, 90.0)]    # alone: nobody warns itself
        with self.assertLogs("campaign", "INFO") as logs:
            self.missile("fl:ai#1", name="red#2")
        self.assertEqual(self.texts(), ["Uzi 4-1, missile launch, Fulcrum, 090 for 12 miles, go defensive!"])
        self.assertIn("isn't called: nobody of the package could see it", logs.output[0])

    async def test_nobody_sees_behind(self):
        for f, y in (("ai", NM), ("other", 2 * NM)):
            self.live[f].jets = [(1, y, 0.0, 6000.0, 270.0)]
        self.missile("fl:me#1")
        self.assertEqual(self.said, [])
        self.live["other"].jets = [(1, 2 * NM, 0.0, 6000.0, 0.0)]
        self.missile("fl:me#1", name="red#2")
        self.assertEqual([fid for fid, _, _ in self.said], ["other"])

    async def test_a_launch_nobody_saw(self):
        random.random.return_value = 0.9
        self.shot("fl:me#1")
        random.random.return_value = 0.0
        self.shot("fl:me#1")                                    # nor its next missile
        self.assertEqual(self.said, [])
        self.st.clock += pc.SITE_AGAIN_S
        self.live["ai"].jets = self.live["other"].jets = [(1, 60 * NM, 0.0, 6000.0, 0.0)]
        self.shot("fl:me#1")
        self.assertEqual(self.said, [])


if __name__ == "__main__":
    unittest.main()
