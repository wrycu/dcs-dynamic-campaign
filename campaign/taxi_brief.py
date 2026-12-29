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
from dataclasses import dataclass, field, replace
from typing import Any

from PIL import Image, ImageDraw

from .kneeboard import FAINT, H, INK, MARGIN, W, Page, font, wind_from, wind_text, wrap
from .model import Pos
from .taxinet import TaxiNet, simplify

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
HOLD_M = 75.0                # the hold short point: this far from the runway's centreline
LINE_UP_M = 300.0         # a taxiway in line with the runway, this far off its end at most, counts as its centreline
NAME_M, NAME_OFF_DEG = 60.0, 35.0   # a painted name is this near the runway's end, and this near its direction
TURN_BACK_M, CLOSE_M = 10.0, 35.0   # a route alongside nearer than that; and at least this far, or there's no holding short
PIECE_M = 50.0               # a runway's pieces: shorter than this don't say which way they lie
ONE_LINE_M, ONE_LINE_DEG, GAP_M = 20.0, 4.0, 300.0   # pieces of one runway: this near its line, with gaps up to this
ON_LINE_M, NEXT_M = 2.0, 15.0        # a taxiway this near the centreline is on it; and the next piece starts this near
ENTRY_M = 25.0               # a taxiway's node this near the centreline is on the runway
AT_END_M = 150.0             # onto the runway this near its end: that's its end
ENOUGH_M = 2_400.0           # runway enough to take off from where a taxiway meets it, without backtracking (7,900 ft)
BACK_COST = 3.0              # a metre short of the runway's end is worth this many of taxiing
CROSS_COST_M = 600.0         # and crossing a runway this many
STEP_M, OFF_AGAIN_M = 5.0, 60.0
ALONG_M = 200.0              # on a runway longer than this isn't just crossing it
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
    """The network's runways, each as its two ends, as far as its centreline goes: DCS's file can have a runway's first few
    hundred metres as a taxiway straight on along it (Muwaffaq Salti's 26, seen in DCS 2026-12-29)."""
    return [_whole(net, ln) for ln in _marked(net)]


def _whole(net: TaxiNet, line: tuple[Pos, Pos]) -> tuple[Pos, Pos]:
    a, b = line
    n = _d(a, b)
    ux, uy = (b.x - a.x) / n, (b.y - a.y) / n
    on = []                         # the pieces of taxiway on its line: from, to, in metres from a
    for e in net.edges:
        if e.runway:
            continue
        for p, q in zip(e.points, e.points[1:]):
            if _aside(p, line) <= ON_LINE_M and _aside(q, line) <= ON_LINE_M:
                on.append(sorted((r.x - a.x) * ux + (r.y - a.y) * uy for r in (p, q)))
    lo, hi = 0.0, n
    for s, t in sorted(on):
        if s <= hi + NEXT_M:
            hi = max(hi, t)
    for s, t in sorted(on, key=lambda x: -x[1]):
        if t >= lo - NEXT_M:
            lo = min(lo, s)
    return Pos(a.x + ux * lo, a.y + uy * lo) if lo < 0 else a, Pos(a.x + ux * hi, a.y + uy * hi) if hi > n else b


def _marked(net: TaxiNet) -> list[tuple[Pos, Pos]]:
    """The runways as DCS's file marks them. A runway is in pieces, with other runways' where they cross, so the
    pieces on one line are one runway (by where they are: where two cross, they share nodes, and one's own pieces may not)."""
    lines: list[tuple[Pos, Pos]] = []
    short = []
    for e in sorted((e for e in net.edges if e.runway and len(e.points) > 1), key=lambda e: -e.length):
        a, b = e.points[0], e.points[-1]
        if e.length < PIECE_M:
            short.append((a, b))    # too short to tell which way it lies
            continue
        lines.append((a, b))
    joined = True
    while joined:                   # until no two are on one line
        joined = False
        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                if _one_line(lines[i], lines[j]):
                    lines[i] = _span([*lines[i], *lines.pop(j)])
                    joined = True
                    break
            if joined:
                break
    for i, line in enumerate(lines):
        near = [p for s in short for p in s if _seg_dist(p, *line) <= PIECE_M and _aside(p, line) <= ONE_LINE_M]
        lines[i] = _span([*line, *near])
    return [ln for ln in lines if _d(*ln) > 300]   # not a stub


