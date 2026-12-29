"""Build the DCS group table for a campaign ``Flight`` (a ``spawn_group`` command with category airplane).

Names: group ``fl:<flight id>``, units ``fl:<flight id>#<n>``.

Route: an optional start point (takeoff from an airbase, or the airborne spawn position), then the
flight's waypoints from ``next_wp`` on. Waypoint actions:

- ``None``    fly through
- ``ORBIT``   circle the point for ``params.duration_s`` (default 1200) at the waypoint's altitude;
              with ``params.race_to`` ({x, y}), a racetrack from the point to that one; with
              ``params.escort_of`` (an AWACS's flight id, campaign/support.py), escort that AWACS
              for the duration instead (DCS's Escort task; the orbit if the AWACS isn't in DCS)
- ``None`` with ``params.push`` (campaign/push.py): circle the point until the campaign sends it on at that time
- ``CAS``     engage ground units within ``params.radius_m`` (default 9 km) of the point
- ``SEAD``    engage air defences within ``params.radius_m`` (default 30 km) of the point, from 40 nm out
- ``DEAD``    attack the air defence site at the point: its units within ``params.radius_m``
              (default 3 km), with the flight's bombs and missiles, from 16 nm out (40 with JSOWs):
              ``params.site``'s group itself, if it's in DCS by then
- ``BOMB``    bomb the point
- ``EXIT``    fly there; the air spawner despawns the flight on arrival (leaving the map)
- ``LAND``    land at ``params.airdrome_id``; must be last

Every flight also gets, at its first point: ROE (fighters weapons free, ferries weapons hold, others
open fire: only what their tasks name), RTB on bingo fuel, and an en-route
"engage air targets within ``AIR_ENGAGE_M``" for fighter missions (CAP, SWEEP, ESCORT, INTERCEPT).

Support flights (campaign/support.py; their station is the ORBIT with ``params.support``): the
AWACS task (with datalink: EPLRS on) or the Tanker task, weapons hold, their track's radio
(``params.freq_mhz``, catalog.SUPPORT_COMMS) and, on blue, their callsign (Overlord, Texaco, ...).
A tanker's TACAN (``params.tacan``) needs its lead's DCS unit id, so it's a ``set_command`` sent
after the spawn (``FlightSpawn.after``).
"""
from __future__ import annotations

import dataclasses
import math
import random
import zlib
from dataclasses import dataclass, field

from .catalog import COUNTRY_FOR_SIDE, DEFAULT_CRUISE_KT, KT, ORBIT_KT, cruise_ms, support_comms, tacan_hz
from .model import Flight, FlightState, Pos, Side, StartMode, Waypoint
from .payloads import dcs_payload
from .protocol import PREFIX_FLIGHT, PREFIX_GROUND, group_name, unit_name

AIR_ENGAGE_M = 60_000      # fighters engage air targets this far from their route
CRUISE_MS = DEFAULT_CRUISE_KT * KT   # route speed for types without one in catalog.CRUISE_KT
ORBIT_SPEED = 0.8          # orbits are flown at this fraction of the cruise speed
ORBIT_DEFAULT_S = 1200
HOLD_MAX_S = 1500          # a hold at the rendezvous ends by itself after this long, if the campaign never sends it on
ESCORT_POS = {"x": -1500, "y": -600, "z": 1500}   # an AWACS's escort: behind, below and to the right of it
ESCORT_ENGAGE_M = 55_000   # ...going for enemy aircraft this close to it (30 nm)
# Waypoint actions that attack the ground, and their default zone radius in metres (BOMB: the point).
ATTACK_RADIUS_M = {"CAS": 9_000, "SEAD": 30_000, "DEAD": 3_000, "BOMB": 2_000}
FORMATION_M = 150          # spacing between aircraft at an air start

