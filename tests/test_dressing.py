import unittest
from pathlib import Path
from unittest import mock

from campaign.dressing import HANDOVER_TICKS
from campaign import rides
from campaign.model import FlightState, Pos, SpawnState
from campaign.parking import Size, Stand
from campaign.session import Session
from tests.test_rides import FAST, RideEngine
from tests.test_picture import World


def spot(term, x, y, kind=104):
    return {"term": term, "type": kind, "pos": {"x": x, "y": y}, "dist_rw": 100.0}


class DressEngine(RideEngine):
    """Parking at "Base": ramp spots in a row beside the jets, and Uzi 4-1's own spot."""

    def __init__(self, w):
        super().__init__(w)
        self.spots = [spot(t, 1000.0 + 30 * (t - 10), 100.0) for t in range(10, 20)]
        self.spots.append(spot(31, 1000.0, 0.0))   # Uzi 4-1's own spot: never dressed

    async def stands_at(self, airdrome_id):
        return [Stand(Pos(s["pos"]["x"], s["pos"]["y"]), s["type"] == 68, True, 30.0, 30.0) for s in self.spots]

    async def type_size(self, aircraft_type):
        return Size(11.8, 17.1, 5.5)

    async def mission_call(self, op, data):
        if op == "query" and data.get("what") == "parking":
            self.calls.append(("mission", op, data))
            return {"spots": self.spots}
        if op == "query" and data.get("what") == "clear_spots":
            self.calls.append(("mission", op, data))
            return {"spots": [{"x": 1500.0, "y": 500.0}]}
        if op == "query" and data.get("what") == "object_info":
            self.calls.append(("mission", op, data))
            return {"objects": [{"name": n, "exists": True} for n in data["names"]]}
        if op == "query" and data.get("what") == "group" and data.get("group") in getattr(self, "groups", {}):
            self.calls.append(("mission", op, data))
            return {"exists": True, "units": [{"name": n, "pos": {"x": x, "y": y}} for n, x, y in self.groups[data["group"]]]}
        if op == "spawn_group":   # not the Humvee: the probe's stand-in
            self.calls.append(("mission", op, data))
            return {"group": data["group"]["name"], "units": [data["group"]["name"]]}
        return await super().mission_call(op, data)


class DressingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.patch = mock.patch.multiple(rides, **FAST)
        self.patch.start()
        self.w = World()
        self.e = DressEngine(self.w)
        self.e.settings.server.squadron_statics = 6
        self.s = Session(self.e)
        self.s.rides.dcs_dir = Path("/nonexistent")
        self.e.airbases = {"Base": {"name": "Base", "id": 7, "pos": {"x": 1000.0, "y": 0.0}, "category": 0}}
        self.e.dcs_airbase = lambda base_id: "Base"
        self.e.roster.session = self.s
        self.f = self.w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI",
                               takeoff=self.w.state.clock + 1800, player=True)
        self.f.callsign, self.f.aircraft, self.f.committed = "Uzi 4", 2, True
        self.f.player_seats = {1: "abc"}
        self.f.client_group = "Uzi 4 BAI"
        self.e.client_groups = [{"name": "Uzi 4 BAI", "units": [
            {"name": "Uzi 4-1", "id": "41", "skill": "Client", "type": "FA-18C_hornet", "x": 1000.0, "y": 0.0,
             "heading": 0.0},
            {"name": "Uzi 4-2", "id": "42", "skill": "High", "type": "FA-18C_hornet", "x": 1000.0, "y": 40.0,
             "heading": 0.0}]}]
        self.sq = self.w.state.squadrons["blue_sq"]
        self.sq.lose([a.n for a in self.sq.airframes if a.state.name == "DAMAGED"])   # 10 ready (damaged: below)

    def tearDown(self):
        self.patch.stop()

    def mission(self, op):
        return [d for src, o, d in self.e.calls if src == "mission" and o == op]

    def parked(self):
        line = self.s.dressing.lines["blue_sq"]
        return sorted(s.term for s in line.spots if s.static and not s.wreck)

    async def test_the_squadron_is_parked_near_the_jets_up_to_the_cap(self):
        await self.s.on_mission()
        # 10 ready - the flight's 2 = 8, capped at 6; nearest the jets first, never their spot.
        self.assertEqual(self.parked(), [10, 11, 12, 13, 14, 15])
        # Each an uncontrolled aircraft, engines off, on its parking spot (not a static: its tail shows).
        parked = [d["group"] for d in self.mission("spawn_group") if d["group"]["name"].startswith("st:blue_sq_parked")]
        self.assertEqual(len(parked), 6)
        for g in parked:
            self.assertTrue(g["uncontrolled"])
            self.assertEqual(g["route"]["points"][0]["type"], "TakeOffParking")
            self.assertEqual(g["route"]["points"][0]["airdromeId"], 7)
            (u,) = g["units"]
            self.assertEqual(u["type"], "FA-18C_hornet")
            self.assertIn(u["parking"], range(10, 16))
        self.assertFalse([d for d in self.mission("spawn_static") if d["static"]["name"].startswith("st:blue_sq#")])

    async def test_shelters_first(self):
        # Shelters 600 m off come before the ramp beside the jets; one 3 km off doesn't.
        self.e.spots += [spot(50, 1600.0, 0.0, 68), spot(51, 1600.0, 40.0, 68), spot(52, 4000.0, 0.0, 68)]
        self.e.settings.server.squadron_statics = 3
        await self.s.on_mission()
        self.assertEqual(self.parked(), [10, 50, 51])

    async def test_fewer_aircraft_fewer_statics(self):
        self.sq.lose([a.n for a in self.sq.airframes if a.state.name == "DAMAGED"])
        out = self.sq.take(self.sq.aircraft_ready - 4)   # 4 at home: the rest out flying
        await self.s.on_mission()
        self.assertEqual(self.parked(), [10, 11])   # 4 less the flight's 2

    async def test_its_ai_flight_starts_from_the_squadrons_spots(self):
        await self.s.on_mission()
        ai = self.w.flight("cap1", "blue_sq", FlightState.PLANNED, takeoff=self.w.state.clock)
        free = [s for s in self.e.spots if s["term"] not in (31,)]
        offer = self.s.dressing.offer("Base", "blue_sq", free)
        self.assertEqual([s["term"] for s in offer[:6]], [10, 11, 12, 13, 14, 15])
        await self.s.dressing.take("Base", [10, 11])
        removed = [d["name"] for d in self.mission("remove_static")]
        self.assertIn("st:blue_sq#1", removed)
        ai.airframes = self.sq.take(ai.aircraft)   # it spawned
        await self.s.dressing.tick()
        # 8 at home, capped at 6: two more parked further along, not back on the flight's spots.
        self.assertEqual(self.parked(), [12, 13, 14, 15, 16, 17])

    async def test_a_player_flight_takes_its_squadrons_parked_jets_at_random(self):
        from campaign.server import Engine
        await self.s.on_mission()
        self.e.session = self.s
        parked = set(self.parked())   # 10..15
        self.assertEqual({s["term"] for s in self.s.dressing.parked("Base", "blue_sq")}, parked)
        self.assertEqual(self.s.dressing.parked("Base", "red_sq"), [])
        leads = set()
        for _ in range(30):
            t = await Engine.takeoff_for(self.e, self.f, take_dressing=False, anywhere=True)
            terms = [term for term, _ in t.parking]
            self.assertTrue(set(terms) <= parked, terms)            # from the squadron's parked jets
            self.assertEqual(abs(terms[0] - terms[1]), 1, terms)    # side by side
            leads.add(terms[0])
        self.assertGreater(len(leads), 2)   # not the same jets every time
        # Only some of them have a ride from a proper building.
        async def two(airbase, n, *lists):
            return tuple([s for s in x if s["term"] in (12, 13)] for x in lists)
        with mock.patch.object(self.s.rides, "with_a_start", two):
            t = await Engine.takeoff_for(self.e, self.f, take_dressing=False, anywhere=True)
        self.assertEqual({term for term, _ in t.parking}, {12, 13})
        # Not enough parked (the first commit): free spots of the best kind.
        self.e.settings.server.squadron_statics = 1
        self.s.dressing.lines.clear()
        t = await Engine.takeoff_for(self.e, self.f, take_dressing=False, anywhere=True)
        self.assertEqual(len(t.parking), 2)

    async def test_an_ai_flight_takes_its_squadrons_parked_jets_at_random(self):
        from campaign.server import Engine
        await self.s.on_mission()
        self.e.session = self.s
        ai = self.w.flight("cap1", "blue_sq", FlightState.PLANNED, takeoff=self.w.state.clock)
        ai.aircraft = 2
        leads = set()
        for _ in range(30):
            with mock.patch.object(self.s.dressing, "take", mock.AsyncMock()) as take:
                t = await Engine.takeoff_for(self.e, ai)
            terms = [term for term, _ in t.parking]
            self.assertTrue(set(terms) <= set(range(10, 16)), terms)   # the squadron's parked jets
            self.assertEqual(abs(terms[0] - terms[1]), 1, terms)
            take.assert_awaited_once_with("Base", terms)               # their statics go
            leads.add(terms[0])
        self.assertGreater(len(leads), 2)

    async def test_other_flights_get_free_spots_before_the_dressings(self):
        await self.s.on_mission()
        free = [s for s in self.e.spots if s["term"] != 31]
        offer = self.s.dressing.offer("Base", "red_sq", free)
        self.assertEqual([s["term"] for s in offer[:4]], [16, 17, 18, 19])

    async def next_mission(self, run):
        self.e.mission_run = run
        self.e.calls.clear()
        await self.s.on_mission()

    async def wrecks(self):
        """Player at the base: the wrecks laid, (type, x, y)."""
        from types import SimpleNamespace
        from campaign.bubble import Observer
        self.e.air_bubble = SimpleNamespace(observers=[Observer(Pos(1000.0, 0.0))])
        await self.s.wrecks.tick()
        if self.s.wrecks.task is not None:
            await self.s.wrecks.task
        return [(d["static"]["type"], d["static"]["x"], d["static"]["y"]) for d in self.mission("spawn_static")
                if d["static"]["name"].startswith("st:wreck_")]

    async def test_a_parked_jets_wreck_is_on_its_spot_in_the_next_mission_and_nobody_parks_there(self):
        self.e.session = self.s
        await self.next_mission("1")
        spot = next(s for s in self.s.dressing.lines["blue_sq"].spots if s.term == 11)
        self.s.on_event({"kind": "unit_killed", "unit": {"name": spot.static, "category": "unit"}})
        self.assertEqual(await self.wrecks(), [])              # DCS's own is there
        await self.next_mission("2")
        self.assertNotIn(11, [s.term for s in self.s.dressing.lines["blue_sq"].spots])
        self.assertEqual(len(self.parked()), 6)
        self.assertEqual(await self.wrecks(), [("FA-18C_hornet", spot.pos.x, spot.pos.y)])
        self.w.state.clock += 25 * 3600                        # cleared away
        await self.next_mission("3")
        self.assertIn(11, [s.term for s in self.s.dressing.lines["blue_sq"].spots])

    async def test_a_jet_lost_in_a_simulated_strike_gets_its_spot_or_a_free_one(self):
        self.e.session, self.e.airbase_pos = self.s, lambda ab: Pos(1000.0, 0.0)
        sq = self.sq
        with_spot, without = [a for a in sq.airframes if a.state.name == "READY"][:2]
        with_spot.stand = ("Base", 12)
        for a in (with_spot, without):
            self.s.wrecks.struck(sq, a)
            sq.lose([a.n])
        self.assertFalse(any(w.placed for w in self.w.state.vehicle_wrecks))
        self.sq.lose([a.n for a in self.sq.airframes])          # nobody else parked: spots to choose from
        await self.next_mission("1")
        laid = await self.wrecks()
        at = {s["term"]: (s["pos"]["x"], s["pos"]["y"]) for s in self.e.spots}
        self.assertEqual(len(laid), 2)
        self.assertEqual(laid[0][1:], at[12])
        self.assertIn(laid[1][1:], [p for t, p in at.items() if t != 12])
        jets = [(j.pos.x, j.pos.y) for js in self.s.rides.jets.values() for j in js]
        self.assertFalse(set(jets) & {p[1:] for p in laid})     # not where the players' jets are
        await self.next_mission("2")
        self.assertEqual(sorted(await self.wrecks()), sorted(laid))   # the same spots after

    async def test_a_destroyed_static_costs_the_squadron_and_stays_a_wreck(self):
        await self.s.on_mission()
        self.s.on_event({"kind": "unit_killed", "unit": {"name": "st:blue_sq#1", "category": "static"}})
        self.assertEqual(self.sq.aircraft_ready, 9)
        line = self.s.dressing.lines["blue_sq"]
        self.assertTrue(next(s for s in line.spots if s.term == 10).wreck)
        await self.s.dressing.tick()   # 9 - 2 = 7 still over the cap: a new one, not on the wreck
        self.assertEqual(self.parked(), [11, 12, 13, 14, 15, 16])
        self.assertNotIn(10, [s["term"] for s in self.s.dressing.offer("Base", "blue_sq", self.e.spots)])

    async def test_aircraft_home_are_parked_again(self):
        self.sq.lose([a.n for a in self.sq.airframes if a.state.name == "DAMAGED"])
        out = self.sq.take(self.sq.aircraft_ready - 4)   # 4 at home: the rest out flying
        await self.s.on_mission()
        self.sq.home(out[:2], self.w.state.clock + 3600)   # a flight recovered
        await self.s.dressing.tick()
        self.assertEqual(self.parked(), [10, 11, 12, 13])

    async def test_once_the_flight_is_in_dcs_its_jets_are_not_counted_twice(self):
        self.e.settings.server.squadron_statics = 40
        self.assertEqual(self.s.dressing.wanted("blue_sq"), 8)    # 10, less the waiting flight's 2
        self.f.airframes = self.sq.take(2)
        self.f.spawn = SpawnState.SPAWNED      # adopted: ready already less its 2
        self.assertEqual(self.s.dressing.wanted("blue_sq"), 8)

    async def test_each_parked_jet_is_an_airframe_with_its_tail(self):
        await self.s.on_mission()
        line = self.s.dressing.lines["blue_sq"]
        units = {d["group"]["units"][0]["name"]: d["group"]["units"][0] for d in self.mission("spawn_group")
                 if d["group"]["name"].startswith("st:blue_sq_parked")}
        for s in line.spots:
            if s.static:
                self.assertEqual(units[s.static]["onboard_num"], self.sq.tail(s.airframe))
                self.assertEqual(self.sq.airframe(s.airframe).stand, ("Base", s.term))
        # Gone (a flight takes the spot): the aircraft is despawned, not a static removed.
        spot = next(s for s in line.spots if s.static)
        group = spot.group
        await self.s.dressing.unpark(spot)
        self.assertIn({"group": group}, self.mission("despawn_group"))
        await self.s.dressing.sync("blue_sq")
        # Destroyed: that airframe is lost, not another.
        spot = next(s for s in line.spots if s.static)
        self.s.on_event({"kind": "unit_killed", "unit": {"name": spot.static, "category": "static"}})
        self.assertEqual(self.sq.airframe(spot.airframe).state.name, "LOST")

    async def test_a_damaged_airframe_is_parked_in_a_shelter_and_not_flown(self):
        from campaign.model import AirframeState
        self.e.spots += [spot(50, 1600.0, 0.0, 68)]
        out = self.sq.take(4)
        self.sq.hurt(out[0], 0.4)
        self.sq.home(out, self.w.state.clock)              # one of them came home hurt
        n = out[0]
        self.assertIs(self.sq.airframe(n).state, AirframeState.DAMAGED)
        await self.s.on_mission()
        line = self.s.dressing.lines["blue_sq"]
        shelter = next(s for s in line.spots if s.term == 50)
        self.assertEqual(shelter.airframe, n)                 # in the shelter, being repaired
        self.assertNotIn(50, [s["term"] for s in self.s.dressing.parked("Base", "blue_sq")])
        self.assertNotIn(50, [s["term"] for s in self.s.dressing.offer("Base", "blue_sq", self.e.spots)])

    async def test_parked_on_the_same_spot_next_mission(self):
        await self.s.on_mission()
        before = {s.airframe: s.term for s in self.s.dressing.lines["blue_sq"].spots if s.static}
        first = min(before, key=before.get)
        self.sq.lose([first])                  # the one on the best spot is lost (elsewhere)
        # The next mission: the others keep their own spots (rather than all moving up one); the
        # best spot goes to one not parked before.
        await self.s.on_mission()
        after = {s.airframe: s.term for s in self.s.dressing.lines["blue_sq"].spots if s.static}
        self.assertEqual({a: t for a, t in after.items() if a in before}, {a: t for a, t in before.items() if a != first})
        self.assertEqual(len(after), 6)

    async def test_a_spot_is_kept_while_its_aircraft_stays_not_once_it_leaves(self):
        await self.s.on_mission()
        before = {s.airframe: s.term for s in self.s.dressing.lines["blue_sq"].spots if s.static}
        gone = min(before, key=before.get)                     # on the best spot
        self.sq.take(1, prefer=[gone])                         # it flies off (and stays out)
        self.assertIsNone(self.sq.airframe(gone).stand)
        unparked = [a.n for a in self.sq.airframes if a.state.name == "READY" and a.n not in before]
        self.sq.take(len(unparked) - 3, prefer=unparked[3:])   # 3 of the rest at home (2 for the waiting flight)
        await self.s.on_mission()
        after = {s.airframe: s.term for s in self.s.dressing.lines["blue_sq"].spots if s.static}
        self.assertEqual({a: t for a, t in after.items() if a in before}, {a: t for a, t in before.items() if a != gone})
        self.assertEqual(after[unparked[0]], before[gone])     # another has its spot now

    async def test_a_flight_flies_the_airframes_parked_where_it_starts(self):
        from campaign.server import Engine
        await self.s.on_mission()
        self.e.session = self.s
        ai = self.w.flight("cap1", "blue_sq", FlightState.PLANNED, takeoff=self.w.state.clock)
        ai.aircraft = 2
        line = self.s.dressing.lines["blue_sq"]
        by_term = {s.term: s.airframe for s in line.spots if s.static}
        t = await Engine.takeoff_for(self.e, ai)
        self.assertEqual(ai.airframes, [by_term[term] for term, _ in t.parking])

    async def test_the_damaged_go_in_a_shelter_else_out_on_the_tarmac(self):
        # As aircraft, on parking spots (their tails show): a shelter if one's free; if not, the
        # open spot farthest out of the way.
        from campaign.model import AirframeState
        out = self.sq.take(2)
        self.sq.hurt(out[0], 0.5)
        self.sq.home(out, self.w.state.clock)
        n = out[0]
        await self.s.on_mission()
        line = self.s.dressing.lines["blue_sq"]
        spot = next(s for s in line.spots if s.airframe == n)
        self.assertIs(self.sq.airframe(n).state, AirframeState.DAMAGED)
        self.assertIsNotNone(spot.group)                                 # an aircraft
        free = [s.term for s in line.spots if not s.static and not s.wreck]
        self.assertTrue(all(line.spots.index(spot) > line.spots.index(next(x for x in line.spots if x.term == t))
                            for t in free))                              # no shelter here: the farthest open spot
        self.assertNotIn(spot.term, [s["term"] for s in self.s.dressing.parked("Base", "blue_sq")])   # not flown

    async def test_a_static_where_dcs_wont_make_the_aircraft(self):
        from campaign.bridge import BridgeError
        real = self.e.mission_call

        async def call(op, data):
            if op == "spawn_group" and data["group"]["name"].startswith("st:blue_sq_parked"):
                raise BridgeError("no Hornets in the warehouse")
            return await real(op, data)
        self.e.mission_call = call
        await self.s.on_mission()
        self.assertEqual(len(self.parked()), 6)
        line = self.s.dressing.lines["blue_sq"]
        self.assertTrue(all(s.group is None for s in line.spots if s.static))
        self.assertEqual(len([d for d in self.mission("spawn_static") if d["static"]["name"].startswith("st:blue_sq#")]), 6)

    async def test_off_without_the_cap(self):
        self.e.settings.server.squadron_statics = 0
        await self.s.on_mission()
        self.assertEqual(self.s.dressing.lines, {})


