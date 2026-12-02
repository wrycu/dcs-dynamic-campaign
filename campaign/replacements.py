"""New aircraft for the squadrons (backlog item 9, step d).

Each side gets ``SideState.aircraft_per_day`` new aircraft a day (the scenario's
``replacements_per_day``), built up hour by hour (``SideState.aircraft_due``) and delivered one at a
time: each as a new airframe, with a new number and tail, ready, to the squadron furthest below its
full strength (``Squadron.strength``, its aircraft at the start) whose base can take it (held, its
runway working). None goes over strength. With nowhere to send them, at most ``BANK`` wait.

The war pauses between sessions (roadmap D1), so they come only in campaign time.
"""
from __future__ import annotations

import logging
from typing import Callable

from .model import CampaignState, Side, Squadron

log = logging.getLogger("campaign")

BANK = 3.0           # aircraft a side can have waiting with no squadron to take them
RUNWAY_OK = 0.4      # a base whose runway works less than this can't take new aircraft


def deliver(state: CampaignState, t0: float, t1: float, runway: Callable[[Squadron], float]) -> list[tuple[Squadron, int]]:
    """The new aircraft from ``t0`` to ``t1``: (squadron, airframe number) each."""
    out: list[tuple[Squadron, int]] = []
    for side, ss in state.sides.items():
        if ss.aircraft_per_day <= 0 or t1 <= t0:
            continue
        ss.aircraft_due += ss.aircraft_per_day * (t1 - t0) / 86400
        while ss.aircraft_due >= 1 - 1e-9:   # (hours of fractions don't quite add up to whole ones)
            sq = _neediest(state, side, runway)
            if sq is None:
                ss.aircraft_due = min(ss.aircraft_due, BANK)
                break
            a = sq.add_airframe()
            ss.aircraft_due = max(0.0, ss.aircraft_due - 1)
            out.append((sq, a.n))
            log.info("SUPPLY %s gets a new %s, %s (%d of %d)", sq.name, sq.aircraft_type, sq.tail(a.n), sq.alive(),
                     sq.strength)
    return out


def _neediest(state: CampaignState, side: Side, runway: Callable[[Squadron], float]) -> Squadron | None:
    """The side's squadron furthest below its full strength that can take a new aircraft."""
    own = [sq for sq in state.squadrons.values() if sq.side is side and sq.alive() < sq.strength
           and (o := state.objectives.get(sq.base_id)) is not None and o.owner is side and runway(sq) >= RUNWAY_OK]
    return min(own, key=lambda sq: (sq.alive() / sq.strength, sq.id), default=None)
