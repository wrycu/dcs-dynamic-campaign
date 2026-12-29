"""Riding to the jets: Fly as a ride in a Humvee (backlog item 2; proof P22, Runs 29 and 30).

With the client script (version RIDE_VERSION or later) and ``[server] ride_to_jet`` on, Fly doesn't
put the player straight into the cockpit:

1. **Stand-ins.** When the session mission loads, a jet of the flight's type stands on each of
   its spots: with ``[server] armed_stand_ins``, an uncontrolled AI jet (engines off) with the
   flight's loadout on, so the players see the weapons they'll find (a static shows none: Run 50),
   else, or if DCS won't make it, a static (a Client jet isn't in the world until its player takes the slot, and the AI seats
   only come with the first player). A seat's stand-in goes just before its player is put in;
   the AI seats' go as the first player of the flight gets in (they spawn with them). All go when
   the flight takes off or goes to the AI.
2. **Boarding.** The players don't have to do anything: once the session mission is loaded,
   each committed player who is a blue spectator is boarded by themselves when Fly opens (the
   "briefing room": until then they're told when). Fly does the same by hand. The first of a
   flight starts its ride: a Humvee beside the base's tower (or
   the building nearest the jets), and the player's view in its passenger seat (the client
   script's ``campaignRide``: DCS's own camera on the vehicle, F7 and F4 pressed for them). It
   waits GATHER_S for the rest of the flight: each Fly in that time boards too (front seat, then
   the back seats). A Fly after it has left goes straight into the jet, as without the ride.
3. **The ride** (campaign/ride.py plans it, campaign/taxinet.py gives the taxiways): along the
   taxiways to the row of jets, beside each nose in turn, nearest first, dropping each rider at
   their own jet (into it, as Fly does) and stopping a moment at the others (the AI pilots); then
   straight on and away, and removed out of sight.

Without the client script, or with an older one, Fly works as before.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from . import ride as plan_ride
from . import model_boxes, roadnet, taxinet
from .bridge import BridgeError
from .catalog import COUNTRY_FOR_SIDE
from .messages import STRIP, Message, Precedence, Station
from .model import Flight, FlightState, Pos, Side, SpawnState
from .payloads import UnknownPayload, dcs_payload
from .protocol import as_list
from .roads import simplify
from .ride_starts import BASE_M, DELETE_M, PATH as STARTS_PATH, RideStarts, mark_intent, nearest_airbase
from .seats import FLY_OPEN_S, seat_name

if TYPE_CHECKING:
    from .server import Engine

log = logging.getLogger("campaign")

RIDE_VERSION = 24          # the client script's first version with the ride's camera
SOON_VERSION = 25          # and with campaignRideSoon (the map kept shut for a ride on its way)
SOON_HOLD_S = 120.0        # the map kept shut this long past Fly opening, waiting for the ride
VEHICLE = "Hummer"
GATHER_S = 15.0            # the Humvee waits this long after the first rider boards
DROP_S = 6.0               # stopped at each jet this long
ARRIVE_M = 12.0            # this close to the end of a leg: there (Run 34: DCS halted 7 m short, and it
                           # idled there till the stuck timeout)
HALTED_M = 30.0            # or halted this close
HALTED_S = 5.0             # for this long (and within a third of the leg)
TRACK_S = 1.0              # the Humvee's position saved this often (RIDE_DEBUG_PATH's track)
SHELTER_LOOK_M = 80.0      # scenery this close to a jet: is it in a shelter?
SPAWN_WAIT_S = 1.0         # the Humvee has to exist before the cameras go to it
CLEAR_S = 15.0             # a flight's second Humvee spawns this long after its first has left the start
SETTLE_MAX_S = 30.0        # the Humvee waits at most this long for the ground bubble round the base,
SETTLE_POLL_S = 0.5        # checked this often,
NEWEST_GAP_S = 2.0         # then this long after: F7 cycles newest first, and in Run 67 the base's 44-man
                           # garrison spawned in the same second, so F7 walked its soldiers, never the Humvee
PARK_S = 1.5               # parked this long at a jet before its rider goes in
CLEAR_POLL_S = 0.5         # before a player's put in, DCS is asked this often whether the flight's stands are free,
CLEAR_WAIT_S = 3.0         # for this long after their stand-ins go, and again after the crews round them do
SPOT_WAIT_S = 30.0         # the player's jet looked for this long after that,
SPOT_FAR_M = 30.0          # and this far from its stand, DCS parked it somewhere else
ENTER_S = 0.5              # in the slot this long before the client script enters the cockpit
POS_S = 0.25               # the Humvee's position to the riders' client scripts this often
STUCK_S = 20.0             # not moving this long: tell the riders
STUCK_GIVE_UP_S = 60.0     # not moving this long: on to the next stop anyway
LEG_SLACK = 3.0            # or a leg taking this many times its drive time (plus LEG_SLACK_S); not a fixed
LEG_SLACK_S = 60.0         # limit (Run 33: 240 s cut a 1.6 km leg short and dropped the player far from the jets)
SCENERY_M = 3000.0         # the tower and buildings this far around the jets (Run 44: at King Hussein the
                           # base's buildings and tower are 1.7 km from the shelters; 1.5 km found none)
SCENERY_LIMIT = 2000       # matching objects at most (a town's houses match too)
EYE = (0.2, 0.45, 1.55)    # the front passenger's seat camera (forward, right, up; Run 29)
BACK_SEAT_M = 1.1          # the back seats this far behind it
CHAIRS = ("front passenger seat", "back seat, right", "back seat, left")
KMH = 1 / 3.6
FT = 3.281
# The client script's ride progress (``client_web``, stage "ride") worth telling the rider.
RIDE_CHAT = [
    ("focus: mounted at the seat", "You're in the Humvee: look around as you like."),
    ("native: in the seat", "You're in the Humvee: look around as you like."),
    ("focus: DCS doesn't keep", "You're in the Humvee (the script holds the camera there)."),
    ("focus: chase view", "Behind the Humvee: look around as you like."),
    ("native: the vehicle isn't", "Can't see the Humvee from your PC: placing the camera instead."),
    # only the last try's line (focus_fail), not each retry's (they chatted every 5 s)
    ("; placing the camera instead;", "Couldn't get the view onto the Humvee: placing the camera in it instead."),
    ("let go:", "Your view changed, so the ride let go of the camera. You'll still be put in your jet."),
]


def ride_chat(detail: str) -> str | None:
    """What to tell the rider for a line of the client script's ride progress: a RIDE_CHAT key
    starting with ";" may be anywhere in the line, the others start it."""
    return next((t for key, t in RIDE_CHAT if detail.startswith(key) or (key.startswith(";") and key in detail)),
                None)


def eye_for(chair: int) -> list[float]:
    """Chair 0 is the front passenger's; 1 and 2 the back seats behind them and behind the driver."""
    f, r, u = EYE
    return [f, r, u] if chair == 0 else [f - BACK_SEAT_M, r if chair == 1 else -r, u]


@dataclass
class RideJet:
    seat: int
    unit: str                  # the unit's name in the mission ("Uzi 4-1")
    slot: str | None           # its slot id, for a Client seat
    type: str
    pos: Pos
    heading: float             # radians from north
    static: str = ""
    up: bool = False           # its stand-in is there
    term: int | None = None    # its parking spot (Term_Index), from the .miz
    payload: dict[str, Any] | None = None   # the flight's loadout, for an armed stand-in
    group: str | None = None   # its stand-in is this AI group (armed), not the static

    def __post_init__(self) -> None:
        self.static = self.static or f"Stand-in {self.unit}"


@dataclass
class Rider:
    pid: int
    ucid: str | None
    seat: int
    chair: int
    dropped: bool = False
    viewing: bool = False      # campaignRide sent


@dataclass
class Ride:
    flight_id: str
    group: str
    riders: dict[int, Rider] = field(default_factory=dict)
    boarding: bool = True
    spawned: bool = False
    task: asyncio.Task | None = None
    debug: dict[str, Any] | None = None    # the route as planned and the Humvee's track: RIDE_DEBUG_PATH
    key: str = ""                          # in Rides.rides: the flight id, or for an element's Humvee ride_for's
    seats: frozenset[int] | None = None    # the seats whose jets it stops at; None: all the flight's
    label: str = ""                        # in the chat: "Colt 4's ride"
    pos: Pos | None = None                 # where the Humvee was last

    def __post_init__(self) -> None:
        self.key = self.key or self.flight_id
        self.label = self.label or f"{self.group.removeprefix('Ride ')}'s ride"

    @property
    def unit(self) -> str:
        return f"{self.group}-1"


def ride_for(f: Flight, seat: int) -> tuple[str, str, frozenset[int] | None, str]:
    """Which Humvee takes seat ``seat`` to its jet: (key, group, seats, label). One for the flight,
    unless more of its seats are players' jets than it has chairs (a 4-ship of players): then one
    per element, seats 1-2 and 3-4 (asked 2026-12-03)."""
    if len(f.slots) <= len(CHAIRS):
        return f.id, f"Ride {f.callsign}", None, f"{f.callsign}'s ride"
    e = (seat - 1) // 2
    seats = frozenset((2 * e + 1, 2 * e + 2))
    if e == 0:
        return f"{f.id}#1", f"Ride {f.callsign}", seats, f"{f.callsign}'s first ride"
    return f"{f.id}#{e + 1}", f"Ride {f.callsign} #{e + 1}", seats, f"{f.callsign}'s second ride"


@dataclass
class BaseInfo:
    net: taxinet.TaxiNet | None
    roads: roadnet.RoadNet | None = None   # DCS's roads round it, from its road file: road queries answered here
    paving: list[dict[str, Any]] = field(default_factory=list)   # DCS's paving fetched for the last ride, to replay


