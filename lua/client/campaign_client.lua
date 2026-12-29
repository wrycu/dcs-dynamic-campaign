--[[
Campaign client script: OPTIONAL, on a player's own PC (proof P19 part 3).

Install (each player who wants one-click joins), then restart DCS:
  Saved Games\DCS\Scripts\Hooks\campaign_client.lua

Why: Run 14 showed the server can create a dynamic-slot aircraft for a player
(DCS.create_client_aircraft), but only the player's own DCS can bring it to life. The stock slot
screen does both halves on the player's PC: it calls DCS.create_client_aircraft and, when DCS
reports the new slot, net.spawn_player(). This script does the same when the campaign server
asks, over the stock RPC channel (Scripts/RPC.lua, as the stock multicrew Hooks use).

It only obeys the server it's connected to, does nothing in single player, and changes nothing
else. Without it, players join through the normal slot list.

RPC methods (server -> this client):
  campaignJoin(spawn)   spawn = the slot screen's fields; pylon_list = [{num, CLSID}] (JSON can't
                        carry sparse numeric keys). userId, nickName and coalition are filled in here.
  campaignEnter()       net.spawn_player() only: enter a slot the server already gave us (the war
                        map's Fly button; the map closes).
  campaignWindow(spec)  show a campaign window (dxgui): spec = { title, lines = [..],
                        buttons = [{key, label, ok}], width, line_h }. Ctrl+Shift+F9 shows or hides it.
                        Version 42: over the war map; the campaign's history (campaign/history.py).
                        Version 43: the pilot records (campaign/pilots.py).
  campaignWeb(arg)      open a web page in DCS (its Chromium widget): arg = { html =, mode = mount|data|stock }
                        or { url = }.
  campaignRide(spec), campaignRidePos(p), campaignRideEye(eye), campaignRideStop(why)
                        P22: the camera rides in a vehicle the server drives to the jet (see ride_frame).
  campaignRideSoon(s)   version 25: a ride is coming for this player in the next s seconds (0: not):
                        the map doesn't open by itself meanwhile (Run 34: it opened before the ride).
  campaignMap(spec)     show the war map (proof P21): a native window with the Mission Editor's map widget,
                        the server's symbols on it and a side panel. Ctrl+Shift+F8 shows or hides it. See
                        open_map for the spec.
  campaignNotice(n)     version 33 (backlog item 52, message traffic): a notice at the top of the screen
                        for n.duration seconds, at most NOTICES at once: n = { precedence, station,
                        header, text, duration }
  campaignStrip(s)      version 33: the ride's strip at the top centre, s = { station, header, text },
                        updated in place; nil removes it (so does getting in a jet)
  campaignPhoto(spec)   version 37, the host only (backlog item 50, the darkroom): take pictures of
                        targets with DCS's free camera and its own screenshot; see photo_tick
  campaignRoom(m)       version 44 (item 41, the briefing room): what the room's screen shows, written to the
                        files it reads (campaign/room.py; see room below). Version 45: the first time in a mission the map
                        would open by itself, the server's asked for a place in the room instead
This client -> server:
  campaignClientHello(version, modules)   on each mission load, so the server knows the script is here;
                        modules (version 31): this PC's Mods/aircraft folders, comma separated.
  campaignClick(key)             a window button (or a page's edQuery "click") was pressed.
  campaignWebEvent(stage, detail)  how the window and web page got on (window, open, created,
                                   loaded, mount_failed), and the map (map, map_click; version 33:
                                   map_read when the map comes on screen: its traffic is seen;
                                   version 36: map_hidden when it's shut).

On a server hosted from a player's DCS (MULTIPLAYER > New server), the host is a player too: the
campaign Hooks and this script then run in the same Lua state, and calls between them skip the
network (DCS can't send RPC to itself).

Lua 5.1 (DCS).
]]

local VERSION = 53

local function log_info(msg) log.write("CAMPAIGN-CLIENT", log.INFO, msg) end
local function log_error(msg) log.write("CAMPAIGN-CLIENT", log.ERROR, msg) end

local ok_load, load_err = pcall(function()

local RPC = require("RPC")
local lfs = lfs or require("lfs")
local Sim = Sim or DCS

local pending_join = false   -- waiting for DCS to give us the slot we asked for

local function server_id() return net.get_server_id and net.get_server_id() or 1 end

local function from_server(sender_id)
  if not Sim.isMultiplayer() then return false end
  if Sim.isServer() then return sender_id == net.get_my_player_id() end   -- the host, from its own Hooks
  return sender_id == server_id()
end

-- What the stock slot screen does once the slot is ours: net.spawn_player() and unpause the view.
-- (Its UI modules, e.g. MultiplayerSelectRole, are not loadable from Hooks: Run 14c.)
-- Run 14c: works for a mission slot the server moved us into (force_player_slot); for a dynamic
-- slot, DCS logs spawnLocalPlayer but the player is not put in the jet.
local close_war_map   -- the war map's own close (below): Fly closes it
local stop_ride      -- P22's ride to the jet (below): getting in ends it
-- The ride back's own numbers and functions, in one table: this script is near Lua's 200 locals.
local HOME = { wait_s = 4.0, jumped_m = 300, near_m = 30, again = 3, again_s = 20 }
local restore_cycle  -- F7's cycling back to normal (below), if a ride stops while it's reversed
local clear_strip    -- item 52's ride strip (below): gone in the jet
local function enter()
  if stop_ride then pcall(stop_ride, "entered") end
  if clear_strip then pcall(clear_strip) end
  net.spawn_player()
  pcall(function() Sim.setViewPause(false) end)
  if close_war_map then pcall(close_war_map) end
  log_info("entered: net.spawn_player")
end

function RPC.method.campaignJoin(sender_id, spawn)
  if not from_server(sender_id) then return end
  if type(spawn) ~= "table" then return end
  local me = net.get_my_player_id()
  spawn.userId = me
  spawn.nickName = tostring(me)
  local pylons = {}
  for _, p in ipairs(spawn.pylon_list or {}) do pylons[tonumber(p.num)] = { CLSID = p.CLSID, num = tonumber(p.num) } end
  spawn.pylon_list = nil
  spawn.pylons = pylons
  spawn.addProps = { pylons = pylons }
  pending_join = true
  local res = Sim.create_client_aircraft(spawn)
  log_info("campaignJoin: create_client_aircraft returned " .. tostring(res))
  if res ~= true then pending_join = false end
end

function RPC.method.campaignEnter(sender_id)
  if not from_server(sender_id) then return end
  enter()
end

-- ---------- P19 part 3: a campaign window (dxgui) and a web page (CEF) inside DCS ----------
-- Built with the stock UI machinery (DialogLoader, the skins the in-mission Esc menu uses), from
-- tables here rather than .dlg files, so the script stays one file.

local HOTKEY = "Ctrl+Shift+F9"   -- shows or hides the campaign window
local MAP_HOTKEY = "Ctrl+Shift+F8"   -- shows or hides the war map (P21)
local toggle_map, close_map      -- defined with the map, below
local FONT = "PTM75F.ttf"        -- the stock in-mission message font (Scripts/UI/GameInfo.dlg)
local HEADER = 22                -- title bar height

local function to_server(method, ...)
  if Sim.isServer() then   -- the host: the campaign Hooks are in this Lua state
    local f = RPC.method[method]
    if f then
      local ok, err = pcall(f, net.get_my_player_id(), ...)
      if not ok then log_error("to_server " .. method .. ": " .. tostring(err)) end
    end
    return
  end
  RPC.sendEvent(server_id(), method, ...)
end

local function static(x, y, w, h, text, size, color)
  return { type = "Static",
    params = { bounds = { x = x, y = y, w = w, h = h }, text = text or "", enabled = true, visible = true,
               tooltip = "", zindex = 1, angle = 0, pivotPoint = { x = 0, y = 0 } },
    skin = { params = { name = "staticSkin", textWrapping = true },
             states = { released = { [1] = { text = { color = color or "0xffffffff", font = FONT, fontSize = size } } } } } }
end

-- A filled strip (the scale bar).
local function bar(x, y, w, h, color)
  return { type = "Static",
    params = { bounds = { x = x, y = y, w = w, h = h }, text = "", enabled = true, visible = true,
               tooltip = "", zindex = 1, angle = 0, pivotPoint = { x = 0, y = 0 } },
    skin = { params = { name = "staticSkin" },
             states = { released = { [1] = { bkg = { center_center = color } } } } } }
end

local function button(x, y, w, h, text)
  return { type = "Button",
    params = { bounds = { x = x, y = y, w = w, h = h }, text = text, enabled = true, visible = true,
               tooltip = "", zindex = 1, tabOrder = 0 },
    skin = { params = { name = "buttonSkinGameMenu" } } }
end

-- spec = { title, lines = { "..." }, buttons = { { key =, label = } } }
local function window_table(spec)
  -- Run 14k: with headerHeight 0 the window couldn't be dragged; the stock windowSkin's title
  -- bar (as the web window has) is what you drag by.
  local W, pad = tonumber(spec.width) or 440, 12
  local line_h = tonumber(spec.line_h) or 22
  local children, y = {}, pad   -- from below the title bar
  for i, line in ipairs(spec.lines or {}) do
    children["txtLine" .. i] = static(pad, y, W - 2 * pad, line_h, line, 14, "0xd0d0d0ff")
    y = y + line_h
  end
  y = y + 8
  -- With a width (version 42): the buttons and Close in one row. Else one below the other.
  local n = #(spec.buttons or {})
  local bw = math.floor((W - 2 * pad - n * 6) / (n + 1))
  for i, b in ipairs(spec.buttons or {}) do
    if spec.width then
      children["btnItem" .. i] = button(pad + (i - 1) * (bw + 6), y, bw, 28, b.label or b.key)
    else
      children["btnItem" .. i] = button(pad, y, W - 2 * pad, 28, b.label or b.key)
      y = y + 32
    end
  end
  if spec.width then
    children.btnClose = button(pad + n * (bw + 6), y, bw, 28, "Close")
  else
    y = y + 4
    children.btnClose = button(pad, y, 220, 28, "Close (" .. HOTKEY .. ")")
  end
  y = HEADER + y + 28 + pad
  return { type = "Window",
    params = { bounds = { x = 60, y = 140, w = W, h = y }, text = spec.title or "Campaign", enabled = true, draggable = true,
               hasCursor = true, modal = false, offscreen = false, overlay = false, buddy = false,
               resizable = false, clipResizeCursor = false, lockFlow = false, layout = {}, zOrder = 100004 },
    skin = { params = { name = "windowSkin", headerHeight = HEADER },
             states = { released = { [1] = { bkg = { center_center = "0x1b2633e6" } } } } },
    children = children }
end

local campaign_window, last_spec = nil, nil
local shown = false
local hotkey_window = nil

local function set_shown(on)
  if not campaign_window then return end
  campaign_window:setVisible(on)
  shown = on
end

-- Run 14k: a window hidden with setVisible(false) no longer gets its hotkey. Run 27: neither did
-- one shrunk to 0x0 (the map's hotkey never fired before the map was open). So both hotkeys live
-- on a window of their own, 1x1 in the corner, transparent and without a cursor, that stays
-- visible from mission load to the end (as the Scratchpad mod keeps its window).
local function make_hotkey_window()
  if hotkey_window then return end
  local DialogLoader = require("DialogLoader")
  hotkey_window = DialogLoader.spawnWidget("dialog", { type = "Window",
    params = { bounds = { x = 0, y = 0, w = 1, h = 1 }, text = "", enabled = true, draggable = false,
               hasCursor = false, modal = false, offscreen = false, overlay = false, buddy = false,
               resizable = false, clipResizeCursor = false, lockFlow = false, layout = {}, zOrder = 99999 },
    skin = { params = { name = "windowSkin", headerHeight = 0 },
             states = { released = { [1] = { bkg = { center_center = "0x00000000" } } } } },
    children = {} }, {}, "campaign_hotkeys")
  hotkey_window:addHotKeyCallback(HOTKEY, function()
    log_info("hotkey " .. HOTKEY)
    if campaign_window then set_shown(not shown) end
  end)
  hotkey_window:addHotKeyCallback(MAP_HOTKEY, function()
    log_info("hotkey " .. MAP_HOTKEY)
    local ok, err = pcall(toggle_map)
    if not ok then log_error("map hotkey: " .. tostring(err)) end
  end)
  hotkey_window:setVisible(true)
  log_info("hotkeys ready: " .. HOTKEY .. " (window), " .. MAP_HOTKEY .. " (map)")
end

local function show_window(spec, visible)
  local DialogLoader = require("DialogLoader")
  local keep = campaign_window and { campaign_window:getBounds() } or nil
  if campaign_window then pcall(function() campaign_window:kill() end) end
  local t = window_table(spec)
  if keep then t.params.bounds.x, t.params.bounds.y = keep[1], keep[2] end  -- stay where it was dragged
  campaign_window = DialogLoader.spawnWidget("dialog", t, {}, "campaign_window")
  for i, b in ipairs(spec.buttons or {}) do
    if b.ok == false then campaign_window["btnItem" .. i]:setEnabled(false) end
    campaign_window["btnItem" .. i]:addChangeCallback(function()
      log_info("window: clicked " .. tostring(b.key))
      to_server("campaignClick", tostring(b.key))
    end)
  end
  campaign_window.btnClose:addChangeCallback(function() set_shown(false) end)
  campaign_window.onClose = function() set_shown(false) end   -- the title bar's X
  set_shown(visible)
  last_spec = spec
end

function RPC.method.campaignWindow(sender_id, spec)
  if not from_server(sender_id) then return end
  local ok, err = pcall(show_window, type(spec) == "table" and spec or {}, true)
  log_info("campaignWindow: " .. (ok and "shown" or ("failed: " .. tostring(err))))
  to_server("campaignWebEvent", "window", ok and "shown" or tostring(err))
end

-- A web page in a window: DCS's own Chromium widget (WebViewWidget, as the Start Here page uses).
-- arg = { html = "...", mode = } or { url = "..." }. Modes, to find out what loads (Run 14k: the
-- browser was created but a page mounted from Saved Games never showed):
--   mount  the html is written to Saved Games\DCS\Temp\campaign_web and mounted (forward slashes)
--   data   the html is loaded as a data: URL (Run 14l: never works; DCS loads every page through
--          its own file system: "Can't open file: /data:...")
--   stock  DCS's own Start Here page, the control: if that doesn't show either, the widget
--          doesn't render here at all
--   url    (arg.url) that address is loaded
-- Pages can call Lua with
-- window.edQuery({ request = JSON.stringify({ method, parameters }), onSuccess, onFailure }):
-- method "click" sends parameters.key to the server, "close" closes the window.
local web_window, web_view = nil, nil

local function close_web()
  if web_window then
    pcall(function() web_view:destroy() end)
    pcall(function() web_window:kill() end)
  end
  web_window, web_view = nil, nil
end

local function open_web(arg)
  local Window = require("Window")
  local Button = require("Button")
  local Skin = require("Skin")
  local WebViewWidget = require("WebViewWidget")
  close_web()
  local mode = arg.url and "url" or tostring(arg.mode or "mount")
  local html = arg.html or '<!doctype html><meta charset="utf-8"><body style="background:#1b2633;color:#fff">blank</body>'
  local dir, file, load_url = (lfs.writedir() .. "Temp/campaign_web/"):gsub("\\", "/"), "index.html", nil
  if mode == "stock" then
    dir = "./Scripts/UI/StartHereMissions/ui/"
  else
    lfs.mkdir(lfs.writedir() .. "Temp")
    lfs.mkdir(dir)
    local f = assert(io.open(dir .. file, "wb"))
    f:write(mode == "mount" and html or '<!doctype html><meta charset="utf-8"><body style="background:#1b2633;color:#fff">loading...</body>')
    f:close()
    if mode == "data" then
      load_url = "data:text/html;charset=utf-8," .. html:gsub("[^%w%-_%.~]", function(c) return string.format("%%%02X", c:byte()) end)
    elseif mode == "url" then
      load_url = tostring(arg.url)
    end
  end
  log_info("web: mode " .. mode .. ", mount " .. dir .. file .. (load_url and (", then load " .. load_url:sub(1, 80)) or ""))

  local W, H, bar = 960, 680, 34
  web_window = Window.new(80, 80, W, H, "Campaign web")
  pcall(function() web_window:setSkin(Skin.getSkin("windowSkin")) end)
  web_window:setDraggable(true)
  web_window:setHasCursor(true)
  web_window:setZOrder(100001)
  local close = Button.new("Close")
  pcall(function() close:setSkin(Skin.getSkin("buttonSkinGameMenu")) end)
  close:setBounds(4, 3, 120, 28)
  close:addChangeCallback(function() close_web() end)
  web_window:insertWidget(close)

  web_view = WebViewWidget.new("CampaignWeb", dir, file)
  web_view:setBounds(0, bar, W, H - bar)
  web_view:browserCreated(function(...)
    log_info("web: browser created"); to_server("campaignWebEvent", "created", mode)
    if load_url then
      local ok, err = pcall(function() web_view:cefLoadUrl(load_url) end)
      log_info("web: cefLoadUrl " .. (ok and "called" or ("failed: " .. tostring(err))))
    end
  end)
  web_view:onPageLoaded(function(...)
    local info = {}
    for i, v in ipairs({ ... }) do info[i] = tostring(v) end
    log_info("web: page loaded " .. table.concat(info, " "))
    to_server("campaignWebEvent", "loaded", table.concat(info, " "))
  end)
  web_view:onMountFailed(function()
    log_error("web: mount failed for " .. dir); to_server("campaignWebEvent", "mount_failed", dir)
  end)
  web_view:edQueryCallback(function(query_id, json, persistent)
    local ok, req = pcall(net.json2lua, json)
    req = ok and type(req) == "table" and req or {}
    local params = type(req.parameters) == "table" and req.parameters or {}
    log_info("web: query " .. tostring(json))
    if req.method == "click" then
      to_server("campaignClick", tostring(params.key))
      web_view:edQuerySuccess(query_id, '"sent to the server"')
    elseif req.method == "close" then
      web_view:edQuerySuccess(query_id, '"closing"')
      close_web()
    else
      web_view:edQueryFailure(query_id, 501, "unknown method " .. tostring(req.method))
    end
    return true
  end)
  web_window:insertWidget(web_view)
  web_window:addHotKeyCallback("escape", function() close_web() end)
  web_window:setVisible(true)
end

function RPC.method.campaignWeb(sender_id, arg)
  if not from_server(sender_id) then return end
  local ok, err = pcall(open_web, type(arg) == "table" and arg or {})
  log_info("campaignWeb: " .. (ok and "opened" or ("failed: " .. tostring(err))))
  to_server("campaignWebEvent", "open", ok and "ok" or tostring(err))
  if not ok then close_web() end
end

-- ---------- P21: the war map, a native window with the Mission Editor's map widget ----------
-- GUIMapView is the map Instant Action's editor and the in-game DTC manager use: DCS's own terrain
-- map, zoom and pan, the editor's symbols ("user objects", from its classifier) and its drawing
-- layer (lines and filled shapes, as the editor's draw panel makes). The server sends what to show.
--
-- spec = {
--   title, center = { x, y }, scale (metres across, roughly), mode = "map"|"altitude"|"satellite",
--   keep_view = true      redraw without moving the camera (a refresh)
--   show = false          don't open the window: keep the map for the hotkey, or redraw it in
--                         place if it's open (the server's periodic refresh, and the map sent on
--                         joining); default true
--   panel = { "line", ... }   the side panel's text (before version 35)
--   status = { "line", ... }   (version 35) the panel's top: day, time, war speed, weather
--   tabs = { war = { ... }, support = { ... }, log = { ... } }   (version 35) the panel's tabs'
--                         lines (the Flights tab is the flights below); the client wraps them and
--                         shows what fits. log: the traffic, newest first, "*" not yet seen
--   flights_more = "+3 more in the next 3 h"   (version 35) under the flight buttons
--   detail_scale = metres  the view's width (east-west, measured on the map) at which objects with
--                         detail = true are drawn too (version 8: measured, not getScale: Run 27)
--   (version 6) any object can be in layers: detail = true (drawn zoomed in), groups = { "f:1", ... }
--   (drawn while one of those is selected), or both (either); without either it's always drawn.
--   select = "f:1" on an icon or line: clicking it selects that group (clicking nothing clears it).
--   flights = { { label, select, info, fit = { x0, y0, x1, y1 } }, ... }   (version 7) the panel's
--                         flight buttons: one selects its group, moves the view to the box's middle
--                         and zooms out if the box doesn't fit (never in: Run 27)
--                         (version 9) name, tail, takeoff_in = seconds: the label is
--                         "<name>  T-h:mm:ss  <tail>", counted down here on DCS model time
--   flights_none = "..."  what the flights block says when there are none (one line)
--   packages = { ["f:1"] = "pkg_1", ... }   (version 10) each selectable flight's package: the
--                         list marks the selected flight "> " and its package's other flights "+ "
--   joins = { ["f:1"] = { label, key, ok }, ... }   (version 14) the join button while that flight
--                         is selected: pressing it sends campaignClick(key) ("join:f:1", "leave:f:1");
--                         ok = false greys it out (full, taken off)
--   actions = { ["f:1"] = { label, key, ok, opens_in, ready }, ... }   (version 15) the button under
--                         it for a player seated in that flight: Commit ("commit:f:1", the lead) or
--                         Fly ("fly:f:1"). opens_in = seconds: greyed out until then (counted down
--                         on DCS model time, like takeoff_in), then enabled as ready
--   speeds = { options = { 1, 2, 4, ... }, now = 4, why = "..." }   (version 32) the time buttons,
--                         a row above the map modes: pressing one sends campaignClick("speed:<n>");
--                         now is the war's speed (its button shown [4x], not pressable); why, if
--                         not "", is why it can't go faster (the faster buttons greyed out)
--   speed = 4             (version 32) the war's speed: the countdowns (takeoff_in, opens_in) run
--                         that many times faster than DCS model time
--   god = { on = true }   (version 34) the god view button, beside "Back to the front", when the
--                         server lets players toggle it: pressing it sends campaignClick("god");
--                         on: this player's map shows the truth (item 28)
--   objects = {           all positions in mission metres (x north, y east), colours {r, g, b, a} 0..1
--     { kind = "icon", x, y, sym = SYMBOLS key, color, heading (deg), label, info }
--     { kind = "text", x, y, text, color, fill, size, info }                   (drawing layer)
--     { kind = "line", points = { {x, y}, ... }, color, style = LINE_STYLES key, info }
--     { kind = "area", points, color, fill, style, info }                     (drawing layer)
--     { kind = "ring", x, y, r, color, fill, style, info }                    (drawing layer)
-- (Run 26: the editor's own line symbols, RouteLine and ThreatRangeBorder, didn't show; lines and
-- rings are on the drawing layer.)
--   } }
-- Every step reports to the server (campaignWebEvent "map"), so a probe sees how far it got.

local NM = 1852
local MAP_PANEL_W = 400    -- version 38: wider, for five tabs
local MAP_FLIGHTS = 8      -- flight buttons in the panel (the server sends as many: PANEL_FLIGHTS)
-- Version 35: the panel's tabs. Its text is wrapped here (the stock font's size at 14 pt, a guess
-- on the safe side) so a tab shows whole lines and stops where its box does.
local MAP_TABS = { { "flights", "Flights" }, { "war", "War" }, { "support", "Support" }, { "log", "Traffic" },
                   { "debrief", "Debrief" } }
local PANEL_CHAR_PX, PANEL_LINE_PX = 8.5, 17
local map_tab = "flights"  -- the tab shown (kept across maps)
local map_rows = nil       -- the panel's layout: { x, pw, content_y, content_h, status_h, info_h }
local MAP_SPEEDS = 7       -- time buttons (1x to 64x)
local map_speed_row = nil  -- { x, y, w } of the time buttons' row (map_window_table)
local map_center_row = nil -- { x, y, w, pad } of the "Back to the front" row (and the god view button)
local AUTO_OPEN_MAP = true -- open the map when this player takes a blue slot (Run 27 ask)
local SCALE_NICE = { 1, 2, 5, 10, 20, 25, 50, 100, 200, 500 }   -- scale bar lengths, nm
local SYMBOLS = {
  tank = "P0091000001", ifv = "P0091000002", sam_long = "P0091000013", sam_medium = "P0091000012",
  sam_short = "P0091000011", aaa = "P0091000014", fighter = "P0091000024", helo = "P0091000021",
  awacs = "P0091000056", tanker = "P0091000064", airbase = "AirdromeClass1", plane = "IAG_PLANE",
  target = "IAG_TARGET",
  -- version 4: the campaign server's war map
  apc = "P0091000004", truck = "P0091000005", artillery = "P0091000006", mlrs = "P0091000007",
  recon = "P0091000003", hq = "P0091000071", depot = "P0091000072", building = "P0091000076",
  radar = "P0091000036", farp = "P0091000022", attack = "P0091000025", bomber = "P0091000027",
  transport = "P0091000029", uav = "P0091000023",
}
local DRAW_DIR = "./MissionEditor/data/NewMap/images/draw/"
local LINE_STYLES = {   -- the editor's line styles: texture, and its height (the line's thickness)
  solid = { "polyline_solid.png", 8 }, solid2 = { "polyline_Solid2.png", 16 }, dash = { "polyline_dash2.png", 16 },
  dot = { "polyline_dotted2.png", 16 }, boundary = { "polyline_Bound1.png", 32 },
  boundary2 = { "polyline_Bound2.png", 32 }, triangle = { "polyline_triangle2.png", 32 },
  wire = { "polyline_wirefence.png", 32 },
}

local map_window, map_view, map_spec = nil, nil, nil
-- Version 36: the map off the screen, and the server told (it refreshes an open map every
-- map_live_s, a shut one every map_refresh_s).
local debrief   -- the debrief window (below)
local function hide_map()
  if map_window and map_window:getVisible() then
    map_window:setVisible(false)
    pcall(function() to_server("campaignWebEvent", "map_hidden", "") end)
  end
end
local map_stale = false    -- map_spec arrived while the window was hidden: draw it when shown
local map_info = {}        -- "u<id>" / "d<id>" -> what a click on that object shows
local map_icons = {}       -- { x, y, info } of each icon, for clicks (our own hit test)
local map_lines = {}       -- { points, info } of each line with info: routes, the front (Run 27:
                           -- findDrawObjects doesn't find polylines)
local map_size = nil       -- the screen size the window was built for
local map_selected = nil   -- the selected group (a flight: its route's air defence is drawn)
local map_zoomed = false   -- zoomed in past spec.detail_scale: detail objects are drawn
local map_vw, map_vh = 1, 1  -- the map view's size, pixels
local map_flights_t = nil  -- DCS model time when map_spec's flights' takeoff_in were counted from
local map_tick = 0         -- os.clock() of the last countdown update
local map_next_id = 2000000

local function map_event(stage, detail)
  log_info("map: " .. stage .. " " .. tostring(detail))
  to_server("campaignWebEvent", stage, tostring(detail))
end

local function nid() map_next_id = map_next_id + 1; return map_next_id end

local function col(c, default)
  c = type(c) == "table" and c or default or { 1, 1, 1, 1 }
  return { tonumber(c[1]) or 1, tonumber(c[2]) or 1, tonumber(c[3]) or 1, tonumber(c[4]) or 1 }
end

local function circle(x, y, r, sides)
  local pts = {}
  for i = 0, sides do
    local a = 2 * math.pi * i / sides
    pts[#pts + 1] = { x = x + r * math.cos(a), y = y + r * math.sin(a) }
  end
  return pts
end

local function pts_of(list)
  local out = {}
  for _, p in ipairs(type(list) == "table" and list or {}) do
    out[#out + 1] = { x = tonumber(p.x or p[1]) or 0, y = tonumber(p.y or p[2]) or 0 }
  end
  return out
end

-- Drawing-layer shapes take points relative to their x, y (me_draw_panel.lua).
local function draw_shape(objectType, pts, o, closed)
  local style = LINE_STYLES[o.style or "solid"] or LINE_STYLES.solid
  local ox, oy = pts[1].x, pts[1].y
  local rel = {}
  for i, p in ipairs(pts) do rel[i] = { x = p.x - ox, y = p.y - oy } end
  local data = { objectType = objectType, points = rel, x = ox, y = oy, thickness = style[2],
                 file = DRAW_DIR .. style[1], color = col(o.color), closed = closed or false }
  if objectType == "Polygon" then data.fillColor = col(o.fill, { 0, 0, 0, 0 }) end
  local id = map_view:createDrawObject(data)
  map_view:addDrawObject(id, true)
  if o.info then map_info["d" .. tostring(id)] = o.info end
end

local function visible(o)
  if o.detail == nil and o.groups == nil then return true end
  if o.detail and map_zoomed then return true end
  if map_selected and type(o.groups) == "table" then
    for _, g in ipairs(o.groups) do if g == map_selected then return true end end
  end
  return false
end

local function draw_objects(objects)
  local user, counts, failed = {}, {}, {}
  local function add_user(obj, info)
    user[#user + 1] = obj
    if info then map_info["u" .. tostring(obj.id)] = info end
  end
  for _, o in ipairs(objects or {}) do
    if visible(o) then
      local ok, err = pcall(function()
        local k = o.kind
        if k == "icon" then
          local c = col(o.color)
          add_user({ classKey = SYMBOLS[o.sym] or o.sym or SYMBOLS.target, id = nid(), x = o.x, y = o.y,
                     angle = tonumber(o.heading) or 0, color = c }, o.info or o.label)
          map_icons[#map_icons + 1] = { x = o.x, y = o.y, info = o.info or o.label, select = o.select }
          if o.label then   -- Run 26: coloured labels were hard to read; white with a dark outline, as Instant Action
            add_user({ classKey = "AirdromeCaption", id = nid(), x = o.x, y = o.y, title = tostring(o.label),
                       color = { 1, 1, 1 }, blurColor = { 0, 0, 0 }, offsetX = 16, offsetY = 0 }, o.info or o.label)
          end
        elseif k == "line" then
          local pts = pts_of(o.points)
          draw_shape("Polyline", pts, o, false)
          if o.info then map_lines[#map_lines + 1] = { points = pts, info = o.info, select = o.select } end
        elseif k == "area" then
          draw_shape("Polygon", pts_of(o.points), o, true)
        elseif k == "ring" then
          draw_shape("Polygon", circle(o.x, o.y, o.r, 48), o, true)
        elseif k == "text" then
          local id = map_view:createDrawObject({ objectType = "TextBox", x = o.x, y = o.y, angle = 0,
            color = col(o.color), text = tostring(o.text or ""), font = "DejaVuLGCSansCondensed.ttf",
            fontSize = tonumber(o.size) or 14, fillColor = col(o.fill, { 0, 0, 0, 0.5 }), borderThickness = 0 })
          map_view:addDrawObject(id, true)
          if o.info then map_info["d" .. tostring(id)] = o.info end
        else
          error("unknown kind " .. tostring(k))
        end
      end)
      counts[o.kind or "?"] = (counts[o.kind or "?"] or 0) + (ok and 1 or 0)
      if not ok then failed[#failed + 1] = tostring(o.kind) .. ": " .. tostring(err) end
    end
  end
  if #user > 0 then map_view:addUserObjects(user) end
  local parts = {}
  for k, n in pairs(counts) do parts[#parts + 1] = k .. " " .. n end
  table.sort(parts)
  return table.concat(parts, ", "), failed
end

local function clear_objects()
  map_info, map_icons, map_lines = {}, {}, {}
  pcall(function() map_view:clearUserObjects() end)
  pcall(function() map_view:clearDrawObjects() end)
end

local tick_flights   -- the flight list's labels (below)
local show_tab       -- version 35: a panel tab (below)
local update_join    -- the join button (below)

-- Draw map_spec again for the current zoom and selection (a refresh, a click, crossing the zoom).
local function redraw(why)
  if not (map_view and map_spec) then return end
  local t0 = os.clock()
  clear_objects()
  local drawn, failed = draw_objects(map_spec.objects)
  if map_window then map_tick = -1e9; pcall(tick_flights); pcall(update_join) end   -- they follow the selection
  if why then
    map_event("map", string.format("%s: drawn in %.0f ms: %s%s", why, (os.clock() - t0) * 1000, drawn,
                                    #failed > 0 and ("; FAILED " .. table.concat(failed, "; ")) or ""))
  end
  return drawn, failed
end

local function model_time()
  local ok, t = pcall(function() return Sim.getModelTime() end)
  return ok and tonumber(t) or nil
end

-- T-0:19:32, as BMS shows the time to take-off (T+ once it's past).
local function t_minus(dt)
  local s = math.floor(dt + 0.5)
  local sign = "-"
  if s < 0 then sign, s = "+", -s end
  return string.format("T%s%d:%02d:%02d", sign, math.floor(s / 3600), math.floor(s / 60) % 60, s % 60)
end

-- "> " the selected flight, "+ " a flight of its package, else two spaces.
local function mark(f)
  if not map_selected or not f.select then return "   " end
  if f.select == map_selected then return ">  " end
  local pk = map_spec and type(map_spec.packages) == "table" and map_spec.packages or {}
  if pk[map_selected] and pk[map_selected] == pk[f.select] then return "+  " end
  return "   "
end

-- Campaign seconds since the map's countdowns started: DCS model time times the war's speed.
local function elapsed(now)
  return (now - map_flights_t) * (tonumber(map_spec and map_spec.speed) or 1)
end

local function flight_label(f, now)
  local text
  if f.takeoff_in and f.name and map_flights_t and now then
    text = tostring(f.name) .. "  " .. t_minus(tonumber(f.takeoff_in) - elapsed(now)) .. "  " .. tostring(f.tail or "")
  else
    text = tostring(f.label or f.select)
  end
  return mark(f) .. text
end

-- Version 35: lines wrapped at words to `chars`, a wrapped line's rest indented under its text.
-- Whole lines only, up to `max_lines` (a line that doesn't fit ends it, "..." after).
local function fit_text(lines, chars, max_lines)
  local out, cut = {}, false
  for _, line in ipairs(lines) do
    local lead = tostring(line):match("^(%s*)") or ""
    local hang = lead .. "  "
    local rows, cur = {}, lead
    for word in tostring(line):gmatch("%S+") do
      while #word > chars - #hang do   -- a word longer than a line: cut it
        if #cur > #lead and cur ~= hang then rows[#rows + 1] = cur; cur = hang end
        local room = chars - #cur
        rows[#rows + 1] = cur .. word:sub(1, room)
        word, cur = word:sub(room + 1), hang
      end
      if cur ~= lead and cur ~= hang and #cur + 1 + #word > chars then
        rows[#rows + 1] = cur
        cur = hang
      end
      cur = (cur == lead or cur == hang) and (cur .. word) or (cur .. " " .. word)
    end
    rows[#rows + 1] = cur
    if #out + #rows > max_lines then cut = true break end
    for _, r in ipairs(rows) do out[#out + 1] = r end
  end
  if cut then
    if #out >= max_lines then out[#out] = "..." else out[#out + 1] = "..." end
  end
  return table.concat(out, "\n")
end

local function panel_chars() return math.floor((map_rows and map_rows.pw or 320) / PANEL_CHAR_PX) end
local function panel_fit(lines, h) return fit_text(lines, panel_chars(), math.max(1, math.floor(h / PANEL_LINE_PX))) end

-- What was clicked (or the flight's info), wrapped to its box.
local function set_info(text)
  local lines = {}
  for l in (tostring(text or "") .. "\n"):gmatch("([^\n]*)\n") do lines[#lines + 1] = l end
  map_window.txtInfo:setText(panel_fit(lines, map_rows and map_rows.info_h or 150))
end

-- BEGIN DEBRIEF
-- Version 40 (item 16): the debrief, a small window of its own. spec.debrief = { id, waiting, head = { ".." },
-- targets = { { ask, answers = { ".." } } } } is the form for the player's first debrief to file ({}: none; no
-- spec.debrief: the server has no debriefs); it comes with every map, shown or not. The window opens by itself
-- once per debrief, when the player is out of the jet (version 50: back in the briefing room, not on the way there), and from the button on the map's Debrief tab. What's chosen
-- is kept here until it's filed, over refreshes (every 3 s) and the window shut.
-- o: spawn(children, w, h) -> window, kill(window), static, bar, pencil (the widget tables: text, a filled strip with its
--    layer, a button without a face), ring (a pencil circle, or nil), top (the title bar's height),
--    free() (out of the jet, nothing else on screen), send(text), event(text), json(table)
local function new_debrief(o)
  local D = {}
  local W, PAD, STATES = 380, 28, { "destroyed", "damaged", "working", "unknown" }   -- the answers, in order
  local form, id, marks = nil, nil, {}
  local win, built, offered = nil, nil, nil

  function D.hide()
    if win then win:setVisible(false) end
  end

  function D.close()
    if win then pcall(o.kill, win) end
    win, built = nil, nil
  end

  local function label(i, k)
    local t = type(form.targets[i]) == "table" and form.targets[i] or {}
    return tostring(type(t.answers) == "table" and t.answers[k] or STATES[k])
  end

  local function refresh()
    for i, m in ipairs(marks) do
      for k, s in ipairs(STATES) do
        local ring = win["ringDeb" .. i .. k]
        if ring then ring:setVisible(m.state == s) end   -- circled in pencil; no picture: an X
        win["btnDeb" .. i .. k]:setText((m.state == s and not ring and "X  " or "") .. label(i, k))
      end
    end
    local more = (tonumber(form.waiting) or 1) - 1
    win.btnDebFile:setText("File" .. (more > 0 and (" (" .. more .. " more)") or ""))
    win.btnDebFile:setEnabled(true)
  end

  local function build()
    D.close()
    -- A clipboard (version 51): the window is the board, on it a sheet of paper under a steel clip, the answers
    -- circled in pencil when clicked. y is from below the title bar, which is the board's top edge.
    local x, pw, y = PAD, W - 2 * PAD, 40
    local INK, FAINT = "0x2a251eff", "0x9fb4ccff"
    local c, n = {}, 0
    local function strip(sx, sy, w, h, color, z)
      n = n + 1
      c["barDeb" .. n] = o.bar(sx, sy, w, h, color, z)
    end
    local function write(name, text, size)   -- as many lines as it takes
      local h = 0
      for line in (text .. "\n"):gmatch("(.-)\n") do h = h + 17 * math.max(1, math.ceil(#line / 36)) end
      c[name] = o.static(x, y, pw, h + 4, text, size, INK)
      y = y + h + 4
    end
    write("txtDebHead", table.concat(type(form.head) == "table" and form.head or {}, "\n"), 14)
    strip(x, y + 3, pw, 2, INK, 3)
    y = y + 12
    for i in ipairs(marks) do
      local t = type(form.targets[i]) == "table" and form.targets[i] or {}
      write("txtDeb" .. i, tostring(t.ask or ""), 14)
      for k = 1, #STATES do
        c["btnDeb" .. i .. k] = o.pencil(x, y, pw, 25, label(i, k), "min")
        c["ringDeb" .. i .. k] = o.ring(x, y - 3, math.min(pw, math.ceil(8.5 * #label(i, k)) + 30), 31, i + k)   -- nil without its picture
        y = y + 26
        strip(x, y - 1, pw, 1, FAINT, 3)
      end
      y = y + 12
    end
    for _, b in ipairs({ { "btnDebFile", x, pw - 96, "File" }, { "btnDebLater", x + pw - 88, 88, "Later" } }) do
      strip(b[2], y, b[3], 28, "0xd8cdaeff", 3)
      c[b[1]] = o.pencil(b[2], y, b[3], 28, b[4], "middle")
    end
    y = y + 28 + 14
    local mid = math.floor(W / 2)
    strip(17, 17, W - 30, y - 14, "0x3d2612ff", 0)      -- the sheet's shadow, the sheet
    strip(14, 14, W - 28, y - 14, "0xf6f1e1ff", 1)
    strip(mid - 72, 5, 144, 21, "0x6f757bff", 4)        -- the clip: its plate, lit from above, the lever, two rivets
    strip(mid - 72, 5, 144, 17, "0xa9b0b6ff", 5)
    strip(mid - 72, 5, 144, 3, "0xdfe4e8ff", 6)
    strip(mid - 30, 0, 60, 11, "0x8b9298ff", 7)
    strip(mid - 30, 0, 60, 2, "0xdfe4e8ff", 8)
    strip(mid - 62, 12, 6, 6, "0x4c5257ff", 8)
    strip(mid + 56, 12, 6, 6, "0x4c5257ff", 8)
    win = o.spawn(c, W, o.top + y + 14)
    built = id
    for i, m in ipairs(marks) do
      for k, s in ipairs(STATES) do
        win["btnDeb" .. i .. k]:addChangeCallback(function()
          m.state = m.state ~= s and s or ""   -- again: none
          refresh()
        end)
      end
    end
    win.btnDebLater:addChangeCallback(D.hide)
    win.onClose = D.hide   -- the title bar's X
    win.btnDebFile:addChangeCallback(function()
      local said = {}
      for i, m in ipairs(marks) do said[i] = { state = m.state } end
      o.event("debrief: filing " .. id)
      o.send("debrief:" .. o.json({ id = id, marks = said }))
      win.btnDebFile:setText("...")      -- the server answers with a fresh map
      win.btnDebFile:setEnabled(false)
    end)
  end

  function D.waiting() return id ~= nil end

  function D.open()
    if not id then return end
    offered = id
    if built ~= id then build() end
    refresh()
    win:setVisible(true)
    o.event("debrief: window open")
  end

  -- Each map from the server: the form as it is now.
  function D.update(spec)
    form = type(spec.debrief) == "table" and spec.debrief or {}
    local new = form.id ~= nil and tostring(form.id) or nil
    if type(form.targets) ~= "table" then form.targets = {} end
    if new ~= id then   -- filed: the next one's form, empty, or none
      local open = win ~= nil and win:getVisible()
      D.close()
      id, marks = new, {}
      for i = 1, #form.targets do marks[i] = { state = "" } end
      if open then D.open() end
    elseif win and id then
      refresh()
    end
  end

  function D.tick()   -- every frame
    if id and offered ~= id and o.free() then D.open() end
  end

  return D
end
-- END DEBRIEF

local function tab_lines(spec, key)
  local tabs = type(spec.tabs) == "table" and spec.tabs or nil
  if not tabs then   -- a server before version 35: its one panel text on the War tab
    return key == "war" and (type(spec.panel) == "table" and spec.panel or {}) or {}
  end
  return type(tabs[key]) == "table" and tabs[key] or {}
end

local function unread_count(spec)
  local n = 0
  for _, l in ipairs(tab_lines(spec, "log")) do
    if tostring(l):sub(1, 1) == "*" then n = n + 1 end
  end
  return n
end

-- The panel's flight buttons, from spec.flights: on the Flights tab, then what's below them.
local function set_flights(spec)
  local list = type(spec.flights) == "table" and spec.flights or {}
  local now = model_time()
  local on = map_tab == "flights"
  local r = map_rows
  local y = r.content_y
  for i = 1, MAP_FLIGHTS do
    local b, f = map_window["btnFlight" .. i], list[i]
    if b then
      local shown = on and f ~= nil and y + 28 <= r.content_y + r.content_h
      b:setText(f and flight_label(f, now) or "")
      if shown then
        pcall(function() b:setBounds(r.x, y, r.pw, 28) end)
        y = y + 32
      end
      b:setVisible(shown)
    end
  end
  local more = #list == 0 and ("No flights for players " .. tostring(spec.flights_none or "now"))
               or tostring(spec.flights_more or "")
  map_window.txtFlights:setText(more)
  pcall(function() map_window.txtFlights:setBounds(r.x, y, r.pw, 22) end)
  map_window.txtFlights:setVisible(on and more ~= "")
  if more ~= "" then y = y + 26 end
  y = y + 6
  for _, name in ipairs({ "btnJoin", "btnAct" }) do   -- update_join shows them
    pcall(function() map_window[name]:setBounds(r.x, y, r.pw, 28) end)
    y = y + 34
  end
end

-- The tabs: the one shown is greyed out; Traffic counts what's not been seen, Debrief what's to file.
local function set_tabs(spec)
  local unread = unread_count(spec)
  local todo = type(spec.debrief) == "table" and tonumber(spec.debrief.waiting) or 0
  for i, t in ipairs(MAP_TABS) do
    local b = map_window["btnTab" .. i]
    b:setText(t[1] == "log" and unread > 0 and (t[2] .. " " .. unread)
              or t[1] == "debrief" and todo > 0 and (t[2] .. " " .. todo) or t[2])
    b:setEnabled(t[1] ~= map_tab)
  end
  local status = type(spec.status) == "table" and spec.status or {}
  map_window.txtStatus:setText(panel_fit(status, map_rows.status_h))
  local y = map_rows.content_y   -- the Debrief tab: a button for the one to file, then what's been filed
  local to_file = map_tab == "debrief" and debrief.waiting()
  map_window.btnDebrief:setVisible(to_file)
  if to_file then y = y + 38 end
  local hist = map_tab == "war" and spec.history == true   -- version 42: the war day by day, in a window
  map_window.btnHistory:setVisible(hist)
  map_window.btnPilots:setVisible(hist and spec.pilots == true)   -- version 43
  if hist then y = y + 38 end
  local h = map_rows.content_y + map_rows.content_h - y
  pcall(function() map_window.txtTab:setBounds(map_rows.x, y, map_rows.pw, h) end)
  if map_tab == "flights" then
    map_window.txtTab:setVisible(false)
  else
    local lines = tab_lines(spec, map_tab)
    if #lines == 0 then
      lines = { map_tab == "support" and "No AWACS or tankers up" or map_tab == "log" and "No traffic yet"
                or map_tab == "debrief" and (spec.debrief and "No debriefs filed yet" or "This server keeps no debriefs") or "" }
    end
    map_window.txtTab:setText(panel_fit(lines, h))
    map_window.txtTab:setVisible(true)
  end
  set_flights(spec)
end

-- Once a second while the map is open: count the take-offs down.
-- The time buttons (spec.speeds): one per speed across the row, the war's own shown [4x].
local function set_speeds(spec)
  local sp = type(spec.speeds) == "table" and spec.speeds or {}
  local opts = type(sp.options) == "table" and sp.options or {}
  local n = math.min(#opts, MAP_SPEEDS)
  local r = map_speed_row
  for i = 1, MAP_SPEEDS do
    local b = map_window["btnSpeed" .. i]
    if i > n or not r then
      b:setVisible(false)
    else
      local w = math.floor((r.w - (n - 1) * r.pad) / n)
      local s = tonumber(opts[i]) or 1
      pcall(function() b:setBounds(r.x + (i - 1) * (w + r.pad), r.y, w, 28) end)
      local now = tonumber(sp.now) == s
      b:setText(now and ("[" .. s .. "x]") or (s .. "x"))
      b:setEnabled(not now and (s == 1 or not sp.why or sp.why == ""))
      b:setVisible(true)
    end
  end
end

-- Version 34: the god view button (spec.god) shares the "Back to the front" row, if the server offers it.
local function set_god(spec)
  local r, g = map_center_row, type(spec.god) == "table" and spec.god or nil
  if not r then return end
  local half = math.floor((r.w - r.pad) / 2)
  pcall(function() map_window.btnCenter:setBounds(r.x, r.y, g and half or r.w, 28) end)
  local b = map_window.btnGod
  if g then
    pcall(function() b:setBounds(r.x + half + r.pad, r.y, r.w - half - r.pad, 28) end)
    b:setText(g.on and "God view: ON" or "God view: off")
    b:setEnabled(true)
  end
  b:setVisible(g ~= nil)
end

-- The join button (spec.joins) and the one under it (spec.actions: Commit or Fly), shown while a
-- flight players can fly is selected. A Fly that isn't open yet opens here when its time comes.
local function action_of(j, now)
  if type(j) ~= "table" then return nil, false end
  if j.opens_in and map_flights_t and now and tonumber(j.opens_in) - elapsed(now) <= 0 then
    return tostring(j.ready or j.label or ""), j.key ~= nil and j.key ~= ""
  end
  return tostring(j.label or ""), j.ok == true
end

local function show_button(b, j, now)
  local label, ok = action_of(j, now)
  if not label or map_tab ~= "flights" then b:setVisible(false) return end
  b:setText(label)
  b:setEnabled(ok)
  b:setVisible(true)
end

update_join = function()
  if not map_window then return end
  local joins = map_spec and type(map_spec.joins) == "table" and map_spec.joins or {}
  local acts = map_spec and type(map_spec.actions) == "table" and map_spec.actions or {}
  local now = model_time()
  show_button(map_window.btnJoin, map_selected and joins[map_selected], now)
  show_button(map_window.btnAct, map_selected and acts[map_selected], now)
  -- Version 33: the result of the last button pressed for this flight (or for the map: "*").
  local results = map_spec and type(map_spec.results) == "table" and map_spec.results or {}
  local r = (map_selected and results[map_selected]) or results["*"]
  local shown = type(r) == "table" and r.text ~= nil
  local fail = shown and r.ok == false
  for name, on in pairs({ txtResultOk = shown and not fail, txtResultFail = fail }) do
    local t = map_window[name]
    if t then
      t:setText(on and fit_text({ tostring(r.text) }, panel_chars(), 2) or "")
      t:setVisible(on)
    end
  end
end

show_tab = function(key)
  map_tab = key
  if map_window and map_spec then
    pcall(set_tabs, map_spec)
    pcall(update_join)
  end
end

tick_flights = function()
  if not (map_window and map_spec and map_window:getVisible()) then return end
  if os.clock() - map_tick < 1 then return end
  map_tick = os.clock()
  pcall(update_scale)   -- also after a button's fit or "Back to the front"
  local list = type(map_spec.flights) == "table" and map_spec.flights or {}
  local now = model_time()
  for i = 1, math.min(#list, MAP_FLIGHTS) do
    local b = map_window["btnFlight" .. i]
    if b then b:setText(flight_label(list[i], now)) end
  end
  local acts = type(map_spec.actions) == "table" and map_spec.actions or {}
  local a = map_selected and acts[map_selected]
  if type(a) == "table" and a.opens_in and map_tab == "flights" and map_window.btnAct:getText() ~= "..." then
    show_button(map_window.btnAct, a, now)   -- Fly opens
  end
end

-- What the view shows, in map metres: north-south (map x) and east-west (map y). Run 27: the
-- view's scale isn't metres across, so it's measured.
local function view_span(view)
  local ax, ay = view:getMapPoint(0, 0)
  local bx, by = view:getMapPoint(map_vw, map_vh)
  return math.abs(ax - bx), math.abs(ay - by)
end

local function is_zoomed(view)
  local limit = map_spec and tonumber(map_spec.detail_scale)
  if not limit then return false end
  local _, ew = view_span(view)
  return ew <= limit
end

-- Bring the box { x0, y0, x1, y1 } into view: centre on it, zoom out only if it doesn't fit.
local function bring_into_view(view, box)
  local x0, y0, x1, y1 = tonumber(box[1]), tonumber(box[2]), tonumber(box[3]), tonumber(box[4])
  if not (x0 and y0 and x1 and y1) then return end
  view:setCamera((x0 + x1) / 2, (y0 + y1) / 2)
  local ns, ew = view_span(view)
  local need = math.max((x1 - x0) / math.max(ns, 1), (y1 - y0) / math.max(ew, 1)) / 0.85
  if need > 1 then
    view:setScale(math.min(4000000, view:getScale() * need))
    view:setCamera((x0 + x1) / 2, (y0 + y1) / 2)
  end
end

-- The scale bar: the longest round distance that fits in 220 px at the current zoom.
local function update_scale()
  if not (map_window and map_view) then return end
  local _, ew = view_span(map_view)
  local mpp = ew / math.max(map_vw, 1)          -- metres per pixel
  if mpp <= 0 then return end
  local nm = SCALE_NICE[1]
  for _, n in ipairs(SCALE_NICE) do
    if n * NM / mpp <= 220 then nm = n end
  end
  local px = math.max(2, math.floor(nm * NM / mpp + 0.5))
  local x, y = map_window.pnlScale:getBounds()
  map_window.pnlScale:setBounds(x, y, px, 4)
  local _, ty, tw, th = map_window.txtScale:getBounds()
  map_window.txtScale:setBounds(x + px + 8, ty, tw, th)
  map_window.txtScale:setText(nm .. " nm")
  local bx, by, _, bh = map_window.pnlScaleBg:getBounds()
  map_window.pnlScaleBg:setBounds(bx, by, px + 8 + 70 + 16, bh)
end

local function check_zoom(view)
  pcall(update_scale)
  local z = is_zoomed(view)
  if z ~= map_zoomed then
    map_zoomed = z
    redraw(z and "zoomed in" or "zoomed out")
  end
end

local function line_near(pts, x, y, r)
  for i = 2, #pts do
    local a, b = pts[i - 1], pts[i]
    local dx, dy = b.x - a.x, b.y - a.y
    local len2 = dx * dx + dy * dy
    local t = len2 > 0 and math.max(0, math.min(1, ((x - a.x) * dx + (y - a.y) * dy) / len2)) or 0
    local px, py = a.x + t * dx, a.y + t * dy
    if (px - x) ^ 2 + (py - y) ^ 2 <= r * r then return true end
  end
  return false
end

-- Mouse: drag (any button) pans, the wheel zooms about the cursor, a click shows what's there.
local function setup_mouse(view)
  local state = view:getState()
  local down, dragged = nil, false
  function state:onMouseDown(x, y, button) down, dragged = { x = x, y = y }, false end
  function state:onMouseDrag(dx, dy, button, x, y)
    if math.abs(dx) + math.abs(dy) > 0 then dragged = true end
    local cx, cy = view:getCamera()
    local x0, y0 = view:getMapPoint(0, 0)
    local x1, y1 = view:getMapPoint(dx, dy)
    view:setCamera(cx - (x1 - x0), cy - (y1 - y0))
  end
  function state:onMouseWheel(x, y, clicks)
    local mx, my = view:getMapPoint(x, y)
    local scale = view:getScale() * (clicks > 0 and 0.8 or 1.25) ^ math.abs(clicks)
    view:setScale(math.max(2000, math.min(4000000, scale)))
    local mx2, my2 = view:getMapPoint(x, y)
    local cx, cy = view:getCamera()
    view:setCamera(cx + mx - mx2, cy + my - my2)
    check_zoom(view)
  end
  function state:onMouseUp(x, y, button)
    if dragged or not down then return end
    local mx, my = view:getMapPoint(x, y)
    -- 14 px in metres. Screen right is map east (y), not map x: Run 26's radius came out as zero.
    local ex, ey = view:getMapPoint(x + 14, y)
    local radius = math.sqrt((ex - mx) ^ 2 + (ey - my) ^ 2)
    local found, best, select = nil, radius, nil
    for _, i in ipairs(map_icons) do
      local d = math.sqrt((i.x - mx) ^ 2 + (i.y - my) ^ 2)
      if d <= best then found, best, select = i.info, d, i.select end
    end
    if not found then   -- lines: every one under the cursor (routes overlap near their base)
      local hits = {}
      for _, l in ipairs(map_lines) do
        if line_near(l.points, mx, my, radius * 0.7) and #hits < 3 then
          hits[#hits + 1] = l.info
          select = select or l.select    -- the first route's flight
        end
      end
      if #hits > 0 then found = table.concat(hits, "\n\n") end
    end
    if not found then
      for _, id in ipairs(view:findUserObjects(mx, my, radius) or {}) do
        found = found or map_info["u" .. tostring(id)]
      end
    end
    if not found then
      for _, id in ipairs(view:findDrawObjects(mx, my, radius) or {}) do
        found = found or map_info["d" .. tostring(id)]
      end
    end
    local text = found or string.format("Nothing here (%.0f, %.0f).", mx, my)
    set_info(text)
    map_event("map_click", text)
    -- A flight selects its group (its route's air defence); a click on nothing clears it.
    local sel = select or (found and map_selected) or nil
    if sel ~= map_selected then
      map_selected = sel
      -- One of ours players can join or fly: the Flights tab, where its buttons are.
      local joins = map_spec and type(map_spec.joins) == "table" and map_spec.joins or {}
      local acts = map_spec and type(map_spec.actions) == "table" and map_spec.actions or {}
      if sel and (joins[sel] or acts[sel]) and map_tab ~= "flights" and show_tab then show_tab("flights") end
      redraw(sel and ("selected " .. sel) or "selection cleared")
    end
  end
end

-- The whole screen: the map on the left, the panel on the right. Version 35, top to bottom: the
-- status; the tabs; the tab's content (the Flights tab: the flight buttons, then Join and
-- Commit/Fly under the last); the last button's result; what was clicked; the map's buttons.
local function map_window_table(W, H)
  local x0, pad, pw = W - MAP_PANEL_W + 10, 6, MAP_PANEL_W - 20
  local bw = math.floor((pw - 2 * pad) / 3)
  local info_h = math.max(150, math.floor(H * 0.2))
  local speed_y = H - 4 * 34 - 8
  local buttons_y = speed_y + 34
  local info_y = speed_y - info_h - 8
  map_speed_row = { x = x0, y = speed_y, w = pw, pad = pad }
  map_center_row = { x = x0, y = buttons_y + 34, w = pw, pad = pad }
  local status_y, status_h = HEADER + 6, 4 * PANEL_LINE_PX + 2
  local tabs_y = status_y + status_h + 6
  local content_y = tabs_y + 28 + 10
  local result_y = info_y - 8 - 2 * PANEL_LINE_PX   -- the buttons' result (spec.results), two lines
  local content_h = result_y - 8 - content_y
  map_rows = { x = x0, pw = pw, content_y = content_y, content_h = content_h, status_h = status_h, info_h = info_h }
  local children = {
    txtStatus = static(x0, status_y, pw, status_h, "", 14, "0xf0f0f0ff"),
    txtTab = static(x0, content_y, pw, content_h, "", 14, "0xd0d0d0ff"),
    -- The scale bar, on the map's bottom-left corner (Run 27): a filled strip as long as the
    -- distance in its label (update_scale), on a dark backing. Moved above the map view in build_map.
    pnlScaleBg = bar(12, H - 48, 200, 36, "0x000000a0"),
    pnlScale = bar(20, H - 32, 100, 4, "0xffffffff"),
    txtScale = static(128, H - 42, 80, 22, "", 14, "0xffffffff"),
    txtFlights = static(x0, content_y, pw, 22, "", 14, "0xd0d0d0ff"),
    txtInfo = static(x0, info_y, pw, info_h, "", 14, "0xffe080ff"),
    btnModeMap = button(x0, buttons_y, bw, 28, "Map"),
    btnModeAlt = button(x0 + bw + pad, buttons_y, bw, 28, "Terrain"),
    btnModeSat = button(x0 + 2 * (bw + pad), buttons_y, bw, 28, "Satellite"),
    btnCenter = button(x0, buttons_y + 34, pw, 28, "Back to the front"),
    btnGod = button(x0, buttons_y + 34, pw, 28, "God view"),
    btnJoin = button(x0, content_y, pw, 28, "Join"),
    btnAct = button(x0, content_y, pw, 28, "Commit"),
    txtResultOk = static(x0, result_y, pw, 2 * PANEL_LINE_PX + 2, "", 14, "0x80e080ff"),
    txtResultFail = static(x0, result_y, pw, 2 * PANEL_LINE_PX + 2, "", 14, "0xff7060ff"),
    btnCloseMap = button(x0, buttons_y + 68, pw, 28, "Close (" .. MAP_HOTKEY .. ")"),
  }
  -- The tabs, as wide as their names (and the counts Traffic and Debrief can have).
  local chars, tx = {}, x0
  local all = 0
  for i, t in ipairs(MAP_TABS) do
    chars[i] = #t[2] + 2 + ((t[1] == "log" or t[1] == "debrief") and 2 or 0)
    all = all + chars[i]
  end
  for i, t in ipairs(MAP_TABS) do
    local tw = math.floor((pw - (#MAP_TABS - 1) * pad) * chars[i] / all)
    children["btnTab" .. i] = button(tx, tabs_y, tw, 28, t[2])
    tx = tx + tw + pad
  end
  children.btnHistory = button(x0, content_y, math.floor((pw - pad) / 2), 28, "Campaign history")
  children.btnPilots = button(x0 + math.floor((pw + pad) / 2), content_y, math.floor((pw - pad) / 2), 28, "Pilot records")
  children.btnDebrief = button(x0, content_y, pw, 28, "Fill in your debrief")
  for i = 1, MAP_FLIGHTS do
    children["btnFlight" .. i] = button(x0, content_y + (i - 1) * 32, pw, 28, "")
  end
  for i = 1, MAP_SPEEDS do   -- laid out by set_speeds, for as many as the server offers
    children["btnSpeed" .. i] = button(x0, speed_y, 40, 28, "")
  end
  return { type = "Window",
    params = { bounds = { x = 0, y = 0, w = W, h = H }, text = "Campaign", enabled = true, draggable = false,
               hasCursor = true, modal = false, offscreen = false, overlay = false, buddy = false,
               resizable = false, clipResizeCursor = false, lockFlow = false, layout = {}, zOrder = 100002 },
    skin = { params = { name = "windowSkin", headerHeight = HEADER },
             states = { released = { [1] = { bkg = { center_center = "0x1b2633f2" } } } } },
    children = children }
end

-- The editor's symbol set, read from its file (me_map_classifier would also load the editor's
-- unit database, me_db_api, for module symbols we don't use).
local function load_classifier()
  local f, err = loadfile("./MissionEditor/data/NewMap/classifier.lua")
  if not f then error("classifier: " .. tostring(err)) end
  return f(function(s) return s end), "classifier.lua"
end

local function frame(spec)
  local c = type(spec.center) == "table" and spec.center or {}
  if c.x and c.y then map_view:setCamera(tonumber(c.x), tonumber(c.y)) end
  map_view:setScale(tonumber(spec.scale) or 300000)
  map_zoomed = is_zoomed(map_view)
end

close_map = function()
  if map_window then
    pcall(function() map_view:destroy() end)
    pcall(function() map_window:kill() end)
  end
  map_window, map_view, map_size = nil, nil, nil
  map_selected, map_zoomed = nil, false
end

-- Fly: the jet, not the map (it stays for the hotkey).
close_war_map = function()
  if map_window then hide_map() end
end

local function build_map()
  local Gui = require("dxgui")
  local GUIMapView = require("GUIMapView")
  local DialogLoader = require("DialogLoader")
  local sw, sh = Gui.GetWindowSize()
  local W, H = sw, sh
  map_size = { sw, sh }
  map_event("map", "step window " .. W .. "x" .. H .. " on " .. sw .. "x" .. sh)
  map_window = DialogLoader.spawnWidget("dialog", map_window_table(W, H), {}, "campaign_map")
  map_view = GUIMapView.new()
  map_window:insertWidget(map_view)
  -- The scale bar's widgets came with the window, under the map view: put them back on top.
  local ok_s, err_s = pcall(function()
    for _, k in ipairs({ "pnlScaleBg", "pnlScale", "txtScale" }) do
      map_window:removeWidget(map_window[k])
      map_window:insertWidget(map_window[k])
    end
  end)
  map_event("map", "step scale bar " .. (ok_s and "over the map" or ("failed: " .. tostring(err_s))))
  map_view:setBounds(0, HEADER, W - MAP_PANEL_W, H - HEADER)
  map_vw, map_vh = W - MAP_PANEL_W, H - HEADER
  map_view:setBkgColor({ 107 / 255, 175 / 255, 248 / 255 })
  local classifier, source = load_classifier()
  map_view:loadClassifier(classifier)
  map_event("map", "step classifier from " .. source)
  local theme = "nato"
  pcall(function() theme = require("Options.Data").getIconsTheme() or theme end)
  local ok_theme, err_theme = pcall(function() map_view:onIconsThemeChange(theme) end)
  map_event("map", "step icons theme " .. tostring(theme) .. (ok_theme and "" or (" failed: " .. tostring(err_theme))))
  pcall(function() map_view:showLayer("MGRS GRID", false) end)
  pcall(function() map_view:showLayer("GEOGRAPHICAL GRID", false) end)
  local ok_b, err_b = pcall(function()
    local Terrain = require("terrain")
    local sw_b, ne_b = Terrain.GetTerrainConfig("SW_bound"), Terrain.GetTerrainConfig("NE_bound")
    map_view:setMapBounds(sw_b[1] * 1000, sw_b[3] * 1000, ne_b[1] * 1000, ne_b[3] * 1000)
  end)
  map_event("map", "step bounds " .. (ok_b and "set" or ("failed: " .. tostring(err_b))))
  map_view:initEDTerrainGraphics("./")
  map_event("map", "step terrain graphics")
  setup_mouse(map_view)

  local function mode(m) return function()
    local ok, err = pcall(function() map_view:setMapMode(m) end)
    map_event("map", "mode " .. m .. (ok and "" or (" failed: " .. tostring(err))))
  end end
  map_window.btnModeMap:addChangeCallback(mode("map"))
  map_window.btnModeAlt:addChangeCallback(mode("altitude"))
  map_window.btnModeSat:addChangeCallback(mode("satellite"))
  map_window.btnCenter:addChangeCallback(function()
    if map_spec then
      local was = map_zoomed
      frame(map_spec)
      if map_zoomed ~= was then redraw("zoomed out") end
    end
  end)
  for i, t in ipairs(MAP_TABS) do
    map_window["btnTab" .. i]:addChangeCallback(function()
      map_event("map_click", "tab " .. t[1])
      show_tab(t[1])
    end)
  end
  map_window.btnHistory:addChangeCallback(function()
    map_event("map_click", "button history")
    to_server("campaignClick", "history")
  end)
  map_window.btnPilots:addChangeCallback(function()
    map_event("map_click", "button pilots")
    to_server("campaignClick", "pilots")
  end)
  map_window.btnDebrief:addChangeCallback(function() debrief.open() end)
  map_window.btnGod:setVisible(false)
  map_window.btnGod:addChangeCallback(function()
    map_event("map_click", "button god")
    to_server("campaignClick", "god")
    map_window.btnGod:setText("...")   -- the server answers with a fresh map
    map_window.btnGod:setEnabled(false)
  end)
  for i = 1, MAP_FLIGHTS do
    map_window["btnFlight" .. i]:addChangeCallback(function()
      local f = map_spec and type(map_spec.flights) == "table" and map_spec.flights[i]
      if not f then return end
      set_info(f.info or f.label or "")
      if type(f.fit) == "table" then bring_into_view(map_view, f.fit) end
      map_zoomed = is_zoomed(map_view)
      map_selected = f.select
      map_event("map_click", tostring(f.label))
      redraw("selected " .. tostring(f.select))
    end)
  end
  for name, field in pairs({ btnJoin = "joins", btnAct = "actions" }) do
    local b = map_window[name]
    b:setVisible(false)
    b:addChangeCallback(function()
      local all = map_spec and type(map_spec[field]) == "table" and map_spec[field] or {}
      local j = map_selected and all[map_selected]
      local _, ok = action_of(j, model_time())
      if not ok or not j.key or j.key == "" then return end
      map_event("map_click", "button " .. tostring(j.key))
      to_server("campaignClick", tostring(j.key))
      b:setText("...")       -- the server answers with a fresh map
      b:setEnabled(false)
    end)
  end
  for i = 1, MAP_SPEEDS do
    local b = map_window["btnSpeed" .. i]
    b:setVisible(false)
    b:addChangeCallback(function()
      local sp = map_spec and type(map_spec.speeds) == "table" and map_spec.speeds or {}
      local s = type(sp.options) == "table" and tonumber(sp.options[i])
      if not s then return end
      map_event("map_click", "speed " .. s)
      to_server("campaignClick", "speed:" .. s)
      b:setText("...")       -- the server answers with a fresh map
      b:setEnabled(false)
    end)
  end
  map_window.btnCloseMap:addChangeCallback(function() hide_map() end)
  map_window.onClose = function() hide_map() end
end

-- The screen size changed since the window was built (a resolution change): build it again.
local function screen_changed()
  if not map_size then return false end
  local ok, sw, sh = pcall(function() return require("dxgui").GetWindowSize() end)
  return ok and (sw ~= map_size[1] or sh ~= map_size[2])
end

local auto_open = nil      -- os.clock() at which to open the map (a blue slot was just taken)
local auto_pending = false -- ...but no map had come yet: open the next one that does

local map_read   -- item 52 (below): the map came on screen, its traffic is seen

local function open_map(spec)
  local t0 = os.clock()
  local was_shown = map_window ~= nil and map_window:getVisible()
  if auto_pending and spec.show == false then   -- the first map after taking a blue slot
    auto_pending = false
    spec.show = true
  end
  if map_window and not map_window:getVisible() and screen_changed() then close_map() end
  -- show = false and the window isn't on screen: just keep it (the hotkey draws it). A refresh
  -- while it's hidden costs nothing then.
  if spec.flights_t == nil then spec.flights_t = model_time() end   -- when its countdowns start
  if spec.show == false and not (map_window and map_window:getVisible()) then
    map_spec, map_stale = spec, true
    map_event("map", "kept for the hotkey (" .. tostring(type(spec.objects) == "table" and #spec.objects or 0) .. " objects)")
    return
  end
  local fresh = map_window == nil
  if fresh then
    local ok, err = pcall(build_map)
    if not ok then
      map_event("map", "failed building the window: " .. tostring(err))
      close_map()
      return
    end
  end
  map_spec = spec
  pcall(function() map_window:setText(tostring(spec.title or "Campaign")) end)
  map_flights_t = spec.flights_t
  set_tabs(spec)
  pcall(set_speeds, spec)
  pcall(set_god, spec)
  local ok_mode, err_mode = pcall(function() map_view:setMapMode(spec.mode or "map") end)
  if not ok_mode then map_event("map", "mode failed: " .. tostring(err_mode)) end
  if fresh or not spec.keep_view then frame(spec) end
  local drawn, failed = redraw()
  pcall(update_scale)
  map_stale = false
  map_window:setVisible(true)
  if not was_shown and map_read then pcall(map_read) end
  if update_join then pcall(update_join) end
  map_event("map", string.format("%s in %.0f ms: %s%s", fresh and "shown" or "redrawn", (os.clock() - t0) * 1000,
                                  drawn, #failed > 0 and ("; FAILED " .. table.concat(failed, "; ")) or ""))
end

toggle_map = function()
  if map_window and not map_window:getVisible() and screen_changed() then
    close_map()
  end
  if map_window and map_window:getVisible() then
    hide_map()
  elseif map_spec and (map_stale or not map_window) then
    -- Draw what came while it was hidden; keep the view the player left, if the window exists.
    local spec = {}
    for k, v in pairs(map_spec) do spec[k] = v end
    spec.show, spec.keep_view = true, map_window ~= nil
    local ok, err = pcall(open_map, spec)
    if not ok then map_event("map", "failed: " .. tostring(err)) end
  elseif map_window then
    map_window:setVisible(true)
    if map_read then pcall(map_read) end
  else
    log_info("map: nothing from the server yet")
  end
end

function RPC.method.campaignMap(sender_id, spec)
  if not from_server(sender_id) then return end
  spec = type(spec) == "table" and spec or {}
  local ok_d, err_d = pcall(debrief.update, spec)
  if not ok_d then map_event("map", "debrief failed: " .. tostring(err_d)) end
  local ok, err = pcall(open_map, spec)
  if not ok then map_event("map", "failed: " .. tostring(err)) end
end

-- ---------- Item 52: message traffic on screen ----------
-- One column at the top centre, always in the same place: the ride's strip (updated in place), then
-- notices (FLASH: do something now). (Version 34: no MSG light; unread traffic is starred in the
-- war map's traffic log.) Windows
-- without a cursor (as the hotkey window), so the cockpit and the ride's camera keep the mouse, in
-- the stock message font on a dark panel, with a bar in the precedence's colour. Above the war map.
-- Each card's height is from its text, wrapped as words (CHAR_PX: the font's width, a guess on
-- the safe side), so nothing is cut off.

local PREC_COLOR = { flash = "0xe8453cff", immediate = "0xf0a030ff", priority = "0x48c8e8ff",
                     routine = "0x98a0a8ff" }
local PANEL_BKG = "0x101820dc"
local COL_W, COL_Y, GAP = 640, 70, 6
local CHAR_PX, LINE_PX, HEAD_PX, MAX_LINES = 10, 19, 22, 4
local NOTICES = 2
local notices = {}           -- { { n = notice, until_t = real time } }, newest first
local strip = nil            -- { station, text }
local traffic_window = nil

-- Text on a filled panel ("  " pads it off the edge).
local function text_box(x, y, w, h, text, size, color, bkg)
  return { type = "Static",
    params = { bounds = { x = x, y = y, w = w, h = h }, text = text or "", enabled = true, visible = true,
               tooltip = "", zindex = 1, angle = 0, pivotPoint = { x = 0, y = 0 } },
    skin = { params = { name = "staticSkin", textWrapping = true },
             states = { released = { [1] = { bkg = { center_center = bkg or PANEL_BKG },
                                             text = { color = color or "0xf0f0f0ff", font = FONT, fontSize = size } } } } } }
end

local function overlay(name, x, y, w, h, z, children)
  local DialogLoader = require("DialogLoader")
  local win = DialogLoader.spawnWidget("dialog", { type = "Window",
    params = { bounds = { x = x, y = y, w = w, h = h }, text = "", enabled = true, draggable = false,
               hasCursor = false, modal = false, offscreen = false, overlay = false, buddy = false,
               resizable = false, clipResizeCursor = false, lockFlow = false, layout = {}, zOrder = z },
    skin = { params = { name = "windowSkin", headerHeight = 0 },
             states = { released = { [1] = { bkg = { center_center = "0x00000000" } } } } },
    children = children }, {}, name)
  win:setVisible(true)
  return win
end

local function kill(w) if w then pcall(function() w:kill() end) end end

local function screen_size()
  local ok, w, h = pcall(function() return require("dxgui").GetWindowSize() end)
  if ok and w then return w, h end
  return 1920, 1080
end

-- How many lines `text` takes `chars` wide, wrapped at spaces (a long word on a line of its own).
local function wrapped_lines(text, chars)
  local lines, len = 1, 0
  for word in tostring(text):gmatch("%S+") do
    local w = #word
    if len > 0 and len + 1 + w > chars then
      lines, len = lines + 1, 0
    end
    len = len + (len > 0 and 1 or 0) + w
    while len > chars do lines, len = lines + 1, len - chars end
  end
  return lines
end

-- A card at `y`: a header line in the colour, the text below. Returns its height.
local function card(children, id, y, w, color, header, text)
  local body = "  " .. tostring(text or "")
  local lines = math.min(MAX_LINES, wrapped_lines(body, math.floor((w - 20) / CHAR_PX)))
  local h = HEAD_PX + lines * LINE_PX + 6
  children["mark" .. id] = bar(0, y, 5, h, color)
  children["hdr" .. id] = text_box(5, y, w - 5, HEAD_PX, "  " .. tostring(header or ""), 13, color)
  children["txt" .. id] = text_box(5, y + HEAD_PX, w - 5, h - HEAD_PX, body, 15)
  return h
end

-- The column, rebuilt whenever any of it changes.
local function show_traffic()
  kill(traffic_window)
  traffic_window = nil
  if not strip and #notices == 0 then return end
  local sw = screen_size()
  local w = math.min(COL_W, sw - 40)
  local children, y = {}, 0
  if strip then
    y = y + card(children, "s", y, w, PREC_COLOR.immediate, strip.header, strip.text) + GAP
  end
  for i, it in ipairs(notices) do
    y = y + card(children, i, y, w, PREC_COLOR[it.n.precedence] or PREC_COLOR.routine, it.n.header, it.n.text) + GAP
  end
  traffic_window = overlay("campaign_traffic", math.floor((sw - w) / 2), COL_Y, w, y, 100010, children)
end

local function redraw(what)
  local ok, err = pcall(show_traffic)
  if not ok then log_error(what .. ": " .. tostring(err)) end
end

-- Once a frame: notices whose time is up go.
local function tick_notices()
  if #notices == 0 then return end
  local now, kept = Sim.getRealTime(), {}
  for _, it in ipairs(notices) do
    if it.until_t > now then kept[#kept + 1] = it end
  end
  if #kept ~= #notices then
    notices = kept
    redraw("notice")
  end
end

function RPC.method.campaignNotice(sender_id, n)
  if not from_server(sender_id) or type(n) ~= "table" then return end
  table.insert(notices, 1, { n = n, until_t = Sim.getRealTime() + (tonumber(n.duration) or 6) })
  while #notices > NOTICES do table.remove(notices) end
  redraw("notice")
end

clear_strip = function()
  if strip then
    strip = nil
    redraw("strip")
  end
end

function RPC.method.campaignStrip(sender_id, s)
  if not from_server(sender_id) then return end
  strip = type(s) == "table" and { header = tostring(s.header or s.station or ""), text = tostring(s.text or "") }
          or nil
  redraw("strip")
end

map_read = function()
  to_server("campaignWebEvent", "map_read", "")
end

local function close_traffic()
  notices, strip = {}, nil
  kill(traffic_window)
  traffic_window = nil
end

-- ---------- P22: ride to the jet (the camera follows a vehicle the server drives) ----------
-- campaignRide(spec) starts it, campaignRidePos(p) is the vehicle's latest position from the
-- server, campaignRideStop() ends it (so does entering a jet). The camera goes to a seat in the
-- vehicle (or behind it, view = "chase") with Export.LoSetCameraPosition, in a view that lets it
-- (see ride_frame). Where the
-- vehicle is: from Export.LoGetWorldObjects when DCS lets this PC read objects (always for the
-- host; for a client, the server's allow_object_export), else from the server's positions,
-- carried forward at the vehicle's speed and smoothed. Export coordinates: x north, y up, z east;
-- the mission's x north, y east. What happened goes back as campaignWebEvent("ride", ...).
-- spec = { unit = "P22 Humvee-1", view = "seat" | "chase", eye = { fwd, right, up } (metres),
--          native = false (don't ask for DCS's object camera: place the camera every frame),
--          look = true (placing it: keep the player's view direction; Run 29 third try: it drifted),
--          chase = { back, up } (metres), report_s = 2 }
local ride = nil

local function ride_event(detail) pcall(to_server, "campaignWebEvent", "ride", detail) end

local function export_fn(name)
  local E = Export
  if type(E) ~= "table" then return nil end
  local f = E[name]
  return type(f) == "function" and f or nil
end

local function allowed(name)
  local f = export_fn(name)
  if not f then return "n/a" end
  local ok, v = pcall(f)
  return ok and tostring(v) or ("error " .. tostring(v))
end

-- The vehicle in DCS's own world objects, if this PC may read them: its object id, or nil and why.
local function find_object(unit)
  local list_fn = export_fn("LoGetWorldObjects")
  if not list_fn then return nil, "no LoGetWorldObjects" end
  local ok, objs = pcall(list_fn, "units")
  if not ok then return nil, "LoGetWorldObjects: " .. tostring(objs) end
  if type(objs) ~= "table" then return nil, "LoGetWorldObjects gave " .. type(objs) end
  local n = 0
  for id, o in pairs(objs) do
    n = n + 1
    if type(o) == "table" and o.UnitName == unit then return id, n .. " objects" end
  end
  return nil, "not among " .. n .. " objects"
end

local function now_s() return Sim.getRealTime() end

-- Where the vehicle is now: x north, z east (Export coordinates), heading (radians, from north),
-- y of the ground (or the object's own), and which source it came from.
local function vehicle_now()
  if ride.obj then
    local get = export_fn("LoGetObjectById")
    local ok, o = pcall(get, ride.obj)
    if ok and type(o) == "table" and type(o.Position) == "table" then
      return o.Position.x, o.Position.y, o.Position.z, tonumber(o.Heading) or 0, "objects",
             tonumber(o.Pitch) or 0, tonumber(o.Bank) or 0
    end
    ride.obj = nil
    ride_event("object lost: falling back to the server's positions")
  end
  local p = ride.last
  if not p then return nil end
  local dt = math.min(now_s() - p.at, 1.0)   -- carry it forward at its speed, at most 1 s
  local h = p.hdg
  local x, z = p.x + math.cos(h) * p.spd * dt, p.z + math.sin(h) * p.spd * dt
  local s = ride.smooth
  if not s then
    s = { x = x, z = z, h = h }
    ride.smooth = s
  else
    local a = math.min(1, (now_s() - (s.at or now_s())) / 0.25)   -- about 0.25 s to catch up
    s.x, s.z = s.x + (x - s.x) * a, s.z + (z - s.z) * a
    local dh = (h - s.h + math.pi) % (2 * math.pi) - math.pi
    s.h = s.h + dh * a
  end
  s.at = now_s()
  local y = p.alt
  local alt_fn = export_fn("LoGetAltitude")
  if alt_fn then
    local ok, g = pcall(alt_fn, s.x, s.z)
    if ok and tonumber(g) then y = tonumber(g) end
  end
  return s.x, y, s.z, s.h, "server"
end

local function v3(x, y, z) return { x = x, y = y, z = z } end

-- The camera for vehicle position (x, y, z) and heading h: orientation x forward, y up, z right.
-- Turn a vector by a (radians, clockwise seen from above) about the vertical.
local function yaw(v, a)
  local c, s = math.cos(a), math.sin(a)
  return v3(v.x * c - v.z * s, v.y, v.x * s + v.z * c)
end

-- Looking around (version 19, Run 29: the view was fixed). While the camera holds, the orientation
-- DCS read back last frame, with the player's mouse or head movement in it, is kept, turned with the
-- vehicle; only the position is the script's.
local function looked(cam, h)
  local l = ride.look_on and ride.look
  if l and ride.look_raw then   -- mounted on the Humvee: DCS's direction is already the Humvee's
    cam.x, cam.y, cam.z = l.x, l.y, l.z
  elseif l then
    local a = h - l.h
    cam.x, cam.y, cam.z = yaw(l.x, a), yaw(l.y, a), yaw(l.z, a)
  end
  ride.cam_h = h
  return cam
end

local function camera_for(x, y, z, h)
  local fx, fz = math.cos(h), math.sin(h)    -- forward, flat
  local rx, rz = -fz, fx                     -- right
  if ride.view == "chase" then
    local back, up = ride.chase[1], ride.chase[2]
    local px, py, pz = x - fx * back, y + up, z - fz * back
    local tx, ty, tz = x + fx * 5, y + 1.5, z + fz * 5   -- look a little ahead of it
    local dx, dy, dz = tx - px, ty - py, tz - pz
    local n = math.sqrt(dx * dx + dy * dy + dz * dz)
    dx, dy, dz = dx / n, dy / n, dz / n
    local hn = math.sqrt(dx * dx + dz * dz)
    -- up = right x forward, with right flat
    local ux, uy, uz = -dy * dx / hn, hn, -dy * dz / hn
    return looked({ x = v3(dx, dy, dz), y = v3(ux, uy, uz), z = v3(-dz / hn, 0, dx / hn), p = v3(px, py, pz) }, h)
  end
  local e = ride.eye
  return looked({ x = v3(fx, 0, fz), y = v3(0, 1, 0), z = v3(rx, 0, rz),
                  p = v3(x + fx * e[1] + rx * e[2], y + e[3], z + fz * e[1] + rz * e[2]) }, h)
end

stop_ride = function(why)
  if not ride then return end
  local r = ride
  ride = nil
  if r.focus and r.focus.stage == "f7" and restore_cycle then pcall(restore_cycle) end
  ride_event(string.format("stopped (%s) after %.0f s, %s: %d frames, %d tries, camera held %d, moved by DCS %d, set failed %d",
    why, now_s() - r.started, r.state, r.frames, r.tries, r.held, r.moved, r.failed))
  log_info("ride stopped: " .. why)
  if r.in_jet and why ~= "entered" and HOME.cockpit then pcall(HOME.cockpit) end
end

local ride_frame   -- placing the camera ourselves (below)

local function look_for_object()
  if ride.obj or now_s() < ride.next_find then return end   -- object export may come and go; look now and then
  ride.next_find = now_s() + (ride.want_native and 0.5 or 5)
  local id, why = find_object(ride.unit)
  ride.obj = id
  if id ~= ride.found then
    ride.found = id
    ride_event(id and ("vehicle found in world objects (id " .. tostring(id) .. ", " .. why .. ")")
                  or ("vehicle not readable here: " .. why))
  end
end

-- ---- Version 20: DCS's own camera on the vehicle (LoCreateCameraRequest / LoForceCamera) ----
-- Run 29: placing the camera every frame works in F4 but fights DCS (no looking around, drift when
-- the script tried). Export.lua documents a camera request: "CameraObject" (RCtrl+F2, object
-- local camera) on an object id, optionally at a position. If this DCS has it, DCS itself follows
-- the vehicle and the player looks around as usual: first from outside (as F4 would), then inside
-- at the seat. Export.lua marks it "not enabled yet for general public release", so every step is
-- checked and reported, and without it the ride falls back to placing the camera (and tries to
-- switch to F4 itself).
local OUTSIDE_S = 3.0    -- outside the vehicle this long before moving inside
local SETTLE_S = 0.5     -- after a request, read the camera back this much later
local INSIDE_M = 3.0     -- the camera this close to the seat (each axis) is inside

local function force_camera(name, id, pos)
  local create, force = export_fn("LoCreateCameraRequest"), export_fn("LoForceCamera")
  if not force then return false, "LoForceCamera n/a" end
  create = create or function() return nil end
  local ok, req = pcall(create)
  -- Run 29 fourth try: LoCreateCameraRequest returned nil in DCS 2.9.32; build the request ourselves
  -- (the fields Export.lua documents) and see whether LoForceCamera takes it.
  if not ok or type(req) ~= "table" then
    ride.request_note = "LoCreateCameraRequest gave " .. tostring(req) .. ", request built here"
    req = { name = "CameraFree", id = 0, fov = -1.0, valid_pos = false,
            pos = { x = v3(1, 0, 0), y = v3(0, 1, 0), z = v3(0, 0, 1), p = v3(0, 0, 0) } }
  end
  req.name, req.id, req.fov = name, id, -1.0
  if pos then req.pos, req.valid_pos = pos, true else req.valid_pos = false end
  local ok2, err = pcall(force, req)
  if not ok2 then return false, "LoForceCamera: " .. tostring(err) end
  return true
end

-- The camera relative to the vehicle: forward, up, right (metres), and the distance.
local function cam_from_vehicle()
  local get, obj = export_fn("LoGetCameraPosition"), export_fn("LoGetObjectById")
  if not (get and obj and ride.obj) then return nil end
  local okc, c = pcall(get)
  local okv, o = pcall(obj, ride.obj)
  if not (okc and type(c) == "table" and type(c.p) == "table" and okv and type(o) == "table"
          and type(o.Position) == "table") then return nil end
  local h = tonumber(o.Heading) or 0
  local dx, dy, dz = c.p.x - o.Position.x, c.p.y - o.Position.y, c.p.z - o.Position.z
  local fx, fz = math.cos(h), math.sin(h)
  return dx * fx + dz * fz, dy, -dx * fz + dz * fx, math.sqrt(dx * dx + dy * dy + dz * dz)
end

local function rel_text()
  local f, u, r, d = cam_from_vehicle()
  if not f then return "camera unreadable" end
  return string.format("camera %.1f m ahead, %.1f m up, %.1f m right of it (%.0f m)", f, u, r, d)
end

-- The world object nearest the camera's line of sight: what F7 is showing (Run 67: in the campaign
-- F7 orbited one thing 1.5 km out near the airbase reference point, never the Humvee).
local function target()
  local get, list_fn = export_fn("LoGetCameraPosition"), export_fn("LoGetWorldObjects")
  if not (get and list_fn) then return nil, "target unreadable" end
  local okc, c = pcall(get)
  local oko, objs = pcall(list_fn)
  if not (okc and type(c) == "table" and type(c.p) == "table" and type(c.x) == "table"
          and oko and type(objs) == "table") then return nil, "target unreadable" end
  local best, best_off, best_along
  for id, o in pairs(objs) do
    local p = type(o) == "table" and o.Position
    if type(p) == "table" then
      local dx, dy, dz = p.x - c.p.x, p.y - c.p.y, p.z - c.p.z
      local along = dx * c.x.x + dy * c.x.y + dz * c.x.z
      if along > 0 then
        local off = math.sqrt(math.max(0, dx * dx + dy * dy + dz * dz - along * along))
        if not best_off or off < best_off then best, best_off, best_along = { id, o }, off, along end
      end
    end
  end
  if not best then return nil, "nothing ahead of the camera" end
  local o = best[2]
  return best[1], string.format("looking at %s (%s, id %s, group %s) %.0f m out, %.0f m off the line of sight",
                       tostring(o.UnitName), tostring(o.Name), tostring(best[1]), tostring(o.GroupName),
                       best_along, best_off)
end

local function looking_at()
  local _, text = target()
  return text
end

local function at_seat()
  local f, u, r = cam_from_vehicle()
  local e = ride.eye
  return f and math.abs(f - e[1]) < INSIDE_M and math.abs(u - e[3]) < INSIDE_M and math.abs(r - e[2]) < INSIDE_M
end

-- Switch to F4 (camera mounted on object) as if the key were pressed: the command's number from
-- DCS's input tables. Used when the camera request isn't there.
-- Press a view key as if on the keyboard: the command's number from DCS's input tables.
local function press(command, label)
  local set = export_fn("LoSetCommand")
  if not set then return "no LoSetCommand" end
  local ok, Input = pcall(require, "Input")
  if not ok or type(Input) ~= "table" or type(Input.getEnvTable) ~= "function" then return "no Input module" end
  local ok2, env = pcall(Input.getEnvTable)
  local id = ok2 and type(env) == "table" and type(env.Actions) == "table" and env.Actions[command]
  if not id then return "no " .. command end
  local ok3, err = pcall(set, id)
  return ok3 and ("pressed " .. label .. " (command " .. tostring(id) .. ")") or ("LoSetCommand: " .. tostring(err))
end

local function press_f4() return press("iCommandViewRear", "F4") end

-- ---- Version 22: make the Humvee the object DCS is watching (Run 29, fourth try) ----
-- F4 is the camera mounted on the object being watched, and the script could move it but not
-- change the object (the bottom-left label kept the aircraft; looking around tumbled with it).
-- F7 (ground unit view) watches a ground unit, so: press F7 until the camera is near the Humvee
-- (each press cycles to the next one), then F4 to mount the camera on it. Then put the camera at
-- the seat once and watch: if DCS keeps it there as the Humvee drives, DCS follows it and the
-- player looks around as usual ("mounted at the seat"); if not, the script places it every frame,
-- keeping DCS's view direction, which now belongs to the Humvee ("placing, mounted").
local FOCUS_PRESSES = 40   -- F7 this many times at most (Run 47: with the base's units spawned while the
                           -- player waited, 8 presses never reached the Humvee)
local FOCUS_M = 80         -- the camera this close to the Humvee after F7: it's watching it
local WATCH_S = 2.0        -- after putting the camera at the seat once, watch this long

-- Version 26: F7 cycles friendly units only, newest first (DCS's "View friends mode" and "Objects
-- switching direction reverse", LCtrl+PageUp), so the Humvee, spawned last, comes up at once
-- however many units the base has; both are put back once it's found (or not).
local function cycle_newest_friends()
  return press("iCommandViewFriends", "friends only") .. "; " .. press("iCommandViewSwitchReverse", "cycle reversed")
end

local function cycle_normal()
  return press("iCommandViewSwitchForward", "cycle forward") .. "; " .. press("iCommandViewAll", "all units")
end

restore_cycle = cycle_normal
-- F1, if a ride back stops with its player still in the jet.
HOME.cockpit = function() ride_event(press("iCommandViewCockpit", "F1")) end

-- Version 27 (Run 66): once the player has watched a unit picked on the F10 map (or come back to
-- spectators from a jet), F7 stops moving the camera: every press leaves it where it was (or, Run 65,
-- hops round the same few places). Then a view key gets it out of that state, F11 (free camera),
-- F2 or F3 in turn, each followed by F7 again, so the ride still ends in DCS's own camera on the
-- Humvee (look around as usual). Placing the camera is the last resort.
local F7_STILL = 2         -- this many F7 presses in a row without the camera moving: stuck
local F7_PER_TRY = 10      -- F7 presses before the next view key
-- Version 28 (Run 66c): back in spectators from a jet, the player's own F7 reached a Humvee while
-- the script's didn't, F11, F2 and F3 or not: the difference is "friends only", which then seems
-- to match nothing. So first all units (still newest first), then the view keys with it.
-- Version 30 (Run 67): with the base's garrison spawned just before the Humvee, the first F7 (friends,
-- newest first) landed on the garrison's last soldier, the unit just below the Humvee, and went on
-- down through all 44. So newest first gets one press; then all units *forward*, a step up from
-- there to the Humvee; then all units newest first (Run 66); then the view keys.
-- Each entry: view key (or nil), label, cycle direction.
local F7_FIRST_TRY = 1     -- presses for the first, newest-first try: it gets there at once or not at all
local F7_RESETS = { { nil, "all units, forward", "iCommandViewSwitchForward" },
                    { nil, "all units" }, { "iCommandViewFree", "F11" }, { "iCommandViewAir", "F2" },
                    { "iCommandViewTower", "F3" } }

local function cycle_newest_all()
  return press("iCommandViewAll", "all units") .. "; " .. press("iCommandViewSwitchReverse", "cycle reversed")
end

local function cycle_for(key)
  if key[3] then return press("iCommandViewAll", "all units") .. "; " .. press(key[3], "cycle forward") end
  return cycle_newest_all()
end

local function cam_pos()
  local get = export_fn("LoGetCameraPosition")
  local ok, c = pcall(get or error)
  if ok and type(c) == "table" and type(c.p) == "table" then return c.p end
  return nil
end

-- Version 49 (home test, 2026-12-28): getting out of a jet leaves the camera at its stand, near the
-- Humvee, till DCS moves it to some other unit a few seconds later. So near alone isn't watching it:
-- on the ride back F7 waits for that move, must have moved the camera itself, and is pressed again
-- if DCS takes the view away just after.
local function focus_start(why)
  ride.focus = { stage = "f7", at = now_s(), presses = 1, total = 1, try = 0, still = 0, last = cam_pos() }
  ride_event("focus: " .. why .. "; " .. cycle_newest_friends() .. "; " .. press("iCommandViewGround", "F7"))
end

local function focus_fail(why)
  ride.focus = nil
  ride_event("focus: " .. why .. "; " .. cycle_normal() .. "; placing the camera instead; " .. press_f4())
end

-- The seat camera with the vehicle's whole attitude, not just its heading (Run 29, fifth try: placed
-- once on a slope, the view stayed tilted, since DCS then keeps it fixed to the vehicle). Axes: x
-- forward, y up, z right; pitch nose up, bank right side down (both radians, as LoGetObjectById).
local function seat_cam()
  local x, y, z, h, _, p, b = vehicle_now()
  if not x then return nil end
  p, b = p or 0, b or 0
  local ch, sh, cp, sp, cb, sb = math.cos(h), math.sin(h), math.cos(p), math.sin(p), math.cos(b), math.sin(b)
  local f = v3(cp * ch, sp, cp * sh)
  local r0, u0 = v3(-sh, 0, ch), v3(-sp * ch, cp, -sp * sh)
  local r = v3(r0.x * cb - u0.x * sb, r0.y * cb - u0.y * sb, r0.z * cb - u0.z * sb)
  local u = v3(u0.x * cb + r0.x * sb, u0.y * cb + r0.y * sb, u0.z * cb + r0.z * sb)
  local e = ride.eye
  ride.seat_attitude = string.format("heading %.1f, pitch %.1f, bank %.1f deg", math.deg(h) % 360, math.deg(p), math.deg(b))
  return { x = f, y = u, z = r, p = v3(x + f.x * e[1] + u.x * e[3] + r.x * e[2], y + f.y * e[1] + u.y * e[3] + r.y * e[2],
                                       z + f.z * e[1] + u.z * e[3] + r.z * e[2]) }
end

-- The ride back: DCS moved the view off the Humvee just after F7 found it. F7 again, a few times.
function HOME.taken_away()
  local _, _, _, d = cam_from_vehicle()
  if not (ride.home and d and d > 200 and (ride.again or 0) < HOME.again) then return false end
  ride.again = (ride.again or 0) + 1
  focus_start("DCS took the view away (" .. rel_text() .. "): once more")
  return true
end

local function focus_frame()
  local f, t = ride.focus, now_s()
  if t < f.at + SETTLE_S then return end
  if f.stage == "f7" then
    local _, _, _, d = cam_from_vehicle()
    local on = target()
    local there = (d and d <= FOCUS_M) or (on ~= nil and ride.obj ~= nil and tostring(on) == tostring(ride.obj))
    if ride.home then
      local p = cam_pos()
      there = d and d <= HOME.near_m and p and f.last
              and math.abs(p.x - f.last.x) + math.abs(p.y - f.last.y) + math.abs(p.z - f.last.z) > 1
    end
    if there then
      f.stage, f.at = "f4", t
      ride_event(string.format("focus: watching the Humvee after %d F7%s (%.0f m); %s; %s", f.presses,
                               f.try > 0 and (" after " .. F7_RESETS[f.try][2]) or "", d or -1, cycle_normal(), press_f4()))
    else
      local p = cam_pos()
      local moved = not (p and f.last) or math.abs(p.x - f.last.x) + math.abs(p.y - f.last.y)
                                           + math.abs(p.z - f.last.z) > 1
      f.still, f.last = moved and 0 or f.still + 1, p
      if f.still >= F7_STILL or f.presses >= (f.try == 0 and F7_FIRST_TRY or F7_PER_TRY) then
        local why = f.still >= F7_STILL and string.format("F7 isn't moving the camera (%s, %s)", rel_text(), looking_at())
                    or string.format("F7 didn't reach the Humvee in %d presses (%s, %s)", f.presses, rel_text(), looking_at())
        f.try = f.try + 1
        local key = F7_RESETS[f.try]
        if not key or f.total >= FOCUS_PRESSES then
          return focus_fail(why .. string.format("; %d view keys tried", f.try - 1))
        end
        f.presses, f.total, f.still, f.at = 1, f.total + 1, 0, t
        ride_event("focus: " .. why .. "; " .. (key[1] and (press(key[1], key[2]) .. "; ") or "")
                   .. cycle_for(key) .. "; " .. press("iCommandViewGround", "F7"))
      else
        f.presses, f.total, f.at = f.presses + 1, f.total + 1, t
        ride_event("focus: F7 landed " .. rel_text() .. ", " .. looking_at() .. "; " .. press("iCommandViewGround", "F7"))
      end
    end
  elseif f.stage == "f4" then
    if HOME.taken_away() then return end
    ride_event("focus: F4 on the Humvee: " .. rel_text())
    if ride.view == "chase" then   -- DCS's own camera on the Humvee: leave it to DCS
      f.stage, f.next_report = "dcs", t + ride.report_s
      ride_event("focus: chase view: DCS's F4 camera on the Humvee, look around as usual")
      return
    end
    local set = export_fn("LoSetCameraPosition")
    local cam = seat_cam()
    if not (set and cam and pcall(set, cam)) then return focus_fail("couldn't place the camera at the seat") end
    f.stage, f.at, f.placed, f.next_check = "watch", t - SETTLE_S, t, t   -- checks at 0.5, 1, 1.5, 2 s
    ride_event("focus: placed at the seat, the Humvee at " .. tostring(ride.seat_attitude))
  elseif f.stage == "watch" then
    if t < f.next_check + SETTLE_S then return end
    f.next_check = t
    ride_event(string.format("focus: %.1f s after placing it once: %s", t - f.placed, rel_text()))
    if HOME.taken_away() then return end
    if not at_seat() then
      f.stage = "placing"
      ride.look_on, ride.look_raw = ride.want_look, true
      ride.state, ride.next_try = "waiting", 0
      ride_event("focus: DCS doesn't keep it at the seat; placing it every frame, mounted on the Humvee"
                 .. (ride.look_on and ", your view direction kept" or ", view fixed ahead"))
    elseif now_s() >= f.placed + WATCH_S then
      f.stage, f.next_report = "dcs", now_s() + ride.report_s
      ride_event("focus: mounted at the seat: DCS follows the Humvee, look around as usual")
    end
  elseif f.stage == "dcs" and t >= f.next_report then
    f.next_report = t + ride.report_s
    local _, _, _, d = cam_from_vehicle()
    if d and d > 200 and not f.away then
      f.away = true
      ride_event("focus: the view is elsewhere now (" .. rel_text() .. ")")
      if t - f.placed < HOME.again_s and HOME.taken_away() then return end
    end
    ride_event("focus, DCS's camera: " .. rel_text())
  end
end

-- The ride back: F7 once DCS has moved the camera from the jet's stand (or hasn't, in a while).
function HOME.start()
  local p, a = cam_pos(), ride.cam_at
  local jumped = p and a and math.sqrt((p.x - a.x) ^ 2 + (p.z - a.z) ^ 2) > HOME.jumped_m
  if jumped and not ride.jumped_at then ride.jumped_at = now_s() end
  local waited = now_s() - ride.started
  if waited < (ride.in_jet and SETTLE_S or HOME.wait_s) and not (ride.jumped_at and now_s() - ride.jumped_at >= SETTLE_S) then return end
  ride.want_native = false
  if ride.in_jet then return focus_start("from the cockpit") end
  focus_start(string.format("out of the jet %.1f s, %s", waited, jumped and "DCS moved the view" or "the view's still at the stand"))
end

local function native_start()
  if ride.home and ride.view == "seat" then return HOME.start() end
  local ok, err = force_camera("CameraObject", ride.obj, nil)
  if not ok then
    ride.want_native = false
    focus_start("native: " .. err)
    return
  end
  ride.native = { stage = "outside", at = now_s(), next_report = now_s() + SETTLE_S }
  ride_event("native: asked for DCS's object camera on the vehicle" .. (ride.request_note and (" (" .. ride.request_note .. ")") or ""))
end

local function native_frame()
  local n, t = ride.native, now_s()
  if n.stage == "outside" then
    if t >= n.next_report then
      n.next_report = math.huge
      local f, u, r, d = cam_from_vehicle()
      ride_event("native, outside: " .. rel_text())
      if d and d <= 200 then ride_event("native: the view came to the vehicle") end
      if not d or d > 200 then   -- LoForceCamera took the request but the view didn't come
        ride.native, ride.want_native = nil, false
        focus_start("native: the view didn't go to the vehicle")
        return
      end
    end
    if t >= n.at + OUTSIDE_S and ride.view == "chase" then   -- chase: DCS's camera stays outside
      n.stage, n.next_report = "outside only", t + ride.report_s
      ride_event("native: staying outside (chase view)")
    elseif t >= n.at + OUTSIDE_S then
      local e = ride.eye   -- the object's own axes: x forward, y up, z right
      local ok, err = force_camera("CameraObject", ride.obj, { x = v3(1, 0, 0), y = v3(0, 1, 0), z = v3(0, 0, 1),
                                                               p = v3(e[1], e[3], e[2]) })
      n.stage, n.at, n.how = "inside, local", t, "vehicle axes"
      ride_event(ok and "native: asked for the seat (position in the vehicle's axes)" or ("native: seat failed: " .. err))
    end
  elseif n.stage == "inside, local" or n.stage == "inside, world" then
    if t < n.at + SETTLE_S then return end
    if at_seat() then
      n.stage, n.next_report, n.seated = "inside", t + ride.report_s, t
      ride_event("native: in the seat (" .. n.how .. "): " .. rel_text())
    elseif n.stage == "inside, local" then
      local x, y, z, h = vehicle_now()
      ride_event("native: not at the seat with the vehicle's axes: " .. rel_text() .. "; trying the world position")
      if x then
        local look = ride.look_on
        ride.look_on = false
        local cam = camera_for(x, y, z, h)
        ride.look_on = look
        force_camera("CameraObject", ride.obj, cam)
      end
      n.stage, n.at, n.how = "inside, world", t, "world position"
    else
      n.stage = "outside only"
      ride_event("native: not at the seat with the world position either: " .. rel_text()
                 .. "; staying outside (DCS's camera, look around as usual)")
      force_camera("CameraObject", ride.obj, nil)
      n.next_report = t + ride.report_s
    end
  elseif t >= n.next_report then
    n.next_report = t + ride.report_s
    local f, u, r, d = cam_from_vehicle()
    if n.stage == "inside" and f and not at_seat() and not n.left then
      n.left = true   -- moved off the seat: the vehicle drove on without it, or the player moved it
      ride_event("native: the camera left the seat: " .. rel_text())
    end
    if d and d > 200 and not n.away then
      n.away = true
      ride_event("native: the view is elsewhere now (" .. rel_text() .. ")")
    end
    ride_event("native, " .. n.stage .. ": " .. rel_text())
  end
end

-- Every frame while riding: DCS's own camera if it has one for us, else the script places it.
local function ride_tick()
  if not ride then return end
  if ride.want_native and not ride.native then
    look_for_object()
    if ride.obj then
      native_start()
    elseif now_s() - ride.started > 3 then
      ride.want_native = false
      ride_event("native: the vehicle isn't in this PC's world objects; placing the camera instead; " .. press_f4())
    end
    if ride.want_native then return end
  end
  if ride.native then
    native_frame()
    return
  end
  if ride.focus and ride.focus.stage ~= "placing" then
    focus_frame()
    return
  end
  ride_frame()
end

-- Run 29: in the view that follows a spectated aircraft DCS puts the camera back every frame; in
-- F4 the camera stayed where it was put; and DCS crashed (access violation, from Lua) on F5 mid-ride.
-- So the script only tries to place the camera once a second until it holds ("waiting"), then
-- every frame ("holding"); the moment DCS moves it (the view changed) it lets go and makes no more
-- camera calls this ride ("let go": -ride again to retry).
local TRY_S = 1.0      -- while waiting, one try this often (ride_frame is declared above)
local HOLD_M = 2.0     -- the camera read back this close to where it was put: it held
local LET_GO_M = 25.0  -- holding, DCS moved it this far: the view changed (Run 29: it nudges it 3 to 4 m)
ride_frame = function()
  if not ride or ride.state == "let go" then return end
  local set_fn, get_fn = export_fn("LoSetCameraPosition"), export_fn("LoGetCameraPosition")
  if not (set_fn and get_fn) then
    ride.state = "let go"
    ride_event("let go: no LoSetCameraPosition/LoGetCameraPosition here")
    return
  end
  -- Did the camera stay where we put it last frame?
  if ride.put then
    local ok, c = pcall(get_fn)
    local d = math.huge
    if ok and type(c) == "table" and type(c.p) == "table" then
      d = math.sqrt((c.p.x - ride.put.x) ^ 2 + (c.p.y - ride.put.y) ^ 2 + (c.p.z - ride.put.z) ^ 2)
    end
    ride.put = nil
    if d < HOLD_M then
      ride.held = ride.held + 1
      if type(c.x) == "table" and type(c.y) == "table" and type(c.z) == "table" then
        ride.look = { x = c.x, y = c.y, z = c.z, h = ride.cam_h or 0 }
      end
      if ride.state == "waiting" then
        ride.state = "holding"
        ride_event(string.format("holding: the camera is in the Humvee (after %d tries, %.0f s)", ride.tries,
          now_s() - ride.started))
      end
    else
      ride.moved = ride.moved + 1
      ride.last_off = d
      if ride.state == "holding" and d >= LET_GO_M then
        ride.state = "let go"
        ride_event(string.format("let go: the view changed (camera %.0f m from where it was put) after %d frames held",
          d, ride.held))
        return
      end
    end
  end
  look_for_object()
  local x, y, z, h, src = vehicle_now()
  if not x then return end
  ride.frames = ride.frames + 1
  if src ~= ride.src then ride.src = src; ride_event("following from " .. src) end
  if ride.state == "holding" or now_s() >= ride.next_try then
    if ride.state == "waiting" then ride.next_try, ride.tries = now_s() + TRY_S, ride.tries + 1 end
    local cam = camera_for(x, y, z, h)
    local ok, err = pcall(set_fn, cam)
    if ok then ride.put = cam.p else
      ride.failed = ride.failed + 1
      if not ride.err then ride.err = tostring(err); ride_event("LoSetCameraPosition failed: " .. ride.err) end
    end
  end
  if now_s() >= ride.next_report then
    ride.next_report = now_s() + ride.report_s
    ride_event(string.format("%s, %s view, from %s: %d frames, %d tries, held %d, moved by DCS %d%s, set failed %d; at x %.0f z %.0f hdg %.0f",
      ride.state, ride.view, src, ride.frames, ride.tries, ride.held, ride.moved,
      ride.last_off and string.format(" (last %.0f m off)", ride.last_off) or "", ride.failed, x, z, math.deg(h) % 360))
  end
end

function RPC.method.campaignRide(sender_id, spec)
  if not from_server(sender_id) then return end
  spec = type(spec) == "table" and spec or {}
  local function nums(t, d)
    local out = {}
    for i = 1, #d do out[i] = tonumber(type(t) == "table" and t[i]) or d[i] end
    return out
  end
  ride = { unit = tostring(spec.unit or ""), view = spec.view == "chase" and "chase" or "seat",
           eye = nums(spec.eye, { 0.2, 0.45, 1.55 }), look_on = spec.look == true and spec.native == false,
           home = spec.home == true,   -- version 48: back from the jet to the briefing room
           in_jet = spec.in_jet == true,   -- version 49: only the view rides, its player keeps the jet's slot
           want_look = spec.look ~= false, want_native = spec.native ~= false, chase = nums(spec.chase, { 12, 5 }),
           report_s = tonumber(spec.report_s) or 2, started = now_s(), next_find = 0, next_report = now_s() + 1,
           found = false,   -- not looked yet: the first look is always reported
           state = "waiting", next_try = 0, tries = 0,
           frames = 0, held = 0, moved = 0, failed = 0 }
  auto_open, auto_pending = nil, false
  pcall(close_map)
  local cam = "n/a"
  local get_fn = export_fn("LoGetCameraPosition")
  if get_fn then
    local ok, c = pcall(get_fn)
    ride.cam_at = ok and type(c) == "table" and type(c.p) == "table" and { x = c.p.x, y = c.p.y, z = c.p.z } or nil
    cam = ride.cam_at
          and string.format("x %.0f y %.0f z %.0f", c.p.x, c.p.y, c.p.z) or ("unreadable: " .. tostring(c))
  end
  ride_event(string.format("started, %s view; Export %s; object export %s, ownship export %s; camera request %s; camera was %s",
    ride.view, type(Export), allowed("LoIsObjectExportAllowed"), allowed("LoIsOwnshipExportAllowed"),
    (export_fn("LoForceCamera") and export_fn("LoCreateCameraRequest")) and "available" or "n/a", cam))
  log_info("ride started: " .. ride.unit)
end

-- p = { x, y (the mission's: north, east), alt, hdg (degrees, true), spd (m/s) }
function RPC.method.campaignRidePos(sender_id, p)
  if not from_server(sender_id) or not ride or type(p) ~= "table" then return end
  local x, z = tonumber(p.x), tonumber(p.y)
  if not (x and z) then return end
  ride.last = { x = x, z = z, alt = tonumber(p.alt) or 0, hdg = math.rad(tonumber(p.hdg) or 0),
                spd = tonumber(p.spd) or 0, at = now_s() }
end

-- Move the seat camera during the ride (version 24: tuning it to the passenger figure's head):
-- eye = { fwd, right, up } (metres). With DCS's camera on the vehicle, the camera is placed once more
-- at the new seat (DCS keeps it there); while the script places it, it uses the new seat next frame.
function RPC.method.campaignRideEye(sender_id, eye)
  if not from_server(sender_id) or not ride or type(eye) ~= "table" then return end
  for i = 1, 3 do ride.eye[i] = tonumber(eye[i]) or ride.eye[i] end
  local f = ride.focus
  if f and f.stage == "dcs" and ride.view == "seat" then
    local set, cam = export_fn("LoSetCameraPosition"), seat_cam()
    if set and cam then pcall(set, cam) end
  end
  ride_event(string.format("eye now %.2f forward, %.2f right, %.2f up", ride.eye[1], ride.eye[2], ride.eye[3]))
end

-- A ride to the jet is coming (the server says so when this player connects with a seat in a flight
-- whose Fly is open): the map doesn't open by itself until it starts or `s` seconds pass.
local ride_soon_until = nil
local held_open = false      -- the map would have opened by itself, but a ride was coming
local auto_opened_at = nil   -- os.clock() when the map last opened by itself (auto_open_map)
local AUTO_CLOSE_S = 10      -- campaignRideSoon this soon after: shut it again (Run 48: it came 0.4 s late)

function RPC.method.campaignRideSoon(sender_id, s)
  if not from_server(sender_id) then return end
  s = tonumber(s) or 0
  ride_soon_until = s > 0 and (os.clock() + s) or nil
  log_info("ride: " .. (s > 0 and string.format("one is coming (%.0f s): the map stays shut", s) or "none coming"))
  -- None after all (version 33: its flight went to the AI): the opening it held back happens now.
  if s <= 0 and held_open and not ride then
    held_open = false
    local slot = tostring(net.get_player_info(net.get_my_player_id(), "slot") or "")
    if slot == "" or slot == "0" then auto_open = os.clock() end
  end
  -- It can come just after the map opened by itself (the server knows the jets only once the
  -- mission is loaded): shut it again. A map the player opened stays.
  if s > 0 and auto_opened_at and os.clock() - auto_opened_at < AUTO_CLOSE_S and map_window
     and map_window:getVisible() then
    hide_map()
    log_info("map: shut again, a ride is coming")
  end
end

function RPC.method.campaignRideStop(sender_id, why)
  if not from_server(sender_id) then return end
  stop_ride(tostring(why or "server"))
end

local darkroom   -- item 50's target photos (below)
local debrief_failed, debrief_check, debrief_at = false, 0, nil

-- Is this slot ("4", or "4_1" for a seat) the briefing room's (item 41)?
HOME.room_s = 2.0
function HOME.in_room(slot)
  local ok, list = pcall(Sim.getAvailableSlots, "blue")
  for _, s in pairs(ok and type(list) == "table" and list or {}) do
    if type(s) == "table" and s.type == "VNAO_Ready_Room" and tostring(s.unitId) == slot:match("^[^_]+") then return true end
  end
  return false
end

-- Two pencil circles (tools/pencil_circles.py), as PNG files DCS can show: written to Saved Games/DCS/Temp once a session.
HOME.CIRCLES = {
  "iVBORw0KGgoAAAANSUhEUgAAAKAAAAAwCAYAAACWqXFuAAAFH0lEQVR42u2dK5DbSBCG//WZLBTdqiNDAxV0FSh60HTDQhOWwIQlMMey9ODShaaGooZDA4" ..
  "cuDNieStefljyyLVuyu6tUXj3K1mo+9WOmp+fm9et/4AIAqIxjwbgm7dgHHQOASPvJH/eLLK8IrEq2oI4FOp7hqOjvJOeTOp73k/oOqGMa0GTAmQjQKNdE" ..
  "dS5eOrDLC4KMAQsEmAUK6BhDx5qxMgCqjO9gaGoD6q5rrb8zxFEBmghWB/BEEgiy2gDJAsoyl7FD22mtFTs0l3U838saQEv3XHXs830n0tDoeTkYxPzZzg" ..
  "XM5czAe9fReLHHv9INGgmySI0ajcbtkiEN3Ba6CUHtB4I1KNMPuq42XqBIWnOSUC5nYlrzQw4951kLWGZqqj5VKgC1MoCsyM3Q1zbGy5e1o4bSATQenIZO" ..
  "awOGqTV8o3ih/nofpOwDa9fEApaDn1aBeVK5OXM3TKU0W622aDwk3rwro+z5authQajdjfbUMJ4DwJqgCwZMazIVDttxXZqaoGQzn5/5WrY4dwAbgo4jOf" ..
  "3mJQfu5MGdtj6WX90CeBwjkBkTwCDgrZTq18GBfrscuGl1cTXKF0dPu00SwCDQrSg6i2O+SS6jKZCaIu2sSB6kLeNUAKwFOu1bZOjWcrMO3bzNdNaMII24" ..
  "N4jHAJA1Hgi8tbffRYl2q3T32KNoxZMC+I5MbTz0jXCZjWSLp33FFsCnIW3/193d3/tqva8A7uXHnwE8Afgin25qL19+qu6yHDW/EiBjKYT7ANgA+CE/lg" ..
  "BsAXwT9evgXSeIT/J5J9ubUgiHAtiI5ssq90lU7tbb4eplC2CjIKzlc3MsABsAHwHcisn9TzTfsz97FxUZP6nRFm0lDwKwAvBd9QF9kUDDxcWSjbDySrat" ..
  "mOg/ZFH4hR9VZ+Sjd624FMiDClBWXRctBnRC6jFBF5cSc5z7BVcqPWwwgA19oUe6LhiQCd6qPM+9ANTZK60/U5eBsjamEgz2Aa1ZXy4uJdLbF7gYkAru4o" ..
  "IDkmD3BjBS+ryLCwaOGXdqwkWhI5l2hdMuLj1zfmJX78liQCQDlRPm4oLCbKnQlx21GNCpmFSntJtil12yElZiX55g6VDcTwHwDX4PNG88QHHpge+rcNOb" ..
  "HzgkGWErwDVqnC954qlLB3wRwNtdmVJD07HyoHIOrf+l6Xsu1x1wfAbwHi+dz5/GyAfMELYq0+FOtOKtj5RcdbDxWVh4wEu2VBozJT/nfT1ThYNajiXPE7" ..
  "wac/tdLOEawIddCajHAhCqi2ZDdUga0Yy3Yq4dxMsztfcS4d6riUj/79PWx5wXrKdn5htt1fRMN8+Y/YhGnhccpE0fDm3XMSsj1DSTXs8V9sgZs5mQrqde" ..
  "xjmU5oBRlKimIuBJ/RNepmN6mq425vs+jmHFTlUdiyswBUMznq1Iomu5P6pjxVO5TueoDxjonw5UhaklML2P8fgFK/n5p1NCN7UKqcEoxxvowUSjYKVryv" ..
  "JilIHKH7eG9TnLS34zwZWSuKSsVZxcF9iOxvoZ6Qq1WtVThlf72pNyc5YTTeGOHZXw9Qw9XUyxMirjw6icP6fVh3gpCl66IRhrnOjSumlIjRYHEL2jLl0m" ..
  "11qqgM14MBangVFxPtLqR32NV6Jld82jsVZxqul8ovPR8I/jnJf0Wl7IhJe2UIOw9uTlIawFBwNNS6gIwGQsBZbU7+hovzLuvzLcinQta8YtL3xiNDfa+s" ..
  "DVMktNZyrUmMlXy3Tpg8GHD0eWX0z76URYspX8AAAAAElFTkSuQmCC",
  "iVBORw0KGgoAAAANSUhEUgAAAKAAAAAwCAYAAACWqXFuAAAE6UlEQVR42u2dr3LbQBDG125J4dHMlBwNvKBivYL7CA4MdGhZ8ggxLatpoWigaOHRwqWBBb" ..
  "mb2XxdyfprW9Z+M5okmli2pd/t7d3t7a7u7r6RyXQufbZb0CjX83WcXhvS3z6dy9eM4v/wdQx/G4BXBJMTULkEBglIHDx03wChBAlhzdcIAB6Lnyw+DwOA" ..
  "8nwlrhvFT4ZzbACeHzAPoAWAA6GTIHl4kKyA5ZTzrEDqFPA0UL14fRSfmeHzapYyn4/QGGKCluEwAEeSB9C8Ah+D1WOAheGctCgVPOjYYAXjkYfrW3TlaJ" ..
  "UjWEGtMTiwqNJab+AzV+J7yIMNwPawBbBqrqbbcYo/JQFjBRxWrN5Yqkb0QR00OgTcE9GBiMqae7ZRrGIljrMAubqgUbCDGxfgBrt0o6SvFmtAi3PofiYa" ..
  "MHHDfZUNmuA+5qM8pYU8N4D5ZgRxg7QbydCd5NYbFwbZWJKNPIBlZYCxgsHW7AEMRFSIL+5rus4oHOqL8luuFEhpIX0NjOXYz+BUABbKlyThLDPAVhpsZw" ..
  "dyAwM8OcI+jODfTg6gT+AVNfNp0t+Y1MybBhsPhDE/s8FWcQoAc+sJylQC+hVm5eY1/VWI3ky6S8/puZ4VwAK6Wm10VdlzvIrRtnzW2Vc8ENG+a082BoCe" ..
  "iLaiq82tohzTVzBdpDbp2cvnnkE8CYBb0d0y+AXm0y3LIm5h9eW5DQN9AfRE9ATrlpl88+uW6yPuYKHg/hiE655m90XAdyCi74l4g2+5igm4UljGFyX444" ..
  "M+3dx87fImu3TkZbHHBKCBZ8p6TTzciu75tY6RLgDukvV7I6LfCT7z80ya/hDRlwSfS7+XQ7pg6WTuE3xm9UxN2osZkI2YO+wMYHYuOV10b/fW1FLPwh/c" ..
  "9gUw01uJC5pM1DIeMooIbtcVwLz8wmb5TFME5a5bBolWtqJhmkLrDnM8JhONvbV13fICNuI10YBAV66Lflp3WGYxmahHrEA2Yr3mAXPgYTAITdR9yTaIVb" ..
  "NDHwDz6DcvqZhMbeHbCSP2OMQHPKRjVzebbTIBfE/0cTI6Dh0F54s8WVdsahisPgnL59qE6q87ZHu6T7//Mktoov9jBV6EmxbpPUTvcOyFXaJhmN7DagIR" ..
  "PdB7VIxNTtPip1keRFj+W7J4P+g9IobGBJDEXo+8uHyb3sjmCWlx0c9bEQFNRPSXiH52DUwesiekEMGpeaBiKybXb/Fwa2akAdsxxtgVlzcmGYjXO7iQmR" ..
  "I89Ib7Ic97zH3BEsRSHKZ5L6MVSkayaixDM0VmhI1oLZXYqmlWcR4ZZgtI4ZY1iVGZMjdMEKabTpXuy9Srew1i/0aoyWgR55yeDVOyXUR2zoUDF5QoZQne" ..
  "SXz5c+UHlL4FWWq2SasCYMZZzP3Hwsqd3BicO0OqEyAWEH9Y0sfElNZtH/fffEPiT0zIXl2CO7S6sEpJWj5jD1lTCTa7xIVFFnsln7aHVHgEaYwjlG+4GK" ..
  "1mUKrLAYxYfShC66aaJOU8A7icApRXCulg3kVWSjDEOTTO1YxrxTkFToKBjlMqCmn1PZqqDbVNgu6PNCCthJdTynhpWe9ZAY2bQt3JKiVNLm7ogh1A4eGc" ..
  "BCIoVY+wglETkPheXLMRJypluLTSEldVimupteKw6lHVoyBM2zoc1HNnoY30rVqmCoOBcUL9A7OFzaCpZCvaAAAAAElFTkSuQmCC",
}
function HOME.circle(n)
  n = n % #HOME.CIRCLES + 1
  HOME.files = HOME.files or {}
  if HOME.files[n] == nil then
    local ok, path = pcall(function()
      local at, bits, held, out = {}, 0, 0, {}
      local set = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
      for i = 1, #set do at[set:sub(i, i)] = i - 1 end
      for ch in HOME.CIRCLES[n]:gmatch("[%w+/]") do
        bits, held = bits * 64 + at[ch], held + 6
        if held >= 8 then
          held = held - 8
          out[#out + 1] = string.char(math.floor(bits / 2 ^ held))
          bits = bits % 2 ^ held
        end
      end
      lfs.mkdir(lfs.writedir() .. "Temp")
      local file = lfs.writedir() .. "Temp\\campaign_circle" .. n .. ".png"
      local f = assert(io.open(file, "wb"))
      f:write(table.concat(out))
      f:close()
      return file
    end)
    if not ok then log_error("debrief: no pencil circle: " .. tostring(path)) end
    HOME.files[n] = ok and path or false
  end
  return HOME.files[n] or nil
end

debrief = new_debrief({
  static = function(...)
    local s = static(...)
    s.params.zindex = 9
    return s
  end,
  bar = function(x, y, w, h, color, z)
    local s = bar(x, y, w, h, color)
    s.params.zindex = z
    return s
  end,
  pencil = function(x, y, w, h, text, align)
    local b = button(x, y, w, h, text)
    b.params.zindex = 9
    b.skin.states = { released = { [1] = { text = { color = "0x2a251eff", font = FONT, fontSize = 14, horzAlign = { type = align, offset = align == "min" and 14 or 0 } } } } }
    return b
  end,
  -- Under the button's layer, so the button still gets the mouse.
  ring = function(x, y, w, h, n)
    local file = HOME.circle(n)
    if not file then return nil end
    local s = static(x, y, w, h)
    s.params.zindex, s.params.visible = 8, false
    s.skin = { params = { name = "staticSkin" }, states = { released = { [1] = { picture = { file = file, color = "0xffffffff",
      resizeToFill = true, size = { horz = w, vert = h }, horzAlign = { type = "min" }, vertAlign = { type = "min" } } } } } }
    return s
  end,
  top = HEADER,
  spawn = function(children, w, h)
    local sw, sh = screen_size()
    local at = debrief_at or { sw - w - 24, sh - 24 }   -- its left and bottom edges: the bottom right
    at = { at[1], math.max(0, at[2] - h) }
    return require("DialogLoader").spawnWidget("dialog", { type = "Window",
      params = { bounds = { x = at[1], y = at[2], w = w, h = h }, text = "Debrief", enabled = true, draggable = true,
                 hasCursor = true, modal = false, offscreen = false, overlay = false, buddy = false,
                 resizable = false, clipResizeCursor = false, lockFlow = false, layout = {}, zOrder = 100003 },
      skin = { params = { name = "windowSkin", headerHeight = HEADER },
               skins = { header = { skinData = { states = { released = {
                 [1] = { bkg = { center_center = "0x6e4a29ff" }, text = { color = "0xe8d3b0ff" } },
                 [2] = { bkg = { center_center = "0x6e4a29ff" }, text = { color = "0xe8d3b0ff" } } } } } } },
               states = { released = { [1] = { bkg = { center_center = "0x6e4a29ff" } } } } },
      children = children }, {}, "campaign_debrief")
  end,
  kill = function(win)   -- the next one opens where this one was dragged
    pcall(function()
      local x, y, _, h = win:getBounds()
      debrief_at = { x, y + h }
    end)
    win:kill()
  end,
  -- Out of the jet and past the slot screen (the host's game is paused under it), no ride or photos on; or in the
  -- briefing room (version 50), once it's had a moment to come up.
  free = function()
    if os.clock() - debrief_check < 0.5 then return false end
    debrief_check = os.clock()
    if darkroom.active() then return false end
    local slot = tostring(net.get_player_info(net.get_my_player_id(), "slot") or "")
    if ride or Sim.getPause() then HOME.room_at = nil; return false end
    if slot ~= "" and slot ~= "0" then
      if not HOME.in_room(slot) then HOME.room_at = nil; return false end
      HOME.room_at = HOME.room_at or os.clock()
      return os.clock() - HOME.room_at >= HOME.room_s
    end
    HOME.room_at = nil
    return not (ride_soon_until and os.clock() < ride_soon_until)
  end,
  send = function(text) to_server("campaignClick", text) end,
  event = function(text) map_event("map", text) end,
  json = function(t) return net.lua2json(t) end,
})

local callbacks = {}

function callbacks.onPlayerChangeSlot(id)
  if pending_join and id == net.get_my_player_id() then
    pending_join = false
    enter()
  end
end

-- Opening the map by itself (AUTO_OPEN_MAP): when this player's side or slot changes to blue, the
-- map opens once the slot screen has gone. Run 27: the host choosing blue got no
-- onPlayerChangeSlot, only a coalition change, so both are watched here. The host's game is
-- paused while its slot screen is open, so unpaused means it's gone. Only for a blue spectator,
-- never in a jet (Run 28: after Fly, the slot change opened it over the cockpit); getting into
-- an aircraft also cancels an opening that's on its way.
local slot_key, slot_armed, slot_check = nil, false, 0

local function watch_slot()
  if os.clock() - slot_check < 0.5 then return end
  slot_check = os.clock()
  local me = net.get_my_player_id()
  local side = tonumber(net.get_player_info(me, "side")) or 0
  local slot = tostring(net.get_player_info(me, "slot") or "")
  local key = side .. ":" .. slot
  if key ~= slot_key then
    log_info("map: now side " .. key)
    slot_key = key
    local in_jet = slot ~= "" and slot ~= "0"
    slot_armed = side == 2 and not in_jet
    if in_jet then auto_open, auto_pending = nil, false end
  end
  if slot_armed then
    local paused = false
    pcall(function() paused = Sim.getPause() end)
    if not paused then
      slot_armed = false
      auto_open = os.clock() + 1.0
      log_info("map: opens in a moment (blue spectator)")
    end
  end
end

local function auto_open_map()
  if not auto_open or os.clock() < auto_open then return end
  auto_open = nil
  if ride then return end   -- riding to the jet (P22): the camera is the show
  if darkroom.active() then return end  -- the darkroom (item 50): the camera is taking pictures
  if ride_soon_until and os.clock() < ride_soon_until then   -- and it's on its way
    held_open = true
    return
  end
  held_open = false
  if map_window and map_window:getVisible() then return end
  auto_opened_at = os.clock()
  if map_spec then
    toggle_map()
  else
    auto_pending = true   -- the server's first map isn't here yet
  end
end

-- ---------- Item 50: the darkroom (target photos, proof P17 / Run 77) ----------
-- The server loads a darkroom mission (campaign/darkroom.py: the targets in place, at their time on
-- target) on the host's own DCS and sends campaignPhoto(spec). Once the host's slot screen is gone,
-- this puts the free camera (F11) at each shot with Export.LoSetCameraPosition every frame (Run 77:
-- it holds there), waits for it to settle and the terrain to load, presses DCS's "Make Screenshot"
-- (iCommandScreenShot) and finds the new file in Saved Games/DCS/Screenshots. The info bar is
-- turned off for the shots and back on after. Progress goes back as campaignWebEvent("photo", json).
-- spec = { shots = { { name, p = {x, y, z}, x, y, z (the camera's axes: looking, up, right) }, ... },
--          settle_s = 3, first_settle_s = 6, info_bar = true (toggle it off and back) }
-- Export coordinates: x north, y up, z east.
-- One local, its insides in a function of their own: the script's main function is at Lua's
-- limit of 200 locals.
darkroom = (function()
local darkroom = {}
local PHOTO_HOLD_M = 2.0       -- the camera read back this close to where it was put: it held
local PHOTO_FILE_S = 8.0       -- after the screenshot key, look for the new file this long
local PHOTO_VIEW_S = 120.0     -- the slot screen still up after this long: give up
local PHOTO_SHOT_S = 30.0      -- a camera that doesn't hold in this long: skip the shot
local photo = nil

local function photo_event(t) to_server("campaignWebEvent", "photo", net.lua2json(t)) end

local function photo_press(command)
  local set = export_fn("LoSetCommand")
  if not set then return "no LoSetCommand" end
  local ok, Input = pcall(require, "Input")
  local env = ok and type(Input) == "table" and type(Input.getEnvTable) == "function" and Input.getEnvTable()
  local id = type(env) == "table" and type(env.Actions) == "table" and env.Actions[command]
  if not id then return "no " .. command end
  local ok2, err = pcall(set, id)
  return ok2 and command or ("LoSetCommand: " .. tostring(err))
end

local function photo_files()
  for _, d in ipairs({ "Screenshots", "ScreenShots" }) do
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

local function photo_paused()
  local paused = false
  pcall(function() paused = Sim.getPause() end)
  return paused
end

local function photo_finish(why)
  if photo.info_off then photo_press("iCommandInfoOnOff") end
  photo_event({ step = "done", why = why, taken = photo.taken, shots = #photo.shots })
  log_info("photo: done (" .. why .. ")")
  photo = nil
end

local function photo_start_shot()
  photo.stage, photo.held_since, photo.give_up = "place", nil, os.clock() + PHOTO_SHOT_S
end

local function photo_tick()
  local set, get = export_fn("LoSetCameraPosition"), export_fn("LoGetCameraPosition")
  if not (set and get) then return photo_finish("no LoSetCameraPosition here") end
  if photo.stage == "view" then
    -- The host's game is paused while its slot screen is up (see watch_slot): wait for it to go.
    if not photo_paused() then
      photo.view = photo.view or os.clock()
      if os.clock() - photo.view < 1.0 then return end   -- let the view come up
      photo_event({ step = "view", after_s = os.clock() - photo.started, tried = photo.tried })
      photo_press("iCommandViewFree")
      photo_press("iCommandViewAngleDefault")   -- Run 77: 80 degrees across after this
      if photo.want_info_off then photo.info_off = photo_press("iCommandInfoOnOff") == "iCommandInfoOnOff" end
      pcall(close_map)
      return photo_start_shot()
    end
    photo.view = nil
    if not photo.tried and os.clock() - photo.started > 3 then
      -- Out of the slot screen as a spectator, as Fly does for a slot (enter()); may not be enough
      -- for the stock dialog: then the server asks the host to pick Spectators.
      photo.tried = true
      pcall(function() net.force_player_slot(net.get_my_player_id(), 0, "") end)
      pcall(function() Sim.setViewPause(false) end)
      pcall(function() Sim.setPause(false) end)
      photo_event({ step = "waiting", why = "the slot screen is up" })
    end
    if os.clock() - photo.started > PHOTO_VIEW_S then return photo_finish("the slot screen never went") end
    return
  end
  local s = photo.shots[photo.i]
  local okc, c = pcall(get)
  c = okc and type(c) == "table" and type(c.p) == "table" and c or nil
  local d = c and math.sqrt((c.p.x - s.p.x) ^ 2 + (c.p.y - s.p.y) ^ 2 + (c.p.z - s.p.z) ^ 2) or math.huge
  pcall(set, { p = s.p, x = s.x, y = s.y, z = s.z })
  if photo.stage == "place" then
    if d < PHOTO_HOLD_M then
      photo.held_since = photo.held_since or os.clock()
      local settle = photo.i == 1 and photo.first_settle_s or photo.settle_s
      if os.clock() - photo.held_since >= settle then
        photo.dir, photo.before = photo_files()
        photo.pressed = photo_press("iCommandScreenShot")
        photo.stage, photo.give_up, photo.cam = "snap", os.clock() + PHOTO_FILE_S, c
      end
    else
      photo.held_since = nil
      if os.clock() > photo.give_up then
        photo_event({ step = "failed", i = photo.i, name = s.name, why = "the camera never held" })
        photo.stage = "next"
      end
    end
  elseif photo.stage == "snap" then
    local dir, files = photo_files()
    local new = nil
    for f in pairs(files) do if not photo.before[f] then new = f end end
    if new or os.clock() > photo.give_up then
      if new then photo.taken = photo.taken + 1 end
      photo_event({ step = new and "taken" or "failed", i = photo.i, name = s.name, file = new, dir = dir,
                    cam = photo.cam, why = (not new) and ("no new screenshot (" .. tostring(photo.pressed) .. ")") or nil })
      photo.stage = "next"
    end
  end
  if photo.stage == "next" then
    photo.i = photo.i + 1
    if photo.i > #photo.shots then return photo_finish("all shots") end
    photo_start_shot()
  end
end

function RPC.method.campaignPhoto(sender_id, spec)
  if not from_server(sender_id) or not Sim.isServer() then return end   -- the host renders: only it
  spec = type(spec) == "table" and spec or {}
  if type(spec.shots) ~= "table" or #spec.shots == 0 then
    photo_event({ step = "done", why = "no shots", taken = 0, shots = 0 })
    return
  end
  photo = { shots = spec.shots, i = 1, stage = "view", started = os.clock(), taken = 0,
            settle_s = tonumber(spec.settle_s) or 3, first_settle_s = tonumber(spec.first_settle_s) or 6,
            want_info_off = spec.info_bar ~= false }
  auto_open, auto_pending = nil, false
  pcall(close_map)
  photo_event({ step = "start", shots = #photo.shots })
  log_info("photo: " .. #photo.shots .. " shots")
end

function darkroom.active() return photo ~= nil end
function darkroom.tick()
  if not photo then return end
  local ok, err = pcall(photo_tick)
  if not ok then
    pcall(photo_event, { step = "done", why = "error: " .. tostring(err) })
    photo = nil
  end
end
function darkroom.stop()
  if photo then pcall(photo_event, { step = "done", why = "the mission stopped" }) end
  photo = nil
end
return darkroom
end)()

-- The aircraft modules this PC has: its Mods/aircraft folders ("FA-18C,A-10C_2,..."), so the server
-- offers only the flights it can fly (version 31: the host joined an F-16 flight without the F-16).
local function installed_aircraft()
  local base = tostring(lfs.currentdir() or ""):gsub("\\", "/")
  if base ~= "" and base:sub(-1) ~= "/" then base = base .. "/" end
  for _, dir in ipairs({ base .. "Mods/aircraft", base .. "../Mods/aircraft" }) do   -- the install, or its bin
    local names = {}
    local ok = pcall(function()
      for name in lfs.dir(dir) do
        if name ~= "." and name ~= ".." then names[#names + 1] = name end
      end
    end)
    if ok and #names > 0 then
      table.sort(names)
      return table.concat(names, ",")
    end
  end
  return nil   -- not found: the server doesn't limit the flights
end

function callbacks.onMissionLoadEnd()
  pending_join = false
  if Sim.isMultiplayer() then   -- a client, or the host of a server hosted from DCS
    local mods = installed_aircraft()
    log_info("aircraft modules: " .. tostring(mods))
    to_server("campaignClientHello", VERSION, mods)
    local ok, err = pcall(make_hotkey_window)
    if not ok then log_error("hotkeys: " .. tostring(err)) end
  end
end

function callbacks.onSimulationFrame()
  local ok_d, err_d = pcall(debrief.tick)
  if not ok_d and not debrief_failed then
    debrief_failed = true   -- once
    log_error("debrief: " .. tostring(err_d))
  end
  pcall(tick_flights)
  pcall(tick_notices)
  if ride then
    local ok, err = pcall(ride_tick)
    if not ok then
      ride_event("frame error: " .. tostring(err))
      ride = nil
    end
  end
  if AUTO_OPEN_MAP then
    local ok, err = pcall(watch_slot)
    if not ok and slot_check >= 0 then
      log_error("map slot watch: " .. tostring(err))
      slot_check = math.huge   -- once
    end
  end
  darkroom.tick()
  if auto_open then
    local ok, err = pcall(auto_open_map)
    if not ok then log_error("map auto open: " .. tostring(err)) end
  end
end

function callbacks.onSimulationStop()
  ride = nil
  darkroom.stop()
  auto_open, auto_pending = nil, false
  slot_key, slot_armed, slot_check = nil, false, 0
  close_web()
  close_map()
  pcall(debrief.close)   -- the next mission's map brings its form again
  close_traffic()
  if campaign_window then pcall(function() campaign_window:kill() end) end
  if hotkey_window then pcall(function() hotkey_window:kill() end) end
  campaign_window, hotkey_window = nil, nil
end

-- ---------- Item 41: the briefing room ----------
-- The room is the VNAO Ready Room mod, its screen changed by tools/room_install.py to draw what's in two
-- Lua files beside its scripts: campaign_room_static.lua as it loads, campaign_room_live.lua every
-- moment. This writes them from campaignRoom({ live =, static = or nil }): data only, numbers and
-- quoted strings, whatever the server sends. On joining blue it asks for the room instead of the map.
-- In a function of its own for the limit of 200 locals, as the darkroom.
(function()
  local ROOM = "VNAO_Ready_Room"
  local DIR = lfs.writedir() .. "Mods\\aircraft\\" .. ROOM .. "\\Cockpit\\Scripts\\"
  local failed
  local ASK_S = 20      -- the server has this long to put the pilot in the room; then the map opens after all
  local asked = false   -- once a mission

  local function event(text) pcall(to_server, "campaignWebEvent", "room", text) end

  local function lua(v, depth)
    local t = type(v)
    if t == "number" then return v == v and math.abs(v) < 1e9 and string.format("%.5g", v) or "0" end
    if t == "string" then return (string.format("%q", v):gsub("\\\n", "\\n"):gsub("[\r%z]", "")) end
    if t == "boolean" then return tostring(v) end
    if t ~= "table" or depth > 8 then return "nil" end
    local out = {}
    if #v > 0 then
      for i = 1, #v do out[i] = lua(v[i], depth + 1) end
    else
      for k, x in pairs(v) do
        if type(k) == "string" and k:match("^[%a_][%w_]*$") then out[#out + 1] = "[\"" .. k .. "\"]=" .. lua(x, depth + 1) end
      end
    end
    return "{" .. table.concat(out, ",") .. "}"
  end

  local function save(name, global, v)
    local f, err = io.open(DIR .. name, "wb")
    if not f then error(tostring(err)) end
    f:write(global .. " = " .. lua(v, 0) .. "\n")
    f:close()
  end

  function RPC.method.campaignRoom(sender_id, m)
    if not from_server(sender_id) or type(m) ~= "table" then return end
    local ok, err = pcall(function()
      if not lfs.attributes(DIR .. "campaign_room_page.lua") then
        error("the ready room mod isn't set up here (tools/room_install.py)")
      end
      if m.static then save("campaign_room_static.lua", "CAMPAIGN_ROOM_STATIC", m.static) end
      if m.live then save("campaign_room_live.lua", "CAMPAIGN_ROOM_LIVE", m.live) end
    end)
    err = not ok and tostring(err) or nil
    if err and err ~= failed then log_error("room: " .. err); event(err) end   -- once
    failed = err
  end

  -- A click on the room's whiteboard: its Lua leaves the line's key in a file (campaign_room_device.lua).
  -- Passed on and emptied; one left from before this mission is only emptied.
  local CLICK = DIR .. "campaign_room_click.lua"
  local looked, fresh = 0, false
  local function clicks()
    local now = os.clock()
    if now - looked < 0.1 then return end
    looked = now
    local f = io.open(CLICK, "rb")
    if not f then fresh = true; return end
    local s = f:read("*a") or ""
    f:close()
    local key = s:match("^click (%S+) end$")
    if s ~= "" and (key or not fresh) then
      f = io.open(CLICK, "wb")
      if f then f:close() end
    end
    if key and fresh then to_server("campaignClick", "room:" .. key) end
    fresh = true
  end

  -- Is there a room in this mission, with its screen set up on this PC?
  local function room_here()
    if not lfs.attributes(DIR .. "campaign_room_page.lua") then return false end
    for _, side in ipairs({ "blue", 2 }) do
      local ok, list = pcall(Sim.getAvailableSlots, side)
      for _, s in pairs(ok and type(list) == "table" and list or {}) do
        if type(s) == "table" and s.type == ROOM then return true end
      end
    end
    return false
  end

  -- Just joined blue, and the map's about to open by itself: the room instead. If the server doesn't
  -- (Fly's open: the ride comes; it's away; DCS said no), the map opens when the wait's over. Being put
  -- in the room's slot cancels it (watch_slot).
  local function divert()
    if asked or not auto_open or os.clock() < auto_open or ride or darkroom.active() then return end
    asked = true
    if room_here() then
      auto_open = os.clock() + ASK_S
      event("joined")
    end
  end

  local stopped = callbacks.onSimulationStop
  function callbacks.onSimulationStop()
    asked, fresh = false, false
    stopped()
  end

  local frame = callbacks.onSimulationFrame
  function callbacks.onSimulationFrame()
    pcall(divert)   -- before the map gets to open
    pcall(clicks)
    frame()
  end
end)()

Sim.setUserCallbacks(callbacks)
log_info("campaign client script loaded (version " .. VERSION .. ")")

end)

if not ok_load then log_error("campaign client script failed to load: " .. tostring(load_err)) end
