"""campaign/intel.py: what each side believes of the targets it struck (backlog item 28, BDA)."""
import random
import unittest

from campaign import intel as intel_mod
from campaign.air_war import AirWar
from campaign import picture
from campaign.intel import Intel
from campaign.picture import Picture
from campaign.model import FlightState, GroundRole, Pos, Side
from campaign.settings import server_config
from tests.test_picture import World, infos

SA6 = {"Kub 2P25 ln": 4, "Kub 1S91 str": 1, "ZSU-23-4 Shilka": 2}


class IntelTests(unittest.TestCase):
    def setUp(self):
        self.w = World()
        self.said, self.bda = [], []
        self.intel = Intel(self.w.state, self.w.theater, report=lambda side, kind, text: self.said.append((side, text)) if kind == "claim" else self.bda.append(text))
        self.site = self.w.unit("red_sa6", Side.RED, 0, 40_000, dict(SA6), GroundRole.SAM)
        self.tanks = self.w.unit("red_tanks", Side.RED, 0, 30_000, {"T-72B": 30}, GroundRole.ARMOR)
        self.f = self.w.flight("dead1", "blue_sq", FlightState.ON_STATION, mission="DEAD")

    def advance(self, dt=60.0):
        t0 = self.w.state.clock
        self.w.state.clock += dt
        self.intel.advance(t0, self.w.state.clock)

    def test_struck_is_unknown_and_believed_as_before(self):
        s = self.intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4")
        self.site.composition["Kub 2P25 ln"] = 0            # it worked
        s.killed = 4
        b = self.intel.belief(Side.BLUE, "red_sa6")
        self.assertTrue(b.unknown)
        self.assertEqual(self.intel.believed(Side.BLUE, "red_sa6"),
                         {"launchers": 4, "radars": 1, "can_fire": True, "cls": "SA-6", "vehicles": 7})
        self.assertIsNone(self.intel.believed(Side.RED, "red_sa6"))   # their own: no belief
        self.assertIsNone(self.intel.believed(Side.BLUE, "red_tanks"))   # not struck: known as before
        self.assertEqual([x.target_id for x in self.intel.unknown(Side.BLUE)], ["red_sa6"])

    def test_the_flight_claims_when_its_back(self):
        s = self.intel.strike(Side.BLUE, "red_tanks", "dead1", "Colt 4")
        s.killed = 6
        self.advance()
        self.assertEqual(self.said, [])                     # still out there
        self.f.state = FlightState.LANDED
        self.advance()
        self.advance()
        self.assertEqual(len(self.said), 1)                 # once
        side, text = self.said[0]
        self.assertIs(side, Side.BLUE)
        self.assertRegex(text, r"^Colt 4 back: claims \d+ vehicles destroyed at red tanks\. BDA pending$")
        claimed = s.claim["killed"]
        self.assertTrue(6 * intel_mod.CLAIM_LOW - 1 <= claimed <= 6 * intel_mod.CLAIM_HIGH + 1)
        self.assertTrue(self.intel.belief(Side.BLUE, "red_tanks").unknown)   # a claim isn't BDA

    def test_a_flight_lost_says_nothing(self):
        self.intel.strike(Side.BLUE, "red_tanks", "dead1", "Colt 4").killed = 3
        self.f.state = FlightState.LOST
        self.advance()
        self.assertEqual(self.said, [])
        self.assertEqual(self.intel.pending, [])
        self.assertTrue(self.intel.belief(Side.BLUE, "red_tanks").unknown)

    def test_ground_contact_sees_roughly(self):
        self.intel.strike(Side.BLUE, "red_tanks", "dead1", "Colt 4")
        self.tanks.composition["T-72B"] = 23
        self.advance()
        self.assertTrue(self.intel.belief(Side.BLUE, "red_tanks").unknown)   # nobody near
        self.w.unit("blue_mech", Side.BLUE, 0, 30_000 - 10_000, {"M-2 Bradley": 12}, GroundRole.MECH)
        self.advance()
        b = self.intel.belief(Side.BLUE, "red_tanks")
        self.assertFalse(b.unknown)
        self.assertEqual((b.look.source, b.seen["vehicles"]), ("contact", 25))   # about 25, not 23

    def test_a_site_that_fires_is_alive(self):
        self.intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4")
        self.intel.fired(Side.BLUE, self.site)
        b = self.intel.belief(Side.BLUE, "red_sa6")
        self.assertFalse(b.unknown)
        self.assertEqual((b.look.source, b.seen["can_fire"]), ("fired", True))
        self.intel.fired(Side.BLUE, self.tanks)            # not struck: nothing to learn

    def test_recon_after_the_strike_and_the_claim_still_comes(self):
        self.intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4").killed = 4
        self.site.composition["Kub 2P25 ln"] = 0
        b = self.intel.looked(Side.BLUE, "red_sa6", "recon")
        self.assertEqual(b.seen["can_fire"], False)
        self.assertFalse(b.unknown)
        self.f.state = FlightState.LANDED
        self.advance()
        self.assertEqual(len(self.said), 1)
        self.assertNotIn("BDA pending", self.said[0][1])   # it's been looked at

    def test_beliefs_go_once_general_intel_catches_up(self):
        self.intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4")
        self.advance(intel_mod.INTEL_CATCHUP_H * 3600 - 120)
        self.assertIsNotNone(self.intel.belief(Side.BLUE, "red_sa6"))
        self.advance(240)
        self.assertIsNone(self.intel.belief(Side.BLUE, "red_sa6"))

    def test_the_beliefs_survive_a_save(self):
        self.intel.strike(Side.BLUE, "red_ab", "dead1", "Colt 4").hits = True
        self.intel.strike(Side.BLUE, "red_tanks", "dead1", "Colt 4").killed = 2
        self.intel.looked(Side.BLUE, "red_tanks", "recon")
        other = Intel(self.w.state, self.w.theater)
        other.restore(self.intel.export())
        self.assertEqual(other.export(), self.intel.export())
        self.assertEqual(other.belief(Side.BLUE, "red_ab").kind, intel_mod.AIRBASE)
        self.assertEqual(other.belief(Side.BLUE, "red_ab").seen, {"runway": 1.0, "aircraft": 8})

    def test_a_dcs_kill_is_a_strike(self):
        f = self.w.flight("cas2", "blue_sq", FlightState.ON_STATION, mission="CAS")
        for n in (1, 2):
            self.intel.on_event({"kind": "kill", "killer": {"name": "fl:cas2#1"}, "victim": {"name": f"gu:red_tanks#{n}"},
                                 "weapon": "Mk-82"})
        self.intel.on_event({"kind": "kill", "killer": {"name": "gu:red_tanks#3"}, "victim": {"name": "fl:cas2#2"}})
        b = self.intel.belief(Side.BLUE, "red_tanks")
        self.assertEqual([(s.flight_id, s.killed) for s in b.strikes], [("cas2", 2)])   # one strike, both kills
        self.assertEqual(f.callsign, b.strikes[0].callsign)

    def test_a_dcs_loss_before_its_kill_is_put_back(self):
        # DCS may report the loss (unit_killed: off the formation) before the kill: what was there
        # before the strike still counts the victim.
        self.w.flight("cas2", "blue_sq", FlightState.ON_STATION, mission="CAS")
        self.intel.on_event({"kind": "unit_killed", "unit": {"name": "gu:red_tanks#4", "type": "T-72B"}})
        self.tanks.composition["T-72B"] = 29
        self.intel.on_event({"kind": "kill", "killer": {"name": "fl:cas2#1"},
                             "victim": {"name": "gu:red_tanks#4", "type": "T-72B"}})
        b = self.intel.belief(Side.BLUE, "red_tanks")
        self.assertEqual(b.seen["vehicles"], 30)
        self.assertEqual(self.tanks.composition["T-72B"], 29)   # only measured with it back
        self.assertEqual(b.strikes[0].killed, 1)

    def test_a_sam_shot_in_dcs_is_alive(self):
        self.intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4")
        self.intel.on_event({"kind": "shot", "shooter": {"name": "gu:red_tanks#1"}, "target": {"name": "fl:dead1#1"}})
        self.intel.on_event({"kind": "shot", "shooter": {"name": "gu:red_sa6#2"}, "target": {"name": "fl:nope#1"}})
        self.assertTrue(self.intel.belief(Side.BLUE, "red_sa6").unknown)   # not the site, or no flight
        self.intel.on_event({"kind": "shot", "shooter": {"name": "gu:red_sa6#2"}, "target": {"name": "fl:dead1#1"}})
        b = self.intel.belief(Side.BLUE, "red_sa6")
        self.assertEqual((b.unknown, b.look.source), (False, "fired"))
        self.assertEqual(self.bda[-1], "BDA red sa6: fired on our aircraft: working")

    def test_recon_in_dcs(self):
        # A RECON flight in DCS: telemetry takes it past its RECON waypoint (never skipped), the
        # air war takes the film, and the BDA comes when it lands.
        from campaign.air import AirConfig, AirSpawner
        from campaign.model import SpawnState, Waypoint
        air = AirWar(self.w.state, self.w.theater, {})
        air.intel = self.intel
        spawner = AirSpawner(self.w.state, None, AirConfig())
        spawner.on_passed = air.on_dcs_waypoint
        self.intel.strike(Side.BLUE, "red_tanks", "dead1", "Colt 4").killed = 7
        self.tanks.composition["T-72B"] = 23
        r = self.w.flight("recon1", "blue_sq", FlightState.ENROUTE, mission="RECON")
        r.spawn = SpawnState.SPAWNED
        r.waypoints = [Waypoint(Pos(0, 0), 5000), Waypoint(Pos(0, 30_000), 5000, action="RECON",
                                                            params={"target_id": "red_tanks"}),
                       Waypoint(Pos(0, 60_000), 5000), Waypoint(Pos(0, -60_000), 0, action="LAND")]
        r.next_wp = 0
        r.pos = Pos(0, 59_000)              # near the waypoint after it: not past the look
        spawner._track_route(r, [])
        self.assertEqual(r.next_wp, 0)
        r.pos = Pos(0, 2_000)
        spawner._track_route(r, [])
        r.pos = Pos(0, 31_000)
        spawner._track_route(r, [])
        self.assertEqual(r.next_wp, 2)
        self.assertTrue(self.intel.recon_out(Side.BLUE, "red_tanks"))
        self.advance()
        self.assertTrue(self.intel.belief(Side.BLUE, "red_tanks").unknown)   # the film isn't back
        r.state = FlightState.LANDED
        self.advance()
        b = self.intel.belief(Side.BLUE, "red_tanks")
        self.assertEqual((b.unknown, b.look.source, b.seen["vehicles"]), (False, "recon", 23))
        self.assertEqual(self.bda[-1], f"BDA red tanks: 23 vehicles (recon, {r.callsign})")

    def test_the_air_war_out_of_dcs_records_its_strikes(self):
        air = AirWar(self.w.state, self.w.theater, {})
        air.intel = self.intel
        self.w.state.ground_units.pop("red_sa6")   # nothing shooting back
        air._hit(self.f, self.tanks, random.Random(3))
        b = self.intel.belief(Side.BLUE, "red_tanks")
        self.assertEqual(b.seen["vehicles"], 30)          # before the bombs
        self.assertEqual(b.strikes[0].killed, 30 - self.tanks.composition.get("T-72B", 0))


