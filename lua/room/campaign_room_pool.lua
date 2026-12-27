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
CAMPAIGN_ROOM_SUBS = 3        -- the details tab's own tabs, where its second line would be; SUB_AT in room_install.py is the same
CAMPAIGN_ROOM_SUB = { w = 0.24, h = 0.046, u = -0.501, v = 0.380, step = 0.25 }
-- The loadout tab's row of stations, as DCS's rearm window: how many at most, one's size and the step to the next, the
-- height of their middle and of their names (m, from the board's). STATION in campaign/room.py is the same.
CAMPAIGN_ROOM_STATIONS = { n = 15, w = 0.078, h = 0.078, step = 0.082, v = 0.035, name = 0.096 }
-- The jet from the front over them (campaign_jet_<type>.tga, made likewise from DCS's own; JET_PICTURES in tools/room_install.py),
-- and a button for each jet of the flight, right of its name; JET_AT there is the same.
CAMPAIGN_ROOM_FRAMES = { "A-10C_2", "F-15ESE", "F-16C_50", "FA-18C_hornet" }
CAMPAIGN_ROOM_FRAME = { w = 0.552, h = 0.184, v = 0.208 }
CAMPAIGN_ROOM_JETS = 4
CAMPAIGN_ROOM_JET = { w = 0.12, h = 0.042, u = 0.171, v = 0.323, step = 0.13 }
-- The stores' pictures (campaign_store_<name>.tga, which tools/room_install.py makes from DCS's own), and how many
-- of each a jet can show: the most any loadout has. PICTURES in campaign/payloads.py names the same.
CAMPAIGN_ROOM_STORES = {
  ["us_AIM-120B"] = 6, ["us_AIM-120C"] = 6, ["us_AIM-9X"] = 4, ["us_AIM-9L"] = 4, ["us_AIM-7"] = 4, ["agm65"] = 4,
  ["agm88"] = 4, ["agm154"] = 4, ["agm84d"] = 4, ["gbu10"] = 4, ["gbu12"] = 6, ["gbu24"] = 2,
  ["gbu31"] = 4, ["gbu38"] = 4, ["gbu54"] = 4, ["cbu97b"] = 4, ["CBU"] = 4, ["Mk20"] = 2,
  ["mk82AIR"] = 8, ["mk82"] = 8, ["mk83"] = 2, ["mk84"] = 6, ["bdu-33"] = 4, ["BDU-50HD"] = 6,
  ["BDU-50LD"] = 4, ["blu107"] = 2, ["ptb"] = 3, ["alq131"] = 1, ["alq184"] = 1, ["AAQ-28"] = 1,
  ["AAQ-13"] = 1, ["AAQ-14"] = 1, ["ASQ-228"] = 1, ["HTS"] = 1, ["lau68"] = 6,
}
CAMPAIGN_ROOM_CLICK = 10100   -- the whiteboard's line n clicked: this command plus n; the map's cell n: plus the lines too; tab n: plus the cells too; its own tab n: plus the tabs too; the loadout's jet n: plus those too
CAMPAIGN_ROOM_CELL = 0.06     -- the map's clickable cells (m), 30 by 20, from the top left; its buttons are the last
CAMPAIGN_ROOM_CELLS = 600     -- ones of the bottom row (CELL and MAP_BUTTONS in campaign/room.py are the same)
CAMPAIGN_ROOM_BUTTONS = { "in", "out", "left", "up", "down", "right" }
