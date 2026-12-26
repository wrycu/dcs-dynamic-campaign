--[[
A probe for item 41 (a briefing room you sit in), with the VNAO Ready Room mod. Standalone: copy it
to Saved Games/DCS/Scripts/Hooks as aa_room_probe.lua (DCS asks the scripts about chat in the order it
loads them, and campaign_hooks.lua keeps every "-" line it gets), restart DCS, host build/campaign-room.miz (tools/room_probe.py)
from your own DCS, and delete it afterwards. See "The briefing room probe" in docs/testing-in-dcs.md.

  -go             the whole test; it tells you what to do at each step
  -logo, -photos  what the room's screen shows now (its first slide)
  -stop           stop, and put the slides back
  -names          the filename test (below); start it from spectators, before entering the room
  -live           the seated test (below), with the mod as it comes; start it from spectators
  -screen         the live screen test (below)
  -see A1         the code on the slide you see (X for a blank or odd one)
  -see A B        the codes on the room's slides 1 and 2 (X for a blank or odd one)

It finds out:
1. Can the server move a player from a room seat straight into a jet, and back?
2. Do changed slides show at once, or after leaving the room and coming back, in one mission?

The filename test needs the files of tools/slide_name_probe.py: a changed slide_page.lua that asks
for pictures by number, the number coming from a file this script writes. DCS keeps a picture it has
loaded for the whole mission; does it load one with a name it hasn't seen? At each visit n slide 1 is
brief_pool_n.tga (a placeholder, code Pn, there since DCS started, overwritten with code Fn just
before) and slide 2 is brief_new_n.tga (code Nn, a file that didn't exist when DCS started).

The seated test needs the pictures of tools/slide_live_probe.py. DCS reads the mod's slides some time
before or as they're shown, and keeps them for the mission. How far ahead? One it hasn't read yet can be
overwritten and stepped to, with no change to the mod. The slides are overwritten in rounds, each its own
colour: A red (all, before entering), B green (2 on, seated at 1), C blue (9 on, seated at 8), D brown
(15 on, from the jet). The first slide of the new colour says how far ahead DCS had read. It has to be
the mission's first visit to the room, and doesn't put the mod's own slides back: the steps in
docs/testing-in-dcs.md do.

The live screen test needs the files of tools/room_live_probe.py: the room's screen gets an extra layer
with a map, a line of text and symbols, and a cockpit script that reads what they show from a file this
script rewrites. Then it turns that layer off and presses the mod's own "next slide" from here.

-go swaps the mod's first two slides (by renaming them) and leaves them in the mod's own order. All
results are ROOM-PROBE lines in dcs.log. The mission runs this same file, to log who spawned in what.
]]

if trigger and world then   -- the mission's side
  world.addEventHandler({ onEvent = function(_, e)
    if e.id ~= world.event.S_EVENT_BIRTH and e.id ~= world.event.S_EVENT_PLAYER_LEAVE_UNIT then return end
    local u = e.initiator
    local ok, who = pcall(function() return u:getPlayerName() and (u:getTypeName() .. " " .. u:getName()) end)
    if ok and who then
      env.info("ROOM-PROBE mission: " .. (e.id == world.event.S_EVENT_BIRTH and "player in " or "player left ") .. who)
    end
  end })
  env.info("ROOM-PROBE mission: ready")
  return
end

local Sim = Sim or DCS
local ROOM, JET = "VNAO_Ready_Room", "FA-18C_hornet"
local BLUE = 2
local SLOT_S, ENTER_S, UNIT_S, CLICK_S, JET_S = 5, 1, 20, 60, 10
local DIR = lfs.writedir() .. "Mods\\aircraft\\VNAO_Ready_Room\\DROP_SLIDES_HERE\\"
local ONE, TWO, TMP = DIR .. "VNAORR_slide_01.tga", DIR .. "VNAORR_slide_02.tga", DIR .. "room_probe.tmp"

local function note(msg) log.write("ROOM-PROBE", log.INFO, msg) end

-- To the player: on screen, in chat and in the log.
local function say(msg)
  note("say: " .. msg)
  pcall(net.send_chat_to, "> " .. msg, net.get_my_player_id())
  pcall(net.dostring_in, "mission", "a_do_script(" ..
    string.format("%q", string.format("trigger.action.outText(%q, 60, true)", msg)) .. ")")
end

-- ----- slides -----

-- Which picture slide 1 is on disk: the carrier photos are white here, the logo's background dark.
local function on_disk()
  local f = io.open(ONE, "rb")
  if not f then return nil end
  local b = f:read("*a")   -- DCS's files have no f:seek
  f:close()
  if not b or #b < 3001 then return nil end
  return b:byte(3001) == 255 and "photos" or "logo"
end

local function swap()
  local ok, err = os.rename(ONE, TMP)
  if not ok then return false, err end
  ok, err = os.rename(TWO, ONE)
  if not ok then os.rename(TMP, ONE); return false, err end
  ok, err = os.rename(TMP, TWO)
  if not ok then os.rename(ONE, TWO); os.rename(TMP, ONE); return false, err end
  return true
end

local function restore()
  if on_disk() == "photos" then
    local ok, err = swap()
    note("slides back in the mod's order: " .. (ok and "yes" or "NO, " .. tostring(err)))
    return ok
  end
  return on_disk() == "logo"
end

-- ----- moves -----

local function slots()
  local room, jet
  for _, s in pairs(Sim.getAvailableSlots("blue") or {}) do
    local id = tostring(s.unitId):match("^[^_]+")   -- the other seats are "<unit>_<seat>"
    if s.type == ROOM then room = id elseif s.type == JET then jet = id end
  end
  return room, jet
end

local function my_slot() return tostring(net.get_player_info(net.get_my_player_id(), "slot") or "") end

local function my_unit()
  local ok, d = pcall(function() return Export.LoGetSelfData() end)
  return ok and type(d) == "table" and d.Name or nil
end

local run   -- the test's coroutine
local wake  -- when it goes on, or a function that says so
local answer

local function wait(s) wake = Sim.getRealTime() + s; coroutine.yield() end

local function wait_for(fn, s)
  local till = Sim.getRealTime() + s
  while not fn() do
    if Sim.getRealTime() > till then return false end
    wait(0.25)
  end
  return true
end

-- Move the player to a slot and into its cockpit. Returns how it went: "direct", "spectators"
-- (only by way of spectators), "click" (the player had to press Fly), or nil.
local function move(what, slot, unit)
  local me, from = net.get_my_player_id(), my_slot()
  local how = "direct"
  local function there() return my_slot() == slot end
  note(string.format("MOVE %s: slot '%s' -> '%s'", what, from, slot))
  local ret = net.force_player_slot(me, BLUE, slot)
  if not wait_for(there, SLOT_S) then
    note(string.format("MOVE %s: straight there failed (returned %s, slot '%s'); by way of spectators",
      what, tostring(ret), my_slot()))
    how = "spectators"
    net.force_player_slot(me, 0, "")
    wait(2)
    ret = net.force_player_slot(me, BLUE, slot)
    if not wait_for(there, SLOT_S) then
      note(string.format("RESULT move %s: FAILED (returned %s, slot '%s')", what, tostring(ret), my_slot()))
      return nil
    end
  end
  wait(ENTER_S)
  net.spawn_player()
  pcall(function() Sim.setViewPause(false) end)
  local function inside() return my_unit() == unit end
  if not wait_for(inside, UNIT_S) then
    how = "click"
    note(string.format("MOVE %s: slot right, but in '%s' after %d s", what, tostring(my_unit()), UNIT_S))
    say("You should be in the " .. what .. ". If you aren't, press Fly or Briefing > Fly.")
    if not wait_for(inside, CLICK_S) then
      note(string.format("RESULT move %s: slot right but NOT IN THE COCKPIT (in '%s')", what, tostring(my_unit())))
      return nil
    end
  end
  note(string.format("RESULT move %s: OK, %s", what, how))
  return how
end

-- ----- the filename test -----

local SRC = lfs.writedir() .. "room-probe\\"   -- the pictures to copy from, outside the mod
local POINTER = lfs.writedir() .. "Mods\\aircraft\\VNAO_Ready_Room\\Cockpit\\Scripts\\room_probe_next.lua"
local VISITS = 3
local names_used = false

local function copy(from, to)
  local f, err = io.open(from, "rb")
  if not f then return false, err end
  local data = f:read("*a")
  f:close()
  f, err = io.open(to, "wb")
  if not f then return false, err end
  f:write(data)
  f:close()
  return true
end

local function point_at(n)
  local f, err = io.open(POINTER, "w")
  if not f then return false, err end
  f:write("ROOM_PROBE_N = " .. n .. "\n")
  f:close()
  return true
end

-- The pictures for visit n, and the number the room's screen page reads as it loads.
local function publish(n)
  names_used = true
  local a, ea = copy(SRC .. "F" .. n .. ".tga", DIR .. "brief_pool_" .. n .. ".tga")
  local b, eb = copy(SRC .. "N" .. n .. ".tga", DIR .. "brief_new_" .. n .. ".tga")
  local c, ec = point_at(n)
  note(string.format("published %d: pool %s, new %s, number %s", n, a and "ok" or tostring(ea),
    b and "ok" or tostring(eb), c and "ok" or tostring(ec)))
  return a and b and c
end

-- As it was when DCS started, so the test can be run again after a restart.
local function names_reset()
  if not names_used then return end
  names_used = false
  for n = 0, VISITS - 1 do
    local ok, err = copy(SRC .. "P" .. n .. ".tga", DIR .. "brief_pool_" .. n .. ".tga")
    if not ok then note("reset pool " .. n .. ": " .. tostring(err)) end
    os.remove(DIR .. "brief_new_" .. n .. ".tga")
  end
  point_at(0)
  note("filename test files reset")
end

local function names_test()
  local room, jet = slots()
  if not room or not jet then say("No room or jet in this mission. Host campaign-room.miz."); return end
  if my_unit() == ROOM then
    say("The room has already loaded its screen. Go to spectators, reload the mission, and type -names from there.")
    return
  end
  pcall(function() Sim.setPause(false) end)
  for n = 0, VISITS - 1 do
    if not publish(n) then say("Couldn't write the pictures; see dcs.log. Stopped."); return end
    wait(1)
    if not move("room, visit " .. n, room, ROOM) then say("Couldn't get you into the room. Stopped."); return end
    wait(3)
    answer = nil
    say(string.format("Visit %d of %d. Read the big code on slide 1, press Right, read slide 2. " ..
      "Then type them, like: -see A1 B2   (X for a blank or odd one)", n + 1, VISITS))
    while not answer do wait(0.25) end
    local one, two = answer[1], answer[2]
    note(string.format("RESULT visit %d: overwritten file: saw %s, wanted F%d: %s; new file: saw %s, wanted N%d: %s",
      n, one, n, one == "F" .. n and "WORKS" or "NO", two, n, two == "N" .. n and "WORKS" or "NO"))
    if n < VISITS - 1 then
      say("Thanks. To the Hornet and back; don't touch anything.")
      wait(3)
      if not move("jet", jet, JET) then say("Couldn't get you into the jet. Stopped."); return end
      wait(4)
    end
  end
  say("Done, thanks. You can quit.")
end

-- ----- the seated test -----

local LIVE_SLIDES = 20
local LOOK_S = 40   -- longer than DCS took to report a missing slide (27 s), in case it loads them by itself
local live_used = false
local room_seen = false   -- has the player been in the room this mission?
local shown, next_look    -- the slide showing, for the log

-- Which slide the room shows: the mod keeps it in the aircraft's draw argument 399, 0.05 a slide.
local function slide_now()
  local ok, v = pcall(function() return Export.LoGetAircraftDrawArgumentValue(399) end)
  return ok and type(v) == "number" and math.floor(v * 20 + 0.5) + 1 or nil
end

local function watch_room()
  local now = Sim.getRealTime()
  if next_look and now < next_look then return end
  next_look = now + 0.1
  if my_unit() ~= ROOM then shown = nil; return end
  room_seen = true
  local n = slide_now() or "unknown"
  if n ~= shown then shown = n; note("slide showing: " .. n) end
end

local function write_round(letter, first)
  live_used = true
  for n = first, LIVE_SLIDES do
    local code = letter .. n
    local ok, err = copy(SRC .. code .. ".tga", DIR .. string.format("VNAORR_slide_%02d.tga", n))
    if not ok then note("write " .. code .. ": FAILED: " .. tostring(err)); return false end
  end
  note(string.format("wrote round %s to slides %d-%d", letter, first, LIVE_SLIDES))
  return true
end

local function ask_code(what, text)
  answer = nil
  say(text)
  while not answer do wait(0.25) end
  note(string.format("RESULT %s: %s", what, answer[1]))
end

local function live_test()
  local room, jet = slots()
  if not room or not jet then say("No room or jet in this mission. Host campaign-room.miz."); return end
  if room_seen then
    say("You've been in the room in this mission, so its slides are already loaded. Reload the mission and type " ..
      "-live before you take any seat.")
    return
  end
  pcall(function() Sim.setPause(false) end)
  local function fail(msg) say(msg .. " Stopped; see dcs.log.") end
  if not write_round("A", 1) then return fail("Couldn't write the pictures.") end
  wait(1)
  if not move("room", room, ROOM) then return fail("Couldn't get you into the room.") end
  wait(3)
  ask_code("slide 1 (wanted A1)", "1 of 4. Don't press Left or Right yet. Type the code on the screen, like: -see A1   (X if it has none)")
  say("Now sit still for " .. LOOK_S .. " s. Don't press Left or Right.")
  wait(LOOK_S)
  if not write_round("B", 2) then return fail("Couldn't write the pictures.") end
  wait(1)
  ask_code("first green slide, written while seated at 1",
    "2 of 4. Press Right slowly, one slide at a time, up to number 8 and no further. Which was the first GREEN one? " ..
    "Type its code, like: -see B2   (X if none)")
  if not write_round("C", 9) then return fail("Couldn't write the pictures.") end
  wait(1)
  ask_code("first blue slide, written while seated at 8",
    "3 of 4. Press Right slowly again, up to number 14 and no further. The first BLUE one? (X if none)")
  say("To the Hornet and back; don't touch anything.")
  wait(3)
  if not move("jet", jet, JET) then return fail("Couldn't get you into the jet.") end
  wait(4)
  if not write_round("D", 15) then return fail("Couldn't write the pictures.") end
  wait(1)
  if not move("room again", room, ROOM) then return fail("Couldn't get you back into the room.") end
  wait(3)
  ask_code("first brown slide, written between visits",
    "4 of 4. Press Right all the way to number 20. The first BROWN one? (X if none)")
  say("Done, thanks. You can quit. The mod's own slides still have to be put back (see the steps).")
end

-- ----- the live screen test -----

local LIVE_DATA = lfs.writedir() .. "Mods\\aircraft\\VNAO_Ready_Room\\Cockpit\\Scripts\\room_live_data.lua"
local SPOTS = { A = { -0.6, 0.25 }, B = { 0.6, 0.25 }, C = { -0.6, -0.4 }, D = { 0.6, -0.4 } }   -- as on the map picture
local TRIANGLES = { { -0.2, 0.1 }, { 0.2, 0.1 }, { -0.2, -0.2 }, { 0.2, -0.2 } }
local SCREEN_DEVICE, NEXT_SLIDE = 2, 10002   -- the mod's devices.lua and command_defs.lua
local screen_seq = 0

-- What the screen shows: the code in its text, the red square's box and how many triangles. No code: off.
local function show(code, spot, triangles)
  screen_seq = screen_seq + 1
  local s = {}
  if code then
    s[1] = string.format("{ %g, %g }", SPOTS[spot][1], SPOTS[spot][2])
    for i = 1, triangles do s[#s + 1] = string.format("{ %g, %g }", TRIANGLES[i][1], TRIANGLES[i][2]) end
  end
  local f, err = io.open(LIVE_DATA, "w")
  if not f then note("screen data: FAILED: " .. tostring(err)); return false end
  f:write(string.format("ROOM_LIVE = { seq = %d, on = %d, text = %q, symbols = { %s } }\n", screen_seq,
    code and 1 or 0, code and ("CODE " .. code) or "", table.concat(s, ", ")))
  f:close()
  note(string.format("wrote number %d: %s", screen_seq, code and (code .. " " .. spot .. " " .. triangles) or "off"))
  return true
end

local function ask_two(what, text, one, two)
  answer = nil
  say(text)
  while not answer do wait(0.25) end
  note(string.format("RESULT %s: saw %s %s, wanted %s %s: %s", what, answer[1], answer[2], one, two,
    answer[1] == one and answer[2] == two and "WORKS" or "NO"))
end

local function screen_test()
  local room, jet = slots()
  if not room or not jet then say("No room or jet in this mission. Host campaign-room.miz."); return end
  if my_unit() == ROOM then say("Go to spectators first, then type -screen."); return end
  pcall(function() Sim.setPause(false) end)
  local function fail(msg) say(msg .. " Stopped; see dcs.log.") end
  if not show("K7", "A", 0) then return fail("Couldn't write the screen's data.") end
  wait(1)
  if not move("room", room, ROOM) then return fail("Couldn't get you into the room.") end
  wait(3)
  local how = " Type the code at the top and the letter of the box the red square is in, like: -see Z1 Q   (X for either if there's none)"
  ask_two("on entering", "1 of 5. The screen should be a green map." .. how, "K7", "A")

  say("2 of 5. Watch the red square: it should glide to another box, and the code should change.")
  wait(4)
  show("M3", "D", 0)
  wait(8)
  ask_two("changed while seated", "2 of 5." .. how, "M3", "D")

  show("M3", "D", 4)
  wait(2)
  ask_two("symbols appear", "3 of 5. How many blue triangles are there, and did the red square glide smoothly just now? " ..
    "Like: -see 2 no", "4", "YES")

  say("4 of 5. The map goes away now, and the slides should step twice by themselves. Don't press anything.")
  show()
  wait(5)
  local before = slide_now()
  for _ = 1, 2 do
    local ok, err = pcall(function() Export.GetDevice(SCREEN_DEVICE):performClickableAction(NEXT_SLIDE, 1) end)
    if not ok then note("next slide: " .. tostring(err)) end
    wait(3)
  end
  local after = slide_now()
  note(string.format("RESULT next slide from a script: slide %s, then %s: %s", tostring(before), tostring(after),
    before and after == before + 2 and "WORKS" or "NO"))
  ask_two("the slides", "4 of 5. Did the map go away, and did the picture change by itself? Like: -see yes no", "YES", "YES")

  say("5 of 5. To the Hornet and back; don't touch anything.")
  wait(3)
  if not move("jet", jet, JET) then return fail("Couldn't get you into the jet.") end
  wait(4)
  show("P9", "B", 2)
  wait(1)
  if not move("room again", room, ROOM) then return fail("Couldn't get you back into the room.") end
  wait(3)
  ask_two("on coming back", "5 of 5." .. how, "P9", "B")
  say("Done, thanks. You can quit. The mod's own scripts still have to be put back (see the steps).")
end

-- ----- the slides and moves test -----

local function ask(when, text)
  answer = nil
  say(text .. " Which is on the big screen: type -logo or -photos")
  while not answer do wait(0.25) end
  local disk = on_disk()
  note(string.format("RESULT slides %s: screen shows %s, slide 1 on disk is %s: %s", when, answer,
    tostring(disk), answer == disk and "SAME" or "OLD PICTURE"))
  return answer == disk
end

local function test()
  local room, jet = slots()
  if not room or not jet then
    say("No room or jet in this mission. Host campaign-room.miz.")
    return
  end
  note(string.format("start: room slot %s, jet slot %s, now in '%s', slide 1 on disk: %s", room, jet,
    my_slot(), tostring(on_disk())))
  if not on_disk() then say("The mod's slides aren't where they should be: " .. DIR); return end
  pcall(function() Sim.setPause(false) end)

  if my_slot() ~= room or my_unit() ~= ROOM then
    if not move("room", room, ROOM) then say("Couldn't get you into the room. Stopped."); return end
  end
  wait(3)
  ask("at the start", "1 of 4.")

  local ok, err = swap()
  note("swap: " .. (ok and "done" or "FAILED: " .. tostring(err)))
  if ok then
    wait(2)
    ask("changed while seated", "2 of 4. The first two pictures just changed places on disk. Press Right, then Left.")
  else
    say("Couldn't swap the slides yet (DCS may hold the files). Going on to the jet.")
    wait(4)
  end

  say("3 of 4. Now to the Hornet, and back here " .. JET_S .. " s later. Don't touch anything.")
  wait(4)
  if move("jet", jet, JET) then
    wait(JET_S)
    if not ok then
      ok, err = swap()
      note("swap from the jet: " .. (ok and "done" or "FAILED: " .. tostring(err)))
    end
  end
  if move("room again", room, ROOM) then
    wait(3)
    if ok then ask("after leaving and coming back", "Back in the room.") end
  end

  -- With several pilots, all but one sit in the other seats.
  say("4 of 4. Another seat in the room, then the Hornet from there.")
  wait(4)
  if move("room, second seat", room .. "_2", ROOM) then
    wait(4)
    move("jet from the second seat", jet, JET)
  end
  say(restore() and "Done, thanks. The slides are back in their normal order." or
      "Done, but the slides are still swapped: type -stop to try again.")
end

local function stop(why)
  if run then note("stopped: " .. why) end
  run, wake, answer = nil, nil, nil
end

local cb = {}

function cb.onPlayerTrySendChat(id, msg)
  if id ~= net.get_my_player_id() or not Sim.isServer() then return end
  local one, two = string.match(msg or "", "^%s*%-see%s+(%w+)%s+(%w+)%s*$")
  if one then answer = { one:upper(), two:upper() }; return "" end
  one = string.match(msg or "", "^%s*%-see%s+(%w+)%s*$")
  if one then answer = { one:upper(), "X" }; return "" end
  local cmd = string.match(msg or "", "^%s*%-(%a+)%s*$")
  if cmd == "go" then
    stop("started again")
    run, wake = coroutine.create(test), 0
  elseif cmd == "names" then
    stop("started again")
    run, wake = coroutine.create(names_test), 0
  elseif cmd == "live" then
    stop("started again")
    run, wake = coroutine.create(live_test), 0
  elseif cmd == "screen" then
    stop("started again")
    run, wake = coroutine.create(screen_test), 0
  elseif cmd == "logo" or cmd == "photos" then
    answer = cmd
  elseif cmd == "stop" then
    stop("by the player")
    if screen_seq > 0 then show(); say("Stopped. The mod's own scripts still have to be put back (see the steps)."); return "" end
    if live_used then say("Stopped. The mod's own slides still have to be put back (see the steps)."); return "" end
    say(restore() and "Stopped. The slides are in their normal order." or "Stopped. The slides are still swapped.")
  else
    return
  end
  return ""
end

function cb.onSimulationFrame()
  pcall(watch_room)
  if not run or Sim.getRealTime() < wake then return end
  local ok, err = coroutine.resume(run)
  if not ok then
    run = nil   -- first: an error in restore must not bring us back here every frame
    note("ERROR " .. tostring(err))
    pcall(say, "The probe hit an error and stopped; it's in dcs.log.")
    pcall(restore)
  elseif run and coroutine.status(run) == "dead" then
    run = nil
  end
end

function cb.onSimulationStop()
  room_seen, shown = false, nil
  names_reset()
  if screen_seq > 0 then show() end
  if run then
    stop("the mission ended")
    restore()
  end
end

Sim.setUserCallbacks(cb)
note("loaded: host campaign-room.miz and type -go, -names, -live or -screen in chat")
