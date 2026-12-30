"""World-state data model for the dynamic campaign.

Principles:
- Aggregated state is the source of truth; DCS spawns are a temporary projection of it.
- Stable internal IDs everywhere; DCS names are only a lookup while something is spawned.
- The theater is a graph of objectives joined by links; movement, supply and the front line derive from it.
- Static theater definition is kept apart from the dynamic campaign state.
- DCS only reports events; the engine applies them to the state.
"""
from __future__ import annotations

from dataclasses import InitVar, dataclass, field
from enum import Enum, auto


# ---------- primitives ----------

@dataclass(frozen=True)
class Pos:
    x: float  # DCS map coords (metres); convert to lat/lon only for the UI
    y: float


class Side(Enum):
    BLUE = auto()
    RED = auto()
    NEUTRAL = auto()


class SpawnState(Enum):
    AGGREGATED = auto()  # exists only as data
    SPAWNED = auto()     # currently has a live DCS group


# ---------- static theater (authored once, read-only at runtime) ----------

class ObjectiveType(Enum):
    AIRBASE = auto()
    FARP = auto()
    PORT = auto()
    BRIDGE = auto()
    FACTORY = auto()
    POWER_PLANT = auto()
    SUBSTATION = auto()
    FUEL_DEPOT = auto()
    DAM = auto()
    REFINERY = auto()
    DEPOT = auto()
    RADAR = auto()
    CITY = auto()
    ROAD_JUNCTION = auto()
    BORDER = auto()


@dataclass
class Feature:
    """A destroyable piece of an objective: runway, bridge span, hangar, tank farm."""
    id: str
    dcs_ref: str  # static object name or scenery object id
    value: float  # contribution to the objective's function; weights per objective sum to 1


@dataclass
class ObjectiveDef:
    id: str
    name: str
    type: ObjectiveType
    pos: Pos
    features: list[Feature]
    priority: int  # base strategic value
    dcs_airbase: str | None = None
    # For an objective off the road network (infrastructure): the town, airbase or military site
    # whose area it's in, so it changes hands with it.
    area_of: str | None = None
    country: str | None = None   # from the map's borders (Natural Earth), e.g. "Syria", "Turkey"


@dataclass
class Link:
    a: str  # objective id
    b: str  # objective id
    kind: str  # "road" | "rail" | "sea"
    via: list[str] = field(default_factory=list)  # bridge objective ids this link depends on
    route: list[Pos] = field(default_factory=list)  # DCS road route from a to b (simplified), if any
    length_m: float = 0.0                           # along the route (straight line if none)


@dataclass
class Theater:
    map: str  # "Caucasus", "Syria", ...
    objectives: dict[str, ObjectiveDef]
    links: list[Link]


# ---------- dynamic campaign state ----------

STORES_WEIGHT = 0.6   # a base's fuel (or ammunition) all gone: its sorties x (1 - this)


@dataclass
class ObjectiveState:
    id: str
    owner: Side
    feature_damage: dict[str, float] = field(default_factory=dict)  # feature id -> 0.0 ok .. 1.0 destroyed
    repair_rate: float = 0.0  # per hour, scaled by supply
    # An airbase's stores (its works' fuel farm and ammunition dump: campaign/base_works.py):
    # "fuel", "ammo" -> the share destroyed, 0 to 1, restocked by the hour (air_war.STORES_RESTOCK_H).
    stores: dict[str, float] = field(default_factory=dict)
    # Its works' statics destroyed (DCS names): laid as wrecks while the stores are short.
    wrecks: list[str] = field(default_factory=list)

    def function(self, d: ObjectiveDef) -> float:
        """0..1 operational capacity, e.g. runway availability or factory output."""
        return 1.0 - sum(f.value * self.feature_damage.get(f.id, 0.0) for f in d.features)

    def supplies(self) -> float:
        """How far its stores allow its squadrons' sorties: 1 full, down to 0.16 with no fuel and
        no ammunition left."""
        return (1 - STORES_WEIGHT * self.stores.get("fuel", 0.0)) * (1 - STORES_WEIGHT * self.stores.get("ammo", 0.0))


