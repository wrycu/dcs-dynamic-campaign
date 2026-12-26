--[[
The campaign's briefing room (backlog item 41), what can be clicked: a line of the whiteboard each, run at the
end of the cockpit's clickabledata.lua (tools/room_install.py adds the line, and the named points to the 3D
model). campaign_room_device.lua shows the ones that do something, names them, and gets the clicks.
]]
dofile(LockOn_Options.script_path .. "campaign_room_pool.lua")
arm_length = 8   -- how far the pointer reaches (m): DCS takes 2 if it isn't set, and the board is 3.7 from the chair
for i = 1, CAMPAIGN_ROOM_LINES do
  elements["CAMPAIGN_LINE_" .. i] = {
    class = { class_type.BTN }, hint = "", device = devices.PROJECTION_SCREEN,
    action = { CAMPAIGN_ROOM_CLICK + i }, stop_action = { CAMPAIGN_ROOM_CLICK + i },
    arg = { 500 + i }, arg_value = { 1 }, arg_lim = { { 0, 1 } },   -- nothing in the model moves with these
    use_release_message = { true }, use_OBB = true,
    box_min_max = { -0.02, -0.021, -0.62, 0.02, 0.021, 0.62 },      -- the line, from the point in its middle
  }
end
