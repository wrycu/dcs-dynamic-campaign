"""The kneeboard's map page (campaign/kneeboard.py): the flight's route and its package's, on a
plain map of the area, north up.

Drawn from the campaign's own data, no imagery: land, the sea (DCS's water grid) and lakes, rivers,
borders and main roads (campaign/geography.py, the theater's road links), enemy-held ground shaded
with the front line (as the briefing room draws it), towns and airbases, and the enemy air defence's
rings near the routes. The package's other flights are thin coloured lines with their callsigns;
the flight's own route is thick, its steerpoints numbered as on the route page. A leg two or more
flights share is dashed in each one's colour in turn, so none hides another.
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw

from .kneeboard import BAND, BAND_H, FAINT, H, INK, MARGIN, NM, W, Page, font, labels
from .model import Flight, ObjectiveType, Pos
from .support import racetrack

if TYPE_CHECKING:
    from .kneeboard import Kneeboard

TOP, BOTTOM = BAND_H + 12, H - 84  # the map's box on the page (the legend below: 3 lines)
LAND, SEA, LAKE, RIVER = (236, 230, 208), (176, 204, 226), (176, 204, 226), (110, 150, 200)
BORDER, ROAD = (150, 140, 150), (200, 186, 160)
ENEMY_FILL, FRONT = (220, 80, 70, 40), (190, 40, 40)
SAM = (200, 40, 40)
TRACK = (70, 70, 80)                # our AWACS and tanker tracks
TRACK_HALF_M = 2.5 * NM             # a racetrack's half-width as drawn
OWN = BAND
OTHERS = [(30, 130, 60), (200, 110, 0), (130, 50, 160), (0, 130, 150), (160, 120, 0)]
PAD = 0.10                          # around the routes
MIN_SPAN_M = 60 * NM
MAX_TOWNS = 18
SAM_NEAR_M = 10 * NM                # air defence rings this close to a route (beyond their range)
SHARED_M = 2 * NM                   # legs whose ends are this close are the same leg
DASH = 16                           # pixels per colour on a shared leg


class Labels:
    """Map labels, placed last in order of importance; one that would overlap another (or leave the
    map) tries the other sides of its point, then is left out."""

    def __init__(self) -> None:
        self.wanted: list[tuple[int, float, float, str, tuple, int, bool]] = []
        self.taken: list[tuple[float, float, float, float]] = []

    def add(self, rank: int, x: float, y: float, text: str, col: tuple, size: int = 14, bold: bool = False) -> None:
        self.wanted.append((rank, x, y, text, col, size, bold))

    def block(self, x: float, y: float, r: float) -> None:
        self.taken.append((x - r, y - r, x + r, y + r))

    def draw(self, d: ImageDraw.ImageDraw) -> None:
        for _, x, y, text, col, size, bold in sorted(self.wanted, key=lambda t: t[0]):
            f = font(size, bold)
            w, h = d.textlength(text, font=f), size + 2
            for dx, dy in ((6, -h / 2), (-6 - w, -h / 2), (-w / 2, -h - 6), (-w / 2, 6)):
                b = (x + dx - 2, y + dy - 1, x + dx + w + 2, y + dy + h + 1)
                if b[0] < MARGIN or b[2] > W - MARGIN or b[1] < TOP or b[3] > BOTTOM:
                    continue
                if any(b[0] < t[2] and t[0] < b[2] and b[1] < t[3] and t[1] < b[3] for t in self.taken):
                    continue
                d.rectangle(b, fill=(255, 255, 255, 150))
                d.text((x + dx, y + dy), text, fill=col, font=f)
                self.taken.append(b)
                break


class Frame:
    """Map metres (x north, y east) to page pixels, north up."""

    def __init__(self, pts: list[Pos]) -> None:
        x0, x1 = min(p.x for p in pts), max(p.x for p in pts)
        y0, y1 = min(p.y for p in pts), max(p.y for p in pts)
        span = max(x1 - x0, y1 - y0, MIN_SPAN_M) * (1 + 2 * PAD)
        bw, bh = W - 2 * MARGIN, BOTTOM - TOP
        self.s = min(bw / span, bh / span) if bw < bh else min(bw / span, bh / span)
        # Fill the box: as many metres as fit each way at that scale, centred on the routes.
        self.s = min(bw, bh) / span
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        self.x0, self.x1 = cx - bh / self.s / 2, cx + bh / self.s / 2
        self.y0, self.y1 = cy - bw / self.s / 2, cy + bw / self.s / 2

    def __call__(self, x: float, y: float) -> tuple[float, float]:
        return MARGIN + (y - self.y0) * self.s, BOTTOM - (x - self.x0) * self.s

    def pt(self, p: Pos) -> tuple[float, float]:
        return self(p.x, p.y)

    def inside(self, p: Pos, margin: float = 0.0) -> bool:
        return self.x0 - margin <= p.x <= self.x1 + margin and self.y0 - margin <= p.y <= self.y1 + margin


def map_page(kb: Kneeboard, f: Flight) -> bytes:
    st, th, c = kb.c.state, kb.c.theater, kb.c
    pkg = st.packages.get(f.package_id)
    others = [st.flights[fid] for fid in (pkg.flight_ids if pkg else []) if fid != f.id and fid in st.flights]
    own = kb.pic._plan(f)
    routes = [(o, kb.pic._plan(o)) for o in others]
    pts = [p for p, _, _ in own] + [p for _, plan in routes for p, _, _ in plan]
    mine = kb.my_tanker(f)
    if pts and mine is not None:    # the flight's tanker on the map, whatever else fits
        pts += [mine.a, mine.b]
    pg = Page("MAP")
    if not pts:
        pg.line("No route", 24, FAINT)
        return pg.png()
    fr = Frame(pts)
    box = (MARGIN, TOP, W - MARGIN, BOTTOM)
    layer = Image.new("RGBA", pg.img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rectangle(box, fill=LAND)
    labels_ = Labels()
    g = c.geography

    # The sea and big lakes from DCS's grid, a row of cells at a time.
    if g is not None and g.water is not None:
        wg = g.water
        i0, i1 = int((fr.x0 - wg.x0) / wg.cell_m) - 1, int((fr.x1 - wg.x0) / wg.cell_m) + 1
        for i in range(max(0, i0), min(len(wg.rows), i1 + 1)):
            k, water = 0, False
            x = wg.x0 + i * wg.cell_m
            for run in wg.rows[i]:
                if water:
                    ya, yb = wg.y0 + k * wg.cell_m - wg.cell_m / 2, wg.y0 + (k + run) * wg.cell_m - wg.cell_m / 2
                    if yb >= fr.y0 and ya <= fr.y1:
                        (px0, py0), (px1, py1) = fr(x + wg.cell_m / 2, ya), fr(x - wg.cell_m / 2, yb)
                        d.rectangle([px0, py0, px1, py1], fill=SEA)
                k += run
                water = not water
    if g is not None:
        for lake in g.lakes:
            for poly in lake.polygons:
                ring = [fr(x, y) for x, y in poly[0]]
                if len(ring) > 2:
                    d.polygon(ring, fill=LAKE)
        for lines in g.rivers.values():
            for ln in lines:
                d.line([fr(x, y) for x, y in ln], fill=RIVER, width=2)

    # Enemy ground and the front.
    for poly in kb.terrain.red:
        ring = [fr(q["x"], q["y"]) for q in poly]
        if len(ring) > 2:
            d.polygon(ring, fill=ENEMY_FILL)
    if g is not None:
        for country in g.countries:
            for poly in country.polygons:
                ring = [fr(x, y) for x, y in poly[0]]
                if len(ring) > 2:
                    d.line(ring + ring[:1], fill=BORDER, width=1)
    for link in th.links:
        if link.kind == "road" and len(link.route) > 1 and any(fr.inside(p) for p in link.route):
            d.line([fr.pt(p) for p in link.route], fill=ROAD, width=2)
    for ln in kb.terrain.front:
        pts_ = [fr(q["x"], q["y"]) for q in ln]
        _dashed(d, pts_, FRONT, 3, 14, 8)

    # Air defence near the routes.
    route_pts = [p for p, _, _ in own] + [p for _, plan in routes for p, _, _ in plan]
    from .picture import _dist_to_route
    for u, name, rng, _icon in kb.pic.enemy_ad:
        if not fr.inside(u.pos, rng) or _dist_to_route(u.pos, [p for p, _, _ in own]) > rng + SAM_NEAR_M \
                and all(_dist_to_route(u.pos, [p for p, _, _ in plan]) > rng + SAM_NEAR_M for _, plan in routes):
            continue
        x, y = fr.pt(u.pos)
        r = rng * fr.s
        long_range = rng >= 10 * NM
        d.ellipse([x - r, y - r, x + r, y + r], outline=SAM + (200,), width=2 if long_range else 1)
        d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=SAM)
        labels_.add(3 if long_range else 6, x, y, name, SAM, 14, long_range)
    del route_pts

    # Towns and airbases.
    towns = sorted((o for o in th.objectives.values() if o.type is ObjectiveType.CITY and fr.inside(o.pos)),
                   key=lambda o: -o.priority)[:MAX_TOWNS]
    for o in towns:
        x, y = fr.pt(o.pos)
        d.ellipse([x - 3, y - 3, x + 3, y + 3], fill=INK)
        labels_.add(5, x, y, o.name, INK, 14)
    for o in th.objectives.values():
        if o.type is ObjectiveType.AIRBASE and fr.inside(o.pos):
            x, y = fr.pt(o.pos)
            os_ = st.objectives.get(o.id)
            col = OWN if os_ is not None and os_.owner is c.side else FRONT
            d.rectangle([x - 5, y - 5, x + 5, y + 5], outline=col, width=2)
            labels_.add(4, x, y, o.name, col, 14, True)

    # Our AWACS and tanker tracks while the flight is out.
    tracks = 0
    for s_ in kb.support(f):
        if not (fr.inside(s_.a) or fr.inside(s_.b)):
            continue
        tracks += 1
        yours = mine is not None and s_.flight is mine.flight
        oval = [fr.pt(p) for p in racetrack(s_.a, s_.b, TRACK_HALF_M)]
        _dashed(d, oval + oval[:1], TRACK, 3 if yours else 2, 10, 6)
        x, y = fr.pt(s_.center)
        labels_.add(1 if yours else 7, x, y, f"{s_.flight.callsign} {s_.radio()}", TRACK, 14, yours)

    # The routes, leg by leg: a leg flown by one flight in its colour (the flight's own thick), one
    # shared by several dashed in each colour in turn.
    for seg in shared_legs([(OWN, [p for p, _, _ in own])] +
                           [(OTHERS[k % len(OTHERS)], [p for p, _, _ in plan]) for k, (_, plan) in enumerate(routes)]):
        a_, b_, cols = seg
        width = 5 if OWN in cols else 3
        if len(cols) == 1:
            d.line([fr.pt(a_), fr.pt(b_)], fill=cols[0], width=width)
        else:
            _striped(d, fr.pt(a_), fr.pt(b_), cols, width, DASH)
    for k, (o, plan) in enumerate(routes):
        # Labelled partway along its first leg, clear of the target, where the routes tend to meet.
        a_, b_ = plan[0][0], plan[1][0] if len(plan) > 1 else plan[0][0]
        x, y = fr(a_.x + (b_.x - a_.x) * 0.6, a_.y + (b_.y - a_.y) * 0.6)
        labels_.add(2, x, y, f"{o.callsign} {o.mission}", OTHERS[k % len(OTHERS)], 16, True)
    tags = labels([w for _, _, w in own[1:] if w is not None])
    for i, ((p, _, w), tag) in enumerate(zip(own[1:], tags), 1):
        x, y = fr.pt(p)
        r = 11
        fill = (190, 40, 40) if tag == "TGT" else OWN
        d.ellipse([x - r, y - r, x + r, y + r], fill=fill, outline=(255, 255, 255), width=2)
        t = str(i)
        tw = d.textlength(t, font=font(15, True))
        d.text((x - tw / 2, y - 9), t, fill=(255, 255, 255), font=font(15, True))
        labels_.block(x, y, r + 2)
    labels_.draw(d)
    # Only the map's box: what's drawn beyond it (coasts, rivers, rings) is cut off.
    comp = Image.alpha_composite(pg.img.convert("RGBA"), layer).convert("RGB")
    pg.img.paste(comp.crop(box), box[:2])
    pg.d = ImageDraw.Draw(pg.img)
    pg.d.rectangle(box, outline=INK, width=2)
    _north_and_scale(pg, fr)
    _legend(pg, f, others, tracks > 0)
    return pg.png()



def shared_legs(routes: list[tuple[tuple, list[Pos]]]) -> list[tuple[Pos, Pos, list[tuple]]]:
    """Each route's legs, those of different routes with both ends within SHARED_M of each other
    (either way round) merged: (start, end, the colours of the routes flying it)."""
    legs: list[tuple[Pos, Pos, list[tuple]]] = []

    def near(p: Pos, q: Pos) -> bool:
        return math.hypot(p.x - q.x, p.y - q.y) <= SHARED_M

    for col, pts in routes:
        for a, b in zip(pts, pts[1:]):
            if near(a, b):
                continue
            leg = next((lg for lg in legs if (near(lg[0], a) and near(lg[1], b)) or (near(lg[0], b) and near(lg[1], a))), None)
            if leg is None:
                legs.append((a, b, [col]))
            elif col not in leg[2]:
                leg[2].append(col)
    return legs


def _striped(d: ImageDraw.ImageDraw, a: tuple[float, float], b: tuple[float, float], cols: list[tuple],
             width: int, dash: float) -> None:
    """A line from a to b in dashes of each colour in turn."""
    seg = math.hypot(b[0] - a[0], b[1] - a[1])
    n = max(1, int(seg // dash))
    for i in range(n):
        t0, t1 = i / n, (i + 1) / n
        d.line([(a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0),
                (a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1)], fill=cols[i % len(cols)], width=width)


def _dashed(d: ImageDraw.ImageDraw, pts: list[tuple[float, float]], col, width: int, on: float, off: float) -> None:
    carry, drawing = 0.0, True
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg = math.hypot(x1 - x0, y1 - y0)
        pos = 0.0
        while pos < seg:
            step = min((on if drawing else off) - carry, seg - pos)
            if drawing and step > 0:
                a, b = pos / seg, (pos + step) / seg
                d.line([(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a), (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)],
                       fill=col, width=width)
            pos += step
            carry += step
            if carry >= (on if drawing else off):
                carry, drawing = 0.0, not drawing


def _north_and_scale(pg: Page, fr: Frame) -> None:
    d = pg.d
    x, y = W - MARGIN - 30, TOP + 14
    d.polygon([(x, y), (x - 9, y + 26), (x, y + 19), (x + 9, y + 26)], fill=INK)
    d.text((x - 6, y + 28), "N", fill=INK, font=font(16, True))
    span_nm = (fr.y1 - fr.y0) / NM
    bar = next(n for n in (5, 10, 20, 25, 50, 100, 200) if n >= span_nm / 6)
    px = bar * NM * fr.s
    x0, y0 = MARGIN + 14, BOTTOM - 18
    d.rectangle([x0 - 6, y0 - 22, x0 + px + 60, y0 + 8], fill=(255, 255, 255))
    d.line([x0, y0, x0 + px, y0], fill=INK, width=3)
    for t in (x0, x0 + px):
        d.line([t, y0 - 6, t, y0 + 4], fill=INK, width=2)
    d.text((x0 + px + 6, y0 - 12), f"{bar} nm", fill=INK, font=font(16, True))


def _legend(pg: Page, f: Flight, others: list[Flight], tracks: bool = False) -> None:
    d = pg.d
    y = BOTTOM + 12
    x = MARGIN
    items = [("You", OWN)] + [(o.callsign, OTHERS[k % len(OTHERS)]) for k, o in enumerate(others)]
    for name, col in items:
        d.line([x, y + 10, x + 26, y + 10], fill=col, width=5 if col == OWN else 3)
        d.text((x + 32, y), name, fill=INK, font=font(17, col == OWN))
        x += 50 + d.textlength(name, font=font(17, col == OWN))
    d.text((MARGIN, y + 28), "Red: enemy ground, front (dashed), air defence rings", fill=FAINT, font=font(15))
    if tracks:
        d.text((MARGIN, y + 46), "Grey dashed ovals: AWACS and tanker tracks", fill=FAINT, font=font(15))
