"""Light flak and shoulder-launched missiles along the front (backlog item 8), so flying low there has a price.

A town or airbase next to the enemy's ground gets its **front kit**, on top of its garrison (part of the
same formation: ``GroundUnit.kit``): a few light guns, and about two thirds of them one or two MANPADS teams
as well. Which ones, and how much, is each place's own (seeded). Not the towns behind the front, so there's a way in low:
that was the trouble with an Igla at every town (it made all low flying near towns lethal and hid where the real air
defence is).

- There from the start of the war; a place that comes to be at the front, or changes hands, gets it ``ARRIVE_S`` later.
- What's destroyed is made up ``RENEW_S`` after it was last filled, if there's no battle there.
- Once the front has moved on, it leaves.
- Never changed while the garrison is in DCS, where players would see it.

The moving formations have gun trucks and short range SAM vehicles of their own (campaign/templates.py): soldiers on
foot would slow a whole column to their pace.

Players are told in general, as they'd be: the kneeboard and a flight's details in the briefing room name the places at the front near its
route, not which have missiles. A MANPADS seen fired is reported to everybody (``launch_text``).
"""
from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Any, Iterable

from . import variety
from .bubble import strength
from .model import GroundUnit, ObjectiveType, Pos, Side, SpawnState

if TYPE_CHECKING:
    from .ground_war import GroundWar

log = logging.getLogger("campaign")

HOUR_S = 3600.0
ARRIVE_S, RENEW_S = 3 * HOUR_S, 24 * HOUR_S
MANPADS = {Side.RED: "SA-18 Igla manpad", Side.BLUE: "Soldier stinger"}
MANPADS_CHANCE = 0.65
MANPADS_COUNT = (1, 2)
GUNS = {Side.RED: {"ZU-23 Emplacement": 3, "ZU-23 Emplacement Closed": 2, "Ural-375 ZU-23": 2, "S-60_Type59_Artillery": 1},
        Side.BLUE: {"Vulcan": 3, "bofors40": 1, "M45_Quadmount": 1}}
GUN_COUNT = {Side.RED: (2, 4), Side.BLUE: (1, 2)}   # an airbase has its own guns already (ground_war.airbase_ad)
LOW_FT = 12_000              # above this they don't reach (an Igla's ceiling is 11,500 ft over the ground)
NEAR_M = 9_000.0             # a place this close to a route: a team at its edge can reach it
REPORT_S = 6 * HOUR_S        # a place's missiles are reported again after this


def kit_for(oid: str, side: Side, airbase: bool, seed: Any) -> dict[str, int]:
    """A place's front kit: DCS type -> count."""
    pool = GUNS.get(side)
    if pool is None:
        return {}
    rng = variety.rng(str(seed), f"front_ad:{oid}:{side.name}")
    out: dict[str, int] = {}
    if not airbase:
        kinds = [rng.choices(list(pool), weights=list(pool.values()))[0] for _ in range(2)]
        for i in range(rng.randint(*GUN_COUNT[side])):
            out[kinds[i % 2]] = out.get(kinds[i % 2], 0) + 1
    if rng.random() < MANPADS_CHANCE:
        out[MANPADS[side]] = rng.randint(*MANPADS_COUNT)
    return out


