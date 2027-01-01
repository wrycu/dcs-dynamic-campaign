"""Set up the briefing room (backlog item 41) in the installed VNAO Ready Room mod, or undo it.

    python3 -m tools.room_install [--server]      (again after an update of ours)
    python3 -m tools.room_install --undo

DCS's folders are those of config/campaign.toml ([server] saved_games and dcs_dir), if it has them, or else the usual ones;
--saved-games and --dcs go before both.

The mod isn't ours and isn't distributed with this project (README.md, Credits): install it first, from
https://www.digitalcombatsimulator.com/en/files/3310351, in Saved Games/DCS/Mods/aircraft. This changes
seven of its scripts (CHANGES), the direction its 3D model faces and points in it to click on, the originals kept beside them as ``.orig``, and copies ours (lua/room/) in. It also clears away what the room probe (docs/testing-in-dcs.md) left. DCS must be closed.
"""
from __future__ import annotations

import argparse
import re
import shutil
import struct
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

from campaign.payloads import OTHER, PICTURES
from campaign.settings import SettingsError, dcs_dir, load_settings, saved_games
from tools.build_test_missions import ROOT
from tools.extract_payloads import DEFAULT_DCS

MOD = Path("Mods/aircraft/VNAO_Ready_Room")
SCRIPTS = MOD / "Cockpit/Scripts"
MARK = "-- Added by the DCS dynamic campaign (tools/room_install.py)"
# The mod draws the inside 120 m behind the unit and 6 m below it, for a carrier; here it's on the ground 40 m
# behind, as near as the outside model (seen within 20 m) allows.
#
# The pilot's seat is a chair in the middle of the front row (seat 6 before). Seat 6 is the same chair again, the players' first when a
# dedicated server has the pilot's seat (campaign/room.py, SEATS); the briefer's podium is the last now. DCS throws a
# crew without a pilot in the first seat out, so it has to be that one. It always faces the same way in the room,
# whatever its azimuth (that turns the room with it), and the chairs faced the other way. So the room's 3D model is
# turned round about its middle: (x, z) becomes (TURN_X - x, TURN_Z - z), for the seats and the slide screen too.
SEAT, PODIUM = 6, 25
TURN_X, TURN_Z = 10.0, 6.82
VIEWS = f"""do
  for i, seat in pairs(ViewSettings.Cockpit) do
    seat.CockpitLocalPoint = {{-40.0, 0.3, 0.0}}
    seat.CockpitLocalPointAzimuth = (seat.CockpitLocalPointAzimuth + 180) % 360
    for _, view in pairs(SnapViews[i]) do view.x_trans, view.z_trans = {TURN_X} - view.x_trans, {TURN_Z} - view.z_trans end
  end
  local function copy(x)
    if type(x) ~= "table" then return x end
    local out = {{}}
    for k, v in pairs(x) do out[k] = copy(v) end
    return out
  end
  for _, t in ipairs({{ViewSettings.Cockpit, SnapViews}}) do t[{PODIUM}], t[1], t[{SEAT}] = t[1], t[{SEAT}], copy(t[{SEAT}]) end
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
# DCS's clickable areas are boxes round named points of the model. One for each line of the whiteboard, in its middle
# (lua/room/campaign_room_clicks.lua has the boxes; the lines are campaign_room_board.lua's). In the file the nodes come
# first (their number before them), then each one's parent, then the number of kinds of object (3) and the first kind:
# the connectors, two of them. Type 329 is "CONNECTORS", 330 model::Connector.
NODE_COUNT = 24
CONNECTORS = struct.pack("<5I", 3, 329, 2, 330, 12) + b"Bounding Box"
BOARD_AT = (0.2174, 1.684, 4.402)
BOARD_LINES, BOARD_TOP, BOARD_LINE = 22, 0.545 - 0.136, 0.043
# Its tabs, over the lines but the first (CAMPAIGN_ROOM_TAB in campaign_room_pool.lua): how many, the first one's middle, and to the next.
TABS, TAB_AT, TAB_STEP = 5, (-0.496, 0.452), 0.248
SUBS, SUB_AT, SUB_STEP = 3, (-0.501, 0.380), 0.25   # the details tab's own (CAMPAIGN_ROOM_SUB)
STATIONS, STATION_V, STATION_STEP = 15, 0.035, 0.082   # the loadout's row (CAMPAIGN_ROOM_STATIONS), about the middle
CLOCK_V = 0.512   # the first line, the clock, over the tabs
# And one for each cell of a grid on the slide screen, row by row from the top left (CELL in campaign/room.py). Seen from
# the chairs, right is towards smaller z in the model as it came.
MAP_AT, MAP_CELL, MAP_COLS, MAP_ROWS = (0.22, 1.62, 2.65), 0.06, 30, 20


def points() -> list[tuple[str, tuple[float, float, float]]]:
    """What can be clicked: the name and place of each point, in the model as it came."""
    x, y, z = BOARD_AT
    out = [(f"CAMPAIGN_LINE_{i + 1}", (x + 0.02, y + (BOARD_TOP - i * BOARD_LINE if i else CLOCK_V), z)) for i in range(BOARD_LINES)]
    out += [(f"CAMPAIGN_TAB_{i + 1}", (x + 0.02, y + TAB_AT[1], z - TAB_AT[0] - i * TAB_STEP)) for i in range(TABS)]
    out += [(f"CAMPAIGN_SUB_{i + 1}", (x + 0.02, y + SUB_AT[1], z - SUB_AT[0] - i * SUB_STEP)) for i in range(SUBS)]
    out += [(f"CAMPAIGN_STATION_{i + 1}", (x + 0.02, y + STATION_V, z - (i - (STATIONS - 1) / 2) * STATION_STEP)) for i in range(STATIONS)]
    x, y, z = MAP_AT
    return out + [(f"CAMPAIGN_MAP_{row * MAP_COLS + col + 1}",
                   (x + 0.02, y + ((MAP_ROWS - 1) / 2 - row) * MAP_CELL, z - (col - (MAP_COLS - 1) / 2) * MAP_CELL))
                  for row in range(MAP_ROWS) for col in range(MAP_COLS)]


def clickable(model: bytes) -> bytes:
    """The model with the ``points()`` to click on; it's been turned already."""
    start, kinds = model.find(TURNED), model.find(CONNECTORS)
    parents = kinds - 4 * NODE_COUNT
    if model.count(CONNECTORS) != 1 or not start < parents \
            or any(not -1 <= p < NODE_COUNT for p in struct.unpack_from(f"<{NODE_COUNT}i", model, parents)):
        raise SystemExit("the model isn't the mod's own (v0.181): put the original back first")
    new = points()
    nodes = b"".join(struct.pack("<4I16d", 327, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, *at, 1) for _, at in new)
    connectors = b"".join(struct.pack("<2I", 330, len(n)) + n.encode() + struct.pack("<4I", 2, 0, NODE_COUNT + i, 0)
                          for i, (n, _) in enumerate(new))
    first = kinds + 12   # after the 3, the kind and its count
    return (model[:start] + struct.pack("<I", NODE_COUNT + len(new)) + model[start + 4:parents] + nodes
            + model[parents:kinds] + bytes(4 * len(new))   # their parent: node 0, the turned room
            + struct.pack("<3I", 3, 329, 2 + len(new)) + connectors + model[first:])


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
    SCRIPTS / "clickabledata.lua":
        ("elements = {}", ['dofile(LockOn_Options.script_path.."campaign_room_clicks.lua")']),
}
# script: patterns, what to put there, and how often each is there.
REPLACE = {
    # Without landing gear in its flight model the room slowly topples (44 degrees nose up, 77 of roll after 80 s).
    # This heavy to turn, it stands.
    MOD / "entry.lua": [(r"moment_of_inertia = \{100000,100000, 100000, 100\}",
                        "moment_of_inertia = {1e12, 1e12, 1e12, 100}", 1)],
    MOD / "VNAO_Ready_Room.lua": [(
        r"add_aircraft\(VNAO_Ready_Room\)",
        f"do local c, s = VNAO_Ready_Room.crew_members, {{}}; for k, v in pairs(c[{SEAT}]) do s[k] = v end; "
        f"c[{PODIUM}], c[1], c[{SEAT}] = c[1], c[{SEAT}], s end\nadd_aircraft(VNAO_Ready_Room)", 1)],
    # The slide screen, on the projector screen at (0.22, 1.62, 2.65), turned with the room. DCS counts sx_l from 1 m
    # in front of the origin.
    SCRIPTS / "device_init.lua": [(r"sx_l =  -0\.78,", f"sx_l =  {TURN_X - 0.22 - 1:.2f},", 1),
                                  (r"sz_l =  2\.65,", f"sz_l =  {TURN_Z - 2.65:.2f},", 1), (r"ry_l =  180\}", "ry_l =  0}", 1)],
}
# Changed by an earlier version of this, put back as they came.
EARLIER = (MOD / "Input/VNAO_Ready_Room/keyboard/default.lua",)
OURS = ("campaign_room_page.lua", "campaign_room_board.lua", "campaign_room_board_init.lua",
        "campaign_room_pool.lua", "campaign_room_device.lua", "campaign_room_clicks.lua")
