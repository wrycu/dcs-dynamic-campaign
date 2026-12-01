"""Draw the kneeboard's taxi page (campaign/taxi_brief.py) without DCS.

    python3 -m tools.taxi_preview                       # the last ride's airbase and jets
    python3 -m tools.taxi_preview --wind 240/12         # a surface wind (from, magnetic / kt)
    python3 -m tools.taxi_preview --ride build/rides/run38_ride.json

The airbase and the jets' spots come from a ride's record (build/rides/last_ride.json, written by
every ride); the wind from ``--wind``, else the mission's weather the engine last saw
(build/cache/airbases/<map>.json), else calm. Writes build/taxi/taxi_page.png.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from campaign import taxi_brief, taxinet
from campaign.model import Pos
from campaign.rides import RIDE_DEBUG_PATH
from tools.extract_theater import DCS_DIR

ROOT = Path(__file__).resolve().parent.parent
KT = 0.514444


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ride", type=Path, default=RIDE_DEBUG_PATH)
    ap.add_argument("--theatre", default="Syria")
    ap.add_argument("--magvar", type=float, default=5.0)
    ap.add_argument("--wind", help="surface wind FROM/KT, magnetic, e.g. 240/12")
    ap.add_argument("--out", type=Path, default=ROOT / "build" / "taxi")
    args = ap.parse_args()
    ride = json.loads(args.ride.read_text())
    spots = [Pos(j[0], j[1]) for j in ride["jets"]]
    mid = Pos(sum(p.x for p in spots) / len(spots), sum(p.y for p in spots) / len(spots))
    found = taxinet.find(DCS_DIR, args.theatre, ride["airbase"], mid)
    if found is None:
        raise SystemExit(f"no taxiways for {ride['airbase']}")
    net = found[0]
    weather = None
    if args.wind:
        frm, kt = (float(v) for v in args.wind.split("/"))
        # a mission stores where the wind blows to, true
        weather = {"wind_ground": {"dir": (frm + args.magvar + 180) % 360, "speed": kt * KT}}
    else:
        cache = ROOT / "build" / "cache" / "airbases" / f"{args.theatre.lower()}.json"
        if cache.exists():
            weather = json.loads(cache.read_text()).get("weather")
    pl = taxi_brief.plan(net, ride["airbase"], spots, weather, args.magvar, takeoff="")
    args.out.mkdir(parents=True, exist_ok=True)
    print(f"{ride['airbase']}: runway {pl.runway.name if pl.runway else '?'} ({pl.wind}), "
          f"hold short {'found' if pl.hold else 'not found'}")
    p = args.out / "taxi_page.png"
    p.write_bytes(taxi_brief.page(net, pl, [f"Seat {i}" + (" (lead)" if i == 1 else "") for i in range(1, len(spots) + 1)]))
    print(p, f"{p.stat().st_size // 1024} KB")

if __name__ == "__main__":
    main()
