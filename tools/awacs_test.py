"""Test aid: talk to the AWACS (backlog item 72, campaign/skyeye.py) without waiting for the war to send you fighters.

    uv run python -m tools.awacs_test [--jet A-10C_2|F-16C_50|FA-18C_hornet|F-15ESE]

As tools/damage_test.py: a server on a war of its own (build/saves/awacs_test.json; your campaign's isn't touched), so stop the usual one
first and have any mission running in DCS as the host. Pick blue: you're put in a jet in the air, by King Abdullah II, and the AWACS is on
station at once. It needs ``srs`` and ``awacs_voice`` in config/campaign.toml, and SRS. Then F10 > Other > AWACS test:

    Who to call           the AWACS's callsign and frequency, and yours
    MiGs from the front   two of them, 45 nm out, flying at you. They don't shoot

What the campaign made of it is said on screen and in the log (DAMAGE-TEST).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from campaign.flight_spawn import assign_number, callsign_of
from campaign.model import Flight, FlightState, ObjectiveType, Pos, Side, SpawnState, StartMode, Waypoint
from campaign.support import orbit_of, support_flights
from tools.damage_test import FT, NM, DamageTest, dist, off, serve, toward

SAVE = Path("build/saves/awacs_test.json")
START_FT, MIGS_NM, MIGS_FT = 15_000, 45, 20_000


class AwacsTest(DamageTest):
    TITLE = "AWACS test"
    MENU = [("at_who", "Who to call"), ("at_migs", "MiGs from the front")]

    def steps(self) -> dict[str, Any]:
        return {"at_who": self.who, "at_migs": self.migs, "at_ready": self.ready}

    def front(self) -> float:
        theirs = [o for i, o in self.objs.items() if o.type is ObjectiveType.CITY and i in self.st.objectives and self.st.objectives[i].owner is Side.RED]
        return toward(self.base.pos, min(theirs, key=lambda o: dist(o.pos, self.base.pos)).pos)

    def start(self) -> tuple[Pos, float, float]:
        way = self.front()
        return off(self.base.pos, way, -10 * NM), START_FT * FT, way % (2 * math.pi)

    def route(self) -> list[Pos]:
        return [self.base.pos]

    async def new_flight(self) -> None:
        await super().new_flight()
        if self.flight is not None:         # one it can hear: "Tester" isn't
            self.flight.callsign = callsign_of(Side.BLUE, self.flight.number)

    async def seat(self) -> None:
        await super().seat()
        self.e.background(self.run("at_ready"))

    async def ready(self) -> None:
        f = self.flight
        if not await self.until(lambda: f.spawn is SpawnState.SPAWNED, 300):
            return
        f.state = FlightState.ENROUTE       # an air start has no take-off
        if not self.e.skyeye.on:
            return self.say("set srs and awacs_voice = true in config/campaign.toml first", ok=False)
        up = lambda: next((a for a in support_flights(self.st, Side.BLUE, "AWACS") if a.state in (FlightState.ENROUTE, FlightState.ON_STATION)), None)
        if not await self.until(lambda: up() is not None, 300):
            return self.say("no AWACS has taken off (see the log)", ok=False)
        orbit_of(up())[1].params["from"] = 0.0          # on station as it is
        self.say("the AWACS is on station: its voice should say SUNRISE on its frequency"
                 if await self.until(lambda: self.e.skyeye.proc is not None, 60) else "its voice didn't start (see the log)")
        await self.who()

    async def who(self) -> None:
        a = self.e.skyeye.awacs()
        if a is None or self.flight is None:
            return self.say("no AWACS on station yet")
        self.say(f"call {a.callsign.split()[0]} on {a.freq_mhz:.3f}, your AWACS preset. You're {self.flight.callsign}-1")

    async def migs(self) -> None:
        if self.flight is None or self.flight.pos is None:
            return self.say("get into your jet first", ok=False)
        here, way = self.flight.pos, self.front()
        at = off(here, way, MIGS_NM * NM)
        sq = next(q for q in self.st.squadrons.values() if q.side is Side.RED and q.aircraft_type == "MiG-29A")
        self.n += 1
        fid = f"red_awacs_test_{self.serial + self.n}"
        f = Flight(fid, "", sq.id, "", "FERRY", 2, "", [Waypoint(off(here, way, -40 * NM), MIGS_FT * FT),
                                                         Waypoint(self.objs[sq.base_id].pos, 0.0, action="LAND", params={"base": sq.base_id})],
                   takeoff_time=self.st.clock, state=FlightState.ENROUTE, start=StartMode.AIR, pos=at, alt_m=MIGS_FT * FT,
                   hdg=math.degrees(way + math.pi) % 360, speed_ms=230.0)
        f.number = assign_number(self.st, Side.RED, fid)
        f.callsign = callsign_of(Side.RED, f.number)
        self.st.flights[fid] = f
        self.say(f"two MiG-29s, {MIGS_NM} nm out, are flying at you. Give it 15 seconds, then ask for a bogey dope")


def main() -> None:
    serve(__doc__ or "", SAVE, "build/awacs_test.log", test=AwacsTest)


if __name__ == "__main__":
    main()
