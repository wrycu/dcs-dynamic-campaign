"""Target photos from DCS itself: the darkroom (backlog item 50; proof P17, Run 77).

When a lead commits a strike, BAI, SEAD or DEAD flight (campaign/session.py), and the host's DCS
renders (a server hosted from DCS, its client script version 37 or later), the session mission is
built as usual, and then, before it loads:

1. **The target.** Where the flight attacks (the war map's ``own_target``), its run-in (the leg into
   the attack steerpoint) and its time on target. A ground formation's vehicles are laid out as the
   spawner will put them (``build_ground_spawn``: seeded, so the same spots); a strike's target is
   the aim point among the terrain's own buildings.
2. **The darkroom mission** (``campaign-darkroom.miz``): the session's template and sides, at the
   time on target with the campaign's weather then, the target's vehicles placed in it, labels off.
   It has no campaign bridge, so the war doesn't take it for a campaign mission: it holds still.
3. **The pictures.** The Hooks load it; once loaded, the host's client script (``campaignPhoto``)
   puts the free camera at each shot and takes DCS's own screenshot (Run 77: the camera holds where
   it's put). The shots: straight down with the run-in up, and on the run-in, 1 nm out.
4. **The drawing.** The camera is known (where, which way) and so is its field of view (80 degrees
   across after a zoom reset, Run 77), so each vehicle, its number, the run-in, north and a scale
   are drawn where they are in the picture. One kneeboard page per flight, after its target page.
5. The session mission gets the page and loads, as for any commit.

Anything that goes wrong (no host that renders, the slot screen never goes, no screenshot) only
costs the page: the session mission loads all the same. The host's slot screen has to go for the
camera to show: the script tries to leave it as a spectator; if it can't, the server asks the
host (chat) to pick Spectators.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageDraw

from .bridge import BridgeError
from .catalog import COUNTRY_FOR_SIDE
from .ground_spawn import build_ground_spawn
from .model import Flight, Pos, Side
from .warmap import Picture

if TYPE_CHECKING:
    from .server import Engine
    from .session import Session

log = logging.getLogger("campaign")

MISSIONS = ("STRIKE", "BAI", "SEAD", "DEAD")   # flights with a known target to photograph
CLIENT_VERSION = 37        # the client script's campaignPhoto
HOST_ID = 1                # the host of a server hosted from DCS (net.get_my_player_id there)
DARKROOM_FILE = "campaign-darkroom.miz"
NM, FT = 1852.0, 0.3048
OVERHEAD_M = 600.0         # straight down from this high above the target (about 0.55 nm across, cropped)
RUNIN_NM, RUNIN_FT = 1.0, 1000.0   # on the run-in: this far out and this high above the target
LOAD_WAIT_S = 240.0        # the darkroom mission loading
PHOTO_WAIT_S = 240.0       # the pictures, once it's loaded (the slot screen can take a while)
COUNTRY_NAMES = {Side.BLUE: "CJTF Blue", Side.RED: "CJTF Red"}

# The page: two pictures, each this big, with a legend under them.
PIC_W, PIC_H = 712, 384
INK, PAPER, BAND = (25, 25, 30), (246, 243, 233), (32, 52, 88)
P_RED, P_YELLOW, P_WHITE = (255, 60, 50), (255, 215, 50), (255, 255, 255)


@dataclass
class Vehicle:
    n: int
    type: str
    pos: Pos
    heading: float       # radians, from north
    ground: float = 0.0  # terrain elevation (m)


@dataclass
class Target:
    """What a flight attacks, as the darkroom needs it."""
    flight_id: str
    name: str
    pos: Pos
    heading: float                  # the run-in, degrees true
    tot: float                      # campaign time on target
    side: Side                      # whose target (the enemy)
    vehicles: list[Vehicle] = field(default_factory=list)
    ground: float = 0.0
    shots: list[dict[str, Any]] = field(default_factory=list)

    def group(self) -> dict[str, Any] | None:
        """The vehicles as a darkroom ground group (tools/miz/patch_mission.lua ``ground_groups``)."""
        if not self.vehicles:
            return None
        return {"side": "red" if self.side is Side.RED else "blue", "country": COUNTRY_FOR_SIDE[self.side],
                "country_name": COUNTRY_NAMES[self.side], "name": f"DARKROOM {self.flight_id}",
                "units": [{"type": v.type, "name": f"DARKROOM {self.flight_id}-{v.n}", "x": round(v.pos.x, 1),
                           "y": round(v.pos.y, 1), "heading": round(v.heading, 4)} for v in self.vehicles]}


# ---------- camera geometry (Export coordinates: x north, y up, z east) ----------

def _sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def _dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    n = math.sqrt(_dot(a, a))
    return (a[0] / n, a[1] / n, a[2] / n)


def heading_vec(deg: float) -> tuple[float, float]:
    """(north, east) of a true heading."""
    r = math.radians(deg)
    return math.cos(r), math.sin(r)


def look_at(name: str, eye: tuple, at: tuple, up_hint: tuple = (0.0, 1.0, 0.0)) -> dict[str, Any]:
    """A camera at ``eye`` looking at ``at``: its axes as LoSetCameraPosition takes them (x where it
    looks, y up, z right)."""
    fwd = _norm(_sub(at, eye))
    right = _norm(_cross(fwd, up_hint))
    return {"name": name, "p": eye, "x": fwd, "y": _cross(right, fwd), "z": right}


def shots_for(t: Target) -> list[dict[str, Any]]:
    at = (t.pos.x, t.ground, t.pos.y)
    n, e = heading_vec(t.heading)
    d = RUNIN_NM * NM
    return [look_at("overhead", (t.pos.x, t.ground + OVERHEAD_M, t.pos.y), at, up_hint=(n, 0.0, e)),
            look_at("run-in", (t.pos.x - n * d, t.ground + RUNIN_FT * FT, t.pos.y - e * d), at)]


class Camera:
    """Where a world point is in a picture the camera took (full size ``w`` x ``h``), and then in the
    page's crop of it: the middle ``crop_w`` x ``crop_h``, scaled to ``out_w``."""

    def __init__(self, pose: dict[str, Any], w: int, h: int, hfov_deg: float, crop: tuple[int, int, int, int],
                 out_w: int) -> None:
        self.p, self.fwd, self.up, self.right = (tuple(pose[k]) for k in ("p", "x", "y", "z"))
        self.w, self.h = w, h
        self.f = (w / 2) / math.tan(math.radians(hfov_deg) / 2)
        self.x0, self.y0 = crop[0], crop[1]
        self.k = out_w / (crop[2] - crop[0])

    def at(self, p: Pos, up: float) -> tuple[float, float] | None:
        rel = _sub((p.x, up, p.y), self.p)
        depth = _dot(rel, self.fwd)
        if depth < 1.0:
            return None
        x = self.w / 2 + self.f * _dot(rel, self.right) / depth
        y = self.h / 2 - self.f * _dot(rel, self.up) / depth
        return (x - self.x0) * self.k, (y - self.y0) * self.k


