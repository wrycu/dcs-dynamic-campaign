"""Test aid: how do AI SEAD and DEAD flights attack a SAM site best (backlog items 15 and 51)? Every theory at once.

    python3 -m tools.sam_test [--jet A-10C_2|F-16C_50|FA-18C_hornet|F-15ESE]

As tools/damage_test.py: a server on a war of its own (build/saves/sam_test.json), so stop the usual one
first and have any mission running in DCS as the host. Pick blue: you're put in a jet in the air over the
desert east of H4, invisible to the SAMs, and it all starts by itself. Each of ``CASES`` has a lane of its
own, with a SAM site (SA-6s for blue's flights, Hawks for red's) and a pair sent at it; some have a SEAD
pair 2 minutes ahead. A SAM only fires at the other side, so red's lanes lie between blue's; a side's own are
further apart than its SAMs reach. One row of lanes is flown north, another, beyond it, south.

The SAMs shoot back, but can't shoot anyone down. Each lane's result is said as it ends, and all of them at the
end; the log (build/sam_test.log, SAM-TEST) has every shot, what was only dumped to get away from a
SAM, where it landed, and the sites' radars on and off. F10 > Other > SAM test runs them all again.
"""
from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from campaign.flight_spawn import ai_loadout, build_flight_spawn
from campaign.ground_spawn import build_ground_spawn
from campaign.model import Flight, GroundOrder, GroundRole, GroundUnit, Pos, Side, Waypoint
from campaign.planner import ALT_M, EGRESS_M, IP_M, pick_loadout
from campaign.protocol import as_list
from campaign.spawner import SITE_CLEAR_M, SITE_SEARCH_M, SITE_SPACING_M
from tools.damage_test import FT, NM, DamageTest, dist, immortal, off, serve

log = logging.getLogger("campaign.sam_test")
SAVE = Path("build/saves/sam_test.json")
# The lanes, in nm from King Abdullah II: (north, east, the way they're flown). Empty desert.
ROWS = ((25.0, 0.0), (60.0, math.pi))
BLUE_E, RED_E = (90.0, 114.0, 138.0, 162.0), (102.0, 126.0, 150.0)
PLAYER_N, PLAYER_E, PLAYER_FT = 42.0, 126.0, 12_000     # between the rows
RUN_IN_NM, FAR_NM, SEAD_AHEAD_NM = 44.0, 40.0, 16.0
QUIET_NM = 24.0     # where they start against a site that holds fire
WAIT_S, STEP_S, FALLING_S = 840, 5, 150   # a JSOW glides over 2 minutes
SILENT_S = 60     # a site with its radars off this long after a SEAD flight's first shot is suppressed
SUMMARY_S = 90    # the results stay on screen
OPT_REACTION, PASSIVE_DEFENCE = 1, 1      # DCS's AI.Option.Air ids
RADIUS_M = {"SEAD": 15_000, "DEAD": 3_000}     # as the planner's
SITES = {Side.RED: {"Kub 2P25 ln": 4, "Kub 1S91 str": 1},
         Side.BLUE: {"Hawk ln": 3, "Hawk sr": 1, "Hawk tr": 1, "Hawk pcp": 1}}
# Where the task starts, and which: the campaign's own (flight_spawn: SEAD from 40 nm, DEAD from 16), or another to try.
CAMPAIGN, FAR, GROUP = "as the campaign", "task from 40 nm", "attack the group"


@dataclass
class Case:
    side: Side
    type: str
    mission: str
    task: str
    loadout: str = ""   # another than the campaign's
    sead: bool = False  # a SEAD pair ahead of it
    quiet: bool = False     # the site holds fire: only the weapons are tested (and it starts nearer)
    steady: bool = False    # it jams and drops chaff, but doesn't turn away from a missile (passive defence)

    @property
    def load(self) -> str:
        return self.loadout or ai_loadout(self.type, self.mission, pick_loadout(self.type, self.mission))

    @property
    def label(self) -> str:
        return f"{self.type} {self.mission}, {self.task}" + (f" ({self.loadout})" if self.loadout else "") \
            + (", behind SEAD" if self.sead else "") + (", site holding fire" if self.quiet else "") \
            + (", not evading" if self.steady else "")