def _aside(p: Pos, line: tuple[Pos, Pos]) -> float:
    """How far ``p`` is from the line, however far along it."""
    a, b = line
    return abs((b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x)) / (_d(a, b) or 1.0)


def _one_line(s: tuple[Pos, Pos], t: tuple[Pos, Pos]) -> bool:
    if _d(*s) < _d(*t):
        s, t = t, s
    turn = math.degrees(math.atan2(s[1].y - s[0].y, s[1].x - s[0].x) - math.atan2(t[1].y - t[0].y, t[1].x - t[0].x)) % 180
    return min(turn, 180 - turn) <= ONE_LINE_DEG and max(_aside(p, s) for p in t) <= ONE_LINE_M \
        and min(min(_seg_dist(p, *s) for p in t), min(_seg_dist(p, *t) for p in s)) <= GAP_M


def _span(pts: list[Pos]) -> tuple[Pos, Pos]:
    """The two furthest apart."""
    a = max(pts, key=lambda p: _d(p, pts[0]))
    return a, max(pts, key=lambda p: _d(p, a))


def ends(net: TaxiNet, magvar: float) -> list[RunwayEnd]:
    """Every runway end a take-off can start from, two for each of ``runways``, named as it's painted (DCS's taxiway file has
    that: Ramat David's 27 lies 264 magnetic), else by its magnetic direction; parallel ones of one name "11L" and "11R"
    ("11C" between them)."""
    out = []
    for (a, b), (at_a, at_b) in zip(runways(net), _marked(net)):
        for t, f, sign in ((a, b, at_a), (b, a, at_b)):      # the file has its name where it has the runway's end
            true = math.degrees(math.atan2(f.y - t.y, f.x - t.x)) % 360
            mag = (true - magvar) % 360
            out.append(RunwayEnd(painted(net, sign, mag) or f"{round(mag / 10) % 36 or 36:02d}", t, f, mag))
    for name in {e.name for e in out}:
        same = [e for e in out if e.name == name]
        letters = {2: "LR", 3: "LCR"}.get(len(same), "")
        ux, uy = same[0].true_dir
        for e, letter in zip(sorted(same, key=lambda e: e.threshold.y * ux - e.threshold.x * uy), letters):   # from the left
            e.name += letter
    return out


def painted(net: TaxiNet, end: Pos, mag: float) -> str | None:
    """The name of the runway end there, if the file has one that fits its direction (Tbilisi Military's are the wrong way round)."""
    near = sorted((_d(p, end), n) for p, n in net.names if _d(p, end) <= NAME_M)
    return next((n for _, n in near if abs((int(n[:2]) * 10 - mag + 180) % 360 - 180) <= NAME_OFF_DEG), None)