@dataclass
class Warehouse:
    """Mirrors the DCS warehouse at an airbase; drives dynamic spawn availability."""
    aircraft: dict[str, int] = field(default_factory=dict)  # DCS type name -> count
    weapons: dict[str, int] = field(default_factory=dict)   # DCS weapon type -> count
    fuel_t: float = 0.0


TURNAROUND_S = 2 * 3600.0   # an aircraft back from a sortie is ready to fly again this long after it lands
# Damage (``Airframe.damage``, 0 to 1) an aircraft brings home: under MINOR_DAMAGE it's only turned
# round; from it, repaired for REPAIR_S_PER_DAMAGE x its damage (on top of the turnaround); from
# WRITE_OFF, written off.
MINOR_DAMAGE = 0.05
REPAIR_S_PER_DAMAGE = 48 * 3600.0   # half damaged: a day
WRITE_OFF = 0.75


class AirframeState(Enum):
    READY = auto()     # on the base, ready to fly (perhaps held for a planned flight: ``Flight.airframes``)
    TURNING = auto()   # back from a sortie, being turned round (refuelled, rearmed, checked) until ``ready_at``
    DAMAGED = auto()   # on the base, being repaired until ``ready_at``
    FLYING = auto()    # out with a flight (``Flight.airframes``)
    LOST = auto()      # shot down, destroyed on the ground, or written off: kept for the record


@dataclass
class Airframe:
    """One of a squadron's aircraft: the same one from sortie to sortie, by its number."""
    n: int                           # its number in the squadron, never reused; its tail is ``Squadron.tail``
    state: AirframeState = AirframeState.READY
    ready_at: float | None = None    # TURNING, DAMAGED: the campaign time it's ready again
    damage: float = 0.0              # 0 (none) to 1: taken on a sortie, until it's repaired
    # Where it's parked (DCS airbase, spot) while it stays on the ground: parked there again next
    # mission. Forgotten when it leaves (or is lost): the spot is anyone's then.
    stand: tuple[str, int] | None = None


ON_BASE = (AirframeState.READY, AirframeState.TURNING, AirframeState.DAMAGED)


