-- Tests the mission bridge's B.attack_group (a DEAD flight's site as its target). Run from the repo root:
--   luajit tests/lua/test_attack_group.lua
local f = assert(io.open("lua/mission/campaign_bridge.lua", "rb"))
local src = f:read("*a")
f:close()
local block = assert(src:match("(function B%.attack_group.-\nend\n)"), "attack_group not found")
local B, logged, errors, pushed, groups = {}, {}, {}, {}, {}
Group = { getByName = function(n) return groups[n] end }
local load_it = assert(loadstring("local B, log, log_error = ...\n" .. block))
load_it(B, function(m) logged[#logged + 1] = m end, function(m) errors[#errors + 1] = m end)
local function group(id, there)
  return { isExist = function() return there ~= false end, getID = function() return id end,
           getController = function() return { pushTask = function(_, t) pushed[#pushed + 1] = t end } end }
end

groups["fl:a"], groups["gu:s"] = group(1), group(7)
B.attack_group("fl:a", "gu:s")
assert(#pushed == 1 and pushed[1].id == "AttackGroup" and pushed[1].params.groupId == 7)
groups["gu:s"] = group(7, false)
B.attack_group("fl:a", "gu:s")   -- destroyed
B.attack_group("fl:a", "gu:none")
assert(#pushed == 1 and #logged == 3 and logged[3]:find("searches the area"))
B.attack_group("fl:gone", "gu:s")
assert(#pushed == 1 and #errors == 0, errors[1])
print("ok")
