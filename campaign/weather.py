"""The campaign's weather (backlog item 12): it changes over the campaign's days, and each session
mission is built with it.

DCS can't change a mission's weather once it's running, so the war keeps its own: a sky (clear,
few, scattered, broken, overcast, rain; sometimes fog at dawn), a wind that veers and backs, a
pressure that rises and falls, and a temperature by month and time of day. It moves on in
``STEP_S`` steps, each step's dice seeded by the campaign and the step, so a loaded save goes on
the same way. The sky follows a ``Climate``: which sky follows which, for the wet and the dry
season (Syria: rain in winter, clear summers).

What it gives:
- ``patch(when)``: the table the mission patcher merges into a session mission's ``weather``
  (tools/miz/patch_mission.lua), static weather as the Mission Editor writes it;
- ``summary(when)``: the same in the shape the mission bridge's ``query mission`` reports it, for
  the kneeboard and taxi pages built with that mission, and the war map;
- ``text()`` and ``forecast()``: the weather now and to come, for the war map's panel.

``when`` is the campaign's date and time (``calendar``): the temperature follows it. The calendar
is the campaign's (the server's ``Engine.calendar``; kept here, so it's saved with the weather): the
first mission's date and time of day at campaign time 0 (``set_epoch``). Session missions start at
it, and the war map's times of day are its.

It doesn't touch the war yet: the planner and the air war fly in any weather (a follow-up).
"""
from __future__ import annotations

import datetime as dt
import logging
import math
import random
from dataclasses import asdict, dataclass, field
from typing import Any

log = logging.getLogger(__name__)

STEP_S = 3 * 3600          # the weather moves on this often
KT = 1852 / 3600
FT = 0.3048
NM = 1852.0

SKIES = ("clear", "few", "scattered", "broken", "overcast", "rain")

# Each sky's DCS cloud presets and cloud bases (m above sea level; within every preset's range, so
# DCS keeps them as given: RainyPreset1 at 1200 m, Preset8 at 1800 m and Preset2 at 2500 m
# passed in Run 11), visibility (m) and a pressure tendency (mmHg from the climate's mean).
SKY: dict[str, dict[str, Any]] = {
    "clear": {"presets": [""], "base": (2500, 2500), "vis": 80_000, "qnh": +4},
    "few": {"presets": ["Preset1", "Preset2", "Preset3", "Preset4"], "base": (1800, 3000), "vis": 80_000, "qnh": +2},
    "scattered": {"presets": [f"Preset{n}" for n in range(5, 13)], "base": (1500, 2600), "vis": 60_000, "qnh": 0},
    "broken": {"presets": [f"Preset{n}" for n in range(13, 20)], "base": (1300, 2200), "vis": 40_000, "qnh": -3},
    "overcast": {"presets": [f"Preset{n}" for n in range(20, 28)], "base": (1300, 2000), "vis": 25_000, "qnh": -6},
    "rain": {"presets": ["RainyPreset1", "RainyPreset2", "RainyPreset3"], "base": (1200, 1600), "vis": 12_000,
             "qnh": -9},
}
WORDS = {"clear": "clear", "few": "few clouds", "scattered": "scattered clouds", "broken": "broken clouds",
         "overcast": "overcast", "rain": "overcast and rain"}


@dataclass(frozen=True)
class Climate:
    """A map's weather: which sky follows which each step, in each season; temperatures."""
    wet_months: frozenset[int]                    # the rest are the dry season
    # Per season: sky -> {next sky: weight}, for one STEP_S.
    wet: dict[str, dict[str, float]]
    dry: dict[str, dict[str, float]]
    mean_c: tuple[float, ...]                     # mean temperature at sea level, January to December
    swing_c: float = 6.0                          # half the day's range under a clear sky
    qnh_mmhg: float = 760.0
    wind_ms: tuple[float, float] = (2.0, 7.0)     # the surface wind's usual range
    wind_from: float = 270.0                      # the prevailing wind (degrees true, from)
    fog_chance: float = 0.25                      # a calm, clear or few dawn in the wet season