# Flight.mission -> DCS group task (determines which tasks and options DCS allows the group)
GROUP_TASK = {
    "BARCAP": "CAP", "CAP": "CAP", "TARCAP": "CAP", "SWEEP": "Fighter Sweep", "ESCORT": "Escort",
    "INTERCEPT": "Intercept", "SEAD": "SEAD", "DEAD": "Ground Attack", "CAS": "CAS", "BAI": "CAS",
    "STRIKE": "Ground Attack", "AWACS": "AWACS", "TANKER": "Refueling",
    "RECON": "Reconnaissance",
}
FIGHTER_MISSIONS = {"BARCAP", "CAP", "TARCAP", "SWEEP", "ESCORT", "INTERCEPT"}
NON_COMBAT_MISSIONS = {"FERRY", "TRANSPORT", "AWACS", "TANKER", "RECON"}   # weapons hold
# DCS's callsign names for AWACS and tankers (index = DCS callsign number), as support.CALLSIGNS.
SUPPORT_CALLSIGNS = {"AWACS": ("Overlord", "Magic", "Wizard", "Focus", "Darkstar"), "TANKER": ("Texaco", "Arco", "Shell")}
SKILL = {Side.BLUE: "High", Side.RED: "Good"}
# Western callsign names every NATO-side type has (index = DCS callsign number).
CALLSIGN_NAMES = ("Enfield", "Springfield", "Uzi", "Colt", "Dodge", "Ford", "Chevy", "Pontiac")
BOMB_FROM_M = 5_500.0      # a bomber's task starts at least this far on from its first point, in the air
WEAPON_AUTO = 1073741822   # "any suitable weapon" flag the Mission Editor writes for bombing tasks

# DCS AI option ids/values (AI.Option.Air)
OPT_ROE, ROE_WEAPON_FREE, ROE_OPEN_FIRE, ROE_WEAPON_HOLD = 0, 0, 2, 4
OPT_RTB_ON_BINGO = 6
OPT_NO_JETTISON = 15       # "Restrict Jettison": AI jets dumped their whole load when a SAM fired at them

# Where SEAD and DEAD flights get their task, before the target (tools/sam_test.py, 2026-12-23). At the target, or for SEAD
# even at the IP, the site fired first and they fired nothing; from 40 nm, HARMs and Kh-58s destroyed its radars.
SEAD_FROM_M = 74_080.0     # 40 nm: also DEAD with glide weapons
DEAD_FROM_M = 30_000.0     # the rest: bombs and short missiles, behind their SEAD (the planner's IP)
STANDOFF_WEAPONS = ("AGM-154",)
# What AI flights carry instead of the planner's load, which players keep: AI jets' JSOWs destroyed nothing (0 of 8).
AI_LOADOUT = {("F-16C_50", "DEAD"): "AIM-120C*2, AIM-9X*2, GBU-12*4, FUEL*2, ECM, TGP",
              ("FA-18C_hornet", "DEAD"): "AIM-9X*2, AIM-120C-5*1, GBU-38*4, GBU-12*4, ATFLIR, FUEL"}


@dataclass
class Takeoff:
    """Where a ramp/runway start happens."""
    airdrome_id: int        # Airbase:getID()
    pos: Pos                # airbase reference point
    elev_m: float
    parking: list[tuple[int, Pos]] | None = None  # (Term_Index, position) per aircraft; ramp starts only


@dataclass
class FlightSpawn:
    data: dict              # the spawn_group command payload
    unit_names: list[str]
    after: list[dict] = field(default_factory=list)   # set_command payloads to send once it's spawned


def flight_number_hint(flight_id: str) -> int:
    """Stable 1-89 starting guess for a flight's number (see ``unit_identity``)."""
    return zlib.crc32(flight_id.encode()) % 89 + 1


BLUE_NUMBERS = 9 * len(CALLSIGN_NAMES)   # flight numbers with a callsign of their own (Enfield 1 .. Pontiac 9)


def callsign_of(side: Side, number: int) -> str:
    """The flight's callsign, as its units have it (``unit_identity``): "Uzi 4" (blue), "23" (red)."""
    if side is Side.RED:
        return str(number + 10)
    name_ix, flight_no = divmod(number - 1, 9)
    return f"{CALLSIGN_NAMES[name_ix % len(CALLSIGN_NAMES)]} {flight_no + 1}"


