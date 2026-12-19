"""An airfield that looks in use (backlog item 43): its works, as statics round the taxiways.

Not only tarmac with jets parked on it: a base at war has a camp behind HESCO walls, guard
towers on its edge, a fuel farm and an ammunition dump (its stores, which count: item 43's
"stores that count"), a fire station by the runway, a motor pool, and sandbagged positions. Each
is a **work**: a small scene laid out round a centre and turned to face the taxiway it's beside.

**Where** (``plan``): on the base's own ground, from DCS's taxiway network (campaign/taxinet.py,
runways included), its parking spots and its buildings. A work's centre is beside a taxiway or
the runway (``offsets``), its whole circle (``Kind.radius``) clear of every taxiway
(``TAXI_CLEAR_M``), the runway (``RUNWAY_CLEAR_M``), the parking (``STAND_CLEAR_M``), the
buildings and the other works. Each kind has its place (``Kind.where``):

- ``apron``: near the parking, but not on it (the camp, the motor pool);
- ``away``: well away from the parking (the fuel farm, the ammunition dump: a hit there shouldn't
  take the jets with it);
- ``runway``: beside the runway's middle (the fire station);
- ``end``: off the runway's ends (sandbagged positions);
- ``edge``: as far out as the grounds go, spread round the base (guard towers).

Which of the good places, and which of a kind's variants, depend on the campaign's seed and the
base (campaign/variety.py): the same all campaign, another the next. DCS checks the ground under
each (``clear_spots``: no water, no slope, nothing there) when it's laid; that's the caller's.

**What** (``KINDS``): the Massun92 asset pack's HESCO walls and towers, T-walls, sandbags,
revetments, tents, containers, camouflage nets and cargo, and DCS's own fuel tanks, ammunition
dumps and vehicles; each side its own soldiers and trucks (``SIDE_TYPES``). Sizes are for
spacing, from the types' boxes (``TYPES``; first guesses for the asset pack's, to be measured in
DCS by tools/works_mockup.py).

**The garrison's posts** (``Work.posts``): places in the works for the base's garrison (its live
units, campaign/ground_war.py), a ``#`` part: ``#gun`` an air defence gun's (the gun pits, and
one each by the stores), ``#vehicle`` an armoured car's (the motor pool, the camps' gates),
``#man`` a soldier's (in front of the camps, at the towers and the gun pits). Laid by
campaign/base_works.py; not statics.
"""
from __future__ import annotations

import math
import re
import random
from dataclasses import dataclass, field
from typing import Callable, Iterable, Sequence

from . import variety
from .ground_crew import Placed, outline
from .model import Pos, Side

TAXI_CLEAR_M = 30.0      # a work's circle stays this far from a taxiway's centre line
RUNWAY_CLEAR_M = 250.0   # ...and from the runway's (its strip), and from its centre line carried on
RUNWAY_END_M = 800.0     # this far past each end (the approach and climb-out)
STAND_CLEAR_M = 25.0     # ...and from a parking spot
BUILDING_CLEAR_M = 6.0   # ...and from a building
WORK_GAP_M = 20.0        # works keep this far apart
STEP_M = 40.0            # candidate centres along each taxiway and runway, this far apart
APRON_M = 150.0          # an ``apron`` work wants to be about this far from the nearest parking spot
AWAY_M = 220.0           # an ``away`` work at least this far
FORT = "Fortifications"

