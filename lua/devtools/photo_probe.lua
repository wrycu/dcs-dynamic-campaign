-- Photo probe (standalone; copy into Saved Games/DCS/Scripts/Hooks/, delete when done).
--
-- Proof P17 (target imagery), part b: can the host's own DCS take pictures of a target from
-- camera positions the server picks? tools/target_photo_probe.py sends a list of shots; for each one
-- this puts DCS's free camera (F11) there with Export.LoSetCameraPosition every frame, waits for
-- it to hold and the terrain to load, then presses DCS's own "Make Screenshot" (iCommandScreenShot,
-- PrtScn) with Export.LoSetCommand, and reports the camera as read back and the new file's name.
--
-- Host only: the server is the host's own DCS (MULTIPLAYER > New server), so the probe's request
-- comes through the campaign Hooks in this Lua state (client_rpc to the host's player id), and
-- the reports go back through them (campaignWebEvent, stage "photo"). Needs the campaign Hooks.
-- Every step is also in dcs.log, prefixed PHOTO-PROBE.
--
-- spec = { shots = { { name, p = {x, y, z}, x = {..}, y = {..}, z = {..} }, ... },
--          settle_s = 3, capture = true, zoom_default = true }
-- Export coordinates: x north, y up, z east; the camera's x is where it looks, y its up, z its right.

local function say(msg) log.write("PHOTO-PROBE", log.INFO, msg) end

local ok_load, load_err = pcall(function()

local RPC = require("RPC")
local Sim = Sim or DCS
local lfs = lfs or require("lfs")

local HOLD_M = 2.0       -- the camera read back this close to where it was put: it held
local SHOT_WAIT_S = 6.0  -- after pressing the screenshot key, look for the new file this long

local function report(t)
  local text = net.lua2json(t)
  say(text)
  local f = RPC.method and RPC.method.campaignWebEvent
  if f then pcall(f, net.get_my_player_id(), "photo", text) end
end

local function export_fn(name)
  local E = Export
  if type(E) ~= "table" then return nil end
  local f = E[name]
  return type(f) == "function" and f or nil
end

local function now_s() return Sim.getRealTime() end

-- DCS's input commands by name (the numbers differ between versions).
local function actions()
  local ok, Input = pcall(require, "Input")
  if not ok or type(Input) ~= "table" or type(Input.getEnvTable) ~= "function" then return nil end
  local ok2, env = pcall(Input.getEnvTable)
  return ok2 and type(env) == "table" and type(env.Actions) == "table" and env.Actions or nil
end

local function press(command)
  local set = export_fn("LoSetCommand")
  local a = actions()
  local id = a and a[command]
  if not set then return "no LoSetCommand" end
  if not id then return "no " .. command end
  local ok, err = pcall(set, id)
  return ok and ("pressed " .. command .. " (" .. tostring(id) .. ")") or ("LoSetCommand: " .. tostring(err))
end

-- Where screenshots go, and the files there now.
local SHOT_DIRS = { "ScreenShots", "Screenshots" }
local function shot_files()
  for _, d in ipairs(SHOT_DIRS) do
    local dir = lfs.writedir() .. d
    local files = {}   -- (Run 77: declared with the pcall, the function wrote a global and failed)
    local ok = pcall(function()
      for f in lfs.dir(dir) do
        if f ~= "." and f ~= ".." then files[f] = true end
      end
    end)
    if ok then return dir, files end
  end
  return nil, {}
end

local function cam_now()
  local get = export_fn("LoGetCameraPosition")
  if not get then return nil end
  local ok, c = pcall(get)
  return ok and type(c) == "table" and type(c.p) == "table" and c or nil
end

local function dist(a, b)
  return math.sqrt((a.x - b.x) ^ 2 + (a.y - b.y) ^ 2 + (a.z - b.z) ^ 2)
end

local run = nil   -- { shots, i, stage, until_s, held_since, before, dir, results }

local function start_shot()
  local s = run.shots[run.i]
  run.stage, run.held_since, run.tries, run.moved = "place", nil, 0, 0
  run.until_s = now_s() + 30   -- give up on a camera that never holds
  report({ step = "shot", i = run.i, name = s.name })
end

local function finish(why)
  report({ step = "done", why = why, shots = #run.shots })
  run = nil
end

local function tick()
  if not run then return end
  local s = run.shots[run.i]
  local set = export_fn("LoSetCameraPosition")
  if not set then return finish("no LoSetCameraPosition") end
  local pose = { p = s.p, x = s.x, y = s.y, z = s.z }
  -- Where the camera is now, before this frame's placing: did it stay?
  local c = cam_now()
  local d = c and dist(c.p, s.p) or math.huge
  pcall(set, pose)
  run.tries = run.tries + 1
  if run.stage == "place" then
    if d < HOLD_M then
      run.held_since = run.held_since or now_s()
      if now_s() - run.held_since >= run.settle_s then
        if not run.capture then
          report({ step = "held", i = run.i, name = s.name, cam = c, tries = run.tries })
          run.stage = "next"
        else
          run.dir, run.before = shot_files()
          run.pressed = press("iCommandScreenShot")
          run.stage, run.until_s = "snap", now_s() + SHOT_WAIT_S
          run.snap_cam = c
        end
      end
    else
      if run.held_since then run.moved = run.moved + 1 end
      run.held_since = nil
      if now_s() > run.until_s then
        report({ step = "failed", i = run.i, name = s.name, why = "the camera never held",
                 off_m = d < math.huge and d or -1, tries = run.tries })
        run.stage = "next"
      end
    end
  elseif run.stage == "snap" then
    local dir, files = shot_files()
    local new = nil
    for f in pairs(files) do if not run.before[f] then new = f end end
    if new or now_s() > run.until_s then
      report({ step = new and "taken" or "failed", i = run.i, name = s.name, file = new, dir = dir,
               pressed = run.pressed, cam = run.snap_cam, moved = run.moved,
               why = (not new) and "no new screenshot file" or nil })
      run.stage = "next"
    end
  end
  if run.stage == "next" then
    run.i = run.i + 1
    if run.i > #run.shots then return finish("all shots") end
    start_shot()
  end
end

function RPC.method.campaignPhoto(sender_id, spec)
  if not Sim.isServer() or sender_id ~= net.get_my_player_id() then return end   -- host, own Hooks
  spec = type(spec) == "table" and spec or {}
  if spec.keys then   -- which commands this DCS has
    local a, have = actions(), {}
    for _, k in ipairs({ "iCommandScreenShot", "iCommandViewFree", "iCommandViewAngleDefault" }) do
      have[k] = a and a[k] or false
    end
    local dir = shot_files()
    report({ step = "keys", have = have, shot_dir = dir or "none yet", writedir = lfs.writedir(),
             set_camera = export_fn("LoSetCameraPosition") ~= nil, set_command = export_fn("LoSetCommand") ~= nil })
    return
  end
  if type(spec.shots) ~= "table" or #spec.shots == 0 then
    report({ step = "done", why = "no shots" })
    return
  end
  run = { shots = spec.shots, i = 1, settle_s = tonumber(spec.settle_s) or 3,
          capture = spec.capture ~= false }
  report({ step = "start", shots = #run.shots, f11 = press("iCommandViewFree"),
           zoom = spec.zoom_default ~= false and press("iCommandViewAngleDefault") or "left as is" })
  start_shot()
end

local callbacks = {}
function callbacks.onSimulationFrame()
  if not run then return end
  local ok, err = pcall(tick)
  if not ok then
    report({ step = "done", why = "error: " .. tostring(err) })
    run = nil
  end
end
function callbacks.onSimulationStop() run = nil end
Sim.setUserCallbacks(callbacks)
say("loaded")

end)
if not ok_load then say("failed to load: " .. tostring(load_err)) end
