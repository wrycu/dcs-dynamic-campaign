"""The taxi page of the kneeboard (backlog item 47): the flight's airfield, its jets' spots, and
the taxi route to the runway in use.

The routes come from DCS's taxiway network for the airbase (campaign/taxinet.py: the file the AI
taxis on, whose runway segments give the runways too). The page (campaign/kneeboard.py's style,
second after the package), north up:

- the airfield's taxiways and runways, the one in use darker, with its number behind the end
  take-off starts from and an arrow the way it goes;
- each jet's taxi route from its spot to the runway along the taxiways (the lead's wider), and
  the hold short bar where the lead's reaches the runway;
- the runway, take-off time, the lead's taxi length and the wind above it;
- each jet on its spot numbered by seat as the flight's units are ("1" is the lead), and under
  the view who's in which seat.

The kneeboard's pages are the same for every jet of the type, so the page names seats rather than
marking "you". The runway in use is the end most into the mission's surface wind (as the
package page gives it), its number from its own direction on the ground. The session plans it at
commit (campaign/session.py).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from PIL import Image, ImageDraw

from .kneeboard import FAINT, H, INK, MARGIN, W, Page, font, wind_from, wind_text, wrap
from .model import Pos
from .taxinet import TaxiNet

PAD_M = 120.0                # the taxi's view: this much around what's drawn
MIN_SPAN_M = 900.0
JET_R = 11                   # a jet's dot, pixels (its seat number on it)
SEAT_ROW_H = 36              # the seat list under the view, two to a row
ARROW_M = 450.0              # the take-off arrow
LABEL_BACK_M = 250.0         # the runway's number, this far behind its threshold
HOLD_BAR_M = 30.0            # the hold short bar, each side
FT = 0.3048
KT = 0.514444
CALM_KT = 2.0
HOLD_M = 75.0                # the hold short point: where the route first comes this close to the runway's centreline
GROUND, WHITE = (226, 232, 214), (255, 255, 255)
TAXI, RWY, RWY_USE = (175, 175, 180), (150, 150, 158), (55, 55, 68)
ROUTE, ROUTE_LEAD = (235, 150, 25), (215, 100, 0)
JET, HOLD = (32, 52, 88), (200, 20, 20)


@dataclass
class RunwayEnd:
    name: str            # "27"
    threshold: Pos       # where take-off starts
    far: Pos             # the other end
    mag: float           # its direction, degrees magnetic

    @property
    def true_dir(self) -> tuple[float, float]:
        dx, dy = self.far.x - self.threshold.x, self.far.y - self.threshold.y
        n = math.hypot(dx, dy) or 1.0
        return dx / n, dy / n


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def runways(net: TaxiNet) -> list[tuple[Pos, Pos]]:
    """The network's runways, each as its two ends: the runway edges joined at shared nodes, and
    of each group the two points furthest apart."""
    edges = [e for e in net.edges if e.runway and e.points]
    groups: list[list] = []
    for e in edges:
        hit = [g for g in groups if any(x.a in (e.a, e.b) or x.b in (e.a, e.b) for x in g)]
        merged = [e] + [x for g in hit for x in g]
        groups = [g for g in groups if g not in hit] + [merged]
    out = []
    for g in groups:
        pts = [p for e in g for p in e.points]
        a = max(pts, key=lambda p: _d(p, pts[0]))
        b = max(pts, key=lambda p: _d(p, a))
        if _d(a, b) > 300:   # not a stub
            out.append((a, b))
    return out


def ends(net: TaxiNet, magvar: float) -> list[RunwayEnd]:
    """Every runway end a take-off can start from, named by its magnetic direction."""
    out = []
    for a, b in runways(net):
        for t, f in ((a, b), (b, a)):
            true = math.degrees(math.atan2(f.y - t.y, f.x - t.x)) % 360
            mag = (true - magvar) % 360
            out.append(RunwayEnd(f"{round(mag / 10) % 36 or 36:02d}", t, f, mag))
    return out


def in_use(net: TaxiNet, weather: dict[str, Any] | None, magvar: float, near: Pos | None = None) -> tuple[RunwayEnd, str] | None:
    """The runway end most into the surface wind, and the wind on it ("wind 235/10: 8 kt head,
    6 kt cross"); in calm or unknown wind, the longest runway's end nearest ``near`` (the jets)."""
    all_ends = ends(net, magvar)
    if not all_ends:
        return None
    wf = wind_from((weather or {}).get("wind_ground"))
    if wf is None or wf[1] / KT < CALM_KT:
        longest = max(_d(e.threshold, e.far) for e in all_ends)
        cands = [e for e in all_ends if _d(e.threshold, e.far) >= longest - 1]
        best = min(cands, key=lambda e: _d(e.threshold, near) if near else 0.0)
        return best, ("wind calm" if wf is not None else "wind unknown")
    w_mag, spd = (wf[0] - magvar) % 360, wf[1] / KT

    def comps(e: RunwayEnd) -> tuple[float, float]:
        off = math.radians(w_mag - e.mag)
        return spd * math.cos(off), abs(spd * math.sin(off))

    best = max(all_ends, key=lambda e: (round(comps(e)[0], 1), _d(e.threshold, e.far)))
    head, cross = comps(best)
    hw = f"{head:.0f} kt head" if head >= 0 else f"{-head:.0f} kt TAIL"
    return best, f"wind {wind_text(weather.get('wind_ground'), magvar)}: {hw}, {cross:.0f} kt cross"


def _seg_dist(p: Pos, a: Pos, b: Pos) -> float:
    dx, dy = b.x - a.x, b.y - a.y
    t = max(0.0, min(1.0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy or 1.0)))
    return math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy)


