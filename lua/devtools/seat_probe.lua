-- Seat probe (standalone; copy into the SERVER's Saved Games/<DCS>/Scripts/Hooks/, delete when done).
--
-- Can the dedicated server itself hold the front seat of the briefing room? The room only exists while somebody's in that seat, so when
-- that player goes to their jet, everybody else loses it (docs/audit-multiplayer.md, M2). With the campaign server stopped, join and
-- type in chat, a few seconds apart:
--
--     !sit      the server takes the front seat
--     !spawn    the server spawns into it, as a player's Fly button does
--     !in       you go to seat 3
--     !out      the server leaves the seat
--     !who      everybody's seat
--
-- Every step is answered in chat and logged in the server's dcs.log (SEAT-PROBE).

local Sim = Sim or DCS
local has_rpc, RPC = pcall(require, "RPC")
local SERVER = 1
local later = {}      -- { at, f }

local function say(msg)
  log.write("SEAT-PROBE", log.INFO, msg)
  net.send_chat("SEAT-PROBE " .. msg, true)
end

local function after(s, f) later[#later + 1] = { at = Sim.getRealTime() + s, f = f } end

local function try(what, f, ...)
  log.write("SEAT-PROBE", log.INFO, what .. " ...")      -- first, so that a crash shows what did it
  local ok, res = pcall(f, ...)
  say(what .. ": " .. (ok and "returned " or "error ") .. tostring(res))
end

local function slot_of(id) return tostring((net.get_player_info(id) or {}).slot or "") end

local function who()
  for _, id in pairs(net.get_player_list() or {}) do
    local i = net.get_player_info(id) or {}
    say(string.format("player %s: side %s, slot '%s'", tostring(id), tostring(i.side), tostring(i.slot)))
  end
end

local function room()
  for _, s in pairs(Sim.getAvailableSlots("blue") or {}) do
    if s.type == "VNAO_Ready_Room" then return (tostring(s.unitId):match("^(%d+)")) end
  end
end

local function sit(unit)
  try("force_player_slot(server, 2, " .. unit .. ")", net.force_player_slot, SERVER, 2, unit)
  after(1.5, function()
    if slot_of(SERVER) == unit then return who() end
    try("not in it; set_slot(2, " .. unit .. ")", net.set_slot, 2, unit)
    after(1.5, who)
  end)
end

local function get_in(id, unit)
  try("force_player_slot(you, 2, " .. unit .. "_3)", net.force_player_slot, id, 2, unit .. "_3")
  after(1.5, function()
    if has_rpc then try("campaignEnter to you", RPC.sendEvent, id, "campaignEnter") else say("no RPC here") end
    after(2, who)
  end)
end

local callbacks = {}

function callbacks.onPlayerTrySendChat(id, msg)
  if type(msg) ~= "string" or id == SERVER then return end
  local cmd = msg:match("^!(%a+)%s*$")
  if not cmd then return end
  local unit = room()
  if cmd == "who" then who()
  elseif not unit then say("no briefing room in this mission")
  elseif cmd == "sit" then sit(unit)
  elseif cmd == "spawn" then try("spawn_player()", net.spawn_player); after(2, who)
  elseif cmd == "in" then get_in(id, unit)
  elseif cmd == "out" then try("force_player_slot(server, 0, '')", net.force_player_slot, SERVER, 0, ""); after(1.5, who)
  else return end
  return ""
end

function callbacks.onSimulationFrame()
  local now = Sim.getRealTime()
  for i = #later, 1, -1 do
    if later[i].at <= now then
      local f = table.remove(later, i).f
      local ok, err = pcall(f)
      if not ok then log.write("SEAT-PROBE", log.ERROR, tostring(err)) end
    end
  end
end

Sim.setUserCallbacks(callbacks)
log.write("SEAT-PROBE", log.INFO, "loaded: !sit, !spawn, !in, !out, !who in chat")
