"""Proof P17: target imagery from DCS itself (backlog items 29 and 50). Standalone; delete when done.

Spawns a made-up red SA-6 battery (a radar, four launchers) near Khalkhalah and answers two questions:

(a) **The war map's satellite view as a target picture.** ``-sat`` opens the war map window (the
    client script's ``campaignMap``) in Satellite mode, zoomed on the battery, with the buildings
    round it (their footprints, from the mission bridge), the battery's vehicles filled in and
    numbered, the run-in from the IP, a north arrow and a scale bar drawn over DCS's own imagery.
    How far in does it zoom, are the drawings sharp, and do the footprints sit on the buildings?

(b) **Photos from the host's own DCS.** ``-photo`` asks lua/devtools/photo_probe.lua (copy it into
    Saved Games/DCS/Scripts/Hooks/) to put the free camera (F11) at each of a few shots (straight
    down north up, straight down along the run-in, 1.5 nm out on the run-in, 1 nm off to the side), wait for it to hold,
    and press DCS's "Make Screenshot". The probe then finds each screenshot and draws the vehicles,
    their numbers, the run-in, north and a scale on it, from the camera it put there. DCS can't
    tell us its field of view, so the drawing assumes one (--fov); ``--overlay DIR --fov 60,70,80``
    redraws the last run's photos offline at other guesses, to find the one that lines up.

    python3 -m tools.target_photo_probe [--at N E] [--heading DEG] [--fov 70]
    python3 -m tools.target_photo_probe --overlay build/target_photos --fov 60,65,70,75,80

Host campaign-dev/campaign-p20.miz from your DCS (MULTIPLAYER > New server), stay a spectator,
and type in chat:

    -sat [nm] [satellite|map|altitude]   (a): the target view, nm across (default 1.5)
    -keys            (b): does this DCS have the commands (screenshot, F11, zoom reset)?
    -place [s]       (b): put the camera at each shot and hold it s seconds (3), no screenshots
    -photo [s]       (b): the same, with a screenshot of each
    -at N E          move the battery to N nm north, E nm east of Khalkhalah (respawned)
    -hdg DEG         the run-in heading (true)
    -help            this list

Pictures go to build/target_photos/ (raw, and <shot>_fov<NN>.png with the drawing).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from campaign import model_boxes
from campaign.bridge import Bridge, BridgeError, Connection
from campaign.catalog import COUNTRY_FOR_SIDE
from campaign.model import Pos, Side
from campaign.protocol import Envelope, Hello, Src
from campaign.ride import footprints
from tools.build_test_missions import AIRBASE_NAME, AIRBASE_XY

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "target_photos"
SAVED = Path.home() / "Games" / "dcs-world" / "drive_c" / "users" / Path.home().name / "Saved Games" / "DCS"
NM = 1852.0
FT = 0.3048
GROUP = "PHOTO SA-6"
RADAR, LAUNCHER = "Kub 1S91 str", "Kub 2P25 ln"
LAUNCHER_RING_M = 120.0
IP_NM = 8.0

# Map colours (0..1) for (a), and pixel colours for (b).
RED, YELLOW, WHITE, CYAN = [1.0, 0.25, 0.2, 1.0], [1.0, 0.85, 0.2, 1.0], [1.0, 1.0, 1.0, 1.0], [0.3, 0.9, 1.0, 1.0]
P_RED, P_YELLOW, P_WHITE = (255, 60, 50), (255, 215, 50), (255, 255, 255)


def v3(x: float, y: float, z: float) -> dict[str, float]:
    return {"x": x, "y": y, "z": z}


def sub(a: tuple, b: tuple) -> tuple:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def dot(a: tuple, b: tuple) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a: tuple, b: tuple) -> tuple:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def norm(a: tuple) -> tuple:
    n = math.sqrt(dot(a, a))
    return (a[0] / n, a[1] / n, a[2] / n)


def look_at(eye: tuple, at: tuple, up_hint: tuple = (0.0, 1.0, 0.0)) -> dict[str, Any]:
    """A camera at ``eye`` looking at ``at`` (Export coordinates: x north, y up, z east): its axes,
    x where it looks, y up, z right (as LoSetCameraPosition takes them)."""
    fwd = norm(sub(at, eye))
    right = norm(cross(fwd, up_hint))
    up = cross(right, fwd)
    return {"p": eye, "x": fwd, "y": up, "z": right}


def heading_vec(deg: float) -> tuple[float, float]:
    """Unit vector (north, east) of a true heading."""
    r = math.radians(deg)
    return math.cos(r), math.sin(r)


class Target:
    """The battery: where it is, which way the run-in goes, its vehicles and the ground under them."""

    def __init__(self, at_nm: tuple[float, float], heading: float) -> None:
        self.at_nm = at_nm
        self.heading = heading
        self.center = Pos(AIRBASE_XY[0] + at_nm[0] * NM, AIRBASE_XY[1] + at_nm[1] * NM)
        self.ground = 0.0
        self.units: list[dict[str, Any]] = []        # {n, type, label, pos, corners, ground}
        self.buildings: list[list[Pos]] = []         # footprints round it

    def layout(self) -> list[dict[str, Any]]:
        """The battery's vehicles: the radar in the middle, launchers round it facing out."""
        out = [{"type": RADAR, "x": self.center.x, "y": self.center.y, "heading": math.radians(self.heading)}]
        for i in range(4):
            a = math.radians(self.heading + 45 + 90 * i)
            out.append({"type": LAUNCHER, "x": self.center.x + LAUNCHER_RING_M * math.cos(a),
                        "y": self.center.y + LAUNCHER_RING_M * math.sin(a), "heading": a})
        return out

    def ip(self) -> Pos:
        n, e = heading_vec(self.heading)
        return Pos(self.center.x - n * IP_NM * NM, self.center.y - e * IP_NM * NM)

    def shots(self) -> list[dict[str, Any]]:
        """Camera poses (Export coordinates) for the photos."""
        tx, ty, g = self.center.x, self.center.y, self.ground
        at = (tx, g, ty)
        n, e = heading_vec(self.heading)
        out = []
        top = (tx, g + 600.0, ty)   # about 0.45 nm across at a 70 degree field of view
        out.append({"name": "top_north", **look_at(top, at, up_hint=(1.0, 0.0, 0.0))})
        out.append({"name": "top_runin", **look_at(top, at, up_hint=(n, 0.0, e))})
        d = 1.5 * NM
        out.append({"name": "runin_1.5nm", **look_at((tx - n * d, g + 1500 * FT, ty - e * d), at)})
        sn, se = heading_vec(self.heading + 90)
        out.append({"name": "side_1nm", **look_at((tx + sn * NM, g + 1500 * FT, ty + se * NM), at)})
        return out


