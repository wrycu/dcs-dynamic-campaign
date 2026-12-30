--[[
Patches a DCS mission's `mission` and `warehouses` files for the test missions.
Run by tools/build_test_missions.py in the Lua 5.1 of its lupa package, which gives it PARAMS (params.lua's path),
read_file(path) and write_file(path, text): Python's, for paths Lua can't open on Windows (a user name with an accent).

params.lua returns a table:
  mission_in, mission_out, warehouses_in, warehouses_out  file paths
  loader          Lua source run by a MISSION START "DO SCRIPT" trigger
  comment         trigger comment
  airdrome_id     warehouse airport to make BLUE with limited aircraft (munitions unlimited), or nil
  player_x, player_y  where to move the player group (DCS map coords), or nil
  player_alt      altitude for the player group's units and waypoints (m), or nil
  clients         true: player aircraft become Client slots (for a multiplayer server)
  date            { Year = , Month = , Day = }, or nil
  start_time      seconds after midnight (local), or nil
  weather         a table merged into mission.weather (only the keys given change), or nil;
                  its ``clouds``, if given, replaces the template's whole (a clear sky has no preset)
  dynamic         list of airdrome ids: each becomes BLUE with dynamic slots (players pick an
                  aircraft there, from the warehouse stock, which starts empty), hot start allowed
  parked_client   { name =, airdrome_id =, x =, y = }: add a one-ship Client copy of the first player
                  group, parked cold at that airdrome (DCS picks the spot), or nil
  client_groups   list of { name =, airdrome_id =, x =, y =, start = "hot" or "cold" (default hot),
                  waypoints = { { x =, y =, alt = }, ... },
                  units = { { name =, skill =, dtc = <cartridge name> or nil }, ... } }: groups cloned from
                  the template's player group of their type (the first unit's; per-type templates:
                  its radios and settings), else the first player group, parked at that airdrome (DCS picks the spots), engines
                  running (hot) or not (cold). Their airdromes get unlimited aircraft and are made
                  BLUE, or DCS greys the slots out. A unit
                  with skill "Client" is a player slot, any other skill is AI; ``dtc`` names a cartridge
                  in the .miz's DTC/ folder that loads itself when the unit spawns. Or nil.
                  A campaign flight (campaign/session.py) also gives: the group's task, its whole route
                  as ``points`` (the takeoff point first, as campaign/flight_spawn.py builds it; used
                  instead of ``waypoints``), and per unit type, payload, callsign, onboard_num, x, y,
                  heading and parking (its stand's Term_Index). A unit of another type than the
                  template's loses the template's radio and type-specific settings.
                  Its radios (campaign/comms.py): ``frequency`` (MHz, AM), the group's, and
                  ``presets`` = { { mhz =, name = }, ... }: channels 1.. of each of the units' radios
                  that takes UHF (the unit's ``radios`` say, else the template's presets there are UHF, 225 MHz
                  up); the rest of the channels, and VHF-only radios, stay the template's, or DCS's own for a
                  unit of another type than it: ``radios`` = { { uhf =, channels =, modulations = }, ... }. ``presets2``, if given: the
                  second such radio's (by radio number) instead. ``presets_vhf``, if given: channels 1.. of its VHF AM radio.
  drop_players    true: remove the template's own player groups (after cloning client_groups from
                  them), so the mission has only the slots it was built with
  combined_arms   { slots =, units = { { name =, type =, x =, y =, heading = }, ... } }: that many
                  blue Tactical Commander and JTAC/Operator slots, and one-unit blue ground groups
                  players can control (playerCanDrive), or nil
  The campaign's base (campaign/session.py), each nil to leave the template's:
  coalitions      { blue = { country ids }, red = { country ids } }: every other country is neutral;
                  a country with units in the template moves to its new side with them
  bullseye        { blue = { x =, y = }, red = { x =, y = } }
  forced_options  replaces mission.forcedOptions (e.g. labels, optionsView)
  airbase_coalitions  { [airdrome id] = "BLUE" | "RED" | "NEUTRAL" }; airdromes with client groups
                  are BLUE whatever this says
  texts           { sortie =, descriptionText =, descriptionBlueTask =, descriptionRedTask = }: into
                  the dictionary (dictionary_in, dictionary_out) where the mission names a DictKey
  embed           a script file put in the .miz (l10n/DEFAULT/<embed>) that the start trigger runs
                  after the loader (DO SCRIPT FILE): the bridge, for a server without the repo.
                  Registered in mapResource (mapresource_in, mapresource_out)
]]

