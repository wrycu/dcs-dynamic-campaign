-- The briefing room's screen: how many symbols of each kind it has (POOL, LABELS and LINES in
-- campaign/room.py are the same), and their shapes and sizes (metres). Drawn in this order.
CAMPAIGN_ROOM_POOL = {
  { kind = "route", n = 60, shape = "square", r = 0.0025 },
  { kind = "sam_blue", n = 16, shape = "triangle", r = 0.011 },
  { kind = "sam_red", n = 30, shape = "triangle", r = 0.011 },
  { kind = "ground_blue", n = 50, shape = "square", r = 0.0075 },
  { kind = "ground_red", n = 50, shape = "square", r = 0.0075 },
  { kind = "battle", n = 10, shape = "diamond", r = 0.016 },
  { kind = "target", n = 1, shape = "diamond", r = 0.014 },
  { kind = "air_blue", n = 30, shape = "diamond", r = 0.010 },
  { kind = "air_red", n = 20, shape = "diamond", r = 0.010 },
  { kind = "air_player", n = 10, shape = "diamond", r = 0.014 },
}
CAMPAIGN_ROOM_LABELS = 30
CAMPAIGN_ROOM_LINES = 24
CAMPAIGN_ROOM_CLICK = 10100   -- the whiteboard's line n clicked: this command plus n
