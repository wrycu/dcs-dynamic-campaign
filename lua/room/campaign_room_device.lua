--[[
The campaign's briefing room (backlog item 41), the part that reads: run at the end of the VNAO Ready
Room mod's SlideScreen.lua (tools/room_install.py adds the line), in the cockpit's Lua. Reads
campaign_room_live.lua, which the client script rewrites every few seconds, and sets the parameters
campaign_room_page.lua draws from. Symbols move smoothly to a new place near their last one.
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
local pools, labels, lines = {}, {}, {}
for _, p in ipairs(CAMPAIGN_ROOM_POOL) do
  pools[p.kind] = {}
  for i = 1, p.n do pools[p.kind][i] = element(p.kind .. i) end
end
for i = 1, CAMPAIGN_ROOM_LABELS do
  labels[i] = element("label" .. i)
  labels[i].t = get_param_handle("ROOM_T_label" .. i)
  labels[i].t:set("")
end
for i = 1, CAMPAIGN_ROOM_LINES do
  lines[i] = get_param_handle("ROOM_LINE" .. i)
  lines[i]:set("")
end

-- Text for a parameter the screen draws as text. DCS keeps a string that reads as a number as a number, and
-- crashes drawing that with "%s" (2026-12-26: a line with only "140" on it): so never one of those.
local function words(s)
  s = tostring(s or "")
  return tonumber(s) and s .. " ." or s
end

local moving = {}   -- element -> steps left

local function place(e, u, v)
  if type(u) ~= "number" or type(v) ~= "number" then
    if e.cu then e.on:set(0); e.cu = nil; moving[e] = nil end
    return
  end
  if e.cu and (u ~= e.tu or v ~= e.tv) and math.abs(u - e.cu) < NEAR and math.abs(v - e.cv) < NEAR then
    e.tu, e.tv = u, v
    moving[e] = math.floor(GLIDE_S / STEP)
  elseif not e.cu or u ~= e.tu or v ~= e.tv then
    e.cu, e.cv, e.tu, e.tv = u, v, u, v
    moving[e] = nil
    e.u:set(u); e.v:set(v); e.on:set(1)
  end
end

local function apply(d)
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

local slides_update, since = update, READ_S
make_default_activity(STEP)
local function step()
  since = since + STEP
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