# DCS type -> (static category, length, width) in metres: its box in its own axes, length along
# its x (forward), width along its z (right). Measured in DCS by tools/works_mockup.py's gallery
# (2026-12-15); the asset pack's pieces are whole structures, not single bags or blocks.
TYPES: dict[str, tuple[str, float, float]] = {
    "AS32-p25": ("ADEquipment", 5.4, 2.1),
    "ATZ-10": ("Unarmed", 9.7, 2.9),
    "Barrier A": ("Fortifications", 4.1, 1.0),
    "Barrier B": ("Fortifications", 4.1, 1.0),
    "Barrier C": ("Fortifications", 2.6, 0.7),
    "Barrier D": ("Fortifications", 2.5, 0.4),
    "BoomBarrier_closed": ("Fortifications", 0.5, 5.9),
    "Bunker": ("Fortifications", 9.6, 8.6),
    "Camouflage01": ("Fortifications", 8.2, 6.8),
    "Camouflage02": ("Fortifications", 8.1, 6.8),
    "Camouflage03": ("Fortifications", 8.1, 6.8),
    "Camouflage04": ("Fortifications", 14.1, 10.8),
    "Camouflage05": ("Fortifications", 11.2, 6.8),
    "Camouflage06": ("Fortifications", 13.1, 11.9),
    "Camouflage07": ("Fortifications", 18.8, 18.1),
    "Cargo01": ("Fortifications", 1.0, 1.2),
    "Cargo02": ("Fortifications", 1.0, 1.2),
    "Cargo03": ("Fortifications", 1.0, 1.2),
    "Cargo04": ("Fortifications", 1.0, 1.2),
    "Cargo05": ("Fortifications", 1.5, 1.5),
    "Cargo06": ("Fortifications", 2.0, 0.7),
    "Container_10ft": ("Fortifications", 3.5, 2.4),
    "Container_20ft": ("Fortifications", 6.2, 2.4),
    "Container_40ft": ("Fortifications", 12.1, 2.4),
    "Container_generator": ("Fortifications", 8.3, 2.7),
    "Container_office": ("Fortifications", 12.4, 2.6),
    "Container_watchtower": ("Fortifications", 4.7, 6.6),
    "Container_watchtower_lights": ("Fortifications", 4.7, 6.6),
    "FARP Ammo Dump Coating": ("Fortifications", 8.8, 8.0),
    "FARP Fuel Depot": ("Fortifications", 5.5, 5.0),
    "FARP Tent": ("Fortifications", 17.4, 9.9),
    "FireExtinguisher02": ("Fortifications", 1.0, 0.7),
    "Fuel tank": ("Fortifications", 15.8, 24.8),
    "HESCO_generator": ("Fortifications", 14.3, 14.2),
    "HESCO_post_1": ("Fortifications", 9.9, 11.2),
    "HESCO_wallperimeter_1": ("Fortifications", 15.7, 4.7),
    "HESCO_wallperimeter_2": ("Fortifications", 10.3, 11.6),
    "HESCO_wallperimeter_3": ("Fortifications", 15.7, 12.8),
    "HESCO_wallperimeter_4": ("Fortifications", 10.3, 11.6),
    "HESCO_wallperimeter_5": ("Fortifications", 3.7, 15.4),
    "HESCO_watchtower_1": ("Fortifications", 15.7, 14.4),
    "HESCO_watchtower_2": ("Fortifications", 15.7, 14.4),
    "HESCO_watchtower_3": ("Fortifications", 15.7, 14.4),
    "Hummer": ("Unarmed", 4.7, 2.3),
    "Infantry AK": ("Infantry", 1.0, 0.8),
    "Jerrycan": ("Fortifications", 0.4, 0.2),
    "M 818": ("Unarmed", 9.0, 3.7),
    "M978 HEMTT Tanker": ("Unarmed", 10.0, 2.4),
    "MJ-1_01": ("Fortifications", 3.9, 1.5),
    "Oil Barrel": ("Fortifications", 0.8, 0.8),
    "P20_01": ("Fortifications", 5.4, 2.5),
    "Paratrooper AKS-74": ("Infantry", 2.0, 2.0),
    "Pile of Woods": ("Fortifications", 4.1, 1.0),
    "Revetment_x4": ("Fortifications", 16.2, 1.8),
    "Revetment_x8": ("Fortifications", 32.2, 1.8),
    "Sandbag_01": ("Fortifications", 7.4, 7.0),
    "Sandbag_02": ("Fortifications", 10.5, 6.7),
    "Sandbag_03": ("Fortifications", 6.5, 8.5),
    "Sandbag_04": ("Fortifications", 6.5, 8.4),
    "Sandbag_05": ("Fortifications", 16.3, 2.7),
    "Sandbag_06": ("Fortifications", 9.5, 9.5),
    "Sandbag_07": ("Fortifications", 2.4, 2.6),
    "Sandbag_08": ("Fortifications", 16.0, 2.1),
    "Sandbag_09": ("Fortifications", 3.3, 5.1),
    "Sandbag_10": ("Fortifications", 5.1, 7.0),
    "Sandbag_11": ("Fortifications", 14.9, 13.3),
    "Sandbag_12": ("Fortifications", 8.1, 9.3),
    "Sandbag_13": ("Fortifications", 4.5, 5.9),
    "Sandbag_15": ("Fortifications", 10.3, 11.3),
    "Sandbag_16": ("Fortifications", 10.2, 1.5),
    "Sandbag_17": ("Fortifications", 29.3, 26.1),
    "Sandbox": ("Fortifications", 24.4, 28.6),
    "Shelter01": ("Fortifications", 33.5, 22.8),
    "Shelter02": ("Fortifications", 22.2, 16.5),
    "Soldier M249": ("Infantry", 0.5, 0.5),
    "Soldier M4": ("Infantry", 0.5, 0.5),
    "Tank": ("Fortifications", 21.3, 21.3),
    "Tank 2": ("Fortifications", 17.7, 16.6),
    "Tent01": ("Fortifications", 9.5, 9.8),
    "Tent02": ("Fortifications", 11.9, 13.8),
    "Tent03": ("Fortifications", 16.8, 6.0),
    "Tent04": ("Fortifications", 14.2, 10.9),
    "Tent05": ("Fortifications", 14.1, 6.0),
    "Twall_x1": ("Fortifications", 1.2, 1.5),
    "Twall_x6": ("Fortifications", 1.2, 9.0),
    "Twall_x6_3mts": ("Fortifications", 1.2, 9.0),
    "UAZ-469": ("Unarmed", 4.1, 2.0),
    "Ural-375": ("Unarmed", 8.7, 2.9),
    "Windsock": ("Fortifications", 2.7, 2.7),
    "ammo_cargo": ("Cargos", 1.3, 1.1),   # not measured: no box from DCS
    "m117_cargo": ("Cargos", 2.2, 1.1),   # not measured: no box from DCS
    "r11_volvo": ("Fortifications", 11.6, 2.6),
}

