"""Turn an aggregated GroundUnit into a DCS group table for ``spawn_group``.

The layout is deterministic per formation id, so a unit that despawns and respawns in the
same place looks the same. Before a formation's first spawn the spawner moves each vehicle of
this layout to clear ground nearby (the mission's ``clear_spots`` query, see spawner.py) and keeps
the spots in ``GroundUnit.spots``; from then on vehicles spawn on those spots. An airbase
garrison's units with a post in the base's works (``GroundUnit.posts``, campaign/base_works.py)
stand there instead: the first of a type on its type's first post, and so on.
"""
from __future__ import annotations

import math
import random
import zlib
from dataclasses import dataclass
from typing import Iterable

from .catalog import COUNTRY_FOR_SIDE, EARLY_WARNING, SAM_CORE
from .model import GroundRole, GroundUnit, Pos, Side
from .protocol import PREFIX_GROUND, group_name, unit_name

SPACING_M = 40.0
JITTER_M = 8.0
SAM_RING_M = 150.0
STRONGPOINT = 6        # garrison vehicles per strongpoint on the edge of its town
STRONGPOINT_SPACING_M = 20.0
AVOID_M = 8.0            # nobody is put within this of a wreck

OPT_ALARM_STATE, ALARM_RED = 9, 2     # AI.Option.Ground

SKILL_FOR_SIDE = {Side.BLUE: "Good", Side.RED: "Average", Side.NEUTRAL: "Average"}


@dataclass
class GroundSpawn:
    data: dict            # the spawn_group command payload
    unit_types: dict[str, str]  # DCS unit name -> type, to attribute kills


def _rng(unit_id: str) -> random.Random:
    return random.Random(zlib.crc32(unit_id.encode()))


def _expand(composition: dict[str, int]) -> list[str]:
    return [t for t in sorted(composition) for _ in range(max(0, composition[t]))]


def _grid(n: int, rng: random.Random) -> list[tuple[float, float]]:
    """Offsets (forward, right) for n vehicles in a loose block centred on the origin."""
    cols = max(1, math.ceil(math.sqrt(n)))
    rows = math.ceil(n / cols)
    out = []
    for i in range(n):
        r, c = divmod(i, cols)
        out.append(((rows - 1) / 2 * SPACING_M - r * SPACING_M + rng.uniform(-JITTER_M, JITTER_M),
                    c * SPACING_M - (cols - 1) / 2 * SPACING_M + rng.uniform(-JITTER_M, JITTER_M)))
    return out


def _sam(types: list[str], rng: random.Random) -> list[tuple[float, float]]:
    """Radars and command posts in the middle, launchers and everything else on a ring."""
    core = [i for i, t in enumerate(types) if t in SAM_CORE]
    ring = [i for i, t in enumerate(types) if t not in SAM_CORE]
    out: list[tuple[float, float]] = [(0.0, 0.0)] * len(types)
    for k, i in enumerate(core):
        a = 2 * math.pi * k / max(1, len(core))
        rad = 0.0 if len(core) == 1 else 30.0
        out[i] = (rad * math.cos(a), rad * math.sin(a))
    radius = max(SAM_RING_M, len(ring) * SPACING_M / (2 * math.pi))
    start = rng.uniform(0, 2 * math.pi)
    for k, i in enumerate(ring):
        a = start + 2 * math.pi * k / max(1, len(ring))
        out[i] = (radius * math.cos(a), radius * math.sin(a))
    return out


def _perimeter(types: list[str], ring_m: float, rng: random.Random) -> list[tuple[float, float]]:
    """A garrison: strongpoints evenly round a ring (the town's edge), each a mix of its types."""
    k = max(3, min(8, math.ceil(len(types) / STRONGPOINT)))
    start = rng.uniform(0, 2 * math.pi)
    members: list[list[int]] = [[] for _ in range(k)]
    for i in range(len(types)):
        members[i % k].append(i)   # types are sorted, so round-robin mixes them
    out: list[tuple[float, float]] = [(0.0, 0.0)] * len(types)
    for s, idx in enumerate(members):
        a = start + 2 * math.pi * s / k
        cx, cy = ring_m * math.cos(a), ring_m * math.sin(a)
        for j, i in enumerate(idx):
            # A small cluster: a ring of up to 6 around the first.
            if j == 0:
                dx = dy = 0.0
            else:
                b = 2 * math.pi * (j - 1) / max(1, len(idx) - 1)
                dx, dy = STRONGPOINT_SPACING_M * math.cos(b), STRONGPOINT_SPACING_M * math.sin(b)
            out[i] = (cx + dx, cy + dy)
    return out


