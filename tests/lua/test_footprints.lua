-- Tests the mission bridge's `footprints` query. Run from the repo root: luajit tests/lua/test_footprints.lua
local f = assert(io.open("lua/mission/campaign_bridge.lua", "rb"))
local src = f:read("*a")
f:close()
local block = assert(src:match('elseif d%.what == "footprints" then(.-)\n  elseif d%.what == "objects"'), "footprints not found")
Object = { Category = { UNIT = 1, STATIC = 3, SCENERY = 5 } }
local asked
local function thing(name, up)
  return { getTypeName = function() return "T" end, getName = function() return name end,
           inAir = up ~= nil and function() return up end or nil,
           getPosition = function() return { p = { x = 10, y = 0, z = 20 }, x = { x = 0, z = 1 }, z = { x = -1, z = 0 } } end,
           getDesc = function() return { box = { min = { x = -2, y = 0, z = -1 }, max = { x = 2, y = 1, z = 1 } } } end }
end
world = { VolumeType = { SPHERE = 2 }, searchObjects = function(cats, _, fn)
  asked = cats
  for _, o in ipairs({ thing("st_cart"), thing("Uzi 1-1", true), thing("gu_truck", false) }) do fn(o) end
end }
land = { getHeight = function() return 0 end }
local run = assert(loadstring("local pos2 = function(p) return { x = p.x, y = p.z } end\nreturn function(d)" .. block .. "\nend"))()
local got = run({ center = { x = 0, y = 0 }, radius = 9, placed_only = true }).found
assert(#asked == 2 and asked[1] == 3 and asked[2] == 1)
assert(#got == 2 and got[1].name == "st_cart" and got[2].name == "gu_truck", "one in the air isn't in the way")
assert(got[1].box[1].x == 11 and got[1].box[1].y == 18)      -- turned as it stands
got = run({ center = { x = 0, y = 0 }, radius = 9, scenery_only = true }).found
assert(#asked == 1 and #got == 3 and got[1].id == "st_cart" and got[1].name == nil)
print("ok")
