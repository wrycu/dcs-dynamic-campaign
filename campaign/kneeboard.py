"""Kneeboard pages for a flight (backlog item 39): what a pilot needs in the cockpit, as images.

The pages of each committed flight, built into the session mission when it's built
(campaign/session.py): ``KNEEBOARD/<aircraft type>/IMAGES``, so every jet of the type has them
(DCS has no per-unit kneeboard in a .miz; Run 12). File names start with the flight's callsign,
so two flights of one type keep theirs together; the pages themselves only carry their title.

1. **Package:** the flight's payload, and every flight of the package with its take-off and its
   IP, target (or station) and egress times, and its target.
2. **Map:** the route and the package's (campaign/kneeboard_map.py).
3. **Route:** take-off, each steerpoint (what it is, magnetic bearing and distance from the last,
   altitude, time; an attack's at ground level), its coordinates, and remarks on where it is.
4. **Target and threats:** the target, its coordinates, elevation and time on target, the enemy
   air defence along the route (what blue knows, as the briefing room shows a selected flight's:
   campaign/picture.py), with where it is from the target and its range, and the enemy's fighters:
   those expected near the route while the flight flies it, and the squadrons that could come up.
4a. **GPS weapons** (a player Hornet with JSOWs or JDAMs only): each station's pre-planned target
   as the UFC takes it, for the pilot to type in (``gps_aims``: a mission can't preload them).
5. **Airfields:** departure, landing and a divert: elevation, runways, tower, TACAN/VOR and ILS
   (campaign/navaids.py, from the terrain's files).

Units are a pilot's: nm, ft, magnetic bearings, times of day in the mission's clock.
"""
from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from . import comms, geo, navaids, payloads
from .geography import Geography, Ring
from .model import CampaignState, Flight, FlightState, GroundRole, ObjectiveType, Pos, Side, Theater, Waypoint
from .catalog import RECEIVER_KIND
from .combat import SAM_LAUNCHERS, SAM_RADARS, radar_types, sam_class
from .front_ad import low_places, low_text
from .ground_spawn import build_ground_spawn
from .navaids import Airfield
from .support import Station, station_of, stations, support_flights
from .picture import FIGHTER_MISSIONS, KT, Picture, Territory, _dist_to_route, about, hhmm, territory, weather_text

W, H = 768, 1024
BAND_H = 62                  # the title band
NM, FT = 1852.0, 0.3048
MARGIN = 28
PAPER, INK, FAINT, BAND = (246, 243, 233), (25, 25, 30), (110, 110, 120), (32, 52, 88)
RED = (150, 30, 30)
ROUTE_MARGIN_M = 10 * NM     # air defence this close to the route (beyond its range) is listed
MAX_THREATS = 12
EXPECTED_AIR_M = 40 * NM     # enemy fighters planned or flying this close to the route, while we're on it
LIKELY_AIR_M = 150 * NM      # enemy fighter squadrons based this close to the route could come up
MAX_AIR = 4                  # rows of each
PLACE_M = 25_000.0           # threats are placed by the nearest town or airbase this close
LONG_SAM_NM = 10             # air defence with this range or more is listed first, in red
FONT_DIRS = (Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".local/share/fonts",
             Path("C:/Windows/Fonts"))
MONO = ("DejaVuSansMono.ttf", "LiberationMono-Regular.ttf", "NotoSansMono-Regular.ttf", "consola.ttf", "cour.ttf")
MONO_BOLD = ("DejaVuSansMono-Bold.ttf", "LiberationMono-Bold.ttf", "NotoSansMono-Bold.ttf", "consolab.ttf", "courbd.ttf")
# Remarks on a steerpoint (what a pilot sees there).
OVER_M = 1.5 * NM            # "over" a town or airbase this close
NEAR_PLACE_M = 15 * NM       # "N nm NE of" one this close
LAKE_M = 5 * NM              # "by" a lake this close
RIVER_M = 2 * NM             # "by" a river this close
LANDMARK_M = 2 * NM          # dams, bridges, power plants
FRONT_M = 15 * NM            # "short of the front" this close to it on our side
LANDMARKS = ("DAM", "BRIDGE", "POWER_PLANT", "REFINERY")
COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
ACTION_NAME = {"ORBIT": "CAP", "CAS": "TGT", "BOMB": "TGT", "SEAD": "TGT", "DEAD": "TGT", "LAND": "LAND",
               "EXIT": "EXIT"}
ATTACKS = ("CAS", "BOMB", "SEAD", "DEAD")


@dataclass
class Context:
    """What the pages need beyond the flight."""
    state: CampaignState
    theater: Theater
    theatre: str = "Syria"                 # the DCS terrain, for coordinates
    magvar: float = 0.0
    tod_offset: float = 0.0                # campaign clock + this = mission time of day
    airbases: dict[str, dict[str, Any]] = field(default_factory=dict)   # DCS name -> the bridge's airbases entry
    navaids: dict[int, Airfield] = field(default_factory=dict)          # airdrome id -> tower and navaids
    side: Side = Side.BLUE
    geography: Geography | None = None     # borders, rivers, lakes, the sea (remarks and the map page)
    ground_m: dict[tuple[int, int], float] = field(default_factory=dict)   # ground_key(p) -> terrain elevation
    weather: dict[str, Any] | None = None  # the mission's (bridge ``query mission``): clouds, wind, QNH...
    taxi: tuple[Any, Any, list[str]] | None = None   # (TaxiNet, taxi_brief.Plan, who's in each seat): the taxi page
    intel: Any = None                      # the side's beliefs (campaign/intel.py, item 28): threats as believed
    god_view: bool = False                 # [server] god_view: the truth


def ground_key(p: Pos) -> tuple[int, int]:
    return round(p.x), round(p.y)


# ----- drawing -----

def _font(names: tuple[str, ...], size: int) -> ImageFont.ImageFont:
    for d in FONT_DIRS:
        if not d.is_dir():
            continue
        for n in names:
            hit = next(d.rglob(n), None)
            if hit is not None:
                return ImageFont.truetype(str(hit), size)
    return ImageFont.load_default(size=size)


_FONTS: dict[tuple[bool, int], Any] = {}


def font(size: int, bold: bool = False) -> Any:
    key = (bold, size)
    if key not in _FONTS:
        _FONTS[key] = _font(MONO_BOLD if bold else MONO, size)
    return _FONTS[key]


