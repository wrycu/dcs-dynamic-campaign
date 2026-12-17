"""A mockup of an airfield's works (campaign/airfield_works.py) in DCS, and a gallery that measures
their types. Host the mission from your DCS (MULTIPLAYER > New server); the campaign server must
not be running (this listens on its port).

    python3 -m tools.works_mockup [--airbase Khalkhalah] [--side red] [--seed 0]

It builds campaign-dev/campaign-works.miz (the mission bridge, nothing else). Once the mission
connects it lays the works at the first airbase of --airbases where they'd go, each with an F10
mark naming it. F10 > Other > Campaign:

  At the base   the airbase's works where they'd go (the next seed: another layout): its parking
                and buildings from DCS, its taxiways from DCS's files, each work's ground
                checked by DCS (no road, building, water or slope under it)
  Next airbase  the same at the next airbase of --airbases
  Works row     the row again (the next seed: other picks where a part may be one of several types)
  Gallery       every type the works use, in rows on clear ground near the base, each marked;
                each one's size measured (printed, and written to build/works/measured.json)
  Clear         remove it all

Look from the F11 free camera (spectators too). Printed: each work, its statics, and what DCS refused.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from campaign import airfield_works as aw
from campaign import model_boxes, taxinet
from campaign import ride as plan_ride
from campaign.bridge import Bridge, BridgeError, Connection
from campaign.catalog import COUNTRY_FOR_SIDE
from campaign.ground_crew import Placed, outline
from campaign.base_works import free_posts, take_posts
from campaign.ground_spawn import build_ground_spawn
from campaign.ground_war import garrison_for
from campaign.model import GroundOrder, GroundRole, GroundUnit, ObjectiveType, Pos, Side
from campaign.protocol import Envelope, Hello, Src, as_list
from tools.build_test_missions import DEFAULT_TEMPLATE, SAVED_GAMES, build
from tools.extract_theater import DCS_DIR

ROOT = Path(__file__).resolve().parent.parent
MISSION = "campaign-works.miz"
DRAW_ID = 5300
MENU = [{"label": "At the base", "key": "layout"}, {"label": "Next airbase", "key": "next"},
        {"label": "Destroy own stores (destroy)", "key": "kill_destroy"},
        {"label": "Destroy own stores (explosion)", "key": "kill_explode"},
        {"label": "Works row", "key": "row"}, {"label": "Gallery", "key": "gallery"}, {"label": "Clear", "key": "clear"}]
# The scenario's airbases, red then blue (DCS's names).
AIRBASES = ("Khalkhalah", "Shayrat", "Sayqal", "Al-Dumayr", "Damascus", "Mezzeh", "Marj Ruhayyil", "Tha'lah",
            "An Nasiriyah", "Al Qusayr", "Muwaffaq Salti", "King Abdullah II", "Prince Hassan", "Marka",
            "King Hussein Air College", "Ramat David")
EXPLODE_KG = (25, 75, 200, 500, 1000)   # the explosion test: each store blown up with these in turn until it's gone
ROW_WIDTH_M = 450.0         # the works row wraps at this width
ROW_GAP_M = 20.0            # between works in the row
ROW_OUT_M = 1800.0          # the row this far out from the airbase's middle, on clear ground
GROUNDS_M = 4000.0          # buildings this far from the airbase are looked for
GALLERY_ROW_M = 120.0
MEASURED = ROOT / "build" / "works" / "measured.json"


class Mockup:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.seed = args.seed
        self.side = Side.RED if args.side == "red" else Side.BLUE
        # What each action put in DCS (row, layout, gallery): an action replaces only its own.
        self.statics: dict[str, list[str]] = {}
        self.marks: dict[str, list[int]] = {}
        self.groups: dict[str, list[str]] = {}   # ...and its live groups (the garrison)
        self.group = "row"
        self.next_mark = DRAW_ID
        self.airbases = [a.strip() for a in args.airbases.split(",") if a.strip()]
        self.base_i = 0
        self.grounds: dict[str, aw.Ground] = {}
        self.own_stores: dict[str, list[tuple[dict, tuple[str, str]]]] = {}
        self.boxes = model_boxes.load(model_boxes.path_for("Syria"))
        self.lock = asyncio.Lock()

    def build_mission(self) -> None:
        path = build(self.args.template, self.args.missions_dir, MISSION, "lua/mission/campaign_bridge.lua", "",
                     "Load campaign bridge", None, True, None, None, None)
        print(f"MISSION {path}", flush=True)

    def on_hello(self, conn: Connection, hello: Hello, new_run: bool) -> None:
        print(f"HELLO   {conn.src} new_run={new_run}", flush=True)
        if conn.src == Src.MISSION:
            self.statics, self.marks, self.groups = {}, {}, {}
            asyncio.create_task(self.setup(conn))

    def on_disconnect(self, conn: Connection) -> None:
        print(f"DISCONNECT {conn.src}", flush=True)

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
        await self.run(conn, self.layout, "layout")

    async def menu(self, conn: Connection, key: str) -> None:
        if key == "row":
            self.seed += 1
            await self.run(conn, self.row, "row")
        elif key == "layout":
            self.seed += 1
            await self.run(conn, self.layout, "layout")
        elif key == "next":
            self.base_i = (self.base_i + 1) % len(self.airbases)
            await self.run(conn, self.layout, "layout")
        elif key in ("kill_destroy", "kill_explode"):
            async with self.lock:
                await self.kill_stores(conn, "destroy" if key == "kill_destroy" else "explode")
        elif key == "gallery":
            await self.run(conn, self.gallery, "gallery")
        elif key == "clear":
            async with self.lock:
                for g in list(self.statics) + list(self.marks) + list(self.groups):
                    await self.clear(conn, g)
            await self.say(conn, "Mockup cleared.")

    async def run(self, conn: Connection, what, group: str) -> None:
        """An action: what it put in DCS before goes first (only its own)."""
        async with self.lock:
            try:
                await self.clear(conn, group)
                await asyncio.sleep(1.5)   # DCS removes them a moment later: until then they're in the way of the new ones
                self.group = group
                await what(conn)
            except (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as e:
                await self.say(conn, f"Mockup failed: {e}")

    async def clear(self, conn: Connection, group: str) -> None:
        for name in self.groups.pop(group, []):
            try:
                await conn.call("despawn_group", {"group": name})
            except (BridgeError, asyncio.TimeoutError):
                pass
        for name in self.statics.pop(group, []):
            try:
                await conn.call("remove_static", {"name": name})
            except (BridgeError, asyncio.TimeoutError):
                pass
        marks = self.marks.pop(group, [])
        if marks:
            try:
                await conn.call("undraw", {"ids": marks})
            except (BridgeError, asyncio.TimeoutError):
                pass

    async def spawn(self, conn: Connection, name: str, p: Placed) -> bool:
        try:
            await conn.call("spawn_static", {"country": COUNTRY_FOR_SIDE[self.side], "static": {
                "name": name, "type": p.type, "category": p.category, "x": p.pos.x, "y": p.pos.y,
                "heading": p.heading}})
            self.statics.setdefault(self.group, []).append(name)
            return True
        except (BridgeError, asyncio.TimeoutError) as e:
            print(f"  REFUSED {name} ({p.type}): {e}", flush=True)
            return False

    async def mark(self, conn: Connection, pos: Pos, text: str) -> None:
        did = self.next_mark
        self.next_mark += 1
        try:
            await conn.call("draw", {"id": did, "audience": "all", "shape": "mark", "read_only": True,
                                     "pos": {"x": pos.x, "y": pos.y}, "text": text})
            self.marks.setdefault(self.group, []).append(did)
        except (BridgeError, asyncio.TimeoutError) as e:
            print(f"mark failed: {e}", flush=True)

    # ----- the base -----

    @property
    def airbase(self) -> str:
        return self.airbases[self.base_i]

    async def ground_of(self, conn: Connection) -> aw.Ground:
        name = self.airbase
        if name in self.grounds:
            return self.grounds[name]
        ab = await conn.call("query", {"what": "airbase", "airbase": name})
        centre = Pos(ab["pos"]["x"], ab["pos"]["y"])
        found = await asyncio.to_thread(taxinet.find, DCS_DIR, "Syria", name, centre)
        if not found:
            raise ValueError(f"no taxiways for {name}")
        res = await conn.call("query", {"what": "parking", "airbase": name})
        stands = [Pos(s["pos"]["x"], s["pos"]["y"]) for s in as_list(res.get("spots")) if isinstance(s, dict)]
        print(f"BASE    {name}: {len(stands)} parking spots; looking for buildings within {GROUNDS_M:.0f} m...", flush=True)
        res = await conn.call("query", {"what": "footprints", "center": {"x": centre.x, "y": centre.y},
                                        "radius": GROUNDS_M, "scenery_only": True, "keep_unboxed": True,
                                        "limit": 6000}, timeout=180)
        objs = [o for o in as_list((res or {}).get("found")) if isinstance(o, dict)]
        blds = plan_ride.footprints(objs, self.boxes)
        print(f"BASE    {len(blds)} buildings and other scenery", flush=True)
        g = self.grounds[name] = aw.Ground.of(found[0], stands, blds)
        # The airfield's own stores (map objects that count as its fuel and ammunition): marked.
        self.own_stores[name] = [(o, aw.scenery_stores(g, [o])) for o in objs]
        self.own_stores[name] = [(o, v[str(o["id"])]) for o, v in self.own_stores[name] if v]
        counts: dict[str, int] = {}
        for o in objs:
            counts[str(o.get("type"))] = counts.get(str(o.get("type")), 0) + 1
        print("SCENERY " + ", ".join(f"{t} {n}" for t, n in sorted(counts.items())), flush=True)
        print(f"STORES  {name}'s own: " + (", ".join(f"{st} {t}" for _, (st, t) in self.own_stores[name]) or "none"),
              flush=True)
        return g

    async def layout(self, conn: Connection) -> None:
        g = await self.ground_of(conn)
        works = await asyncio.to_thread(aw.plan, g, self.side, str(self.seed), self.airbase)
        # DCS checks the ground under each: water, slope, anything there. Moved to clear ground
        # within a little, or left out.
        checks = []
        for w in works:
            r = aw.KINDS[w.kind].radius * 0.8
            one = await conn.call("query", {"what": "clear_spots", "no_roads": True, "radius": r, "points": [{"x": w.pos.x, "y": w.pos.y}],
                                            "spacing": 1, "max": 60}, timeout=60)
            spot = (as_list(one.get("spots")) or [{"none": True}])[0]
            checks.append(spot)
        n_items, kept = 0, 0
        laid: list[aw.Work] = []
        for i, (w, spot) in enumerate(zip(works, checks), 1):
            if not isinstance(spot, dict) or spot.get("none"):
                print(f"  work {i} {w.kind}: no clear ground, left out ({spot.get('why') if isinstance(spot, dict) else ''})", flush=True)
                await self.mark(conn, w.pos, f"{w.kind}: no clear ground")
                continue
            moved = math.hypot(spot["x"] - w.pos.x, spot["y"] - w.pos.y)
            if moved > 0.5:
                dx, dy = spot["x"] - w.pos.x, spot["y"] - w.pos.y
                w.items = [Placed(it.type, it.category, Pos(it.pos.x + dx, it.pos.y + dy), it.heading,
                                  tuple((Pos(c.x + dx, c.y + dy), r) for c, r in it.circles)) for it in w.items]
                w.pos = Pos(spot["x"], spot["y"])
                w.posts = [aw.Post(p.role, Pos(p.pos.x + dx, p.pos.y + dy)) for p in w.posts]
            laid.append(w)
            made = [it.type for k, it in enumerate(w.items, 1) if await self.spawn(conn, f"Works {i}-{k}", it)]
            n_items += len(made)
            kept += 1
            await self.mark(conn, w.pos, f"{i}. {w.kind}: {w.variant}" + (f" (moved {moved:.0f} m)" if moved > 0.5 else ""))
            print(f"  work {i} {w.kind}: {w.variant}{f' moved {moved:.0f} m ({spot.get('why')})' if moved > 0.5 else ''}: {len(made)} of "
                  f"{len(w.items)} statics", flush=True)
        for o, (store, t) in self.own_stores.get(self.airbase, []):
            await self.mark(conn, Pos(float(o["pos"]["x"]), float(o["pos"]["y"])), f"its own {store}: {t}")
        await self.garrison(conn, laid, g.centre())
        await self.say(conn, f"Works at {self.airbase} (seed {self.seed}, {self.side.name.lower()}): {kept} of "
                             f"{len(works)} works, {n_items} statics. F10 marks name each. F10 > Other > Campaign: "
                             f"At the base (another layout), Next airbase, Works row, Gallery, Clear.")

    async def garrison(self, conn: Connection, works: list[aw.Work], centre: Pos) -> None:
        """The base's garrison (the campaign's, for an airbase of the side) on its posts in the works,
        as the campaign posts it: live units, but on the player's side (they'd shoot otherwise).
        Those without a post (the campaign stands them on a ring 1.5 km out) are left out."""
        comp = garrison_for(SimpleNamespace(type=ObjectiveType.AIRBASE, id=self.airbase), self.side, str(self.seed))
        u = GroundUnit("works_garrison", self.side, "garrison", GroundRole.GARRISON, dict(comp), centre, None,
                       GroundOrder.HOLD, full_composition=dict(comp), ring_m=1500)
        u.posts = take_posts(free_posts(works), comp, self.side)
        data = build_ground_spawn(u).data
        on_posts = {(round(p.x, 1), round(p.y, 1)) for v in u.posts.values() for p in v}
        data["group"]["units"] = [x for x in data["group"]["units"] if (x["x"], x["y"]) in on_posts]
        data["country"] = COUNTRY_FOR_SIDE[Side.BLUE]
        posted = {t: len(v) for t, v in u.posts.items()}
        print("GARRISON " + ", ".join(f"{posted.get(t, 0)} of {n} {t}" for t, n in sorted(comp.items())) + " on posts",
              flush=True)
        if not data["group"]["units"]:
            return
        try:
            await conn.call("spawn_group", data)
            self.groups.setdefault(self.group, []).append(data["group"]["name"])
        except (BridgeError, asyncio.TimeoutError) as e:
            print(f"  garrison refused: {e}", flush=True)

    async def kill_stores(self, conn: Connection, how: str) -> None:
        """Each of the airbase's own stores destroyed by script (``how``): does DCS do it?"""
        stores = self.own_stores.get(self.airbase, [])
        if not stores:
            await self.say(conn, f"No own stores known at {self.airbase}: At the base first.")
            return
        if how == "destroy":
            for o, (store, t) in stores:
                try:
                    res = await conn.call("destroy_scenery", {"id": o["id"], "pos": o["pos"], "how": how})
                except (BridgeError, asyncio.TimeoutError) as e:
                    res = {"error": str(e)}
                print(f"  {how} {store} {t} ({o['id']}): {res}", flush=True)
        else:   # explosions, from small up, until each is destroyed
            for o, (store, t) in stores:
                for power in EXPLODE_KG:
                    try:
                        await conn.call("destroy_scenery", {"id": o["id"], "pos": o["pos"], "how": "explode",
                                                            "power": power})
                        await asyncio.sleep(2)
                        res = await conn.call("destroy_scenery", {"id": o["id"], "pos": o["pos"], "how": "none"})
                    except (BridgeError, asyncio.TimeoutError) as e:
                        print(f"  {store} {t} ({o['id']}): {e}", flush=True)
                        break
                    life = res.get("life_before")
                    print(f"  {store} {t} ({o['id']}): {power} kg -> {'gone' if not res.get('found') else f'life {life}'}",
                          flush=True)
                    if not res.get("found") or (life is not None and life <= 0):
                        break
        await self.say(conn, f"{how}: {len(stores)} of {self.airbase}'s own stores tried. Look at them; the "
                             f"terminal says what DCS said.")

    # ----- the row -----

    async def open_ground(self, conn: Connection, g: aw.Ground) -> tuple[Pos, float]:
        """Clear ground ROW_OUT_M off the airbase, beyond its farthest edge; the heading from it
        back towards the airbase (the works' fronts face that way)."""
        c = g.centre()
        spots = aw.candidates(g, 60)
        far = max(spots, key=lambda s: math.hypot(s.pos.x - c.x, s.pos.y - c.y)).pos if spots else Pos(c.x + 1, c.y)
        d = math.hypot(far.x - c.x, far.y - c.y) or 1.0
        want = Pos(c.x + (far.x - c.x) / d * ROW_OUT_M, c.y + (far.y - c.y) / d * ROW_OUT_M)
        res = await conn.call("query", {"what": "clear_spots", "no_roads": True, "radius": 40, "points": [{"x": want.x, "y": want.y}],
                                        "spacing": 1, "max": 1500}, timeout=60)
        spot = (as_list(res.get("spots")) or [{"none": True}])[0]
        at = want if not isinstance(spot, dict) or spot.get("none") else Pos(spot["x"], spot["y"])
        return at, math.atan2(c.y - at.y, c.x - at.x)

    async def row(self, conn: Connection) -> None:
        import random
        g = await self.ground_of(conn)
        at, h = await self.open_ground(conn, g)
        fx, fy = math.cos(h), math.sin(h)
        rx, ry = -fy, fx
        rng = random.Random(self.seed)
        right, fwd, depth = 0.0, 0.0, 0.0
        n_works, n_items = 0, 0
        for kind in aw.KINDS.values():
            for v in kind.variants:
                r = kind.radius
                if right > 0 and right + 2 * r > ROW_WIDTH_M:
                    fwd -= depth + ROW_GAP_M
                    right, depth = 0.0, 0.0
                c = Pos(at.x + fx * (fwd - r) + rx * (right + r), at.y + fy * (fwd - r) + ry * (right + r))
                right += 2 * r + ROW_GAP_M
                depth = max(depth, 2 * r)
                # Clear ground under it (no road, building or slope; nothing of the row's already
                # there), the nearest within ROW_GAP_M... or farther if it must.
                res = await conn.call("query", {"what": "clear_spots", "no_roads": True, "radius": r, "points": [{"x": c.x, "y": c.y}],
                                                "spacing": 1, "max": 400}, timeout=60)
                spot = (as_list(res.get("spots")) or [{"none": True}])[0]
                if isinstance(spot, dict) and not spot.get("none"):
                    c = Pos(spot["x"], spot["y"])
                items = aw.lay(v(), c, h, self.side, rng, full=True)
                n_works += 1
                made = [it.type for k, it in enumerate(items, 1) if await self.spawn(conn, f"Row {n_works}-{k}", it)]
                n_items += len(made)
                name = f"{kind.name}: {aw.variant_name(v)}"
                await self.mark(conn, Pos(c.x + fx * (r + 3), c.y + fy * (r + 3)), f"{n_works}. {name}")
                print(f"  {n_works:2}. {name}: {len(made)} of {len(items)} statics: {', '.join(made)}", flush=True)
        await self.say(conn, f"Works row (seed {self.seed}, {self.side.name.lower()}): {n_works} works, {n_items} "
                             f"statics, {ROW_OUT_M / 1852:.1f} nm off {self.airbase}. Each one's F10 mark is at its "
                             f"front (where its taxiway would be). F10 > Other > Campaign: Works row, At the base, "
                             f"Gallery, Clear.")

    # ----- the gallery -----

    async def gallery(self, conn: Connection) -> None:
        g = await self.ground_of(conn)
        types = sorted(aw.TYPES)
        spots = aw.candidates(g, 70)
        if not spots:
            raise ValueError("no open ground for the gallery")
        centre = g.centre()
        s = max(spots, key=lambda s: math.hypot(s.pos.x - centre.x, s.pos.y - centre.y))
        h = s.heading
        fx, fy = math.cos(h), math.sin(h)
        rx, ry = -fy, fx
        fwd, right, row_depth = -50.0, -GALLERY_ROW_M / 2, 0.0
        placed: list[tuple[str, Pos]] = []
        for t in types:
            cat, ln, wd = aw.TYPES[t]
            if right + wd > GALLERY_ROW_M / 2:
                fwd += row_depth + 6
                right, row_depth = -GALLERY_ROW_M / 2, 0.0
            p = Pos(s.pos.x + fx * (fwd + ln / 2) + rx * (right + wd / 2), s.pos.y + fy * (fwd + ln / 2) + ry * (right + wd / 2))
            right += wd + 4
            row_depth = max(row_depth, ln)
            if await self.spawn(conn, f"Gallery {t}", Placed(t, cat, p, h, outline(p, h, ln, wd))):
                placed.append((t, p))
        await asyncio.sleep(1.0)
        measured: dict[str, Any] = {}
        for t, p in placed:
            try:
                res = await conn.call("query", {"what": "footprints", "center": {"x": p.x, "y": p.y}, "radius": 1.5,
                                                "match": [t]})
            except (BridgeError, asyncio.TimeoutError) as e:
                print(f"  {t}: not measured ({e})", flush=True)
                continue
            hit = next((o for o in as_list(res.get("found")) if isinstance(o, dict) and o.get("type") == t
                        and o.get("length")), None)
            guess = aw.TYPES[t]
            if hit:
                # How far its box's middle is from where it was put (its origin), along its heading and right.
                box = [c for c in as_list(hit.get("box")) if isinstance(c, dict)]
                off_f = off_r = 0.0
                if box:
                    mx, my = sum(c["x"] for c in box) / len(box) - p.x, sum(c["y"] for c in box) / len(box) - p.y
                    off_f, off_r = mx * fx + my * fy, mx * rx + my * ry
                measured[t] = [round(float(hit["length"]), 1), round(float(hit["width"]), 1),
                               round(float(hit.get("height") or 0), 1), round(off_f, 1), round(off_r, 1)]
                off = f", box {off_f:+.1f} fwd {off_r:+.1f} right of its origin" if abs(off_f) + abs(off_r) > 0.5 else ""
                print(f"  {t:32} {measured[t][0]:5.1f} x {measured[t][1]:4.1f} m, {measured[t][2]:4.1f} high{off} "
                      f"(table {guess[1]} x {guess[2]})", flush=True)
            else:
                print(f"  {t:32} no box from DCS", flush=True)
            await self.mark(conn, p, t)
        MEASURED.parent.mkdir(parents=True, exist_ok=True)
        MEASURED.write_text(json.dumps({"made": [t for t, _ in placed], "refused": [t for t in types
                                        if t not in {x for x, _ in placed}], "sizes": measured}, indent=1))
        await self.say(conn, f"Gallery: {len(placed)} of {len(types)} types made, {len(measured)} measured "
                             f"({MEASURED.name}). Each is marked on the F10 map.")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    ap.add_argument("--missions-dir", type=Path, default=SAVED_GAMES / "Missions" / "campaign-dev")
    ap.add_argument("--port", type=int, default=7341)
    ap.add_argument("--airbases", default=",".join(AIRBASES),
                    help="DCS airbase names, comma-separated: the first laid on connect, Next airbase steps on")
    ap.add_argument("--side", default="red", choices=("red", "blue"))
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