def assign_number(state, side: Side, flight_id: str) -> int:
    """A flight number for a new flight: one no other flight of the side still flying or planned has
    (on blue, each with a callsign of its own: name and digit), picked at random among those."""
    used = {f.number for f in state.flights.values() if f.number and f.id != flight_id
            and f.state not in (FlightState.LANDED, FlightState.LOST)
            and f.squadron_id in state.squadrons and state.squadrons[f.squadron_id].side is side}
    top = BLUE_NUMBERS if side is Side.BLUE else 89
    free = [n for n in range(1, top + 1) if n not in used]
    if free:   # at random, so callsigns differ from run to run (the user, after Run 58)
        return random.choice(free)
    return (flight_number_hint(flight_id) - 1) % top + 1


def unit_identity(side: Side, number: int, i: int) -> dict:
    """DCS ``callsign`` and ``onboard_num`` for aircraft ``i`` (1-based) of flight ``number`` (1-89).

    Blue: "<name><flight><i>", name and flight digit both from ``number``, e.g. 13 -> Uzi 4-1, 4-2.
    Red: numeric callsigns <number><i> (101, 102, ...), as Russian-side units use.
    Board numbers are <number><i> for both, so they are unique while flight numbers are.
    """
    if not 1 <= number <= 89:
        raise ValueError(f"flight number {number} out of range 1-89")
    board = f"{number:02d}{i}"
    if side is Side.RED:
        return {"callsign": int(f"{number + 10}{i}"), "onboard_num": board}
    name_ix, flight_no = divmod(number - 1, 9)
    name_ix %= len(CALLSIGN_NAMES)
    name = CALLSIGN_NAMES[name_ix]
    return {"callsign": {1: name_ix + 1, 2: flight_no + 1, 3: i, "name": f"{name}{flight_no + 1}{i}"},
            "onboard_num": board}


def _heading(a: Pos, b: Pos) -> float:
    """Radians clockwise from north (x north, y east)."""
    return math.atan2(b.y - a.y, b.x - a.x) % (2 * math.pi)


def _task(n: int, task_id: str, params: dict) -> dict:
    return {"number": n, "auto": False, "enabled": True, "id": task_id, "params": params}


def _option(n: int, name: int, value) -> dict:
    return _task(n, "WrappedAction", {"action": {"id": "Option", "params": {"name": name, "value": value}}})


# The height unguided bombers run in at. A Su-17 goes in low, this far above the ground from the point before the target (Run 84, over a field at
# 2,200 ft: a Su-17's six BetAB-500s fell 20-113 m from the target from 7,000 ft, 125-196 m from 11,000 ft, 380-428 m
# from 15,000 ft; at 21,000 ft none was dropped).
# A Su-24 dropped nothing at 13,000 ft or lower, and always at 15,000 ft. Aircraft type -> (metres, DCS's altitude type).
BOMB_ALT = {"Su-17M4": (1_450.0, "RADIO"), "Su-24M": (4_572.0, "BARO")}
# How many bombs a pass: all of them, unless given here. A Su-24's FAB-500s from 15,000 ft: two fell 54 and 80 m off,
# all four 172-192 m.
EXPEND = {"Su-24M": "Two"}


