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
3. **The ride** (campaign/drive.py plans it): on tarmac and roads only, round every building and
   everything parked or placed there, to each jet's nose in turn, nearest first, dropping each rider at
   their own jet (into it, as Fly does) and stopping a moment at the others (the AI pilots); then
   on and away, and removed out of sight. Looked at again before each leg. No clean way: no ride,
   straight into the jets.

Without the client script, or with an older one, Fly works as before.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable

from . import ride as plan_ride
from . import drive, model_boxes, roadnet, scene, taxi_brief, taxinet
from .bridge import BridgeError
from .catalog import COUNTRY_FOR_SIDE
from .messages import STRIP, Message, Precedence, Station
from .model import Flight, FlightState, Pos, Side, SpawnState
from .payloads import UnknownPayload, dcs_payload
from .protocol import as_list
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
TILE_M = 250.0             # the ground's asked for in squares of this
GAP_TILE_M = 100.0         # where taxiways may be joined, in squares of this,
GAP_SAME_M = 15.0          # and two of those this near each other are one
AROUND_M = 600.0           # this far round the jets,
NEAR_M = 250.0             # and this far round the way to a start farther off,
FARTHER = 2                # for so many of those
LAST_COST = 1700.0         # a start by nothing at all is this much worse than a briefing building
SHELTER_LOOK_M = 80.0      # scenery this close to a jet: is it in a shelter?
SPAWN_WAIT_S = 1.0         # the Humvee has to exist before the cameras go to it
CLEAR_S = 15.0             # a flight's second Humvee spawns this long after its first has left the start
SETTLE_MAX_S = 30.0        # the Humvee waits at most this long for the ground bubble round the base,
SETTLE_POLL_S = 0.5        # checked this often,
NEWEST_GAP_S = 2.0         # then this long after: F7 cycles newest first, and in Run 67 the base's 44-man
                           # garrison spawned in the same second, so F7 walked its soldiers, never the Humvee
NEWEST_S = 15.0            # and no ground unit comes into DCS for this long from then: F7 finds the Humvee in 2 to 5 s
PARK_S = 1.5               # parked this long at a jet before its rider goes in
CLEAR_POLL_S = 0.5         # before a player's put in, DCS is asked this often whether the flight's stands are free,
CLEAR_WAIT_S = 3.0         # for this long after their stand-ins and crews go
SPOT_WAIT_S = 30.0         # the player's jet looked for this long after that,
SPOT_FAR_M = 12.0          # and this far from its stand (the next one can be 26 m off), DCS parked it somewhere else
ENTER_S = 0.5              # in the slot this long before the client script enters the cockpit
STRAY_M = 5.0              # the Humvee this far off its line is told the way again from where it is,
STRAY_S = 4.0              # not sooner than this into a leg,
STRAY_AGAIN_S = 12.0       # nor this soon after the last time (each time it starts over: every 4 s it only crept, 2026-12-29),
STRAY_TIMES = 3            # nor more often than this on a leg
JET_M = 12.0               # the Humvee this near the middle of a jet with someone in it is taken away at once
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
    hdg: float | None = None               # and the way it faced (radians)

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
    ground: drive.Ground | None = None     # where a Humvee may drive, as far as it's been asked for (``tiles``)
    tiles: set[tuple[int, int]] = field(default_factory=set)
    paving: list[dict[str, Any]] = field(default_factory=list)   # what DCS said of it, to replay
    buildings: list[dict[str, Any]] | None = None                # those a ride could start at
    gaps: list[tuple[Pos, Pos]] | None = None                    # where its taxiways may go straight on (TaxiNet.gaps)
    joined: bool = False                                         # and they do, where it's paved
    joining: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass
class Route:
    """A ride planned: where from, each leg, and the ground as it was."""
    start: Pos
    beside: str
    legs: list[plan_ride.Leg]
    space: drive.Space


