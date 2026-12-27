-- What fits on an aircraft's stations, from DCS's own file for it, a JSON line for each station (tools/extract_stations.py):
--   luajit stations.lua <aircraft.lua>
-- Runs the file with everything of DCS's it uses left blank, but for pylon(), which gets each station's stores.
local blank
blank = setmetatable({}, { __index = function() return blank end, __call = function() return blank end, __newindex = function() end,
  __concat = function(a, b) return (type(a) == "string" and a or "") .. (type(b) == "string" and b or "") end,
  __add = function() return 0 end, __sub = function() return 0 end, __mul = function() return 0 end,
  __div = function() return 0 end, __unm = function() return 0 end })
local env = {}
for _, k in ipairs { "pairs", "ipairs", "type", "tostring", "tonumber", "math", "string", "table", "next", "unpack", "select",
                     "setmetatable", "getmetatable", "pcall", "error" } do env[k] = _G[k] end
env._G, env._, env.print = env, function(s) return s end, function() end

local function q(s) return '"' .. tostring(s):gsub('[\\"]', "\\%0") .. '"' end
local function rules(list)   -- { { station, loadout = { ids } } }: with those on that station
  local out = {}
  for _, r in ipairs(rawequal(list, blank) and {} or list or {}) do
    local ids = {}
    for _, id in ipairs(r.loadout or {}) do ids[#ids + 1] = q(id) end
    out[#out + 1] = '{"station":' .. tonumber(r.station) .. ',"loadout":[' .. table.concat(ids, ",") .. "]}"
  end
  return "[" .. table.concat(out, ",") .. "]"
end
function env.pylon(n, _, _, _, _, param, stores)
  local out = {}
  for _, s in ipairs(stores or {}) do
    assert(type(s.CLSID) == "string", "a store without an id on station " .. n)
    out[#out + 1] = '{"id":' .. q(s.CLSID) .. ',"forbidden":' .. rules(s.forbidden) .. ',"required":' .. rules(s.required) .. "}"
  end
  local name = type(param) == "table" and rawget(param, "DisplayName")
  io.write('{"station":', n, ',"name":', type(name) == "string" and q(name) or "null", ',"stores":[', table.concat(out, ","), "]}\n")
  return {}
end
setmetatable(env, { __index = function() return blank end })
setfenv(assert(loadfile(arg[1])), env)()
for name, f in pairs(env) do   -- the Hornet's is in a function DCS calls after
  if type(name) == "string" and name:match("^make_FA_18C_hornet$") then f() end
end