@dataclass
class Squadron:
    """A squadron and its aircraft (``airframes``). The counts (``aircraft_ready`` and the rest) are
    views of the airframes; ``aircraft`` and ``damaged`` only make the first ones."""
    id: str
    side: Side
    name: str
    aircraft_type: str
    base_id: str  # objective id
    roles: set[str]  # {"CAP", "SEAD", "STRIKE", "CAS", ...}
    aircraft: InitVar[int] = 0     # a new squadron: this many ready airframes...
    damaged: InitVar[int] = 0      # ...and this many damaged
    pilots: int = 0
    player_flyable: bool = False
    airframes: list[Airframe] = field(default_factory=list)
    strength: int = 0              # its full strength: its aircraft at the start (replacements fill it up to this)
    # Tails are this and the airframe's number (two digits): "1" and 7 make "107", the DCS board
    # number. Given per side by ``CampaignState.number_squadrons`` (squadron 1, 2, ...).
    tail_prefix: str = ""
    # Its runway cratered (campaign/basing.py): the airbase it's ferrying to, the one it goes home to
    # once that's repaired, and that it can't take off (said once).
    moving_to: str = ""
    home_id: str = ""
    grounded: bool = False

    def __post_init__(self, aircraft: int, damaged: int) -> None:
        if not self.airframes:
            for _ in range(aircraft):
                self.add_airframe()
            for _ in range(damaged):
                self.add_airframe(AirframeState.DAMAGED).damage = 0.3
        if not self.strength:
            self.strength = self.alive()

    @staticmethod
    def from_save(data: dict) -> dict:
        """An older save's squadron (counts, not airframes): its airframes."""
        if "airframes" not in data:
            frames = [{"n": 0, "state": "READY"} for _ in range(int(data.get("aircraft_ready", 0)))]
            frames += [{"n": 0, "state": "TURNING", "ready_at": float(t)} for t in data.get("aircraft_turning", [])]
            frames += [{"n": 0, "state": "DAMAGED"} for _ in range(int(data.get("aircraft_damaged", 0)))]
            for i, a in enumerate(frames, 1):
                a["n"] = i
            data = dict(data, airframes=frames)
        return data

    # ----- the airframes -----

    def tail(self, n: int) -> str:
        """Airframe ``n``'s tail (its DCS board number): the squadron's prefix and two digits."""
        return f"{self.tail_prefix}{(n - 1) % 99 + 1:02d}"

    def airframe(self, n: int) -> Airframe | None:
        return next((a for a in self.airframes if a.n == n), None)

    def add_airframe(self, state: AirframeState = AirframeState.READY, ready_at: float | None = None) -> Airframe:
        a = Airframe(max((a.n for a in self.airframes), default=0) + 1, state, ready_at)
        self.airframes.append(a)
        return a

    def _in(self, *states: AirframeState) -> list[Airframe]:
        return [a for a in self.airframes if a.state in states]

    @property
    def aircraft_ready(self) -> int:
        return len(self._in(AirframeState.READY))

    @property
    def aircraft_damaged(self) -> int:
        return len(self._in(AirframeState.DAMAGED))

    @property
    def aircraft_turning(self) -> list[Airframe]:
        """Back from a sortie, being turned round (``TURNAROUND_S``): on the base, not ready to fly."""
        return self._in(AirframeState.TURNING)

    def in_repair(self, now: float) -> str:
        """The damaged airframes, for people: "104 (5 h), 107 (1 d)": tail and time to ready."""
        def left(a: Airframe) -> str:
            at = a.ready_at if a.ready_at is not None else now + max(a.damage, MINOR_DAMAGE) * REPAIR_S_PER_DAMAGE
            h = max(0.0, at - now) / 3600
            return f"{h / 24:.0f} d" if h >= 36 else f"{max(1, round(h))} h"
        return ", ".join(f"{self.tail(a.n)} ({left(a)})" for a in sorted(self._in(AirframeState.DAMAGED),
                                                                         key=lambda a: a.ready_at or now))

    def alive(self) -> int:
        """Its aircraft, at home or flying: all but the lost."""
        return sum(1 for a in self.airframes if a.state is not AirframeState.LOST)

    def on_base(self) -> int:
        """Aircraft on the base: ready, being turned round, or damaged."""
        return len(self._in(*ON_BASE))

    def take(self, k: int, held: set[int] = frozenset(), prefer: list[int] = ()) -> list[int]:
        """``k`` ready airframes go flying (fewer if there aren't): those in ``prefer`` that are ready
        first, then ones not ``held`` (for other planned flights), then any; their numbers."""
        ready = self._in(AirframeState.READY)
        order = ([a for n in prefer for a in ready if a.n == n]
                 + [a for a in ready if a.n not in prefer and a.n not in held]
                 + [a for a in ready if a.n not in prefer and a.n in held])
        out = order[:max(0, k)]
        for a in out:
            a.state, a.ready_at, a.stand = AirframeState.FLYING, None, None
        return [a.n for a in out]

    def hold(self, k: int, held: set[int] = frozenset(), prefer: list[int] = ()) -> list[int]:
        """``k`` ready airframes for a planned flight (its jets in the session mission), as ``take``
        picks them, still ready: their numbers."""
        ready = self._in(AirframeState.READY)
        order = ([a for n in prefer for a in ready if a.n == n]
                 + [a for a in ready if a.n not in prefer and a.n not in held])
        return [a.n for a in order[:max(0, k)]]

    def home(self, ns: list[int], now: float) -> None:
        """Airframes ``ns`` back from a sortie at ``now``: turned round (``TURNAROUND_S``), repaired
        for their damage as well, or written off."""
        for n in ns:
            a = self.airframe(n)
            if a is None or a.state is AirframeState.LOST:
                continue
            if a.damage >= WRITE_OFF:
                a.state, a.ready_at = AirframeState.LOST, None
            elif a.damage >= MINOR_DAMAGE:
                a.state, a.ready_at = AirframeState.DAMAGED, now + TURNAROUND_S + a.damage * REPAIR_S_PER_DAMAGE
            else:
                a.state, a.ready_at = AirframeState.TURNING, now + TURNAROUND_S

    def hurt(self, n: int, damage: float) -> None:
        """Airframe ``n`` took ``damage`` (0 to 1) on its sortie; the worst counts."""
        a = self.airframe(n)
        if a is not None:
            a.damage = max(a.damage, min(1.0, max(0.0, damage)))

    def back(self, ns: list[int]) -> None:
        """Airframes ``ns`` never flew (the flight didn't get airborne): ready."""
        for n in ns:
            a = self.airframe(n)
            if a is not None and a.state is not AirframeState.LOST:
                a.state, a.ready_at = AirframeState.READY, None

    def lose(self, ns: list[int]) -> None:
        for n in ns:
            a = self.airframe(n)
            if a is not None:
                a.state, a.ready_at, a.stand = AirframeState.LOST, None, None

    def turned(self, now: float) -> int:
        """The airframes turned round or repaired by ``now`` are ready; how many. (A damaged one
        without a time, from a scenario or an older save, gets one by its damage.)"""
        for a in self._in(AirframeState.DAMAGED):
            if a.ready_at is None:
                a.ready_at = now + max(a.damage, MINOR_DAMAGE) * REPAIR_S_PER_DAMAGE
        due = [a for a in self._in(AirframeState.TURNING, AirframeState.DAMAGED)
               if a.ready_at is None or a.ready_at <= now]
        for a in due:
            a.state, a.ready_at, a.damage = AirframeState.READY, None, 0.0
        return len(due)

    def parked(self) -> list[Airframe]:
        """The airframes on the base, in the order a strike finds them: ready ones (in the open),
        then turning, then damaged (in the hangars)."""
        return self._in(AirframeState.READY) + self._in(AirframeState.TURNING) + self._in(AirframeState.DAMAGED)

    def lose_on_base(self, k: int) -> list[int]:
        """``k`` aircraft on the base destroyed (``parked`` order); their numbers."""
        out = [a.n for a in self.parked()[:max(0, k)]]
        self.lose(out)
        return out

    def damage_on_base(self, n: int, damage: float, now: float) -> None:
        """Airframe ``n``, on the base, damaged: repaired for it (written off past WRITE_OFF)."""
        a = self.airframe(n)
        if a is None or a.state not in ON_BASE:
            return
        a.damage = min(1.0, a.damage + damage)
        if a.damage >= WRITE_OFF:
            a.state, a.ready_at = AirframeState.LOST, None
        else:
            a.state = AirframeState.DAMAGED
            a.ready_at = max(a.ready_at or now, now + a.damage * REPAIR_S_PER_DAMAGE)