class NearTests(DressingTests):
    """Every squadron parked at its airfield while a player is near (backlog item 53)."""

    def setUp(self):
        super().setUp()
        from types import SimpleNamespace
        self.e.settings.server.parked_nm = 40
        self.e.airbases["Red"] = {"name": "Red", "id": 9, "pos": {"x": 200_000.0, "y": 0.0}, "category": 0}
        self.e.dcs_airbase = lambda base_id: {"red_ab": "Red"}.get(base_id, "Base")
        self.e.airbase_pos = lambda name: Pos(**self.e.airbases[name]["pos"]) if name in self.e.airbases else None
        self.red_spots = [spot(t, 200_000.0 + 30 * t, 100.0) for t in range(1, 9)]
        base_call = self.e.mission_call

        async def call(op, data):
            if op == "query" and data.get("what") == "parking" and data.get("airbase") == "Red":
                return {"spots": self.red_spots}
            return await base_call(op, data)
        self.e.mission_call = call

        async def stands_at(airdrome_id):
            return [Stand(Pos(s["pos"]["x"], s["pos"]["y"]), s["type"] == 68, True, 30.0, 30.0)
                    for s in (self.red_spots if airdrome_id == 9 else self.e.spots)]
        self.e.stands_at = stands_at
        self.e.air_bubble = SimpleNamespace(observers=[])

    def player_at(self, x):
        from campaign.bubble import Observer
        self.e.air_bubble.observers = [Observer(Pos(x, 0.0))]

    def red_parked(self):
        line = self.s.dressing.lines.get("red_sq")
        return sorted(s.term for s in line.spots if s.static and not s.wreck) if line else []

    async def test_another_base_is_parked_while_a_player_is_near(self):
        self.player_at(1000.0)                       # at the players' base, 108 nm from Red
        await self.s.on_mission()
        self.assertNotIn("red_sq", self.s.dressing.lines)
        self.player_at(200_000.0 - 35 * 1852)        # 35 nm from Red
        await self.s.dressing.tick()
        self.assertEqual(self.red_parked(), [1, 2, 3, 4, 5, 6])   # 8 at home, capped at 6
        groups = [d for d in self.mission("spawn_group") if d["group"]["name"].startswith("st:red_sq_parked")]
        self.assertEqual(len(groups), 6)
        self.assertEqual({g["group"]["route"]["points"][0]["airdromeId"] for g in groups}, {9})
        self.assertEqual({g["group"]["units"][0]["type"] for g in groups}, {"MiG-29A"})
        self.assertFalse([k for k in self.s.dressing.crews if "red_sq" in k])   # no crew away from the players' jets
        self.player_at(200_000.0 - 45 * 1852)        # 45 nm: inside the margin, they stay
        await self.s.dressing.tick()
        self.assertEqual(len(self.red_parked()), 6)
        self.player_at(200_000.0 - 55 * 1852)        # 55 nm: they go
        await self.s.dressing.tick()
        self.assertEqual(self.red_parked(), [])
        self.assertFalse(self.s.dressing.lines["red_sq"].active)
        gone = {d["group"] for d in self.mission("despawn_group")}
        self.assertTrue({g["group"]["name"] for g in groups} <= gone)
        self.player_at(200_000.0)                    # back: parked again, on their own stands
        await self.s.dressing.tick()
        self.assertEqual(self.red_parked(), [1, 2, 3, 4, 5, 6])
        self.assertEqual(self.s.dressing.parked("Red", "red_sq")[0]["term"], 1)

    async def test_crew_at_another_base_while_a_player_is_close(self):
        self.e.settings.server.ground_crew = True
        self.e.settings.server.crew_nm = 10
        await self.s.on_mission()
        self.player_at(200_000.0 - 35 * 1852)        # 35 nm from Red: parked, no crew
        await self.s.dressing.tick()
        self.assertEqual(len(self.red_parked()), 6)
        self.assertFalse([k for k, c in self.s.dressing.crews.items() if "red_sq" in k and c.names])
        self.player_at(200_000.0 - 5 * 1852)         # 5 nm: crew round some
        await self.s.dressing.tick()
        crewed = [k for k, c in self.s.dressing.crews.items() if "red_sq" in k and c.names]
        self.assertTrue(crewed)
        self.player_at(200_000.0 - 12 * 1852)        # 12 nm: inside the margin, they stay
        await self.s.dressing.tick()
        self.assertEqual([k for k, c in self.s.dressing.crews.items() if "red_sq" in k and c.names], crewed)
        self.player_at(200_000.0 - 20 * 1852)        # 20 nm: they go, the aircraft stay
        await self.s.dressing.tick()
        self.assertFalse([k for k, c in self.s.dressing.crews.items() if "red_sq" in k and c.names])
        self.assertEqual(len(self.red_parked()), 6)

    async def test_the_players_base_stays_with_nobody_seen(self):
        await self.s.on_mission()                    # no telemetry yet: nobody seen
        await self.s.dressing.tick()
        self.assertEqual(self.parked(), [10, 11, 12, 13, 14, 15])
        self.assertNotIn("red_sq", self.s.dressing.lines)

    async def test_off_at_zero(self):
        self.e.settings.server.parked_nm = 0
        self.player_at(200_000.0)
        await self.s.on_mission()
        await self.s.dressing.tick()
        self.assertNotIn("red_sq", self.s.dressing.lines)

    async def test_without_the_ride_too(self):
        self.e.settings.server.ride_to_jet = False
        self.player_at(200_000.0)
        await self.s.on_mission()
        self.assertEqual(self.red_parked(), [1, 2, 3, 4, 5, 6])
        self.assertNotIn("blue_sq", self.s.dressing.lines)   # Base is 108 nm off


