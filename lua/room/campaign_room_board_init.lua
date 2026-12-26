-- The campaign's briefing room (backlog item 41): a second screen, on the room's whiteboard
-- (tools/room_install.py adds it to the cockpit's device_init.lua and says where it is).
dofile(LockOn_Options.common_script_path .. "devices_defs.lua")
indicator_type = indicator_types.COMMON
init_pageID = 1
purposes = { render_purpose.GENERAL, render_purpose.HUD_ONLY_VIEW }
page_subsets = { LockOn_Options.script_path .. "campaign_room_board.lua" }
pages = { { 1 } }