local params = assert(loadstring(read_file(PARAMS), "params"))()

local function load_table(path, global)
  local env = {}
  local chunk = assert(loadstring(read_file(path), global))
  setfenv(chunk, env)
  chunk()
  return assert(env[global], path .. " does not define " .. global)
end

-- Serializer in the Mission Editor's layout: ["key"] = value, tab-indented.
local function sorted_keys(t)
  local keys = {}
  for k in pairs(t) do keys[#keys + 1] = k end
  table.sort(keys, function(a, b)
    local ta, tb = type(a), type(b)
    if ta ~= tb then return ta == "number" end
    return a < b
  end)
  return keys
end

local function fmt_value(v)
  local t = type(v)
  if t == "string" then return string.format("%q", v) end
  if t == "boolean" then return tostring(v) end
  if t == "number" then
    if v == math.floor(v) and math.abs(v) < 1e15 then return string.format("%d", v) end
    return string.format("%.17g", v)
  end
  error("cannot serialize " .. t)
end

local function serialize(out, v, indent)
  if type(v) ~= "table" then out[#out + 1] = fmt_value(v) return end
  local pad = string.rep("\t", indent)
  out[#out + 1] = "\n" .. pad .. "{\n"
  for _, k in ipairs(sorted_keys(v)) do
    local key = type(k) == "number" and ("[" .. fmt_value(k) .. "]") or ("[" .. string.format("%q", k) .. "]")
    out[#out + 1] = pad .. "\t" .. key .. " = "
    serialize(out, v[k], indent + 1)
    out[#out + 1] = ",\n"
  end
  out[#out + 1] = pad .. "}"
end

local function write_table(path, global, t)
  local out = { global .. " = " }
  serialize(out, t, 0)
  out[#out + 1] = " -- end of " .. global .. "\n"
  local text = table.concat(out)
  assert(loadstring(text, global))   -- it must load as Lua
  write_file(path, text)
end

-- ---------- mission ----------

local mission = load_table(params.mission_in, "mission")

-- One MISSION START trigger running the loader. trigrules is what the Mission Editor shows;
-- trig is the compiled form the game executes. Both must agree.
mission.trigrules = {
  [1] = {
    predicate = "triggerStart",
    comment = params.comment,
    eventlist = "",
    rules = {},
    actions = {
      [1] = {
        predicate = "a_do_script", text = params.loader,
        seconds = 10, zone = "", meters = 1000, readonly = false, start_delay = 0,
      },
    },
  },
}
local start_actions = "a_do_script(" .. string.format("%q", params.loader) .. ");"
local map_resource
if params.embed then
  map_resource = params.mapresource_in and load_table(params.mapresource_in, "mapResource") or {}
  local n = 0
  for k in pairs(map_resource) do
    local i = tonumber(tostring(k):match("^ResKey_advancedFile_(%d+)$"))
    if i and i > n then n = i end
  end
  local key = "ResKey_advancedFile_" .. (n + 1)
  map_resource[key] = params.embed
  local acts = mission.trigrules[1].actions
  acts[#acts + 1] = { predicate = "a_do_script_file", file = key, readonly = false, start_delay = 0,
                      seconds = 10, zone = "", meters = 1000 }
  start_actions = start_actions .. " a_do_script_file(getValueResourceByKey(" .. string.format("%q", key) .. "));"
end
mission.trig = {
  actions = { [1] = start_actions },
  conditions = { [1] = "return(true)" },
  funcStartup = { [1] = "if mission.trig.conditions[1]() then mission.trig.actions[1]() end" },
  func = {},
  flag = { [1] = true },
  custom = {},
  customStartup = {},
  events = {},
}

-- In the mission's own order (pairs() has none), so the first template is always the same one.
local function in_order(t)
  local keys, i = sorted_keys(t or {}), 0
  return function() i = i + 1; if keys[i] ~= nil then return keys[i], t[keys[i]] end end
end
local function player_groups()
  local found = {}
  for _, side in in_order(mission.coalition) do
    for _, ctry in in_order(side.country) do
      for _, cat in ipairs({ "plane", "helicopter" }) do
        for _, g in in_order((ctry[cat] or {}).group) do
          for _, u in in_order(g.units) do
            if u.skill == "Client" or u.skill == "Player" then found[#found + 1] = g break end
          end
        end
      end
    end
  end
  return found
end

local players = player_groups()
assert(#players > 0, "template has no Client/Player aircraft")
if params.clients then
  for _, g in ipairs(players) do
    for _, u in pairs(g.units) do
      if u.skill == "Player" then u.skill = "Client" end
    end
  end
end
if params.player_x and params.player_y then
  for _, g in ipairs(players) do
    local u1 = g.units[1]
    local dx, dy = params.player_x - u1.x, params.player_y - u1.y
    g.x, g.y = (g.x or u1.x) + dx, (g.y or u1.y) + dy
    for _, u in pairs(g.units) do
      u.x, u.y = u.x + dx, u.y + dy
      if params.player_alt then u.alt = params.player_alt end
    end
    for _, p in pairs(((g.route or {}).points) or {}) do
      p.x, p.y = p.x + dx, p.y + dy
      if params.player_alt then p.alt = params.player_alt end
    end
  end
end

-- A one-ship Client group parked cold at an airdrome, cloned from the first player group (P19:
-- the server force-moves a player into it and the client script spawns them). No parking spot is
-- given, so DCS picks a free one when the player spawns.
local function deep_copy(t)
  if type(t) ~= "table" then return t end
  local c = {}
  for k, v in pairs(t) do c[k] = deep_copy(v) end
  return c
end
local function max_ids()
  local gmax, umax = 0, 0
  for _, side in pairs(mission.coalition or {}) do
    for _, ctry in pairs(side.country or {}) do
      for _, cat in pairs(ctry) do
        if type(cat) == "table" and type(cat.group) == "table" then
          for _, g in pairs(cat.group) do
            gmax = math.max(gmax, tonumber(g.groupId) or 0)
            for _, u in pairs(g.units or {}) do umax = math.max(umax, tonumber(u.unitId) or 0) end
          end
        end
      end
    end
  end
  return gmax, umax
end
local pc = params.parked_client
if pc then
  local src = players[1]
  local ctry
  for _, side in pairs(mission.coalition) do
    for _, c in pairs(side.country or {}) do
      for _, g in pairs((c.plane or {}).group or {}) do if g == src then ctry = c end end
    end
  end
  assert(ctry, "parked_client: the first player group is not a plane group")
  local gmax, umax = max_ids()
  local g = deep_copy(src)
  local u = g.units[1]
  g.units = { [1] = u }
  g.groupId, u.unitId = gmax + 1, umax + 1
  g.name, u.name = pc.name, pc.name .. "-1"
  g.x, g.y, u.x, u.y = pc.x, pc.y, pc.x, pc.y
  u.alt, u.speed, u.heading, u.psi, u.skill = 0, 0, 0, 0, "Client"
  u.parking, u.parking_id = nil, nil
  g.uncontrolled, g.lateActivation = false, nil
  g.route = { points = { [1] = {
    alt = 0, alt_type = "BARO", action = "From Parking Area", type = "TakeOffParking",
    airdromeId = pc.airdrome_id, x = pc.x, y = pc.y, speed = 0, ETA = 0, ETA_locked = true,
    formation_template = "", speed_locked = true,
    task = { id = "ComboTask", params = { tasks = {} } },
  } } }
  local list = ctry.plane.group
  list[#list + 1] = g
end

-- Client groups for planned flights (P20): seats are Client slots or AI, each Client unit with its
-- own cartridge (unit.DTC, as the Mission Editor writes it; the .dtc file is in the .miz's DTC/).
local TYPE_SPECIFIC = { "AddPropAircraft", "Radio", "datalinks", "payload", "livery_id", "dataCartridge" }
local function point_defaults(p, first)
  p.alt_type = p.alt_type or "BARO"
  p.ETA = p.ETA or 0
  if p.ETA_locked == nil then p.ETA_locked = first end
  p.formation_template = p.formation_template or ""
  if p.speed_locked == nil then p.speed_locked = true end
  p.task = p.task or { id = "ComboTask", params = { tasks = {} } }
  return p
end
-- The template's player group of a type (its first unit's), else the first one.
local function template_for(t)
  for _, g in ipairs(players) do
    if t and g.units and g.units[1] and g.units[1].type == t then return g end
  end
  return players[1]
end
local by_type = 0
for gi, cg in ipairs(params.client_groups or {}) do
  local src = template_for(cg.units[1] and cg.units[1].type)
  if src.units[1].type == (cg.units[1] and cg.units[1].type) then by_type = by_type + 1 end
  local ctry
  for _, side in pairs(mission.coalition) do
    for _, c in pairs(side.country or {}) do
      for _, g in pairs((c.plane or {}).group or {}) do if g == src then ctry = c end end
    end
  end
  assert(ctry, "client_groups: the template's player group is not a plane group")
  local gmax, umax = max_ids()
  local g = deep_copy(src)
  local proto = g.units[1]
  g.units = {}
  for i, spec in ipairs(cg.units) do
    local u = deep_copy(proto)
    if spec.type and spec.type ~= proto.type then
      for _, k in ipairs(TYPE_SPECIFIC) do u[k] = nil end
      u.type = spec.type
    end
    if spec.radios and type(u.Radio) ~= "table" then
      u.Radio = {}
      for n, r in ipairs(spec.radios) do
        u.Radio[n] = { channels = deep_copy(r.channels), modulations = deep_copy(r.modulations), channelsNames = {} }
      end
    end
    u.unitId, u.name, u.skill = umax + i, spec.name, spec.skill
    u.x, u.y, u.alt, u.speed, u.heading = spec.x or cg.x, spec.y or cg.y, spec.alt or 0, spec.speed or 0, spec.heading or 0
    u.psi = -u.heading   -- as the Mission Editor writes it; a client starting in the air flies this, not heading
    if spec.alt then u.alt_type = "BARO" end   -- an air start (test aid: [server] air_start)
    u.parking, u.parking_id = spec.parking, nil
    if spec.payload then u.payload = spec.payload end
    if spec.callsign then
      u.callsign = spec.callsign
    elseif type(u.callsign) == "table" then
      u.callsign[2], u.callsign[3], u.callsign.name = gi + 1, i, nil
    end
    u.onboard_num = spec.onboard_num or string.format("%03d", (gi + 1) * 10 + i)
    u.DTC = spec.dtc and { AutoLoad = true, Cartridges = { [1] = { name = spec.dtc, default = true } } } or nil
    g.units[i] = u
  end
  -- Each unit's datalinks came from the template's unit, naming it (its unitId) as the only team
  -- member. Make the network this group's own units, in order, as the Mission Editor's defaults
  -- do. Otherwise going back to the menu crashes the editor's Link16 init (teamMembers[index] is
  -- nil) and DCS sits on a black screen (after Run 41).
  for _, u in ipairs(g.units) do
    for _, dl in pairs(type(u.datalinks) == "table" and u.datalinks or {}) do
      if type(dl) == "table" and type(dl.network) == "table" and dl.network.teamMembers ~= nil then
        local members = {}
        for k, v in ipairs(g.units) do members[k] = { missionUnitId = v.unitId } end
        dl.network.teamMembers = members
        dl.network.donors = {}
      end
    end
  end
  if cg.presets then
    for n, u in ipairs(g.units) do
      local known = cg.units[n].radios or {}
      local idx = {}
      for i in pairs(type(u.Radio) == "table" and u.Radio or {}) do
        if type(i) == "number" then idx[#idx + 1] = i end
      end
      table.sort(idx)
      local uhf = 0
      for _, i in ipairs(idx) do
        local radio = u.Radio[i]
        local ch = type(radio) == "table" and radio.channels
        local takes = type(ch) == "table" and type(ch[1]) == "number" and ch[1] >= 225
        if known[i] then takes = known[i].uhf and type(ch) == "table" end
        local vhf = not takes and cg.presets_vhf and type(ch) == "table" and type(ch[1]) == "number" and ch[1] >= 100 and ch[1] < 225
        if takes or vhf then
          if takes then uhf = uhf + 1 end
          local list = (vhf and cg.presets_vhf) or (uhf == 2 and cg.presets2) or cg.presets
          radio.modulations = radio.modulations or {}
          -- As the Mission Editor writes them: a name for every channel of a radio that has names, none for another's
          -- (2026-12-30: an A-10C II, given five names of 25 channels, had other frequencies than these).
          local named = not known[i] or known[i].named
          radio.channelsNames = named and radio.channelsNames or {}
          for k, pr in ipairs(list) do
            if ch[k] ~= nil or k <= 20 then
              ch[k], radio.modulations[k] = pr.mhz, 0
              if named then radio.channelsNames[k] = pr.name end
            end
          end
          if known[i] and named then
            for k in ipairs(ch) do radio.channelsNames[k] = radio.channelsNames[k] or ("Channel  " .. k) end
          end
        end
      end
    end
  end
  if cg.frequency then g.frequency, g.modulation = cg.frequency, 0 end
  g.groupId, g.name = gmax + 1, cg.name
  g.x, g.y = cg.x, cg.y
  g.task = cg.task or g.task
  g.uncontrolled, g.lateActivation = false, nil
  local hot = (cg.start or "hot") == "hot"
  assert(hot or cg.start == "cold", "client_groups: start must be hot or cold")
  local points
  if cg.points then
    points = {}
    for i, p in ipairs(cg.points) do points[i] = point_defaults(deep_copy(p), i == 1) end
  else
    points = { [1] = {
      alt = 0, alt_type = "BARO",
      action = hot and "From Parking Area Hot" or "From Parking Area",
      type = hot and "TakeOffParkingHot" or "TakeOffParking",
      airdromeId = cg.airdrome_id, x = cg.x, y = cg.y, speed = 0, ETA = 0, ETA_locked = true,
      formation_template = "", speed_locked = true,
      task = { id = "ComboTask", params = { tasks = {} } },
    } }
    for _, wp in ipairs(cg.waypoints or {}) do
      points[#points + 1] = {
        alt = wp.alt, alt_type = "BARO", action = "Turning Point", type = "Turning Point",
        x = wp.x, y = wp.y, speed = 220, ETA = 0, ETA_locked = false, formation_template = "",
        speed_locked = true, task = { id = "ComboTask", params = { tasks = {} } },
      }
    end
  end
  g.route = { points = points }
  local list = ctry.plane.group
  list[#list + 1] = g
end

-- The template's own player groups go (session missions: only the campaign's slots).
if params.drop_players then
  local drop = {}
  for _, g in ipairs(players) do drop[g] = true end
  for _, side in pairs(mission.coalition or {}) do
    for _, ctry in pairs(side.country or {}) do
      for _, cat in ipairs({ "plane", "helicopter" }) do
        local grp = ctry[cat] and ctry[cat].group
        if grp then
          local keep = {}
          for _, g in ipairs(grp) do if not drop[g] then keep[#keep + 1] = g end end
          ctry[cat].group = keep
        end
      end
    end
  end
end

-- Combined Arms for blue (P19 part 4: a soldier the player walks, whose position the server knows):
-- open Tactical Commander and JTAC/Operator slots for blue, and add one blue soldier players can control.
local ca = params.combined_arms
if ca then
  local gc = mission.groundControl or {}
  mission.groundControl = gc
  gc.roles = gc.roles or {}
  gc.passwords = gc.passwords or {}
  for _, role in ipairs({ "artillery_commander", "forward_observer" }) do
    gc.roles[role] = gc.roles[role] or { neutrals = 0, blue = 0, red = 0 }
    gc.roles[role].blue = ca.slots
    gc.passwords[role] = gc.passwords[role] or {}
  end
  local ctry
  for _, side in pairs(mission.coalition) do
    for _, c in pairs(side.country or {}) do
      for _, g in pairs((c.plane or {}).group or {}) do if g == players[1] then ctry = c end end
    end
  end
  assert(ctry, "combined_arms: no country for the first player group")
  local gmax, umax = max_ids()
  ctry.vehicle = ctry.vehicle or { group = {} }
  ctry.vehicle.group = ctry.vehicle.group or {}
  local list = ctry.vehicle.group
  for i, s in ipairs(ca.units) do
    list[#list + 1] = {
      groupId = gmax + i, name = s.name, x = s.x, y = s.y, visible = false, hidden = false,
      tasks = {}, task = "Ground Nothing", uncontrollable = false, start_time = 0,
      units = { [1] = {
        unitId = umax + i, name = s.name .. "-1", type = s.type, x = s.x, y = s.y, heading = s.heading or 0,
        skill = "Average", playerCanDrive = true,
      } },
      route = { points = { [1] = {
        x = s.x, y = s.y, alt = 0, alt_type = "BARO", type = "Turning Point", action = "Off Road",
        speed = 0, ETA = 0, ETA_locked = true, formation_template = "", speed_locked = true,
        task = { id = "ComboTask", params = { tasks = {} } },
      } } },
    }
  end
end

local function merge(dst, src)
  for k, v in pairs(src) do
    if type(v) == "table" and type(dst[k]) == "table" then merge(dst[k], v) else dst[k] = v end
  end
end
if params.date then mission.date = params.date end
if params.start_time then mission.start_time = params.start_time end
if params.weather then
  mission.weather = mission.weather or {}
  merge(mission.weather, params.weather)
  if params.weather.clouds then mission.weather.clouds = params.weather.clouds end
end


-- ---------- the campaign's base ----------

if params.coalitions then
  local side_of = {}
  for side, ids in pairs(params.coalitions) do for _, id in ipairs(ids) do side_of[id] = side end end
  local all, seen = {}, {}
  local function add(id) if not seen[id] then seen[id] = true; all[#all + 1] = id end end
  for _, list in pairs(mission.coalitions or {}) do for _, id in ipairs(list) do add(id) end end
  for id in pairs(side_of) do add(id) end
  table.sort(all)
  local new = { blue = {}, red = {}, neutrals = {} }
  for _, id in ipairs(all) do local list = new[side_of[id] or "neutrals"]; list[#list + 1] = id end
  mission.coalitions = new
  -- Countries with units in the template go with their units to their new side.
  local moved = {}
  for side, c in pairs(mission.coalition or {}) do
    local keep = {}
    for _, ctry in ipairs(c.country or {}) do
      local to = side_of[ctry.id] or "neutrals"
      if to == side then keep[#keep + 1] = ctry else moved[#moved + 1] = { to, ctry } end
    end
    c.country = keep
  end
  for _, m in ipairs(moved) do
    local c = mission.coalition[m[1]]
    c.country = c.country or {}
    c.country[#c.country + 1] = m[2]
  end
end
-- Ground groups placed in the mission itself (the darkroom, campaign/darkroom.py: targets to
-- photograph in a mission without the campaign bridge): { side, country (id), country_name, name,
-- units = { { type, name, x, y, heading (radians) } } }. They stand still where they're put.
for _, gg in ipairs(params.ground_groups or {}) do
  local c = mission.coalition[gg.side]
  assert(c, "ground_groups: no coalition " .. tostring(gg.side))
  c.country = c.country or {}
  local ctry
  for _, x in ipairs(c.country) do if x.id == gg.country then ctry = x end end
  if not ctry then
    ctry = { id = gg.country, name = gg.country_name or tostring(gg.country) }
    c.country[#c.country + 1] = ctry
  end
  ctry.vehicle = ctry.vehicle or {}
  ctry.vehicle.group = ctry.vehicle.group or {}
  local gmax, umax = max_ids()
  local first = gg.units[1]
  local g = { groupId = gmax + 1, name = gg.name, task = "Ground Nothing", taskSelected = true, visible = false,
              hidden = false, lateActivation = false, uncontrollable = false, start_time = 0,
              x = first.x, y = first.y, units = {},
              route = { points = { { x = first.x, y = first.y, alt = 0, type = "Turning Point", action = "Off Road",
                                     speed = 0, ETA = 0, ETA_locked = true, speed_locked = true, formation_template = "",
                                     task = { id = "ComboTask", params = { tasks = {} } } } } } }
  for i, u in ipairs(gg.units) do
    g.units[i] = { unitId = umax + i, name = u.name, type = u.type, x = u.x, y = u.y, heading = u.heading or 0,
                   skill = "Average", playerCanDrive = false }
  end
  local list = ctry.vehicle.group
  list[#list + 1] = g
end
-- The briefing room (campaign/room.py): a one-ship blue Client group of the ready room mod, standing on
-- open ground: { name, type, x, y, alt }.
if params.room then
  local r = params.room
  local ctry = assert(mission.coalition.blue and mission.coalition.blue.country and mission.coalition.blue.country[1],
                      "room: blue has no country")
  ctry.helicopter = ctry.helicopter or {}
  ctry.helicopter.group = ctry.helicopter.group or {}
  local gmax, umax = max_ids()
  local list = ctry.helicopter.group
  list[#list + 1] = {
    groupId = gmax + 1, name = r.name, task = "Reconnaissance", tasks = {}, x = r.x, y = r.y, hidden = true,
    uncontrolled = false, uncontrollable = false, communication = true, start_time = 0, frequency = 305,
    modulation = 0, radioSet = false,
    units = { {
      unitId = umax + 1, name = r.name .. "-1", type = r.type, skill = "Client", x = r.x, y = r.y, alt = r.alt,
      alt_type = "BARO", speed = 0, heading = 0, psi = 0, livery_id = "default", onboard_num = "010",
      AddPropAircraft = { SoloFlight = false, NetCrewControlPriority = 1 },
      callsign = { 1, 9, 1, name = "Enfield91" },
      payload = { pylons = {}, fuel = 362, flare = 0, chaff = 0, gun = 100 },
    } },
    route = { points = { {
      type = "TakeOffGround", action = "From Ground Area", x = r.x, y = r.y, alt = r.alt, alt_type = "BARO",
      speed = 0, speed_locked = true, ETA = 0, ETA_locked = true, formation_template = "",
      task = { id = "ComboTask", params = { tasks = {} } },
    } } },
  }
  mission.requiredModules = mission.requiredModules or {}
  mission.requiredModules[r.type] = r.type
end
for side, b in pairs(params.bullseye or {}) do
  if mission.coalition[side] then mission.coalition[side].bullseye = { x = b.x, y = b.y } end
end
if params.forced_options then mission.forcedOptions = params.forced_options end
local dictionary
if params.texts then
  dictionary = params.dictionary_in and load_table(params.dictionary_in, "dictionary") or nil
  for key, text in pairs(params.texts) do
    local ref = mission[key]
    if dictionary and type(ref) == "string" and ref:find("^DictKey_") then
      dictionary[ref] = text
    else
      mission[key] = text
    end
  end
end

write_table(params.mission_out, "mission", mission)
if dictionary and params.dictionary_out then write_table(params.dictionary_out, "dictionary", dictionary) end
if map_resource then write_table(params.mapresource_out, "mapResource", map_resource) end

-- ---------- warehouses ----------

local warehouses = load_table(params.warehouses_in, "warehouses")
for id, side in pairs(params.airbase_coalitions or {}) do
  local ap = warehouses.airports and warehouses.airports[id]
  if ap then ap.coalition = side end
end
if params.airdrome_id then
  local ap = warehouses.airports and warehouses.airports[params.airdrome_id]
  assert(ap, "warehouses has no airport " .. tostring(params.airdrome_id))
  ap.coalition = "BLUE"
  ap.unlimitedAircrafts = false
  ap.unlimitedMunitions = true  -- AI ramp starts take weapons from stock; we don't track munitions yet
end
for _, id in ipairs(params.dynamic or {}) do
  local dap = warehouses.airports[id]
  assert(dap, "warehouses has no airport " .. tostring(id))
  dap.coalition = "BLUE"
  dap.unlimitedAircrafts = false
  dap.unlimitedMunitions = true
  dap.aircrafts = {}  -- empty stock; the engine sets it at runtime
  dap.dynamicSpawn = true
  dap.allowHotStart = true
end
-- A Client slot at an airdrome with limited aircraft and none of its type in stock is greyed out in
-- the slot list (Run 25), so airdromes with client groups get unlimited aircraft.
for _, cg in ipairs(params.client_groups or {}) do
  local cap = warehouses.airports[cg.airdrome_id]
  assert(cap, "warehouses has no airport " .. tostring(cg.airdrome_id))
  cap.unlimitedAircrafts = true
  cap.unlimitedMunitions = true
  cap.coalition = "BLUE"
end
write_table(params.warehouses_out, "warehouses", warehouses)

print(string.format("patched: %d player group(s)%s, %s%s%s", #players, params.drop_players and " (dropped)" or "",
  params.airdrome_id and string.format("airport %d BLUE, limited aircraft", params.airdrome_id)
    or string.format("%d client group(s), %d from their type's template", #(params.client_groups or {}), by_type),
  (params.dynamic and #params.dynamic > 0) and (", dynamic slots at " .. table.concat(params.dynamic, ", ")) or "",
  (pc and string.format(", parked Client %q at airdrome %d", pc.name, pc.airdrome_id) or "")
  .. (ca and string.format(", Combined Arms: %d blue slots, %d drivable units", ca.slots, #ca.units) or "")))
