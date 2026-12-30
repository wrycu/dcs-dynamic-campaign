"""Packages hold at the rendezvous and push together (backlog item 46).

The planner gives each flight of a package its push time: when it leaves the rendezvous (RV) to be over its
target on time (``params["push"]`` of its RV waypoint, campaign time), and has it there ``HOLD_S`` before.
SEAD pushes first, the others at their spacing. ``Pushes``, an Engine system:

- a flight there early holds until its push time, in DCS (an orbit) or not (campaign/air_bubble.py ``fly``);
- if one of the package is late, all the push times move back together, up to ``WAIT_S`` in all; one that would
  take longer than that is left behind, and flies on by itself when it gets there;
- nobody waits once the first has pushed, nor for a flight that's lost, gone home or sent elsewhere;
- AI flights in DCS get the rest of their route as they push; players are told of a new push time, and "push";
- the AI flights say on the package's frequency that they hold and that they push (``chat``), for the players in it.
"""
from __future__ import annotations

import logging
import math
import random
from typing import Any, Awaitable, Callable

from .catalog import flight_cruise_ms
from .model import CampaignState, Flight, FlightState, Package, Pos, SpawnState, Waypoint

log = logging.getLogger(__name__)

HOLD_S = 300.0         # planned to be at the RV this long before the push
WAIT_S = 600.0         # the package waits at most this long, in all, for its late ones
LATE_SLACK_S = 45.0    # not worth a new push time: it catches up on the way
LOOK_S = 360.0         # late ones are looked for from this long before the first push (longer than a step of fast time)
ROUND_S = 60.0         # push times move by whole minutes...
AGAIN_S = 180.0        # ... and after the first time by at least this much, not a minute at a time
CATCH_UP_S = 180.0     # with no wait left, one no later than this isn't given up: it comes just behind
AIRBORNE = (FlightState.ENROUTE, FlightState.ON_STATION)
COMING = (FlightState.PLANNED, FlightState.TAXI, *AIRBORNE)


def rv_index(f: Flight) -> int | None:
    """The waypoint it holds at, None if it has none (a flight by itself, a CAP, one that's been sent elsewhere)."""
    return next((i for i, w in enumerate(f.waypoints) if "push" in w.params), None)


def push_time(wp: Waypoint) -> float | None:
    t = wp.params.get("push")
    return float(t) if t is not None else None


