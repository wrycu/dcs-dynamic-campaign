"""The scenario layer (roadmap D3): a campaign's starting state, authored on top of a map layer.

A scenario is ``data/scenarios/<name>.toml``. It names the map and the area in play, the sides
(each owning the objectives in its countries), the squadrons, and hand-placed formations; rules
fill in the routine placements (units at military sites, airbase and city defences). See
docs/scenarios.md. ``build_state`` turns it into a ``CampaignState``.

A formation's ``at`` and a squadron's ``base`` may be a list: where it may start, one per
campaign (campaign/variety.py, by the campaign's seed; the first with none). ``[[deployments]]``
move some of a side's army from its military sites to one of a few places each, the same way.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .geo import TERRAINS
from .geography import Geography, load_geography
from .model import (CampaignState, GroundOrder, GroundUnit, ObjectiveDef, ObjectiveState, ObjectiveType, Pos, Side,
                    SideState, Squadron, Theater)
from .ground_war import garrison_for, garrison_unit
from .templates import TEMPLATES
from .theater import load_theater, theater_dir
from .variety import pick, sample
from .victory import WinRule

ROOT = Path(__file__).resolve().parent.parent
NM = 1852.0
RING_M = 1_500        # formations at one site are spread on a ring this far out
SIDES = {"blue": Side.BLUE, "red": Side.RED}


class ScenarioError(Exception):
    pass


# What a military site's name says it holds (first match wins), as templates.
SITE_RULES: list[tuple[str, list[str]]] = [
    (r"air defen[cs]e|syadf", ["red_sa3", "red_sa6"]),
    (r"artillery", ["red_art_bn", "red_art_bn"]),
    (r"armou?red division", ["red_tank_bn", "red_tank_bn", "red_mech_bn"]),
    (r"division", ["red_tank_bn", "red_mech_bn"]),
    (r"brigade|regiment", ["red_tank_bn", "red_mech_bn"]),
    (r"training ground", ["red_old_tank_bn"]),
    (r".", ["red_mech_bn"]),
]


@dataclass
class Placement:
    """Formations at an objective, or at a bearing/range from one."""
    templates: list[str]
    at: str
    side: Side
    brg_nm: tuple[float, float] | None = None   # magnetic bearing, nm from ``at``
    name: str = ""
    order: GroundOrder = GroundOrder.DEFEND
    options: list[str] = field(default_factory=list)   # where it may stage, one per campaign (``at``: the first)


@dataclass
class Deployment:
    """``count`` of a side's army (``roles``) at its military sites, each moved to one of ``to``
    (different ones while there are enough): which formations and where, per campaign."""
    side: Side
    count: int
    to: list[str]
    roles: frozenset[str] = frozenset({"ARMOR", "MECH"})


@dataclass
class ScenarioDef:
    name: str
    title: str
    map: str
    center: str
    radius_nm: float
    magvar: float
    sides: dict[Side, dict]
    owners: dict[str, Side] = field(default_factory=dict)
    squadrons: list[dict] = field(default_factory=list)
    placements: list[Placement] = field(default_factory=list)
    rules: dict = field(default_factory=dict)
    description: str = ""
    victory: dict[Side, WinRule] = field(default_factory=dict)   # [victory]: each side's ways to win (item 19)
    deployments: list[Deployment] = field(default_factory=list)
    start: dt.datetime = dt.datetime(2024, 6, 1, 8, 0)           # the war's first date and time (local)


def _side(v: str, where: str) -> Side:
    if v not in SIDES:
        raise ScenarioError(f"{where}: side must be blue or red, not {v!r}")
    return SIDES[v]


def scenario_path(name: str) -> Path:
    return ROOT / "data" / "scenarios" / f"{name}.toml"


def load_scenario_def(path: Path) -> ScenarioDef:
    try:
        d = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ScenarioError(f"{path}: {e}") from None
    known = {"name", "title", "description", "map", "magvar", "area", "sides", "owners", "squadrons", "formations",
             "rules", "victory", "start", "deployments"}
    if set(d) - known:
        raise ScenarioError(f"{path.name}: unknown keys {sorted(set(d) - known)}")
    rules = dict(d.get("rules") or {})
    rule_keys = {"military_sites", "airbase_defence", "city_defence", "garrisons"}
    if set(rules) - rule_keys:
        raise ScenarioError(f"{path.name}: unknown keys in [rules]: {sorted(set(rules) - rule_keys)}")
    for k, v in (d.get("sides") or {}).items():
        extra = set(v) - {"name", "countries", "posture", "goal", "air", "replacements_per_day", "vehicles_per_day"}
        if extra:
            raise ScenarioError(f"{path.name}: unknown keys in [sides.{k}]: {sorted(extra)}")
        if v.get("posture", "defend") not in ("attack", "defend"):
            raise ScenarioError(f"sides.{k}.posture must be \"attack\" or \"defend\"")
        if v.get("air", "defensive") not in ("offensive", "defensive", "cautious"):
            raise ScenarioError(f"sides.{k}.air must be \"offensive\", \"defensive\" or \"cautious\"")
    for side_key, temps in (rules.get("airbase_defence") or {}).items():
        _side(side_key, "rules.airbase_defence")
        for t in temps:
            if t not in TEMPLATES:
                raise ScenarioError(f"rules.airbase_defence.{side_key}: no template {t!r}")
    for side_key, c in (rules.get("city_defence") or {}).items():
        _side(side_key, "rules.city_defence")
        for t in c.get("templates") or []:
            if t not in TEMPLATES:
                raise ScenarioError(f"rules.city_defence.{side_key}: no template {t!r}")
    victory = _victory(d.get("victory") or {}, path.name)
    start = d.get("start", ScenarioDef.start)
    if isinstance(start, dt.date) and not isinstance(start, dt.datetime):
        start = dt.datetime(start.year, start.month, start.day, 8, 0)
    if not isinstance(start, dt.datetime):
        raise ScenarioError(f"{path.name}: start must be a date and time, e.g. 2024-06-01T08:00:00")
    try:
        area = d["area"]
        sides = {_side(k, "sides"): v for k, v in d["sides"].items()}
        placements = []
        for i, f in enumerate(d.get("formations") or []):
            for t in f["templates"]:
                if t not in TEMPLATES:
                    raise ScenarioError(f"formations[{i}]: no template {t!r}")
            brg = f.get("brg_nm")
            options = _options(f["at"], f"formations[{i}].at")
            placements.append(Placement(templates=list(f["templates"]), at=options[0], side=_side(f["side"], f"formations[{i}]"),
                                        brg_nm=(float(brg[0]), float(brg[1])) if brg else None, name=f.get("name", ""),
                                        order=GroundOrder[f.get("order", "DEFEND").upper()], options=options))
        deployments = []
        for i, v in enumerate(d.get("deployments") or []):
            where = f"deployments[{i}]"
            extra = set(v) - {"side", "count", "to", "roles"}
            if extra:
                raise ScenarioError(f"{where}: unknown keys {sorted(extra)}")
            roles = frozenset(r.upper() for r in v.get("roles", ["armor", "mech"]))
            if roles - {"ARMOR", "MECH", "INFANTRY", "ARTILLERY"}:
                raise ScenarioError(f"{where}.roles: armor, mech, infantry or artillery")
            count = v["count"]
            if not isinstance(count, int) or count < 1:
                raise ScenarioError(f"{where}.count must be a whole number above 0")
            deployments.append(Deployment(_side(v["side"], where), count, _options(v["to"], f"{where}.to"), roles))
        for i, q in enumerate(d.get("squadrons") or []):
            if "base" in q:
                _options(q["base"], f"squadrons[{i}].base")
        return ScenarioDef(name=d["name"], title=d.get("title", d["name"]), map=d["map"], center=area["center"],
                           radius_nm=float(area["radius_nm"]), magvar=float(d.get("magvar", 0.0)), sides=sides,
                           owners={k: _side(v, f"owners.{k}") for k, v in (d.get("owners") or {}).items()},
                           squadrons=list(d.get("squadrons") or []), placements=placements,
                           rules=rules, description=d.get("description", ""), victory=victory,
                           start=start.replace(tzinfo=None), deployments=deployments)
    except KeyError as e:
        raise ScenarioError(f"{path.name}: missing {e}") from None


def _options(v, where: str) -> list[str]:
    """An objective id, or a list of them (one per campaign)."""
    out = [v] if isinstance(v, str) else v
    if not isinstance(out, list) or not out or not all(isinstance(o, str) for o in out):
        raise ScenarioError(f"{where} must be an objective id or a list of them")
    return list(out)


def _victory(d: dict, where: str) -> dict[Side, WinRule]:
    """``[victory.blue]``, ``[victory.red]``: each side's ways to win (campaign/victory.py)."""
    out = {}
    for k, v in d.items():
        side = _side(k, f"{where}: victory")
        if not isinstance(v, dict):
            raise ScenarioError(f"{where}: victory.{k} must be a table")
        extra = set(v) - {"hold", "enemy_army_below", "after_days"}
        if extra:
            raise ScenarioError(f"{where}: unknown keys in [victory.{k}]: {sorted(extra)}")
        hold = v.get("hold", [])
        if not isinstance(hold, list) or not all(isinstance(o, str) for o in hold):
            raise ScenarioError(f"{where}: victory.{k}.hold must be a list of objective ids")
        below, days = v.get("enemy_army_below"), v.get("after_days")
        if below is not None and (not isinstance(below, (int, float)) or not 0 < below < 1):
            raise ScenarioError(f"{where}: victory.{k}.enemy_army_below must be a share between 0 and 1, e.g. 0.4")
        if days is not None and (not isinstance(days, (int, float)) or days <= 0):
            raise ScenarioError(f"{where}: victory.{k}.after_days must be a number of days above 0")
        if not hold and below is None and days is None:
            raise ScenarioError(f"{where}: [victory.{k}] gives no way to win (hold, enemy_army_below or after_days)")
        out[side] = WinRule(hold=list(hold), enemy_army_below=None if below is None else float(below),
                            after_days=None if days is None else float(days))
    return out


