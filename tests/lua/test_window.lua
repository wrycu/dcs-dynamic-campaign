-- The client script's campaign window (window_table): everything in it is inside it.
local src = io.open("lua/client/campaign_client.lua"):read("*a")
local a = assert(src:find("local function static(", 1, true))
local b = assert(src:find("local campaign_window, last_spec", 1, true))
local window_table = assert(loadstring('local HOTKEY, HEADER, FONT = "F9", 22, "font"\n' .. src:sub(a, b - 1)
                                       .. "\nreturn window_table"))()
local lines = {}
for i = 1, 20 do lines[i] = "line " .. i end
local buttons = { { key = "a", label = "Earlier" }, { key = "b", label = "Later" }, { key = "c", label = "Latest" } }
for _, spec in ipairs({ { lines = lines, buttons = buttons, width = 600, line_h = 18 }, { lines = lines, buttons = buttons }, {} }) do
  local t = window_table(spec)
  local W, H = t.params.bounds.w, t.params.bounds.h - 22
  for k, c in pairs(t.children) do
    local p = c.params.bounds
    assert(p.x >= 0 and p.y >= 0 and p.x + p.w <= W and p.y + p.h <= H, k .. " is cut off")
    for k2, c2 in pairs(t.children) do
      local q = c2.params.bounds
      assert(k == k2 or p.x + p.w <= q.x or q.x + q.w <= p.x or p.y + p.h <= q.y or q.y + q.h <= p.y, k .. " is over " .. k2)
    end
  end
  assert(H < 700)
end
print("window ok")