class FlightState(Enum):
    PLANNED = auto()
    TAXI = auto()
    ENROUTE = auto()
    ON_STATION = auto()
    EGRESS = auto()
    LANDED = auto()
    LOST = auto()


OUT = (FlightState.TAXI, FlightState.ENROUTE, FlightState.ON_STATION, FlightState.EGRESS)   # on a sortie


class StartMode(Enum):
    AIR = auto()        # spawned airborne at its first waypoint (or where it was aggregated)
    RUNWAY = auto()     # on the runway, engines running
    RAMP_HOT = auto()   # parked, engines running
    RAMP_COLD = auto()  # parked, cold; may be held uncontrolled until told to start


@dataclass
class Waypoint:
    pos: Pos
    alt_m: float
    tot: float | None = None   # campaign seconds
    # What the flight does here; see campaign/flight_spawn.py for the supported actions:
    # None (fly through), "ORBIT", "CAS", "SEAD", "DEAD", "BOMB", "EXIT" (leave the map), "LAND".
    action: str | None = None
    params: dict = field(default_factory=dict)  # per action, e.g. {"duration_s": 1200, "radius_m": 9000}
    # True airspeed on the leg to this point (m/s), e.g. slow for a CAS stack or fast for an ingress.
    # None: the flight's cruise speed (see campaign.catalog.flight_cruise_ms).
    speed_ms: float | None = None


@dataclass
class Resume:
    """A players' flight DCS stopped under (a crash): committed again, waiting for them in the next mission."""
    by: float                          # campaign time its players must be back in by; then the AI flies it
    state: FlightState | None = None   # what it was doing in the air, where the flight's ``pos`` says; None: still on the ground