def _wp_tasks(wp: Waypoint, cruise: float, orbit_s: float | None = None) -> list[dict]:
    p = wp.params
    pt = {"x": wp.pos.x, "y": wp.pos.y}
    # Attack tasks give their target as x and y, as every mission file does. ``point`` is the scripting
    # documentation's: with it alone, bombers flew over their target without dropping (Run 84).
    at = {"point": pt, **pt}
    if wp.action == "ORBIT":
        orbit = {"id": "Orbit", "params": {"pattern": "Circle", "point": pt, "altitude": wp.alt_m,
                                           "speed": p.get("speed_ms", cruise * ORBIT_SPEED)}}
        if p.get("race_to"):
            orbit["params"].update(pattern="Race-Track", point2={"x": p["race_to"]["x"], "y": p["race_to"]["y"]})
        stop = {"duration": round(orbit_s if orbit_s is not None else p.get("duration_s", ORBIT_DEFAULT_S))}
        if p.get("escort_of"):
            # An AWACS's escort: DCS's Escort task on the AWACS's group, whose id the bridge fills in at
            # the spawn from ``groupName``; the orbit on its track if the AWACS isn't in DCS.
            escort = {"id": "Escort", "params": {
                "groupName": group_name(PREFIX_FLIGHT, p["escort_of"]), "pos": dict(ESCORT_POS),
                "lastWptIndexFlag": False, "engagementDistMax": ESCORT_ENGAGE_M, "targetTypes": ["Planes"]}}
            return [_task(1, "ControlledTask", {"task": escort, "fallback": orbit, "stopCondition": stop})]
        return [_task(1, "ControlledTask", {"task": orbit, "stopCondition": stop})]
    if wp.action == "CAS":
        return [_task(1, "EngageTargetsInZone", {
            **at, "zoneRadius": p.get("radius_m", ATTACK_RADIUS_M["CAS"]), "priority": 0,
            "targetTypes": ["Ground Units", "Helicopters", "Light armed ships"]})]
    if wp.action in ("SEAD", "DEAD"):
        return [_task(1, "EngageTargetsInZone", {
            **at, "zoneRadius": p.get("radius_m", ATTACK_RADIUS_M[wp.action]), "priority": 0,
            "targetTypes": ["Air Defence"]})]
    if wp.action == "BOMB":
        return [_task(1, "Bombing", {
            **at, "weaponType": WEAPON_AUTO, "expend": "All", "attackQtyLimit": False, "attackQty": 1,
            "groupAttack": True, "altitudeEnabled": False, "directionEnabled": False})]
    return []


def _point(wp: Waypoint, cruise: float, orbit_s: float | None = None) -> dict:
    pt = {"x": wp.pos.x, "y": wp.pos.y, "alt": wp.alt_m, "alt_type": "BARO", "speed": wp.speed_ms or cruise,
          "speed_locked": True, "type": "Turning Point", "action": "Turning Point"}
    if wp.action == "LAND":
        pt.update(type="Land", action="Landing", airdromeId=wp.params["airdrome_id"], alt_type="RADIO")
    tasks = _wp_tasks(wp, cruise, orbit_s)
    if tasks:
        pt["task"] = {"id": "ComboTask", "params": {"tasks": tasks}}
    return pt


def _bomb_on_the_way_in(points: list[dict], aircraft_type: str = "") -> None:
    """Each bombing task moved from the point over its target to the one before (a strike's IP). DCS starts a
    point's tasks once it's reached: over the target is too late, and the bombers flew on without dropping (Run
    84). Nor does it work on the first point: one is put in ``BOMB_FROM_M`` ahead (or halfway, if that's nearer)."""
    i = 1
    while i < len(points):
        tasks = (points[i].get("task") or {}).get("params", {}).get("tasks", [])
        if any(t["id"] == "Bombing" for t in tasks):
            if i == 1:
                a, b = points[0], points[1]
                d = math.hypot(b["x"] - a["x"], b["y"] - a["y"])
                k = min(0.5, BOMB_FROM_M / d) if d else 0.5
                points.insert(1, {**{key: v for key, v in b.items() if key != "task"},
                                  "x": a["x"] + k * (b["x"] - a["x"]), "y": a["y"] + k * (b["y"] - a["y"])})
                i = 2
            for t in tasks:
                if t["id"] == "Bombing":
                    t["params"]["expend"] = EXPEND.get(aircraft_type, "All")
            if aircraft_type in BOMB_ALT:
                alt, alt_type = BOMB_ALT[aircraft_type]
                for p in points[i - 1:i + 1]:
                    p.update(alt=alt, alt_type=alt_type)
            before = points[i - 1].setdefault("task", {"id": "ComboTask", "params": {"tasks": []}})["params"]["tasks"]
            before += [dict(t, number=len(before) + n) for n, t in enumerate(tasks, start=1)]
            del points[i]["task"]
        i += 1


