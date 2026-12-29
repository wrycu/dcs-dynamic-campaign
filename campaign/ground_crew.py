"""Ground crew and equipment round a parked jet, as statics (backlog item 49).

A few **sets**, each a scene round one jet: getting it ready (power, a ladder, a crewman), arming it
(a bomb lift, bombs and ammunition), fuelling it (a fuel truck alongside), checks at the end of a
turnaround, repairing it (light: ladder, tools, a couple of crew; heavy: a generator, lights, a ring
of cones, more crew, sometimes a crash truck), or just parked (a tug at the nose, cones). A jet's set
is named (a squadron's parked jets by their airframe's state, campaign/dressing.py) or picked at
random (weighted, by what the jet is doing); mirrored left/right at random, optional items come and
go, and every item moves and turns a little. Seeded, so the same jet gets the same scene. Inside a
building (a hardened shelter, or a hangar) a set's
"shelter" version, kept inside its walls.

The types are the ones Run 50's gallery made in DCS (the item 49 probe, in git history): the Massun92
asset pack's ground equipment, the carrier tugs, ground vehicles, and soldiers for crew (the
carrier deck crew isn't made by addStaticObject). Sizes are DCS's boxes from that run, for spacing.

Positions are given for a Hornet-sized jet (HORNET_LENGTH x HORNET_SPAN, centred on its parking
spot, nose along its heading) and scaled to other types.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Sequence

from .model import Pos

HORNET_LENGTH, HORNET_SPAN = 17.1, 11.8
JITTER_M = 0.5               # every item moves this much at most
JITTER_DEG = 8.0             # and turns this much
GAP_M = 0.5                  # items keep this far apart (on top of their sizes)
BUILDING_GAP_M = 1.5         # and this far from buildings
# In a hardened shelter, items stay this far inside its outline: from the side walls (the arch's
# earth berm: Run 51 had crates on it and a crewman on its roof, 12 m out from the jet; Syria's
# hangarcovered* outlines are 38 m wide), and from the mouth and the back wall.
SHELTER_SIDE_M = 8.0
SHELTER_END_M = 1.5
HANGAR_WALL_M = 1.5          # in a hangar (straight walls), items stay this far from every wall
TAXIWAY_CLEAR_M = 9.0        # items stay this far off a taxiway's centre line (a fighter's half span and room)
SHELTER_WORDS = ("covered", "shelter", "ukrytie", "bunker", "revet", "arch")   # hardened shelters, not hangars

# Static categories and (length, width) in metres, from Run 50's gallery.
TYPES: dict[str, tuple[str, float, float]] = {
    "AM32a-60_01": ("Fortifications", 3.2, 1.4),       # ground power unit
    "AM32a-60_02": ("Fortifications", 3.5, 1.4),
    "M32-10C_02": ("Fortifications", 3.2, 3.6),        # generator
    "NF-2_LightOn": ("Fortifications", 4.1, 1.9),      # light cart
    "NF-2_LightOff01": ("Fortifications", 2.5, 1.9),
    "TugHarlan": ("Fortifications", 3.7, 1.4),
    "AS32-32A": ("ADEquipment", 4.1, 2.1),             # tow tractor
    "CV_59_MD3": ("ADEquipment", 4.8, 2.0),            # MD-3 tug
    "MJ-1_01": ("Fortifications", 3.9, 1.5),           # bomb lift
    "MJ-1_02": ("Fortifications", 3.7, 1.5),
    "m117_cargo": ("Cargos", 2.2, 1.1),                # bombs on a pallet
    "ammo_cargo": ("Cargos", 1.3, 1.1),
    "M978 HEMTT Tanker": ("Unarmed", 10.0, 2.4),       # fuel truck
    "r11_volvo": ("Fortifications", 11.6, 2.6),        # R-11 refueller
    "P20_01": ("Fortifications", 5.4, 2.5),            # crash truck
    "AS32-p25": ("ADEquipment", 5.4, 2.1),             # fire truck
    "Ladder": ("Fortifications", 1.2, 2.2),
    "Toolbox01": ("Fortifications", 0.8, 0.9),
    "Toolbox02": ("Fortifications", 0.5, 0.9),
    "FireExtinguisher02": ("Fortifications", 1.0, 0.7),
    "Cone01": ("Fortifications", 0.4, 0.4),
    "Jerrycan": ("Fortifications", 0.4, 0.2),
    "Soldier M4": ("Infantry", 0.5, 0.5),
}


@dataclass(frozen=True)
class Item:
    types: tuple[str, ...]      # one is picked
    fwd: float                  # metres ahead of the jet's centre (Hornet-sized)
    right: float                # metres to its right
    turn: float = 0.0           # degrees from the jet's heading
    chance: float = 1.0         # it's there this often
    night: str | None = None    # this type instead at night
    outside: bool = False       # in a building's set: outside it, at its mouth (a fuel truck)
    either: str = ""            # items with the same name here are places for one thing: the first that fits


@dataclass(frozen=True)
class CrewSet:
    name: str
    items: tuple[Item, ...]
    shelter: bool = False       # small enough for a hardened shelter


GPU = ("AM32a-60_01", "AM32a-60_02")
TUGS = ("TugHarlan", "AS32-32A", "CV_59_MD3")
LIFTS = ("MJ-1_01", "MJ-1_02")
CONES_TIPS = (Item(("Cone01",), -1.5, -8.0, chance=0.8), Item(("Cone01",), -1.5, 8.0, chance=0.8))

SETS: dict[str, CrewSet] = {s.name: s for s in (
    CrewSet("before start", (
        Item(GPU, 1.0, -8.5),
        Item(("Ladder",), 3.0, -3.9, turn=90),
        Item(("Soldier M4",), 6.0, -4.5, turn=90, chance=0.8),
        Item(("FireExtinguisher02",), 9.5, -6.5),
        Item(("Toolbox01", "Toolbox02"), 2.5, 3.5, chance=0.6),
        Item(("NF-2_LightOff01",), 9.0, 7.5, turn=-135, chance=0.4, night="NF-2_LightOn"),
        *CONES_TIPS)),
    CrewSet("arming", (
        Item(LIFTS, -0.5, 10.0, turn=-90),
        Item(("m117_cargo",), -4.5, 9.0),
        Item(("ammo_cargo",), -4.5, -8.5),
        Item(("ammo_cargo",), -6.2, -8.5, chance=0.6),
        Item(GPU, 2.0, -8.5),
        Item(("Soldier M4",), 2.0, 6.0, turn=-90, chance=0.7),
        Item(("FireExtinguisher02",), 9.5, 6.5, chance=0.7),
        *CONES_TIPS)),
    CrewSet("fuelling", (
        Item(("M978 HEMTT Tanker", "r11_volvo"), 1.0, 12.5),
        Item(GPU, 1.0, -8.5),
        Item(("FireExtinguisher02",), 5.0, 8.0),
        Item(("Soldier M4",), -1.0, 8.0, turn=-90, chance=0.7),
        Item(("Cone01",), -1.5, -8.0, chance=0.8))),
    CrewSet("parked", (
        Item(TUGS, 13.5, 0.0, turn=180, chance=0.7),
        Item(("Cone01",), -10.5, 0.0),
        Item(("Toolbox02", "Jerrycan"), 2.5, -3.3, chance=0.5),
        *CONES_TIPS)),
    CrewSet("checks", (              # the end of a turnaround: looked over before it's ready
        Item(GPU, 1.0, -8.5),
        Item(("Ladder",), 3.0, -3.9, turn=90),
        Item(("Soldier M4",), 4.5, -5.0, turn=60),
        Item(("Toolbox01", "Toolbox02"), 2.5, 3.5),
        Item(("Toolbox02",), -5.0, 5.0, chance=0.5),
        *CONES_TIPS)),
    CrewSet("repair light", (
        Item(("Ladder",), 3.0, 3.9, turn=-90),
        Item(("Toolbox01",), 2.5, 5.2),
        Item(("Toolbox02",), -5.0, 4.8, chance=0.7),
        Item(("Soldier M4",), 2.0, 6.3, turn=-90),
        Item(("Soldier M4",), -5.0, 6.0, turn=-60, chance=0.7),
        Item(GPU, 2.0, -8.5),
        Item(("FireExtinguisher02",), 9.5, 6.5, chance=0.7),
        *CONES_TIPS)),
    CrewSet("repair heavy", (
        Item(("M32-10C_02",), -2.5, -10.0),
        Item(("NF-2_LightOff01",), 8.0, 8.5, turn=-135, night="NF-2_LightOn"),
        Item(("NF-2_LightOff01",), -9.0, -7.5, turn=45, chance=0.7, night="NF-2_LightOn"),
        Item(("Ladder",), 3.0, 3.9, turn=-90),
        Item(("Ladder",), -6.0, -6.1, turn=90, chance=0.6),
        Item(("Toolbox01",), 2.5, 5.2),
        Item(("Toolbox02",), -5.0, 5.0),
        Item(("Toolbox01",), -7.5, -5.5, chance=0.6),
        Item(("Soldier M4",), 1.5, 6.8, turn=-90),
        Item(("Soldier M4",), -5.0, -4.8, turn=80),
        Item(("Soldier M4",), -8.5, 5.0, turn=-120, chance=0.7),
        Item(("FireExtinguisher02",), 9.5, -6.5),
        Item(("P20_01",), 15.0, 11.0, turn=-150, chance=0.3),
        Item(("Cone01",), 12.0, 0.0), Item(("Cone01",), -11.0, 0.0),
        Item(("Cone01",), -1.5, -9.0), Item(("Cone01",), -1.5, 9.0),
        Item(("Cone01",), 7.0, -7.5), Item(("Cone01",), 7.0, 7.5))),
    # Waiting for a jet still taxiing in (campaign/arrivals.py): wide of its wings on both sides. It comes in from
    # the taxiway, ahead of the spot, so whoever waves it in stands beyond, facing out.
    # It's the crew that turns the jet round, and stays when the jet's in (Dressing.crew_home): fuel on one side, weapons on the other.
    CrewSet("arrival", (
        Item(("Soldier M4",), -17.0, 0.0),
        Item(("M978 HEMTT Tanker", "r11_volvo"), -1.0, 13.5),
        Item(("Soldier M4",), -8.0, 12.0, turn=-60),
        Item(LIFTS, 0.0, -13.0, turn=90),
        Item(("m117_cargo",), -4.5, -13.0),
        Item(("ammo_cargo",), -7.0, -12.5, chance=0.7),
        Item(("Soldier M4",), 3.0, -12.0, turn=90),
        Item(GPU, -11.0, -13.0),
        Item(("FireExtinguisher02",), 5.5, -12.0),
        Item(("NF-2_LightOff01",), -13.0, 10.0, turn=-30, chance=0.4, night="NF-2_LightOn"))),
    CrewSet("shelter arrival", (     # out at its mouth, on either side of the way in; the power cart waits inside
        Item(("Soldier M4",), 25.0, 13.5, outside=True),
        Item(("Soldier M4",), 25.0, -13.5, chance=0.6, outside=True),
        Item(("FireExtinguisher02",), 23.0, -13.0, outside=True),
        Item(("M978 HEMTT Tanker", "r11_volvo"), 28.0, 17.0, outside=True, either="truck"),
        Item(("M978 HEMTT Tanker", "r11_volvo"), 28.0, -17.0, outside=True, either="truck"),
        Item(("m117_cargo",), -10.5, 5.0),
        Item(("ammo_cargo",), -10.5, -4.5, chance=0.7),
        Item(GPU, 0.0, -9.5)), shelter=True),
    CrewSet("shelter", (
        Item(GPU, 2.5, -7.9),
        Item(("FireExtinguisher02",), 8.5, -5.0),
        Item(("Toolbox01",), 3.0, 3.5, chance=0.6),
        Item(("Cone01",), -10.0, 0.0, chance=0.8)), shelter=True),
    CrewSet("shelter fuelling", (    # the truck outside at the mouth, the hose in: power, crew
        Item(("M978 HEMTT Tanker", "r11_volvo"), 27.5, 1.5, turn=180, outside=True, either="truck"),
        Item(("M978 HEMTT Tanker", "r11_volvo"), 27.5, 8.0, turn=170, outside=True, either="truck"),
        Item(("M978 HEMTT Tanker", "r11_volvo"), 27.5, -8.0, turn=-170, outside=True, either="truck"),
        Item(("P20_01",), 32.0, -7.0, turn=-160, chance=0.4, outside=True),
        Item(GPU, 4.5, -4.5),
        Item(("Soldier M4",), 3.0, 3.6, turn=-90),
        Item(("Soldier M4",), 10.0, 3.0, turn=180, chance=0.7),
        Item(("FireExtinguisher02",), 7.5, 4.5),
        Item(("Jerrycan",), -10.0, 3.0, chance=0.6),
        Item(("Cone01",), -11.0, 0.0)), shelter=True),
    CrewSet("shelter arming", (
        Item(LIFTS, 6.0, 5.0, turn=-90),
        Item(("m117_cargo",), 10.5, 3.5),
        Item(("m117_cargo",), 10.5, -3.5, chance=0.6),
        Item(("ammo_cargo",), -10.0, -4.0),
        Item(("ammo_cargo",), -10.5, 4.0, chance=0.7),
        Item(("Soldier M4",), 3.0, 3.6, turn=-90),
        Item(("Soldier M4",), 4.0, -3.8, turn=90, chance=0.7),
        Item(GPU, 4.5, -5.0),
        Item(("Cone01",), -11.0, 0.0)), shelter=True),
    CrewSet("shelter checks", (
        Item(("Ladder",), 3.0, -3.9, turn=90),
        Item(("Soldier M4",), 5.0, -4.8, turn=60),
        Item(GPU, 6.5, 4.0),
        Item(("Toolbox01", "Toolbox02"), 3.0, 3.8),
        Item(("FireExtinguisher02",), 9.5, -4.0, chance=0.7),
        Item(("Cone01",), -11.0, 0.0)), shelter=True),
    CrewSet("shelter repair", (
        Item(("M32-10C_02",), 10.5, -4.5),
        Item(("NF-2_LightOff01",), 9.5, 4.5, turn=-150, night="NF-2_LightOn"),
        Item(("NF-2_LightOff01",), -10.5, -5.0, turn=30, chance=0.7, night="NF-2_LightOn"),
        Item(("Ladder",), 3.0, 3.9, turn=-90),
        Item(("Ladder",), 3.0, -3.9, turn=90, chance=0.6),
        Item(("Toolbox01",), 6.0, 4.6),
        Item(("Toolbox02",), -7.5, 5.5),
        Item(("Toolbox01",), 6.5, -5.0, chance=0.6),
        Item(("Soldier M4",), 4.5, 5.4, turn=-120),
        Item(("Soldier M4",), -7.0, -5.4, turn=60),
        Item(("Soldier M4",), 8.0, -3.0, turn=180, chance=0.6),
        Item(("FireExtinguisher02",), -10.5, 3.0),
        Item(("Cone01",), -12.0, 0.0)), shelter=True),
)}

# A set's version inside a building (a hardened shelter or a hangar).
INSIDE: dict[str, str] = {"arrival": "shelter arrival", "fuelling": "shelter fuelling", "arming": "shelter arming", "checks": "shelter checks",
                          "repair light": "shelter repair", "repair heavy": "shelter repair"}

# Which sets, how often: a jet getting ready for a flight, or one just parked.
WEIGHTS: dict[str, dict[str, float]] = {
    "ready": {"before start": 3, "arming": 2, "fuelling": 2},
    "parked": {"parked": 3, "fuelling": 1, "arming": 1},
    "any": {"before start": 2, "arming": 2, "fuelling": 2, "parked": 2},
}


@dataclass(frozen=True)
class Placed:
    type: str
    category: str
    pos: Pos
    heading: float                              # radians from north
    circles: tuple[tuple[Pos, float], ...]      # its outline as circles (centre, radius), for spacing


def outline(pos: Pos, heading: float, length: float, width: float) -> tuple[tuple[Pos, float], ...]:
    """A box ``length`` along ``heading`` by ``width``, as a row of circles of the width."""
    n = max(1, math.ceil(length / width))
    r = math.hypot(length / n, width) / 2
    fx, fy = math.cos(heading), math.sin(heading)
    out = []
    for i in range(n):
        d = -length / 2 + (i + 0.5) * length / n
        out.append((Pos(pos.x + fx * d, pos.y + fy * d), r))
    return tuple(out)


def touches(a: Placed, b: Placed, gap: float = GAP_M) -> bool:
    return any(math.hypot(p.x - q.x, p.y - q.y) < r + s + gap for p, r in a.circles for q, s in b.circles)


def _seg_dist(p: Pos, a: Pos, b: Pos) -> float:
    dx, dy = b.x - a.x, b.y - a.y
    t = max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy or 1.0)))
    return math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy)


def inside_shelter(shelter: Any, c: Pos, r: float, heading: float) -> bool:
    """A circle well inside a shelter's outline (campaign/ride.py's Footprint) for a jet facing
    ``heading``: SHELTER_SIDE_M from the walls along the jet, SHELTER_END_M from the mouth and back;
    in a hangar (straight walls, not an earth berm), HANGAR_WALL_M from every wall."""
    if shelter.distance(c) > 0:
        return False
    hardened = any(w in (getattr(shelter, "type", "") or "").lower() for w in SHELTER_WORDS)
    if not shelter.corners:
        return shelter.radius - math.hypot(c.x - shelter.pos.x, c.y - shelter.pos.y) >= r + SHELTER_SIDE_M
    fx, fy = math.cos(heading), math.sin(heading)
    cs = shelter.corners
    for a, b in zip(cs, cs[1:] + cs[:1]):
        ln = math.hypot(b.x - a.x, b.y - a.y) or 1.0
        along = abs(((b.x - a.x) * fx + (b.y - a.y) * fy) / ln)   # 1: the wall runs along the jet (a side)
        margin = (SHELTER_SIDE_M if along > 0.7 else SHELTER_END_M) if hardened else HANGAR_WALL_M
        if _seg_dist(c, a, b) < r + margin:
            return False
    return True


def fits_among(item: Placed, buildings: Sequence[Any], shelter: Any = None, heading: float = 0.0,
               outside: bool = False) -> bool:
    """Clear of every building (footprints), and, for a jet in a shelter or hangar, well inside it
    (``outside``: clear of it, out at its mouth)."""
    for c, r in item.circles:
        if shelter is not None and not outside and not inside_shelter(shelter, c, r, heading):
            return False
        if any((fp is not shelter or outside) and fp.distance(c) < r + BUILDING_GAP_M for fp in buildings):
            return False
    return True


def shelter_of(pos: Pos, buildings: Sequence[Any]) -> Any:
    """The building a jet at ``pos`` stands inside (a hardened shelter), or None."""
    return next((fp for fp in buildings if fp.distance(pos) == 0.0), None)


def pick(rng: random.Random, why: str = "any", shelter: bool = False) -> CrewSet:
    """``why``: a set's name, or what the jet is doing (WEIGHTS: one at random). In a building, the
    set's inside version (``INSIDE``; "shelter" for the rest)."""
    if why in SETS:
        return SETS[INSIDE.get(why, "shelter")] if shelter and not SETS[why].shelter else SETS[why]
    if shelter:
        return SETS["shelter"]
    w = WEIGHTS[why]
    names = sorted(w)
    return SETS[rng.choices(names, weights=[w[n] for n in names])[0]]