class CrewTests(DressingTests):
    """Ground crew round the flight's jets and the parked line (the tests above, with crew on)."""

    def crew(self, key):
        return [d["static"] for d in self.mission("spawn_static") if d["static"]["name"].startswith(f"st:{key}#")]

    async def test_crew_round_the_flights_jets_and_some_parked_ones(self):
        await self.s.on_mission()
        self.assertTrue(self.crew("crew_bai2_1"))
        self.assertTrue(self.crew("crew_bai2_2"))
        parked = [k for k in self.s.dressing.crews if k.startswith("crew_blue_sq_")]
        self.assertTrue(0 < len(parked) <= 6)

    async def test_the_crew_is_what_the_aircraft_is_going_through(self):
        # Back from a sortie: fuelled, then armed, then checked; damaged: a repair crew, heavy
        # when it's badly hurt; the crew changes as the turnaround moves on.
        from campaign.model import TURNAROUND_S
        out = self.sq.take(3)
        self.sq.hurt(out[1], 0.1)
        self.sq.hurt(out[2], 0.6)
        self.sq.home(out, self.w.state.clock)
        await self.s.on_mission()
        line = self.s.dressing.lines["blue_sq"]
        sets = {s.airframe: s.crew_set for s in line.spots if s.static}
        self.assertEqual((sets[out[0]], sets[out[1]], sets[out[2]]), ("fuelling", "repair light", "repair heavy"))
        self.w.state.clock += 50 * 60
        await self.s.dressing.tick()
        self.assertEqual(next(s.crew_set for s in line.spots if s.airframe == out[0]), "arming")
        self.w.state.clock += 60 * 60
        await self.s.dressing.tick()
        self.assertEqual(next(s.crew_set for s in line.spots if s.airframe == out[0]), "checks")
        self.w.state.clock += TURNAROUND_S
        self.sq.turned(self.w.state.clock)
        await self.s.dressing.tick()
        self.assertIn(next(s.crew_set for s in line.spots if s.airframe == out[0]), ("parked", None))

    async def test_a_players_jet_home_gets_a_fuelling_crew_till_it_goes(self):
        from campaign.air import _Live
        await self.s.on_mission()
        f = self.f
        f.state, f.dcs_group = FlightState.LANDED, "Uzi 4 BAI"
        self.e.air._name_client(f, "Uzi 4 BAI", ["Uzi 4-1", "Uzi 4-2"])
        self.e.air.live[f.id] = _Live(names=["Uzi 4-1", "Uzi 4-2"], spawned_at=0.0, started_at=None, dead=set(),
                                      landed={"Uzi 4-1"}, shutdown={"Uzi 4-1"})
        self.e.groups = {"Uzi 4 BAI": [("Uzi 4-1", 1200.0, 300.0)]}
        self.s.on_event({"kind": "engine_shutdown", "unit": {"name": "Uzi 4-1"}})
        await self.s.dressing.tick()
        self.assertTrue(self.crew("crew_bai2_home_1"))
        self.assertTrue(self.s.dressing.crews["crew_bai2_home_1"].home)
        self.e.groups = {"Uzi 4 BAI": []}          # the player left: the jet's gone, and nothing's put in its place
        await self.s.dressing.tick()
        self.assertIn("crew_bai2_home_1", self.s.dressing.crews)
        for _ in range(HANDOVER_TICKS):
            await self.s.dressing.tick()
        self.assertNotIn("crew_bai2_home_1", self.s.dressing.crews)

    async def test_only_the_jets_leaving_keep_a_way_out(self):
        await self.s.on_mission()
        outlines = self.s.dressing.outlines
        flights = [k for k in outlines if k.startswith("crew_bai2_")]
        parked = [k for k in outlines if k.startswith("crew_blue_sq_")]
        self.assertTrue(flights and parked)
        for k in flights:                       # the flight's jets: a lane as wide as their wings
            self.assertGreaterEqual(min(r for _, r in outlines[k][1].circles), 6.0)
        for k in parked:                        # the parked: none (bigger kit can stand in front)
            self.assertEqual(outlines[k][1].circles, ())

    async def test_nothing_in_the_lane_ahead_of_a_jet(self):
        await self.s.on_mission()
        from campaign import ground_crew as gc
        for key, outline in self.s.dressing.outlines.items():
            lane = outline[1]
            for other in self.s.dressing.outlines.values():
                for it in other[2:]:
                    self.assertFalse(gc.touches(it, lane, gap=0.0), f"{it.type} in {key}'s lane")

    async def test_same_crew_each_time(self):
        await self.s.on_mission()
        first = [(d["type"], round(d["x"], 3)) for d in self.crew("crew_bai2_1")]
        self.e.calls.clear()
        await self.s.on_mission()
        self.assertEqual([(d["type"], round(d["x"], 3)) for d in self.crew("crew_bai2_1")], first)

    async def test_a_seats_crew_goes_when_its_jet_moves(self):
        await self.s.on_mission()
        names = list(self.s.dressing.crews["crew_bai2_1"].names)
        self.f.spawn, self.f.state, self.f.dcs_group = SpawnState.SPAWNED, FlightState.TAXI, "Uzi 4 BAI"
        self.e.groups = {"Uzi 4 BAI": [("Uzi 4-1", 1000.0, 1.0), ("Uzi 4-2", 1000.0, 40.0)]}
        await self.s.dressing.tick()
        self.assertIn("crew_bai2_1", self.s.dressing.crews)   # 1 m: still on its spot
        self.e.groups = {"Uzi 4 BAI": [("Uzi 4-1", 1010.0, 0.0), ("Uzi 4-2", 1000.0, 40.0)]}
        await self.s.dressing.tick()
        self.assertNotIn("crew_bai2_1", self.s.dressing.crews)
        self.assertIn("crew_bai2_2", self.s.dressing.crews)
        removed = [d["name"] for d in self.mission("remove_static")]
        self.assertTrue(set(names) <= set(removed))

    async def test_all_of_it_goes_once_the_flight_has_taken_off(self):
        await self.s.on_mission()
        self.f.state = FlightState.ENROUTE
        self.s.rides.jets.pop("bai2")
        await self.s.dressing.tick()
        self.assertFalse([k for k in self.s.dressing.crews if k.startswith("crew_bai2_")])

    async def test_a_parked_jets_crew_goes_with_it(self):
        await self.s.on_mission()
        key = next(k for k in self.s.dressing.crews if k.startswith("crew_blue_sq_"))
        term = int(key.rsplit("_", 1)[1])
        await self.s.dressing.take("Base", [term])
        self.assertNotIn(key, self.s.dressing.crews)

    async def test_crew_round_a_held_ai_flight_goes_as_it_taxis(self):
        await self.s.on_mission()
        ai = self.w.flight("cap9", "blue_sq", FlightState.TAXI, takeoff=self.w.state.clock + 600)
        ai.spawn, ai.dcs_group = SpawnState.SPAWNED, "fl:cap9"
        self.e.groups = {"fl:cap9": [("fl:cap9#1", 2000.0, 300.0), ("fl:cap9#2", 2030.0, 300.0)]}
        await self.s.dressing.dress_flight(ai)
        self.assertTrue(self.crew("crew_cap9_1"))
        self.assertTrue(self.crew("crew_cap9_2"))
        await self.s.dressing.tick()   # held: still parked
        self.assertIn("crew_cap9_1", self.s.dressing.crews)
        self.e.groups = {"fl:cap9": [("fl:cap9#1", 2000.0, 310.0), ("fl:cap9#2", 2030.0, 300.0)]}
        await self.s.dressing.tick()   # started: #1 moves off
        self.assertNotIn("crew_cap9_1", self.s.dressing.crews)
        self.assertIn("crew_cap9_2", self.s.dressing.crews)
        ai.state = FlightState.ENROUTE
        await self.s.dressing.tick()
        self.assertFalse([k for k in self.s.dressing.crews if k.startswith("crew_cap9_")])
        self.assertIn("crew_bai2_1", self.s.dressing.crews)   # the players' jets keep theirs

    async def test_off_with_the_setting(self):
        self.e.settings.server.ground_crew = False
        await self.s.on_mission()
        self.assertEqual(self.s.dressing.crews, {})


