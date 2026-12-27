"""Build the DCS test missions from a template .miz.

    python3 -m tools.build_test_missions [--template PATH] [--out build]

Produces:
  build/campaign-probe.miz   runs lua/devtools/probe.lua            (API questions; no server needed)
  build/campaign-smoke.miz   runs lua/mission/campaign_bridge.lua   (pair with tools/smoke_server.py)

Each mission has one MISSION START "DO SCRIPT" that loadfile()s the script straight from this repo
through Wine's Z: drive, so editing the Lua only needs a mission restart, not a rebuild.

The template's player aircraft is moved over the probe airbase, and that airbase's warehouse is
made BLUE with limited aircraft (munitions stay unlimited).
"""
from __future__ import annotations

import argparse
import os
import tempfile
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PATCHER = ROOT / "tools" / "miz" / "patch_mission.lua"
PREFIX = Path.home() / "Games" / "dcs-world"
SAVED_GAMES = (Path.home() / "Saved Games" / "DCS" if os.name == "nt" else   # [server] saved_games for another
               PREFIX / "drive_c" / "users" / Path.home().name / "Saved Games" / "DCS")
DEFAULT_TEMPLATE = SAVED_GAMES / "Missions" / "a2a.miz"   # the test missions' (the campaign's: data/missions)
DICTIONARY = "l10n/DEFAULT/dictionary"
MAP_RESOURCE = "l10n/DEFAULT/mapResource"
# The campaign a mission is for (campaign/base_mission.py): a test mission is for any, so the
# server doesn't replace it with the campaign's own.
ANY_CAMPAIGN = 'CAMPAIGN_ID = "any"\n'

# Syria / Khalkhalah: airdrome id 18; its parking area, and the tower's scenery id from
# Mods/terrains/Syria/radio.lua (sceneObjects = {'t:27320578'}).
AIRDROME_ID = 18
AIRBASE_NAME = "Khalkhalah"
# Airbase.getPoint() as DCS reports it (2.9.31); the demo places formations and cartridge waypoints from it.
AIRBASE_XY = (-216085.3, 52697.5)
TOWER_SCENERY_ID = "27320578"
# Dynamic slots for proof P2 (airdrome ids from Mods/terrains/Syria/radio.lua, radioId 'airfield<id>_0').
DYNAMIC_AIRDROMES = {"Khalkhalah": 18, "Tiyas": 39, "Marj Ruhayyil": 23}
# A Client Hornet parked cold at Khalkhalah (proof P19: force_player_slot + the client script's spawn
# on a ramp start). DCS picks the parking spot when the player spawns.
PARKED_CLIENT = {"name": "Ramp", "airdrome_id": AIRDROME_ID, "x": AIRBASE_XY[0], "y": AIRBASE_XY[1]}
# Combined Arms (P19 part 4): blue units a player can take over (RAlt+J), next to where Ramp parked
# in Run 14d. "Walker" is an armed Humvee: driving it to a jet works (Run 14h). The manual says
# infantry can't be occupied (Run 14g: "wrong vehicle type" for Soldier M4), but Combined Arms ships
# infantry sights, so a row of soldier types (Inf-1 ... Inf-N, 10 m apart, east of the Humvee) checks
# whether any of them can be.
INFANTRY_TYPES = ["Soldier M4", "Soldier M249", "Soldier M4 GRG", "JTAC", "Soldier stinger", "Soldier RPG",
                  "Infantry AK", "Infantry AK ver3", "Paratrooper AKS-74", "soldier_wwii_br_01"]
WALKER_XY = (-216030.0, 52800.0)
COMBINED_ARMS = {"slots": 2, "units": [
    {"name": "Walker", "type": "M1043 HMMWV Armament", "x": WALKER_XY[0], "y": WALKER_XY[1]},
] + [
    {"name": f"Inf-{i} {t}", "type": t, "x": WALKER_XY[0] - 15.0, "y": WALKER_XY[1] + 10.0 * i}
    for i, t in enumerate(INFANTRY_TYPES, start=1)
]}


