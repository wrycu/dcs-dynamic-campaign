"""What makes one campaign of a scenario unlike another: its seed (``CampaignState.seed``, the
campaign's id).

- ``pick``: one of a few authored options (where a formation stages, where a squadron is based):
  the first with no seed (a scenario checked or drawn on its own), else one per campaign.
- ``lean``: a campaign's standing preference for one target over another of the same worth, in
  ``[-spread, spread]``; 0 with no seed. The same all campaign long, so a side doesn't change its
  mind hour to hour: the strategy (goal, what matters most) stays, which of the similar targets
  goes first changes.

Each draw depends only on the seed and its key, so adding a draw elsewhere moves no other.
"""
from __future__ import annotations

import random
from typing import Sequence, TypeVar

T = TypeVar("T")


def rng(seed: str, key: str) -> random.Random:
    return random.Random(f"variety:{seed}:{key}")


def pick(seed: str, key: str, options: Sequence[T], avoid: set | frozenset = frozenset()) -> T:
    """One of ``options`` for this campaign; with ``avoid``, one not in it where there is one
    (formations spread over their staging areas rather than piling into one)."""
    if not options:
        raise ValueError(f"{key}: no options")
    if not seed:
        free = [o for o in options if o not in avoid]
        return (free or list(options))[0]
    r = rng(seed, key)
    order = list(options)
    r.shuffle(order)
    return next((o for o in order if o not in avoid), order[0])


def sample(seed: str, key: str, options: Sequence[T], n: int) -> list[T]:
    """``n`` of ``options`` (all if fewer) for this campaign; the first ``n`` with no seed."""
    if not seed:
        return list(options)[:n]
    return rng(seed, key).sample(list(options), min(n, len(options)))


def lean(seed: str, key: str, spread: float) -> float:
    """This campaign's preference for ``key``, in [-spread, spread]; 0 with no seed."""
    return rng(seed, key).uniform(-spread, spread) if seed else 0.0
