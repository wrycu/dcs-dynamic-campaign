-- The darkroom mission's script (campaign/darkroom.py, backlog item 50): a mission that only holds
-- a target still for the host's camera. Not the campaign bridge, so the campaign server doesn't
-- take it for a campaign mission. The target's vehicles stand still: their AI is off.
local n = 0
for _, side in ipairs({ coalition.side.RED, coalition.side.BLUE }) do
  for _, g in ipairs(coalition.getGroups(side, Group.Category.GROUND) or {}) do
    if string.find(g:getName(), "^DARKROOM ") then
      pcall(function() g:getController():setOnOff(false) end)
      n = n + 1
    end
  end
end
env.info("[darkroom] " .. n .. " target group(s), AI off")