# Where a type's box sits off its origin (the point DCS puts where it's placed), metres along its
# heading and to its right, where that's more than half a metre (the gallery, 2026-12-15): a part
# is placed so its box's middle is where the work wants it.
OFFSETS: dict[str, tuple[float, float]] = {
    "BoomBarrier_closed": (0.0, -2.1),
    "Bunker": (1.2, 0.1),
    "Camouflage07": (-0.0, -0.8),
    "Container_watchtower": (-0.3, 2.0),
    "Container_watchtower_lights": (-0.4, 2.0),
    "FARP Fuel Depot": (-0.9, 0.3),
    "HESCO_generator": (-0.3, 0.6),
    "HESCO_wallperimeter_1": (0.0, 0.6),
    "HESCO_wallperimeter_3": (0.8, 0.3),
    "HESCO_wallperimeter_4": (-0.2, 0.4),
    "HESCO_watchtower_2": (0.5, -0.2),
    "Sandbag_08": (-0.0, 0.7),
    "Sandbag_09": (-0.9, 0.1),
    "Sandbag_10": (-0.3, -0.6),
    "Sandbag_11": (0.8, -0.0),
    "Sandbag_13": (-0.0, -0.8),
    "Sandbag_15": (-2.0, -0.5),
    "Sandbag_17": (-0.0, -1.2),
    "Sandbox": (-0.5, 0.2),
    "Tank 2": (1.0, -0.6),
    "Tent03": (1.4, 0.0),
}

# Each side's own of some things: "@soldier" in a work is one of its side's soldiers, and so on.
SIDE_TYPES: dict[str, dict[Side, tuple[str, ...]]] = {
    "@soldier": {Side.BLUE: ("Soldier M4", "Soldier M4", "Soldier M249"),
                 Side.RED: ("Infantry AK", "Infantry AK", "Paratrooper AKS-74")},
    "@truck": {Side.BLUE: ("M 818",), Side.RED: ("Ural-375",)},
    "@car": {Side.BLUE: ("Hummer",), Side.RED: ("UAZ-469",)},
    "@fueller": {Side.BLUE: ("M978 HEMTT Tanker", "r11_volvo"), Side.RED: ("ATZ-10",)},
    "@cp": {Side.BLUE: ("Container_office",), Side.RED: ("Tent05", "Container_office")},   # a field camp's command post
}
HESCO_WALL = "HESCO_wallperimeter_1"          # a straight section, 15.7 m
HESCO_TOWERS = ("HESCO_watchtower_1", "HESCO_watchtower_2", "HESCO_watchtower_3")   # each a walled tower, 16 x 14 m
TWALLS = ("Twall_x6", "Twall_x6_3mts")        # 9 m of T-wall, tall or low
LOW_BAGS = "Sandbag_16"                        # a low sandbag wall, 10 m
SMALL_NETS = ("Camouflage01", "Camouflage02", "Camouflage03")   # 8 x 7 m
BIG_NETS = ("Camouflage04", "Camouflage06")                     # 14 x 11 m
LONG_TENTS = ("Tent03", "Tent05")             # 17 or 14 x 6 m
WIDE_TENTS = ("Tent01", "Tent02", "Tent04")   # 10-14 m square-ish
CARGO = tuple(f"Cargo0{i}" for i in range(1, 6))


@dataclass(frozen=True)
class Part:
    """One thing in a work: one of ``types`` (an ``@`` name is the side's own), ``fwd`` metres
    towards the work's front (the taxiway it faces) and ``right`` to its right, turned ``turn``
    degrees from the work's heading; there ``chance`` of the time."""
    types: tuple[str, ...]
    fwd: float
    right: float
    turn: float = 0.0
    chance: float = 1.0
    same: str = ""      # parts with the same name here are all the same pick (a wall's sections)


POST_ROLES = ("#gun", "#vehicle", "#man")


def post(role: str, fwd: float, right: float) -> Part:
    """A place for one of the garrison's units (see the module docstring)."""
    assert role in POST_ROLES
    return Part((role,), fwd, right)


@dataclass(frozen=True)
class Post:
    role: str      # gun, vehicle or man
    pos: Pos


# A wall section's run where its box is longer than the wall itself: a HESCO section's box takes
# in the sand spilt at its ends, and laid box to box they left gaps (seen in DCS, 2026-12-15).
WALL_RUN = {"HESCO_wallperimeter_1": 12.2}


def long_side(t: str) -> tuple[float, float]:
    """How far apart a type's sections go in a wall (its long side, or its run), and how far to
    turn it (degrees) so its long side runs along the wall."""
    _, ln, wd = TYPES[t]
    seg, turn = (ln, 0.0) if ln >= wd else (wd, 90.0)
    return WALL_RUN.get(t, seg), turn


