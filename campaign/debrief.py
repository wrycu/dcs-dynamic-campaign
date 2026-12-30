"""Debriefs (backlog item 16): what the players of a flight say they saw.

When a player's sortie is over (landed, shot down, or they left the jet), a small window (the client script's) asks
them for the state of each target their flight was given (a flight given none has no debrief). It never tells them how it went, or guesses: only what they'd know anyway is filled in (their
flight, its times, the jets it lost). Anything can be left blank, and it can be filed later, in another
mission too, until it's filed.

A target's reported state becomes what the side believes of it (``Intel.reported``), right or wrong, until
recon or other intel says otherwise. Two pilots of a
flight may disagree: both reports are kept, and the last one filed counts.

``Debriefs`` is an Engine system (saved). A ``Debrief`` begins when the first player's jet of a committed
flight is born, and remembers who flew which seat after the flight's seats are emptied.
"""
from __future__ import annotations

import logging
import math
import textwrap
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .bubble import strength
from .intel import ANSWERS, ANSWERS_AMOUNT, ASK, ASK_VEHICLES, Intel
from .model import CampaignState, Flight, FlightState, GroundRole, Side
from .protocol import as_list
from .seats import seat_name

log = logging.getLogger(__name__)

DEBRIEF_VERSION = 56      # the client script's first version that gets this form by itself (campaignDebrief)
PAGE_LINES, PAGE_CHARS = 18, 74   # the window with what's been filed
KEPT = 50                 # debriefs kept
SITE_FIND_M = 5_000       # a SEAD flight's site: the enemy SAM site this close to its waypoint
BOUNCE_S = 60             # a "landing" this soon after an air start isn't one (DCS sends them)
STATES = ("destroyed", "damaged", "working", "unknown")   # the answers, as the form's buttons have them


@dataclass
class Target:
    """One the flight was given. ``id``: what intel knows it by; "" if it's no one thing (enemy forces at a town)."""
    name: str
    id: str = ""
    kind: str = ""     # intel's kind of it, for the question asked
    before: dict[str, Any] = field(default_factory=dict)   # what the side knew of it as the flight began


@dataclass
class Pilot:
    ucid: str
    name: str
    seat: int
    born: float
    flew: bool = False
    out: float | None = None     # when their sortie ended; None: still flying
    how: str = ""                # "landed", "lost", "left"
    told: bool = False
    filed: float | None = None
    marks: list[dict[str, str]] = field(default_factory=list)   # per target: {"state"}

    @property
    def waiting(self) -> bool:
        """Their sortie is over and they haven't filed yet."""
        return self.flew and self.out is not None and self.filed is None


@dataclass
class Debrief:
    flight_id: str
    callsign: str
    mission: str
    side: Side
    began: float
    targets: list[Target] = field(default_factory=list)
    pilots: dict[str, Pilot] = field(default_factory=dict)   # by ucid
    units: dict[str, int] = field(default_factory=dict)      # DCS unit name -> seat
    lost: list[str] = field(default_factory=list)            # its jets shot down, by callsign
    takeoff: float | None = None
    over: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {**vars(self), "side": self.side.name, "targets": [vars(t) for t in self.targets],
                "pilots": [vars(p) for p in self.pilots.values()]}

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Debrief":
        return Debrief(**{**d, "side": Side[d["side"]], "targets": [Target(**t) for t in d.get("targets") or []],
                          "pilots": {p["ucid"]: Pilot(**{k: v for k, v in p.items() if k != "other"})   # "other": the first form's
                                     for p in d.get("pilots") or []}})


