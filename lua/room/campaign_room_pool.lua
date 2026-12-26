-- The briefing room's screen: how many symbols of each kind it has (POOL, LABELS and LINES in
-- campaign/room.py are the same), and their shapes and sizes (metres). Drawn in this order.
CAMPAIGN_ROOM_POOL = {
  { kind = "mate", n = 120, shape = "square", r = 0.0025 },
  { kind = "route", n = 100, shape = "square", r = 0.0025 },
  { kind = "own", n = 60, shape = "square", r = 0.0025 },
  { kind = "sam_blue", n = 16, shape = "triangle", r = 0.011 },
  { kind = "sam_red", n = 30, shape = "triangle", r = 0.011 },
  { kind = "ground_blue", n = 50, shape = "square", r = 0.0075 },
  { kind = "ground_red", n = 50, shape = "square", r = 0.0075 },
  { kind = "battle", n = 10, shape = "diamond", r = 0.016 },
  { kind = "target", n = 1, shape = "diamond", r = 0.014 },
  { kind = "bridge", n = 10, shape = "diamond", r = 0.011 },
  { kind = "nose_blue", n = 80, shape = "square", r = 0.0025 },
  { kind = "nose_red", n = 40, shape = "square", r = 0.0025 },
  { kind = "air_blue", n = 30, shape = "diamond", r = 0.010 },
  { kind = "air_red", n = 20, shape = "diamond", r = 0.010 },
  { kind = "air_player", n = 10, shape = "diamond", r = 0.014 },
}
CAMPAIGN_ROOM_LABELS = 60
CAMPAIGN_ROOM_RINGS = 60
CAMPAIGN_ROOM_LINES = 22
CAMPAIGN_ROOM_TABS = 4        -- the whiteboard's, over its lines: their size and the first one's middle (m, from the board's);
                              -- clock: the first line's height, over them
CAMPAIGN_ROOM_TAB = { w = 0.30, h = 0.066, u = -0.471, v = 0.452, step = 0.31, clock = 0.512 }   -- TAB_AT in tools/room_install.py is the same
CAMPAIGN_ROOM_SUBS = 2        -- the details tab's own tabs, where its second line would be; SUB_AT in room_install.py is the same
CAMPAIGN_ROOM_SUB = { w = 0.24, h = 0.046, u = -0.501, v = 0.380, step = 0.25 }
CAMPAIGN_ROOM_CLICK = 10100   -- the whiteboard's line n clicked: this command plus n; the map's cell n: plus the lines too; tab n: plus the cells too; its own tab n: plus the tabs too
CAMPAIGN_ROOM_CELL = 0.06     -- the map's clickable cells (m), 30 by 20, from the top left; its buttons are the last
CAMPAIGN_ROOM_CELLS = 600     -- ones of the bottom row (CELL and MAP_BUTTONS in campaign/room.py are the same)
CAMPAIGN_ROOM_BUTTONS = { "in", "out", "left", "up", "down", "right" }
