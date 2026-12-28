"""Air goals: what a side's strikes work towards for days, not a target at a time.

A side that plans offensively (campaign/planner.py) has one goal at a time (``CampaignState.air_goals``):

- **airbase:** shut one down: its runway cut or its squadrons driven off to other bases, for ``HOLD_S``;
- **supply:** cut a depot's supply to the army: the depot short of stock and the bridges on its roads to
  the formations it feeds down, ``SUPPLY_SHARE`` of them, for ``SUPPLY_HOLD_S``;
- **industry:** knock out a site and the nearest to it (``INDUSTRY_MAX`` in all): done as soon as they're out.

Its targets are the planner's own strike targets, worth ``GOAL_SCORE`` more while it lasts, and so is a
look at what a strike did to them; a package sent at one puts all its strike flights on it. They're
only struck when the planner would anyway: when they work again, or their result isn't awaited (but for a
supply goal's depot, ``presses``: it's restocked too fast to wait). So a goal
means coming back to a target until the job is done, and the rest of the strikes go elsewhere meanwhile.

Everything goes by what the side believes (campaign/intel.py), as the planner does. A goal is over when
it's done, when our army has its first target, or, called off, ``MAX_S`` after it was set or
after ``STALL_S`` of wanting to strike it and not planning one (nothing gets through) with it undone.
It isn't taken up again for ``AGAIN_S``, and another kind goes first the next time.
"""
from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Any, Callable

from . import damage, variety
from .ground_war import DEPOT_STORE
from .model import AirGoal, CampaignState, ObjectiveDef, ObjectiveType, Side

if TYPE_CHECKING:
    from .planner import Planner, Task

log = logging.getLogger(__name__)

GOAL_SCORE = 4.0
HOLD_S = 24 * 3600.0
SUPPLY_HOLD_S = 12 * 3600.0
MAX_S = 4 * 86400.0
STALL_S = 18 * 3600.0
AGAIN_S = 5 * 86400.0
SUPPLY_SHARE = 0.75
SUPPLY_MAX = 5              # a supply goal's targets: the depot and this many less one of its bridges
INDUSTRY_MAX = 2
INDUSTRY_M = 60_000.0
AGAIN_KIND = 0.6            # the last goal's kind counts this much for the next
GOAL_LEAN = 0.3             # each campaign's own preference, either way (campaign/variety.py)
RUNWAY_OUT = 0.65           # a runway working no better than this is cut: most jets can't take off (campaign/basing.py)
STOCK_OUT = 0.65            # a depot this short supplies its formations that much less
SITE_OUT = 0.5              # half of it destroyed

Objs = dict[str, ObjectiveDef]


def is_out(state: CampaignState, objs: Objs, intel: Any, side: Side, oid: str) -> bool:
    """Whether a goal's target is out of action, as ``side`` believes, or ours."""
    os_, o = state.objectives.get(oid), objs.get(oid)
    if os_ is None or o is None or os_.owner is side:
        return True
    seen = (intel.believed(side, oid) if intel is not None else None) or {}
    if o.type is ObjectiveType.AIRBASE:
        return float(seen.get("runway", os_.function(o))) <= RUNWAY_OUT or not any(
            sq.base_id == oid and sq.side is not side and sq.aircraft_ready > 0 for sq in state.squadrons.values())
    if o.type is ObjectiveType.DEPOT:
        return float(seen.get("stock", 1 - os_.stores.get(DEPOT_STORE, 0.0))) < STOCK_OUT
    if o.type is ObjectiveType.BRIDGE:
        return bool(seen.get("down", os_.feature_damage.get("span", 0.0) > 0))
    return 1 - float(seen.get("damage", 1 - os_.function(o))) < SITE_OUT


def out(state: CampaignState, objs: Objs, intel: Any, side: Side, goal: AirGoal) -> int:
    """How many of the goal's targets are out."""
    return sum(is_out(state, objs, intel, side, t) for t in goal.targets)


