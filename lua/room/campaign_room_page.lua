--[[
The campaign's briefing room (backlog item 41), the part that draws: an extra layer over the slides of
the VNAO Ready Room mod's screen (tools/room_install.py adds it to the screen's init.lua). DCS runs it
each time a pilot enters the room.

What stays put is drawn from campaign_room_static.lua as it is then: the ground, water, borders,
roads, the front, airbases and towns. What moves (symbols, labels, the text) is a pool of elements,
shown and placed by the cockpit parameters campaign_room_device.lua sets. Both files come from
campaign/room.py through the client script.
]]
dofile(LockOn_Options.script_path .. "SlideScreen/Indicator/definitions.lua")
dofile(LockOn_Options.script_path .. "campaign_room_pool.lua")

local W, H = screenHalfSizeX, screenHalfSize
local M = GetScale()
local FONT = "font_dejavu_lgc_sans_22"
local TEXT_U, TEXT_TOP, TEXT_LINE, TEXT_SIZE = -W + 2 * H + 0.02, H - 0.03, 0.034, 0.024
local NARROW = 0.38   -- stringdefs' width for its height: equal ones come out 1.5 times as wide as high
local CHUNK = 100   -- quads in one mesh

local function note(msg) pcall(function() log.write("CAMPAIGN-ROOM", log.INFO, msg) end) end

local COLORS = {
  back = { 16, 20, 24 }, blue = { 28, 48, 78 }, red = { 84, 34, 32 }, water = { 12, 26, 44 },
  border = { 120, 120, 120 }, road = { 88, 80, 62 }, front = { 240, 240, 240 },
  base_blue = { 110, 180, 255 }, base_red = { 255, 110, 95 }, base_none = { 170, 170, 170 },
  ground_blue = { 70, 145, 255 }, ground_red = { 255, 70, 55 }, sam_blue = { 70, 145, 255 },
  sam_red = { 255, 120, 40 }, air_blue = { 130, 205, 255 }, air_red = { 255, 80, 160 },
  air_player = { 255, 225, 60 }, battle = { 205, 120, 255 }, route = { 255, 255, 255 }, target = { 255, 255, 255 },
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

local function quads(list, mat)   -- list of { a, b, c, d } corners, clockwise from the lower left
  for i = 1, #list, CHUNK do
    local v, x = {}, {}
    for j = i, math.min(i + CHUNK - 1, #list) do
      local n = #v
      for k = 1, 4 do v[n + k] = list[j][k] end
      for _, k in ipairs({ 0, 1, 2, 0, 2, 3 }) do x[#x + 1] = n + k end
    end
    AddElement(mesh(v, x, mat))
  end
end

local function box(u0, v0, u1, v1) return { { u0, v0 }, { u0, v1 }, { u1, v1 }, { u1, v0 } } end

local function rects(flat)
  local out = {}
  for i = 1, #flat - 3, 4 do out[#out + 1] = box(flat[i], flat[i + 1], flat[i + 2], flat[i + 3]) end
  return out
end

local function strokes(flat, width)   -- segments as thin quads
  local out = {}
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

local function text(u, v, size, color, align)
  local t = CreateElement "ceStringPoly"
  t.name = create_guid_string()
  t.material = font(color)
  t.init_pos = { u, v }
  t.alignment = align or "CenterCenter"
  t.stringdefs = { size * M, size * NARROW * M, 0, 0 }
  return t
end

-- ----- what stays put -----

quads({ box(-W, -H, W, H) }, material("back"))
CAMPAIGN_ROOM_STATIC = nil
local ok, err = pcall(dofile, LockOn_Options.script_path .. "campaign_room_static.lua")
local s = ok and CAMPAIGN_ROOM_STATIC or nil
if type(s) == "table" then
  local drawn, why = pcall(function()
    for _, f in ipairs(s.fills or {}) do quads(rects(f.v), material(f.color)) end
    local width = { road = 0.0025, border = 0.0025, front = 0.007 }
    for _, l in ipairs(s.lines or {}) do quads(strokes(l.v, width[l.color] or 0.003), material(l.color)) end
    for _, b in ipairs(s.bases or {}) do
      quads(squares(b.v, 0.012), material(b.color))
      quads(squares(b.v, 0.007), material("back"))
    end
    for _, l in ipairs(s.labels or {}) do
      local t = text(l.u, l.v, l.big and 0.022 or 0.018, l.big and { 225, 225, 225, 255 } or { 165, 165, 165, 255 })
      t.value = l.t
      AddElement(t)
    end
  end)
  note(drawn and ("map drawn, view " .. tostring(s.view)) or ("map failed: " .. tostring(why)))
else
  local t = text(-W + H, 0, 0.04, { 225, 225, 225, 255 })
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
for i = 1, CAMPAIGN_ROOM_LINES do
  local t = text(TEXT_U, TEXT_TOP - (i - 1) * TEXT_LINE, TEXT_SIZE, { 230, 235, 240, 255 }, "LeftCenter")
  t.formats = { "%s" }
  t.element_params = { "ROOM_LINE" .. i }
  t.controllers = { { "text_using_parameter", 0, 0 } }
  AddElement(t)
end
