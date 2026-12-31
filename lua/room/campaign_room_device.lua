--[[
The campaign's briefing room (backlog item 41), the part that reads: run at the end of the VNAO Ready
Room mod's SlideScreen.lua (tools/room_install.py adds the line), in the cockpit's Lua. Reads
campaign_room_live.lua, which the client script rewrites every few seconds, and sets the parameters
campaign_room_page.lua and campaign_room_board.lua draw from. A click on a line of the board goes into
campaign_room_click.lua, for the client script to pass on. Symbols move smoothly to a new place near their last one.
]]
dofile(LockOn_Options.script_path .. "campaign_room_pool.lua")

local STEP, READ_S = 0.05, 0.5
local GLIDE_S, NEAR = 3.0, 0.03   -- as often as the server sends; further than this (m) it jumps
local LIVE = LockOn_Options.script_path .. "campaign_room_live.lua"

local function note(msg) pcall(function() log.write("CAMPAIGN-ROOM", log.INFO, msg) end) end

local function element(id)
  local e = { on = get_param_handle("ROOM_ON_" .. id), u = get_param_handle("ROOM_U_" .. id),
              v = get_param_handle("ROOM_V_" .. id) }
  e.on:set(0)
  return e
end
local pools, labels, lines, buttons = {}, {}, {}, {}
for _, p in ipairs(CAMPAIGN_ROOM_POOL) do
  pools[p.kind] = {}
  for i = 1, p.n do pools[p.kind][i] = element(p.kind .. i) end
end
local zoom, pan_u, pan_v = get_param_handle("ROOM_ZOOM"), get_param_handle("ROOM_PAN_U"), get_param_handle("ROOM_PAN_V")
zoom:set(0)   -- nothing of the map until it's known which
local tab, tabs = get_param_handle("ROOM_TAB"), {}
local sub, subs = get_param_handle("ROOM_SUB"), {}     -- the details tab's own; 0: none
sub:set(0)
for i = 1, CAMPAIGN_ROOM_SUBS do
  subs[i] = { text = get_param_handle("ROOM_SUB_TEXT" .. i) }
  subs[i].text:set("")
end
tab:set(0)
for i = 1, CAMPAIGN_ROOM_TABS do
  tabs[i] = { text = get_param_handle("ROOM_TAB_TEXT" .. i) }
  tabs[i].text:set("")
end
local stations, stores = {}, {}   -- the loadout tab's: its boxes, and each picture's copies
for i = 1, CAMPAIGN_ROOM_STATIONS.n do
  stations[i] = element("station" .. i)
  stations[i].t = get_param_handle("ROOM_T_station" .. i)
  stations[i].t:set("")
  stations[i].look = get_param_handle("ROOM_K_station" .. i)
  stations[i].look:set(0)
  stations[i].many = { on = get_param_handle("ROOM_N_station" .. i), t = get_param_handle("ROOM_X_station" .. i) }
  stations[i].many.on:set(0)
  stations[i].many.t:set("")
  stations[i].click = {}
end
for name, n in pairs(CAMPAIGN_ROOM_STORES) do
  stores[name] = {}
  for i = 1, n do stores[name][i] = element("store_" .. name .. "_" .. i) end
end
local frames = {}   -- the jet's picture
for _, name in ipairs(CAMPAIGN_ROOM_FRAMES) do
  frames[name] = get_param_handle("ROOM_FRAME_" .. name)
  frames[name]:set(0)
end
local cells = {}
for i = 1, CAMPAIGN_ROOM_CELLS do cells[i] = {} end
local rings = {}
for i = 1, CAMPAIGN_ROOM_RINGS do rings[i] = get_param_handle("ROOM_ON_ring" .. i) end
for i = 1, CAMPAIGN_ROOM_LABELS do
  labels[i] = element("label" .. i)
  labels[i].t = get_param_handle("ROOM_T_label" .. i)
  labels[i].t:set("")
end
for i = 1, CAMPAIGN_ROOM_LINES do
  lines[i] = get_param_handle("ROOM_LINE" .. i)
  lines[i]:set("")
  buttons[i] = { on = get_param_handle("ROOM_BUTTON" .. i) }
  buttons[i].on:set(0)
end

-- Text for a parameter the screen draws as text. DCS keeps a string that reads as a number as a number, and
-- crashes drawing that with "%s" (2026-12-26: a line with only "140" on it): so never one of those.
local function words(s)
  s = tostring(s or "")
  return tonumber(s) and s .. " ." or s
end

