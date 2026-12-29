-- The client script's view for the ride back (item 70), in a make-believe DCS: out of the jet the camera's still at its stand,
-- near the Humvee, and DCS moves it to a jet 21 km off some time later (home test, 2026-12-28).
--   luajit tests/lua/test_ride_view.lua [client script]
local src = io.open(arg[1] or "lua/client/campaign_client.lua"):read("*a")
local a = assert(src:find("local ride = nil\n", 1, true))
local stop = assert(src:find("function RPC.method.campaignRideStop(", 1, true))
local b = assert(src:find("\nend\n", stop, true)) + 5

-- jump: DCS moves the view this long after the ride starts (nil: never); home: the ride back.
-- near: the camera's on something else at first, this far from the Humvee (metres along x).
local function run(jump, home, in_jet, near)
  local now, events, watched, mounted, f7 = 0, {}, nil, nil, 0
  local car = { UnitName = "Ride home-1", Name = "Hummer", Heading = 0, Pitch = 0, Bank = 0, Position = { x = 0, y = 700, z = 0 } }
  local hornet = { UnitName = "Colt", Name = "FA-18C", Heading = 0, Pitch = 0, Bank = 0, Position = { x = 13657, y = 760, z = -16413 } }
  local objs = { [16896001] = car, [7] = hornet }
  local ax = { x = { x = 1, y = 0, z = 0 }, y = { x = 0, y = 1, z = 0 }, z = { x = 0, y = 0, z = 1 } }
  local off = { x = near or 7, y = near and 22 or 54, z = near and 0 or -102 }          -- the camera from what it's on (at first the empty stand)
  local function camera()
    local o = watched and watched.Position or { x = 0, y = 700, z = 0 }
    return { x = ax.x, y = ax.y, z = ax.z, p = { x = o.x + off.x, y = o.y + off.y, z = o.z + off.z } }
  end
  local env = setmetatable({
    RPC = { method = {} }, from_server = function() return true end, close_map = function() end, log_info = function() end,
    log_error = error, to_server = function(_, _, text) events[#events + 1] = text end, Sim = { getRealTime = function() return now end },
    require = function() return { getEnvTable = function() return { Actions = setmetatable({}, { __index = function(_, k) return k end }) } end } end,
    Export = {
      LoGetWorldObjects = function() return objs end, LoGetObjectById = function(id) return objs[id] end,
      LoGetCameraPosition = camera, LoForceCamera = function() end, LoCreateCameraRequest = function() end,
      LoSetCameraPosition = function(c)
        local o = watched and watched.Position or { x = 0, y = 700, z = 0 }
        off = { x = c.p.x - o.x, y = c.p.y - o.y, z = c.p.z - o.z }
      end,
      LoSetCommand = function(id)
        if id == "iCommandViewGround" then watched, off, f7 = car, { x = -10, y = 3, z = 0 }, f7 + 1 end
        if id == "iCommandViewRear" then mounted = watched end
      end },
  }, { __index = _G })
  setfenv(assert(loadstring(src:match("local HOME = [^\n]+\n") .. src:sub(a, b - 1) .. "\nfunction tick() ride_tick() end")), env)()
  env.RPC.method.campaignRide(1, { unit = "Ride home-1", view = "seat", eye = { 0.2, 0.45, 1.55 }, look = true, native = true, home = home, in_jet = in_jet })
  for _ = 1, 400 do
    now = now + 0.05
    if jump and now >= jump then jump, watched, mounted, off = nil, hornet, nil, { x = 0, y = 12, z = 0 } end
    if now > 10 then car.Position.x = car.Position.x + 0.5 end    -- off it goes
    env.tick()
  end
  local c, p = camera().p, car.Position
  if in_jet then env.RPC.method.campaignRideStop(1, "test"); assert(events[#events]:find("pressed F1", 1, true), events[#events]) end
  local seated = math.abs(c.x - p.x - 0.2) < 0.1 and math.abs(c.y - p.y - 1.55) < 0.1 and math.abs(c.z - p.z - 0.45) < 0.1
  return seated and mounted == car, table.concat(events, "\n"), f7
end

for _, jump in ipairs({ false, 0.2, 2.0, 3.0, 4.2, 4.7, 5.5, 8.0 }) do
  local ok, events, f7 = run(jump or nil, true)
  assert(ok, "not in the seat, DCS moving the view after " .. tostring(jump) .. " s:\n" .. events)
  assert(f7 <= 3, f7 .. " F7s")
end
-- Still in the jet's slot: nothing to wait for, so the view goes at once; F1 if the ride's called off.
local ok, events, f7 = run(nil, true, true)
assert(ok and f7 == 1 and events:find("from the cockpit", 1, true), events)
-- The ride out: the view's on a jet beside the Humvee's start, and DCS's object camera does nothing (2026-12-29, 169 m).
for _, near in ipairs({ -169, 60, 25 }) do
  ok, events, f7 = run(nil, false, false, near)
  assert(ok, "not in the seat, the view on something " .. near .. " m off:\n" .. events)
  assert(f7 <= 3, f7 .. " F7s")
end
print("ride view ok")