def _dist(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


RIDE_DRAW_ID = 3700         # the saved starts' marks on the F10 map (ghosts use 3900 up)
RIDE_DRAW_MAX = 150
DEBUG_PATH = Path("build/rides/last_start.json")
RIDE_DEBUG_PATH = Path("build/rides/last_ride.json")   # the last ride's route as planned, to replay   # what the last start search saw, to replay offline
FOOTPRINT_M = 250.0        # objects' footprints this far around the chosen building


ADMIN_TRIES = 4            # office and admin buildings tried for a road beside them, best first
ROAD_NEAR_M = 120.0        # a road this close to the building: start on it (Run 33: walls aren't in
                           # DCS's object search, so the way out of a compound is its road, through the gate)
OFF_ROAD_M = 150.0         # the way off: a road this close to the last stop (by the ground) is driven off on
OFF_ROAD_ALONG_M = 300.0   # ...for about this far along it, DCS's driver following the road ("On Road")
ROAD_DETOUR = 3.0          # a road route longer than this times the straight line (plus ROAD_SLACK_M)
ROAD_SLACK_M = 600.0       # isn't the way to the jets


ROAD_JOIN_M = 25.0         # a road point this close to the paving can meet the tarmac (the nearer the better)
JOIN_TOUCH_M = 10.0        # and this close it reaches it (the road's width, the cells): if any do, only those
JOIN_SAMPLE_M = 40.0       # points on the edge tried for that, this far apart
JOIN_RADIUS_M = 1500.0     # within this of the jets
JOIN_TRIES = 60            # the nearest this many asked about
JOIN_ROUTES = 6            # and the best this many routed along the roads
PAVING_RADIUS_M = 700.0    # DCS's surface types (its paving) asked for this far round the jets
BUILDING_PAVING_M = 450.0  # and round the start's building, if that's farther off (Run 45: 2 km)
PAVING_ROWS = 50           # in queries of this many rows (of plan_ride.PAVED_CELL_M; 281 cells each)


async def fetch_paving(call: Callable[[str, dict[str, Any]], Awaitable[Any]], net: taxinet.TaxiNet,
                       center: Pos, radius: float = PAVING_RADIUS_M,
                       boxes: dict[str, list[float]] | None = None, what: str = "the jets") -> dict[str, Any] | None:
    """DCS's own paving round ``center`` (``surface_grid``: its runway surface type, which covers
    the aprons the taxiway centrelines miss), merged into ``net``'s paved cells (ride.add_paving),
    less the scenery standing on it (ride.carve_paving; ``boxes`` as for find_start). Returns the
    grid and the scenery (to save for a replay), or None if DCS didn't answer."""
    cell = plan_ride.PAVED_CELL_M
    x0 = math.floor((center.x - radius) / cell) * cell
    y0 = math.floor((center.y - radius) / cell) * cell
    n = int(2 * radius // cell) + 1
    rows: list[str] = []
    try:
        for i in range(0, n, PAVING_ROWS):
            res = await call("query", {"what": "surface_grid", "x0": x0 + i * cell, "y0": y0, "cell": cell,
                                       "nx": min(PAVING_ROWS, n - i), "ny": n})
            got = [r for r in as_list((res or {}).get("rows")) if isinstance(r, str)]
            if not got:
                raise ValueError("no rows")
            rows += got
    except (BridgeError, asyncio.TimeoutError, ValueError) as e:
        log.warning("RIDE DCS's paving round the jets: no answer (%s); the taxiways' centrelines only", e)
        return None
    found, share = plan_ride.add_paving(net, x0, y0, rows)
    raw: list[dict[str, Any]] = []
    try:
        res = await call("query", {"what": "footprints", "center": {"x": center.x, "y": center.y}, "radius": radius,
                                   "limit": 5000, "scenery_only": True})
        raw = [o for o in as_list((res or {}).get("found")) if isinstance(o, dict)]
    except (BridgeError, asyncio.TimeoutError) as e:
        log.warning("RIDE scenery on the paving: no answer (%s)", e)
    gone = plan_ride.carve_paving(net, plan_ride.footprints(raw, boxes))
    log.info("RIDE DCS's paving and roads: %d cells of %.0f m within %.0f m of %s; it covers %.0f%% of the "
             "taxiways there%s; %d cells under %d scenery objects taken out", found, cell, radius, what, 100 * share,
             "" if share >= 0.3 else " (so it isn't the taxiways' surface here: the centrelines only)", gone, len(raw))
    return {"x0": x0, "y0": y0, "cell": cell, "rows": rows, "scenery": raw}


async def road_start(call: Callable[[str, dict[str, Any]], Awaitable[Any]], building: Pos,
                     jets: Pos, net: taxinet.TaxiNet | None = None) -> tuple[Pos, list[Pos], str] | None:
    """A start on the road beside ``building`` and the way along the roads from it towards the
    jets (DCS's own road route, ``land.findPathOnRoads``), or None if there's no road near it. The
    ride drives that way first, then onto the taxiways (Run 33: across the open ground it went
    through a wall and ignored the roads). With the taxiways, the roads lead to where a road meets
    the tarmac (Run 37: the road point nearest the jets was a dead end short of the paving, and it
    crossed the dirt from there): of the taxiway points near the jets with a road within
    ROAD_JOIN_M, the one with the shortest roads there plus taxiways on to the jets."""
    try:
        res = await call("query", {"what": "road_point", "pos": {"x": building.x, "y": building.y}})
        if not res or not res.get("found"):
            return None
        rp = Pos(float(res["pos"]["x"]), float(res["pos"]["y"]))
        if _dist(rp, building) > ROAD_NEAR_M:
            log.info("RIDE no DCS road by the building: the nearest is %.0f m off", _dist(rp, building))
            return None
        ends: list[tuple[float, Pos, Pos, float]] = []   # (score: the way on from there, road point, edge point, off the paving)
        if net is not None:
            # The paving's edge (DCS's own paving where fetch_paving has it, else the taxiways'
            # bands; Run 38: a road met the open apron, far from any centreline, and wasn't found).
            samples = plan_ride.paving_edge(net, jets, JOIN_RADIUS_M, JOIN_SAMPLE_M)
            for q in samples[:JOIN_TRIES * 3:3] if len(samples) > JOIN_TRIES * 3 else samples[:JOIN_TRIES]:
                res = await call("query", {"what": "road_point", "pos": {"x": q.x, "y": q.y}})
                if res and res.get("found"):
                    r = Pos(float(res["pos"]["x"]), float(res["pos"]["y"]))
                    # How far the road point itself is off the paving, weighted as leave_road
                    # weights it (Run 39: a road passing 23 m from a paved strip by some sheds
                    # counted as meeting it, and the Humvee crossed the dirt and a shed).
                    on_pav = plan_ride.nearest_paving(net, r, ROAD_JOIN_M)
                    if on_pav is not None:
                        off = _dist(r, on_pav)
                        on = plan_ride.pull_string(net, plan_ride.way(net, on_pav, jets))
                        ends.append((plan_ride.OFF_PAVING_COST * off + plan_ride.route_length(on), r, q, off))
            if any(t[3] <= JOIN_TOUCH_M for t in ends):   # roads that reach the paving, if any do
                ends = [t for t in ends if t[3] <= JOIN_TOUCH_M]
            ends.sort(key=lambda t: t[0])
        if not ends:   # no road meets the tarmac near the jets: the road point nearest them
            res = await call("query", {"what": "road_point", "pos": {"x": jets.x, "y": jets.y}})
            if not res or not res.get("found"):
                return None
            end = Pos(float(res["pos"]["x"]), float(res["pos"]["y"]))
            ends = [(0.0, end, end, 0.0)]
        best: tuple[float, list[Pos], Pos, float, float] | None = None
        for on, end, _q, off in ends[:JOIN_ROUTES]:
            res = await call("query", {"what": "road_path", "from": {"x": rp.x, "y": rp.y}, "to": {"x": end.x, "y": end.y}})
            pts = [Pos(float(q["x"]), float(q["y"])) for q in as_list((res or {}).get("points")) if isinstance(q, dict)]
            if len(pts) < 2:
                continue
            way = simplify([rp, *pts], 2.0)
            length = plan_ride.route_length(way)
            if length > ROAD_DETOUR * _dist(rp, end) + ROAD_SLACK_M:
                continue
            if best is None or length + on < best[0]:
                best = (length + on, way, end, length, off)
    except (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as e:
        log.warning("RIDE road queries failed: %s", e)
        return None
    if best is None:
        return rp, [rp], f"{_dist(rp, building):.0f} m from it; no sensible road route towards the jets"
    _, way, end, length, off = best
    joined = len(ends) > 0 and ends[0][1] is not ends[0][2]
    return rp, way, (f"{_dist(rp, building):.0f} m from it; along the roads {length:.0f} m to x {end.x:.0f} "
                     f"y {end.y:.0f}" + (f", where the road meets the tarmac ({off:.0f} m off it)" if joined else "")
                     + f", {_dist(end, jets):.0f} m from the jets")


async def road_away(call: Callable[[str, dict[str, Any]], Awaitable[Any]], net: taxinet.TaxiNet | None,
                    leg: plan_ride.Leg, jets: list[Pos]) -> plan_ride.Leg:
    """The way off after the last stop along DCS's road, if there's one near: across the ground to
    the nearest road point (ride.leave_road's way, backwards: roads and paving before open ground,
    never through a building), then "On Road" to a road point about OFF_ROAD_ALONG_M on, away from
    the jets, so DCS's driver follows the road (the user, Run 57: the way off went across the dirt
    and through things with a road beside it). Else ``leg`` as planned."""
    here = leg.points[0]
    try:
        res = await call("query", {"what": "road_point", "pos": {"x": here.x, "y": here.y}})
        if not res or not res.get("found"):
            return leg
        rp = Pos(float(res["pos"]["x"]), float(res["pos"]["y"]))
        if _dist(rp, here) > OFF_ROAD_M:
            return leg
        _, on = plan_ride.leave_road(net, [rp, rp], here)
        to_road = list(reversed(on))
        if net is not None and not all(plan_ride._clear_line(net, a, b) for a, b in zip(to_road, to_road[1:])):
            return leg
        if plan_ride.route_length(to_road) > 2 * OFF_ROAD_M:
            return leg
        # Where along the road: the way the planned way off went, else away from the jets, else back.
        c = Pos(sum(j.x for j in jets) / len(jets), sum(j.y for j in jets) / len(jets))
        planned = (leg.points[-1].x - here.x, leg.points[-1].y - here.y)
        road: list[Pos] = []
        for ux, uy in (planned, (rp.x - c.x, rp.y - c.y), (-planned[0], -planned[1])):
            n = math.hypot(ux, uy)
            if n < 1.0:
                continue
            aim = Pos(rp.x + ux / n * OFF_ROAD_ALONG_M, rp.y + uy / n * OFF_ROAD_ALONG_M)
            res = await call("query", {"what": "road_point", "pos": {"x": aim.x, "y": aim.y}})
            if not res or not res.get("found"):
                continue
            end = Pos(float(res["pos"]["x"]), float(res["pos"]["y"]))
            if _dist(end, rp) < OFF_ROAD_ALONG_M / 3:
                continue
            res = await call("query", {"what": "road_path", "from": {"x": rp.x, "y": rp.y}, "to": {"x": end.x, "y": end.y}})
            road = [Pos(float(q["x"]), float(q["y"])) for q in as_list((res or {}).get("points")) if isinstance(q, dict)]
            if len(road) >= 2 and plan_ride.route_length(road) <= ROAD_DETOUR * _dist(rp, end) + ROAD_SLACK_M:
                break
            road = []
        if not road:
            return leg
    except (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as e:
        log.warning("RIDE road queries for the way off failed: %s", e)
        return leg
    road = plan_ride.cut(simplify([rp, *road], 2.0), OFF_ROAD_ALONG_M)
    pts = [*to_road[:-1], *road] if _dist(to_road[-1], rp) < 0.01 else [*to_road, *road]
    log.info("RIDE the way off: %.0f m to the road at x %.0f y %.0f, then %.0f m along it", 
             plan_ride.route_length(to_road), rp.x, rp.y, plan_ride.route_length(road))
    return plan_ride.Leg(pts[-1], pts, None, road_from=rp)


async def roadside_admin(call: Callable[[str, dict[str, Any]], Awaitable[Any]], ranked: list[dict[str, Any]],
                         found: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The best of the ``ranked`` administrative buildings with a road beside it: DCS's road point
    nearest it within ROAD_NEAR_M, and nearer it than any other building of ``found``
    (ride.beside). None if none has."""
    for o in ranked:
        bp = Pos(float(o["pos"]["x"]), float(o["pos"]["y"]))
        try:
            res = await call("query", {"what": "road_point", "pos": {"x": bp.x, "y": bp.y}})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("RIDE road query failed: %s", e)
            return None
        if not res or not res.get("found"):
            continue
        rp = Pos(float(res["pos"]["x"]), float(res["pos"]["y"]))
        if _dist(rp, bp) > ROAD_NEAR_M:
            continue
        if plan_ride.beside(rp, o, found):
            return o
        near = min((x for x in found if x is not o and isinstance(x.get("pos"), dict)),
                   key=lambda x: _dist(rp, Pos(float(x["pos"]["x"]), float(x["pos"]["y"]))))
        log.info("RIDE the road nearest %s (%.0f m off it) is nearer %s: not a start", o.get("type"),
                 _dist(rp, bp), near.get("type"))
    return None


async def find_start(call: Callable[[str, dict[str, Any]], Awaitable[Any]], net: taxinet.TaxiNet | None,
                     jets: list[Pos], mapped: list[Pos] | None = None,
                     boxes: dict[str, list[float]] | None = None,
                     grids: list[dict[str, Any]] | None = None) -> tuple[Pos, str, str, list[Pos] | None, bool]:
    """Where a ride starts: the base's mapped start nearest the jets (campaign/ride_starts.py), if
    it has any. Else beside an administrative building (ride.ADMIN_MODELS: the best near the jets),
    or failing one the building nearest the jets, at the nearest spot clear of everything around it
    (footprints: DCS's boxes, else the models' from the terrain's files, ``boxes``) with a way
    onto the taxiways round everything in the way (ride.WayOut); else on the taxiways in front of
    it. ``call`` is the mission bridge's. Returns (spot, what it's beside, a line for the log, the
    way from the spot onto the taxiways or None, and whether that way is DCS's road route: else
    it's a way out round the footprints, not to be driven "On Road"). DCS's paving and roads
    round the building are fetched first (fetch_paving), their grid added to ``grids``. What it
    saw goes to DEBUG_PATH, to replay."""
    c = Pos(sum(j.x for j in jets) / len(jets), sum(j.y for j in jets) / len(jets))
    if mapped:
        p = min(mapped, key=lambda m: _dist(m, c))
        return p, "the mapped start", (f"at the mapped start x {p.x:.0f} y {p.y:.0f}, {_dist(p, c):.0f} m from "
                                       f"the jets (1 of {len(mapped)} for this base)"), None, False
    found: list[dict[str, Any]] = []
    try:
        res = await call("query", {"what": "scenery", "center": {"x": c.x, "y": c.y}, "radius": SCENERY_M,
                                   "limit": SCENERY_LIMIT,
                                   "match": list(plan_ride.TOWER_WORDS + plan_ride.BUILDING_WORDS)})
        found = [o for o in as_list((res or {}).get("found")) if isinstance(o, dict)]
    except (BridgeError, asyncio.TimeoutError) as e:
        log.warning("RIDE scenery query failed: %s", e)
    types: dict[str, int] = {}
    for o in found:
        types[str(o.get("type"))] = types.get(str(o.get("type")), 0) + 1
    log.info("RIDE buildings within %.0f m of the jets: %s", SCENERY_M,
             ", ".join(f"{t} {n}" for t, n in sorted(types.items(), key=lambda kv: -kv[1])[:15]) or "none")
    ranked = plan_ride.rank_admin(found, net, jets)
    roadside = await roadside_admin(call, ranked[:ADMIN_TRIES], found)
    pick = roadside or (ranked[0] if ranked else None) or plan_ride.pick_building(found, net, jets)
    if pick is None:
        try:   # what it saw, to see why (Run 44)
            DEBUG_PATH.parent.mkdir(parents=True, exist_ok=True)
            DEBUG_PATH.write_text(json.dumps({"building": None, "jets": [[j.x, j.y] for j in jets], "found": found,
                                              "objects": []}))
        except OSError:
            pass
        p = plan_ride.fallback_start(net, jets) if net else Pos(c.x + 300, c.y)
        return p, "the taxiway", (f"on the taxiway (no tower or building found): x {p.x:.0f} y {p.y:.0f}, "
                                  f"{min(_dist(p, j) for j in jets):.0f} m from the nearest jet"), None, False
    what = str(pick.get("type"))
    bp = Pos(float(pick["pos"]["x"]), float(pick["pos"]["y"]))
    if net is not None and _dist(bp, c) > PAVING_RADIUS_M / 2:   # the jets' grid doesn't reach it (Run 45)
        grid = await fetch_paving(call, net, bp, BUILDING_PAVING_M, boxes, what="the start")
        if grid is not None and grids is not None:
            grids.append(grid)
    # The road only for a building with one beside it (an office or admin building found so, or
    # any other building): not a road nearer some other building (Run 57: a hangar's).
    road = await road_start(call, bp, c, net) if roadside is not None or not ranked else None
    if road is not None:
        p, way, note = road
        return p, what, f"on the road beside {what}: x {p.x:.0f} y {p.y:.0f}; {note}", way, True
    entry = plan_ride.taxi_entry(net, bp)
    radius = min(plan_ride.GRID_MAX_M * 1.5, max(FOOTPRINT_M, (_dist(bp, entry) if entry else 0) + plan_ride.GRID_PAD_M))
    raw: list[dict[str, Any]] = []
    try:
        res = await call("query", {"what": "footprints", "center": {"x": bp.x, "y": bp.y}, "radius": radius,
                                   "limit": 5000})
        raw = [o for o in as_list((res or {}).get("found")) if isinstance(o, dict)]
    except (BridgeError, asyncio.TimeoutError) as e:
        log.warning("RIDE footprints query failed (%s): starting on the taxiway in front of %s", e, what)
    obstacles = plan_ride.footprints(raw, boxes)
    try:
        DEBUG_PATH.parent.mkdir(parents=True, exist_ok=True)
        DEBUG_PATH.write_text(json.dumps({"building": pick, "jets": [[j.x, j.y] for j in jets], "objects": raw,
                                          "found": found}))
    except OSError:
        pass
    sized = sum(1 for o in obstacles if o.corners)
    spot = await asyncio.to_thread(plan_ride.clear_spot, bp, net, obstacles, jets[0]) if obstacles else None
    if spot is not None:
        p, d, way = spot
        return p, what, (f"beside {what}: x {p.x:.0f} y {p.y:.0f}, {d:.0f} m from its centre, clear of "
                         f"{len(obstacles)} objects ({sized} with their size); the way out "
                         f"{plan_ride.route_length(way):.0f} m in {len(way)} points"), way, False
    p = entry or plan_ride.stop_beside(None, bp, None, jets[0])
    return p, what, (f"on the taxiway in front of {what}: x {p.x:.0f} y {p.y:.0f} (no clear spot beside it "
                     f"with a way out, among {len(obstacles)} objects; see {DEBUG_PATH})"), None, False


def halted_near(leg_m: float) -> float:
    """Halted short of a stop counts as there only this near: a third of the leg, at most HALTED_M
    (Run 39: halted 30 m short of the second jet on a 56 m leg counted, and both drops were at the
    first)."""
    return min(HALTED_M, max(ARRIVE_M, leg_m / 3))


def save_debug(r: Ride) -> None:
    """The ride's route and track so far to RIDE_DEBUG_PATH (tools/replay_ride.py draws it)."""
    if r.debug is None:
        return
    try:
        RIDE_DEBUG_PATH.parent.mkdir(parents=True, exist_ok=True)
        RIDE_DEBUG_PATH.write_text(json.dumps(r.debug))
    except OSError:
        pass


class Rides:
    """The rides to the jets (see the module docstring); owned by the Session."""

    def __init__(self, engine: Engine) -> None:
        self.e = engine
        self.jets: dict[str, list[RideJet]] = {}     # flight id -> its jets in this mission
        self.rides: dict[str, Ride] = {}             # flight id -> its ride, while there is one
        self.bases: dict[str, BaseInfo] = {}         # DCS airbase name -> taxiways and the start
        self.slot_of: dict[int, str] = {}            # player id -> their slot ("" spectators), from the Hooks
        self.theatre = ""
        self.dcs_dir: Path | None = None             # the DCS install (taxiway files); None: tools' default
        self.boxes: dict[str, list[float]] | None = None   # scenery models' sizes (campaign/model_boxes.py)
        self.starts_path: Path = STARTS_PATH          # the mapped starts (tests use their own)
        self.roads_dir: Path = roadnet.CACHE_DIR      # DCS's roads, cached (tools/extract_roads.py; tests: none)
        self._starts: RideStarts | None = None
        self.marked: dict[Any, tuple[str, Pos]] = {}  # F10 mark id -> the start it saved (airbase, spot)
        self.drawn: list[int] = []                   # the saved starts drawn on the F10 map
        self.hellos: dict[int, int] = {}             # player id -> client script version, this mission
        self.boarded: set[tuple[str, str]] = set()   # (flight id, ucid): boarded by themselves this mission
        self.told: set[tuple[str, str]] = set()      # (flight id, ucid): told when their ride comes
        self.held: dict[int, str] = {}               # player id -> the flight whose ride keeps their map shut
        self.waiting: dict[str, str] = {}            # ucid -> why they aren't boarded yet (logged on change)
        self.home: Any = None                        # the rides back (campaign/ride_home.py): set by the Session

    @property
    def st(self):
        return self.e.state

    # ----- who rides -----

    def can_ride(self, pid: int) -> bool:
        if not getattr(self.e.settings.server, "ride_to_jet", False):
            return False
        wm = self.e.warmap
        v = wm.viewers.get(pid) if wm is not None else None
        try:
            return v is not None and v.version is not None and int(v.version) >= RIDE_VERSION
        except (TypeError, ValueError):
            return False

    def in_a_jet(self, pid: int) -> bool:
        return self.slot_of.get(pid, "") not in ("", "0")

    # ----- waiting players as observers (backlog item 48) -----

    def waiting_players(self, seen: set[str] | frozenset[str] = frozenset()) -> list[dict[str, Any]]:
        """Players waiting for their ride, riding it or getting in, as telemetry ``players`` entries
        at their own jet's spot (stationary), so the bubbles bring the war round their base into DCS
        before they get in (asked for after Run 45). A player counts while they're connected with a
        seat in a flight whose jets are in this mission and that hasn't taken off, until their own
        jet is in the mission's telemetry (``seen``: the players' unit names there), which then
        counts instead. Not before: in Run 70 the player's slot was a jet DCS never put them in (no
        module), and from the moment the ride let go nobody counted, and the bubbles emptied DCS."""
        wm = self.e.warmap
        back = [{"name": f"WAITING {h.ride.group}", "waiting": True, "pos": {"x": h.ride.pos.x, "y": h.ride.pos.y}}
                for h in (self.home.homes.values() if self.home is not None else ()) if h.boarded and h.ride.pos]   # on their way back
        if wm is None or not self.jets:
            return back
        online = {ucid: pid for pid, ucid in wm.ucids.items() if ucid}
        out = []
        for fid, jets in self.jets.items():
            f = self.st.flights.get(fid)
            if f is None or f.state not in (FlightState.PLANNED, FlightState.TAXI):
                continue
            by_seat = {j.seat: j for j in jets}
            for seat, ucid in sorted(f.player_seats.items()):
                pid = online.get(ucid) if ucid else None
                j = by_seat.get(seat)
                if pid is None or j is None or j.unit in seen:
                    continue
                out.append({"name": f"WAITING {j.unit}", "waiting": True, "pos": {"x": j.pos.x, "y": j.pos.y}})
        return out + back

    def inject(self, data: dict[str, Any]) -> dict[str, Any]:
        """Telemetry with the waiting players (waiting_players) appended to ``players``."""
        players = data.get("players")
        seen = {str(p.get("name")) for p in (players if isinstance(players, list) else [])
                if isinstance(p, dict) and p.get("name")}
        extra = self.waiting_players(seen)
        names = [p["name"].removeprefix("WAITING ") for p in extra]
        if names != getattr(self, "_observing", []):
            log.info("RIDE waiting at their jets, for the bubbles: %s", ", ".join(names) or "nobody now")
            self._observing = names
        if not extra:
            return data
        players = data.get("players")
        return {**data, "players": (list(players) if isinstance(players, list) else []) + extra}

    # ----- the mission: jets and stand-ins -----

    async def on_mission(self, groups: dict[str, list[dict[str, Any]]], flights: list[Flight]) -> None:
        """The session mission is loaded: each committed flight's jets, from its Client group in the
        .miz (``groups``: group name -> units), and their stand-ins."""
        self.jets, self.rides, self.bases = {}, {}, {}
        self.boarded, self.told, self.waiting = set(), set(), {}
        if not getattr(self.e.settings.server, "ride_to_jet", False):
            return
        try:
            info = await self.e.mission_call("query", {"what": "mission"})
            self.theatre = str((info or {}).get("theatre") or "")
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("RIDE no theatre (%s): driving straight across the ground", e)
        self.drawn = []   # a new mission: none of ours on its map yet
        await self.draw_starts()
        for f in flights:
            units = {str(u.get("name")): u for u in groups.get(f.client_group or "", []) if isinstance(u, dict)}
            jets = []
            for s in range(1, f.aircraft + 1):
                u = units.get(seat_name(f, s))
                if u is None or not isinstance(u.get("x"), (int, float)) or not isinstance(u.get("y"), (int, float)):
                    continue
                term = u.get("parking")
                jets.append(RideJet(s, seat_name(f, s), f.slots.get(s), str(u.get("type") or ""),
                                    Pos(float(u["x"]), float(u["y"])), float(u.get("heading") or 0.0),
                                    term=int(term) if isinstance(term, (int, float)) else None,
                                    payload=self.payload_of(f, str(u.get("type") or ""))))
            if jets:
                self.jets[f.id] = jets
        # Their hello came before the mission's jets were known: tell them now, before the taxiways
        # and stand-ins below (Run 68: those took 2 s, and the map had opened by itself meanwhile).
        for pid in list(self.hellos):
            await self.ride_soon(pid, flights)
        for pid in [p for p, fid in self.held.items() if fid not in self.jets]:
            await self.unhold(pid)   # held on a seat this mission hasn't the jets for
        for f in flights:
            jets = self.jets.get(f.id)
            if not jets:
                continue
            base = await self.base(f, jets)
            for j in jets:   # nose towards the taxiway it leaves by (DCS parks them so, Run 30)
                h = plan_ride.parked_heading(base.net, j.pos)
                if h is not None:
                    j.heading = h
            if f.spawn is not SpawnState.SPAWNED:
                for j in jets:
                    if j.slot is None or j.slot not in self.slot_of.values():
                        await self.stand_in(j)
            log.info("RIDE %s: %d jets at %s, stand-ins up", f.callsign, len(jets), self.airbase(f) or "?")

    def airbase(self, f: Flight) -> str:
        sq = self.st.squadrons.get(f.squadron_id)
        if sq is None:
            return ""
        name = getattr(self.e, "dcs_airbase", None)
        return name(sq.base_id) if name else sq.base_id

    async def base(self, f: Flight, jets: list[RideJet] | None = None) -> BaseInfo:
        """The flight's airbase's taxiways: DCS's file for the network at the airbase (or its
        ``jets``), whatever it's named (taxinet.find)."""
        return await self.base_at(self.airbase(f), jets)

    async def base_at(self, name: str, jets: list[RideJet] | None = None) -> BaseInfo:
        """``base`` for an airbase by name."""
        if name in self.bases:
            return self.bases[name]
        net = near = None
        if name and self.theatre:
            if self.dcs_dir is None:
                from tools.extract_theater import DCS_DIR
                self.dcs_dir = DCS_DIR
            pos_of = getattr(self.e, "airbase_pos", None)
            near = pos_of(name) if callable(pos_of) else None
            if near is None and jets:
                near = Pos(sum(j.pos.x for j in jets) / len(jets), sum(j.pos.y for j in jets) / len(jets))
            found = None
            try:
                found = await asyncio.to_thread(taxinet.find, self.dcs_dir, self.theatre, name, near)
            except (OSError, ValueError) as e:
                log.warning("RIDE can't read %s's taxiways: %s", name, e)
            if found is None:
                log.warning("RIDE no taxiway network for %s: the Humvee drives straight", name)
            else:
                net, file = found
                log.info("RIDE %s: %d taxiway segments, %.1f km (DCS's %s.rn5)", name, len(net.edges),
                         sum(e.length for e in net.edges) / 1000, file)
        roads = None
        if name and self.theatre and near is not None:
            try:
                roads = await asyncio.to_thread(roadnet.load_near, self.theatre, near, roadnet.RADIUS_M, self.roads_dir)
            except (OSError, ValueError, KeyError, TypeError) as e:
                log.warning("RIDE can't read the road cache: %s", e)
            if roads is None:
                log.info("RIDE no cached roads round %s (python3 -m tools.extract_roads): asking DCS for roads", name)
            else:
                log.info("RIDE %s: %d roads round it from DCS's road file: road queries answered here",
                         name, len(roads.roads))
        self.bases[name] = BaseInfo(net, roads=roads)
        return self.bases[name]

    def road_call(self, base: BaseInfo) -> Callable[[str, dict[str, Any]], Awaitable[Any]]:
        """The mission bridge's ``call``, its road queries answered from DCS's road file when the
        base has its roads (campaign/roadnet.py: as DCS answers them, without the round trips)."""
        if base.roads is None:
            return self.e.mission_call
        local = roadnet.caller(base.roads)

        async def call(op: str, data: dict[str, Any]) -> Any:
            if op == "query" and data.get("what") in ("road_point", "road_path"):
                return await local(op, data)
            return await self.e.mission_call(op, data)
        return call

    async def start_for(self, f: Flight, base: BaseInfo, jets: list[RideJet]) -> tuple[Pos, str, list[Pos] | None, bool]:
        """Where the flight's ride starts, and what it's beside: see find_start."""
        return await self.start_at(self.airbase(f), base, jets)

    async def start_at(self, airbase: str, base: BaseInfo, jets: list[RideJet]) -> tuple[Pos, str, list[Pos] | None, bool]:
        """``start_for`` at an airbase by name."""
        if self.boxes is None:
            self.boxes = model_boxes.load(model_boxes.path_for(self.theatre)) if self.theatre else {}
            log.info("RIDE %d scenery model sizes for %s", len(self.boxes), self.theatre or "?")
        if base.net is not None:   # DCS's paving first: where the roads meet it, and driving across it
            c = Pos(sum(j.pos.x for j in jets) / len(jets), sum(j.pos.y for j in jets) / len(jets))
            grid = await fetch_paving(self.e.mission_call, base.net, c, boxes=self.boxes)
            base.paving = [grid] if grid is not None else []
        mapped = self.starts.at(self.theatre, airbase)
        p, what, note, way, road = await find_start(self.road_call(base), base.net, [j.pos for j in jets], mapped,
                                                    self.boxes, base.paving)
        log.info("RIDE start %s", note)
        return p, what, way, road

    # ----- mapping where rides start: F10 marks (campaign/ride_starts.py) -----

    @property
    def starts(self) -> RideStarts:
        if self._starts is None:
            self._starts = RideStarts(self.starts_path)
        return self._starts

    def on_event(self, data: dict[str, Any]) -> None:
        if data.get("kind") != "mark" or data.get("change") not in ("added", "changed"):
            return
        intent = mark_intent(data.get("text"))
        idx = data.get("idx")
        pos = data.get("pos")
        if not isinstance(pos, dict) or not self.theatre:
            return
        p = Pos(float(pos["x"]), float(pos["y"]))
        ab = nearest_airbase(getattr(self.e, "airbases", {}) or {}, p)
        if intent is None:
            saved = self.marked.pop(idx, None)   # a saved mark's text changed: unsaved
            if saved is not None and self.starts.remove_near(self.theatre, saved[0], saved[1], within=1.0):
                self.say(f"Ride start at {saved[0]} removed (the mark's text changed).")
                self.e.background(self.draw_starts())
            return
        if ab is None:
            self.say(f"No airbase within {BASE_M / 1852:.0f} nm of that mark: no ride start saved.")
            return
        if intent == "delete":
            ok = self.starts.remove_near(self.theatre, ab, p)
            self.say(f"Ride start at {ab} removed ({len(self.starts.at(self.theatre, ab))} left). You can delete "
                     "your mark." if ok else f"No saved ride start at {ab} within {DELETE_M * 3.281:.0f} ft of that "
                     "mark.")
        else:
            if idx in self.marked:   # the same mark again (its text edited): moved, not doubled
                self.starts.remove_near(self.theatre, self.marked[idx][0], self.marked[idx][1], within=1.0)
            n = self.starts.add(self.theatre, ab, p)
            self.marked[idx] = (ab, p)
            self.say(f"Ride start saved for {ab} ({n} there now). Rides there start at the one nearest their "
                     "jets. You can delete your mark.")
        log.info("RIDE starts at %s: %d (%s by a mark)", ab, len(self.starts.at(self.theatre, ab)), intent)
        self.e.background(self.draw_starts())

    async def draw_starts(self) -> None:
        """The saved starts on the F10 map, for everyone, read-only."""
        starts = self.starts.all(self.theatre) if self.theatre else []
        try:
            if self.drawn:
                await self.e.mission_call("undraw", {"ids": self.drawn})
            self.drawn = []
            for i, (ab, p) in enumerate(starts[:RIDE_DRAW_MAX]):
                did = RIDE_DRAW_ID + i
                await self.e.mission_call("draw", {"id": did, "audience": "all", "shape": "mark", "read_only": True,
                                                   "pos": {"x": p.x, "y": p.y}, "text": f"Ride start ({ab}, saved)"})
                self.drawn.append(did)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("RIDE drawing the starts failed: %s", e)

    def payload_of(self, f: Flight, kind: str) -> dict[str, Any] | None:
        try:
            return dcs_payload(kind, f.loadout, 1.0, f.pylons)
        except UnknownPayload as e:
            log.warning("RIDE %s's loadout unknown (%s): static stand-ins", f.callsign, e)
            return None

    def armed_group(self, j: RideJet) -> dict[str, Any] | None:
        """The spawn_group data for ``j``'s armed stand-in: one uncontrolled aircraft of its type on
        its spot, engines off, with its loadout. None if it can't be (no spot, loadout or airbase)."""
        if j.term is None or j.payload is None:
            return None
        f = next((self.st.flights.get(fid) for fid, js in self.jets.items() if j in js), None)
        ab = (getattr(self.e, "airbases", None) or {}).get(self.airbase(f)) if f is not None else None
        if ab is None or "id" not in ab:
            return None
        alt = float(ab.get("alt") or 0.0)
        name = j.static
        return {"category": "airplane", "country": COUNTRY_FOR_SIDE[Side.BLUE], "group": {
            "name": name, "task": "Nothing", "uncontrolled": True, "communication": True, "start_time": 0,
            "route": {"points": [{"x": ab["pos"]["x"], "y": ab["pos"]["y"], "alt": alt, "alt_type": "BARO",
                                  "speed": 0, "type": "TakeOffParking", "action": "From Parking Area",
                                  "airdromeId": int(ab["id"])}]},
            "units": [{"name": name, "type": j.type, "skill": "High", "x": j.pos.x, "y": j.pos.y, "alt": alt,
                       "alt_type": "BARO", "speed": 0, "heading": j.heading, "parking": j.term,
                       "payload": dict(j.payload)}]}}

    async def stand_in(self, j: RideJet) -> None:
        if getattr(self.e.settings.server, "armed_stand_ins", False):
            spec = self.armed_group(j)
            if spec is not None:
                try:
                    await self.e.mission_call("remove_static", {"name": j.static})
                    await self.e.mission_call("despawn_group", {"group": j.static})
                    await self.e.mission_call("spawn_group", spec)
                    j.group, j.up = j.static, True
                    return
                except (BridgeError, asyncio.TimeoutError) as e:
                    log.warning("RIDE armed stand-in for %s: %s; a static instead", j.unit, e)
        try:
            await self.e.mission_call("remove_static", {"name": j.static})
            await self.e.mission_call("spawn_static", {"country": COUNTRY_FOR_SIDE[Side.BLUE], "static": {
                "name": j.static, "type": j.type, "category": "Planes", "x": j.pos.x, "y": j.pos.y,
                "heading": j.heading, "livery_id": ""}})
            j.up = True
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("RIDE stand-in for %s: %s", j.unit, e)

    async def take_down(self, jets: list[RideJet]) -> None:
        for j in jets:
            if not j.up:
                continue
            j.up = False
            try:
                if j.group:
                    group, j.group = j.group, None
                    await self.e.mission_call("despawn_group", {"group": group})
                else:
                    await self.e.mission_call("remove_static", {"name": j.static})
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("RIDE removing %s's stand-in: %s", j.unit, e)

    async def getting_in(self, f: Flight, seat: int) -> None:
        """A player is about to be in seat ``seat``: its stand-in goes, and, if the flight isn't in
        DCS yet, the AI seats' too (they spawn with the first player)."""
        jets = self.jets.get(f.id, [])
        first = f.spawn is not SpawnState.SPAWNED
        await self.take_down([j for j in jets if j.seat == seat or (first and j.slot is None)])

    async def busy_stands(self, f: Flight, jets: list[RideJet]) -> list[int] | None:
        """Which of the jets' stands DCS doesn't count as free now; None if it can't say."""
        try:
            res = await self.e.mission_call("query", {"what": "parking", "airbase": self.airbase(f), "free_only": True})
        except (BridgeError, asyncio.TimeoutError):
            return None
        free = {s.get("term") for s in as_list((res or {}).get("spots") if isinstance(res, dict) else None)
                if isinstance(s, dict)}
        return [j.term for j in jets if j.term is not None and j.term not in free] if free else None

    async def clear_stands(self, f: Flight) -> None:
        """The flight's stands free in DCS before its first player goes in: DCS parks the jets somewhere
        else if they aren't (2026-12-26: a mile from where the Humvee stopped). Its stand-ins have gone just
        now: wait for DCS to notice, and if it still says no, the ground crews there go too."""
        jets = [j for j in self.jets.get(f.id, []) if j.term is not None]
        if not jets or f.spawn is SpawnState.SPAWNED:
            return
        loop = asyncio.get_running_loop()
        for crews in (False, True):
            if crews:
                dressing = getattr(getattr(self.e, "session", None), "dressing", None)
                keys = [k for k, c in dressing.crews.items() if c.flight_id == f.id] if dressing is not None else []
                log.warning("RIDE %s: DCS says stands %s aren't free: clearing %d ground crews", f.callsign, busy, len(keys))
                for k in keys:
                    await dressing.undress(k)
            until = loop.time() + CLEAR_WAIT_S
            while True:
                busy = await self.busy_stands(f, jets)
                if not busy:
                    log.info("RIDE %s: stands %s %s", f.callsign, [j.term for j in jets],
                             "free" if busy is not None else "not known to be free")
                    return
                if loop.time() >= until:
                    break
                await asyncio.sleep(CLEAR_POLL_S)
        log.warning("RIDE %s: stands %s still aren't free: DCS may park its jets elsewhere", f.callsign, busy)

    async def check_spot(self, f: Flight, seat: int, pid: int) -> None:
        """Where DCS put the player's jet, against its stand: logged, and the player told if it's elsewhere."""
        jet = next((j for j in self.jets.get(f.id, []) if j.seat == seat), None)
        if jet is None or not f.client_group:
            return
        loop = asyncio.get_running_loop()
        until = loop.time() + SPOT_WAIT_S
        while loop.time() < until:
            await asyncio.sleep(1.0)
            try:
                res = await self.e.mission_call("query", {"what": "group", "group": f.client_group})
            except (BridgeError, asyncio.TimeoutError):
                continue
            u = next((u for u in as_list((res or {}).get("units")) if isinstance(u, dict) and u.get("name") == jet.unit), None)
            p = u.get("pos") if u else None
            if not isinstance(p, dict):
                continue
            at = Pos(float(p["x"]), float(p["y"]))
            far = _dist(at, jet.pos)
            if far <= SPOT_FAR_M:
                log.info("RIDE %s is on its stand (%s, %.0f m)", jet.unit, jet.term, far)
            else:
                log.warning("RIDE %s: DCS put it at (%.0f, %.0f), %.0f m from its stand %s at (%.0f, %.0f)", jet.unit,
                            at.x, at.y, far, jet.term, jet.pos.x, jet.pos.y)
                await self.reply(pid, f"DCS parked {jet.unit} {far / 1852:.1f} nm from its stand: the taxi page starts "
                                      "from the wrong place", Precedence.FLASH, Station.OPS)
            return

    def done_with(self, f: Flight) -> None:
        """The flight took off, or went to the AI: no more stand-ins, rides or stops for it."""
        for pid in [p for p, fid in self.held.items() if fid == f.id]:
            self.e.background(self.unhold(pid))
        jets = self.jets.pop(f.id, None)
        if jets:
            self.e.background(self.take_down(jets))
        for r in [r for r in self.rides.values() if r.flight_id == f.id]:
            if r.task is not None and not r.task.done():
                r.task.cancel()

    def tick(self) -> None:
        for fid in list(self.jets):
            f = self.st.flights.get(fid)
            if f is None or f.state not in (FlightState.PLANNED, FlightState.TAXI):
                if f is not None:
                    self.done_with(f)
                else:
                    self.jets.pop(fid, None)

    # ----- the Hooks and the client script -----

    def on_player(self, data: dict[str, Any], flights: list[Flight]) -> None:
        kind = data.get("kind")
        pid = data.get("player_id")
        if not isinstance(pid, int):
            return
        if kind == "client_hello":
            try:
                self.hellos[pid] = int(data.get("version") or 0)
            except (TypeError, ValueError):
                self.hellos[pid] = 0
            self.e.background(self.ride_soon(pid, flights))
        elif kind == "client_web" and data.get("stage") == "ride":
            detail = str(data.get("detail") or "")
            log.info("RIDE player %s: %s", pid, detail)
            text = ride_chat(detail)
            if text and self.home is not None and self.home.riding(pid):
                text = text.replace("put in your jet", "taken to the briefing room")
            if text and any(pid in r.riders and not r.riders[pid].dropped for r in self.rides.values()):
                self.e.background(self.reply(pid, text, Precedence.FLASH, Station.CREW))
        elif kind == "player_slot":
            slot = str(data.get("slot") or "")
            self.slot_of[pid] = slot
            for f in flights:   # into a campaign jet from the slot list: its stand-ins go first
                seat = next((s for s, sid in f.slots.items() if sid == slot), None)
                if seat is not None and f.id in self.jets:
                    self.e.background(self.getting_in(f, seat))
            if slot not in ("", "0"):
                for r in self.rides.values():
                    rider = r.riders.get(pid)
                    if rider is not None:
                        rider.dropped = True   # in a jet (theirs or not): off the ride
                        self.e.background(self.e.messages.clear_strip(pid))
        elif kind == "player_disconnect":
            self.slot_of.pop(pid, None)
            self.held.pop(pid, None)
            for r in self.rides.values():
                if pid in r.riders:
                    r.riders[pid].dropped = True

    async def reply(self, pid: int, text: str, precedence: Precedence = Precedence.IMMEDIATE,
                    station: Station = Station.CREW) -> None:
        """To one player (message traffic, item 52): by default the ride's strip."""
        await self.e.messages.send(Message(precedence, station, text, players=(pid,),
                                           key=STRIP if precedence is Precedence.IMMEDIATE else ""))

    def say(self, text: str) -> None:
        """For everyone (a ride start mark's answer: whoever placed it)."""
        self.e.messages.post(Message(Precedence.FLASH, Station.SERVER, text, duration=10))

    async def rpc(self, pid: int, method: str, *args: Any) -> None:
        try:
            await self.e.hooks_call("client_rpc", {"player_id": pid, "method": method, "args": list(args)})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("RIDE %s to player %s failed: %s", method, pid, e)

    # ----- boarding -----

    async def ride_soon(self, pid: int, flights: list[Flight]) -> None:
        """Tell a player's client script their ride is coming, so the map doesn't open by itself first
        (Run 34): they have a seat in a flight here with a ride to come, however far off its Fly is
        (Run 43: committed 10 min before Fly, the map opened as they joined). Held until Fly opens
        and SOON_HOLD_S more; the hotkey still opens it."""
        if self.hellos.get(pid, 0) < SOON_VERSION or not getattr(self.e.settings.server, "ride_to_jet", False):
            return
        wm = self.e.warmap
        ucid = wm.ucids.get(pid) if wm is not None else None
        if not ucid:
            return
        for f in flights:
            # its jets read from the mission, or (Run 68: the client's hello comes first, the map opens
            # 1 s after the player joins blue) slots in the session mission already
            if ((f.id in self.jets or f.slots) and f.state is FlightState.PLANNED and not f.mid_air
                    and f.spawn is not SpawnState.SPAWNED
                    and ucid in f.player_seats.values() and (f.id, ucid) not in self.boarded):
                hold = max(0.0, f.takeoff_time - FLY_OPEN_S - self.st.clock) + SOON_HOLD_S
                log.info("RIDE player %s: a ride is coming (%s): the map stays shut (%.0f s at most)", pid,
                         f.callsign, hold)
                self.held[pid] = f.id
                await self.rpc(pid, "campaignRideSoon", hold)
                return

    async def unhold(self, pid: int) -> None:
        """No ride after all (its flight went to the AI: the save's seat, a mission without its jets):
        the map isn't kept shut for it (client script: opens it if it was waiting to)."""
        if self.held.pop(pid, None) is not None:
            log.info("RIDE player %s: no ride coming after all: the map may open", pid)
            await self.rpc(pid, "campaignRideSoon", 0)

    async def auto_board(self, flights: list[Flight], opens_at: Callable[[Flight], float],
                         tod: Callable[[float], str]) -> None:
        """The briefing room: committed players waiting as blue spectators board their flight's ride
        by themselves once Fly opens (``opens_at``), and are told when it comes before that."""
        if not getattr(self.e.settings.server, "ride_to_jet", False):
            return
        due = [(f, seat, ucid) for f in flights if f.id in self.jets and f.state is FlightState.PLANNED
               and f.spawn is not SpawnState.SPAWNED
               for seat, ucid in sorted(f.player_seats.items())
               if ucid and seat in f.slots and (f.id, ucid) not in self.boarded]
        if not due:
            return
        try:
            res = await self.e.hooks_call("players", {})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("RIDE can't list the players: %s", e)
            return
        by_ucid = {str(p.get("ucid")): p for p in as_list(res) if isinstance(p, dict) and p.get("ucid")}
        for f, seat, ucid in due:
            p = by_ucid.get(ucid)
            if p is None or not isinstance(p.get("id"), int):
                self._wait(ucid, "not connected")
                continue
            pid, slot = p["id"], str(p.get("slot") or "")
            self.slot_of[pid] = slot
            if self.home is not None and self.home.riding(pid):
                self._wait(ucid, "on the ride back from their last flight")
                continue
            if slot not in ("", "0"):   # a jet, or the briefing room (its seats are "4_1"): Fly takes them from there
                self._wait(ucid, f"in a jet or the briefing room (slot {slot})")
                continue
            if p.get("side") != 2:
                self._wait(ucid, f"side {p.get('side')}, not blue")
                continue
            if not self.can_ride(pid):
                self._wait(ucid, "no client script 24")
                continue
            opens = opens_at(f)
            if self.st.clock < opens:
                self._wait(ucid, "Fly isn't open yet")
                if (f.id, ucid) not in self.told:
                    self.told.add((f.id, ucid))
                    await self.reply(pid, f"Your ride to {seat_name(f, seat)} comes at {tod(opens)}, 20 min before "
                                          "take-off. Stay a blue spectator; the map's yours till then.",
                                     Precedence.PRIORITY, Station.OPS)
                continue
            self.boarded.add((f.id, ucid))
            text = self.board(pid, ucid, f, seat)
            self._wait(ucid, "boarded" if text else "the ride had left")
            if text is not None:
                log.info("RIDE player %s boards for %s by themselves", pid, seat_name(f, seat))
                await self.reply(pid, text)

    def _wait(self, ucid: str, why: str) -> None:
        if self.waiting.get(ucid) != why:
            self.waiting[ucid] = why
            log.info("RIDE player %s: %s", ucid, why)

    def comes(self, pid: int, f: Flight, seat: int) -> bool:
        """There's a place on a ride to that seat's jet for this player, once they're out of the room."""
        if f.id not in self.jets or f.spawn is SpawnState.SPAWNED or not self.can_ride(pid):
            return False
        r = self.rides.get(ride_for(f, seat)[0])
        return r is None or (r.boarding and len(r.riders) < len(CHAIRS)
                             and all(x.seat != seat or x.pid == pid for x in r.riders.values()))

    def board(self, pid: int, ucid: str | None, f: Flight, seat: int) -> str | None:
        """Fly with the ride. The reply, or None if this player can't ride now (Fly goes straight in)."""
        if f.id not in self.jets or self.in_a_jet(pid):
            return None
        key, group, seats, label = ride_for(f, seat)
        r = self.rides.get(key)
        if r is not None and not r.boarding:
            return None    # it has left: straight in
        if r is None:
            r = Ride(f.id, group, key=key, seats=seats, label=label)
            self.rides[key] = r
            r.task = asyncio.ensure_future(self.run(r, f))
        mine = next((x for x in r.riders.values() if x.seat == seat), None)
        if mine is not None and mine.pid != pid:
            return None
        if pid in r.riders:
            return f"You're on the ride to {seat_name(f, seat)} already: the Humvee leaves shortly"
        if len(r.riders) >= len(CHAIRS):
            return None
        rider = Rider(pid, ucid, seat, len(r.riders))
        r.riders[pid] = rider
        self.held.pop(pid, None)   # it's here
        if r.spawned:
            self.e.background(self.view(r, rider))
        if r.seats is None:
            return (f"To {seat_name(f, seat)} by Humvee: {CHAIRS[rider.chair]}. It leaves {GATHER_S:.0f} s after "
                    f"the first of {f.callsign} boards, and stops at each of its jets. Your view goes into it now.")
        mates = " and ".join(seat_name(f, s_) for s_ in sorted(r.seats))
        return (f"To {seat_name(f, seat)} by Humvee: {CHAIRS[rider.chair]}, {label} (for {mates}). It leaves "
                f"{GATHER_S:.0f} s after it comes" + (", after the first has left" if min(r.seats) > 1 else "")
                + ". Your view goes into it then.")

    async def view(self, r: Ride, rider: Rider) -> None:
        rider.viewing = True
        await self.rpc(rider.pid, "campaignRide", {"unit": r.unit, "view": "seat", "eye": eye_for(rider.chair),
                                                   "chase": [12, 5], "look": True, "native": True})

    # ----- the ride -----

    async def run(self, r: Ride, f: Flight) -> None:
        try:
            await self._run(r, f)
        except asyncio.CancelledError:
            log.info("RIDE %s cancelled", r.group)
            await self._end(r, "the ride was called off")
            raise
        except (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as e:
            log.warning("RIDE %s failed: %s %s", r.group, type(e).__name__, e)
            await self._end(r, "the ride failed")
            # anyone not dropped yet goes straight in, as Fly does without the ride
            for rider in [x for x in r.riders.values() if not x.dropped]:
                rider.dropped = True
                await self.into_jet(f, rider)
        finally:
            r.boarding = False
            if self.rides.get(r.key) is r:
                del self.rides[r.key]

    async def settle(self, r: Ride) -> None:
        """Wait till the ground bubble has spawned what it will round the base, so the Humvee comes
        after it (the client's F7 search finds the newest unit first)."""
        settling = getattr(getattr(self.e, "ground", None), "settling", None)
        if not callable(settling):
            return
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        waited = False
        while settling() and loop.time() - t0 < SETTLE_MAX_S:
            waited = True
            await asyncio.sleep(SETTLE_POLL_S)
        if waited:
            log.info("RIDE %s: waited %.1f s for the ground bubble%s", r.group, loop.time() - t0,
                     " (gave up)" if settling() else "")
            await asyncio.sleep(NEWEST_GAP_S)

    async def after_first(self, r: Ride) -> None:
        """An element's second Humvee: not till the first has left where they both start, so they
        don't spawn on top of each other."""
        firsts = [o for o in self.rides.values() if o is not r and o.flight_id == r.flight_id
                  and o.seats is not None and r.seats is not None and min(o.seats) < min(r.seats)]
        if not firsts:
            return
        while any(o.boarding for o in firsts):
            await asyncio.sleep(POS_S)
        log.info("RIDE %s: the first ride has left; spawning in %.0f s", r.group, CLEAR_S)
        await asyncio.sleep(CLEAR_S)

    async def _end(self, r: Ride, why: str) -> None:
        for rider in r.riders.values():
            if not rider.dropped:
                await self.rpc(rider.pid, "campaignRideStop", why)
        try:
            await self.e.mission_call("despawn_group", {"group": r.group})
        except (BridgeError, asyncio.TimeoutError):
            pass

    async def _run(self, r: Ride, f: Flight) -> None:
        jets = [j for j in self.jets[f.id] if r.seats is None or j.seat in r.seats]
        await self.after_first(r)
        base = await self.base(f)
        start, beside, way, road = await self.start_for(f, base, jets)
        stop_m = [await self.stop_distance(j) for j in jets]
        legs = plan_ride.plan(base.net, start, [j.pos for j in jets], [j.heading for j in jets], lead=way,
                              stop_m=stop_m, lead_road=road)
        if legs and legs[-1].jet is None:   # off along the road, if there's one by the last stop
            legs[-1] = await road_away(self.road_call(base), base.net, legs[-1], [j.pos for j in jets])
        speed = float(getattr(self.e.settings.server, "ride_kmh", 50.0)) * KMH
        first = legs[0].points
        hdg = math.atan2(first[1].y - first[0].y, first[1].x - first[0].x) if len(first) > 1 else 0.0
        sq = self.st.squadrons.get(f.squadron_id)
        side = sq.side if sq is not None else Side.BLUE
        await self.settle(r)
        await self.e.mission_call("despawn_group", {"group": r.group})
        await self.e.mission_call("spawn_group", {"category": "ground", "country": COUNTRY_FOR_SIDE[side], "group": {
            "name": r.group, "task": "Ground Nothing",
            "units": [{"name": r.unit, "type": VEHICLE, "x": start.x, "y": start.y, "heading": hdg,
                       "skill": "Average", "playerCanDrive": False}],
            "route": {"points": plan_ride.waypoints([start], speed)}}})
        r.spawned = True
        # the route as planned and (as it goes) where the Humvee really went, to replay (tools/replay_ride.py)
        r.debug = {
                "airbase": self.airbase(f), "start": [start.x, start.y],
                "lead": [[p.x, p.y] for p in way] if way else None, "lead_road": road,
                "jets": [[j.pos.x, j.pos.y, j.heading] for j in jets], "stop_m": stop_m, "paving": base.paving,
                "legs": [{"jet": leg.jet, "points": [[p.x, p.y] for p in leg.points],
                          "road_from": [leg.road_from.x, leg.road_from.y] if leg.road_from else None,
                          "waypoints": plan_ride.waypoints(leg.points, speed, leg.road_end, leg.road_from)}
                         for leg in legs], "track": []}
        save_debug(r)
        total = sum(leg.length for leg in legs)
        log.info("RIDE %s at %s: %d legs, %.0f m: %s", r.group, beside, len(legs), total,
                 ", ".join(f"{jets[leg.jet].unit if leg.jet is not None else 'off'} {leg.length:.0f} m" for leg in legs))
        loop = asyncio.get_running_loop()
        await self.announce(r, f"{r.label}: waiting for pilots to embark ({GATHER_S:.0f} s).")
        await asyncio.sleep(SPAWN_WAIT_S)
        until = loop.time() + GATHER_S
        while loop.time() < until:
            for rider in list(r.riders.values()):
                if not rider.viewing and not rider.dropped:
                    await self.view(r, rider)
            await self.send_pos(r)
            await asyncio.sleep(POS_S)
        r.boarding = False
        order = [jets[leg.jet] for leg in legs if leg.jet is not None]
        names = [self.stop_name(r, f, j) for j in order]
        await self.announce(r, f"{r.label}: ferrying {len(order)} pilot{'s' if len(order) != 1 else ''}, "
                            f"stopping at " + ", then ".join(names) + f". {total * FT:.0f} ft, about "
                            f"{max(1, round(total / speed / 60))} min.")
        stop_no = 0
        for leg in legs:
            what = jets[leg.jet].unit if leg.jet is not None else "away"
            if leg.jet is not None:
                after = names[stop_no + 1] if stop_no + 1 < len(names) else None
                await self.announce(r, f"{r.label}: en route to {names[stop_no]}. "
                                    + (f"Next: {after}." if after else "The last stop."))
                stop_no += 1
            else:
                await self.announce(r, f"{r.label}: all pilots dropped off; the Humvee heads off.")
            await self.retry("set_route", {"group": r.group,
                                           "points": plan_ride.waypoints(leg.points, speed, leg.road_end, leg.road_from)})
            if not await self.drive_leg(r, leg, what, speed):
                break
            if leg.jet is not None:
                await self.at_jet(r, f, jets[leg.jet])
        await self.e.mission_call("despawn_group", {"group": r.group})
        log.info("RIDE %s done", r.group)

    def name_of(self, ucid: str | None) -> str:
        wm = self.e.warmap
        return (wm.pilots.get(ucid) if wm is not None and ucid else None) or "a player"

    def stop_name(self, r: Ride, f: Flight, j: RideJet) -> str:
        """``Colt 4-1 (Wrycu)``: who's for that jet: its rider, the player whose seat it is, or AI."""
        rider = next((x for x in r.riders.values() if x.seat == j.seat), None)
        if rider is not None:
            who = self.name_of(rider.ucid)
        elif f.player_seats.get(j.seat):
            who = self.name_of(f.player_seats[j.seat]) + ", not aboard"
        else:
            who = "AI"
        return f"{j.unit} ({who})"

    async def announce(self, r: Ride, text: str) -> None:
        """The ride's progress, naming each pilot (asked after Run 34): its riders' strip (item 52;
        the chat for older client scripts)."""
        log.info("RIDE %s", text)
        riders = tuple(x.pid for x in r.riders.values() if not x.dropped)
        if riders:
            await self.e.messages.send(Message(Precedence.IMMEDIATE, Station.CREW, text, players=riders, key=STRIP))

    async def stop_distance(self, j: RideJet) -> float:
        """How far ahead of the jet to stop: out past its shelter's mouth if it's in one."""
        try:
            res = await self.e.mission_call("query", {"what": "footprints", "center": {"x": j.pos.x, "y": j.pos.y},
                                                      "radius": SHELTER_LOOK_M, "scenery_only": True})
            obs = plan_ride.footprints((o for o in as_list((res or {}).get("found")) if isinstance(o, dict)),
                                       self.boxes)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("RIDE footprints round %s failed: %s", j.unit, e)
            return plan_ride.STOP_M
        m = plan_ride.out_of_shelter(j.pos, j.heading, obs)
        if m > plan_ride.STOP_M:
            shelter = next((o.type for o in obs if o.distance(j.pos) == 0.0), "?")
            log.info("RIDE %s is in a shelter (%s): stopping %.0f m ahead of it", j.unit, shelter, m)
        return m

    async def scenery_round(self, j: RideJet) -> list[plan_ride.Footprint]:
        """The buildings round a jet's stand."""
        try:
            res = await self.e.mission_call("query", {"what": "footprints", "center": {"x": j.pos.x, "y": j.pos.y},
                                                      "radius": SHELTER_LOOK_M + 60.0, "scenery_only": True})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("RIDE footprints round %s failed: %s", j.unit, e)
            return []
        return plan_ride.footprints((o for o in as_list((res or {}).get("found")) if isinstance(o, dict)), self.boxes)

    async def retry(self, op: str, data: dict[str, Any], tries: int = 4) -> Any:
        """A mission command that must get through: DCS can be slow while it spawns a player's jet
        (Run 30: a timeout there left the Humvee parked)."""
        for n in range(tries):
            try:
                return await asyncio.wait_for(self.e.mission_call(op, data), 10)
            except asyncio.TimeoutError:
                log.info("RIDE %s: no answer in 10 s (try %d of %d)", op, n + 1, tries)
        raise BridgeError(f"{op}: no answer after {tries} tries")

    async def send_pos(self, r: Ride) -> dict[str, Any] | None:
        """The Humvee, also sent to its riders: {} if DCS didn't answer in time, None if it's gone."""
        try:
            g = await asyncio.wait_for(self.e.mission_call("query", {"what": "group", "group": r.group}), 5)
        except asyncio.TimeoutError:
            return {}
        if not isinstance(g, dict) or not g.get("exists") or not as_list(g.get("units")):
            return None
        u = as_list(g["units"])[0]
        r.pos = Pos(float(u["pos"]["x"]), float(u["pos"]["y"]))
        for rider in list(r.riders.values()):
            if not rider.dropped and rider.viewing:
                await self.rpc(rider.pid, "campaignRidePos", {"x": u["pos"]["x"], "y": u["pos"]["y"],
                                                              "alt": u.get("alt"), "hdg": u.get("hdg"),
                                                              "spd": u.get("spd")})
        return u

    async def drive_leg(self, r: Ride, leg: plan_ride.Leg, what: str, speed: float) -> bool:
        """Until the Humvee is at the end of the leg (or stuck for good, or far too long). False if
        it's gone."""
        loop = asyncio.get_running_loop()
        began = last_move = warned = loop.time()
        tracked = began - TRACK_S
        limit = LEG_SLACK * leg.length / max(speed, 0.5) + LEG_SLACK_S
        halted_m = halted_near(leg.length)
        last: Pos | None = None
        while True:
            u = await self.send_pos(r)
            if u == {}:
                await asyncio.sleep(POS_S)
                continue
            if u is None:
                raise BridgeError("the Humvee is gone")
            here = Pos(float(u["pos"]["x"]), float(u["pos"]["y"]))
            now = loop.time()
            if last is None or _dist(here, last) > 0.5:
                last, last_move = here, now
            if r.debug is not None and now - tracked >= TRACK_S:
                tracked = now
                r.debug["track"].append([what, round(now - began, 1), round(here.x, 1), round(here.y, 1)])
            to_go = _dist(here, leg.to)
            if to_go <= ARRIVE_M or (to_go <= halted_m and now - last_move >= HALTED_S):
                log.info("RIDE %s at %s: %.0f m from the stop%s after %.0f s", r.group, what, to_go,
                         "" if to_go <= ARRIVE_M else f" (halted {now - last_move:.0f} s)", now - began)
                save_debug(r)
                return True
            if now - last_move >= STUCK_S and now - warned >= STUCK_S:
                warned = now
                log.warning("RIDE %s stuck %.0f m short of %s at x %.0f y %.0f", r.group, to_go, what, here.x, here.y)
            if now - last_move >= STUCK_GIVE_UP_S or now - began >= limit:
                log.warning("RIDE %s gave up on %s %.0f m short after %.0f s (%s)", r.group, what, to_go, now - began,
                            "stuck" if now - last_move >= STUCK_GIVE_UP_S else f"limit {limit:.0f} s")
                save_debug(r)
                return True
            await asyncio.sleep(POS_S)

    async def at_jet(self, r: Ride, f: Flight, jet: RideJet) -> None:
        """Stopped beside a jet: its rider gets out (into it); otherwise a moment's stop all the same
        (the AI pilot's, or a seat nobody's riding to)."""
        mine = [x for x in r.riders.values() if x.seat == jet.seat and not x.dropped]
        loop = asyncio.get_running_loop()
        until = loop.time() + DROP_S
        if mine:
            await self.announce(r, f"{r.label}: at {jet.unit}, waiting for "
                                + " and ".join(self.name_of(x.ucid) for x in mine) + " to disembark.")
        else:
            who = self.stop_name(r, f, jet).split(" (", 1)[1].rstrip(")")
            await self.announce(r, f"{r.label}: at {jet.unit}, dropping off "
                                + ("the AI pilot." if who == "AI" else f"its pilot ({who})."))
        await asyncio.sleep(PARK_S)
        for rider in mine:
            rider.dropped = True
            await self.e.messages.clear_strip(rider.pid)
            await self.into_jet(f, rider)
        while loop.time() < until:
            if await self.send_pos(r) is None:
                break
            await asyncio.sleep(POS_S)

    async def into_jet(self, f: Flight, rider: Rider) -> None:
        """As Fly without the ride: the stand-in goes, the player into the slot, the cockpit."""
        me = seat_name(f, rider.seat)
        slot = f.slots.get(rider.seat)
        if slot is None:
            await self.rpc(rider.pid, "campaignRideStop", "no jet")
            await self.reply(rider.pid, f"{me} has no jet in this mission", Precedence.FLASH, Station.OPS)
            return
        if any(s == slot for p, s in self.slot_of.items() if p != rider.pid):
            await self.rpc(rider.pid, "campaignRideStop", "taken")
            await self.reply(rider.pid, f"Someone else is in {me}", Precedence.FLASH, Station.OPS)
            return
        await self.getting_in(f, rider.seat)
        await self.clear_stands(f)
        try:
            res = await self.e.hooks_call("force_slot", {"player_id": rider.pid, "side": 2, "slot": slot})
        except (BridgeError, asyncio.TimeoutError) as e:
            res = {"error": str(e)}
        if not (isinstance(res, dict) and res.get("ok")):
            await self.rpc(rider.pid, "campaignRideStop", "force_slot failed")
            await self.reply(rider.pid, f"DCS didn't move you into {me}: pick blue in the slot list first "
                                        f"(spectators are fine), or take {me} there", Precedence.FLASH, Station.OPS)
            jet = next((j for j in self.jets.get(f.id, []) if j.seat == rider.seat), None)
            if jet is not None and f.spawn is not SpawnState.SPAWNED:
                await self.stand_in(jet)
            return
        await asyncio.sleep(ENTER_S)
        await self.rpc(rider.pid, "campaignEnter")
        log.info("RIDE player %s into %s (slot %s)", rider.pid, me, slot)
        self.e.background(self.check_spot(f, rider.seat, rider.pid))
