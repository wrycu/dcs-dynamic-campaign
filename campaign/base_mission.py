"""The campaign's base mission: what every mission the campaign loads is built on.

The skeleton is a mission saved once in the Mission Editor (``data/missions/campaign-base-<map>.miz``):
the map, no units but one Client group per aircraft type players fly (the patterns session Client
groups are cloned from, by type, with their radios and settings; every built mission drops them),
no triggers. Each mission the server builds
(campaign/session.py: the base at a new campaign, session missions, the catch-up to the campaign's
time) gets from here:

- the sides' countries: blue CJTF Blue, the USA and the scenario's blue countries; red CJTF Red
  and its red countries; every other country neutral;
- each airbase's coalition: who holds it in the campaign (captured bases change side in DCS);
- the bullseye, at the scenario's area centre, for both sides;
- the forced options (``FORCED_OPTIONS``): no labels, the F10 map shows only allies;
- the briefing: the scenario's title and description;
- a marker (``CAMPAIGN_ID``, set by the bridge loader): the campaign it was built for, so the
  server can tell its own missions from others (campaign/server.py).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from .model import CampaignState, ObjectiveType, Pos, Side, Theater

log = logging.getLogger("campaign")

ROOT = Path(__file__).resolve().parent.parent
SKELETONS = ROOT / "data" / "missions"
TEMPLATE_GROUP = "Client template"
AIRBASES_CACHE = ROOT / "build" / "cache" / "airbases"   # the server's (campaign/server.py), from its last run

# Mission-forced options (decided 2026-12-13): no labels, and the F10 map shows only allies (the
# side's own picture is the briefing room's). ``labels``: 0 none (the options' list: none, full,
# abbreviated, dot only, neutral dot).
FORCED_OPTIONS: dict[str, Any] = {"labels": 0, "optionsView": "optview_onlyallies"}
# Test aid ([server] see_all, --see-all): the F10 map shows everything, both sides, statics too,
# with full labels, and external views of any unit, to find what the campaign put where.
SEE_ALL_OPTIONS: dict[str, Any] = {"labels": 1, "optionsView": "optview_all", "externalViews": True}

# DCS country ids (Scripts/Database/db_countries.lua order) for the countries scenarios name (the
# map layer's, from Natural Earth).
COUNTRY_IDS: dict[str, int] = {
    "USA": 2, "Turkey": 3, "Israel": 15, "Iraq": 35, "Syria": 47, "Jordan": 59, "Lebanon": 79,
    "Cyprus": 84, "Iran": 34, "Saudi Arabia": 42, "Egypt": 29,
}
CJTF = {Side.BLUE: 80, Side.RED: 81}


def skeleton_for(theater_map: str) -> Path:
    return SKELETONS / f"campaign-base-{theater_map.lower()}.miz"


def coalitions(side_countries: dict[Side, list[str]]) -> dict[str, list[int]]:
    """The patcher's ``coalitions``: each side's DCS country ids."""
    blue = [CJTF[Side.BLUE], COUNTRY_IDS["USA"]] + [COUNTRY_IDS[c] for c in side_countries.get(Side.BLUE, [])
                                                    if c in COUNTRY_IDS]
    red = [CJTF[Side.RED]] + [COUNTRY_IDS[c] for c in side_countries.get(Side.RED, []) if c in COUNTRY_IDS]
    for side, names in side_countries.items():
        for c in names:
            if c not in COUNTRY_IDS:
                log.warning("BASE no DCS country id for %r (%s): it stays neutral", c, side.name.lower())
    return {"blue": sorted(set(blue)), "red": sorted(set(red) - set(blue))}


def airdrome_ids(airbases: dict[str, dict] | None, theater_map: str) -> dict[str, int]:
    """DCS airbase name -> airdrome id: DCS's (the engine's ``airbases``), else the cache the server
    keeps from its last run on the map (build/cache/airbases)."""
    if not airbases:
        path = AIRBASES_CACHE / f"{theater_map.lower()}.json"
        try:
            airbases = json.loads(path.read_text()).get("airbases") or {}
        except (OSError, ValueError):
            log.warning("BASE no airbase ids (DCS not connected, no %s): airbases keep the skeleton's sides", path)
            return {}
    return {name: int(ab["id"]) for name, ab in airbases.items() if isinstance(ab, dict) and "id" in ab
            and ab.get("category", 0) == 0}


def airbase_coalitions(state: CampaignState, theater: Theater, ids: dict[str, int]) -> dict[int, str]:
    """Each campaign airbase's DCS coalition: who holds it."""
    out = {}
    for oid, os_ in state.objectives.items():
        o = theater.objectives.get(oid)
        if o is None or o.type is not ObjectiveType.AIRBASE or not o.dcs_airbase or o.dcs_airbase not in ids:
            continue
        out[ids[o.dcs_airbase]] = {Side.BLUE: "BLUE", Side.RED: "RED"}.get(os_.owner, "NEUTRAL")
    return out


def params(state: CampaignState, theater: Theater, side_countries: dict[Side, list[str]], *,
           airdromes: dict[str, int], bullseye: Pos | None, title: str, description: str) -> dict[str, Any]:
    """The patcher's parameters for the campaign's base (tools/miz/patch_mission.lua)."""
    out: dict[str, Any] = {"coalitions": coalitions(side_countries), "forced_options": dict(FORCED_OPTIONS),
                           "texts": {"sortie": title, "descriptionText": description,
                                     "descriptionBlueTask": description, "descriptionRedTask": ""}}
    if bullseye is not None:
        out["bullseye"] = {s: {"x": bullseye.x, "y": bullseye.y} for s in ("blue", "red")}
    ab = airbase_coalitions(state, theater, airdromes)
    if ab:
        out["airbase_coalitions"] = ab
    return out


def marker(campaign_id: str) -> str:
    """The bridge loader's preamble: the campaign this mission was built for."""
    return f'CAMPAIGN_ID = "{campaign_id}"\n'