-- A station's name ("5", "5L", "R-CFT"): a number as words() would have it reads "5 .", so "#5".
local function station_name(s)
  s = tostring(s or "")
  return tonumber(s) and "#" .. s or s
end

local moving = {}   -- element -> steps left
local jump = false   -- the map has been moved or zoomed: everything on it goes to its new place at once
local shown         -- the view it was

local function place(e, u, v)
  if type(u) ~= "number" or type(v) ~= "number" then
    if e.cu then e.on:set(0); e.cu = nil; moving[e] = nil end
    return
  end
  if e.cu and not jump and (u ~= e.tu or v ~= e.tv) and math.abs(u - e.cu) < NEAR and math.abs(v - e.cv) < NEAR then
    e.tu, e.tv = u, v
    moving[e] = math.floor(GLIDE_S / STEP)
  elseif not e.cu or u ~= e.tu or v ~= e.tv then
    e.cu, e.cv, e.tu, e.tv = u, v, u, v
    moving[e] = nil
    e.u:set(u); e.v:set(v); e.on:set(1)
  end
end

-- Line i is a button (b: its key and hint) or not: its colour, and whether DCS lets it be clicked. The
-- clickable points may come up after this script: tried again at the next read until it's done. The map's cells likewise.
local function button(me, name, b)
  me.key = b and type(b.k) == "string" and b.k or nil
  if me.on then me.on:set(b and (tonumber(b.c) or 1) or 0) end   -- 2: grey, without a key too
  local hint = me.key and tostring(b.h or "") or ""
  if me.done == hint .. (me.key and "+" or "-") then return end
  local ok = pcall(function()
    local point = get_clickable_element_reference(name)
    point:hide(not me.key)
    if me.key then point:set_hint(hint) end
  end)
  if ok then me.done = hint .. (me.key and "+" or "-") end
end

local function apply(d)
  local z = tonumber(d.zoom) or 0
  jump, shown = d.view ~= shown, d.view
  local pan = type(d.pan) == "table" and d.pan or {}
  zoom:set(z); pan_u:set(pan[1] or 0); pan_v:set(pan[2] or 0)
  local symbols = type(d.symbols) == "table" and d.symbols or {}
  for kind, pool in pairs(pools) do
    local flat = type(symbols[kind]) == "table" and symbols[kind] or {}
    for i, e in ipairs(pool) do place(e, flat[2 * i - 1], flat[2 * i]) end
  end
  for i, e in ipairs(labels) do
    local l = type(d.labels) == "table" and d.labels[i] or {}
    e.t:set(words(l.t))
    place(e, l.u, l.v)
  end
  for i, p in ipairs(lines) do p:set(words(type(d.text) == "table" and d.text[i])) end
  local on = {}
  for _, i in ipairs(type(d.rings) == "table" and d.rings or {}) do on[i] = true end
  for i, p in ipairs(rings) do p:set(on[i] and z or 0) end   -- drawn for each zoom
  local at = {}
  for _, b in ipairs(type(d.buttons) == "table" and d.buttons or {}) do if b.at then at[b.at] = b end end
  for i = 1, CAMPAIGN_ROOM_LINES do button(buttons[i], "CAMPAIGN_LINE_" .. i, at[i]) end
  at = {}
  for _, b in ipairs(type(d.cells) == "table" and d.cells or {}) do if b.at then at[b.at] = b end end
  for i = 1, CAMPAIGN_ROOM_CELLS do button(cells[i], "CAMPAIGN_MAP_" .. i, at[i]) end
  for i, me in ipairs(tabs) do
    local t = type(d.tabs) == "table" and d.tabs[i] or {}
    me.text:set(words(t.t))
    button(me, "CAMPAIGN_TAB_" .. i, t)
  end
  tab:set(tonumber(d.tab) or 0)
  for i, me in ipairs(subs) do
    local t = type(d.subs) == "table" and d.subs[i] or {}
    me.text:set(words(t.t))
    button(me, "CAMPAIGN_SUB_" .. i, t)
  end
  sub:set(tonumber(d.sub) or 0)
  for name, p in pairs(frames) do p:set(d.frame == name and 1 or 0) end
  jump = true   -- the loadout's change at once
  local used = {}
  at = {}
  for _, s in ipairs(type(d.stations) == "table" and d.stations or {}) do if s.at then at[s.at] = s end end
  for i, me in ipairs(stations) do
    local s = at[i] or {}
    me.t:set(station_name(s.t))
    me.look:set(s.t and (tonumber(s.c) or (s.k and 2 or 1)) or 0)
    button(me.click, "CAMPAIGN_STATION_" .. i, s)
    me.many.t:set(words(s.x))
    me.many.on:set(s.x and s.u and 1 or 0)
    place(me, s.u, s.u and 0)
    local copies = s.p and stores[s.p]
    if copies then
      used[s.p] = (used[s.p] or 0) + 1
      if copies[used[s.p]] then place(copies[used[s.p]], s.u, 0) end
    end
  end
  for name, copies in pairs(stores) do
    for i = (used[name] or 0) + 1, #copies do place(copies[i]) end
  end