class FrontAD:
    """Owned by the GroundWar: ``hour`` once an hour (and at the start)."""

    def __init__(self, war: GroundWar) -> None:
        self.w = war
        self.since: dict[str, float] | None = None     # place -> at the front, in these hands, since then; None: not begun
        self.held: dict[str, str] = {}                 # place -> whose it was then
        self.reported: dict[str, float] = {}

    def export(self) -> dict[str, Any]:
        return {"since": self.since, "held": self.held}

    def restore(self, data: dict[str, Any]) -> None:
        self.since = data.get("since")
        self.held = dict(data.get("held") or {})

    def hour(self) -> None:
        now, w = self.w.state.clock, self.w
        first, self.since = self.since is None, self.since or {}
        front = {oid: w.owner(oid) for side in (Side.BLUE, Side.RED) for oid in w.front(side)}
        for oid in [o for o in self.since if o not in front or self.held.get(o) != front[o].name]:
            del self.since[oid]
            self.held.pop(oid, None)
        for oid, side in sorted(front.items()):
            if w.objs[oid].type not in (ObjectiveType.CITY, ObjectiveType.AIRBASE):
                continue
            at = self.since.setdefault(oid, now - ARRIVE_S if first else now)
            self.held[oid] = side.name
            g = w.garrison(oid)
            if g is None or g.spawn is not SpawnState.AGGREGATED or oid in w.state.battles or now - at < ARRIVE_S:
                continue
            if not g.kit_at:
                self._add(g, kit_for(oid, side, w.objs[oid].type is ObjectiveType.AIRBASE, w.seed), now)
            elif now - g.kit_at >= RENEW_S:
                self._renew(g, now)
        for g in w.units():
            if g.kit_at and g.location_id not in front and g.spawn is SpawnState.AGGREGATED:
                self._leave(g)

    def _add(self, g: GroundUnit, kit: dict[str, int], now: float) -> None:
        g.kit, g.kit_at = dict(kit), max(now, 1.0)
        g.kit_base = {t: g.composition.get(t, 0) for t in kit}
        for t, n in kit.items():
            g.composition[t] = g.composition.get(t, 0) + n
        g.full = (g.full or strength(g)) + sum(kit.values())
        g.sited, g.spots = False, []        # its places are looked for again, with these
        log.info("WAR %s gets %s", g.name, ", ".join(f"{n} {t}" for t, n in kit.items()) or "no front kit")

    def _renew(self, g: GroundUnit, now: float) -> None:
        """What it's short of: the kit's part of each type (the garrison's own of a type count as lost first)."""
        g.kit_at = now
        new = {t: n - g.composition.get(t, 0) for t, n in g.kit.items() if g.composition.get(t, 0) < n}
        if not new:
            return
        for t, n in new.items():
            g.composition[t] = g.composition.get(t, 0) + n
        g.sited, g.spots = False, []
        log.info("WAR %s gets %s to make up its losses", g.name, ", ".join(f"{n} {t}" for t, n in new.items()))

    def _leave(self, g: GroundUnit) -> None:
        for t, n in g.kit.items():          # what's left of it: never the garrison's own
            left = max(0, g.composition.get(t, 0) - g.kit_base.get(t, 0))
            g.composition[t] = g.composition.get(t, 0) - min(n, left)
            if g.composition[t] <= 0:
                del g.composition[t]
        g.full = max(strength(g), g.full - sum(g.kit.values()))
        g.kit, g.kit_base, g.kit_at = {}, {}, 0.0
        g.sited, g.spots = False, []

    # ---------- reports ----------

    def on_event(self, data: dict[str, Any]) -> None:
        """A shoulder-launched missile fired at an aircraft: the side it's fired at hears where from."""
        sh = data.get("shooter") or {}
        if data.get("kind") != "shot" or sh.get("type") not in MANPADS.values():
            return
        from .protocol import PREFIX_GROUND, parse_dcs_name
        name = parse_dcs_name(sh.get("name"))
        g = self.w.state.ground_units.get(name.model_id) if name is not None and name.prefix == PREFIX_GROUND else None
        if g is None or g.side is not Side.RED or not g.location_id:   # players fly for blue
            return
        now = self.w.state.clock
        if now - self.reported.get(g.location_id, -math.inf) < REPORT_S:
            return
        self.reported[g.location_id] = now
        self.w.notify(launch_text(self.w.oname(g.location_id)))


def launch_text(place: str) -> str:
    return f"shoulder-launched missile fired near {place}: stay above {LOW_FT:,} ft there"


def front_places(state: Any, theater: Any, side: Side) -> list[str]:
    """The enemy's towns and airbases next to ``side``'s ground."""
    def owner(oid: str) -> Side | None:
        o = state.objectives.get(oid)
        return o.owner if o is not None else None
    enemy = Side.RED if side is Side.BLUE else Side.BLUE
    out = {x for ln in theater.links for x, y in ((ln.a, ln.b), (ln.b, ln.a)) if owner(x) is enemy and owner(y) is side}
    return sorted(o for o in out if theater.objectives[o].type in (ObjectiveType.CITY, ObjectiveType.AIRBASE))


def low_places(state: Any, theater: Any, side: Side, route: Iterable[Pos]) -> list[str]:
    """The names of those within reach of a route, nearest its last point but one (the target, before home) first."""
    pts = list(route)
    if not pts:
        return []

    def off(p: Pos) -> float:
        def one(a: Pos, b: Pos) -> float:
            dx, dy = b.x - a.x, b.y - a.y
            t = max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy or 1.0)))
            return math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy)
        return min((one(a, b) for a, b in zip(pts, pts[1:])), default=math.hypot(p.x - pts[0].x, p.y - pts[0].y))
    near = [(d, theater.objectives[o].name) for o in front_places(state, theater, side) if (d := off(theater.objectives[o].pos)) <= NEAR_M]
    return [n for _, n in sorted(near)]


def low_text(names: list[str], most: int = 3) -> str:
    """"Light flak, perhaps shoulder-launched missiles, below 12,000 ft near Nawa, Jasim and 2 more"."""
    if not names:
        return ""
    shown, more = names[:most], len(names) - most
    where = ", ".join(shown) + (f" and {more} more" if more > 0 else "")
    return f"Light flak, perhaps shoulder-launched missiles, below {LOW_FT:,} ft near {where}"
