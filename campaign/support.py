"""Support flights (backlog item 14): AWACS and tankers, on standing tracks behind the front.

Each side's planner (campaign/planner.py) keeps its tracks manned, an hour's slot at a time, before
it plans any package; support flights don't come out of the side's sortie budget.

- **Tracks.** A racetrack ``TRACK_LEG_M`` long, across the way to the enemy, ``AWACS_BACK_M`` (AWACS)
  or ``TANKER_BACK_M`` (tankers) behind the front, moved further back until it's ``SAM_MARGIN_M``
  clear of every enemy SAM ring the side knows of. Without a front: halfway between the two sides'
  airbases, then back. One AWACS track if the side has AWACS; one tanker track per refuelling kind
  (catalog.TANKER_KIND: boom or basket) that the side has a tanker for and a combat squadron that
  takes it (catalog.RECEIVER_KIND); tanker tracks sit side by side, ``TANKER_APART_M`` apart.
- **Around the clock.** Each track has one jet on it at a time, ``ON_STATION_S`` each; the next
  is planned to arrive ``OVERLAP_S`` before the last leaves. A jet shot down or sent home leaves a
  gap until the next slot's plan fills it.
- **Tankers give range.** A flight passing within ``TANKER_DETOUR_M`` of a tanker of its kind on
  station when it flies may fly a sortie ``TANKER_FACTOR`` times as long (``Support.tanker_for``),
  and its flight notes the tanker (``Flight.tanker``).
- **AWACS** sees ``catalog.AWACS_RANGE_NM`` round itself: the fight model's AWACS bonus there
  (campaign/air_war.py ``awacs``), only while it's up.
- **Protection.** Where enemy fighters can reach a track, the planner flies a CAP ``COVER_AHEAD_M``
  ahead of the tracks, towards the enemy (``Support.cover_tasks``), ``COVER_S`` on station, first
  in the plan of every other hour. Its
  fighters guard support jets out to ``air_war.HIGH_VALUE_GUARD_M``, and the enemy doesn't send
  intercepts at support jets guarded like that.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import combat
from .air_war import seg_dist
from .catalog import RECEIVER_KIND, TANKER_KIND, combat_radius_m, cruise_ms, support_comms
from .flight_spawn import assign_number, callsign_of
from .model import CampaignState, Flight, FlightState, Package, Pos, Side, Squadron, StartMode, Waypoint

if TYPE_CHECKING:
    from .planner import Planner, Task

log = logging.getLogger(__name__)

NM = 1852.0
FT = 0.3048
SUPPORT_MISSIONS = ("AWACS", "TANKER")
AWACS_BACK_M = 60 * NM
TANKER_BACK_M = 35 * NM
TRACK_LEG_M = 30 * NM
TANKER_APART_M = 30 * NM
SAM_MARGIN_M = 15 * NM
STEP_M = 5_000.0
ON_STATION_S = {"AWACS": 6 * 3600, "TANKER": 4 * 3600}
OVERLAP_S = 900
ALT_M = {"AWACS": 30_000 * FT, "boom": 25_000 * FT, "basket": 21_000 * FT}
TANKER_FACTOR = 1.4
TANKER_DETOUR_M = 40 * NM
COVER_AHEAD_M = 10 * NM      # the tracks' CAP: this far ahead of their middle, towards the enemy
COVER_SCORE = 20.0           # before anything else
COVER_S = 2 * 3600           # each of its CAPs stays this long: one every other hour
CALLSIGNS = {"AWACS": ("Overlord", "Magic", "Wizard", "Focus", "Darkstar"), "TANKER": ("Texaco", "Arco", "Shell")}


def mission_of(sq: Squadron) -> str | None:
    """A support squadron's mission (AWACS or TANKER), None for the others."""
    return next((m for m in SUPPORT_MISSIONS if m in sq.roles), None)


def is_support(sq: Squadron) -> bool:
    return mission_of(sq) is not None


@dataclass
class Track:
    key: str            # "AWACS", "TANKER boom", "TANKER basket"
    mission: str
    kind: str | None    # tankers: boom or basket
    a: Pos              # the racetrack's ends
    b: Pos
    alt_m: float

    @property
    def center(self) -> Pos:
        return Pos((self.a.x + self.b.x) / 2, (self.a.y + self.b.y) / 2)


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _mean(ps: list[Pos]) -> Pos:
    return Pos(sum(p.x for p in ps) / len(ps), sum(p.y for p in ps) / len(ps))