def _offset(p: Pos, brg_mag: float, nm: float, magvar: float) -> Pos:
    t = math.radians(brg_mag + magvar)
    return Pos(p.x + nm * NM * math.cos(t), p.y + nm * NM * math.sin(t))


@dataclass
class Built:
    state: CampaignState
    theater: Theater
    in_play: set[str]
    warnings: list[str]


def build_state(sd: ScenarioDef, theater: Theater | None = None, geo: Geography | None = None, *,
                seed: str = "") -> Built:
    """The starting CampaignState of a scenario. ``seed`` (the campaign's id) picks among the
    options it gives (campaign/variety.py); none: the first of each."""
    theater = theater or load_theater(theater_dir(sd.map) / "map.json")
    geo = geo if geo is not None else load_geography(theater_dir(sd.map))
    objs = theater.objectives
    warnings: list[str] = []
    if sd.center not in objs:
        raise ScenarioError(f"area.center {sd.center!r} is not an objective of the {sd.map} map layer")
    c = objs[sd.center].pos
    in_play = {oid for oid, o in objs.items() if math.dist((o.pos.x, o.pos.y), (c.x, c.y)) <= sd.radius_nm * NM}

    st = CampaignState(theater_map=sd.map, clock=0.0, seed=seed,
                       sides={s: SideState(side=s, target_weights={},
                                           aircraft_per_day=float(sd.sides.get(s, {}).get("replacements_per_day", 0.0)),
                                           vehicles_per_day=float(sd.sides.get(s, {}).get("vehicles_per_day", 0.0)))
                              for s in (Side.BLUE, Side.RED)})
    country_side = {country: s for s, v in sd.sides.items() for country in v.get("countries", [])}
    for oid in sorted(in_play):
        o = objs[oid]
        owner = sd.owners.get(oid) or country_side.get(o.country or "", Side.NEUTRAL)
        st.objectives[oid] = ObjectiveState(id=oid, owner=owner)
        if sd.rules.get("garrisons", True) and o.area_of is None:
            g = garrison_for(o, owner, seed)
            if g:
                garrison_unit(st, o, owner, g)
    for oid in sd.owners:
        if oid not in in_play:
            warnings.append(f"owners: {oid!r} isn't in play")
    for side, v in sd.sides.items():
        goal = v.get("goal")
        if goal and goal not in in_play:
            raise ScenarioError(f"sides.{side.name.lower()}.goal: {goal!r} isn't an objective in play")
    for side, r in sd.victory.items():
        for oid in r.hold:
            if oid not in in_play:
                raise ScenarioError(f"victory.{side.name.lower()}.hold: {oid!r} isn't an objective in play")

    def owner(oid: str) -> Side:
        return st.objectives[oid].owner if oid in st.objectives else Side.NEUTRAL

    # Squadrons: each at its base, or one of its bases (others may share it).
    for i, q in enumerate(sd.squadrons):
        where = f"squadrons[{i}] ({q.get('id')})"
        try:
            side = _side(q["side"], where)
            bases = _options(q["base"], f"{where}.base")
            for base in bases:
                if base not in objs or objs[base].type is not ObjectiveType.AIRBASE:
                    raise ScenarioError(f"{where}: base {base!r} isn't an airbase in the map layer")
                if owner(base) is not side:
                    raise ScenarioError(f"{where}: base {base} belongs to {owner(base).name.lower()}, not {q['side']}")
            base = pick(seed, f"base:{q['id']}", bases)
            st.squadrons[q["id"]] = Squadron(
                id=q["id"], side=side, name=q.get("name", q["id"]), aircraft_type=q["type"], base_id=base,
                roles=set(q.get("roles") or []), aircraft=int(q["aircraft"]), damaged=0,
                pilots=int(q.get("pilots", q["aircraft"])), player_flyable=bool(q.get("player", False)))
        except KeyError as e:
            raise ScenarioError(f"{where}: missing {e}") from None
    st.number_squadrons()

    # Formations: hand-placed first, then the rules.
    placements = list(sd.placements)
    rules = sd.rules
    if rules.get("military_sites", True):
        for oid in sorted(in_play):
            o = objs[oid]
            if o.type is ObjectiveType.DEPOT and owner(oid) is Side.RED:
                temps = next(t for rx, t in SITE_RULES if re.search(rx, o.name, re.I))
                placements.append(Placement(temps, oid, Side.RED, name=o.name))
    for side_key, side in SIDES.items():
        ab_def = (rules.get("airbase_defence") or {}).get(side_key) or []
        city = (rules.get("city_defence") or {}).get(side_key) or {}
        for oid in sorted(in_play):
            o = objs[oid]
            if owner(oid) is not side:
                continue
            if o.type is ObjectiveType.AIRBASE and ab_def:
                placements.append(Placement(list(ab_def), oid, side, name=f"{o.name} air defence"))
            if o.type is ObjectiveType.CITY and city and o.priority >= int(city.get("min_priority", 3)):
                placements.append(Placement(list(city["templates"]), oid, side, name=f"{o.name} defence"))

    seq: dict[str, int] = {}
    per_site: dict[str, int] = {}
    staged: dict[Side, set[str]] = {Side.BLUE: set(), Side.RED: set()}   # spread over their options
    for i, p in enumerate(placements):
        for oid in p.options:
            if oid not in objs:
                raise ScenarioError(f"formation at {oid!r}: not an objective of the map layer")
            if len(p.options) > 1 and owner(oid) is not p.side:
                raise ScenarioError(f"formation {p.name or i} may stage at {oid}, which {p.side.name.lower()} "
                                    f"doesn't hold")
        if len(p.options) > 1:
            p.at = pick(seed, f"stage:{i}:{p.name}", p.options, avoid=staged.setdefault(p.side, set()))
            staged[p.side].add(p.at)
        if p.at not in objs:
            raise ScenarioError(f"formation at {p.at!r}: not an objective of the map layer")
        if p.at not in in_play:
            warnings.append(f"formation at {p.at} is outside the area in play")
        base = objs[p.at].pos
        if p.brg_nm:
            base = _offset(base, *p.brg_nm, sd.magvar)
        for t in p.templates:
            tpl = TEMPLATES[t]
            k = per_site.get(p.at + str(p.brg_nm), 0)
            per_site[p.at + str(p.brg_nm)] = k + 1
            pos = _ring(base, k, geo)
            n = seq.get(t, 0) + 1
            seq[t] = n
            uid = f"{t}_{n}"
            label = f"{p.name or objs[p.at].name}: {tpl.label}"
            st.ground_units[uid] = GroundUnit(id=uid, side=p.side, name=label, role=tpl.role,
                                              composition=dict(tpl.composition), pos=pos,
                                              location_id=p.at if not p.brg_nm else None, order=p.order)

    # Deployments: some of the army out of its barracks, to one of a few places each.
    for i, dp in enumerate(sd.deployments):
        for oid in dp.to:
            if oid not in in_play:
                raise ScenarioError(f"deployments[{i}].to: {oid!r} isn't an objective in play")
            if owner(oid) is not dp.side:
                raise ScenarioError(f"deployments[{i}].to: {dp.side.name.lower()} doesn't hold {oid}")
        army = sorted(u.id for u in st.ground_units.values() if u.side is dp.side and u.role.name in dp.roles
                      and u.location_id in objs and objs[u.location_id].type is ObjectiveType.DEPOT)
        to = sample(seed, f"deploy:{i}:to", dp.to, len(dp.to))
        for k, uid in enumerate(sample(seed, f"deploy:{i}:who", army, dp.count)):
            u, oid = st.ground_units[uid], to[k % len(to)]
            n = per_site.get(oid + "None", 0)
            per_site[oid + "None"] = n + 1
            u.location_id, u.pos = oid, _ring(objs[oid].pos, n, geo)
    return Built(st, theater, in_play, warnings)


