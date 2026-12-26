--[[
The campaign's briefing room (backlog item 41), the whiteboard left of the map: the player's flight, or the
flights to join, and the war in words. Lines of text from the cockpit parameters ROOM_LINE1, 2, ... that
campaign_room_device.lua sets. The lines that can be clicked are yellow (ROOM_BUTTON1, 2, ... is 1).
]]
dofile(LockOn_Options.script_path .. "SlideScreen/Indicator/definitions.lua")
dofile(LockOn_Options.script_path .. "campaign_room_pool.lua")

local W, H = 0.656, 0.545   -- half the board's picture (metres), all of it covered
local M = GetScale()
local LEFT, TOP, LINE, SIZE = -W + 0.035, H - 0.05, 0.043, 0.031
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
local fonts = { [0] = MakeFont(FONT, { 230, 235, 240, 255 }), MakeFont(FONT, { 255, 215, 70, 255 }) }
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
for i = 1, CAMPAIGN_ROOM_LINES do line(i, 0); line(i, 1) end
pcall(function() log.write("CAMPAIGN-ROOM", log.INFO, "board drawn") end)
