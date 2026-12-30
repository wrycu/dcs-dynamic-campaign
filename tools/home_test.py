"""Test aid: the way home after landing (backlog item 70, campaign/arrivals.py), from a short final.

    uv run python -m tools.home_test             only its end: the debrief window in the briefing room, nothing to fly
                                                 (tools/debrief_test.py, which see)
    uv run python -m tools.home_test --fly [--jet A-10C_2|F-16C_50|FA-18C_hornet|F-15ESE]

With --fly, as tools/divert_test.py: a server on a war of its own (build/saves/home_test.json; your campaign's isn't touched), so
stop the usual one first and have any mission running in DCS as the host. Pick blue: you're put in a jet in the air,
3 nm out on the final of its base's runway in use, the field straight ahead. Land, and do as you're told:
GROUND says which way to leave the runway, and gives you a stand and the way to it once you're clear and request taxi, the crew that'll fuel and arm it waves you in, shut down. The Humvee that set off when you
landed takes you to the briefing room (F10 > Other > Briefing room, or -room, not to wait for it).

F10 > Other > Home test > An AI pair comes home: two of your squadron land after you (start it once you're down, or parked): each is
parked where it stopped.

What the campaign made of it is said on screen and in the log (DAMAGE-TEST): OK or FAILED.
"""
from __future__ import annotations

import asyncio
import logging
import math
import sys
from pathlib import Path
from typing import Any

from campaign import comms, taxinet
from campaign.flight_spawn import assign_number, callsign_of
from campaign.model import Flight, FlightState, Pos, Side, SpawnState, StartMode, Waypoint
from campaign.planner import pick_loadout
from campaign.taxi_brief import RunwayEnd, in_use
from tools import debrief_test
from tools.damage_test import FT, NM, DamageTest, dist, off, serve
from tools.extract_theater import DCS_DIR

log = logging.getLogger("campaign")

SAVE = Path("build/saves/home_test.json")
FINAL_NM, START_FT = 3, 1_000          # above the field: a 3 degree slope
PAIR_NM = 15
LANDING_S, TAXI_S, RIDE_S = 900, 1500, 900
WATCH_S = 2.0


def tower_first(pre: list[comms.Preset]) -> list[comms.Preset]:
    """The field's tower, which GROUND is on, on channels 1 and 2, then the rest: the second radio starts with the
    package twice (``comms.second_radio``), so both radios have it first. As they were if there's no tower."""
    tower = next((p for p in pre if p.name == "TOWER"), None)
    if tower is None:
        return pre
    order = [tower, tower, *(p for p in pre if p is not tower and p.radio == 1)]
    return [comms.Preset(i, p.name, p.who, p.mhz) for i, p in enumerate(order, 1)] + [p for p in pre if p.radio == 2]