def wall(t: str | Sequence[str], a: tuple[float, float], b: tuple[float, float], *,
         gap: tuple[float, float] | None = None) -> list[Part]:
    """Sections of wall from ``a`` to ``b`` (fwd, right), each its type's long side, end to end along
    the line (as many as fit, centred); none in ``gap`` (from, to: metres along it), a way in."""
    types = (t,) if isinstance(t, str) else tuple(t)
    seg, extra = long_side(types[0])
    length = math.dist(a, b)
    n = max(1, int(length // seg + 0.25))
    start = (length - n * seg) / 2
    turn = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) + extra
    same = "wall:" + ",".join(types)
    out = []
    for k in range(n):
        at = start + (k + 0.5) * seg
        if gap and gap[0] < at < gap[1]:
            continue
        f = at / length
        out.append(Part(types, a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, turn, same=same))
    return out


def box_wall(t: str | Sequence[str], front: int, side: int,
             gate: bool = True) -> tuple[list[Part], float, float, float]:
    """A walled rectangle ``front`` sections wide and ``side`` deep, one front section (the middle,
    or the one right of it) left out for a way in. Its depth and width, and the gateway's middle
    (metres right of the centre)."""
    types = (t,) if isinstance(t, str) else tuple(t)
    seg, _ = long_side(types[0])
    w, d = front * seg, side * seg
    f, r = d / 2, w / 2
    along = (front // 2 + 0.5) * seg
    gap = (along - 1.0, along + 1.0) if gate else None
    return (wall(types, (f, -r), (f, r), gap=gap) + wall(types, (f, r), (-f, r))
            + wall(types, (-f, r), (-f, -r)) + wall(types, (-f, -r), (f, -r))), d, w, along - r


# What a store work's stock is: these of its statics destroyed are its stores gone
# (campaign/base_works.py), shared over all of the base's.
STOCK = {"fuel": frozenset({"Tank", "Tank 2", "Fuel tank", "FARP Fuel Depot"}),
         "ammo": frozenset({"FARP Ammo Dump Coating", "Bunker"})}


# The airfield's own stores, DCS's map objects (scenery; their model names, lower case): fuel
# tanks and earth-covered bunkers within SCENERY_STORE_M of its taxiways and runways (not the
# town's). Guessed from Syria's model names (2026-12-16): to be seen in DCS.
SCENERY_STOCK = {
    "fuel": re.compile(r"^(airbase_tbilisi_tank_0\d|fuel_storage|fuel_storage_tanks|liq_tank|liq_tank_big"
                       r"|us_afb_liq_tank_\d+)$"),
    "ammo": re.compile(r"^bunkerhill$"),
}
SCENERY_STORE_M = 800.0
# One destroyed in an earlier mission is blown up again as its base's works are laid, so DCS shows
# its own wreck (a mound for a bunker): explosions of these in turn, until it's destroyed. Seen in
# DCS (2026-12-17): a bunker or a tank takes 25 kg then 75 kg; a tank next to one goes with it.
SCENERY_BLAST_KG = (25.0, 75.0, 200.0)
SCENERY_BLAST_WAIT_S = 2.0   # after each round of blasts, before asking DCS what's left


def scenery_store(type_name: str) -> str | None:
    """Which store a map object is, if any: "fuel", "ammo" or None."""
    t = type_name.lower()
    return next((store for store, rx in SCENERY_STOCK.items() if rx.match(t)), None)


def scenery_stores(g: "Ground", objects: Iterable[dict]) -> dict[str, tuple[str, str]]:
    """The base's own stores among map objects (``footprints`` entries: id, type, pos): id ->
    (store, type), those within SCENERY_STORE_M of a taxiway or runway."""
    out = {}
    for o in objects:
        store = scenery_store(str(o.get("type") or ""))
        pos = o.get("pos")
        if store is None or o.get("id") is None or not isinstance(pos, dict):
            continue
        p = Pos(float(pos["x"]), float(pos["y"]))
        if any(_seg(p, *(g.taxiways if k == 0 else g.runways)[i])[0] < SCENERY_STORE_M
               for k, i, _ in g.near(p, SCENERY_STORE_M) if k in (0, 1)):
            out[str(o["id"])] = (store, str(o.get("type")))
    return out


@dataclass(frozen=True)
class Kind:
    name: str
    radius: float                       # the clear ground it needs round its centre
    where: str                          # apron, away, runway, end, edge (see the module docstring)
    variants: tuple[Callable[[], list[Part]], ...]
    store: str | None = None            # fuel or ammo: its statics are the base's stores (they count)


def _hesco_camp() -> list[Part]:
    """Behind HESCO walls (4 x 3 sections: 49 x 37 m), a boom barrier in the gateway: two long
    tents, an office, a generator, a vehicle under a net, a watchtower in a back corner."""
    parts, d, w, g = box_wall(HESCO_WALL, 4, 3)
    f = d / 2
    parts += [Part(("BoomBarrier_closed",), f, g), Part(("Barrier A",), f, g - 4.3, 90), Part(("Barrier A",), f, g + 4.3, 90),
              Part(LONG_TENTS, -2, -10, 90, same="tent"), Part(LONG_TENTS, -2, 10, 90, same="tent"),
              Part(("Container_office",), 7, -14, 90), Part(("Container_generator",), 7, 15, 90),
              Part(SMALL_NETS, 7, 0, 0), Part(("@car",), 7, 0, 0),
              Part(("Container_watchtower",), -10.5, 17.5, 0),
              Part(("@soldier",), f + 3, g - 4, 0), Part(("@soldier",), f + 3, g + 4, 0),
              Part(("@soldier",), 2, -6, 90), Part(("@soldier",), 2, 5, -60, chance=0.6),
              Part(("Oil Barrel",), -12, -20), Part(("Oil Barrel",), -12, -19, chance=0.7)]
    parts += [post("#vehicle", f + 8, g - 9), post("#vehicle", f + 8, g + 9)]
    parts += [post("#man", f + 5, r) for r in (-21, -17, -13, 13, 17, 21)]
    return parts


def _twall_camp() -> list[Part]:
    """Behind T-walls (4 x 3 sections: 36 x 27 m): two big tents, an office, a car, soldiers."""
    parts, d, w, _ = box_wall(TWALLS[0], 4, 3)
    f = d / 2
    parts += [Part(WIDE_TENTS, -5, -9, 90, same="tent"), Part(WIDE_TENTS, -5, 9, 90, same="tent"),
              Part(("Container_office",), 8, -10, 90), Part(("@car",), 8, 6, 0),
              Part(("@soldier",), f + 3, -3, 0), Part(("@soldier",), f + 3, 3, 0, chance=0.7),
              Part(("@soldier",), 6, 0, 30)]
    parts += [post("#vehicle", f + 12, -8), post("#vehicle", f + 12, 8)]
    parts += [post("#man", f + 7, r) for r in (-18, -14, -10, 10, 14, 18)]
    return parts


def _hesco_tower() -> list[Part]:
    """A HESCO watchtower (its own walls), its guards and their car."""
    return [Part(HESCO_TOWERS, 0, 0, 0), Part(("@soldier",), 9, -3, 0), Part(("@soldier",), 9, 3, 20, chance=0.6),
            Part(("@car",), 4, 11, 0, chance=0.6), post("#man", 10, -8), post("#man", 10, 8)]


def _container_tower() -> list[Part]:
    """A container watchtower behind a low sandbag wall."""
    return [Part(("Container_watchtower", "Container_watchtower_lights"), 0, 0, 0),
            *wall(LOW_BAGS, (5.5, -5.1), (5.5, 5.1)),
            Part(("@soldier",), 3.8, -2, 0), Part(("@car",), -1, 7, 0, chance=0.5),
            post("#man", 7.5, -6), post("#man", 7.5, 6)]


def _hesco_post() -> list[Part]:
    """A HESCO post (its own walls), a guard and a car."""
    return [Part(("HESCO_post_1",), 0, 0, 0), Part(("@soldier",), 7, 0, 0), Part(("@car",), 0, 9, 0, chance=0.6),
            post("#man", 8, -5), post("#man", 8, 5)]


def _fuel_tanks() -> list[Part]:
    """Two storage tanks behind revetment walls on three sides, the refuellers in front."""
    parts = [Part(("Tank", "Tank 2"), -6, -13, same="tank"), Part(("Tank", "Tank 2"), -6, 13, same="tank")]
    parts += wall("Revetment_x8", (-19, -32), (-19, 32))
    parts += wall("Revetment_x4", (-19, -34), (-3, -34)) + wall("Revetment_x4", (-19, 34), (-3, 34))
    parts += [Part(("@fueller",), 13, -6, 0), Part(("@fueller",), 13, 6, 0, chance=0.8),
              Part(("Oil Barrel",), 10, -22), Part(("Oil Barrel",), 10.9, -22), Part(("Oil Barrel",), 10, -21.1, chance=0.7),
              Part(("FireExtinguisher02",), 9, 20), Part(("@soldier",), 15, 18, 0),
              post("#gun", 18, -30), post("#gun", 18, 30)]
    return parts


def _fuel_pens() -> list[Part]:
    """Fuel in barrels, each lot in its own T-wall pen (DCS's FARP fuel depot), in two rows; the
    refuellers in front."""
    parts = [Part(("FARP Fuel Depot",), f, r, 0) for f in (-5, 4) for r in (-9, 0, 9)]
    parts += [Part(("@fueller",), 16, -5, 0), Part(("@fueller",), 16, 5, 0, chance=0.7),
              Part(("FireExtinguisher02",), 9, -15), Part(("@soldier",), 10, 15, 0),
              post("#gun", 24, -20), post("#gun", 24, 20)]
    return parts


def _ammo_bays() -> list[Part]:
    """Two bays walled by revetments on three sides, an ammunition dump in each; a bomb lift, crates
    and a truck in front."""
    parts = wall("Revetment_x4", (-12, -16.2), (4, -16.2)) + wall("Revetment_x4", (-12, 0), (4, 0)) \
        + wall("Revetment_x4", (-12, 16.2), (4, 16.2))
    parts += wall("Revetment_x4", (-12.5, -16.2), (-12.5, 0)) + wall("Revetment_x4", (-12.5, 0), (-12.5, 16.2))
    parts += [Part(("FARP Ammo Dump Coating",), -5, -8.1, 0), Part(("FARP Ammo Dump Coating",), -5, 8.1, 0),
              Part(CARGO, 2, -10), Part(CARGO, 2, -8.5), Part(CARGO, 2, 8.5), Part(CARGO, 2, 10),
              Part(("MJ-1_01",), 9, -4, 90), Part(("m117_cargo",), 9, 2), Part(("@truck",), 14, 9, 90),
              Part(("@soldier",), 10, -12, 0), post("#gun", 18, -18)]
    return parts


def _ammo_bunkers() -> list[Part]:
    """Two bunkers inside T-walls (4 x 3 sections), crates and a truck at the gate."""
    parts, d, w, _ = box_wall(TWALLS[0], 4, 3)
    f = d / 2
    parts += [Part(("Bunker",), -4, -9, 0), Part(("Bunker",), -4, 9, 0),
              Part(CARGO, 7, -3), Part(CARGO, 7, -1.5), Part(("ammo_cargo",), 7, 2),
              Part(("@truck",), f + 6, -8, 90), Part(("@soldier",), f + 3, 4, 0), post("#gun", f + 8, 14)]
    return parts


def _fire_station() -> list[Part]:
    """A shelter over the crash and fire trucks, an office, a windsock."""
    return [Part(("Shelter02",), -2, 0, 0), Part(("P20_01",), -2, -3, 0), Part(("AS32-p25",), -2, 3, 0),
            Part(("Container_office",), -2, 15, 0), Part(("FireExtinguisher02",), 11, 10),
            Part(("@soldier",), 11, 4, 0), Part(("Windsock",), 11, -13)]


def _motor_pool() -> list[Part]:
    """Two big nets with a pair of trucks under each, cars in a row, a container."""
    parts = [Part(BIG_NETS, -2, r, 90) for r in (-8.5, 8.5)]
    parts += [Part(("@truck", "@truck", "@fueller"), -2, r + d, 0) for r in (-8.5, 8.5) for d in (-2.3, 2.3)]
    parts += [Part(("@car",), 11, r, 0) for r in (-6, -2.5, 1)]
    parts += [Part(("Container_40ft",), -13, 0, 90), Part(("Pile of Woods",), -13, 12), Part(("@soldier",), 10, 8, -30)]
    parts += [post("#vehicle", 17, r) for r in (-7, 0, 7)]
    return parts


def _low_bag_pit() -> list[Part]:
    """Low sandbag walls (10 m each) on three sides, open at the back; soldiers and ammunition inside."""
    h = TYPES[LOW_BAGS][1] / 2
    parts = wall(LOW_BAGS, (h, -h), (h, h)) + wall(LOW_BAGS, (h, h), (-h, h)) + wall(LOW_BAGS, (-h, -h), (h, -h))
    return parts + [Part(("ammo_cargo",), -3.5, 3.5), post("#gun", 0.5, 0), post("#man", -3, -3), post("#man", -7, 2)]


def _bag_shape(t: str) -> Callable[[], list[Part]]:
    def shape() -> list[Part]:
        return [Part((t,), 0, 0, 0), post("#gun", 0, 0), post("#man", -5, -3), post("#man", -5, 3)]
    shape.__name__ = f"_{t.lower()}"
    return shape


def variant_name(v: Callable[[], list[Part]]) -> str:
    return v.__name__.strip("_").replace("_", " ")


KINDS: dict[str, Kind] = {k.name: k for k in (
    Kind("camp", 32, "apron", (_hesco_camp, _twall_camp)),
    Kind("motor pool", 20, "apron", (_motor_pool,)),
    Kind("fuel farm", 40, "away", (_fuel_tanks, _fuel_pens), store="fuel"),
    Kind("ammunition dump", 26, "away", (_ammo_bays, _ammo_bunkers), store="ammo"),
    Kind("fire station", 22, "runway", (_fire_station,)),
    # Of the big sandbag shapes, only the U (Sandbag_02) looked like a gun pit in DCS; a ring of
    # small stacks (Sandbag_07) looked like arches (2026-12-15).
    Kind("gun pit", 12, "end", (_bag_shape("Sandbag_02"), _low_bag_pit)),
    Kind("guard tower", 13, "edge", (_hesco_tower, _container_tower, _hesco_post)),
)}


def works_for(stands: int) -> list[str]:
    """Which works a base has, by its size (parking spots): a small field fewer."""
    out = ["fire station", "fuel farm", "ammunition dump", "camp", "motor pool"]
    if stands >= 40:
        out += ["camp", "fuel farm"]
    out += ["gun pit"] * (4 if stands >= 40 else 2)
    out += ["guard tower"] * (6 if stands >= 40 else 3)
    return out


# ---------- where ----------

CELL_M = 100.0           # the grid the clearances are looked up in


@dataclass
class Ground:
    """What a base's works keep clear of: its taxiways and runways (segments), parking spots and
    buildings (anything with ``distance(p)``, e.g. campaign/ride.py's ``Footprint``). ``lines``:
    each taxiway's and runway's whole polyline (where the candidates are walked)."""
    taxiways: list[tuple[Pos, Pos]]
    runways: list[tuple[Pos, Pos]]
    stands: list[Pos]
    buildings: list = field(default_factory=list)
    lines: list[tuple[list[Pos], bool]] = field(default_factory=list)

    @staticmethod
    def of(net, stands: Iterable[Pos], buildings: Iterable = ()) -> "Ground":
        taxi, rwy = [], []
        for e in net.edges:
            for a, b in zip(e.points, e.points[1:]):
                (rwy if e.runway else taxi).append((a, b))
        return Ground(taxi, rwy, list(stands), list(buildings),
                      [(list(e.points), bool(e.runway)) for e in net.edges if len(e.points) > 1])

    def __post_init__(self) -> None:
        if not self.lines:
            self.lines = [([a, b], False) for a, b in self.taxiways] + [([a, b], True) for a, b in self.runways]
        self._grid: dict[tuple[int, int], list[tuple[int, int, int]]] = {}   # cell -> (kind, index, 0)
        for kind, segs in enumerate((self.taxiways, self.runways)):
            for i, (a, b) in enumerate(segs):
                for c in _cells_along(a, b):
                    self._grid.setdefault(c, []).append((kind, i, 0))
        for i, p in enumerate(self.stands):
            self._grid.setdefault(_cell(p), []).append((2, i, 0))
        for i, bd in enumerate(self.buildings):
            self._grid.setdefault(_cell(bd.pos), []).append((3, i, 0))

    def near(self, p: Pos, reach: float) -> Iterable[tuple[int, int, int]]:
        """What's in the grid cells within ``reach`` of ``p`` (perhaps more)."""
        n = int(math.ceil(reach / CELL_M))
        ci, cj = _cell(p)
        for di in range(-n, n + 1):
            for dj in range(-n, n + 1):
                yield from self._grid.get((ci + di, cj + dj), ())

    def centre(self) -> Pos:
        pts = [p for s in self.taxiways + self.runways for p in s]
        return Pos(sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts)) if pts else Pos(0, 0)


@dataclass
class Work:
    kind: str
    pos: Pos
    heading: float              # radians from north: its front, towards the taxiway it's beside
    items: list[Placed]
    store: str | None = None
    variant: str = ""           # which of its kind's layouts
    posts: list[Post] = field(default_factory=list)   # the garrison's places in it


def _cell(p: Pos) -> tuple[int, int]:
    return int(math.floor(p.x / CELL_M)), int(math.floor(p.y / CELL_M))


def _cells_along(a: Pos, b: Pos) -> set[tuple[int, int]]:
    n = max(1, int(_d(a, b) / (CELL_M / 2)))
    return {_cell(Pos(a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n)) for k in range(n + 1)}


def _seg(p: Pos, a: Pos, b: Pos) -> tuple[float, Pos]:
    dx, dy = b.x - a.x, b.y - a.y
    t = max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy or 1.0)))
    q = Pos(a.x + dx * t, a.y + dy * t)
    return math.hypot(p.x - q.x, p.y - q.y), q