def hold_short(route: list[Pos], rw: RunwayEnd) -> Pos | None:
    """Where the route first comes within HOLD_M of the runway's centreline (walked in 5 m steps)."""
    for a, b in zip(route, route[1:]):
        n = max(1, int(_d(a, b) // 5))
        for i in range(n + 1):
            p = Pos(a.x + (b.x - a.x) * i / n, a.y + (b.y - a.y) * i / n)
            if _seg_dist(p, rw.threshold, rw.far) <= HOLD_M:
                return p
    return None


@dataclass
class Plan:
    """What the brief shows, the same for every seat."""
    airbase: str
    spots: list[Pos]                     # by seat (index 0 = seat 1, the lead)
    runway: RunwayEnd | None
    wind: str
    routes: list[list[Pos]]              # each jet's, to the threshold
    hold: Pos | None                     # on the lead's route
    takeoff: str = ""                    # "01:30"


def plan(net: TaxiNet, airbase: str, spots: list[Pos], weather: dict[str, Any] | None, magvar: float,
         takeoff: str = "") -> Plan:
    if not spots:
        raise ValueError("no spots")
    mid = Pos(sum(p.x for p in spots) / len(spots), sum(p.y for p in spots) / len(spots))
    rw = in_use(net, weather, magvar, near=mid)
    routes: list[list[Pos]] = []
    hold = None
    if rw is not None:
        for p in spots:
            try:
                routes.append(net.route(p, rw[0].threshold))
            except ValueError:
                routes.append([])
        hold = hold_short(routes[0], rw[0]) if routes and routes[0] else None
    return Plan(airbase, spots, rw[0] if rw else None, rw[1] if rw else "", routes, hold, takeoff)


def route_length(route: list[Pos], until: Pos | None = None) -> float:
    total = 0.0
    for a, b in zip(route, route[1:]):
        if until is not None and _seg_dist(until, a, b) < 1.0:
            return total + _d(a, until)
        total += _d(a, b)
    return total


class _Frame:
    """Map metres (x north, y east) into a box of the page, north up, fitting ``pts``."""

    def __init__(self, pts: list[Pos], box: tuple[int, int, int, int], pad_m: float, min_span_m: float) -> None:
        x0, x1 = min(p.x for p in pts) - pad_m, max(p.x for p in pts) + pad_m
        y0, y1 = min(p.y for p in pts) - pad_m, max(p.y for p in pts) + pad_m
        self.box = box
        bw, bh = box[2] - box[0], box[3] - box[1]
        self.s = min(bw / max(y1 - y0, min_span_m), bh / max(x1 - x0, min_span_m))   # pixels per metre
        self.cx, self.cy = (x0 + x1) / 2, (y0 + y1) / 2
        self.mid = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)

    def __call__(self, p: Pos) -> tuple[float, float]:
        return self.mid[0] + (p.y - self.cy) * self.s, self.mid[1] - (p.x - self.cx) * self.s


def _scene(img: Image.Image, net: TaxiNet, pl: Plan, fr: _Frame) -> None:
    """The airfield, the routes and the jets (numbered by seat) in ``fr``'s box, clipped to it."""
    box = fr.box
    layer = Image.new("RGB", img.size, GROUND)
    d = ImageDraw.Draw(layer)
    rw = pl.runway
    m = fr.s
    for e in net.edges:
        if not e.runway and len(e.points) > 1:
            d.line([fr(p) for p in e.points], fill=TAXI, width=max(3, int(18 * m)), joint="curve")
    for a, b in runways(net):
        use = rw is not None and {(round(a.x), round(a.y)), (round(b.x), round(b.y))} == \
            {(round(rw.threshold.x), round(rw.threshold.y)), (round(rw.far.x), round(rw.far.y))}
        d.line([fr(a), fr(b)], fill=RWY_USE if use else RWY, width=max(6, int(45 * m)))
    for i, r in reversed(list(enumerate(pl.routes))):
        if len(r) > 1:
            d.line([fr(p) for p in r], fill=ROUTE_LEAD if i == 0 else ROUTE, width=6 if i == 0 else 3, joint="curve")
    if rw is not None:
        # the take-off arrow from the threshold, and the runway's number behind it
        ux, uy = rw.true_dir
        tx, ty = fr(rw.threshold)
        ax, ay = fr(Pos(rw.threshold.x + ux * ARROW_M, rw.threshold.y + uy * ARROW_M))
        d.line([(tx, ty), (ax, ay)], fill=WHITE, width=4)
        ang = math.atan2(ay - ty, ax - tx)
        for side in (-1, 1):
            d.line([(ax, ay), (ax - 18 * math.cos(ang + side * 0.45), ay - 18 * math.sin(ang + side * 0.45))],
                   fill=WHITE, width=4)
        bx, by = fr(Pos(rw.threshold.x - ux * LABEL_BACK_M, rw.threshold.y - uy * LABEL_BACK_M))
        _tag(d, box, bx, by - 12, f"RWY {rw.name}", INK, 22)
    if pl.hold is not None and rw is not None:
        hx, hy = fr(pl.hold)
        ux, uy = rw.true_dir
        a, b = fr(Pos(pl.hold.x - ux * HOLD_BAR_M, pl.hold.y - uy * HOLD_BAR_M)), fr(Pos(pl.hold.x + ux * HOLD_BAR_M, pl.hold.y + uy * HOLD_BAR_M))
        d.line([a, b], fill=HOLD, width=6)
        _tag(d, box, hx, hy - 36, "HOLD SHORT", HOLD, 16)
    r = JET_R
    f = font(15, True)
    for i, p in enumerate(pl.spots, 1):
        x, y = fr(p)
        d.ellipse([x - r, y - r, x + r, y + r], fill=ROUTE_LEAD if i == 1 else JET, outline=WHITE, width=2)
        t = str(i)
        d.text((x - d.textlength(t, font=f) / 2, y - 9), t, fill=WHITE, font=f)
    img.paste(layer.crop(box), box[:2])


def _tag(d: ImageDraw.ImageDraw, box: tuple[int, int, int, int], x: float, y: float, text: str, col, size: int) -> None:
    """A label on a white patch, kept inside ``box``."""
    f = font(size, True)
    w = d.textlength(text, font=f)
    left = max(box[0] + 6.0, min(box[2] - w - 6, x - w / 2))
    y = max(box[1] + 4.0, min(box[3] - size - 8, y))
    d.rectangle([left - 4, y - 2, left + w + 4, y + size + 4], fill=WHITE)
    d.text((left, y), text, fill=col, font=f)


def _scale_bar(d: ImageDraw.ImageDraw, x0: float, y0: float, m: float, options: tuple[int, ...]) -> None:
    bar_ft = next((v for v in options if v * FT * m >= 70), options[-1])
    px = bar_ft * FT * m
    d.rectangle([x0 - 6, y0 - 20, x0 + px + 90, y0 + 8], fill=WHITE)
    d.line([x0, y0, x0 + px, y0], fill=INK, width=3)
    for t in (x0, x0 + px):
        d.line([t, y0 - 7, t, y0 + 5], fill=INK, width=2)
    d.text((x0 + px + 8, y0 - 15), f"{bar_ft:,} ft", fill=INK, font=font(16, True))


def page(net: TaxiNet, pl: Plan, seats: list[str]) -> bytes:
    """The kneeboard's taxi page (campaign/kneeboard.py's style): the runway in use, take-off, wind
    and the lead's taxi; the whole taxi on the airfield, each jet numbered by seat; and under it who's
    in which seat (``seats``: "Colt 4-1 (lead), Wrycu", by seat). The same page for every jet of
    the type, so no one's marked as you: your seat's number is."""
    pg = Page("TAXI")
    rw = pl.runway
    pg.line(f"{pl.airbase}" + (f"  RWY {rw.name}" if rw else "  (runway unknown)"), size=28, bold=True)
    first = []
    if pl.takeoff:
        first.append(f"Take-off {pl.takeoff}")
    if pl.routes and pl.routes[0]:
        first.append(f"taxi {route_length(pl.routes[0], pl.hold) / FT:,.0f} ft" + (" to hold short" if pl.hold else ""))
    if first:
        pg.line(",  ".join(first), size=22)
    pg.line(pl.wind.capitalize() if pl.wind else "Wind unknown", size=22, color=FAINT)

    pts = list(pl.spots) + [p for r in pl.routes for p in r] + ([rw.threshold] if rw else [])
    rows = (len(pl.spots) + 1) // 2      # who's in each seat, two to a row, under the view
    top = pg.y + 8
    main = (MARGIN, top, W - MARGIN, H - 24 - rows * SEAT_ROW_H - 8)
    fr = _Frame(pts, main, PAD_M, MIN_SPAN_M)
    _scene(pg.img, net, pl, fr)
    d = pg.d
    d.rectangle(main, outline=INK, width=2)
    nx, ny = main[2] - 30, main[1] + 14
    d.polygon([(nx, ny), (nx - 10, ny + 28), (nx, ny + 21), (nx + 10, ny + 28)], fill=INK)
    d.text((nx - 7, ny + 30), "N", fill=INK, font=font(16, True))
    _scale_bar(d, main[0] + 14, main[3] - 14, fr.s, (500, 1000, 2000, 5000))

    col_w = (W - 2 * MARGIN) // 2
    for i in range(1, len(pl.spots) + 1):
        x = MARGIN + ((i - 1) % 2) * col_w
        y = main[3] + 14 + ((i - 1) // 2) * SEAT_ROW_H
        who = seats[i - 1] if i <= len(seats) else f"Seat {i}"
        d.ellipse([x, y + 2, x + 24, y + 26], fill=ROUTE_LEAD if i == 1 else JET)
        t = str(i)
        d.text((x + 12 - d.textlength(t, font=font(16, True)) / 2, y + 4), t, fill=WHITE, font=font(16, True))
        d.text((x + 34, y + 2), (wrap(who, 24) or [""])[0], fill=INK, font=font(20, True))
    return pg.png()
