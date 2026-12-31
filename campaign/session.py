"""Players into their jets: the session mission (backlog item 2; decided 2026-11-27).

1. **Join** (in the briefing room): players take seats in a player flight (``Flight.player_seats``).
2. **Commit:** the flight's lead presses it once everyone is in. The server builds the session
   mission: the template (``[server] mission_template``) with a Client group for every committed
   flight still on the ground. Seats with a player are Client slots, the rest AI in the same group
   (the native wingman, Run 25). Each group has the flight's type, loadout, route, callsigns
   (``Uzi 4-1``), parking (checked as for AI ramp starts) and, for a Hornet, each Client seat's
   cartridge, set to load itself, with the SA page's threat rings and front line as the side
   believes them (campaign/sa_page.py). Each flight's kneeboard pages go in too (campaign/kneeboard.py),
   with its taxi page (campaign/taxi_brief.py): the runway in use, and the taxi from its spots.
   The mission's date, time and weather are the campaign's now (its calendar, ``Engine.calendar``,
   and campaign/weather.py; the kneeboard and taxi pages are made with that weather). A mission
   that comes up at another time (the template after a restart) is replaced by one built at the
   campaign's (``catch_up``). The template's own player slots are dropped. For a strike, BAI, SEAD or DEAD flight the darkroom first photographs its target
   (campaign/darkroom.py) for a kneeboard page. The Hooks then load it, so everyone goes back to the
   slot screen. Refused while a player is in a jet or a Humvee: the reload would take it away.
3. **Fly:** from ``FLY_OPEN_S`` before take-off, a seat's Fly button moves its player into their
   slot (``force_player_slot``; they must be blue) and the client script puts them in the
   cockpit. Without the script: take the slot from the slot list. The Hooks keep a held seat for
   its owner and refuse a seat that isn't open yet; a free seat is anyone's, and whoever takes it
   has it. With the client script (version 24 or later) and ``[server] ride_to_jet``, Fly is a
   ride in a Humvee to the flight's jets instead, dropping each player at theirs (campaign/rides.py).
4. **In the jet:** the Client group is the flight once its first unit is born (``AirSpawner.adopt``);
   the war follows it like any flight in DCS.
5. **Deadline:** nobody in the jets ``LATE_S`` after take-off, or the loaded mission doesn't have
   the flight's group: it goes to the AI (its slots close) and flies as any other flight.
"""
from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import json
import logging
import math
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .bridge import BridgeError
from .messages import Message, Precedence, Station
from .catalog import flight_cruise_ms
from . import sa_page
from .dtc import VIPER, DtcWaypoint, MezThreat, hornet_dtc, viper_dtc
from .flight_spawn import Takeoff, build_flight_spawn
from .model import Flight, FlightState, Pos, Side, SpawnState, StartMode
from .protocol import as_list
from . import base_mission, comms, kneeboard, navaids, taxi_brief
from .geography import Geography, load_geography
from .theater import theater_dir
from .base_works import BaseWorks
from .camps import Camps
from .damage import Damage
from .depots import Depots
from .darkroom import HOST_ID, Darkroom
from .arrivals import Arrivals
from .departures import Departures
from .traffic import Traffic
from .ride_home import RidesHome
from .dressing import Dressing
from .picture import Picture
from .wrecks import Wrecks
from .rides import Rides
from .room import BriefingRoom
from .settings import saved_games
from .seats import CAN_GET_IN, FLY_OPEN_S, LATE_S, group_label, leave_seat, seat_name, seat_of, shrink

if TYPE_CHECKING:
    from .server import Engine

log = logging.getLogger("campaign")

RELOAD_DELAY_S = 15       # the countdown before the session mission loads
LOAD_SLACK_S = 60         # it hasn't begun this long after that: DCS isn't going to
SESSION_FILES = ("campaign-session-a.miz", "campaign-session-b.miz")   # alternating (Run 11)
HORNET = "FA-18C_hornet"
HORNET_MAX_WP = 59
# Internal fuel (kg) for types whose size query gives none (DCS's own fuelMassMax normally).
FUEL_KG = {"FA-18C_hornet": 4900.0, "F-16C_50": 3249.0, "A-10C": 5029.0, "A-10C_2": 5029.0, "F-15C": 6103.0,
           "F-15ESE": 10257.0, "AV8BNA": 3519.0, "M-2000C": 3165.0, "F-14B": 7348.0, "JF-17": 2325.0}


def _hhmm(t: float) -> str:
    s = int(t)
    return f"{s // 3600 % 24:02d}:{s // 60 % 60:02d}"


def cartridge_name(f: Flight, seat: int) -> str:
    return seat_name(f, seat).lower().replace(" ", "_").replace("-", "_")


AIR_START_FT = 6000
AIR_START_MS = 150       # about 300 kt
AIR_START_SPACING_M = 400
BACK_MIN_M = 600          # over the ground, at least, for a flight put back in the air after a crash


def parse_air_start(spec: str) -> tuple[str, tuple[float, float] | None, float]:
    """``[server] air_start``: ``WHERE[@FT]``, WHERE an objective's name or ``BRG/NM`` (magnetic,
    from the flight's base). Returns (name, (brg, nm) or None, altitude in metres)."""
    where, _, ft = spec.partition("@")
    alt = float(ft or AIR_START_FT) * 0.3048
    brg, sep, rng = where.partition("/")
    if sep:
        try:
            return where, (float(brg), float(rng)), alt
        except ValueError:
            pass
    return where.strip(), None, alt


def air_start(group: dict[str, Any], pos: Pos, alt_m: float, heading: float, speed_ms: float = AIR_START_MS) -> None:
    """Make a client group start in the air at ``pos`` (test aid: [server] air_start): its first
    point a turning point there, its jets in echelon behind the lead, at speed, on ``heading``
    (radians, true)."""
    first = dict(group["points"][0])
    for k in ("airdromeId", "helipadId", "linkUnit"):
        first.pop(k, None)
    first.update({"x": pos.x, "y": pos.y, "alt": alt_m, "alt_type": "BARO", "type": "Turning Point",
                  "action": "Turning Point", "speed": speed_ms})
    group["points"] = [first] + list(group["points"][1:])
    group["x"], group["y"] = pos.x, pos.y
    back = (-math.cos(heading), -math.sin(heading))
    right = (-math.sin(heading), math.cos(heading))
    for i, u in enumerate(group["units"]):
        d = AIR_START_SPACING_M * i
        u.update({"x": pos.x + d * (back[0] + right[0]), "y": pos.y + d * (back[1] + right[1]),
                  "alt": alt_m, "speed": speed_ms, "heading": heading})
        u.pop("parking", None)


