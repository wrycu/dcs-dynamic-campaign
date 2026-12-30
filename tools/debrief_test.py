"""Test aid: the debrief window in the briefing room (backlog items 16 and 70), nothing to fly.

    uv run python -m tools.debrief_test

As tools/damage_test.py: a server on a war of its own (build/saves/debrief_test.json; your campaign's isn't touched), so
stop the usual one first and have any mission running in DCS as the host. It needs the client script, version 50 or later,
and the briefing room. Pick blue once its mission has loaded: you're put in the briefing room, as if you'd just come back from
two sorties. The debrief window opens there by itself. Choose an answer and file it; the second sortie's follows.

F10 > Other > Debrief test > Two more debriefs: the same again, without another mission.

What the campaign made of it is said on screen and in the log (build/debrief_test.log, DAMAGE-TEST): OK or FAILED.
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from campaign.bubble import strength
from campaign.debrief import Debrief
from campaign.ground_war import MANEUVER
from campaign.model import Flight, FlightState, ObjectiveType, Package, Side, SpawnState, Waypoint
from campaign.planner import pick_loadout
from campaign.protocol import as_list
from campaign.seats import seat_name
from tools.damage_test import FT, START_FT, DamageTest, dist, serve

log = logging.getLogger("campaign")

SAVE = Path("build/saves/debrief_test.json")
OPEN_S, FILE_S = 60, 900      # the window's there this soon; its player has this long to file


class DebriefTest(DamageTest):
    TITLE, MENU = "Debrief test", [("bt_again", "Two more debriefs")]

    def steps(self) -> dict[str, Any]:
        return {"bt_again": self.again}

    def wrap(self) -> None:
        super().wrap()
        self.e.settings.server.briefing_room = True
        self.opened: set[int] = set()      # players whose window is up
        self.sorties = 0

        async def not_yet(pid: int) -> None:
            """Into the room by ``seat``, once there's something to debrief."""
        self.s.room.joined = not_yet
        on_player = self.s.on_player

        def watch(data: dict[str, Any]) -> None:
            if data.get("kind") == "client_web" and data.get("detail") == "debrief: window open":
                self.opened.add(data.get("player_id"))
            on_player(data)
        self.s.on_player = watch

    # ----- sorties that have been flown -----

    def targets(self) -> list[tuple[str, str, Any]]:
        """What they were sent to: (mission, target, where)."""
        u = min((u for u in self.st.ground_units.values() if u.side is Side.RED and u.role in MANEUVER and strength(u) > 0),
                key=lambda u: dist(u.pos, self.base.pos))
        o = min((o for i, o in self.objs.items() if o.type is ObjectiveType.AIRBASE and i in self.st.objectives
                 and self.st.objectives[i].owner is Side.RED), key=lambda o: dist(o.pos, self.base.pos))
        return [("BAI", u.id, u.pos), ("STRIKE", o.id, o.pos)]

    def flown(self, players: dict[str, str]) -> list[Debrief]:
        """Two sorties of theirs, over and not debriefed yet, as the debriefs see them happen."""
        out = []
        for mission, target, pos in self.targets():
            self.sorties += 1
            fid = f"blue_debrief_test_{self.serial}_{self.sorties}"
            f = Flight(id=fid, package_id=f"pkg_{fid}", squadron_id=self.squadron.id, callsign=f"Tester {self.serial + self.sorties}",
                       mission=mission, aircraft=len(players), loadout=pick_loadout(self.squadron.aircraft_type, mission),
                       waypoints=[Waypoint(pos, START_FT * FT, action="BOMB" if mission == "STRIKE" else "CAS")],
                       takeoff_time=self.st.clock, player_preferred=True)
            f.player_seats = dict(enumerate(players, start=1))
            f.client_group, f.committed = f"{f.callsign} {mission}", True
            self.st.flights[fid] = f
            self.st.packages[f.package_id] = Package(f.package_id, Side.BLUE, target, self.st.clock, [fid])
            for kind in ("birth", "takeoff", "land"):
                for seat, ucid in f.player_seats.items():
                    self.e.debriefs.on_event({"kind": kind, "unit": {"name": seat_name(f, seat), "group": f.client_group,
                                                                     "player": players[ucid]}})
            self.retire(f)
            out.append(next(d for d in self.e.debriefs.all if d.flight_id == fid))
        return out

    @staticmethod
    def retire(f: Flight) -> None:
        f.state, f.spawn = FlightState.LANDED, SpawnState.AGGREGATED
        f.committed, f.slots, f.client_group, f.player_seats = False, {}, None, {}

    # ----- the players -----

    async def seat(self) -> None:
        """Not into jets: into the room, with their debriefs waiting."""
        if self.flight is not None:
            self.retire(self.flight)       # it was only there to get a mission loaded
        await self.run("bt_again")

    async def players(self) -> list[dict[str, Any]]:
        res = await self.call("players", {}, hooks=True)
        return [p for p in as_list(res.get("list", res)) if isinstance(p, dict) and p.get("ucid") and isinstance(p.get("id"), int)]

    async def again(self) -> None:
        room = self.s.room
        if not await self.until(lambda: room.slot is not None, 60):
            return self.say("there's no briefing room in this mission (see the log)", ok=False)
        self.say("pick blue: you go straight to the briefing room")
        for _ in range(200):                # till somebody's on blue
            here = [p for p in await self.players() if p.get("side") == 2]
            if here:
                break
            await asyncio.sleep(3)
        else:
            return self.say("nobody picked blue", ok=False)
        self.opened.clear()
        sorties = self.flown({str(p["ucid"]): str(p.get("name") or "a player") for p in here})
        for p in here:
            if p["id"] not in room.inside:
                await room.enter(p["id"])
        pids = {p["id"] for p in here}
        if not await self.until(lambda: pids <= room.inside, 30):
            return self.say("you didn't get into the briefing room (see the log)", ok=False)
        up = await self.until(lambda: pids <= self.opened, OPEN_S)
        self.say("the debrief window is open in the briefing room: choose an answer and file it" if up else
                 "the debrief window didn't open (client script 56?)", up)
        for n, d in enumerate(sorties):
            if not await self.until(lambda: all(p.filed is not None for p in d.pilots.values()), FILE_S):
                return self.say(f"{d.callsign}'s debrief wasn't filed", ok=False)
            said = ", ".join(str(m.get("state") or "nothing") for p in d.pilots.values() for m in p.marks)
            self.say(f"{d.callsign}'s debrief is filed: {said}." + (" The next one should be up" if n + 1 < len(sorties) else " That's all of them"),
                     ok=True)


def main() -> None:
    serve(__doc__.split("\n\n")[0], SAVE, "build/debrief_test.log", test=DebriefTest)


if __name__ == "__main__":
    main()
