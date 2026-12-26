--[[
The room probe's live screen (item 41), the part that draws: an extra layer over the ready room mod's
slides (tools/room_live_probe.py adds it to the screen's init.lua). A map picture, a line of text, a
red square and four blue triangles, placed by the parameters room_live_device.lua sets.
]]
dofile(LockOn_Options.script_path .. "SlideScreen/Indicator/definitions.lua")

local SYMBOLS = 5
local W, H = screenHalfSizeX, screenHalfSize
local M = GetScale()   -- what a metre on the screen is to the controllers and the font sizes

local function shown_by(param) return { "parameter_in_range", param, 0.5, 1.5 } end

local map = CreateElement "ceTexPoly"
map.name = create_guid_string()
map.vertices = { { -W, H }, { W, H }, { W, -H }, { -W, -H } }
map.indices = { 0, 1, 2, 2, 3, 0 }
map.tex_coords = { { 0, 0 }, { 1, 0 }, { 1, 1 }, { 0, 1 } }
map.material = MakeMaterial("room_live_map.tga", { 90, 90, 90, 255 })
map.element_params = { "ROOM_LIVE_ON" }
map.controllers = { shown_by(0) }
AddElement(map)

local RED, BLUE = MakeMaterial(nil, { 255, 30, 30, 255 }), MakeMaterial(nil, { 40, 120, 255, 255 })
for i = 1, SYMBOLS do
  local s = CreateElement "ceMeshPoly"
  s.name = create_guid_string()
  s.primitivetype = "triangles"
  if i == 1 then
    s.vertices = { { -0.04, -0.04 }, { -0.04, 0.04 }, { 0.04, 0.04 }, { 0.04, -0.04 } }
    s.indices = { 0, 1, 2, 0, 2, 3 }
    s.material = RED
  else
    s.vertices = { { -0.04, -0.035 }, { 0, 0.045 }, { 0.04, -0.035 } }
    s.indices = { 0, 1, 2 }
    s.material = BLUE
  end
  s.element_params = { "ROOM_LIVE_S" .. i, "ROOM_LIVE_X" .. i, "ROOM_LIVE_Y" .. i }
  s.controllers = { shown_by(0), { "move_left_right_using_parameter", 1, M }, { "move_up_down_using_parameter", 2, M } }
  AddElement(s)
end

local t = CreateElement "ceStringPoly"
t.name = create_guid_string()
t.material = MakeFont({ used_DXUnicodeFontData = "font_dejavu_lgc_sans_22" }, { 255, 255, 255, 255 })
t.init_pos = { 0, H - 0.1 }
t.alignment = "CenterCenter"
t.stringdefs = { 0.07 * M, 0.07 * M, 0, 0 }
t.formats = { "%s" }
t.element_params = { "ROOM_LIVE_ON", "ROOM_LIVE_TEXT" }
t.controllers = { shown_by(0), { "text_using_parameter", 1, 0 } }
AddElement(t)

pcall(function() log.write("ROOM-PROBE", log.INFO, "screen: page loaded, scale " .. tostring(M)) end)