def name_runways(net: TaxiNet, airbase: dict[str, Any], magvar: float) -> None:
    """DCS's own list of an airbase's runways, each told what's painted on it (``painted``: "09-27"): the names there aren't
    always right (Ramat David's 09-27 is "11")."""
    all_ends = ends(net, magvar)
    for rw in airbase.get("runways") or []:
        p, course = rw.get("pos"), rw.get("course")
        if not isinstance(p, dict) or not isinstance(course, (int, float)):
            continue
        at, true = Pos(float(p["x"]), float(p["y"])), -math.degrees(course)
        for e in all_ends:
            ux, uy = e.true_dir
            if abs((math.degrees(math.atan2(uy, ux)) - true + 180) % 360 - 180) <= 5 and _seg_dist(at, e.threshold, e.far) <= ONE_LINE_M:
                other = next(o for o in all_ends if o.threshold == e.far and o.far == e.threshold)
                rw["painted"] = f"{e.name}-{other.name}"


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
    """Where the route, coming to the runway at its last point, is last HOLD_M from the runway's centreline (walked
    back in 5 m steps). Off the runway's end, on the piece that lines up with it, that's still its centreline: the line to hold at
    is before the turn onto it (Ramat David's 27, 2026-12-29). A taxiway alongside may never be that far: then where the
    route turns in from it. None: it starts nearer than that."""
    line, length, (ux, uy) = (rw.threshold, rw.far), _d(rw.threshold, rw.far), rw.true_dir
    for b, a in zip(route[::-1], route[-2::-1]):
        n = max(1, int(_d(a, b) // 5))
        pts = [Pos(b.x + (a.x - b.x) * i / n, b.y + (a.y - b.y) * i / n) for i in range(n + 1)]
        beyond = [max(-m, m - length) for p in pts for m in [(p.x - rw.threshold.x) * ux + (p.y - rw.threshold.y) * uy]]
        got = next((i for i, p in enumerate(pts) if _aside(p, line) >= HOLD_M or beyond[i] > LINE_UP_M), None)
        if got is not None:
            if _aside(pts[got], line) >= HOLD_M:
                return pts[got]
            break
    best, far = None, 0.0
    for b, a in zip(route[::-1], route[-2::-1]):
        n = max(1, int(_d(a, b) // 5))
        for i in range(n + 1):
            p = Pos(b.x + (a.x - b.x) * i / n, b.y + (a.y - b.y) * i / n)
            d = _seg_dist(p, rw.threshold, rw.far)
            if d >= HOLD_M:
                return p
            if d > far + 1.0:
                best, far = p, d
            elif d < far - TURN_BACK_M:   # it's coming nearer again: that was as far as it gets
                return best if far >= CLOSE_M else None
    return best if far >= CLOSE_M else None


@dataclass
class Crossing:
    """A runway on the way out."""
    name: str                            # "09/27"
    pos: Pos                             # where the way comes onto it
    along: bool = False                  # it's taxied along, not just crossed


@dataclass
class Way:
    """A jet's taxi from its spot to where it takes off from."""
    route: list[Pos]
    entry: Pos                           # where it comes onto the runway
    hold: Pos | None                     # short of the runway
    back_m: float = 0.0                  # to backtrack along the runway to its end, 0: no need
    left_m: float = 0.0                  # runway ahead of the entry, if it takes off from there
    crosses: list[Crossing] = field(default_factory=list)   # the other runways on the way (or this one, to its other side), in order


def _steps(route: list[Pos]) -> list[Pos]:
    """The route's points, at most STEP_M apart."""
    out = route[:1]
    for a, b in zip(route, route[1:]):
        n = max(1, math.ceil(_d(a, b) / STEP_M))
        out += [Pos(a.x + (b.x - a.x) * i / n, a.y + (b.y - a.y) * i / n) for i in range(1, n + 1)]
    return out


def _on(steps: list[Pos], line: tuple[Pos, Pos]) -> list[tuple[int, int]]:
    """The stretches of the route on a runway: the first and last step of each. Off it for less than OFF_AGAIN_M doesn't count."""
    out: list[tuple[int, int]] = []
    for i, p in enumerate(steps):
        if _seg_dist(p, *line) > ENTRY_M:
            continue
        if out and route_length(steps[out[-1][1]:i + 1]) <= OFF_AGAIN_M:
            out[-1] = (out[-1][0], i)
        else:
            out.append((i, i))
    return out


def _side(p: Pos, line: tuple[Pos, Pos]) -> bool:
    a, b = line
    return (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x) > 0


def crossings(steps: list[Pos], net: TaxiNet, magvar: float) -> list[Crossing]:
    """The runways the way (``_steps``, as far as its own runway) goes over, in order. One it starts on isn't crossed."""
    found = []
    names = [e.name for e in ends(net, magvar)]
    for k, line in enumerate(runways(net)):
        for i, j in _on(steps, line):
            if i == 0 or j == len(steps) - 1:
                continue
            along = route_length(steps[i:j + 1]) > ALONG_M
            if along or _side(steps[i - 1], line) != _side(steps[j + 1], line):
                found.append((i, Crossing("/".join(sorted(names[2 * k:2 * k + 2])), steps[i], along)))
    return [c for _, c in sorted(found, key=lambda x: x[0])]


def _with_ways_on(net: TaxiNet) -> TaxiNet:
    """The network with a junction where a taxiway comes onto a runway's centreline and goes on along it, and that last part of
    it as runway: a way out can end there (Muwaffaq Salti's 26: its next junction is 800 ft up the runway)."""
    lines = runways(net)

    def on(p: Pos, q: Pos) -> bool:
        return any(_aside(p, ln) <= ON_LINE_M and _aside(q, ln) <= ON_LINE_M and _seg_dist(p, *ln) <= ON_LINE_M
                   and _seg_dist(q, *ln) <= ON_LINE_M for ln in lines)
    out, node, eid = [], max(net.nodes, default=0) + 1, max((e.id for e in net.edges), default=0) + 1
    for e in net.edges:
        flags = [] if e.runway else [on(p, q) for p, q in zip(e.points, e.points[1:])]
        if not any(flags) or sum(_d(p, q) for (p, q), f in zip(zip(e.points, e.points[1:]), flags) if f) < NEXT_M:
            out.append(e)
            continue
        cuts = [0, *(i for i in range(1, len(flags)) if flags[i] != flags[i - 1]), len(flags)]
        a = e.a
        for i, j in zip(cuts, cuts[1:]):
            b = e.b if j == len(flags) else node
            out.append(replace(e, id=eid, a=a, b=b, points=e.points[i:j + 1], runway=flags[i]))
            a, node, eid = b, node + 1, eid + 1
    return TaxiNet(out, names=net.names) if len(out) > len(net.edges) or any(x is not y for x, y in zip(out, net.edges)) else net


def way_out(net: TaxiNet, start: Pos, rw: RunwayEnd, magvar: float) -> Way:
    """The taxi from ``start`` to take off from ``rw``: onto the runway where a taxiway meets it, as near its end as is worth
    the taxiing, across as few runways as can be. ValueError: no taxiway gets there."""
    length = _d(rw.threshold, rw.far)
    marked, net = net, _with_ways_on(net)
    taxi = {n for e in net.edges if not e.runway for n in (e.a, e.b)}
    lines = runways(marked)
    on = {n for n in taxi if any(_seg_dist(net.nodes[n], *ln) <= ENTRY_M for ln in lines)}
    goals = {n: BACK_COST * _d(net.nodes[n], rw.threshold) for n in on if _seg_dist(net.nodes[n], rw.threshold, rw.far) <= ENTRY_M}
    route, _ = net.route_to_node(start, goals, cross={n: CROSS_COST_M for n in on})
    steps = _steps(route)
    i, _ = _on(steps, (rw.threshold, rw.far))[-1]
    entry, way = steps[i], simplify(steps[:i + 1], 1.0)     # the rest is on the runway already
    crosses = crossings(steps[:i + 1], marked, magvar)
    hold = hold_short(way, rw)
    ux, uy = rw.true_dir
    short = (entry.x - rw.threshold.x) * ux + (entry.y - rw.threshold.y) * uy     # of the runway's end
    onto = Pos(rw.threshold.x + ux * short, rw.threshold.y + uy * short)          # its centreline there
    if short > AT_END_M and length - short >= ENOUGH_M:
        return Way([*way, onto], entry, hold, left_m=length - short, crosses=crosses)
    return Way([*way, onto, rw.threshold] if short > 0 else [*way, rw.threshold], entry, hold,
               back_m=short if short > AT_END_M else 0.0, crosses=crosses)


@dataclass
class Plan:
    """What the brief shows, the same for every seat."""
    airbase: str
    spots: list[Pos]                     # by seat (index 0 = seat 1, the lead)
    runway: RunwayEnd | None
    wind: str
    routes: list[list[Pos]]              # each jet's, to where it takes off from
    hold: Pos | None                     # on the lead's route
    takeoff: str = ""                    # "01:30"
    ways: list[Way | None] = field(default_factory=list)   # by seat; None: no taxiway there


def plan(net: TaxiNet, airbase: str, spots: list[Pos], weather: dict[str, Any] | None, magvar: float,
         takeoff: str = "") -> Plan:
    if not spots:
        raise ValueError("no spots")
    mid = Pos(sum(p.x for p in spots) / len(spots), sum(p.y for p in spots) / len(spots))
    rw = in_use(net, weather, magvar, near=mid)
    ways: list[Way | None] = []
    if rw is not None:
        for p in spots:
            try:
                ways.append(way_out(net, p, rw[0], magvar))
            except ValueError:
                ways.append(None)
    return Plan(airbase, spots, rw[0] if rw else None, rw[1] if rw else "", [w.route if w else [] for w in ways],
                ways[0].hold if ways and ways[0] else None, takeoff, ways)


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


def remarks(w: Way | None) -> str:
    """What's unusual about a taxi: "Cross RWY 09/27.  Backtrack 1,300 ft"."""
    if w is None:
        return ""
    out = [f"{'Along' if c.along else 'Cross'} RWY {c.name}" for c in w.crosses]
    if w.back_m:
        out.append(f"Backtrack {round(w.back_m / FT, -2):,.0f} ft")
    elif w.left_m:
        out.append(f"{round(w.left_m / FT, -2):,.0f} ft of runway from there")
    return ".  ".join(out)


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
    if pl.ways and (extra := remarks(pl.ways[0])):
        pg.line(extra, size=22)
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
