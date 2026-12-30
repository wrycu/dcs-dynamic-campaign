"""What the AI flights of a player's package say in the fight, on the package's frequency (backlog item 66).

- **Missiles**, as they fire them (the bridge's ``launch``): "magnum" at a radar, with the site's type if it's known; as a flight starts to
  fight, whom it's engaging and where from the bullseye ("engaging Fulcrum, bullseye 040 for 60 miles, 18,000 ft, fox three"; only "engaging, fox
  three" if the frequency's busy: two messages or more in 20 s), then "fox two", "fox one". What they hit isn't said: nobody claims a kill (item 57).
- **Missiles at the players**: SAMs (the bridge's ``shot``) and enemy aircraft's (``launch``). The nearest other AI jet that can see it, its wingman's too (``_witness``)
  warns them, with a chance (``SEEN_ODDS``): whose it is and where from, or only "go defensive!" if it's close or the frequency's busy. At AI flights
  too with ``ai_sam_warnings`` and ``ai_missile_warnings`` (settings); an AI flight that nobody warned of a SAM says it's defending.
- **Losses** in the package, the players' too, by whoever is left to see it, else by OPS: who's down, and whether there was a chute.

Only of flights in DCS, by voice only, and only while a player of the package is in the air. The holding and pushing calls are campaign/push.py's.
"""
from __future__ import annotations

import logging
import math
import random
import re
from collections import deque
from typing import Any

from .model import Flight, FlightState, GroundUnit, Pos, SpawnState
from .protocol import PREFIX_GROUND, parse_dcs_name

log = logging.getLogger("campaign")

FLYING = (FlightState.ENROUTE, FlightState.ON_STATION, FlightState.EGRESS)
FIGHT_S = 120.0        # quiet this long, and the next missile starts a new fight
AGAIN_S = 10.0         # the same jet doesn't call the same thing again sooner
RED = 1                # DCS's coalition
CHUTE_S = 8.0          # a pilot has this long to get out before the loss is called
NM = 1852.0
SEEN_ODDS, SEE_M = 0.7, 20 * NM
SEE_MISSILE_M, SEE_HEAT_M = 15 * NM, 8 * NM     # an aircraft's: radar missiles leave more smoke than heat-seekers
LOOK_DEG = 120.0       # off the nose: nobody sees behind
CLOSE_NM = 5.0         # no time for where from
WARN_S = 10.0          # a warning's no use later
DEFEND = ("go defensive", "defend", "break")
MISSILE_AGAIN_S = 15.0
SITE_AGAIN_S = 30.0    # a site's next missiles are the same launch, seen or not
FT = 0.3048
# How a DCS type is called, by the start of its name; the rest are "bandit".
NAMES = {"MiG-15": "Fagot", "MiG-19": "Farmer", "MiG-21": "Fishbed", "MiG-23": "Flogger", "MiG-25": "Foxbat", "MiG-27": "Flogger", "MiG-29": "Fulcrum",
         "MiG-31": "Foxhound", "Su-17": "Fitter", "Su-22": "Fitter", "Su-24": "Fencer", "Su-25": "Frogfoot", "Su-27": "Flanker", "Su-30": "Flanker",
         "Su-33": "Flanker", "Su-34": "Fullback", "J-11": "Flanker", "A-50": "Mainstay", "Tu-22": "Backfire", "Tu-95": "Bear", "Tu-142": "Bear",
         "Tu-160": "Blackjack", "IL-76": "Candid", "IL-78": "Midas", "An-26": "Curl", "Mi-8": "Hip", "Mi-24": "Hind", "Mi-26": "Halo", "Mi-28": "Havoc",
         "Ka-27": "Helix", "Ka-50": "Hokum"}
FOX = {"fox1": "fox one", "fox2": "fox two", "fox3": "fox three"}


