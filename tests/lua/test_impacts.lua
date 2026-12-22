-- Tests the mission bridge's bomb following (item 15) on simulated bombs. Run from the repo root:
--   luajit tests/lua/test_impacts.lua
local f = assert(io.open("lua/mission/campaign_bridge.lua", "rb"))
local src = f:read("*a")
f:close()
local block = assert(src:match("(%-%- BEGIN IMPACTS\n.-%-%- END IMPACTS\n)"), "impacts block not found")
local new_impacts = assert(loadstring(block .. "\nreturn new_impacts", "impacts"))()

local GROUND, FRAME = 700, 1 / 40
local function near(a, b, tol, what)
  assert(math.abs(a - b) <= tol, string.format("%s: %.1f, expected %.1f (within %.1f)", what, a, b, tol))
end

local BOMB = { category = 3, warhead = { explosiveMass = 90 } }

-- Drops a bomb and runs until it's gone. burst: the height above ground it opens at. Returns what was
-- reported, where it really landed, and how many times it was looked at.
local function drop(alt, vx, vy, desc, burst, drag)
  local t, x, h, looks, queue, out = 0, 0, alt, 0, {}, {}
  local alive = true
  local w = {
    getDesc = function() return desc or BOMB end,
    getTypeName = function() return "weapons.bombs.Mk_82" end,
    isExist = function() looks = looks + 1; return alive end,
    getPoint = function() return { x = x, y = GROUND + h, z = 50 } end,
    getVelocity = function() return { x = vx, y = vy, z = 0 } end,
  }
  local T = new_impacts({
    min_kg = 40, now = function() return t end, height = function() return GROUND end,
    schedule = function(fn, at) queue[#queue + 1] = { fn, at } end,
    landed = function(d, p) out[#out + 1] = { d, p } end,
  })
  T.follow(w, { name = "Enfield 1-1" })
  local land_x
  while #queue > 0 do
    t = t + FRAME
    if alive then
      vy = vy - 9.81 * FRAME
      vx = vx * (1 - (drag or 0) * FRAME)
      x, h = x + vx * FRAME, h + vy * FRAME
      if h <= (burst or 0) then alive, land_x = false, x end
    end
    for i = #queue, 1, -1 do
      if t >= queue[i][2] then
        local again = queue[i][1]()
        if again then queue[i][2] = again else table.remove(queue, i) end
      end
    end
    assert(t < 600, "still following")
  end
  return out, land_x, looks
end

for _, c in ipairs({
  { "level from 5000 m", 5000, 220, 0 }, { "level from 100 m", 100, 250, 0 },
  { "very low", 20, 200, 0 }, { "a dive", 2500, 180, -150 },
  { "a high-drag bomb", 150, 230, 0, 0.6 }, { "from very high", 12000, 250, 0 }, { "tossed", 300, 200, 80 },
}) do
  local out, x, looks = drop(c[2], c[3], c[4], nil, nil, c[5])
  assert(#out == 1, c[1] .. ": reported " .. #out .. " times")
  near(out[1][2].x, x, 12, c[1])
  near(out[1][2].y, 50, 0.1, c[1])
  assert(out[1][1].kg == 90 and out[1][1].weapon == "weapons.bombs.Mk_82" and out[1][1].shooter.name == "Enfield 1-1")
  assert(looks < 100, c[1] .. ": looked at " .. looks .. " times")
end

assert(#drop(5000, 220, 0, nil, 400) == 0, "a cluster bomb opening isn't an impact")
assert(#drop(3000, 220, 0, { category = 3, warhead = { explosiveMass = 5 } }) == 0, "too small")
assert(#drop(3000, 220, 0, { category = 3 }) == 0, "no warhead")
assert(#drop(3000, 220, 0, { category = 1, missileCategory = 1, warhead = { explosiveMass = 90 } }) == 0, "an AAM")
assert(#drop(3000, 220, 0, { category = 1, missileCategory = 6, warhead = { explosiveMass = 90 } }) == 1, "an AGM")
assert(drop(3000, 220, 0, { category = 3, warhead = { mass = 200 } })[1][1].kg == 80, "explosive from the mass")
print("impacts: ok")
