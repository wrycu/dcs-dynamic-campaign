-- Crater probe (standalone; copy into Saved Games/DCS/Scripts/Hooks/, delete when done).
--
-- Backlog item 15 (lasting damage): can a script put craters on a runway? The campaign knows
-- when a runway is damaged (AI strikes); to show it in DCS, the server would set off explosions
-- on the runway when a mission starts. This tries it.
--
-- In any mission, sit in a jet at an airfield (or fly over one) and type in chat:
--
--     -crater                 three blasts of 250 kg along the nearest airfield's runway
--     -crater 100 500 2000    one blast per number (kg), spaced along it
--
--     -bridge                 the nearest bridge within 3 km: blasts of 250, 500, 1000, 2000,
--                             4000 and 8000 kg on it, 5 s apart, until it's down
--
--     -site                   the nearest of three campaign sites (SITE_CODE) within 20 nm: orange
--     -site 3                 smoke on a standing building (or 3), then 10 s later blasts of 25 to
--                             2000 kg on it, 5 s apart, until it's down
--
-- The blasts go on the centre line of the airfield's first runway, from a quarter of the way
-- along to three quarters. Then look: is there a crater (F10 view, F11 free camera, or taxi
-- out)? Does it stay? Can you take off past it? Do AI aircraft still take off there? Each blast
-- is logged in dcs.log (CRATER-PROBE) and shown on screen.

local function say(msg) log.write("CRATER-PROBE", log.INFO, msg) end

-- Runs in the mission's scripting environment (a_do_script): nearest airbase to a player, its
-- first runway, the blasts.
local MISSION_CODE = [[
local kgs = %s
local function out(msg) env.info("CRATER-PROBE " .. msg); trigger.action.outText("CRATER-PROBE " .. msg, 20) end
local me
for _, side in ipairs({ 1, 2 }) do
  for _, u in ipairs(coalition.getPlayers(side) or {}) do me = me or u end
end
if not me then out("no player in a unit: get in a jet first"); return end
local p = me:getPoint()
local best, bd
for _, side in ipairs({ 0, 1, 2 }) do
  for _, ab in ipairs(coalition.getAirbases(side) or {}) do
    local d = ab:getDesc()
    if d and d.category == Airbase.Category.AIRDROME then
      local q = ab:getPoint()
      local dd = (q.x - p.x) ^ 2 + (q.z - p.z) ^ 2
      if not bd or dd < bd then best, bd = ab, dd end
    end
  end
end
if not best then out("no airfield found"); return end
local ok, rws = pcall(best.getRunways, best)
if not ok or type(rws) ~= "table" or not rws[1] then out(best:getName() .. ": no runways from getRunways (" .. tostring(rws) .. ")"); return end
local r = rws[1]
local c = r.position
local hdg = r.course
-- DCS gives course as a negative angle (radians) on some maps: try it as is, along x (north) / z (east).
local ux, uz = math.cos(-hdg), math.sin(-hdg)
out(string.format("%%s runway %%s: %%.0f m x %%.0f m, course %%.1f rad, middle %%.0f %%.0f", best:getName(), tostring(r.Name),
  r.length or 0, r.width or 0, hdg or 0, c.x, c.z))
local n = #kgs
for i, kg in ipairs(kgs) do
  local f = n == 1 and 0 or (-0.25 + 0.5 * (i - 1) / (n - 1))
  local x, z = c.x + ux * f * (r.length or 0), c.z + uz * f * (r.length or 0)
  local y = land.getHeight({ x = x, y = z })
  trigger.action.explosion({ x = x, y = y, z = z }, kg)
  trigger.action.smoke({ x = x, y = y, z = z }, trigger.smokeColor.Orange)
  out(string.format("blast %%d: %%d kg at %%.0f %%.0f (%%.0f m along from the middle; orange smoke)", i, kg, x, z, f * (r.length or 0)))
end
]]