@dataclass
class Flight:
    id: str
    package_id: str
    squadron_id: str
    callsign: str
    mission: str  # "BARCAP", "SEAD", "STRIKE", ...
    aircraft: int
    loadout: str
    waypoints: list[Waypoint]
    takeoff_time: float
    state: FlightState = FlightState.PLANNED
    start: StartMode = StartMode.AIR
    # Offered to players first; if unclaimed at the claim deadline, AI flies it or it is cancelled.
    player_preferred: bool = False
    pos: Pos | None = None  # abstract position while aggregated
    # Last known airborne state, used to respawn the flight where it was aggregated.
    alt_m: float | None = None
    hdg: float | None = None   # degrees true
    speed_ms: float | None = None
    fuel: float = 1.0          # internal fuel fraction of the emptiest aircraft
    next_wp: int = 0           # index into waypoints of the next one to fly to
    # Campaign clock time an ORBIT at waypoints[next_wp] ends, once the flight is there.
    hold_until: float | None = None
    spawn: SpawnState = SpawnState.AGGREGATED
    dcs_group: str | None = None
    player_seats: dict[int, str | None] = field(default_factory=dict)  # seat -> pilot id
    # DCS flight number (1-89): its callsign and board numbers (campaign.flight_spawn.unit_identity),
    # given when it's planned, so the plan, the map and its units in DCS all say "Uzi 4". 0: none yet.
    number: int = 0
    # Committed by its lead (campaign/session.py): the session mission has its Client group, and
    # the AI doesn't fly it unless nobody gets in by the deadline.
    committed: bool = False
    client_group: str | None = None    # the DCS group name of its Client group in the session mission
    slots: dict[int, str] = field(default_factory=dict)   # player seat -> DCS slot id (Client units only)
    # Its squadron's airframes (``Airframe.n``), in seat order: held when its jets go in the session
    # mission, taken when it takes off; the ones still with it after that (``aircraft`` of them).
    airframes: list[int] = field(default_factory=list)
    # A tanker flight (campaign/support.py) of its kind on its way out, the one it can refuel from.
    tanker: str = ""
    # A player flight grown past its planned size for its players (campaign/seats.py): that size,
    # what it shrinks back to as they leave. 0: not grown.
    planned_size: int = 0
    # Its stores as its lead changed them in the briefing room (station -> DCS store id), for all its jets; None: ``loadout``
    # as planned. The AI flies the planned one (campaign/air.py).
    pylons: dict[str, str] | None = None
    # Its radio frequency, MHz (campaign/comms.py; blue only). 0: none yet.
    freq_mhz: float = 0.0
    # What it attacks, when that isn't its package's target: the other strike flights of a shared package
    # (campaign/planner.py). "": the package's (``CampaignState.target_id``).
    target_id: str = ""
    # DCS stopped with players in its jets: it's PLANNED and committed again until they're back (server.py ``interrupted``).
    resume: Resume | None = None

    @property
    def mid_air(self) -> bool:
        """Waiting for its players to be put back in the air, not at its base."""
        return self.resume is not None and self.resume.state is not None


@dataclass
class Package:
    id: str
    side: Side
    target_id: str  # objective id or ground unit id
    tot: float
    flight_ids: list[str]
    freq_mhz: float = 0.0   # its radio frequency, MHz (campaign/comms.py; blue only). 0: none yet


@dataclass
class AirGoal:
    """What a side's strikes are working towards for days (campaign/air_goals.py)."""
    kind: str                 # "airbase", "supply", "industry"
    targets: list[str]        # objective ids; the first gives it its name
    text: str                 # "Shut down An Nasiriyah airbase"
    since: float              # campaign clock
    held_s: float = 0.0       # how long it's been done, as the side believes
    seen_at: float = 0.0      # when that was last looked at
    strike_at: float = 0.0    # the last time a strike was planned for it (``since`` at first)


@dataclass
class ATO:
    side: Side
    cycle_start: float
    package_ids: list[str]


