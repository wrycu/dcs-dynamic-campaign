"""The campaign's history (backlog item 16): the war day by day.

``History`` is an Engine system (saved), after all the others: once each step of the war it compares the
state with the step before, so nothing else needs to tell it anything. Per campaign day it keeps each
side's objectives held, its army, and the vehicles and aircraft it lost, and what happened:

- objectives changing hands, attacks that failed, and the war's end: everyone knows these;
- a side's own losses: a formation destroyed, a runway, bridge, site or depot of its knocked out;
- the goals its strikes work towards, set and over (campaign/air_goals.py);
- a side's results on the enemy, as it believes them (campaign/intel.py: recon, players' debriefs).

``page`` is one side's page of it. The enemy's losses aren't on it until the war is over (or in god
view): the side doesn't know them. A campaign from before this has its history from the day it's first
loaded.
"""
from __future__ import annotations

import logging
import textwrap
from dataclasses import dataclass, field
from typing import Any, Callable

from .bubble import strength
from .damage import what_happened
from .ground_war import DEPOT_STORE, MANEUVER
from .intel import AIRBASE, BRIDGE, DEPOT, PLACES, SAM, SITE, Intel
from .model import CampaignState, ObjectiveType, Side, Theater
from .victory import DAY_S, aircraft_lost, army, held, other

log = logging.getLogger(__name__)

SIDES = (Side.BLUE, Side.RED)
OUT = 0.5            # an objective working less than this (or a depot's stock) is knocked out
PAGE_LINES, PAGE_CHARS = 20, 64    # what the client script's window shows


@dataclass
class Entry:
    t: float
    text: str
    side: str = ""   # whose to see (a ``Side`` name); "": everyone's
    key: str = ""    # a later one of the day with the same key replaces it


@dataclass
class Day:
    n: int                                                      # 1: the campaign's first
    held0: dict[str, int]                                       # by side: objectives as it began
    held: dict[str, int] = field(default_factory=dict)          # and now, or as it ended
    army: dict[str, int] = field(default_factory=dict)
    vehicles: dict[str, int] = field(default_factory=dict)      # lost that day
    aircraft: dict[str, int] = field(default_factory=dict)
    entries: list[Entry] = field(default_factory=list)


def struck(kind: str, v: dict[str, Any]) -> bool:
    """What a side saw of a target (``Belief.seen``) is a result worth keeping."""
    if v.get("report"):
        return v["report"] in ("destroyed", "damaged")
    return {SAM: not v.get("can_fire", True), AIRBASE: v.get("runway", 1.0) < 1, BRIDGE: bool(v.get("down")),
            SITE: v.get("damage", 0.0) > 0, DEPOT: v.get("stock", 1.0) < 1}.get(kind, False)


