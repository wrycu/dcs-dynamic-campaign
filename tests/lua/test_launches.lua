-- Tests how the mission bridge names an aircraft's missile (item 66). Run from the repo root:
--   luajit tests/lua/test_launches.lua
local f = assert(io.open("lua/mission/campaign_bridge.lua", "rb"))
local src = f:read("*a")
f:close()
local block = assert(src:match("(%-%- BEGIN LAUNCHES\n.-%-%- END LAUNCHES\n)"), "launches block not found")
local launch_call = assert(loadstring(block .. "\nreturn launch_call", "launches"))()
local function is(desc, want)
  local got = launch_call(desc)
  assert(got == want, tostring(got) .. ", expected " .. tostring(want))
end
is({ category = 1, missileCategory = 1, guidance = 3 }, "fox3")   -- AIM-120
is({ category = 1, missileCategory = 1, guidance = 4 }, "fox1")   -- AIM-7
is({ category = 1, missileCategory = 1, guidance = 2 }, "fox2")   -- AIM-9
is({ category = 1, missileCategory = 6, guidance = 5 }, "arm")    -- AGM-88
is({ category = 1, missileCategory = 6, guidance = 7 }, nil)      -- AGM-65
is({ category = 3, guidance = 5 }, nil)                           -- a bomb
is(nil, nil)
print("ok")
