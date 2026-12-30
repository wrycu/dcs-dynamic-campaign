"""Test aid: be diverted in the air (backlog item 24, campaign/diverts.py) without waiting for the war to need you.

    uv run python -m tools.divert_test [--jet A-10C_2|F-16C_50|FA-18C_hornet|F-15ESE]

As tools/damage_test.py: a server on a war of its own (build/saves/divert_test.json; your campaign's isn't touched), so
stop the usual one first and have any mission running in DCS as the host. Pick blue: you're put in a jet in the air,
north of King Abdullah II. Then F10 > Other > Divert test:

    Troops in contact     OPS asks you: answer in F10 > Other > Divert (Accept, Decline; then Say again, Give it back)
    Supply column         the same, for a column on the road
    Divert an AI flight   a pair flying north beside you is sent off to the west: does it turn?

With SRS on (``srs`` in config/campaign.toml), OPS asks by voice too, on your flight's own frequency (channel 1, FLIGHT; the Viper's on COMM 2), and
you can answer there: "Ops, accept" (docs/comms.md).

What the campaign made of it is said on screen and in the log (DAMAGE-TEST): OK or FAILED.
"""
from __future__ import annotations

import asyncio
import math
from pathlib import Path
from typing import Any

from campaign.comms import is_vhf
from campaign.bubble import strength
from campaign.diverts import OFFER_S, Need, Offer
from campaign.flight_spawn import assign_number, callsign_of
from campaign.ground_war import CONVOY_TYPES
from campaign.model import (Battle, Flight, FlightState, GroundOrder, GroundRole, GroundUnit, ObjectiveType, Pos, Side, SpawnState,
                            StartMode, Waypoint)
from campaign.planner import pick_loadout
from tools.damage_test import FT, NM, DamageTest, dist, off, serve, toward

SAVE = Path("build/saves/divert_test.json")
START_FT, TURN_S, COLUMN_M = 12_000, 150, 15_000


class DivertTest(DamageTest):
    TITLE = "Divert test"
    MENU = [("vt_tic", "Troops in contact"), ("vt_column", "Supply column"), ("vt_ai", "Divert an AI flight")]

    def steps(self) -> dict[str, Any]:
        return {"vt_tic": self.contact, "vt_column": self.column, "vt_ai": self.pair}

    def town(self) -> Any:
        """Theirs with a garrison, the nearest to the jets' base."""
        held = [o for i, o in self.objs.items() if o.type is ObjectiveType.CITY and i in self.st.objectives
                and self.st.objectives[i].owner is Side.RED and any(strength(u) for u in self.e.diverts.gw.at(i, Side.RED))]
        return min(held, key=lambda o: dist(o.pos, self.base.pos))

    def start(self) -> tuple[Pos, float, float]:
        way = toward(self.base.pos, self.town().pos)
        return off(self.base.pos, way, 5 * NM), START_FT * FT, way

    def route(self) -> list[Pos]:
        return [off(self.base.pos, toward(self.base.pos, self.town().pos), 12 * NM)]

    async def ask(self, need: Need) -> None:
        d, f = self.e.diverts, self.flight
        if f is None or f.spawn is not SpawnState.SPAWNED:
            return self.say("get into your jet first", ok=False)
        f.state = FlightState.ENROUTE      # an air start has no take-off
        if f.id in d.active or f.id in d.offers:
            return self.say("one at a time: decline or give back the last one (F10 > Other > Divert)", ok=False)
        d.refused.pop(need.key, None)
        d.offers[f.id] = Offer(need, f.id, self.st.clock + OFFER_S)
        on = f" On the radio: {f.freq_mhz:.3f}, {'COMM 2 (VHF) ' if is_vhf(f.freq_mhz) else ''}channel 1." if self.e.radio.on and f.freq_mhz else ""
        self.say(f"OPS is asking {f.callsign}: look for its text, and F10 > Other > Divert.{on}")
        await self.until(lambda: f.id not in d.offers, OFFER_S + 60)
        a = d.active.get(f.id)
        if a is None:
            return self.say("declined, or not answered: the menu should be gone and your flight as it was")
        self.say(f"accepted: the campaign has {f.callsign} on {f.mission} at {f.target_id}", f.target_id == need.target)

    async def contact(self) -> None:
        o = self.town()
        self.st.battles.setdefault(o.id, Battle(o.id, Side.BLUE, self.st.clock))
        await self.ask(Need(f"tic:{o.id}", "tic", 3.0, o.id, o.pos))

    async def column(self) -> None:
        gw, o = self.e.diverts.gw, self.town()
        ways = [p for i, q in self.objs.items() if i in self.st.objectives and dist(q.pos, o.pos) < 80_000
                and (p := gw.path(o.id, i, Side.RED)) and gw.path_m(p) > COLUMN_M]
        if not ways:
            return self.say(f"no road for a column from {o.name}", ok=False)
        way = min(ways, key=gw.path_m)
        comp = dict(CONVOY_TYPES[Side.RED])
        c = GroundUnit(f"convoy_test_{self.serial}_{int(self.st.clock)}", Side.RED, "Test supply column", GroundRole.SUPPLY, comp, o.pos, o.id,
                       GroundOrder.MOVE, load=0.3, full=sum(comp.values()), full_composition=dict(comp))
        self.st.ground_units[c.id] = c
        gw.order(c, way, GroundOrder.MOVE)
        await self.ask(Need(f"convoy:{c.id}", "convoy", 1.0, c.id, c.pos))

    async def pair(self) -> None:
        d = self.e.diverts
        here, alt, way = self.start()
        if self.e.players and (p := self.e.players[0].get("pos")):
            here = Pos(float(p["x"]), float(p["y"]))
        at, goal = off(here, way + math.pi / 2, 3 * NM), off(here, way, 60 * NM)
        sq = next(q for q in self.st.squadrons.values() if q.side is Side.BLUE and q.aircraft_type == "F-16C_50")
        self.n += 1
        fid = f"blue_divert_ai_{self.serial + self.n}"
        f = Flight(fid, "", sq.id, "", "BAI", 2, pick_loadout(sq.aircraft_type, "BAI"),
                   [Waypoint(goal, alt), Waypoint(self.objs[sq.base_id].pos, 0.0, action="LAND", params={"base": sq.base_id})],
                   takeoff_time=self.st.clock, state=FlightState.ENROUTE, start=StartMode.AIR, pos=at, alt_m=alt, hdg=math.degrees(way) % 360,
                   speed_ms=200.0)
        f.number = assign_number(self.st, Side.BLUE, fid)
        f.callsign = callsign_of(Side.BLUE, f.number)
        self.st.flights[fid] = f
        await self.until(lambda: f.spawn is SpawnState.SPAWNED, 60)
        if f.spawn is not SpawnState.SPAWNED:
            return self.say("the pair didn't come into DCS (see the log)", ok=False)
        self.say(f"{f.callsign} is 3 nm to your right, flying your way. In 30 s it's sent off to the left")
        await asyncio.sleep(30)
        to = off(f.pos, way - math.pi / 2, 40 * NM)
        d.send(f, Need(f"tic:test_{fid}", "tic", 1.0, f"test_{fid}", to))
        self.say(f"{f.callsign} has its new route: look for it crossing ahead of you")
        was = dist(f.pos, to)
        await asyncio.sleep(TURN_S)
        nearer = (was - dist(f.pos, to)) / NM
        self.say(f"{f.callsign} is {nearer:.0f} nm nearer to where it was sent", nearer > 5)


def main() -> None:
    serve(__doc__ or "", SAVE, "build/divert_test.log", test=DivertTest)


if __name__ == "__main__":
    main()