class AirGoals:
    """The goals' side of a ``Planner``."""

    def __init__(self, planner: "Planner") -> None:
        self.p = planner
        self.state = planner.state
        self.past: list[tuple[str, str, str, float]] = []    # side, kind, first target, when it was over
        self.told: Callable[[Side, str], None] | None = None   # a goal set or over, in words

    def export(self) -> list[list[Any]]:
        return [list(x) for x in self.past]

    def restore(self, data: Any) -> None:
        self.past = [(str(s), str(k), str(t), float(at)) for s, k, t, at in data or []]

    # ---------- each hour's plan ----------

    def step(self, side: Side, tasks: list["Task"], risk: Callable[["Task"], float]) -> AirGoal | None:
        """The side's goal for this plan: the one it has, if it isn't over, else a new one from ``tasks``."""
        goal = self.state.air_goals.get(side)
        if goal is not None:
            if not any(t.mission == "STRIKE" and t.target_id in goal.targets for t in tasks):
                goal.strike_at = self.state.clock     # nothing there to strike now, or its result's awaited: not stuck
            over = self._over(side, goal)
            if over is None:
                return goal
            del self.state.air_goals[side]
            self.past.append((side.name, goal.kind, goal.targets[0], self.state.clock))
            self.past = [x for x in self.past if x[3] > self.state.clock - AGAIN_S]
            self._say(side, f"{goal.text}: {over}")
        goal = self._new(side, tasks, risk)
        if goal is not None:
            self.state.air_goals[side] = goal
            self._say(side, f"New air goal: {goal.text}")
        return goal

    def _say(self, side: Side, text: str) -> None:
        log.info("GOAL %s: %s", side.name.lower(), text)
        if self.told is not None:
            self.told(side, text)

    def _over(self, side: Side, goal: AirGoal) -> str | None:
        """How the goal ended, or None: it goes on."""
        now = self.state.clock
        own = self.state.objectives.get(goal.targets[0])
        if own is None or own.owner is side:
            return "our army has it"
        n = out(self.state, self.p.objs, self.p.intel, side, goal)
        done = n >= (SUPPLY_SHARE if goal.kind == "supply" else 1.0) * len(goal.targets)
        if done:
            goal.held_s += now - goal.seen_at
        goal.seen_at = now
        if done and (goal.kind == "industry" or goal.held_s >= (SUPPLY_HOLD_S if goal.kind == "supply" else HOLD_S)):
            return "done"
        if now - goal.since >= MAX_S or (not done and now - max(goal.since, goal.strike_at) >= STALL_S):
            return "called off"
        return None

    def struck(self, side: Side, target_id: str) -> None:
        """A strike on ``target_id`` is planned."""
        goal = self.state.air_goals.get(side)
        if goal is not None and target_id in goal.targets:
            goal.strike_at = self.state.clock

    def presses(self, side: Side, target_id: str) -> bool:
        """Strike it again without waiting to hear how the last one went: a supply goal's depot, which is
        restocked faster than strikes and looks at it take turns."""
        goal = self.state.air_goals.get(side)
        return goal is not None and goal.kind == "supply" and target_id == goal.targets[0]

    # ---------- choosing one ----------

    def _new(self, side: Side, tasks: list["Task"], risk: Callable[["Task"], float]) -> AirGoal | None:
        from .planner import MAX_RISK, RISK_WEIGHT
        strikes = {t.target_id: t for t in tasks if t.mission == "STRIKE" and t.target_id in self.p.objs}
        lately = {(s, k, t) for s, k, t, _ in self.past}
        last = next((k for s, k, _, _ in reversed(self.past) if s == side.name), None)
        best: tuple[float, str, AirGoal] | None = None
        for oid, t in sorted(strikes.items()):
            kind = {ObjectiveType.AIRBASE: "airbase", ObjectiveType.DEPOT: "supply",
                    ObjectiveType.BRIDGE: ""}.get(self.p.objs[oid].type, "industry")
            if not kind or (side.name, kind, oid) in lately:
                continue
            r = risk(t)
            if r > MAX_RISK:
                continue
            value = t.score / (1 + RISK_WEIGHT * r) * (AGAIN_KIND if kind == last else 1.0) \
                * (1 + variety.lean(self.state.seed, f"goal:{side.name}:{kind}:{oid}", GOAL_LEAN))
            if best is None or value > best[0]:
                now = self.state.clock
                best = (value, oid, AirGoal(kind, [oid], "", now, seen_at=now, strike_at=now))
        if best is None:
            return None
        _, oid, goal = best
        name = self.p.objs[oid].name
        if goal.kind == "airbase":
            goal.text = f"Shut down {name}" + ("" if "air" in name.lower() else " airbase")
        elif goal.kind == "supply":
            goal.targets += [b for b in self.p.supply_bridges(side, oid) if b in strikes][:SUPPLY_MAX - 1]
            goal.text = f"Cut the enemy's supply from {name}" + ("" if "depot" in name.lower() else "'s depot")
        else:
            here = self.p.objs[oid].pos
            near = sorted((math.hypot(o.pos.x - here.x, o.pos.y - here.y), i) for i in strikes
                          if i != oid and (o := self.p.objs[i]).type in damage.LASTING and o.type is not ObjectiveType.BRIDGE)
            goal.targets += [i for d, i in near if d <= INDUSTRY_M][:INDUSTRY_MAX - 1]
            goal.text = f"Knock out {name}" + (" and the industry near it" if len(goal.targets) > 1 else "")
        return goal
