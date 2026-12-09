"""What goes on a jet's SA page at spawn: the enemy's air defence and the front line, as the
flight's side knows them (the war map's ``Picture``: the side's beliefs, item 28).

The Hornet takes them from the cartridge the session mission loads for each of its players
(campaign/session.py): up to ``HORNET_MAX_MEZ`` threat rings, the ones whose rings come closest
to the flight's route first, and the front near the route as up to three lines of seven points.
Fixed at Commit: the server can't change a jet's cartridge mid-mission.
"""
from __future__ import annotations

import math
from typing import Any

from .dtc import HORNET_FLOT_POINTS, HORNET_MAX_FLOT, HORNET_MAX_MEZ, MezThreat
from .model import Pos
from .warmap import _dist_to_route, _simplify

NM = 1852.0
FLOT_REACH_M = 100 * NM      # the front this close to the route goes on the SA page

# Our system names (warmap.sam_name) -> the Hornet's MEZ_THRTS_defs name and label.
HORNET_MEZ_TYPES = {
    "SA-2": ("SAM SA-2 'Guideline'", "2"), "SA-3": ("SAM SA-3 'Goa'", "3"), "SA-5": ("SAM SA-5 'Gammon'", "5"),
    "SA-6": ("SAM SA-6 'Gainful'", "6"), "SA-8": ("SAM SA-8 'Gecko'", "8"), "SA-9": ("SAM SA-9 'Gaskin'", "9"),
    "SA-10": ("SAM SA-10 'Grumble'", "10"), "SA-11": ("SAM SA-11 'Gadfly'", "11"),
    "SA-13": ("SAM SA-13 'Gopher'", "13"), "SA-15": ("SAM SA-15 'Gauntlet'", "15"),
    "SA-19": ("SAM SA-19 'Grison'", "19"), "SA-22": ("SAM SA-22 'Greyhound'", "22"),
    "Hawk": ("SAM Hawk", "HK"), "Patriot": ("SAM Patriot", "P"), "NASAMS": ("SAM NASAMS", "NS"),
    "Roland": ("SAM Roland", "RO"), "Avenger": ("SAM Avenger", "AV"), "Chaparral": ("SAM Chaparrel", "CH"),
    "Gepard": ("SPAAA Gepard", "A"), "Vulcan": ("SPAAA Vulcan", "A"), "ZSU-23-4": ("SPAAA ZSU-23-4", "A"),
    "ZSU-57-2": ("SPAAA ZSU-57-2", "A"),
}


def mez_type(name: str) -> tuple[str, str]:
    """(MEZ_THRTS_defs name, label) for one of our system names; "Custom" for the rest."""
    if name in HORNET_MEZ_TYPES:
        return HORNET_MEZ_TYPES[name]
    return "Custom", (name[3:] if name.startswith("SA-") else "A" if name.startswith("ZU") else name[:3]).upper()


def threats(enemy_ad: list[tuple[Any, str, float, Any]], route: list[Pos],
            limit: int = HORNET_MAX_MEZ) -> list[MezThreat]:
    """The side's believed air defence (``Picture.enemy_ad``: unit, name, range m, icon), the
    rings closest to the route first (inside it: the furthest in first), at most ``limit``."""
    if not route:
        return []
    ranked = sorted(enemy_ad, key=lambda e: (_dist_to_route(e[0].pos, route) - e[2], e[0].id))
    out = []
    for u, name, rng, _icon in ranked[:limit]:
        kind, text = mez_type(name)
        out.append(MezThreat(u.pos, text, kind, rng / NM))
    return out


def flot(front: list[list[dict[str, float]]], route: list[Pos], reach_m: float = FLOT_REACH_M,
         lines: int = HORNET_MAX_FLOT, points: int = HORNET_FLOT_POINTS) -> list[list[Pos]]:
    """The front near the route (``Territory.front``: polylines of {x, y}): its runs within
    ``reach_m`` of the route, the longest ``lines`` of them, each simplified to ``points``."""
    if not route:
        return []
    runs: list[list[tuple[float, float]]] = []
    for line in front:
        run: list[tuple[float, float]] = []
        for p in line:
            if _dist_to_route(Pos(p["x"], p["y"]), route) <= reach_m:
                run.append((p["x"], p["y"]))
            elif run:
                runs.append(run)
                run = []
        if run:
            runs.append(run)

    def length(r: list[tuple[float, float]]) -> float:
        return sum(math.dist(a, b) for a, b in zip(r, r[1:]))

    runs = sorted((r for r in runs if len(r) >= 2), key=length, reverse=True)[:lines]
    out = []
    for r in runs:
        tol = 500.0
        pts = _simplify(r, tol)
        while len(pts) > points:
            tol *= 1.5
            pts = _simplify(r, tol)
        out.append([Pos(x, y) for x, y in pts])
    return out
