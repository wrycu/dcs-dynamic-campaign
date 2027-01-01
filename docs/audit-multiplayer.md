# Audit: dedicated servers and more than one player (2026-12-30)

Should the campaign work on a dedicated server, and with more than one player connected? The last dedicated-server tests were Runs 8 and 9
(November 2026). Nearly everything since was only seen in DCS with one player hosting, where calls to the client script skip DCS's network.

**Answer on the day:** not ready for two players, mostly because of the briefing room. The bridge, bubbles and slot gating should still work on
a dedicated server.

**How it was checked:** by reading most of the engine and Lua, and reproducing the main suspicions with scripts against the real classes and a
stand-in for DCS. The reaction, dressing and SkyEye code was only skimmed. **Nothing here was run in DCS**, and neither were the fixes.

Status: **open**, **fixed** (in code, with tests; not seen in DCS yet), **accepted** (stays as it is).

## More than one player

| # | Finding | How sure | Status |
|---|---|---|---|
| M1 | A second player can't enter the briefing room: `BriefingRoom.enter` always asks for its first seat. | Reproduced, if DCS refuses a taken seat | **fixed**, to be seen in DCS: each player gets the next free seat |
| M2 | When the player in the room's seat 1 leaves (Fly does that), DCS puts everybody else in the room among the spectators. | Read in DCS's `multislot.lua` | **fixed**, the way back in seen in DCS (2026-12-31): the server puts them back in, one of them in seat 1. To be seen with two people. Seat 1 held by the dedicated server itself (`lua/devtools/seat_probe.lua`, 2027-01-01): DCS gives it the slot and puts nobody out, but there's no room until it spawns too, and spawning it (`net.spawn_player`) loads the room's cockpit there and crashes DCS within seconds, each time (docs/testing-in-dcs.md has the cause) |
| M3 | Nobody can commit while anyone is flying. | Reproduced | **accepted** (the user, 2026-12-30) |
| M4 | A commit restarted the mission under players in a Humvee. | Reproduced | **fixed**: refused, as for players in jets. Players in the room still go through the restart |
| M5 | A late or reconnecting wingman couldn't press Fly once their lead was airborne, and a Humvee on its way was called off at the lead's take-off. | Reproduced (Fly), read (Humvee) | **fixed** |
| M6 | Two commits within about 15 s wrote the same mission file, perhaps while DCS was loading it. | Reproduced | **fixed**: commits, Fly and the flights' slots wait until the mission has loaded |
| M7 | A flight with an empty seat, or whose player left in the air, never counted as landed. | Reproduced | **fixed** |
| M8 | A dead player could take their slot again: a free jet, whose loss wasn't counted. | Uncounted loss reproduced | **fixed**: a lost jet's seat closes, and so does one that has landed |
| M9 | F10 Status goes to everyone, with bearings from the first player. | Read | **open**, minor |
| M10 | One player's god view puts the true picture on the whole flight's kneeboards. | Read | **open**, minor |
| M11 | GROUND by voice hasn't been tried with several players. | – | **open**, needs DCS |

## Dedicated server

| # | Finding | How sure | Status |
|---|---|---|---|
| D1 | DCS's own folder was fixed to one PC's. Elsewhere, taxi routes and the kneeboard's navaids went missing without a word, and probably the Humvee ride. | Read | **fixed**: `[server] dcs_dir`, the usual Windows places by default, and a warning at the start if the map isn't there |
| D2 | The README put the client script on the server. The engine then took the server for a player who can photograph targets: a strike's commit could wait up to 8 minutes. | Check reproduced | **fixed**: the README leaves it out, and no photos if the server's own player has picked no side |
| D3 | The briefing room had never gone over a real network: 88-99 kB for the screen, the Humvee's position 4 times a second, clicks, debriefs. | Seen 2026-12-31, one remote player: 1-3 kB updates and clicks get through; the map never came ("Waiting for the campaign server"), and nothing said so | **fixed**, confirmed in DCS the same day: big messages go in pieces, and the player goes into the room once their PC has the map. Needs client script 57. The commit, the Humvee out, the jet and the debrief work too; so does the ride back (D8); a slower connection is still to see |
| D4 | An engine started again mid-mission didn't know who was connected: whiteboards stopped until the next mission. | Read | **fixed**: it asks the Hooks, which keep each client script's hello. Needs the new `campaign_hooks.lua` on the server |
| D5 | The Humvee's camera for a remote player falls back on positions the server sends if it blocks `allow_object_export`. | – | **open**, needs DCS |
| D6 | SkyEye needs a graphics card with about 750 MB free on the engine's PC. | Read | **open**: a requirement to know about; the setting is off by default |
| D7 | On a remote player's PC the whiteboard didn't show which tab was open, and little on it could be clicked. DCS's RPC empties any table with a field called `n`, which every clickable item had; the board's script then stopped halfway. | Seen in dcs.log | **fixed** (the field is `at` now), confirmed in DCS. Needs `room_install` again on players' PCs |
| D8 | No Humvee came for the ride back. A dedicated server is a player too (number 1), and the fix for D4 listed it; logged in with the same DCS account as the player, it was taken for them. | Seen in the server's log, 2026-12-31 | **fixed**, confirmed in DCS the same day: the server isn't listed, and an account is one player only |

## Next

1. ~~In DCS, one remote player on a dedicated server~~: done 2026-12-31, all of it works: room, board, commit, ride out, jet, ride back, debrief.
2. **Everyone in the one briefing room, each in a seat of their own** (M1, M2; not a room each: sharing it is the point, the user, 2026-12-31): built.
   Alone, 2026-12-31: put into seat 3, out at once, back in seat 1 about 2.5 s later. With the role "airboss" on a seat DCS put nobody out,
   but without a player in seat 1 there's no room to spawn into, only the map: taken out again. Then with two people: the one in the first seat presses Fly.
   **Look for:** a click on one's whiteboard turning up on the other's (DCS shares some cockpit commands in a crew).
3. **In DCS with two players:** the lead takes off while the wingman is still in the Humvee; a wingman disconnects in the air and flies again;
   one is shot down and tries their slot again; the engine is stopped and started mid-mission.