def _engage_on_the_way_in(points: list[dict], loadout: str, attack: tuple[str, str] | None = None, after: int = 0) -> None:
    """A SEAD or DEAD task (on the point over the site) moved to one put in where the route last comes within
    ``SEAD_FROM_M`` or ``DEAD_FROM_M`` of it; if the flight starts nearer, a little after its first point, as for bombs.
    ``attack`` (its group and its site's): there the mission bridge makes the site itself its target.
    ``after``: the point it holds at, which it doesn't attack from."""
    i = next((i for i, p in enumerate(points) if i and any(
        t["id"] == "EngageTargetsInZone" for t in (p.get("task") or {}).get("params", {}).get("tasks", []))), None)
    if i is None:
        return
    site = points[i]
    zone = next(t for t in site["task"]["params"]["tasks"] if t["id"] == "EngageTargetsInZone")["params"]
    if zone["targetTypes"] != ["Air Defence"]:
        return   # CAS
    far = zone["zoneRadius"] > ATTACK_RADIUS_M["DEAD"] or any(w in loadout for w in STANDOFF_WEAPONS)
    r = SEAD_FROM_M if far else DEAD_FROM_M

    def away(p: dict) -> float:
        return math.hypot(p["x"] - site["x"], p["y"] - site["y"])
    j = next((j for j in range(i - 1, -1, -1) if away(points[j]) > r), None)   # the leg that comes within it
    held = 0 < after < i and (j is None or j < after)   # within reach at the hold already: once it has left it
    if held:
        j = after
    a, b = points[j if j is not None else 0], points[j + 1 if j is not None else 1]
    d = math.hypot(b["x"] - a["x"], b["y"] - a["y"])
    if j is None or held:
        k = min(0.5, BOMB_FROM_M / d) if d else 0.5
    else:
        lo, hi = 0.0, 1.0   # a is outside, b inside (or on) it
        for _ in range(30):
            k = (lo + hi) / 2
            out = math.hypot(a["x"] + k * (b["x"] - a["x"]) - site["x"], a["y"] + k * (b["y"] - a["y"]) - site["y"]) > r
            lo, hi = (k, hi) if out else (lo, k)
        if j == 0:
            k = max(k, min(0.5, BOMB_FROM_M / d) if d else 0.5)   # not on the first point: DCS ignores it there
    if attack is not None:
        tasks = site["task"]["params"]["tasks"]
        tasks.insert(0, _task(1, "WrappedAction", {"action": {"id": "Script", "params": {
            "command": f'CampaignBridge.attack_group("{attack[0]}", "{attack[1]}")'}}}))
        for n, t in enumerate(tasks, start=1):
            t["number"] = n
    points.insert((j or 0) + 1, {**{key: v for key, v in b.items() if key not in ("task", "airdromeId")},
                                 "type": "Turning Point", "action": "Turning Point", "task": site.pop("task"),
                                 "x": a["x"] + k * (b["x"] - a["x"]), "y": a["y"] + k * (b["y"] - a["y"])})


def ai_loadout(aircraft_type: str, mission: str, loadout: str) -> str:
    return AI_LOADOUT.get((aircraft_type, mission.upper()), loadout)