def _dist(p: Pos, segs: Sequence[tuple[Pos, Pos]]) -> float:
    return min((_seg(p, a, b)[0] for a, b in segs), default=math.inf)


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


@dataclass
class Spot:
    pos: Pos
    heading: float
    runway: bool                # beside the runway (else a taxiway)


def candidates(g: Ground, radius: float) -> list[Spot]:
    """Centres beside the taxiways and runways where a work this big fits: its circle clear of
    them all, the parking and the buildings."""
    cache = g.__dict__.setdefault("_candidates", {})
    if radius in cache:
        return cache[radius]
    out = []
    for line, rwy in g.lines:
        clear = RUNWAY_CLEAR_M if rwy else TAXI_CLEAR_M
        for foot, (ux, uy) in _walk(line, STEP_M):
            for side in (-1, 1):
                nx, ny = -uy * side, ux * side
                for extra in (2, 40, 90):
                    off = clear + radius + extra
                    p = Pos(foot.x + nx * off, foot.y + ny * off)
                    out.append(Spot(p, math.atan2(-ny, -nx), rwy))
    cache[radius] = [s for s in out if fits(g, s.pos, radius)]
    return cache[radius]


def _walk(line: list[Pos], step: float) -> Iterable[tuple[Pos, tuple[float, float]]]:
    """Points every ``step`` along a polyline (from half a step in), with the way it runs there."""
    at = step / 2
    done = 0.0
    for a, b in zip(line, line[1:]):
        ln = _d(a, b)
        if ln < 1e-6:
            continue
        ux, uy = (b.x - a.x) / ln, (b.y - a.y) / ln
        while at <= done + ln:
            t = at - done
            yield Pos(a.x + ux * t, a.y + uy * t), (ux, uy)
            at += step
        done += ln