class GroundRole(Enum):
    ARMOR = auto()
    MECH = auto()
    INFANTRY = auto()
    ARTILLERY = auto()
    SAM = auto()
    AAA = auto()
    SUPPLY = auto()
    HQ = auto()
    GARRISON = auto()   # local troops holding a town or airbase; never moves (campaign/ground_war.py)


class GroundOrder(Enum):
    HOLD = auto()
    DEFEND = auto()
    ATTACK = auto()
    MOVE = auto()
    RESERVE = auto()
    RETREAT = auto()


@dataclass
class GroundUnit:
    """Battalion-level formation. Composition is the source of truth."""
    id: str
    side: Side
    name: str
    role: GroundRole
    composition: dict[str, int]  # DCS unit type -> count
    pos: Pos
    location_id: str | None  # objective it occupies, if any
    order: GroundOrder
    order_target: str | None = None
    route: list[str] = field(default_factory=list)  # objective ids along links
    supply: float = 1.0  # 0..1: fuel, ammo, food
    morale: float = 1.0  # 0..1
    spawn: SpawnState = SpawnState.AGGREGATED
    dcs_group: str | None = None
    sited: bool = False  # spots found in DCS (see spawner.py: siting)
    spots: list[Pos] = field(default_factory=list)  # each vehicle's spot: clear of buildings, water, runways
    # Ground war (campaign/ground_war.py). Moving: ``route`` is the objectives still to reach,
    # ``leg_from`` the one the current leg started from and ``leg_m`` how far along it it is.
    leg_from: str | None = None
    leg_m: float = 0.0
    battle: str | None = None    # objective it is attacking or defending
    rest_until: float = 0.0      # campaign time it is ready to attack again
    full: int = 0                # vehicles at full strength (0: not yet known)
    # What it had at full strength (DCS type -> count): new vehicles (campaign/ground_war.py,
    # replacements) make up the types it's short of. Empty: not known (an older save's worn formation).
    full_composition: dict[str, int] = field(default_factory=dict)
    post: Pos | None = None      # where it defends, on the edge of its objective facing the threat
    ring_m: float = 0.0          # garrison: its strongpoints are on a ring this far out (the town's edge)
    # An airbase garrison's posts in its base's works (campaign/base_works.py, item 43): DCS type ->
    # where its vehicles of that type stand, in turn; the rest stand as before (``spots``).
    posts: dict[str, list[Pos]] = field(default_factory=dict)
    # A supply column (role SUPPLY, campaign/ground_war.py ``_convoys``, item 44): the formation
    # it's taking supply to, and how much (of that formation's supply, 0 to 1), less what's lost.
    convoy_for: str | None = None
    load: float = 0.0
    # A garrison's light flak and MANPADS while its place is at the front (campaign/front_ad.py): what of its
    # composition they are, when they were last made up to strength (0: none), and how many of those types it had before.
    kit: dict[str, int] = field(default_factory=dict)
    kit_at: float = 0.0
    kit_base: dict[str, int] = field(default_factory=dict)


@dataclass
class Battle:
    """A fight for an objective (campaign/ground_war.py)."""
    at: str            # objective id
    attacker: Side
    started: float     # campaign time
    hours: int = 0
    origin: dict[str, str] = field(default_factory=dict)  # attacking unit id -> objective it came from


@dataclass
class SideState:
    side: Side
    target_weights: dict[str, float]  # commander priorities feeding the ATO planner
    supply_pool: float = 0.0  # produced by factories, consumed by units
    # New aircraft a day for the side's squadrons (campaign/replacements.py), and what's built up
    # towards the next one.
    aircraft_per_day: float = 0.0
    aircraft_due: float = 0.0
    # New vehicles a day for its worn formations (campaign/ground_war.py, replacements), and what's
    # built up towards the next one.
    vehicles_per_day: float = 0.0
    vehicles_due: float = 0.0
    reinforcements: list[GroundUnit] = field(default_factory=list)  # arrive over time
    # Each support track's radio frequency, MHz (campaign/comms.py; blue only), by ``Track.key``.
    support_freqs: dict[str, float] = field(default_factory=dict)
    # Its troops' in each battle, by the objective's id: while there's one, or a CAS flight going there.
    battle_freqs: dict[str, float] = field(default_factory=dict)