-- The nearest bridge to the player: bigger and bigger blasts until it's gone (or no life left).
local BRIDGE_CODE = [[
local function out(msg) env.info("CRATER-PROBE " .. msg); trigger.action.outText("CRATER-PROBE " .. msg, 30) end
local me
for _, side in ipairs({ 1, 2 }) do
  for _, u in ipairs(coalition.getPlayers(side) or {}) do me = me or u end
end
if not me then out("no player in a unit: get in a jet first"); return end
local p = me:getPoint()
local best, bd
world.searchObjects(Object.Category.SCENERY,
  { id = world.VolumeType.SPHERE, params = { point = p, radius = 3000 } }, function(o)
    local ok, t = pcall(o.getTypeName, o)
    t = ok and string.lower(tostring(t)) or ""
    if string.find(t, "bridge", 1, true) or string.find(t, "most", 1, true) then
      local q = o:getPoint()
      local d = (q.x - p.x) ^ 2 + (q.z - p.z) ^ 2
      if not bd or d < bd then best, bd = o, d end
    end
    return true
  end)
if not best then out("no bridge within 3 km"); return end
local id, t = tostring(best:getName()), tostring(best:getTypeName())
local at = best:getPoint()
local function life()
  local found
  world.searchObjects(Object.Category.SCENERY, { id = world.VolumeType.SPHERE, params = { point = at, radius = 50 } },
    function(o) if tostring(o:getName()) == id then found = o; return false end; return true end)
  if not found then return nil end
  local ok, l = pcall(found.getLife, found)
  return ok and l or -1
end
out(string.format("bridge %s (%s), %.0f m away, life %s (red smoke on it)", id, t, math.sqrt(bd), tostring(life())))
trigger.action.smoke(at, trigger.smokeColor.Red)
local KGS = { 250, 500, 1000, 2000, 4000, 8000 }
local function step(i)
  if i > #KGS then out("still standing after 8000 kg, life " .. tostring(life())); return end
  trigger.action.explosion(at, KGS[i])
  timer.scheduleFunction(function()
    local l = life()
    out(string.format("after %d kg: %s", KGS[i], l == nil and "gone" or ("life " .. tostring(l))))
    if l ~= nil and l > 0 then step(i + 1) end
  end, nil, timer.getTime() + 5)
end
step(1)
]]