def _enemy(side: Side) -> Side:
    return Side.RED if side is Side.BLUE else Side.BLUE


def orbit_of(f: Flight) -> tuple[int, Waypoint] | None:
    """A support flight's station: (index, ORBIT waypoint), if it has one."""
    return next(((i, w) for i, w in enumerate(f.waypoints) if w.action == "ORBIT" and "support" in w.params), None)


def support_flights(state: CampaignState, side: Side, key: str | None = None) -> list[Flight]:
    """The side's support flights still to fly their station or on it (not gone home, not lost)."""
    out = []
    for f in state.flights.values():
        sq = state.squadrons.get(f.squadron_id)
        o = orbit_of(f)
        if (sq is None or sq.side is not side or o is None or f.aircraft <= 0
                or f.state in (FlightState.LANDED, FlightState.LOST) or f.next_wp > o[0]):
            continue
        if key is None or o[1].params["support"] == key:
            out.append(f)
    return out


@dataclass
class Station:
    """A support flight's station, as the pilots need it: who, where, when, and on what."""
    flight: Flight
    aircraft_type: str
    mission: str               # AWACS, TANKER
    kind: str | None           # tankers: boom or basket
    a: Pos                     # the racetrack's ends
    b: Pos
    alt_m: float
    t0: float                  # on station from, until
    t1: float
    freq_mhz: float | None
    tacan: str | None          # "42Y"

    @property
    def center(self) -> Pos:
        return Pos((self.a.x + self.b.x) / 2, (self.a.y + self.b.y) / 2)

    @property
    def short(self) -> str:
        return "AWACS" if self.mission == "AWACS" else f"tanker ({self.kind})" if self.kind else "tanker"

    def radio(self) -> str:
        """"253.0, TACAN 42Y"; "251.0"."""
        parts = ([f"{self.freq_mhz:.1f}"] if self.freq_mhz else []) + ([f"TACAN {self.tacan}"] if self.tacan else [])
        return ", ".join(parts) or "no radio"

    def flight_level(self) -> str:
        return f"FL{round(self.alt_m / FT / 1000) * 10:03d}"


def racetrack(a: Pos, b: Pos, half: float, n: int = 10) -> list[Pos]:
    """An oval round the leg a-b, ``half`` wide each side, to draw: the two legs and the turns."""
    ang = math.atan2(b.y - a.y, b.x - a.x)
    out = []
    for c, start in ((b, ang - math.pi / 2), (a, ang + math.pi / 2)):
        for i in range(n + 1):
            t = start + math.pi * i / n
            out.append(Pos(c.x + half * math.cos(t), c.y + half * math.sin(t)))
    return out


def station_of(state: CampaignState, f: Flight) -> Station | None:
    o = orbit_of(f)
    sq = state.squadrons.get(f.squadron_id)
    if o is None or sq is None:
        return None
    w = o[1]
    rt = w.params.get("race_to") or {}
    tacan = w.params.get("tacan")
    return Station(f, sq.aircraft_type, f.mission, w.params.get("kind"), w.pos,
                   Pos(float(rt.get("x", w.pos.x)), float(rt.get("y", w.pos.y))), w.alt_m,
                   float(w.params.get("from", 0.0)), float(w.params.get("until", 0.0)),
                   w.params.get("freq_mhz"), f"{tacan[0]}{tacan[1]}" if tacan else None)


def stations(state: CampaignState, side: Side, t0: float, t1: float) -> list[Station]:
    """The side's support stations manned at some time in [t0, t1]: AWACS first, then by time."""
    out = [s for f in support_flights(state, side) if (s := station_of(state, f)) and s.t0 <= t1 and s.t1 >= t0]
    return sorted(out, key=lambda s: (s.mission != "AWACS", s.kind or "", s.t0))