def back_in_the_air(group: dict[str, Any], f: Flight, ground_m: float | None) -> None:
    """A flight DCS stopped under (``Flight.mid_air``) starts where it was: its place, height, heading and speed, but not
    so low or slow that its players come in to a crash."""
    low = (ground_m + BACK_MIN_M) if ground_m is not None else BACK_MIN_M
    air_start(group, f.pos, max(f.alt_m or 0.0, low), math.radians(f.hdg or 0.0), max(f.speed_ms or 0.0, AIR_START_MS))
    if group["units"][0]["skill"] != "Client":   # an AI leads it: on from here, not back to the first steerpoint
        group["points"] = group["points"][:1] + (group["points"][1 + f.next_wp:] or group["points"][-1:])


def client_group(f: Flight, aircraft_type: str, side: Side, takeoff: Takeoff, *, cold: bool = False,
                 fuel_kg: float | None = None, cruise_ms: float | None = None,
                 theatre: str = "Syria", ground_m: dict[tuple[int, int], float] | None = None,
                 tails: list[str] | None = None,
                 sa: tuple[list[MezThreat], list[list[Pos]]] | None = None) -> tuple[dict[str, Any], dict[str, bytes]]:
    """The flight's Client group for the session mission (the patcher's ``client_groups`` entry,
    tools/miz/patch_mission.lua), and the files it needs in the .miz (cartridges). A Hornet
    player's cartridge loads itself in the jet with the flight's waypoints as sequence 1, at their
    planned altitudes and speed; attack steerpoints at ground level (``ground_m``: the terrain's
    elevation there, by kneeboard.ground_key), as the kneeboard gives them. ``tails``: the jets'
    board numbers (the airframes held for the flight). ``sa``: the SA page's threat rings and front
    line for the Hornet's cartridge (``Session.sa_picture``); for a Viper, the same as threat points
    and lines on the HSD, its only cartridge (its steerpoints stay the mission's; untested in DCS)."""
    start = StartMode.RAMP_COLD if cold else StartMode.RAMP_HOT
    spawn = build_flight_spawn(dataclasses.replace(f, start=start, next_wp=0), aircraft_type, side, takeoff=takeoff,
                               number=f.number or None, speed_ms=cruise_ms, tails=tails, players=True)
    g = spawn.data["group"]
    # Each waypoint named as the kneeboard names it (IP, TGT, EGRESS...), in the jet too: the route's
    # points (the take-off point first) for every type, the Hornet's cartridge below.
    names = kneeboard.steerpoint_names(f.waypoints)
    for p, nm in zip(g["route"]["points"][1:], names):
        p["name"] = nm
    fuel = fuel_kg or FUEL_KG.get(aircraft_type)
    files: dict[str, bytes] = {}
    units = []
    for i, u in enumerate(g["units"], 1):
        player = bool(f.player_seats.get(i))
        pl = u["payload"]
        payload: dict[str, Any] = {"pylons": {int(k): v for k, v in pl["pylons"].items()},
                                   "chaff": pl["chaff"], "flare": pl["flare"], "gun": pl["gun"]}
        if fuel:
            payload["fuel"] = round(fuel * float(pl["fuel_fraction"]), 1)
        spec: dict[str, Any] = {"name": seat_name(f, i), "skill": "Client" if player else u["skill"],
                                "type": aircraft_type, "payload": payload, "callsign": u["callsign"],
                                "onboard_num": u["onboard_num"], "x": u["x"], "y": u["y"], "heading": u["heading"]}
        if radios := comms.jet_radios(aircraft_type):
            spec["radios"] = radios
        if "parking" in u:
            spec["parking"] = u["parking"]
        if player and aircraft_type == HORNET:
            name = cartridge_name(f, i)
            kmh = (cruise_ms or 0.0) * 3.6 or None
            pts = []
            for n, wp in enumerate(f.waypoints[:HORNET_MAX_WP], 1):
                ground = (ground_m or {}).get(kneeboard.ground_key(wp.pos)) if wp.action in kneeboard.ATTACKS else None
                pts.append(DtcWaypoint(wp.pos, ground if ground is not None else wp.alt_m, names[n - 1],
                                       alt_m=wp.alt_m, speed_kmh=kmh))
            dtc = hornet_dtc(name, theatre, pts, route=1, threats=sa[0] if sa else None, flot=sa[1] if sa else None)
            files[f"DTC/{name}.dtc"] = json.dumps(dtc, indent=4).encode()
            spec["dtc"] = name
        elif player and aircraft_type == VIPER and sa and (sa[0] or sa[1]):
            name = cartridge_name(f, i)
            dtc = viper_dtc(name, theatre, threats=sa_page.viper(sa[0]), lines=sa[1])
            files[f"DTC/{name}.dtc"] = json.dumps(dtc, indent=4).encode()
            spec["dtc"] = name
        units.append(spec)
    group = {"name": group_label(f), "airdrome_id": takeoff.airdrome_id, "x": takeoff.pos.x, "y": takeoff.pos.y,
             "start": "cold" if cold else "hot", "task": g["task"], "points": g["route"]["points"], "units": units}
    return group, files


def mission_now(info: dict[str, Any], ahead_s: float = 0.0) -> dict[str, Any]:
    """The patcher's ``date`` and ``start_time`` for a mission starting where the loaded one is now
    (its date plus ``timer.getAbsTime()``), plus ``ahead_s``: how far fast time ran the campaign
    ahead of DCS's clock (Engine.ahead_s), so the new mission's sun is the campaign's."""
    d = info["date"]
    when = (dt.datetime(int(d["Year"]), int(d["Month"]), int(d["Day"]))
            + dt.timedelta(seconds=float(info["abs"]) + max(0.0, ahead_s)))
    return {"date": {"Year": when.year, "Month": when.month, "Day": when.day},
            "start_time": when.hour * 3600 + when.minute * 60 + when.second}