WRITTEN = ("campaign_room_static.lua", "campaign_room_live.lua", "campaign_room_click.lua")   # by the client script and the room
PROBE = (SCRIPTS / "room_live_data.lua", SCRIPTS / "room_live_device.lua", SCRIPTS / "room_live_page.lua",
         MOD / "DROP_SLIDES_HERE/room_live_map.tga", Path("Scripts/Hooks/room_probe.lua"))


# The stores' pictures of DCS's rearm window, for the board's loadout tab: line drawings on nothing, 64 pixels square.
# DCS shows the mod's slides from 24 bit TGA files here, so ours are those too, on the window's grey-green.
PICTURE_DIRS = ("MissionEditor/data/images/Loadout/Weapon", "CoreMods/aircraft/F-15E/ImagesGUI")
SLIDES = MOD / "DROP_SLIDES_HERE"
PICTURE_BACK, PICTURE_PX = (134, 155, 158), 128


def picture(name: str, dcs: Path) -> tuple[Image.Image, bool]:
    """A store's picture as the board shows it, and whether DCS has it (if not, it's plain)."""
    out = Image.new("RGB", (PICTURE_PX, PICTURE_PX), PICTURE_BACK)
    if name == OTHER:      # ours, for what DCS has no picture for that we know: a plain round store
        ImageDraw.Draw(out).ellipse((34, 34, 94, 94), outline=(40, 46, 48), width=3)
        return out, True
    src = next((p for d in PICTURE_DIRS if (p := dcs / d / f"{name}.png").is_file()), None)
    if src is None:
        return out, False
    with Image.open(src) as im:
        im = im.convert("RGBA").resize(out.size, Image.Resampling.LANCZOS)
    r, g, b, a = im.split()
    # Some are black lines, some light grey ones: all dark here, so they show.
    dark = Image.merge("RGB", [c.point(lambda x: x * 0.45) for c in (r, g, b)])
    out.paste(dark, (0, 0), a.point(lambda x: min(255, round(x * 1.6))))
    return out, True