def _ring(c: Pos, k: int, geo: Geography | None) -> Pos:
    """The k-th spot around a site (the first at its centre), skipping water."""
    for extra in range(12):
        j = k + extra
        if j == 0:
            p = c
        else:
            a = math.radians(j * 137.5)   # golden angle: spots spread evenly however many there are
            r = RING_M * math.sqrt(j)
            p = Pos(c.x + r * math.cos(a), c.y + r * math.sin(a))
        if geo is None or not geo.is_water(p):
            return p
    return c


def front_links(built: Built) -> list[tuple[str, str]]:
    """Links in play between a blue and a red objective: where the front line runs."""
    st = built.state
    out = []
    for ln in built.theater.links:
        if ln.a in st.objectives and ln.b in st.objectives:
            sides = {st.objectives[ln.a].owner, st.objectives[ln.b].owner}
            if sides == {Side.BLUE, Side.RED}:
                out.append((ln.a, ln.b))
    return out


def summary(sd: ScenarioDef, b: Built) -> str:
    st = b.state
    lines = [f"{sd.title} ({sd.name}): {len(b.in_play)} objectives in play within {sd.radius_nm:.0f} nm of "
             f"{b.theater.objectives[sd.center].name}"]
    for side in (Side.BLUE, Side.RED, Side.NEUTRAL):
        owned = [o for o in st.objectives.values() if o.owner is side]
        kinds: dict[str, int] = {}
        for o in owned:
            t = b.theater.objectives[o.id].type.name
            kinds[t] = kinds.get(t, 0) + 1
        sq = [s for s in st.squadrons.values() if s.side is side]
        gu = [u for u in st.ground_units.values() if u.side is side]
        veh = sum(sum(u.composition.values()) for u in gu)
        lines.append(f"  {side.name.lower():7} {len(owned)} objectives {kinds}; {len(sq)} squadrons "
                     f"({sum(s.aircraft_ready for s in sq)} aircraft); {len(gu)} formations ({veh} vehicles)")
    lines.append(f"  front: {len(front_links(b))} links between blue and red objectives")
    for side, r in sd.victory.items():
        ways = ([f"holds {', '.join(r.hold)}"] if r.hold else []) + \
            ([f"enemy army below {r.enemy_army_below:.0%}"] if r.enemy_army_below is not None else []) + \
            ([f"after {r.after_days:g} days"] if r.after_days is not None else [])
        lines.append(f"  {side.name.lower()} wins: {'; or '.join(ways)}")
    return "\n".join(lines + [f"  WARNING {w}" for w in b.warnings])


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser(description="Check a scenario and draw it.")
    ap.add_argument("name")
    a = ap.parse_args()
    sd = load_scenario_def(scenario_path(a.name))
    if sd.map not in TERRAINS:
        raise SystemExit(f"unknown map {sd.map!r}")
    b = build_state(sd)
    print(summary(sd, b))
    from tools.draw_scenario import draw
    path = ROOT / "build" / "scenarios" / f"{sd.name}.png"
    draw(path, sd, b)
    print(f"picture: {path}")


if __name__ == "__main__":
    main()