class Page:
    def __init__(self, title: str) -> None:
        self.img = Image.new("RGB", (W, H), PAPER)
        self.d = ImageDraw.Draw(self.img)
        self.d.rectangle([0, 0, W, BAND_H], fill=BAND)
        self.d.text((MARGIN, 12), title, fill=(255, 255, 255), font=font(34, True))
        self.y = BAND_H + 14

    def section(self, text: str) -> None:
        self.y += 8
        self.d.text((MARGIN, self.y), text.upper(), fill=BAND, font=font(26, True))
        self.y += 34
        self.d.line([MARGIN, self.y - 4, W - MARGIN, self.y - 4], fill=BAND, width=2)

    def line(self, text: str, size: int = 24, color: tuple[int, int, int] = INK, bold: bool = False,
             gap: int = 6) -> None:
        if self.y > H - 40:
            return
        self.d.text((MARGIN, self.y), text, fill=color, font=font(size, bold))
        self.y += size + gap

    def png(self) -> bytes:
        out = io.BytesIO()
        self.img.save(out, "PNG", optimize=True)
        return out.getvalue()


# ----- formatting -----

def ddm(lat: float, lon: float) -> str:
    """N32 10.158 E037 08.293 (degrees, decimal minutes)."""
    def one(v: float, pos: str, neg: str, width: int) -> str:
        h = pos if v >= 0 else neg
        v = abs(v)
        d = int(v)
        m = (v - d) * 60
        if round(m, 3) >= 60:
            d, m = d + 1, 0.0
        return f"{h}{d:0{width}d} {m:06.3f}"
    return f"{one(lat, 'N', 'S', 2)} {one(lon, 'E', 'W', 3)}"


def ufc_ll(lat: float, lon: float) -> tuple[str, str]:
    """As the Hornet's UFC takes a PP target (POSN, LAT/LON): hemisphere, degrees, minutes, seconds
    and hundredths, "N33 12 34.56", "E36 07 05.20"; longitude without its leading zero (lesson 23)."""
    def one(v: float, pos: str, neg: str) -> str:
        h = pos if v >= 0 else neg
        cs = round(abs(v) * 360_000)        # hundredths of a second
        d, cs = divmod(cs, 360_000)
        m, cs = divmod(cs, 6_000)
        return f"{h}{d:02d} {m:02d} {cs // 100:02d}.{cs % 100:02d}"
    return one(lat, "N", "S"), one(lon, "E", "W")


def bearing_nm(a: Pos, b: Pos, magvar: float) -> str:
    """Magnetic bearing and distance from ``a`` to ``b``: "045/12"."""
    dx, dy = b.x - a.x, b.y - a.y
    brg = (math.degrees(math.atan2(dy, dx)) - magvar) % 360
    return f"{brg:03.0f}/{math.hypot(dx, dy) / NM:.0f}"


def feet(m: float) -> str:
    return f"{m / FT:,.0f}"


def wrap(text: str, width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        if cur and len(cur) + 1 + len(word) > width:
            lines.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}".strip()
    return lines + ([cur] if cur else [])


