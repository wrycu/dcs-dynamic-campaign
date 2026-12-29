"""Plan a ride to every stand of the bases saved with a ride (build/rides/*.json: DCS's surface types and buildings round its
jets), and check each way: how many there's a ride to, how long, and whether any goes through a building or off the tarmac.

    uv run python -m tools.ride_check [--draw build/rides] [FILE ...]

A stand is a dead end of the taxiways (DCS's own file). The other stands round it have jets on them. No DCS needed.
"""
from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from campaign import drive, model_boxes, ride, roadnet, scene, taxinet
from campaign.model import Pos
from tools.extract_theater import DCS_DIR

FILES = Path("build/rides")
JETS_M = 600.0     # stands this near the saved ride's jets: the saved ground's all round them


def load(file: Path, theatre: str = "Syria") -> tuple[dict[str, Any], drive.Ground, list[Pos], list[dict[str, Any]]] | None:
    """A saved ride: the ground, its jets and the buildings there."""
    saved = json.loads(file.read_text())
    grids = saved.get("paving") or []
    grids = [grids] if isinstance(grids, dict) else grids
    if not grids or not saved.get("jets"):
        return None
    jets = [Pos(j[0], j[1]) for j in saved["jets"]]
    net = taxinet.find(DCS_DIR, theatre, saved["airbase"], jets[0])[0]
    roads = roadnet.load_near(theatre, jets[0], 3000.0)
    ground = drive.Ground(net, [r.points for r in roads.roads.values()] if roads else ())
    raw = [o for g in grids for o in g.get("scenery") or []]
    for g in grids:
        ground.add_rows(g["x0"], g["y0"], g["rows"])
    ground.add_buildings(ride.footprints(raw, model_boxes.load(model_boxes.path_for(theatre))))
    cs = [(g["x0"], g["x0"] + len(g["rows"]) * g["cell"], g["y0"], g["y0"] + len(g["rows"][0]) * g["cell"]) for g in grids]
    ground.add_buildings(scene.near(DCS_DIR, theatre, min(c[0] for c in cs), max(c[1] for c in cs), min(c[2] for c in cs), max(c[3] for c in cs)) or [])
    return saved, ground, jets, raw


def stands(ground: drive.Ground, near: Pos) -> list[drive.Jet]:
    net, out = ground.net, []
    for n, p in net.nodes.items():
        edges = net._adj.get(n, [])
        if len(edges) == 1 and not edges[0].runway and drive._d(p, near) <= JETS_M:
            if (h := ride.parked_heading(net, p)) is not None:
                out.append(drive.Jet(p, h, ride.out_of_shelter(p, h, [b for b in ground.buildings if drive._d(b.pos, p) < 100])))
    return out


def draw(ground: drive.Ground, plans: list[drive.Plan], jets: list[drive.Jet], placed: list[ride.Footprint], out: Path,
         track: list[Pos] = ()) -> None:
    pts = [p for pl in plans for leg in pl.legs for p in leg.points] + [j.pos for j in jets]
    x0, x1 = min(p.x for p in pts) - 120, max(p.x for p in pts) + 120
    y0, y1 = min(p.y for p in pts) - 120, max(p.y for p in pts) + 120
    k = min(1500 / (y1 - y0), 1500 / (x1 - x0))

    def px(p: Pos) -> tuple[float, float]:
        return (p.y - y0) * k, (x1 - p.x) * k
    im = Image.new("RGB", (int((y1 - y0) * k), int((x1 - x0) * k)), "white")
    d = ImageDraw.Draw(im)
    h = drive.CELL * k / 2 + 0.5
    for i in range(int(x0 / drive.CELL), int(x1 / drive.CELL)):
        for j in range(int(y0 / drive.CELL), int(y1 / drive.CELL)):
            if ground.surface((i, j)):
                x, y = px(drive.at((i, j)))
                d.rectangle([x - h, y - h, x + h, y + h], fill=(212, 212, 212))
    for f, colour in [(f, (128, 48, 48)) for f in ground.buildings] + [(f, (40, 90, 170)) for f in placed]:
        if f.corners:
            d.polygon([px(p) for p in f.corners], fill=colour)
        else:
            x, y = px(f.pos)
            d.ellipse([x - f.radius * k, y - f.radius * k, x + f.radius * k, y + f.radius * k], fill=colour)
    for pl in plans:
        for leg in pl.legs:
            d.line([px(p) for p in leg.points], fill=(255, 130, 0) if leg.jet is not None else (150, 0, 150), width=4)
            for p in leg.points:
                x, y = px(p)
                d.ellipse([x - 3, y - 3, x + 3, y + 3], fill="black")
        x, y = px(pl.start)
        d.rectangle([x - 7, y - 7, x + 7, y + 7], fill=(0, 150, 0))
    for p in track:      # where the Humvee really went
        x, y = px(p)
        d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=(220, 0, 0))
    for j in jets:
        x, y = px(j.pos)
        d.ellipse([x - 5, y - 5, x + 5, y + 5], fill=(0, 0, 0))
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out)