end

local last_err, reads, changes, seen = nil, 0, 0, nil
local function read()
  CAMPAIGN_ROOM_LIVE = nil
  local ok, err = pcall(dofile, LIVE)   -- half written: an error now, right at the next read
  if ok and type(CAMPAIGN_ROOM_LIVE) == "table" then ok, err = pcall(apply, CAMPAIGN_ROOM_LIVE) end
  if ok then
    reads = reads + 1
    local first = type(CAMPAIGN_ROOM_LIVE) == "table" and type(CAMPAIGN_ROOM_LIVE.text) == "table" and CAMPAIGN_ROOM_LIVE.text[1]
    if first and first ~= seen then   -- the campaign's clock: new data
      seen, changes = first, changes + 1
      if changes <= 3 or changes % 20 == 0 then note("update " .. changes .. " on the screen: " .. tostring(first)) end
    end
  elseif tostring(err) ~= last_err then
    last_err = tostring(err)
    note("read failed: " .. last_err)
  end
end

-- ----- clicks -----

local function click_file()
  local ok, dir = pcall(function() return lfs.writedir() end)
  local name = "campaign_room_click.lua"
  local f = ok and dir and io.open(dir .. "Mods\\aircraft\\VNAO_Ready_Room\\Cockpit\\Scripts\\" .. name, "wb")
  return f or assert(io.open(LockOn_Options.script_path .. name, "wb"))
end
-- What command n of ours is: a line of the board, a cell of the map, a tab, one of the details tab's own or a station of the loadout.
local COMMANDS = CAMPAIGN_ROOM_LINES + CAMPAIGN_ROOM_CELLS + CAMPAIGN_ROOM_TABS + CAMPAIGN_ROOM_SUBS + CAMPAIGN_ROOM_STATIONS.n
local function thing(n)
  if n <= CAMPAIGN_ROOM_LINES then return buttons[n], "line " .. n end
  n = n - CAMPAIGN_ROOM_LINES
  if n <= CAMPAIGN_ROOM_CELLS then return cells[n], "cell " .. n end
  n = n - CAMPAIGN_ROOM_CELLS
  if n <= CAMPAIGN_ROOM_TABS then return tabs[n], "tab " .. n end
  n = n - CAMPAIGN_ROOM_TABS
  if n <= CAMPAIGN_ROOM_SUBS then return subs[n], "sub " .. n end
  return stations[n - CAMPAIGN_ROOM_SUBS].click, "station " .. n - CAMPAIGN_ROOM_SUBS
end
local clock, clicked = 0, -1   -- seconds in the room; the last click
local slides_command = SetCommand
function SetCommand(command, value)
  local n = command - CAMPAIGN_ROOM_CLICK
  if n < 1 or n > COMMANDS then return slides_command(command, value) end
  local me, name = thing(n)
  local key = me.key
  if not key or value <= 0 or clock - clicked < 0.3 then return end   -- let go, or a double click
  clicked = clock
  local ok, err = pcall(function()
    local f = click_file()
    f:write("click " .. key .. " end")
    f:close()
  end)
  note(ok and ("clicked " .. name .. ": " .. key) or ("click failed: " .. tostring(err)))
end
for i = 1, COMMANDS do dev:listen_command(CAMPAIGN_ROOM_CLICK + i) end

local slides_update, since = update, READ_S
make_default_activity(STEP)
local function step()
  since, clock = since + STEP, clock + STEP
  if since >= READ_S then since = 0; read() end
  for e, n in pairs(moving) do
    e.cu, e.cv = e.cu + (e.tu - e.cu) / n, e.cv + (e.tv - e.cv) / n
    e.u:set(e.cu); e.v:set(e.cv)
    moving[e] = n > 1 and n - 1 or nil
  end
end
local failed
function update()
  slides_update()
  local ok, err = pcall(step)   -- an error would stop the screen for good, and DCS wouldn't say
  if not ok and tostring(err) ~= failed then failed = tostring(err); note("update failed: " .. failed) end
end
note("screen loaded")
