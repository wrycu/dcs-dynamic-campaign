"""Build the files for the room probe's live screen test (item 41): can the briefing room's screen be
a live map, with text and symbols that change while the pilot sits there, and no slides?

    python3 -m tools.room_live_probe [--saved-games PATH]

Writes build/room-screen/, laid out like Saved Games/DCS, to copy over it. It holds changed copies of
two of the installed VNAO Ready Room mod's scripts, a few lines added at the end of each: the mod has
no license, so they stay in build/ (never commit or share them). What they load is ours:
lua/devtools/room_live_device.lua and room_live_page.lua. The test is `!screen` in
lua/devtools/room_probe.lua; the steps are in docs/testing-in-dcs.md.
"""
from __future__ import annotations

import argparse
import shutil
import struct
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from tools.build_test_missions import ROOT, SAVED_GAMES
from tools.slide_name_probe import MOD, SIZE, SLIDES

SCRIPTS = MOD / "Cockpit/Scripts"
DEVICE = SCRIPTS / "SlideScreen/device/SlideScreen.lua"
INIT = SCRIPTS / "SlideScreen/Indicator/init.lua"
MARK = "-- Room probe (item 41)"
# File: what it must have to be the version this was written for, and what goes at its end.
ADD = {
    DEVICE: ("Slide_Number", 'dofile(LockOn_Options.script_path.."room_live_device.lua")'),
    INIT: ("pages ={{BASE,SLIDE},}", 'page_subsets[3] = LockOn_Options.script_path.."room_live_page.lua"\n'
                                     "pages = {{BASE, SLIDE, 3}}"),
}
OFF = 'ROOM_LIVE = { seq = 0, on = 0, text = "", symbols = {} }\n'
SCREEN = (1.8, 1.2)   # metres
# The boxes on the map: the same places as SPOTS in room_probe.lua.
SPOTS = {"A": (-0.6, 0.25), "B": (0.6, 0.25), "C": (-0.6, -0.4), "D": (0.6, -0.4)}


def patch(text: str, needs: str, add: str) -> str:
    if MARK in text:
        raise SystemExit("the installed scripts are already the probe's: put the originals back first")
    if needs not in text:
        raise SystemExit("the mod's scripts aren't the ones this was written for (v0.181)")
    nl = "\r\n" if "\r\n" in text else "\n"
    return text + nl + nl.join([MARK, *add.split("\n")]) + nl


def map_picture() -> bytes:
    """A stand-in for a map: a grid, and four lettered boxes the red square is sent to."""
    img = Image.new("RGB", SIZE, (45, 55, 45))
    d = ImageDraw.Draw(img)
    for x in range(0, SIZE[0], 80):
        d.line((x, 0, x, SIZE[1]), fill=(65, 78, 65), width=2)
    for y in range(0, SIZE[1], 80):
        d.line((0, y, SIZE[0], y), fill=(65, 78, 65), width=2)
    font = ImageFont.load_default(size=80)
    for letter, (mx, my) in SPOTS.items():
        x, y = (mx / SCREEN[0] + 0.5) * SIZE[0], (0.5 - my / SCREEN[1]) * SIZE[1]
        d.rectangle((x - 50, y - 50, x + 50, y + 50), outline="white", width=5)
        d.text((x - 100, y), letter, font=font, fill="white", anchor="mm")
    b, g, r = img.transpose(Image.Transpose.FLIP_TOP_BOTTOM).split()[::-1]
    return struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, *SIZE, 24, 0) + Image.merge("RGB", (b, g, r)).tobytes()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--saved-games", type=Path, default=SAVED_GAMES)
    args = ap.parse_args()
    out = ROOT / "build" / "room-screen"
    changed = {f: patch((args.saved_games / f).read_bytes().decode("latin-1"), *how) for f, how in ADD.items()}
    if out.exists():
        shutil.rmtree(out)
    for d in (DEVICE.parent, INIT.parent, SLIDES, Path("Scripts/Hooks")):
        (out / d).mkdir(parents=True)
    for f, text in changed.items():
        (out / f).write_bytes(text.encode("latin-1"))
    for name in ("room_live_device.lua", "room_live_page.lua"):
        shutil.copy(ROOT / "lua/devtools" / name, out / SCRIPTS)
    (out / SCRIPTS / "room_live_data.lua").write_text(OFF)
    (out / SLIDES / "room_live_map.tga").write_bytes(map_picture())
    shutil.copy(ROOT / "lua/devtools/room_probe.lua", out / "Scripts/Hooks")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
