--[[ Backlog item 49's probe (Run 50): what DCS can show round the players' jets. Standalone: it
needs nothing in the engine, the bridge or the settings. Delete it when item 49 is done.

Install (a Hooks script; restart DCS after copying):
  cp lua/devtools/item49_probe.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/

Use, in the campaign's session mission with the stand-ins up (a blue spectator waiting for Fly):
  probe49        in chat: runs the probe (again: clears the last one first)
  probe49 clear  removes what it put in DCS
  probe49 save   writes the log so far to Saved Games/DCS/Logs/probe49.log (also done after each
                 command and when the mission stops)

Every line also goes to dcs.log with "[probe49]". In the mission, at the airfield of the first
Client jet whose stand-in ("Stand-in <unit>", campaign/rides.py) is up:

1. A static with a payload: a static of the jet's type with its payload from the .miz, on the
   nearest free open spot. Does DCS draw its weapons? Logged: what DCS says of it (getAmmo).
2. The jet's stand-in as an uncontrolled AI jet: its static stand-in goes and an AI aircraft of the
   type takes its place, uncontrolled (engines off), with the jet's payload and livery, on the
   jet's own spot. When the engine removes the stand-in (it looks the static up by name just before
   putting the player in), the AI jet goes instead. Logged: its ammo (did the payload load?), the
   warehouse's count of the type, whether the spot is free with it there, at once after it goes
   and 2 s later, and where the player's jet is born and anything that happens to it in the minute
   after (hit, dead, crash: a clash).
3. A ground crew gallery: each CANDIDATES type as a static, in rows on the nearest clear ground,
   with a numbered F10 mark each. Logged: which DCS made, their category and size.
]]

-- Which environment: the Hooks have no StaticObject (Run 50: they do have a `coalition`). Their API is
-- Sim since 2.9, DCS before.
if StaticObject == nil then
  ----------------------------------------------------------------- the Hooks: the chat command
  local Sim = Sim or DCS
  local SELF = lfs.writedir() .. "Scripts\\Hooks\\item49_probe.lua"
  local LOG = lfs.writedir() .. "Logs\\probe49.log"

  local function source()
    local f = assert(io.open(SELF, "r"))
    local s = f:read("*a")
    f:close()
    return s
  end

  local function save()
    local s = net.dostring_in("server", "return PROBE49 and table.concat(PROBE49.lines, '\\n') or ''")
    local f = io.open(LOG, "w")
    if f then
      f:write(tostring(s or ""), "\n")
      f:close()
    end
  end

  local cb = {}
  function cb.onPlayerTrySendChat(id, msg)
    local m = (type(msg) == "string" and msg or ""):lower():match("^%s*(.-)%s*$")
    local cmd = ({ ["probe49"] = "run", ["probe49 clear"] = "clear", ["probe49 save"] = "save" })[m]
    if not cmd then return nil end
    local ok, err = pcall(function()
      if cmd ~= "save" then
        net.dostring_in("server", "PROBE49_CMD = " .. string.format("%q", cmd))
        local r = net.dostring_in("server", source())
        net.send_chat_to("> probe49 " .. cmd .. ": " .. tostring(r), id)
      end
      save()
      if cmd == "save" then net.send_chat_to("> probe49: written to " .. LOG, id) end
    end)
    if not ok then
      net.send_chat_to("> probe49 failed: " .. tostring(err), id)
      log.write("probe49", log.ERROR, tostring(err))
    end
    return ""
  end
  function cb.onSimulationStop() pcall(save) end

  Sim.setUserCallbacks(cb)
  log.write("probe49", log.INFO, "loaded: type probe49 in chat in the session mission")
