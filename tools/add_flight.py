"""Test aid: add AI flights to the campaign save, due off soon from a squadron's base (Run 54: AI
flights held on the ramp before take-off need flights due off near the players, and at the start
each base has about one). Stop the campaign server first: it overwrites the save.

    python3 -m tools.add_flight                       # lists the squadrons
    python3 -m tools.add_flight SQUADRON [--in 15] [--count 1] [--aircraft 2] [--save PATH]

SQUADRON is a squadron's id or name (case doesn't matter). Each flight copies the route and
loadout of one of the squadron's flights (any state), or, if it has none, goes out 30 nm north to
orbit and back. They're AI flights (not offered to players), ramp starts, due off ``--in`` minutes
after the campaign clock, a minute apart. The save before is kept as <save>.1.
"""
from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

from campaign import persist
from campaign.flight_spawn import assign_number, callsign_of
from campaign.model import Flight, FlightState, Package, Pos, SpawnState, StartMode, Waypoint
from campaign.settings import ServerConfig

NM = 1852.0
FT = 0.3048


def template_route(state, sq) -> tuple[list[Waypoint], str, str, str] | None:
    """A flight of the squadron to copy: (waypoints, mission, loadout, target id)."""
    for f in state.flights.values():
        if f.squadron_id == sq.id and f.waypoints:
            pkg = state.packages.get(f.package_id)
            return copy.deepcopy(f.waypoints), f.mission, f.loadout, pkg.target_id if pkg else sq.base_id
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("squadron", nargs="?")
    ap.add_argument("--in", dest="minutes", type=float, default=15.0, help="due off this many minutes from now")
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--aircraft", type=int, default=2)
    ap.add_argument("--save", type=Path, default=Path(ServerConfig().save))
    args = ap.parse_args()
    snap = persist.load(args.save)
    st = snap.state
    if not args.squadron:
        for sq in sorted(st.squadrons.values(), key=lambda q: (q.side.name, q.base_id)):
            print(f"{sq.id:20} {sq.side.name:5} {sq.name:24} {sq.aircraft_type:16} base {sq.base_id:20} "
                  f"{sq.aircraft_ready} ready")
        return
    want = args.squadron.lower()
    sq = next((q for q in st.squadrons.values() if want in (q.id.lower(), q.name.lower())), None)
    if sq is None:
        sys.exit(f"no squadron {args.squadron!r}: run without arguments to list them")
    found = template_route(st, sq)
    for k in range(args.count):
        fid = f"test_{sq.id}_{len(st.flights) + 1}"
        while fid in st.flights:
            fid += "x"
        if found:
            wps, mission, loadout, target = found
            wps = copy.deepcopy(wps)
        else:
            mission, loadout, target = "CAP", "", sq.base_id
            land = next((w for f in st.flights.values() for w in f.waypoints if w.action == "LAND"
                         and w.params.get("base") == sq.base_id), None)
            home = land.pos if land else Pos(0, 0)
            wps = [Waypoint(Pos(home.x + 30 * NM, home.y), 20_000 * FT, action="ORBIT", params={"duration_s": 1800}),
                   Waypoint(home, 0, action="LAND", params={"base": sq.base_id})]
        pkg_id = f"pkg_{fid}"
        st.packages[pkg_id] = Package(pkg_id, sq.side, target, st.clock + args.minutes * 60 + 1800, [fid])
        f = Flight(fid, pkg_id, sq.id, fid, mission, args.aircraft, loadout, wps,
                   takeoff_time=st.clock + (args.minutes + k) * 60, state=FlightState.PLANNED,
                   start=StartMode.RAMP_HOT, spawn=SpawnState.AGGREGATED)
        f.number = assign_number(st, sq.side, fid)
        f.callsign = callsign_of(sq.side, f.number)
        st.flights[fid] = f
        print(f"added {f.callsign} ({fid}): {args.aircraft} x {sq.aircraft_type} of {sq.name} at {sq.base_id}, "
              f"{mission}, due off in {args.minutes + k:.0f} min")
    persist.save(args.save, snap)
    print(f"saved {args.save} (the one before is {args.save.name}.1)")


if __name__ == "__main__":
    main()
