"""Write native DCS data cartridges (.dtc) so players can load campaign waypoints in the jet.

A .dtc is JSON: ``{"type": <aircraft type>, "name": <name>, "data": {...}}``. ``data`` follows
the per-aircraft template in ``CoreMods/aircraft/<module>/DTC/<type>_DTC.lua``. The in-sim DTC
manager (briefing screen, dynamic-slot dialog, or in the cockpit, e.g. the Hornet's
RShift+RCtrl+K "Open DTC Interface") can import any .dtc from ``Saved Games/DCS/DTC/``.

Formats were read from the DCS 2.9.31 install; only the F/A-18C is implemented so far: its
waypoints (WYPT) and, for the SA page, threat rings (``SA.MEZ_THRTS``, from ``SA/MEZ_THRTS.lua``)
and the front line (``SA.FAOR_FLOT.FLOT``, from ``SA/FAOR_FLOT.lua``).
Coordinates are DCS map metres (x north, y east), the same as ``model.Pos``.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .model import Pos


@dataclass
class DtcWaypoint:
    pos: Pos
    elev_m: float      # the waypoint's elevation (the Hornet's WYPT ELEV: ground level for a target)
    note: str = ""
    alt_m: float | None = None       # the planned altitude there, in a sequence (else elev_m)
    speed_kmh: float | None = None   # the planned speed on the way there, in a sequence


@dataclass
class MezThreat:
    """A threat ring on the Hornet's SA page: ``threat_type`` one of MEZ_THRTS_defs' names (or
    "Custom"), ``text`` its label there ("6")."""
    pos: Pos
    text: str
    threat_type: str
    radius_nm: float


HORNET_MAX_MEZ = 40          # MEZ_THRTS.lua's MAX_MEZ_THRTS
HORNET_MAX_FLOT = 3          # FAOR_FLOT.lua's MAX_FLOT_LINES...
HORNET_FLOT_POINTS = 7       # ...and MAX_LINE_POINTS


def _hornet_mez(num: int, t: MezThreat) -> dict:
    # The record MEZ_THRTS.lua's onWaypointAdd_SA_MEZ_THRTS creates (radius in nm).
    return {"id": f"MEZ_THRTS_{num}", "num": num, "x": t.pos.x, "y": t.pos.y, "text": t.text,
            "threat_type": t.threat_type, "threat_ring_radius": round(t.radius_nm, 1), "threat_level": 1}


def _hornet_flot(num: int, line: list[Pos]) -> dict:
    # As FAOR_FLOT.lua makes a FLOT line.
    return {"id": f"FLOT_{num}", "num": num, "note": "",
            "points": [{"id": f"FLOT_{num}_PT_{k}", "x": p.x, "y": p.y} for k, p in enumerate(line, start=1)]}


def _hornet_nav_point(num: int, wp: DtcWaypoint, route: int | None = None) -> dict:
    # Field set copied from WYPT_NAV.lua (the record the DTC map editor creates).
    pt = {
        "id": f"STPT{num}", "idOA": f"OA{num}", "idOA_Line": f"OA{num}Line",
        "wypt_num": num, "x": wp.pos.x, "y": wp.pos.y, "alt": wp.elev_m,
        "note": wp.note, "text_note": wp.note,
        "R1": False, "R2": False, "R3": False,
        "altitudeType": 1, "velocityType": 3,
        "isOA": False, "OA_Range": 0.0, "OA_Bearing": 0.0, "OA_X": 0.0, "OA_Y": 0.0, "OA_Alt": 0.0,
        "OA_DeltaX": 0.0, "OA_DeltaY": 0.0,
        "OA_Bearing_Units": 1, "OA_Range_Units": 1, "OA_Elevation_Units": 1,
    }
    if route is not None:
        pt[f"R{route}"] = True
        pt[f"R{route}_order"] = num
    return pt


def _route_plan(route: int, num: int, wp: DtcWaypoint) -> dict:
    # What ROUTE_SEQ.lua creates for each point of a sequence (speed in km/h, alt in m).
    return {"route_num": route, "wypt_num": num, "alt": wp.alt_m if wp.alt_m is not None else wp.elev_m,
            "altitudeType": 1, "speed": round(wp.speed_kmh, 1) if wp.speed_kmh else 463.0, "ETA": 0,
            "FIX_Time": False, "TGT": False}


def hornet_dtc(name: str, theatre: str, waypoints: list[DtcWaypoint], route: int | None = None, *,
               threats: list[MezThreat] | None = None, flot: list[list[Pos]] | None = None) -> dict:
    """An F/A-18C cartridge whose waypoints 1..n are the given points.

    By default the points are in no route sequence, like points made in the DTC editor. With
    ``route`` (1-3) they also form that sequence, with the per-point planning data
    (``NAV_ROUTE``) the editor writes for one.

    ``threats`` and ``flot`` (the front line, as up to 3 lines of 2..7 points) go in the SA
    partition, for the SA page; without either, only the WYPT partition is written. On import (``setData`` in FA-18C_hornet_DTC.lua) every
    partition present replaces the jet's defaults and every partition left out keeps them, so
    stub partitions are harmful: an empty ``SA.FAOR_FLOT`` crashes the importer and breaks the
    DTC window. ``theatre`` must equal the terrain id (``env.mission.theatre``, e.g. "Syria"),
    or the waypoints are silently dropped.
    """
    if not 1 <= len(waypoints) <= 59:
        raise ValueError("the Hornet takes 1..59 waypoints")
    if route is not None and route not in (1, 2, 3):
        raise ValueError("route sequence must be 1, 2 or 3")
    wypt: dict = {
        "NAV_PTS": [_hornet_nav_point(i, wp, route) for i, wp in enumerate(waypoints, start=1)],
        "mirror_NAV_PTS": False,  # use these points, not the mission editor route
    }
    if route is not None:
        # The importer indexes NAV_ROUTE[1..3]; a JSON array decodes to exactly that.
        routes: list[dict] = [{}, {}, {}]
        routes[route - 1] = {f"STPT{i}": _route_plan(route, i, wp) for i, wp in enumerate(waypoints, start=1)}
        wypt["NAV_ROUTE"] = routes
    data = {
        "type": "FA-18C_hornet", "name": name, "terrain": theatre,
        "WYPT": wypt,
    }
    if threats or flot:
        if threats and len(threats) > HORNET_MAX_MEZ:
            raise ValueError(f"the Hornet takes at most {HORNET_MAX_MEZ} MEZ threats")
        lines = [ln for ln in flot or [] if len(ln) >= 2]
        if len(lines) > HORNET_MAX_FLOT or any(len(ln) > HORNET_FLOT_POINTS for ln in lines):
            raise ValueError(f"the Hornet's FLOT is at most {HORNET_MAX_FLOT} lines of {HORNET_FLOT_POINTS} points")
        # setData replaces each SA list it's given and keeps the rest (SETTINGS: MEZ rings and
        # names and the FLOT shown). FAOR_FLOT needs both its lists, or the importer crashes.
        # The jet shows the MEZ level and FLOT line its defaults name; the template's are NONE
        # (FA-18C_hornet_DTC.lua), which hides them all. Every ring is level 1; line 1 is the longest.
        sa: dict = {"mirror_MEZ_THRTS": False,   # the editor's "Do not upload tab data": off
                    "Default_MEZ_THRTS_Level": 1, "Default_FLOT_Line": 1,
                    "MEZ_THRTS": [_hornet_mez(i, t) for i, t in enumerate(threats or [], start=1)]}
        if lines:
            sa["FAOR_FLOT"] = {"FAOR": [], "FLOT": [_hornet_flot(i, ln) for i, ln in enumerate(lines, start=1)]}
        data["SA"] = sa
    return {"type": "FA-18C_hornet", "name": name, "data": data}


def write_dtc(directory: Path, dtc: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{dtc['name']}.dtc"
    path.write_text(json.dumps(dtc, indent=4))
    return path