else
  ----------------------------------------------------------------- the mission: the probe
  local P = PROBE49 or { lines = {}, statics = {}, groups = {}, marks = {}, watch = {}, born = {} }
  PROBE49 = P
  P.getByName = P.getByName or StaticObject.getByName   -- the real one (it's wrapped below)

  local MARK0 = 4900000      -- its F10 mark ids (the bridge's start at 7000000)
  local ROW, STEP = 6, 14     -- the gallery: statics per row, metres apart
  local CLEAR_MAX = 1500      -- clear ground for it this far from the jet at most
  local OPEN = { [104] = true, [72] = true }   -- open parking spots (no shelters)

  -- (type, static category, what it might be): from the install (Scripts/Database/db_countries.lua,
  -- CoreMods/tech/Massun92-Asset Pack, USS_Nimitz, the F-14's CV-59 equipment, ground vehicles).
  local CANDIDATES = {
    { "AM32a-60_01", "Fortifications", "ground power unit (Massun92)" },
    { "AM32a-60_02", "Fortifications", "ground power unit (Massun92)" },
    { "M32-10C_01", "Fortifications", "generator (Massun92)" },
    { "M32-10C_02", "Fortifications", "generator (Massun92)" },
    { "M32-10C_03", "Fortifications", "generator (Massun92)" },
    { "M32-10C_04", "Fortifications", "generator (Massun92)" },
    { "GeneratorF", "Fortifications", "generator" },
    { "ZiL-131 APA-80", "Unarmed", "ground power truck" },
    { "TugHarlan", "Fortifications", "tow tractor (Massun92)" },
    { "AS32-31A", "ADEquipment", "tow tractor (carrier)" },
    { "AS32-32A", "ADEquipment", "tow tractor (carrier)" },
    { "AS32-36A", "ADEquipment", "tow tractor (carrier)" },
    { "AS32-p25", "ADEquipment", "fire truck (carrier)" },
    { "CV_59_MD3", "ADEquipment", "MD-3 tug (F-14 pack)" },
    { "CV_59_NS60", "ADEquipment", "crane (F-14 pack)" },
    { "CV_59_H60", "ADEquipment", "forklift (F-14 pack)" },
    { "CV_59_Large_Forklift", "ADEquipment", "forklift (F-14 pack)" },
    { "MJ-1_01", "Fortifications", "bomb lift / weapons loader (Massun92)" },
    { "MJ-1_02", "Fortifications", "bomb lift / weapons loader (Massun92)" },
    { "B600", "Fortifications", "? (Massun92)" },
    { "m117_cargo", "Cargos", "M117 bombs" },
    { "ammo_cargo", "Cargos", "ammunition" },
    { "SD10 Loadout Static", "Fortifications", "missiles on a trolley (China asset pack)" },
    { "M978 HEMTT Tanker", "Unarmed", "fuel truck" },
    { "ATZ-10", "Unarmed", "fuel truck" },
    { "ATMZ-5", "Unarmed", "fuel truck" },
    { "r11_volvo", "Fortifications", "fuel truck? (Massun92)" },
    { "APFC fuel", "Fortifications", "fuel? (Massun92)" },
    { "P20_01", "Fortifications", "fire truck (Massun92)" },
    { "HEMTT TFFT", "Unarmed", "fire truck" },
    { "Ural ATsP-6", "Unarmed", "fire truck" },
    { "NF-2_LightOn", "Fortifications", "light cart, on (Massun92)" },
    { "NF-2_LightOff01", "Fortifications", "light cart (Massun92)" },
    { "Ladder", "Fortifications", "ladder (Massun92)" },
    { "Toolbox01", "Fortifications", "toolbox (Massun92)" },
    { "Toolbox02", "Fortifications", "toolbox (Massun92)" },
    { "FireExtinguisher01", "Fortifications", "fire extinguisher (Massun92)" },
    { "FireExtinguisher02", "Fortifications", "fire extinguisher (Massun92)" },
    { "Cone01", "Fortifications", "cone (Massun92)" },
    { "Jerrycan", "Fortifications", "jerrycan (Massun92)" },
    { "Oil Barrel", "Fortifications", "barrel (Massun92)" },
    { "us carrier tech", "Personnel", "deck crew" },
    { "Carrier Seaman", "Personnel", "deck crew" },
    { "us carrier shooter", "Personnel", "deck crew" },
    { "Soldier M4", "Infantry", "soldier" },
    { "Soldier M4 GRG", "Infantry", "soldier" },
    { "Soldier M249", "Infantry", "soldier" },
  }

  -- ----- helpers -----

  local function ser(v, depth)
    depth = depth or 0
    local t = type(v)
    if t == "number" then
      return (v == math.floor(v) and math.abs(v) < 1e15) and string.format("%d", v) or string.format("%.2f", v)
    elseif t == "string" then
      return string.format("%q", v)
    elseif t ~= "table" then
      return tostring(v)
    elseif depth > 4 then
      return "{...}"
    end
    local parts, n = {}, #v
    for i = 1, n do parts[#parts + 1] = ser(v[i], depth + 1) end
    for k, x in pairs(v) do
      if not (type(k) == "number" and k >= 1 and k <= n and k == math.floor(k)) then
        parts[#parts + 1] = tostring(k) .. "=" .. ser(x, depth + 1)
      end
    end
    return "{" .. table.concat(parts, ", ") .. "}"
  end

  local function say(key, value)
    local s = "[probe49] " .. key .. (value ~= nil and (": " .. (type(value) == "string" and value or ser(value))) or "")
    env.info(s)
    P.lines[#P.lines + 1] = s
  end

  local function copy(t)
    if type(t) ~= "table" then return t end
    local o = {}
    for k, v in pairs(t) do o[k] = copy(v) end
    return o
  end

  local function dist(a, b) return math.sqrt((a.x - b.x) ^ 2 + (a.y - b.y) ^ 2) end

  local function mark(x, y, text)
    local id = MARK0 + #P.marks + 1
    pcall(trigger.action.markToAll, id, text, { x = x, y = land.getHeight({ x = x, y = y }), z = y }, true)
    P.marks[#P.marks + 1] = id
  end

  local function busy(x, y, r)
    local hit = false
    local vol = { id = world.VolumeType.SPHERE,
                  params = { point = { x = x, y = land.getHeight({ x = x, y = y }), z = y }, radius = r } }
    world.searchObjects({ Object.Category.SCENERY, Object.Category.STATIC, Object.Category.UNIT }, vol,
                        function() hit = true; return false end)
    return hit
  end

  -- What DCS says of a static or unit: its type, category, size, life and ammo.
  local function info(name)
    local o, kind = P.getByName(name), "static"
    if not (o and o:isExist()) then o, kind = Unit.getByName(name), "unit" end
    if not (o and o:isExist()) then return { exists = false } end
    local r = { exists = true, kind = kind, type = o:getTypeName(), life = o:getLife() }
    local ok, desc = pcall(function() return o:getDesc() end)
    if ok and type(desc) == "table" then
      r.category = desc.category
      local b = desc.box
      if b then
        r.size_m = string.format("%.1f long x %.1f wide x %.1f high", b.max.x - b.min.x, b.max.z - b.min.z,
                                 b.max.y - b.min.y)
      end
    end
    local ok2, ammo = pcall(function() return o:getAmmo() end)
    if ok2 and type(ammo) == "table" then
      local a = {}
      for _, it in ipairs(ammo) do
        a[#a + 1] = tostring(it.count) .. " x " .. tostring(it.desc and (it.desc.displayName or it.desc.typeName) or "?")
      end
      r.ammo = #a > 0 and table.concat(a, ", ") or "none"
    else
      r.ammo = "getAmmo: " .. tostring(ammo)
    end
    return r
  end

  local function spot_free(ab, term)
    if not term then return "no spot number" end
    for _, s in ipairs(ab:getParking(true) or {}) do
      if tonumber(s.Term_Index) == tonumber(term) then return true end
    end
    return false
  end

  local function count(ab, kind)
    local ok, n = pcall(function() return ab:getWarehouse():getItemCount(kind) end)
    return ok and n or ("? " .. tostring(n))
  end

  -- ----- the mission's Client jets and their stand-ins -----

  local function client_jets()
    local out = {}
    for _, side in pairs((env.mission or {}).coalition or {}) do
      for _, c in pairs(side.country or {}) do
        for _, g in pairs((c.plane or {}).group or {}) do
          for _, u in pairs(g.units or {}) do
            if u.skill == "Client" then out[#out + 1] = { u = u, country = c.id } end
          end
        end
      end
    end
    return out
  end

  local function nearest_airdrome(x, y)
    local best, bd
    for _, ab in ipairs(world.getAirbases() or {}) do
      local ok, cat = pcall(function() return ab:getDesc().category end)
      if ok and cat == Airbase.Category.AIRDROME then
        local p = ab:getPoint()
        local d = dist({ x = p.x, y = p.z }, { x = x, y = y })
        if not bd or d < bd then best, bd = ab, d end
      end
    end
    return best
  end

  local function clear()
    for _, n in ipairs(P.statics) do
      local o = P.getByName(n)
      if o and o:isExist() then o:destroy() end
    end
    for _, n in ipairs(P.groups) do
      local g = Group.getByName(n)
      if g and g:isExist() then g:destroy() end
    end
    for _, id in ipairs(P.marks) do pcall(trigger.action.removeMark, id) end
    for stand, w in pairs(P.watch) do   -- the AI stand-in hasn't gone yet: the static stand-in back
      pcall(coalition.addStaticObject, w.country, { name = stand, type = w.type, category = "Planes", x = w.x,
                                                    y = w.y, heading = w.heading, livery_id = "" })
    end
    P.statics, P.groups, P.marks, P.watch, P.born = {}, {}, {}, {}, {}
  end

  -- ----- 1. a static with a payload -----

  local function static_with_payload(ab, jet, jets)
    local u = jet.u
    local best, bd
    for _, s in ipairs(ab:getParking(true) or {}) do
      local p = { x = s.vTerminalPos.x, y = s.vTerminalPos.z }
      local near_jet = false
      for _, j in ipairs(jets) do
        if dist(p, { x = j.u.x, y = j.u.y }) < 30 then near_jet = true end
      end
      if OPEN[s.Term_Type] and not near_jet and not busy(p.x, p.y, 12) then
        local d = dist(p, { x = u.x, y = u.y })
        if not bd or d < bd then best, bd = { term = s.Term_Index, x = p.x, y = p.y }, d end
      end
    end
    if not best then return say("static_with_payload", "no free open spot with nothing on it") end
    local name = "Probe49 static with payload"
    local pylons = 0
    for _ in pairs((u.payload or {}).pylons or {}) do pylons = pylons + 1 end
    local ok, err = pcall(coalition.addStaticObject, jet.country, {
      name = name, type = u.type, category = "Planes", x = best.x, y = best.y, heading = u.heading or 0,
      livery_id = u.livery_id, payload = copy(u.payload) })
    P.statics[#P.statics + 1] = name
    mark(best.x, best.y, "Probe49: static with payload (weapons on it?)")
    say("static_with_payload", { spot = best.term, m_from_jet = math.floor(bd), pylons_in_payload = pylons,
                                  spawned = ok and "yes" or tostring(err), dcs = info(name),
                                  plain_stand_in = info("Stand-in " .. u.name) })
  end

  -- ----- 2. the stand-in as an uncontrolled AI jet -----

  local function gone_later(w)
    say("ai_stand_in_gone_2s_later", { spot_free = spot_free(w.ab, w.term), warehouse = count(w.ab, w.type) })
  end

  -- The engine looked the stand-in up to remove it: the player is about to be put in.
  local function stand_in_removal(w)
    local g = Group.getByName(w.group)
    local ammo = info(w.group)
    if g and g:isExist() then g:destroy() end
    P.born[w.unit] = { t = timer.getTime(), x = w.x, y = w.y }
    say("ai_stand_in_gone", { unit = w.unit, before_it_went = ammo, spot_free_at_once = spot_free(w.ab, w.term),
                              warehouse = count(w.ab, w.type) })
    timer.scheduleFunction(function() pcall(gone_later, w) end, nil, timer.getTime() + 2)
  end

  if not P.wrapped then
    P.wrapped = true
    StaticObject.getByName = function(name)
      local w = P.watch[name]
      if w then
        P.watch[name] = nil
        local ok, err = pcall(stand_in_removal, w)
        if not ok then say("ai_stand_in_gone", "failed: " .. tostring(err)) end
      end
      return P.getByName(name)
    end
  end

  local function ai_stand_in(ab, jet)
    local u = jet.u
    local stand = "Stand-in " .. u.name
    local gname = "Probe49 stand-in " .. u.name
    local term = tonumber(u.parking)
    local before, free_before = count(ab, u.type), spot_free(ab, term)
    local s = P.getByName(stand)
    if s and s:isExist() then s:destroy() end
    local p = ab:getPoint()
    local ok, g = pcall(coalition.addGroup, jet.country, Group.Category.AIRPLANE, {
      name = gname, task = "Nothing", uncontrolled = true,
      route = { points = { { x = p.x, y = p.z, alt = p.y, alt_type = "BARO", speed = 0, type = "TakeOffParking",
                             action = "From Parking Area", airdromeId = ab:getID() } } },
      units = { { name = gname, type = u.type, skill = "High", x = u.x, y = u.y, alt = p.y, alt_type = "BARO",
                  speed = 0, heading = u.heading or 0, parking = u.parking, parking_id = u.parking_id,
                  payload = copy(u.payload), livery_id = u.livery_id, onboard_num = u.onboard_num } } })
    local made = ok and g and #(g:getUnits() or {}) > 0
    if not made then
      if ok and g then pcall(function() g:destroy() end) end
      pcall(coalition.addStaticObject, jet.country, { name = stand, type = u.type, category = "Planes", x = u.x,
                                                      y = u.y, heading = u.heading or 0, livery_id = "" })
      return say("ai_stand_in", { unit = u.name, spot = term, made = false, error = ok and "no units" or tostring(g),
                                  warehouse_before = before, spot_free_before = free_before,
                                  note = "the static stand-in is back" })
    end
    P.groups[#P.groups + 1] = gname
    P.watch[stand] = { unit = u.name, group = gname, ab = ab, term = term, type = u.type, x = u.x, y = u.y,
                       country = jet.country, heading = u.heading or 0 }
    mark(u.x, u.y, "Probe49: " .. u.name .. "'s stand-in is an uncontrolled AI jet (weapons on it?)")
    timer.scheduleFunction(function()
      say("ai_stand_in", { unit = u.name, spot = term, made = true, warehouse_before = before,
                           warehouse_with_it = count(ab, u.type), spot_free_before = free_before,
                           spot_free_with_it = spot_free(ab, term), dcs = info(gname) })
    end, nil, timer.getTime() + 2)
  end

  -- ----- the player's jet, born where the AI stand-in was -----

  local EVENT = {}
  for k, v in pairs(world.event) do EVENT[v] = k end
  function P.event(e)
    if not e.initiator and not e.target then return end
    for _, who in ipairs({ e.initiator, e.target }) do
      local ok, name = pcall(function() return who:getName() end)
      local b = ok and P.born[name]
      if b then
        local dt = timer.getTime() - b.t
        if dt > 60 then
          P.born[name] = nil
        else
          local pos = {}
          pcall(function() local p = who:getPoint(); pos = { x = p.x, y = p.z } end)
          local pl
          pcall(function() pl = who:getPlayerName() end)
          say("player_jet " .. tostring(EVENT[e.id] or e.id), {
            unit = name, s_after_stand_in_went = string.format("%.1f", dt), player = pl,
            m_from_its_spot = pos.x and string.format("%.1f", dist(pos, b)) or "?" })
        end
      end
    end
  end
  if not P.handler then
    P.handler = {}
    function P.handler:onEvent(e) pcall(PROBE49.event, e) end
    world.addEventHandler(P.handler)
  end

  -- ----- 3. the ground crew gallery -----

  local function clear_ground(cx, cy, r)
    local function ok(x, y)
      for k = 0, 4 do
        local px, py = x, y
        if k > 0 then px, py = x + r * math.cos(k * math.pi / 2), y + r * math.sin(k * math.pi / 2) end
        local s = land.getSurfaceType({ x = px, y = py })
        if s ~= land.SurfaceType.LAND and s ~= land.SurfaceType.ROAD then return false end
      end
      return not busy(x, y, r)
    end
    local ring = 0
    while ring <= CLEAR_MAX do
      ring = ring + 25
      local n = math.max(6, math.ceil(2 * math.pi * ring / 25))
      for k = 0, n - 1 do
        local a = 2 * math.pi * k / n
        local x, y = cx + ring * math.cos(a), cy + ring * math.sin(a)
        if ok(x, y) then return x, y end
      end
    end
  end

  local function gallery(jet)
    local n = #CANDIDATES
    local rows = math.ceil(n / ROW)
    local r = math.sqrt(((rows - 1) * STEP) ^ 2 + ((ROW - 1) * STEP) ^ 2) / 2 + STEP / 2
    local cx, cy = clear_ground(jet.u.x, jet.u.y, r)
    if not cx then return say("gallery", "no clear ground " .. math.floor(2 * r) .. " m across within " .. CLEAR_MAX .. " m") end
    local x0, y0 = cx - (rows - 1) * STEP / 2, cy - (ROW - 1) * STEP / 2
    local made = 0
    for i, c in ipairs(CANDIDATES) do
      local x, y = x0 + math.floor((i - 1) / ROW) * STEP, y0 + ((i - 1) % ROW) * STEP
      local name = string.format("Probe49 crew %02d %s", i, c[1])
      local ok, err = pcall(coalition.addStaticObject, jet.country,
                            { name = name, type = c[1], category = c[2], x = x, y = y, heading = 0 })
      P.statics[#P.statics + 1] = name
      local d = info(name)
      if d.exists then made = made + 1 end
      mark(x, y, string.format("%02d %s", i, c[1]))
      say(string.format("gallery %02d %s", i, c[1]), { category = c[2], what = c[3],
          made = d.exists and "yes" or ("no" .. (ok and "" or (": " .. tostring(err)))),
          dcs_category = d.category, size = d.size_m })
    end
    say("gallery", { made = made, of = n, m_from_jet = math.floor(dist({ x = cx, y = cy }, { x = jet.u.x, y = jet.u.y })) })
    return made
  end

  -- ----- the command -----

  local function run()
    clear()
    P.lines = {}
    say("run", { at = timer.getAbsTime(), theatre = env.mission and env.mission.theatre })
    local jets = client_jets()
    local jet
    for _, j in ipairs(jets) do
      local s = P.getByName("Stand-in " .. j.u.name)
      if s and s:isExist() then jet = j; break end
    end
    if not jet then
      say("skipped", "no Client jet with its stand-in up (" .. #jets .. " Client jets): commit a flight first")
      return "no Client jet with its stand-in up"
    end
    local ab = nearest_airdrome(jet.u.x, jet.u.y)
    if not ab then return "no airdrome" end
    local mine = {}
    for _, j in ipairs(jets) do
      if nearest_airdrome(j.u.x, j.u.y) == ab then mine[#mine + 1] = j end
    end
    local pylons = 0
    for _ in pairs((jet.u.payload or {}).pylons or {}) do pylons = pylons + 1 end
    say("jet", { unit = jet.u.name, type = jet.u.type, spot = jet.u.parking, airbase = ab:getName(),
                 pylons_in_payload = pylons, livery = jet.u.livery_id })
    local out = {}
    for _, step in ipairs({ { "static_with_payload", function() static_with_payload(ab, jet, mine) end },
                            { "ai_stand_in", function() ai_stand_in(ab, jet) end },
                            { "gallery", function() return gallery(jet) end } }) do
      local ok, res = pcall(step[2])
      if not ok then say(step[1], "failed: " .. tostring(res)) end
      out[#out + 1] = step[1] .. (ok and " ok" or " failed")
      if step[1] == "gallery" and ok and res then out[#out] = "gallery " .. res .. "/" .. #CANDIDATES .. " made" end
    end
    return "at " .. ab:getName() .. " for " .. jet.u.name .. ": " .. table.concat(out, ", ") ..
           ". Look on the F10 map for the Probe49 marks."
  end

  local cmd = PROBE49_CMD or "run"
  PROBE49_CMD = nil
  local ok, res
  if cmd == "clear" then
    ok, res = pcall(function() clear(); say("cleared"); return "cleared" end)
  else
    ok, res = pcall(run)
  end
  if not ok then say("failed", tostring(res)) end
  return tostring(res)
end