class PackageCalls:
    """Owned by the Engine."""

    def __init__(self, engine: Any) -> None:
        self.e, self.st = engine, engine.state
        self.clear()

    def clear(self) -> None:
        self.fired: dict[tuple[str, int, str], float] = {}     # (flight, jet, what) -> when
        self.fought: dict[str, float] = {}                      # flight -> its last air to air missile
        self.said: deque[tuple[str, str]] = deque(maxlen=50)     # (flight, its call), for the test aids
        self.shot: dict[tuple[str, str], float] = {}            # (who fired, the flight fired at) -> the last time
        self.out: set[str] = set()                              # DCS units whose pilots got out
        self.down: list[tuple[float, str, int, str]] = []       # losses to be called: (when, flight, jet, DCS unit)

    def on_hello(self, new_run: bool) -> None:
        if new_run:
            self.clear()

    # ---------- who's there ----------

    def ai(self, f: Flight) -> bool:
        return f.id not in self.e.air.client and f.spawn is SpawnState.SPAWNED and f.state in FLYING and f.aircraft > 0

    def heard(self, f: Flight) -> bool:
        """There's a player in the air in its package."""
        pkg = self.st.packages.get(f.package_id)
        return pkg is not None and any(p.id in self.e.air.client and p.spawn is SpawnState.SPAWNED and p.state in FLYING
                                       for fid in pkg.flight_ids if (p := self.st.flights.get(fid)) is not None)

    # ---------- what happens ----------

    def on_event(self, data: dict[str, Any]) -> None:
        """Before the campaign takes note of it: a flight that's lost its last jet is still flying here."""
        kind = data.get("kind")
        if kind == "shot":
            self._shot_at(data)
        if kind == "launch" and (data.get("shooter") or {}).get("coalition") == RED:
            self._missile_at(data)
            return
        if kind not in ("launch", "ejection", "unit_killed"):
            return
        name = (data.get("shooter" if kind == "launch" else "unit") or {}).get("name")
        if kind == "ejection":
            self.out.add(name)
            return
        who = self.e.air.ident(name)
        f = self.st.flights.get(who[0]) if who is not None else None
        if f is None or who[1] is None or f.state not in FLYING or not self.heard(f):
            return
        if kind == "unit_killed":
            if not any(x[3] == name for x in self.down):
                self.down.append((self.st.clock + CHUTE_S, f.id, who[1], name))
        elif self.ai(f):
            self._fires(f, who[1], str(data.get("call") or ""), data.get("target") or {})

    def _fires(self, f: Flight, n: int, call: str, target: dict[str, Any]) -> None:
        now, key = self.st.clock, (f.id, n, call)
        if now - self.fired.get(key, -math.inf) < AGAIN_S:
            return
        self.fired[key] = now
        if call == "arm":
            u = self.formation(target.get("name"))
            site = site_type(u.name) if u is not None else ""
            self._say(f, f"{f.callsign}-{n}, magnum{f', {site}' if site else ''}.")
        elif call in FOX:
            new = now - self.fought.get(f.id, -math.inf) >= FIGHT_S
            self.fought[f.id] = now
            if new:
                self._say(f, f"{f.callsign}-{n}, engaging {self.bandit(target)}{FOX[call]}.", short=f"{f.callsign}-{n}, engaging, {FOX[call]}.", about="engaging")
            else:
                self._say(f, f"{f.callsign}-{n}, {FOX[call]}.")

    def bandit(self, target: dict[str, Any]) -> str:
        """Whom, and where: "Fulcrum, bullseye 040 for 60 miles, 18,000 ft, "; as much of it as is known."""
        type_, pos, alt = str(target.get("type") or ""), target.get("pos"), target.get("alt")
        out = f"{name_of(type_) or 'bandit'}, "
        bull = self.bullseye()
        if bull is not None and pos:
            at = Pos(float(pos["x"]), float(pos["y"]))
            miles = round(_d(bull, at) / NM)
            out += f"bullseye {self.bearing(bull, at, 5):03d} for {miles} miles, " if miles else "at the bullseye, "
        if isinstance(alt, (int, float)):
            out += f"{max(1, round(alt / FT / 1000)) * 1000:,} ft, "
        return out

    def bullseye(self) -> Pos | None:
        """As in the session mission (campaign/base_mission.py)."""
        sd = getattr(self.e.scenario, "sd", None)
        center = self.e.scenario.theater.objectives.get(sd.center) if sd is not None else None
        return center.pos if center is not None else None

    def bearing(self, a: Pos, b: Pos, step: int) -> int:
        """Magnetic, from ``a`` to ``b``."""
        return round((math.degrees(math.atan2(b.y - a.y, b.x - a.x)) - self.e.scenario.magvar) % 360 / step) * step % 360 or 360

    def formation(self, name: str | None) -> GroundUnit | None:
        who = parse_dcs_name(name) if name else None
        return self.st.ground_units.get(who.model_id) if who is not None and who.prefix == PREFIX_GROUND else None

    def _shot_at(self, data: dict[str, Any]) -> None:
        """A SAM fired at a blue aircraft (the bridge's ``shot``)."""
        shooter = data.get("shooter") or {}
        u = self.formation(shooter.get("name"))
        if u is None or (to := self._target(data, u.id, SITE_AGAIN_S)) is None:
            return
        f, n = to
        at = _pos(shooter) or u.pos
        if self.ai(f):
            by = self._witness(f, n, at, SEE_M) if self.e.settings.server.ai_sam_warnings else None
            if by is None:
                site = f", {t}" if (t := site_type(u.name)) else ""
                self._say(f, f"{f.callsign}-{n}, SAM launch{site}, defending.", short=f"{f.callsign}-{n}, defending.", good_for=WARN_S)
                return
        else:
            by = self._witness(f, n, at, SEE_M)
        if by is None:
            self._uncalled(f, n, "nobody of the package could see it")
        else:
            self.warn(by, f, n, "SAM launch", site_type(u.name), at)

    def _missile_at(self, data: dict[str, Any]) -> None:
        """An enemy aircraft fired at a blue one (the bridge's ``launch``)."""
        shooter = data.get("shooter") or {}
        at, call = _pos(shooter), str(data.get("call") or "")
        if at is None or call not in FOX or (to := self._target(data, str(shooter.get("name")), MISSILE_AGAIN_S)) is None:
            return
        f, n = to
        if self.ai(f) and not self.e.settings.server.ai_missile_warnings:
            return self._uncalled(f, n, "ai_missile_warnings is off")
        if (by := self._witness(f, n, at, SEE_HEAT_M if call == "fox2" else SEE_MISSILE_M)) is not None:
            self.warn(by, f, n, "missile launch", name_of(str(shooter.get("type") or "")), at)
        else:
            self._uncalled(f, n, "nobody of the package could see it")

    def _uncalled(self, f: Flight, n: int, why: str) -> None:
        log.info("PACKAGE a missile at %s-%d isn't called: %s", f.callsign, n, why)

    def _target(self, data: dict[str, Any], shooter: str, again: float) -> tuple[Flight, int] | None:
        """The jet fired at, if it's worth a call and somebody was looking: a shooter's next missiles at the same flight are the same launch,
        seen or not."""
        who = self.e.air.ident((data.get("target") or {}).get("name"))
        f = self.st.flights.get(who[0]) if who is not None else None
        if f is None or who[1] is None or f.state not in FLYING or f.pos is None or not self.heard(f):
            return None
        now, key = self.st.clock, (shooter, f.id)
        new = now - self.shot.get(key, -math.inf) >= again
        self.shot[key] = now
        if not new:
            return None
        if random.random() >= SEEN_ODDS:
            return self._uncalled(f, who[1], "nobody was looking")
        return f, who[1]

    def _witness(self, f: Flight, n: int, at: Pos, reach: float) -> Flight | None:
        """Whose jet warns jet ``n`` of ``f``: the nearest AI one of its package, its wingman's too, that can see a launch at ``at``: within
        ``reach``, and not behind it."""
        best: tuple[float, Flight] | None = None
        for fid in self.st.packages[f.package_id].flight_ids:
            g = self.st.flights.get(fid)
            if g is None or not self.ai(g):
                continue
            for k, pos, hdg in self._jets(g):
                off = math.degrees(math.atan2(at.y - pos.y, at.x - pos.x)) - hdg
                away = _d(pos, at)
                if (g.id, k) != (f.id, n) and away <= reach and abs((off + 180) % 360 - 180) <= LOOK_DEG and (best is None or away < best[0]):
                    best = away, g
        return best[1] if best is not None else None

    def _jets(self, g: Flight) -> list[tuple[int, Pos, float]]:
        """Its jets in the air as last seen: which, where, heading."""
        live = self.e.air.live.get(g.id)
        return [(k, Pos(x, y), hdg) for k, x, y, _, hdg in live.jets] if live is not None else []

    def warn(self, by: Flight, f: Flight, n: int, what: str, whose: str, at: Pos) -> None:
        """``by`` has seen a missile fired from ``at`` at the jet: where from, or, from close by or on a busy frequency, only what to do."""
        jet, do = f"{f.callsign}-{n}", random.choice(DEFEND)
        short = f"{jet}, {do}!" if random.random() < 0.5 else f"{jet}, {what}, {do}!"
        away = _d(f.pos, at) / NM
        if away <= CLOSE_NM:
            text = short
        else:
            own = by.id == f.id                 # its wingman: no need to say who's calling
            text = (f"{jet}, {what if own else f'{by.callsign}. {what[:1].upper()}{what[1:]}'}{f', {whose}' if whose else ''}, "
                    f"{self.bearing(f.pos, at, 10):03d} for {round(away)} miles, {do}!")
        self._say(by, text, short=short, good_for=WARN_S)

    def _say(self, f: Flight, text: str, must: bool = False, short: str = "", about: str = "", good_for: float | None = None) -> None:
        log.info("PACKAGE %s: %s", f.callsign, text)
        self.said.append((f.id, text))
        if self.e.diverts is not None and self.e.diverts.desk is not None:
            self.e.diverts.desk.package(f, text, must, short, about, good_for)

    async def tick(self) -> None:
        now = self.st.clock
        due, self.down = [x for x in self.down if x[0] <= now], [x for x in self.down if x[0] > now]
        for _, fid, n, name in due:
            f = self.st.flights.get(fid)
            if f is None or not self.heard(f):
                continue
            what = f"{f.callsign}-{n} is down, {'one chute' if name in self.out else 'no chute seen'}."
            self.out.discard(name)
            pkg = self.st.packages[f.package_id]
            left = [g for i in (fid, *pkg.flight_ids) if (g := self.st.flights.get(i)) is not None and self.ai(g)]
            if left:
                self._say(left[0], f"{left[0].callsign}, {what}", must=True)
            elif self.e.diverts is not None and self.e.diverts.desk is not None:
                self.e.diverts.desk.to_package(pkg.id, f"Package, Ops. {what}", f"down {name}")


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _pos(unit: dict[str, Any]) -> Pos | None:
    p = unit.get("pos")
    return Pos(float(p["x"]), float(p["y"])) if p else None


def name_of(type_: str) -> str:
    """"Fulcrum" of "MiG-29A"; "" if it has none."""
    return next((name for start, name in NAMES.items() if re.match(re.escape(start) + r"(?!\d)", type_)), "")


def site_type(name: str) -> str:
    """"SA-6" of "Tha'lah: SA-6 battery"."""
    m = re.search(r"\bSA-\d+", name)
    return m[0] if m else ""