class ArmedStandInTests(unittest.IsolatedAsyncioTestCase):
    """The jets the ride drives to: uncontrolled AI jets with the flight's loadout."""
    tearDown = DressingTests.tearDown
    mission = DressingTests.mission

    def setUp(self):
        DressingTests.setUp(self)
        self.e.settings.server.squadron_statics = 0
        self.e.settings.server.ground_crew = False
        for u, term in zip(self.e.client_groups[0]["units"], (31, 32)):
            u["parking"] = term
        self.f.loadout = "AIM-9M*2, AIM-7M*2, FUEL*2"

    def groups(self):
        return [d["group"] for d in self.mission("spawn_group")]

    async def test_each_jet_is_an_uncontrolled_ai_jet_with_the_loadout_on_its_spot(self):
        await self.s.on_mission()
        gs = {g["name"]: g for g in self.groups()}
        self.assertEqual(set(gs), {"Stand-in Uzi 4-1", "Stand-in Uzi 4-2"})
        g = gs["Stand-in Uzi 4-1"]
        self.assertTrue(g["uncontrolled"])
        self.assertEqual(g["route"]["points"][0]["type"], "TakeOffParking")
        self.assertEqual(g["route"]["points"][0]["airdromeId"], 7)
        u = g["units"][0]
        self.assertEqual((u["parking"], u["x"], u["y"], u["type"]), (31, 1000.0, 0.0, "FA-18C_hornet"))
        self.assertTrue(u["payload"]["pylons"])
        self.assertFalse([d for d in self.mission("spawn_static") if d["static"]["name"].startswith("Stand-in")])

    async def test_it_goes_as_the_player_gets_in(self):
        await self.s.on_mission()
        before = len(self.mission("despawn_group"))
        await self.s.rides.getting_in(self.f, 1)   # the first player: the AI seat's goes too
        self.assertEqual(sorted(d["group"] for d in self.mission("despawn_group")[before:]),
                         ["Stand-in Uzi 4-1", "Stand-in Uzi 4-2"])
        self.assertFalse(any(j.up or j.group for j in self.s.rides.jets["bai2"]))

    async def test_a_static_if_dcs_wont_make_it(self):
        async def refuse(op, data, orig=self.e.mission_call):
            if op == "spawn_group":
                raise rides.BridgeError("DCS created no units")
            return await orig(op, data)
        self.e.mission_call = refuse
        await self.s.on_mission()
        names = [d["static"]["name"] for d in self.mission("spawn_static")]
        self.assertIn("Stand-in Uzi 4-1", names)
        self.assertIsNone(self.s.rides.jets["bai2"][0].group)

    async def test_statics_with_the_setting_off(self):
        self.e.settings.server.armed_stand_ins = False
        await self.s.on_mission()
        self.assertEqual(self.groups(), [])
        self.assertIn("Stand-in Uzi 4-1", [d["static"]["name"] for d in self.mission("spawn_static")])


if __name__ == "__main__":
    unittest.main()
