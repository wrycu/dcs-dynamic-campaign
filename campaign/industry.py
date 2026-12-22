"""What the industrial sites do for the war (backlog item 15): a side's sites working, or not.

- **Factories** make its new vehicles (``SideState.vehicles_per_day``): with all of them gone,
  ``IMPORTED`` of them still come, from abroad.
- **Refineries and fuel depots** (half each) restock its airfields' fuel: with all gone, at
  ``FUEL_LEFT`` of the usual rate. Ammunition isn't theirs.
- **Power plants and substations** feed what's within ``POWER_M`` of them: with those dead, factories
  there make ``UNPOWERED`` of their usual, and runways are repaired at that rate. A place with none of
  its side's near has its own generators.

Only the sites a side holds count, so one taken by the enemy neither helps nor hurts, and a side with
no factories at all gets its vehicles from abroad as before. Dams do nothing yet.
"""
from __future__ import annotations

import math

from .model import CampaignState, ObjectiveDef, ObjectiveType, Side

IMPORTED = 0.4        # of the new vehicles, with every factory gone
FUEL_LEFT = 0.25      # of the fuel restocking, with every refinery and fuel depot gone
UNPOWERED = 0.5       # of a factory's output, and of runway repairs, with the power near it gone
POWER_M = 60_000.0
POWER = (ObjectiveType.POWER_PLANT, ObjectiveType.SUBSTATION)
FUEL = (ObjectiveType.REFINERY, ObjectiveType.FUEL_DEPOT)

# What each does, for the war map.
DOES = {
    ObjectiveType.FACTORY: "Makes new vehicles",
    ObjectiveType.REFINERY: "Supplies airfields' fuel",
    ObjectiveType.FUEL_DEPOT: "Supplies airfields' fuel",
    ObjectiveType.POWER_PLANT: "Powers factories and runway repairs within 30 nm",
    ObjectiveType.SUBSTATION: "Powers factories and runway repairs within 30 nm",
}

Objs = dict[str, ObjectiveDef]


def sites(state: CampaignState, objs: Objs, side: Side, *types: ObjectiveType) -> list[str]:
    return [oid for oid, os_ in state.objectives.items() if os_.owner is side and oid in objs and objs[oid].type in types
            and objs[oid].features]


def _works(state: CampaignState, objs: Objs, ids: list[str]) -> float:
    """How much of them works, 0 to 1 (1 if there are none)."""
    return sum(state.objectives[i].function(objs[i]) for i in ids) / len(ids) if ids else 1.0


def powered_by(state: CampaignState, objs: Objs, oid: str) -> list[str]:
    """The power plants and substations of its side near a place."""
    p = objs[oid].pos
    return [i for i in sites(state, objs, state.objectives[oid].owner, *POWER)
            if math.hypot(objs[i].pos.x - p.x, objs[i].pos.y - p.y) <= POWER_M]


def power(state: CampaignState, objs: Objs, oid: str) -> float:
    """What a place gets done with the power it has: 1, down to ``UNPOWERED``."""
    return UNPOWERED + (1 - UNPOWERED) * _works(state, objs, powered_by(state, objs, oid))


def vehicles(state: CampaignState, objs: Objs, side: Side) -> float:
    """The share of its new vehicles a side gets."""
    own = sites(state, objs, side, ObjectiveType.FACTORY)
    if not own:
        return 1.0
    made = sum(state.objectives[i].function(objs[i]) * power(state, objs, i) for i in own) / len(own)
    return IMPORTED + (1 - IMPORTED) * made


def fuel(state: CampaignState, objs: Objs, side: Side) -> float:
    """The rate a side's airfields' fuel is restocked at, of the usual."""
    kinds = [ids for t in FUEL if (ids := sites(state, objs, side, t))]
    if not kinds:
        return 1.0
    return FUEL_LEFT + (1 - FUEL_LEFT) * sum(_works(state, objs, ids) for ids in kinds) / len(kinds)


def worth(state: CampaignState, objs: Objs, side: Side) -> dict[str, float]:
    """What each of a side's sites is worth to it, whole: about the share of its vehicles, fuel or
    repairs it would lose with it."""
    out: dict[str, float] = {}
    factories = sites(state, objs, side, ObjectiveType.FACTORY)
    for i in factories:
        out[i] = (1 - IMPORTED) / len(factories)
    kinds = [ids for t in FUEL if (ids := sites(state, objs, side, t))]
    for ids in kinds:
        for i in ids:
            out[i] = (1 - FUEL_LEFT) / len(kinds) / len(ids)
    bases = {sq.base_id for sq in state.squadrons.values() if sq.side is side
             and sq.base_id in state.objectives and state.objectives[sq.base_id].owner is side and sq.base_id in objs}
    for place, share in [(i, out[i]) for i in factories] + [(b, 0.5 / len(bases)) for b in sorted(bases)]:
        near = powered_by(state, objs, place)
        for i in near:
            out[i] = out.get(i, 0.0) + share * (1 - UNPOWERED) / len(near)
    return out
