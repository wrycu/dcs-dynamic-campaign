-- The Hooks' list of players, with what their client scripts said.
local src = io.open("lua/hooks/campaign_hooks.lua"):read("*a")
local list = assert(src:match("(function commands.players%(%).-\nend)\n"))
local hello = assert(src:match("(function RPC.method.campaignClientHello.-\n  end)\n"))
local gone = assert(src:match("(callbacks.onPlayerDisconnect = .-\nend%))\n"))
local env = setmetatable({
  commands = {}, callbacks = {}, RPC = { method = {} }, H = { ucids = {}, hellos = {} }, emit = function() end,
  is_server_itself = function() return false end, is_tracked_player = function() return true end, safe = function(_, f) return f end,
  net = { get_player_list = function() return { 1, 7 } end,
          get_player_info = function(id) return { name = "p" .. id, ucid = "u" .. id, side = 2, slot = "4" .. id } end },
}, { __index = _G })
setfenv(assert(loadstring(list .. "\n" .. hello .. "\n" .. gone)), env)()

env.RPC.method.campaignClientHello(7, 56, "FA-18C")
local out = env.commands.players()
assert(out[1].id == 1 and out[1].script == nil and out[1].modules == nil)
assert(out[2].ucid == "u7" and out[2].slot == "47" and out[2].script == 56 and out[2].modules == "FA-18C")
env.callbacks.onPlayerDisconnect(7, 0)      -- the id may be somebody else's next
assert(env.commands.players()[2].script == nil)
