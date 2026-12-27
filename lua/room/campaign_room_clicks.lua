--[[
The campaign's briefing room (backlog item 41), what can be clicked: the lines and tabs of the whiteboard and a grid of cells on the
map, run at the end of the cockpit's clickabledata.lua (tools/room_install.py adds the line, and the named points to the 3D
model). campaign_room_device.lua shows the ones that do something, names them, and gets the clicks.
]]
dofile(LockOn_Options.script_path .. "campaign_room_pool.lua")
arm_length = 8   -- how far the pointer reaches (m): DCS takes 2 if it isn't set, and the board is 3.7 from the chair
-- up, across: half its height and width, from the point in its middle; right: the right mouse button does it too
local function clickable(name, n, arg, up, across, right)
  elements[name] = {
    class = { class_type.BTN }, hint = "", device = devices.PROJECTION_SCREEN,
    action = { CAMPAIGN_ROOM_CLICK + n }, stop_action = { CAMPAIGN_ROOM_CLICK + n },
    arg = { arg }, arg_value = { 1 }, arg_lim = { { 0, 1 } },   -- nothing in the model moves with these
    use_release_message = { true }, use_OBB = true,
    box_min_max = { -0.02, -up, -across, 0.02, up, across },
  }
  if right then
    local e = elements[name]
    for _, k in ipairs { "class", "action", "stop_action", "arg", "arg_value", "arg_lim", "use_release_message" } do e[k][2] = e[k][1] end
  end
end
for i = 1, CAMPAIGN_ROOM_LINES do clickable("CAMPAIGN_LINE_" .. i, i, 500 + i, 0.021, 0.62) end
for i = 1, CAMPAIGN_ROOM_CELLS do
  clickable("CAMPAIGN_MAP_" .. i, CAMPAIGN_ROOM_LINES + i, 525, CAMPAIGN_ROOM_CELL / 2, CAMPAIGN_ROOM_CELL / 2)
end
for i = 1, CAMPAIGN_ROOM_TABS do
  clickable("CAMPAIGN_TAB_" .. i, CAMPAIGN_ROOM_LINES + CAMPAIGN_ROOM_CELLS + i, 525, CAMPAIGN_ROOM_TAB.h / 2, CAMPAIGN_ROOM_TAB.w / 2)
end
for i = 1, CAMPAIGN_ROOM_SUBS do
  clickable("CAMPAIGN_SUB_" .. i, CAMPAIGN_ROOM_LINES + CAMPAIGN_ROOM_CELLS + CAMPAIGN_ROOM_TABS + i, 525, CAMPAIGN_ROOM_SUB.h / 2, CAMPAIGN_ROOM_SUB.w / 2)
end
for i = 1, CAMPAIGN_ROOM_STATIONS.n do
  local n = CAMPAIGN_ROOM_LINES + CAMPAIGN_ROOM_CELLS + CAMPAIGN_ROOM_TABS + CAMPAIGN_ROOM_SUBS + i
  clickable("CAMPAIGN_STATION_" .. i, n, 525, CAMPAIGN_ROOM_STATIONS.h / 2, CAMPAIGN_ROOM_STATIONS.w / 2, true)
end