def best(ground: drive.Ground, placed: list[ride.Footprint], jets: list[drive.Jet], starts: list[drive.Start]) -> tuple[drive.Plan, drive.Space]:
    for clear in drive.CLEARS:
        try:
            space = drive.Space(ground, placed, clear)
            return drive.plan(space, jets, starts), space
        except drive.NoWay as e:
            why = e
    raise why


def check(args: tuple[Path, Path | None]) -> str:
    file, to = args
    got = load(file)
    if got is None:
        return f"{file.name}: no ground saved"
    saved, ground, jets, raw = got
    lines = [f"{saved['airbase']} ({file.name})"]
    all_ = stands(ground, jets[0])
    outlines = [drive.jet_outline(j.pos, j.heading) for j in all_]
    lengths, none, bad, tight, slow = [], [], 0, 0, 0.0
    froms: dict[str, int] = {}
    for n, j in enumerate(all_):
        t = time.monotonic()
        try:
            pl, space = best(ground, outlines, [j], drive.starts_from(raw, [j.pos]))
        except drive.NoWay as e:
            none.append(f"x {j.pos.x:.0f} y {j.pos.y:.0f}: {e}")
            continue
        finally:
            slow = max(slow, time.monotonic() - t)
        lengths.append(pl.legs[0].length)
        froms[pl.beside] = froms.get(pl.beside, 0) + 1
        tight += space.clear < drive.CLEARS[0]
        bad += any(drive.faults(drive.Space(ground, outlines, 1.8 + drive.SLACK_M), leg.points) for leg in pl.legs)
    lengths.sort()
    lines.append(f"  {len(all_)} stands: a ride to {len(lengths)} ({tight} through a tight spot), {bad} with anything in the way or off the tarmac")
    if lengths:
        lines.append(f"  length {lengths[0]:.0f}-{lengths[-1]:.0f} m, half under {lengths[len(lengths) // 2]:.0f} m; slowest to plan {slow:.1f} s")
        lines.append("  from " + ", ".join(f"{k} {v}" for k, v in sorted(froms.items(), key=lambda t: -t[1])))
    lines += [f"  none to {x}" for x in none[:8]]
    here = [drive.Jet(p := Pos(j[0], j[1]), j[2], ride.out_of_shelter(p, j[2], [b for b in ground.buildings if drive._d(b.pos, p) < 100]))
            for j in saved["jets"]]
    around = [o for o, j in zip(outlines, all_) if all(drive._d(j.pos, h.pos) > 12 for h in here)] + [drive.jet_outline(h.pos, h.heading) for h in here]
    if saved.get("placed"):     # what was there then
        around = [ride.Footprint(Pos(*o["pos"]), [Pos(*c) for c in o["corners"]] if o["corners"] else None, o["radius"], o["type"]) for o in saved["placed"]]
    try:
        pl, _ = best(ground, around, here, drive.starts_from(raw, [h.pos for h in here]))
        lines.append(f"  the saved ride again: from {pl.beside}, " + ", ".join(f"{leg.length:.0f} m" for leg in pl.legs))
        if to is not None:
            draw(ground, [pl], here, around, to / f"check_{file.stem}.png", [Pos(t[2], t[3]) for t in saved.get("track") or []])
    except drive.NoWay as e:
        lines.append(f"  the saved ride again: none: {e}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--draw", type=Path)
    args = ap.parse_args()
    files = args.files or sorted(FILES.glob("*ride*.json")) + sorted(FILES.glob("road_test_road.json"))
    with ProcessPoolExecutor(4) as pool:
        for text in pool.map(check, [(f, args.draw) for f in files]):
            print(text)


if __name__ == "__main__":
    main()
