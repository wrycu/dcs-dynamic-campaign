"""Set up the briefing room (backlog item 41) in the installed VNAO Ready Room mod, or undo it.

    python3 -m tools.room_install [--saved-games PATH]      (again after an update of ours)
    python3 -m tools.room_install --undo

The mod isn't ours and isn't distributed with this project (README.md, Credits): install it first, from
https://www.digitalcombatsimulator.com/en/files/3310351, in Saved Games/DCS/Mods/aircraft. This changes
six of its scripts (CHANGES) and the direction its 3D model faces, the originals kept beside them as ``.orig``, and copies ours (lua/room/) in. It also clears away what the room probe (docs/testing-in-dcs.md) left. DCS must be closed.
"""
from __future__ import annotations

import argparse
import re
import shutil
import struct
from pathlib import Path

from tools.build_test_missions import ROOT, SAVED_GAMES

MOD = Path("Mods/aircraft/VNAO_Ready_Room")
SCRIPTS = MOD / "Cockpit/Scripts"
MARK = "-- Added by the DCS dynamic campaign (tools/room_install.py)"
# The mod draws the inside 120 m behind the unit and 6 m below it, for a carrier; here it's on the ground 40 m
# behind, as near as the outside model (seen within 20 m) allows.
#
# The pilot's seat is a chair in the middle of the front row (seat 6 before; the briefer's is 6 now). DCS throws a
# crew without a pilot in the first seat out, so it has to be that one. It always faces the same way in the room,
# whatever its azimuth (that turns the room with it), and the chairs faced the other way. So the room's 3D model is
# turned round about its middle: (x, z) becomes (TURN_X - x, TURN_Z - z), for the seats and the slide screen too.
SEAT = 6
TURN_X, TURN_Z = 10.0, 6.82
VIEWS = f"""do
  for i, seat in pairs(ViewSettings.Cockpit) do
    seat.CockpitLocalPoint = {{-40.0, 0.3, 0.0}}
    seat.CockpitLocalPointAzimuth = (seat.CockpitLocalPointAzimuth + 180) % 360
    for _, view in pairs(SnapViews[i]) do view.x_trans, view.z_trans = {TURN_X} - view.x_trans, {TURN_Z} - view.z_trans end
  end
  for _, t in ipairs({{ViewSettings.Cockpit, SnapViews}}) do t[1], t[{SEAT}] = t[{SEAT}], t[1] end
end"""
# The whiteboard left of the slide screen, with a picture of the carrier circuit: flat, facing the chairs, its middle at
# (0.2174, 1.684, 4.402) in the model as it came. A second screen there, 13 mm in front of it.
BOARD = f"""indicators[#indicators + 1] = {{"ccIndicator", LockOn_Options.script_path.."campaign_room_board_init.lua", nil,
 {{{{nil, nil, nil}}, {{sx_l = {TURN_X - 0.23 - 1:.3f}, sy_l = 1.684, sz_l = {TURN_Z - 4.402:.3f}, sh = 0, sw = 0, rz_l = 0, rx_l = 0, ry_l = 0}}}}}}"""