class Support:
    """The support side of a ``Planner``."""

    def __init__(self, planner: "Planner") -> None:
        self.p = planner
        self.state = planner.state

    # ---------- tracks ----------

    def tracks(self, side: Side) -> dict[str, Track]:
        sqs = [sq for sq in self.state.squadrons.values() if sq.side is side]
        combat_sqs = [sq for sq in sqs if not is_support(sq)]
        support = [sq for sq in sqs if is_support(sq) and sq.alive() > 0]
        if not support:
            return {}
        own = [self.p.base_pos(sq) for sq in combat_sqs] or [self.p.base_pos(sq) for sq in support]
        theirs = [self.p.base_pos(sq) for sq in self.state.squadrons.values() if sq.side is _enemy(side)]
        anchor = self.p.front_line()
        if anchor is None:
            if not theirs:
                return {}
            anchor = _mean([_mean(own), _mean(theirs)])
        home = _mean(own)
        d = _d(home, anchor)
        if d < 1:
            return {}
        u = Pos((home.x - anchor.x) / d, (home.y - anchor.y) / d)     # towards home
        v = Pos(-u.y, u.x)                                             # across
        out: dict[str, Track] = {}
        if any(mission_of(sq) == "AWACS" for sq in support):
            out["AWACS"] = self._track("AWACS", "AWACS", None, anchor, u, v, AWACS_BACK_M, 0.0, side)
        receivers = {RECEIVER_KIND.get(sq.aircraft_type) for sq in combat_sqs} - {None}
        kinds = sorted({TANKER_KIND.get(sq.aircraft_type) for sq in support if mission_of(sq) == "TANKER"}
                       & receivers)
        for i, kind in enumerate(kinds):
            off = (i - (len(kinds) - 1) / 2) * TANKER_APART_M
            out[f"TANKER {kind}"] = self._track(f"TANKER {kind}", "TANKER", kind, anchor, u, v, TANKER_BACK_M, off,
                                                side)
        return out

    def _track(self, key: str, mission: str, kind: str | None, anchor: Pos, u: Pos, v: Pos, back: float,
               off: float, side: Side) -> Track:
        rings = [(s.pos, combat.SAM_TYPES[cls].range_m + SAM_MARGIN_M) for s, cls in self.p.air.sam_sites(_enemy(side))]
        half = TRACK_LEG_M / 2
        for k in range(200):
            c = Pos(anchor.x + u.x * (back + k * STEP_M) + v.x * off, anchor.y + u.y * (back + k * STEP_M) + v.y * off)
            a = Pos(c.x - v.x * half, c.y - v.y * half)
            b = Pos(c.x + v.x * half, c.y + v.y * half)
            if all(seg_dist(p, a, b) > r for p, r in rings):
                break
        return Track(key, mission, kind, a, b, ALT_M[kind or mission])

    # ---------- who's on station ----------

    def flights(self, side: Side, key: str | None = None) -> list[Flight]:
        return support_flights(self.state, side, key)

    def window(self, f: Flight) -> tuple[float, float]:
        w = orbit_of(f)[1]
        return float(w.params.get("from", 0.0)), float(w.params.get("until", 0.0))

    def on_station(self, side: Side, key: str, t: float) -> list[Flight]:
        return [f for f in self.flights(side, key) if self.window(f)[0] <= t <= self.window(f)[1]]

    # ---------- planning ----------

    def plan(self, side: Side, s0: float, s1: float, reserved: dict[str, int]) -> list[str]:
        """Keep each track manned through the slot [s0, s1): returns what was planned, for the log."""
        out = []
        for track in self.tracks(side).values():
            for _ in range(4):
                ends = [self.window(f)[1] for f in self.flights(side, track.key)]
                end = max(ends, default=None)
                sq = self._squadron(side, track, reserved)
                if sq is None:
                    if end is None or end < s1:
                        log.info("PLAN %s %s: no squadron free to fly it", side.name.lower(), track.key)
                    break
                transit = self._transit(sq, track)
                takeoff = s0 if end is None else max(s0, end - OVERLAP_S - transit)
                if takeoff >= s1:
                    break
                f = self._flight(sq, track, takeoff, transit)
                reserved[sq.id] += 1
                out.append(f"{track.key} {f.callsign}")
        return out

    def _squadron(self, side: Side, track: Track, reserved: dict[str, int]) -> Squadron | None:
        options = [sq for sq in self.state.squadrons.values() if sq.side is side and mission_of(sq) == track.mission
                   and (track.kind is None or TANKER_KIND.get(sq.aircraft_type) == track.kind)
                   and sq.aircraft_ready - reserved[sq.id] >= 1 and self.p.runway(sq) > 0.2
                   and _d(self.p.base_pos(sq), track.center) <= combat_radius_m(sq.aircraft_type)]
        return min(options, key=lambda sq: (_d(self.p.base_pos(sq), track.center), sq.id), default=None)

    def _transit(self, sq: Squadron, track: Track) -> float:
        return _d(self.p.base_pos(sq), track.a) / cruise_ms(sq.aircraft_type)

    def _flight(self, sq: Squadron, track: Track, takeoff: float, transit: float) -> Flight:
        p = self.p
        base = p.base_pos(sq)
        d = _d(base, track.a) or 1.0
        k = min(20_000, d * 0.3) / d
        climb = Pos(base.x + (track.a.x - base.x) * k, base.y + (track.a.y - base.y) * k)
        arrive = takeoff + transit
        until = arrive + ON_STATION_S[track.mission]
        orbit = Waypoint(track.a, track.alt_m, action="ORBIT",
                         params={"duration_s": ON_STATION_S[track.mission], "support": track.key,
                                 "from": arrive, "until": until, "race_to": {"x": track.b.x, "y": track.b.y},
                                 **({"kind": track.kind} if track.kind else {}),
                                 **support_comms(sq.side, track.key)})
        wps = [Waypoint(climb, track.alt_m), orbit, Waypoint(base, 0, action="LAND", params={"base": sq.base_id})]
        p.counter += 1
        side = sq.side
        fid = f"{side.name.lower()}_{track.mission.lower()}_{p.counter}"
        pid = f"pkg_{side.name.lower()}_{p.counter}"
        self.state.packages[pid] = Package(pid, side, track.key, arrive, [fid])
        f = Flight(fid, pid, sq.id, "", track.mission, 1, "", wps, takeoff_time=takeoff, start=StartMode.RAMP_HOT)
        f.number = assign_number(self.state, side, fid)
        f.callsign = self.callsign(side, track.mission, f)
        self.state.flights[fid] = f
        return f

    def callsign(self, side: Side, mission: str, f: Flight) -> str:
        """Blue: the first of the mission's callsigns (Overlord 1, Texaco 2, ...) no other support
        flight still flying has; red: a number, like its other flights."""
        if side is Side.RED:
            return callsign_of(side, f.number)
        used = {g.callsign for g in self.state.flights.values() if g.mission == mission and g is not f
                and g.state not in (FlightState.LANDED, FlightState.LOST)}
        names = CALLSIGNS[mission]
        for n in range(1, 10):
            for name in names:
                if f"{name} {n}" not in used:
                    return f"{name} {n}"
        return f"{names[0]} 9"

    # ---------- what they give ----------

    def tanker_for(self, sq: Squadron, path: list[Pos], t: float) -> Flight | None:
        """A tanker of ``sq``'s receiver kind on station from before ``t`` until at least half an
        hour after, within ``TANKER_DETOUR_M`` of ``path`` (the flight's way out)."""
        kind = RECEIVER_KIND.get(sq.aircraft_type)
        if kind is None:
            return None
        for f in sorted(self.flights(sq.side, f"TANKER {kind}"), key=lambda f: f.id):
            t0, t1 = self.window(f)
            if not (t0 <= t + 1800 and t1 >= t + 1800):
                continue
            c = orbit_of(f)[1].pos
            if len(path) == 1:
                near = _d(path[0], c)
            else:
                near = min(seg_dist(c, a, b) for a, b in zip(path, path[1:]))
            if near <= TANKER_DETOUR_M:
                return f
        return None

    def range_factor(self, sq: Squadron, path: list[Pos], t: float | None) -> float:
        return TANKER_FACTOR if t is not None and self.tanker_for(sq, path, t) else 1.0

    def cover_tasks(self, side: Side, s0: float) -> list["Task"]:
        """A CAP just ahead of the side's manned tracks, towards the enemy fighters that can reach
        them; none if the last slot's (from ``s0``, the slot's start) is still there."""
        from .planner import SLOT_S, Task
        last = [f for p in self.state.packages.values() if p.side is side and p.target_id == "support_cover"
                for f in (self.state.flights.get(i) for i in p.flight_ids) if f is not None]
        if any(f.takeoff_time >= s0 - SLOT_S and f.state is not FlightState.LOST for f in last):
            return []
        tracks = [t for t in self.tracks(side).values() if self.flights(side, t.key)]
        if not tracks:
            return []
        c = _mean([t.center for t in tracks])
        reach = [sq for sq in self.p.enemy_fighters(side)
                 if _d(self.p.base_pos(sq), c) <= combat_radius_m(sq.aircraft_type)]
        if not reach:
            return []
        threat = _mean([self.p.base_pos(sq) for sq in reach])
        d = _d(c, threat) or 1.0
        station = self.p.clear_of_sams(side, Pos(c.x + (threat.x - c.x) / d * COVER_AHEAD_M,
                                                 c.y + (threat.y - c.y) / d * COVER_AHEAD_M))
        return [Task(COVER_SCORE, "CAP", station, "support_cover", params={"duration_s": COVER_S})]