def fits(g: Ground, p: Pos, radius: float) -> bool:
    reach = RUNWAY_CLEAR_M + radius
    for kind, i, _ in g.near(p, reach):
        if kind == 0:
            if _seg(p, *g.taxiways[i])[0] < TAXI_CLEAR_M + radius:
                return False
        elif kind == 1:
            if _seg(p, *g.runways[i])[0] < RUNWAY_CLEAR_M + radius:
                return False
        elif kind == 2:
            if _d(p, g.stands[i]) < STAND_CLEAR_M + radius:
                return False
        elif g.buildings[i].distance(p) < BUILDING_CLEAR_M + radius:
            return False
    for a, b in _approaches(g):
        if _seg(p, a, b)[0] < RUNWAY_CLEAR_M + radius:
            return False
    return True


def _approaches(g: Ground) -> list[tuple[Pos, Pos]]:
    """Each runway's centre line carried on RUNWAY_END_M past both its ends."""
    if "_approaches" not in g.__dict__:
        out = []
        for a, b in _runways(g):
            ln = _d(a, b)
            if ln < 1e-6:
                continue
            ux, uy = (b.x - a.x) / ln, (b.y - a.y) / ln
            out += [(b, Pos(b.x + ux * RUNWAY_END_M, b.y + uy * RUNWAY_END_M)),
                    (a, Pos(a.x - ux * RUNWAY_END_M, a.y - uy * RUNWAY_END_M))]
        g.__dict__["_approaches"] = out
    return g.__dict__["_approaches"]