def _chain(*rows: tuple[str, tuple[float, ...]]) -> dict[str, dict[str, float]]:
    return {sky: dict(zip(SKIES, w)) for sky, w in rows}


# Southern Syria and its neighbours: winter fronts off the Mediterranean bring cloud and rain
# (November to April); the summer is clear, with afternoon cumulus at most. Steps are 3 h: a sky
# holds most of a day, a front takes a day or two to pass.
SYRIA = Climate(
    wet_months=frozenset({11, 12, 1, 2, 3, 4}),
    wet=_chain(
        #                clear few  scat brok over rain
        ("clear",       (0.80, 0.15, 0.05, 0.00, 0.00, 0.00)),
        ("few",         (0.10, 0.72, 0.15, 0.03, 0.00, 0.00)),
        ("scattered",   (0.02, 0.10, 0.70, 0.15, 0.03, 0.00)),
        ("broken",      (0.00, 0.03, 0.12, 0.68, 0.14, 0.03)),
        ("overcast",    (0.00, 0.00, 0.04, 0.12, 0.70, 0.14)),
        ("rain",        (0.00, 0.00, 0.00, 0.08, 0.25, 0.67))),
    dry=_chain(
        ("clear",       (0.90, 0.09, 0.01, 0.00, 0.00, 0.00)),
        ("few",         (0.25, 0.68, 0.07, 0.00, 0.00, 0.00)),
        ("scattered",   (0.05, 0.25, 0.65, 0.05, 0.00, 0.00)),
        ("broken",      (0.00, 0.10, 0.35, 0.50, 0.05, 0.00)),
        ("overcast",    (0.00, 0.05, 0.20, 0.35, 0.40, 0.00)),
        ("rain",        (0.00, 0.00, 0.20, 0.40, 0.40, 0.00))),
    mean_c=(9, 10, 13, 17, 22, 26, 28, 28, 25, 21, 15, 11),
    wind_from=260.0,
)
CLIMATES = {"Syria": SYRIA}


@dataclass
class Conditions:
    """The weather now: what's saved, and what each step changes."""
    sky: str = "few"
    preset: str = "Preset2"
    base_m: float = 2500.0
    wind_from: float = 270.0     # surface wind, degrees true, where it comes from
    wind_ms: float = 4.0
    qnh_mmhg: float = 760.0
    fog: bool = False


