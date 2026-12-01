"""Cache DCS's roads round the airbases (campaign/roadnet.py), to answer road questions without DCS.

    python3 -m tools.extract_roads [--theatre Syria] [--radius 6000]

Reads the terrain's road file (Mods/terrains/<theatre>/roads/<theatre>.rn4, 2.3 GB for Syria;
about a minute) and writes the roads within ``--radius`` of each airfield (the middle of each of
DCS's taxiway networks, campaign/taxinet.py's index) to build/cache/roads/<theatre>.json.
"""
from __future__ import annotations

import argparse
import time
from collections import Counter
from pathlib import Path

from campaign import roadnet, taxinet
from campaign.model import Pos
from tools.extract_theater import DCS_DIR

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--theatre", default="Syria")
    ap.add_argument("--radius", type=float, default=roadnet.RADIUS_M)
    ap.add_argument("--dcs", type=Path, default=DCS_DIR)
    args = ap.parse_args()
    extents = taxinet.index(args.dcs, args.theatre, ROOT / taxinet.INDEX_DIR)
    if not extents:
        raise SystemExit(f"no taxiway files for {args.theatre} under {args.dcs}")
    near = [Pos((x0 + x1) / 2, (y0 + y1) / 2) for x0, y0, x1, y1 in extents.values()]
    t0 = time.time()
    types, roads = roadnet.read(roadnet.rn4_path(args.dcs, args.theatre), near, args.radius)
    out = roadnet.cache_path(args.theatre, ROOT / roadnet.CACHE_DIR)
    roadnet.save(roads, out)
    kinds = Counter(r.type for r in roads)
    print(f"{out}: {len(roads)} roads round {len(near)} airfields, {sum(len(r.points) for r in roads)} points, "
          f"{out.stat().st_size // 1024} KB, in {time.time() - t0:.0f} s")
    print("  " + ", ".join(f"{k} {n}" for k, n in kinds.most_common()))


if __name__ == "__main__":
    main()