def _score(kind: Kind, s: Spot, g: Ground, centre: Pos, ends: list[Pos], mid: Pos | None) -> float:
    """Lower is better."""
    stand = min((_d(s.pos, g.stands[i]) for k, i, _ in g.near(s.pos, 2 * AWAY_M) if k == 2), default=2 * AWAY_M)
    if kind.where == "apron":
        return abs(stand - APRON_M) + (200 if s.runway else 0)
    if kind.where == "away":
        return (0 if stand >= AWAY_M else 1000) + abs(stand - 1.5 * AWAY_M) * 0.3 + (100 if s.runway else 0)
    if kind.where == "runway":
        # beside a taxiway (the trucks' way out) nearest the runway's middle
        return (_d(s.pos, mid) if mid else 0) + (500 if s.runway else 0)
    if kind.where == "end":
        return min((_d(s.pos, e) for e in ends), default=0.0)
    return -_d(s.pos, centre)    # edge: as far out as it goes


def _runways(g: Ground) -> list[tuple[Pos, Pos]]:
    """Each runway's two ends: its pieces joined where they meet, then the farthest two points."""
    pieces = [list(line) for line, rwy in g.lines if rwy]
    chains: list[list[Pos]] = []
    for pc in pieces:
        hit = [c for c in chains if any(_d(p, q) < 5 for p in (pc[0], pc[-1]) for q in c)]
        merged = pc + [p for c in hit for p in c]
        chains = [c for c in chains if c not in hit] + [merged]
    out = []
    for c in chains:
        a, b = max(((p, q) for i, p in enumerate(c) for q in c[i + 1:]), key=lambda pq: _d(*pq), default=(c[0], c[-1]))
        out.append((a, b))
    return out


