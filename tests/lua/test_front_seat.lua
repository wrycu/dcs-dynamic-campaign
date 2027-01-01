-- The dedicated server in the briefing room's first seat (campaign_hooks.lua, front_seat): only where tools.room_install --server was run.
local dir = os.tmpname(); os.remove(dir); os.execute('mkdir -p "' .. dir .. '/Config" "' .. dir .. '/Mods/aircraft/VNAO_Ready_Room/Cockpit/Scripts"')
local function write(name, text) local f = assert(io.open(dir .. "/" .. name, "w")); f:write(text); f:close() end
local DEVICES, PLUGINS = "Mods/aircraft/VNAO_Ready_Room/Cockpit/Scripts/device_init.lua", "Config/pluginsEnabled.lua"

local function hooks()
  local calls, callbacks, slots = {}, nil, { [1] = "", [2] = "" }
  local env = setmetatable({
    log = { INFO = 1, ERROR = 2, WARNING = 3, write = function(_, level, m) if level == 2 then error(m) end end },
    lfs = { writedir = function() return dir .. "/" end },
    net = { get_my_player_id = function() return 1 end, get_player_list = function() return { 1, 2 } end,
            get_player_info = function(id) return { id = id, name = "p" .. id, ucid = "u", side = slots[id] ~= "" and 2 or 0, slot = slots[id] } end,
            force_player_slot = function(id, side, slot) calls[#calls + 1] = "force " .. id .. " " .. side .. " " .. slot; slots[id] = slot; return true end,
            spawn_player = function() calls[#calls + 1] = "spawn" end,
            lua2json = function() return "{}" end, json2lua = function() return {} end },
    Sim = { isServer = function() return true end, isMultiplayer = function() return true end, getRealTime = function() return 0 end,
            getMissionFilename = function() return "x.miz" end, getAvailableSlots = function() return {} end,
            getUnitType = function() return "" end, setUserCallbacks = function(c) callbacks = c end },
    require = function(name)
      if name == "socket" then return { gettime = function() return 1 end, tcp = function() error("no network") end } end
      if name == "lfs" then return { writedir = function() return dir .. "/" end } end
      error("no " .. name)
    end,
  }, { __index = _G })
  env._G = env
  setfenv(assert(loadfile("lua/hooks/campaign_hooks.lua")), env)()
  assert(callbacks, "the Hooks didn't load")
  return env.CampaignHooks, calls, callbacks
end

local function eq(a, b, what) assert(a == b, (what or "") .. ": " .. tostring(a) .. " ~= " .. tostring(b)) end

-- not set up, or only half: the server never takes a seat
eq(hooks().front_ready, false, "nothing there")
write(DEVICES, "-- CAMPAIGN DEDICATED SERVER: no screens\n")
eq(hooks().front_ready, false, "voice chat on")
write(PLUGINS, 'pluginsEnabled = \n{\n\t["VoiceChat"] = true,\n}\n')
eq(hooks().front_ready, false, "voice chat on in the file")
local H, calls = hooks()
eq(H.commands.front_seat({ step = "spawn" }).ready, false); eq(#calls, 0, "it spawned all the same")
eq(#H.commands.players(), 2)

write(PLUGINS, 'pluginsEnabled = \n{\n\t["VoiceChat"] = false,\n}\n')
local callbacks
H, calls, callbacks = hooks()
eq(H.front_ready, true)
eq(#H.commands.players(), 1, "the server itself isn't a player"); eq(H.commands.players()[1].id, 2)
local s = H.commands.front_seat({})
eq(s.slot, ""); eq(s.spawned, false)
s = H.commands.front_seat({ step = "take", slot = "5" })
eq(s.ok, true); eq(s.slot, "5"); eq(s.spawned, false)
eq(H.commands.front_seat({ step = "spawn" }).spawned, true)
eq(table.concat(calls, ", "), "force 1 2 5, spawn")
callbacks.onMissionLoadBegin()
eq(H.commands.front_seat({}).spawned, false, "the next mission")
os.execute('rm -r "' .. dir .. '"')
print("ok")