@dataclass
class CampaignWeather:
    """The campaign's weather: an Engine system (see the module docstring)."""
    climate: Climate = SYRIA
    seed: int = 1
    now: Conditions = field(default_factory=Conditions)
    step: int = -1                       # the last step it moved on at (-1: not started)
    # The campaign's date and time at campaign time 0 (from the loaded mission), if known.
    epoch: dt.datetime | None = None
    name = "weather"

    # ---------- System ----------

    def export(self) -> dict[str, Any]:
        return {"now": asdict(self.now), "step": self.step,
                "epoch": self.epoch.isoformat() if self.epoch is not None else None}

    def restore(self, data: dict[str, Any]) -> None:
        if isinstance(data.get("now"), dict):
            known = {k: v for k, v in data["now"].items() if k in Conditions.__dataclass_fields__}
            try:
                self.now = Conditions(**known)
            except TypeError:
                log.warning("weather: the saved weather doesn't fit; starting it again")
        self.step = int(data.get("step", self.step))
        if data.get("epoch"):
            try:
                self.epoch = dt.datetime.fromisoformat(str(data["epoch"]))
            except ValueError:
                pass

    def on_hello(self, hello: Any, new_run: bool) -> None:
        pass

    def on_event(self, data: dict[str, Any]) -> None:
        pass

    def advance(self, t0: float, t1: float) -> None:
        if self.step < 0:   # a new campaign: the season's usual weather
            self.step = int(t0 // STEP_S)
            self.now = self._first(t0)
        while (t1 // STEP_S) > self.step:
            self.step += 1
            self.now = self.next(self.now, self.step)

    async def tick(self) -> None:
        pass

    # ---------- the calendar ----------

    def set_epoch(self, date: dict[str, Any], tod_offset: float) -> None:
        """The loaded mission's ``date`` and the war map's ``tod_offset`` (campaign time + it = the
        time of day, seconds from that date's midnight): the calendar."""
        try:
            midnight = dt.datetime(int(date["Year"]), int(date["Month"]), int(date["Day"]))
        except (KeyError, TypeError, ValueError):
            return
        self.epoch = midnight + dt.timedelta(seconds=tod_offset)

    def calendar(self, t: float) -> dt.datetime | None:
        """Campaign time ``t`` as a date and time, if the calendar is known."""
        return self.epoch + dt.timedelta(seconds=t) if self.epoch is not None else None

    def tod_offset(self) -> float | None:
        """Campaign time + this = the time of day (seconds after midnight, mod a day), if known."""
        if self.epoch is None:
            return None
        return float(self.epoch.hour * 3600 + self.epoch.minute * 60 + self.epoch.second)

    def wet(self, t: float) -> bool:
        when = self.calendar(t)
        return when is not None and when.month in self.climate.wet_months

    # ---------- how it changes ----------

    def _rng(self, step: int) -> random.Random:
        return random.Random(f"wx:{self.seed}:{step}")

    def _first(self, t: float) -> Conditions:
        rng = self._rng(-1)
        sky = rng.choices(SKIES, weights=(3, 3, 2, 1, 1, 0.5) if self.wet(t) else (6, 3, 1, 0, 0, 0))[0]
        c = Conditions(sky=sky, wind_from=self.climate.wind_from, wind_ms=sum(self.climate.wind_ms) / 2,
                       qnh_mmhg=self.climate.qnh_mmhg + SKY[sky]["qnh"])
        self._clouds(c, rng)
        return c

    def next(self, c: Conditions, step: int) -> Conditions:
        """The weather a step after ``c`` (step ``step``'s dice)."""
        rng = self._rng(step)
        t = step * STEP_S
        chain = self.climate.wet if self.wet(t) else self.climate.dry
        row = chain[c.sky]
        sky = rng.choices(list(row), weights=list(row.values()))[0]
        n = Conditions(**asdict(c))
        n.sky = sky
        if sky != c.sky:
            self._clouds(n, rng)
        # The wind veers or backs and freshens or eases; fronts bring more of it.
        lo, hi = self.climate.wind_ms
        stormy = {"broken": 1.5, "overcast": 2.5, "rain": 4.0}.get(sky, 0.0)
        n.wind_from = (c.wind_from + rng.gauss(0, 20) + 0.1 * _turn(c.wind_from, self.climate.wind_from)) % 360
        target = (lo + hi) / 2 + stormy
        n.wind_ms = min(hi + stormy + 3, max(0.0, c.wind_ms + 0.3 * (target - c.wind_ms) + rng.gauss(0, 1.2)))
        # Pressure follows the sky.
        aim = self.climate.qnh_mmhg + SKY[sky]["qnh"]
        n.qnh_mmhg = round(c.qnh_mmhg + 0.4 * (aim - c.qnh_mmhg) + rng.gauss(0, 0.8), 1)
        # Fog: a calm, clear dawn in the wet season; it burns off by mid-morning.
        when = self.calendar(t)
        dawn = when is not None and 4 <= when.hour < 9
        n.fog = (dawn and self.wet(t) and sky in ("clear", "few") and n.wind_ms < 4
                 and (c.fog or rng.random() < self.climate.fog_chance))
        return n

    def _clouds(self, c: Conditions, rng: random.Random) -> None:
        s = SKY[c.sky]
        c.preset = rng.choice(s["presets"])
        lo, hi = s["base"]
        c.base_m = float(round(rng.uniform(lo, hi) / 100) * 100)

    def temperature(self, when: dt.datetime | None, sky: str) -> float:
        """At sea level: the month's mean (between this month's and the next), and the day's swing
        (coldest about 05:00, warmest about 15:00), less under cloud and in rain."""
        if when is None:
            return 20.0
        m = self.climate.mean_c
        frac = (when.day - 1) / 30
        mean = m[when.month - 1] * (1 - frac) + m[when.month % 12] * frac
        damp = {"clear": 1.0, "few": 0.9, "scattered": 0.75, "broken": 0.55, "overcast": 0.35, "rain": 0.25}[sky]
        hour = when.hour + when.minute / 60
        swing = self.climate.swing_c * damp * math.cos((hour - 15) / 24 * 2 * math.pi)
        return round(mean + swing - (3 if sky == "rain" else 0))

    # ---------- what it gives ----------

    def winds(self, c: Conditions) -> dict[str, tuple[float, float]]:
        """(from, m/s) at the surface, 2000 m and 8000 m: veering and freshening with height, the
        westerlies aloft."""
        aloft_from = (c.wind_from + 0.6 * _turn(c.wind_from, 270.0)) % 360
        return {"atGround": (c.wind_from, c.wind_ms),
                "at2000": ((c.wind_from + 20) % 360, c.wind_ms * 1.6 + 2),
                "at8000": (aloft_from, max(12.0, c.wind_ms * 2.5 + 10))}

    def patch(self, when: dt.datetime | None, c: Conditions | None = None) -> dict[str, Any]:
        """The session mission's ``weather`` (merged into the template's): static weather."""
        c = c or self.now
        s = SKY[c.sky]
        out: dict[str, Any] = {
            "atmosphere_type": 0,   # static weather: the editor's, as written here
            # The whole table, as the editor writes it (the patcher replaces the template's): no
            # preset is a clear sky.
            "clouds": {**({"preset": c.preset} if c.preset else {}), "base": int(c.base_m), "density": 0,
                       "thickness": 200, "iprecptns": 0},
            "wind": {k: {"speed": round(ms, 1), "dir": round((frm + 180) % 360)}   # DCS: where it blows *to*
                     for k, (frm, ms) in self.winds(c).items()},
            "season": {"temperature": self.temperature(when, c.sky)},
            "qnh": round(c.qnh_mmhg),
            "visibility": {"distance": s["vis"]},
            "enable_fog": c.fog,
            "groundTurbulence": round(min(c.wind_ms, 12) * 0.3, 1),
        }
        if c.fog:
            out["fog"] = {"thickness": 300, "visibility": 2500}
        return out

    def summary(self, when: dt.datetime | None, c: Conditions | None = None) -> dict[str, Any]:
        """``patch`` in the shape of the mission bridge's ``query mission`` weather."""
        p = self.patch(when, c)
        w = p["wind"]
        return {"preset": p["clouds"].get("preset", ""), "base": p["clouds"]["base"],
                "temperature": p["season"]["temperature"], "qnh": p["qnh"],
                "visibility": p["fog"]["visibility"] if p["enable_fog"] else p["visibility"]["distance"],
                "fog": p["enable_fog"], "wind_ground": w["atGround"], "wind_2000": w["at2000"],
                "wind_8000": w["at8000"]}

    def text(self, when: dt.datetime | None) -> str:
        """The weather now in a line (as the war map words a mission's)."""
        from .warmap import weather_text
        return weather_text(self.summary(when))

    def forecast(self, t: float, hours: float = 12.0) -> list[tuple[float, str]]:
        """The sky's changes from ``t`` to ``hours`` on: (campaign time, sky words), each change."""
        out, c = [], self.now
        step = self.step
        while (step + 1) * STEP_S <= t + hours * 3600:
            step += 1
            n = self.next(c, step)
            if n.sky != c.sky or n.fog != c.fog:
                out.append((step * STEP_S, WORDS[n.sky] + (", fog" if n.fog else "")))
            c = n
        return out


def _turn(frm: float, to: float) -> float:
    """The shortest turn from one direction to another (degrees, -180..180)."""
    return (to - frm + 180) % 360 - 180


def climate_for(theatre: str) -> Climate:
    return CLIMATES.get(theatre, SYRIA)