# ---------- the page ----------

def _arrow(d: ImageDraw.ImageDraw, a, b, col, w: int = 3, head: float = 12) -> None:
    d.line([a, b], fill=col, width=w)
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    for s in (-1, 1):
        t = ang + math.pi + s * math.radians(28)
        d.line([b, (b[0] + head * math.cos(t), b[1] + head * math.sin(t))], fill=col, width=w)


def _tag(d: ImageDraw.ImageDraw, xy, text: str, col, size: int = 16) -> None:
    from .kneeboard import font
    f = font(size, True)
    w = d.textlength(text, font=f)
    x, y = xy
    d.rectangle((x - 3, y - 1, x + w + 3, y + size + 3), fill=(0, 0, 0, 160))
    d.text((x, y), text, fill=col, font=f)


def picture(raw: Path, pose: dict[str, Any], t: Target, hfov: float, label: str,
            numbered: bool = True) -> Image.Image:
    """The page's picture from a screenshot: its middle, cropped to the page's shape, with the
    target drawn on it."""
    img = Image.open(raw).convert("RGB")
    w, h = img.size
    cw = min(w, round(h * PIC_W / PIC_H))
    ch = round(cw * PIC_H / PIC_W)
    crop = ((w - cw) // 2, (h - ch) // 2, (w + cw) // 2, (h + ch) // 2)
    pic = img.crop(crop).resize((PIC_W, PIC_H), Image.LANCZOS).convert("RGBA")
    cam = Camera(pose, w, h, hfov, crop, PIC_W)
    over = Image.new("RGBA", pic.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    if numbered:   # each vehicle ringed and numbered
        for v in t.vehicles:
            c = cam.at(v.pos, v.ground)
            if c:
                d.ellipse((c[0] - 11, c[1] - 11, c[0] + 11, c[1] + 11), outline=P_YELLOW + (255,), width=2)
                _tag(d, (c[0] + 12, c[1] - 20), str(v.n), P_YELLOW + (255,))
    elif t.vehicles:   # far off (Run 78: 18 numbers in a pile): one ring round them all
        pts = [q for v in t.vehicles if (q := cam.at(v.pos, v.ground))]
        if pts:
            cx, cy = sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts)
            r = max(14.0, max(math.hypot(x - cx, y - cy) for x, y in pts) + 8)
            d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=P_YELLOW + (255,), width=2)
    if not t.vehicles:   # the aim point
        c = cam.at(t.pos, t.ground)
        if c:
            for r in (8, 18):
                d.ellipse((c[0] - r, c[1] - r, c[0] + r, c[1] + r), outline=P_RED + (255,), width=2)
    # The run-in: from as far out as the picture shows (up to 1 nm) to just short of the target.
    n, e = heading_vec(t.heading)
    b = cam.at(Pos(t.pos.x - n * 120, t.pos.y - e * 120), t.ground)
    a = None
    for m in range(140, int(NM) + 1, 20):
        q = cam.at(Pos(t.pos.x - n * m, t.pos.y - e * m), t.ground)
        if q is None or not (8 <= q[0] <= PIC_W - 8 and 8 <= q[1] <= PIC_H - 8):
            break
        a = q
    if a and b and math.hypot(a[0] - b[0], a[1] - b[1]) > 15:
        _arrow(d, a, b, P_WHITE + (255,))
    c0, c1 = cam.at(t.pos, t.ground), cam.at(Pos(t.pos.x + 50, t.pos.y), t.ground)
    if c0 and c1:   # north, in the top right corner
        ang = math.atan2(c1[1] - c0[1], c1[0] - c0[0])
        o = (PIC_W - 34, 40)
        tip = (o[0] + 22 * math.cos(ang), o[1] + 22 * math.sin(ang))
        _arrow(d, (o[0] - 18 * math.cos(ang), o[1] - 18 * math.sin(ang)), tip, P_WHITE + (255,), 3, 9)
        _tag(d, (tip[0] + 12 * math.cos(ang) - 5, tip[1] + 12 * math.sin(ang) - 9), "N", P_WHITE + (255,), 14)
    s1 = cam.at(Pos(t.pos.x + cam.right[0] * 0.1 * NM, t.pos.y + cam.right[2] * 0.1 * NM), t.ground)
    if c0 and s1:   # a tenth of a mile, at the target
        px = math.hypot(s1[0] - c0[0], s1[1] - c0[1])
        if 10 < px < PIC_W / 2:
            y = PIC_H - 16
            d.line([(12, y), (12 + px, y)], fill=P_WHITE + (255,), width=3)
            _tag(d, (16 + px, y - 10), "0.1 nm", P_WHITE + (255,), 13)
    _tag(d, (8, 6), label, P_WHITE + (255,), 16)
    return Image.alpha_composite(pic, over).convert("RGB")


