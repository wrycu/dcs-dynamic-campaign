--[[
The campaign's briefing room (backlog item 41), the part that draws: an extra layer over the slides of
the VNAO Ready Room mod's screen (tools/room_install.py adds it to the screen's init.lua). DCS runs it
each time a pilot enters the room.

What stays put is drawn from campaign_room_static.lua as it is then: the ground, water, borders,
roads, the front, airbases and towns. What moves (symbols and their labels) is a pool of elements,
shown and placed by the cockpit parameters campaign_room_device.lua sets. Both files come from
campaign/room.py through the client script. The text is on the whiteboard (campaign_room_board.lua).
]]
dofile(LockOn_Options.script_path .. "SlideScreen/Indicator/definitions.lua")
dofile(LockOn_Options.script_path .. "campaign_room_pool.lua")

local W, H = screenHalfSizeX, screenHalfSize
local M = GetScale()
local FONT = "font_dejavu_lgc_sans_22"
local NARROW = 0.38   -- stringdefs' width for its height: equal ones come out 1.5 times as wide as high
local CHUNK = 100   -- quads in one mesh

local function note(msg) pcall(function() log.write("CAMPAIGN-ROOM", log.INFO, msg) end) end

local COLORS = {
  back = { 16, 20, 24 }, blue = { 28, 48, 78 }, red = { 84, 34, 32 }, water = { 12, 26, 44 },
  border = { 120, 120, 120 }, road = { 88, 80, 62 }, front = { 240, 240, 240 },
  base_blue = { 110, 180, 255 }, base_red = { 255, 110, 95 }, base_none = { 170, 170, 170 },
  ground_blue = { 70, 145, 255 }, ground_red = { 255, 70, 55 }, sam_blue = { 70, 145, 255 },
  sam_red = { 255, 120, 40 }, air_blue = { 130, 205, 255 }, air_red = { 255, 80, 160 },
  air_player = { 255, 225, 60 }, battle = { 205, 120, 255 }, route = { 255, 255, 255 }, mate = { 255, 225, 60 },
  pick = { 130, 255, 150 }, button = { 60, 70, 80 }, bridge = { 255, 170, 60 }, nose_blue = { 130, 205, 255 }, nose_red = { 255, 80, 160 },
  ring_blue = { 70, 120, 200 }, ring_red = { 200, 70, 50 }, ring_grey = { 130, 130, 130 }, target = { 255, 255, 255 },
}
local materials, fonts = {}, {}
local function material(c)
  local k = COLORS[c] or COLORS.border
  materials[c] = materials[c] or MakeMaterial(nil, { k[1], k[2], k[3], 255 })
  return materials[c]
end
local function font(c)
  fonts[c] = fonts[c] or MakeFont({ used_DXUnicodeFontData = FONT }, c)
  return fonts[c]
end

local function mesh(vertices, indices, mat)
  local e = CreateElement "ceMeshPoly"
  e.name = create_guid_string()
  e.primitivetype = "triangles"
  e.vertices, e.indices, e.material = vertices, indices, mat
  return e
end

-- What's drawn for zoom z: there while the parameter ``on`` (ROOM_ZOOM if nil) is z, moved with the map unless it stays put.
local function at_zoom(e, z, on, stays)
  e.element_params = { on or "ROOM_ZOOM", "ROOM_PAN_U", "ROOM_PAN_V" }
  local c = { { "parameter_in_range", 0, z - 0.5, z + 0.5 } }
  if not stays then
    c[2] = { "move_left_right_using_parameter", 1, M }
    c[3] = { "move_up_down_using_parameter", 2, M }
  end
  e.controllers = c   -- set once, whole: DCS doesn't give it back to add to
end

