--[[
The campaign's briefing room (backlog item 41), the whiteboard left of the map: the packages, a
flight, the weather or the news, a tab each. Lines of text from the cockpit parameters ROOM_LINE1, 2, ... that
campaign_room_device.lua sets. The lines that can be clicked are yellow (ROOM_BUTTON1, 2, ... is 1), or grey (2: a flight whose module the pilot doesn't have).
The last line can be in the middle: 3 is yellow, 4 white (Commit and Fly). 5 is green: the flight the pilot is in, as its route
on the map.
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
                MakeFont(FONT, { 120, 126, 134, 255 }), [5] = MakeFont(FONT, { 130, 255, 150, 255 }) }
local MIDDLE = { [3] = 1, [4] = 0 }   -- its font
local function line(i, button)
  local t = CreateElement "ceStringPoly"
  t.name = create_guid_string()
  t.material = fonts[MIDDLE[button] or button]
  t.init_pos = { MIDDLE[button] and 0 or LEFT, i > 1 and TOP - (i - 1) * LINE or CAMPAIGN_ROOM_TAB.clock }   -- the clock: over the tabs
  t.alignment = MIDDLE[button] and "CenterCenter" or "LeftCenter"
  t.stringdefs = { SIZE * M, SIZE * NARROW * M, 0, 0 }
  t.formats = { "%s" }
  t.element_params = { "ROOM_LINE" .. i, "ROOM_BUTTON" .. i }
  t.controllers = { { "parameter_in_range", 1, button - 0.5, button + 0.5 }, { "text_using_parameter", 0, 0 } }
  AddElement(t)
end
for i = 1, CAMPAIGN_ROOM_LINES do for _, style in ipairs { 0, 1, 2, 5 } do line(i, style) end end
for style = 3, 4 do line(CAMPAIGN_ROOM_LINES, style) end

-- A row of tabs, their words from the parameters text1, 2, ...: the open one (its number in param) lit up, the others
-- yellow, as what can be clicked. None at all while param is 0.
local function rect(u0, v0, u1, v1, color, param, range)
  local e = CreateElement "ceMeshPoly"
  e.name = create_guid_string()
  e.primitivetype = "triangles"
  e.vertices, e.indices = { { u0, v0 }, { u0, v1 }, { u1, v1 }, { u1, v0 } }, { 0, 1, 2, 0, 2, 3 }
  e.material = MakeMaterial(nil, color)
  if range then e.element_params, e.controllers = { param }, { range } end
  AddElement(e)
end
local function tabs(T, n, param, text)
  for i = 1, n do
    local u = T.u + (i - 1) * T.step
    for tab = 1, n do
      local open, range = tab == i, { "parameter_in_range", 0, tab - 0.5, tab + 0.5 }
      rect(u - T.w / 2, T.v - T.h / 2, u + T.w / 2, T.v + T.h / 2, open and { 70, 105, 150, 255 } or { 34, 42, 52, 255 }, param, range)
      local t = CreateElement "ceStringPoly"
      t.name = create_guid_string()
      t.material = fonts[open and 0 or 1]
      t.init_pos = { u, T.v }
      t.alignment = "CenterCenter"
      t.stringdefs = { SIZE * M, SIZE * NARROW * M, 0, 0 }
      t.formats = { "%s" }
      t.element_params = { param, text .. i }
      t.controllers = { range, { "text_using_parameter", 1, 0 } }
      AddElement(t)
    end
  end
end
local T = CAMPAIGN_ROOM_TAB
rect(LEFT, T.v - T.h / 2 - 0.004, W - 0.035, T.v - T.h / 2, { 70, 105, 150, 255 })
tabs(T, CAMPAIGN_ROOM_TABS, "ROOM_TAB", "ROOM_TAB_TEXT")
tabs(CAMPAIGN_ROOM_SUB, CAMPAIGN_ROOM_SUBS, "ROOM_SUB", "ROOM_SUB_TEXT")   -- the details tab's own

-- The loadout tab: a box for each station with its name over it, then the stores' pictures in them. Each is there while
-- its ROOM_ON_ parameter is 1, at ROOM_U_ from the middle.
local ST = CAMPAIGN_ROOM_STATIONS
local function placed(e, id)
  e.element_params = { "ROOM_ON_" .. id, "ROOM_U_" .. id }
  e.controllers = { { "parameter_in_range", 0, 0.5, 1.5 }, { "move_left_right_using_parameter", 1, M } }
  AddElement(e)
end
local function corners(w, h)
  return { { -w / 2, ST.v + h / 2 }, { w / 2, ST.v + h / 2 }, { w / 2, ST.v - h / 2 }, { -w / 2, ST.v - h / 2 } }
end
local empty = MakeMaterial(nil, { 44, 54, 66, 255 })
for i = 1, ST.n do
  local e = CreateElement "ceMeshPoly"
  e.name = create_guid_string()
  e.primitivetype = "triangles"
  e.vertices, e.indices, e.material = corners(ST.w, ST.h), { 0, 1, 2, 2, 3, 0 }, empty
  placed(e, "station" .. i)
  for look, font in ipairs { fonts[0], fonts[1], fonts[5] } do   -- ROOM_K_: 1 its name in white, 2 yellow (it can be changed), 3 green (its stores are listed)
    local t = CreateElement "ceStringPoly"
    t.name = create_guid_string()
    t.material = font
    t.init_pos = { 0, ST.name }
    t.alignment = "CenterCenter"
    t.stringdefs = { 0.024 * M, 0.024 * NARROW * M, 0, 0 }
    t.formats = { "%s" }
    t.element_params = { "ROOM_K_station" .. i, "ROOM_U_station" .. i, "ROOM_T_station" .. i }
    t.controllers = { { "parameter_in_range", 0, look - 0.5, look + 0.5 }, { "move_left_right_using_parameter", 1, M },
                      { "text_using_parameter", 2, 0 } }
    AddElement(t)
  end
end
local F = CAMPAIGN_ROOM_FRAME
for _, name in ipairs(CAMPAIGN_ROOM_FRAMES) do
  pcall(function()
    local e = CreateElement "ceTexPoly"
    e.name = create_guid_string()
    e.vertices = { { -F.w / 2, F.v + F.h / 2 }, { F.w / 2, F.v + F.h / 2 }, { F.w / 2, F.v - F.h / 2 }, { -F.w / 2, F.v - F.h / 2 } }
    e.indices, e.tex_coords = { 0, 1, 2, 2, 3, 0 }, { { 0, 0 }, { 1, 0 }, { 1, 1 }, { 0, 1 } }
    e.material = MakeMaterial("campaign_jet_" .. name .. ".tga", { 230, 230, 230, 255 })
    e.element_params, e.controllers = { "ROOM_FRAME_" .. name }, { { "parameter_in_range", 0, 0.5, 1.5 } }
    AddElement(e)
  end)
end
for name, n in pairs(CAMPAIGN_ROOM_STORES) do
  pcall(function()   -- one that won't load leaves its boxes empty
    local picture = MakeMaterial("campaign_store_" .. name .. ".tga", { 230, 230, 230, 255 })
    for i = 1, n do
      local e = CreateElement "ceTexPoly"
      e.name = create_guid_string()
      e.vertices, e.indices = corners(ST.w, ST.h), { 0, 1, 2, 2, 3, 0 }
      e.tex_coords = { { 0, 0 }, { 1, 0 }, { 1, 1 }, { 0, 1 } }
      e.material = picture
      placed(e, "store_" .. name .. "_" .. i)
    end
  end)
end
-- How many there are on a station, if more than one ("3x"), in the corner of its picture: that's of one.
local tag = MakeMaterial(nil, { 16, 20, 24, 255 })
for i = 1, ST.n do
  local params = { "ROOM_N_station" .. i, "ROOM_U_station" .. i, "ROOM_X_station" .. i }
  local right, low = ST.w / 2, ST.v - ST.h / 2
  local e = CreateElement "ceMeshPoly"
  e.name = create_guid_string()
  e.primitivetype = "triangles"
  e.vertices = { { right - ST.many_w, low + ST.many_h }, { right, low + ST.many_h }, { right, low }, { right - ST.many_w, low } }
  e.indices, e.material = { 0, 1, 2, 2, 3, 0 }, tag
  e.element_params = params
  e.controllers = { { "parameter_in_range", 0, 0.5, 1.5 }, { "move_left_right_using_parameter", 1, M } }
  AddElement(e)
  local t = CreateElement "ceStringPoly"
  t.name = create_guid_string()
  t.material = fonts[0]
  t.init_pos = { right - ST.many_w / 2, low + ST.many_h / 2 }
  t.alignment = "CenterCenter"
  t.stringdefs = { 0.024 * M, 0.024 * NARROW * M, 0, 0 }
  t.formats = { "%s" }
  t.element_params = params
  t.controllers = { { "parameter_in_range", 0, 0.5, 1.5 }, { "move_left_right_using_parameter", 1, M }, { "text_using_parameter", 2, 0 } }
  AddElement(t)
end
pcall(function() log.write("CAMPAIGN-ROOM", log.INFO, "board drawn") end)
