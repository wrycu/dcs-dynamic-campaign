"""Build the pictures for the room probe's seated test (item 41): can the briefing room's screen change
while a pilot sits in it, with the VNAO Ready Room mod as it comes?

    python3 -m tools.slide_live_probe

Writes build/room-live/, laid out like Saved Games/DCS, to copy over it: the pictures and the probe,
nothing of the mod's. The test is `!live` in lua/devtools/room_probe.lua, which overwrites the mod's
slides: back them up first. The steps are in docs/testing-in-dcs.md.
"""
from __future__ import annotations

import shutil

from tools.build_test_missions import ROOT
from tools.slide_name_probe import slide

SLIDES = 20   # LIVE_SLIDES in room_probe.lua
# Each round's first slide, what it says and its colour.
ROUNDS = {"A": (1, "written before entering the room", (110, 30, 30)),
          "B": (2, "written while seated", (20, 90, 40)),
          "C": (9, "written while seated, the second time", (25, 55, 120)),
          "D": (15, "written between two visits", (95, 70, 15))}


def main() -> None:
    out = ROOT / "build" / "room-live"
    if out.exists():
        shutil.rmtree(out)
    pictures, hooks = out / "room-probe", out / "Scripts/Hooks"
    pictures.mkdir(parents=True)
    hooks.mkdir(parents=True)
    for letter, (first, text, colour) in ROUNDS.items():
        for n in range(first, SLIDES + 1):
            (pictures / f"{letter}{n}.tga").write_bytes(slide(f"{letter}{n}", text, colour))
    shutil.copy(ROOT / "lua/devtools/room_probe.lua", hooks)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
