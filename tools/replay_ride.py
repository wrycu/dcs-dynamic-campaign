"""Replay the last ride's route (build/rides/last_ride.json, written by campaign/rides.py) and draw
it: the paving (DCS's own, if the ride saved it, else the taxiways' bands), the taxiways, DCS's
road route, the route as it was planned then, where the Humvee really went (its track, from
Run 39 on) and the route planned again with today's code. To see
why a route went wrong, and whether a change fixes it, without another DCS run.

    python3 -m tools.replay_ride [--theatre Syria] [--out build/rides/ride.png] [--radius 400]
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from PIL import Image, ImageDraw

from campaign import model_boxes, ride, rides, roadnet, taxinet
from campaign.model import Pos
from campaign.rides import RIDE_DEBUG_PATH
from tools.extract_theater import DCS_DIR


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--theatre", default="Syria")
    ap.add_argument("--out", type=Path, default=Path("build/rides/ride.png"))
    ap.add_argument("--radius", type=float, default=400.0, help="metres round the jets to draw")
    ap.add_argument("--file", type=Path, default=RIDE_DEBUG_PATH)
    ap.add_argument("--at", choices=("jets", "start"), default="jets", help="what to centre the drawing on")
    args = ap.parse_args()
    saved = json.loads(args.file.read_text())
    jets0 = [Pos(j[0], j[1]) for j in saved["jets"]]
    found = taxinet.find(DCS_DIR, args.theatre, saved["airbase"],
                         Pos(sum(j.x for j in jets0) / len(jets0), sum(j.y for j in jets0) / len(jets0)))
    if found is None:
        raise SystemExit(f"no taxiway network for {saved['airbase']}")
    net = found[0]
    grids = saved.get("paving") or []
    grids = [grids] if isinstance(grids, dict) else grids   # one grid before Run 46
    obstacles: list[ride.Footprint] = []
    for paving in grids:
        found, share = ride.add_paving(net, paving["x0"], paving["y0"], paving["rows"])
        print(f"DCS's paving: {found} cells, {100 * share:.0f}% of the taxiways'")
        if paving.get("scenery"):
            more = ride.footprints(paving["scenery"], model_boxes.load(model_boxes.path_for(args.theatre)))
            print(f"scenery on it: {ride.carve_paving(net, more)} cells taken out under {len(more)} objects")
            obstacles += more
    if not grids:
        print("no DCS paving saved: the taxiways' bands only")
    start = Pos(*saved["start"])
    lead = [Pos(*p) for p in saved["lead"]] if saved.get("lead") else None
    jets = [Pos(j[0], j[1]) for j in saved["jets"]]
    legs = ride.plan(net, start, jets, [j[2] for j in saved["jets"]], lead=lead, stop_m=saved.get("stop_m"),
                     lead_road=saved.get("lead_road", True))
    # The way off along a road, as the ride plans it with DCS answering its road queries: here
    # DCS's road network from its own file (campaign/roadnet.py; tools/extract_roads.py first).
    cached = roadnet.load(args.theatre)
    roads = roadnet.network(cached, jets[0]) if cached else None
    if roads is not None and legs and legs[-1].jet is None:
        legs[-1] = asyncio.run(rides.road_away(roadnet.caller(roads), net, legs[-1], jets))
        print("the way off" + (" along the road (DCS's road network)" if legs[-1].road_from else ": no road near"))
    elif cached is None:
        print("no DCS roads cached: python3 -m tools.extract_roads for the way off along the roads")
    for leg in legs:
        print(f"leg to {'jet ' + str(leg.jet) if leg.jet is not None else 'off'}: {leg.length:.0f} m, "
              f"{len(leg.points)} points")

    c = Pos(sum(j.x for j in jets) / len(jets), sum(j.y for j in jets) / len(jets)) if args.at == "jets" else start
    size, r = 1000, args.radius
    sc = size / (2 * r)

    def px(p: Pos) -> tuple[float, float]:   # north up, east right
        return ((p.y - (c.y - r)) * sc, ((c.x + r) - p.x) * sc)

    im = Image.new("RGB", (size, size), "white")
    d = ImageDraw.Draw(im)
    h = ride.PAVED_CELL_M * sc / 2
    for cell in ride._paved_cells(net):
        x, y = px(ride._cell_pos(cell))
        if -h <= x <= size + h and -h <= y <= size + h:
            d.rectangle([x - h, y - h, x + h, y + h], fill=(225, 225, 225))
    for o in obstacles:
        if o.corners:
            d.polygon([px(p) for p in o.corners], outline=(90, 90, 90))
    for e in net.edges:
        d.line([px(p) for p in e.points], fill=(220, 0, 0) if e.runway else (120, 120, 220), width=2)
    if lead:
        d.line([px(p) for p in lead], fill=(160, 60, 0), width=7)
    for leg in saved["legs"]:   # as driven: thin orange
        d.line([px(Pos(*p)) for p in leg["points"]], fill=(255, 150, 0), width=2)
    colours = [(0, 150, 0), (0, 150, 150), (150, 0, 150)]
    for k, leg in enumerate(legs):   # planned again: thick
        d.line([px(p) for p in leg.points], fill=colours[k % len(colours)], width=4)
        for p in leg.points:
            x, y = px(p)
            d.ellipse([x - 3, y - 3, x + 3, y + 3], outline=(0, 0, 0))
    track = [Pos(t[2], t[3]) for t in saved.get("track") or []]
    if len(track) > 1:   # where the Humvee really went: red dots
        for p in track:
            x, y = px(p)
            d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=(220, 0, 0))
    for j in jets:
        x, y = px(j)
        d.ellipse([x - 6, y - 6, x + 6, y + 6], fill=(0, 0, 0))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    im.save(args.out)
    print(f"drawn: {args.out} (grey: paving; brown: DCS's road route; orange: as planned then; green on: planned now; red dots: where it went)")


if __name__ == "__main__":
    main()
