"""Build the mission for the briefing room probe (item 41): a VNAO ready room and a hot Hornet.

    python3 -m tools.room_probe [--template PATH] [--out build]

Writes build/campaign-room.miz: one Client ready room on open ground near King Abdullah II (where the
user's own test had it) and one Client Hornet parked hot at Khalkhalah. No engine or bridge. The test
itself is lua/devtools/room_probe.lua; the steps are in docs/testing-in-dcs.md.
"""
from __future__ import annotations

import argparse
import subprocess
import tempfile
import zipfile
from pathlib import Path

from tools.build_test_missions import AIRBASE_XY, AIRDROME_ID, DEFAULT_TEMPLATE, ROOT, build

NAME = "campaign-room.miz"
JET = {"name": "Probe jet", "airdrome_id": AIRDROME_ID, "x": AIRBASE_XY[0], "y": AIRBASE_XY[1], "start": "hot",
       "units": [{"name": "Probe jet-1", "skill": "Client"}]}

# Adds the room to the jet's country, as the Mission Editor writes it.
ADD_ROOM = r"""
local path = arg[1]
dofile(path)
local ctry, gmax, umax = nil, 0, 0
for _, side in pairs(mission.coalition) do
  for _, c in pairs(side.country or {}) do
    for _, cat in pairs(c) do
      for _, g in pairs(type(cat) == "table" and cat.group or {}) do
        if g.name == "Probe jet" then ctry = c end
        gmax = math.max(gmax, g.groupId or 0)
        for _, u in pairs(g.units or {}) do umax = math.max(umax, u.unitId or 0) end
      end
    end
  end
end
assert(ctry, "no jet in the mission")
local X, Y, ALT = -334890.9449332, 20116.204239747, 700
ctry.helicopter = ctry.helicopter or { group = {} }
table.insert(ctry.helicopter.group, {
  groupId = gmax + 1, name = "Ready room", task = "Reconnaissance", tasks = {}, x = X, y = Y,
  hidden = false, uncontrolled = false, uncontrollable = false, communication = true, start_time = 0,
  frequency = 305, modulation = 0, radioSet = false,
  units = { {
    unitId = umax + 1, name = "Ready room-1", type = "VNAO_Ready_Room", skill = "Client", x = X, y = Y,
    alt = ALT, alt_type = "BARO", speed = 21.75, heading = 0, psi = 0, livery_id = "default", onboard_num = "010",
    AddPropAircraft = { SoloFlight = false, NetCrewControlPriority = 1 },
    callsign = { 1, 9, 1, name = "Enfield91" },
    payload = { pylons = {}, fuel = 362, flare = 0, chaff = 0, gun = 100 },
  } },
  route = { points = { {
    type = "TakeOffGround", action = "From Ground Area", x = X, y = Y, alt = ALT, alt_type = "BARO",
    speed = 21.75, speed_locked = true, ETA = 0, ETA_locked = true, formation_template = "",
    task = { id = "ComboTask", params = { tasks = {} } },
  } } },
})
mission.requiredModules = mission.requiredModules or {}
mission.requiredModules.VNAO_Ready_Room = "VNAO_Ready_Room"

local function write(v, ind)
  if type(v) == "table" then
    local out = {}
    for k, x in pairs(v) do
      out[#out + 1] = ind .. "\t[" .. (type(k) == "number" and tostring(k) or string.format("%q", k)) .. "] = "
        .. write(x, ind .. "\t") .. ",\n"
    end
    table.sort(out)
    return "{\n" .. table.concat(out) .. ind .. "}"
  end
  if type(v) == "string" then return string.format("%q", v) end
  if type(v) == "number" then return string.format("%.14g", v) end
  return tostring(v)
end
local f = assert(io.open(path, "w"))
f:write("mission = " .. write(mission, "") .. "\n")
f:close()
"""


def add_room(miz: Path) -> None:
    with zipfile.ZipFile(miz) as z:
        entries = [(i, z.read(i)) for i in z.infolist()]
    with tempfile.TemporaryDirectory() as tmp:
        mission, script = Path(tmp) / "mission", Path(tmp) / "add_room.lua"
        mission.write_bytes(next(data for i, data in entries if i.filename == "mission"))
        script.write_text(ADD_ROOM)
        r = subprocess.run(["luajit", str(script), str(mission)], capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit(f"adding the room failed:\n{r.stderr}")
        changed = mission.read_bytes()
    with zipfile.ZipFile(miz, "w", zipfile.ZIP_DEFLATED) as z:
        for info, data in entries:
            z.writestr(info.filename, changed if info.filename == "mission" else data)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    ap.add_argument("--out", type=Path, default=ROOT / "build")
    args = ap.parse_args()
    miz = build(args.template, args.out, NAME, "lua/devtools/room_probe.lua", "", "Log who spawns in what",
                clients=True, extra={"client_groups": [JET], "drop_players": True})
    add_room(miz)
    print(f"wrote {miz}")


if __name__ == "__main__":
    main()