def page(t: Target, pictures: list[tuple[Image.Image, str]], tod: str) -> bytes:
    from .kneeboard import BAND_H, MARGIN, H, W, Page, font
    pg = Page("TARGET PHOTOS")
    y = BAND_H + 10
    pg.d.text((MARGIN, y), t.name[:44], fill=INK, font=font(22, True))
    y += 30
    for img, _ in pictures:
        pg.img.paste(img, ((W - PIC_W) // 2, y))
        y += PIC_H + 8
    lines = [f"Run-in {t.heading:03.0f}T (white arrow). Lit as at {tod}, the time on target."]
    if not t.vehicles:
        lines.append("Red rings: the aim point.")
    # The vehicles by type, numbers run together: "2-5  Kub 2P25 ln".
    runs: list[list] = []
    for v in t.vehicles:
        if runs and runs[-1][2] == v.type and runs[-1][1] == v.n - 1:
            runs[-1][1] = v.n
        else:
            runs.append([v.n, v.n, v.type])
    items = [f"{a}{'-' + str(b) if b != a else ''}  {kind}" for a, b, kind in runs]
    for i in range(0, len(items), 2):   # two to a line
        lines.append("    ".join(items[i:i + 2]))
    for text in lines:
        if y > H - 26:
            break
        pg.d.text((MARGIN, y), text, fill=INK, font=font(17))
        y += 22
    return pg.png()


# ---------- the darkroom ----------

class Darkroom:
    def __init__(self, engine: Engine, session: Session) -> None:
        self.e = engine
        self.s = session
        self.loaded = asyncio.Event()     # the darkroom mission is up
        self.done = asyncio.Event()       # the client script finished its shots
        self.results: list[dict[str, Any]] = []
        self.waiting_told = False
        self.active = False

    # ----- whether to -----

    def wanted(self, f: Flight) -> str:
        """Why not to photograph ``f``'s target ("" if it should be)."""
        if not getattr(self.e.settings.server, "darkroom", False):
            return "off ([server] darkroom)"
        if f.mission not in MISSIONS:
            return f"a {f.mission} flight"
        version = self.s.rides.hellos.get(HOST_ID, 0)
        if version < CLIENT_VERSION:
            return (f"the host's client script is version {version}, not {CLIENT_VERSION}+"
                    if version else "the host has no client script (a dedicated server can't take pictures)")
        return ""

    def target(self, f: Flight) -> Target | None:
        th = getattr(self.e.scenario, "theater", None)
        if th is None:
            return None
        st = self.e.state
        side = st.squadrons[f.squadron_id].side
        enemy = Side.RED if side is Side.BLUE else Side.BLUE
        pic = Picture(st, th, side, intel=getattr(self.e.warmap, "intel", None))
        pkg = st.packages.get(f.package_id)
        got = pic.own_target(f, pkg)
        if got is None:
            return None
        pos, name = got
        plan = pic._plan(f)
        k = next((i for i, (_, _, w) in enumerate(plan) if w is not None and w.action in ("BOMB", "SEAD", "DEAD", "CAS")),
                 None)
        if k is None:
            return None
        before = plan[k - 1][0] if k > 0 else plan[0][0]
        heading = math.degrees(math.atan2(pos.y - before.y, pos.x - before.x)) % 360
        t = Target(f.id, name or f.mission, pos, heading, plan[k][1], enemy)
        # The formation there, laid out as the spawner will put it.
        unit = None
        if pkg is not None and pkg.target_id in st.ground_units:
            unit = st.ground_units[pkg.target_id]
        w = plan[k][2]
        if f.mission in ("SEAD", "DEAD") and w is not None and str(w.params.get("site", "")) in st.ground_units:
            unit = st.ground_units[str(w.params["site"])]
        if unit is not None and math.hypot(unit.pos.x - pos.x, unit.pos.y - pos.y) < 2 * NM:
            for i, u in enumerate(build_ground_spawn(unit, avoid=[x.pos for x in st.vehicle_wrecks if x.placed]).data["group"]["units"], 1):
                t.vehicles.append(Vehicle(i, str(u["type"]), Pos(float(u["x"]), float(u["y"])), float(u["heading"])))
        return t

    # ----- the run -----

    def plan(self, f: Flight) -> Target | None:
        """``f``'s target, if the darkroom should photograph it (else None, logged why). Never raises."""
        why = self.wanted(f)
        if why:
            log.info("DARKROOM %s: no photos (%s)", f.callsign, why)
            return None
        try:
            t = self.target(f)
        except Exception as e:  # noqa: BLE001 - the photos are an extra
            log.warning("DARKROOM %s: no target (%s)", f.callsign, e)
            return None
        if t is None:
            log.info("DARKROOM %s: no target to photograph", f.callsign)
        return t

    async def develop(self, f: Flight, t: Target, session_rel: str) -> bool:
        """Photograph ``t`` (``plan``) in the darkroom and put the page in ``f``'s session mission
        (``session_rel``, built already). True if the page went in. Never raises. The commit's
        message has told everyone (Run 78: a message once the darkroom is up has no mission to go to)."""
        try:
            await self._heights(t)
            t.shots = shots_for(t)
            rel = await self._build(t)
            self.active = True
            self.loaded.clear()
            self.done.clear()
            self.results = []
            self.waiting_told = False
            await self.e.hooks_call("load_mission", {"file": rel, "delay": 3})
            log.info("DARKROOM %s: loading %s (%d vehicles, run-in %03.0f, %d shots)", f.callsign, rel,
                     len(t.vehicles), t.heading, len(t.shots))
            await asyncio.wait_for(self.loaded.wait(), LOAD_WAIT_S)
            await asyncio.sleep(2.0)
            shots = [{"name": s["name"], **{k: {"x": s[k][0], "y": s[k][1], "z": s[k][2]} for k in ("p", "x", "y", "z")}}
                     for s in t.shots]
            await self.e.hooks_call("client_rpc", {"player_id": HOST_ID, "method": "campaignPhoto",
                                                   "args": [{"shots": shots, "settle_s": 3, "first_settle_s": 6}]})
            await asyncio.wait_for(self.done.wait(), PHOTO_WAIT_S)
            data = await asyncio.to_thread(self._develop, f, t)
            if data is None:
                return False
            await asyncio.to_thread(self._add_page, session_rel, f, data)
            log.info("DARKROOM %s: target photos on the kneeboard", f.callsign)
            return True
        except (asyncio.TimeoutError, BridgeError, OSError, ValueError, KeyError) as e:
            log.warning("DARKROOM %s: no photos (%s: %s)", f.callsign, type(e).__name__, e)
            return False
        except Exception as e:  # noqa: BLE001 - the photos are an extra: the session goes ahead without them
            log.exception("DARKROOM %s failed: %s", f.callsign, e)
            return False
        finally:
            self.active = False

    async def _heights(self, t: Target) -> None:
        pts = [t.pos] + [v.pos for v in t.vehicles]
        res = await self.e.mission_call("query", {"what": "heights", "points": [{"x": p.x, "y": p.y} for p in pts]})
        hs = [float(h) for h in (res or {}).get("heights") or []]
        if len(hs) != len(pts):
            raise ValueError("no terrain heights")
        t.ground = hs[0]
        for v, h in zip(t.vehicles, hs[1:]):
            v.ground = h

    async def _build(self, t: Target) -> str:
        from tools.build_test_missions import build
        template, out, _, rel = self.s.paths()
        rel = "\\".join(rel.split("\\")[:-1] + [DARKROOM_FILE])   # beside the session missions
        when = self.e.calendar(t.tot)
        extra: dict[str, Any] = {"client_groups": [], "drop_players": True}
        scenario = getattr(self.e, "scenario", None)
        if scenario is not None and hasattr(scenario, "base_mission"):
            extra.update(scenario.base_mission(self.e))
        extra.pop("texts", None)
        if when is not None:
            when = when.replace(microsecond=0)
            extra["date"] = {"Year": when.year, "Month": when.month, "Day": when.day}
            extra["start_time"] = when.hour * 3600 + when.minute * 60 + when.second
            if getattr(self.e, "wx", None) is not None:
                extra["weather"] = self.e.wx.patch(when)
        extra["forced_options"] = {**(extra.get("forced_options") or {}), "labels": 0}
        group = t.group()
        if group:
            extra["ground_groups"] = [group]
        await asyncio.to_thread(build, template, out, DARKROOM_FILE, "lua/mission/darkroom.lua", "", "Darkroom",
                                None, True, None, extra, None, None, False, embed=True)
        return rel

    def _develop(self, f: Flight, t: Target) -> bytes | None:
        """The page from the screenshots (moved out of DCS's Screenshots into the save's darkroom folder)."""
        from tools.build_test_missions import SAVED_GAMES
        keep = Path(self.e.settings.server.save).expanduser().parent / "darkroom"
        keep.mkdir(parents=True, exist_ok=True)
        pics = []
        fov = float(getattr(self.e.settings.server, "darkroom_fov", 80.0))
        for r in self.results:
            if r.get("step") != "taken" or not r.get("file"):
                continue
            i = int(r.get("i", 0)) - 1
            if not 0 <= i < len(t.shots):
                continue
            src = SAVED_GAMES / Path(str(r.get("dir") or "Screenshots").replace("\\", "/")).name / str(r["file"])
            if not src.is_file():
                log.warning("DARKROOM %s: %s isn't there", f.callsign, src)
                continue
            dst = keep / f"{f.id}_{t.shots[i]['name']}{src.suffix}"
            shutil.move(str(src), dst)
            label = ("From overhead, run-in up" if t.shots[i]["name"] == "overhead"
                     else f"On the run-in, {RUNIN_NM:g} nm out: the area")
            pics.append((picture(dst, t.shots[i], t, fov, label, numbered=t.shots[i]["name"] == "overhead"),
                         t.shots[i]["name"]))
        (keep / f"{f.id}.json").write_text(json.dumps({"target": t.name, "pos": [t.pos.x, t.pos.y], "ground": t.ground,
                                                       "heading": t.heading, "shots": t.shots, "results": self.results},
                                                      indent=1, default=str))
        if not pics:
            log.warning("DARKROOM %s: no pictures came back (%s)", f.callsign,
                        "; ".join(f"{r.get('name')}: {r.get('why')}" for r in self.results if r.get("why")) or "none")
            return None
        return page(t, pics, self.s.tod(t.tot))

    def _add_page(self, session_rel: str, f: Flight, data: bytes) -> None:
        """Into the built session mission, after the flight's target page (KNEEBOARD/<type>/IMAGES)."""
        from tools.build_test_missions import SAVED_GAMES
        path = SAVED_GAMES / "Missions" / Path(session_rel.replace("\\", "/"))
        from .kneeboard import file_stem
        stem = file_stem(f)
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
        target = next((n for n in names if n.startswith("KNEEBOARD/") and Path(n).name.startswith(stem + "_")
                       and n.endswith("_target.png")), None)
        if target is None:
            aircraft_type = self.e.state.squadrons[f.squadron_id].aircraft_type
            name = f"KNEEBOARD/{aircraft_type}/IMAGES/{stem}_9_photos.png"
        else:
            num = Path(target).name[len(stem) + 1:].split("_", 1)[0]
            name = str(Path(target).parent / f"{stem}_{num}b_photos.png")
        with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as z:
            z.writestr(name, data)

    # ----- events (the Hooks' player messages, through Session.on_player) -----

    def on_player(self, data: dict[str, Any]) -> None:
        if not self.active:
            return
        kind = data.get("kind")
        if kind == "mission_load" and DARKROOM_FILE.lower() in str(data.get("file") or "").lower() \
                and data.get("stage") in ("end", "start"):
            self.loaded.set()
        elif kind == "client_web" and data.get("stage") == "photo" and data.get("player_id") == HOST_ID:
            try:
                r = json.loads(str(data.get("detail") or "{}"))
            except ValueError:
                return
            log.info("DARKROOM %s", json.dumps({k: v for k, v in r.items() if k != "cam"}))
            if r.get("step") in ("taken", "failed"):
                self.results.append(r)
            elif r.get("step") == "waiting" and not self.waiting_told:
                self.waiting_told = True
                self.e.background(self._ask_host())
            elif r.get("step") == "done":
                self.done.set()

    async def _ask_host(self) -> None:
        await asyncio.sleep(5)
        if self.done.is_set():
            return
        try:
            await self.e.hooks_call("chat_to", {"player_id": HOST_ID, "text":
                                                "> Darkroom: pick Spectators so the camera can take the target photos"})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.info("DARKROOM couldn't ask the host: %s", e)