-- The nearest of these campaign sites (southern_syria; their buildings' map object ids are the
-- campaign's features): orange smoke on standing buildings, then 10 s later blasts on them.
local SITE_CODE = [[
local SITES = {
  { name = "Fuel depot near King Abdullah II 2", x = -334217, z = 37903, ids = { "78192677", "78192678", "149160169", "149160170", "78192675", "149160168", "149160171", "149160173", "149160172", "78192676" } },
  { name = "Power plant near Zarqa", x = -322602, z = 10495, ids = { "71632185", "71632517" } },
  { name = "Refinery near Zarqa 2", x = -320957, z = 14430, ids = { "93852001", "93851999", "93852000", "93852002", "151880417", "151880418", "151880406", "151880405", "151880407", "151880403", "151880408", "151880404", "93851992", "93851993", "93852006", "151880409", "93852007" } },
}
local KGS = { 25, 75, 200, 500, 1000, 2000 }
local function out(msg) env.info("CRATER-PROBE " .. msg); trigger.action.outText("CRATER-PROBE " .. msg, 30) end
local me
for _, side in ipairs({ 1, 2 }) do
  for _, u in ipairs(coalition.getPlayers(side) or {}) do me = me or u end
end
if not me then out("no player in a unit: get in a jet first"); return end
local p = me:getPoint()
local site, sd
for _, s in ipairs(SITES) do
  local d = math.sqrt((s.x - p.x) ^ 2 + (s.z - p.z) ^ 2)
  if not sd or d < sd then site, sd = s, d end
end
if sd > 37000 then out(string.format("nearest site is %s, %.0f nm away: get within 20 nm", site.name, sd / 1852)); return end
local ids = {}
for _, id in ipairs(site.ids) do ids[id] = true end
local function life(o)
  local ok, l = pcall(o.getLife, o)
  return ok and l or -1
end
-- The site's buildings DCS has now, by id.
local function look()
  local found = {}
  world.searchObjects(Object.Category.SCENERY, { id = world.VolumeType.SPHERE,
    params = { point = { x = site.x, y = land.getHeight({ x = site.x, y = site.z }), z = site.z }, radius = 1500 } },
    function(o)
      local id = tostring(o:getName())
      if ids[id] then found[id] = o end
      return true
    end)
  return found
end
local all, standing, picked = look(), 0, {}
for _, id in ipairs(site.ids) do
  local o = all[id]
  if o and life(o) ~= 0 then
    standing = standing + 1
    if #picked < COUNT then picked[#picked + 1] = { id = id, at = o:getPoint(), type = tostring(o:getTypeName()), life = life(o) } end
  end
end
out(string.format("%s, %.1f nm away: %d of its %d buildings standing", site.name, sd / 1852, standing, #site.ids))
if #picked == 0 then return end
for _, b in ipairs(picked) do
  trigger.action.smoke(b.at, trigger.smokeColor.Orange)
  out(string.format("building %s (%s), life %s: orange smoke, blast in 10 s", b.id, b.type, tostring(b.life)))
end
local function step(i)
  for _, b in ipairs(picked) do
    if not b.down then trigger.action.explosion(b.at, KGS[i]) end
  end
  timer.scheduleFunction(function()
    local now, left = look(), 0
    for _, b in ipairs(picked) do
      if not b.down then
        local o = now[b.id]
        b.down = o == nil or life(o) == 0
        if b.down then out(string.format("building %s down after %d kg", b.id, KGS[i])) else left = left + 1 end
      end
    end
    if left == 0 then return end
    if KGS[i + 1] then step(i + 1) else out(left .. " still standing after " .. KGS[i] .. " kg") end
  end, nil, timer.getTime() + 5)
end
timer.scheduleFunction(function() step(1) end, nil, timer.getTime() + 10)
]]

local function site(args)
  local n = math.max(1, math.floor(tonumber(args) or 1))
  local code = "local COUNT = " .. n .. "\n" .. SITE_CODE
  local res, ok = net.dostring_in("mission", "a_do_script(" .. string.format("%q", code) .. ")")
  say("sent the site test, " .. n .. " building(s): " .. tostring(res) .. " " .. tostring(ok))
end

local function bridge()
  local res, ok = net.dostring_in("mission", "a_do_script(" .. string.format("%q", BRIDGE_CODE) .. ")")
  say("sent the bridge test: " .. tostring(res) .. " " .. tostring(ok))
end

local function crater(args)
  local kgs = {}
  for w in string.gmatch(args or "", "%S+") do
    local v = tonumber(w)
    if v and v > 0 then kgs[#kgs + 1] = math.floor(v) end
  end
  if #kgs == 0 then kgs = { 250, 250, 250 } end
  local code = string.format(MISSION_CODE, "{" .. table.concat(kgs, ",") .. "}")
  local res, ok = net.dostring_in("mission", "a_do_script(" .. string.format("%q", code) .. ")")
  say("sent " .. #kgs .. " blast(s): " .. tostring(res) .. " " .. tostring(ok))
end

local cb = {}
function cb.onPlayerTrySendChat(id, msg, all)
  local cmd, args = string.match(msg or "", "^%s*(%-%a+)%s*(.*)$")
  local run = ({ ["-crater"] = crater, ["-bridge"] = bridge, ["-site"] = site })[cmd or ""]
  if run then
    local ok, err = pcall(run, args)
    if not ok then say("failed: " .. tostring(err)) end
  end
  return msg
end
DCS.setUserCallbacks(cb)
say("loaded: type -crater, -bridge or -site in chat")