def layout(crew: CrewSet, pos: Pos, heading: float, rng: random.Random, *, length: float = HORNET_LENGTH,
           span: float = HORNET_SPAN, night: bool = False, mirror: bool | None = None,
           taken: list[Placed] | None = None, buildings: Sequence[Any] = (),
           shelter: Any = None, taxiways: Sequence[tuple[Pos, Pos]] = (), out_m: float = 0.0) -> list[Placed]:
    """The set's items round a jet at ``pos`` (its centre) facing ``heading`` (radians from north).
    ``taken``: what's there already (jets, other sets' items); an item that would touch any of it
    is left out, and what's placed is added to it. ``buildings``: footprints (campaign/ride.py)
    items keep clear of; ``shelter``: the one the jet is in, which items stay inside; ``taxiways``:
    segments aircraft taxi along (taxinet ``through``), which items keep TAXIWAY_CLEAR_M off;
    ``out_m``: those beside the jet stand this much further out (one still to come in, wider than a Hornet)."""
    taken = taken if taken is not None else []
    flip = rng.random() < 0.5 if mirror is None else mirror
    fx, fy = math.cos(heading), math.sin(heading)          # forward (x north, y east)
    rx, ry = -fy, fx                                       # right
    out = []
    done: set[str] = set()   # ``either`` groups already placed
    for it in crew.items:
        if it.either and it.either in done:
            continue
        if rng.random() >= it.chance:
            continue
        kind = it.night if night and it.night else rng.choice(it.types)
        f = it.fwd * length / HORNET_LENGTH + rng.uniform(-JITTER_M, JITTER_M)
        right = it.right * span / HORNET_SPAN + (math.copysign(out_m, it.right) if it.right else 0.0)
        r = right * (-1 if flip else 1) + rng.uniform(-JITTER_M, JITTER_M)
        turn = (-it.turn if flip else it.turn) + rng.uniform(-JITTER_DEG, JITTER_DEG)
        p = Pos(pos.x + fx * f + rx * r, pos.y + fy * f + ry * r)
        h = (heading + math.radians(turn)) % (2 * math.pi)
        cat, ln, wd = TYPES[kind]
        placed = Placed(kind, cat, p, h, outline(p, h, ln, wd))
        if it.outside and shelter is None:
            continue
        cat = TYPES[it.types[0]][0]
        if shelter is not None and not it.outside and cat == "Infantry":
            continue   # DCS stands a static soldier on whatever's above the spot: inside a building, its roof (Run 63)
        if any(touches(placed, t) for t in taken) or not fits_among(placed, buildings, shelter, heading, it.outside) \
                or any(_seg_dist(c, a, b) < r + TAXIWAY_CLEAR_M for c, r in placed.circles for a, b in taxiways):
            continue
        taken.append(placed)
        out.append(placed)
        if it.either:
            done.add(it.either)
    return out


def jet_footprint(kind: str, pos: Pos, heading: float, length: float = HORNET_LENGTH,
                  span: float = HORNET_SPAN) -> Placed:
    """A parked jet's outline for ``layout``'s ``taken``: the fuselage, the wings and the tailplanes
    (a Hornet's shape, scaled), so items stand close beside the fuselage but not under the wings."""
    fx, fy = math.cos(heading), math.sin(heading)
    rx, ry = -fy, fx
    kl, ks = length / HORNET_LENGTH, span / HORNET_SPAN

    def at(f: float, r: float, rad: float) -> tuple[Pos, float]:
        f, r = f * kl, r * ks
        return Pos(pos.x + fx * f + rx * r, pos.y + fy * f + ry * r), rad * min(kl, ks)
    circles = [at(f, 0.0, 1.6) for f in (-7.0, -4.5, -2.0, 0.5, 3.0, 5.5, 7.5)]
    circles += [at(-1.5, r, 2.0) for r in (-4.6, -2.6, 2.6, 4.6)]      # wings
    circles += [at(-7.0, r, 1.3) for r in (-2.6, 2.6)]                  # tailplanes
    return Placed(kind, "Planes", pos, heading, tuple(circles))