class Session:
    """Commit, Fly, the slot rules and the deadline (see the module docstring)."""

    def __init__(self, engine: Engine) -> None:
        self.e = engine
        self.building = False
        self.build_weather: dict[str, Any] | None = None   # the campaign's weather in the mission being built
        self.closed: dict[str, str] = {}     # slot id -> why it's closed (its flight went to the AI)
        self._rules_sent: Any = None
        # The mission file DCS has loaded (the Hooks' mission_load): never built over, or DCS
        # restarting on it reads the new file through the old one's layout and fails (2026-12-14).
        self.loaded_file = ""
        self.loading_until = 0.0     # DCS has been told to load another mission: till it begins, or this (real time)
        self.rides = Rides(engine)
        self.dressing = Dressing(engine, self.rides)   # the squadron parked round the jets (item 49)
        self.arrivals = Arrivals(engine, self.dressing)   # players' jets home again: a stand, the way, their crew (item 70)
        self.dressing.arrivals = self.arrivals
        self.departures = Departures(engine, self.rides, self.arrivals)   # players' jets out to the runway (item 66)
        self.traffic = Traffic(engine, self.departures)   # AI flights on the radio there
        self.works = BaseWorks(engine, self.rides)     # camps, towers, fuel and ammunition at bases near players (item 43)
        self.camps = Camps(engine)                     # each formation's camp near players (item 44)
        self.depots = Depots(engine)                   # each army depot's yard near players (item 44)
        self.damage = Damage(engine)                   # bridges and sites destroyed, put back down near players (item 15)
        self.wrecks = Wrecks(engine)                   # vehicles destroyed, their wrecks in later missions (item 15)
        self.darkroom = Darkroom(engine, self)          # target photos for the kneeboard (item 50)
        self.room = BriefingRoom(engine)                # the 3D briefing room (item 41)
        self.homes = RidesHome(engine, self.rides, self.room)   # from the jet back to it (item 70)
        self.rides.home = self.arrivals.homes = self.room.homes = self.homes

    @property
    def st(self):
        return self.e.state

    def tod(self, t: float) -> str:
        roster = self.e.roster
        return _hhmm(t + (roster.tod_offset if roster is not None else 0.0))

    def pilot(self, ucid: str | None) -> str:
        roster = self.e.roster
        return (roster.pilots.get(ucid) if roster is not None and ucid else None) or "a player"

    def committed(self) -> list[Flight]:
        return [f for f in self.st.flights.values() if f.committed]

    # ----- where the mission is built -----

    def paths(self) -> tuple[Path, Path, str, str]:
        """(template, output folder, file name, the path the Hooks load: relative to Saved Games' Missions)."""
        cfg = self.e.settings.server
        saved = saved_games(cfg)
        theater_map = getattr(getattr(self.e, "scenario", None), "theater_map", "") or "Syria"
        template = Path(cfg.mission_template).expanduser() if cfg.mission_template else base_mission.skeleton_for(theater_map)
        out = Path(cfg.missions_dir).expanduser() if cfg.missions_dir else saved / "Missions" / "campaign-dev"
        name = SESSION_FILES[self.st.session_builds % len(SESSION_FILES)]
        if name.lower() == self.loaded_file.lower():   # DCS is running that one: the other
            name = SESSION_FILES[(self.st.session_builds + 1) % len(SESSION_FILES)]
        try:
            rel = (out / name).resolve().relative_to((saved / "Missions").resolve())
        except ValueError:
            raise ValueError(f"missions_dir {out} isn't under {saved / 'Missions'}, where DCS loads missions from")
        return template, out, name, "\\".join(rel.parts)

    # ----- commit -----

    def commit(self, player_id: int, ucid: str | None, flight_id: str) -> str:
        """The lead commits their flight: checks, then builds and loads the session mission in the
        background. Returns the reply."""
        f = self.st.flights.get(flight_id)
        if f is None or not f.player_preferred:
            return "That flight isn't one players can fly"
        if getattr(self.e, "over", False):
            return "The war is over: no more flights"
        if seat_of(f, ucid) != 1:
            return f"Only {seat_name(f, 1)}, the lead, can commit {f.callsign}"
        if f.committed:
            return f"{f.callsign} is committed already"
        if f.state is not FlightState.PLANNED or f.spawn is SpawnState.SPAWNED:
            return f"{f.callsign} has taken off"
        if self.st.clock > f.takeoff_time + LATE_S:
            return f"Too late: {f.callsign} was due off at {self.tod(f.takeoff_time)}"
        why = self.rebuild_block()
        if why:
            return why if why.startswith("A mission") else f"{why}: commit once they're out of their jets"
        self.building = True
        self.e.background(self._commit(player_id, f))
        return "Building the mission with player flights in it"      # ``_commit`` says when it restarts

    def rebuild_block(self) -> str:
        """Why a new session mission can't be loaded now ("" if it can)."""
        if self.building:
            return "A mission is being built already: try again in a moment"
        if time.monotonic() < self.loading_until:
            return "A mission is about to load: try again once it has"
        flying = [p for p in self.e.players if p.get("player")]
        if flying:
            who = ", ".join(f"{p['player']} ({p.get('name') or p.get('type') or 'a jet'})" for p in flying[:3])
            return f"Can't restart the mission while {who} {'is' if len(flying) == 1 else 'are'} flying"
        riders = [x for r in self.rides.rides.values() for x in self.rides.aboard(r)]
        if riders:
            who = ", ".join(self.pilot(x.ucid) for x in riders[:3])
            return f"Can't restart the mission while {who} {'is' if len(riders) == 1 else 'are'} in a Humvee"
        return ""

    def restarting(self) -> bool:
        """Another mission is on its way: nobody goes into a jet of this one."""
        return self.building or time.monotonic() < self.loading_until

    async def load(self, name: str) -> None:
        await self.e.hooks_call("load_mission", {"file": name, "delay": RELOAD_DELAY_S})
        self.loading_until = time.monotonic() + RELOAD_DELAY_S + LOAD_SLACK_S

    def lost_or_home(self, f: Flight, seat: int) -> str:
        """Why nobody can get into that seat's jet again, "" if they can: it isn't a new one for free."""
        live, name = self.e.air.live.get(f.id), seat_name(f, seat)
        if live is not None and name in live.dead:
            return f"{name} was lost: join another flight"
        if live is not None and name in live.landed:
            return f"{name} has landed: its mission is over"
        return ""

    async def host_draws(self) -> bool:
        """The server's own player is somebody at a screen: a dedicated server's never picks a side, even with the client script
        among its Hooks, and nothing there can take pictures."""
        try:
            res = await self.e.hooks_call("players", {})
        except (BridgeError, asyncio.TimeoutError):
            return True
        host = next((p for p in as_list(res) if isinstance(p, dict) and p.get("id") == HOST_ID), None)
        return host is None or bool(host.get("side"))

    async def catch_up(self, when: dt.datetime) -> bool:
        """Build a session mission at the campaign's time (``when``), with the committed flights'
        jets, and load it. True if it's loading."""
        self.building = True
        try:
            name = await self.build()
            await self.e.messages.send(Message(
                Precedence.FLASH, Station.SERVER, f"The mission restarts in {RELOAD_DELAY_S} s as the campaign's "
                f"(day {int(self.st.clock) // 86400 + 1}" + (f", {when:%H:%M}" if when else "") + "), with its weather",
                duration=RELOAD_DELAY_S + 5))
            await self.load(name)
            log.info("SESSION loading %s in %d s: the campaign's time", name, RELOAD_DELAY_S)
            self.e.save_if_due(force=True)
            return True
        except (Exception, SystemExit) as e:  # noqa: BLE001 - carry on with the mission there is
            log.warning("SESSION catching up to the campaign's time failed: %s", e)
            return False
        finally:
            self.building = False

    async def _commit(self, player_id: int, f: Flight) -> None:
        try:
            f.committed = True
            name = await self.build()
            # Item 50: a strike's target photographed first in the darkroom (a mission of its own on
            # the host's DCS), the page added to the session mission just built. Said before the
            # darkroom loads: it has no mission bridge for DCS's messages (Run 78).
            photo = self.darkroom.plan(f) if await self.host_draws() else None
            restart = (f"The mission restarts into the darkroom to photograph its target, then (about "
                       f"{RELOAD_DELAY_S + 30} s) with its jets." if photo is not None else
                       f"The mission restarts in {RELOAD_DELAY_S} s with its jets.")
            await self.e.messages.send(Message(
                Precedence.FLASH, Station.SERVER, f"{f.callsign} {f.mission} is committed. {restart} Pick blue when "
                f"it's loaded; Fly opens at {self.tod(f.takeoff_time - FLY_OPEN_S)}.", duration=RELOAD_DELAY_S + 5))
            if photo is not None:   # never raises: without the page, the session goes ahead
                await self.darkroom.develop(f, photo, name)
            await self.load(name)
            if photo is None:       # else they're in the darkroom's mission by now
                await self.room.tell_flight(f, f"The mission will restart in {RELOAD_DELAY_S} seconds with player flights in it")
            log.info("SESSION %s committed by player %s; loading %s in %d s", f.id, player_id, name, RELOAD_DELAY_S)
            self.e.save_if_due(force=True)
        except (Exception, SystemExit) as e:  # noqa: BLE001 - tell the lead, put the flight back (build() exits on a bad patch)
            f.committed = False
            log.warning("SESSION commit of %s failed: %s", f.id, e)
            await self._reply(player_id, f"f:{f.id}", f"Commit failed: {e}")
        finally:
            self.building = False

    def base_name(self) -> str:
        """The new campaign's first mission's file: the one to host."""
        return f"campaign-{getattr(self.e.scenario, 'name', 'campaign')}.miz"

    def place_air_start(self, group: dict[str, Any], base: Pos) -> None:
        """Test aid ([server] air_start, --air-start): the group starts in the air where it says."""
        spec = self.e.settings.server.air_start
        where, brg_nm, alt = parse_air_start(spec)
        if brg_nm is not None:
            magvar = float(getattr(getattr(self.e, "scenario", None), "magvar", 0.0) or 0.0)
            t = math.radians(brg_nm[0] + magvar)
            pos = Pos(base.x + brg_nm[1] * 1852 * math.cos(t), base.y + brg_nm[1] * 1852 * math.sin(t))
        else:
            th = getattr(getattr(self.e, "scenario", None), "theater", None)
            o = next((o for o in (th.objectives.values() if th else []) if o.name.lower() == where.lower()), None)
            if o is None:
                log.warning("SESSION air_start %r: no objective of that name; on the ground as usual", spec)
                return
            pos = o.pos
        heading = math.atan2(pos.y - base.y, pos.x - base.x) if (pos.x, pos.y) != (base.x, base.y) else 0.0
        air_start(group, pos, alt, heading)
        log.info("SESSION air_start: %s starts in the air at %s, %.0f ft", group["name"], spec, alt / 0.3048)

    def waiting(self) -> list[Flight]:
        """The committed flights whose jets a new mission needs."""
        return [f for f in self.committed() if f.state is FlightState.PLANNED and f.spawn is not SpawnState.SPAWNED]

    async def build_first(self) -> str:
        """The campaign's own file (base_name), the one to host, as the campaign is now, without DCS:
        so without the committed flights' jets (their stands come from DCS)."""
        self.building = True
        try:
            return await self.build(self.base_name(), jets=False)
        finally:
            self.building = False

    async def build(self, name: str | None = None, jets: bool = True) -> str:
        """Write the session mission for every committed flight still on the ground (``name``: to
        that file instead of the next session file; ``jets``: False for none of them); returns the
        file name the Hooks load."""
        from tools.build_test_missions import build
        template, out, auto, rel = self.paths()
        if name is not None:
            rel = rel[:len(rel) - len(auto)] + name
        name = name or auto
        wx = getattr(self.e, "wx", None)
        cal = getattr(self.e, "calendar", None)
        stamp = cal() if cal is not None else None
        # The loaded mission (its clock, if there's no calendar yet; its map): none before DCS is up.
        info = await self.e.mission_call("query", {"what": "mission"}) if stamp is None or (jets and self.committed()) else {}
        info = info if isinstance(info, dict) else {}
        if stamp is not None:   # the campaign's date and time
            stamp = stamp.replace(microsecond=0)
            when = {"date": {"Year": stamp.year, "Month": stamp.month, "Day": stamp.day},
                    "start_time": stamp.hour * 3600 + stamp.minute * 60 + stamp.second}
        else:                   # no calendar yet: where the loaded mission is now
            when = mission_now(info, float(getattr(self.e, "ahead_s", 0.0)))
            stamp = dt.datetime(when["date"]["Year"], when["date"]["Month"], when["date"]["Day"]) \
                + dt.timedelta(seconds=when["start_time"])
        # The campaign's weather, for the mission and the pages built with it (else the loaded mission's).
        self.build_weather = wx.summary(stamp) if wx is not None else None
        groups, files, used = [], {}, {}
        cold = self.e.settings.server.player_start == "cold"
        for f in sorted(self.waiting() if jets else [], key=lambda f: f.takeoff_time):
            sq = self.st.squadrons[f.squadron_id]
            self.e.prepare_flight(f)
            takeoff = await self.e.takeoff_for(f, skip=used.setdefault(sq.base_id, set()), take_dressing=False,
                                               anywhere=True)   # not the same jets every time
            used[sq.base_id].update(term for term, _ in takeoff.parking or [])
            fuel = None
            try:
                fuel = (await self.e.mission_call("query", {"what": "type_size", "type": sq.aircraft_type})).get("fuel_max")
            except (BridgeError, asyncio.TimeoutError, AttributeError) as e:
                log.warning("SESSION fuel of %s unknown (%s)", sq.aircraft_type, e)
            ground = await self.ground_heights([wp.pos for wp in f.waypoints if wp.action in kneeboard.ATTACKS])
            # Its jets are the squadron's airframes, held for it: their tails on them.
            if not f.mid_air:       # those are with it already
                f.airframes = sq.hold(f.aircraft, self.st.held(sq.id, f.id), f.airframes)
            sa = (await asyncio.to_thread(self.sa_picture, f, takeoff.pos, sq.aircraft_type)
                  if sq.aircraft_type in (HORNET, VIPER) else None)
            group, more = client_group(f, sq.aircraft_type, sq.side, takeoff, cold=cold, fuel_kg=fuel, ground_m=ground,
                                       cruise_ms=flight_cruise_ms(self.st, f), theatre=str(info.get("theatre") or ""),
                                       tails=[sq.tail(n) for n in f.airframes] or None, sa=sa)
            if f.mid_air:
                heights = await self.ground_heights([f.pos])
                back_in_the_air(group, f, next(iter(heights.values()), None))
                log.info("SESSION %s goes back in the air where DCS stopped: %.0f ft", f.callsign, group["units"][0]["alt"] / 0.3048)
            elif getattr(self.e.settings.server, "air_start", ""):   # test aid: start in the air somewhere
                self.place_air_start(group, takeoff.pos)
            pre = await self.radio_presets(f, str(info.get("theatre") or ""))
            if pre:   # the flight's channels in its jets' UHF radios, starting on its own
                uhf, vhf = [p for p in pre if p.radio == 1], [p for p in pre if p.radio == 2]
                group["frequency"] = (uhf or vhf)[0].mhz
                group["presets"] = [{"mhz": p.mhz, "name": p.name} for p in uhf]
                group["presets2"] = [{"mhz": p.mhz, "name": p.name} for p in comms.second_radio(uhf)]
                if vhf:       # the Viper's flight is on its other radio
                    group["presets_vhf"] = [{"mhz": p.mhz, "name": p.name} for p in vhf]
            groups.append(group)
            files.update(more)
            taxi = await self.taxi_plan(f, takeoff, str(info.get("theatre") or "")) if not f.mid_air else None
            files.update(await self.kneeboard_pages(f, sq.aircraft_type, str(info.get("theatre") or ""), taxi))
            f.client_group = group["name"]
        extra = {"client_groups": groups, "drop_players": True, **when}
        scenario = getattr(self.e, "scenario", None)
        if scenario is not None and hasattr(scenario, "base_mission"):   # sides, airbases, briefing, options
            extra.update(scenario.base_mission(self.e))
        if getattr(self.e.settings.server, "see_all", False):   # test aid: the F10 map shows everything
            extra["forced_options"] = {**(extra.get("forced_options") or {}), **base_mission.SEE_ALL_OPTIONS}
            log.info("SESSION see_all: the F10 map shows every unit, labelled")
        room = self.room.for_mission(self.st.theater_map)
        if room is not None:
            extra["room"] = room
        if wx is not None:
            extra["weather"] = wx.patch(stamp)
            log.info("SESSION weather: %s", wx.text(stamp))
        mark = base_mission.marker(self.e.campaign_id) if getattr(self.e, "campaign_id", None) else ""
        try:
            path = await asyncio.to_thread(build, template, out, name, "lua/mission/campaign_bridge.lua", mark,
                                           "Load campaign bridge", None, True, None, extra, files, None, False,
                                           embed=True)
        except FileNotFoundError:
            if template.exists():
                raise
            raise FileNotFoundError(f"no base mission {template}: save one in the Mission Editor (docs/server.md, "
                                    "\"The base mission\")") from None
        self.st.session_mission = rel
        if name == auto:
            self.st.session_builds += 1
        log.info("SESSION built %s: %s", path, ", ".join(g["name"] for g in groups))
        return rel

    def mission_weather(self) -> dict[str, Any] | None:
        """The weather of the session mission being built (the campaign's), else the loaded one's."""
        return self.build_weather or getattr(self.e, "weather", None)

    async def taxi_plan(self, f: Flight, takeoff: Takeoff, theatre: str) -> tuple[Any, taxi_brief.Plan, list[str]] | None:
        """The flight's taxi page's makings (campaign/taxi_brief.py): the airbase's taxiways, the
        plan (its spots, and the taxi to the runway in use), and who's in each seat. None if its
        airbase's taxiways aren't known; never raises."""
        spots = [p for _, p in takeoff.parking or []]
        if not spots:
            return None
        try:
            if theatre and not self.rides.theatre:
                self.rides.theatre = theatre
            base = await self.rides.base(f)
            if base.net is None:
                return None
            magvar = float(getattr(getattr(self.e, "scenario", None), "magvar", 0.0) or 0.0)
            pl = taxi_brief.plan(base.net, self.rides.airbase(f), spots, self.mission_weather(), magvar,
                                 takeoff=self.tod(f.takeoff_time))
            seats = [f"{seat_name(f, i)}" + (" (lead)" if i == 1 else "") +
                     (f", {self.rides.name_of(f.player_seats[i])}" if f.player_seats.get(i) else ", AI")
                     for i in range(1, len(spots) + 1)]
            log.info("SESSION %s: taxi page, runway %s (%s)", f.callsign, pl.runway.name if pl.runway else "?", pl.wind)
            return base.net, pl, seats
        except Exception as e:  # noqa: BLE001 - the page is an extra
            log.warning("SESSION %s's taxi page failed: %s", f.callsign, e)
            return None

    def sa_picture(self, f: Flight, base: Pos | None,
                   aircraft_type: str = HORNET) -> tuple[list[MezThreat], list[list[Pos]]] | None:
        """The SA page's threat rings and front line for the flight's jets (campaign/sa_page.py):
        the enemy's air defence as its side believes it (or the truth, god view), closest to its
        route first; the front cut to what the type's cartridge holds. None if it can't be worked
        out; never raises (the cartridge goes without)."""
        th = getattr(self.e.scenario, "theater", None) if hasattr(self.e, "scenario") else None
        roster = self.e.roster
        if th is None:
            return None
        try:
            side = self.st.squadrons[f.squadron_id].side
            pic = Picture(self.st, th, side, intel=getattr(roster, "intel", None), god_view=self.god_view(f),
                          terrain=roster.terrain() if roster is not None else None)
            pic.build()
            route = ([base] if base is not None else []) + [wp.pos for wp in f.waypoints]
            front = roster.terrain().front if roster is not None else []
            if aircraft_type == VIPER:
                lines = sa_page.flot(front, route, lines=sa_page.VIPER_FRONT_LINES, points=sa_page.VIPER_FRONT_POINTS)
            else:
                lines = sa_page.flot(front, route)
            mez = sa_page.threats(pic.enemy_ad, route)
            log.info("SESSION %s: SA page, %d threat rings, %d front lines", f.callsign, len(mez), len(lines))
            return mez, lines
        except Exception as e:  # noqa: BLE001 - an extra: the cartridge goes without
            log.warning("SESSION %s's SA page failed: %s", f.callsign, e)
            return None

    def god_view(self, f: Flight) -> bool:
        """The flight's kneeboards show the truth (item 28) if any of its players has god view on."""
        roster = self.e.roster
        if roster is None or not hasattr(roster, "god_for_ucid"):
            return False
        seated = [u for u in f.player_seats.values() if u]
        return any(roster.god_for_ucid(u) for u in seated) if seated else roster.god_for_ucid(None)

    def geography(self) -> Geography | None:
        """The map's borders, rivers, lakes and sea, for the kneeboard (loaded once)."""
        if not hasattr(self, "_geography"):
            try:
                self._geography = load_geography(theater_dir(self.st.theater_map)) if self.st.theater_map else None
            except (OSError, ValueError) as e:
                log.warning("SESSION no geography for the kneeboard: %s", e)
                self._geography = None
        return self._geography

    async def ground_heights(self, pts: list[Pos]) -> dict[tuple[int, int], float]:
        """The terrain's elevation at ``pts`` (the bridge's ``heights`` query), by
        kneeboard.ground_key; {} if DCS can't say."""
        if not pts:
            return {}
        try:
            res = await self.e.mission_call("query", {"what": "heights", "points": [{"x": p.x, "y": p.y} for p in pts]})
            return {kneeboard.ground_key(p): float(h) for p, h in zip(pts, res.get("heights") or [])}
        except (BridgeError, asyncio.TimeoutError, AttributeError, TypeError, ValueError) as e:
            log.warning("SESSION ground heights unknown (%s)", e)
            return {}

    async def radio_presets(self, f: Flight, theatre: str) -> list[comms.Preset]:
        """The flight's radio channels (campaign/comms.py), its frequencies given first if they
        aren't yet; none if that fails."""
        try:
            c = getattr(self.e, "comms", None)
            if c is not None:
                c.assign(self.st)
            from tools.extract_theater import DCS_DIR
            fields = await asyncio.to_thread(navaids.load, self.rides.dcs_dir or DCS_DIR, theatre or "Syria")
            return comms.flight_presets(self.st, getattr(self.e.scenario, "theater", None), f, fields,
                                        getattr(self.e, "airbases", {}) or {})
        except Exception as e:  # noqa: BLE001 - the jets keep the template's presets
            log.warning("SESSION %s's radio presets failed: %s", f.callsign, e)
            return []

    async def kneeboard_pages(self, f: Flight, aircraft_type: str, theatre: str,
                              taxi: tuple[Any, taxi_brief.Plan, list[str]] | None = None) -> dict[str, bytes]:
        """The flight's kneeboard pages for the .miz (campaign/kneeboard.py), with the taxi page if
        ``taxi`` (Session.taxi_plan); none if they fail."""
        th = getattr(self.e.scenario, "theater", None) if hasattr(self.e, "scenario") else None
        if th is None:
            return {}
        try:
            from tools.extract_theater import DCS_DIR
            ctx = kneeboard.Context(
                self.st, th, theatre or "Syria", magvar=float(getattr(self.e.scenario, "magvar", 0.0) or 0.0),
                tod_offset=self.e.roster.tod_offset if self.e.roster is not None else 0.0,
                airbases=getattr(self.e, "airbases", {}) or {}, weather=self.mission_weather(), taxi=taxi,
                intel=getattr(self.e.roster, "intel", None), god_view=self.god_view(f),
                navaids=await asyncio.to_thread(navaids.load, self.rides.dcs_dir or DCS_DIR, theatre or "Syria"),
                geography=await asyncio.to_thread(self.geography))
            kb = await asyncio.to_thread(kneeboard.Kneeboard, ctx)
            pts = kb.ground_points(f)
            if pts:   # attack steerpoints are at ground level: the terrain's elevation there
                try:
                    res = await self.e.mission_call("query", {"what": "heights",
                                                              "points": [{"x": p.x, "y": p.y} for p in pts]})
                    for p, h in zip(pts, res.get("heights") or []):
                        ctx.ground_m[kneeboard.ground_key(p)] = float(h)
                except (BridgeError, asyncio.TimeoutError, AttributeError, TypeError, ValueError) as e:
                    log.warning("SESSION %s's target elevations unknown (%s)", f.callsign, e)
            pages = await asyncio.to_thread(kb.pages, f, aircraft_type)
            log.info("SESSION %s: %d kneeboard pages", f.callsign, len(pages))
            return pages
        except Exception as e:  # noqa: BLE001 - the pages are extras: the flight goes ahead without them
            log.warning("SESSION %s's kneeboard failed: %s", f.callsign, e)
            return {}

    # ----- fly -----

    async def fly(self, player_id: int, ucid: str | None, flight_id: str) -> str:
        f = self.st.flights.get(flight_id)
        seat = seat_of(f, ucid) if f else None
        if f is None or seat is None:
            return "You aren't in that flight"
        me = seat_name(f, seat)
        if not f.committed:
            return f"{f.callsign} isn't committed yet: {seat_name(f, 1)} commits once everyone's in"
        slot = f.slots.get(seat)
        if slot is None:
            return f"{me} has no jet in this mission (it's AI, or the mission hasn't loaded yet)"
        if f.state not in CAN_GET_IN:
            return f"{f.callsign} has flown its mission"
        if why := self.lost_or_home(f, seat):
            return why
        if self.restarting():
            return "The mission is about to restart: press Fly once it has"
        if self.st.clock < f.takeoff_time - FLY_OPEN_S:
            return f"Fly opens at {self.tod(f.takeoff_time - FLY_OPEN_S)}, {FLY_OPEN_S // 60} min before take-off"
        if player_id in self.room.inside and self.rides.comes(player_id, f, seat):
            await self.rides.ride_soon(player_id, self.committed())   # or the map opens as they leave the room
            if await self.room.leave(player_id):
                self.rides.slot_of[player_id] = ""
        if self.rides.can_ride(player_id):
            text = self.rides.board(player_id, ucid, f, seat)
            if text is not None:
                self.rides.boarded.add((f.id, ucid or ""))
                log.info("SESSION player %s (%s) rides to %s", player_id, self.pilot(ucid), me)
                return text
        await self.rides.getting_in(f, seat)
        await self.rides.clear_stands(f)
        res = await self.e.hooks_call("force_slot", {"player_id": player_id, "side": 2, "slot": slot})
        if not (isinstance(res, dict) and res.get("ok")):
            return f"DCS didn't move you into {me}: pick blue in the slot list first (spectators are fine), or take {me} there"
        await self.e.hooks_call("client_rpc", {"player_id": player_id, "method": "campaignEnter", "args": []})
        log.info("SESSION player %s (%s) into %s (slot %s)", player_id, self.pilot(ucid), me, slot)
        self.e.background(self.rides.check_spot(f, seat, player_id))
        return f"Into {me}: {f.mission}, " + ("in the air" if f.mid_air else f"take-off {self.tod(f.takeoff_time)}")

    # ----- the mission, slots and events -----

    async def on_mission(self) -> None:
        """Each mission connection: which committed flights have their jets in this mission (the
        mission bridge lists its Client groups). The others go to the AI."""
        self.closed = {}
        self._rules_sent = None
        self.loading_until = 0.0
        await self.wrecks.on_mission()   # first: the spots of those cleared away are free again
        try:
            res = await self.e.mission_call("query", {"what": "client_groups"})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("SESSION can't list the mission's Client groups (%s): committed flights keep waiting", e)
            return
        groups = {g.get("name"): as_list(g.get("units")) for g in as_list((res or {}).get("groups")) if isinstance(g, dict)}
        self.room.on_mission(groups)
        for f in self.committed():
            units = groups.get(f.client_group)
            if f.state is not FlightState.PLANNED:   # flown: done with its jets
                f.committed, f.slots, f.client_group = False, {}, None
                continue
            if units is None:
                self.release(f, "this mission doesn't have its jets")
                continue
            ids = {u.get("name"): str(u.get("id")) for u in units if isinstance(u, dict) and u.get("skill") == "Client"}
            f.slots = {s: ids[seat_name(f, s)] for s in range(1, f.aircraft + 1) if seat_name(f, s) in ids}
            log.info("SESSION %s has its jets: %s", f.callsign,
                     ", ".join(f"{seat_name(f, s)} slot {i}" for s, i in sorted(f.slots.items())) or "no Client seats")
        await self.push_rules()   # now, not after the extras below: they take seconds (Run 79)
        try:
            for pid in list(self.rides.hellos):   # who's here already: their hello came before the mission's jets were known
                await self.tell_back(pid)
            await self.rides.on_mission(groups, [f for f in self.committed() if f.slots and not f.mid_air])
        except Exception as e:  # noqa: BLE001 - stand-ins and rides are extras: Fly still works without them
            log.warning("RIDE setup failed: %s", e)
        self.arrivals.on_mission()
        self.departures.on_mission()
        self.traffic.on_mission()
        self.homes.on_mission()
        try:
            await self.dressing.on_mission()
        except Exception as e:  # noqa: BLE001 - dressing is an extra too
            log.warning("DRESS setup failed: %s", e)
        try:
            await self.works.on_mission()
        except Exception as e:  # noqa: BLE001 - and the works
            log.warning("WORKS setup failed: %s", e)
        try:
            await self.camps.on_mission()
            await self.depots.on_mission()
            await self.damage.on_mission()
        except Exception as e:  # noqa: BLE001 - and the camps and depots
            log.warning("CAMP/DEPOT setup failed: %s", e)
        await self.push_rules()

    async def tell_back(self, pid: int) -> None:
        """A player whose flight DCS stopped under is back: how they get back in."""
        ucid = self.e.roster.ucids.get(pid) if self.e.roster is not None else None
        for f in self.committed():
            seat = seat_of(f, ucid) if ucid else None
            if f.resume is None or f.state is not FlightState.PLANNED or seat not in f.slots:
                continue
            where = "in the air where you were" if f.mid_air else "at its base"
            await self.e.messages.send(Message(
                Precedence.PRIORITY, Station.OPS, f"DCS stopped while you were in {seat_name(f, seat)}. It's waiting {where}: "
                f"press Fly by {self.tod(f.resume.by)}, or the AI takes it.", players=(pid,)))

    def release(self, f: Flight, why: str) -> None:
        """The flight goes to the AI: its slots close, its seats empty."""
        for sid in f.slots.values():
            self.closed[sid] = f"{f.callsign} has gone to the AI"
        self.rides.done_with(f)
        f.committed, f.slots, f.client_group = False, {}, None
        f.player_seats = {}
        if f.mid_air:      # the AI flies on from there, with what it has
            f.state = f.resume.state
        else:
            f.pylons = None
            shrink(f)      # the AI flies it as planned
        f.resume = None
        log.info("SESSION %s goes to the AI: %s", f.id, why)
        self.e.news(f"{f.callsign} {f.mission} goes to the AI: {why}")

    def slot_rules(self) -> dict[str, dict[str, Any]]:
        """Per slot id: {owner, reason} for the Hooks (see commands.slot_rules there)."""
        out: dict[str, dict[str, Any]] = {sid: {"reason": why} for sid, why in self.closed.items()}
        restarting = self.restarting()
        for f in self.committed():
            opens = f.takeoff_time - FLY_OPEN_S
            for seat, sid in f.slots.items():
                owner = f.player_seats.get(seat)
                if restarting:
                    out[sid] = {"reason": "The mission is about to restart"}
                elif why := self.lost_or_home(f, seat):
                    out[sid] = {"reason": why}
                elif self.st.clock < opens:
                    out[sid] = {"reason": f"{seat_name(f, seat)} opens at {self.tod(opens)}, "
                                          f"{FLY_OPEN_S // 60} min before take-off"}
                elif owner:
                    out[sid] = {"owner": owner, "reason": f"{seat_name(f, seat)} is {self.pilot(owner)}'s seat"}
        return out

    async def push_rules(self) -> None:
        rules = self.slot_rules()
        if rules == self._rules_sent:
            return
        try:
            await self.e.hooks_call("slot_rules", {"allowed_sides": self.e.settings.server.slot_sides, "slots": rules})
            self._rules_sent = rules
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("SESSION slot rules failed: %s", e)

    async def seats_changed(self) -> None:
        await self.push_rules()

    def on_event(self, data: dict[str, Any]) -> None:
        """A Client unit of a committed flight is born: the flight is in DCS."""
        self.rides.on_event(data)   # F10 marks mapping where rides start
        self.dressing.on_event(data)   # a parked aircraft destroyed
        self.arrivals.on_event(data)   # a players' jet landed, shut down
        self.departures.on_event(data)   # one asks GROUND, takes off
        self.homes.on_event(data)      # its player asks for the ride back
        self.works.on_event(data)      # a base's works hit: its stores
        self.camps.on_event(data)      # a formation's camp hit: its supply
        self.depots.on_event(data)     # a depot's yard hit: its stock
        self.damage.on_event(data)     # a bridge or a site's building destroyed: lasting (item 15)
        self.wrecks.on_event(data)     # a vehicle destroyed: its wreck stays
        if data.get("kind") != "birth":
            return
        unit = data.get("unit") or {}
        group = unit.get("group")
        f = next((f for f in self.committed() if f.client_group and f.client_group == group), None)
        if f is None or f.spawn is SpawnState.SPAWNED:
            return
        names = [seat_name(f, s) for s in range(1, f.aircraft + 1)]
        self.e.air.adopt(f, group, names)
        log.info("SESSION %s is in DCS (%s in %s)", f.callsign, unit.get("player") or "AI", unit.get("name"))

    def on_player(self, data: dict[str, Any]) -> None:
        """A player took a campaign slot from the slot list: a free seat is theirs now. Also the
        Hooks' mission_load: the file DCS has loaded."""
        self.room.on_player(data)
        self.darkroom.on_player(data)   # the darkroom loaded, the host's photos
        if data.get("kind") == "mission_load" and data.get("file") and data.get("stage") in ("begin", "end", "start"):
            self.loaded_file = str(data["file"]).replace("/", "\\").rsplit("\\", 1)[-1]
            self.loading_until = 0.0
            return
        if data.get("kind") == "mission_load" and data.get("ok") is False:   # DCS wouldn't
            self.loading_until = 0.0
        self.rides.on_player(data, self.committed())
        self.homes.on_player(data)
        if data.get("kind") == "client_hello" and isinstance(data.get("player_id"), int):
            self.e.background(self.tell_back(data["player_id"]))
        if data.get("kind") != "player_slot" or not data.get("ucid") or not data.get("slot"):
            return
        ucid, slot = str(data["ucid"]), str(data["slot"])
        for f in self.committed():
            seat = next((s for s, sid in f.slots.items() if sid == slot), None)
            if seat is None or f.player_seats.get(seat) == ucid:
                continue
            if f.player_seats.get(seat):
                return   # held for someone else: the Hooks should have refused it
            for other in self.st.flights.values():   # one flight at a time
                s_ = seat_of(other, ucid)
                if s_ is not None:
                    leave_seat(other, s_)
            f.player_seats[seat] = ucid
            if self.e.roster is not None and data.get("name"):
                self.e.roster.pilots[ucid] = str(data["name"])
            log.info("SESSION %s took %s from the slot list", data.get("name") or ucid, seat_name(f, seat))
            self.e.background(self.push_rules())
            return

    async def tick(self) -> None:
        """The deadline, and the slot rules as seats open."""
        for f in self.committed():
            if (f.state is FlightState.PLANNED and f.spawn is SpawnState.AGGREGATED
                    and self.st.clock > (by := f.resume.by if f.resume is not None else f.takeoff_time + LATE_S)):
                self.release(f, f"nobody got in by {self.tod(by)}")
            elif f.state in (FlightState.LANDED, FlightState.LOST) and f.spawn is SpawnState.AGGREGATED:
                for sid in f.slots.values():   # flown: its jets aren't campaign flights any more
                    self.closed[sid] = f"{f.callsign} has flown its mission"
                self.rides.done_with(f)
                f.committed, f.slots, f.client_group = False, {}, None
        self.rides.tick()
        # Before the extras: they can take long, and it's waited for (2026-12-29: a minute with nothing said).
        if not self.restarting():       # nobody sets off for jets that are about to go
            await self.rides.auto_board(self.committed(), lambda f: f.takeoff_time - FLY_OPEN_S, self.tod)
        await self.room.tick()
        await self.arrivals.tick()     # before the dressing, which takes over the crew that waited
        await self.departures.tick()
        await self.traffic.tick()
        await self.homes.tick()
        await self.dressing.tick()
        await self.works.tick()
        await self.camps.tick()
        await self.depots.tick()
        await self.damage.tick()
        await self.wrecks.tick()
        await self.push_rules()

    async def _reply(self, player_id: int, key: str, text: str) -> None:
        """A failure after the click: on the whiteboard, or a notice."""
        try:
            await self.e.roster.result(player_id, text, ok=False)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("SESSION reply failed: %s", e)
