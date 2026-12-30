"""Victory and defeat (backlog item 19): how a scenario's war ends, and the summary when it does.

A scenario's ``[victory]`` (docs/scenarios.md) gives each side its ways to win, any of which ends
the war for it:

- ``hold``: it holds every one of these objectives (Southern Syria: the coalition takes Damascus);
- ``enemy_army_below``: the enemy's manoeuvre vehicles (tanks, mechanised, infantry, artillery:
  ``ground_war.MANEUVER``) fall below this share of what it started with (its army is broken);
- ``after_days``: the war has run this many campaign days (the defender held out).

``Victory`` is an Engine system: it checks after each step of the war, and once a side has won it
keeps the result (saved). The server then stops the war (campaign/server.py: the clock holds, so
nothing moves, fights or is planned, and players can't join or commit flights), says so to
everyone, and the briefing room and Status show the summary. The next campaign is ``--new``.
A scenario without ``[victory]`` never ends.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from .bubble import strength
from .ground_war import MANEUVER
from .model import AirframeState, CampaignState, Side, Theater

log = logging.getLogger(__name__)

DAY_S = 86400.0


@dataclass
class WinRule:
    """One side's ways to win (any of them)."""
    hold: list[str] = field(default_factory=list)   # objective ids: holding all of them wins
    enemy_army_below: float | None = None           # the enemy's army below this share of its start
    after_days: float | None = None                 # still going after this many days


@dataclass
class Result:
    winner: Side
    why: str         # "the Coalition holds Damascus"
    t: float         # campaign time it ended

    def export(self) -> dict[str, Any]:
        return {"winner": self.winner.name, "why": self.why, "t": self.t}

    @staticmethod
    def restore(d: dict[str, Any]) -> Result | None:
        try:
            return Result(Side[d["winner"]], str(d["why"]), float(d["t"]))
        except (KeyError, TypeError, ValueError):
            return None


def army(state: CampaignState, side: Side) -> int:
    """The side's manoeuvre vehicles left."""
    return sum(strength(u) for u in state.ground_units.values() if u.side is side and u.role in MANEUVER)


def held(state: CampaignState, side: Side) -> int:
    return sum(1 for o in state.objectives.values() if o.owner is side)


def aircraft_lost(state: CampaignState, side: Side) -> int:
    return sum(1 for q in state.squadrons.values() if q.side is side
               for a in q.airframes if a.state is AirframeState.LOST)


@dataclass
class Start:
    """What the sides started with: their armies (``army``) and objectives held."""
    army: dict[Side, int]
    held: dict[Side, int]

    @staticmethod
    def of(state: CampaignState) -> Start:
        return Start({s: army(state, s) for s in (Side.BLUE, Side.RED)},
                     {s: held(state, s) for s in (Side.BLUE, Side.RED)})


def other(side: Side) -> Side:
    return Side.RED if side is Side.BLUE else Side.BLUE


