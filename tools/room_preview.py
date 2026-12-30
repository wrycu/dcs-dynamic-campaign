"""Draw the briefing room's whiteboard and map screen (campaign/room.py) from the campaign save, without DCS.

    python3 -m tools.room_preview                  # nobody's flight: the ones to join
    python3 -m tools.room_preview "Enfield 7"      # as that flight's lead sees it

Writes build/room.png. It runs the client script's and the room's own Lua (tests/lua/test_room.lua) and
draws the elements they make, so what's wrong there is wrong here; only DCS's fonts are guessed. The save
is only read.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from campaign import persist, room
from campaign.geography import load_geography
from campaign.model import Side
from campaign.scenario_file import load_scenario_def
from campaign.seats import free_seats
from campaign.server import AIRBASES_CACHE
from campaign.settings import ServerConfig
from campaign.theater import load_theater, theater_dir
from campaign.picture import Picture, territory
from tests.test_room import run_screen
from tools import room_install
from tools.extract_payloads import DEFAULT_DCS

ROOT = Path(__file__).resolve().parent.parent
PX = 1000   # pixels to a metre
BOARD = (1.312, 1.09)   # metres (campaign_room_board.lua)
GAP = 0.08


def draw(lines: list[str], out: Path) -> None:
    """The board and the screen side by side, as on the wall."""
    cut = lines.index("BOARD")
    board, screen = one(lines[cut + 1:], BOARD), one(lines[:cut], room.SCREEN)
    img = Image.new("RGB", (board.width + int(GAP * PX) + screen.width, screen.height), (120, 80, 50))
    img.paste(board, (0, screen.height - board.height))
    img.paste(screen, (img.width - screen.width, 0))
    img.save(out)


def one(lines: list[str], size: tuple[float, float]) -> Image.Image:
    w, h = (int(x * PX) for x in size)
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)

    def at(u: str | float, v: str | float) -> tuple[float, float]:
        return w / 2 + float(u) * PX, h / 2 - float(v) * PX
    ink = (255, 255, 255)
    for ln in lines:
        if ln.startswith("TRI "):
            p = ln.split()[1:]
            d.polygon([at(p[i], p[i + 1]) for i in (3, 5, 7)], fill=tuple(int(float(c)) for c in p[:3]))
        elif ln.startswith("PIC "):
            _, u0, v0, u1, v1, name = ln.split(" ", 5)
            (x0, y0), (x1, y1) = at(u0, v0), at(u1, v1)
            name = name.removesuffix(".tga")
            pic, _ = room_install.jet_picture(name.removeprefix("campaign_jet_"), DEFAULT_DCS) if name.startswith("campaign_jet_") \
                else room_install.picture(name.removeprefix("campaign_store_"), DEFAULT_DCS)
            img.paste(pic.resize((round(x1 - x0), round(y1 - y0))), (round(x0), round(y0)))
        elif ln.startswith("INK "):
            ink = tuple(int(c) for c in ln.split()[1:])
        elif ln.startswith("TEXT "):
            _, u, v, size, align, text = ln.split(" ", 5)
            d.text(at(u, v), text, font=ImageFont.load_default(size=float(size) * PX), fill=ink,
                   anchor="lm" if align == "LeftCenter" else "mm")
    return img


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("flight", nargs="?", help="a player flight's callsign or id")
    ap.add_argument("--with", dest="others", action="append", default=[], metavar="NAME",
                    help="another player in that flight (or in the one picked), in its next free seat")
    ap.add_argument("--name", default="You", help="the player's")
    ap.add_argument("--sub", choices=room.SUBS, default="overview", help="of the details tab")
    ap.add_argument("--save", type=Path, default=Path(ServerConfig().save))
    ap.add_argument("--out", type=Path, default=ROOT / "build" / "room.png")
    ap.add_argument("--zoom", type=int, default=room.ZOOM_START, help=f"0 to {len(room.ZOOMS) - 1}")
    ap.add_argument("--tab", choices=room.TABS, default="packages", help="of the whiteboard")
    ap.add_argument("--news", action="append", default=[], help="news to show (the save has none), the oldest first")
    ap.add_argument("--weather", action="append", default=[], help="a line for the weather tab (the server's, not in the save)")
    ap.add_argument("--to-file", type=int, default=0, help="debriefs waiting, for the utility tab")
    ap.add_argument("--station", help="of the loadout tab: its number, to list what fits there")
    ap.add_argument("--kind", default="", help="with --station: this kind of store")
    ap.add_argument("--god", action="store_true", help="in god view")
    ap.add_argument("--open", help="a flight whose package is open on the whiteboard")
    ap.add_argument("--pick", help="a flight that's been clicked: its route, and the map centred on it if it's in the air")
    ap.add_argument("--lacks", action="append", default=[], help="an aircraft type the player has no module for")
    args = ap.parse_args()
    snap = persist.load(args.save)
    st = snap.state
    sd = load_scenario_def(ROOT / "data" / "scenarios" / f"{snap.extra['scenario']}.toml")
    th = load_theater(theater_dir(sd.map) / "map.json")
    cache = AIRBASES_CACHE / f"{st.theater_map.lower()}.json"
    off = float((json.loads(cache.read_text()) if cache.exists() else {}).get("tod_offset") or 0.0)
    me, routes = None, []
    if args.flight:
        f = next((f for f in st.flights.values() if args.flight.lower() in (f.id.lower(), f.callsign.lower())), None)
        if f is None:
            raise SystemExit("no such flight; players': " + ", ".join(sorted(
                f.callsign for f in st.flights.values() if f.player_preferred)))
        me = f.player_seats[1] = "preview"
    held = {s: [th.objectives[o].pos for o, x in st.objectives.items() if x.owner is s and o in th.objectives]
            for s in (Side.BLUE, Side.RED)}
    t0 = time.perf_counter()
    name = (args.flight or args.pick or "").lower()
    theirs = next((f for f in st.flights.values() if name and name in (f.id.lower(), f.callsign.lower())), None)
    for who in args.others:
        if theirs is None or not (free := free_seats(theirs)):
            ap.error(f"no free seat for {who}")
        theirs.player_seats[free[0]] = who
    pic = Picture(st, th, Side.BLUE, magvar=sd.magvar, side_names=getattr(sd, "side_names", None) or {}, me=me, news=args.news, god_view=args.god,
                  pilots={who: who for who in args.others} | {"preview": args.name},
                  flyable={s.aircraft_type for s in st.squadrons.values()} - set(args.lacks) if args.lacks else None,
                  tod_offset=off, terrain=territory(held[Side.BLUE], held[Side.RED]))
    spec = pic.build()
    if me:
        routes = [[p for p, _, _ in pic._plan(f)]]
    view = room.choose_view(pic._centre(), routes)
    t1 = time.perf_counter()
    one = next((f for f in st.flights.values() if args.pick and f.callsign.lower() == args.pick.lower()), None)
    center, picked = (one.pos, one.id) if one else (None, None)
    opened = next((f.package_id for f in st.flights.values() if args.open and f.callsign.lower() == args.open.lower()), "")
    slots: dict = {}
    room.ring_slots(spec, view, slots)
    static = room.static_picture(pic, view, load_geography(theater_dir(sd.map)), spec, slots)
    t2 = time.perf_counter()
    live = room.live_picture(pic, spec, view, "", slots, [z["names"] for z in static["zooms"]],
                             args.zoom, center, picked,
                             room.Board(args.tab, opened, len(args.news), args.weather, args.sub,
                                        (args.station, args.kind, 0) if args.station else None,
                                        speeds=[1, 2, 4, 8, 16], god_toggle=True, to_file=args.to_file))
    t3 = time.perf_counter()
    lines = run_screen({"live": live, "static": static})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    draw(lines, args.out)
    kb = {k: len(json.dumps(v, separators=(",", ":"))) / 1000 for k, v in (("live", live), ("static", static))}
    print(f"{args.out}: {lines[-1]}; live {kb['live']:.0f} kB in {(t3 - t2) * 1000:.0f} ms (the picture "
          f"{(t1 - t0) * 1000:.0f} ms before it), static {kb['static']:.0f} kB in {(t2 - t1) * 1000:.0f} ms")
    print("symbols:", {k: len(v) // 2 for k, v in live["symbols"].items()}, "labels:", len(live["labels"]))


if __name__ == "__main__":
    main()