class Debriefs:
    """An Engine system. ``tell(ucid, text)``: a message to a player; ``name_of(flight)``: its target
    as players call it; ``tod(t)``: a campaign time as a time of day."""
    name = "debriefs"

    def __init__(self, state: CampaignState, *, intel: Any = None,
                 tell: Callable[[str, str], None] = lambda ucid, text: None,
                 name_of: Callable[[Flight], str] = lambda f: "",
                 tod: Callable[[float], str] = lambda t: f"{int(t) // 3600 % 24:02d}:{int(t) // 60 % 60:02d}",
                 air_start: Callable[[], bool] = lambda: False) -> None:
        self.state, self.intel = state, intel
        self.tell, self.name_of, self.tod, self.air_start = tell, name_of, tod, air_start
        self.all: list[Debrief] = []     # oldest first
        if intel is not None:
            intel.debriefed = self.has   # its players say what they saw: no claim made up for it

    # ---------- System ----------

    def export(self) -> dict[str, Any]:
        return {"debriefs": [d.to_dict() for d in self.all]}

    def restore(self, data: dict[str, Any]) -> None:
        self.all = [Debrief.from_dict(d) for d in data.get("debriefs") or []]

    def on_hello(self, hello: Any, new_run: bool) -> None:
        if new_run:   # another mission: whoever was flying in the last one isn't
            for d in self.all:
                if self._waits(d):    # DCS stopped under it: its players may still go back
                    continue
                for p in d.pilots.values():
                    self._out(d, p, "left")

    def advance(self, t0: float, t1: float) -> None:
        pass

    async def tick(self) -> None:
        """Flights that are over, however they ended."""
        for d in list(self.all):
            if d.over:
                continue
            f = self.state.flights.get(d.flight_id)
            if f is not None and f.committed and f.state not in (FlightState.LANDED, FlightState.LOST):
                continue
            d.over = True
            for p in d.pilots.values():
                self._out(d, p, "lost" if f is not None and f.state is FlightState.LOST else "left")
            if not any(p.flew for p in d.pilots.values()):   # nobody took off
                self.all.remove(d)

    def on_event(self, data: dict[str, Any]) -> None:
        kind, unit = data.get("kind"), data.get("unit") or {}
        name = unit.get("name")
        if kind == "birth":
            if unit.get("player"):
                self._born(str(name), unit)
            return
        d = next((d for d in reversed(self.all) if not d.over and name in d.units), None)
        if d is None:
            return
        seat, now = d.units[name], self.state.clock
        p = next((p for p in d.pilots.values() if p.seat == seat and p.filed is None), None)
        if kind == "takeoff":
            if d.takeoff is None:
                d.takeoff = now
            if p is not None:   # again, after a landing to rearm: still flying
                p.flew, p.out, p.how = True, None, ""
        elif kind == "land":
            if p is not None and (d.takeoff is not None or now - p.born > BOUNCE_S):
                self._out(d, p, "landed")
        elif kind == "unit_killed":
            who = f"{d.callsign}-{seat}"
            if who not in d.lost:
                d.lost.append(who)
            if p is not None:
                self._out(d, p, "lost")
        elif kind in ("ejection", "pilot_dead") and p is not None:
            self._out(d, p, "lost")
        elif kind == "player_leave_unit" and p is not None:
            self._out(d, p, "left")

    def on_player(self, data: dict[str, Any]) -> None:
        """A player gone from the server, or to another slot: out of their jet."""
        kind, ucid = data.get("kind"), str(data.get("ucid") or "")
        if kind not in ("player_disconnect", "player_slot") or not ucid:
            return
        for d in self.all:
            p = d.pilots.get(ucid)
            if d.over or p is None or self._waits(d):
                continue
            f = self.state.flights.get(d.flight_id)
            if kind == "player_slot" and f is not None and str(data.get("slot") or "") == f.slots.get(p.seat):
                continue
            self._out(d, p, "left")

    def _waits(self, d: Debrief) -> bool:
        f = self.state.flights.get(d.flight_id)
        return f is not None and f.mid_air

    # ---------- a sortie ----------

    def _born(self, name: str, unit: dict[str, Any]) -> None:
        f = next((f for f in self.state.flights.values()
                  if f.committed and f.client_group and f.client_group == unit.get("group")), None)
        if f is None:
            return
        seat = next((s for s in range(1, f.aircraft + 1) if seat_name(f, s) == name), None)
        ucid = f.player_seats.get(seat) if seat is not None else None
        sq = self.state.squadrons.get(f.squadron_id)
        if not ucid or sq is None:
            return
        d = next((d for d in self.all if d.flight_id == f.id and not d.over), None)
        if d is None:
            d = Debrief(f.id, f.callsign, f.mission, sq.side, self.state.clock, self.targets(f, sq.side),
                        units={seat_name(f, s): s for s in range(1, f.aircraft + 1)})
            self.all.append(d)
            while len(self.all) > KEPT:
                self.all.pop(0)
        p = d.pilots.get(ucid)
        if p is None or p.filed is None:
            if p is None:
                p = d.pilots[ucid] = Pilot(ucid, str(unit.get("player")), seat, self.state.clock)
            p.seat, p.out, p.how = seat, None, ""
            p.flew = p.flew or self.air_start()

    def retask(self, f: Flight, keep: bool = False) -> None:
        """Sent to something else in the air (campaign/diverts.py), or given back what it had: its players are asked
        about that. ``keep``: about what it had before as well (it had attacked it)."""
        sq = self.state.squadrons.get(f.squadron_id)
        d = next((d for d in self.all if d.flight_id == f.id and not d.over), None)
        if d is None or sq is None or any(p.filed is not None for p in d.pilots.values()):
            return
        d.mission, new = f.mission, self.targets(f, sq.side)
        had = {(t.name, t.id) for t in d.targets} if keep else set()
        d.targets = (d.targets if keep else []) + [t for t in new if (t.name, t.id) not in had]

    def _out(self, d: Debrief, p: Pilot, how: str) -> None:
        if not p.flew or p.out is not None:
            return
        p.out, p.how = self.state.clock, how
        if not d.targets:   # nothing to ask
            return
        log.info("DEBRIEF %s-%d (%s) %s: debrief waiting", d.callsign, p.seat, p.name, how)
        if not p.told:
            p.told = True
            self.tell(p.ucid, f"{d.callsign}: debrief waiting (also on the briefing room's UTILITY tab)")

    def targets(self, f: Flight, side: Side) -> list[Target]:
        """What it was sent to attack. A battle's enemies (CAS) are no one target intel knows."""
        pkg = self.state.packages.get(f.package_id)
        wp = next((w for w in f.waypoints if w.action in ("CAS", "BOMB", "SEAD", "DEAD")), None)
        if wp is None or (pkg is None and f.mission not in ("SEAD", "DEAD")):
            return []
        if f.mission in ("SEAD", "DEAD"):
            tid = str(wp.params.get("site") or "")
            if tid not in self.state.ground_units:
                near = [(math.dist((u.pos.x, u.pos.y), (wp.pos.x, wp.pos.y)), u.id) for u in self.state.ground_units.values()
                        if u.side is not side and u.role is GroundRole.SAM and strength(u) > 0]
                tid = min(((m, i) for m, i in near if m <= SITE_FIND_M), default=(0, ""))[1]
        else:
            tid = self.state.target_id(f)
        name = self.name_of(f) or (self.intel._name(tid) if self.intel is not None and tid else tid) or "the target"
        if f.mission == "CAS" and tid not in self.state.ground_units:
            return [Target(f"enemy forces at {name}")]
        if self.intel is None or self.intel.kind_of(tid) is None:
            return [Target(name)]
        known = self.intel.believed(side, tid)
        return [Target(name, tid, self.intel.kind_of(tid), known if known is not None else self.intel.measure(tid))]

    # ---------- the players' side ----------

    def has(self, flight_id: str) -> bool:
        """Players flew it: what it did is theirs to say."""
        return any(d.flight_id == flight_id and any(p.flew for p in d.pilots.values()) for d in self.all)

    def waiting(self, ucid: str | None) -> list[tuple[Debrief, Pilot]]:
        """The player's debriefs to file, oldest first."""
        return [(d, p) for d in self.all if d.targets for p in d.pilots.values() if ucid and p.ucid == ucid and p.waiting]

    def form(self, ucid: str | None) -> dict[str, Any] | None:
        """The form for the player's first debrief to file (the client script's ``campaignDebrief``)."""
        todo = self.waiting(ucid)
        if not todo:
            return None
        d, p = todo[0]
        ended = {"landed": "landed", "lost": "jet lost", "left": "left the jet"}.get(p.how, "ended")
        times = ([f"took off {self.tod(d.takeoff)}L"] if d.takeoff is not None else []) + [f"{ended} {self.tod(p.out)}L"]
        head = [f"{d.callsign}-{p.seat} {d.mission}", ", ".join(times)]
        if d.lost:
            head.append(f"Lost: {', '.join(d.lost)}")
        return {"id": d.flight_id, "waiting": len(todo), "head": head, "targets": [
            {"ask": f"{t.name}: {ASK.get(t.kind, ASK_VEHICLES)}",
             "answers": [*ANSWERS.get(t.kind, ANSWERS_AMOUNT), "Can't tell"]} for t in d.targets]}

    def page(self, side: Side, n: int = 0) -> dict[str, Any]:
        """The window with the side's filed reports (``campaignWindow``'s spec), at page ``n``. Always as many
        lines, so its buttons stay where they are."""
        lines = [x for ln in self.reports(side) or ["Nobody has filed one yet"]
                 for x in (textwrap.wrap(ln, PAGE_CHARS, subsequent_indent="    ") or [""])]
        pages = [lines[i:i + PAGE_LINES] for i in range(0, len(lines), PAGE_LINES)]
        n = min(n, len(pages) - 1)

        def button(label: str, k: int) -> dict[str, Any]:
            ok = 0 <= k < len(pages)
            return {"label": label, "key": f"reports:{k}" if ok else "", "ok": ok}
        return {"title": "Debriefs filed" + (f", page {n + 1} of {len(pages)}" if len(pages) > 1 else ""),
                "lines": pages[n] + [""] * (PAGE_LINES - len(pages[n])), "width": 600, "line_h": 18,
                "buttons": [button("Newer", n - 1), button("Older", n + 1)]}

    def reports(self, side: Side) -> list[str]:
        """The side's filed reports, newest first, as lines."""
        filed = sorted(((p.filed, d, p) for d in self.all for p in d.pilots.values()
                        if p.filed is not None and d.side is side), key=lambda x: -x[0])
        lines: list[str] = []
        for t, d, p in filed:
            said = []
            for target, m in zip(d.targets, p.marks):
                if m.get("state"):
                    said.append(f"  {target.name}: {Intel.report_text(target.kind, m['state'])}")
            lines += ([""] if lines else []) + [f"{self.tod(t)}L {d.callsign}-{p.seat} {d.mission}, {p.name}"] \
                + (said or ["  Nothing reported"])
        return lines

    def file(self, ucid: str | None, data: Any) -> tuple[bool, str]:
        """A player's report: ``{"id": flight id, "marks": [{"state"}]}``. Whether
        it's taken, and what to tell them."""
        data = data if isinstance(data, dict) else {}
        found = next(((d, p) for d, p in self.waiting(ucid) if d.flight_id == str(data.get("id"))), None)
        if found is None:
            return False, "That debrief isn't open: it may be filed already"
        d, p = found
        marks: Iterable[Any] = as_list(data.get("marks"))
        p.marks = [{"state": str(m.get("state")) if str(m.get("state")) in STATES else ""} for m in marks if isinstance(m, dict)][:len(d.targets)]
        p.filed = self.state.clock
        log.info("DEBRIEF %s-%d (%s) filed: %s", d.callsign, p.seat, p.name,
                 "; ".join(f"{t.name}: {m['state'] or '-'}" for t, m in zip(d.targets, p.marks)) or "nothing")
        newer = []
        for t, m in zip(d.targets, p.marks):
            if self.intel is None or not t.id or m["state"] not in ("destroyed", "damaged", "working"):
                continue
            if self.intel.reported(d.side, t.id, m["state"], d.flight_id, d.callsign, p.out, t.before) is False:
                newer.append(t.name)
        return True, f"{d.callsign} debrief filed" + (f". Intel has a newer look at {', '.join(newer)}" if newer else "")
