--[[
The campaign's briefing room (backlog item 41), the whiteboard left of the map: the packages, a
flight, the weather or the news, a tab each. Lines of text from the cockpit parameters ROOM_LINE1, 2, ... that
campaign_room_device.lua sets. The lines that can be clicked are yellow (ROOM_BUTTON1, 2, ... is 1), or grey (2: a flight whose module the pilot doesn't have).
]]
dofile(LockOn_Options.script_path .. "SlideScreen/Indicator/definitions.lua")
dofile(LockOn_Options.script_path .. "campaign_room_pool.lua")

local W, H = 0.656, 0.545   -- half the board's picture (metres), all of it covered
local M = GetScale()
local LEFT, TOP, LINE, SIZE = -W + 0.035, H - 0.136, 0.043, 0.031
local NARROW = 0.38         -- as in campaign_room_page.lua

local function sheet(level, relation, visible, color)
  local e = CreateElement "ceMeshPoly"
  e.name = create_guid_string()
  e.primitivetype = "triangles"
  e.vertices, e.indices = { { -W, -H }, { -W, H }, { W, H }, { W, -H } }, { 0, 1, 2, 0, 2, 3 }
  e.material = MakeMaterial(nil, color)
  e.h_clip_relation, e.level, e.isvisible = relation, level, visible
  return e
end

-- The area to draw in, as the slide screen's base_page.lua sets its own.
Add(sheet(NOCLIP_LEVEL, h_clip_relations.REWRITE_LEVEL, false, { 4, 4, 4, 128 }))
Add(sheet(NOCLIP_LEVEL, h_clip_relations.INCREASE_IF_LEVEL, true, { 4, 4, 4, 128 }))
AddElement(sheet(DEFAULT_LEVEL, h_clip_relations.COMPARE, true, { 16, 20, 24, 255 }))

local FONT = { used_DXUnicodeFontData = "font_dejavu_lgc_sans_22" }
local fonts = { [0] = MakeFont(FONT, { 230, 235, 240, 255 }), MakeFont(FONT, { 255, 215, 70, 255 }),
                MakeFont(FONT, { 120, 126, 134, 255 }) }
local function line(i, button)
  local t = CreateElement "ceStringPoly"
  t.name = create_guid_string()
  t.material = fonts[button]
  t.init_pos = { LEFT, TOP - (i - 1) * LINE }
  t.alignment = "LeftCenter"
  t.stringdefs = { SIZE * M, SIZE * NARROW * M, 0, 0 }
  t.formats = { "%s" }
  t.element_params = { "ROOM_LINE" .. i, "ROOM_BUTTON" .. i }
  t.controllers = { { "parameter_in_range", 1, button - 0.5, button + 0.5 }, { "text_using_parameter", 0, 0 } }
  AddElement(t)
end
for i = 1, CAMPAIGN_ROOM_LINES do for style = 0, 2 do line(i, style) end end

-- The tabs, their words from ROOM_TAB_TEXT1, 2: the open one (ROOM_TAB) lit up, the others yellow, as what can be clicked.
local T = CAMPAIGN_ROOM_TAB
local function rect(u0, v0, u1, v1, color, range)
  local e = CreateElement "ceMeshPoly"
  e.name = create_guid_string()
  e.primitivetype = "triangles"
  e.vertices, e.indices = { { u0, v0 }, { u0, v1 }, { u1, v1 }, { u1, v0 } }, { 0, 1, 2, 0, 2, 3 }
  e.material = MakeMaterial(nil, color)
  if range then e.element_params, e.controllers = { "ROOM_TAB" }, { range } end
  AddElement(e)
end
rect(LEFT, T.v - T.h / 2 - 0.004, W - 0.035, T.v - T.h / 2, { 70, 105, 150, 255 })
for i = 1, CAMPAIGN_ROOM_TABS do
  local u = T.u + (i - 1) * T.step
  for tab = 1, CAMPAIGN_ROOM_TABS do
    local open, range = tab == i, { "parameter_in_range", 0, tab - 0.5, tab + 0.5 }
    rect(u - T.w / 2, T.v - T.h / 2, u + T.w / 2, T.v + T.h / 2, open and { 70, 105, 150, 255 } or { 34, 42, 52, 255 }, range)
    local t = CreateElement "ceStringPoly"
    t.name = create_guid_string()
    t.material = fonts[open and 0 or 1]
    t.init_pos = { u, T.v }
    t.alignment = "CenterCenter"
    t.stringdefs = { SIZE * M, SIZE * NARROW * M, 0, 0 }
    t.formats = { "%s" }
    t.element_params = { "ROOM_TAB", "ROOM_TAB_TEXT" .. i }
    t.controllers = { range, { "text_using_parameter", 1, 0 } }
    AddElement(t)
  end
end
pcall(function() log.write("CAMPAIGN-ROOM", log.INFO, "board drawn") end)