def _first_tasks(flight: Flight, side: Side | None = None, radio_mhz: float | None = None) -> list[dict]:
    # Fighters are weapons free. Everything else fires only at what its tasks name (open fire):
    # weapons free, Run 15's CAS lead left its attack to go after an SA-6 32 nm off its route.
    mission = flight.mission.upper()
    escorting = escort_orbit(flight) is not None
    # An AWACS's escort fights only for the AWACS (its Escort task's engagement range): weapons free,
    # Run 70's left Overlord to go 60 nm after red's A-50, which Overlord's datalink showed it.
    roe = (ROE_WEAPON_HOLD if mission in NON_COMBAT_MISSIONS else ROE_OPEN_FIRE if escorting else
           ROE_WEAPON_FREE if mission in FIGHTER_MISSIONS else ROE_OPEN_FIRE)
    tasks = [_option(1, OPT_ROE, roe), _option(2, OPT_RTB_ON_BINGO, True)]
    if flight.mission.upper() in FIGHTER_MISSIONS and not escorting:
        tasks.append(_task(3, "EngageTargets", {"targetTypes": ["Air"], "priority": 0,
                                                "maxDistEnabled": True, "maxDist": AIR_ENGAGE_M}))
    if mission == "AWACS":
        tasks += [_task(3, "AWACS", {}),
                  _task(4, "WrappedAction", {"action": {"id": "EPLRS", "params": {"value": True}}})]
    elif mission == "TANKER":
        tasks.append(_task(3, "Tanker", {}))
    if mission in ("SEAD", "DEAD"):
        tasks.append(_option(len(tasks) + 1, OPT_NO_JETTISON, True))
    freq = comms_of(flight, side).get("freq_mhz") or radio_mhz
    if freq:
        tasks.append(_task(len(tasks) + 1, "WrappedAction", {"action": {"id": "SetFrequency", "params": {
            "frequency": round(freq * 1_000_000), "modulation": 0, "power": 10}}}))
    return tasks


def escort_orbit(flight: Flight) -> Waypoint | None:
    """An AWACS's escort's station (its ORBIT with ``escort_of``, campaign/support.py), still to come."""
    return next((w for w in flight.waypoints[flight.next_wp:] if w.action == "ORBIT" and w.params.get("escort_of")),
                None)


def comms_of(flight: Flight, side: Side | None = None) -> dict:
    """A support flight's radio and TACAN, from its station (or its track's, catalog.SUPPORT_COMMS)."""
    w = next((w for w in flight.waypoints if w.action == "ORBIT" and "support" in w.params), None)
    if w is None:
        return {}
    out = support_comms(side, w.params["support"]) if side is not None else {}
    out.update({k: w.params[k] for k in ("freq_mhz", "tacan") if k in w.params})
    return out


def support_identity(flight: Flight, i: int) -> dict | None:
    """Blue AWACS and tankers: DCS's own callsigns, from the flight's ("Texaco 2" -> Texaco 2-1, 2-2)."""
    names = SUPPORT_CALLSIGNS.get(flight.mission.upper())
    parts = flight.callsign.split()
    if not names or len(parts) != 2 or parts[0] not in names or not parts[1].isdigit():
        return None
    ix, n = names.index(parts[0]) + 1, int(parts[1])
    return {1: ix, 2: n, 3: i, "name": f"{parts[0]}{n}{i}"}


def beacon_commands(flight: Flight, side: Side, group: str, lead: str) -> list[dict]:
    """A tanker's air-to-air TACAN on its lead: ``set_command`` payloads (the bridge fills in the unit id)."""
    tacan = comms_of(flight, side).get("tacan")
    if flight.mission.upper() != "TANKER" or not tacan:
        return []
    channel, mode = int(tacan[0]), str(tacan[1])
    code = (flight.callsign.split()[0][:3] if flight.callsign else "TKR").upper()
    return [{"group": group, "unit": lead, "command": {"id": "ActivateBeacon", "params": {
        "type": 4, "system": 5 if mode == "Y" else 4, "channel": channel, "modeChannel": mode,
        "frequency": tacan_hz(channel, mode), "callsign": code, "AA": False, "bearing": True}}}]