B, R = Side.BLUE, Side.RED
# Settled by the first runs (docs/testing-in-dcs.md) and in the campaign: SEAD from 40 nm, no dumping, DEAD at the site by
# name, GBUs for AI Vipers and Hornets, Kh-29Ts for red. Now each type that flies DEAD, as the campaign sends it.
CASES = [
    Case(B, "F-16C_50", "DEAD", CAMPAIGN, sead=True),
    Case(B, "FA-18C_hornet", "DEAD", CAMPAIGN, sead=True),
    Case(B, "F-15ESE", "DEAD", CAMPAIGN, sead=True),
    Case(B, "A-10C_2", "DEAD", CAMPAIGN, sead=True),
    Case(R, "Su-24M", "DEAD", CAMPAIGN, sead=True),
    Case(R, "Su-17M4", "DEAD", CAMPAIGN, sead=True),
]
SEAD_TYPE = {B: "F-16C_50", R: "Su-17M4"}     # who goes ahead


@dataclass
class Run:
    """One flight and its site."""
    case: Case
    at: Pos
    heading: float          # the way it's flown (radians)
    group: str
    site: str
    ahead: str = ""         # its SEAD pair's group
    kills: list[str] = field(default_factory=list)          # its own, not its SEAD's
    released: dict[str, int] = field(default_factory=dict)  # weapons fired at something, by type
    vehicles: list[str] = field(default_factory=list)       # the site's, by type
    left: list[str] = field(default_factory=list)
    had: dict[str, int] = field(default_factory=dict)       # weapons, by type
    has: dict[str, int] = field(default_factory=dict)
    radar: bool | None = None       # any of the site's on
    seen_on: bool = False
    silent: int = 0         # seconds with none on, after the flight's first shot
    first: str = ""         # its first shot: from where, and when
    nearest: float = math.inf
    away: float = math.inf  # from the site now
    gone: bool = False

    @property
    def dumped(self) -> dict[str, int]:
        """Gone without being fired at anything."""
        return {w: k for w, n in self.fired.items() if (k := n - self.released.get(w, 0)) > 0}

    @property
    def fired(self) -> dict[str, int]:
        return {w: n - self.has.get(w, 0) for w, n in self.had.items() if n > self.has.get(w, 0)}

    @property
    def done(self) -> bool:
        return (self.gone or not self.left or bool(self.had) and not any(self.has.values())
                or self.away > self.nearest + 15 * NM)      # going home