def _free(places: list[Pos], avoid: Iterable[Pos]) -> list[Pos]:
    return [p for p in places if all(math.hypot(p.x - q.x, p.y - q.y) > AVOID_M for q in avoid)]


def build_ground_spawn(unit: GroundUnit, heading_deg: float | None = None, avoid: Iterable[Pos] = ()) -> GroundSpawn:
    """Build the spawn_group payload for a formation at its current position. ``avoid``: where wrecks lie
    (campaign/wrecks.py): the survivors take the other posts and spots, if there are enough."""
    rng = _rng(unit.id)
    types = _expand(unit.composition)
    if not types:
        raise ValueError(f"ground unit {unit.id} has no vehicles")
    hdg = math.radians(heading_deg if heading_deg is not None else rng.uniform(0, 360))
    is_sam = unit.role in (GroundRole.SAM, GroundRole.AAA)
    ring = unit.role is GroundRole.GARRISON and unit.ring_m > 0
    if ring:
        offsets = _perimeter(types, unit.ring_m, rng)
    else:
        offsets = _sam(types, rng) if is_sam else _grid(len(types), rng)
    cos_h, sin_h = math.cos(hdg), math.sin(hdg)
    # Sited spots, if they cover every vehicle (after losses the first ones are used).
    spots = unit.spots if unit.sited and len(unit.spots) >= len(types) else []
    avoid = [q for q in avoid if math.hypot(q.x - unit.pos.x, q.y - unit.pos.y) < 10_000]
    if avoid and spots and len(free := _free(spots, avoid)) >= len(types):
        spots = free
    posts = {t: _free(ps, avoid) for t, ps in unit.posts.items()} if avoid else unit.posts

    units, unit_types = [], {}
    posted: dict[str, int] = {}
    for i, (t, (fwd, right)) in enumerate(zip(types, offsets), start=1):
        name = unit_name(PREFIX_GROUND, unit.id, i)
        k = posted[t] = posted.get(t, -1) + 1
        post = posts.get(t, [])[k] if k < len(posts.get(t, [])) else None
        if post is not None:   # its post in the base's works, whoever of its type was lost
            x, y = post.x, post.y
        elif i <= len(spots):
            x, y = spots[i - 1].x, spots[i - 1].y
        else:
            # Rotate (forward, right) by the heading: forward is north (+x), right is east (+y).
            x = unit.pos.x + fwd * cos_h - right * sin_h
            y = unit.pos.y + fwd * sin_h + right * cos_h
        if is_sam or ring:
            # Launchers face outward from the site centre; a garrison faces out of its town.
            facing = math.atan2(y - unit.pos.y, x - unit.pos.x) if (fwd or right) else hdg
        else:
            facing = hdg + rng.uniform(-0.15, 0.15)
        units.append({
            "name": name, "type": t, "x": round(x, 1), "y": round(y, 1),
            "heading": round(facing % (2 * math.pi), 4),
            "skill": SKILL_FOR_SIDE.get(unit.side, "Average"),
            "playerCanDrive": False,
        })
        unit_types[name] = t

    data = {
        "category": "ground",
        "country": COUNTRY_FOR_SIDE.get(unit.side, COUNTRY_FOR_SIDE[Side.RED]),
        "group": {
            "name": group_name(PREFIX_GROUND, unit.id),
            "task": "Ground Nothing",
            "units": units,
        },
    }
    if any(t in EARLY_WARNING for t in types):   # antenna up and looking from the start
        u = units[0]
        data["group"]["route"] = {"points": [{
            "x": u["x"], "y": u["y"], "type": "Turning Point", "action": "Off Road", "speed": 0.0, "speed_locked": True, "ETA": 0, "ETA_locked": True,
            "task": {"id": "ComboTask", "params": {"tasks": [{
                "id": "WrappedAction", "enabled": True, "auto": False, "number": 1,
                "params": {"action": {"id": "Option", "params": {"name": OPT_ALARM_STATE, "value": ALARM_RED}}}}]}}}]}
    return GroundSpawn(data, unit_types)