def build_flight_spawn(flight: Flight, aircraft_type: str, side: Side, *,
                       takeoff: Takeoff | None = None, uncontrolled: bool = False,
                       speed_ms: float | None = None, number: int | None = None,
                       orbit_left_s: float | None = None, tails: list[str] | None = None,
                       radio_mhz: float | None = None, players: bool = False,
                       now: float | None = None) -> FlightSpawn:
    """DCS spawn for ``flight``.

    AIR starts begin at the flight's last known position (``pos``/``alt_m``/``hdg``/``speed_ms``,
    set when it was aggregated) or, if it has none, at its next waypoint. Other starts need
    ``takeoff``; RAMP_* starts also need one parking spot per aircraft. ``uncontrolled`` parks a
    RAMP_COLD flight until a ``Start`` command. ``number`` (1-89) sets callsigns and board numbers;
    by default it comes from the flight id. ``orbit_left_s`` shortens an ORBIT the flight is
    already in (its next waypoint) to what's left of it. ``tails``, one per aircraft in order, are
    their board numbers instead (the airframes' tails, campaign/model.py ``Squadron.tail``).
    ``players``: a players' group, whose steerpoints are the flight's waypoints and no others.
    ``now``: the campaign clock, for a hold at the rendezvous still to come; without it there's none.
    """
    speed_ms = speed_ms or cruise_ms(aircraft_type)
    if flight.aircraft < 1:
        raise ValueError(f"flight {flight.id} has no aircraft")
    route = flight.waypoints[flight.next_wp:]
    if not route:
        raise ValueError(f"flight {flight.id} has no waypoints left")
    if any(wp.action == "LAND" for wp in route[:-1]):
        raise ValueError("LAND must be the last waypoint")
    if aircraft_type in ORBIT_KT:   # AWACS and tankers: their own speed on station (catalog.ORBIT_KT)
        route = [dataclasses.replace(w, params={"speed_ms": ORBIT_KT[aircraft_type] * KT, **w.params})
                 if w.action == "ORBIT" else w for w in route]
    gname = group_name(PREFIX_FLIGHT, flight.id)
    names = [unit_name(PREFIX_FLIGHT, flight.id, i) for i in range(1, flight.aircraft + 1)]
    payload = dcs_payload(aircraft_type, flight.loadout, flight.fuel, flight.pylons)

    points: list[dict] = []
    units: list[dict] = []
    if flight.start is StartMode.AIR:
        start = flight.pos or route[0].pos
        alt = flight.alt_m if flight.alt_m is not None else route[0].alt_m
        hdg = math.radians(flight.hdg) if flight.hdg is not None else _heading(start, route[0].pos)
        spd = flight.speed_ms or speed_ms
        if flight.hold_until is not None and route[0].action == "ORBIT":
            # Already on its orbit (Run 65: an E-3 respawned there at its transit speed, 177 KIAS):
            # its orbit speed, as the orbit task will fly it.
            spd = route[0].params.get("speed_ms") or speed_ms * ORBIT_SPEED
        if flight.pos is not None:  # resuming: a start point where it is, then the rest of the route
            points.append({"x": start.x, "y": start.y, "alt": alt, "alt_type": "BARO", "speed": spd,
                           "speed_locked": True, "type": "Turning Point", "action": "Turning Point"})
        # Echelon right, behind the leader, along the heading.
        fwd = (math.cos(hdg), math.sin(hdg))
        right = (-fwd[1], fwd[0])
        for i, name in enumerate(names):
            back, side_off = -FORMATION_M * i, FORMATION_M * i
            units.append({"name": name, "type": aircraft_type, "skill": SKILL[side],
                          "x": start.x + fwd[0] * back + right[0] * side_off,
                          "y": start.y + fwd[1] * back + right[1] * side_off,
                          "alt": alt, "alt_type": "BARO", "speed": spd, "heading": hdg, "payload": payload})
    else:
        if takeoff is None:
            raise ValueError(f"{flight.start.name} start needs a takeoff airbase")
        kind = {StartMode.RUNWAY: ("TakeOff", "From Runway"),
                StartMode.RAMP_HOT: ("TakeOffParkingHot", "From Parking Area Hot"),
                StartMode.RAMP_COLD: ("TakeOffParking", "From Parking Area")}[flight.start]
        points.append({"x": takeoff.pos.x, "y": takeoff.pos.y, "alt": takeoff.elev_m, "alt_type": "BARO",
                       "speed": 0, "type": kind[0], "action": kind[1], "airdromeId": takeoff.airdrome_id})
        if flight.start is not StartMode.RUNWAY:
            if not takeoff.parking or len(takeoff.parking) < len(names):
                raise ValueError(f"need {len(names)} parking spots, got {len(takeoff.parking or [])}")
        for i, name in enumerate(names):
            u = {"name": name, "type": aircraft_type, "skill": SKILL[side], "x": takeoff.pos.x,
                 "y": takeoff.pos.y, "alt": takeoff.elev_m, "alt_type": "BARO", "speed": 0,
                 "heading": _heading(takeoff.pos, route[0].pos), "payload": payload}
            if flight.start is not StartMode.RUNWAY:
                term, spot = takeoff.parking[i]
                u.update(x=spot.x, y=spot.y, parking=term)
            units.append(u)

    escort = escort_orbit(flight)
    if escort is not None:
        # Escorting from the first point, not from the station (Run 71: flying to the track first,
        # the escort found the AWACS gone 12 nm on); the station leaves the route, so the escort
        # goes home when its time's up. Its time: what's left on station, plus the way there.
        on_now = route[0] is escort
        left = (orbit_left_s if on_now and orbit_left_s is not None
                else float(escort.params.get("duration_s", ORBIT_DEFAULT_S)))
        if not on_now:
            frm = flight.pos if flight.start is StartMode.AIR and flight.pos else (takeoff.pos if takeoff else route[0].pos)
            left += math.hypot(escort.pos.x - frm.x, escort.pos.y - frm.y) / speed_ms
        route = [w for w in route if w is not escort]
        if flight.start is StartMode.AIR and not points:   # it was to start at the station: start there
            points.append({"x": start.x, "y": start.y, "alt": alt, "alt_type": "BARO", "speed": spd,
                           "speed_locked": True, "type": "Turning Point", "action": "Turning Point"})
    hold = next((w for w in route if now is not None and not players and float(w.params.get("push", 0.0)) > now), None)
    hold_at = 0
    if hold is not None:
        hold_at = len(points) + next(i for i, w in enumerate(route) if w is hold)
        route = [dataclasses.replace(w, action="ORBIT", params={"duration_s": HOLD_MAX_S}) if w is hold else w for w in route]
    points += [_point(wp, speed_ms, orbit_left_s if i == 0 and hold is None else None) for i, wp in enumerate(route)]
    _bomb_on_the_way_in(points, aircraft_type)
    if flight.mission.upper() in ("SEAD", "DEAD") and not players:
        at = next((w.params.get("site") for w in route if w.action == "DEAD"), None)
        _engage_on_the_way_in(points, flight.loadout, (gname, group_name(PREFIX_GROUND, str(at))) if at else None,
                              hold_at)
    first = points[0]
    if escort is not None:
        first.setdefault("task", {"id": "ComboTask", "params": {"tasks": []}})["params"]["tasks"].insert(
            0, _wp_tasks(escort, speed_ms, left)[0])
    first["task"] = {"id": "ComboTask", "params": {"tasks": _first_tasks(flight, side, radio_mhz) + [
        dict(t, number=t["number"] + 3) for t in (first.get("task") or {}).get("params", {}).get("tasks", [])]}}

    group = {"name": gname, "task": GROUP_TASK.get(flight.mission.upper(), "Nothing"),
             "route": {"points": points}, "units": units, "communication": True, "start_time": 0}
    freq = comms_of(flight, side).get("freq_mhz") or radio_mhz   # support: its track's; else as given
    if freq:
        group.update(frequency=freq, modulation=0)
    if uncontrolled:
        if flight.start is not StartMode.RAMP_COLD:
            raise ValueError("only RAMP_COLD flights can be held uncontrolled")
        group["uncontrolled"] = True
    number = number if number is not None else flight_number_hint(flight.id)
    for i, u in enumerate(units, 1):
        u.update(unit_identity(side, number, i))
        cs = support_identity(flight, i) if side is Side.BLUE else None
        if cs:
            u["callsign"] = cs
        if tails and i <= len(tails):
            u["onboard_num"] = tails[i - 1]
    return FlightSpawn({"category": "airplane", "country": COUNTRY_FOR_SIDE[side], "group": group}, names,
                       beacon_commands(flight, side, gname, names[0]))