class HomeTest(DamageTest):
    TITLE = "Home test"
    START_MS = 100.0     # 195 kt: slow enough for the gear and a landing from there, in any of them
    MENU = [("ht_pair", "An AI pair comes home")]
    end: RunwayEnd | None = None
    ground_mhz: float | None = None      # GROUND's, which the jet's radios start on

    def steps(self) -> dict[str, Any]:
        return {"ht_pair": self.pair}

    def wrap(self) -> None:
        """The briefing room's in the mission, for the ride back, but nobody's put in it or driven out first."""
        super().wrap()
        self.e.settings.server.briefing_room = True

        async def not_first(pid: int) -> None:
            log.info("DAMAGE-TEST player %s goes straight to the jet, not the briefing room", pid)
        self.s.room.joined = not_first
        homes = self.s.homes
        homes.can = lambda pid: homes.room.slot is not None and homes.room.has_script(pid)
        presets = self.s.radio_presets

        async def ground_first(f: Flight, theatre: str) -> list[comms.Preset]:
            got = tower_first(await presets(f, theatre))
            if got and got[0].name == "TOWER":
                self.ground_mhz = got[0].mhz
                log.info("DAMAGE-TEST the jet's radios start on GROUND's frequency, %.3f", self.ground_mhz)
            return got
        self.s.radio_presets = ground_first

    def field(self) -> str:
        return self.e.dcs_airbase(self.squadron.base_id)

    def in_use(self) -> RunwayEnd | None:
        """The runway in use at the jet's base, from DCS's taxiway file."""
        if self.end is None:
            name = self.field()
            found = taxinet.find(DCS_DIR, self.st.theater_map, name, self.e.airbase_pos(name))
            got = in_use(found[0], self.e.weather, self.e.scenario.magvar) if found else None
            self.end = got[0] if got else None
        return self.end

    def start(self) -> tuple[Pos, float, float]:
        rw = self.in_use()
        ground = float((self.e.airbases.get(self.field()) or {}).get("alt") or 0.0)
        if rw is None:     # no taxiway file: from the south
            return off(self.objs[self.squadron.base_id].pos, math.pi, FINAL_NM * NM), ground + START_FT * FT, 0.0
        way = math.atan2(rw.far.y - rw.threshold.y, rw.far.x - rw.threshold.x)
        return off(rw.threshold, way + math.pi, FINAL_NM * NM), ground + START_FT * FT, way % (2 * math.pi)

    def route(self) -> list[Pos]:
        return []

    async def seat(self) -> None:
        await super().seat()
        self.e.background(self.run("home"))

    async def run(self, key: str) -> None:
        if key != "home":
            return await super().run(key)
        await self.home()

    async def home(self) -> None:
        """Watches the first players' jet all the way."""
        homes, f = self.s.arrivals, self.flight
        if not await self.until(lambda: f.spawn is SpawnState.SPAWNED, 300):
            return
        f.state = FlightState.ENROUTE       # an air start has no take-off
        self.e.air.live[f.id].took_off = True
        want = math.degrees(self.start()[2])
        if await self.until(lambda: f.hdg is not None, 20):
            away = abs((f.hdg - want + 180) % 360 - 180)
            log.info("DAMAGE-TEST the jet heads %.0f true, the field is at %.0f", f.hdg, want)
            if away > 30:
                self.say(f"the jet started {away:.0f} degrees off the way to the field", ok=False)
        self.say(f"the field is {FINAL_NM} nm from the start, on {(want - self.e.scenario.magvar) % 360:03.0f} magnetic: land there"
                 + (f". GROUND is on {self.ground_mhz:.3f}, channels 1 and 2 of your UHF radios" if self.ground_mhz else ""))
        if not await self.until(lambda: any(a.flight_id == f.id for a in homes.jets.values()), LANDING_S):
            return self.say("no landing seen", ok=False)
        a = next(a for a in homes.jets.values() if a.flight_id == f.id)
        if not await self.until(lambda: a.spot is not None, 180):
            return self.say(f"{a.unit} landed, but got no stand", ok=False)
        self.say(f"{a.unit} has stand {a.spot.name or a.spot.term}: look for the F10 mark and the crew there, and the way drawn once you've requested taxi")
        if not await self.until(lambda: a.phase == "down", TAXI_S):
            return self.say("never shut down", ok=False)
        d = dist(a.pos, a.spot.pos)
        self.say(f"shut down {d:.0f} m from the stand's middle. The crew that waited should be at work, and a Humvee on its way", d < 25)
        if not await self.until(lambda: a.unit in self.s.homes.homes, 20):   # it's sent for at the next tick
            self.say("no ride back: it needs the client script and the briefing room in the mission (see the log)", ok=False)
        pid = next((h.pid for u, h in self.s.homes.homes.items() if u == a.unit), None)
        if not await self.until(lambda: a.unit not in homes.jets, TAXI_S + RIDE_S):   # DCS has it till the ride's over
            return
        if pid is not None:
            back = await self.until(lambda: pid in self.s.room.inside, RIDE_S)
            self.say("you're back in the briefing room" if back else "the ride never got to the briefing room", back)
        await self.until(lambda: self.parked(a.frame), 60)
        self.say("the squadron's own aircraft stands where you left yours, with the same crew", self.parked(a.frame))

    def parked(self, n: int | None) -> bool:
        line = self.s.dressing.lines.get(self.squadron.id)
        return line is not None and any(s.static and s.airframe == n for s in line.spots)

    async def pair(self) -> None:
        sq = self.squadron
        here = self.objs[sq.base_id].pos
        at, alt, way = self.start()
        at = off(here, way + math.pi, PAIR_NM * NM)
        self.n += 1
        fid = f"blue_home_ai_{self.serial + self.n}"
        f = Flight(fid, "", sq.id, "", "CAS", 2, pick_loadout(sq.aircraft_type, "CAS"),
                   [Waypoint(here, 0.0, action="LAND", params={"base": sq.base_id})],
                   takeoff_time=self.st.clock, state=FlightState.EGRESS, start=StartMode.AIR, pos=at, alt_m=alt + 2_000 * FT,
                   hdg=math.degrees(way) % 360, speed_ms=180.0)
        f.number = assign_number(self.st, Side.BLUE, fid)
        f.callsign = callsign_of(Side.BLUE, f.number)
        f.airframes = sq.take(2)
        self.st.flights[fid] = f
        if not await self.until(lambda: f.spawn is SpawnState.SPAWNED, 60):
            return self.say(f"{f.callsign} didn't come into DCS (see the log)", ok=False)
        frames = list(f.airframes)
        self.say(f"{f.callsign} is {PAIR_NM} nm out from {self.e.dcs_airbase(sq.base_id)}, coming in to land")
        kept: dict[int, tuple[str, int]] = {}

        def home() -> bool:
            kept.update({n: at for (s, n), at in self.s.dressing.kept.items() if s == sq.id})
            return f.spawn is not SpawnState.SPAWNED
        if not await self.until(home, LANDING_S + TAXI_S):
            return self.say(f"{f.callsign} never got parked", ok=False)
        await asyncio.sleep(10)
        line = self.s.dressing.lines.get(sq.id)
        there = {s.airframe: s.term for s in line.spots if s.static} if line else {}
        ok = [n for n in frames if n in kept and there.get(n) == kept[n][1]]
        self.say(f"{len(ok)} of {f.callsign}'s {len(frames)} jets are parked where they stopped", len(ok) == len(frames))


def main() -> None:
    if "--fly" in sys.argv[1:]:
        sys.argv.remove("--fly")
        serve(__doc__ or "", SAVE, "build/home_test.log", test=HomeTest)
    else:
        debrief_test.main()


if __name__ == "__main__":
    main()