class Victory:
    """Ends the war when a side meets one of its ``rules`` (see the module docstring).

    ``start``: what the sides started with, for the shares and the summary (by default, the state
    as it is now); kept in the save from the first time, so a changed scenario file doesn't move them.
    ``on_end``: told once, when a side wins."""
    name = "victory"

    def __init__(self, state: CampaignState, theater: Theater | None, rules: dict[Side, WinRule], *,
                 start: Start | None = None, side_names: dict[Side, str] | None = None,
                 on_end: Callable[[Result], None] | None = None) -> None:
        self.state, self.theater, self.rules = state, theater, rules
        self.names = side_names or {}
        self.on_end = on_end
        start = start or Start.of(state)
        self.start_army, self.start_held = dict(start.army), dict(start.held)
        self.result: Result | None = None

    # ---------- System ----------

    def export(self) -> dict[str, Any]:
        return {"start_army": {s.name: n for s, n in self.start_army.items()},
                "start_held": {s.name: n for s, n in self.start_held.items()},
                "result": self.result.export() if self.result else None}

    def restore(self, data: dict[str, Any]) -> None:
        for key in ("start_army", "start_held"):
            saved = data.get(key) or {}
            mine = getattr(self, key)
            for s in (Side.BLUE, Side.RED):
                if isinstance(saved.get(s.name), int):
                    mine[s] = saved[s.name]
        self.result = Result.restore(data.get("result") or {})

    def on_hello(self, hello: Any, new_run: bool) -> None:
        pass

    def on_event(self, data: dict[str, Any]) -> None:
        pass

    def advance(self, t0: float, t1: float) -> None:
        self.check(t1)

    async def tick(self) -> None:
        pass

    # ---------- the war's end ----------

    @property
    def over(self) -> bool:
        return self.result is not None

    def side_name(self, side: Side) -> str:
        return self.names.get(side) or side.name.capitalize()

    def obj_name(self, oid: str) -> str:
        o = self.theater.objectives.get(oid) if self.theater else None
        return o.name if o else oid

    def share(self, side: Side) -> float:
        """The side's army left, as a share of its start (1 if it started with none)."""
        n0 = self.start_army.get(side, 0)
        return army(self.state, side) / n0 if n0 else 1.0

    def why_won(self, side: Side, t: float) -> str:
        """How ``side`` has won by now ("" if it hasn't)."""
        r = self.rules.get(side)
        if r is None:
            return ""
        objs = self.state.objectives
        if r.hold and all(oid in objs and objs[oid].owner is side for oid in r.hold):
            names = [self.obj_name(oid) for oid in r.hold]
            what = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
            return f"{self.side_name(side)} holds {what}"
        enemy = other(side)
        if r.enemy_army_below is not None and self.start_army.get(enemy) and self.share(enemy) < r.enemy_army_below:
            return (f"{self.side_name(enemy)}'s army is broken: {army(self.state, enemy)} of its "
                    f"{self.start_army[enemy]} vehicles left")
        if r.after_days is not None and t >= r.after_days * DAY_S:
            return f"{self.side_name(side)} held out for {r.after_days:g} days"
        return ""

    def check(self, t: float) -> Result | None:
        """The result, if a side has won by ``t`` (the first to; ties go to blue, the side players fly)."""
        if self.result is not None:
            return self.result
        for side in (Side.BLUE, Side.RED):
            why = self.why_won(side, t)
            if why:
                self.result = Result(side, why, t)
                log.info("VICTORY %s wins at T+%dh: %s", side.name, int(t // 3600), why)
                if self.on_end is not None:
                    self.on_end(self.result)
                break
        return self.result

    # ---------- what players see ----------

    def headline(self) -> str:
        """"Campaign over: Syria wins" (empty while the war goes on)."""
        return f"Campaign over: {self.side_name(self.result.winner)} wins" if self.result else ""

    def summary(self) -> list[str]:
        """The campaign-over summary (empty while the war goes on)."""
        if self.result is None:
            return []
        r, st = self.result, self.state
        b, red = Side.BLUE, Side.RED
        day = int(r.t // DAY_S) + 1
        return [f"{self.headline()} on day {day}",
                r.why[:1].upper() + r.why[1:],
                f"Objectives: {self.side_name(b)} {held(st, b)} (started with {self.start_held[b]}), "
                f"{self.side_name(red)} {held(st, red)} ({self.start_held[red]})",
                f"Army left: {self.side_name(b)} {army(st, b)} of {self.start_army[b]} vehicles, "
                f"{self.side_name(red)} {army(st, red)} of {self.start_army[red]}",
                f"Aircraft lost: {self.side_name(b)} {aircraft_lost(st, b)}, {self.side_name(red)} {aircraft_lost(st, red)}"]

    def goals(self) -> list[str]:
        """What ends the war, for Status while it goes on."""
        out = []
        for side, r in self.rules.items():
            ways = []
            if r.hold:
                ways.append("hold " + ", ".join(self.obj_name(o) for o in r.hold))
            if r.enemy_army_below is not None:
                enemy = other(side)
                ways.append(f"{self.side_name(enemy)}'s army below {r.enemy_army_below:.0%} "
                            f"(now {self.share(enemy):.0%})")
            if r.after_days is not None:
                ways.append(f"hold out {r.after_days:g} days (day {int(self.state.clock // DAY_S) + 1} now)")
            if ways:
                out.append(f"{self.side_name(side)} wins: " + "; or ".join(ways))
        return out

    def status_lines(self) -> list[str]:
        return self.summary() if self.result else self.goals()
