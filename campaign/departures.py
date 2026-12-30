"""Out to the runway: GROUND and the players' jets, from their stands to the hold short point (backlog item 66).

The way home (campaign/arrivals.py) the other way round, for each player's jet on the ramp of the field its flight leaves from:

1. **Ready to taxi**: its player asks (F10 > Other > Ground); GROUND gives the runway in use, the wind, the way there along DCS's own
   taxiways, the runways to cross, and to hold short. Nobody asks: GROUND calls them ``LATE_CALL_S`` before take-off, not sooner
   than ``SETTLE_S`` after they got in.
2. **On the way**: only where it could go wrong (TaxiNet.choices), a few at a time as the jet gets to them; astray, the way from there.
3. **At the hold**: the runway's theirs when it's clear, with the backtrack if there's one, and the take-off time.

The runway and the way are the kneeboard's taxi page's (campaign/taxi_brief.py). ``request`` is what a player can ask, whichever way they
ask it (``ASKS``). With SRS ([server] srs) it's
said on the airfield's tower frequency too (campaign/radio.py), and players can ask it there in their own words (campaign/calls.py): those on their way home too (campaign/arrivals.py),
which GROUND talks to on the same frequency. DCS's own tower has nothing to do with any of this, and the AI's jets taxi as DCS has them.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from . import calls, navaids
from .arrivals import AGAIN_S, ASTRAY_M, AT_FIELD_M, CLEAR_M, GONE_TICKS, SLOW_MS, directions, feet, length, rest_of
from .arrivals import _d, _off
from .bridge import BridgeError
from .kneeboard import KT, wind_from
from .model import Flight, Pos
from .taxi_brief import CALM_KT, RunwayEnd, Way, in_use, runways, way_out

if TYPE_CHECKING:
    from .rides import Rides
    from .server import Engine

log = logging.getLogger("campaign")

LATE_CALL_S = 600.0        # GROUND calls a flight that hasn't asked, this long before its take-off...
SETTLE_S = 120.0           # ...but gives a player this long in the jet first
AT_HOLD_M = 40.0           # this near the hold short point is there
KEY = "ground:"            # the menu's keys: this, what's asked, and the jet's name
ASKS = {"taxi": "Ready to taxi", "again": "Say again", "runway": "Which runway?", "lost": "Where do I go from here?"}
HOME_ASKS = {"taxi": "Request taxi", "again": ASKS["again"], "lost": ASKS["lost"]}   # in the menu of a jet that's landed
WAY_TEXT_S, SHORT_TEXT_S = 40, 20
WHO = ("Station calling Ground, who's calling?", "Station calling Ground, say your callsign.", "Last caller, who was that?",
       "Calling Ground, say again your callsign.", "Aircraft calling Ground, identify yourself.", "Ground here, who am I talking to?")
TALKING_S = 40.0           # what a player says with their callsign this soon after GROUND spoke to them is to GROUND, "Ground" or not


@dataclass
class Departure:
    """One players' jet, from its player getting in till it takes off."""
    unit: str                          # its name in DCS ("Uzi 4-1"), which is what it's called
    group: str
    flight_id: str
    airbase: str
    since: float                       # when its player was first seen in it (campaign time)
    pos: Pos
    hdg: float | None = None
    phase: str = "stand"               # "stand", "taxi" (it has its clearance), "hold" (it's been there)
    runway: RunwayEnd | None = None
    out: Way | None = None             # as it was planned
    way: list[Pos] = field(default_factory=list)   # to the hold short point
    way_at: float = 0.0                # when it was given
    told_to: float = 0.0               # what's left of the way after the last turn told of
    missing: int = 0
    spoken_at: float = -1e9            # when GROUND last spoke to it (time.monotonic)


