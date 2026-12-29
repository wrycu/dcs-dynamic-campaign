"""Test aid: the ride out's Humvee, driven by itself to a jet and back (campaign/drive.py's way: tarmac and roads only, round everything).

    uv run python -m tools.road_test [--jet A-10C_2|F-16C_50|FA-18C_hornet|F-15ESE]

As tools/damage_test.py: a server on a war of its own (build/saves/road_test.json; your campaign's isn't touched), so stop
the usual one first and have any mission running in DCS as the host. Pick blue once its mission has loaded and stay a
spectator: a Humvee is put down where the ride starts and your view goes into it. Nobody's put in the jet at the end, so it can
be driven again, by typing in the chat (or F10 > Other > Road test):

    -out     the same again
    -back    from the jet's nose back to the start
    -block   out, with a fuel truck left in the middle of the way first: it goes round it

What came of it is said on screen and in the log (build/road_test.log, DAMAGE-TEST lines): whether it got there, and how near
it really came to anything we know of. Each run is kept in build/rides/road_test_<way>.json; to draw it:
uv run python -m tools.ride_check --draw build/rides build/rides/road_test_<way>.json
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from pathlib import Path
from typing import Any

from campaign import ride as plan_ride
from campaign.catalog import COUNTRY_FOR_SIDE
from campaign.drive import NoWay, Space, cell, waypoints
from campaign.model import Pos, Side
from campaign.protocol import as_list
from campaign.ride_home import reversed_leg
from campaign.rides import KMH, VEHICLE, Ride, RideJet, Rider, Route, debug_of
from tools.damage_test import DamageTest, dist, serve

log = logging.getLogger("campaign")

SAVE = Path("build/saves/road_test.json")
OUT = Path("build/rides")
WAYS = {"out": "out to the jet", "back": "back from the jet", "block": "out, with a truck in the way"}
LATER_S = 6 * 3600.0          # the flight's take-off: the test's over long before
SETTLE_S = 10.0               # for the view to get into the seat
TRUCK, TRUCK_TYPE = "Road test truck", "M978 HEMTT Tanker"
HUMVEE_M = 1.1                # half its width: nearer than this, it touched
THERE_M = 12.0                # this near the stop: it's there
NEVER_S, HALT_S = 40.0, 20.0  # never moved for this long; stopped on the way for this long
MOST_S = 480.0
POLL_S = 0.5
SEE_S = 12.0                  # to look round at the end, before the Humvee goes


class RoadTest(DamageTest):
    TITLE, MENU = "Road test", [("rt_out", "Drive out to the jet again"), ("rt_back", "Drive back to the start"),
                                ("rt_block", "Drive out, a truck in the way")]

    def steps(self) -> dict[str, Any]:
        return {f"rt_{way}": lambda way=way: self.drive(way) for way in WAYS}

    def wrap(self) -> None:
        super().wrap()
        server = self.e.settings.server
        server.air_start, server.ride_to_jet = "", True      # its jet on its stand, as for a real ride

        async def not_by_itself(*args: Any) -> None:
            """No ride but the test's."""
        self.s.rides.auto_board = not_by_itself
        on_player = self.s.on_player

        def chat(data: dict[str, Any]) -> None:
            word = str(data.get("text") or "").strip().lower()
            if data.get("kind") == "chat_command" and word in WAYS:
                self.e.background(self.run(f"rt_{word}"))
                return
            on_player(data)
        self.s.on_player = chat

    def start(self) -> tuple[Pos, float, float]:
        """Not used to place the jet (it's on its stand): the base class's waypoint heights only."""
        return self.objs[self.squadron.base_id].pos, 3000.0, 0.0

    def route(self) -> list[Pos]:
        return []

    async def new_flight(self) -> None:
        await super().new_flight()
        if self.flight is not None:
            self.flight.takeoff_time = self.st.clock + LATER_S

    # ----- the drive -----

    async def spectators(self) -> list[dict[str, Any]]:
        res = await self.call("players", {}, hooks=True)
        return [p for p in as_list(res.get("list", res)) if isinstance(p, dict) and p.get("side") == 2 and isinstance(p.get("id"), int)
                and str(p.get("slot") or "") in ("", "0")]

    async def seat(self) -> None:
        """Not into jets: the first drive, once somebody's a blue spectator."""
        self.say("pick blue and stay a spectator: your view goes into the Humvee")
        for _ in range(200):
            if await self.spectators():
                return await self.run("rt_out")
            await asyncio.sleep(3)
        self.say("nobody picked blue", ok=False)

    async def drive(self, way: str) -> None:
        rides, f = self.s.rides, self.flight
        if not await self.until(lambda: f is not None and bool(rides.jets.get(f.id)), 60):
            return self.say("no jet to drive to (see the log)", ok=False)
        jet: RideJet = rides.jets[f.id][0]
        here = await self.spectators()
        if not here:
            return self.say("be a blue spectator first", ok=False)
        base, airbase = await rides.base(f), rides.airbase(f)
        await self.call("despawn_group", {"group": TRUCK})
        try:
            route = await rides.route(airbase, base, [jet])
            if way == "block":
                pts = route.legs[0].points
                mid = plan_ride.cut(pts, route.legs[0].length / 2)[-1]
                await self.e.mission_call("spawn_group", self.vehicle(TRUCK, TRUCK_TYPE, mid, 0.0))
                await asyncio.sleep(1.0)
                clear = await rides.still_clear(base, [jet], route.legs[0], route.space.clear)
                self.say("it sees the truck in its way" if not clear else "it doesn't see the truck in its way", not clear)
                route = await rides.route(airbase, base, [jet], route.start)
        except NoWay as e:
            return self.say(f"no clean way: {e}. The ride would go straight into the jet", ok=False)
        leg = route.legs[0]
        if way == "back":
            leg = reversed_leg(leg)
        speed = float(rides.e.settings.server.ride_kmh) * KMH
        first, stop = leg.points[0], leg.to
        r = Ride(f.id, "Road test Humvee", key="road_test", label="The test's Humvee", boarding=False)
        rides.rides[r.key] = r
        try:
            await self.call("despawn_group", {"group": r.group})
            await self.e.mission_call("spawn_group", self.vehicle(r.group, VEHICLE, first, math.atan2(
                leg.points[1].y - first.y, leg.points[1].x - first.x)))
            await asyncio.sleep(1.0)
            for chair, p in enumerate(here[:3]):
                rider = r.riders[p["id"]] = Rider(p["id"], str(p.get("ucid") or ""), 1, chair)
                await rides.view(r, rider)
            self.say(f"{WAYS[way]}: {leg.length:.0f} m, {jet.unit} and {route.beside or 'the start'}. Off in {SETTLE_S:.0f} s")
            t0 = asyncio.get_running_loop().time()
            while asyncio.get_running_loop().time() - t0 < SETTLE_S:
                await rides.send_pos(r)
                await asyncio.sleep(POLL_S)
            told = waypoints(leg.points, speed)
            await rides.draw_way(r.key, Side.BLUE, [leg])
            log.info("DAMAGE-TEST told: %s", "; ".join(f"x {p['x']:.0f} y {p['y']:.0f}" for p in told))
            await rides.retry("set_route", {"group": r.group, "points": told})
            track, end = await self.watch(r, stop)
            self.keep(way, airbase, base, jet, route, speed, track)
            self.verdict(way, route.space, track, stop, end, leg)
            await asyncio.sleep(SEE_S)
        finally:
            for pid in r.riders:
                await rides.rpc(pid, "campaignRideStop", "the test's over")
            rides.rides.pop(r.key, None)
            await rides.draw_way(r.key, Side.BLUE, [])
            await self.call("despawn_group", {"group": r.group})
        self.say("again? Type -out, -back or -block (a truck in its way)")

    @staticmethod
    def vehicle(group: str, kind: str, p: Pos, heading: float) -> dict[str, Any]:
        return {"category": "ground", "country": COUNTRY_FOR_SIDE[Side.BLUE], "group": {
            "name": group, "task": "Ground Nothing",
            "units": [{"name": f"{group}-1", "type": kind, "x": p.x, "y": p.y, "skill": "Average", "playerCanDrive": False, "heading": heading}],
            "route": {"points": waypoints([p], 5.0)}}}

    async def watch(self, r: Ride, stop: Pos) -> tuple[list[tuple[float, Pos]], str]:
        """Till it's there, or going nowhere: its track (seconds, where), and how it ended."""
        loop = asyncio.get_running_loop()
        t0 = moved = loop.time()
        track: list[tuple[float, Pos]] = []
        while True:
            u = await self.s.rides.send_pos(r)
            now = loop.time()
            if u is None:
                return track, "gone"
            if u:
                p = r.pos
                if not track or dist(p, track[-1][1]) > 1.0:
                    track.append((now - t0, p))
                    moved = now
                if dist(p, stop) <= THERE_M:
                    return track, "there"
            if len(track) < 2 and now - t0 >= NEVER_S:
                return track, "never moved"
            if len(track) >= 2 and now - moved >= HALT_S:
                return track, "stopped"
            if now - t0 >= MOST_S:
                return track, "still driving"
            await asyncio.sleep(POLL_S)

    def verdict(self, way: str, space: Space, track: list[tuple[float, Pos]], stop: Pos, end: str, leg: plan_ride.Leg) -> None:
        pts = [p for _, p in track]
        if not pts:
            return self.say(f"{WAYS[way]}: the Humvee's gone", ok=False)
        text = {"there": "it got there", "never moved": "it never moved", "stopped": "it stopped by itself, short of the end",
                "still driving": "it's still driving about", "gone": "the Humvee's gone"}[end]
        off = max(plan_ride.off_way(p, leg.points) for p in pts)
        near = min(((f.distance(p), f.type) for f in (*space.ground.buildings, *space.placed) for p in pts), default=(math.inf, ""))
        out = sum(not space.ground.surface(cell(p)) for p in pts)
        text = (f"{WAYS[way]}: {text}: {plan_ride.route_length(pts):.0f} m in {track[-1][0]:.0f} s, never more than {off:.1f} m off its line"
                + (f", nearest thing {near[0]:.1f} m from its middle ({near[1] or '?'})" if near[0] < 100 else "")
                + f", {100 * out / len(pts):.0f}% off the tarmac and roads")
        self.say(text, end == "there" and near[0] > HUMVEE_M)

    def keep(self, way: str, airbase: str, base: Any, jet: RideJet, route: Route, speed: float, track: list[tuple[float, Pos]]) -> None:
        """The run, as tools/ride_check.py reads one."""
        data = debug_of(airbase, base, route, [jet], speed)
        data["track"] = [[jet.unit, round(t, 1), round(p.x, 1), round(p.y, 1)] for t, p in track]
        try:
            OUT.mkdir(parents=True, exist_ok=True)
            (OUT / f"road_test_{way}.json").write_text(json.dumps(data))
        except (OSError, TypeError) as e:
            log.warning("DAMAGE-TEST the track isn't kept: %s", e)


def main() -> None:
    serve(__doc__.split("\n\n")[0], SAVE, "build/road_test.log", test=RoadTest)


if __name__ == "__main__":
    main()