class Pushes:
    name = "pushes"

    def __init__(self, state: CampaignState, base_pos: Callable[[Any], Pos | None]) -> None:
        self.st, self.base_pos = state, base_pos
        self.waited: dict[str, float] = {}      # package -> how far its push has moved back
        self.left: dict[str, list[str]] = {}    # package -> flights it won't wait for
        self.gone: set[str] = set()             # flights that have pushed
        self.orders: list[str] = []             # AI flights in DCS to send on
        self.news: list[tuple[str, str]] = []   # (flight, what its players are told)
        self.held: set[str] = set()             # flights that have said they hold
        self.counts = {"pushed": 0, "delayed": 0, "left behind": 0}
        # Wired by the engine; offline there are no players, and nothing is in DCS.
        self.flown: Callable[[Flight], bool] = lambda f: False
        self.reroute: Callable[[Flight], Awaitable[None]] | None = None
        self.say: Callable[[Flight, str], Awaitable[None]] | None = None
        self.aloud: list[tuple[str, str, str, bool]] = []    # (package, what OPS says to it, what about, urgent)
        self.announce: Callable[[str, str, str, bool], None] | None = None     # OPS, on the package's frequency
        self.chat: Callable[[Flight, str], None] | None = None     # an AI flight, on its package's frequency
        self.tod: Callable[[float], str] = lambda t: f"T+{int(t // 3600)}:{int(t // 60) % 60:02d}"

    # ---------- System ----------

    def export(self) -> dict[str, Any]:
        return {"waited": dict(self.waited), "left": {k: list(v) for k, v in self.left.items()}, "gone": sorted(self.gone),
                "orders": list(self.orders), "counts": dict(self.counts)}

    def restore(self, data: dict[str, Any]) -> None:
        self.waited = {str(k): float(v) for k, v in (data.get("waited") or {}).items()}
        self.left = {str(k): list(v) for k, v in (data.get("left") or {}).items()}
        self.gone = set(data.get("gone") or [])
        self.orders = list(data.get("orders") or [])
        self.counts.update({str(k): int(v) for k, v in (data.get("counts") or {}).items()})

    def on_hello(self, hello: Any, new_run: bool) -> None:
        if new_run:
            self.orders.clear()     # they spawn again with their route as it is

    def on_event(self, data: dict[str, Any]) -> None:
        pass

    def advance(self, t0: float, t1: float) -> None:
        st = self.st
        for pkg in list(st.packages.values()):
            ahead = [(f, i) for fid in pkg.flight_ids if (f := st.flights.get(fid)) is not None and f.id not in self.gone
                     and f.aircraft > 0 and f.state in COMING and (i := rv_index(f)) is not None]
            if not ahead:
                continue
            if not any(fid in self.gone for fid in pkg.flight_ids):
                self._wait(pkg, ahead)
            for f, i in ahead:
                self._push(f, i)
                if f.id not in self.gone and f.id not in self.held and f.state in AIRBORNE and self.there(f, i):
                    self.held.add(f.id)
                    self._chat(f, random.choice(("at the rendezvous, holding.", "holding at the rendezvous.")))
        self.gone &= st.flights.keys()
        self.held &= st.flights.keys()
        for d in (self.waited, self.left):
            for k in [k for k in d if k not in st.packages]:
                del d[k]

    async def tick(self) -> None:
        orders, self.orders = self.orders, []
        for fid in orders:
            f = self.st.flights.get(fid)
            if f is None or f.spawn is not SpawnState.SPAWNED or f.state not in AIRBORNE or self.reroute is None:
                continue        # out of DCS meanwhile: it flies on as it is
            try:
                await self.reroute(f)
            except Exception as e:  # noqa: BLE001 - tried again; its orbit in DCS ends by itself in time
                log.warning("PUSH %s can't be sent on: %s", f.callsign, e)
                self.orders.append(fid)
        aloud, self.aloud = self.aloud, []
        for call in aloud:
            if self.announce is not None:
                self.announce(*call)
        news, self.news = self.news, []
        for fid, text in news:
            f = self.st.flights.get(fid)
            if f is not None and self.say is not None:
                await self.say(f, text)

    # ---------- the package ----------

    @staticmethod
    def there(f: Flight, i: int) -> bool:
        """It has reached the RV."""
        return f.next_wp > i or (f.next_wp == i and f.hold_until is not None)

    def eta(self, f: Flight, i: int) -> float:
        """When it's at waypoint ``i``, campaign time."""
        now = self.st.clock
        if self.there(f, i):
            return now
        here, t = (f.pos, now) if f.state in AIRBORNE and f.pos is not None else \
            (self.base_pos(self.st.squadrons[f.squadron_id]), max(now, f.takeoff_time))
        cruise = flight_cruise_ms(self.st, f)
        for w in f.waypoints[f.next_wp:i + 1]:
            if here is not None:
                t += math.hypot(w.pos.x - here.x, w.pos.y - here.y) / (w.speed_ms or cruise)
            here = w.pos
        return t

    def _wait(self, pkg: Package, ahead: list[tuple[Flight, int]]) -> None:
        """Before anyone has pushed: the push moves back for those who'll be late, if they'll be there in time."""
        first = min(push_time(f.waypoints[i]) for f, i in ahead)
        if self.st.clock < first - LOOK_S or len(ahead) < 2:
            return
        room = WAIT_S - self.waited.get(pkg.id, 0.0)
        left = self.left.setdefault(pkg.id, [])
        late: list[tuple[float, Flight]] = []
        for f, i in ahead:
            if f.id in left or self.there(f, i):
                continue
            by = self.eta(f, i) - push_time(f.waypoints[i])
            if by <= LATE_SLACK_S:
                continue
            if math.ceil(by / ROUND_S) * ROUND_S > room:
                if by <= CATCH_UP_S:
                    continue
                left.append(f.id)
                self.counts["left behind"] += 1
                log.info("PUSH %s goes without %s (%.0f min late)", pkg.id, f.callsign, by / 60)
                self._aloud(pkg.id, f"Package, Ops. The package goes without {f.callsign}: it's too late.", f"left {f.id}")
                self._tell(ahead, f"the package goes without {f.callsign}: it's too late.", but=f)
                self._tell([(f, i)], "the package goes without you: you'd be too late. Go on by yourself, or go home.")
            else:
                late.append((by, f))
        if not late:
            return
        by = math.ceil(max(b for b, _ in late) / ROUND_S) * ROUND_S
        if room < WAIT_S:
            by = min(room, max(by, AGAIN_S))
        self.waited[pkg.id] = self.waited.get(pkg.id, 0.0) + by
        self.counts["delayed"] += 1
        pkg.tot += by
        for f, i in ahead:
            f.waypoints[i].params["push"] = push_time(f.waypoints[i]) + by
            if f.next_wp == i and f.hold_until is not None:
                f.hold_until = f.waypoints[i].params["push"]
        who = " and ".join(f.callsign for _, f in late)
        log.info("PUSH %s waits %.0f min for %s", pkg.id, by / 60, who)
        yours = " ".join(f"{f.callsign}, your push is now {self.tod(push_time(f.waypoints[i]))}." for f, i in ahead if self.flown(f))
        self._aloud(pkg.id, f"Package, Ops. Waiting for {who}: {by / 60:.0f} min later, all of you. {yours}", "push")
        for f, i in ahead:
            whom = "you" if [x.id for _, x in late] == [f.id] else who
            self._tell([(f, i)], f"the package waits for {whom}. Your push is now {self.tod(push_time(f.waypoints[i]))}, "
                                 f"{by / 60:.0f} min later, and so is your time on target.")

    def _push(self, f: Flight, i: int) -> None:
        """It leaves the RV if it's there and it's time."""
        if f.state not in AIRBORNE:
            return
        there = self.there(f, i)
        players = self.flown(f)
        if self.st.clock < push_time(f.waypoints[i]) or not (there or players):
            return
        self.gone.add(f.id)
        self.counts["pushed"] += 1
        log.info("PUSH %s %s%s", f.callsign, f.mission, " (players)" if players else "")
        if players:
            if there:
                self._tell([(f, i)], "push.")
                self._aloud(f.package_id, f"{f.callsign}, Ops. Push.", f"push {f.id}", True)
        elif f.spawn is SpawnState.SPAWNED:
            self.orders.append(f.id)
        if there:
            f.next_wp, f.hold_until = max(f.next_wp, i + 1), None
            self._chat(f, "pushing.")

    def _chat(self, f: Flight, text: str) -> None:
        """An AI flight's call, if there's a player in its package to hear it."""
        pkg = self.st.packages.get(f.package_id)
        if self.chat is not None and pkg is not None and not self.flown(f) \
                and any(self.flown(p) and p.state in AIRBORNE for fid in pkg.flight_ids if (p := self.st.flights.get(fid)) is not None):
            self.chat(f, f"{f.callsign}, {text}")

    def _aloud(self, package: str, text: str, about: str, urgent: bool = False) -> None:
        """OPS to the whole package, if there's a player in it."""
        if any(self.flown(f) for fid in self.st.packages[package].flight_ids if (f := self.st.flights.get(fid)) is not None):
            self.aloud.append((package, text, about, urgent))

    def _tell(self, to: list[tuple[Flight, int]], text: str, but: Flight | None = None) -> None:
        self.news += [(f.id, text) for f, _ in to if f is not but and self.flown(f)]

    def status_lines(self) -> list[str]:
        out = []
        for f in self.st.flights.values():
            i = rv_index(f)
            if i is not None and f.next_wp == i and f.hold_until is not None and f.state in AIRBORNE:
                out.append(f"{f.callsign} holds at the RV, push {self.tod(push_time(f.waypoints[i]))}")
        return out