class History:
    """An Engine system. ``tod(t)``: a campaign time as a time of day."""
    name = "history"

    def __init__(self, state: CampaignState, theater: Theater | None, *, intel: Any = None, victory: Any = None,
                 side_names: dict[Side, str] | None = None,
                 tod: Callable[[float], str] = lambda t: f"{int(t) // 3600 % 24:02d}:{int(t) // 60 % 60:02d}") -> None:
        self.state, self.intel, self.victory, self.tod = state, intel, victory, tod
        self.objs = theater.objectives if theater is not None else {}
        self.names = side_names or {}
        self.days: list[Day] = []        # oldest first
        self.was: dict[str, Any] | None = None   # the state at the last step

    # ---------- System ----------

    def export(self) -> dict[str, Any]:
        return {"days": [{**vars(d), "entries": [vars(e) for e in d.entries]} for d in self.days]}

    def restore(self, data: dict[str, Any]) -> None:
        self.days = [Day(**{**d, "entries": [Entry(**e) for e in d.get("entries") or []]}) for d in data.get("days") or []]

    def on_hello(self, hello: Any, new_run: bool) -> None:
        pass

    def on_event(self, data: dict[str, Any]) -> None:
        pass

    async def tick(self) -> None:
        if self.was is None:   # as the server starts: what changes from here on
            self.was = self.look()
            self.day()

    def advance(self, t0: float, t1: float) -> None:
        now = self.look()
        was, self.was = self.was or now, now
        d = self.day()
        self.compare(d, was, now)
        for s in SIDES:
            d.held[s.name], d.army[s.name] = held(self.state, s), army(self.state, s)

    # ---------- keeping it ----------

    def day(self) -> Day:
        n = int(self.state.clock // DAY_S) + 1
        if not self.days or self.days[-1].n != n:
            now = {s.name: held(self.state, s) for s in SIDES}
            self.days.append(Day(n, dict(self.days[-1].held if self.days else now), now,
                                 {s.name: army(self.state, s) for s in SIDES}))
        return self.days[-1]

    def works(self, oid: str) -> float:
        """How well an objective works, 0 to 1 (a depot: its stock)."""
        o, os_ = self.objs[oid], self.state.objectives[oid]
        return min(os_.function(o), 1 - os_.stores.get(DEPOT_STORE, 0.0))

    def look(self) -> dict[str, Any]:
        st = self.state
        return {"owner": {o: s.owner for o, s in st.objectives.items()},
                "works": {o: self.works(o) for o in st.objectives if o in self.objs},
                "units": {u.id: (u.side, u.name, strength(u)) for u in st.ground_units.values() if u.role in MANEUVER},
                "aircraft": {s: aircraft_lost(st, s) for s in SIDES},
                "battles": {b.at: (b.attacker, b.hours) for b in st.battles.values()},
                "looks": {k: b.look.to_dict() for k, b in self.intel.beliefs.items() if b.look is not None}
                if self.intel is not None else {},
                "over": self.victory is not None and self.victory.over}

    def compare(self, d: Day, was: dict[str, Any], now: dict[str, Any]) -> None:
        for oid, side in now["owner"].items():
            before = was["owner"].get(oid, side)
            o = self.objs.get(oid)
            if side is not before and o is not None and o.area_of is None:   # its area's sites go with it
                self.add(d, f"{self.side_name(side)} takes {o.name}")
        for at, (attacker, hours) in was["battles"].items():
            if at not in now["battles"] and at in self.objs and now["owner"].get(at) is was["owner"].get(at) \
                    and now["owner"].get(at) is not attacker:
                self.add(d, f"{self.side_name(attacker)}'s attack on {self.objs[at].name} fails"
                         + (f" after {hours} h" if hours else ""))
        for oid, works in now["works"].items():
            if works < OUT <= was["works"].get(oid, works) and now["owner"][oid] is was["owner"].get(oid):
                self.add(d, self.knocked_out(oid), now["owner"][oid], f"out:{oid}")
        for uid, (side, name, n) in was["units"].items():
            left = now["units"].get(uid, (side, name, 0))[2]
            if left < n:
                d.vehicles[side.name] = d.vehicles.get(side.name, 0) + n - left
                if left <= 0:
                    self.add(d, f"{name} destroyed as a unit", side)
        for s in SIDES:
            if (n := now["aircraft"][s] - was["aircraft"][s]) > 0:
                d.aircraft[s.name] = d.aircraft.get(s.name, 0) + n
        for key, look in now["looks"].items():
            b = self.intel.beliefs[key]
            if look != was["looks"].get(key) and (b.kind in PLACES or b.kind == SAM) and struck(b.kind, b.seen):
                how = {"recon": "recon", "pilot": "pilot report"}.get(b.look.source, "")
                self.add(d, f"{b.name}: {Intel.seen_text(b, stores=False)}" + (f" ({how})" if how else ""), b.side,
                         f"look:{b.target_id}")
        if now["over"] and not was["over"]:
            self.add(d, f"{self.victory.headline()}: {self.victory.result.why}")

    def knocked_out(self, oid: str) -> str:
        o, os_ = self.objs[oid], self.state.objectives[oid]
        if o.type is ObjectiveType.AIRBASE and os_.function(o) < OUT:
            return f"{o.name}'s runway: {100 * (1 - os_.function(o)):.0f}% out"
        if os_.function(o) < OUT:
            return what_happened(o, os_)
        return f"{o.name}'s stock: {100 * os_.stores.get(DEPOT_STORE, 0.0):.0f}% destroyed"

    def add(self, d: Day, text: str, side: Side | None = None, key: str = "") -> None:
        e = Entry(self.state.clock, text, side.name if side else "", key)
        if key:
            d.entries = [x for x in d.entries if (x.key, x.side) != (e.key, e.side)]
        d.entries.append(e)
        log.info("HISTORY day %d%s: %s", d.n, f" ({side.name.lower()})" if side else "", text)

    def goal(self, side: Side, text: str) -> None:
        """A side's air goal set or over (campaign/air_goals.py): its own to know."""
        self.add(self.day(), text, side, f"goal:{text}")

    # ---------- reading it ----------

    def side_name(self, side: Side) -> str:
        return self.names.get(side) or side.name.capitalize()

    def lines(self, d: Day, side: Side, truth: bool = False) -> tuple[list[str], list[str]]:
        """A day as ``side`` knows it: its figures, and what happened, wrapped to the window."""
        def losses(s: Side) -> str:
            v, a = d.vehicles.get(s.name, 0), d.aircraft.get(s.name, 0)
            return f"{v} vehicle{'' if v == 1 else 's'} and {a} aircraft lost, {d.army.get(s.name, 0)} vehicles left"
        held_now = []
        for s in SIDES:
            n = d.held.get(s.name, 0)
            change = n - d.held0.get(s.name, n)
            held_now.append(f"{self.side_name(s)} {n}" + (f" ({change:+d})" if change else ""))
        head = ["Objectives: " + ", ".join(held_now)]
        head += [f"{self.side_name(s)}: {losses(s)}" for s in ((side, other(side)) if truth else (side,))]
        said: list[str] = []
        for e in d.entries:
            text = e.text
            if e.side and not e.key.startswith(("look:", "goal:")):   # a side's own loss
                if e.side != side.name and not truth:
                    continue
                text += " (ours)" if e.side == side.name else f" ({self.side_name(Side[e.side])}'s)"
            elif e.side not in ("", side.name):
                continue
            said += textwrap.wrap(f"{self.tod(e.t)}  {text}", PAGE_CHARS, subsequent_indent=" " * 7)
        return head, said or ["Nothing to report"]

    def page(self, side: Side, day: int | None = None, part: int = 0, truth: bool = False) -> dict[str, Any]:
        """The window's page (``campaignWindow``'s spec): part ``part`` of day ``day`` (None: the latest).
        Always as many lines, so its buttons stay where they are."""
        if self.was is None and not self.days:
            self.day()
        truth = truth or (self.victory is not None and self.victory.over)
        pages: list[tuple[int, int, list[str]]] = []
        for d in self.days:
            head, said = self.lines(d, side, truth)
            room = PAGE_LINES - len(head) - 1
            for i in range(0, len(said), room):
                pages.append((d.n, i // room, head + [""] + said[i:i + room]))
        want = (self.days[-1].n if day is None else day, part)
        at = max((i for i, p in enumerate(pages) if p[:2] <= want), default=0)
        n, k, lines = pages[at]
        parts = sum(1 for p in pages if p[0] == n)

        def button(label: str, i: int) -> dict[str, Any]:
            ok = 0 <= i < len(pages)
            return {"label": label, "key": f"history:{pages[i][0]}:{pages[i][1]}" if ok else "", "ok": ok}
        since = f" (kept from day {self.days[0].n})" if at == 0 and self.days[0].n > 1 else ""
        return {"title": f"Campaign history: day {n}" + (f", part {k + 1} of {parts}" if parts > 1 else "") + since,
                "lines": lines + [""] * (PAGE_LINES - len(lines)), "width": 600, "line_h": 18,
                "buttons": [button("Earlier", at - 1), button("Later", at + 1), button("Latest", len(pages) - 1)]}
