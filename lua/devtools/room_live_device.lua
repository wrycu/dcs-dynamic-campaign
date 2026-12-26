--[[
The room probe's live screen (item 41), the part that reads: run at the end of the ready room mod's
SlideScreen.lua (tools/room_live_probe.py adds the line), in the cockpit's Lua. Reads
room_live_data.lua, which the probe rewrites while the pilot sits there, and sets the cockpit
parameters that room_live_page.lua draws from:

  ROOM_LIVE = { seq = 1, on = 1, text = "...", symbols = { { x, y }, ... } }

x and y are metres from the middle of the screen (1.8 wide, 1.2 high). Symbols glide to a new place.
]]
local STEP, READ_S, SPEED = 0.05, 0.25, 0.4   -- s, s, m/s
local SYMBOLS = 5   -- as in room_live_page.lua
local DATA = LockOn_Options.script_path .. "room_live_data.lua"

local function note(msg) pcall(function() log.write("ROOM-PROBE", log.INFO, "screen: " .. msg) end) end

local p_on, p_text = get_param_handle("ROOM_LIVE_ON"), get_param_handle("ROOM_LIVE_TEXT")
local sym = {}
for i = 1, SYMBOLS do
  sym[i] = { x = get_param_handle("ROOM_LIVE_X" .. i), y = get_param_handle("ROOM_LIVE_Y" .. i),
             on = get_param_handle("ROOM_LIVE_S" .. i) }
  sym[i].on:set(0)
end
p_on:set(0)
p_text:set("")

local seq, since_read, last_err, state

local function read()
  local ok, err = pcall(dofile, DATA)   -- half written: an error now, right at the next read
  if not ok then
    if tostring(err) ~= last_err then last_err = tostring(err); note("read failed: " .. last_err) end
    return
  end
  local s = ROOM_LIVE
  if type(s) ~= "table" or s.seq == seq then return end
  seq, state = s.seq, s
  p_on:set(s.on)
  p_text:set(s.text)
  for i = 1, SYMBOLS do
    local to, me = s.symbols[i], sym[i]
    if to and not me.cx then me.cx, me.cy = to[1], to[2] end   -- new: no glide
    if not to then me.cx = nil end
    me.on:set(to and s.on or 0)
  end
  note("read number " .. tostring(seq))
end

local function glide()
  for i = 1, SYMBOLS do
    local me, to = sym[i], state and state.symbols[i]
    if to and me.cx then
      local dx, dy = to[1] - me.cx, to[2] - me.cy
      local d, step = math.sqrt(dx * dx + dy * dy), SPEED * STEP
      if d <= step then me.cx, me.cy = to[1], to[2]
      else me.cx, me.cy = me.cx + dx / d * step, me.cy + dy / d * step end
      me.x:set(me.cx)
      me.y:set(me.cy)
    end
  end
end

local slides_update = update
make_default_activity(STEP)
function update()
  slides_update()
  since_read = (since_read or READ_S) + STEP
  if since_read >= READ_S then since_read = 0; read() end
  glide()
end

-- What else this Lua could use to get its data, for the design.
note(string.format("device loaded; io %s, lfs %s, require %s, loadfile %s", type(io), type(lfs), type(require), type(loadfile)))
