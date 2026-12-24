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
local make = function(...) return { ... } end
local D = new_debrief({
  static = make, button = make, top = 22,
  spawn = function(children, w, h)
    win, spawned = widget(), spawned + 1
    win.vis, win.h = false, h
    for k, c in pairs(children) do   -- all inside, below the title bar
      assert(c[1] >= 0 and c[1] + c[3] <= w and c[2] >= 0 and c[2] + c[4] <= h - 22, k .. " is cut off")
    end
    for k, c in pairs(children) do win[k] = widget(); if type(c[5]) == "string" then win[k].text = c[5] end end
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
assert(win.vis and win.h > 200 and win.h < 240 and not win.txtDeb2, win.h)
assert(win.txtDeb1.text == "SA-6 site: how many?" and win.btnDeb11.text == "All" and win.btnDeb14.text == "Can't tell")
assert(win.btnDebFile.text == "File debrief (1 more after this)", win.btnDebFile.text)
win.btnDebLater.click(); D.tick()
assert(not win.vis)
D.open(); assert(win.vis and spawned == 1)

-- Chosen; a refresh leaves it alone.
win.btnDeb11.click(); win.btnDeb12.click()
assert(win.btnDeb11.text == "All" and win.btnDeb12.text == "[Some]")
D.update(form("f1", 2))
assert(win.btnDeb12.text == "[Some]" and spawned == 1)

D.close(); assert(win.dead)                         -- the mission ended
-- Opened again: what was chosen is still there.
D.tick(); assert(win.dead)                          -- not by itself a second time
D.open(); assert(spawned == 2 and win.btnDeb12.text == "[Some]")

-- Filed: sent once, and the next flight's form follows, empty; after the last the window goes.
win.btnDebFile.click()
assert(sent[1] == "debrief:f1|1|damaged" and #sent == 1, sent[1])
assert(not win.btnDebFile.on)
D.update(form("f2", 1))
assert(win.vis and spawned == 3 and win.btnDeb12.text == "Some" and win.btnDebFile.on)
win.btnDebFile.click()
assert(sent[2] == "debrief:f2|1|", sent[2])
D.update({ debrief = {} })
assert(win.dead and not D.waiting())
print("debrief ok")
