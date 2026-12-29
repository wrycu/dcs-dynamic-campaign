-- The client script's debrief window (new_debrief), with stand-in widgets.
local src = io.open("lua/client/campaign_client.lua"):read("*a")
local block = assert(src:match("%-%- BEGIN DEBRIEF\n(.-)%-%- END DEBRIEF"))
local new_debrief = assert(loadstring(block .. "\nreturn new_debrief"))()

local function widget()
  local w = { text = "", vis = true, on = true }
  function w:setText(t) self.text = t end
  function w:getText() return self.text end
  function w:setVisible(v) self.vis = v end
  function w:getVisible() return self.vis end
  function w:setEnabled(e) self.on = e end
  function w:addChangeCallback(f) self.click = f end
  return w
end

local win, spawned, sent, said, free = nil, 0, {}, {}, false
local rings, file_w = true, 0
local make = function(...) return { ... } end
local D = new_debrief({
  static = make, pencil = make, bar = make, top = 22,
  ring = function(x, y, w, h, n) return rings and { x, y, w, h, "", n } or nil end,
  spawn = function(children, w, h)
    win, spawned = widget(), spawned + 1
    win.vis, win.h, file_w = false, h, children.btnDebFile[3]
    for k, c in pairs(children) do   -- all inside, below the title bar
      assert(c[1] >= 0 and c[1] + c[3] <= w and c[2] >= 0 and c[2] + c[4] <= h - 22, k .. " is cut off")
    end
    for k, c in pairs(children) do   -- DCS's letters are 8.5 px wide: a line that's cut off, or runs on under the next thing
      local room, need = math.floor(c[3] / 8.5), 0
      if type(c[5]) == "string" and not k:find("^bar") then
        for line in (c[5] .. "\n"):gmatch("(.-)\n") do need = need + math.max(1, math.ceil(#line / room)) end
        assert(need * 17 <= c[4] + 4, k .. "'s text is cut off")
      end
    end
    for k, c in pairs(children) do win[k] = widget(); if type(c[5]) == "string" then win[k].text = c[5] end end
    if os.getenv("DRAW") then   -- for a picture of it: name, x, y, w, h, text or colour, size or layer
      for k, c in pairs(children) do print(("%s\t%d\t%d\t%d\t%d\t%s\t%s"):format(k, c[1], c[2], c[3], c[4], (c[5]:gsub("\n", "|")), tostring(c[6]))) end
    end
    return win
  end,
  kill = function(w) w.vis, w.dead = false, true end,
  free = function() return free end,
  send = function(t) sent[#sent + 1] = t end, event = function(t) said[#said + 1] = t end,
  json = function(t) return t.id .. "|" .. #t.marks .. "|" .. t.marks[1].state end,
})
local function form(id, waiting)
  return { debrief = { id = id, waiting = waiting, head = { "Colt 4-1 DEAD" }, targets = {
    { ask = "SA-6 site: how many?", answers = { "All", "Some", "None", "Can't tell" } } } } }
end

-- Nothing to file: no window, and the map's button has nothing to open.
D.update({}); D.update({ debrief = {} }); D.tick(); D.open()
assert(not win and not D.waiting())

-- It waits until the player is out of the jet, then opens by itself, once.
D.update(form("f1", 2)); D.tick()
assert(D.waiting() and not win)
free = true; D.tick()
assert(win.vis and win.h > 270 and win.h < 340 and not win.txtDeb2, win.h)
assert(win.txtDeb1.text == "SA-6 site: how many?" and win.btnDeb11.text == "All" and win.btnDeb14.text == "Can't tell")
assert(win.btnDebFile.text == "File (1 more)", win.btnDebFile.text)
assert(#"File (10 more)" * 8.5 < file_w, "the File button's text is cut off")
win.btnDebLater.click(); D.tick()
assert(not win.vis)
D.open(); assert(win.vis and spawned == 1)

-- Chosen; a refresh leaves it alone.
win.btnDeb11.click(); win.btnDeb12.click()
assert(win.btnDeb11.text == "All" and win.btnDeb12.text == "Some" and win.ringDeb12.vis and not win.ringDeb11.vis)
D.update(form("f1", 2))
assert(win.btnDeb12.text == "Some" and win.ringDeb12.vis and not win.ringDeb11.vis and spawned == 1)

D.close(); assert(win.dead)                         -- the mission ended
-- Opened again: what was chosen is still there.
D.tick(); assert(win.dead)                          -- not by itself a second time
D.open(); assert(spawned == 2 and win.btnDeb12.text == "Some" and win.ringDeb12.vis and not win.ringDeb11.vis)

-- Filed: sent once, and the next flight's form follows, empty; after the last the window goes.
win.btnDebFile.click()
assert(sent[1] == "debrief:f1|1|damaged" and #sent == 1, sent[1])
assert(not win.btnDebFile.on)
D.update(form("f2", 1))
assert(win.vis and spawned == 3 and win.btnDeb12.text == "Some" and not win.ringDeb12.vis and win.btnDebFile.on)
win.btnDebFile.click()
assert(sent[2] == "debrief:f2|1|", sent[2])
D.update({ debrief = {} })
assert(win.dead and not D.waiting())

-- Long lines wrap (checked where it's built).
D.update({ debrief = { id = "f0", waiting = 1, head = { "Tester 149-1 STRIKE", "took off 08:00L, landed 09:10L, on the wrong runway", "Lost: Tester 149-2, Tester 149-3, Tester 149-4" },
  targets = { { ask = "King Abdullah II Airbase, runway 13/31: what state did you leave it in?", answers = { "Closed", "Damaged but open", "Open", "Can't tell" } } } } })
D.open(); D.update({ debrief = {} })

-- No picture of a circle: an X instead.
rings = false
D.update(form("f3", 1)); D.open(); win.btnDeb13.click()
assert(win.btnDeb13.text == "X  None" and win.btnDeb11.text == "All")
D.update({ debrief = {} })

-- The circles are whole PNG files.
local tmp = os.getenv("TMPDIR") or "/tmp"
local made = {}
local pen = { HOME = {}, log_error = error, lfs = { writedir = function() return tmp .. "/" end, mkdir = function() end },
  io = { open = function(p, m) made[#made + 1] = { path = p }
    local f = made[#made]
    return { write = function(_, s) f.data = s end, close = function() end } end } }
setfenv(assert(loadstring(assert(src:match("\n(HOME%.CIRCLES = .-\nend\n)\ndebrief = ")))), setmetatable(pen, { __index = _G }))()
assert(pen.HOME.circle(2) ~= pen.HOME.circle(3) and pen.HOME.circle(4) == pen.HOME.circle(2) and #made == 2)
for _, f in ipairs(made) do assert(f.data:sub(1, 8) == "\137PNG\r\n\26\n" and f.data:sub(-8, -5) == "IEND", "a broken PNG") end
if os.getenv("DRAW") then for i, f in ipairs(made) do local h = io.open(os.getenv("DRAW") .. "/ring" .. i .. ".png", "wb"); h:write(f.data); h:close() end end

-- When it may open by itself (version 50): in the briefing room or as a spectator; not in a jet, on a ride or paused.
local clock, slot, paused = 100, "", false
local env = setmetatable({ HOME = {}, debrief_check = 0, os = { clock = function() return clock end },
  darkroom = { active = function() return false end },
  net = { get_my_player_id = function() return 1 end, get_player_info = function() return slot end },
  Sim = { getPause = function() return paused end, getAvailableSlots = function()
    return { { unitId = "4", type = "VNAO_Ready_Room" }, { unitId = "41", type = "A-10C_2" } } end },
}, { __index = _G })
local room = assert(src:match("\nHOME%.room_s = .-\nend\n"))
local body = assert(src:match("\n  free = (function%(%).-\n  end),\n  send"))
local may = setfenv(assert(loadstring(room .. "return " .. body)), env)()
local function after(s) clock = clock + s; return may() end
assert(after(1), "a spectator")
slot = "41"; assert(not after(5) and not after(5), "in the jet")
env.ride = { home = true }; assert(not after(60), "on the ride back")
slot = ""; assert(not after(60), "out of the jet, on the ride")
env.ride = nil; slot = "4_1"; env.ride_soon_until = clock + 1000
assert(not after(1) and not after(1) and after(1), "in the room, once it's up")
paused = true; assert(not after(1)); paused = false
assert(not after(1) and after(3), "past the pause")
slot = ""; assert(not after(1), "a ride's coming")
print("debrief ok")
