"""Bays for damaged aircraft in an airfield's maintenance hangars (backlog item 9, step c).

A squadron's damaged aircraft are parked out of the way, under cover, being repaired: in the
airfield's hangars first, then its hardened shelters, then its farthest spots (campaign/dressing.py).
A hangar here is a scenery building whose type names it one (``HANGAR_WORDS``) and isn't a hardened
shelter or a wreck (``NOT_WORDS``): Syria's open_hangar_small and _big, hangar_cover (a canopy),
airport hangars, hangar_type_1 and the like. Its footprint is the model's box (campaign/model_boxes.py,
by campaign/ride.py ``footprints``). A jet goes in nose along whichever of the hangar's sides fits
it, nose towards the nearest taxiway (the door, most likely): WALL_M off the walls and GAP_M between
jets, side by side as many as fit (at most ``MAX_PER``); in a shallow one its tail at the back wall
and its nose out of the open front by up to NOSE_OUT_M (Prince Hassan's airport hangars, 17.6 m
deep, take a 17.1 m Hornet that way). DCS can't say whether a hangar's doors are
open: a jet in a closed one isn't seen, but it is out of the way.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from .model import Pos

HANGAR_WORDS = ("hangar",)
NOT_WORDS = ("covered", "crash", "gate", "interior", "box", "tank", "industrial", "arch", "long", "ground",
             "shelter", "ukrytie")
# Hangars a jet inside can be seen in: open-fronted sheds and canopies. Others (an airport's hangar,
# Akrotiri's) are closed buildings: Run 62 put two damaged jets in Prince Hassan's airport hangars
# and nobody could find them. Only these are used.
OPEN_WORDS = ("open_hangar", "hangar_cover", "hangar_type_1")
WALL_M = 1.0          # a jet in a hangar keeps this far off its walls...
GAP_M = 2.0           # ...and this far from the next one
NOSE_OUT_M = 2.0      # its nose may stick out of the front this far
MAX_PER = 3           # jets in one hangar at most


@dataclass(frozen=True)
class Bay:
    key: str          # the hangar's position and the bay's number, stable from mission to mission
    pos: Pos
    heading: float    # radians from north
    hangar: str       # its type


def is_hangar(type_name: str) -> bool:
    """A hangar a damaged jet can go in and be seen: open (``OPEN_WORDS``), not a shelter or a wreck."""
    t = type_name.lower()
    return any(w in t for w in HANGAR_WORDS) and not any(w in t for w in NOT_WORDS) and any(w in t for w in OPEN_WORDS)


def bays(footprints: Iterable[Any], length: float, span: float,
         toward: Callable[[Pos], Pos | None] = lambda p: None) -> list[Bay]:
    """Bays for a jet ``length`` x ``span`` in the hangars among ``footprints``
    (campaign/ride.py ``Footprint``s with corners). ``toward(p)``: the nearest taxiway point to
    ``p``, which the noses point at (None: either way)."""
    out: list[Bay] = []
    for fp in footprints:
        if not fp.corners or len(fp.corners) != 4 or not is_hangar(fp.type):
            continue
        c0, c1, _, c3 = fp.corners
        a = (c1.x - c0.x, c1.y - c0.y)
        b = (c3.x - c0.x, c3.y - c0.y)
        la, lb = math.hypot(*a), math.hypot(*b)
        if not la or not lb:
            continue
        centre = Pos(sum(c.x for c in fp.corners) / 4, sum(c.y for c in fp.corners) / 4)
        best = None
        for along, across, l_al, l_ac in ((a, b, la, lb), (b, a, lb, la)):
            if l_al < length + WALL_M - NOSE_OUT_M:
                continue
            n = min(MAX_PER, int((l_ac - 2 * WALL_M + GAP_M) // (span + GAP_M)))
            if n >= 1 and (best is None or n > best[0]):
                best = (n, along, across, l_al, l_ac)
        if best is None:
            continue
        n, along, across, l_al, l_ac = best
        u = (along[0] / l_al, along[1] / l_al)
        v = (across[0] / l_ac, across[1] / l_ac)
        door = toward(centre)
        if door is not None and (door.x - centre.x) * u[0] + (door.y - centre.y) * u[1] < 0:
            u = (-u[0], -u[1])
        heading = math.atan2(u[1], u[0]) % (2 * math.pi)
        # Centred; or, too shallow for that, the tail WALL_M off the back wall (the nose out the front).
        fwd = 0.0 if l_al >= length + 2 * WALL_M else (WALL_M + length / 2) - l_al / 2
        pitch = span + GAP_M
        for k in range(n):
            off = (k - (n - 1) / 2) * pitch
            p = Pos(centre.x + v[0] * off + u[0] * fwd, centre.y + v[1] * off + u[1] * fwd)
            out.append(Bay(f"{fp.type.lower()}@{round(centre.x)},{round(centre.y)}#{k + 1}", p, heading, fp.type))
    return out
