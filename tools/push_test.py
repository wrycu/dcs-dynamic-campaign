"""Test aid: a package that holds at the rendezvous and pushes together (backlog item 46, campaign/push.py), seen from beside it.

    uv run python -m tools.push_test [--jet A-10C_2|F-16C_50|FA-18C_hornet|F-15ESE]

As tools/divert_test.py: a server on a war of its own (build/saves/push_test.json; your campaign's isn't touched), so
stop the usual one first and have any mission running in DCS as the host. Pick blue: you're put in a jet in the air,
north of King Abdullah II. Then F10 > Other > Push test:

    A package on time     two pairs of F-16s meet 15 nm to your left, circle, and leave one after the other
    One of them is late   the second pair starts far off: the first waits for it, and you're told so

You're in the package too, so you get its texts. With SRS on (``srs`` in config/campaign.toml), OPS says them on the
package's frequency (channel 2, PACKAGE; channel 1 on the Viper's COMM 1), and the pairs say there that they hold and push.
 Fly over and watch, or use F2. What the campaign made of it is said
on screen and in the log (DAMAGE-TEST): OK or FAILED.
"""
from __future__ import annotations

import asyncio
import math
from pathlib import Path
from typing import Any

from campaign.flight_spawn import assign_number, callsign_of
from campaign.model import Flight, FlightState, Package, Pos, Side, SpawnState, StartMode, Waypoint
from campaign.planner import pick_loadout
from tools.damage_test import NM, dist, off, serve
from tools.divert_test import DivertTest

SAVE = Path("build/saves/push_test.json")
PUSH_S, APART_S, SEEN_S = 300, 60, 90       # the first push, the second pair's after it, and how long they're watched after
NEAR_NM, FAR_NM = 12, 55                    # how far from the RV a pair starts: on time, and late
FT = 0.3048


class PushTest(DivertTest):
    TITLE = "Push test"
    MENU = [("pt_time", "A package on time"), ("pt_late", "One of them is late")]

    def steps(self) -> dict[str, Any]:
        return {"pt_time": self.on_time, "pt_late": self.one_late}

    async def new_flight(self) -> None:
        """In its package from the start: the kneeboard and the jet's presets, with the package's frequency, are made before the test is picked."""
        await super().new_flight()
        if self.flight is not None:
            pkg = Package(f"pkg_push_{self.serial + self.n}", Side.BLUE, "", self.st.clock, [self.flight.id])
            self.st.packages[pkg.id], self.flight.package_id = pkg, pkg.id

    def pair(self, pkg: Package, at: Pos, rv: Pos, goal: Pos, push: float, alt: float) -> Flight:
        sq = next(q for q in self.st.squadrons.values() if q.side is Side.BLUE and q.aircraft_type == "F-16C_50")
        self.n += 1
        fid = f"blue_push_ai_{self.serial + self.n}"
        f = Flight(fid, pkg.id, sq.id, "", "BAI", 2, pick_loadout(sq.aircraft_type, "BAI"),
                   [Waypoint(rv, alt, params={"tag": "RV", "push": push}), Waypoint(goal, alt),
                    Waypoint(self.objs[sq.base_id].pos, 0.0, action="LAND", params={"base": sq.base_id})],
                   takeoff_time=self.st.clock, state=FlightState.ENROUTE, start=StartMode.AIR, pos=at, alt_m=alt,
                   hdg=math.degrees(math.atan2(rv.y - at.y, rv.x - at.x)) % 360, speed_ms=200.0)
        f.number = assign_number(self.st, Side.BLUE, fid)
        f.callsign = callsign_of(Side.BLUE, f.number)
        self.st.flights[fid] = f
        pkg.flight_ids.append(fid)
        return f

    async def on_time(self) -> None:
        await self.package(NEAR_NM)

    async def one_late(self) -> None:
        await self.package(FAR_NM)

    async def package(self, second_nm: float) -> None:
        if len(self.busy) > 1:
            return self.say("one at a time: wait for the other to finish", ok=False)
        me = self.flight
        if me is None or me.spawn is not SpawnState.SPAWNED:
            return self.say("get into your jet first", ok=False)
        me.state = FlightState.ENROUTE      # an air start has no take-off
        here, alt, way = self.start()
        if self.e.players and (p := self.e.players[0].get("pos")):
            here = Pos(float(p["x"]), float(p["y"]))
        west = way - math.pi / 2
        rv = off(here, west, 15 * NM)
        goal, now, late = off(rv, west, 45 * NM), self.st.clock, second_nm > NEAR_NM
        pkg = self.st.packages[me.package_id]
        pkg.tot, pkg.flight_ids = now + PUSH_S, [me.id]          # without the last test's pairs
        self.e.pushes.waited.pop(pkg.id, None)
        self.e.pushes.left.pop(pkg.id, None)
        before = (me.waypoints, me.next_wp)
        me.next_wp, me.hold_until = 0, now + PUSH_S     # at the rendezvous already, wherever they fly
        me.waypoints = [Waypoint(here, alt, params={"push": now + PUSH_S})] + me.waypoints[before[1]:]
        self.e.pushes.gone.discard(me.id)
        try:
            a = self.pair(pkg, off(rv, way, NEAR_NM * NM), rv, goal, now + PUSH_S, alt)
            b = self.pair(pkg, off(rv, way + math.pi, second_nm * NM), rv, goal, now + PUSH_S + APART_S, alt + 2_000 * FT)
            pairs = [a, b]
            self.say(f"{a.callsign} and {b.callsign} meet 15 nm to your left and leave in {PUSH_S // 60} minutes"
                     + (f", but {b.callsign} is {second_nm} nm off: late" if late else "")
                     + (f". On the radio: {pkg.freq_mhz:.3f}, your PACKAGE preset" if self.e.radio.on and pkg.freq_mhz else ""))
            if not await self.until(lambda: a.spawn is SpawnState.SPAWNED, 60):
                return self.say(f"{a.callsign} didn't come into DCS (see the log)", ok=False)
            there = await self.until(lambda: a.hold_until is not None, PUSH_S)
            self.say(f"{a.callsign} is at the rendezvous: look for it circling there" if there
                     else f"{a.callsign} never got to the rendezvous", there)
            moved = 0.0
            if late:
                await self.until(lambda: pkg.tot > now + PUSH_S, PUSH_S)
                moved = pkg.tot - now - PUSH_S
                self.say(f"the push moved back {moved / 60:.0f} minutes for {b.callsign}; you should have had a text about it", moved > 0)
            for f in pairs:
                gone = await self.until(lambda: f.id in self.e.pushes.gone, PUSH_S + APART_S + moved + 60)
                if not gone:
                    self.say(f"{f.callsign} never pushed", ok=False)
                    continue
                self.say(f"{f.callsign} pushes: look for it leaving to the west")
                was = dist(f.pos, goal)
                await asyncio.sleep(SEEN_S if f is b else min(SEEN_S, APART_S - 10))
                nearer = (was - dist(f.pos, goal)) / NM
                self.say(f"{f.callsign} is {nearer:.0f} nm nearer to where it was going", nearer > 2)
        finally:
            me.waypoints, me.next_wp = before
            me.hold_until = None


def main() -> None:
    serve(__doc__ or "", SAVE, "build/push_test.log", test=PushTest)


if __name__ == "__main__":
    main()
