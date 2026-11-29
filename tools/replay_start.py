"""Replay the last ride start search (build/rides/last_start.json, written by campaign/rides.py
find_start) and draw it: the footprints round the building, the taxiways, the spot chosen and its
way out. To see why a start went wrong without another DCS run.

    python3 -m tools.replay_start --airbase "Prince Hassan" [--theatre Syria] [--out build/rides/start.png]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw

from campaign import model_boxes, ride, taxinet
from campaign.model import Pos
from campaign.rides import DEBUG_PATH
from tools.extract_theater import DCS_DIR


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--airbase", required=True)
    ap.add_argument("--theatre", default="Syria")
    ap.add_argument("--out", type=Path, default=Path("build/rides/start.png"))
    ap.add_argument("--radius", type=float, default=200.0, help="metres round the building to draw")
    args = ap.parse_args()
    saved = json.loads(DEBUG_PATH.read_text())
    jets0 = [Pos(x, y) for x, y in saved["jets"]]
    found = taxinet.find(DCS_DIR, args.theatre, args.airbase,
                         Pos(sum(j.x for j in jets0) / len(jets0), sum(j.y for j in jets0) / len(jets0)) if jets0 else None)
    net = found[0] if found else None
    boxes = model_boxes.load(model_boxes.path_for(args.theatre))
    obstacles = ride.footprints(saved["objects"], boxes)
    b = saved["building"]
    c = Pos(float(b["pos"]["x"]), float(b["pos"]["y"]))
    jets = [Pos(x, y) for x, y in saved["jets"]]
    spot = ride.clear_spot(c, net, obstacles, jets[0] if jets else None)
    size, r = 1000, args.radius
    sc = size / (2 * r)

    def px(p: Pos) -> tuple[float, float]:   # north up, east right
        return ((p.y - (c.y - r)) * sc, ((c.x + r) - p.x) * sc)

    im = Image.new("RGB", (size, size), "white")
    d = ImageDraw.Draw(im)
    if net is not None:
        for e in net.edges:
            d.line([px(p) for p in e.points], fill=(220, 0, 0) if e.type == taxinet.RUNWAY else (120, 120, 220), width=4)
    for f in obstacles:
        if f.corners:
            d.polygon([px(p) for p in f.corners], outline=(0, 0, 0), fill=(200, 200, 200))
        else:
            x, y = px(f.pos)
            d.ellipse([x - f.radius * sc, y - f.radius * sc, x + f.radius * sc, y + f.radius * sc], outline=(150, 0, 150))
    x, y = px(c)
    d.text((x + 4, y + 4), str(b.get("type")), fill=(0, 0, 0))
    if spot is not None:
        p, dist_m, way = spot
        d.line([px(q) for q in way], fill=(0, 170, 0), width=3)
        x, y = px(p)
        d.ellipse([x - 6, y - 6, x + 6, y + 6], fill=(255, 180, 0))
        print(f"spot {dist_m:.0f} m from the building's centre; way out {taxinet.route_length(way):.0f} m")
    else:
        print("no spot with a way out")
    print(f"{len(obstacles)} objects ({sum(1 for f in obstacles if f.corners)} with their size; circles are guesses)")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    im.save(args.out)
    print(f"drawn: {args.out}")


if __name__ == "__main__":
    main()
