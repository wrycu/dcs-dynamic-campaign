"""Build the files for the room probe's filename test (item 41): does DCS load a slide it hasn't
seen the name of, in the middle of a mission?

    python3 -m tools.slide_name_probe [--saved-games PATH]

Writes build/room-slides/, laid out like Saved Games/DCS, to copy over it. It holds a changed copy of
the installed VNAO Ready Room mod's slide_page.lua: the mod has no license, so the copy stays in
build/ (never commit or share it). The test is `!names` in lua/devtools/room_probe.lua; the steps are
in docs/testing-in-dcs.md.
"""
from __future__ import annotations

import argparse
import re
import shutil
import struct
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from tools.build_test_missions import ROOT, SAVED_GAMES

MOD = Path("Mods/aircraft/VNAO_Ready_Room")
PAGE = MOD / "Cockpit/Scripts/SlideScreen/Indicator/slide_page.lua"
SLIDES = MOD / "DROP_SLIDES_HERE"
SIZE = (1280, 720)
VISITS = 3
KINDS = {"P": ("placeholder: DCS kept the old content", (110, 30, 30)),
         "F": ("overwritten during the mission", (20, 90, 40)),
         "N": ("new file, made during the mission", (25, 55, 120))}

HEAD = """
-- Room probe (item 41): pictures by number; the number is in a file the probe writes.
ROOM_PROBE_N = nil
local rp_ok, rp_err = pcall(dofile, LockOn_Options.script_path.."room_probe_next.lua")
local rp_n = tostring(ROOM_PROBE_N or 0)
pcall(function() log.write("ROOM-PROBE", log.INFO, "screen page loaded, number "..rp_n..", read: "..tostring(rp_ok).." "..tostring(rp_err)) end)
"""


def slide(code: str, text: str, colour: tuple[int, int, int]) -> bytes:
    """A TGA like the mod's own: 1280x720, 24-bit, uncompressed, bottom row first."""
    img = Image.new("RGB", SIZE, colour)
    d = ImageDraw.Draw(img)
    d.text((SIZE[0] / 2, 320), code, font=ImageFont.load_default(size=420), fill="white", anchor="mm")
    d.text((SIZE[0] / 2, 640), text, font=ImageFont.load_default(size=44), fill="white", anchor="mm")
    b, g, r = img.transpose(Image.Transpose.FLIP_TOP_BOTTOM).split()[::-1]
    return struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, *SIZE, 24, 0) + Image.merge("RGB", (b, g, r)).tobytes()


def patch(page: str) -> str:
    if "ROOM_PROBE_N" in page:
        raise SystemExit("the installed slide_page.lua is already the probe's: put the original back first")
    nl = "\r\n" if "\r\n" in page else "\n"
    first, rest = page.split(nl, 1)
    if "definitions.lua" not in first:
        raise SystemExit("slide_page.lua isn't the one this was written for (v0.181)")
    for number, name in (("01", "pool"), ("02", "new")):
        rest, n = re.subn(rf'MakeMaterial\("VNAORR_slide_{number}\.tga"', f'MakeMaterial("brief_{name}_"..rp_n..".tga"', rest)
        if n != 1:
            raise SystemExit(f"slide {number} not found once in slide_page.lua")
    return first + HEAD.replace("\n", nl) + rest


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--saved-games", type=Path, default=SAVED_GAMES)
    args = ap.parse_args()
    out = ROOT / "build" / "room-slides"
    page = patch((args.saved_games / PAGE).read_bytes().decode("latin-1"))
    if out.exists():
        shutil.rmtree(out)
    for d in (PAGE.parent, SLIDES, Path("room-probe"), Path("Scripts/Hooks")):
        (out / d).mkdir(parents=True)
    (out / PAGE).write_bytes(page.encode("latin-1"))
    (out / MOD / "Cockpit/Scripts/room_probe_next.lua").write_text("ROOM_PROBE_N = 0\n")
    for n in range(VISITS):
        for kind in KINDS:
            (out / "room-probe" / f"{kind}{n}.tga").write_bytes(slide(f"{kind}{n}", *KINDS[kind]))
        shutil.copy(out / "room-probe" / f"P{n}.tga", out / SLIDES / f"brief_pool_{n}.tga")
    shutil.copy(ROOT / "lua/devtools/room_probe.lua", out / "Scripts/Hooks/")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
