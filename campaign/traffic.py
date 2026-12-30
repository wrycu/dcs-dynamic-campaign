"""AI flights on the radio at an airfield (backlog item 66): what they're doing, on the frequency GROUND is on (its tower's), so that
players there know who's about to land on the runway they're waiting for.

Blue's AI flights in DCS, by voice only, while a player is within ``NEAR_M`` of the airfield. One call for a flight, each once:

- **taxi**, as its lead starts to move, and GROUND's answer;
- **rolling**, on its take-off run, with the runway it's really on: DCS picks the AI's, which needn't be the one GROUND gives players;
- **inbound**, on its way home within ``INBOUND_M``, and GROUND's answer;
- **final**, lined up with a runway within ``FINAL_M``, and which;
- **clear** of the runway, and GROUND's answer.

Each flight has a client of its own in SRS, with its callsign, and a voice of its own (campaign/radio.py). They wait for a quiet moment, never
make a player's answer wait, and are dropped if they'd be out of date. The AI doesn't hear any of it: it does what DCS has it do.
"""
from __future__ import annotations

import logging
import random
import zlib
from typing import TYPE_CHECKING, Any

from .arrivals import CLEAR_M, NM, POINTS, _brg, _d, _off, _turn
from .model import Flight, Pos, Side, SpawnState
from .radio import CROWD, Part
from .taxi_brief import RunwayEnd, ends, runways

if TYPE_CHECKING:
    from .departures import Departures

log = logging.getLogger("campaign")

NEAR_M = 15 * NM           # players this near an airfield are told of its traffic
INBOUND_M, FINAL_M = 12 * NM, 5 * NM
FINAL_NEAR_M = 0.7 * NM    # nearer than this it's all but down: too late to say so
FINAL_ALT_M = 900.0        # above the field, and no higher
ALIGNED_DEG, ASIDE_M = 15.0, 400.0   # lined up: this near the runway's direction, and its centre line
MOVES_MS, ROLLS_MS = 1.5, 30.0       # taxiing; on its take-off run
NUMBERS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")


def miles(m: float) -> str:
    n = max(1, min(len(NUMBERS) - 1, round(m / NM)))
    return f"{NUMBERS[n]} mile{'s' if n > 1 else ''}"


