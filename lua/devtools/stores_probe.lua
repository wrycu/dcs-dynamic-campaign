-- Stores probe (standalone; copy into Saved Games/DCS/Scripts/Hooks/, delete when done).
--
-- Dumps DCS's own table of pylon store ids (CLSIDs) to their names and how many weapons each
-- carries, from the mission editor's database (me_db_api.weapon_by_CLSID: compiled into DCS, not
-- readable from the install's files). The kneeboard's payload (campaign/payloads.py stores()) uses
-- it, imported by `python3 -m tools.extract_stores`.
--
-- Writes Saved Games/DCS/Logs/campaign_stores.json once the GUI is up (at start, and again when a
-- mission loads, in case the database isn't ready at start). Look for "STORES-PROBE" in dcs.log.

local function say(msg) log.write("STORES-PROBE", log.INFO, msg) end
local lfs = lfs or require("lfs")

local function by_clsid()
    local ok, m = pcall(require, "me_db_api")
    if ok and type(m) == "table" and type(m.weapon_by_CLSID) == "table" and next(m.weapon_by_CLSID) then
        return m.weapon_by_CLSID, "me_db_api"
    end
    if type(db) == "table" and type(db.Weapons) == "table" and type(db.Weapons.ByCLSID) == "table" then
        return db.Weapons.ByCLSID, "db.Weapons"
    end
    return nil, ok and "me_db_api has no weapon_by_CLSID yet" or ("no me_db_api: " .. tostring(m))
end

local function dump()
    local t, src = by_clsid()
    if not t then
        say("not ready: " .. src)
        return false
    end
    local out, n = {}, 0
    for clsid, w in pairs(t) do
        if type(w) == "table" then
            local e = { name = w.displayName or w.name, count = w.Count, elements = type(w.Elements) == "table" and #w.Elements or nil }
            -- A rack's weapons: the first element's name, if it's a table of names.
            if type(w.Elements) == "table" and type(w.Elements[1]) == "table" then
                e.element = w.Elements[1].ShapeName or w.Elements[1].payload_CLSID
            end
            out[tostring(clsid)] = e
            n = n + 1
        end
    end
    local path = lfs.writedir() .. "Logs/campaign_stores.json"
    local f = io.open(path, "w")
    if not f then
        say("can't write " .. path)
        return false
    end
    f:write(net.lua2json(out))
    f:close()
    say(string.format("wrote %d stores from %s to %s", n, src, path))
    return true
end

local done = false
local function try()
    if done then return end
    local ok, res = pcall(dump)
    if not ok then say("failed: " .. tostring(res)) end
    done = ok and res
end
DCS.setUserCallbacks({ onMissionLoadEnd = try, onSimulationStart = try })
try()
say("loaded" .. (done and " (dumped)" or " (will retry when a mission loads)"))
