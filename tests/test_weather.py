"""The campaign's weather (backlog item 12): campaign/weather.py, and the session mission and war
map using it."""
import datetime as dt
import json
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from campaign.weather import SKIES, STEP_S, CampaignWeather, Conditions
from tests import test_session

DAY = 86400.0


def weather(month=1, seed=1, hour=8):
    w = CampaignWeather(seed=seed)
    w.set_epoch({"Year": 2024, "Month": month, "Day": 1}, hour * 3600)
    return w


def run(w, days):
    skies = Counter()
    for k in range(int(days * DAY / STEP_S)):
        w.advance(k * STEP_S, (k + 1) * STEP_S)
        skies[w.now.sky] += 1
    return skies


class WeatherTests(unittest.TestCase):
    def test_the_calendar(self):
        w = weather(hour=8)
        self.assertEqual(w.calendar(26 * 3600), dt.datetime(2024, 1, 2, 10, 0))
        self.assertTrue(w.wet(0))
        self.assertFalse(weather(month=7).wet(0))
        self.assertIsNone(CampaignWeather().calendar(0))

    def test_winters_are_wetter_than_summers(self):
        winter = sum((run(weather(1, s), 30) for s in range(1, 4)), Counter())
        summer = sum((run(weather(7, s), 30) for s in range(1, 4)), Counter())
        self.assertGreater(winter["rain"] + winter["overcast"], 50)
        self.assertEqual(summer["rain"], 0)
        self.assertGreater(summer["clear"] + summer["few"], 0.8 * sum(summer.values()))
        self.assertEqual(set(winter) | set(summer), set(SKIES))

    def test_the_same_campaign_goes_on_the_same_way_after_a_save(self):
        a = weather(seed=4)
        run(a, 3)
        b = weather(seed=4)
        b.restore(json.loads(json.dumps(a.export())))   # through the save's JSON
        for k in range(24, 60):
            a.advance(k * STEP_S, (k + 1) * STEP_S)
            b.advance(k * STEP_S, (k + 1) * STEP_S)
        self.assertEqual(a.now, b.now)
        self.assertEqual(b.epoch, dt.datetime(2024, 1, 1, 8))
        self.assertNotEqual(run(weather(seed=5), 3), run(weather(seed=6), 3))   # campaigns differ

    def test_the_forecast_comes_true(self):
        w = weather(seed=2)
        w.advance(0, STEP_S)
        said = [t for t, _ in w.forecast(STEP_S, hours=48)]
        changed, last = [], w.now
        for k in range(1, 17):                         # the next 48 h, step by step
            w.advance(k * STEP_S, (k + 1) * STEP_S)
            if (w.now.sky, w.now.fog) != (last.sky, last.fog):
                changed.append((k + 1) * STEP_S)
            last = w.now
        self.assertTrue(changed)
        self.assertEqual(said, changed)

    def test_the_mission_patch(self):
        w = weather()
        w.now = Conditions(sky="rain", preset="RainyPreset2", base_m=1300, wind_from=250, wind_ms=8, qnh_mmhg=751.4)
        noon = dt.datetime(2024, 1, 15, 12)
        p = w.patch(noon)
        self.assertEqual(p["atmosphere_type"], 0)
        self.assertEqual(p["clouds"], {"preset": "RainyPreset2", "base": 1300, "density": 0, "thickness": 200,
                                       "iprecptns": 0})
        self.assertEqual(p["wind"]["atGround"], {"speed": 8.0, "dir": 70})        # DCS: where it blows to
        self.assertGreater(p["wind"]["at8000"]["speed"], p["wind"]["at2000"]["speed"])
        self.assertEqual((p["qnh"], p["enable_fog"]), (751, False))
        self.assertLess(p["season"]["temperature"], w.temperature(noon, "clear"))   # rain is colder
        w.now = Conditions(sky="clear", preset="", base_m=2500, fog=True, wind_ms=1)
        p = w.patch(dt.datetime(2024, 1, 15, 6))
        self.assertNotIn("preset", p["clouds"])                                    # a clear sky
        self.assertEqual(p["fog"], {"thickness": 300, "visibility": 2500})
        self.assertEqual(w.summary(None)["visibility"], 2500)

    def test_temperature_follows_the_month_and_the_day(self):
        w = weather()
        jan, jul = dt.datetime(2024, 1, 15, 15), dt.datetime(2024, 7, 15, 15)
        self.assertLess(w.temperature(jan, "clear"), w.temperature(jul, "clear"))
        self.assertLess(w.temperature(jul.replace(hour=5), "clear"), w.temperature(jul, "clear"))
        self.assertEqual(w.temperature(None, "clear"), 20.0)

    def test_the_words(self):
        w = weather()
        w.now = Conditions(sky="broken", preset="Preset15", base_m=1500, wind_ms=0.5)
        self.assertEqual(w.text(dt.datetime(2024, 1, 15, 15)), "broken clouds at 5,000 ft, visibility 10+ nm, calm, 13°C")


class BuildTests(test_session.SessionTests):
    """A session mission is built with the campaign's weather, and its pages with that weather.
    (Only this test: the session tests themselves run in tests/test_session.py.)"""

    def setUp(self):
        super().setUp()
        self.wx = weather(month=6, hour=0)
        self.wx.now = Conditions(sky="overcast", preset="Preset22", base_m=1500, wind_from=200, wind_ms=6)
        self.wx.step = 0
        self.e.wx = self.wx

    async def test_the_session_mission_has_the_campaigns_weather(self):
        reply, build = await self.commit()
        self.assertTrue(self.f.committed, reply)
        extra = build.call_args.args[9]
        self.assertEqual(extra["weather"], self.wx.patch(dt.datetime(2024, 6, 2, 2, 5)))   # at the mission's time
        self.assertEqual(self.s.mission_weather()["preset"], "Preset22")                 # the pages' weather


def load_tests(loader, tests, pattern):
    """Only this module's own tests (BuildTests inherits the session tests')."""
    suite = unittest.TestSuite()
    for case in (WeatherTests,):
        suite.addTests(loader.loadTestsFromTestCase(case))
    suite.addTest(BuildTests("test_the_session_mission_has_the_campaigns_weather"))
    return suite


if __name__ == "__main__":
    unittest.main()