def _dist(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


START_WAIT_S = 60.0         # for DCS to say what's round all of a base's stands
SERVED_PATH = Path("build/cache/ride_stands.json")   # which have a proper start: asked once for each
SERVED_VERSION = 1          # one more when the way's planned otherwise
START_REACH_M = 1500.0      # a building farther off than this isn't looked at for a stand
WAY_DRAW_ID, WAY_DRAW_MAX = 8000, 80   # the Humvees' ways on it: this many lines each
WAY_COLOUR, OFF_COLOUR = [1.0, 0.5, 0.0, 1.0], [0.7, 0.3, 0.9, 1.0]   # to the jets; and off, empty
RIDE_DRAW_ID = 3700         # the saved starts' marks on the F10 map (ghosts use 3900 up)
RIDE_DRAW_MAX = 150
RIDE_DEBUG_PATH = Path("build/rides/last_ride.json")   # the last ride's route as planned, to replay


def halted_near(leg_m: float) -> float:
    """Halted short of a stop counts as there only this near: a third of the leg, at most HALTED_M
    (Run 39: halted 30 m short of the second jet on a 56 m leg counted, and both drops were at the
    first)."""
    return min(HALTED_M, max(ARRIVE_M, leg_m / 3))


def debug_of(airbase: str, base: BaseInfo, way: Route, jets: list[RideJet], speed: float) -> dict[str, Any]:
    """A ride as RIDE_DEBUG_PATH keeps it."""
    return {"airbase": airbase, "start": [way.start.x, way.start.y], "beside": way.beside,
            "jets": [[j.pos.x, j.pos.y, j.heading] for j in jets], "paving": base.paving,
            "placed": [{"type": o.type, "pos": [o.pos.x, o.pos.y], "radius": o.radius,
                        "corners": [[c.x, c.y] for c in o.corners] if o.corners else None} for o in way.space.placed],
            "legs": [{"jet": leg.jet, "points": [[p.x, p.y] for p in leg.points], "waypoints": drive.waypoints(leg.points, speed)}
                     for leg in way.legs], "track": []}


def load_served(path: Path) -> dict[str, dict[str, bool]]:
    try:
        d = json.loads(path.read_text())
        return dict(d["bases"]) if d["version"] == SERVED_VERSION else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def save_served(path: Path, bases: dict[str, dict[str, bool]]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"version": SERVED_VERSION, "bases": bases}))
    except OSError as e:
        log.warning("RIDE the stands with a start aren't kept: %s", e)