MODEL = MOD / "Shapes/Cockpit_VNAO_Ready_Room.EDM"
# Its first node, the one all others and all meshes hang from: a plain one, then the next (a transform). Type 326 is
# model::Node, 327 model::TransformNode; then the name's length, version and number of properties, all 0.
NODES = struct.pack("<6I", 24, 326, 0, 0, 0, 327)
TURNED = struct.pack("<5I16dI", 24, 327, 0, 0, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, -1, 0, TURN_X, 0, TURN_Z, 1, 327)
CHANGES = {   # script: what it must have to be the version this was written for, and what goes at its end
    SCRIPTS / "SlideScreen/device/SlideScreen.lua":
        ("Slide_Number", ['dofile(LockOn_Options.script_path.."campaign_room_device.lua")']),
    SCRIPTS / "SlideScreen/Indicator/init.lua":
        ("pages ={{BASE,SLIDE},}", ['page_subsets[3] = LockOn_Options.script_path.."campaign_room_page.lua"',
                                    "pages = {{BASE, SLIDE, 3}}"]),
    MOD / "Views.lua": ("CockpitLocalPoint      = {-120.0, -6.0,20.0}", VIEWS.split("\n")),
    MOD / "entry.lua": ("moment_of_inertia = {100000,100000, 100000, 100}", []),
    MOD / "VNAO_Ready_Room.lua": ("add_aircraft(VNAO_Ready_Room)", []),
    SCRIPTS / "device_init.lua": ("sx_l =  -0.78,", BOARD.split("\n")),
}
# script: patterns, what to put there, and how often each is there.
REPLACE = {
    # Without landing gear in its flight model the room slowly topples (44 degrees nose up, 77 of roll after 80 s).
    # This heavy to turn, it stands.
    MOD / "entry.lua": [(r"moment_of_inertia = \{100000,100000, 100000, 100\}",
                        "moment_of_inertia = {1e12, 1e12, 1e12, 100}", 1)],
    MOD / "VNAO_Ready_Room.lua": [(
        r"add_aircraft\(VNAO_Ready_Room\)",
        f"do local c = VNAO_Ready_Room.crew_members; c[1], c[{SEAT}] = c[{SEAT}], c[1] end\nadd_aircraft(VNAO_Ready_Room)", 1)],
    # The slide screen, on the projector screen at (0.22, 1.62, 2.65), turned with the room. DCS counts sx_l from 1 m
    # in front of the origin.
    SCRIPTS / "device_init.lua": [(r"sx_l =  -0\.78,", f"sx_l =  {TURN_X - 0.22 - 1:.2f},", 1),
                                  (r"sz_l =  2\.65,", f"sz_l =  {TURN_Z - 2.65:.2f},", 1), (r"ry_l =  180\}", "ry_l =  0}", 1)],
}
# Changed by an earlier version of this, put back as they came.
EARLIER = (MOD / "Input/VNAO_Ready_Room/keyboard/default.lua",)
OURS = ("campaign_room_page.lua", "campaign_room_board.lua", "campaign_room_board_init.lua",
        "campaign_room_pool.lua", "campaign_room_device.lua")
WRITTEN = ("campaign_room_static.lua", "campaign_room_live.lua")   # by the client script
PROBE = (SCRIPTS / "room_live_data.lua", SCRIPTS / "room_live_device.lua", SCRIPTS / "room_live_page.lua",
         MOD / "DROP_SLIDES_HERE/room_live_map.tga", Path("Scripts/Hooks/room_probe.lua"))


def original(path: Path) -> Path:
    return path.with_name(path.name + ".orig")


def undo(sg: Path) -> None:
    for rel in (*CHANGES, MODEL, *EARLIER):
        if original(sg / rel).exists():
            original(sg / rel).replace(sg / rel)
    for rel in [*(SCRIPTS / n for n in OURS + WRITTEN), *PROBE]:
        (sg / rel).unlink(missing_ok=True)


def install(sg: Path) -> None:
    if not (sg / MOD).is_dir():
        raise SystemExit(f"the VNAO Ready Room mod isn't in {sg / MOD}: install it first")
    changed = {}
    for rel, (needs, add) in CHANGES.items():   # everything checked before anything is written
        path = sg / rel
        src = original(path) if original(path).exists() else path
        text = src.read_bytes().decode("latin-1")
        if needs not in text or "item 41" in text or MARK in text:
            raise SystemExit(f"{src} isn't the mod's own (v0.181): put the original back first")
        nl = "\r\n" if "\r\n" in text else "\n"
        for pattern, new, times in REPLACE.get(rel, ()):
            text, n = re.subn(pattern, new, text)
            if n != times:
                raise SystemExit(f"{src} isn't the mod's own (v0.181): put the original back first")
        changed[path] = text + nl + nl.join([MARK, *add]) + nl
    src = original(sg / MODEL) if original(sg / MODEL).exists() else sg / MODEL
    model = src.read_bytes()
    if model.count(NODES) != 1:
        raise SystemExit(f"{src} isn't the mod's own (v0.181): put the original back first")
    undo(sg)
    (sg / MODEL).replace(original(sg / MODEL))
    (sg / MODEL).write_bytes(model.replace(NODES, TURNED))
    for path, text in changed.items():
        shutil.copy2(path, original(path))
        path.write_bytes(text.encode("latin-1"))
    for name in OURS:
        shutil.copy(ROOT / "lua/room" / name, sg / SCRIPTS / name)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--saved-games", type=Path, default=SAVED_GAMES)
    ap.add_argument("--undo", action="store_true", help="put the mod back as it came")
    args = ap.parse_args()
    if args.undo:
        undo(args.saved_games)
        print("the mod is as it came")
    else:
        install(args.saved_games)
        print(f"briefing room set up in {args.saved_games / MOD}; restart DCS")


if __name__ == "__main__":
    main()
