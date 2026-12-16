"""Draw an airfield's works (campaign/airfield_works.py) without DCS, to check where they go.

    python3 -m tools.works_preview "Khalkhalah" [--side red] [--seed x] [--zoom 1500]

The taxiways and runways are DCS's own (campaign/taxinet.py); the parking spots are the network's
dead ends (in DCS: the airbase's real spots), the buildings those surveyed by
tools/airfield_buildings.py if any (in DCS: all of them). Writes build/works/<airbase>.png: the
whole field, and a close-up of each work.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from campaign import airfield_works as aw
from campaign import taxinet
from campaign.model import Pos, Side
from campaign.ride import Footprint
from tools.extract_theater import DCS_DIR

ROOT = Path(__file__).resolve().parent.parent
COLOURS = {"camp": (60, 120, 60), "motor pool": (120, 100, 40), "fuel farm": (200, 120, 0),
           "ammunition dump": (180, 40, 40), "fire station": (220, 30, 30), "gun pit": (110, 70, 160),
           "guard tower": (30, 90, 170)}


def ground_of(name: str) -> tuple[aw.Ground, list[Footprint]]:
    ab = json.loads((ROOT / "build/cache/airbases/syria.json").read_text())["airbases"][name]
    net, _ = taxinet.find(DCS_DIR, "Syria", name, Pos(ab["pos"]["x"], ab["pos"]["y"]))
    deg: dict[int, int] = {}
    for e in net.edges:
        if not e.runway:
            for n in (e.a, e.b):
                deg[n] = deg.get(n, 0) + 1
    stands = [net.nodes[n] for n, c in deg.items() if c == 1 and n in net.nodes]
    blds = []
    survey = ROOT / "build/airfield_buildings" / f"{name.replace(' ', '_')}.json"
    if survey.is_file():
        for b in json.loads(survey.read_text()).get("buildings", []):
            r = max(5.0, max(float(b.get("length") or 0), float(b.get("width") or 0)) / 2)
            blds.append(Footprint(Pos(float(b["x"]), float(b["y"])), radius=r, type=b.get("type", "")))
    return aw.Ground.of(net, stands, blds), blds


def draw(name: str, g: aw.Ground, works: list[aw.Work], out: Path, size: int = 1600) -> None:
    pts = [p for s in g.taxiways + g.runways for p in s] + [w.pos for w in works]
    x0, x1 = min(p.x for p in pts) - 200, max(p.x for p in pts) + 200
    y0, y1 = min(p.y for p in pts) - 200, max(p.y for p in pts) + 200
    span = max(x1 - x0, y1 - y0)
    k = size / span
    w_px, h_px = int((y1 - y0) * k), int((x1 - x0) * k)

    def px(p: Pos) -> tuple[float, float]:   # north up, east right
        return (p.y - y0) * k, h_px - (p.x - x0) * k

    img = Image.new("RGB", (max(w_px, 200), max(h_px, 200)), (225, 215, 190))
    d = ImageDraw.Draw(img)
    for a, b in g.runways:
        d.line([px(a), px(b)], fill=(70, 70, 70), width=max(2, int(45 * k)))
    for a, b in g.taxiways:
        d.line([px(a), px(b)], fill=(140, 140, 140), width=max(1, int(20 * k)))
    for s in g.stands:
        x, y = px(s)
        d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=(0, 0, 0))
    for b in g.buildings:
        x, y = px(b.pos)
        r = b.radius * k
        d.rectangle([x - r, y - r, x + r, y + r], outline=(90, 60, 40))
    font = ImageFont.load_default()
    for w in works:
        c = COLOURS.get(w.kind, (0, 0, 0))
        x, y = px(w.pos)
        r = aw.KINDS[w.kind].radius * k
        d.ellipse([x - r, y - r, x + r, y + r], outline=c)
        for it in w.items:
            for q, rr in it.circles:
                qx, qy = px(q)
                rr = max(0.8, rr * k)
                d.ellipse([qx - rr, qy - rr, qx + rr, qy + rr], fill=c)
        hx, hy = px(Pos(w.pos.x + math.cos(w.heading) * aw.KINDS[w.kind].radius * 1.4,
                        w.pos.y + math.sin(w.heading) * aw.KINDS[w.kind].radius * 1.4))
        d.line([(x, y), (hx, hy)], fill=c)
        d.text((x + r + 2, y - 6), w.kind, fill=c, font=font)
    d.text((8, 8), f"{name}: {len(works)} works, {sum(len(w.items) for w in works)} statics", fill=(0, 0, 0), font=font)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)


def close_ups(works: list[aw.Work], out: Path, cell: int = 400) -> None:
    cols = 4
    rows = math.ceil(len(works) / cols) or 1
    img = Image.new("RGB", (cols * cell, rows * cell), (225, 215, 190))
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default()
    for i, w in enumerate(works):
        ox, oy = (i % cols) * cell, (i // cols) * cell
        k = cell / (2.6 * aw.KINDS[w.kind].radius)
        c = COLOURS.get(w.kind, (0, 0, 0))
        # turned so the work's front (the taxiway) is up
        fx, fy = math.cos(w.heading), math.sin(w.heading)
        for it in w.items:
            for q, rr in it.circles:
                dx, dy = q.x - w.pos.x, q.y - w.pos.y
                fwd, right = dx * fx + dy * fy, -dx * fy + dy * fx
                x, y = ox + cell / 2 + right * k, oy + cell / 2 - fwd * k
                rr = max(1.0, rr * k)
                d.ellipse([x - rr, y - rr, x + rr, y + rr], outline=c)
        d.text((ox + 6, oy + 6), f"{w.kind} (taxiway up)", fill=(0, 0, 0), font=font)
        d.rectangle([ox, oy, ox + cell - 1, oy + cell - 1], outline=(150, 150, 150))
    img.save(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("airbase")
    ap.add_argument("--side", default="red", choices=("red", "blue"))
    ap.add_argument("--seed", default="preview")
    args = ap.parse_args()
    g, _ = ground_of(args.airbase)
    works = aw.plan(g, Side.RED if args.side == "red" else Side.BLUE, args.seed, args.airbase)
    base = ROOT / "build" / "works" / args.airbase.replace(" ", "_").replace("'", "")
    draw(args.airbase, g, works, base.with_suffix(".png"))
    close_ups(works, base.parent / (base.name + "_works.png"))
    for w in works:
        print(f"{w.kind:16} {len(w.items):3} statics  {', '.join(sorted({i.type for i in w.items}))}")
    print(f"picture: {base.with_suffix('.png')}, close-ups: {base.parent / (base.name + '_works.png')}")


if __name__ == "__main__":
    main()