class Departures:
    """Owned by the Session."""

    def __init__(self, engine: Engine, rides: Rides, home: Any) -> None:
        self.e, self.rides, self.home = engine, rides, home    # home: campaign/arrivals.py, whose the jets are once they've landed
        self.jets: dict[str, Departure] = {}
        self.gone: set[str] = set()                            # they've taken off
        self.unknown: dict[tuple[str, str], tuple[str, float]] = {}    # (station, who in SRS) -> what they asked without a callsign, and when
        self.who = ""                                          # how it last asked who's calling
        home.ground = self
        self.menus: dict[str, tuple[tuple[str, bool], ...]] = {}   # group -> the jets in its menu, and whether they've landed
        self.towers: dict[str, tuple[float, ...]] = {}         # airbase -> GROUND's frequencies (MHz): its tower's
        if self._radio() is not None:
            self._radio().words, self._radio().on_heard = calls.WORDS, self.on_heard

    @property
    def st(self) -> Any:
        return self.e.state

    # ---------- inputs ----------

    def on_mission(self) -> None:
        self.jets, self.gone, self.menus, self.unknown = {}, set(), {}, {}

    def on_event(self, data: dict[str, Any]) -> None:
        kind, name = data.get("kind"), str((data.get("unit") or {}).get("name") or "")
        if kind == "takeoff" or kind == "unit_killed":
            self.gone.add(name)
            self.jets.pop(name, None)
        elif kind == "birth":           # its player's in it again, on its stand
            self.gone.discard(name)
            self.jets.pop(name, None)
        elif kind == "menu_select" and str(data.get("key") or "").startswith(KEY):
            what, _, unit = str(data["key"]).removeprefix(KEY).partition(":")
            if unit in self.jets and what in ASKS:
                self.e.background(self.request(unit, what))
            elif unit in self.home.jets and what in ASKS:
                self.e.background(self.home.request(unit, what))

    # ---------- the tick ----------

    async def tick(self) -> None:
        now = {str(p.get("name")): p for p in self.e.players if isinstance(p, dict) and isinstance(p.get("pos"), dict)}
        for name, p in now.items():
            self._seen(name, p)
        if self._radio() is not None:
            for airbase in {d.airbase for d in (*self.jets.values(), *self.home.jets.values())}:
                self._radio().open(f"{airbase} Ground", await self._tower(airbase))
        for d in list(self.jets.values()):
            p = now.get(d.unit)
            if p is None:
                d.missing += 1
                if d.missing >= GONE_TICKS:
                    del self.jets[d.unit]
                continue
            d.missing = 0
            if d.phase == "taxi":
                await self._guide(d)
            elif d.phase == "stand" and self._late(d):
                log.info("GROUND calls %s: it hasn't asked", d.unit)
                await self.request(d.unit, "taxi")
        await self._menus()

    def _seen(self, name: str, p: dict[str, Any]) -> None:
        pos = Pos(float(p["pos"]["x"]), float(p["pos"]["y"]))
        d = self.jets.get(name)
        if d is None:
            if name in self.gone or name in self.home.jets or float(p.get("spd") or 0.0) > SLOW_MS:
                return
            who = self.e.air.ident(name)
            f = self.st.flights.get(who[0]) if who else None
            if f is None or not who[1] or f.id not in self.e.air.client or f.mid_air:
                return
            airbase = self.rides.airbase(f)
            at = self.e.airbase_pos(airbase) if airbase else None
            if at is None or _d(at, pos) > AT_FIELD_M:
                return
            d = self.jets[name] = Departure(name, str(f.dcs_group or f.client_group or ""), f.id, airbase, self.st.clock, pos)
        d.pos = pos
        d.hdg = float(p["hdg"]) if isinstance(p.get("hdg"), (int, float)) else None

    def _late(self, d: Departure) -> bool:
        """Its flight ought to be on its way, and nobody in it has asked."""
        f, now = self.st.flights.get(d.flight_id), self.st.clock
        return f is not None and now >= f.takeoff_time - LATE_CALL_S and now - d.since >= SETTLE_S \
            and not any(o.phase != "stand" for o in self.jets.values() if o.flight_id == d.flight_id)

    # ---------- what's asked, and the answers ----------

    async def request(self, unit: str, what: str) -> None:
        """A player's call to GROUND (``ASKS``), about their jet."""
        d = self.jets.get(unit)
        if d is None:
            return
        log.info("GROUND %s asks: %s", unit, what)
        if what == "runway":
            if d.runway is None:
                await self._runway(d)
            await self._say(d, f"runway {d.runway.name}, {self._wind()}." if d.runway is not None else "no runway to give you.", SHORT_TEXT_S)
        elif what == "again" and d.phase == "hold":
            await self._say(d, self._at_hold(d), SHORT_TEXT_S)
        elif what == "again" and d.way and _off(d.pos, d.way) <= ASTRAY_M:
            d.way = rest_of(d.way, d.pos)
            await self._clear(d)
        else:                          # ready to taxi; lost; or there was nothing to say again
            await self._plan(d)

    async def on_heard(self, station: str, who: str, text: str) -> None:
        """What a player (``who``, in SRS) says on GROUND's frequency. The callsign they give says which jet it's about: there can be many
        on it. Without one GROUND asks who's calling, and the callsign alone is enough of an answer. Without "Ground" it's to somebody
        else, unless GROUND has just spoken to them and all of it was words it knows."""
        call, airbase = calls.parse(text), station.removesuffix(" Ground")
        d = self._called(airbase, call.callsign)
        now, (asked, asked_at) = time.monotonic(), self.unknown.get((station, who), ("", -1e9))
        answers = now - asked_at < TALKING_S            # they've been asked who they are
        recent = answers or d is not None and now - d.spoken_at < TALKING_S
        to_us = call.ground or recent and "[unk]" not in text
        ask = call.ask or (asked if answers else "")
        log.info("GROUND hears %s (%s): %r: %s", who or "somebody", d.unit if d else "no jet's callsign", text, (ask or "unclear") if to_us else "not to it")
        if not to_us:
            return
        if d is None:
            if self._radio() is not None and ask != "ack":
                self.unknown[(station, who)] = (ask, now)
                self.who = random.choice([w for w in WHO if w != self.who])    # not the same twice running
                self._radio().say(station, await self._tower(airbase), self.who, about=f"who {who}")
            return
        self.unknown.pop((station, who), None)
        ground = self if isinstance(d, Departure) else self.home
        if ask == "check":
            await ground._say(d, "loud and clear.", SHORT_TEXT_S)
        elif ask == "ready":
            await ground.request(d.unit, "again" if d.phase == "hold" else "taxi")
        elif ask in ASKS:
            await ground.request(d.unit, ask)
        elif ask == "ack":
            if ground is self and self._wrong(d, call.runways):
                await self._say(d, f"negative, runway {d.runway.name}. Hold short of runway {d.runway.name}.", SHORT_TEXT_S, urgent=True)
        else:
            await ground._say(d, "say again?" if "[unk]" in text else "go ahead.", SHORT_TEXT_S)

    def _called(self, airbase: str, callsign: str) -> Any:
        """The jet there with the callsign, on its way out (a Departure) or home (an Arrival); "Uzi 4" does while only one of that
        flight's is."""
        found = [d for d in (*self.jets.values(), *(a for a in self.home.jets.values() if a.phase != "down")) if callsign and d.airbase == airbase
                 and (d.unit == callsign or d.unit.startswith((f"{callsign}-", f"{callsign} ")))]
        return found[0] if len(found) == 1 else None

    def _wrong(self, d: Departure, said: tuple[int, ...]) -> bool:
        """They read back a runway that isn't theirs, nor one on their way."""
        if d.runway is None or not said:
            return False
        ours = int(d.runway.name[:2])
        ways = {int(n[:2]) for c in (d.out.crosses if d.out is not None else []) for n in c.name.split("/")}
        return ours not in said and any(n not in ways for n in said)

    async def _net(self, d: Departure) -> Any:
        return (await self.rides.base_at(d.airbase)).net

    async def _runway(self, d: Departure) -> None:
        """The runway in use, as its kneeboard has it."""
        net = await self._net(d)
        if net is None or not net.edges:
            return
        spots = [j.pos for j in self.rides.jets.get(d.flight_id, [])] or [d.pos]
        near = Pos(sum(p.x for p in spots) / len(spots), sum(p.y for p in spots) / len(spots))
        use = in_use(net, self._weather(), self._magvar(), near=near)
        d.runway = use[0] if use else None

    async def _plan(self, d: Departure, urgent: bool = False) -> None:
        """The way from where it is, told."""
        if d.runway is None:
            await self._runway(d)
        net = await self._net(d)
        try:
            if d.runway is None:
                raise ValueError("no runway")
            d.out = way_out(net, d.pos, d.runway, self._magvar())
        except ValueError as e:
            log.info("GROUND no way for %s at %s: %s", d.unit, d.airbase, e)
            d.phase = "hold"           # nothing to guide it along
            await self._say(d, f"runway {d.runway.name}, {self._wind()}. Taxi at your discretion." if d.runway is not None else "taxi at your discretion.", SHORT_TEXT_S)
            return
        end = d.out.hold or d.out.entry
        way = d.out.route
        i = min(range(len(way) - 1), key=lambda i: _off(end, way[i:i + 2]))
        d.way, d.phase = [*way[:i + 1], end], "taxi"
        await self._clear(d, urgent)

    async def _clear(self, d: Departure, urgent: bool = False) -> None:
        """The clearance, from where it is."""
        d.way_at = self.e.model_t or 0.0
        words, d.told_to = directions(d.way, d.hdg, "the hold", "", await self._net(d), pockets=False)
        cross = [c for c in d.out.crosses if _off(c.pos, d.way) <= CLEAR_M]      # those still ahead
        over = "".join(f" {'Taxi along' if c.along else 'Cross'} runway {c.name}." for c in cross)
        log.info("GROUND %s: runway %s: %s", d.unit, d.runway.name, words)
        await self._say(d, f"taxi to runway {d.runway.name}, {self._wind()}: {words}.{over} Hold short of runway {d.runway.name}.", WAY_TEXT_S, flight=True, urgent=urgent)

    async def _guide(self, d: Departure) -> None:
        """On its way: the next turns as it gets to them, the hold, or another way if it's astray."""
        if _off(d.pos, d.way) <= ASTRAY_M:
            rest = rest_of(d.way, d.pos)
            if length(rest) <= AT_HOLD_M:
                d.phase = "hold"
                await self._say(d, self._at_hold(d), SHORT_TEXT_S)
            elif d.told_to and length(rest) <= d.told_to:   # round the last turn it was told of
                words, d.told_to = directions(rest, None, "the hold", "", await self._net(d), pockets=False)
                await self._say(d, f"{words}.", WAY_TEXT_S)
            return
        if (self.e.model_t or 0.0) - d.way_at < AGAIN_S:
            return
        net = await self._net(d)
        if d.runway is not None and _off(d.pos, [d.runway.threshold, d.runway.far]) < CLEAR_M:
            d.phase = "hold"           # it's on its runway: it found it by itself
        elif not any(_off(d.pos, [p, q]) < CLEAR_M for p, q in runways(net)):
            await self._plan(d, urgent=True)

    def _at_hold(self, d: Departure) -> str:
        f = self.st.flights.get(d.flight_id)
        back = f" Backtrack {feet(d.out.back_m)} to its end." if d.out is not None and d.out.back_m else ""
        when = f" Take-off {self.e.session.tod(f.takeoff_time)}." if f is not None and f.takeoff_time > self.st.clock else ""
        return f"runway {d.runway.name if d.runway else ''} is yours when it's clear, {self._wind()}.{back}{when}"

    def _magvar(self) -> float:
        return float(getattr(getattr(self.e, "scenario", None), "magvar", 0.0) or 0.0)

    def _weather(self) -> dict[str, Any] | None:
        return self.e.session.mission_weather()

    def _wind(self) -> str:
        wf = wind_from((self._weather() or {}).get("wind_ground"))
        if wf is None or wf[1] / KT < CALM_KT:
            return "wind calm"
        return f"wind {round((wf[0] - self._magvar()) % 360) or 360:03d} at {wf[1] / KT:.0f}"

    # ---------- to DCS ----------

    async def _call(self, op: str, data: dict[str, Any]) -> None:
        try:
            await self.e.mission_call(op, data)
        except (BridgeError, asyncio.TimeoutError) as e:   # they've left, or DCS has stopped
            log.warning("GROUND %s failed: %s", op, e)

    async def _say(self, d: Departure, text: str, seconds: int, flight: bool = False, urgent: bool = False) -> None:
        """``flight``: for all its players, if there are more. ``urgent``: ahead of others on the radio."""
        f: Flight | None = self.st.flights.get(d.flight_id)
        more = flight and f is not None and sum(o.flight_id == d.flight_id for o in self.jets.values()) > 1
        who = f"{f.callsign} flight" if more else d.unit
        await self._call("message", {"audience": f"group:{d.group}", "duration": seconds, "text": f"GROUND: {who}, {text}"})
        d.spoken_at = time.monotonic()
        await self.on_air(d.airbase, d.unit, who, text, urgent)

    async def on_air(self, airbase: str, unit: str, who: str, text: str, urgent: bool = False) -> None:
        """What GROUND there says to ``who``, about the jet, on the radio if there's one."""
        if self._radio() is not None:
            self._radio().say(f"{airbase} Ground", await self._tower(airbase), f"{who}, Ground. {text[:1].upper()}{text[1:]}", about=unit,
                              urgent=urgent)

    def _radio(self) -> Any:
        """The campaign's radio (campaign/radio.py), when there is one."""
        radio = getattr(self.e, "radio", None)
        return radio if radio is not None and radio.on else None

    async def _tower(self, airbase: str) -> tuple[float, ...]:
        """The airfield's tower's frequencies (MHz), which GROUND is on: the ones on the kneeboard."""
        if airbase not in self.towers:
            from tools.extract_theater import DCS_DIR
            fields = await asyncio.to_thread(navaids.load, self.rides.dcs_dir or DCS_DIR, self.rides.theatre or "Syria")
            ab = (getattr(self.e, "airbases", None) or {}).get(airbase) or {}
            info = fields.get(int(ab["id"])) if "id" in ab else navaids.by_name(fields, airbase)
            self.towers[airbase] = tuple(m for m in (info.uhf_mhz, info.vhf_mhz) if m) if info is not None else ()
            if not self.towers[airbase]:
                log.warning("GROUND %s has no tower frequency: only the text there", airbase)
        return self.towers[airbase]

    async def _menus(self) -> None:
        """What each group can ask: for its jet, or for each of them."""
        want: dict[str, tuple[tuple[str, bool], ...]] = {}
        for d in sorted((*self.jets.values(), *(a for a in self.home.jets.values() if a.phase != "down")), key=lambda d: d.unit):
            want[d.group] = (*want.get(d.group, ()), (d.unit, not isinstance(d, Departure)))
        for g in [g for g in {*want, *self.menus} if want.get(g) != self.menus.get(g)]:
            units = want.get(g, ())
            asks = {u: [{"label": label, "key": f"{KEY}{what}:{u}"} for what, label in (HOME_ASKS if home else ASKS).items()]
                    for u, home in units}
            items = next(iter(asks.values())) if len(units) == 1 else [{"label": u, "items": asks[u]} for u in asks]
            if units:
                self.menus[g] = units
            else:
                del self.menus[g]
            await self._call("menu", {"audience": f"group:{g}", "root": "Ground", "items": items})
