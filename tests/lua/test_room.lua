-- The briefing room's screen, end to end (tests/test_room.py): the client script writes what the server
-- sent (arg[2], a Lua table), then the room's cockpit scripts load it, as DCS would run them.
--   luajit test_room.lua <saved games> <message.lua> <client script>
local SG, MESSAGE, CLIENT = arg[1] .. "/", arg[2], arg[3]
local SP = SG .. "Mods/aircraft/VNAO_Ready_Room/Cockpit/Scripts/"
local function fix(p) return (p:gsub("\\", "/")) end

-- ----- the client script: only its room section, with what it uses from the rest -----
local f = assert(io.open(CLIENT)); local src = f:read("*a"); f:close()
local a = assert(src:find("-- ---------- Item 41: the briefing room ----------", 1, true))
local b = assert(src:find("Sim.setUserCallbacks(callbacks)", a, true))
local events, commands, now, unit, slot = {}, {}, 0, nil, "9"
local clock, there = 100, true
local env = setmetatable({
  RPC = { method = {} }, callbacks = { onSimulationStop = function() end },
  os = { clock = function() return clock end }, darkroom = { active = function() return false end },
  lfs = { writedir = function() return SG end,
          attributes = function(p) local h = io.open(fix(p)); if h then h:close(); return {} end end },
  io = { open = function(p, m) return io.open(fix(p), m) end },
  to_server = function(_, stage, text) events[#events + 1] = stage .. (text and ": " .. text or "") end,
  from_server = function() return true end, log_error = function(m) print("ERROR " .. m) end,
  Sim = { getRealTime = function() return now end,
          getAvailableSlots = function(side) return side == "blue" and { { unitId = "9", type = there and "VNAO_Ready_Room" or "A-10C_2" } } or {} end },
  Export = { LoGetSelfData = function() return unit and { Name = unit } end },
  export_fn = function() return function(id, v) commands[#commands + 1] = id .. "=" .. v end end,
  require = function() return { getEnvTable = function() return { Actions = { iCommandViewCockpitChangeSeat = 1602 } } end } end,
  net = { get_my_player_id = function() return 1 end, get_player_info = function() return slot end },
}, { __index = _G })
env.callbacks.onSimulationFrame = function() end
setfenv(assert(loadstring(src:sub(a, b - 1))), env)()
local message, big = dofile(MESSAGE)
if #big.cut == 0 then env.RPC.method.campaignRoom(1, message) end
env.net.json2lua = function(s) assert(s == big.json, "not the text that was sent"); return { message } end
env.RPC.method.campaignPart(1, { id = 1, part = 1, parts = 2, method = "campaignRoom", text = "[" })   -- never completed
for i, p in ipairs(big.cut) do   -- a big message, its pieces in any order
  assert(#events == 0, "before all its pieces are here")
  env.RPC.method.campaignPart(1, p)
  if i == 1 then env.RPC.method.campaignPart(1, p) end   -- twice: once is enough
end
if message.static then assert(table.remove(events, 1) == "room: map") end
for _, e in ipairs(events) do error("client: " .. e) end

-- Joining blue: a place in the room asked for, once a mission; after that only said that they're back.
local function join()
  env.ask_at = clock + 1
  env.callbacks.onSimulationFrame(); assert(env.ask_at, "too soon")
  clock = clock + 1
  for _ = 1, 3 do env.callbacks.onSimulationFrame() end
  return table.remove(events, 1)
end
assert(join() == "room: joined")
assert(join() == "room: spectating")
env.callbacks.onSimulationStop(); there = false
assert(join() == "room: no room")
assert(#events == 0, "once each time")
events = {}

-- In the room it leaves the seat alone: DCS doesn't change it in multiplayer (tools/room_install.py).
unit = "VNAO_Ready_Room"
for _ = 1, 100 do now = now + 0.1; env.callbacks.onSimulationFrame() end
assert(#commands == 0, "seat: " .. table.concat(commands, ","))

-- ----- the cockpit -----
local params, elements = {}, {}
local function state()
  local e = setmetatable({}, { __index = _G }); e._G = e
  e.LockOn_Options = { script_path = SP, common_script_path = "COMMON/", init_conditions = {} }
  e.dofile = function(p)
    if p:match("^COMMON") then return end
    return setfenv(assert(loadfile(p)), e)()
  end
  e.log = { INFO = 1, write = function(_, _, m) print("LOG " .. m) end }
  return e
end
local dev = state()
dev.get_param_handle = function(n)
  -- as DCS (crash of 2026-12-26): text that reads as a number is kept as a number
  return { set = function(_, v) assert(v ~= nil, n); params[n] = tonumber(v) or v end, get = function() return params[n] or 0 end }
end
dev.lfs = { writedir = function() return SG end }
dev.io = { open = function(p, m) return io.open(fix(p), m) end }
dev.dev = { listen_command = function(_, n) dev.listening = (dev.listening or 0) + 1 end }
dev.SetCommand = function(c) assert(c == 10001, "the slides' own command: " .. c) end
local points, late = {}, true   -- the clickable points: not there yet at the first read
dev.get_clickable_element_reference = function(name)
  if late then return nil end
  points[name] = points[name] or { hide = function(s, v) s.hidden = v end, set_hint = function(s, v) s.hint = v end }
  return points[name]
end
dev.make_default_activity = function(s) dev.step = s end
dev.update = function() end
dev.dofile(SP .. "campaign_room_device.lua")
dev.update(); late = false
for _ = 1, 40 do dev.update() end
-- Click every line, twice (a double click) and let go: the client script passes the buttons' keys on, once each.
dev.SetCommand(10001, 1)
events = {}
env.callbacks.onSimulationFrame()
local LINES, CELLS = dev.CAMPAIGN_ROOM_LINES, dev.CAMPAIGN_ROOM_CELLS
local function point(n)
  if n <= LINES then return "CAMPAIGN_LINE_" .. n end
  if n <= LINES + CELLS then return "CAMPAIGN_MAP_" .. n - LINES end
  n = n - LINES - CELLS
  if n <= dev.CAMPAIGN_ROOM_TABS then return "CAMPAIGN_TAB_" .. n end
  n = n - dev.CAMPAIGN_ROOM_TABS
  return n <= dev.CAMPAIGN_ROOM_SUBS and "CAMPAIGN_SUB_" .. n or "CAMPAIGN_STATION_" .. n - dev.CAMPAIGN_ROOM_SUBS
end
for n = 1, LINES + CELLS + dev.CAMPAIGN_ROOM_TABS + dev.CAMPAIGN_ROOM_SUBS + dev.CAMPAIGN_ROOM_STATIONS.n do
  for _ = 1, 20 do dev.update() end
  dev.SetCommand(10100 + n, 1); dev.SetCommand(10100 + n, 0); dev.SetCommand(10100 + n, 1)
  local before = #events
  for _ = 1, 3 do clock = clock + 0.2; env.callbacks.onSimulationFrame() end
  local p = assert(points[point(n)], "no point " .. n)
  assert(#events - before == (p.hidden and 0 or 1), "clicks on line " .. n .. ": " .. #events - before)
  if not p.hidden then print("CLICK " .. n .. " " .. events[#events] .. " | " .. p.hint) end
end
-- One left from the last mission goes nowhere.
env.callbacks.onSimulationStop()
local old = io.open(SP .. "campaign_room_click.lua", "wb"); old:write("click join:f:old end"); old:close()
local before = #events
for _ = 1, 3 do clock = clock + 0.2; env.callbacks.onSimulationFrame() end
assert(#events == before, "an old click")

local page = state()
page.SetScale, page.METERS, page.GetScale = function() end, 1, function() return 1 end
page.h_clip_relations = {}
page.create_guid_string = function() return "e" .. #elements end
-- As DCS (2026-12-26, "attempt to index field 'controllers' (a string value)"): what's set on an element can't be read back.
local raw = {}
page.CreateElement = function(k)
  local e, own = {}, { kind = k }
  raw[e] = own
  return setmetatable(e, { __newindex = own, __index = function(_, f) error("reads an element's " .. tostring(f), 2) end })
end
page.MakeMaterial = function(file, c) return { c[1], c[2], c[3], file = file } end
page.MakeFont = function(_, c) return assert(c, "a font without a colour") end
page.Add = function(x) elements[#elements + 1] = assert(raw[x], "not an element") end
page.dofile(SP .. "campaign_room_page.lua")
local on_map = #elements
page.LockOn_Options.common_script_path = "COMMON/"   -- the whiteboard: the screen its init.lua names
page.indicator_types, page.render_purpose = {}, {}
page.dofile(SP .. "campaign_room_board_init.lua")
for _, s in ipairs(page.pages[page.init_pageID]) do page.dofile(page.page_subsets[s]) end

-- What a pilot would see, as JSON-ish lines for the test and the preview: polygons, then texts.
local function shown(e)
  local u, v, text = 0, 0, e.value
  for _, c in ipairs(e.controllers or {}) do
    local value = params[e.element_params[c[2] + 1]]
    if c[1] == "parameter_in_range" and not ((value or 0) >= c[3] and value <= c[4]) then return end
    if c[1] == "move_left_right_using_parameter" then u = value * c[3] end
    if c[1] == "move_up_down_using_parameter" then v = value * c[3] end
    if c[1] == "text_using_parameter" then
      assert(type(value) == "string", "DCS would crash: %s with the number " .. tostring(value))
      text = value
    end
  end
  return true, u, v, text
end
for n, e in ipairs(elements) do
  if n == on_map + 1 then print("BOARD") end
  local on, u, v, text = shown(e)
  if on and e.kind == "ceMeshPoly" and e.isvisible ~= false then
    for i = 1, #e.indices, 3 do
      local out = { "TRI", e.material[1], e.material[2], e.material[3] }
      for k = 0, 2 do
        local p = assert(e.vertices[e.indices[i + k] + 1], "index past the vertices")
        out[#out + 1] = string.format("%.5f", p[1] + u); out[#out + 1] = string.format("%.5f", p[2] + v)
      end
      print(table.concat(out, " "))
    end
  elseif on and e.kind == "ceTexPoly" then
    local a, b = e.vertices[1], e.vertices[3]
    print(string.format("PIC %.4f %.4f %.4f %.4f %s", a[1] + u, a[2] + v, b[1] + u, b[2] + v, e.material.file))
  elseif on and e.kind == "ceStringPoly" and text and text ~= "" then
    print(string.format("INK %d %d %d", e.material[1], e.material[2], e.material[3]))   -- the next text's colour
    print(string.format("TEXT %.4f %.4f %.4f %s %s", e.init_pos[1] + u, e.init_pos[2] + v, e.stringdefs[1], e.alignment, text))
  end
end
print("ELEMENTS " .. #elements)