# ---------- (b) the drawing on a photo ----------

def font(size: int) -> Any:
    for name in ("DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


class Camera:
    def __init__(self, pose: dict[str, Any], w: int, h: int, hfov_deg: float) -> None:
        self.p, self.fwd, self.up, self.right = (tuple(pose[k]) for k in ("p", "x", "y", "z"))
        self.w, self.h = w, h
        self.f = (w / 2) / math.tan(math.radians(hfov_deg) / 2)

    def project(self, x: float, up: float, z: float) -> tuple[float, float] | None:
        rel = sub((x, up, z), self.p)
        depth = dot(rel, self.fwd)
        if depth < 1.0:
            return None
        return (self.w / 2 + self.f * dot(rel, self.right) / depth,
                self.h / 2 - self.f * dot(rel, self.up) / depth)

    def ground(self, p: Pos, g: float) -> tuple[float, float] | None:
        return self.project(p.x, g, p.y)


def arrow(d: ImageDraw.ImageDraw, a: tuple, b: tuple, col: tuple, w: int = 5) -> None:
    d.line([a, b], fill=col, width=w)
    ang = math.atan2(b[1] - a[1], b[0] - a[0])
    for s in (-1, 1):
        t = ang + math.pi + s * math.radians(28)
        d.line([b, (b[0] + 26 * math.cos(t), b[1] + 26 * math.sin(t))], fill=col, width=w)


def label(d: ImageDraw.ImageDraw, xy: tuple, text: str, col: tuple, size: int = 26) -> None:
    f = font(size)
    x, y = xy
    w = d.textlength(text, font=f)
    d.rectangle((x - 4, y - 2, x + w + 4, y + size + 4), fill=(0, 0, 0, 150))
    d.text((x, y), text, fill=col, font=f)


def annotate(raw: Path, out: Path, pose: dict[str, Any], tgt: dict[str, Any], hfov: float) -> None:
    """Draw the target on a photo, from the camera that took it and an assumed field of view."""
    img = Image.open(raw).convert("RGBA")
    cam = Camera(pose, img.width, img.height, hfov)
    over = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    g = float(tgt["ground"])
    center = Pos(*tgt["center"])
    for u in tgt["units"]:
        pts = [cam.ground(Pos(*c), float(u["ground"])) for c in u["corners"]]
        if all(pts):
            d.polygon(pts, fill=P_RED + (90,), outline=P_RED + (255,), width=3)
        c = cam.ground(Pos(*u["pos"]), float(u["ground"]))
        if c:
            d.ellipse((c[0] - 22, c[1] - 22, c[0] + 22, c[1] + 22), outline=P_YELLOW + (255,), width=3)
            label(d, (c[0] + 26, c[1] - 30), f"{u['n']} {u['label']}", P_YELLOW + (255,))
    # The run-in: from 1.5 km out to 250 m short of the battery, along the heading.
    n, e = heading_vec(float(tgt["heading"]))
    a = cam.ground(Pos(center.x - n * 1500, center.y - e * 1500), g)
    b = cam.ground(Pos(center.x - n * 250, center.y - e * 250), g)
    if a and b:
        arrow(d, a, b, P_WHITE + (255,))
        label(d, (a[0] + 10, a[1] + 10), f"RUN-IN {tgt['heading']:03.0f}T from IP", P_WHITE + (255,))
    # North: the direction of north at the battery, drawn in the top right corner.
    c0, c1 = cam.ground(center, g), cam.ground(Pos(center.x + 100, center.y), g)
    if c0 and c1:
        ang = math.atan2(c1[1] - c0[1], c1[0] - c0[0])
        o = (img.width - 90, 110)
        tip = (o[0] + 60 * math.cos(ang), o[1] + 60 * math.sin(ang))
        tail = (o[0] - 40 * math.cos(ang), o[1] - 40 * math.sin(ang))
        arrow(d, tail, tip, P_WHITE + (255,), 4)
        label(d, (tip[0] + 18 * math.cos(ang) - 10, tip[1] + 18 * math.sin(ang) - 16), "N", P_WHITE + (255,))
    # Scale: a quarter nautical mile on the ground at the battery, across the picture.
    s0 = cam.ground(center, g)
    r = cam.right
    s1 = cam.project(center.x + r[0] * NM / 4, g, center.y + r[2] * NM / 4)
    if s0 and s1:
        px = math.hypot(s1[0] - s0[0], s1[1] - s0[1])
        y = img.height - 60
        d.line([(40, y), (40 + px, y)], fill=P_WHITE + (255,), width=5)
        for x in (40, 40 + px):
            d.line([(x, y - 12), (x, y + 12)], fill=P_WHITE + (255,), width=4)
        label(d, (40, y - 48), "0.25 nm (at the target)", P_WHITE + (255,), 22)
    label(d, (20, 20), f"{pose['name']}   (FOV assumed {hfov:g} deg)", P_WHITE + (255,), 24)
    Image.alpha_composite(img, over).convert("RGB").save(out)


def overlay_dir(folder: Path, fovs: list[float]) -> None:
    """Redraw a run's photos (folder/shots.json) at each field of view."""
    meta = json.loads((folder / "shots.json").read_text())
    for s in meta["shots"]:
        raw = folder / s.get("raw", "")
        if not s.get("raw") or not raw.is_file():
            print(f"OVERLAY {s['name']}: no photo", flush=True)
            continue
        for fov in fovs:
            out = folder / f"{s['name']}_fov{fov:g}.png"
            annotate(raw, out, s, meta["target"], fov)
            print(f"OVERLAY {out}", flush=True)


# ---------- the probe ----------

class Probe:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.target = Target(tuple(args.at), args.heading)
        self.mission: Connection | None = None
        self.hooks: Connection | None = None
        self.host: int | None = None
        self.boxes = model_boxes.load(model_boxes.path_for("Syria"))
        self.shots: list[dict[str, Any]] = []
        self.started = 0.0

    # ----- bridge -----

    def on_hello(self, conn: Connection, hello: Hello, new_run: bool) -> None:
        print(f"HELLO   {conn.src} new_run={new_run}", flush=True)
        if conn.src == Src.MISSION:
            self.mission = conn
            asyncio.create_task(self.setup())
        elif conn.src == Src.HOOKS:
            self.hooks = conn

    def on_disconnect(self, conn: Connection) -> None:
        print(f"DISCONNECT {conn.src}", flush=True)
        if conn is self.mission:
            self.mission = None
        if conn is self.hooks:
            self.hooks = None

    def on_message(self, conn: Connection, env: Envelope) -> None:
        if env.type not in ("event", "player"):
            return
        d = env.data or {}
        kind = d.get("kind")
        if kind == "client_hello":
            print(f"CLIENT  player id {d.get('player_id')} has the client script (version {d.get('version')})",
                  flush=True)
        elif kind == "client_web" and d.get("stage") == "photo":
            asyncio.create_task(self.on_photo(d.get("detail") or "{}"))
        elif kind == "client_web" and str(d.get("stage", "")).startswith("map"):
            print(f"MAP     {d.get('detail') or ''}".replace("\n", " | "), flush=True)
        elif kind == "chat_command":
            if d.get("player_id") is not None:
                self.host = self.host or int(d["player_id"])
            asyncio.create_task(self.command(d))

    async def mcall(self, op: str, data: dict[str, Any], timeout: float = 30) -> Any:
        if self.mission is None:
            raise BridgeError("no mission bridge")
        return await self.mission.call(op, data, timeout=timeout)

    async def reply(self, player_id: int | None, text: str) -> None:
        print(f"REPLY   {text}", flush=True)
        if self.hooks is None or player_id is None:
            return
        try:
            await self.hooks.call("chat_to", {"player_id": player_id, "text": "> " + text}, timeout=10)
        except (BridgeError, asyncio.TimeoutError) as e:
            print(f"REPLY   failed: {e}", flush=True)

    async def client(self, method: str, spec: dict[str, Any]) -> None:
        if self.hooks is None or self.host is None:
            raise BridgeError("the Hooks aren't connected (or no one has typed in chat yet)")
        await self.hooks.call("client_rpc", {"player_id": self.host, "method": method, "args": [spec]}, timeout=10)

    # ----- the target -----

    async def setup(self) -> None:
        t = self.target
        try:
            try:
                await self.mcall("despawn_group", {"group": GROUP})
            except BridgeError:
                pass
            vehicles = t.layout()
            units = [{"name": f"{GROUP}-{i}", "type": v["type"], "x": round(v["x"], 1), "y": round(v["y"], 1),
                      "heading": v["heading"], "skill": "Average"} for i, v in enumerate(vehicles, 1)]
            await self.mcall("spawn_group", {"category": "ground", "country": COUNTRY_FOR_SIDE[Side.RED],
                                             "group": {"name": GROUP, "task": "Ground Nothing", "units": units}})
            await asyncio.sleep(1.0)
            res = await self.mcall("query", {"what": "footprints", "center": {"x": t.center.x, "y": t.center.y},
                                             "radius": LAUNCHER_RING_M + 60, "match": ["kub"]})
            found = [o for o in res.get("found") or [] if isinstance(o.get("pos"), dict)]
            fps = footprints(found, self.boxes)
            t.units = []
            for o, fp in zip(found, fps):
                radar = "1S91" in str(o.get("type"))
                t.units.append({"type": o.get("type"), "label": "radar" if radar else "launcher", "radar": radar,
                                "pos": (fp.pos.x, fp.pos.y),
                                "corners": [(c.x, c.y) for c in fp.corners] if fp.corners else
                                           [(fp.pos.x + fp.radius * math.cos(a), fp.pos.y + fp.radius * math.sin(a))
                                            for a in (0, 1.57, 3.14, 4.71)]})
            # Radar first, then the launchers clockwise from the run-in: the numbers a briefing would use.
            t.units.sort(key=lambda u: (not u["radar"], (math.degrees(math.atan2(u["pos"][1] - t.center.y,
                                                                               u["pos"][0] - t.center.x)) - t.heading) % 360))
            for i, u in enumerate(t.units, 1):
                u["n"] = i
            pts = [{"x": t.center.x, "y": t.center.y}] + [{"x": u["pos"][0], "y": u["pos"][1]} for u in t.units]
            hs = (await self.mcall("query", {"what": "heights", "points": pts})).get("heights") or []
            t.ground = float(hs[0]) if hs else 0.0
            for u, h in zip(t.units, hs[1:]):
                u["ground"] = float(h)
            await self.survey_buildings(2.5 * NM)
            print(f"TARGET  SA-6 at {t.at_nm[0]:g} nm N, {t.at_nm[1]:g} nm E of {AIRBASE_NAME}: {len(t.units)} "
                  f"vehicles found of {len(units)}, ground {t.ground / FT:.0f} ft, {len(t.buildings)} buildings "
                  f"near; run-in {t.heading:03.0f}T", flush=True)
        except (BridgeError, asyncio.TimeoutError) as e:
            print(f"TARGET  setup failed: {e}", flush=True)

    async def survey_buildings(self, radius_m: float) -> None:
        """Buildings round the target with a known box (DCS's, or the terrain's model box), big enough
        to see from above: not trees, poles and the like."""
        t = self.target
        res = await self.mcall("query", {"what": "footprints", "center": {"x": t.center.x, "y": t.center.y},
                                         "radius": radius_m, "scenery_only": True, "keep_unboxed": True,
                                         "limit": 6000}, timeout=120)
        keep = []
        for o in res.get("found") or []:
            mb = self.boxes.get(str(o.get("type") or "").lower())
            if o.get("box"):
                big = max(float(o.get("length") or 0), float(o.get("width") or 0)) >= 6
            elif mb:
                big = max(mb[3] - mb[0], mb[5] - mb[2]) >= 6 and mb[4] - mb[1] >= 2.5
            else:
                big = False
            if big and "tree" not in str(o.get("type") or "").lower():
                keep.append(o)
        t.buildings = [fp.corners for fp in footprints(keep, self.boxes) if fp.corners][:600]

    # ----- (a) the satellite target view -----

    def target_view(self, across_nm: float, mode: str) -> dict[str, Any]:
        t = self.target
        c = t.center
        half = across_nm * NM / 2

        def at(dn: float, de: float) -> dict[str, float]:
            return {"x": c.x + dn, "y": c.y + de}

        objects: list[dict[str, Any]] = []
        for corners in t.buildings:
            if all(abs(p.x - c.x) < half * 1.4 and abs(p.y - c.y) < half * 1.4 for p in corners):
                objects.append({"kind": "area", "points": [{"x": p.x, "y": p.y} for p in corners],
                                "color": WHITE, "fill": [1, 1, 1, 0.12], "style": "solid"})
        for u in t.units:
            objects.append({"kind": "area", "points": [{"x": x, "y": y} for x, y in u["corners"]],
                            "color": RED, "fill": [1, 0.25, 0.2, 0.6], "style": "solid"})
            objects.append({"kind": "text", "x": u["pos"][0] + 25, "y": u["pos"][1] + 25, "text": str(u["n"]),
                            "color": YELLOW, "size": 16,
                            "info": f"{u['n']}: {u['type']} ({u['label']})"})
        objects.append({"kind": "ring", "x": c.x, "y": c.y, "r": LAUNCHER_RING_M + 40, "color": YELLOW,
                        "style": "dash", "info": "SA-6 battery (made up by the probe)"})
        # The run-in: from the edge of the view to just short of the battery, an arrowhead at the end.
        n, e = heading_vec(t.heading)
        start, end = 0.9 * half, 200.0
        a, b = at(-n * start, -e * start), at(-n * end, -e * end)
        head = []
        for s in (-1, 1):
            hn, he = heading_vec(t.heading + 180 + s * 28)
            head.append([b, at(-n * end + hn * 0.06 * half, -e * end + he * 0.06 * half)])
        objects.append({"kind": "line", "points": [a, b], "color": WHITE, "style": "solid2",
                        "info": f"Run-in {t.heading:03.0f} true, from the IP {IP_NM:g} nm out"})
        for h in head:
            objects.append({"kind": "line", "points": h, "color": WHITE, "style": "solid2"})
        objects.append({"kind": "text", **a, "text": f"RUN-IN {t.heading:03.0f}T", "color": WHITE, "size": 14})
        # North arrow in the top right, scale bar bottom left (a quarter of the view, in nm).
        objects.append({"kind": "line", "points": [at(0.20 * half, 0.80 * half), at(0.42 * half, 0.80 * half)],
                        "color": CYAN, "style": "solid2"})
        objects.append({"kind": "text", **at(0.48 * half, 0.78 * half), "text": "N", "color": CYAN, "size": 18})
        bar_nm = 0.25 if across_nm <= 2 else (0.5 if across_nm <= 4 else 1.0)
        y0 = -0.8 * half
        objects.append({"kind": "line", "points": [at(-0.8 * half, y0), at(-0.8 * half, y0 + bar_nm * NM)],
                        "color": CYAN, "style": "solid2"})
        objects.append({"kind": "text", **at(-0.72 * half, y0), "text": f"{bar_nm:g} nm", "color": CYAN, "size": 14})
        panel = ["TARGET: SA-6 battery (probe)", "",
                 *(f"  {u['n']}  {u['label']}  {u['type']}" for u in t.units), "",
                 f"Run-in {t.heading:03.0f} T from the IP, {IP_NM:g} nm",
                 f"Ground {t.ground / FT:.0f} ft", "", f"View {across_nm:g} nm across, {mode}"]
        return {"title": "Target: SA-6 battery", "center": {"x": c.x, "y": c.y}, "scale": across_nm * NM,
                "mode": mode, "panel": panel, "objects": objects}

    # ----- (b) photos -----

    async def take(self, capture: bool, settle_s: float) -> None:
        self.shots = self.target.shots()
        self.started = time.time()
        await self.client("campaignPhoto", {"shots": [{**s, "p": v3(*s["p"]), "x": v3(*s["x"]), "y": v3(*s["y"]),
                                                       "z": v3(*s["z"])} for s in self.shots],
                                            "settle_s": settle_s, "capture": capture})
        self.save_meta()

    def save_meta(self) -> None:
        OUT.mkdir(parents=True, exist_ok=True)
        t = self.target
        meta = {"target": {"center": (t.center.x, t.center.y), "heading": t.heading, "ground": t.ground,
                           "units": t.units},
                "shots": self.shots}
        (OUT / "shots.json").write_text(json.dumps(meta, indent=1))

    async def on_photo(self, detail: str) -> None:
        try:
            r = json.loads(detail)
        except ValueError:
            print(f"PHOTO   {detail}", flush=True)
            return
        print(f"PHOTO   {json.dumps(r)}", flush=True)
        if r.get("step") == "taken" and r.get("file"):
            i = int(r["i"]) - 1
            if not 0 <= i < len(self.shots):
                return
            folder = Path(str(r.get("dir") or "ScreenShots").replace("\\", "/")).name
            src = self.args.saved_games / folder / str(r["file"])
            for _ in range(20):   # DCS may still be writing it
                await asyncio.sleep(0.5)
                try:
                    with Image.open(src) as im:
                        im.load()
                    break
                except OSError:
                    continue
            else:
                print(f"PHOTO   can't read {src}", flush=True)
                return
            OUT.mkdir(parents=True, exist_ok=True)
            raw = OUT / f"{self.shots[i]['name']}_raw{src.suffix}"
            raw.write_bytes(src.read_bytes())
            self.shots[i]["raw"] = raw.name
            self.shots[i]["cam_read_back"] = r.get("cam")
            self.save_meta()
            t = self.target
            out = OUT / f"{self.shots[i]['name']}_fov{self.args.fov:g}.png"
            annotate(raw, out, self.shots[i], {"center": (t.center.x, t.center.y), "heading": t.heading,
                                               "ground": t.ground, "units": t.units}, self.args.fov)
            print(f"PHOTO   saved {out}", flush=True)
        elif r.get("step") == "done":
            print(f"PHOTO   done in {time.time() - self.started:.0f} s; pictures in {OUT}", flush=True)

    # ----- chat -----

    async def command(self, d: dict[str, Any]) -> None:
        pid, words = d.get("player_id"), (d.get("text") or "").split()
        print(f"CHAT    -{' '.join(words)}", flush=True)
        if not words:
            return
        cmd, rest = words[0].lower(), words[1:]
        try:
            if cmd == "help":
                await self.reply(pid, "-sat [nm] [satellite|map|altitude] | -keys | -place [s] | -photo [s] | "
                                      "-at N E | -hdg DEG")
            elif cmd == "sat":
                nm = float(rest[0]) if rest else 1.5
                mode = rest[1].lower() if len(rest) > 1 else "satellite"
                spec = self.target_view(nm, mode)
                await self.client("campaignMap", spec)
                await self.reply(pid, f"target view sent: {nm:g} nm across, {mode}, {len(spec['objects'])} objects")
            elif cmd == "keys":
                await self.client("campaignPhoto", {"keys": True})
                await self.reply(pid, "asked; see the PHOTO line in the probe's output")
            elif cmd in ("place", "photo"):
                s = float(rest[0]) if rest else 3.0
                await self.take(cmd == "photo", s)
                await self.reply(pid, f"{len(self.shots)} shots, holding each {s:g} s"
                                      + (", with screenshots" if cmd == "photo" else ", no screenshots"))
            elif cmd == "at" and len(rest) >= 2:
                self.target = Target((float(rest[0]), float(rest[1])), self.target.heading)
                await self.setup()
                await self.reply(pid, f"battery moved to {rest[0]} nm N, {rest[1]} nm E of {AIRBASE_NAME}")
            elif cmd == "hdg" and rest:
                self.target.heading = float(rest[0]) % 360
                await self.reply(pid, f"run-in now {self.target.heading:03.0f} true")
            else:
                await self.reply(pid, f"unknown: -{' '.join(words)}; try -help")
        except (BridgeError, asyncio.TimeoutError, ValueError, IndexError) as e:
            await self.reply(pid, f"-{' '.join(words)} failed: {e}")


async def main(args: argparse.Namespace) -> None:
    probe = Probe(args)
    bridge = Bridge(probe.on_message, probe.on_hello, probe.on_disconnect, port=args.port)
    await bridge.start()
    print(f"listening on 127.0.0.1:{bridge.port}; host campaign-dev/campaign-p20.miz (MULTIPLAYER > New server), "
          f"stay a spectator, type -help in chat", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=7341)
    ap.add_argument("--at", type=float, nargs=2, default=(1.5, 0.0), metavar=("N", "E"),
                    help=f"the battery, nm north and east of {AIRBASE_NAME} (default 1.5 0)")
    ap.add_argument("--heading", type=float, default=75.0, help="the run-in, degrees true (default 75)")
    ap.add_argument("--fov", default="70", help="the camera's horizontal field of view assumed for the drawing "
                                                "(degrees); with --overlay, a comma-separated list")
    ap.add_argument("--saved-games", type=Path, default=SAVED, help="DCS's Saved Games folder (for the screenshots)")
    ap.add_argument("--overlay", type=Path, help="redraw a run's photos (its folder) at each --fov and exit")
    a = ap.parse_args()
    if a.overlay:
        overlay_dir(a.overlay, [float(f) for f in str(a.fov).split(",")])
    else:
        a.fov = float(str(a.fov).split(",")[0])
        logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
        try:
            asyncio.run(main(a))
        except KeyboardInterrupt:
            pass