def save_debug(r: Ride) -> None:
    """The ride's route and track so far to RIDE_DEBUG_PATH (tools/ride_check.py draws it)."""
    if r.debug is None:
        return
    path = RIDE_DEBUG_PATH.with_name("last_ride_home.json") if r.debug.get("home") else RIDE_DEBUG_PATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(r.debug))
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
        self.served: dict[str, dict[str, bool]] | None = None   # map/airbase -> its stands, and whether a ride has a proper start for them
        self.served_path = SERVED_PATH
        self.ways: dict[str, tuple[int, int]] = {}  # drawn on the F10 map: a ride -> its first line's id, and how many
        where = getattr(engine.settings.server, "dcs_dir", "")
        self.dcs_dir: Path | None = Path(where).expanduser() if where else None    # the DCS install (taxiway files); None: tools' default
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
        roster = self.e.roster
        v = roster.viewers.get(pid) if roster is not None else None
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
        counts instead. ``early``: Fly isn't open yet, so they don't hold the war at real time (Engine.speed_block).
        Not before: in Run 70 the player's slot was a jet DCS never put them in (no
        module), and from the moment the ride let go nobody counted, and the bubbles emptied DCS."""
        roster = self.e.roster
        back = [{"name": f"WAITING {h.ride.group}", "waiting": True, "pos": {"x": h.ride.pos.x, "y": h.ride.pos.y}}
                for h in (self.home.homes.values() if self.home is not None else ()) if h.boarded and h.ride.pos]   # on their way back
        if roster is None or not self.jets:
            return back
        online = {ucid: pid for pid, ucid in roster.ucids.items() if ucid}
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
                out.append({"name": f"WAITING {j.unit}", "waiting": True, "pos": {"x": j.pos.x, "y": j.pos.y},
                            "early": not f.mid_air and self.st.clock < f.takeoff_time - FLY_OPEN_S})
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
        base = self.bases.get(name) or await self._read_base(name, jets)
        if not base.joined:
            await self._join(base)
        ab = (getattr(self.e, "airbases", None) or {}).get(name)       # new with every mission
        if ab is not None and base.net is not None and not ab.get("named"):
            ab["named"] = True
            taxi_brief.name_runways(base.net, ab, float(getattr(getattr(self.e, "scenario", None), "magvar", 0.0) or 0.0))
        return base

    async def _join(self, base: BaseInfo) -> None:
        """The taxiways DCS's file leaves unjoined (TaxiNet.gaps), joined where DCS says it's paved between them. Asked once."""
        async with base.joining:
            if base.joined or base.net is None:
                return
            net = base.net
            tiles: dict[tuple[int, int], list[str]] = {}
            refused: list[tuple[Pos, Pos]] = []
            n = 0
            if base.gaps is None:
                base.gaps = await asyncio.to_thread(net.gaps)
            try:
                for a, b in base.gaps:
                    if any(_dist(a, p) < GAP_SAME_M and _dist(b, q) < GAP_SAME_M or _dist(a, q) < GAP_SAME_M and _dist(b, p) < GAP_SAME_M
                           for p, q in refused) or not net.needs(a, b):
                        continue
                    if await self._paved(a, b, tiles):
                        net.join(a, b)
                        n += 1
                    else:
                        refused.append((a, b))
            except (BridgeError, asyncio.TimeoutError) as e:      # what's joined stays; the rest another time
                log.info("RIDE the taxiways aren't all joined: %s", e)
                return
            base.joined = True
            if n:
                log.info("RIDE %d places joined where the taxiways go straight on and DCS's file doesn't", n)

    async def _paved(self, a: Pos, b: Pos, tiles: dict[tuple[int, int], list[str]]) -> bool:
        """Tarmac all the way from a to b, wide enough for a jet's wheels."""
        d = _dist(a, b)
        ux, uy, size = (b.x - a.x) / d, (b.y - a.y) / d, round(GAP_TILE_M / drive.WIDE)
        for k in range(math.ceil(d / drive.WIDE) + 1):
            m = min(d, k * drive.WIDE)
            for side in (-drive.WIDE, 0.0, drive.WIDE):
                i, j = round((a.x + ux * m - uy * side) / drive.WIDE), round((a.y + uy * m + ux * side) / drive.WIDE)
                t = i // size, j // size
                if t not in tiles:
                    res = await self.e.mission_call("query", {"what": "surface_grid", "x0": t[0] * GAP_TILE_M, "y0": t[1] * GAP_TILE_M,
                                                              "cell": drive.WIDE, "nx": size, "ny": size})
                    tiles[t] = [r for r in as_list((res or {}).get("rows")) if isinstance(r, str)] if isinstance(res, dict) else []
                rows = tiles[t]
                if len(rows) != size or len(rows[i % size]) != size or rows[i % size][j % size] not in (plan_ride.SURFACE_RUNWAY, plan_ride.SURFACE_ROAD):
                    return False
        return True

    async def _read_base(self, name: str, jets: list[RideJet] | None) -> BaseInfo:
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

    # ----- the way (campaign/drive.py) -----

    async def _look(self, base: BaseInfo, x0: float, y0: float, x1: float, y1: float) -> None:
        """DCS's surface types and buildings in a box, what hasn't been asked for yet."""
        if self.boxes is None:
            self.boxes = model_boxes.load(model_boxes.path_for(self.theatre)) if self.theatre else {}
            log.info("RIDE %d scenery model sizes for %s", len(self.boxes), self.theatre or "?")
        if base.ground is None:
            roads = [r.points for r in base.roads.roads.values()] if base.roads is not None else []
            base.ground = await asyncio.to_thread(drive.Ground, base.net, roads)
        j0, j1 = math.floor(y0 / TILE_M), math.floor(y1 / TILE_M)
        n = round(TILE_M / drive.WIDE)
        new = False
        for i in range(math.floor(x0 / TILE_M), math.floor(x1 / TILE_M) + 1):
            row = [j for j in range(j0, j1 + 1) if (i, j) not in base.tiles]
            if not row:
                continue
            at = {"x0": i * TILE_M, "y0": row[0] * TILE_M, "cell": drive.WIDE}
            res = await self.e.mission_call("query", {"what": "surface_grid", **at, "nx": n, "ny": n * (row[-1] - row[0] + 1)})
            rows = [x for x in as_list((res or {}).get("rows")) if isinstance(x, str)]
            if not rows:
                raise BridgeError("DCS gave no surface types")
            base.ground.add_rows(at["x0"], at["y0"], rows)
            base.tiles.update((i, j) for j in range(row[0], row[-1] + 1))
            base.paving.append({**at, "rows": rows})
            new = True
        if not new:
            return
        c = {"x": (x0 + x1) / 2, "y": (y0 + y1) / 2}
        res = await self.e.mission_call("query", {"what": "footprints", "center": c, "limit": 5000, "scenery_only": True,
                                                  "radius": math.hypot(x1 - x0, y1 - y0) / 2 + 50})
        raw = [o for o in as_list((res or {}).get("found")) if isinstance(o, dict)]
        base.paving[-1]["scenery"] = raw
        base.ground.add_buildings(plan_ride.footprints(raw, self.boxes))
        # and what DCS doesn't tell of: walls, fences, containers, parked cars
        if self.dcs_dir is not None and self.theatre:
            m = 20.0
            things = await asyncio.to_thread(scene.near, self.dcs_dir, self.theatre, math.floor(x0 / TILE_M) * TILE_M - m, (math.floor(x1 / TILE_M) + 1) * TILE_M + m,
                                             j0 * TILE_M - m, (j1 + 1) * TILE_M + m)
            if things is None:
                log.warning("RIDE walls, fences and parked cars aren't known here: the Humvee may drive through some")
            else:
                await asyncio.to_thread(base.ground.add_buildings, things)
        log.info("RIDE ground: %d tiles, %d buildings and things known", len(base.tiles), len(base.ground.buildings))

    async def placed(self, base: BaseInfo, jets: list[RideJet], but: Iterable[str] = ()) -> dict[str, plan_ride.Footprint]:
        """What's parked and placed there now, by name: aircraft, vehicles, crew and their kit, camps, wrecks. Not the Humvees,
        nor ``but``. And each of ``jets``, there or not."""
        xs, ys = [t[0] * TILE_M for t in base.tiles], [t[1] * TILE_M for t in base.tiles]
        c = Pos((min(xs) + max(xs) + TILE_M) / 2, (min(ys) + max(ys) + TILE_M) / 2)
        res = await self.e.mission_call("query", {"what": "footprints", "center": {"x": c.x, "y": c.y}, "limit": 4000, "placed_only": True,
                                                  "radius": math.hypot(max(xs) - min(xs) + TILE_M, max(ys) - min(ys) + TILE_M) / 2})
        skip = set(but)
        out: dict[str, plan_ride.Footprint] = {}
        for k, o in enumerate(as_list((res or {}).get("found"))):
            if not isinstance(o, dict) or not isinstance(o.get("pos"), dict):
                continue
            name = str(o.get("name") or f"#{k}")
            if name not in skip and not name.startswith("Ride "):
                out[name] = plan_ride.footprints([o])[0]
        for j in jets:
            out[f"jet {j.unit}"] = drive.jet_outline(j.pos, j.heading)
        for w in self.st.vehicle_wrecks:
            if w.placed:
                out[f"wreck {w.n}"] = drive.jet_outline(w.pos, w.heading) if w.plane else plan_ride.Footprint(w.pos, radius=4.0, type="wreck")
        return out

    async def _start_places(self, airbase: str, base: BaseInfo, c: Pos) -> list[drive.Start]:
        if base.buildings is None:
            res = await self.e.mission_call("query", {"what": "scenery", "center": {"x": c.x, "y": c.y}, "radius": SCENERY_M, "limit": SCENERY_LIMIT,
                                                      "match": list(plan_ride.TOWER_WORDS + plan_ride.BUILDING_WORDS)})
            base.buildings = [o for o in as_list((res or {}).get("found")) if isinstance(o, dict)]
        return drive.starts_from(base.buildings, [c], self.starts.at(self.theatre, airbase))

    async def ground(self, base: BaseInfo, jets: list[RideJet]) -> None:
        """The ground round the jets."""
        await self._look(base, min(j.pos.x for j in jets) - AROUND_M, min(j.pos.y for j in jets) - AROUND_M,
                         max(j.pos.x for j in jets) + AROUND_M, max(j.pos.y for j in jets) + AROUND_M)

    async def with_a_start(self, airbase: str, n: int, *lists: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], ...]:
        """Lists of stands (as the parking query gives them) for a flight of ``n``, without those a ride has no clean way to from a
        briefing or administrative building or a mapped start: some are fenced off from them all (King Abdullah II, 2026-12-29).
        As they were if none has ``n`` left, or it can't be told."""
        every = {int(s["term"]): Pos(float(s["pos"]["x"]), float(s["pos"]["y"])) for x in lists for s in x}
        try:
            good = await asyncio.wait_for(self._with_starts(airbase, every), START_WAIT_S)
        except (BridgeError, asyncio.TimeoutError, OSError, ValueError, KeyError, TypeError) as e:
            log.warning("RIDE which of %s's stands have a start isn't known: %s %s", airbase, type(e).__name__, e)
            return lists
        left = tuple([s for s in x if int(s["term"]) in good] for x in lists)
        return left if any(len(x) >= n for x in left) else lists

    async def _with_starts(self, airbase: str, stands: dict[int, Pos]) -> set[int]:
        if not self.theatre:
            info = await self.e.mission_call("query", {"what": "mission"})
            self.theatre = str((info or {}).get("theatre") or "")
        if self.served is None:
            self.served = load_served(self.served_path)
        marks = " ".join(f"{p.x:.0f},{p.y:.0f}" for p in self.starts.at(self.theatre, airbase))
        known = self.served.setdefault(f"{self.theatre}/{airbase} {marks}".strip(), {})     # another mark: asked again
        new = {t: p for t, p in stands.items() if str(t) not in known}
        if new:
            jets = [RideJet(1, f"stand {t}", None, "", p, 0.0) for t, p in new.items()]
            base = await self.base_at(airbase, jets)
            for j in jets:
                j.heading = (plan_ride.parked_heading(base.net, j.pos) if base.net is not None else None) or 0.0
            c = Pos(sum(j.pos.x for j in jets) / len(jets), sum(j.pos.y for j in jets) / len(jets))
            starts = [s for s in await self._start_places(airbase, base, c) if (s.marked or plan_ride.proper_start(s.what))
                      and any(_dist(s.pos, j.pos) <= START_REACH_M for j in jets)]
            got: set[int] = set()
            if starts:
                at = [j.pos for j in jets] + [s.pos for s in starts]
                await self._look(base, min(p.x for p in at) - NEAR_M, min(p.y for p in at) - NEAR_M,
                                 max(p.x for p in at) + NEAR_M, max(p.y for p in at) + NEAR_M)

                def reached() -> set[int]:
                    to = [drive.Jet(j.pos, j.heading, plan_ride.out_of_shelter(
                        j.pos, j.heading, [b for b in base.ground.buildings if _dist(b.pos, j.pos) < SHELTER_LOOK_M + 40])) for j in jets]
                    return drive.reached(drive.Space(base.ground, (), drive.CLEARS[-1]), to, starts)
                got = await asyncio.to_thread(reached)
            known.update({str(t): k in got for k, t in enumerate(new)})
            save_served(self.served_path, self.served)
            log.info("RIDE %s: %d of %d stands have a ride from a proper building", airbase, sum(known.values()), len(known))
        return {t for t in stands if known[str(t)]}

    async def route(self, airbase: str, base: BaseInfo, jets: list[RideJet], here: Pos | None = None, but: Iterable[str] = (),
                    away: bool = True) -> Route:
        """The way to the jets from ``here``, or from the best start there's a clean way from: on tarmac and roads only, clear of
        everything. drive.NoWay if there's none. If only our own crew's kit or a parked aircraft is in the way, that goes."""
        await self.ground(base, jets)
        c = Pos(sum(j.pos.x for j in jets) / len(jets), sum(j.pos.y for j in jets) / len(jets))
        if here is not None:   # the ground between, too
            await self._look(base, min(here.x, c.x) - NEAR_M, min(here.y, c.y) - NEAR_M, max(here.x, c.x) + NEAR_M, max(here.y, c.y) + NEAR_M)
        starts = await self._start_places(airbase, base, c) if here is None else []
        got = await self._best(base, jets, starts, here, but, away)
        for _ in range(FARTHER):   # a better start may be farther off than the ground asked for so far
            so_far = got.legs[0].length + next((s.cost for s in starts if s.what == got.beside), LAST_COST) if got is not None else math.inf
            far = [s for s in starts if (math.floor(s.pos.x / TILE_M), math.floor(s.pos.y / TILE_M)) not in base.tiles
                   and _dist(s.pos, c) <= (drive.LONGEST_MARKED_M if s.marked else drive.LONGEST_M)
                   and (s.marked and (got is None or got.beside != s.what) or _dist(s.pos, c) + s.cost < so_far)]
            if not far:
                break
            s = min(far, key=lambda s: (not s.marked, _dist(s.pos, c) + s.cost))
            await self._look(base, min(s.pos.x, c.x) - NEAR_M, min(s.pos.y, c.y) - NEAR_M, max(s.pos.x, c.x) + NEAR_M, max(s.pos.y, c.y) + NEAR_M)
            got = await self._best(base, jets, starts, here, but, away) or got
        if got is None:
            raise drive.NoWay("no clean way to the jets on tarmac and roads")
        log.info("RIDE way: from %s, x %.0f y %.0f: %s, %.0f m clear of everything", got.beside or "where it is", got.start.x, got.start.y,
                 " + ".join(f"{leg.length:.0f} m" for leg in got.legs), got.space.clear)
        return got

    async def _best(self, base: BaseInfo, jets: list[RideJet], starts: list[drive.Start], here: Pos | None, but: Iterable[str],
                    away: bool) -> Route | None:
        placed = await self.placed(base, jets, but)
        dressing = getattr(getattr(self.e, "session", None), "dressing", None)
        ours = dressing.movable() if dressing is not None else [set(), set()]
        near = [n for n in base.ground.buildings if any(_dist(n.pos, j.pos) < SHELTER_LOOK_M + 40 for j in jets)]
        to = [drive.Jet(j.pos, j.heading, plan_ride.out_of_shelter(j.pos, j.heading, near)) for j in jets]
        why = ""
        for gone in (set(), ours[0], ours[0] | ours[1]):   # nothing moved; the crews' kit; the parked aircraft too
            there = {n: f for n, f in placed.items() if n not in gone}
            if gone and len(there) == len(placed):
                continue
            for clear in drive.CLEARS:
                space = await asyncio.to_thread(drive.Space, base.ground, there.values(), clear)
                try:
                    p = await asyncio.to_thread(drive.plan, space, to, starts, here, away)
                except drive.NoWay as e:
                    why = str(e)
                    continue
                moved = {n: f for n, f in placed.items() if n in gone}
                hit = {id(f) for leg in p.legs for f in drive.hits(space, leg.points, moved.values())}
                if names := [n for n, f in moved.items() if id(f) in hit]:
                    log.info("RIDE %d of our own things are in the only way, and go: %s", len(names), ", ".join(names[:6]))
                    await dressing.make_way(names)
                return Route(p.start, p.beside, p.legs, space)
        log.info("RIDE no way: %s", why)
        return None

    async def still_clear(self, base: BaseInfo, jets: list[RideJet], leg: plan_ride.Leg, clear: float, but: Iterable[str] = ()) -> bool:
        """Nothing has been parked or put in a leg's way since it was planned."""
        try:
            space = drive.Space(base.ground, (await self.placed(base, jets, but)).values(), clear)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("RIDE can't look what's in the way now: %s", e)
            return True
        bad = drive.faults(space, leg.points)
        if bad:
            log.info("RIDE something's in the way now: %s", "; ".join(bad[:3]))
        return not bad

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

    async def draw_way(self, key: str, side: Side, legs: list[plan_ride.Leg]) -> None:
        """A Humvee's planned way on its side's F10 map (in place of its last); no legs: off it."""
        first, was = self.ways.get(key, (None, 0))
        if first is None:
            if not legs:
                return
            taken = {a for a, _ in self.ways.values()}
            first = next(a for k in range(len(taken) + 1) if (a := WAY_DRAW_ID + k * WAY_DRAW_MAX) not in taken)
        items = [{"id": first + i, "audience": f"coalition:{side.name.lower()}", "shape": "line", "from": {"x": a.x, "y": a.y},
                  "to": {"x": b.x, "y": b.y}, "color": colour}
                 for i, (a, b, colour) in enumerate([(a, b, WAY_COLOUR if leg.jet is not None else OFF_COLOUR) for leg in legs
                                                     for a, b in zip(leg.points, leg.points[1:])][:WAY_DRAW_MAX])]
        self.ways[key] = (first, len(items))
        try:
            if items:
                await self.e.mission_call("draw_batch", {"items": items})
            if was > len(items):
                await self.e.mission_call("undraw", {"ids": [first + i for i in range(len(items), was)]})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("RIDE drawing the way failed: %s", e)
        if not items:
            self.ways.pop(key, None)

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
        DCS yet, the AI seats' too (they spawn with the first player). So does the crew's kit round the
        flight: DCS parks a player's jet somewhere else if there's a cart beside its stand, though it
        calls the stand free (2026-12-29: 2 or more things there, five jets of five elsewhere). The crew's
        back once the jets are in (``check_spot``)."""
        dressing = getattr(getattr(self.e, "session", None), "dressing", None)
        for k in [k for k, c in dressing.crews.items() if c.flight_id == f.id] if dressing is not None else []:
            await dressing.undress(k)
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
        else if they aren't (2026-12-26: a mile from where the Humvee stopped). Its stand-ins and crews have
        gone just now (``getting_in``): wait for DCS to notice."""
        jets = [j for j in self.jets.get(f.id, []) if j.term is not None]
        if not jets or f.spawn is SpawnState.SPAWNED:
            return
        loop = asyncio.get_running_loop()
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
        """Where DCS put the player's jet, against its stand: logged, and the player told if it's elsewhere. Then its crew's back."""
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
            dressing = getattr(getattr(self.e, "session", None), "dressing", None)
            if dressing is not None and f.dcs_group and f.spawn is SpawnState.SPAWNED:
                await dressing.dress_flight(f)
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
                    if f.state in (FlightState.ENROUTE, FlightState.ON_STATION) and any(
                            r.flight_id == fid and self.aboard(r) for r in self.rides.values()):
                        continue    # its first ones are off, others are still on their way to their jets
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
        """Tell a player's client script their ride is coming, so the debrief window doesn't open over it
        (Run 34): they have a seat in a flight here with a ride to come, however far off its Fly is
        (Run 43: committed 10 min before Fly). Held until Fly opens and SOON_HOLD_S more."""
        if self.hellos.get(pid, 0) < SOON_VERSION or not getattr(self.e.settings.server, "ride_to_jet", False):
            return
        roster = self.e.roster
        ucid = roster.ucids.get(pid) if roster is not None else None
        if not ucid:
            return
        for f in flights:
            # its jets read from the mission, or (Run 68: the client's hello comes first, the map opens
            # 1 s after the player joins blue) slots in the session mission already
            if ((f.id in self.jets or f.slots) and f.state is FlightState.PLANNED and not f.mid_air
                    and f.spawn is not SpawnState.SPAWNED
                    and ucid in f.player_seats.values() and (f.id, ucid) not in self.boarded):
                hold = max(0.0, f.takeoff_time - FLY_OPEN_S - self.st.clock) + SOON_HOLD_S
                log.info("RIDE player %s: a ride is coming (%s; %.0f s at most)", pid,
                         f.callsign, hold)
                self.held[pid] = f.id
                await self.rpc(pid, "campaignRideSoon", hold)
                return

    async def unhold(self, pid: int) -> None:
        """No ride after all (its flight went to the AI: the save's seat, a mission without its jets):
        the debrief window isn't held back for it."""
        if self.held.pop(pid, None) is not None:
            log.info("RIDE player %s: no ride coming after all", pid)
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
                                          "take-off. Stay a blue spectator, or type -room for the briefing room.",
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

    @staticmethod
    def aboard(r: Ride) -> list[Rider]:
        """Its riders still on the way."""
        return [x for x in r.riders.values() if not x.dropped]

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
            await self._end(r, "there's no clear way for the Humvee" if isinstance(e, drive.NoWay) else "the ride failed")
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
        hold = getattr(self.e.ground, "hold", None)
        if callable(hold):      # before anything else gets a turn
            hold(NEWEST_S)
        if waited:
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
        await self.draw_way(r.key, Side.BLUE, [])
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
        base, airbase = await self.base(f), self.airbase(f)
        way = await self.route(airbase, base, jets)
        start, beside, legs = way.start, way.beside, way.legs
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
            "route": {"points": drive.waypoints([start], speed)}}})
        r.spawned = True
        # the route as planned and (as it goes) where the Humvee really went, to replay (tools/ride_check.py)
        r.debug = debug_of(airbase, base, way, jets, speed)
        save_debug(r)
        await self.draw_way(r.key, side, legs)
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
        stop_no, todo = 0, list(legs)
        while todo:
            leg = todo.pop(0)
            space = way.space
            if not await self.still_clear(base, jets, leg, way.space.clear):
                if leg.jet is None:
                    break      # everyone's out: it needn't go anywhere
                here = r.pos or leg.points[0]
                left = [jets[x.jet] for x in [leg, *todo] if x.jet is not None]
                way = await self.route(airbase, base, left, here)
                todo = [plan_ride.Leg(x.to, x.points, jets.index(left[x.jet]) if x.jet is not None else None) for x in way.legs]
                order[stop_no:] = [jets[x.jet] for x in todo if x.jet is not None]
                names = [self.stop_name(r, f, j) for j in order]
                await self.draw_way(r.key, side, todo)
                leg = todo.pop(0)
                space = way.space
            what = jets[leg.jet].unit if leg.jet is not None else "away"
            if leg.jet is not None:
                after = names[stop_no + 1] if stop_no + 1 < len(names) else None
                await self.announce(r, f"{r.label}: en route to {names[stop_no]}. "
                                    + (f"Next: {after}." if after else "The last stop."))
                stop_no += 1
            else:
                await self.announce(r, f"{r.label}: all pilots dropped off; the Humvee heads off.")
            if stop_no + (leg.jet is None) > 1 and r.pos is not None and r.hdg is not None:   # from a jet: it may face the wrong way
                turned = await asyncio.to_thread(drive.turn_round, space, r.pos, r.hdg, leg.points)
                if turned is None:
                    log.info("RIDE %s has no room to turn round for %s: it goes no farther", r.group, what)
                    break
                leg = plan_ride.Leg(leg.to, turned, leg.jet)
            await self.retry("set_route", {"group": r.group, "points": drive.waypoints(leg.points, speed)})
            if not await self.drive_leg(r, leg, what, speed, space, [j for j in jets if j.seat in {x.seat for x in r.riders.values() if x.dropped}]):
                break
            if leg.jet is not None:
                await self.at_jet(r, f, jets[leg.jet])
        await self.e.mission_call("despawn_group", {"group": r.group})
        await self.draw_way(r.key, side, [])
        log.info("RIDE %s done", r.group)

    def name_of(self, ucid: str | None) -> str:
        roster = self.e.roster
        return (roster.pilots.get(ucid) if roster is not None and ucid else None) or "a player"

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
        r.hdg = math.radians(float(u["hdg"])) if isinstance(u.get("hdg"), (int, float)) else None
        for rider in list(r.riders.values()):
            if not rider.dropped and rider.viewing:
                await self.rpc(rider.pid, "campaignRidePos", {"x": u["pos"]["x"], "y": u["pos"]["y"],
                                                              "alt": u.get("alt"), "hdg": u.get("hdg"),
                                                              "spd": u.get("spd")})
        return u

    async def drive_leg(self, r: Ride, leg: plan_ride.Leg, what: str, speed: float, space: drive.Space | None = None,
                        taken: Iterable[RideJet] = (), end_ms: float | None = None) -> bool:
        """Until the Humvee is at the end of the leg (or stuck for good, or far too long). False if it mustn't go on: too near one
        of the jets ``taken`` (someone's in them). ``space``: to get back to its line in, clear of everything. ``end_ms``: as slow as
        this at the end."""
        loop = asyncio.get_running_loop()
        began = last_move = warned = loop.time()
        tracked = began - TRACK_S
        limit = LEG_SLACK * leg.length / max(speed, 0.5) + LEG_SLACK_S
        halted_m = halted_near(leg.length)
        last: Pos | None = None
        told, times = began - STRAY_AGAIN_S + STRAY_S, 0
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
            off = plan_ride.off_way(here, leg.points) if len(leg.points) > 1 else 0.0
            if near := [j.unit for j in taken if _dist(here, j.pos) < JET_M]:
                log.warning("RIDE %s is too near %s at x %.0f y %.0f: taken away", r.group, near[0], here.x, here.y)
                save_debug(r)
                return False
            if off > STRAY_M and to_go > ARRIVE_M and now - told >= STRAY_AGAIN_S and times < STRAY_TIMES:
                told, times = now, times + 1
                back = drive.rejoin(here, leg.points) if space is None else await asyncio.to_thread(drive.back_to, space, here, r.hdg, leg.points)
                log.info("RIDE %s is %.0f m off its line at x %.0f y %.0f: %s", r.group, off, here.x, here.y,
                         "back to it" if back else "no clear way back to it: left to it")
                if back:
                    await self.retry("set_route", {"group": r.group, "points": drive.waypoints(back, speed, end_ms)})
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