local function quads(list, mat, z, on, stays)   -- list of { a, b, c, d } corners, clockwise from the lower left; z: at_zoom's
  for i = 1, #list, CHUNK do
    local v, x = {}, {}
    for j = i, math.min(i + CHUNK - 1, #list) do
      local n = #v
      for k = 1, 4 do v[n + k] = list[j][k] end
      for _, k in ipairs({ 0, 1, 2, 0, 2, 3 }) do x[#x + 1] = n + k end
    end
    local e = mesh(v, x, mat)
    if z then at_zoom(e, z, on, stays) end
    AddElement(e)
  end
end

local function box(u0, v0, u1, v1) return { { u0, v0 }, { u0, v1 }, { u1, v1 }, { u1, v0 } } end

local function rects(flat)
  local out = {}
  for i = 1, #flat - 3, 4 do out[#out + 1] = box(flat[i], flat[i + 1], flat[i + 2], flat[i + 3]) end
  return out
end

local function strokes(flat, width, out)   -- segments as thin quads
  out = out or {}
  for i = 1, #flat - 3, 4 do
    local a, b, c, d = flat[i], flat[i + 1], flat[i + 2], flat[i + 3]
    local len = math.sqrt((c - a) ^ 2 + (d - b) ^ 2)
    if len > 0 then
      local nx, ny = -(d - b) / len * width / 2, (c - a) / len * width / 2
      out[#out + 1] = { { a - nx, b - ny }, { a + nx, b + ny }, { c + nx, d + ny }, { c - nx, d - ny } }
    end
  end
  return out
end

local function squares(flat, r)
  local out = {}
  for i = 1, #flat - 1, 2 do out[#out + 1] = box(flat[i] - r, flat[i + 1] - r, flat[i] + r, flat[i + 1] + r) end
  return out
end

local function text(u, v, size, color)
  local t = CreateElement "ceStringPoly"
  t.name = create_guid_string()
  t.material = font(color)
  t.init_pos = { u, v }
  t.alignment = "CenterCenter"
  t.stringdefs = { size * M, size * NARROW * M, 0, 0 }
  return t
end

-- A site's reach: a circle (every other piece of it if dashed). The mod's own page keeps what we draw to the screen.
local function ring(r, f)
  local n, flat = 96, {}
  for i = 0, n - 1, r.dash and 2 or 1 do
    local a, b = 2 * math.pi * i / n, 2 * math.pi * (i + 1) / n
    local s = { (r.u + r.r * math.cos(a)) * f, (r.v + r.r * math.sin(a)) * f,
                (r.u + r.r * math.cos(b)) * f, (r.v + r.r * math.sin(b)) * f }
    for k = 1, 4 do flat[#flat + 1] = s[k] end
  end
  return strokes(flat, 0.003)
end

-- ----- what stays put -----

quads({ box(-W, -H, W, H) }, material("back"))
CAMPAIGN_ROOM_STATIC = nil
local ok, err = pcall(dofile, LockOn_Options.script_path .. "campaign_room_static.lua")
local s = ok and CAMPAIGN_ROOM_STATIC or nil
if type(s) == "table" then
  -- Everything once for each zoom (campaign/room.py, ZOOMS), enlarged that much: lines and symbols as thick as ever.
  local function draw(z, f, own)
    local function by(flat)
      local out = {}
      for i = 1, #flat do out[i] = flat[i] * f end
      return out
    end
    for _, g in ipairs(s.ground or {}) do
      local list, v = {}, by(g.v)
      for i = 1, #v - 5, 6 do
        list[#list + 1] = { { v[i + 1], v[i] }, { v[i + 4], v[i + 3] }, { v[i + 5], v[i + 3] }, { v[i + 2], v[i] } }
      end
      quads(list, material(g.color), z)
    end
    for _, g in ipairs(s.fills or {}) do quads(rects(by(g.v)), material(g.color), z) end
    local width = { road = 0.0025, border = 0.0025, front = 0.007 }
    for _, l in ipairs(s.lines or {}) do
      local list = {}
      for _, run in ipairs(l.v) do   -- from point to point
        local p, segments = by(run), {}
        for i = 1, #p - 3, 2 do for k = 0, 3 do segments[#segments + 1] = p[i + k] end end
        strokes(segments, width[l.color] or 0.003, list)
      end
      quads(list, material(l.color), z)
    end
    for _, b in ipairs(s.bases or {}) do
      quads(squares(by(b.v), 0.012), material(b.color), z)
      quads(squares(by(b.v), 0.007), material("back"), z)
    end
    for _, m in ipairs(s.marks or {}) do   -- depots: a small box; factories and power plants: a cross
      local at = by(m.v)
      if m.shape == "depot" then
        quads(squares(at, 0.0055), material(m.color), z)
        quads(squares(at, 0.003), material("back"), z)
      else
        local v = {}
        for i = 1, #at - 1, 2 do
          local a, b, r = at[i], at[i + 1], 0.006
          for _, x in ipairs({ a - r, b, a + r, b, a, b - r, a, b + r }) do v[#v + 1] = x end
        end
        quads(strokes(v, 0.003), material(m.color), z)
      end
    end
    for _, r in ipairs(s.rings or {}) do   -- shown and hidden by campaign_room_device.lua
      quads(ring(r, f), material(r.color), z, "ROOM_ON_ring" .. r.i)
    end
    for _, l in ipairs(own.names or {}) do
      local t = text(l.u, l.v, l.big and 0.022 or 0.018, l.big and { 225, 225, 225, 255 } or { 165, 165, 165, 255 })
      t.value = l.t
      at_zoom(t, z)
      AddElement(t)
    end
  end
  local drawn, why = pcall(function()
    for z, own in ipairs(s.zooms) do draw(z, own.f, own) end
  end)
  note(drawn and ("map drawn, view " .. tostring(s.view)) or ("map failed: " .. tostring(why)))
else
  local t = text(0, 0, 0.04, { 225, 225, 225, 255 })
  t.value = "Waiting for the campaign server"
  AddElement(t)
  note("no map yet: " .. tostring(err))
end

-- ----- what moves -----

local SHAPES = {
  square = function(r) return box(-r, -r, r, r), { 0, 1, 2, 0, 2, 3 } end,
  triangle = function(r) return { { -r, -r * 0.8 }, { 0, r }, { r, -r * 0.8 } }, { 0, 1, 2 } end,
  diamond = function(r) return { { 0, -r }, { -r, 0 }, { 0, r }, { r, 0 } }, { 0, 1, 2, 0, 2, 3 } end,
}
for _, p in ipairs(CAMPAIGN_ROOM_POOL) do
  for i = 1, p.n do
    local v, x = SHAPES[p.shape](p.r)
    local e = mesh(v, x, material(p.kind))
    local id = p.kind .. i
    e.element_params = { "ROOM_ON_" .. id, "ROOM_U_" .. id, "ROOM_V_" .. id }
    e.controllers = { { "parameter_in_range", 0, 0.5, 1.5 }, { "move_left_right_using_parameter", 1, M },
                      { "move_up_down_using_parameter", 2, M } }
    AddElement(e)
  end
end
for i = 1, CAMPAIGN_ROOM_LABELS do
  local t = text(0, 0, 0.02, { 255, 255, 255, 255 })
  t.formats = { "%s" }
  t.element_params = { "ROOM_ON_label" .. i, "ROOM_U_label" .. i, "ROOM_V_label" .. i, "ROOM_T_label" .. i }
  t.controllers = { { "parameter_in_range", 0, 0.5, 1.5 }, { "text_using_parameter", 3, 0 },
                    { "move_left_right_using_parameter", 1, M }, { "move_up_down_using_parameter", 2, M } }
  AddElement(t)
end

-- ----- over it all: the scale bar, and the buttons to zoom and move the map -----

if type(s) == "table" then
  pcall(function()
    for z, own in ipairs(s.zooms) do
      for _, g in ipairs(own.top) do quads(rects(g.v), material(g.color), z, nil, true) end
      local t = text(own.bar.u, own.bar.v, 0.022, { 225, 225, 225, 255 })
      t.value = own.bar.t
      at_zoom(t, z, nil, true)
      AddElement(t)
    end
  end)
end
local C, N = CAMPAIGN_ROOM_CELL, #CAMPAIGN_ROOM_BUTTONS
for i, what in ipairs(CAMPAIGN_ROOM_BUTTONS) do
  local u, v, r = W - (N - i + 0.5) * C, -H + C / 2, 0.014
  quads({ box(u - C / 2 + 0.003, v - C / 2 + 0.003, u + C / 2 - 0.003, v + C / 2 - 0.003) }, material("button"))
  if what == "in" or what == "out" then
    quads({ box(u - r, v - 0.0025, u + r, v + 0.0025) }, material("front"))
    if what == "in" then quads({ box(u - 0.0025, v - r, u + 0.0025, v + r) }, material("front")) end
  else   -- an arrow
    local d = ({ left = { -1, 0 }, right = { 1, 0 }, up = { 0, 1 }, down = { 0, -1 } })[what]
    local x, y = d[1] * r, d[2] * r
    AddElement(mesh({ { u + x, v + y }, { u - x - y, v - y + x }, { u - x + y, v - y - x } }, { 0, 1, 2, 0, 2, 1 }, material("front")))
  end
end