def plan(g: Ground, side: Side, seed: str, key: str, kinds: Sequence[str] | None = None) -> list[Work]:
    """The base's works (``works_for`` by its parking, unless ``kinds``), each at the best spot
    left for its kind; which of the near-best, and each work's variant, by ``seed`` and ``key``
    (the base). Works that find no room are left out."""
    kinds = list(kinds) if kinds is not None else works_for(len(g.stands))
    rng = variety.rng(seed, f"works:{key}")
    centre = g.centre()
    runways = _runways(g)
    ends = [p for a, b in runways for p in (a, b)]
    longest = max(runways, key=lambda r: _d(*r), default=None)
    mid = Pos((longest[0].x + longest[1].x) / 2, (longest[0].y + longest[1].y) / 2) if longest else None
    done: list[Work] = []
    for name in kinds:
        kind = KINDS[name]
        spots = [s for s in candidates(g, kind.radius)
                 if all(_d(s.pos, w.pos) >= kind.radius + KINDS[w.kind].radius + WORK_GAP_M for w in done)]
        if kind.where in ("edge", "end"):   # spread round the base: away from the others of its kind too
            mine = [w.pos for w in done if w.kind == name]
            spread = 1.5 if kind.where == "edge" else 0.5
            spots.sort(key=lambda s: _score(kind, s, g, centre, ends, mid)
                       - spread * min(min((_d(s.pos, t) for t in mine), default=0.0), 1500.0))
        else:
            spots.sort(key=lambda s: _score(kind, s, g, centre, ends, mid))
        if not spots:
            continue
        s = spots[min(len(spots) - 1, int(rng.random() ** 2 * min(len(spots), 6)))]   # one of the best few
        variant = kind.variants[rng.randrange(len(kind.variants))]
        parts = variant()
        done.append(Work(name, s.pos, s.heading, lay(parts, s.pos, s.heading, side, rng), kind.store,
                         variant_name(variant), posts_of(parts, s.pos, s.heading)))
    return done


def side_type(t: str, side: Side, rng: random.Random) -> str:
    if t.startswith("@"):
        opts = SIDE_TYPES[t].get(side) or SIDE_TYPES[t][Side.BLUE]
        return opts[rng.randrange(len(opts))]
    return t


def lay(parts: Sequence[Part], at: Pos, heading: float, side: Side, rng: random.Random, *,
        full: bool = False) -> list[Placed]:
    """A work's parts in the world: each picked, placed and turned (``full``: every part, the
    optional ones too)."""
    fx, fy = math.cos(heading), math.sin(heading)
    rx, ry = -fy, fx
    out = []
    picked: dict[str, str] = {}
    for p in parts:
        if p.types[0] in POST_ROLES:
            continue   # the garrison's (posts_of)
        if not full and p.chance < 1 and rng.random() >= p.chance:
            continue
        if p.same and p.same in picked:
            t = picked[p.same]
        else:
            t = side_type(p.types[rng.randrange(len(p.types))], side, rng)
            if p.same:
                picked[p.same] = t
        cat, ln, wd = TYPES[t]
        pos = Pos(at.x + fx * p.fwd + rx * p.right, at.y + fy * p.fwd + ry * p.right)
        h = (heading + math.radians(p.turn)) % (2 * math.pi)
        of, orr = OFFSETS.get(t, (0.0, 0.0))
        origin = Pos(pos.x - math.cos(h) * of + math.sin(h) * orr, pos.y - math.sin(h) * of - math.cos(h) * orr)
        out.append(Placed(t, cat, origin, h, outline(pos, h, ln, wd)))
    return out


def posts_of(parts: Sequence[Part], at: Pos, heading: float) -> list[Post]:
    """The garrison's places in a work laid at ``at``, facing ``heading``."""
    fx, fy = math.cos(heading), math.sin(heading)
    rx, ry = -fy, fx
    return [Post(p.types[0][1:], Pos(at.x + fx * p.fwd + rx * p.right, at.y + fy * p.fwd + ry * p.right))
            for p in parts if p.types[0] in POST_ROLES]