def arms_of(units: list[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for u in units:
        arms = u.get("arms")
        for w, n in (arms.items() if isinstance(arms, dict) else ()):   # an empty one comes as a list
            w = str(w).rsplit(".", 1)[-1]
            out[w] = out.get(w, 0) + int(n)
    return out


def retask(points: list[dict[str, Any]], task: str, group_id: int | None) -> None:
    """The campaign's attack task (on the point it put in before the site) made AttackGroup, or that point moved out."""
    p = next(p for p in points if any(t["id"] == "EngageTargetsInZone" for t in
                                      (p.get("task") or {}).get("params", {}).get("tasks", [])))
    if task == GROUP:
        p["task"]["params"]["tasks"] = [{"number": 1, "auto": False, "enabled": True, "id": "AttackGroup", "params": {
            "groupId": group_id, "weaponType": 1073741822, "expend": "Auto", "attackQtyLimit": False,
            "directionEnabled": False, "altitudeEnabled": False}}]
    elif task == FAR:
        a, site = points[0], next(t["params"] for t in p["task"]["params"]["tasks"] if t["id"] == "EngageTargetsInZone")
        k = 1 - FAR_NM * NM / math.hypot(site["x"] - a["x"], site["y"] - a["y"])
        p.update(x=a["x"] + k * (site["x"] - a["x"]), y=a["y"] + k * (site["y"] - a["y"]))


def options(spawn: dict[str, Any], case: Case) -> None:
    tasks = spawn["group"]["route"]["points"][0]["task"]["params"]["tasks"]
    for on, name, value in ((case.steady, OPT_REACTION, PASSIVE_DEFENCE),):
        if on:
            tasks.append({"number": len(tasks) + 1, "auto": False, "enabled": True, "id": "WrappedAction",
                          "params": {"action": {"id": "Option", "params": {"name": name, "value": value}}}})


class SamTest(DamageTest):
    TITLE = "SAM test"
    MENU = [("st_all", "Run them all again")]

    def __init__(self, engine: Any, jet: str) -> None:
        self.count, self.runs = 0, []
        super().__init__(engine, jet)
        on_event = engine.on_event

        def event(data: dict[str, Any]) -> None:
            on_event(data)
            if data.get("kind") == "release":
                self.release(data)
            if data.get("kind") == "kill":
                who = str((data.get("killer") or {}).get("name") or "").rsplit("-", 1)[0]
                victim = data.get("victim") or {}
                for r in self.runs:
                    if r.group == who and str(victim.get("name")).startswith(r.site + "-"):
                        r.kills.append(str(victim.get("type")))
                        log.info("SAM-TEST %s: killed %s with %s", r.case.label, victim.get("type"), data.get("weapon"))
        engine.on_event = event
        self.lanes = self.place()

    def at(self, north: float, east: float) -> Pos:
        return Pos(self.base.pos.x + north * NM, self.base.pos.y + east * NM)

    def place(self) -> list[tuple[Case, Pos, float]]:
        """Each case, its site and the way it's flown."""
        free = {side: [(self.at(n, e), h) for n, h in ROWS for e in east] for side, east in ((B, BLUE_E), (R, RED_E))}
        return [(c, *free[c.side].pop(0)) for c in CASES]

    def start(self) -> tuple[Pos, float, float]:
        return self.at(PLAYER_N, PLAYER_E), PLAYER_FT * FT, 0.0

    def route(self) -> list[Pos]:
        return [self.at(ROWS[1][0], PLAYER_E)]

    def steps(self) -> dict[str, Any]:
        return {"st_all": self.every}

    async def run(self, key: str) -> None:
        if self.busy:
            return self.say("still flying: wait for the results")
        await super().run(key)

    async def seat(self) -> None:
        await super().seat()
        f = self.flight
        for _ in range(30):   # seated, but the jet takes a moment to be there
            if f is None or not f.client_group \
                    or as_list((await self.call("query", {"what": "group", "group": f.client_group})).get("units")):
                break
            await asyncio.sleep(2)
        if f is not None and f.client_group:
            for command in ("SetInvisible", "SetImmortal"):
                await self.call("set_command", {"group": f.client_group,
                                                "command": {"id": command, "params": {"value": True}}})
        if self.up and self.flight is f:
            await self.run("st_all")

    def release(self, data: dict[str, Any]) -> None:
        who, target = str((data.get("shooter") or {}).get("name") or ""), data.get("target")
        weapon = str(data.get("weapon")).rsplit(".", 1)[-1]
        r = next((r for r in self.runs if who.rsplit("-", 1)[0] in (r.group, r.ahead)), None)
        if r is None:
            return
        ahead = who.rsplit("-", 1)[0] == r.ahead
        log.info("SAM-TEST %s: %s%s %s%s", r.case.label, "its SEAD " if ahead else "", who[-1],
                 f"fired {weapon} at {target.get('type')}" if target else f"let go of {weapon} without a target",
                 "" if ahead else f", {r.away / NM:.1f} nm from the site")
        if target and not ahead:
            r.released[weapon] = r.released.get(weapon, 0) + 1
            r.first = r.first or f"{r.away / NM:.1f} nm from the site"

    async def spawn_site(self, case: Case, at: Pos, name: str) -> tuple[int | None, list[str]]:
        """A site as the campaign's spawner lays it out, but no formation of the campaign's."""
        side = Side.BLUE if case.side is Side.RED else Side.RED
        u = GroundUnit(name, side, name, GroundRole.SAM, dict(SITES[side]), at, None, GroundOrder.HOLD)
        want = build_ground_spawn(u).data["group"]["units"]
        res = await self.call("query", {"what": "clear_spots", "points": [{"x": v["x"], "y": v["y"]} for v in want],
                                        "radius": SITE_CLEAR_M, "spacing": SITE_SPACING_M, "max": SITE_SEARCH_M})
        got = as_list(res.get("spots"))
        spots = [got[i] if i < len(got) and isinstance(got[i], dict) and "x" in got[i] else v for i, v in enumerate(want)]
        u.spots, u.sited = [Pos(float(q["x"]), float(q["y"])) for q in spots], True
        spawn = build_ground_spawn(u).data
        spawn["group"]["name"] = name
        if case.quiet:
            spawn["group"]["route"] = {"points": [{
                "x": at.x, "y": at.y, "type": "Turning Point", "action": "Off Road", "speed": 0,
                "task": {"id": "ComboTask", "params": {"tasks": [
                    {"number": 1, "auto": False, "enabled": True, "id": "WrappedAction", "params": {"action": {
                        "id": "Option", "params": {"name": 0, "value": 4}}}}]}}}]}   # ROE: weapon hold
        for i, v in enumerate(spawn["group"]["units"], start=1):
            v["name"] = f"{name}-{i}"
        await self.call("spawn_group", spawn)
        res = await self.call("query", {"what": "group", "group": name})
        gid = res.get("id")
        return (int(gid) if gid is not None else None), [str(v.get("type")) for v in as_list(res.get("units"))]

    def flight_spawn(self, case: Case, at: Pos, heading: float, name: str, group_id: int | None, site: str,
                     behind_nm: float = 0.0) -> dict[str, Any]:
        """A pair running in on ``heading``, on the last of a planned route: IP, target, egress."""
        alt = ALT_M[case.mission]
        back = heading + math.pi
        ip = off(at, back, IP_M)
        f = Flight(id=name, package_id="", squadron_id="", callsign="Tester", mission=case.mission, aircraft=2,
                   loadout=case.load, waypoints=[
                       Waypoint(ip, alt),
                       Waypoint(at, alt, action=case.mission, params={"radius_m": RADIUS_M[case.mission],
                                                                             **({"site": site} if case.mission == "DEAD" else {})}),
                       Waypoint(off(ip, back - math.pi / 2, EGRESS_M), alt), Waypoint(off(ip, back, 60 * NM), alt)],
                   takeoff_time=0.0, pos=off(at, back, (RUN_IN_NM + behind_nm) * NM), alt_m=alt, hdg=math.degrees(heading))
        spawn = build_flight_spawn(f, case.type, case.side, number=80 + self.count % 9).data
        for p in spawn["group"]["route"]["points"]:     # the names here, for the campaign's
            for t in (p.get("task") or {}).get("params", {}).get("tasks", []):
                action = t["params"].get("action", {})
                if action.get("id") == "Script":
                    action["params"]["command"] = f'CampaignBridge.attack_group("{name}", "{site}")'
        retask(spawn["group"]["route"]["points"], case.task, group_id)
        options(spawn, case)
        immortal(spawn, invisible=False)   # the site fights as it would
        spawn["group"]["name"] = name      # not a campaign flight's
        for i, u in enumerate(spawn["group"]["units"], start=1):
            u["name"] = f"{name}-{i}"
        return spawn

    async def clear(self) -> None:
        for r in self.runs:
            for name in filter(None, (r.group, r.ahead, r.site)):
                await self.call("despawn_group", {"group": name})
        self.runs = []

    async def every(self) -> None:
        await self.clear()   # the last time's
        self.impacts.clear()
        await self.call("watch_impacts", {"points": [{"x": p.x, "y": p.y} for _, p, _ in self.lanes]})
        flying = [r for case, at, heading in self.lanes if (r := await self.launch(case, at, heading)) is not None]
        if not flying:
            return self.say("nothing spawned (see the log)", ok=False)
        self.say(f"{len(flying)} pairs are on their way to {len(flying)} SAM sites round you. Nothing to do: results come in "
                 f"from about 5 minutes on, all of them within {(WAIT_S + FALLING_S) // 60 + 1}")
        results = await asyncio.gather(*(self.follow(r) for r in flying))
        for line in results:
            log.info("SAM-TEST summary: %s", line)
        self.e.say("SAM TEST  all done\n" + "\n".join(results), duration=SUMMARY_S, log_it=False)

    async def launch(self, case: Case, at: Pos, heading: float) -> Run | None:
        """The case's site, its flight and that one's SEAD."""
        self.count += 1
        r = Run(case, at, heading, f"SAM test flight {self.count}", f"SAM test site {self.count}")
        self.runs.append(r)
        gid, r.vehicles = await self.spawn_site(case, at, r.site)
        r.left = list(r.vehicles)
        if case.sead:
            r.ahead = f"SAM test SEAD {self.count}"
            lead = Case(case.side, SEAD_TYPE[case.side], "SEAD", CAMPAIGN)
            if not await self.call("spawn_group", self.flight_spawn(lead, at, heading, r.ahead, gid, r.site)):
                self.say(f"{case.label}: its SEAD didn't spawn (see the log)", ok=False)
        behind = SEAD_AHEAD_NM if case.sead else QUIET_NM - RUN_IN_NM if case.quiet else 0.0
        if not r.vehicles or not await self.call("spawn_group", self.flight_spawn(case, at, heading, r.group, gid, r.site, behind)):
            self.say(f"{case.label}: didn't spawn (see the log)", ok=False)
            return None
        return r

    async def follow(self, r: Run) -> str:
        """The flight and its site until it's done and its weapons are down: the result."""
        t = 0
        while t < WAIT_S and not r.done:
            await self.look(r, t)
            await asyncio.sleep(STEP_S)
            t += STEP_S
        for t in range(t, t + FALLING_S, STEP_S):
            await self.look(r, t)
            await asyncio.sleep(STEP_S)
        await self.look(r, None)
        return self.result(r)

    async def look(self, r: Run, t: int | None) -> None:
        """How the flight and its site are now (``t``: seconds into the wave; None: only the site)."""
        res = await self.call("query", {"what": "group", "group": r.site})
        if res:   # not a failed query
            site = as_list(res.get("units"))
            left = [str(v.get("type")) for v in site]
            on = any(v.get("radar") is True for v in site)
            if t is not None and on is not r.radar:
                log.info("SAM-TEST %s: the site's radars are %s after %d s", r.case.label, "on" if on else "off", t)
            r.radar, r.seen_on = on, r.seen_on or on
            if t is not None and r.first and not on:
                r.silent += STEP_S
            if t is not None and len(left) < len(r.left):
                log.info("SAM-TEST %s: %d of %d vehicles left after %d s", r.case.label, len(left), len(r.vehicles), t)
            r.left = left
        if t is None:
            return
        res = await self.call("query", {"what": "group", "group": r.group})
        if not res:
            return
        units = [u for u in as_list(res.get("units")) if isinstance(u.get("pos"), dict)]
        if not units:
            r.gone = True
            return
        lead = units[0]
        r.away = min(dist(Pos(u["pos"]["x"], u["pos"]["y"]), r.at) for u in units)
        r.nearest = min(r.nearest, r.away)
        had_fired = r.fired
        if len(units) == 2:   # one lost took its weapons with it
            r.has = arms_of(units)
        r.had = r.had or dict(r.has)
        where = f"{r.away / NM:.1f} nm from the site, {float(lead.get('alt') or 0) / FT:.0f} ft"
        if r.fired != had_fired:
            log.info("SAM-TEST %s: gone so far %s; %s, after %d s", r.case.label, r.fired, where, t)
        elif t % 30 == 0:
            log.info("SAM-TEST %s: %s, heading %s, carrying %s", r.case.label, where, lead.get("hdg"), r.has)

    def result(self, r: Run) -> str:
        hits = [(w, min(dist(at, r.at), 99_999)) for i in (1, 2) for w, at in self.impacts.get(f"{r.group}-{i}", [])]
        lost = list(r.vehicles)
        for t in r.left:
            if t in lost:
                lost.remove(t)
        fired = ", ".join(f"{n} of {r.had[w]} {w}" for w, n in r.released.items() if w in r.had) or "nothing"
        dumped = ", ".join(f"{n} {w}" for w, n in r.dumped.items())
        fired += f" (and dumped {dumped})" if dumped else ""
        log.info("SAM-TEST result: %s, load %s: fired %s; first %s; nearest it came %.1f nm; destroyed %s%s", r.case.label,
                 r.case.load, fired, r.first or "never", r.nearest / NM, ", ".join(lost) or "nothing",
                 "".join(f"; {w} landed {d:.0f} m from the site's middle" for w, d in hits))
        radars = (f"; radars off for {r.silent} s after its first shot" if r.seen_on else "; its radars were never seen on")
        log.info("SAM-TEST result: %s%s", r.case.label, radars)
        # SEAD is to keep the site quiet while the others pass: a kill is a bonus.
        quiet = r.case.mission == "SEAD" and r.seen_on and r.silent >= SILENT_S
        ok = bool(r.kills) or quiet
        self.say(f"{r.case.label}: fired {fired}" + (f", first at {r.first}" if r.first else "")
                 + f". {len(lost)} of the site's {len(r.vehicles)} vehicles destroyed" + (f" ({', '.join(lost)})" if lost else "")
                 + (radars if r.case.mission == "SEAD" else ""), ok)
        return (f"{'OK' if ok else 'FAILED'}  {r.case.label}: fired {sum(r.released.values())} of {sum(r.had.values())}, "
                f"dumped {sum(r.dumped.values())}, {len(r.kills)} killed itself, {len(lost)} of {len(r.vehicles)} gone"
                + (f", radars off {r.silent} s" if r.case.mission == "SEAD" else ""))


def main() -> None:
    serve(__doc__.split("\n\n")[0], SAVE, "build/sam_test.log", test=SamTest, ghosts=())


if __name__ == "__main__":
    main()
