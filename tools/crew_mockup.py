"""A mockup of item 49's ground crew: a row of parked jets at Khalkhalah, each with one of the sets
in campaign/ground_crew.py round it. Host the mission from your DCS (MULTIPLAYER > New server);
the campaign server must not be running (this listens on its port).

    python3 -m tools.crew_mockup [--jets 8] [--seed 0]

It builds campaign-dev/campaign-crew.miz (the mission bridge, nothing else). Once the mission
connects it parks ``--jets`` static Hornets on free spots near the middle of the base, nose to the
taxiway as the stand-ins are, and dresses each: the first four with "before start", "arming",
"fuelling" and "parked" in turn, the rest picked at random; jets in hardened shelters get the
"shelter" set. Each jet has an F10 mark naming its set. A crash truck and a refueller stand on clear
ground near the row. F10 > Other > Campaign:

  New mix    everything again with the next seed
  Day/night  the night variants (the light cart on) or not
  Clear      remove it all

Look from the F11 free camera (spectators too). Printed: each jet's spot, set and items, and what
DCS refused.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import math
import random
from pathlib import Path
from typing import Any

from campaign import ground_crew as gc
from campaign import model_boxes, taxinet
from campaign import ride as plan_ride
from campaign.bridge import Bridge, BridgeError, Connection
from campaign.catalog import COUNTRY_FOR_SIDE
from campaign.model import Pos, Side
from campaign.parking import SHELTER, size_from, stands_from, usable_spots
from campaign.protocol import Envelope, Hello, Src, as_list
from tools.build_test_missions import AIRBASE_NAME, DEFAULT_TEMPLATE, SAVED_GAMES, build
from tools.extract_theater import DCS_DIR

HORNET = "FA-18C_hornet"
MISSION = "campaign-crew.miz"
SHOWCASE = ("before start", "arming", "fuelling", "parked")
DRAW_ID = 5100
MENU = [{"label": "New mix", "key": "mix"}, {"label": "Day/night", "key": "night"}, {"label": "Clear", "key": "clear"}]
HOOKS_WAIT_S = 10.0       # for the stand sizes (shelters) from the Hooks
LOOK_M = 60.0             # buildings this close to a jet are kept clear of (or it's in one: a shelter)


class Mockup:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.seed = args.seed
        self.night: bool | None = None     # None: from the mission's time of day
        self.mission: Connection | None = None
        self.hooks: Connection | None = None
        self.statics: list[str] = []
        self.marks: list[int] = []
        self.net: taxinet.TaxiNet | None = None
        self.boxes = model_boxes.load(model_boxes.path_for("Syria"))
        self.lock = asyncio.Lock()

    def build_mission(self) -> None:
        path = build(self.args.template, self.args.missions_dir, MISSION, "lua/mission/campaign_bridge.lua", "",
                     "Load campaign bridge", None, True, None, None, None)
        print(f"MISSION {path}", flush=True)

    # ----- the bridge -----

    def on_hello(self, conn: Connection, hello: Hello, new_run: bool) -> None:
        print(f"HELLO   {conn.src} new_run={new_run}", flush=True)
        if conn.src == Src.MISSION:
            self.mission = conn
            self.statics, self.marks = [], []
            asyncio.create_task(self.setup(conn))
        elif conn.src == Src.HOOKS:
            self.hooks = conn

    def on_disconnect(self, conn: Connection) -> None:
        print(f"DISCONNECT {conn.src}", flush=True)
        if conn is self.mission:
            self.mission = None
        if conn is self.hooks:
            self.hooks = None

    def on_message(self, conn: Connection, env: Envelope) -> None:
        if env.type == "event" and env.data.get("kind") == "menu_select":
            asyncio.create_task(self.menu(conn, str(env.data.get("key"))))

    async def say(self, conn: Connection, text: str) -> None:
        print(f"SAY     {text}", flush=True)
        try:
            await conn.call("message", {"audience": "all", "text": text, "duration": 20})
        except (BridgeError, asyncio.TimeoutError):
            pass

    async def setup(self, conn: Connection) -> None:
        try:
            await conn.call("menu", {"audience": "all", "items": MENU})
        except (BridgeError, asyncio.TimeoutError) as e:
            print(f"menu failed: {e}", flush=True)
        for _ in range(int(HOOKS_WAIT_S * 2)):
            if self.hooks is not None:
                break
            await asyncio.sleep(0.5)
        await self.arrange(conn)

    async def menu(self, conn: Connection, key: str) -> None:
        if key == "mix":
            self.seed += 1
            await self.arrange(conn)
        elif key == "night":
            self.night = not await self.is_night(conn)
            await self.arrange(conn)
        elif key == "clear":
            async with self.lock:
                await self.clear(conn)
            await self.say(conn, "Mockup cleared.")

    # ----- the mockup -----

    async def clear(self, conn: Connection) -> None:
        for name in self.statics:
            try:
                await conn.call("remove_static", {"name": name})
            except (BridgeError, asyncio.TimeoutError):
                pass
        if self.marks:
            try:
                await conn.call("undraw", {"ids": self.marks})
            except (BridgeError, asyncio.TimeoutError):
                pass
        self.statics, self.marks = [], []

    async def is_night(self, conn: Connection) -> bool:
        if self.night is not None:
            return self.night
        try:
            info = await conn.call("query", {"what": "mission"})
            hour = float(info.get("abs") or 43200) % 86400 / 3600
            return hour < 6.5 or hour >= 18.5
        except (BridgeError, asyncio.TimeoutError, TypeError, ValueError):
            return False

    async def spots(self, conn: Connection) -> tuple[Pos, list[dict[str, Any]]]:
        ab = await conn.call("query", {"what": "airbase", "airbase": AIRBASE_NAME})
        centre = Pos(ab["pos"]["x"], ab["pos"]["y"])
        res = await conn.call("query", {"what": "parking", "airbase": AIRBASE_NAME, "free_only": True})
        stands = None
        if self.hooks is not None:
            try:
                stands = stands_from(await self.hooks.call("stands", {"airdrome_id": int(ab["id"])}))
            except (BridgeError, asyncio.TimeoutError) as e:
                print(f"no stand sizes ({e}): no shelters", flush=True)
        size = size_from(await conn.call("query", {"what": "type_size", "type": HORNET}))
        fits = usable_spots(res.get("spots") or [], stands, size)
        if not fits:
            raise ValueError(f"no free parking at {AIRBASE_NAME} that a Hornet fits")

        def at(s: dict[str, Any]) -> Pos:
            return Pos(s["pos"]["x"], s["pos"]["y"])
        first = min(fits, key=lambda s: math.hypot(at(s).x - centre.x, at(s).y - centre.y))
        row = sorted(fits, key=lambda s: math.hypot(at(s).x - at(first).x, at(s).y - at(first).y))
        if self.net is None:
            found = await asyncio.to_thread(taxinet.find, DCS_DIR, "Syria", AIRBASE_NAME, centre)
            self.net = found[0] if found else None
            if self.net is None:
                print("no taxiways: every jet faces north", flush=True)
        return centre, row[:self.args.jets]

    async def spawn(self, conn: Connection, name: str, p: gc.Placed) -> bool:
        try:
            await conn.call("spawn_static", {"country": COUNTRY_FOR_SIDE[Side.BLUE], "static": {
                "name": name, "type": p.type, "category": p.category, "x": p.pos.x, "y": p.pos.y,
                "heading": p.heading, **({"livery_id": ""} if p.category == "Planes" else {})}})
            self.statics.append(name)
            return True
        except (BridgeError, asyncio.TimeoutError) as e:
            print(f"  REFUSED {name} ({p.type}): {e}", flush=True)
            return False

    async def mark(self, conn: Connection, pos: Pos, text: str) -> None:
        did = DRAW_ID + len(self.marks)
        try:
            await conn.call("draw", {"id": did, "audience": "all", "shape": "mark", "read_only": True,
                                     "pos": {"x": pos.x, "y": pos.y}, "text": text})
            self.marks.append(did)
        except (BridgeError, asyncio.TimeoutError) as e:
            print(f"mark failed: {e}", flush=True)

    async def arrange(self, conn: Connection) -> None:
        async with self.lock:
            try:
                await self.clear(conn)
                await self._arrange(conn)
            except (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as e:
                await self.say(conn, f"Mockup failed: {e}")

    async def _arrange(self, conn: Connection) -> None:
        night = await self.is_night(conn)
        _, row = await self.spots(conn)
        rng = random.Random(self.seed)
        jets = []
        for s in row:
            p = Pos(s["pos"]["x"], s["pos"]["y"])
            h = plan_ride.parked_heading(self.net, p)
            jets.append((s, p, 0.0 if h is None else h))
        taken = [gc.jet_footprint(HORNET, p, h) for _, p, h in jets]
        print(f"MOCKUP seed {self.seed}, {'night' if night else 'day'}: {len(jets)} jets at {AIRBASE_NAME}", flush=True)
        counts: dict[str, int] = {}
        open_i = 0
        for i, ((s, p, h), outline) in enumerate(zip(jets, taken), 1):
            jet = gc.Placed(HORNET, "Planes", p, h, outline.circles)
            await self.spawn(conn, f"Mockup jet {i}", jet)
            buildings = await self.buildings(conn, p)
            inside = gc.shelter_of(p, buildings)
            shelter = inside is not None or s.get("type") == SHELTER
            if shelter:
                crew = gc.SETS["shelter"]
            else:
                crew = gc.SETS[SHOWCASE[open_i]] if open_i < len(SHOWCASE) else gc.pick(rng, "any")
                open_i += 1
            mirror = rng.random() < 0.5
            items = gc.layout(crew, p, h, rng, night=night, mirror=mirror, taken=taken, buildings=buildings,
                              shelter=inside)
            made = [it.type for k, it in enumerate(items, 1) if await self.spawn(conn, f"Mockup crew {i}-{k}", it)]
            counts[crew.name] = counts.get(crew.name, 0) + 1
            await self.mark(conn, p, f"Mockup {i}: {crew.name}{' (mirrored)' if mirror else ''}")
            where = "open"
            if inside is not None:
                c = inside.corners or []
                dims = (f"{math.hypot(c[1].x - c[0].x, c[1].y - c[0].y):.0f} x "
                        f"{math.hypot(c[2].x - c[1].x, c[2].y - c[1].y):.0f} m") if len(c) == 4 else f"r {inside.radius:.0f} m"
                where = f"in {inside.type or 'a building'}, {dims}, spot type {s.get('type')}"
            elif shelter:
                where = "shelter spot, no building found"
            print(f"  jet {i}: spot {s.get('term')} ({where}), {len(buildings)} buildings near, heading "
                  f"{math.degrees(h):.0f}, {crew.name}{' mirrored' if mirror else ''}: {', '.join(made) or 'nothing'}",
                  flush=True)
        await self.extras(conn, [p for _, p, _ in jets], jets[0][2] if jets else 0.0, rng)
        await self.say(conn, f"Mockup (seed {self.seed}, {'night' if night else 'day'}): {len(jets)} jets at "
                             f"{AIRBASE_NAME}, " + ", ".join(f"{n} {k}" for k, n in counts.items())
                             + ". F10 marks name each set. F10 > Other > Campaign: New mix, Day/night, Clear.")

    async def buildings(self, conn: Connection, p: Pos) -> list[plan_ride.Footprint]:
        try:
            res = await conn.call("query", {"what": "footprints", "center": {"x": p.x, "y": p.y}, "radius": LOOK_M,
                                            "scenery_only": True})
        except (BridgeError, asyncio.TimeoutError) as e:
            print(f"  footprints failed: {e}", flush=True)
            return []
        return plan_ride.footprints((o for o in as_list((res or {}).get("found")) if isinstance(o, dict)), self.boxes)

    async def extras(self, conn: Connection, jets: list[Pos], heading: float, rng: random.Random) -> None:
        """A crash truck and a refueller on clear ground near the row."""
        if not jets:
            return
        c = Pos(sum(p.x for p in jets) / len(jets), sum(p.y for p in jets) / len(jets))
        res = await conn.call("query", {"what": "clear_spots", "points": [{"x": c.x, "y": c.y}] * 2,
                                        "radius": 7, "max": 400, "spacing": 25})
        for k, (spot, kind) in enumerate(zip(res.get("spots") or [], (rng.choice(("P20_01", "AS32-p25")), "r11_volvo")), 1):
            if not isinstance(spot, dict) or spot.get("none"):
                print(f"  no clear ground for the {kind}", flush=True)
                continue
            cat, ln, wd = gc.TYPES[kind]
            p = Pos(float(spot["x"]), float(spot["y"]))
            if await self.spawn(conn, f"Mockup extra {k}", gc.Placed(kind, cat, p, heading, gc.outline(p, heading, ln, wd))):
                print(f"  extra: {kind}, {math.hypot(p.x - c.x, p.y - c.y):.0f} m from the row's middle", flush=True)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    ap.add_argument("--missions-dir", type=Path, default=SAVED_GAMES / "Missions" / "campaign-dev")
    ap.add_argument("--port", type=int, default=7341)
    ap.add_argument("--jets", type=int, default=8)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    m = Mockup(args)
    m.build_mission()
    bridge = Bridge(m.on_message, m.on_hello, m.on_disconnect, port=args.port)
    await bridge.start()
    print(f"listening on 127.0.0.1:{bridge.port}; host campaign-dev/{MISSION} (MULTIPLAYER > New server)", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