class Traffic:
    """Owned by the Session; ticks after the Departures, whose GROUND it is."""

    def __init__(self, engine: Any, ground: Departures) -> None:
        self.e, self.ground = engine, ground
        self.said: dict[str, set[str]] = {}       # flight id -> its calls that are past, said or not

    def on_mission(self) -> None:
        self.said = {}

    async def tick(self) -> None:
        radio, air = self.ground._radio(), self.e.air
        if radio is None:
            return
        self.said = {fid: s for fid, s in self.said.items() if fid in air.live}
        for fid, live in list(air.live.items()):
            f = self.e.state.flights.get(fid)
            sq = self.e.state.squadrons.get(f.squadron_id) if f is not None else None
            if f is None or sq is None or sq.side is not Side.BLUE or fid in air.client or f.spawn is not SpawnState.SPAWNED or f.pos is None \
                    or f.aircraft <= 0:
                continue
            land = next((w.params.get("base") for w in f.waypoints if w.action == "LAND"), None) if live.took_off else None
            airbase = self.e.dcs_airbase(land or sq.base_id)
            at = self.e.airbase_pos(airbase)
            if at is None or _d(f.pos, at) > INBOUND_M:
                continue
            what = await self._now(f, live, airbase, at)
            past = self.said.setdefault(fid, set())
            if what is None or what[0] in past:
                continue
            past.add(what[0])
            if what[0] == "final":
                past.add("inbound")          # not after it
            if getattr(self.e, "speed", 1) > 1 or not self._listeners(at):
                continue
            mhz = await self.ground._tower(airbase)
            voice = CROWD[zlib.crc32(fid.encode()) % len(CROWD)]
            call, answer = what[1], what[2]
            log.info("TRAFFIC %s at %s: %s", f.callsign, airbase, call)
            radio.chatter(f"{airbase} Ground", mhz, [Part(call, f.callsign, voice), *([Part(answer)] if answer else [])], about=f"traffic {fid}")

    def _listeners(self, at: Pos) -> bool:
        return any(_d(Pos(float(p["pos"]["x"]), float(p["pos"]["y"])), at) <= NEAR_M for p in self.e.players
                   if isinstance(p, dict) and isinstance(p.get("pos"), dict))

    async def _now(self, f: Flight, live: Any, airbase: str, at: Pos) -> tuple[str, str, str] | None:
        """What it would say now: (which call, its words, GROUND's answer)."""
        who, lead = f.callsign, f"{f.callsign}-1"
        many = f", flight of {NUMBERS[f.aircraft]}" if 1 < f.aircraft < len(NUMBERS) else ""
        speed, wind = f.speed_ms or 0.0, self.ground._wind()
        if not live.took_off:
            if speed >= ROLLS_MS:
                rw = await self._runway(f, airbase, CLEAR_M)
                on = f"runway {rw.name}, " if rw is not None else ""
                return "rolling", f"{who}{many}, {on}rolling.", ""
            if MOVES_MS <= speed:
                return "taxi", random.choice((f"Ground, {who}{many}, taxi.", f"Ground, {who}{many}, ready to taxi.")), \
                    random.choice((f"{who}, Ground. Taxi, {wind}.", f"{who}, Ground. Taxi at your discretion, {wind}."))
            return None
        if live.landed:
            net = (await self.ground.rides.base_at(airbase)).net
            if net is None or not net.edges or speed >= ROLLS_MS or any(_off(f.pos, [p, q]) < CLEAR_M for p, q in runways(net)):
                return None
            return "clear", random.choice((f"Ground, {lead}, clear of the runway.", f"{lead} is clear of the runway.")), \
                random.choice((f"{lead}, Ground. Taxi to parking.", f"{lead}, Ground. Welcome back, taxi to parking."))
        if f.next_wp < len(f.waypoints) and f.waypoints[f.next_wp].action != "LAND":
            return None                  # passing by, or just off
        away = _d(f.pos, at)
        if away <= FINAL_M + NM and self._height(f, airbase) <= FINAL_ALT_M:
            rw = await self._runway(f, airbase, ASIDE_M)
            to = _d(f.pos, rw.threshold) if rw is not None else 0.0
            if rw is not None and FINAL_NEAR_M <= to <= FINAL_M and abs(_turn(f.hdg or 0.0, _brg(f.pos, rw.threshold))) <= 90:
                return "final", f"{who}{many}, {miles(to)}, final, runway {rw.name}.", ""
        if away >= 2 * NM:
            return "inbound", f"Ground, {who}{many}, {miles(away)} {POINTS[round(_brg(at, f.pos) / 45) % 8]}, inbound.", \
                random.choice((f"{who}, Ground. {wind[:1].upper()}{wind[1:]}. Call clear of the runway.", f"{who}, Ground, copy. {wind[:1].upper()}{wind[1:]}."))
        return None

    def _height(self, f: Flight, airbase: str) -> float:
        ab = (getattr(self.e, "airbases", None) or {}).get(airbase) or {}
        return (f.alt_m or 0.0) - float(ab.get("alt") or 0.0)

    async def _runway(self, f: Flight, airbase: str, aside_m: float) -> RunwayEnd | None:
        """The runway it's lined up with, which way."""
        net = (await self.ground.rides.base_at(airbase)).net
        if net is None or not net.edges or f.hdg is None:
            return None

        def aside(e: RunwayEnd) -> float:
            ux, uy = e.true_dir
            return abs((f.pos.y - e.threshold.y) * ux - (f.pos.x - e.threshold.x) * uy)
        found = [e for e in ends(net, self.ground._magvar()) if abs(_turn(f.hdg, _brg(e.threshold, e.far))) <= ALIGNED_DEG and aside(e) <= aside_m]
        return min(found, key=aside, default=None)