# The jets from the front, with their stations' names, from the same window: by DCS type.
JET_PICTURES = {"A-10C_2": "A-10/ImagesGUI/A-10A", "F-15ESE": "F-15E/ImagesGUI/F-15E", "F-16C_50": "F-16C/ImagesGUI/F-16C",
                "FA-18C_hornet": "FA-18C/ImagesGUI/FA-18A"}
JET_PX = (768, 256)


def jet_picture(name: str, dcs: Path) -> tuple[Image.Image, bool]:
    """A jet's picture without the empty space over it, as big as fits, and whether DCS has it (if not, it's plain)."""
    out = Image.new("RGB", JET_PX, PICTURE_BACK)
    src = dcs / "CoreMods/aircraft" / f"{JET_PICTURES[name]}.png"
    if not src.is_file():
        return out, False
    with Image.open(src) as im:
        im = im.convert("RGB")
    back = im.getpixel((2, 2))
    out.paste(back, (0, 0, *out.size))
    box = ImageChops.difference(im, Image.new("RGB", im.size, back)).convert("L").point(lambda x: 255 if x > 12 else 0).getbbox()
    im = im.crop(box) if box else im
    k = min((out.width - 12) / im.width, (out.height - 12) / im.height)
    im = im.resize((round(im.width * k), round(im.height * k)), Image.Resampling.LANCZOS)
    out.paste(im, ((out.width - im.width) // 2, (out.height - im.height) // 2))
    return out, True


def jet_file(name: str) -> Path:
    return SLIDES / f"campaign_jet_{name}.tga"


def store_file(name: str) -> Path:
    return SLIDES / f"campaign_store_{name}.tga"


def original(path: Path) -> Path:
    return path.with_name(path.name + ".orig")


# A dedicated server sits in the room's first seat itself (campaign/room.py, ``front``). It has no fonts, so a screen crashes it; and DCS's
# voice chat crashes it as anybody spawns there, so that plug-in is off (DCS's own switch for it, in Saved Games). The Hooks look for both.
DEVICES, PLUGINS = SCRIPTS / "device_init.lua", Path("Config/pluginsEnabled.lua")
SERVER_MARK = "-- CAMPAIGN DEDICATED SERVER: no screens and devices here"
NO_VOICE = '\t["VoiceChat"] = false,\n'
VOICE = re.compile(r'[ \t]*\["VoiceChat"\]\s*=\s*(?:true|false)\s*,?[ \t]*\n?')


def is_server(sg: Path) -> bool:
    return (sg / DEVICES).is_file() and SERVER_MARK in (sg / DEVICES).read_bytes().decode("latin-1")


def voice_chat(sg: Path, on: bool) -> None:
    """DCS's voice chat plug-in on or off; the file's other plug-ins stay as they are."""
    path = sg / PLUGINS
    text = VOICE.sub("", path.read_text()) if path.is_file() else "pluginsEnabled = \n{\n}\n"
    if not on:
        if "{" not in text:
            raise SystemExit(f"{path} isn't as DCS writes it: look at it, or delete it")
        text = re.sub(r"\{[ \t]*\n?", lambda m: "{\n" + NO_VOICE, text, count=1)
    elif re.fullmatch(r"\s*pluginsEnabled\s*=\s*\{\s*\}\s*", text):
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)


def undo(sg: Path) -> None:
    if is_server(sg):
        voice_chat(sg, on=True)
    for rel in (*CHANGES, MODEL, *EARLIER):
        if original(sg / rel).exists():
            original(sg / rel).replace(sg / rel)
    for rel in [*(SCRIPTS / n for n in OURS + WRITTEN), *(store_file(n) for n in (*PICTURES.values(), OTHER)),
                *(jet_file(n) for n in JET_PICTURES), *PROBE]:
        (sg / rel).unlink(missing_ok=True)


def install(sg: Path, dcs: Path = DEFAULT_DCS, server: bool = False) -> list[str]:
    """Returns the stores' pictures DCS doesn't have there. ``server``: a dedicated server's (it stays one when run again)."""
    server = server or is_server(sg)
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
        if server and rel == DEVICES:
            add = [*add, SERVER_MARK, "indicators = {}", "creators = {}"]
        changed[path] = text + nl + nl.join([MARK, *add]) + nl
    src = original(sg / MODEL) if original(sg / MODEL).exists() else sg / MODEL
    model = src.read_bytes()
    if model.count(NODES) != 1:
        raise SystemExit(f"{src} isn't the mod's own (v0.181): put the original back first")
    model = clickable(model.replace(NODES, TURNED))
    undo(sg)
    (sg / MODEL).replace(original(sg / MODEL))
    (sg / MODEL).write_bytes(model)
    for path, text in changed.items():
        shutil.copy2(path, original(path))
        path.write_bytes(text.encode("latin-1"))
    if server:
        voice_chat(sg, on=False)
    for name in OURS:
        shutil.copy(ROOT / "lua/room" / name, sg / SCRIPTS / name)
    (sg / SLIDES).mkdir(exist_ok=True)
    missing = []
    for names, make, file in (((*dict.fromkeys(PICTURES.values()), OTHER), picture, store_file), (JET_PICTURES, jet_picture, jet_file)):
        for name in names:
            img, found = make(name, dcs)
            img.save(sg / file(name))
            if not found:
                missing.append(name)
    return missing


CONFIG = ROOT / "config/campaign.toml"


def folders(sg: Path | None, dcs: Path | None, config: Path = CONFIG) -> tuple[Path, Path]:
    """DCS's Saved Games folder and its own: as given, else the campaign's settings', else the usual ones."""
    if sg is not None and dcs is not None:
        return sg, dcs
    try:
        cfg = load_settings(config if config.is_file() else None).server
    except (SettingsError, OSError) as e:
        raise SystemExit(f"bad settings in {config}: {e}\n(or give both --saved-games and --dcs)")
    return sg or saved_games(cfg), dcs or dcs_dir(cfg)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--saved-games", type=Path, help="DCS's Saved Games folder (default: [server] saved_games in config/campaign.toml, or the usual one)")
    ap.add_argument("--dcs", type=Path, help="DCS's own folder, for the stores' pictures (default: dcs_dir there, or the usual one)")
    ap.add_argument("--undo", action="store_true", help="put the mod back as it came")
    ap.add_argument("--server", action="store_true", help="a dedicated server's DCS, which nobody plays on: it sits in the room itself, "
                    "without its screens, and DCS's own voice chat is off")
    args = ap.parse_args()
    sg, dcs = folders(args.saved_games, args.dcs)
    if args.undo:
        if not (sg / MOD).is_dir():
            raise SystemExit(f"the VNAO Ready Room mod isn't in {sg / MOD}")
        undo(sg)
        print(f"the mod in {sg / MOD} is as it came")
    else:
        missing = install(sg, dcs, args.server)
        if missing:
            print(f"no picture in {dcs} for {', '.join(missing)}: shown without one")
        print(f"briefing room set up in {sg / MOD}{', as a dedicated server' if is_server(sg) else ''}; restart DCS")


if __name__ == "__main__":
    main()