class MapTests(unittest.TestCase):
    """Step 3: the picture draws what the side believes (god view: the truth)."""

    def setUp(self):
        self.w = World()
        self.intel = Intel(self.w.state, self.w.theater)
        self.site = self.w.unit("red_sa6", Side.RED, 0, 40_000, dict(SA6), GroundRole.SAM)
        self.w.flight("dead1", "blue_sq", FlightState.ON_STATION, mission="DEAD")

    def picture(self, **kw):
        return self.w.picture(intel=self.intel, **kw)

    def site_objects(self, spec):
        icon = next(o for o in spec["objects"] if o["kind"] == "icon" and o["sym"].startswith("sam")
                    and round(o["y"]) == 40_000)
        ring = spec["objects"][spec["objects"].index(icon) + 1]
        return icon, ring

    def kill_the_site(self):
        self.intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4").killed = 7
        self.site.composition = {t: 0 for t in self.site.composition}

    def test_a_site_struck_is_drawn_as_it_was_until_assessed(self):
        self.kill_the_site()
        spec = self.picture()
        icon, ring = self.site_objects(spec)
        self.assertEqual(icon["label"], "SA-6 ?")
        self.assertIn("Struck 02:05 (Colt 4): result unknown", icon["info"])
        self.assertEqual((ring["style"], ring["color"]), ("dash", [1.0, 0.3, 0.25, 1.0]))   # still a threat
        pic = Picture(self.w.state, self.w.theater, Side.BLUE, intel=self.intel)
        pic.build()
        self.assertEqual([u.id for u, *_ in pic.enemy_ad], ["red_sa6"])   # on the routes and the kneeboard

    def test_a_site_assessed_dead_is_dotted_grey_and_no_threat(self):
        self.kill_the_site()
        self.w.state.clock += 1800
        self.intel.looked(Side.BLUE, "red_sa6", "recon", by="Dodge 6")
        self.w.state.clock += 3 * 3600
        icon, ring = self.site_objects(self.picture())
        self.assertEqual(icon["label"], "SA-6")
        self.assertIn("Believed destroyed\nBDA 02:35, 3 h old (recon): destroyed", icon["info"])
        self.assertEqual((ring["style"], ring["color"], ring["r"]), ("dot", picture.GREY, round(icon_range(self.site))))
        pic = Picture(self.w.state, self.w.theater, Side.BLUE, intel=self.intel)
        pic.build()
        self.assertEqual(pic.enemy_ad, [])

    def test_a_site_believed_dead_that_isnt_shows_as_dead(self):
        self.intel.strike(Side.BLUE, "red_sa6", "dead1", "Colt 4")
        self.intel.looked(Side.BLUE, "red_sa6", "recon", values={"launchers": 4, "radars": 0, "can_fire": False,
                                                                  "cls": None, "vehicles": 6})
        icon, ring = self.site_objects(self.picture())
        self.assertIn("Radar down", icon["info"])
        self.assertEqual(ring["style"], "dot")

    def test_god_view_draws_the_truth_with_the_belief_in_the_info(self):
        self.kill_the_site()
        spec = self.picture(god_view=True)
        self.assertIn("GOD VIEW", spec["status"][0])
        self.assertFalse([o for o in spec["objects"] if o["kind"] == "icon" and o["sym"].startswith("sam")])   # dead
        self.site.composition = dict(SA6)    # alive after all
        icon, ring = self.site_objects(self.picture(god_view=True))
        self.assertIn("Coalition believes: struck 02:05 (Colt 4): result unknown", icon["info"])
        self.assertEqual(ring["style"], "dash")

    def test_god_view_shows_the_whole_enemy(self):
        w, k = self.w, 1000
        w.unit("far_tanks", Side.RED, 0, 90 * k, {"T-72B": 23}, GroundRole.ARMOR, full=30)
        w.unit("far_shilka", Side.RED, 0, 100 * k, {"ZSU-23-4 Shilka": 2}, GroundRole.AAA)
        w.flight("unseen", "red_sq", FlightState.ENROUTE, Pos(0, 170 * k))    # beyond radar
        normal = "\n".join(infos(self.picture()))
        self.assertNotIn("far tanks", normal)
        self.assertNotIn("UNSEEN", normal)
        spec = self.picture(god_view=True)
        text = "\n".join(infos(spec))
        self.assertIn("far tanks (red)\nDefending\n23 of 30 vehicles", text)
        self.assertIn("UNSEEN (red): 2x MiG-29A\nCAP at", text)
        self.assertIn("Red Ab (red)\n1 Sqn: 8 MiG-29A ready", text)
        self.assertIn("far shilka (red)\nZSU-23-4: 2 guns, 2 of 2 vehicles", text)
        shilka = next(o for o in spec["objects"] if o.get("label") == "ZSU-23-4")
        self.assertEqual(shilka.get("detail"), True)       # known, not only on a route

    def test_a_formation_struck_out_of_contact_is_drawn_as_last_seen(self):
        tanks = self.w.unit("red_tanks", Side.RED, 0, 90_000, {"T-72B": 30}, GroundRole.ARMOR)
        self.assertNotIn("Enemy armour", "\n".join(infos(self.picture())))      # not in contact: unseen
        self.intel.strike(Side.BLUE, "red_tanks", "dead1", "Colt 4")
        tanks.composition["T-72B"] = 0
        text = "\n".join(infos(self.picture()))
        self.assertIn("Enemy armour\nabout 30 vehicles\nStruck 02:05 (Colt 4): result unknown", text)
        self.intel.looked(Side.BLUE, "red_tanks", "recon")
        icon = next(o for o in self.picture()["objects"] if o.get("sym") == "tank")
        self.assertEqual(icon["color"], picture.GREY)
        self.assertIn("Believed destroyed", icon["info"])
        self.assertNotIn("label", icon)

    def test_an_airbase_struck_shows_what_was_last_seen(self):
        self.intel.strike(Side.BLUE, "red_ab", "dead1", "Colt 4").hits = True
        ab = next(o for o in self.picture()["objects"] if o.get("sym") == "airbase" and o["label"].startswith("Red Ab"))
        self.assertEqual(ab["label"], "Red Ab ?")
        self.intel.looked(Side.BLUE, "red_ab", "recon", values={"runway": 0.4, "aircraft": 3})   # the truth: undamaged
        ab = next(o for o in self.picture()["objects"] if o.get("sym") == "airbase" and o["label"].startswith("Red Ab"))
        self.assertEqual(ab["label"], "Red Ab")
        self.assertIn("Damaged: working at 40%\nBDA 02:05, 1 min old (recon): runway 60% out, 3 aircraft on the ground",
                      ab["info"])
        self.assertNotIn("Damaged", "\n".join(infos(self.picture(god_view=True))))

    def test_an_airbases_stores_as_last_seen(self):
        self.w.state.objectives["red_ab"].stores = {"fuel": 0.6}
        self.intel.strike(Side.BLUE, "red_ab", "dead1", "Colt 4").hits = True   # seen full before
        self.intel.looked(Side.BLUE, "red_ab", "recon")
        b = self.intel.belief(Side.BLUE, "red_ab")
        self.assertEqual(b.seen["fuel"], 0.4)
        self.assertNotIn("ammo", b.seen)
        self.assertIn("runway open, 8 aircraft on the ground, fuel stores 60% gone", Intel.bda_text(b))
        ab = next(o for o in self.picture()["objects"] if o.get("sym") == "airbase" and o["label"].startswith("Red Ab"))
        self.assertNotIn("Stores left", ab["info"])   # not on the map...
        self.assertNotIn("fuel stores", ab["info"])
        ab = next(o for o in self.picture(god_view=True)["objects"]
                  if o.get("sym") == "airbase" and o["label"].startswith("Red Ab"))
        self.assertIn("Stores left: fuel 40%", ab["info"])   # ...but in god view
        self.assertIn("fuel stores 60% gone", ab["info"])

    def test_the_flights_target_shows_its_bda(self):
        self.intel.strike(Side.BLUE, "east_town", "dead1", "Colt 4")
        f = self.w.flight("bai2", "blue_sq", FlightState.PLANNED, mission="BAI", takeoff=self.w.state.clock + 1800,
                          player=True)
        self.w.state.packages[f.package_id].target_id = "red_tanks"
        tanks = self.w.unit("red_tanks", Side.RED, 0, 90_000, {"T-72B": 30}, GroundRole.ARMOR)
        self.intel.strike(Side.BLUE, "red_tanks", "dead1", "Colt 4")
        tanks.composition["T-72B"] = 12
        self.intel.looked(Side.BLUE, "red_tanks", "recon", by="Dodge 6")
        button = next(o for o in self.picture()["objects"] if o.get("select") == "f:bai2")
        self.assertIn("Target: BDA 02:05, 1 min old (recon): 12 vehicles", button["info"])

    def test_god_view_setting(self):
        self.assertFalse(server_config({}).god_view)
        self.assertTrue(server_config({"god_view": True}).god_view)
        self.assertFalse(server_config({}).god_view_toggle)
        self.assertTrue(server_config({"god_view_toggle": True}).god_view_toggle)


def icon_range(u):
    return max(picture.THREAT_RANGE_M.get(t, 0.0) for t in u.composition)


if __name__ == "__main__":
    unittest.main()