@dataclass
class Pilot:
    id: str  # player UCID, for MP persistence
    name: str
    squadron_id: str
    status: str = "ACTIVE"  # "ACTIVE" | "MIA" | "POW" | "KIA"
    sorties: int = 0
    kills: dict[str, int] = field(default_factory=dict)


# ---------- events (the only input from DCS) ----------

@dataclass
class Event:
    t: float
    kind: str  # "unit_killed", "feature_hit", "takeoff", "landed", "ejected", ...
    data: dict


# ---------- root ----------

@dataclass
class VehicleWreck:
    """A vehicle destroyed in DCS, or an aircraft on the ground, its wreck still there (campaign/wrecks.py)."""
    n: int
    type: str
    side: Side
    pos: Pos
    heading: float          # radians, as DCS's statics
    until: float            # campaign time it's cleared away
    run: str = ""           # the DCS mission it died in, which has DCS's own wreck
    plane: bool = False
    # An aircraft lost in a strike outside DCS: at this DCS airbase, on this spot if it had one. ``pos`` is
    # the airbase's until a player's near and it gets a spot (``placed``).
    airbase: str = ""
    term: int | None = None
    placed: bool = True


@dataclass
class CampaignState:
    theater_map: str
    clock: float  # campaign seconds since start
    sides: dict[Side, SideState]
    objectives: dict[str, ObjectiveState] = field(default_factory=dict)
    warehouses: dict[str, Warehouse] = field(default_factory=dict)  # keyed by airbase objective id
    squadrons: dict[str, Squadron] = field(default_factory=dict)
    ground_units: dict[str, GroundUnit] = field(default_factory=dict)
    battles: dict[str, Battle] = field(default_factory=dict)  # keyed by objective id
    packages: dict[str, Package] = field(default_factory=dict)
    flights: dict[str, Flight] = field(default_factory=dict)
    atos: dict[Side, ATO] = field(default_factory=dict)
    pilots: dict[str, Pilot] = field(default_factory=dict)
    event_log: list[Event] = field(default_factory=list)
    air_goals: dict[Side, AirGoal] = field(default_factory=dict)
    # The session mission the server last built for committed flights (campaign/session.py), and
    # how many it has built (they alternate between two file names).
    session_mission: str | None = None
    session_builds: int = 0
    vehicle_wrecks: list[VehicleWreck] = field(default_factory=list)   # campaign/wrecks.py, oldest first
    # The campaign's id, which makes it unlike other campaigns of its scenario (campaign/variety.py):
    # where units start, which targets go first, the war's dice.
    seed: str = ""

    def __post_init__(self) -> None:
        # An older save: flights out on a sortie have no airframes; they get new ones.
        for f in self.flights.values():
            sq = self.squadrons.get(f.squadron_id)
            if sq is not None and not f.airframes and f.aircraft > 0 and f.state in OUT:
                f.airframes = [sq.add_airframe(AirframeState.FLYING).n for _ in range(f.aircraft)]
        self.number_squadrons()

    def target_id(self, f: Flight) -> str:
        """What a flight's package sent it to attack: its own target, else the package's; "" for neither."""
        pkg = self.packages.get(f.package_id)
        return f.target_id or (pkg.target_id if pkg is not None else "")

    def number_squadrons(self) -> None:
        """Each squadron without a tail prefix gets the next free one on its side: "1", "2", ..."""
        for side in Side:
            mine = [sq for sq in self.squadrons.values() if sq.side is side]
            used = {sq.tail_prefix for sq in mine}
            k = 1
            for sq in mine:
                if not sq.tail_prefix:
                    while str(k) in used:
                        k += 1
                    sq.tail_prefix = str(k)
                    used.add(sq.tail_prefix)

    def held(self, squadron_id: str, but: str | None = None) -> set[int]:
        """The squadron's airframes held for its planned flights (but flight ``but``)."""
        return {n for f in self.flights.values() if f.squadron_id == squadron_id and f.id != but
                and f.state is FlightState.PLANNED for n in f.airframes}