def lua_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def lua_value(v: Any) -> str:
    """A Python value as a Lua literal: dicts become tables with ["key"] = value."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return lua_str(v)
    if isinstance(v, dict):
        return "{ " + ", ".join(f"[{lua_value(k)}] = {lua_value(x)}" for k, x in v.items()) + " }"
    if isinstance(v, (list, tuple)):
        return "{ " + ", ".join(lua_value(x) for x in v) + " }"
    raise TypeError(f"cannot write {type(v).__name__} as Lua")


def wine_roots(repo_path: str | None = None) -> list[str]:
    """Candidate Z:\\ paths for the repo; Fedora Atomic has /home -> /var/home.

    ``repo_path`` is where the repo is on the machine that runs DCS, if that isn't this one."""
    if repo_path:
        if len(repo_path) > 1 and repo_path[1] == ":":  # already a Windows path, e.g. C:\dcs-dynamic-campaign
            return [repo_path.rstrip("\\") + "\\"]
        return ["Z:" + repo_path.rstrip("/").replace("/", "\\") + "\\"]
    if os.name == "nt":
        return [str(ROOT.resolve()).rstrip("\\") + "\\"]
    paths = {str(ROOT.resolve()), str(ROOT)}
    home, real_home = os.path.expanduser("~"), os.path.realpath(os.path.expanduser("~"))
    for p in list(paths):
        if p.startswith(real_home):
            paths.add(home + p[len(real_home):])
    return sorted("Z:" + p.replace("/", "\\") + "\\" for p in paths)


def loader(rel_path: str, preamble: str = "", repo_path: str | None = None, embedded: bool = False) -> str:
    """The start trigger's DO SCRIPT: ``preamble``, then the script from the repo (through Wine's Z:
    drive). ``embedded``: the mission carries a copy the next action runs (DO SCRIPT FILE), used
    when there's no repo here (a server on another machine); it skips itself if this one ran."""
    roots = ", ".join(f"[[{r}]]" for r in wine_roots(repo_path))
    rel = rel_path.replace("/", "\\")
    if embedded:
        return f"""{preamble}local rel = [[{rel}]]
local roots = {{ {roots} }}
for _, root in ipairs(roots) do
  local chunk = loadfile(root .. rel)
  if chunk then
    env.info("[loader] running " .. root .. rel)
    chunk()
    return
  end
end
env.info("[loader] no repo here: the mission's own copy of " .. rel .. " runs next")
"""
    return f"""{preamble}local rel = [[{rel}]]
local roots = {{ {roots} }}
for _, root in ipairs(roots) do
  local chunk, err = loadfile(root .. rel)
  if chunk then
    env.info("[loader] running " .. root .. rel)
    chunk()
    return
  end
  env.info("[loader] " .. tostring(err))
end
env.error("[loader] could not load " .. rel .. " from the repo")
trigger.action.outText("LOADER FAILED: could not load " .. rel .. " (see dcs.log)", 120)
"""


def patch(params: Path) -> str:
    """Run the patcher (Lua 5.1, as DCS's own) on its parameters; what it says it did."""
    try:
        from lupa.lua51 import LuaError, LuaRuntime
    except ImportError:
        raise SystemExit("the lupa package is missing: start this with \"uv run\" (README.md)") from None
    lua, said = LuaRuntime(encoding=None, register_eval=False), []   # no encoding: bytes, as the files have them
    g = lua.globals()
    g[b"PARAMS"] = os.fsencode(params)
    g[b"read_file"] = lambda path: Path(os.fsdecode(path)).read_bytes()
    g[b"write_file"] = lambda path, text: Path(os.fsdecode(path)).write_bytes(text) and None
    g[b"print"] = lambda *a: said.append(b" ".join(a).decode())
    try:
        lua.execute(PATCHER.read_bytes())
    except LuaError as e:
        raise SystemExit(f"patch failed:\n{e}") from e
    return "\n".join(said)