def compass(frm: Pos, to: Pos) -> str:
    """Which way ``to`` is from ``frm``: one of 8 points (true)."""
    a = math.degrees(math.atan2(to.y - frm.y, to.x - frm.x)) % 360
    return COMPASS[int((a + 22.5) // 45) % 8]


def _seg_dist(p: Pos, a: tuple[float, float], b: tuple[float, float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0.0, min(1.0, ((p.x - a[0]) * dx + (p.y - a[1]) * dy) / (dx * dx + dy * dy or 1.0)))
    return math.hypot(p.x - a[0] - t * dx, p.y - a[1] - t * dy)


def line_dist(p: Pos, line: Ring) -> float:
    return min((_seg_dist(p, a, b) for a, b in zip(line, line[1:])), default=math.inf)


def file_stem(f: Flight) -> str:
    return "campaign_" + "".join(c if c.isalnum() else "_" for c in f.callsign.lower())


def payload_lines(loadout: str, width: int = 38, aircraft_type: str = "", own: dict[str, str] | None = None) -> list[str]:
    """What's on one jet, a few stores to a line: "2x AIM-9X, 4x AGM-88C, fuel tank". Counted from
    the loadout's pylons (campaign/payloads.py stores()); from the loadout's name if a store on them
    isn't known (its counts can be wrong). ``own``: as its lead changed it."""
    counted = payloads.stores(aircraft_type, loadout, own) if aircraft_type else None
    if counted is not None:
        return _pack([f"{n}x {name}" if n > 1 else name for name, n in counted], width)
    items = []
    for part in (x.strip() for x in loadout.split(",")):
        if not part:
            continue
        m = re.match(r"^(.+?)\s*(?:\*|\s+x\s+)\s*(\d+)$", part, re.IGNORECASE)
        name, n = (m.group(1), int(m.group(2))) if m else (part, 1)
        if "fuel" in name.lower():
            name = "fuel tank" + ("s" if n > 1 else "")
        items.append(f"{n}x {name}" if n > 1 else name)
    return _pack(items, width)


def _pack(items: list[str], width: int) -> list[str]:
    lines, cur = [], ""
    for it in items:
        nxt = f"{cur}, {it}" if cur else it
        if cur and len(nxt) > width:
            lines.append(cur + ",")
            cur = it
        else:
            cur = nxt
    return lines + ([cur] if cur else [])


def wind_from(w: dict[str, Any] | None) -> tuple[float, float] | None:
    """(where the wind comes from, degrees true; its speed, m/s) from a mission's wind entry. A
    mission stores the direction the wind blows *to* (the editor shows it +180)."""
    if not isinstance(w, dict) or not isinstance(w.get("speed"), (int, float)):
        return None
    return (float(w.get("dir") or 0.0) + 180.0) % 360, float(w["speed"])


def wind_text(w: dict[str, Any] | None, magvar: float) -> str:
    """"270/12" (from, magnetic / kt), or "calm"."""
    wf = wind_from(w)
    if wf is None:
        return "?"
    if wf[1] / KT < 2:
        return "calm"
    return f"{(wf[0] - magvar) % 360:03.0f}/{wf[1] / KT:.0f}"


def runway_ends(rw: dict[str, Any], magvar: float) -> list[tuple[str, float]]:
    """A runway's two ends: (name, magnetic heading). From what's painted on it, if that's known
    (taxi_brief.name_runways), or its name's numbers ("13-31", "04L"),
    which are magnetic; else from DCS's course (radians, the negative of the true heading)."""
    def other(tok: str) -> str:
        n = int(tok[:2].rstrip("LRC") if tok[:2].isdigit() else tok[0])
        side = {"L": "R", "R": "L", "C": "C"}.get(tok[-1], "")
        return f"{(n + 17) % 36 + 1:02d}{side}"
    toks = re.findall(r"\d{1,2}[LRC]?", str(rw.get("painted") or rw.get("name") or ""))
    toks = [f"{int(t.rstrip('LRC')):02d}{t[len(t.rstrip('LRC')):]}" for t in toks]
    if len(toks) == 1:
        toks.append(other(toks[0]))
    if toks:
        return [(t, int(re.match(r"\d+", t).group()) * 10.0 % 360) for t in toks[:2]]
    if isinstance(rw.get("course"), (int, float)):
        mag = (-math.degrees(rw["course"]) - magvar) % 360
        a = f"{round(mag / 10) % 36 or 36:02d}"
        return [(a, mag), (other(a), (mag + 180) % 360)]
    return []


def runway_in_use(ab: dict[str, Any], weather: dict[str, Any] | None, magvar: float) -> tuple[str, str] | None:
    """The runway end most into the ground wind, and the wind's components on it: ("27", "wind
    250/12: 11 kt head, 4 kt cross"). None without runways or wind."""
    wf = wind_from((weather or {}).get("wind_ground"))
    rws = [r for r in ab.get("runways") or [] if isinstance(r, dict)]
    if wf is None or not rws:
        return None
    w_mag, spd = (wf[0] - magvar) % 360, wf[1] / KT
    best = None
    for r in rws:
        for name, hdg in runway_ends(r, magvar):
            off = math.radians(w_mag - hdg)
            head, cross = spd * math.cos(off), abs(spd * math.sin(off))
            key = (-round(head, 1), -float(r.get("length") or 0))
            if best is None or key < best[0]:
                best = (key, name, head, cross)
    if best is None:
        return None
    _, name, head, cross = best
    if spd < 2:
        return name, "wind calm"
    hw = f"{head:.0f} kt head" if head >= 0 else f"{-head:.0f} kt TAIL"
    return name, f"wind {wind_text(weather.get('wind_ground'), magvar)}: {hw}, {cross:.0f} kt cross"


def weather_lines(weather: dict[str, Any] | None, magvar: float) -> list[str]:
    """The mission's weather for a kneeboard: sky, then wind aloft, then QNH."""
    if not weather:
        return []
    parts = [x for x in weather_text({k: v for k, v in weather.items() if k != "wind_ground"}).split(", ") if x]
    out = [parts[0][:1].upper() + parts[0][1:]] if parts else []
    qnh = weather.get("qnh")
    rest = parts[1:] + ([f"QNH {qnh / 25.4:.2f} ({qnh * 1.333224:.0f} hPa)"]
                        if isinstance(qnh, (int, float)) and qnh > 0 else [])
    if rest:
        out.append(", ".join(rest)[:1].upper() + ", ".join(rest)[1:])
    winds = [f"{label} {wind_text(weather.get(k), magvar)}" for k, label in
             (("wind_ground", "SFC"), ("wind_2000", "6,500'"), ("wind_8000", "26,000'")) if weather.get(k)]
    if winds:
        out.append("Wind " + ", ".join(winds))
    return out


def short_type(aircraft_type: str) -> str:
    """"FA-18C_hornet" -> "FA-18C"."""
    return {"AV8BNA": "AV-8B", "F-4E-45MC": "F-4E"}.get(aircraft_type) or aircraft_type.split("_")[0]


def labels(wps: list[Waypoint]) -> list[str]:
    """What each waypoint is: CLIMB, RV (the package's rendezvous: its ``tag``), IP, TGT, EGRESS, CAP,
    LAND, or NAV."""
    attack = [i for i, w in enumerate(wps) if w.action in ATTACKS or w.params.get("target")]   # an escort's too
    out = []
    for i, w in enumerate(wps):
        if w.params.get("tag"):
            out.append(str(w.params["tag"]))
        elif w.params.get("target") and w.action is None:
            out.append("TGT")
        elif w.action in ACTION_NAME:
            out.append(ACTION_NAME[w.action])
        elif attack and i == attack[0] - 1 and i > 0:
            out.append("IP")
        elif attack and i == attack[-1] + 1:
            out.append("EGRESS")
        elif i == 0:
            out.append("CLIMB")
        else:
            out.append("NAV")
    return out


def steerpoint_names(wps: list[Waypoint]) -> list[str]:
    """Each waypoint's name in the jet, as the kneeboard's route page names it (``labels``): IP,
    TGT, EGRESS, CLIMB, CAP, LAND...; a waypoint only for the route (NAV) keeps its number, WP<n>."""
    return [f"WP{i}" if tag == "NAV" else tag for i, tag in enumerate(labels(wps), 1)]


# ----- the pages -----

class Kneeboard:
    def __init__(self, ctx: Context) -> None:
        self.c = ctx
        self.pic = Picture(ctx.state, ctx.theater, ctx.side, magvar=ctx.magvar, tod_offset=ctx.tod_offset,
                           intel=ctx.intel, god_view=ctx.god_view)
        self.pic.build()   # the air defence, as the side believes it
        st, th = ctx.state, ctx.theater
        self.own = [th.objectives[o].pos for o, s in st.objectives.items() if s.owner is ctx.side and o in th.objectives]
        self.foe = [th.objectives[o].pos for o, s in st.objectives.items()
                    if s.owner not in (ctx.side, None) and o in th.objectives]
        self._terrain: Territory | None = None

    @property
    def terrain(self) -> Territory:
        if self._terrain is None:
            self._terrain = territory(self.own, self.foe)
        return self._terrain

    def front_offset(self, p: Pos) -> float:
        """Roughly how far ``p`` is from the front: positive on our side, negative past it (half
        the difference of the distances to the nearest objective each side holds, as the briefing room's
        territory is drawn)."""
        if not self.own or not self.foe:
            return math.inf
        d_own = min(math.hypot(q.x - p.x, q.y - p.y) for q in self.own)
        d_foe = min(math.hypot(q.x - p.x, q.y - p.y) for q in self.foe)
        return (d_foe - d_own) / 2

    def remarks(self, p: Pos, prev_country: str | None = None) -> tuple[list[str], str | None]:
        """What a pilot sees at ``p``: where it is from the nearest town or airbase, water, a border
        crossed (from ``prev_country``), the front, a landmark. Returns (remarks, the country at p)."""
        out: list[str] = []
        th = self.c.theater
        places = [o for o in th.objectives.values() if o.type in (ObjectiveType.CITY, ObjectiveType.AIRBASE)]
        o = min(places, key=lambda o: math.hypot(o.pos.x - p.x, o.pos.y - p.y), default=None)
        if o is not None:
            d = math.hypot(o.pos.x - p.x, o.pos.y - p.y)
            kind = " airbase" if o.type is ObjectiveType.AIRBASE and "air" not in o.name.lower() else ""
            if d <= OVER_M:
                out.append(f"over {o.name}{kind}")
            elif d <= NEAR_PLACE_M:
                out.append(f"{d / NM:.0f} nm {compass(o.pos, p)} of {o.name}{kind}")
        g = self.c.geography
        country = None
        if g is not None:
            lake = next((lk for lk in g.lakes if lk.contains(p)), None)
            if lake is not None:
                out.append(f"over the {lake.name}" if lake.name.lower().startswith(("sea", "dead")) else f"over lake {lake.name}")
            else:
                near = min(((min(line_dist(p, ring) for poly in lk.polygons for ring in poly[:1]), lk) for lk in g.lakes),
                           key=lambda t: t[0], default=None)
                if near is not None and near[0] <= LAKE_M:
                    out.append(f"by the {near[1].name}" if near[1].name.lower().startswith(("sea", "dead"))
                               else f"by lake {near[1].name}")
                elif g.is_water(p):
                    out.append("over the sea")
            river = min(((min(line_dist(p, ln) for ln in lines), name) for name, lines in g.rivers.items()),
                        default=None)
            if river is not None and river[0] <= RIVER_M:
                out.append(f"by the {river[1]} river")
            country = g.country_at(p)
            if country and prev_country and country != prev_country:
                out.append(f"enters {country}")
        f = self.front_offset(p)
        if f < -NM:
            out.append(f"{-f / NM:.0f} nm past the front")
        elif f < FRONT_M:
            out.append("at the front" if f < NM else f"{f / NM:.0f} nm short of the front")
        mark = min((o for o in th.objectives.values() if o.type.name in LANDMARKS),
                   key=lambda o: math.hypot(o.pos.x - p.x, o.pos.y - p.y), default=None)
        if mark is not None and math.hypot(mark.pos.x - p.x, mark.pos.y - p.y) <= LANDMARK_M \
                and sum(ch.isdigit() for ch in mark.name) < 4:   # not an unnamed one ("Bridge 95887337")
            out.append(f"by {mark.name}")
        return out, country

    def tod(self, t: float) -> str:
        return hhmm(t + self.c.tod_offset)

    def place(self, p: Pos) -> str:
        """The nearest town or airbase within PLACE_M (what a pilot finds on a map), else the picture's."""
        best = min((o for o in self.c.theater.objectives.values() if o.type in (ObjectiveType.CITY, ObjectiveType.AIRBASE)),
                   key=lambda o: math.hypot(o.pos.x - p.x, o.pos.y - p.y), default=None)
        if best is not None and math.hypot(best.pos.x - p.x, best.pos.y - p.y) <= PLACE_M:
            return best.name
        return self.pic.near(p)

    def ll(self, p: Pos) -> str:
        try:
            return ddm(*geo.xy_to_ll(self.c.theatre, p))
        except KeyError:
            return ""

    def pages(self, f: Flight, aircraft_type: str) -> dict[str, bytes]:
        """``KNEEBOARD/<type>/IMAGES/<name>.png`` -> the page, for the flight's pages, in order."""
        from .kneeboard_map import map_page
        base = f"KNEEBOARD/{aircraft_type}/IMAGES/{file_stem(f)}"
        made = [("package", self.package(f))]
        if self.c.taxi is not None:
            from .taxi_brief import page as taxi_page
            made.append(("taxi", taxi_page(*self.c.taxi)))
        made.append(("comms", self.comms(f)))
        made += [("map", map_page(self, f)), ("route", self.route(f)), ("target", self.target(f))]
        if self.gps_aims(f):
            made.append(("gps", self.gps(f)))
        made += [("airfields", self.airfields(f)), ("support", self.support_page(f))]
        return {f"{base}_{i}_{name}.png": data for i, (name, data) in enumerate(made, 1)}

    def support(self, f: Flight) -> list[Station]:
        """Our AWACS and tankers on station at some time while the flight is out (take-off to landing)."""
        plan = self.pic._plan(f)
        end = plan[-1][1] if plan else f.takeoff_time
        return stations(self.c.state, self.c.side, f.takeoff_time, end)

    def my_tanker(self, f: Flight) -> Station | None:
        """The tanker the planner counted on for the flight's range (Flight.tanker), if still up."""
        g = self.c.state.flights.get(f.tanker) if f.tanker else None
        s = station_of(self.c.state, g) if g is not None else None
        return s if s is not None and g in support_flights(self.c.state, self.c.side) else None

    def support_page(self, f: Flight) -> bytes:
        """AWACS and tankers: callsign, radio and TACAN, the track (from the base and the route, its
        altitude) and the time on station; the tanker the flight was planned with first among them."""
        st = self.c.state
        sq = st.squadrons[f.squadron_id]
        pg = Page("SUPPORT")
        plan = self.pic._plan(f)
        end = plan[-1][1] if plan else f.takeoff_time
        pg.line(f"Your flight: {self.tod(f.takeoff_time)} to {self.tod(end)}", 24, FAINT)
        mine = self.my_tanker(f)
        if mine is not None:
            pg.line(f"Your tanker: {mine.flight.callsign}, {mine.radio()}", 26, RED, bold=True)
        shown = self.support(f)
        if not shown:
            pg.section("None")
            pg.line("No AWACS or tankers on station while you're out.", 22)
            return pg.png()
        home = self.c.theater.objectives.get(sq.base_id)
        want = RECEIVER_KIND.get(sq.aircraft_type)
        steer = [(i, p) for i, (p, _, w) in enumerate(plan[1:], 1) if w is not None and w.action != "LAND"]
        for s in shown:
            g = s.flight
            pg.section(f"{g.callsign}  {s.short}" + ("  (yours)" if mine is not None and g is mine.flight else ""))
            pg.line(f"{short_type(s.aircraft_type)}  {s.radio()}", 26, bold=True)
            if s.mission == "TANKER" and s.kind:
                fits = s.kind == want
                pg.line(f"{s.kind.capitalize()}: " + ("fits your jets" if fits else "not for your jets"), 22,
                        INK if fits else FAINT)
            where = f"Track near {self.place(s.center)}, {s.flight_level()}"
            pg.line(where, 22)
            if home is not None:
                a, b = bearing_nm(home.pos, s.a, self.c.magvar), bearing_nm(home.pos, s.b, self.c.magvar)
                pg.line(f"  {a.replace('/', 'M ')} nm to {b.replace('/', 'M ')} nm from {home.name}", 21, FAINT)
            if steer:
                i, p = min(steer, key=lambda ip: math.hypot(ip[1].x - s.center.x, ip[1].y - s.center.y))
                pg.line(f"  {bearing_nm(p, s.center, self.c.magvar).replace('/', 'M ')} nm from your steerpoint {i}",
                        21, FAINT)
            pg.line(f"On station {self.tod(s.t0)} to {self.tod(s.t1)}", 22)
            if s.mission == "AWACS":
                esc = s.escorts_between(f.takeoff_time, end)
                text = "Escort: " + (", ".join(f"{e.text()} {self.tod(e.t0)}-{self.tod(e.t1)}" for e in esc)
                                     if esc else "none planned")
                for chunk in wrap(text, 56):
                    pg.line(chunk, 21, INK if esc else FAINT, gap=3)
        return pg.png()

    def others(self, f: Flight) -> list[Flight]:
        """The package's other flights."""
        st = self.c.state
        pkg = st.packages.get(f.package_id)
        return [st.flights[fid] for fid in (pkg.flight_ids if pkg else []) if fid != f.id and fid in st.flights]

    def ground(self, p: Pos) -> float | None:
        """Terrain elevation at ``p``, if the mission gave it (Context.ground_m)."""
        return self.c.ground_m.get(ground_key(p))

    def ground_points(self, f: Flight) -> list[Pos]:
        """Where the pages want the terrain's elevation: the flight's attack steerpoints and target."""
        pts = [w.pos for w in f.waypoints if w.action in ATTACKS]
        tgt = self.pic.own_target(f, self.c.state.packages.get(f.package_id))
        return pts + ([tgt[0]] if tgt else []) + [p for *_, p in self.gps_aims(f)]

    def gps_aims(self, f: Flight) -> list[tuple[int, int, str, Pos]]:
        """A player Hornet's JSOWs and JDAMs: (jet, station, aim, where) for each station carrying one. A
        mission can't preload their pre-planned targets (DCS 2.9.31: nothing fills the editor's
        ``dataCartridge.PP``, the cartridge's GPS waypoints only go to the jet's waypoints), so the
        pilot types them in from this page. A SEAD flight's stations go one to each of the site's
        radars where they stand in DCS (ground_spawn), a DEAD flight's to its radars, then its launchers; any
        other attack's all go to its target. Jet 2 carries on down the list where jet 1 stops (an SA-6's
        radar and 4 launchers take 5 of a pair's 8 JSOWs, then the radar and launchers again)."""
        sq = self.c.state.squadrons.get(f.squadron_id)
        if sq is None or sq.aircraft_type != "FA-18C_hornet":
            return []
        stations = payloads.gps_stations(sq.aircraft_type, f.loadout, f.pylons)
        tgt = self.pic.own_target(f, self.c.state.packages.get(f.package_id)) if stations else None
        if tgt is None:
            return []
        pos, what = tgt
        aims: list[tuple[str, Pos]] = []
        site = None
        if f.mission in ("SEAD", "DEAD"):    # own_target's site: the waypoint's, else the SAM site there
            units = self.c.state.ground_units
            wp = next((w for w in f.waypoints if w.params.get("site")), None)
            site = units.get(str(wp.params["site"])) if wp else None
            if site is None or (site.pos.x, site.pos.y) != (pos.x, pos.y):
                site = next((u for u in units.values() if u.role is GroundRole.SAM
                             and (u.pos.x, u.pos.y) == (pos.x, pos.y)), None)
        if site is not None:
            radars = set(SAM_RADARS.get(sam_class(site.composition) or "", ()))
            units = build_ground_spawn(site).data["group"]["units"]
            kinds = ((radars, "radar"), (set(SAM_LAUNCHERS), "launcher"))
            if f.mission == "SEAD":
                kinds = tuple(({t}, "radar") for t in radar_types(site.composition))
            for kind, word in kinds:
                aims += [(word, Pos(u["x"], u["y"])) for u in units if u["type"] in kind]
        if not aims:
            aims = [(what or f.mission, pos)]
        jets = max(1, f.aircraft) if len(aims) > len(stations) else 1
        return [(j, st, *aims[(j * len(stations) + i) % len(aims)])
                for j in range(jets) for i, st in enumerate(stations)]

    def gps(self, f: Flight) -> bytes:
        """The JSOW/JDAM page: each station's PP1 in the form the UFC takes it (see gps_aims)."""
        pg = Page("GPS WEAPONS")
        aims = self.gps_aims(f)
        tgt = self.pic.own_target(f, self.c.state.packages.get(f.package_id))
        pg.section("Pre-planned (PP1 on each station)")
        if tgt:
            pg.line(tgt[1] or f.mission, 24, bold=True)
        each = all(j == 0 for j, *_ in aims)
        for j, st, what, p in aims:
            if (j, st) == (j, min(s for k, s, *_ in aims if k == j)):   # a jet's first station: its heading
                pg.line(("Each jet" if each else ("Lead" if j == 0 else f"#{j + 1}")), 22, bold=True, gap=2)
                pg.line(f"{'STA':<4}{'AIM':<10}{'LAT':<13}{'LON':<13}{'ELEV FT':>7}", 21, FAINT)
            try:
                lat, lon = ufc_ll(*geo.xy_to_ll(self.c.theatre, p))
            except KeyError:
                lat = lon = "?"
            gnd = self.ground(p)
            pg.line(f"{st:<4}{what[:9]:<10}{lat:<13}{lon:<13}{feet(gnd) if gnd is not None else '?':>7}", 21)
        pg.line("On the stores page: MSN, PP1,", 21, FAINT, gap=2)
        pg.line("TGT UFC: POSN LAT, LON; ELEV FEET. STEP to the next.", 21, FAINT, gap=2)
        tgt_wp = next((i for i, w in enumerate(f.waypoints, 1) if w.action in ATTACKS), None)
        if tgt_wp is not None:
            pg.section("Or target of opportunity")
            pg.line(f"TOO, WPDSG on waypoint {tgt_wp} (TGT): all on the", 21, FAINT, gap=2)
            pg.line("site's middle.", 21, FAINT)
        return pg.png()

    def route(self, f: Flight) -> bytes:
        plan = self.pic._plan(f)
        pg = Page("ROUTE")
        pg.line(f"Take-off {self.tod(f.takeoff_time)} from {self.base_name(f)}", 26, bold=True)
        pg.section("Steerpoints")
        pg.line(f"{'#':>2} {'WHAT':<7}{'BRG/NM':>8}{'ALT FT':>8}{'TIME':>7}", 24, FAINT)
        tags = labels([w for _, _, w in plan[1:] if w is not None])
        total = 0.0
        country = self.c.geography.country_at(plan[0][0]) if self.c.geography is not None and plan else None
        for i, ((p, t, w), tag) in enumerate(zip(plan[1:], tags), 1):
            prev = plan[i - 1][0]
            total += math.hypot(p.x - prev.x, p.y - prev.y)
            if w is not None and w.action in ATTACKS:   # a target on the ground: its elevation
                gnd = self.ground(p)
                alt = "GND" if gnd is None else feet(gnd)
            else:
                alt = "-" if w is None or w.action == "LAND" or not w.alt_m else feet(w.alt_m)
            extra = ""
            if w is not None and w.action == "ORBIT":
                extra = f"  {float(w.params.get('duration_s', 0)) / 60:.0f} min"
            elif w is not None and "push" in w.params:
                extra = f"  hold {feet(w.alt_m)} ft, PUSH {self.tod(float(w.params['push']))}"
            pg.line(f"{i:>2} {tag:<7}{bearing_nm(prev, p, self.c.magvar):>8}{alt:>8}{self.tod(t):>7}", 24,
                    bold=tag in ("TGT", "CAP"))
            pg.line(f"   {self.ll(p)}{extra}", 21, RED if "PUSH" in extra else FAINT, gap=2)
            notes, country = self.remarks(p, country)
            if tag == "LAND":
                notes = [n for n in notes if not n.startswith("over ")]   # it's the base
            for chunk in wrap("; ".join(notes[:3]), 50):
                pg.line(f"   {chunk}", 21, BAND, gap=2)
            pg.y += 6
        if plan:
            pg.section("Totals")
            pg.line(f"{total / NM:.0f} nm, about {(plan[-1][1] - plan[0][1]) / 60:.0f} min "
                    f"(home {self.tod(plan[-1][1])})", 24)
        return pg.png()

    def times(self, f: Flight) -> dict[str, float]:
        """The flight's IP, target (or station) and egress times, as the route page labels them; its push from the RV."""
        plan = self.pic._plan(f)[1:]
        out: dict[str, float] = {}
        for _, t, w in plan:
            if w is not None and "push" in w.params:
                out["PUSH"] = float(w.params["push"])
            if w is not None and w.action == "ORBIT":
                return {"CAP": t, "OFF": t + float(w.params.get("duration_s", 0) or 0)}
        # An attack, or an escort's steerpoint at its target; the ones either side are IP and egress.
        i = next((i for i, (_, _, w) in enumerate(plan) if w is not None
                  and (w.action in ATTACKS or w.params.get("target"))), None)
        if i is None:
            return out
        if i > 0:
            out["IP"] = plan[i - 1][1]
        out["TGT"] = plan[i][1]
        if i + 1 < len(plan) and (plan[i + 1][2] is None or plan[i + 1][2].action != "LAND"):
            out["EGRESS"] = plan[i + 1][1]
        return out

    def target(self, f: Flight) -> bytes:
        st = self.c.state
        pkg = st.packages.get(f.package_id)
        pg = Page("TARGET & THREATS")
        plan = self.pic._plan(f)
        tgt = self.pic.own_target(f, pkg)
        tot = next((t for _, t, w in plan if w is not None and w.action in ATTACKS + ("ORBIT",)), None)
        pg.section("Target")
        if tgt is None:
            station = next((w for w in f.waypoints if w.action == "ORBIT"), None)
            where = station.pos if station else None
            pg.line(f"{f.mission}" + (f" station near {self.pic.near(where)}" if where and self.pic.near(where) else ""),
                    22, bold=True)
            if where:
                pg.line(self.ll(where), 24)
        else:
            pos, what = tgt
            pg.line(what or f.mission, 26, bold=True)
            o = self.c.theater.objectives.get(st.target_id(f))
            if o is not None and o.type is ObjectiveType.DEPOT:   # item 44
                pg.line("Supply depot: fuel, ammunition and trucks for the army round it", 22, FAINT)
            elif o is not None and o.type is ObjectiveType.BRIDGE:   # item 15
                pg.line("Drop a span: the enemy's road over it is cut until it's repaired (about 2 days)", 22, FAINT)
            pg.line(self.ll(pos), 24)
            near = self.place(pos)
            gnd = self.ground(pos)
            more = ", ".join(x for x in (f"near {near}" if near and near not in what else "",
                                         f"elevation {feet(gnd)} ft" if gnd is not None else "") if x)
            if more:
                pg.line(more, 24, FAINT)
        if tot is not None:
            pg.line(f"{'On station' if tgt is None else 'Time on target'} {self.tod(tot)}", 26, bold=True)
        if part := self.pic.goal_part(f):
            for row in wrap(part, 52):
                pg.line(row, 22, FAINT)
        if st.target_id(f):   # item 28: what the side knows of a target it struck
            for x in self.pic.bda_lines(st.target_id(f)):
                for row in wrap(x, 52):
                    pg.line(row, 22, RED if "unknown" in x else INK)
        pg.section("Air defence on the route")
        route = [p for p, _, _ in plan]
        here = tgt[0] if tgt else (route[len(route) // 2] if route else None)
        # Grouped by system and place ("SA-13 x3"), the long range ones first, then by distance.
        groups: dict[tuple[str, str], list[Any]] = {}
        for u, name, rng, _icon in self.pic.enemy_ad:
            if route and _dist_to_route(u.pos, route) <= rng + ROUTE_MARGIN_M:
                groups.setdefault((name, self.place(u.pos)), []).append((u, rng))
        rows = []
        for (name, near), units in groups.items():
            rng = max(r for _, r in units)
            u = min(units, key=lambda ur: math.hypot(ur[0].pos.x - here.x, ur[0].pos.y - here.y))[0] if here else units[0][0]
            far = math.hypot(u.pos.x - here.x, u.pos.y - here.y) if here else 0.0
            rows.append((rng < LONG_SAM_NM * NM, far, name + (f" x{len(units)}" if len(units) > 1 else ""), rng, u, near))
        rows.sort(key=lambda r: r[:2])
        if not rows:
            pg.line("None known", 24, FAINT)
        else:
            pg.line(f"{'SYSTEM':<10}{'RANGE':>6}  {'FROM ' + ('TGT' if tgt else 'MID'):<9}NEAR", 21, FAINT)
            for _, _, name, rng, u, near in rows[:MAX_THREATS]:
                where = bearing_nm(here, u.pos, self.c.magvar) if here else ""
                pg.line(f"{name[:9]:<10}{rng / NM:>4.0f}nm  {where:<9}{near[:14]}", 24,
                        RED if rng >= LONG_SAM_NM * NM else INK)
            if len(rows) > MAX_THREATS:
                pg.line(f"... and {len(rows) - MAX_THREATS} more groups, shorter range", 21, FAINT)
        if low := low_text(low_places(st, self.c.theater, self.c.side, route), 2):   # flak and MANPADS at the front
            for row in wrap(low, 52):
                pg.line(row, 22)
        self.enemy_air(pg, f, plan, here, tgt is not None)
        return pg.png()

    def enemy_air(self, pg: Page, f: Flight, plan: list[tuple[Pos, float, Waypoint | None]], here: Pos | None,
                  at_target: bool) -> None:
        pg.section("Enemy air")
        expected, likely = self.air_threats(plan, here)
        if not expected and not likely:
            pg.line("None known", 24, FAINT)
            return
        if expected:
            pg.line("Expected near the route", 21, FAINT)
            for text in expected[:MAX_AIR]:
                for k, chunk in enumerate(wrap(text, 49)):
                    pg.line(("" if k == 0 else "  ") + chunk, 24, RED if k == 0 else INK, gap=2 if k == 0 else 6)
        if likely:
            pg.line(f"{'TYPE':<11}{'BASE':<14}{'FROM ' + ('TGT' if at_target else 'MID'):>8}  READY", 21, FAINT)
            for text in likely[:MAX_AIR]:
                pg.line(text, 24)

    def air_threats(self, plan: list[tuple[Pos, float, Waypoint | None]], here: Pos | None) -> tuple[list[str], list[str]]:
        """The enemy's fighters: those planned or flying near the route while the flight is on it
        (expected), and the squadrons based within reach of it (they could come up, or not); the
        nearest first."""
        st, side = self.c.state, self.c.side
        route = [p for p, _, _ in plan]
        if not route:
            return [], []
        t0, t1 = plan[0][1], plan[-1][1]
        expected: list[tuple[float, str]] = []
        for g in st.flights.values():
            sq = st.squadrons.get(g.squadron_id)
            if sq is None or sq.side is side or g.mission not in FIGHTER_MISSIONS or g.aircraft <= 0 \
                    or g.state in (FlightState.LANDED, FlightState.LOST):
                continue
            gp = self.pic._plan(g)
            if not gp:
                continue
            station = next(((p, t, w) for p, t, w in gp if w is not None and w.action == "ORBIT"), None)
            if station is not None:
                where, s0 = station[0], station[1]
                s1 = s0 + float(station[2].params.get("duration_s", 0) or 0)
            else:
                pts = [p for p, _, _ in gp[1:]] or [gp[0][0]]
                where, s0, s1 = min(pts, key=lambda p: _dist_to_route(p, route)), gp[0][1], gp[-1][1]
            if g.state is not FlightState.PLANNED and g.pos is not None:
                where, s0 = g.pos, min(s0, st.clock)
            d = _dist_to_route(where, route)
            if s1 < t0 or s0 > t1 or d > EXPECTED_AIR_M:
                continue
            kind = "CAP" if station is not None else g.mission
            near = self.place(where)
            expected.append((d, f"{kind} {g.aircraft}x {short_type(sq.aircraft_type)}"
                                f"{' near ' + near if near else ''} {self.tod(max(s0, t0))}-{self.tod(s1)}"))
        likely: list[tuple[float, str]] = []
        for sq in st.squadrons.values():
            o = self.c.theater.objectives.get(sq.base_id)
            os_ = st.objectives.get(sq.base_id)
            if sq.side is side or "CAP" not in sq.roles or sq.aircraft_ready <= 0 or o is None \
                    or os_ is None or os_.owner is side:
                continue
            d = _dist_to_route(o.pos, route)
            if d > LIKELY_AIR_M:
                continue
            where = bearing_nm(here, o.pos, self.c.magvar) if here else ""
            likely.append((d, f"{short_type(sq.aircraft_type)[:10]:<11}{o.name[:13]:<14}{where:>8}  {about(sq.aircraft_ready)}"))
        return [t for _, t in sorted(expected)], [t for _, t in sorted(likely)]

    def package(self, f: Flight) -> bytes:
        """Every flight of the package, this one first with its payload: when it takes off, and when
        it's at its IP, target (or station) and egress, so the pilots see where and when they meet."""
        st = self.c.state
        pg = Page("PACKAGE")
        pkg = st.packages.get(f.package_id)
        if pkg is not None:
            main = self.pic.target_name(pkg.target_id)
            if main:
                pg.line(f"Target: {main}", 26, bold=True)
            if pkg.freq_mhz:
                pg.line(f"Package {comms.mhz_text(pkg.freq_mhz)}", 24, bold=True)
        wx = weather_lines(self.c.weather, self.c.magvar)
        if wx:
            pg.section("Weather")
            for ln in wx:
                for chunk in wrap(ln, 52):
                    pg.line(chunk, 22, gap=4)
        for g in [f] + sorted(self.others(f), key=lambda g: self.times(g).get("TGT", self.times(g).get("CAP", g.takeoff_time))):
            gsq = st.squadrons[g.squadron_id]
            mine = g is f
            pg.section(f"{g.callsign} {g.mission}" + (f"  {comms.mhz_text(g.freq_mhz)}" if g.freq_mhz else "")
                       + (" (you)" if mine else ""))
            base = self.c.theater.objectives.get(gsq.base_id)
            pg.line(f"{g.aircraft}x {short_type(gsq.aircraft_type)}, take-off {self.tod(g.takeoff_time)} "
                    f"from {base.name if base else gsq.base_id}", 22)
            if mine:
                rw = self.runway(gsq.base_id)
                if rw:
                    pg.line(f"Expect runway {rw[0]}", 22, bold=True, gap=2)
                    pg.line(f"  {rw[1]}", 21, FAINT)
            ts = self.times(g)
            when = [f"{k} {self.tod(ts[k])}" for k in ("PUSH", "IP", "TGT", "CAP", "OFF", "EGRESS") if k in ts]
            if when:
                pg.line("  ".join(when), 24, RED if mine else INK, bold=True)
            rv = next((w for w in g.waypoints if "push" in w.params), None)   # they're stacked in the hold
            if rv is not None and mine:
                pg.line(f"Hold at the RV at {feet(rv.alt_m)} ft until the push", 22, RED, bold=True, gap=2)
            own = self.pic.own_target(g, pkg)
            about = [own[1]] if own is not None and own[1] else []
            if rv is not None and not mine:
                about.append(f"holds at {feet(rv.alt_m)} ft")
            if about:
                pg.line("; ".join(about), 21, FAINT)
            if mine:
                tk = self.my_tanker(g)
                if tk is not None:
                    pg.line(f"Tanker: {tk.flight.callsign} {tk.radio()}, {tk.flight_level()}, "
                            f"near {self.place(tk.center)}", 22, bold=True, gap=2)
                stores = payload_lines(g.loadout, aircraft_type=gsq.aircraft_type, own=g.pylons)
                pg.line("Each jet: " + (stores[0] if stores else "clean"), 22, bold=True, gap=2)
                for more in stores[1:]:
                    pg.line("          " + more, 22, bold=True, gap=2)
                pg.y += 4
            elif "CAP" in ts:
                station = next((w for w in g.waypoints if w.action == "ORBIT"), None)
                near = self.place(station.pos) if station else ""
                if near:
                    pg.line(f"station near {near}", 21, FAINT)
        return pg.png()

    def comms(self, f: Flight) -> bytes:
        """The flight's radio channels as its jets have them (campaign/comms.py), and every other
        flight of the package's frequency."""
        st = self.c.state
        pg = Page("COMMS")
        pre = comms.flight_presets(st, self.c.theater, f, self.c.navaids, self.c.airbases)
        split = any(p.radio == 2 for p in pre)
        for radio in (1, 2) if split else (1,):
            pg.section({1: "COMM 1 presets (UHF, AM)", 2: "COMM 2 presets (VHF, AM)"}[radio] if split else "Presets (UHF, AM)")
            if not pre:
                pg.line("None given", 22, FAINT)
            for p in (p for p in pre if p.radio == radio):
                mine = p.name in ("FLIGHT", "PACKAGE")
                pg.line(f"{p.channel:>2}  {comms.mhz_text(p.mhz)}  {p.who}", 26 if mine else 24,
                        RED if p.name == "FLIGHT" else INK, bold=mine)
        if not split and len(pre) > 1 and pre[1].name == "PACKAGE" and \
                sum(r["uhf"] for r in comms.jet_radios(st.squadrons[f.squadron_id].aircraft_type)) > 1:
            pg.line("The second UHF radio has the package on 1 too", 20, FAINT)
        others = [g for g in self.others(f) if g.freq_mhz]
        if others:
            pg.section("The package's flights")
            for g in sorted(others, key=lambda g: g.callsign):
                pg.line(f"{comms.mhz_text(g.freq_mhz)}  {g.callsign} {g.mission}", 24)
        pg.section("Guard")
        pg.line(f"{comms.mhz_text(comms.GUARD_MHZ)}", 24)
        return pg.png()

    def runway(self, oid: str) -> tuple[str, str] | None:
        """The runway expected in use at an airbase (by the ground wind), and the wind on it."""
        o = self.c.theater.objectives.get(oid)
        ab = self.c.airbases.get(o.dcs_airbase if o and o.dcs_airbase else oid) or {}
        return runway_in_use(ab, self.c.weather, self.c.magvar)

    def base_name(self, f: Flight) -> str:
        sq = self.c.state.squadrons[f.squadron_id]
        o = self.c.theater.objectives.get(sq.base_id)
        return o.name if o else sq.base_id

    def airfields(self, f: Flight) -> bytes:
        st, th = self.c.state, self.c.theater
        sq = st.squadrons[f.squadron_id]
        land = next((w.params.get("base") for w in f.waypoints if w.action == "LAND"), None) or sq.base_id
        pg = Page("AIRFIELDS")
        shown = [("Departure", sq.base_id)]
        if land != sq.base_id:
            shown.append(("Landing", land))
        div = self.divert(land, {sq.base_id, land})
        if div:
            shown.append(("Divert", div))
        for role, oid in shown:
            o = th.objectives.get(oid)
            pg.section(f"{role}: {o.name if o else oid}")
            self.airfield_lines(pg, o.dcs_airbase if o and o.dcs_airbase else oid, o.pos if o else None,
                                th.objectives[land].pos if role == "Divert" and land in th.objectives else None)
        return pg.png()

    def divert(self, land: str, skip: set[str]) -> str | None:
        """The nearest other airbase our side holds that DCS has with a runway."""
        th, st = self.c.theater, self.c.state
        if land not in th.objectives:
            return None
        here = th.objectives[land].pos
        best = None
        for oid, o in th.objectives.items():
            if oid in skip or o.type is not ObjectiveType.AIRBASE or not o.dcs_airbase:
                continue
            os_ = st.objectives.get(oid)
            ab = self.c.airbases.get(o.dcs_airbase)
            if os_ is None or os_.owner is not self.c.side or (ab is not None and not ab.get("runways")):
                continue
            d = math.hypot(o.pos.x - here.x, o.pos.y - here.y)
            if best is None or d < best[0]:
                best = (d, oid)
        return best[1] if best else None

    def airfield_lines(self, pg: Page, dcs_name: str, pos: Pos | None, from_pos: Pos | None) -> None:
        ab = self.c.airbases.get(dcs_name) or {}
        if from_pos is not None and pos is not None:
            pg.line(f"{bearing_nm(from_pos, pos, self.c.magvar).replace('/', 'M ')} nm from landing", 24, FAINT)
        if "alt" in ab:
            pg.line(f"Elevation {feet(float(ab['alt']))} ft", 24)
        rws = [r for r in ab.get("runways") or [] if isinstance(r, dict)]
        if rws:
            pg.line("Runways " + ", ".join(f"{r.get('name') or '?'} ({feet(float(r.get('length') or 0))} ft)"
                                           for r in rws), 24)
        info = self.c.navaids.get(int(ab["id"])) if "id" in ab else navaids.by_name(self.c.navaids, dcs_name)
        if info is not None:
            radios = [f"{v:.3f}" for v in (info.uhf_mhz, info.vhf_mhz) if v]
            if radios:
                pg.line("Tower " + " / ".join(radios), 24, bold=True)
            for n in info.navaids:
                if n.kind in ("TACAN", "VORTAC") and n.channel:
                    pg.line(" ".join(x for x in (f"{n.kind} {n.channel}X", n.ident, f" VOR {n.freq_mhz:.2f}" if n.kind == "VORTAC" else "") if x), 24)
                elif n.kind in ("VOR", "VOR/DME") and n.freq_mhz:
                    pg.line(" ".join(x for x in (f"{n.kind} {n.freq_mhz:.2f}", n.ident) if x), 24)
                elif n.kind == "ILS" and n.freq_mhz:
                    crs = f"  course {(n.course - self.c.magvar) % 360:03.0f}" if n.course is not None else ""
                    pg.line(" ".join(x for x in (f"ILS {n.freq_mhz:.2f}", n.ident) if x) + crs, 24)
                elif n.kind == "NDB" and n.freq_mhz:
                    pg.line(" ".join(x for x in (f"NDB {n.freq_mhz * 1000:.0f} kHz", n.ident) if x), 24)
        if not ab and info is None:
            pg.line("No details (not in DCS)", 24, FAINT)
