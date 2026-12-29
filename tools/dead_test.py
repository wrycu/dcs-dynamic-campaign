"""Test aid: line up a DEAD package for players in the campaign save (backlog item 51: the DEAD
loadouts, Run 75). Stop the campaign server first: it overwrites the save.

    python3 -m tools.dead_test [--squadron blue_hornets] [--site red_sa6_3] [--in 25] [--save PATH]

The real planner builds it (campaign/planner.py ``_package``): the DEAD flight from ``--squadron``
(its DEAD_LOADOUT: a Hornet's 4 JSOWs), its own SEAD on the site and an escort if red fighters
reach it, routed round the other SAM rings. The site is ``--site``, or the nearest red SAM site
that can fire that the planner finds a way in to. The whole package is moved so the DEAD flight
is due off ``--in`` minutes after the campaign clock, uncommitted: Join and Commit it on the war
map. The save before is kept as <save>.1.
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

from campaign import persist
from campaign.model import Side
from campaign.planner import DEAD_RADIUS_M, Task
from campaign.settings import ServerConfig
from campaign.war import build

NM = 1852.0


def main() -> None:
    from campaign.scenario_file import build_state, load_scenario_def, scenario_path

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--squadron", default="blue_hornets")
    ap.add_argument("--site", help="a red SAM site's id (default: the nearest one a package gets to)")
    ap.add_argument("--in", dest="minutes", type=float, default=25.0, help="due off this many minutes from now")
    ap.add_argument("--scenario", default="southern_syria")
    ap.add_argument("--save", type=Path, default=Path(ServerConfig().save))
    args = ap.parse_args()

    snap = persist.load(args.save)
    st = snap.state
    sq = st.squadrons.get(args.squadron)
    if sq is None:
        sys.exit(f"no squadron {args.squadron!r}; blue ones: "
                 + ", ".join(q.id for q in st.squadrons.values() if q.side is Side.BLUE))
    sd = load_scenario_def(scenario_path(str(snap.extra.get("scenario") or args.scenario)))
    built = build_state(sd)
    built.state = st
    war = build(sd, built)
    war.planner.restore((snap.extra.get("systems") or {}).get("planner") or {})
    planner = war.planner

    sites = {u.id: u for u, _ in war.air.sam_sites(Side.RED)}
    base = planner.base_pos(sq)
    if args.site:
        if args.site not in sites:
            sys.exit(f"no red SAM site {args.site!r} that can fire; they are: {', '.join(sorted(sites))}")
        order = [sites[args.site]]
    else:
        order = sorted(sites.values(), key=lambda u: math.hypot(u.pos.x - base.x, u.pos.y - base.y))

    # Only this squadron flies the DEAD: the other strike squadrons sit this one out.
    others = {q.id: set(q.roles) for q in st.squadrons.values() if q.side is sq.side and q.id != sq.id}
    for q in st.squadrons.values():
        if q.id in others:
            q.roles.discard("STRIKE")
    pkg = None
    try:
        for u in order:
            before = set(st.packages)
            task = Task(10.0, "DEAD", u.pos, u.id, sead=True, escort=bool(planner.enemy_fighters(sq.side)),
                        params={"site": u.id, "radius_m": DEAD_RADIUS_M})
            if planner._package(sq.side, task, st.clock, planner.reserved(), 20.0):
                pkg = st.packages[next(iter(set(st.packages) - before))]
                break
            print(f"no package against {u.name} ({math.hypot(u.pos.x - base.x, u.pos.y - base.y) / NM:.0f} nm)")
    finally:
        for q in st.squadrons.values():
            if q.id in others:
                q.roles = others[q.id]
    if pkg is None:
        sys.exit("no DEAD package could be planned (see above)")

    flights = [st.flights[i] for i in pkg.flight_ids]
    dead = next(f for f in flights if f.mission == "DEAD")
    shift = st.clock + args.minutes * 60 - dead.takeoff_time
    for f in flights:
        f.takeoff_time += shift
        for w in f.waypoints:       # its hold at the rendezvous (campaign/push.py)
            if "push" in w.params:
                w.params["push"] += shift
    pkg.tot += shift
    snap.extra.setdefault("systems", {})["planner"] = planner.export()
    site = st.ground_units[pkg.target_id]
    print(f"DEAD on {site.name} ({math.hypot(site.pos.x - base.x, site.pos.y - base.y) / NM:.0f} nm from "
          f"{sq.name}'s base), TOT in {(pkg.tot - st.clock) / 60:.0f} min:")
    for f in flights:
        fsq = st.squadrons[f.squadron_id]
        print(f"  {f.callsign} {f.mission}: {f.aircraft} x {fsq.aircraft_type} ({fsq.name}), off in "
              f"{(f.takeoff_time - st.clock) / 60:.0f} min, {'players' if f.player_preferred else 'AI'}, {f.loadout}")
    persist.save(args.save, snap)
    print(f"saved {args.save} (the one before is {args.save.name}.1)")


if __name__ == "__main__":
    main()