def build(template: Path, out: Path, name: str, rel_script: str, preamble: str, comment: str,
          repo_path: str | None = None, clients: bool = False, dynamic: list[int] | None = None,
          extra: dict[str, Any] | None = None, files: dict[str, bytes] | None = None,
          airdrome_id: int | None = AIRDROME_ID, move_player: bool = True, embed: bool = False) -> Path:
    """``extra``: more patcher params, e.g. ``date``, ``start_time``, ``weather`` (see patch_mission.lua).
    ``embed``: put the script in the .miz too, run when the repo isn't there (``loader``).
    ``files``: more files to put in the .miz, by path inside it (e.g. kneeboard pages).
    ``airdrome_id``: the test airbase made BLUE (None: leave the warehouses as the template has them);
    ``move_player``: move the template's player group 8 km south of the test airbase."""
    with tempfile.TemporaryDirectory() as tmp:
        tmpd = Path(tmp)
        with zipfile.ZipFile(template) as z:
            z.extract("mission", tmpd / "in")
            z.extract("warehouses", tmpd / "in")
            has_dict = DICTIONARY in z.namelist()
            has_res = MAP_RESOURCE in z.namelist()
            if embed and has_res:
                (tmpd / "in" / "mapResource").write_bytes(z.read(MAP_RESOURCE))
            if has_dict:   # the briefing's texts (``texts``) go in it
                (tmpd / "in" / "dictionary").write_bytes(z.read(DICTIONARY))
            entries = [(i, z.read(i)) for i in z.infolist()
                       if i.filename not in ("mission", "warehouses") and not (has_dict and i.filename == DICTIONARY)
                       and not (embed and i.filename == MAP_RESOURCE)]
        params = tmpd / "params.lua"
        params.write_text("return {\n" + ",\n".join([
            f"mission_in = {lua_str(str(tmpd / 'in' / 'mission'))}",
            f"mission_out = {lua_str(str(tmpd / 'mission'))}",
            f"warehouses_in = {lua_str(str(tmpd / 'in' / 'warehouses'))}",
            f"warehouses_out = {lua_str(str(tmpd / 'warehouses'))}",
            f"loader = {lua_str(loader(rel_script, preamble if 'CAMPAIGN_ID' in preamble else ANY_CAMPAIGN + preamble, repo_path, embed))}",
            f"comment = {lua_str(comment)}",
        ] + ([f"embed = {lua_str(Path(rel_script).name)}",
              f"mapresource_out = {lua_str(str(tmpd / 'mapResource'))}"] if embed else [])
          + ([f"mapresource_in = {lua_str(str(tmpd / 'in' / 'mapResource'))}"] if embed and has_res else [])
          + ([f"dictionary_in = {lua_str(str(tmpd / 'in' / 'dictionary'))}",
              f"dictionary_out = {lua_str(str(tmpd / 'dictionary'))}"] if has_dict else [])
          + ([f"airdrome_id = {airdrome_id}"] if airdrome_id is not None else []) + ([
            f"player_x = {AIRBASE_XY[0] - 8000}",  # 8 km south of the airbase
            f"player_y = {AIRBASE_XY[1]}",
            "player_alt = 3000",
        ] if move_player else []) + [
            f"clients = {'true' if clients else 'false'}",
            f"dynamic = {{ {', '.join(str(i) for i in dynamic or [])} }}",
        ] + [f"{k} = {lua_value(v)}" for k, v in (extra or {}).items()]) + "\n}\n")
        print(f"{name}: {patch(params)}")

        out.mkdir(parents=True, exist_ok=True)
        dest = out / name
        part = out / f"{name}.part"   # whole or not at all: DCS may be about to load it
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(tmpd / "mission", "mission")
            z.write(tmpd / "warehouses", "warehouses")
            if has_dict:
                dict_out = tmpd / "dictionary"
                z.write(dict_out if dict_out.exists() else tmpd / "in" / "dictionary", DICTIONARY)
            if embed:
                z.write(tmpd / "mapResource", MAP_RESOURCE)
                z.write(ROOT / rel_script, "l10n/DEFAULT/" + Path(rel_script).name)
            for info, data in entries:
                if info.filename not in (files or {}):
                    z.writestr(info, data)
            for name, data in (files or {}).items():
                z.writestr(name, data)
        part.replace(dest)
    return dest


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    ap.add_argument("--out", type=Path, default=ROOT / "build")
    ap.add_argument("--server", metavar="REPO_PATH",
                    help="instead, build campaign-server.miz and campaign-slots.miz (dynamic slots, proof P2) "
                         "for a dedicated server: the bridge is loaded from "
                         "the repo checkout at REPO_PATH on the server (a Linux path, read through Wine's Z: drive, "
                         "or a Windows path such as C:\\dcs-dynamic-campaign), and player aircraft are Client slots")
    args = ap.parse_args()
    if args.server:
        server = build(args.template, args.out, "campaign-server.miz", "lua/mission/campaign_bridge.lua", "",
                       "Load campaign bridge", args.server, clients=True)
        slots = build(args.template, args.out, "campaign-slots.miz", "lua/mission/campaign_bridge.lua", "",
                      "Load campaign bridge", args.server, clients=True, dynamic=list(DYNAMIC_AIRDROMES.values()),
                      extra={"parked_client": PARKED_CLIENT, "combined_arms": COMBINED_ARMS})
        print(f"wrote {server}\nwrote {slots}\nrepo roots tried by the loader: {wine_roots(args.server)}")
        return
    probe = build(args.template, args.out, "campaign-probe.miz", "lua/devtools/probe.lua",
                  f'ProbeConfig = {{ airbase = "{AIRBASE_NAME}", known_scenery_id = "{TOWER_SCENERY_ID}" }}\n',
                  "Load campaign API probe")
    smoke = build(args.template, args.out, "campaign-smoke.miz", "lua/mission/campaign_bridge.lua", "",
                  "Load campaign bridge")
    print(f"wrote {probe}\nwrote {smoke}\nrepo roots tried by the loader: {wine_roots()}")


if __name__ == "__main__":
    main()
