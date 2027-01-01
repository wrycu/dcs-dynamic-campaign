# Testing the bridge in DCS (Lutris / Proton)

Paths below assume the Lutris prefix at `~/Games/dcs-world`. Run all commands from the repo root.
Since 2026-12-27 the campaign's packages come with uv: where a step says `python3 -m ...`, use `uv run python -m ...`.

```bash
DCS="$HOME/Games/dcs-world/drive_c/Program Files/Eagle Dynamics/DCS World"
SG="$HOME/Games/dcs-world/drive_c/users/tim/Saved Games/DCS"
```

## One-time setup

**1. Let missions load LuaSocket.** DCS 2.9.31 removes `require` and `package` from the mission environment. This comments those two lines out and keeps a backup:

```bash
cp "$DCS/Scripts/MissionScripting.lua" "$DCS/Scripts/MissionScripting.lua.orig"
sed -i "s/^\(\s*\)_G\['require'\] = nil/\1--_G['require'] = nil/; s/^\(\s*\)_G\['package'\] = nil/\1--_G['package'] = nil/" \
  "$DCS/Scripts/MissionScripting.lua"
grep -n "_G\['require'\]\|_G\['package'\]" "$DCS/Scripts/MissionScripting.lua"   # both lines should start with --
```

- Only test item 2 and the smoke test need this.
- DCS updates and repairs overwrite the file, so re-run it afterwards.
- To undo: `mv "$DCS/Scripts/MissionScripting.lua.orig" "$DCS/Scripts/MissionScripting.lua"`.
- Desanitizing lets any mission you run (including missions downloaded from multiplayer servers) load native code. Undo it when you're not testing, if that matters to you.

**2. Build and install the test missions.**

```bash
python3 -m tools.build_test_missions
mkdir -p "$SG/Missions/campaign-dev"
cp build/campaign-*.miz "$SG/Missions/campaign-dev/"
```

- Both missions come from your `a2a.miz`: Syria, an FA-18C at about 10,000 ft, about 4–5 nm south of Khalkhalah, and Khalkhalah set to blue with limited aircraft (munitions unlimited).
- Each mission's only trigger loads its Lua straight from this repo through Wine's `Z:` drive. **Editing the Lua only needs a mission restart.** You only rebuild and copy if the builder itself changes.

## Run 1: API probe (`campaign-probe.miz`)

1. **Terminal A:** start the smoke server, so the probe's socket test has an open port.
   ```bash
   python3 -m tools.smoke_server
   ```
   The probe connects and immediately disconnects, so `rejecting client ... invalid JSON` in this terminal is expected.
2. **Terminal B:** watch the log.
   ```bash
   tail -F "$SG/Logs/dcs.log" | grep --line-buffered -e '\[probe\]' -e '\[loader\]'
   ```
3. Launch **DCS World** from Lutris (VR or flat). Go to MISSION → My Missions → `campaign-dev/campaign-probe.miz` and take the FA-18 slot.
4. Within about 1 s you should see `[loader] running Z:\...\probe.lua`. After about 25 s a summary appears on screen and in the log.
5. Things you'll see happen:
   - Two vehicles appear next to Khalkhalah. One vanishes (despawn); the other is blown up.
   - A building on the airbase, ideally the tower, is blown up.
6. Exit the mission. Nothing needs copying, because the results are already in `dcs.log`.

Reading the results:

| Item | Good result | If not |
|---|---|---|
| 1 json | `PASS`, `round trip ok` | `net.*` is missing from the mission environment, so a JSON library has to be bundled. |
| 2 socket | Closed port `connected=false`, open port `connected=true`, `blocked` ≈ 0 ms | Large `blocked` = connect stalls frames. `sanitized` = setup step 1 wasn't applied. |
| 3 destroy | Shows which events `Group:destroy()` fires, compared with a real kill | If destroy fires loss events later than 5 s, raise the suppression window. |
| 4 warehouse | Real types accepted, `NOT_A_REAL_TYPE` rejected; the inventory dump shows the key format | Rejected real types need the naming the inventory dump uses. |
| 5 scenery | The known tower id is `FOUND`, and the DEAD event's name matches | Use whichever field matched as `Feature.dcs_ref`. |

> **Runs 3 and 5–8 used demos that are now retired** (`tools.bubble_demo`, `tools.air_demo`, `tools.flight_bubble_demo`; still in git history). Their scenario lives on as `python3 -m campaign.server --scenario khalkhalah` (Run 15), and ghosts as `--ghost`.

## Run 2: end-to-end bridge (`campaign-smoke.miz`)

1. **Terminal A:** `python3 -m tools.smoke_server`.
2. Load `campaign-dev/campaign-smoke.miz` and take the FA-18.
3. **In terminal A**, expect:
   - `HELLO mission ... map=Syria`;
   - `RESULT query time`, `RESULT query airbase` (with Khalkhalah's position) and `RESULT spawn_group`;
   - telemetry every 3 s;
   - after 20 s, `RESULT despawn_group` showing `{"M-1 Abrams": 1, "Hummer": 1}` with no `unit_killed` lines for `gu:smoke1`.
4. **In game**, expect:
   - the message "Campaign smoke test connected";
   - on the F10 map, a red circle on Khalkhalah and a "smoke test group" mark with two vehicles until the despawn;
   - F10 radio → Other → Campaign → Ping, which prints a `menu_select` event in terminal A.
5. **Reconnect test:**
   - Ctrl-C terminal A and pick F10 → Campaign → Ping while the server is down.
   - Restart the server within a minute.
   - You should see `HELLO` again and the `menu_select` you made while it was down.
   - The scenario also runs again, because the smoke server doesn't persist run state.
6. **Mission restart test:** restart the mission. Expect a new `run=` id, and `seq` starting at 1 again.

## Troubleshooting

- **`LOADER FAILED` on screen:** the Proton container can't see the repo under `Z:\home\...` or `Z:\var\home\...`. The `[loader]` lines in `dcs.log` show the error for each path tried.
- **Nothing at all in `dcs.log`:** check that the mission's trigger exists. In the Mission Editor, open Triggers and look for one MISSION START with DO SCRIPT.

## Hooks (needs multiplayer; a listen server you host is enough)

1. Install the Hooks script and restart DCS. It is loaded at DCS start, not at mission start.
   ```bash
   cp lua/hooks/campaign_hooks.lua "$SG/Scripts/Hooks/"
   grep -n "CAMPAIGN" "$SG/Logs/dcs.log"   # after DCS starts: "campaign hooks loaded (run ...)"
   ```
2. Start `python3 -m tools.smoke_server`.
3. Host `campaign-smoke.miz` via MULTIPLAYER → New server.
4. Stay in **spectators** at first. The Hooks script connects once the mission is running:
   - `HELLO hooks ...`
   - `SLOT TEST: blue is now BLOCKED`
5. Pick the blue FA-18 slot. Expect:
   - a chat message, "That side is AI-only in this campaign.";
   - a `hooks player ... slot_denied` line carrying your UCID;
   - `SLOT TEST: denial worked; blue is ALLOWED again`.
6. Pick the blue slot again. Expect a `hooks player ... player_slot` line with your UCID and `unit_type`.

If step 5 lets you in with no `slot_denied`, DCS does not run `onPlayerTryChangeSlot` for the host. Slot gating would then need a second client (or a dedicated server) to test.

**Verified on a dedicated server (Run 8, 2026-11-18):** a remote client's slot was refused with the chat message, then allowed after the rules changed; `player_slot`, `player_disconnect` and remote-player telemetry all arrived.

To uninstall: `rm "$SG/Scripts/Hooks/campaign_hooks.lua"`.

## Run 3: bubble (`campaign-smoke.miz` + `tools.bubble_demo`)

Single player. About 25 minutes of flying. You only need the Hornet's gun. Every distance in the game messages is in nm and every bearing is magnetic.

### Setup
```bash
cd ~/PycharmProjects/dcs-dynamic-campaign
python3 -m tools.bubble_demo --dtc-dir "$HOME/Games/dcs-world/drive_c/users/tim/Saved Games/DCS/DTC"
```
Start `build/campaign-smoke.miz`. In the briefing, load `campaign_bubble.dtc` (see Run 4), press FLY, then transfer it with MENU → **MUMI** → **WYPT**. You start in the FA-18C about 4–5 nm south of Khalkhalah at about 10,000 ft. The jet has no pylons, only the gun.

### The layout
Ground formations spawn within **8 nm** and despawn beyond **10 nm**. The SA-6 uses its missile range (11.9 nm) plus 5 nm to spawn and plus 9 nm to despawn: it spawns within **16.9 nm** and despawns beyond **20.9 nm**. These are the demo's short test distances. Change them with `--spawn`, `--despawn`, `--sam-margin` and `--sam-despawn-margin` (nm), or use the campaign's real ones with `--config config/campaign.toml`.

```
            N
            |  WP4 mech1   24 nm N   (BTRs + trucks)
            |
            |  WP3 armor1  13 nm N   (T-72s + BMPs)
            |
            |  WP2 near1    3 nm N   (2 BTR + 2 Ural)
  WP6 Khalkhalah +---------------------------------- WP5 sa6  32 nm E (SA-6, LIVE)
            |  WP1 blue1    2 nm S   (4 Abrams, friendly)
            |
             YOU  ~4-5 nm S, ~10,000 ft
```

Every spawn, despawn and loss appears as an in-game message with your bearing and range at that moment, and as an `MSG` line in the terminal. **F10 > Other > Campaign > Status** lists every formation with its state, vehicle count, bearing and range from you, spawn radius and despawn range. **Navigate to** gives a steer every 10 s as a backup to the waypoints. Spawned formations are marked with red or blue smoke.

### Steps

1. **Initial spawn** (no flying). blue1 spawns within a few seconds. near1 (about 8 nm away) spawns either right away or as soon as you head north. Open **Status**: armor1, mech1 and sa6 should be `aggregated`.
2. **Losses.** Fly to **WP2** and descend. Gun down **two** of near1's vehicles; the Urals are easiest. Expect `near1 lost a Ural-375: 3 left`, then `2 left`, and the F10 label should drop to `2 veh`. Note the time of your last kill. near1 is now pinned and stays spawned for 3 minutes whatever you do.
3. **Spawn by distance.** Climb back to about 10,000 ft and fly toward **WP3** at about 350 kt.
   - About 5 nm north of the field: `armor1 SPAWNED (… 8.0 nm from you)`.
   - About 8 nm north: `blue1 despawned (… 10.0 nm from you)`.
4. **Pin, then despawn.** Continue to **WP4**. About 16 nm north of the field: `mech1 SPAWNED`. near1 despawns once you're more than 10 nm from it (13 nm north of the field) **and** 3 minutes have passed since your last kill, whichever comes later.
5. **Respawn with losses.** Turn back toward **WP2**. Behind you, mech1 despawns about 14 nm north of the field and armor1 about 3 nm north. near1 respawns about 11 nm north of the field with **exactly 2 BTRs, no Urals**. Fly over it to count.
6. **SAM spawns before its envelope.** From **WP6**, fly toward **WP5** at 10,000 ft or higher.
   - Expect `sa6 SPAWNED` at 16.9 nm, about 15 nm east of the field, and SA-6 search radar on your RWR within seconds. That's the real check: the site is up before you're in its range.
   - **Turn back before you're within 13 nm of WP5.**
   - It despawns once you're beyond 20.9 nm.
7. **Restart persistence.** Restart the mission (LShift+R) with the demo still running. The terminal shows `HELLO mission … new_run=True`. near1 spawns again with **2** vehicles. Reload the cartridge and redo the MUMI transfer.
8. **Optional, look-ahead.** Stop the demo (Ctrl+C), which resets all losses, and restart it with `--lookahead 60`. Fly step 3 again at 350 kt (about 5.8 nm a minute). armor1 should spawn about **14 nm** away instead of 8: the radius plus 60 s of flight.

### What to send back
- **Terminal output.** The `MSG` lines and the `--- N player(s)` blocks are enough. Leave out the `INFO campaign.bridge` lines.
- **Any `spawn … failed` or `despawn … failed` line.** A failed spawn most likely means DCS doesn't know a unit type name.
- **Anything that looked wrong** when you flew past: vehicles in water or inside buildings, a messy layout, SA-6 launchers not facing outward, a stutter when a group spawned.

## Run 4: data cartridge waypoints (FA-18C)

The engine writes native `.dtc` files (`campaign/dtc.py`), and players import them with the in-sim DTC manager, so no `.miz` reload is needed. The format was read from the DCS 2.9.31 install but hasn't been loaded in game yet; that's what this run checks.

**The DTC window only opens on the ground or before you spawn.** You can open it from:
- the briefing screen's **Open DTC** button, before you press FLY (offered once per slot);
- the dynamic-slot spawn dialog;
- the cockpit, only on the ground: F8 → Ground Crew → DTC Interface, or RShift+RCtrl+K. It is a ground-crew request.

The smoke mission is an air start, so use the briefing button.

1. Start the demo so it writes the cartridge straight into your DTC folder:
   ```bash
   python3 -m tools.bubble_demo --dtc-dir "$HOME/Games/dcs-world/drive_c/users/tim/Saved Games/DCS/DTC"
   ```
   It writes `campaign_bubble.dtc` immediately, with every elevation set to 0: WP1 blue1, WP2 near1, WP3 armor1, WP4 mech1, WP5 sa6, WP6 Khalkhalah.
2. Load `campaign-smoke.miz`. On the briefing screen, click **Open DTC**, import `campaign_bubble.dtc`, and load it. Then press FLY.
3. **Transfer the data into the jet:** MENU (SUPT) → **MUMI**. Make sure **WYPT** is boxed, then let the transfer run. Loading in the DTC window only inserts the cartridge; until you do this, the HSI shows only waypoint 1.
4. On the HSI (WYPT, up and down arrows), step through WP1–6. WP1 is blue1, 2 nm south of Khalkhalah; WP2 is on near1's smoke; WP6 is the field.
5. Once the mission connects, the terminal prints `DTC written` again with real terrain elevations. That rewrite only affects the next load.

The demo also writes `campaign_bubble_seq.dtc`: the same points as route sequence 1, which hasn't been tested yet.

If the import fails or the waypoints are wrong:
- Check `dcs.log` for errors mentioning DTC or JSON.
- In the same DTC window, make a cartridge by hand with two waypoints and **Export** it, e.g. as `reference.dtc`. Send it to me so I can match the exact format your DCS writes.

## Run 5: AI flights (`campaign-smoke.miz` + `tools.air_demo`)

Single player, about 45 minutes. Time acceleration is fine while you wait; the scripts keep working. Distances are nm, altitudes ft, bearings magnetic.

This run answers the questions that decide how the campaign handles AI flights:
- Do air-started flights fly their route and fight?
- Do ramp starts work, both hot and cold-held-then-started?
- Do AI ramp spawns take aircraft out of the airbase warehouse, and does landing put them back?
- Do we get the takeoff, landing, engine-shutdown and loss events needed to collect a flight once it's home?
- Can an airborne flight be taken out of DCS and put back where it was?

### Setup
```bash
python3 -m tools.air_demo        # not the bubble demo; only one can listen on the port
```
Start `build/campaign-smoke.miz`. You don't need a cartridge for this run. Everything is in **F10 > Other > Campaign**: **Spawn**, **Control**, **Warehouse** and **Status**. Status lists every flight with its state, aircraft count, bearing and range from you, altitude and fuel, plus how many aircraft each squadron has ready.

A red target group (4 BTRs) sits 12 nm north of Khalkhalah for the CAS flight.

**The red CAP is armed and will attack you.** It engages anything within about 32 nm of its route, which runs from 40 nm north of the field to 20 nm north. Your jet only has a gun, so keep more than 35 nm from it (check Status) unless you want to test that.

### Steps
1. **Warehouse baseline.** Warehouse > **Hornet count at the field**. Note the number; it may well be 0.
2. **Hot ramp start.** Spawn > **Blue CAS**. Then:
   - If it fails, note the message (for example, no free parking or an empty warehouse). Then use Warehouse > **Stock 4 Hornets** and spawn again.
   - When it spawns, a warehouse message follows. **Did the count drop by 2?**
   - Orbit the field and watch: two Hornets start on the ramp, taxi and take off. Expect `took off` within about 5 minutes and note how long it took.
   - They fly to the BTRs 12 nm north. Expect `Target group lost a BTR-80`.
   - They come back and land. Expect `landed`, then `recovered: 2 aircraft back to the squadron` once both have shut down, and another warehouse message. **Did the count go back up?**
3. **Cold start, held.** Spawn > **Blue cold start, held**.
   - Two Hornets should appear parked and stay cold. Check on the F10 map or fly past.
   - After a minute, Control > **Start the held flight**. Expect a cold start-up, taxi and takeoff; note how long until `took off`.
   - They orbit 5 nm northwest of the field for 5 minutes, then land.
4. **Air-to-air.** Stay south of the field.
   - Spawn > **Blue CAP**: two Hornets appear over the field at 18,000 ft and orbit 10 nm north.
   - Spawn > **Red CAP**: two MiG-29s appear 40 nm north at 20,000 ft.
   - Expect a fight 10–25 nm north of the field, with messages such as `lost MiG-29A: 1 left`.
   - A side that loses its last aircraft is reported `destroyed`.
   - The blue CAP lands at Khalkhalah when its orbit ends.
5. **Out of DCS and back.** If the red CAP from step 4 is gone, spawn another.
   - Wait until Status shows it at least 10 nm from where it appeared.
   - Control > **Take the red CAP out of DCS**. The message gives its altitude and fuel, and the jets vanish from the F10 map.
   - Wait about 30 seconds, then Control > **Put the red CAP back**. They should reappear at the same place, heading and altitude, and carry on with the route.
   - **Watch for** a stall or sudden drop right after respawning, a wrong heading, or fuel that doesn't match.
   - Known limitation: they come back with a full weapon load.
6. **Leaving the map.** A red CAP that survives its 15-minute orbit flies 80 nm north. When it gets there, expect `left the map: 2 aircraft back to the squadron`. Skip this if you're short on time.

### What to send back
- The terminal lines starting with `MSG`, `event`, `parking` and `WARNING`.
- The warehouse numbers from steps 1–2, and the takeoff times from steps 2–3.
- Any `failed` message, and anything the AI did that looked wrong: stuck taxiing, taking off from the wrong place, never attacking, or landing somewhere else.

## Run 6: save and load (`campaign-smoke.miz` + `tools.bubble_demo`)

Single player, about 20 minutes. The same layout and cartridge as Run 3. This run checks that losses survive three kinds of restart:
- restarting the Python script while the mission keeps running;
- restarting the mission;
- restarting both.

Both demos save to `build/saves/<demo>.json` every 5 s while something changes, and when you stop them with Ctrl-C. They load that file at startup. `--new` starts over; the old save is kept as `<demo>.json.1`.

### Setup
```bash
python3 -m tools.bubble_demo --new --dtc-dir "$HOME/Games/dcs-world/drive_c/users/tim/Saved Games/DCS/DTC"
```
Start `build/campaign-smoke.miz` and load the cartridge as in Run 3. The terminal prints `SAVE new campaign`.

### Steps
1. **Take losses.** Fly to WP2 (near1, 3 nm north of the field) and destroy 2 of its 4 vehicles with the gun. F10 > Other > Campaign > **Status** should show near1 with 2 vehicles. Stay within 5 nm of near1 from here on, so it stays spawned.
2. **Restart the script while the mission runs.**
   - In the terminal, press Ctrl-C. Expect `SAVE saved ...`.
   - **While it's stopped**, destroy a third near1 vehicle. DCS queues that event.
   - Start the demo again with the same command, **without** `--new`. Expect:
     - `SAVE loaded ...`, then a status list with near1 at 2;
     - `mission connected ... resuming after seq N` (not `new run`);
     - the queued kill arrives once, and near1 drops to 1.
   - near1 must **not** respawn or duplicate: no `spawned near1` line, and its last vehicle hasn't moved.
3. **Restart the mission.** In DCS, restart the mission and load the cartridge again. Expect a `new run` line in the terminal. Fly back to WP2: near1 should spawn with **1 vehicle**.
4. **Restart both.**
   - Quit the mission to the main menu. Press Ctrl-C in the terminal.
   - Start the demo again, then the mission.
   - Status should still show near1 at 1, and every other formation unchanged.
5. **Start over.** Ctrl-C, then start the demo with `--new`. near1 is back to 4. `build/saves/bubble.json.1` holds the previous campaign.

**Optional, AI flights (Run 5 setup, `python3 -m tools.air_demo`):**
- Stock 4 Hornets and spawn **Blue CAS**.
- While it taxis, press Ctrl-C and start `python3 -m tools.air_demo` again.
- The flight should carry on without being respawned. Expect `took off`, the attack, `landed`, then `recovered: 2 aircraft back to the squadron`.
- Status should show the squadron count back up.

### What to send back
- The terminal lines starting with `SAVE`, `HELLO`, `mission connected`, `spawned` and `despawned`, plus any `WARNING` or `ERROR` lines.
- The near1 count after each step.
- Anything that respawned or doubled when it shouldn't have.

## Run 7: flight bubble (`campaign-smoke.miz` + `tools.flight_bubble_demo`)

Single player, about 35 minutes (less with time acceleration). Only the Hornet's gun is needed; nothing in this run shoots at you. In this demo, AI flights **spawn within 30 nm of you** and **leave DCS beyond 40 nm**, but only after at least 1 minute in DCS.

### Setup
1. Start the demo. It writes `campaign_flights.dtc` straight into your DTC folder:
   ```bash
   python3 -m tools.flight_bubble_demo --new --dtc-dir "$HOME/Games/dcs-world/drive_c/users/tim/Saved Games/DCS/DTC"
   ```
   Note the `scenario: far base <name> (<n> nm from Khalkhalah)` line. That's where Blue Ferry comes from.
2. Start `build/campaign-smoke.miz`. In the briefing, load `campaign_flights.dtc` (as in Run 4), press FLY, then MENU → **MUMI** → **WYPT**. The waypoints:

   | WP | Where | Used for |
   |---|---|---|
   | 1 | 8 nm north of Khalkhalah | where you watch Red Ferry spawn |
   | 2 | 35 nm north of Khalkhalah: **Red Ferry's orbit** | HSI range to WP2 = range to Red Ferry while it orbits |
   | 3 | Khalkhalah | |
   | 4 | 10 nm south of Khalkhalah (45 nm from WP2) | where you hold while Red Ferry is out of DCS |

3. You start about 4–5 nm south of Khalkhalah at about 10,000 ft. The mission clock starts at **T+0:00**. Status shows the campaign time as `T+h:mm:ss`.

**Where to look:**
- **F10 map:** a text marker for every flight, at the position the engine has for it: `[DCS]` = in DCS, `[engine]` = only the engine is flying it.
- **F10 > Other > Campaign > Status:** your bearing and range to Khalkhalah, then for each flight its state, magnetic bearing and range from you, altitude, and any orbit time left. Messages appear on screen and in the terminal.

### The scenario
| Flight | Plan | Armed? |
|---|---|---|
| **Red Ferry** | 2 MiG-29A. Takes off off-map at T+0:00, starting 60 nm north of the field at 20,000 ft. Flies south to WP2 (arriving about T+3:30) and orbits there for 15 min (until about T+18:30). Then flies 55 nm north and leaves the map (about T+26). | No, and weapons hold |
| **Blue Ferry** | 2 F/A-18C from the far base. Takes off at T+1:00 and flies to Khalkhalah to land. | No |
| **Blue CAS** | 2 F/A-18C, hot ramp start at Khalkhalah at T+5:00. Attacks the 4 BTRs 12 nm north of the field at 12,000 ft, then lands at Khalkhalah. | Yes, at ground targets only |

Times are approximate; they follow the AI's cruise speed of about 430 kt.

### Steps
**1. Takeoffs without DCS (T+0:00 to T+1:00).** Don't move yet.
- Within a few seconds of the mission starting, expect the message `Red Ferry: took off (not in DCS)`.
- F10 map: the `Red Ferry [engine] 20k ft` marker is 60 nm north of the field. Check it again after 30 s: it should have moved south about 3.5 nm.
- Status: `Red Ferry: 2x ENROUTE [engine] 355M ~64 nm 20,000 ft`.
- At about T+1:00, expect `Blue Ferry: took off (not in DCS)`, and a `Blue Ferry [engine]` marker appears over the far base.
- ✅ Pass: both took off without any jets appearing in DCS, and their markers move.

**2. Red Ferry spawns as you close (about T+1:00 to T+4:00).**
- Steer to **WP1**: about 355°M, 12–13 nm. Fly at 10,000 ft and about 350 KIAS, then orbit WP1.
- Check Status every 30 s or so. When Red Ferry's range drops below **30 nm**, around T+3:00, expect `Red Ferry: spawned`. Its marker changes to `[DCS]`.
- Check:
  - Status shows it at about **20,000 ft**, and later `orbiting ~15 min more` once it reaches WP2.
  - On the radar (RWS, 40 nm scale, nose north), there are 2 contacts about 27–30 nm north, high.
  - On the F10 map, the two MiG icons are at the marker.
- ✅ Pass: they appear where the marker was and fly on normally: no stall, dive or sudden turn.

**3. Blue CAS ramp start (T+5:00 to about T+12:00).** Keep orbiting WP1 at 10,000 ft. You're 8 nm from the field, so inside 30 nm.
- At T+5:00, expect `Blue CAS: spawned`. Two Hornets appear on the ramp at Khalkhalah (F10 map).
- Within about 5 minutes: `Blue CAS: took off from Khalkhalah`. They fly north past you to the BTRs, 4 nm north of WP1, and you'll see `Target group lost a BTR-80` messages.
- Note the time of `took off`.
- ✅ Pass: it started in DCS on the ramp, not as an engine-only takeoff.

**4. Red Ferry leaves DCS when you leave (about T+8:00 to T+12:00).**
- Steer to **WP4**: about 175°M, 18 nm. Watch the **range to WP2** on the HSI or in the UFC.
- When it passes **40 nm** (about 5 nm south of the field), expect `Red Ferry: aggregated in the air` within a few seconds. The MiGs vanish from the F10 map, and the marker stays at WP2 as `[engine]`.
- Orbit WP4. Check Status twice, a minute apart: Red Ferry's `orbiting N min more` should go down by 1.
- ✅ Pass: it left DCS at about 40 nm, not before, and its orbit timer kept running.

**5. Red Ferry comes back, then leaves again (optional, about 5 min).**
- Fly back toward WP1. When the WP2 range drops below **30 nm**, expect `Red Ferry: spawned` again, still orbiting at WP2, with the same orbit time left as Status showed.
- Return to WP4. It leaves DCS again past 40 nm.

**6. Blue Ferry arrives (about T+10:00 to T+25:00).** Hold at WP4, or anywhere within about 10 nm of the field.
- Watch Blue Ferry in Status. When it's within **30 nm** of you, expect `Blue Ferry: spawned`: two clean Hornets in the air, heading for Khalkhalah at about 12,000–20,000 ft.
- Then expect `Blue Ferry: landed at Khalkhalah`. After they taxi in and shut down, which can take up to 10 minutes, expect `Blue Ferry: recovered: 2 aircraft back to the squadron`.
- Status: `Blue Hornets (<far base>): 8 ready`.
- Blue CAS lands the same way, and its squadron goes back to 8.
- ✅ Pass: Blue Ferry spawned in the air on its way in, landed, and was recovered.

**7. Time acceleration, and leaving the map without DCS (about T+18:30 to T+26:00).** Stay at WP4.
- Note the T+ time in Status, then press **Ctrl+Z** twice for ×4 (Shift+Z returns to normal).
- One real minute later, Status should show about 4 minutes more.
- After about T+18:30, the Red Ferry marker starts moving north from WP2.
- At about T+26, expect `Red Ferry: left the map (not in DCS): 2 aircraft back to the squadron`, and `Red MiG-29s (off map): 8 ready`.
- ✅ Pass: the clock and markers sped up ×4, and Red Ferry finished its route without being spawned.

### What to send back
- The whole terminal output, or at least the lines starting with `MSG`, `event`, `FLIGHTS`, `scenario`, `WARNING` and `ERROR`.
- For each air spawn (step 2, step 5 if you did it, step 6): the time, your range when it happened, and whether the jets appeared at the marker, at a sensible altitude and heading, and flew on normally.
- The step 3 takeoff time, and anything that spawned or vanished when it shouldn't have.

## Run 8: dedicated server (`campaign-server.miz` + `tools.smoke_server`, then `tools.flight_bubble_demo`)

Proof P1 in the [roadmap](roadmap.md): does everything work on a dedicated server with you as an ordinary remote client? The server is a separate Linux machine running DCS under Wine/Proton; the engine runs **on the server** too, so the bridge and Hooks still connect to `127.0.0.1` and nothing campaign-related is exposed to the network. About 45 minutes.

With one person, two players far apart are stood in for by **ghost players**: fixed points the engine treats as extra players (`--ghost BRG/NM` from Khalkhalah, `--ghost <airbase>`, or `--ghost far` for Blue Ferry's base in this demo). They show on the F10 map as yellow `GHOST n` text.

Time acceleration isn't available on a server, so this run doesn't wait for Red Ferry to leave the map.

### One-time setup

Paths on the **server** (set to match it):
```bash
SDCS="/home/dcs/.wine/drive_c/DCS_server"                                  # its DCS install
SSG="/home/dcs/.wine/drive_c/users/dcs/Saved Games/DCS.server1"           # its Saved Games: the folder with Config/serverSettings.lua
REPO="$HOME/dcs-dynamic-campaign"                                 # where the repo goes on the server
```

1. **Copy the repo to the server** (from your PC, in the repo root). Nothing is committed yet, so copy rather than clone; re-run after code changes:
   ```bash
   rsync -a --exclude .git --exclude .idea --exclude build ./ <server>:dcs-dynamic-campaign/
   ```
2. **On the server:** Python 3.11 or newer, and the tests pass:
   ```bash
   cd "$REPO" && python3 --version && python3 -m unittest -q
   ```
3. **On the server:** let missions load LuaSocket, as in the one-time setup above but on the server's install:
   ```bash
   cp "$SDCS/Scripts/MissionScripting.lua" "$SDCS/Scripts/MissionScripting.lua.orig"
   sed -i "s/^\(\s*\)_G\['require'\] = nil/\1--_G['require'] = nil/; s/^\(\s*\)_G\['package'\] = nil/\1--_G['package'] = nil/" \
     "$SDCS/Scripts/MissionScripting.lua"
   grep -n "_G\['require'\]\|_G\['package'\]" "$SDCS/Scripts/MissionScripting.lua"   # both lines start with --
   ```
4. **On the server:** install the Hooks script, then restart the DCS server (Hooks load at DCS start):
   ```bash
   mkdir -p "$SSG/Scripts/Hooks" && cp "$REPO/lua/hooks/campaign_hooks.lua" "$SSG/Scripts/Hooks/"
   grep -n "CAMPAIGN" "$SSG/Logs/dcs.log"   # after the restart: "campaign hooks loaded"
   ```
5. **Build the server mission on the server**, straight into its Missions folder. It needs `luajit` (`sudo apt install luajit`) and your template mission copied over once (from your PC: `scp "$SG/Missions/a2a.miz" "<server>:$SSG/Missions/"`).
   - The loader needs a path DCS can see. Many headless Wine setups have no `Z:` drive (so `/home/...` is invisible to DCS); link the repo into `drive_c` and use a `C:` path:
   ```bash
   ln -sfn "$REPO" ~/.wine/drive_c/dcs-dynamic-campaign
   cd "$REPO" && python3 -m tools.build_test_missions --server 'C:\dcs-dynamic-campaign' \
     --template "$SSG/Missions/a2a.miz" --out "$SSG/Missions"
   ```
   - The last line must show `['C:\\dcs-dynamic-campaign\\']`. If the server does have a `Z:` drive, `--server "$REPO"` also works.
   - `campaign-server.miz` is `campaign-smoke.miz` with the FA-18C as a **Client** slot and the bridge loaded from the server's copy of the repo.
   - After rebuilding, load the mission fresh from the mission list; a restart can keep running the old copy.
6. **Server settings** (web GUI or `serverSettings.lua`): add `campaign-server.miz` to the mission list. Pausing is fine (the war pauses with the mission), but note what it's set to: paused until a client joins, or running.

Run the engine on the server in `tmux` (or `screen`), so it survives your SSH session, and keep a log with `tee`.

### Part A: slot gating (`tools.smoke_server`)
On a dedicated server you're an ordinary client, so this is the first real test of `onPlayerTryChangeSlot`.

1. On the server: `cd "$REPO" && python3 -m tools.smoke_server 2>&1 | tee run8a.log`
2. Start (or restart) `campaign-server.miz` on the server. Expect `HELLO mission ...` in the terminal.
3. On your PC: MULTIPLAYER → connect to the server's address. Stay in **spectators**. Expect:
   - `HELLO hooks ...`
   - `SLOT TEST: blue is now BLOCKED`
4. Pick the blue FA-18C slot. Expect it to be **refused**, the chat message "That side is AI-only in this campaign.", a `hooks player ... slot_denied` line, then `SLOT TEST: denial worked; blue is ALLOWED again`.
5. Pick the slot again. Expect to get in, and a `hooks player ... player_slot` line with `unit_type`.
6. ✅ Pass: the slot was refused once, then allowed. Disconnect, and stop the smoke server with Ctrl+C.

### Part B: bubbles, ghosts, joining and leaving (`tools.flight_bubble_demo`)
Same scenario as Run 7 (Red Ferry, Blue Ferry, Blue CAS), plus two ghosts:
- **GHOST 1** at `000/35`, on Red Ferry's orbit, 35 nm north of Khalkhalah.
- **GHOST 2** at `far`, on Blue Ferry's base about 100 nm away.

**Setup**
1. On the server:
   ```bash
   cd "$REPO" && python3 -m tools.flight_bubble_demo --new --ghost 000/35 --ghost far 2>&1 | tee run8b.log
   ```
2. On your PC, in the repo, write the cartridge (it doesn't depend on the server, so there is nothing to copy):
   ```bash
   python3 -c "from pathlib import Path; from tools.flight_bubble_demo import write_cartridge; write_cartridge(Path('$SG/DTC'))"
   ```
   Waypoints as in Run 7 (WP2 = Red Ferry's orbit = GHOST 1).
3. Restart `campaign-server.miz` on the server. Expect `HELLO mission`, `GHOST 1 (000/35) placed`, `GHOST 2 (far) placed` and the `scenario: far base <name>` line.

**Steps**
1. **Join as a spectator; ghosts at work (T+0:00 to T+2:00).** Connect, stay in spectators, open the F10 map.
   - Both `GHOST` labels are on the map: one 35 nm north of Khalkhalah, one on the far base.
   - `Red Ferry: took off (not in DCS)`, then within about 30 s **`Red Ferry: spawned`**, although no real player is anywhere near: GHOST 1 is within 30 nm. Its marker turns `[DCS]`.
   - At T+1:00, **`Blue Ferry: spawned`** on the **ramp at the far base** (GHOST 2 is there), followed by `event ... takeoff` lines in the terminal within about 5 minutes. A ramp start at a base other than Khalkhalah hasn't been tried in DCS before; if it fails, send the error.
   - Once Blue Ferry is more than 40 nm from both ghosts and you (about 10 minutes after takeoff), expect `Blue Ferry: aggregated in the air`.
   - ✅ Pass: flights spawned around the ghosts while you were nowhere near; you see the markers from your client.
2. **Take the FA-18C slot.** Load `campaign_flights.dtc` if the briefing offers it (or from the jet's DTC page), then fly to WP1 as in Run 7.
   - Status (F10 > Other > Campaign) works and shows your bearing and range to Khalkhalah.
   - At T+5:00, **Blue CAS** ramp-starts at Khalkhalah (you're within 30 nm): you should see two Hornets on the ramp, taxiing and taking off. This checks that what the server spawns reaches your client.
   - Fly towards Red Ferry (WP2): the two MiGs should be visible on radar and visually at the marker.
3. **Leave and rejoin.** Go back to spectators for 2 minutes, then take the slot again.
   - While you're out, nothing near GHOST 1 leaves DCS. Things near only you may leave once they're beyond 40 nm of everyone; the Hornets on the ground at Khalkhalah stay.
   - On rejoining, Status works again.
4. **Client crash.** While flying, kill your DCS client (Alt+F4, or kill the process). The server and engine keep running; in the terminal, no errors. Reconnect and take the slot again.
5. **Engine restart.** On the server, Ctrl+C the demo, then start it again **without** `--new`, same ghosts:
   ```bash
   python3 -m tools.flight_bubble_demo --ghost 000/35 --ghost far 2>&1 | tee -a run8b.log
   ```
   Expect `HELLO mission ... new_run=False`, the flights still in DCS kept (no duplicates, no respawns), and the clock carrying on.
6. **Mission restart.** Restart the mission from the server (web GUI). Expect `new_run=True`: flights that were in DCS come back where the engine had them, the ghosts are drawn again, and the clock carries on from where it was.
   Before this step, update the repo on the server: the restart loads the new bridge, which redraws flight markers under fresh ids. Expect the `Red Ferry [DCS]` / `Blue Ferry [DCS]` labels on your F10 map this time; before the fix they never reached the client.

### What to send back
- `run8a.log` and `run8b.log` from the server: paste them, or `sudo cp` them to `/tmp` and copy them as your own user.
- Part A: was the slot refused, then allowed?
- Part B: for each step, pass or what happened instead. In particular: did Blue Ferry's ramp start at the far base work, and did you see Blue CAS on the ramp and Red Ferry on radar from your client?
- The server's `dcs.log` if anything failed (`$SSG/Logs/dcs.log`; the `[campaign]` and `CAMPAIGN` lines).

### Results (2026-11-18/19, FA-18C, Linux dedicated server, one remote client)
All six steps passed, after two fixes.
- **Ghosts:** Red Ferry spawned at GHOST 1 and Blue Ferry ramp-started at Tiyas (GHOST 2, 101 nm out) with no player near either. Ramp starts away from Khalkhalah work.
- **Seen from the client:** Blue CAS on the Khalkhalah ramp, the MiGs on radar, kills and losses on both sides counted. Players in a coalition slot see only their own side's units on F10; spectators see everything.
- **Leave and rejoin, client crash:** nothing near a ghost left DCS; Status worked again after rejoining; no errors on the server.
- **Engine restart:** `new_run=False`, flights in DCS kept, no duplicates, clock carried on.
- **Mission restart:** `new_run=True`, Blue Ferry came back in the air where the engine had it, ghosts redrawn, clock carried on. Done twice.
- The server pauses with no players connected, so the mission bridge only reconnects once someone is in (fits D1).

Fixed during the run:
1. **Flight labels never reached the client.** Shapes drawn once (the ghosts) showed; shapes redrawn by removing and re-adding the same id didn't. The bridge now draws each update under a fresh DCS id and removes the old one after. Verified: `Blue Ferry [DCS]` showed and moved on the client.
2. **A flight passing near its landing field counted as landed.** Blue CAS came within 5 nm of Khalkhalah in the air, so the engine marked its LAND waypoint passed; after the mission restart it was sent home instead of respawning. A LAND waypoint is now passed only by landing. Covered by a test; not yet seen in DCS (needs a `--new` run).

## Run 9: dynamic slots (`campaign-slots.miz` + `tools.slots_probe`), proof P2
Same server and paths as Run 8. The question: can DCS 2.9's dynamic slots (pick an aircraft at an airbase, from its warehouse stock) replace fixed slots, with the engine in control? The mission has dynamic slots at three blue bases, and the probe sets them up differently:

| Base | Hornets | What it tests |
|---|---|---|
| Khalkhalah | 4 | The normal case: pick, spawn, fly, land. Does the stock go down and back up? |
| Tiyas | 2, refused by the Hooks | Does DCS ask `onPlayerTryChangeSlot` about a dynamic slot, and can the engine refuse it? |
| Marj Ruhayyil | 0, then 2 from the F10 menu | Is an empty base hidden or blocked? Does a stock change during the mission reach the slot list? |

The probe also spawns **Join Me**, two Hornets orbiting 3 nm north of Khalkhalah at 15,000 ft, with #2 a Client unit added at runtime. Can it be joined in the air?

The fixed FA-18C slot from Run 8 is still there, to compare.

**Setup**
1. Copy the repo to the server as before (new: `tools/slots_probe.py`; changed: the Hooks, the mission builder).
2. **Reinstall the Hooks** (they now report every slot attempt as `slot_try`) and restart the DCS server:
   ```bash
   cp "$REPO/lua/hooks/campaign_hooks.lua" "$SSG/Scripts/Hooks/"
   ```
3. Rebuild the missions; this now also writes `campaign-slots.miz`:
   ```bash
   cd "$REPO" && python3 -m tools.build_test_missions --server 'C:\dcs-dynamic-campaign' \
     --template "$SSG/Missions/a2a.miz" --out "$SSG/Missions"
   ```
   Expect `campaign-slots.miz: patched: ... dynamic slots at 18, 39, 23`. Add `campaign-slots.miz` to the server's mission list.
4. Start the probe, then load `campaign-slots.miz` fresh:
   ```bash
   cd "$REPO" && python3 -m tools.slots_probe 2>&1 | tee run9.log
   ```
   Expect `HELLO hooks`, `RULES slots at Tiyas ... refused`, then once someone is connected (the server may be paused until then) `HELLO mission`, `SPAWN Join Me ...` and `STOCK Khalkhalah: 4, Tiyas: 2, Marj Ruhayyil: 0`.

**Steps**
Note what the slot screen shows at each step; screenshots help.
1. **The slot list.** Connect and stay in spectators. Look for the dynamic slots tab (the slot screen's tabs, or the map view).
   - Which bases are listed, and with what Hornet counts? Is Marj Ruhayyil listed with 0, or missing?
   - Is **Join Me** listed among the normal slots? (Probably not: DCS may not allow adding slots at runtime.)
2. **Khalkhalah.** Pick a Hornet there (cold start is fine; try "Spawn Hot" too, later). Expect `HOOKS slot_try` and `HOOKS player_slot` lines with `entry`, and `EVENT birth` with `player` and `place`.
   - Where did you spawn: on the ramp or in a shelter?
   - Expect `STOCK Khalkhalah: 3`.
   - Can you choose the loadout, fuel and livery in the dialog? Are loadouts limited (munitions are unlimited in this mission)?
3. **Take off, fly a circuit, land at Khalkhalah, shut down.** Expect `takeoff`, `land` and `engine_shutdown` events. Does the stock go back to 4 on landing, on shutdown, or only when you leave the jet? Then go back to spectators and note what happens to the jet and the stock.
4. **Tiyas.** Try to pick a Hornet there. Expect a refusal with the chat message "P2 TEST: slots at Tiyas are refused by the campaign." and `HOOKS slot_denied`. If you get in anyway, that's a result too: send the `slot_try` line, which tells us how to recognise a dynamic slot.
5. **Marj Ruhayyil.** In a jet at Khalkhalah, pick F10 > Other > Campaign > **Marj Ruhayyil: add 2 Hornets**. Go back to the slot list: does Marj Ruhayyil now offer 2 Hornets? Pick one if it does.
6. **Khalkhalah empty.** F10 > Campaign > **Khalkhalah: set Hornets to 0**. Does Khalkhalah disappear from the list or show 0? What happens to someone already in a jet there?
7. **Join Me.** If it was listed in step 1, take it. Do you start in the air in #2's seat, next to the AI lead?

### What to send back
- `run9.log`.
- For each step, what the slot screen showed and what happened; screenshots of the dynamic slot list help.
- The server's `dcs.log` lines with `CAMPAIGN` or `[campaign]` if anything failed.

### Results (2026-11-19, FA-18C, Linux dedicated server)
- **Slot list:** dynamic slots have their own tab listing every blue base with dynamic spawn, including one with no stock (Marj Ruhayyil). An empty base offers no aircraft.
- **Stock controls what can be picked, live:** after the F10 menu gave Marj Ruhayyil 2 Hornets mid-mission, the slot list offered them and the spawn worked.
- **Spawning** at Khalkhalah: loadout, fuel and livery are chosen in the dialog; the jet spawned in a shelter; stock went 4 → 3.
- **Leaving the jet** (to spectators, on the ground) removes it and puts the stock back (3 → 4) at once.
- **What the engine sees:** `birth` with the player's name, the type, `place` (the base) and a group named `<base>_<type display name>_<n>` (e.g. `Khalkhalah_F/A-18C Lot 20_3`, unit `..._3-1`). The Hooks get `player_slot` with a runtime unit id as `slot` (e.g. `1000004`) that isn't in `getAvailableSlots`.
- **Refusing is not possible up front:** DCS does **not** call `onPlayerTryChangeSlot` for dynamic slots (no `slot_try`), so the Tiyas refusal never ran. Control has to come from the stock (0 = nothing to pick), or after the fact (e.g. `net.force_player_slot` back to spectators).
- **No Client slots at runtime:** `coalition.addGroup` rejects a group with a `Client` unit (Join Me), so joining a flight in the air needs slots written into the .miz.
- Not checked yet: when stock comes back after a flight (landing, shutdown, or leaving the jet), and what happens to a player in a jet when their base's stock is set to 0.

## Run 10: ground movement at scale (`campaign-smoke.miz` + `tools.convoy_probe`), proof P3
Single player on your PC. Questions: can the engine get road routes from DCS, do convoys drive them, can a convoy be taken out of DCS mid-route and put back without losing its way, and does it stay smooth with many convoys moving?

The probe picks road start and end points 8–20 nm apart within 30 nm of Khalkhalah, asks DCS for the road route (`land.findPathOnRoads`), and spawns red convoys (BTR-80, BMP-2, T-72B and Ural trucks) in a column on the road, ordered to drive to the end "On Road" at 50 km/h. Every 4 minutes half of them are despawned and respawned 5 s later where they were. Convoys that arrive turn around. A `SUMMARY` line prints every 30 s.

**Steps**
1. **Default load (24 convoys of 8 = 192 vehicles).** `python3 -m tools.convoy_probe 2>&1 | tee run10a.log`, then start `campaign-dev/campaign-smoke.miz` and take the FA-18C (put it on autopilot or pause-free orbit; the jet doesn't matter).
   - Expect 24 `ROUTE` lines with the time DCS took to answer, then `ROUTES ... median N ms`.
   - Look at a few convoys: F10 map, then F7/F10 views on the trucks. Are they in a column on the road, driving towards their `Cnn end` label? Do any stop, turn back, or leave the road?
   - Note your frame rate (Ctrl+Pause shows it) before the convoys spawn and once they're all moving.
   - Let it run 15 game minutes (the `SUMMARY` lines count them): 3 respawn cycles. Keep DCS focused: single player pauses when it loses focus. Each `RESPAWN` should be followed by `RESUMED ... moving again N s after respawn`.
2. **Heavier load.** Stop the probe (Ctrl+C), restart the mission, and run `python3 -m tools.convoy_probe --groups 60 --vehicles 10 2>&1 | tee run10b.log` (600 vehicles). Frame rate and `sim speed` again, for 10 minutes.

**What the summary means**
- `off route`: how far each lead vehicle is from the route DCS gave the engine. Tens of metres = same roads. Kilometres = DCS chose a different way, so the engine can't predict where a convoy is from `findPathOnRoads`.
- `sim speed`: model time against wall time. Below about 0.95x, DCS is struggling.
- `bridge`: how long a simple query takes; large numbers mean the mission scripting is busy.
- `avg km/h` in `ARRIVED` lines: the real speed of a convoy on a 50 km/h order, for the engine's movement model.

### What to send back
- `run10a.log` and `run10b.log`.
- Frame rates: before, 24 convoys, 60 convoys.
- What you saw: columns on roads, anything stuck, turning around, or driving cross-country; and whether respawned convoys looked the same as before.

### Results (2026-11-18, single player, FA-18C)
- **Road routes:** `land.findPathOnRoads` returns a detailed polyline (150–1,700 points; 50–350 corners after thinning to 5 m), 10–200% longer than the straight line.
- **Convoys drive that route:** lead vehicles stayed within 15 m of it the whole time, and arrived 1–3 m from the end. The engine can predict where a convoy is from the saved route.
- **Speed:** 41–46 km/h end to end on a 50 km/h order (8-vehicle convoys).
- **Respawn mid-route:** moving again 1–2 s after being put back, in a column on the road.
- **Route queries stall the sim:** about 100 ms each (mostly the bridge's poll interval), some 0.7–1.0 s, felt as stutter. Routes must be computed outside play.
- **Scale:** 24 convoys of 8 (192 vehicles) moving: smooth, no frozen frames, sim speed 1.00x. 60 convoys of 10 (600 vehicles): a burst of 2–3 frozen frames (~0.4 s) every ~4 s, with the bridge stopped too, so it's DCS's cost for that many moving vehicles; frame rate ~240 → ~130. Ordering the route as point-to-point waypoints (`--orders points`) instead of "On Road" didn't remove it.
- 5 of the 60 convoys failed to spawn; cause not checked yet.

## Run 11: rebuild and reload the mission (`tools.restart_probe`), proof P4
On your PC, with your DCS hosting the mission (MULTIPLAYER → New server): `net.load_mission` only works on a server, but a hosted one counts. Question: can the engine write a new .miz with the campaign's date, time and weather, have the server load it, and carry on, with nobody restarting anything by hand?

Each rebuild moves the campaign clock on 6 hours from where the mission is, builds `campaign-next-a.miz` / `-b.miz` (alternating) next to your `a2a.miz` with the next weather in a cycle (overcast with rain → scattered cloud and fog → clear and calm), counts down 15 s, and has the Hooks load it. When the new mission connects, the probe asks DCS what it loaded and prints one `CHECK` line per item.

(On the dedicated server: `--template "$SSG/Missions/a2a.miz" --repo-path 'C:\dcs-dynamic-campaign'`, and `campaign-server.miz`.)

**Setup**
1. **Reinstall the Hooks** (new: `load_mission`, `mission_load` events), then restart DCS:
   ```bash
   cp lua/hooks/campaign_hooks.lua "$SG/Scripts/Hooks/"
   ```
2. Start the probe:
   ```bash
   python3 -m tools.restart_probe 2>&1 | tee run11.log
   ```
3. MULTIPLAYER → New server → host `campaign-dev/campaign-smoke.miz`. Expect `HELLO hooks`, `HELLO mission` and `MISSION Syria 2020-06-01 08:...` with the template's weather.

**Steps**
1. **First rebuild, from a slot.** Take the FA-18C. F10 > Other > Campaign > **Rebuild: +6 h, next weather**. Expect `BUILD ...`, `REQUEST load ...`, the countdown message in DCS, then `LOAD begin/end/start` lines, `HELLO mission ... new_run=True`, `MISSION ... 14:00`, 8 `CHECK` lines and `RELOAD 1: 8/8 checks ok; ... took N s`.
   - What happened to you: back at the slot screen, or the briefing? Did you have to do anything besides picking the slot?
   - Does it look like 14:00 with overcast and rain?
2. **Second rebuild, from spectators.** Stay in spectators and rebuild (take a slot to use the menu, then go back to spectators during the countdown). Expect 20:00, scattered cloud and fog. Is the server still running, not stuck on a loading screen or paused?
3. **Third rebuild, unattended.** Ctrl+C the probe and restart it with `--every-min 3`, then leave everything alone in spectators. Expect a rebuild every 3 game minutes; let it do 2 (02:00 clear and calm at night, then 08:00 overcast the next day). If the server pauses when nobody is in a slot, note it: scheduled restarts with nobody on are part of the question.

### What to send back
- `run11.log`.
- For each step: pass or what happened, how long the reload took, and what you saw as a client (kicked to the slot screen? disconnected? anything to click?).

### Results (2026-11-19, FA-18C, DCS hosting on your PC)
All three steps passed: rebuilds from a slot, from spectators, and unattended every 3 game minutes. Each new mission had the requested date, start time and weather (all `CHECK` lines ok), the engine carried on, and nobody had to do anything but pick a slot again. The only manual step was unpausing, because the server is set to start paused; unattended restarts need that setting off, or the Hooks to unpause (`Sim.setPause(false)`) after a load the engine asked for.

## Run 12: kneeboard pages (`tools.kneeboard_probe`), proof P5
On your PC, hosting the mission (MULTIPLAYER → New server), so you can leave the slot and take it again without restarting. Question: how can the engine get kneeboard pages to players?

- **Built into the mission:** `campaign-kneeboard.miz` carries a page for every aircraft (`KNEEBOARD/IMAGES`) and one for the FA-18C only (`KNEEBOARD/FA-18C_hornet/IMAGES`). Any rebuilt mission (P4) could carry the next session's pages this way.
- **In your own Kneeboard folder:** DCS scans `Saved Games\DCS\Kneeboard\<type>` when a cockpit is created (`Scripts/Aircrafts/_Common/Cockpit/KNEEBOARD/indicator/init.lua`). A player could save their flight's page there, e.g. downloaded from the war overview. Does it show without restarting the mission?

The probe writes "P5 PAGE A, version 1" into `Kneeboard/FA-18C_hornet` when it starts, and removes its pages when you stop it (Ctrl+C). Every page says what it is and when it was written.

**Steps**
1. `python3 -m tools.kneeboard_probe 2>&1 | tee run12.log`. Expect `MISSION ... 2 pages built in` and `FOLDER page A version 1`.
2. MULTIPLAYER → New server → host `campaign-dev/campaign-kneeboard.miz`. Take the FA-18C. Open the kneeboard (K; [ and ] turn pages; or the kneeboard's page list).
   - Which P5 pages are there: MISSION (every aircraft), MISSION F/A-18C, PAGE A version 1?
3. F10 > Other > Campaign > **Kneeboard: rewrite page A**, then **Kneeboard: add page B**. Look at the kneeboard again without leaving the jet: is page A still version 1, and is page B missing?
4. Go to spectators, then take the FA-18C again. Now: page A version 2 and page B?
5. Ctrl+C the probe; expect `CLEANUP removed 2 test page(s)`.

### What to send back
- Which pages you saw at steps 2, 3 and 4 (a screenshot of each P5 page helps).

### Results (2026-11-19, FA-18C, DCS hosting on your PC)
- **Pages built into the mission** show: the all-aircraft page (`KNEEBOARD/IMAGES`) and the FA-18C page (`KNEEBOARD/FA-18C_hornet/IMAGES`).
- **A page in the Kneeboard folder that's already on the kneeboard updates live** when its file is rewritten (page A, version 2, without leaving the jet).
- **A new page in the folder appears only on the next spawn** (page B needed leaving the slot and taking it again); no mission restart needed.

## Run 13: theater data (`tools.theater_probe`), proof P6
Single player. Question: can the map layer (airbases, towns, roads, bridges) be extracted from DCS well enough to build objectives and the links between them? It's a one-off extraction per map, not play, so stutters while it runs are fine.

The probe lists every airbase (runways, parking), converts the 1,182 places in `Mods/terrains/Syria/map/towns.lua` to map coordinates with DCS's own projection, ranks the places within 60 nm of Khalkhalah by size (scenery objects within 1 km), searches for bridges within 30 nm (scenery whose type name contains "bridge" or "most"), picks objectives (airdromes and the 40 largest places), links each to its 3 nearest, and asks DCS for each link's road route. It writes `build/theater/syria-probe.json` and a map image, `build/theater/syria-probe.png`.

**Steps**
1. `python3 -m tools.theater_probe 2>&1 | tee run13.log`
2. Start `campaign-dev/campaign-smoke.miz`, take the jet and keep DCS focused until `WROTE ...` (a few minutes).
3. Look at `build/theater/syria-probe.png`: are the objective towns sensible (real towns and bases rather than reservoirs and racetracks), do the links follow roads you'd expect, and are bridges where rivers and roads cross?

### What to send back
- `run13.log` (the image and JSON are in `build/`, I can read them).

### Results (2026-11-19): passed, with clean-up rules for the build
Everything came out of DCS in about 2 minutes:
- **Airbases:** 225 on the map, all reported as category 0 (airdrome), in 117 ms. 132 of them are helipads with names like `HS27`, `HL07`, `H_med_orig_01` (no runways, 1 to 3 parking spots). So helipads have to be told apart by having no runways, not by category. Khalkhalah: 2 runways (15/33, 2514 m), 59 parking spots.
- **Towns:** all 1,182 places converted in 578 ms; 118 within 60 nm. The size search took 11.8 s.
- **Bridges:** 165 within 30 nm in 7.5 s: 89 two-lane road, 49 four-lane road, 19 wooden, 8 rail. They sit where you'd expect: the Yarmouk valley in the south, and the wadis west of Khalkhalah.
- **Roads:** 199 of 210 links have a road route. That took 76 s in all (median 113 ms per route, longest 922 ms), so routes are computed once when the map layer is built and saved. Most links follow the road the straight line suggests; 30 are more than twice as long by road. The 11 without a route all touch helipads off the road network (in Lebanon, Israel, Jordan, and `HS27`).

Things the map layer build has to handle:
1. **Places aren't towns.** `towns.lua` lists landmarks next to towns: Umayyad Mosque, Ministry of Expatriates, Four Seasons Hotel, Damascus Tower and Central Bank of Syria all sit in central Damascus. Each counts as its own place, so Damascus filled 10 of the 40 objective spots. Places within about 2 km of each other need merging into one town, named after its largest member or a known town name.
2. **Size counts clutter.** The object counts include trash cans, market stalls and walls (`TRASHCAN_EU_SMALL` 11,892, `STREET_MARKET_2` 4,950). Counting only buildings (`*HOUSE*`, `*BUILDING*`) would rank towns better.
3. **Helipads are not airbases.** They're FARP or landing site candidates at best, and most links that went the long way round or found no road start at one.

## Run 14: briefing room, no mods (`tools.briefing_probe`), proof P19 part 1
Same server and paths as Runs 8 and 9 (`$SDCS`, `$SSG`, `$REPO`), with your own DCS joining as a client. The question: how much of "see the war in DCS, pick a flight, end up in its jet, maybe walk there" works with nothing installed on the player's PC?

The probe parks three Hornets at Khalkhalah, one per mock flight (Colt 1, Uzi 2, Enfield 3), labels them on F10, and takes chat commands. Chat starting with `-` goes to the server, and the other players don't see it.

**Setup**
1. Get the new code onto the server (changed: the Hooks, the mission bridge; new: `tools/briefing_probe.py`).
2. **Reinstall the Hooks** and restart the DCS server:
   ```bash
   cp "$REPO/lua/hooks/campaign_hooks.lua" "$SSG/Scripts/Hooks/"
   ```
3. Start the probe, then load `campaign-slots.miz` (from Run 9; the mission loads the bridge from the repo, so no rebuild needed):
   ```bash
   cd "$REPO" && python3 -m tools.briefing_probe 2>&1 | tee run14.log
   ```
   Expect `HELLO hooks`, then once you're connected `HELLO mission`, three `FLIGHT` lines and `SETUP done`.

**Steps** (screenshots help)
1. **What a spectator sees.** Connect, pick blue, and stay in spectators. Open the F10 map near Khalkhalah.
   - Do you see `P19: drawn for ALL`? `P19: drawn for BLUE only`? The red line north of the base? The three flight labels?
   - Can you see the parked Hornets (zoom in)?
   - Try once more after choosing no side at all, if the slot screen allows it.
2. **Chat from spectators.** Type `-help` and then `-flights`. Expect `CHAT` lines in the log and the replies in your chat. Did the other chat (if anyone is on) see your `-` lines?
3. **The server puts you in a jet.** Still in spectators:
   - `-join 1`: expect `JOIN ... create_client_aircraft returned`, then `HOOKS player_slot` and `EVENT birth`. Are you in a cold Hornet at Khalkhalah? Check the loadout (2 AIM-9, 2 AIM-7, 2 tanks) and fuel (about 60%).
   - `-spec` to go back to spectators (`net.force_player_slot`). Did it work?
   - `-join 2 hot`, then `-spec`.
   - `-join 3 air`: an air start (`isInAir`). Where do you appear, if anywhere?
   - If `-join` returns false or nothing happens, try `-join 1 cat=plane`, and send the log; it shows exactly what was sent.
4. **What the F10 map can carry.** Watch the `FRAME` lines (server frame times every 10 s) and your own frame rate (RCtrl+Pause) with the F10 map open, then closed:
   - `-draw 100`, wait for two `FRAME` lines; then `-draw 500`, `-draw 2000`.
   - `-churn 10` (redraw all every 10 s), then `-churn 2`. Do shapes flicker or lag on your client?
   - `-clear`.
5. **Walking.** `-join 1`, open the canopy, and press LCtrl+E three times to climb out.
   - Can you walk? Expect `EVENT ejection` and `WALKER` lines as you move. If there are none, type `-where` and `-near 100`.
   - Walk to Uzi 2's parked Hornet (the label is on F10). Within 15 m expect `REACH`, and the probe tries to put you in Uzi 2's jet.
   - Can you see other parked jets and the base around you while walking? Anything janky?

### What to send back
- `run14.log`, and what you saw at each step.

### Results (2026-11-19, runs 14 to 14d)
- **Hooks only load when DCS starts.** The first tries ran Hooks from 2026-11-18 and chat commands didn't work; a full server restart fixed it. Reloading a mission isn't enough.
- **F10 for spectators:** the drawings for everyone and the parked Hornets show to spectators. The blue-only label shows only once you've picked blue.
- **Chat commands work** from spectators: `onPlayerTrySendChat` gets every `-` line and the server answers with `chat_to`. Whether other players see the lines is unchecked (needs a second player). The server's own chat comes through the same hook; replies start with `> ` and the probe ignores player id 1, which stopped a feedback loop. Chat commands are now live only: an engine reconnect replayed old `-join` commands (Run 14d), so they're no longer queued.
- **`net.force_player_slot` into a mission slot works** for blue spectators (side 2), as often as you like. It doesn't work from neutral (side 0). `-spec` now keeps you blue.
- **The server can't put a player in a dynamic slot.** `DCS.create_client_aircraft` on the server creates and assigns the slot (with warehouse stock; the mission ships with none), but the client never enters, not even with Briefing → Fly. Even the opt-in client script, which asks DCS on the player's PC as the slot screen does, gets `spawnLocalPlayer` logged and nothing more.
- **Joining a mission Client slot works, with one command, using the client script** (`lua/client/campaign_client.lua`, Run 14d): `-slot 3` moved you into the `Ramp` Client Hornet parked cold at Khalkhalah, and `-enter` (the client script's `net.spawn_player()`) put you in the cockpit: `EVENT birth ... Ramp-1 place=Khalkhalah`. The same worked for the airborne Aerial-1 slot. Without the client script, the player clicks Fly after the move. The client script can't load DCS's slot-screen modules (Hooks run apart from the UI), so it doesn't try.
- **F10 load:** 2,600 shapes redrawn every 10 s cost the server nothing visible (11 to 12 ms frames). On the client: outside F10 it holds its 239 fps cap with a one-frame dip about every 30 s; with F10 open it drops to about 185 fps with dips. Fine when only changed shapes are redrawn, and not often.
- **Walking works for the player, but the server can't see where they are.** In the parked Hornet, LCtrl+E ×3 fires the ejection seat (`EVENT ejection`, then `landing_after_ejection` for a `pilot_f15_parachute`), and on the ground the player walks in first person wherever they like (videos: down the taxiway, into a shelter, up to a parked Hornet). The server's pilot object goes its own way: in Runs 14d and 14f it walked the same dead-straight line from the same start, at a steady 1.5 m/s, whatever the player did. So the walk is local to the player's PC, and the server can't tell when they reach a jet. When the probe's check did fire (14e, near the jet the player ejected from), moving the walking player to spectators, into slot 3 and `-enter` put them back in a cockpit.
- **Combined Arms works for getting to the jet** (Runs 14g and 14h). Combined Arms can't occupy infantry ("wrong vehicle type"; the manual lists infantry among the units you can't control), so the test used an armed Humvee (`Walker`, `playerCanDrive`) from a blue Tactical Commander slot (`artillery_commander_blue_2`). A unit a player drives is a mission unit, so the server follows it (positions every 2 s), and `getPlayerName()` on it returns the player while they're in it (`none` before and after). Driving it to Colt 1's parked Hornet triggered `REACH`; `force_player_slot` moved the player straight from the Combined Arms slot into the Ramp slot (`ok: True`, no spectator step), and the client script put them in the cockpit.
- **Of the infantry, only the Stinger soldier can be occupied** (Run 14i). Ten blue soldier types with `playerCanDrive` all spawned (M4, M249, M4 GRG, JTAC, Stinger, RPG, AK, AK ver3, Paratrooper AKS-74, WWII British); only `Soldier stinger` could be taken over (Combined Arms counts it as an air-defence unit, not infantry), the rest gave "wrong vehicle type". The server sees it like any mission unit: `getPlayerName()` names the player and its position follows them (it moved 10 m when they walked). But the player looks through the Stinger's sight the whole time, so it's no good for walking to a jet (F1 and F2 don't change the view).
- **The campaign window (dxgui) works** (Runs 14k/14l, client script version 2). The server sends it over RPC (`campaignWindow`: a title, lines and buttons), built from the stock UI pieces (DialogLoader, the in-mission Esc menu's skins). A button press reached the server (`client_click`), and the "Ramp" button put the player in the jet (force_slot, then the client script entered). A window hidden with `setVisible(false)` stops getting its hotkey, so the script shrinks it instead; you drag it by its title bar, which needs the skin's header (`headerHeight` 0 can't be dragged).
- **DCS's built-in browser doesn't work under Wine/Proton** (Runs 14k/14l). DCS ships CEF 106 (Chromium 106.0.5249.91) as `WebViewWidget`, the widget the Start Here page uses, which is grey on this PC too. The browser starts and fetches pages (the probe's HTTP server saw the request), but the renderer, the process that draws the page, hits a deliberate Chromium crash (`BREAKPOINT` in `libcef.dll`) as soon as it starts and exits within 0.25 s, so the window stays grey. DCS also stutters (about 170 ms hitches) while the widget is open. Tried without success: `cef_use_gpu = false` in `autoexec.cfg` (the renderer still crashes); `--disable-features=RendererCodeIntegrity`; `--single-process` (DCS crashes: the same breakpoint on its in-process renderer thread). DCS passes its own command-line switches on to Chromium (put them in the game's arguments), but forces `--log-severity=disable`. DCS loads every page through its own file system, so `data:` URLs fail (`Can't open file: /data:...`); a page has to come from a mounted folder or over HTTP. Not pursued: another Wine/Proton build (it would upgrade the DCS prefix, which every Lutris entry for DCS shares), and naming the failed check with CEF 106's symbols. Decision: the in-game UI is the dxgui window; the full war map is a normal web page from the engine, outside DCS.

- **Port 8088 belongs to the dedicated server** (Run 14j). Its web GUI posts to `127.0.0.1:8088/encryptedRequest`. With the probe's test web server on 8088, DCS got the probe's answer instead, shut down, and its watchdog restarted it every two minutes until the probe stopped. Anything the engine serves over HTTP must use another port.

**Design that follows:** the engine builds a Client slot into the mission for each player flight. A blue spectator is moved into it with `force_player_slot`; with the client script they're in the jet straight away, without it they click Fly. Dynamic slots aren't used for joining.

## Run 15: the campaign server (`campaign-smoke.miz` + `campaign.server`), backlog item 6

Single player on your PC, FA-18C, about 40 minutes. The first run of the [campaign server](server.md) in DCS: everything the bubble and flight demos did, in one process, on the campaign clock, with saving. The scenario is `khalkhalah`.

Distances are the real settings from `config/campaign.toml`, not the demos' short ones:
- **Formations** spawn within **20 nm** of you (60 s look-ahead, so about 26 nm when flying straight at them at 350 kt) and leave DCS beyond **25 nm**, after at least 90 s in DCS.
- **The SA-6** spawns within **21.9 nm** and leaves beyond **26.9 nm**.
- **AI flights** spawn within **60 nm** and leave DCS beyond **80 nm**, after at least 2 min in DCS. A ramp start spawns if its airbase is within 60 nm.

Nothing on the ground can reach you above 10,000 ft, except the SA-6, which can reach about 13 nm. Stay at **10,000 ft or higher**, and never go closer than **20 nm** to the SA-6.

### The scenario
| What | Where | Plan |
|---|---|---|
| **blue1** | 4 M-1 Abrams, 2 nm S of Khalkhalah | holds |
| **near1** | 2 BTR-80, 2 Ural (red), 3 nm N | holds |
| **armor1** | 4 T-72B, 4 BMP-2 (red), 13 nm N | holds; Blue CAS's target |
| **mech1** | 6 BTR-80, 2 Ural (red), 24 nm N | holds |
| **sa6** | SA-6 battery (red), 32 nm E | holds |
| **Red Ferry** | 2 MiG-29A, unarmed, weapons hold | T+0:00 air start 60 nm N at 20,000 ft. Orbits 35 nm N from about T+3:30 to T+18:30, then flies north and leaves the map at about T+26. |
| **Blue Ferry** | 2 F/A-18C, unarmed | Ramp start at the airbase closest to 100 nm away (Status names it in `Blue Hornets (<base>)`) at T+1:00. Flies to Khalkhalah and lands. |
| **Blue CAS** | 2 F/A-18C with Mavericks | Ramp start at Khalkhalah at T+5:00. Attacks armor1, then lands at Khalkhalah. |

**Where to look:**
- **Messages on screen:** the server announces every change, e.g. `Red Ferry: spawned` or `mech1: spawned, 8 vehicles`. They're also in the terminal as `FLIGHT` and `GROUND` lines.
- **The F10 map:** a label for every formation and flight. `[DCS]` means it's in DCS, and coloured red or blue; `[engine]` means it's data only. Grey means a formation not in DCS.
- **F10 > Other > Campaign > Status:** the campaign time `T+h:mm:ss`, and the magnetic bearing and range from you to every flight and formation, with altitudes, orbit time left, and each squadron's ready aircraft.

### Setup
1. In a terminal, from the repo (`~/PycharmProjects/dcs-dynamic-campaign`), write the waypoint cartridge into your DTC folder:
   ```bash
   python3 -m campaign.scenarios.khalkhalah "$HOME/Games/dcs-world/drive_c/users/tim/Saved Games/DCS/DTC"
   ```
   It writes `khalkhalah_test.dtc` with these waypoints:
   - **WP1:** 8 nm N of Khalkhalah. Watch Blue CAS from here; armor1 is 5 nm further north.
   - **WP2:** mech1, 24 nm N.
   - **WP3:** Red Ferry's orbit, 35 nm N.
   - **WP4:** Khalkhalah.
   - **WP5:** 12 nm E of Khalkhalah, which is 20 nm from the SA-6.
2. Start the server, with a fresh campaign. Leave the terminal open:
   ```bash
   python3 -m campaign.server --new --scenario khalkhalah
   ```
   Expect `new campaign: build/saves/campaign.json (scenario khalkhalah)`, then `listening on 127.0.0.1:7341; waiting for DCS`.
3. In DCS, open **Mission** and load `campaign-dev/campaign-smoke.miz` from your Missions folder (the same mission as Runs 5–7; `build/campaign-smoke.miz` copied there).
   - On the briefing screen, click **Open DTC**, import `khalkhalah_test.dtc`, and load it. Then press **FLY**.
   - In the jet, go to MENU (SUPT) → **MUMI**, check that **WYPT** is boxed, and let the transfer run. On the HSI you can then step through WP1–5.
4. You start about 4 nm south of Khalkhalah at about 10,000 ft. Turn on the autopilot or settle into a slow orbit right away.

### Steps
**1. Connect and start (T+0:00 to T+1:00).** Stay near the start point.
- Terminal: `HELLO mission run=... new_run=True map=Syria`, then `scenario khalkhalah set up: ...` and `saved build/saves/campaign.json`.
- On screen:
  - `Campaign server: scenario khalkhalah...` (already seen);
  - `blue1: spawned, 4 vehicles`, `near1: spawned, 4 vehicles` and `armor1: spawned, 8 vehicles`;
  - `Red Ferry: took off (not in DCS)`.
- Within about a minute: `Red Ferry: spawned`. It starts 64 nm from you and flies toward you, so it crosses 60 nm quickly.
- Status:
  - `Red Ferry: 2x FERRY enroute [DCS] 355M ~58 nm 20,000 ft`;
  - `Blue CAS: 2x CAS planned at T+5 min`;
  - `mech1: 8 veh [engine] 355M 28 nm`;
  - `sa6: 4 veh [engine] 077M 32 nm`.
- F10 map: blue1, near1 and armor1 labelled `[DCS]` in colour, with the vehicles on the map next to them. mech1 and sa6 are grey `[engine]`.
- ✅ Pass if: the formations within 20 nm are in DCS and the others aren't, and Red Ferry spawned in the air at its label.

**2. Pause (1 minute).** Note the `T+` time in Status, press **Pause** for one real minute, unpause, and check Status again.
- ✅ Pass if: the campaign time moved on by only the few seconds you were unpaused, not a minute.

**3. Blue CAS and Blue Ferry (T+1:00 to about T+12:00).** Fly to **WP1**: 355M, about 12 nm. Orbit there at 10,000 ft or higher.
- Just before you pass over the field: `mech1: spawned, 8 vehicles` (you're about 26 nm from it, heading at it).
- At T+1:00: `Blue Ferry: took off (not in DCS)`. Its `[engine]` label appears at its base, about 100 nm away, and moves toward Khalkhalah.
- When Blue Ferry comes within 60 nm of you, about 4–6 minutes later: `Blue Ferry: spawned`. Two clean Hornets appear in the air at its label. Check that they're at a sensible altitude, heading for Khalkhalah, and flying on normally.
- At T+5:00: `Blue CAS: spawned`. Two Hornets appear on the ramp at Khalkhalah (look on the F10 map, or F7 for AI aircraft views).
- Within about 5 minutes: `Blue CAS: took off from Khalkhalah`. Note the time.
- Blue CAS flies north past you and attacks armor1. Terminal: `EVENT unit_killed ...` lines. Status shows armor1's vehicle count going down.
- ✅ Pass if: Blue Ferry spawned in the air on its way in, and Blue CAS started on the ramp, took off, and attacked.

**4. Red Ferry, and formations leaving DCS (about T+12:00 to T+17:00).** Fly to **WP2** (mech1, 355M 16 nm), then on to **WP3** (Red Ferry's orbit, 355M 11 nm).
- Passing WP2: `blue1: aggregated, 4 vehicles`, once you're more than 25 nm from it and it has been in DCS for at least 90 s. Its label turns grey `[engine]`.
- Before WP3: `near1: aggregated, 4 vehicles`, at about 28 nm north of the field.
- Near WP3: radar (RWS, 40 nm scale) shows 2 contacts at about 20,000 ft. The MiGs are at their label.
- Status: `Red Ferry: 2x FERRY enroute [DCS] ... orbiting N min more`. Check it twice, a minute apart: N goes down by 1.
- ✅ Pass if: the formations behind you left DCS, and Red Ferry is orbiting where Status says.

**5. The SA-6, and Red Ferry leaving (about T+17:00 to T+27:00).** Fly to **WP5**: about 156M, 37 nm. **Stop at WP5 and orbit there.** Don't go further east.
- Along the way, armor1 and mech1 leave DCS: `armor1: aggregated, N vehicles` (with N being what Blue CAS left), and `mech1: aggregated, 8 vehicles`.
- About 11 nm before WP5, when you're about 26 nm from the SA-6 (21.9 nm plus the look-ahead): `sa6: spawned, 4 vehicles`. The RWR shows a `6` search radar off to the east (about 085M from WP5). At WP5 you're 20 nm away, outside its reach.
- After T+18:30, Red Ferry's orbit ends and it flies north. Once it's more than 80 nm from you: `Red Ferry: aggregated in the air`. The MiGs vanish, and the label stays as `[engine]` and keeps moving north.
- At about T+26: `Red Ferry: left the map (not in DCS): 2 aircraft back to the squadron`. Status shows `Red MiG-29s (off map): 8 ready`.
- ✅ Pass if: the SA-6 was up before you were within 22 nm, and Red Ferry finished its route in the engine.

**6. Landings (any time after about T+15:00).** Don't wait for these; check them when they happen.
- `Blue Ferry: landed at Khalkhalah`, then, after taxi and shutdown (up to 10 minutes), `Blue Ferry: recovered: 2 aircraft back to the squadron`.
- The same for Blue CAS, after its attack.
- Status: both Blue Hornets squadrons back to `8 ready`, or fewer if a Hornet was lost.
- ✅ Pass if: both flights landed and were recovered.

**7. Engine restart.** While flying, stop the server in the terminal with **Ctrl+C**. Expect `stopping` and `saved ...`. Within 20 s, start it again **without** `--new`:
```bash
python3 -m campaign.server
```
- Expect `loaded build/saves/campaign.json (scenario khalkhalah)`, then `HELLO mission ... new_run=False`.
- Nothing is duplicated: no second copy of the SA-6 or of any flight on the F10 map. Nothing vanishes.
- Status works, and the `T+` time carries on from where it was.
- ✅ Pass if: everything carried on as if the server hadn't stopped.

**8. Mission restart.** Restart the mission with **LShift+R**, or from the Esc menu. Reload the cartridge and do the MUMI transfer again if you want the waypoints.
- Terminal: `HELLO mission ... new_run=True`.
- On screen, again: `Campaign server: scenario khalkhalah...`.
- The formations near the start point spawn again: blue1 with 4 vehicles and near1 with 4. armor1 comes back with only what Blue CAS left of it. The `T+` time carries on and doesn't restart at 0.
- Flights that were airborne in DCS come back in the air where the engine had them. Flights that had finished stay finished.
- ✅ Pass if: losses and the clock survived the mission restart.

**9. Stop.** Exit the mission, wait 10 s, and then press Ctrl+C in the terminal.

### What to send back
- Tell me it's done. `build/logs/server.log` is on this PC, so I'll read it myself.
- For each step: pass, or what happened instead.
- For each air spawn (Red Ferry in step 1, Blue Ferry in step 3, any in step 8): did the jets appear at their label, at a sensible altitude and heading, and fly on normally?
- Anything that spawned, vanished or got stuck when it shouldn't have, with the `T+` time from Status.

### First try (2026-11-23): stopped at step 5, three bugs found
- **Worked:** set-up and messages; blue1, near1, armor1 and mech1 spawned and left DCS where expected; Red Ferry spawned in the air at T+0:03; Blue Ferry spawned in the air at T+3:12, landed, and was recovered.
- **Ctrl-C hung the server.** Since Python 3.12, `Server.wait_closed()` waits for every open connection, and DCS keeps its connections open. The server saved, stopped listening, and then waited forever. That also broke the mission restart: the restarted mission had nothing to connect to. Ctrl-C also killed `tee`, so the log ends at T+0:03:51. Fixed: connections are closed first; a second Ctrl-C quits at once; the server writes `build/logs/server.log` itself.
- **A target left DCS while an AI flight was attacking it.** The engine follows a flight in DCS by the waypoints it comes near (within 9 km). Blue CAS's egress point was 3 nm from its ingress point, so the engine counted the attack as done before the flight reached the target. Nothing kept a target in DCS for an AI attacker anyway; only players did. Fixed: an attack waypoint is passed only by reaching it; enemy formations in an attack zone spawn when the attacking flight in DCS comes within their spawn distance, and stay until it leaves the attack behind. Blue CAS now egresses 8 nm west.
- **Blue CAS's lead (Colt 2-1) went after the SA-6** (from your Tacview recording). You were orbiting across the SA-6's spawn and despawn distances, so it spawned and despawned five times, each time after the 90 s minimum. On its first spawn (T+6), Colt 2-1 left its route and flew to within 8 nm of the SA-6. The SA-6 left DCS at T+10:40, and Colt 2-1 turned back and fired its Mavericks at armor1 (T+14 to T+15). Colt 2-2 attacked armor1 all along. Nothing had tasked the lead against the SA-6: with ROE weapons free, the AI goes for targets of opportunity. Fixed, to check in DCS: flights other than fighters (CAS, SEAD, strike) now use ROE open fire, so they only engage what their tasks name; fighters stay weapons free, ferries weapons hold.

### Second try (2026-11-23): passed, through step 8
From `build/logs/server.log` and Tacview. The run ended at T+14, so Red Ferry leaving the map and the landings weren't seen this time; Blue Ferry's landing and recovery passed on the first try.
- **Ctrl-C:** three clean stops (`saving and closing`, `saved`), each within a second.
- **Engine restarts** (T+0:33 and T+12:21): `new_run=False`, mission and Hooks resumed their runs, and a kill that happened while the server was down (armor1's second BMP-2) was replayed and counted.
- **Mission restart** (T+13:51): `new_run=True`; every formation and flight was taken back into the engine and respawned: armor1 with its 2 surviving vehicles, Blue CAS with 1 aircraft, all three flights in the air where the engine had them. The clock carried on.
- **ROE open fire:** both Colt 2 jets flew straight to armor1; neither went for the SA-6, which was up from T+6:30 to T+10:51 while you were within 22 nm of it.
- **The target stayed in DCS:** armor1 stayed spawned while you were up to 30 nm from it (beyond its 25 nm) with Blue CAS attacking. Blue CAS killed 6 of its 8 vehicles.
- **Colt 2-2 flew into the ground** at T+10:22: a 55° dive from 9,500 ft, Maverick fired at 2,800 ft above the ground, no pull-out. Not shot down. A DCS AI attack-profile problem; logged in [air](air.md#not-done-yet).

## Run 16: build the Syria map layer (`tools.extract_theater`), backlog item 7
Single player, about 10 minutes. Builds `data/theaters/syria/map.json` from DCS: airbases, towns, military sites, bridges and road links within 100 nm of Khalkhalah ([theater](theater.md)). It's a one-off extraction, so stutters are fine.

1. In the repo: `python3 -m tools.extract_theater`. It prints `listening on 127.0.0.1:7341`.
2. In DCS, start `campaign-dev/campaign-smoke.miz` and take the jet. Keep DCS focused until the terminal prints `WROTE` and DCS shows "Map layer: done." (a few minutes).
3. Exit the mission.

### What to send back
- Tell me it's done. I'll read the terminal output you paste (or it's enough that `WROTE` appeared), `map.json` and the picture, `build/theater/syria-map.png`. Have a look at the picture yourself: are the towns real towns, and do the links look like the roads you'd drive?

### Results (2026-11-23): passed
`map.json` came out with 31 airbases, 60 towns, 26 military sites and 75 bridges within 100 nm of Khalkhalah, and 136 links, 6 of them without a road route (all touching Zarqa, Al Qusayr or Shayrat airbases: their nearest road point is probably on a road that doesn't join the network). The links follow the real road network; Damascus is one town; the landmarks are gone. Place names with stray symbols (`SAA 171th Brigade%`) are now cleaned up.

## Run 17: the whole map, with a scenery survey (`tools.extract_theater` again)
Run 16 only covered 100 nm around Khalkhalah and the 60 largest towns there. This run covers the whole map (Turkey to the Negev, Cyprus to H3), every town with at least 800 buildings, and airfields DCS reports no runways for (At Tanf, Kharab Ishk). Its scenery search also counts every scenery type and keeps the positions of anything that looks like infrastructure, for the next step. **Expect about 30 minutes**; progress lines show how far it is. If it's interrupted, run it again: what DCS already answered is kept.

1. `python3 -m tools.extract_theater`
2. Start `campaign-dev/campaign-smoke.miz`, take the jet, keep DCS focused and unpaused until `WROTE` (the bridge only answers while the mission runs).
3. Tell me it's done; I'll read `map.json`, `build/theater/syria-map.png` and `build/theater/syria-scenery.json`.

### Results (2026-11-24): passed
The whole map in about 15 minutes: 81 airbases (every one labelled on the F10 map, plus Ercan, Lakatamia, Nicosia and Kedem), 283 towns, 30 military sites, 345 bridges and 446 links (14 without a road route: the sea to Cyprus, Zarqa, Kahramanmaras). The survey found 144 infrastructure-looking scenery types; the rules now make 217 sites of them (refineries, power plants, substations, fuel depots, dams, cement works and industrial areas), and Natural Earth adds borders, rivers and lakes. An offline rebuild takes 2 s.

## Run 18: water (`tools.extract_theater` once more)
Same steps as Run 17. Everything else comes from the cache; this run only asks DCS for its surface type on a 1 km grid over the whole map (about 760,000 points in 22 queries, a short stutter each). It writes `data/theaters/syria/water.json`, and the picture then shows the sea and lakes as DCS has them.

### Results (2026-11-24): passed
873 × 873 cells of 1 km, 26 % water: the Mediterranean coast (matching the F10 map), Lake Assad, the Sea of Galilee, the Dead Sea, the Atatürk reservoir, and small reservoirs inland. `water.json` is 20 KB. The first picture was drawn before `water.json` was written; fixed.

## Run 19: Southern Syria on the campaign server (`campaign.server --scenario southern_syria`)
Single player, FA-18C, about 15 minutes. The first run of a scenario built from the map layer: do its formations spawn where the scenario puts them, and do the Syrian SAM types (SA-2, SA-3, SA-11, SA-8, EWR) spawn and work? The smoke mission starts you 4 nm south of Khalkhalah, which is a red airbase inside the IADS, so **turn on Options > Gameplay > Immortal** (single player only) for this run.

1. From the repo: `python3 -m campaign.server --new --scenario southern_syria --ghost 331/28`
   The ghost sits on Damascus (331°M, 28 nm from Khalkhalah), so the Damascus SAM belt spawns although you're nowhere near.
2. Start `campaign-dev/campaign-smoke.miz`. Expect the message `Campaign: Southern Syria. Coalition holds 120 objectives, Syria 140.` and the `GHOST 1` label over Damascus.
3. Within a minute the terminal lists `GROUND ... spawned` lines: around you (Khalkhalah's SA-8 and AAA, the SyADF 159th Regiment's SA-3 and SA-6 6 nm away), and around Damascus (SA-2s, SA-3s, the SA-11). The bubble caps DCS at 300 vehicles, so not everything near Damascus will fit; that's expected.
4. Open the F10 map: are the SAM sites spread out around their sites (not stacked, not in water), and do they look complete (launchers plus radars)?
5. Fly toward Damascus (about 331°M) at 20,000 ft for a few minutes: your RWR should light up with SA-2, SA-3, SA-6, SA-11 and SA-8 radars, and with Immortal on, missiles may come at you; that's the point.
6. F10 > Other > Campaign > Status: the squadrons, and the formations in DCS with bearing and range.
7. Exit the mission, then Ctrl-C the server.

### What to send back
Tell me when it's done; I'll read `build/logs/server.log`. Anything that failed to spawn, sat in a strange place, or didn't fire.

### Results (2026-11-24)
- The scenario loaded, the message showed, and the ghost was placed on Damascus. In 1.5 minutes 44 formations spawned, which hit the 300-vehicle cap: the Damascus SA-2s (2 of 3, the third didn't fit under the cap), SA-3s and SA-11, the 159th Regiment's SA-3 and SA-6, the Shahba SA-2, SA-8s, AAA, the Shebaa EWR and the SAA brigades. No spawn failures.
- Nothing spawned in water, **but formations in towns spawned inside buildings** (an SA-2 launcher and a P-19 radar among houses). The map layer knows where towns are, not where their buildings stand. Fixed: before its first spawn, a formation moves to the nearest clear ground (Run 20).

## Run 20: formations on clear ground
Single player, FA-18C, about 10 minutes. Before a formation first spawns, the engine asks DCS for the nearest spot with room for its layout: no buildings, statics or units in it, no water or runway under it, and not steep. It searches up to 3 km away. The formation stays at that spot from then on. The search runs in the mission, so how long it takes matters: watch for a stutter when the first formations spawn. Immortal on again.

1. From the repo: `python3 -m campaign.server --new --scenario southern_syria --ghost 331/28`
2. Start `campaign-dev/campaign-smoke.miz`. The terminal now shows `sited <formation> <n> m from its placement (clear ground)` before most town formations spawn. A `no clear ground within 3000 m` warning would mean a site that couldn't be fixed.
3. Did the first seconds stutter (the searches)? A short hitch is fine; a freeze of several seconds is not.
4. F10 map, then F11/external view on a few: `Damascus defence`, `Mezzeh air defence`, the Damascus SA-2s and SA-3s, `Khalkhalah air defence` (it was at the airbase's centre: now not on a runway). Are they all on open ground, not in or touching buildings?
5. Exit the mission, then Ctrl-C the server. Then do steps 1 and 2 again **without** `--new` (the campaign loads from the save): they should spawn at the same spots, with no `sited` lines.

### What to send back
Tell me when it's done, with a screenshot of anything still inside a building and whether there was a stutter. I'll read `build/logs/server.log`.

### Results (2026-11-24)
- Nothing in buildings any more, and the formations came back to the same spots after a restart.
- **But nothing stayed in the city proper.** The group needed a circle with room for its whole layout: 350 m across for a SAM or AAA site. A city has no such hole, so city defences moved 1–1.8 km out to the edge, and the SyADF 159th Regiment's SA-3 moved off its own revetments. Fixed: each vehicle now looks for clear ground by itself (Run 21).
- One vehicle stood in an orchard. DCS has no scripting query for trees, so siting can't see them. A vehicle under trees can still drive and shoot.

## Run 21: each vehicle on clear ground
Single player, FA-18C, about 10 minutes, Immortal on. Siting works per vehicle now. Each vehicle of a formation's layout moves to the nearest spot within 1 km that has nothing within 20 m: no building, static or unit, no water or runway under it, not steep, and no other vehicle's spot within 15 m. City defences should stay in town, in streets, squares and lots.

1. From the repo: `python3 -m campaign.server --new --scenario southern_syria --ghost 331/28`
2. Start `campaign-dev/campaign-smoke.miz`. The terminal shows `sited <formation>: <n> vehicles, moved up to <m> m` lines. A `found no clear ground` warning means some vehicles stayed where the layout put them.
3. Was there a stutter at the start? There are more searches now, though each is smaller.
4. F10 map, then F11/external view: `Damascus defence`, `Mezzeh air defence`, `Harasta defence`, the Damascus SA-2s and SA-3s. Are they in town now, with no vehicle inside or touching a building?
5. Exit, Ctrl-C the server, then steps 1 and 2 again **without** `--new`: same spots, no `sited` lines.

### What to send back
Tell me when it's done, with screenshots of anything inside a building or anything that looks wrong for a city. I'll read `build/logs/server.log`.

### Results (2026-11-24)
Passed. 44 formations were sited in their first 30 s with no stutter reported. Each formation's farthest-moved vehicle went a median of 50 m and at most 500 m, and every vehicle found clear ground. City defences stayed in town. One SA-13 overlapped a roadside fence: siting doesn't see fences and walls, just as it doesn't see trees (backlog: minor improvements).

## Run 22: the ground war in DCS (`campaign.server --scenario southern_syria`)
Single player, FA-18C, about 30 minutes, Immortal on. This is the ground war's first time in DCS. The coalition's 3rd BCT at King Hussein Air College attacks El Taebah, a Syrian border town, from the start. In DCS its battalions should:
- drive north on the road at about 25 km/h;
- stop about 1 nm short of El Taebah;
- fight the town's garrison, which exists only in the engine for now;
- take the town and drive in.

A ghost on El Taebah keeps it all in DCS. The war runs on DCS's clock, so time acceleration speeds it up.

1. From the repo: `python3 -m campaign.server --new --scenario southern_syria --ghost 201/35`
   The ghost is on El Taebah, 201°M 35 nm from Khalkhalah.
2. Start `campaign-dev/campaign-smoke.miz`. Within a minute the terminal logs `Coalition attacks town_el_taebah with ...` (the order) and `spawned` lines for the 3rd BCT's battalions (`blue_tank_bn_*`, `blue_mech_bn_*`).
3. F10 map: find the blue groups south of El Taebah, near the `GHOST 1` label. They should start moving north within a minute or two. Leave the F10 map open, then **Ctrl+Z** for time acceleration, to ×4 or ×8 (Ctrl+Shift+Z steps back down).
4. Watch until the terminal and a message say `Coalition attacks El Taebah` (the battalions arrived and stopped short), then, an hour or two of campaign time later, `Coalition wins at El Taebah` and `Coalition takes El Taebah`. Note whether the groups drove on the road, where they stopped, and whether they drove into town after the capture.
5. F10 > Other > Campaign > Status: the `Front:` and `Moving:` lines at the end.
6. Back to ×1, then fly over (201°M about 31 nm from where you start) and look at the column from the outside view: driving in a column on the road, not stuck, not off in the fields.
7. Exit, Ctrl-C the server. Run step 1 again without `--new`, start the mission again, and check on the F10 map that the battalions are where they were (or further on), not back at their start.

### What to send back
Tell me when it's done, with anything that looked wrong: groups not moving, stuck, off the road, or messages that made no sense. I'll read `build/logs/server.log`.

### Results (2026-11-24)
- **Passed:** the groups spawned and drove along the road. The first attack was the 1st BCT's armoured battalion from Ramtha, not the 3rd BCT.
- **Save bug:** every autosave failed (`can't save a dict key of type method`): `GroundWar.name()` hid the system's `name`. Fixed, with a test that saves the whole scenario.
- **No capture:** the attack started at T+1:27 and the run ended at T+1:37, before the first hourly fight. The town looked empty because garrisons weren't in DCS yet. Continued offline, the coalition takes El Taebah at T+4:00.
- **Found offline:** Syria sent 30 battalions to El Taebah, most on loops of 10–15 towns.
- **Movement in DCS** (backlog item 8): the artillery led; one 15-vehicle column per battalion; everyone on the same road; on the road to the end.
- **Changed after the run:** garrisons are formations that spawn in DCS (within 8 nm); defenders deploy on the edge of a threatened objective; attackers stop 3 km short; reserves are the nearest few, by road, with no long detours; hourly battle reports in messages and Status.

## Run 23: a defended town (`campaign.server --scenario southern_syria`)
Single player, FA-18C, about 40 minutes, Immortal on. Same attack as Run 22, now with El Taebah's garrison in DCS. Start a new campaign: saves from before this run have no garrison formations.

1. `python3 -m campaign.server --new --scenario southern_syria --ghost 201/35`. The ghost is on El Taebah.
2. Start `campaign-dev/campaign-smoke.miz`. Expect `spawned gar_town_el_taebah_1` and, in Status (F10 > Other > Campaign > Status), a `Garrisons: 121, N in DCS` line. There should be no `save failed` lines; there should be a `saved` line about every 30 seconds.
3. Fly to El Taebah (201°M, 35 nm). From the outside view (F2 on red units, or F10 with all units shown), check the garrison: 4 strongpoints of mixed infantry (AK, AKS-74, RPG) with a BTR-80 or ZU-23, round the edge of town about 750 m (0.4 nm) from the centre and facing out, not inside buildings. A save from before this change moves its garrisons to the edge on their next spawn.
4. Ctrl+Z to ×8. When the Coalition battalion comes near, Syria's formations at El Taebah, if any, should move to the town's southwest edge, facing it. The attackers should stop about 1.6 nm (3 km) short, then drive into town across country.
5. Each game hour you should get `El Taebah, hour N: Coalition attackers at X%, Syria defenders at Y%`, and Status should show the battle with both percentages. Note whether the battalion and the garrison actually shoot at each other in DCS, and who loses what.
6. Wait for `Coalition takes El Taebah` (about 3 game hours after the attack starts; ×8 is about 25 minutes). The Syrian garrison should disappear and a small Coalition one appear.
7. Exit, Ctrl-C, run step 1 without `--new`, start the mission: the town should still be the Coalition's, with its garrison.

### What to send back
Anything that looked wrong, especially: the garrison inside buildings or missing, attackers driving through the town without fighting, and reinforcements coming from far away. I'll read `build/logs/server.log`.

### Results (2026-11-24)
- **Passed:** El Taebah's garrison spawned and was sited (24, moved up to 50 m). The coalition battalion fought it in DCS and killed all 24 between T+1:28 and T+1:40, and the town was taken at T+2:00 with a coalition garrison in its place. The hourly battle reports came up as messages. The run saved cleanly, and after a restart without `--new` the town was still the coalition's, with its garrison.
- **Changed during the run:** the garrison spawned in the middle of town, because the edge layout applied only to battalions. Garrisons now stand in strongpoints round the town's edge (estimated from its size), and were on the edge after a restart. A town is now taken as soon as nothing defends it, not at the next hour. Garrison infantry is a mix (riflemen, RPG, machine guns); MANPADS were tried and taken out again (backlog item 8).
- **Not yet seen in DCS:** the mixed infantry, and battalions deploying on the edge of a threatened town (El Taebah had none).

## Run 24: planned AI flights in DCS (`campaign.server --scenario southern_syria`)
Single player, FA-18C, about 45 minutes, Immortal on. The planner and the air war are now in the campaign server: both sides plan flights from the war, and the AI flies them. Flights near a player (or a ghost) are in DCS; the rest fly in the engine. Two ghosts: one on Prince Hassan, the Hornets' base, to see ramp starts, and one on El Taebah, at the front, to see missions arrive.

1. `python3 -m campaign.server --new --scenario southern_syria --ghost "Prince Hassan" --ghost 201/35`
2. Start `campaign-dev/campaign-smoke.miz`. Expect `PLAN blue T+0h: ...` and `PLAN red ...` lines listing missions (CAP, CAS, BAI, SEAD, STRIKE). Open F10 > Other > Campaign > Status: the first lines list the next flights to take off (e.g. `CAS 4: 2x CAS FA-18C_hornet from Prince Hassan, takeoff T+0:20`), and the end has `Air:` and `Planned flights:` lines.
3. **Ramp starts.** On the F10 map, look at Prince Hassan (147°M, 63 nm from Khalkhalah) when a Hornet flight from there is due. It should appear on the ramp, taxi and take off within about 10 minutes. Expect `spawned fl:blue_..._N` and `takeoff` events in the terminal.
4. **Missions at the front.** Ctrl+Z to ×4. Watch flights arrive near El Taebah (201°M, 35 nm): CAS and interdiction flights attacking formations, SEAD flights going for SAM sites, CAPs orbiting. Note whether they attack what they were sent at, and whether red fighters come up to meet them.
5. **Landing.** Follow one flight home on the F10 map (or from the outside view): it should land at its own base and be recovered (`recovered: N aircraft back to the squadron`). A flight whose base DCS doesn't know flies there instead (a warning names it).
6. Fly yourself too: take off and fly towards El Taebah, so flights spawn around you as they come within 60 nm. Check they appear in sensible places, at sensible altitudes and headings, not on top of each other.
7. Exit, Ctrl-C. Restart without `--new` and the two `--ghost` options, start the mission: flights should carry on (planned ones still planned, airborne ones in the air where they were).

### What to send back
Anything that looked wrong: flights stuck on the ground, flying odd routes, attacking the wrong things, landing at the wrong base, or messages that made no sense. I'll read `build/logs/server.log`.

### Results (2026-11-25)
About 20 minutes (to T+0:54), from a new campaign.
- **Passed:** both sides planned from the start (blue: CAP over the front, CAS at El Taebah, then strikes on Sayqal, Tha'lah and Khalkhalah; red: CAPs) and planned again each hour. The Status page listed the next flights. Flights spawned on the ramp when due and took off within 2 to 11 minutes: CAP 2 (F-15C, Ramat David), CAP 19 (MiG-29A, Sayqal), SEAD 5 (Hornets, Prince Hassan) and CAS 4 (A-10C, King Hussein Air College). Saves had no errors. Nothing in the plan looked wrong.
- **Seen:** the first CAPs met over the front. Both MiG-29s were shot down, then both F-15Cs a minute later; the log doesn't say what killed them.
- **Not yet seen in DCS:** SEAD and CAS flights reaching their targets (the run ended before they got there), landing and recovery, and the restart (step 7).

## Run 25: cartridges in the mission, and AI wingmen (`tools.wingman_probe`), proof P20
Host from your DCS (MULTIPLAYER > New server), FA-18C, about 30 minutes. The jets start hot (engines running), as player flights will; `--cold` parks them cold instead. For the mission rebuilt each session ([planner](planner.md) section 5): each Client unit's cartridge is built into the .miz and should load itself, and seats players don't take are AI.

1. `python3 -m tools.wingman_probe`. It builds `campaign-dev/campaign-p20.miz`. Host it.
2. **Cartridge, mixed group.** Take **P20 Mixed** (Enfield 2-1; Enfield 2-2 is AI in your group). Open the DTC window (RShift+RCtrl+K): is cartridge `p20_mixed` listed and loaded? Count the waypoints on the HSI: **4** (east of the field) means the cartridge loaded itself on a hot start, **2** (north) means only the mission route. Does your AI #2 spawn beside you with its engines running, and answer F1 wingman commands? Take off and see whether it joins you.
3. **Cartridge, solo group.** Leave the slot, take **P20 Solo** (Enfield 3-1). The same check, expecting **6** waypoints (south) and cartridge `p20_solo`.
4. **Separate wingman, ramp.** Still on the ramp in P20 Solo: F10 > Other > Campaign > *Wingman on the ramp, Follow*. Where does it park? It spawns hot: does it take off before you, wait for you, or join you once you're airborne? Then *Remove wingman* and try *Wingman on the ramp, Escort*.
5. **Separate wingman, air.** Airborne, at about 15,000 ft: *Wingman in the air, Follow*. Does it hold formation through turns and climbs? Then *Wingman in the air, Escort*: the same checks. (Whether an escort engages enemy fighters is left for a campaign run.)
6. Ctrl-C the probe.

### What to send back
For each step: the waypoint count and whether the DTC window showed the cartridge; how each wingman behaved (positions, formation, takeoff timing, whether it fought). The probe prints births, takeoffs and losses of P20 aircraft.

### Results (2026-11-26, first try)
Hosted from your DCS, hot start.
- **Changed before it worked:** the Client slots were greyed out in the slot list. Khalkhalah had limited aircraft and no Hornets in stock; the probe now gives airdromes with Client groups unlimited aircraft (the real build must stock them). Board numbers were the same for both groups (101) and are now unique.
- **Passed:** a cartridge built into the .miz loads itself on a hot start: P20 Mixed showed `p20_mixed` loaded with 4 waypoints, P20 Solo `p20_solo` with 6. The AI #2 in a Client group spawned beside the player and answered wingman commands normally. A separate AI wingman spawned in the air beside the player with Follow stayed with them and kept formation.
- **Failed:** the ramp wingman spawned in an empty hardened shelter on the far side of the field, too small for a Hornet (part of the wing through the wall), and was destroyed at once, three times (`dcs.log`: engine startup, then "ai abort mission" 5 s later, then ejection). Players have hit the same with some slots. DCS's parking list doesn't give sizes, and the campaign server preferred shelters for fighters. Now spots are checked as the Mission Editor does: the Hooks `stands` command reads each stand's width, length and height, the mission `type_size` query the aircraft's, and only spots it fits are used (no shelters if the sizes can't be read). The probe prints what it chose. To fly again: step 4, after copying the new `campaign_hooks.lua` into Saved Games.
- **Second try (ramp wingman):** the Hooks read Khalkhalah's stands with their sizes (55 stands; the Hornet's box is 11.8 m span, 17.1 m long, 5.5 m high), and 32 of the 56 free spots fit it. The wingman spawned hot in an open spot 99 m from the player, and wasn't lost.
- **Ramp wingman, Follow:** both it and the player were in open spots, not shelters. It taxied to the runway, lined up, and held there waiting for the player instead of taking off.
- **It blocks the runway** while it holds (Khalkhalah's runway is narrow): the player, other players and AI flights at that base can't use it until the player passes.
- **Not reported yet:** whether it takes off after the player and joins up, and the Escort variants. Next: *Wingman parked, starts when you move*: parked cold and switched off, told to Follow, and started when the player starts to taxi (faster than about 4 kt). Does it start up, taxi and take off behind the player, and join?

## Run 26: a war map in a native DCS window (`tools.warmap_probe`), proof P21
Host from your DCS (MULTIPLAYER > New server), about 15 minutes. The opt-in client script (version 3) opens a window with DCS's own map widget, the one Instant Action's editor and the in-game DTC manager use, and draws a made-up war around Khalkhalah on it. It now also works for the host of a server hosted from DCS: the Hooks call it directly, since DCS can't send RPC to itself.

1. Install the new Hooks and client scripts, then restart DCS (both load at DCS start):
   ```bash
   cp lua/hooks/campaign_hooks.lua lua/client/campaign_client.lua "$SG/Scripts/Hooks/"
   ```
2. `python3 -m tools.warmap_probe`. Host `campaign-dev/campaign-p20.miz` (any mission works). On load the probe should print `CLIENT player id 1 has the client script (version 3)`.
3. **Open it.** Take a slot (or stay a spectator) and type `-map` in chat. Does a window open with DCS's terrain map, centred east of Khalkhalah? On it, look for:
   - blue and red shaded ground either side of a front line;
   - three red tank symbols facing three blue ones along the front;
   - a battle label and marker, and the Khalkhalah airbase symbol;
   - an SA-6 with a dashed, shaded ring and an SA-10 with a solid red ring;
   - Enfield 1's dashed yellow route with a fighter symbol on it, and Colt 2's dotted blue route;
   - the side panel's text.
   Which are missing or look wrong?
4. **Use it.** Drag to pan (left or right button), wheel to zoom. Click a symbol: does its details text appear in the panel? Try the Map, Terrain and Satellite buttons, and *Back to the front*.
5. **Show and hide.** Close it, then Ctrl+Shift+F8 twice: does it come back and go again? Do this in the cockpit too. Does the cockpit still take the mouse and keys while the map is hidden, and while it's open?
6. **Refresh.** `-map move` a few times: does the front move west without your view jumping, and without a flicker? `-map live 2` moves Enfield 1 every 2 s; watch your frame rate with the map open and closed, then `-map off`.
7. If you fly VR: is the window usable there at all?
8. Ctrl-C the probe.

### What to send back
The probe's `MAP` lines: each step, then `shown in N ms: ...`, with counts by kind and any `FAILED` parts. Also its `CLICK` lines, and what you saw for steps 3 to 7. If the window never opened, send the `CAMPAIGN-CLIENT` lines from `dcs.log`. A screenshot of the map helps most.

### Results (2026-11-26, first try)
Hosted from your DCS (2.9.32, which had reset `MissionScripting.lua`; re-applied the one-time setup).
- **Changed before it worked:** the Hooks ignored chat from the server's own player, which on a server hosted from DCS is the host, so `-map` never reached the probe. They now go by the `> ` prefix of replies instead.
- **Passed:** the window opens in the cockpit with DCS's terrain map (built in 12 ms, redrawn in 2 ms), the unit, SAM and airbase symbols, and the drawing layer's lines, dashed and shaded ring and text box. The Map, Terrain and Satellite buttons respond, and the side panel shows.
- **Fixed:** clicks on symbols found nothing (the click radius was measured along the wrong axis; icons now have their own hit test). The editor's own line symbols (`RouteLine`, `ThreatRangeBorder`) didn't show, so routes and rings are all on the drawing layer. The shading either side of the front was too faint to see (now 20%). Coloured labels were hard to read (now white with a dark outline).
- **Passed (later):** pan and zoom work, and Ctrl+Shift+F8 shows and hides the map in the cockpit.
- **Not tried yet:** `-map move` and `-map live` (refresh without the view jumping, frame rate), VR, and the click and drawing fixes above.

## Run 27: the real war on the war map (`campaign.server --scenario southern_syria`), P21
Host from your DCS (MULTIPLAYER > New server), about 20 minutes. The campaign server now draws the war itself on the P21 map window: ground held, the front, battles, formations, airbases, SAM sites and flights, as blue knows them (see "The war map" in [server](server.md)). Client script version 14 (after the first try, below): the server sends the map as you load in, hidden, and refreshes it every 30 s.

1. Install the new client script (the Hooks are unchanged since Run 26), then restart DCS:
   ```bash
   cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
   ```
2. `python3 -m campaign.server --new --scenario southern_syria --ghost 201/35`. Host `campaign-dev/campaign-p20.miz` (from Runs 25 and 26: it has Client slots and the mission bridge); take a slot or stay a spectator. The log should show `MAP player 1 has the client script (version 14)`, then `MAP sent to player 1 (refresh, N objects, N kB, built in N ms)` and a chat line saying the map is ready.
3. **Opens by itself, then the hotkey.** Choose blue (a slot, or blue's spectators) and close the slot screen: about a second later the map should open by itself (dcs.log: `map: now side 2:...`, then `map: opens in a moment (blue)`). Close it with Ctrl+Shift+F8 and open it again. Does it open on the front south of Damascus? Look for:
   - blue ground to the south and west, red to the north and east, and a front line between;
   - the airbases on both sides with their names;
   - only the long range SAMs (the SA-2s around Damascus) with their rings. Zoom in on the front (under 40 nm across): the rest should appear (SA-3s, SA-6s, the Hawks and Avengers, short range air defence in contact), and go again when you zoom out;
   - blue formations near the front.
   What's missing, wrong or cluttered?
4. **Click around.** Click a blue formation, an airbase on each side, a SAM (a rough strength), the front line, a red depot and a blue one. No routes should show until you select a flight. Press each button under **Upcoming flights**: the view should move to that flight's plan without zooming in (it zooms out only if the plan doesn't fit). The plan: its route in white with each waypoint's time (`WP1 00:42 +0:12`, `TGT ...`), a white target marker, its package's other flights as yellow dashed routes labelled with their time on target, and the enemy air defence along the way (also listed in the details). Click empty map: they go. **Join:** select a player flight; the button under the list should say `Join <callsign> (2 of 2 seats free)`. Press it: a chat line `> You're <callsign>-1: ...`, the server log `MAP player 1 (<your name>) joins <callsign>-1`, and the button turns to `Leave <callsign> (you're <callsign>-1)`; the flight's details list you in seat 1 and its list button says `1/2 seats`. Join another flight: you leave the first. Press Leave. Are the flights called by callsigns (`Uzi 4`, not `SEAD 5`; start with `--new`), and do their units in DCS have the same callsign (F10 map, F2 view: Uzi 4-1)? Is the selected flight marked `>` in the list and its package's other flights `+`? Do the buttons' labels fit, and does each one's `T-0:19:32` count down every second (on mission time: faster at ×4, stopped when paused)? The first map is sent as you load in, before the planner has planned: it may say `YOUR FLIGHTS: none in the next 3 h` until the first refresh (30 s). Can you tell the white route from the white front line? Is the text in the panel useful? Is anything there that blue shouldn't know?
5. **Watch it move.** Ctrl+Z to ×4 and leave the map open for a few minutes. Every 30 s (real time) it should redraw in place: your view shouldn't jump. Do battles appear (yellow marker and label), and enemy formations once they're in contact? Do the flights' symbols move? Watch your frame rate as it redraws.
6. **Hidden refresh.** Close it (Ctrl+Shift+F8), wait a minute, open it again: it should show the latest war, where you left the view.
7. **The panel.** Is the side panel readable: the time of day (as on your kneeboard/F10 clock, not the campaign's 00:00 start), the weather line (does it match the mission's weather?), the front, news? Does the scale bar show on the map's bottom-left corner (a white strip with `25 nm` or so beside it, on a dark backing; dcs.log `map: map step scale bar over the map`), and does it follow the zoom? Are lines or button labels cut off? The window should fill the screen.
8. `-map` in chat: it should open (centred again).
9. Ctrl-C the server.

**First try (version 4):** the map drew (2 territory areas, 121 icons, 19 rings; 26 kB, built in 2 ms cached, redrawn in about 12 ms) and clicks worked, but: Ctrl+Shift+F8 never fired (dcs.log has no press; both opens were `-map`), so the hotkeys sat on a campaign window shrunk to 0x0 that didn't get them; routes couldn't be clicked (findDrawObjects doesn't find polylines, and no flight was airborne to have a symbol); a click inside a threat ring showed the ring, not what was there; short range air defence cluttered; the window was 1800x1100 on a 3440x1440 screen and the Close button's label was cut off. Versions 5 to 14: the hotkeys on a 1x1 window of their own; routes and the front hit-tested by the script; rings without info; long range SAMs only by default (the rest zoomed in, and a selected flight's route threats), with a rough strength; the panel's flights as buttons that show a flight's plan, target and route threats; then (version 8, after a screenshot) a button no longer zooms in (the view's scale isn't metres across, so 30 nm zoomed in far too far: the zoom threshold and the fit are now measured on the map), no routes by default, the selected route white with waypoint times, its package in yellow; then (version 9) the flight buttons count down to take-off (`T-0:19:32`), and "none" fits on one line (the first map, sent before the planner ran, had no flights and the two-line text was clipped); then (version 10) real callsigns, and the list marks the selected flight and its package. A screenshot of STRIKE 9's plan went straight through the Damascus air defence: backlog item 45; then (version 11) the map opens by itself on taking a blue slot, the panel has the time of day and weather instead of the threat summary, a scale bar, and "Upcoming flights"; then (version 12) it didn't open by itself (the host choosing blue got only a coalition change, no slot change: now both are watched, with the pause), the hint texts went, and a flight's target marker is its own target (Colt 4, the SEAD of a CAS package, had the CAS's target, 21 km from its SA-6); then (version 13) the scale bar moved from the panel onto the map (it works); then (version 14) a join button that gives the player a seat in the selected flight (nothing more yet). Confirmed in DCS with version 14: the join button, the map opening by itself on going blue, the time of day and weather in the panel, and callsigns on the DCS units; both sides' depots; the window fills the screen (rebuilt if the resolution changes), with full-width buttons.

### What to send back
The server log's `MAP` lines (`build/logs/server.log`), the `CAMPAIGN-CLIENT` lines from `dcs.log` (each hotkey press is logged as `hotkey Ctrl+Shift+F8`), a screenshot of the map at the start and one after a few minutes at ×4, and anything that looked wrong, cluttered or too much (or too little) for blue to know.

## Run 28: into the jet: Commit and Fly (`campaign.server --scenario southern_syria`), backlog item 2
Host from your DCS (MULTIPLAYER > New server), FA-18C, about 40 minutes. Client script version 15 and new Hooks. Join a flight on the war map, press **Commit** as its lead: the server builds the session mission with your flight's jets (your seat a Client slot, the other an AI wingman in your group) and reloads it. Then **Fly** (from 20 min before take-off) puts you in your own jet on the ramp, hot, with the planned loadout and your cartridge. See "Into the jet" in [server](server.md). DCS doesn't allow time acceleration in multiplayer, so pick a flight due off soon.

1. Install the new client script and Hooks, then restart DCS (the mission bridge loads from the repo):
   ```bash
   cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
   cp lua/hooks/campaign_hooks.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
   ```
2. `python3 -m campaign.server --scenario southern_syria` (the Run 27 campaign carries on; `--new` is fine too). Host `campaign-dev/campaign-p20.miz` as in Run 27. The log should show `MAP player 1 has the client script (version 15)`.
3. **Join and Commit.** Choose blue spectators: the map opens. Under **Upcoming flights**, pick a Hornet flight due off in 20 to 30 minutes (its button says `T-0:2x:xx`) and press **Join**: you're `<callsign>-1`, and the button under it says `Commit <callsign> (restarts the mission)`. Press it. Expect:
   - chat `> Committing Uzi 4: 1 player, 1 AI ...`, then a DCS message to everyone, `Campaign: Uzi 4 BAI is committed. The mission restarts in 15 s ...`;
   - the log: `SESSION built .../campaign-dev/campaign-session-a.miz: Uzi 4 BAI`, `SESSION bai_... committed by player 1; loading campaign-dev\campaign-session-a.miz in 15 s`;
   - the reload: back at the slot screen. If the server starts paused, unpause (Run 11). The log: `HELLO mission ... new_run=True`, then `SESSION Uzi 4 has its jets: Uzi 4-1 slot N`.
4. **The slot list.** Before choosing anything, look at blue's slots: is there a group named for your flight (`Uzi 4 BAI`) at its base, with one seat, `Uzi 4-1`, and no other aircraft slots? Try to take `Uzi 4-1` there: it should be refused with `Uzi 4-1 opens at HH:MM, 20 min before take-off` (if take-off is already less than 20 min away, it lets you in: that's step 5 without the button, so go back to spectators).
5. **Fly.** Choose blue spectators; the map opens. Select your flight: the second button says `Fly Uzi 4-1 from HH:MM`, greyed out, until 20 min before take-off, then `Fly Uzi 4-1`. Press it. Expect the map to close and you in the cockpit (log: `SESSION player 1 (...) into Uzi 4-1`, `EVENT birth Uzi 4-1 ... player <you>`, `SESSION Uzi 4 is in DCS`). Check:
   - hot, engines running, on an open stand the Hornet fits (not a shelter), at the flight's base;
   - the loadout the plan gave it, full internal fuel, callsign Uzi 4-1 (and your board number);
   - your AI wingman, Uzi 4-2, beside you, answering F1 wingman commands;
   - the DTC window (RShift+RCtrl+K): cartridge `uzi_4_1` loaded, and on the HSI the flight's waypoints (the map's route for it), not just the mission route.
6. **Fly it.** Take off (`takeoff` event; the map shows your flight in the air in yellow). Either fly the mission, or fly a few minutes and land back at the base. Landed and shut down: `recovered: 2 aircraft back to the squadron`, and you stay in your jet. Then leave to spectators.
7. Exit, Ctrl-C the server.

### What to send back
Pass or what happened for each step, a screenshot of the slot list (step 4) and of the cockpit with the HSI (step 5), and anything odd: wrong stand, wrong loadout, no wingman, no cartridge, the reload stuck or needing anything besides choosing a slot. I'll read `build/logs/server.log` (the `SESSION` lines) and `dcs.log`.

### Results (2026-11-27)
Everything passed: Join, Commit (the session mission built and loaded, its group in the slot list, the seat refused before it opened), Fly into Uzi 4-1 hot with the planned loadout, cartridge and AI wingman, and flying it. One change asked: the war map opened by itself at the start of the real mission, over the cockpit (the slot change into the jet looked like taking a blue slot). Version 16: it opens by itself only for a blue spectator, never in a jet. Install it again:
```bash
cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
```

## Run 29: ride to the jet (`tools.ride_probe`), proof P22
Host from your DCS (MULTIPLAYER > New server), about 20 minutes. Client script version 17. Instead of going straight into the cockpit, you ride from a "briefing room" spot at Khalkhalah to your jet in an AI Humvee: the server drives it, and your client script keeps your camera in its passenger seat each frame (`Export.LoSetCameraPosition`), then puts you in the jet. The questions: does DCS let the script move a spectator's camera, does the camera stay put or fight DCS's own, does it look right, and does the Humvee get there?

The script finds the Humvee in DCS's own world objects when your PC may read them (always for the host; a client needs the server's `allow_object_export`), and otherwise follows the positions the server sends 4 times a second, smoothed. Hosting tests the first way; a second player joining would test the second.

1. Install the new client script, then restart DCS (the mission bridge loads from the repo; the Hooks haven't changed since Run 28):
   ```bash
   cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
   ```
2. `python3 -m tools.ride_probe 2>&1 | tee run29.log`. Host `campaign-dev/campaign-p20.miz` (any Syria mission with the bridge). The probe picks an open spot at Khalkhalah a Hornet fits, builds `campaign-dev/campaign-p22.miz` with one Client Hornet there (`P22 Ride`, hot), and loads it after 10 s (`BUILD` lines). If the server starts paused, unpause. Expect `MISSION P22 Ride parked at ...` and `CLIENT player id 1 has the client script (version 17)`.
3. **The ride, seat view.** Pick blue and stay in spectators (the war map doesn't open in this probe: no campaign server). Type `-ride`. Expect a Humvee to drive from another parking spot, 300 to 600 m off (1,000 to 2,000 ft), to just short of the jet at 20 km/h, about a minute, with your view in its passenger seat. Then the view cuts to the cockpit of `P22 Ride-1`.
   - Did your view move at all? If not, try pressing F2, F11 or F10 (map off) once the ride's started, and say which one made it work.
   - Is it smooth, or does it jitter or fight back when you move the mouse or press view keys? Is the height right (eye at the windscreen, not in the roof or the floor)? `-eye 0.3 0.45 1.75` moves it (forward, right, up, metres); try a few and say which looks best.
   - Did the Humvee drive straight there, or get stuck, swerve or hit anything?
4. **Chase view.** Back to spectators (blue), `-ride chase`: the camera 12 m behind and 5 m above the Humvee, looking ahead of it. Same questions. `-ride 40` drives faster.
5. If a ride misbehaves: `-stop` ends it, `-in` puts you straight in the jet, `-rebuild` builds the mission again with other spots.
6. Optional, a second player with client script 17: their ride follows the server's positions (`RIDE ... following from server`) unless the server allows object export. Is it as smooth as yours?
7. Ctrl-C the probe.

### What to send back
`run29.log`: the `RIDE` lines (where the script got the Humvee from, and `held N, moved by DCS M`: frames the camera stayed where the script put it, and frames something else moved it), `DRIVE`, `STUCK` and `ARRIVE` lines. And what you saw: did the view move, which keys you needed, the seat height, smoothness, and how the hand-off into the cockpit looked. A short video helps most. If nothing happened, the `CAMPAIGN-CLIENT` lines from `dcs.log`.

### Results (2026-11-27, first try, client version 17)
Hosted from your DCS. The probe built and loaded `campaign-p22.miz`, the Humvee spawned and drove towards the jet, and the client script found it in DCS's world objects (object export is allowed for the host).
- **The view following a spectated aircraft keeps the camera.** In it, `LoSetCameraPosition` did nothing: about 5,000 frames, none held, and the camera read back where DCS had it (on the aircraft, 370 km off).
- **F4 lets the script place the camera.** After F4 it held (about 600 frames), and the view rode in the Humvee.
- **F5 mid-ride crashed DCS** (`ACCESS_VIOLATION`, with Lua on the stack): taken to be the script's camera calls in that view.
- `-ride stop` and `-ride -stop` started new rides (the command was `-stop`); they stop the ride now.

**Changed for the second try (client version 18):** while waiting, the script places the camera only once a second until it holds, then every frame; the moment DCS moves it (the view changed) it lets go and makes no more camera calls that ride (`-ride` to retry). The probe tells you to press F4 or F11 when the ride starts, and says in chat when you're in the Humvee and when the ride lets go.

### Second try (client version 18)
1. Install the client script and restart DCS:
   ```bash
   cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
   ```
2. `python3 -m tools.ride_probe 2>&1 | tee run29b.log`, host `campaign-dev/campaign-p22.miz` directly (it's built; `campaign-p20.miz` works too and rebuilds it). Expect `MISSION P22 Ride parked at ...` and `CLIENT ... (version 18)`.
3. Blue spectators, `-ride`. When chat says *Press F4*, press **F4**. Expect chat *You're in the Humvee* and your view in its passenger seat until it reaches the jet, then the cockpit. **Don't press F5.**
   - Smooth, or jittery? Does the mouse or a view key fight it?
   - Seat height: try `-eye 0.3 0.45 1.75` (forward, right, up, metres) and a few others.
   - The hand-off into the cockpit: clean, or a jump through something odd?
4. Back to blue spectators, `-ride`, and press **F11** this time. Same questions.
5. Once more with **F4**, then mid-ride press F2: expect chat *the ride let go* and your view left alone (no crash). `-stop` and `-in` if needed.
6. `-ride chase` with F4 or F11: the camera behind and above the Humvee.
7. Ctrl-C the probe.

Send back `run29b.log` (the `RIDE` lines say `waiting`, `holding` or `let go`, with frames held) and what you saw at each step; a short video helps most.

### Results (2026-11-27, second try, client version 18)
- **The ride works.** With F4 the camera held from the third try (2 s) to the jet: 20,659 frames held, 2 moved by DCS. The Humvee drove there in 98 s, the probe moved you into `P22 Ride-1` and the client script put you in the cockpit (video).
- **You couldn't look around:** the script set the view direction every frame, over the mouse.
- **The seat was too high:** the cab roof filled most of the view (eye 1.75 m above the ground).
- **`-ride` from inside the jet** (you were still in `P22 Ride-1`) drove the Humvee into your own jet: it stuck 5 m short, and `-in` failed (DCS doesn't move a player into the slot they're in, as in Run 14). The chase view looked wrong until you picked the Humvee yourself, since F4 from the jet looks at the jet.
- "You're in the Humvee" was repeated every 2 s (the probe matched the progress lines too).

**Changed for the third try (client version 19):** you can look around. While the camera holds, the script keeps the view direction DCS has (with your mouse or head tracking in it), turned with the Humvee, and sets only the position (`-ride fixed` for the old behaviour). The seat is lower (0.2 m forward, 0.45 m right, 1.4 m up). `-ride` refuses while you're in a jet, and the chat messages come once.

### Third try (client version 19)
1. Install the client script and restart DCS:
   ```bash
   cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
   ```
2. `python3 -m tools.ride_probe 2>&1 | tee run29c.log`, host `campaign-dev/campaign-p22.miz`. Expect `CLIENT ... (version 19)`.
3. Blue spectators, `-ride`, then **F4** when asked. Once chat says *You're in the Humvee*, look around with the mouse (and head tracking, if you use it): left, right, behind, up. Does the view follow you, and does it stay with you as the Humvee turns? Does it ever jump back ahead, or let go (`let go` in chat)?
4. The seat height: better now? Try `-eye 0.2 0.45 1.3` or `1.5` if not.
5. Once in the jet, go back to blue spectators before the next ride. Then `-ride` and **F11**: the same questions.
6. `-ride chase`, F4: behind and above the Humvee. Can you look around there?
7. `-ride fixed`, F4: the old view, for comparison.
8. Ctrl-C the probe.

Send back `run29c.log` and what you saw; a short video helps.

### Results (2026-11-27, third try, client version 19)
- **Looking around was janky.** In the clip the view tilted, swung down to the ground and turned to odd angles inside the cab. Keeping the direction DCS read back fed DCS's own camera changes back into the next frame, and they piled up.
- **Every ride let go** of the camera: once on a real view change (499 m), twice after DCS's camera moved itself 2 to 3 m from where the script put it (the let-go limit was 2 m).
- No crash.

**Changed for the fourth try (client version 20):** `Scripts/Export.lua` documents a camera request (`LoCreateCameraRequest`, `LoForceCamera`) that puts DCS's own object camera ("CameraObject", RCtrl+F2) on an object, optionally at a position, though it says it's "not enabled yet for general public release". If this DCS has it, the ride asks for that camera on the Humvee: from outside for 3 s (like F4), then at the passenger seat, first as a position in the Humvee's own axes, then in world coordinates. DCS then follows the Humvee itself and you look around as usual; the script stops placing the camera. If neither seat position works, it stays outside on the Humvee. Without the camera request, the ride places the camera as in the second try (view fixed ahead) and presses F4 for you (the command's number from DCS's input tables). `F4` is "camera mounted on object" (`iCommandViewRear`); Ctrl+F4 is the chase view.

### Fourth try (client version 20)
1. Install the client script and restart DCS:
   ```bash
   cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
   ```
2. `python3 -m tools.ride_probe 2>&1 | tee run29d.log`, host `campaign-dev/campaign-p22.miz`. Expect `CLIENT ... (version 20)`.
3. Blue spectators, `-ride`, and **don't press anything**. The first `RIDE` line says `camera request available` or `n/a`. Watch the chat:
   - *Your view goes to the Humvee*: DCS's camera. Does your view jump to the Humvee from outside? Can you look around (mouse, head tracking) and does it follow the Humvee? After 3 s, *You're in the Humvee's passenger seat*, or *DCS's camera stays outside*: where is your view, and can you still look around?
   - *No DCS camera for the script*: the second try's ride (fixed view). Did your view move without pressing F4?
4. At the jet: the hand-off into the cockpit as before?
5. `-ride place`: the second try's way, for comparison (press F4 yourself if your view doesn't move).
6. Ctrl-C the probe.

Send back `run29d.log` (the `RIDE ... native` lines give where the camera sat relative to the Humvee at each step) and what you saw; a clip helps.

### Results (2026-11-27, fourth try, client version 20)
- **DCS's camera request isn't usable as is:** `LoCreateCameraRequest` exists but returned nil in DCS 2.9.32, so every ride placed the camera itself.
- **The script pressed F4 itself** (`LoSetCommand(359)`, `iCommandViewRear` from DCS's input tables): the camera held within 1 to 2 s with no key pressed.
- **`-ride chase` worked well:** the camera held behind and above the Humvee the whole way (12,033 of 12,034 frames), then into the cockpit (clip).
- **The seat view let go after 15 to 25 s,** with the camera 3 to 4 m from where it was put: DCS nudging F4's camera, likely with the mouse.
- **The spectated object didn't change:** F4 is the camera mounted on what you were spectating, and the bottom-left label still named that aircraft. The script moves the camera, not what DCS thinks you're watching.

**Changed for the fifth try (client version 21):** chase is the default view. Holding, the ride lets go only if DCS moves the camera 25 m or more (a real view change). Since `LoCreateCameraRequest` gives nil, the script builds the request itself (the fields Export.lua documents) and tries `LoForceCamera` once; if the view doesn't come to the Humvee within 0.5 s, it places the camera as before.

**Wanted (2026-11-27):** the inside view, from the passenger seat; chase stays as a test option. So version 22, before the fifth try was run, makes the seat the default again and tries to make the Humvee the object DCS watches, which version 21 couldn't:

**Version 22:** after the camera request (if it fails), the script presses F7 (ground unit view, `iCommandViewGround`) until the camera is within 80 m of the Humvee (each press moves to the next ground unit; at most 8), then F4 (camera mounted on the watched object, now the Humvee). It puts the camera at the seat once and watches for 2 s: if DCS keeps it at the seat as the Humvee drives, DCS follows it and you look around as usual. If not, the script places it every frame, keeping DCS's view direction (which now belongs to the Humvee, not the old aircraft: Run 29's third try tumbled with the aircraft). If F7 never reaches the Humvee, it places the camera on F4 as in the fourth try. `-ride chase` leaves DCS's F4 camera on the Humvee alone.

### Fifth try (client version 22)
1. Install the client script and restart DCS:
   ```bash
   cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
   ```
2. `python3 -m tools.ride_probe 2>&1 | tee run29e.log`, host `campaign-dev/campaign-p22.miz`. Expect `CLIENT ... (version 22)`.
3. Blue spectators, `-ride` (the seat), no keys. Chat: *Getting your view onto the Humvee*, then one of:
   - *You're in the Humvee's passenger seat: look around as you like*: DCS's own camera on the Humvee. Does the bottom-left label name the Humvee? Look around with the mouse (and head tracking): smooth, and does it stay in the seat to the jet?
   - *... (the script holds the camera there)*: placed every frame, with your view direction. Can you look around, and does it stay level (no tumbling like the third try)?
   - *Couldn't get the view onto the Humvee*: the fourth try's way. What did F7 show (the `RIDE ... F7 landed` lines say where)?
4. At the jet: into the cockpit as before?
5. `-ride chase`: DCS's F4 camera on the Humvee, from behind. Does the bottom-left label name the Humvee, and can you look around?
6. `-ride fixed`: the seat, view straight ahead, for comparison.
7. Ctrl-C the probe.

Send back `run29e.log` and what you saw; a clip helps.

### Results (2026-11-27, fifth try, client version 22)
- **The seat ride works with DCS's own camera.** The built camera request did nothing (the view stayed 360 km off), so the script pressed F7: the first press landed on the Humvee (10 m), F4 mounted the camera on it, and the camera placed once at the seat stayed there by itself as the Humvee drove (checked at 0.5 to 2 s: 0.2 m ahead, 1.4 m up, 0.4 to 0.5 m right). DCS followed the Humvee to the jet with no further placing, you could look around, and the hand-off into the cockpit worked. "Worked very well."
- **The seat view sat low and turned a little to the side** (clip): the camera was placed once with the Humvee's heading only, and DCS then keeps it fixed to the Humvee, so the Humvee's pitch and bank at that moment (it starts on uneven ground) stayed in the view.
- **`-ride chase` worked:** DCS's F4 camera on the Humvee, from behind.
- The chat said *Your view goes to the Humvee* when the camera request was only sent, not when it worked.

**Changed (client version 23):** the seat is placed with the Humvee's whole attitude (heading, pitch and bank from `LoGetObjectById`), logged as `placed at the seat, the Humvee at heading ..., pitch ..., bank ...`; the eye is a little higher (0.2 m forward, 0.45 m right, 1.55 m up); that chat line comes only when DCS's camera came. To try: as the fifth try, with version 23 (`run29f.log`): is the seat view level and straight ahead now, and the height right? `-eye` adjusts it.

**For the campaign version** (asked 2026-11-27, not now): the ride may need to drop several players at their jets in turn; the parked jets should be visible as the Humvee drives up (Client jets aren't in the world until someone takes the slot: statics, or AI jets parked there, standing in for them); the Humvee drives off after the last drop; it follows the base's roads and taxiways instead of driving straight across the ground; and it starts somewhere sensible (by the base's buildings, not on a random parking spot). See backlog item 2.

### Results (2026-11-27, sixth try, client version 23)
- **The seat view is level now and points ahead** ("pretty good placement"; clip).
- **The camera sits inside the passenger figure:** the Humvee model has a driver and a passenger, and looking down shows the passenger's arms and legs around the camera, slightly off from where its head is. The figures can't be removed from the model.

**Changed (client version 24):** `-eye` and the new `-nudge` (relative) move the seat camera during the ride, at once, so it can be tuned to the passenger's head while looking at it. `-car TYPE` picks the vehicle for the next ride and `-cars` lists some to try: the Humvee family (`Hummer`, `M1043 HMMWV Armament`, `M1045 HMMWV TOW`, one body), the airfield vehicles (`P20_drivable` utility truck, `TugHarlan_drivable` and `B600_drivable` tugs, `r11_volvo_drivable` fuel truck), and `Willys_MB`, `UAZ-469`, `Tigr_233036`, `VAZ Car`, `tacr2a` (Range Rover fire truck). Which have crew figures, and what their cabs look like, is for the try to find out.

### Seventh try (client version 24)
1. Install the client script and restart DCS (`cp` as before). `python3 -m tools.ride_probe 2>&1 | tee run29g.log`, host `campaign-dev/campaign-p22.miz`; expect `CLIENT ... (version 24)`.
2. **Tune the Humvee seat.** Blue spectators, `-ride`. Once in the seat, look down and to the right and `-nudge` until your view sits at the passenger's eyes (e.g. `-nudge -0.1 0 0` 10 cm back, `-nudge 0 0.05 0` 5 cm right, `-nudge 0 0 0.05` 5 cm up). Each reply gives the whole setting: note the best one.
3. **Other vehicles.** Back to blue spectators between rides. `-car P20_drivable`, `-ride`; then `-car TugHarlan_drivable`, `-car Willys_MB`, and any other from `-cars` you like. For each: does it drive to the jet, is there someone in the seat, and how does the cab look from the seat (`-nudge` to fit)?
4. Ctrl-C the probe.

Send back `run29g.log` (it has every `-eye`/`-nudge` setting), which vehicle you liked and its best seat setting; a clip helps.

## Run 30: the ride, for real (`tools.ride_probe`), proof P22 continued
Host from your DCS (MULTIPLAYER > New server), about 20 minutes, client script version 24 (from Run 29; no new client script). The ride as asked on 2026-11-27, in the probe first:
1. **Several jets:** a two-ship (`P22 Ride-1` and `-2`, side by side). The Humvee stops beside each jet in turn (the nearest next), and each rider gets out at their own; at a jet nobody rides to it stops for a moment all the same (in the campaign, an AI jet's pilot).
2. **Jets you can see:** a Client jet isn't in the world until its player takes the slot, so a static Hornet stands on each empty spot. It's removed just before the player is put in, and put back 3 s after they leave. Its heading is a guess (nose along the stand's way out to the taxiway); when a jet spawns, the log says how far off the guess was, and later stand-ins use the real heading.
3. **Driving off:** after the last jet, the Humvee drives back to where it started and is removed.
4. **Taxiways:** it drives along the base's taxiways, read from DCS's own taxiway file for the base (`Mods/terrains/Syria/AirfieldsTaxiways/Khalkhalah.rn5`, campaign/taxinet.py), keeping off the runway except to cross it, and stops 14 m out along each jet's stand lead-in, in front of its nose.
5. **The start:** beside the tower, or else the building nearest the jets, from the scenery around them (`SCENERY` lists what's there, `START` what it chose).

The Humvee waits 8 s at the start after the first `-ride` so others can board: front passenger seat, then the back seats. A second player isn't needed: `-ride` alone rides to jet 2, stopping at jet 1 on the way.

1. Client script version 24 (install it if `CLIENT` says 23, and restart DCS). `python3 -m tools.ride_probe 2>&1 | tee run30.log` and host `campaign-dev/campaign-p20.miz`: the probe builds `campaign-p22a.miz` (or `-p22b`, whichever isn't loaded) with the two-ship and loads it (`BUILD` lines). First try: hosting the old `campaign-p22.miz` made the probe rebuild that same file and DCS refused to reload it ("Attempt to restart server with an invalid mission": it won't reload the loaded file once it's rewritten), so the probe now alternates two names, as the campaign's session missions do. Expect `TAXI Khalkhalah: 156 ... segments`, two `JETS` lines, `SCENERY`, `START`, and two `STATIC` lines.
2. **Before riding**, as a blue spectator, look at the jets (F10 map, then F7/F11 near them): are both stand-in Hornets there, on their spots, facing sensibly? Where is the start (F10: near the tower or a building)?
3. **Ride:** `-ride` (to jet 2). Your view goes into the Humvee at the start. Then, after 8 s:
   - does it follow the taxiways (not across the sand), cross the runway at a crossing, and avoid hitting things?
   - does it stop in front of jet 1 for a few seconds (chat: *Stopping at jet 1 (not yours)*), then go on to jet 2?
   - at jet 2: into the cockpit; is the jet where the stand-in was, facing the same way (`STATIC jet 2 spawned heading ...` gives the difference)?
   - in the cockpit, watch the Humvee drive away (it goes back to the start and disappears).
4. **Back again:** leave the jet to blue spectators: does jet 2's stand-in come back after a few seconds? `-ride 1` for the other jet.
5. With a second player (optional): both `-ride` within 8 s, one each to jet 1 and jet 2: both in the Humvee (front and back seat), each dropped at their own.
6. `-eye`/`-nudge` still tune the front seat during a ride; send the best setting if you found one in Run 29.
7. Ctrl-C the probe.

Send back `run30.log` and what you saw; a clip helps. If it went somewhere silly, the `DRIVE ... legs` line and where it got stuck (`STUCK`) say which leg.

### Results (2026-11-27, first try)
- **Good progress:** the probe built and loaded `campaign-p22a.miz` (after the file-name fix), started beside a covered hangar (`HANGARCOVERED2`, 190 m from the jets; no tower within 1,500 m of these stands), drove the taxiways to the jets with the camera in the seat, stopped at jet 1, went on to jet 2 and put you in it. The stand-in's heading was 6 deg off the real jet's.
- **Too much fuss at each jet:** it drove 14 m into each stand to face the jet's nose, then looped back out. Wanted: drive along the row and stop beside each jet, turning towards it at most (sketch: in and down the row in front of the noses, then on).
- **It stopped in front of the last jet and stayed:** after you went into jet 2, DCS took more than 5 s to answer a position query while it spawned your jet; the probe took the timeout as the end of the ride (`DRIVE ride failed:` with an empty message) and never sent the drive-off route or removed it.

**Changed:** each stop is 15 m ahead of the jet's centre, beside its nose, side on; the Humvee comes straight off the taxiway to the first stop and straight down the row between stops close together (within 150 m). After the last stop it drives on to the junction most nearly ahead (if the way there turns back anyway, as at these two stands, which are at the end of the apron, it doesn't first drive on 15 m) and is removed 250 m later. Slow answers from DCS no longer end the ride (positions are skipped, route changes retried), and a ride that fails removes the Humvee.

### Second try
As the first (`python3 -m tools.ride_probe 2>&1 | tee run30b.log`, host `campaign-dev/campaign-p20.miz`, `-ride`). Watch: does it come in and stop beside jet 1's nose without driving into its stand, go straight down to jet 2, and, once you're in the cockpit, drive off and vanish? Send `run30b.log`; a clip or a sketch like the last one helps.

### Results (second try, run30b.log)
- Stopping beside the noses and going straight down the row to jet 2 worked; the hand-off into jet 2 worked.
- **Still the wrong way in and out.** These jets are on an open ramp past the end of the taxiway, not at the end of a stand spoke as I'd assumed. The route went down the taxiway past jet 1, then turned back up to it, and the drive-off went round the end of the taxiway and back up it. The log ends there, because the mission was stopped.

**Changed:** the Humvee leaves the taxiway and joins the row 35 m before the first stop, so it arrives driving along the row. After the last stop it carries straight on along the row. It takes a taxiway only if one lies ahead and the way there doesn't turn back (no more than 1.5 times the straight line). Otherwise it goes straight on, over the open ramp, for 250 m, and is removed.

### Third try
As before (`python3 -m tools.ride_probe 2>&1 | tee run30c.log`, host `campaign-dev/campaign-p20.miz`, `-ride`). Watch two things. Does it join the row north of jet 1 and drive down past both noses? After you're in jet 2, does it carry on south-east, past your nose, and vanish without hitting anything? Nothing checks the ramp beyond the jets for buildings yet.

### Results (third try)
- **Worked as wanted:** the Humvee joined the row before jet 1 and drove down past both noses, stopping beside each. After the hand-off it carried straight on and vanished.
- Run 30 is done: multi-stop, visible stand-ins, driving off, taxiways, and a start beside a building.

## Run 31: the ride in the campaign (`campaign.server --scenario southern_syria`), backlog item 2
Fly is now the ride from Run 30 (campaign/rides.py), for your whole flight. You need client script version 24, which you already have, and no new Hooks. See "The ride to the jet" in [server](server.md). Pick a Hornet flight due off in 20 to 30 minutes, as in Run 28.

1. `python3 -m campaign.server --scenario southern_syria 2>&1 | tee run31.log` (the campaign carries on). Host `campaign-dev/campaign-p20.miz`.
2. **Join and Commit** as in Run 28, steps 3 and 4. After the reload, the log has `SESSION Uzi 4 has its jets`, then `RIDE <base>: N taxiway segments`, then `RIDE Uzi 4: 2 jets at <base>, stand-ins up`.
3. **Before Fly:** as a blue spectator, look at your flight's spots (F10, then F7 or F11 near them). Are there two Hornets standing there, facing sensibly?
4. **The ride comes by itself.** Pick blue spectators after the reload. Don't press Fly.
   - If take-off is more than 20 min away, chat says `> Your ride to Uzi 4-1 comes at HH:MM` and the map stays.
   - From then on, within a few seconds, you're boarded with no click needed. The log shows `RIDE player ... boards for Uzi 4-1 by themselves`. The log also has `RIDE player <ucid>: ...` lines saying what it was waiting for.

   First try (2026-11-28): after the reload the map opened and nothing came. The ride started only from Fly, and nothing pressed it. Expect:
   - chat: `> To Uzi 4-1 by Humvee: front passenger seat beside <building>...`;
   - your view in the Humvee's seat, where you can look around;
   - `Off we go` after 15 s;
   - taxiways to the row, beside each nose, into your jet, then on past;
   - the log: `RIDE start beside ...`, `RIDE Ride Uzi 4 at ...: 3 legs`, `RIDE player 1 into Uzi 4-1`, `SESSION Uzi 4 is in DCS`, `RIDE Ride Uzi 4 done`.
5. **In the jet:** is your AI wingman, Uzi 4-2, there in place of its stand-in, with no double jet and no explosion? Then the usual checks: hot, loadout, cartridge.
6. Fly or not as you like. Once you've taken off, the remaining stand-ins go.
7. Ctrl-C the server.

Send back `run31.log` and what you saw. Possible trouble spots:
- the start, at a base other than Khalkhalah;
- the AI wingman spawning on top of its stand-in;
- a Fly pressed by someone in a jet. They go straight in, without the ride.

### Results (second try)
- **The ride came by itself and worked,** but the Humvee started inside a building. The start was 20 m from the centre of the tower (`AIRPORT_BUILDING1_TOWER`, Prince Hassan), which is part of the large terminal, so that point was inside it. Nothing knew how big a building was.

**Changed:** the mission bridge has a new `footprints` query: each object near the chosen building, with its bounding box turned as it stands. The start is now the nearest spot that's 4 m clear of everything, with a clear straight line onto the taxiways, preferring the side towards the taxiways. Without one, it starts on the taxiway in front of the building. The ride probe uses the same code. The log line is `RIDE start beside <building>: x .. y .., N m from its centre, clear of N objects (M with boxes)`.

### Third try
As the second. Restart the server and the mission; the bridge loads from the repo. Check two things:
- Where does the Humvee start? It should be next to the tower building, in the open.
- What does the `RIDE start` line say? `0 with boxes` means DCS gives no boxes for scenery, so it fell back to rough sizes by building type.

### Mapping the starts (asked 2026-11-28)
The tower is rarely the right place for the ride to start. Each base's start is now mapped by hand with F10 marks (campaign/ride_starts.py, saved in `data/ride_starts.json`). The guess for unmapped bases is now the building nearest the jets, with no tower preference. To map one:

1. Restart the server and the mission (the bridge loads from the repo).
2. On the F10 map, add a mark where the Humvee should wait (the briefing room's door, the squadron's building) and type `ride start` as its text. Chat says `Ride start saved for <base> (1 there now)`. A read-only `Ride start (<base>, saved)` mark appears there; delete your own mark if you like.
3. Big base with several ramps: add one per ramp. Each ride uses the one nearest its jets.
4. Wrong spot: add a `ride start delete` mark on top of it.
5. Then commit a flight there as before. The log says `RIDE start at the mapped start x .. y .., N m from the jets`, and the Humvee should be waiting right there.

Things to check:
- Do marks from a spectator reach the server? The log shows `RIDE starts at <base>: ...`.
- Does the confirmation appear in chat?

## Run 32: which airfield buildings are administrative? (`tools.airfield_buildings`)
The ride should start at an administrative building on the airfield's grounds (an office, operations or squadron building), not the tower. DCS's type names (`SYRIA_BLOCK_BUILDING_04`) don't say what a building is. So this run surveys the buildings and you identify some by eye, and from those I'll work out a rule. Anything at least 8 m long or wide, within 600 m of the taxiways, counts.

1. `python3 -m tools.airfield_buildings 2>&1 | tee run32.log` (default: Prince Hassan and Khalkhalah; `--airbase "<name>"` for others, repeatable). Host `campaign-dev/campaign-p20.miz`. Stop the campaign server first: it uses the same port.
2. The log lists each base's buildings as `B1`, `B2`... (nearest the parking first), with type, size and distances, then a count per type. Each label is on the F10 map in yellow. `build/airfield_buildings/<base>.json` has the same.
3. In DCS, look at them: F10 to find a label, then F11 (free camera) or F7 to fly over. For each base, note:
   - which numbers are **offices, operations, squadron or terminal-like buildings**, where pilots would plausibly be briefed. A best guess is fine.
   - a few that are clearly **something else** (hangar, aircraft shelter, warehouse, fuel, barracks, housing), so I can rule their types out;
   - which one you'd pick as **the** start for each ramp.
4. `-label` / `-unlabel` in chat redraws or hides the labels, and `-survey` surveys again. Ctrl-C when done.

Send back `run32.log` and your notes, for example "Prince Hassan: B4, B9 offices; B2 hangar; start at B9".

### Results (2026-11-28)
- **First try:** only fuel tanks were labelled. DCS gives almost no scenery a bounding box (only the tanks had one), so the 8 m size filter dropped every real building. Now buildings without a box are kept and clutter is dropped by type name, matching whole name parts (matching inside words also dropped `STREET_MARKET`, because of "tree").
- **Second try, Prince Hassan (411 buildings):**
  - Look like briefing buildings: B205 (`AIRFIELDS_BUILDING_13`) and B199 (`AIRFIELDS_BUILDING_2`).
  - Look administrative: B196, B204, B206, B228, B246 and B262, all `AIRFIELDS_BUILDING_19_2`, a block of six 220 to 360 m from the parking.
  - Apartments: B225 (`SYRIA_CITY_HOUSE_10`).
  - Every pick is in DCS's shared `AIRFIELDS_BUILDING_<n>` set. Next: sort the set's other numbers (questions to the user).
- **Numbering:** the labels were numbered nearest the parking first, which looked random on the map. Now they read like a page: rows 200 m deep, north to south, and west to east within each row. `STREET_MARKET` stalls are clutter. The saved surveys were renumbered the same way; `old_n` keeps the old numbers. `--saved` labels the saved survey without surveying again, so the numbers match the questions. In the new numbers, the picks so far are B194 (`_2`) and B195 (`_13`), and the block of six `_19_2` is B95, B161, B163, B164, B166 and B168.
- **Third look (screenshots):**
  - **Admin:** `AIRFIELDS_BUILDING_21` is the headquarters (Pri B303, Kha B44). `_7` is an office (Pri B23, Kha B4), `_6` an operations building with a radar mast (Pri B7), and `_27` the tower's annex (Pri B184).
  - **Not admin:** `CG_BUILDING07` is a red-roofed warehouse (Pri B5). `_24` is a shed (Pri B26). `_33` and `_23` are aircraft shelters (Pri B212, Kha B32). `INDUSTRIAL_UN` and `CONCORD_FACIL_02` are warehouses or garages (Pri B49, B112).
- **Sizes:** the terrain's model files have every scenery model's box (campaign/model_boxes.py; 1,405 for Syria, in `data/theaters/syria/model_boxes.json`). They match the screenshots: HQ 25 × 77 m, office 15 × 21 m, shed 7 × 22 m, shelter 59 × 66 m. The tower itself is only 13 × 13 m; Run 31's Humvee was inside its annex (`_27`, 29 × 34 m). The bridge's `footprints` now gives each object's axes, so a model's box is turned as it stands.

**Changed:** the ride starts beside an administrative building (`ADMIN_MODELS` in campaign/ride.py, best first, each with an allowance in metres against its distance from the jets). The spot is clear of every object's real footprint. On the survey data it picks Khalkhalah's office (Kha B4) for the Run 30 jets, and at Prince Hassan the briefing building or the north office, depending on the ramp.

### Run 33: the ride from the admin building
As Run 31 (campaign server, commit a flight at Prince Hassan or Khalkhalah, pick blue spectators). The log says `RIDE start beside AIRFIELDS_BUILDING_<n>: x .. y .., N m from its centre, clear of N objects (M with their size)`. Check three things:
- Is the Humvee beside that building, outside it, and not clipping anything?
- Is it a sensible building to walk out of?
- Is the drive to the jets reasonable?

### Results (Run 33, first try)
- **"The Humvee started at the same place."** The log: `RIDE start on the taxiway in front of AIRFIELDS_BUILDING_7 ... (no clear spot beside it among 20 objects)`. It chose the right building, the office (Pri B23), but fell back to the taxiway. The office sits in a walled compound 290 m from the taxiway. The search wanted a straight clear line from the spot to the taxiway, and every straight line hits the wall. Offline, without the small objects, a spot is found 18 m from the office.

**Changed:**
- **A way out, not a straight line** (`ride.WayOut`). A 2 m grid round the building is flooded out from the taxiways past every footprint, keeping 1.5 m clear, so it goes through a gate if there is one. Each candidate spot follows it downhill to the taxiway, and the ride's first leg drives that way out. It takes 0.2 s at Prince Hassan.
- **The footprints query covers the whole grid** (up to about 600 m), not just 250 m.
- **Replay:** each search saves what it saw to `build/rides/last_start.json`. `python3 -m tools.replay_start --airbase "Prince Hassan"` redraws it to `build/rides/start.png` (footprints, taxiways, the spot and the way out), so a bad start can be diagnosed without another run.

### Run 33, second try
As before. The log says `RIDE start beside AIRFIELDS_BUILDING_7: ..., the way out N m in M points`. Watch whether the Humvee starts beside the office and drives out of its compound through the gate, or gets stuck. Either way, the replay shows what it thought.

### Results (Run 33, second try; video 2026-11-28 15-40)
- **The wrong building:** `AIRFIELDS_BUILDING_7`, the "office", is part of a swimming complex at Prince Hassan. The Humvee started beside it inside the pool's walled compound.
- **Through a wall and across a field:** the way out went straight through the compound's wall and over open ground, ignoring the roads. The replay (`tools.replay_start`) shows why: DCS's object search returned 65 objects around the building (buildings, tanks, taxiway lights) and **no walls or fences**. They aren't searchable objects, so no footprint can avoid them.

**Changed:**
- **Your called-out models first** (the office model, `_7`, is an office; the user: "it just so happens to be part of a pool on this airfield". It counts again, but only where no briefing or admin building is within about 450 m more, so Prince Hassan keeps B161 and Khalkhalah gets its office, B4): the briefing buildings (`_13`, `_2`; Pri B194 and B195) and the admin block (`_19_2`). The models inferred from screenshots are dropped. For Colt 4's jets it now picks Pri B161 in the block of six, 990 m away. Khalkhalah has none of them, so it falls back to the building nearest the jets.
- **Roads first:** the start is on the road nearest the building (within 120 m), and the ride follows DCS's own road route (`land.findPathOnRoads`) to the road point nearest the jets, then the taxiways. A compound's road goes through its gate. The grid search is only the fallback when there's no road.

### Run 33, third try
As before. The log says `RIDE start on the road beside AIRFIELDS_BUILDING_19_2: ...; along the roads N m to ...`. Check:
- Does it start on the road by the admin block?
- Does it stay on the roads to the apron?
- How does it get from the road onto the taxiway: across open ground, or a short hop?

### Results (Run 33, third try; video 2026-11-28 15-55)
- **Better:** it started on the road by the admin block (Pri B161) and followed the roads all the way to the apron by the shelters.
- **Too slow:** 20 km/h. Now 50 km/h (`ride_kmh`, and the probe's `--kmh`).
- **Dropped far from the jets:** the first leg was 1,595 m, about 290 s at 20 km/h, and a fixed 240 s limit per leg cut it short (`gave up on Colt 4-1 after 240 s`). The player was put in the jet from wherever the Humvee was. No jet was skipped: Colt 4-1 was the first stop. Now a leg is given up only if the Humvee hasn't moved for 60 s, or after three times its drive time plus 60 s.
- **Asked for:** a taxi briefing to look at during the ride (backlog item 47).

### Results (Run 34; video 2026-11-28 16-07)
- **50 km/h is much better.**
- **The jets are in hardened shelters.** The stop, 15 m ahead of the jet's centre, was inside the shelter. The Humvee drove in at your jet and halted 7 m short of the point. The "arrived" check wanted 4 m, so it idled until the 60 s stuck timeout put you in. At Colt 4-2 it stopped 22 m short, beside the next shelter.
- **A circle:** most likely a sharp turn taken at 50 km/h, overshot and looped back.

**Changed:**
- **Stops outside shelters:** a jet standing inside a scenery footprint (its model's size, campaign/model_boxes.py) is met out along its nose, past the footprint's edge plus 10 m (`out_of_shelter`). The log says `RIDE <jet> is in a shelter (<model>): stopping N m ahead of it`.
- **Arrival:** within 12 m, or halted for 5 s within 30 m.
- **Braking:** a waypoint 30 m before every sharp turn (over 50°) and 40 m before each stop; 15 km/h from there through the turn and into the stop. Waypoints closer than 8 m together are dropped.
- **Progress in a shared chat for everyone, naming the pilots** (asked):
  - `Colt 4's ride: waiting for pilots to embark (15 s).`
  - `ferrying 2 pilots, stopping at Colt 4-1 (Wrycu), then Colt 4-2 (AI). ...`
  - `en route to Colt 4-1 (Wrycu). Next: Colt 4-2 (AI).`
  - `at Colt 4-1, waiting for Wrycu to disembark.`
  - `en route to Colt 4-2 (AI). The last stop.`
  - `at Colt 4-2, dropping off the AI pilot.`
  - `all pilots dropped off; the Humvee heads off.`
- **Colt 4 "had already taken off":** the previous test used it. Getting into its jet put the flight in DCS, and the next mission didn't have its jets, so it went to the AI. Committing another flight is the way on. But Enfield 7 was an hour off, and the ride only comes when Fly opens, 20 min before take-off.
- **The map still opened by itself before the ride:** the client opens it a second after the player becomes a blue spectator, and the server boards them a few seconds later. **Client script version 25:** the server sends `campaignRideSoon` as the player connects with a seat in a flight whose Fly is open (or opens within a minute), and the map stays shut until the ride starts (2 min at most). If the hello arrives before the mission's jets are known, which is usual, it's sent once they are. Install:
  ```bash
  cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
  ```

### Results (Run 35; video 2026-11-28 16-32, saved as "Arma Reforger")
- **The shelters worked:** both jets were found in `HANGARCOVERED3` shelters and the stops moved out 25 m. The ride ran end to end, and the chat messages tracked it.
- **Circles on the apron, nearly into some sheds:** DCS's road route ends at the road point nearest the jets, a dead end past the turn-off. The Humvee drove there and then U-turned back to the taxiway, looping round the Quonset huts and containers. Where the route met the shelters' stand spokes, it also hooked in and out of them.
- **Needlessly slow:** my braking points (15 km/h before every turn over 50°) slowed it at every hook. The user: the AI brakes on its own.

**Changed:**
- **Leaving the road** (`ride.leave_road`) at the point that makes road plus taxiways shortest, checked every 20 m, not at the road's end.
- **No U-turns** (`ride.despike`): a point where the route doubles back by more than 135° is dropped.
- **Straight across the paving** (`ride.pull_string`): from each point to the farthest later one the straight line to which stays within 15 m of a taxiway centreline, so no hooks in and out of stand spokes on an open apron.
- **No braking:** one speed. The route is smoothed (3 m) and waypoints closer than 12 m together are dropped. Redrawn at Colt 4's shelters (`build/rides/plan35b.png`), leg 1 is 6 waypoints with no loops.

### Results (Run 36; video 2026-11-28 17-58)
- **Generally better:** no circles. But it left the road early and drove across the dirt to the tarmac. Choosing where to leave the road by length alone made a straight hop over open ground look shortest.

**Changed:** in `ride.leave_road`, a metre of that hop beyond the paving (15 m round the taxiways) counts five times. It now stays on the road to where the road meets the tarmac, unless that's a very long way round. Each ride's route as planned (DCS's road route, the stops, every leg and its waypoints) is saved to `build/rides/last_ride.json`, so the next problem can be replayed from what was really driven, not a reconstruction.

### Results (Run 37)
- **Still crossed the dirt.** The saved route (`build/rides/last_ride.json`, drawn in `build/rides/run37.png`) shows why. The road route went to "the road point nearest the jets", the end of a dead-end service road that never reaches the paving. Every way off it crosses dirt, and it took the shortest crossing, about 100 m.

**Changed:** the road route goes to where a road meets the tarmac (`rides.road_start`). Taxiway points within 1.5 km of the jets, every 40 m, nearest first (up to 60), are checked for a DCS road within 25 m. Of those meeting points, the best six are routed along the roads, and the one with the shortest roads plus taxiways on to the jets wins. If no road meets the tarmac, it falls back to the road point nearest the jets. The log says `..., where the road meets the tarmac, N m from the jets`.

### Results (Run 38; F10 screenshots 2026-11-29)
- **Off the road across the dirt again, and a loop at the first jet.** DCS's road route was right: down the diagonal road towards the apron's north-west corner. The ride left it early, crossed about 100 m of dirt to the stand spoke at 66, and drove down the taxiway. Then it overshot south of Colt 4-1's stop and looped back. Wanted: stay on the road round its bend to where it meets the apron, then along the apron to 4-1 and 4-2.
- **Why:** the planner's idea of paving was "within 15 m of a taxiway centreline". The open apron at that corner is about 57 m from any centreline. So the road's real meeting point with the tarmac counted as dirt, and the search for where a road meets the tarmac (Run 37) found none (no ", where the road meets the tarmac" in the log). The loop came from the same thing: the straight line across the apron to the row looked unpaved, so it followed the centrelines past the stop and back.
- **The tests overwrote `build/rides/last_ride.json`** with a test ride. Run 38's route is rebuilt from a printout as `build/rides/run38_ride.json`. The tests now write to a temporary folder.

**Changed:**
- **DCS's own paving** (`rides.fetch_paving`): before planning, the server asks DCS for its surface type every 5 m within 700 m of the jets (`surface_grid`, 6 queries). DCS's runway type should cover the taxiways and aprons too. Those cells count as paving, except within 35 m of a runway. If they cover under 30% of the taxiways' own cells, DCS doesn't mark taxiways that way, and only the centrelines count. The log says `RIDE DCS's paving: N cells ...; it covers P% of the taxiways there`.
- **Where a road meets the tarmac** is now looked for along the paving's edge, not only by the centrelines.
- **Leaving the road** counts the metres off the real paving, hops onto the nearest paving, and is scored by the straightened route across it.
- **Replay:** the ride saves the paving grid with its route. `python3 -m tools.replay_ride` plans it again with the current code and draws it to `build/rides/ride.png` (`--file` for another saved ride). `build/rides/run38_fake_paving.png` is Run 38 replayed with paving traced from the F10 screenshot and the road carried to the apron. It goes the way wanted.

### Run 38, second try
As Run 37. In the log, check the `RIDE DCS's paving` line: what share of the taxiways does DCS's runway surface cover? If it's near 0%, this DCS doesn't mark aprons that way, and that needs another idea. Check also that the `RIDE start` line ends `, where the road meets the tarmac`. Watch whether the Humvee stays on the road round the bend to the apron, and drives along the row to 4-1 without the loop. Then run `python3 -m tools.replay_ride` and keep `build/rides/ride.png`.

### Results (Run 39; F10 screenshot 2026-11-29)
- **DCS's paving works:** its runway surface type covers 95% of the taxiways' own cells, and the aprons with them (6,487 cells within 700 m of the jets). The start line now ends `, where the road meets the tarmac`.
- **Still across the dirt, and through a shed.** The "meeting point" was a small paved strip by some sheds, 23 m from the diagonal road. A road point within 25 m of the paving's edge counted as meeting it, so the road route stopped there. The Humvee hopped the dirt onto the strip and drove straight across it, through a shed: the paving doesn't say what stands on it.
- **Both pilots dropped at the first jet.** At 4-2 after 21 s, with no "stuck" warning: it most likely halted short. "Halted for 5 s within 30 m" counted as there, and the leg between the two jets is only 56 m. Nothing recorded where it really was.

**Changed:**
- **Where a road meets the tarmac:** each place is scored by how far the road point itself is off the paving. If any road comes within 10 m of it, only those count. The log says `... where the road meets the tarmac (N m off it)`.
- **Buildings off the paving** (`ride.carve_paving`): the scenery's footprints within 700 m of the jets (known sizes only, so lights don't riddle the apron) are taken out of the paving, 2.5 m round. Straight lines across the apron go round them. The leg between two jets is straight only if nothing stands in the way. The log's paving line says how many cells were taken out under how many objects.
- **Arrival:** halted short counts as arrived only within a third of the leg (at most 30 m): 19 m for those 56 m. Each arrival is logged: `RIDE <group> at <jet>: N m from the stop (halted S s) after T s`.
- **The Humvee's track:** its position every second goes into `build/rides/last_ride.json`, with the scenery. `python3 -m tools.replay_ride` draws it as red dots. Run 39's file is kept as `build/rides/run39_ride.json`.

### Run 40
As Run 38. Check the `RIDE start` line's `(N m off it)`: a few metres means the road reaches the apron. Watch whether the Humvee stays on the road to the apron, misses the sheds, and drives on to 4-2 before the second drop. Afterwards, `python3 -m tools.replay_ride` and keep `build/rides/ride.png`. If something's wrong, the red dots show where it really went.

### Results (Run 40)
- **Acceptable** apart from one thing: **on the road stretch it drove beside the road**, past the guardrail by the fence. All the waypoints were "Off Road", so DCS's driver followed straight lines between DCS's road points, wherever those lie relative to the tarmac.

**Changed:** the road stretch of the first leg is sent "On Road" (`ride.waypoints(..., road_end)`), so DCS's own driver keeps to the road, as the ground war's convoys do. Only the waypoints before the one where it leaves the road change. That one and everything after are "Off Road" as before, and the route's points are unchanged (Run 39's route planned again: the same points).

### Run 41
As Run 40. Watch the road stretch: is it on the road now, and does it still leave the road at the same place for the apron? If it turns off somewhere odd or takes another road, `build/rides/last_ride.json` has the waypoints with their actions, and the red track dots in `python3 -m tools.replay_ride` show where it went.

### Results (Run 41)
- **On the road now:** the "On Road" stretch keeps to the road, and the route from the turn-off on is as before. The ride to the jets is acceptable.

### Black screen on leaving the server (found after Run 41)
- **Seen:** leaving the server (hosted from DCS) left DCS on a black screen every time; it had to be killed. The log shows the mission stopping and DCS going back to its menu, with the Hooks still running for minutes. The menu never drew.
- **Why:** going back to the menu, DCS loads the last mission (our session `.miz`) into the Mission Editor, and that failed: `onShowMainInterface: CoreMods/aircraft/FA-18C/Datalinks/Link16.lua:363: attempt to index field '?' (a nil value)`. `tools/miz/patch_mission.lua` builds each Client group by copying the template's player unit for every seat. The copy kept that unit's `datalinks`, naming its unitId (1) as the only Link 16 team member. Colt 4-2 (unitId 4, the second in its group) was neither in the list nor had an entry at index 2, so the editor's init indexed a nil and the menu never appeared. Any Hornet flight of two or more did it.
- **Changed:** the patcher makes each copied datalink's team members the group's own units, in seat order, and clears its donors, as the Mission Editor's defaults do (`tests/test_patch_mission.py` runs the patcher for real). The session mission from Run 41 fails the same check; one rebuilt with the fix passes.
- **To check:** fly a flight of two, leave the server: the menu should appear. The `Link16.lua:363` error should be gone from `dcs.log`.

### Results (Run 42: an A-10C flight at King Hussein Air College)
- **None of the ride's fixes:** the Humvee started clipped into a hardened shelter, drove a straight line to the jet and through it. The log: `RIDE no taxiway file for King Hussein Air College: the Humvee drives straight`. Without the taxiway network, the paving, roads, stops and routing are all skipped.
- **Why:** the network file was looked up by the airbase's name, and DCS's file is `King_Hussein.rn5`. 147 of Syria's 225 airbase names match no file, among them Aleppo (`Nejrab`), Kuweires (`Rasin_El_Aboud`), Bassel Al-Assad (`Latakia`), Marka (`Amman`), Al-Dumayr, Deir ez-Zor and Beirut. Prince Hassan only worked because its names match.

**Changed:** `taxinet.find` takes the file named after the base only if its network lies at the base. Otherwise it takes the file whose network does, from an index of every file's extent (parsed once, about 11 s, cached in `build/taxinet/syria.json`). Every Syrian airfield now finds its network, except Naqoura, Kharab Ishk and At Tanf, whose files have no taxiways. The log says `RIDE <base>: N taxiway segments, X km (DCS's <file>.rn5)`, or warns if there's none. The replay tools and `tools.airfield_buildings` use the same lookup.

### Run 43
The same at King Hussein Air College. Check the `RIDE King Hussein Air College: ... (DCS's King_Hussein.rn5)` line. (The index is already built; it's built again, about 11 s, only if a DCS update changes the files.) Then the rest as at Prince Hassan: start, roads, shelters, stops.

### Results (Run 43: Enfield 6, A-10C, King Hussein Air College)
- **The network was found** (`DCS's King_Hussein.rn5`), with DCS's paving (89% of the taxiways) and the scenery carved out.
- **The map still opened** as the player joined after the mission reload, 10 minutes before Fly. `campaignRideSoon` (map shut) was only sent when Fly opened within 60 s.
- **Started at a hardened shelter:** no admin building is known here, and the fallback "building nearest the jets" took `HANGARCOVERED3` ("hangar" in its name).
- **Across the dirt and through a plane:** the track (`build/rides/run43_ride.json`, drawn in `run43.png`) shows the 112 m leg from 6-2 to 6-1 planned as a straight line across an unpaved island between the taxiway loops, a revetment that DCS's object search doesn't return. DCS's driver went round it: east through jet 6-2, along the dirt north of the paving and back. Then the drive-off went straight on, south across the dirt.

**Changed:**
- **The map:** a player with a seat in a flight whose ride is still to come gets `campaignRideSoon` however far off Fly is, holding the map shut until Fly opens plus 2 min. The hotkey still opens it. Server side only.
- **The start:** never an aircraft shelter (`covered`, `shelter`, `ukrytie`, `bunker`, `revet`). Buildings first, then the tower, then hangars last: briefings aren't given in hangars (`ride.building_tier`). A base's real briefing building can still be mapped with F10 marks (`ride_starts`), or added to `ride.ADMIN_MODELS` once known.
- **Straight lines** (between jets, the drive-off, straightening across the apron) must, where DCS's paving is known, stay on it and keep 11 m from every parked jet (`ride.drivable`). Otherwise the leg follows the taxiways. The drive-off takes the taxiways out, whichever way they lead, if straight on isn't paved. Run 43 replayed (`build/rides/run43_replay.png`): 6-2 to 6-1 goes round by the taxiway, and the drive-off goes back out along the taxiways.

### Run 44
The same flight at King Hussein. Check:
- the map stays shut from joining to the ride (`RIDE player N: a ride is coming ... (N s at most)`);
- which building it starts at (`RIDE start ...`), and whether it's a sensible one;
- the leg between the jets and the drive-off stay on the paving and miss the jets.

### Results (Run 44, King Hussein Air College)
- **Started at the A-10:** `RIDE start on the taxiway (no tower or building found)`. With the shelters excluded, nothing was left: the search reached 1.5 km, and the base's buildings and tower are about 1.7 km from these shelters (the theater survey, `build/theater/syria-scenery.json`). The fallback, "the taxiway nearest a point 300 m north", was the end of Enfield 6-1's stand spoke, under the jet.

**Changed:**
- **The search reaches 3 km** (up to 2,000 matches). The log lists what matched: `RIDE buildings within 3000 m of the jets: <type> <count>, ...`. When none fits, what it saw goes to `build/rides/last_start.json` (`found`).
- **Not a briefing room:** the town's houses (`city`, `village`, `syria_block`, `syria_house`; Mafraq is next to the base) are left out. Warehouses, stores and tanks go last, with hangars ("warehouse" had matched "house"). From the theater survey, King Hussein now gets its tower (1.76 km away), unless DCS shows an office-like building nearer a taxiway.
- **The fallback start** is a taxiway point about 300 m from the jets and at least 60 m from each (`ride.fallback_start`).
- To get King Hussein a proper briefing building: survey it (`python3 -m tools.airfield_buildings --airbase "King Hussein Air College"`, as for Prince Hassan) and add its admin models to `ride.ADMIN_MODELS`, or map a start with F10 marks.

### Run 45
The same flight. Check the `RIDE buildings within 3000 m` and `RIDE start` lines, and where it starts. Then the drive (now about 2 km, on roads if the building has one) and the stops.

### King Hussein Air College surveyed (`tools.airfield_buildings`, 2026-11-29)
The user's call: B30/B31 the ATC tower, B32 a warehouse, B50 and the buildings round it the HQ, and **B39, B40, B41 the briefing buildings**. Models don't carry over: AIRFIELDS_BUILDING_13 is a briefing building at Prince Hassan (B195) but by the HQ here (B47), and nearer these jets. So known briefing buildings go by DCS map object id (`ride.BRIEFING_IDS`, from `build/airfield_buildings/<base>.json`), ahead of the model rules. For Enfield 6's shelters it picks B41 (AIRFIELDS_BUILDING_20), 2.0 km from the jets.

### Run 45 (instead of the one above)
The same flight. Check that `RIDE start` names AIRFIELDS_BUILDING_20 (B41) or one of B39/B40. Is the spot beside it sensible? Is the 2 km drive on the roads, then onto the paving? And the stops and the drive-off.

### Results (Run 45, King Hussein Air College)
- **Much better:** it started beside B41 and drove mostly on roads (the long stretch is the parallel taxiway).
- **Straight across the dirt at the start**, beside a street that led there. The log: `start beside AIRFIELDS_BUILDING_20 ... the way out 129 m in 3 points`. No DCS road was within 120 m of the building (`land.getClosestPointOnRoads`), so the street isn't in DCS's road network. The fallback way out (a grid round the footprints) knew nothing of streets, and `plan` then sent it "On Road" as if it were DCS's road route. Also, DCS's paving had only been fetched within 700 m of the jets, 2 km away.
- **Asked for (later):** players waiting for their ride count as at their jets for the bubble (backlog item 48).

**Changed:**
- **DCS's surface round the start building:** when it's more than 350 m from the jets, DCS's surface types within 450 m of it are fetched too. Road surface (type 4) now counts as paving, alongside runway (5), everywhere: joining, straight lines, the way out.
- **The way out keeps to paving and roads:** a metre over open ground costs five, as when leaving a road.
- **Only DCS's road route is "On Road"** (`plan(lead_road=...)`). A way out is "Off Road", so DCS drives what was planned.
- **The log says why there's no road start:** `RIDE no DCS road by the building: the nearest is N m off`. The ride saves every grid fetched (`paving` is now a list). `tools.replay_ride --at start` draws the start's end.

### Run 46
The same flight. Check the `RIDE DCS's paving and roads: ... of the start` line, and whether the Humvee follows the street from B41 rather than cutting across. Afterwards, `python3 -m tools.replay_ride --at start --radius 400`.

### Results (Run 46)
- **The start's way out is fixed:** it follows the street from B41.

### Run 47: waiting players as observers (backlog item 48)
Commit a flight (King Hussein or Prince Hassan) whose Fly is some minutes off, so you wait as a blue spectator after the mission reload. Check:
- the server log says `RIDE waiting at their jets, for the bubbles: <your jet>` once the session mission's jets are known;
- the base's ground units (its air defence and garrison, `GROUND ... spawned`) come into DCS while you wait, not when you get into the jet: look on the F10 map before Fly;
- getting into the jet changes the line to `nobody now` (your jet's telemetry takes over), with no flicker of the units round the base;
- leaving the server while waiting does the same.

### Results (Run 47: Colt 4 at Prince Hassan, waiting players on)
- **The waiting player counted:** `RIDE waiting at their jets, for the bubbles: Colt 4-1`, and the base's units came into DCS while waiting.
- **The camera didn't find the Humvee:** with all those units, 8 presses of F7 never reached it (`F7 didn't reach the Humvee in 8 presses`), so it fell back to placing the camera.
- **Off the road** (video `~/Videos/Replay_2026-11-29_20-07-09.mkv`): a regression from Run 45's change. Counting DCS's road surface as paving made every road point "meet the tarmac" (`where the road meets the tarmac (0 m off it)`, really 150 m short of it). The route also left the road 360 m in, with straight "Off Road" lines across the ground between road and taxiway cells.

**Changed:**
- **Road surface is no longer paving.** It's kept apart (`ride._road_cells`) and used only for the way out from a building with no DCS road (Run 45's street). Joining the tarmac, leaving the road and straight lines use DCS's runway surface (the tarmac) again. Run 39's route planned again: the same points as then.
- **Client script version 26:** to find the Humvee, F7 cycles friendly units only, newest first ("View friends mode" and "Objects switching direction reverse", LCtrl+PageUp), so the Humvee, spawned last, should come up at the first press. Both are put back once it's found, or if the ride stops. The press limit is 40 as a backstop. Install:
  ```bash
  cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
  ```

### Run 48
As Run 47, with client version 26. Check:
- the client log's `focus: watching the Humvee after N F7`, where N should be 1 or close;
- that F7 and the other F-keys cycle normally afterwards, in the jet;
- `RIDE start ...` ends `where the road meets the tarmac (N m off it)` with N a few metres, and the Humvee stays on the road to there.

### Results (Run 48)
- **Client script not updated** (the log says version 25), so F7 cycled the old way and gave up after 8 presses. Version 26's newest-first cycling is still untried.
- **The map opened in the committed flight again:** a race. The player became a blue spectator at 04:47:30.7, the map opened by itself at 04:47:31.7, and the server's `campaignRideSoon` came at 04:47:32.1. The server can only send it once the session mission's jets are known.

**Changed (client script version 26, as well as the F7 change):** a `campaignRideSoon` within 10 s of the map opening by itself shuts it again (`map: shut again, a ride is coming`). A map the player opened stays.

If version 26 still needs more than a press or two of F7, the next step is the user's idea: spawn the Humvee at the start before the bubble's units round the base.

### Run 49
Install the client script first (version 26):
```bash
cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
```
Then as Run 48. Check: `campaign client script loaded (version 26)`; the map shuts again, or never shows, in the committed flight; `focus: watching the Humvee after N F7` with N small; F-keys normal afterwards.

### Run 50: the squadron parked round the jets, and item 49's probe
The probe was a standalone Hooks script (`lua/devtools/item49_probe.lua`, deleted after Run 55: see git history); nothing in the engine
knows of it. Copy it in, then **restart DCS** (Hooks scripts load when DCS starts):
```bash
cp lua/devtools/item49_probe.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
```
dcs.log should say `probe49: loaded`. Delete the copy when item 49 is done.

1. `python3 -m campaign.server --scenario southern_syria` (the campaign carries on). Host the
   campaign mission as in Run 49.
2. Join and commit a flight whose Fly is a few minutes off, from a base where its squadron has
   more aircraft than the flight (King Hussein or Prince Hassan). Wait as a blue spectator after
   the reload.
3. **Squadron line** (server log): `DRESS <squadron> at <base>: N of M aircraft parked (S spots, K
   shelters)`. On the F10 map and on the ride, the squadron's jets are parked near yours, in
   shelters where some are close, nose to the taxiway, not overlapping buildings or each other.
4. **Run the probe:** type `probe49` in chat (the other players don't see it). The reply says
   what it did. On the F10 map: "Probe49: static with payload", "Probe49: Uzi 4-1's stand-in is an
   uncontrolled AI jet" on your own spot, and a block of numbered marks (`01 AM32a-60_01` ... `47
   Soldier M249`) on open ground near the jets.
5. **Look at them** (F10 map, then the F11 free camera, or on the ride):
   - the static with payload: are weapons on its pylons, or is it clean like the other statics?
   - your stand-in (the AI jet): weapons on it, your livery? Engines are meant to be off.
   - the gallery: for each number, what it is, whether it looks right beside a jet (ground power,
     tug, fuel truck, weapons loader, crew), and its rough size. Screenshots or a video are best:
     note the numbers you'd use, and any that are missing or odd.
6. **Fly** (the ride): as the Humvee drops you at your jet, the AI stand-in goes and you're put in.
   Check you spawn in your jet normally, on the spot, with no explosion or damage, and the right
   loadout.
7. **Optional:** an AI flight of your squadron starting while you're there: `DRESS <base> spot T
   to a flight: st:... goes` just before it spawns, and it starts on that spot. Strafe a parked jet
   of the line: `DRESS ...'s parked ... destroyed`, the news on the war map, and the wreck stays
   with no new jet on it.
8. Afterwards: type `probe49 save` (or just end the mission), and keep `Saved Games/DCS/Logs/
   probe49.log` (every `[probe49]` line; they're in dcs.log too) and the server log as `run50.log`.
   `probe49 clear` takes everything the probe put in DCS away again.

What the probe logs: `jet` (your jet, its spot and payload), `static_with_payload` (what DCS says
of the static and of the plain stand-in: ammo, size), `ai_stand_in` (made or not, the warehouse
count, whether the spot is free before and with it there), `ai_stand_in_gone` and
`..._2s_later` (its ammo just before it went: did the payload load; the spot free again?),
`player_jet S_EVENT_BIRTH` (how far from the spot you were born) and any hit, crash or dead
event of your jet in the minute after, and one `gallery NN <type>` line per candidate.

Watch for: a flight spawning on top of a parked static (DCS then doesn't count a static's spot as
taken), and `ai_stand_in` with `made=false` (DCS made no aircraft: perhaps the base's warehouse has
none of the type; the static stand-in is put back, so Fly still works).

### Results (Run 50)
- **Probe:** loaded once it told the environments apart by `StaticObject` (the Hooks have a
  `coalition`). `probe49` in the committed mission ran everything.
- **A static with a payload shows no weapons.** The AI stand-in (uncontrolled, on Colt 4-1's
  spot 17 at Prince Hassan) has its payload: 578 x 20mm, 2 AIM-9X, 4 AGM-88C, 2 AIM-120C.
  Prince Hassan's warehouse is unlimited (1000000). The spot counted as taken before the AI jet came.
- **Gallery:** 43 of 47 made. Not made: `SD10 Loadout Static`, `us carrier tech`, `Carrier Seaman`,
  `us carrier shooter`.
- Not checked yet: getting in where the AI stand-in was.

### Run 51: the ground crew mockup (`tools.crew_mockup`)
Stop the campaign server first (the mockup listens on its port).
1. `python3 -m tools.crew_mockup` (it builds `campaign-dev/campaign-crew.miz`). Host that mission
   (MULTIPLAYER > New server) and stay a spectator or take the slot.
2. Eight static Hornets park near the middle of Khalkhalah, each with a set round it: "before
   start", "arming", "fuelling", "parked", then four at random ("shelter" in a hardened shelter).
   F10 marks name each jet's set; a crash truck and a refueller stand on clear ground nearby.
3. Look from the F11 free camera: does each scene look right, is anything inside a wing, a
   building or a neighbour, are the turns right (the tug facing the nose, the bomb lift facing the
   jet)? Note jet numbers and items.
4. F10 > Other > Campaign: **New mix** (the next seed), **Day/night** (the light cart on), **Clear**.
   The terminal prints each jet's spot, set and items, and anything DCS refused.

### Results (Run 51)
- **The open-ramp sets look right.**
- **Hardened shelters:** a jet in one got an open-ramp set: a crewman on the shelter's roof, crates
  on its wall. Its spot wasn't typed a shelter (68), and nothing checked the items against
  buildings.

**Changed:** the mockup fetches the scenery within 60 m of each jet (the ride's `footprints`
query). A jet standing inside a building's outline is in a shelter and gets the "shelter" set.
Its items stay inside the outline: 8 m from the walls along the jet (the earth berm; Syria's
`hangarcovered*` are 30 m deep, 38 m wide) and 1.5 m from the mouth and back. Every item keeps
1.5 m off every other building. The terminal says which jets are in a shelter, its model and size.

### Run 52
`python3 -m tools.crew_mockup` again. Check the shelter jets' lines (`in HANGARCOVERED..., 30 x
38 m`) and that their power cart, fire bottle and toolbox stand inside, on the floor, off the walls.
Try **New mix** a few times.

### Results (Run 52)
- **Shelters fixed:** the shelter jets get the shelter set, inside, off the walls. New mixes look good.

**Changed:** the crew is in the campaign (campaign/dressing.py, `[server] ground_crew`, on). In the
session mission, round each committed flight's jets a "ready" set (before start, arming or
fuelling; the shelter set in a shelter), and round about 60% of the squadron's parked jets a
"parked" set. Nothing goes in a lane 9-27 m ahead of any jet's nose: the ride's Humvee stops 15 m
ahead of each jet and drives along the row there, and the jets taxi out that way (so the parked
set's tug at the nose is left out there). A seat's crew goes once its jet has moved 3 m, the
flight's once it has taken off or gone to the AI, a parked jet's with its static.

### Run 53: the crew in the campaign
`python3 -m campaign.server --scenario southern_syria`, commit a flight, wait as a blue spectator.
Check:
- the server log's `DRESS crew_<flight>_<seat>: <set>, N items` for each of your flight's jets and
  some `crew_<squadron>_<spot>` ones, and `DRESS ground crew: N jets, M statics`;
- on the ride: the crew round your jets and the parked ones, nothing in the Humvee's way, it stops
  beside each nose as before;
- in the jet: the crew stays while you start up; as you (and your wingman) start to taxi, `DRESS
  <unit> is taxiing: its crew goes` and it's gone before you reach it;
- an AI flight starting from the squadron's spots: its parked jets' crew goes with the statics.

### Results (Run 53)
- **Confirmed in game:** crew round the flight's jets and the parked line, nothing in the
  Humvee's way, and each seat's crew goes as its jet starts to taxi.

### Run 54: AI flights held on the ramp before take-off (backlog item 49)
New `[bubble]` settings in `config/campaign.toml`: `air_early_s = 360`, `air_early_nm = 5`,
`air_start_lead_s = 300`. At the start each base has about one flight (the one you'd commit), so
add some with `tools.add_flight` (a test aid that edits the save; the server must be stopped):
1. `python3 -m tools.add_flight` lists the squadrons. Then, for the base you'll fly from, e.g.
   `python3 -m tools.add_flight blue_hornets --in 12 --count 2` (Prince Hassan; two 2-ships due off
   in 12 and 13 minutes of campaign time, copying the squadron's route and loadout).
2. `python3 -m campaign.server --scenario southern_syria`, commit your own flight from that base,
   and wait as a blue spectator. The added flights come into DCS once they're 6 minutes from
   take-off (about 6 minutes after the clock starts moving), held about a minute, and start 5
   minutes before it.

Check:
- the war map's news and the server log: `<flight>: held on the ramp` for each such flight soon
  after the session mission loads, and `DRESS crew_<flight>_<n>: ...` for its jets;
- on the ride: real jets of your base parked with their weapons on, engines off, crew round them,
  on their squadron's spots (`DRESS <base> spot T to a flight: st:... goes` just before);
- at take-off minus 5 minutes: `<flight>: starting up`; they start, their crew goes as each jet
  moves (`DRESS fl:...#1 is taxiing: its crew goes`), and they taxi out;
- **time the start-up:** from `starting up` to the flight's `takeoff` event in the log (and when
  they start to taxi). If they leave late or very early, `air_start_lead_s` needs changing;
- nothing aborted as stuck (`never took off; aborting`), and no taxi jam with your flight.

### Results (Run 54: Enfield 3 and Chevy 9 added at Prince Hassan with `tools.add_flight`)
- **Held, then started, as planned:** each came in 6 minutes before take-off (on the squadron's
  static spots 8, 19 and the next two, in hardened shelters), armed, engines off, a shelter crew
  round each jet. "Starting up" a minute later. A planned flight, Colt 4, was held the same way
  without help.
- **Crew off as they rolled out:** each jet moved about 1.5 minutes after its start; its crew
  went then. Both taxied with nothing hit.
- **Late:** they taxied to the far end of the runway (the worst case at Prince Hassan): Enfield 3
  rolled for take-off about 9 minutes after its start, 4 minutes after its take-off time.

**Changed:** `air_start_lead_s` 300 -> 600 (10 minutes: covers that taxi; on a short one they
leave up to 5 minutes early, which is harmless), and `air_early_s` 360 -> 660, so a flight is still
held a minute before it starts.

### Run 55: armed stand-ins (backlog item 49)
New: `[server] armed_stand_ins = true`. The jets the ride drives to are uncontrolled AI jets with
the flight's loadout, on the seats' own spots, removed as you get in. The mission bridge's
`client_groups` query now gives each seat's parking spot (it loads from the repo: nothing to copy).
`python3 -m campaign.server --scenario southern_syria`, commit a flight, wait as a blue spectator.
Check:
- before Fly, on the F10 map and F11: your jet and your wingman's show the flight's weapons;
  no `RIDE armed stand-in for ...: ...; a static instead` in the server log;
- on the ride: F7 still finds the Humvee first (the stand-ins are units now, spawned before it);
- **getting in (the one untested thing):** the Humvee drops you, you're put in your jet on its
  spot, normally, no explosion or damage, the loadout right; your AI wingman spawns on its spot;
- the crew round the jets as before, and it goes as you taxi.
If getting in goes wrong, `armed_stand_ins = false` puts the statics back.

### Results (Run 55: Colt 4 at Prince Hassan)
- **Confirmed:** both stand-ins armed (born as units `Stand-in Colt 4-1`, `-2`), the camera found
  the Humvee at the first F7 (`watching the Humvee after 1 F7`), and getting in where the armed
  stand-in was worked: in the jet on its spot, loadout right, the wingman on its spot. No warnings.

### Run 56: kneeboard pages (backlog item 39)
`python3 -m campaign.server --scenario southern_syria`, commit a flight, and get in. The server log
says `SESSION <callsign>: 5 kneeboard pages`. In the cockpit,
open the kneeboard (K; `[` and `]` turn pages). Check:
- the pages for your flight, in order (`PACKAGE`, `MAP`, `ROUTE`, `TARGET & THREATS`, `AIRFIELDS`), readable
  (in VR too), after any pages the mission already has;
- the route: bearings and distances match the HSI or the F10 map's ruler between steerpoints,
  altitudes and times sensible, coordinates match the F10 map's; the target's altitude is the
  ground's there (the F10 map's elevation under the cursor);
- the route's remarks (towns, water, borders, the front) match what you see from the cockpit;
- the map: your route and your package's as the war map draws them, shared legs dashed in both
  flights' colours;
- threats: the sites the war map shows on your flight's route; enemy air: any enemy CAP you meet
  near the route was listed as expected, and the enemy's fighter squadrons by type and base;
- package: the weather matches the mission's (F10 map's weather, or the editor's); the expected
  runway is the one the tower gives you, and the wind's direction is where it comes *from* (the
  page adds 180 to the mission file's, which stores where it blows to: if the page's wind is
  backwards, that's wrong); your payload matches what's on the jet (counted from its pylons: Run 56's
  Hornet showed 2 HARMs for 4; for every type's stores to be named, run the stores probe once:
  copy `lua/devtools/stores_probe.lua` to `Saved Games/DCS/Scripts/Hooks/`, start DCS to the main
  menu, look for `STORES-PROBE: wrote N stores` in dcs.log, then `python3 -m tools.extract_stores`;
  delete the probe after); the other flights' IP, target and egress
  times match where you see them (F10 map);
- airfields: tower and TACAN/ILS match the F10 map's airfield info (the radio menu's tower frequency).

### Run 57: the taxi page on the kneeboard (backlog item 47)
Tried first: a picture in the mission shown during the ride (DCS unpacks only the mission's `DTC`
and `KNEEBOARD` folders, not `l10n`, so it never showed), then the war map's window during the ride
(worked, but dropped for the kneeboard). Nothing shows during the drive now.

No client script change (it's version 26 again; a newer copy from the tries is harmless).
`python3 -m campaign.server --scenario southern_syria`, commit a flight. The server log says
`SESSION <callsign>: taxi page, runway NN (wind ...)` at the commit. In the jet, the kneeboard's
second page (after the package) is TAXI. Check:
- the runway in use, take-off time, taxi length and wind at the top;
- the airfield: the runway in use darker, its number behind the end you take off from, the
  take-off arrow, each jet's route in orange (the lead's wider), the red hold short bar;
- each jet numbered by seat on its spot, and under the view each seat's callsign and pilot;
- the runway is the one the tower gives you, and the route is the one you'd taxi.

### Run 59: the route as sequence 1 in the jet
The Hornet cartridge built into the session mission (Run 25: it loads itself) now has the flight's
waypoints in sequence 1, at their planned altitudes and cruise speed, attack steerpoints at ground
level. `python3 -m campaign.server --scenario southern_syria`, commit a Hornet flight, Fly. Check:
- the HSI shows the route as a sequence (SEQ 1), drawn as a line through the waypoints in order;
- the waypoints' elevations: the target's at ground level, the others at the planned altitude;
- the DTC window (RShift+RCtrl+K): ROUTE SEQ 1 lists every waypoint;
- a cold start (`[server] player_start = "cold"`): is it there without a MUMI transfer?

## Run 66: what keeps F7 from the Humvee? (`tools.ride_probe`), backlog items 14 and 49

In Run 65 (build/saves/support_test.json), the ride's F7 search never reached the Humvee: all 40
presses circled Prince Hassan's airbase reference point, 1.4 km out, and the client script fell back
to placing the camera after 20 s. In the nine rides before, F7 found it at the first press. New in
Run 65: the squadron parked as uncontrolled AI aircraft (whose route point is the airbase
reference point), and an AWACS, two tankers and an A-50 airborne. This tries each alone.

1. `python3 -m tools.ride_probe 2>&1 | tee run66.log`, host `campaign-dev/campaign-p20.miz` (or a
   p22 mission from before: it builds and loads one at Khalkhalah). Client script version 26.
2. **Baseline:** pick blue, stay in spectators, `-ride`. Expect `RIDE ... focus: watching the
   Humvee after 1 F7`. Get in the jet, then go back to spectators.
3. **Parked as the campaign parks them:** `-parked` (8 uncontrolled Hornets on the free spots
   nearest the jets, `PARKED` lines), then `-ride`. Note what the RIDE focus line says and where
   your view goes on each F7. Then `-clear`.
4. **Parked, route point on the spot:** `-parked spot`, `-ride`, note it, `-clear`.
5. **AWACS:** `-awacs` (an E-3A 30 nm west, as the campaign spawns one), `-ride`, note it, `-clear`.
6. Send `run66.log` and what you saw. If one of these breaks F7, that's the one to change (or the
   ride stops relying on F7); if none does, it's something else in Run 65 (the 47 crew statics,
   the garrison), and the next probe tries those.

**What Run 66 found (2026-12-03):** parked AI jets don't break F7 (with 8 of them, the first press
found the Humvee). Every ride after a fresh mission load worked; every ride after the player had
watched a unit picked on the F10 map (a tanker; in Run 65 likely the AWACS) failed: F7 left the
camera where it was. (The -awacs runs failed to spawn: the probe was older than the code.)

**Run 66b: client script version 27.** When F7 doesn't move the camera (2 presses in a row) or
hasn't reached the Humvee in 10, it presses F11 (free camera), then F2, then F3, each followed by
F7 again; placing the camera is the last resort.

1. `cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/`
   and restart DCS (the client script loads at start). Restart the probe too:
   `python3 -m tools.ride_probe 2>&1 | tee run66b.log`.
2. Load the mission, `-ride` (expect `watching the Humvee after 1 F7`), get in the jet, back to
   spectators.
3. On the F10 map, pick a unit and watch it (as you did with the tanker), then `-ride`. Expect
   `F7 isn't moving the camera`, a view key, then `watching the Humvee after N F7 after F11` (or F2,
   F3). If it says `placing the camera instead`, none of them worked: send the log.
4. `-awacs`, then `-ride` from a fresh mission load, to rule the AWACS out.

**Run 66b/c results:** with version 27, after a jet, F7 stayed put through F11, F2 and F3 (only F11
moved the camera at all). But the player's own F7, after a jet, reached a Humvee (`-humvee`): the
script differs only in pressing "friends only" first. **Version 28** tries all units (still newest
first) before the view keys. Test as in Run 66b step 3: expect `watching the Humvee after N F7 after
all units`.

**Run 66d (version 28): fixed.** After a jet, F7 stuck twice, then `pressed all units ... watching
the Humvee after 1 F7 after all units`. So: once a player has been in a slot, DCS's "friends only"
view mode matches nothing; all units, newest first, still reaches the Humvee at once. Friends only
stays first (fresh spectators, busy bases); the stuck check costs about a second after a slot.
With an E-3A up (`-awacs`, from a fresh load), the ride found the Humvee too: the AWACS doesn't
affect F7.

## Run 67: what is F7 showing in the campaign? (client script version 29)

In the campaign (build/saves/support_test.json, version 28), both rides (Ford 2 at Muwaffaq Salti,
Springfield 7 at Prince Hassan) failed differently from Run 66: F7 did move the camera, but every
press swung it about 44° round one point near the airbase reference point, 1.5 km out, 2 m off the
ground; "all units" and the view keys gave the same circle. So F7 sits on one object there and never
reaches the Humvee; it isn't the friends-only filter. The spectator view started on the template
mission's tanker (Aerial-2, Texaco11). Version 29 names the object nearest the camera's line of
sight on each F7 line (`looking at <unit> (<type>, id, group) N m out`).

1. `cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/`,
   restart DCS (the server log says `client script (version 29)`).
2. `python3 -m campaign.server --save build/saves/support_test.json`, commit a flight, wait for the ride.
3. Send the `RIDE player 1: focus:` lines (build/logs/server.log): the `looking at` names what F7 orbits.

**Run 67 found (2026-12-03):** F7 was on Prince Hassan's garrison (`gu:gar_ab_prince_hassan_1`, 44
soldiers in a ring round the base), walking it one soldier a press from #44 down; the 40 presses
ran out at #7. The garrison spawned in the same second as the Humvee (the waiting player brings the
ground bubble round the base), so the Humvee wasn't first in F7's newest-first order. Earlier rides
found it at once because nothing spawned with it.

**Fix (server):** the ride waits for the ground bubble to catch up before it spawns the Humvee
(`GroundSpawner.settling`: nothing being spawned or due; 30 s at most), then 2 s more. The server log
says `RIDE Ride <callsign>: waited N s for the ground bubble`. Test as in Run 67: expect that line,
then `watching the Humvee after 1 F7`.

**Run 67b (ride_test.json): the server fix didn't do it.** The garrison was up 3 s (and in another
ride, 12 s) before the Humvee, and F7's first press still landed on its soldier #44, the object
whose id is just below the Humvee's, then went on down. A ride that worked (Enfield 6, same base,
same garrison just before the Humvee) went to the Humvee at once, so it isn't only spawn order. The
ride still waits for the ground bubble (harmless, kept).

**Client script version 30:** newest first gets one press; then all units *forward* (from the unit
just below the Humvee, one step up should be the Humvee); then all units newest first (Run 66);
then F11, F2, F3. The camera counts as on the Humvee when the object on its line of sight is the
Humvee, not only by distance. Only the last failed try tells the rider (each retry did, every 5 s).
Test: copy the client script, restart DCS (`client script (version 30)`), `--save
build/saves/ride_test.json`, ride. Expect `watching the Humvee after 1 F7 after all units, forward`
(or `after 1 F7`).

**Support comms confirmed (2026-12-03, ride_test.json):** Overlord 1 on 251.0 and its picture on
the Hornet's datalink; Texaco 1 on 253.0, TACAN 42Y; Arco 1 on 252.0, TACAN 41Y. Backlog item 14,
step 4 done in DCS.

**Run 68 (2026-12-03): confirmed.** Client script version 30 found the Humvee (`after 1 F7 after all
units, forward`) on two rides, and with "a ride is coming" sent at the client's hello the map no
longer opens by itself before the ride.

## Run 69: support on the kneeboard and the war map (backlog item 14, step 5)

`python3 -m campaign.server --save build/saves/ride_test.json` (rebuild it first if it's moved on:
Springfield 7 about 21 min out). No client script change. The server log says
`SESSION Springfield 7: 7 kneeboard pages` (with the taxi page). Check:
- **kneeboard, last page `SUPPORT`:** Overlord 1 (E-3A, 251.0), Texaco 1 (KC135MPRS, 253.0, TACAN
  42Y, "Basket: fits your jets"), Arco 1 (KC-135, 252.0, TACAN 41Y, "Boom: not for your jets"),
  each with its track (near what, bearing and range from Prince Hassan and from a steerpoint, flight
  level) and time on station; that the bearings and ranges match the F10 map, and the times DCS's
  clock;
- **kneeboard `MAP`:** the tracks as grey dashed ovals with callsign and radio, where they are;
- **war map (Ctrl+Shift+F8):** the tracks as dashed blue ovals with labels (hover: type, radio,
  flight level, times), and a `SUPPORT` section in the panel;
- **F10 > Other > Campaign > Status:** `Support on station, blue: Overlord 1 AWACS 251.0 FL300, ...`.
A flight planned with a tanker (Flight.tanker, a long-range one) also shows `Your tanker:` on the
SUPPORT page and `Tanker:` under its own flight on the PACKAGE page: Springfield 7 has none.

**Run 69 (2026-12-03): confirmed.** The SUPPORT kneeboard page, the tracks on the kneeboard and war
maps, the war map's SUPPORT panel section and the status lines, as described.

## Run 70: an escort with the AWACS (backlog item 14)

`python3 -m campaign.server --save build/saves/escort_test.json` (Pontiac 7, two F-15Cs, already with
Overlord 1; Springfield 7 21 min out), stop any server still running first. The escort is in DCS
whenever Overlord is (from the start, wherever you are). Check:
- the server log's `PLAN blue ...: ESCORT Overlord 1's escort` (or `... escort skipped`), and the
  status: `Support on station, blue: Overlord 1 AWACS 251.0 FL300, until ..., escort Colt 3 (2x F-15C)`;
- the mission's log (dcs.log): `[campaign] fl:blue_escort_N: Escort on fl:blue_awacs_M (group ...)`
  when the escort spawns (or `... isn't in DCS: Orbit instead`);
- on the F10 map: the escort near Overlord, following it round its track, a little below and behind;
  it should go for red fighters that come within 30 nm, then come back;
- the SUPPORT kneeboard page's `Escort:` line, and the war map's panel (`escort Colt 3`).

**Run 70 (2026-12-03), first try:** the escort worked (`fl:blue_escort_33: Escort on fl:blue_awacs_28`),
but the player had joined and committed an F-16 flight (Ford 2) without the F-16 installed: DCS
never put them in its cockpit (its birth came as AI). The real fault was the campaign's: a waiting
player stopped counting for the bubbles as soon as their slot was a jet or their flight was in DCS,
not when their own jet showed up in telemetry; it never did, so nobody counted and the bubbles
emptied DCS, the AWACS and its escort too. Now a seated player counts at their jet until their own
unit is in telemetry (or the flight takes off), whatever keeps them out of it. Also found: the escort only came into DCS
within 60 nm of a player; now it's in DCS whenever its AWACS is.

**Client script version 31:** the client script reports its DCS's aircraft modules (its
`Mods/aircraft` folders) in its hello; the war map's Join for a flight the player can't fly says
`<callsign>: needs the F-16C module`, and Join, Commit and Fly are refused for it.

**Run 70 again:** copy both scripts and restart DCS:
```
cp lua/client/campaign_client.lua lua/hooks/campaign_hooks.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/
```
Then `python3 -m campaign.server --save build/saves/escort_test2.json` (stop the old server first):
Springfield 7 (Hornets, yours, committed, 21 min out) and Dodge 3 (two F-15Cs) escorting Overlord 1.
Check the server log's `MAP player 1 has the client script (version 31); modules: A-10C_2, FA-18C,
JF-17, Su-25T, TF-51D`, the war map's F-16 and F-15 flights saying `needs the ... module`, and the
escort as above, then fly Springfield 7.

**Run 70 again (escort_test2.json):** the counting fix held (Overlord and the escort in DCS from the
start), and the Escort task resolved (`fl:blue_escort_33: Escort on fl:blue_awacs_28 (group
1000108)`), but Dodge 3 didn't join Overlord: from 12 nm off it flew away, heading 036-050 true,
climbing to 36,000 ft and accelerating to 628 kt, 33 nm off two minutes later (not towards red's
A-50, 89 nm at 001, nor its orbit point or base).

## Run 71: why doesn't the escort join? (`tools.ride_probe -escort`)

Stop the campaign server, then `python3 -m tools.ride_probe 2>&1 | tee run71.log` and host
`campaign-dev/campaign-p22a.miz` (or let it build one). Pick blue, stay a spectator, then for each
variant: `-awacs`, wait 30 s, `-escort <variant>`, watch the F10 map and the ESCORT lines for 2-3
min, `-clear`:
1. `-escort campaign`: the campaign's spawn table (Escort in a ControlledTask, EngageTargets Air on
   the first point);
2. `-escort noengage`: without EngageTargets;
3. `-escort plain`: the Escort task alone, not in a ControlledTask.
Expect the ESCORT lines' distance to fall to about 1 nm and stay there. No red aircraft here: if all
three join, the campaign's escort was going after something red.

**Run 71 found (2026-12-03):** in all three variants the escort flew to its own waypoint (the
AWACS's track) at route speed first; its Escort task only started there, the AWACS 12 nm on by
then, so it chased in afterburner (up to 839 kt, closing about 390 kt) and was 7 nm behind when
cleared. In the campaign (Run 70), it wasn't chasing Overlord at all: its heading (038 at 734 kt)
was the lead-pursuit course to red's A-50 60 nm away (heading 078, 440 kt): weapons free, AI
fighters go for any enemy they see, and Overlord's datalink showed it.

**Fixed:** an AWACS's escort is "open fire" (only what its task names: the Escort task's 30 nm
round the AWACS) with no EngageTargets; its Escort task runs from its first point (the station
isn't a waypoint in DCS, so it goes home when its time's up); in the air with its AWACS in DCS it
spawns beside it (behind, below, to its right, on its heading), and the AWACS spawns first.

## Run 72: the escort beside the AWACS (`tools.ride_probe -escort`)

As Run 71 (probe, blue spectator), each: `-awacs`, wait 30 s, then the variant, watch 2-3 min, `-clear`:
1. `-escort beside`: the ESCORT lines should stay about 1 nm from the start;
2. `-escort far`: from 10 nm, they should turn straight for the AWACS and join;
3. `-escort beside red`: a red A-50 60 nm east as well: they should stay with the AWACS.

**Run 72 (2026-12-03): confirmed.** `beside`: 1.1-1.2 nm from the AWACS throughout; `far`: from
10 nm it turned for the AWACS and closed to 1.5 nm in two minutes; `beside red`: it stayed at 1.1 nm
with a red A-50 60 nm off.

**Run 70, third try (2026-12-03): confirmed.** In the campaign (escort_test2.json), the escort
spawned beside Overlord and stayed with it, red's A-50 up.

## Run 73: a 4-ship (backlog item 54)

`python3 -m campaign.server --save build/saves/four_ship_test.json` (stop the old server first;
rebuild it with the scratchpad's four_save.py if it's moved on). Springfield 7 (SEAD, Hornets) is
an uncommitted 4-ship taking off 25 min after the server starts, you in seat 1, seats 2-4 empty.
1. On the war map, Springfield 7 shows 1/4 seats; press Commit: "1 player, 3 AI".
2. After the restart: four Hornets parked together, the stand-ins on all four, the taxi page
   listing Springfield 7-1 to 7-4 (7-2 to 7-4 AI).
3. Fly at T-20: one Humvee stopping at your jet, then at 7-2, 7-3 and 7-4 ("dropping off the AI
   pilot").
4. In the jet: the kneeboard and cartridge as before; the three AI wingmen start and follow you.

Not testable alone: growing (a third player joining a full 2-ship) and the two Humvees (four
players): unit tests only.


## Run 74: parked aircraft at every airfield near players (backlog item 53)

Any save with a committed Hornet flight at Prince Hassan; `[server] parked_nm = 40`.
1. Mission loads: the server log has `DRESS VFA-... at Prince Hassan` as before, and a `DRESS ... at`
   line for every other squadron whose base is within 40 nm of the players' jets (King Hussein
   Air College's A-10s, if it's that close), none for bases further off.
2. Fly towards Muwaffaq Salti: about 40 nm out, `DRESS ... a player near` for the Vipers, the
   KC-135s and the MPRS. Over the base: F-16s on the fighter spots with their tails, the tankers
   only on spots big enough, no ground crew round them.
3. Fly away: once you're 50 nm off, `nobody near, its parked aircraft go`, and they're gone from
   the F10 map. Fly back: they're back on the same stands.
4. An AI flight from Muwaffaq Salti due off while you're near starts from its squadron's parked
   jets (their spots, their tails).
5. The AWACS's next slot: it starts on the ramp at Marka in DCS (on the F10 map there), wherever
   you are; a tanker only with you within 100 nm of Muwaffaq Salti. If a base has no spot that
   fits it: `takes off without DCS instead`.
6. Watch the frame rate and the object count as the bases fill (and the Humvee's camera, Run 65).

## Run 75: DEAD apart from SEAD (backlog item 51)

`python3 -m campaign.server --save build/saves/dead_test.json` (stop the old server first). Made
with `python3 -m tools.dead_test --save build/saves/dead_test.json --site red_sa6_3` from a copy
of campaign.json (rerun it on a fresh copy if the save has moved on): Ford 8, a Hornet DEAD 2-ship
with 4 AGM-154A each, on the Tha'lah SA-6 (49 nm), off 25 min after the server starts, with Colt 1
(Hornet SEAD, HARMs) and Pontiac 7 (Hornet escort, AIM-120s) in its package; all open to players.
DEAD on day 1 of a normal war is rare: front DEAD scores below CAS, BAI and strikes.
1. The war map: DEAD packages against SAM sites near the front, each with its own SEAD flight on
   the same site (and an escort when red fighters reach it). No SEAD flight on its own.
2. Join a DEAD flight: a Viper has 2 AGM-154A JSOWs (stations 3 and 7), a Hornet 4 (2, 3, 7,
   8), not HARMs; the kneeboard lists them, and its TGT and the war map's target are the SAM site.
   These two loadouts aren't DCS's stock ones (data/custom_payloads.json): check DCS accepts them
   and the JSOWs release on the site.
   The Hornet's PP targets: the kneeboard's **GPS WEAPONS** page (after TARGET & THREATS) lists
   PP1 for each station, lead's and #2's: on the radar and the launchers. Type one in (stores
   page, JSOW, MSN, PP1, TGT UFC: POSN LAT and LON, ELEV FEET) and check PP1 isn't X'd out and the
   HSI shows it on the vehicle; release in PP and watch where it goes (F10, or the F6 weapon
   view). Then one in TOO with WPDSG on the TGT waypoint. Note the elevations aren't "?" (DCS was
   asked for them) and that the coordinates match the vehicles on the F10 map.
   An AI F-15E DEAD flight carries 4 GBU-12 and 3 CBU-103, also custom: check it spawns armed.
3. Watch an AI DEAD flight near you in DCS: does Ground Attack with EngageTargetsInZone (Air
   Defence, 3 km) make it bomb the site's launchers and radars? (Not tried in DCS yet: if it
   doesn't attack, try group task SEAD or an AttackGroup on the site's group.)
4. The server log: `PLAN blue ... stopped by ...: its DEAD first` when a site stops a package,
   and the DEAD planned in a later hour.

**Run 75, first try (2026-12-05): the loadout's confirmed.** Ford 8 spawned with its custom load:
the JSOWs, the AIM-9Xs, the ATFLIR and the tank. Not checked yet: the JSOWs released on the site,
the kneeboard's list, and the AI flights' (SEAD, escort, an F-15E's CBU-103s) in DCS.

## Run 76: fast time on the war map (backlog item 42)

Host from your DCS, any save (campaign.json). Copy the new client script first (version 32):
`cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/`.
1. As a spectator, open the war map (Ctrl+Shift+F8): a row of buttons **1x 2x 4x 8x 16x** above
   Map/Terrain/Satellite, `[1x]` greyed. If the row is cut off or the labels don't fit, say so.
2. Press **8x**: "War at 8x (you)" in DCS, the map refreshes with `WAR 8x` after the clock, and
   the upcoming flights' T- countdowns run 8 times faster (8 s a second). The server log:
   `TIME War at 8x`. Wait a few minutes: flights take off on the map, the clock line moves on.
3. Join a flight due off in more than 20 min (don't commit): the war stays fast until Fly would
   open, then "War at real time: Fly is open for <callsign>" and the buttons above 1x grey out
   with "Real time: Fly is open for ..." in the panel.
4. Leave it, press 16x again, then take a blue slot (or Commit and Fly a flight): back to 1x as
   soon as you're in a unit ("War at real time: <you> is in DCS").
5. Commit after fast time: the session mission's time of day is the campaign's (the map's clock
   line before Commit), not DCS's old one: the sun is where the map says.

**Run 76 (2026-12-05): confirmed in game.** The time buttons work as above: the row shows, the war
runs at the speed pressed, it drops to real time for Fly and for a player in DCS, and the session
mission starts at the campaign's time.

## Run 77: target pictures from DCS itself (`tools.target_photo_probe`), proof P17

Can a target picture (backlog items 29 and 50) be made from DCS's own graphics? (a) The war map's
satellite view, zoomed on the target, with our drawing over it; (b) photos the host's DCS takes
from camera positions the server picks, with the drawing added afterwards. About 20 minutes.

Copy the photo probe into the Hooks (delete it after the run), then restart DCS:
`cp lua/devtools/photo_probe.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/`.
The client script and the campaign Hooks are the ones you have.

1. `python3 -m tools.target_photo_probe`. Host `campaign-dev/campaign-p20.miz` (MULTIPLAYER > New
   server) and stay a spectator. The probe spawns a red SA-6 battery 1.5 nm north of Khalkhalah
   and prints `TARGET SA-6 ... 5 vehicles found of 5 ... N buildings near`. Type `-help` in chat.
2. **(a)** `-sat`: the war map opens on Satellite, 1.5 nm across, with the battery's vehicles in
   red and numbered, building outlines in white, the run-in arrow, N and a scale bar. Then
   `-sat 0.5`, `-sat 0.25` and zoom in with the wheel. Say: how close the imagery stays sharp,
   whether the white outlines sit on the buildings in the imagery, and whether the drawing is
   readable. Do `-sat 1.5 map` too, to compare.
3. **(b)** `-keys`: the probe prints a `PHOTO {"step":"keys", ...}` line. Send it.
4. `-place`: the view goes to the free camera and steps through four shots (straight down with
   north up, straight down with the run-in up, 1.5 nm out on the run-in, 1 nm off to the side),
   holding each one for 3 s. Did the camera go there and stay put?
5. `-photo`: the same, with a screenshot of each. The probe saves them in `build/target_photos/`,
   both the raw picture and one with the drawing (`<shot>_fov70.png`). Check whether the red boxes
   sit on the vehicles. If they're off by a consistent zoom,
   `python3 -m tools.target_photo_probe --overlay build/target_photos --fov 50,60,70,80,90`
   redraws them; tell me which field of view lines up.
6. `-at N E` moves the battery (for example somewhere with more buildings) and `-hdg 200` changes
   the run-in; repeat 2 and 5 if it's worth it. Labels on screen (if the mission shows them)
   will show in the photos; say so.

Send the probe's output, the `PHOTO-PROBE` lines from dcs.log, and a couple of the drawn pictures.

**Run 77 (2026-12-17): both work.**
- **(a) Satellite view:** the war map opens on the battery in Satellite mode and stays sharp
  zoomed in far past 0.25 nm (roads, lane markings, trees). The ground between the features is
  flat colour: the editor's imagery has less detail than the 3D scene. The vehicles' footprints
  sit where the photos show them (launcher 4 on the west edge of the highway). Problems in the
  drawing: the footprints drew as open outlines with no fill, the numbers sit 35 m off their
  vehicles (too far once zoomed in), and the N arrow's letter and the scale bar were off the
  window (the map window is wide: `scale` is the width, so ±0.8 of half of it north or south is
  out of view). No buildings near this spot, so their footprints weren't checked against the imagery.
- **(b) Photos:** `-keys` found all three commands (screenshot 257, F11 16, zoom reset 177).
  `-place` held every shot in F11 on the first try (`LoSetCameraPosition` every frame, read back
  exactly). `-photo`: DCS took all four screenshots (3440x1440 .jpg in `Saved Games/DCS/Screenshots`)
  but the probe reported "no new screenshot file": a bug in the folder listing (a `local` declared
  with the `pcall`, so the function wrote a global). Fixed; the pictures were drawn offline.
- **Field of view:** with the zoom reset, the free camera's horizontal field of view is **80°**
  (on a 3440x1440 screen): at 80 the boxes sit on the vehicles to a few pixels in the straight-down
  shot; at 70 they're about 15% too far out.
- **In the pictures:** the bottom status bar (F11's position readout) and the chat window, if
  open. In multiplayer DCS also tells everyone "BLUE player ... took a screenshot".
- **The run-in shot** (1.5 nm, 1500 ft, 80°) shows the battery tiny in a wide landscape: a true
  eye's-view, but too wide to pick out the vehicles. A narrower view needs a zoom (not yet tried).

## Run 78: the darkroom after a commit (`campaign.server`), backlog item 50

Committing a strike, BAI, SEAD or DEAD flight should now photograph its target before the session
mission loads (campaign/darkroom.py). About 20 minutes. Copy the new client script (version 37) and
remove the photo probe from the Hooks, then restart DCS:
`cp lua/client/campaign_client.lua ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/`
`rm ~/Games/dcs-world/drive_c/users/tim/"Saved Games"/DCS/Scripts/Hooks/photo_probe.lua`

1. Run the campaign server as usual and host its mission from your DCS. As a blue spectator, join
   a **DEAD, SEAD, BAI or strike** flight on the war map (one due off in 20 to 30 minutes), and
   Commit. The log says `DARKROOM Colt 1: loading ...campaign-darkroom.miz (N vehicles, run-in ...)`.
   DCS says "Photographing Colt 1's target" and loads the darkroom.
2. **The slot screen:** in the darkroom you land on the slot screen. Wait 5 s without touching
   anything: does it go by itself (the script asks to be a spectator)? If not, the chat asks you
   to pick Spectators: do. Say which happened.
3. **The shots:** the view goes to the free camera above the target (no info bar at the bottom),
   then out on the run-in, a few seconds each. Don't press anything. Log lines:
   `DARKROOM {"step": "taken", ...}` twice, then `done`. Then the session mission loads as after
   any commit.
4. **The page:** in the jet, the kneeboard has **TARGET PHOTOS** after the target page: the target
   from overhead with the run-in up and from the run-in, the vehicles ringed and numbered, the
   run-in arrow, N and a scale. Do the rings sit on the vehicles? Is the light right for the time
   on target? Is anything on screen in the pictures (chat, messages, the map)?
5. A **CAP or CAS** commit goes straight to the session mission, as before (`DARKROOM ...: no
   photos (a CAP flight)`).

Send the server log's DARKROOM lines, and the page (or a screenshot of it). The raw pictures are in
the save's `darkroom/` folder (`build/saves/darkroom/` by default).

**Run 78 (2026-12-17): confirmed in game.** Committing Uzi 3 (BAI on an SA-A tank battalion, 18
vehicles, in a town) built the session mission, loaded the darkroom, took both pictures and loaded
the session mission with a TARGET PHOTOS page after the target page. The darkroom added 27 s to the
commit (13:05:56 to 13:06:23). **The slot screen went by itself:** the script's move to spectators
left it 1.4 s after the darkroom loaded (no "pick Spectators" in the chat). No info bar, chat or
map in the pictures; the light was the time on target's. Seen:
- In the run-in picture (1 nm out) the 18 rings and numbers pile up on one spot: there it should
  be one ring round the target, numbers only overhead.
- The commit's "restarts in 15 s" message went while the darkroom was loaded (no campaign bridge):
  `message failed: mission` (the war map's notice still went).
**After Run 78:** the run-in picture has one ring round the target (numbers only in the overhead
picture), and the commit's message ("restarts into the darkroom ... then with its jets") goes before
the darkroom loads. Also fixed: `Engine.mission_call` takes a `timeout`, so the base works' surveys
(`WORKS <base>: what's there unknown: ... unexpected keyword argument 'timeout'`) run again.

**Run 79 (2026-12-17): the Run 78 fixes confirmed.** Uzi 3 again: the commit's message went
before the darkroom (no `message failed`), the darkroom took 23 s (14:39:50 to 14:40:13), the run-in
picture has one ring round the target and the overhead one the numbers, and the works surveyed King
Hussein Air College (55 spots, 4851 buildings, 17 works). Seen: **the player's own seat was refused
for 10 s** after the session mission loaded (`slot_denied ... (Uzi 3 has gone to the AI)`, five
times, then `player_slot`). Slot ids belong to one mission, but the last mission's closed slot (Uzi
3 went to the AI there) stayed in the Hooks' rules until the session pushed new ones, at the end of
`on_mission`, after the stand-ins, dressing and works (12 s). **After Run 79:** the Hooks drop the
per-slot rules when a mission starts loading, and the session pushes its rules as soon as it knows
the slots, before the extras. Copy the Hooks again.

## Run 80: camps, depots and supply columns (`campaign.server`), backlog item 44

What's new in DCS: each formation standing near a player has a camp behind it, each army depot
near a player has a yard, and supply columns of trucks drive the roads to formations. All server
side: no new client or mission script. The Hooks from Run 79 (slot rules dropped on a mission
load) still need copying if that wasn't done.

1. **Start** the server as usual (`python3 -m campaign.server --scenario southern_syria`) and
   join. Commit a flight against a red formation (BAI or CAS) and fly towards its target, or any
   flight and fly towards the front. The server log says what's laid as it goes:
   `CAMP <formation>: N statics, x of y stock (supply z%)` and
   `DEPOT <depot> (red): k of 8 pieces, N statics, w of s stock wrecked`. The war map shows the
   depots ("SAA 121th Brigade" and so on) and the supply columns (a truck symbol).
2. **A camp:** about 300 m behind a red formation (away from what it attacks, or back towards
   its town): tents, a command post, a generator, trucks, a fuel truck, fuel pens and an
   ammunition dump (a SAM battery: a tent, a generator, two trucks). Is it on clear ground, clear
   of the formation's vehicles and the road? Does it look like a camp? Bomb or strafe its trucks,
   fuel pens or dump: `CAMP ...'s <type> destroyed: supply 100% -> 86%`, and a news line.
3. **A depot yard:** round an SAA brigade's base: container yards behind T-walls, a fuel farm,
   an ammunition dump, crate stacks under nets, a truck park, guard posts. Anything on a
   building, a road or another piece? Hit its stock: `DEPOT ...'s <type> destroyed: N% of its
   stock gone`. Fly off past 25 nm and back: the yard is laid again with what was destroyed as
   wrecks.
4. **A supply column:** `SUPPLY <source>: a supply column for <formation>` every 6 h of campaign
   time (fast time helps), and `GROUND <source>: supply column: spawned, 5 vehicles` near a
   player. Does it drive on the road towards its formation? Destroy some trucks: its delivery
   (`SUPPLY ... delivers N% to ...`) is less by that share. On arrival its trucks go from DCS.
5. **Frame rate:** laying a camp is about 20 statics, a yard 80-100, one at a time. Any hitch?

Send the server log (the CAMP, DEPOT, SUPPLY and GROUND lines) and screenshots of a camp, a yard
and a column.

**Result (2026-12-19, partial):** with `--see-all` (it works: `SESSION see_all` on each build), a
new campaign. The Shahba SA-2 battery's camp was laid when it spawned near the player
(`CAMP Shahba: SA-2 battery: 9 statics, 2 of 2 stock`) and seen in DCS. Not seen yet: an army
formation's camp (the target battalion was still on the road), a depot yard, a supply column
(the first goes at campaign hour 6), and destroying stock. The `WORKS ... : mission` warnings at
the end are the mission closing while the works were being cleared.

**Result (2026-12-19, second flight):** with `--air-start` (works: started at 6,000 ft over Ramtha,
then over Netafim). Camps laid and seen for the 1st and 3rd BCTs, the IDF 7th Armoured Brigade
and two Hawk batteries. The IDF mechanised battalion had no clear ground behind it (no camp;
acceptable). **Netafim's yard: only 2 of 8 pieces**: the base is crowded, and pieces only got 6
checks on rings out to 290 m. Fixed: rings to 560 m, 12 checks with at most two on each ring
(`campaign/depots.py`), so a piece gets out to open ground. Still to see: the full yard, destroying
stock, and a supply column.

## Run 81: lasting damage (backlog item 15)

Two parts. The probe first: its answers set how hard the campaign hits a bridge to put it back
down, and whether runway damage can show in DCS.

**Part 1, the crater probe** (standalone; delete it when done):

```bash
cp lua/devtools/crater_probe.lua "$SG/Scripts/Hooks/"
```

Start any mission (the campaign's is fine), get in a jet on the ramp, and type in chat:

1. `-crater` (three 250 kg blasts along the nearest airfield's runway, orange smoke on each), then
   `-crater 50 500 2000`. Is there a crater at each? Look from the F11 free camera or taxi out.
   Does a jet taxiing or taking off over one get damaged or stopped?
2. Fly to a bridge (any road bridge over a river or wadi) and type `-bridge` within 3 km of it:
   blasts of 250, 500, 1000, 2000, 4000 and 8000 kg on it, 5 s apart, until it's down (red smoke
   on it). Note the size it fell at, and whether it looks destroyed. Try two or three bridges.

Each blast is on screen and in dcs.log (`CRATER-PROBE`). Then `rm "$SG/Scripts/Hooks/crater_probe.lua"`.

**Part 2, the campaign** (`python3 -m campaign.server --scenario southern_syria --see-all`): bomb
a bridge on a road (with `--air-start` near one). Expect `DAMAGE Bridge NNN's span (NNN) destroyed`,
and "bridge ?" on the war map (since 2026-12-24 no news line for an enemy bridge: see "War news held back"). In the next mission, fly near it again:
`DAMAGE Bridge NNN: 1 of 1 destroyed put back down`. Is it down in DCS?

**Result (2026-12-22):** the probe's `-bridge` dropped Bridge 95117748 (`CAR_BRIDGE_2LINE`, life 50)
with its first blast, 250 kg, and the campaign recorded the span beside it, Bridge 95117747, as
destroyed and cut its road. Bridge blasts now start at 250 kg. `-crater` ran on King Abdullah II's
runway (2026-12-19, three 250 kg blasts). **Fixed:** the campaign "put back down" a bridge a second
after it was destroyed, in the same mission; harmless for a bridge, but at a site it would have
ignored the player's next kills for some 10 s. **Confirmed** the
same day: the bridge was down again in the next mission.

**Part 3, a site's building** (the probe's `-site`; copy the probe in again, restart DCS):

```bash
python3 -m campaign.server --scenario southern_syria --see-all --air-start "Fuel depot near King Abdullah II 2@6000"
```

Type `-site` in chat: orange smoke on one of the depot's 10 buildings, then 10 s later blasts until
it's down. Expect `DAMAGE Fuel depot near King Abdullah II 2's obj_NNN (NNN) destroyed` and the news
"10% destroyed" (more if fuel tanks beside it go too). `-site 3` does three at once. In the next
mission (within four campaign days): `N of N destroyed put back down`. Are the same ones down, and
nothing else?

**Result (2026-12-22):** `-site` on the depot: a fuel tank (`FUEL_STORAGE_TANKS`, life 200) down after
75 kg, and the tank beside it went with it. The campaign recorded both (10%, then 20% destroyed, in
the news), and didn't put them "back down" in the same mission (the fix above). **Confirmed** the
same day: both down again in the next mission (not counted: whether the blasts took any others).

**The probe's runway craters (2026-12-19):** visible, and they rock the plane taking off.

## Run 82: runway craters (backlog item 15)

Stop the server, then put King Abdullah II's runway 60% down in the save (kept as `campaign.json.bak`):

```bash
cp build/saves/campaign.json build/saves/campaign.json.bak
python3 - <<'EOF'
import json
p = "build/saves/campaign.json"
d = json.load(open(p))
d["state"]["objectives"]["ab_king_abdullah_ii"]["feature_damage"] = {"rwy_0": 0.6}
json.dump(d, open(p, "w"))
EOF
python3 -m campaign.server --scenario southern_syria --see-all
```

Fly from King Abdullah II, starting on the ramp (no `--air-start`). Expect `DAMAGE King Abdullah II:
runway 60% down, 4 of 4 craters` soon after spawning. Are there four craters, all on one side of the
centre line? Was anything parked or taxiing hurt? Can you take off down the clear side? Do AI
flights still take off?

**Result (2026-12-22):** 3 of 4 craters on King Abdullah II (one left out: something close by), nothing else
damaged. They were too far to the side to matter: a take-off down the centre was clear of them. Now 15% of
the runway's width from the centre line, not 30%. No AI flights were seen taking off.

## Run 83: squadrons leave a cratered runway

With King Abdullah II damaged as in Run 82 and the Hogs based there, start the server and load the mission.
Expect the news "Hogs (A-10C) moves to ...: King Abdullah II's runway is cratered", their planned sorties
cancelled, and pairs of A-10s on FERRY flights due off from 15 minutes later, 5 minutes apart (start-up and taxi come on top). Wait near the
runway: do they get off past the craters? Once the last pair is off: `AIR Hogs (A-10C) is based at ...`, and
their next sorties are from there. After the repair (15 h from 60%), they go home.

To wait less, start the server with the ferries due off after 2 minutes, 2 minutes apart, for that run only:

```bash
python3 -c "import campaign.basing as b; b.FERRY_LEAD_S = b.FERRY_SPACING_S = 120; from campaign.server import main; main()" --scenario southern_syria --see-all
```

**Result (2026-12-22, the short wait):** the move to Zarqa was decided and four pairs of A-10s started up at
King Abdullah II, but none had taxied four and a half minutes after their engines were running. DCS logged the
airfield itself as `dead` as our craters went in (also in Run 82's log): it closes a cratered runway to the AI
(forum users say for about an hour, however many craters). Players can still take off. **Left like that on
purpose:** AI flights in DCS at a cratered airfield are stranded there. Not checked: what the campaign does
with them in the end, and whether they go once DCS reopens the runway.

## Run 84: your own bombs on a runway (backlog item 15)

Restart the server as usual and load a new mission (the mission script changed; the Hooks didn't). An
undefended runway is easiest: your own side's counts too, as damage but not as a strike. King Hussein Air
College has no squadrons:

```bash
python3 -m campaign.server --scenario southern_syria --see-all --air-start "King Hussein Air College@8000"
```

1. Drop one bomb on the runway. Expect in the log `DAMAGE weapons.bombs... on King Hussein Air College's
   runway (Enfield 1): N% down`, and some 6 s later the news "King Hussein Air College's runway hit by 1
   bomb from Enfield 1: N% down" (a Mk-82 about 10%, a Mk-84 about 25%).
2. Drop a few in a ripple across it. Only those on the runway should count, in one news line.
3. In the next mission, fly near it: `DAMAGE King Hussein Air College: runway N% down, ... craters`. Its
   craters are the campaign's usual places for that much damage, not where the bombs fell.

Also new: a player's kills count as their side's strikes. Before, only the AI jets' did (intel didn't know a
player's jet by its seat's name). Destroy a vehicle, or part of a camp, depot or airfield: the log says `INTEL
blue: ... struck by Enfield 1: result unknown`, the war map shows it struck, and after landing comes the
claim ("Enfield 1 back: claims ...").

## Run 85: wrecked vehicles stay (backlog item 15)

Restart the server and load a new mission (the mission script changed).

1. Destroy some vehicles of a formation, some near an airfield if you can. The log says `WRECK gu:...#3 (T-72B)
   stays 120 h`, or `24 h: near a major site`. Away from major sites about half of them say nothing: those don't
   stay.
2. Load the next mission (commit a flight) and fly back: `WRECK n laid, 0 waiting, 0 taken away: n in DCS`. Are the
   burnt-out vehicles where they died, facing the same way? Is each type a wreck, not a whole vehicle?
3. One on a road or runway: do AI columns or jets get past it?
4. **Aircraft:** destroy a parked jet: `WRECK a MiG-23MLD of ... on the ground stays 24 h`. In the next mission, is
   its wreck on the same stand, and no other jet on it?
5. **Lost in a strike outside DCS:** after an AI strike on a base (`AIR ... strikes ...: n aircraft destroyed`; fast
   time helps), the log says `WRECK a ... lost at ... stays 24 h`. Fly there within a day: are the wrecks on
   parking stands, clear of the parked jets?

## Run 86: industrial sites matter (backlog item 15)

No new mission script. On the war map, click a red factory, refinery, fuel depot or power plant: it says what it
does ("Makes new vehicles"). Bomb some of its buildings: the news says "...: 30% destroyed", and the map marks it
"?" until its side has looked. After recon it says "Damaged: working at 70%".

## Runs 84 to 86 without flying them: the damage test

`tools/damage_test.py` runs the server on a war of its own (`build/saves/damage_test.json`, new each time; the
campaign's save isn't touched) and sets everything off near King Abdullah II. Stop the usual server, have any
mission running in DCS, then:

```bash
python3 -m tools.damage_test          # --jet F-16C_50, FA-18C_hornet or F-15ESE for another jet
```

It loads its mission; pick blue and you're put in a jet in the air, 4 nm from the airfield. F10 > Other > Damage
test has a button for each: bomb the runway (AI Vipers with real bombs, so the bomb tracking is tested), blow up
vehicles, a parked jet, the factory and power plant near Zarqa, then load the next mission to see it all still
there. Each says OK or FAILED on screen and in `build/damage_test.log`. Not covered: credit for a player's own
strikes (the bomber isn't a campaign flight), wrecks away from major sites, and the enemy's sites on the map.

**First tries (2026-12-22):** vehicle, parked jet, factory and power plant recorded as destroyed. The bomber never
dropped, with its task on the waypoint over the runway or from the start. Every bombing task in DCS's missions (44 of 44)
gives its target as `x` and `y`; ours gave only `point`, as the scripting documentation has it. Changed
too, but not enough by itself. **What fixed it:** bombers with their task at a waypoint on the way in dropped, a red
Su-24 and a blue Viper alike (blue bombs its own airfield), and the one with it over the target, as the campaign's
strikes had it, didn't: DCS starts a point's tasks only when it's reached. The strikes' task is now on the waypoint
before the target (`flight_spawn._bomb_on_the_way_in`). The button's four bombers are all built that way now: KAB-500s,
JDAMs, FAB-500s, and one as if respawned on its run in. **Confirmed (2026-12-22):** all four
dropped: KAB-500, GBU-31, FAB-500 and the respawned one's Mk-84; two hit the runway (26%, then 41% down).

**Second mission (2026-12-22):** the garrison's wrecks were back, but not the airfield's own fuel trucks (statics, forgotten
unless the base's stores were hit: laid whole again), and 2 of 4 garrison wrecks never came ("2 waiting"): survivors
had been put on the dead ones' posts. Now trucks and cars of an airfield's works, ground crews and camps leave wrecks
too, nothing new is laid on them, and survivors take the other posts. To see: HEMTTs wrecked in the next mission, and
`WRECK n laid, 0 waiting`.

**Confirmed in DCS (2026-12-22):** all of the damage test: bombs on the runway counted, craters, vehicles (HEMTTs too),
the parked jet, the factory and power plant, and all of it still destroyed in the next mission. One finding: the
Su-24's laser-guided KAB-500s missed the runway every time, by 616 and 661 m, while JDAMs (2 and 6 m) and plain bombs
hit or came close. Red's strikes don't carry them (BetAB-500), but its Su-24s' DEAD load does, and blue's Vipers and Strike
Eagles strike with laser-guided GBU-10s. **To see:** the button now sends one of each strike type with the campaign's
own load. Do the GBU-10s hit?

**Result (2026-12-22):** they do: a Viper's GBU-10 at 4 m, an F-15E's GBU-12 at 5 m. A Su-24's BetAB-500 missed by 424 m
from 19,000 ft and a Su-17 at 21,000 ft dropped nothing. One bomb landed from each. Now the campaign's strikes are told to
drop all they carry (`expend` "All"), and the button sends an F-15E at the campaign's 22,000 ft and red's Su-24s and Su-17s
at 5,000 to 15,000 ft, to find a height for red's strikes. The log says how many each dropped and how many were
seen landing (the same, or the bridge's tracking misses some).

**Result (2026-12-22, heights):** all bombs dropped were seen landing, so the tracking misses none.

| Bomber | Height | Dropped | From the aim point |
|---|---|---|---|
| F-15E | 22,000 ft | 4 of 6 (GBU-12s, not its 2 GBU-10s) | 5-10 m |
| Su-17 | 7,000 ft | 6 of 6 | 20-113 m |
| Su-17 | 11,000 ft | 6 of 6 | 125-196 m |
| Su-17 | 15,000 ft | 6 of 6 | 379-428 m |
| Su-24 | 5,000, 9,000 and 13,000 ft | 0 of 4 | |

Red's Su-17s and Su-24s now run in 1,450 m above the ground (what 7,000 ft was there). A Su-24 is back on "Auto" (one
bomb), the only setting it has dropped with. **To see:** the button now sends six Su-24s (BetAB-500s with Auto, Four and
Two; FAB-500s, FAB-250s and FAB-1500s with All) and a Su-17 as the campaign does, coming down from 22,000 ft.

**Result (2026-12-23, low run in):** the campaign's Su-17 came down from 22,000 ft, levelled off and dropped: runway closed.
None of the six Su-24s dropped, with any bombs or amount. Every Su-24 that has dropped was at 15,000 ft or higher on Auto, one
bomb each, 50-420 m off (KAB-500s 600 m). So a Su-24 now runs in at 15,000 ft on Auto. **To see:** the button sends
five Su-24s at that height, BetAB-500s and FAB-500s, on Auto, Two and All: does any drop more than one?

**Result (2026-12-23, Su-24s at 15,000 ft):** all five dropped what they were told to, so it was the height.

| Bombs | Told to drop | Dropped | From the aim point |
|---|---|---|---|
| BetAB-500 | Auto | 1 of 4 | 166 m |
| BetAB-500 | All | 4 of 4 | 234-312 m |
| FAB-500 | Auto | 1 of 4 | 82 m |
| FAB-500 | Two | 2 of 4 | 54 and 80 m |
| FAB-500 | All | 4 of 4 | 172-192 m |

None hit the runway. A Su-24's strikes now carry FAB-500s and drop two from 15,000 ft (one pass of each was flown, so the
order may be partly luck). The button is back to one of each type as the campaign sends them.

## Do SEAD and DEAD flights attack? The SAM test

`tools/sam_test.py` works like the damage test, on its own war (`build/saves/sam_test.json`). Stop the usual server, have
any mission running in DCS, then:

```bash
python3 -m tools.sam_test          # --jet as for the damage test
```

It loads its mission; pick blue and you're in the air over the desert east of H4, invisible to SAMs. Then it all starts
by itself: a pair at each SAM site round you (SA-6s against blue, Hawks against red), each trying something else (`CASES` in
the tool). SAMs only fire at the other side, so red's lanes lie between blue's. The SAMs shoot back, but can't shoot anyone down.

Each result is said as it ends, and all together at the end, 17 minutes at most. `build/sam_test.log` has every shot, what
was only dumped, where it landed, and the sites' radars on and off. A SEAD flight is also OK if the site was silent for 60 s or
more. F10 > Other > SAM test runs them all again.

**First runs (2026-12-23), from 24 nm, no SEAD ahead,** with the task at the target (as the campaign has it) or from the IP, 16 nm.
What was really fired is from dcs.log: most of what the test first called "fired" was dumped to get away from a SAM.

| Flight | Really fired | Destroyed |
|---|---|---|
| F-16C SEAD, at the target | nothing; dumped its 4 HARMs | nothing |
| F-16C SEAD, from the IP | 1 HARM of 4, which hit the SA-6's radar but didn't destroy it | nothing |
| Su-17 SEAD, from the IP | 2 Kh-58s of 4, both hit | the Hawk's search radar |
| F-16C DEAD, at the target | no JSOW; dumped all 4, then strafed the site with its gun | the radar, by gun |
| F-16C DEAD, from the IP | all 4 JSOWs, from about 15 nm; no hit seen | nothing |
| F-15E DEAD, from the IP | nothing; dumped everything 10-12 nm out | nothing |
| Su-24 DEAD at the target and from the IP, Su-17 DEAD from the IP | nothing; hit by Hawks, all six jets dumped their loads 8-11 nm out | nothing |

The SA-6 fired first, at jets about 17 nm out, so the IP is too late as well.

**Weapons alone (2026-12-23), at Hawks that hold fire:** Su-24s' TV-guided Kh-29Ts hit with all 4, and a Su-17's first one
hit too, from 4-5 nm. Su-24s' laser-guided KAB-500s: 3 dropped from 20,000 ft, nothing destroyed when last looked at.
Each jet fires one weapon a pass, and a pass takes 1.5 minutes or more.

**All at once (2026-12-23):** nobody dumped anything, with "Restrict Jettison" or without. What destroyed what is from dcs.log.

| Flight | Fired | Result |
|---|---|---|
| F-16C SEAD from 40 nm, three ways | a HARM at 40 nm each | the SA-6's radar destroyed, all three |
| F-16C DEAD from 40 nm, alone and behind SEAD | all 8 JSOWs, 29-38 nm out | no kill by a JSOW; they strafed the sites afterwards |
| F-15E DEAD from 16 nm, behind SEAD | 3-4 GBU-12s, from 5-6 nm | all 4 launchers by the end (SEAD had the radar) |
| F-15E DEAD, alone, not evading | 4 GBU-12s | radar and 3 launchers |
| Su-17 SEAD from 40 nm | 3 Kh-58s, 4 Kh-25MLs | both radars, 2 launchers, the command post |
| Su-24 DEAD, Kh-29Ts, alone, not evading | all 4 | 2 radars, 2 launchers; hit twice by Hawks |
| Su-24 and Su-17 DEAD, Kh-29Ts, behind SEAD | nothing: came within 5.5-6.4 nm and went home | what was destroyed was their SEAD's |
| Su-24 DEAD, the campaign's laser weapons, Hawks holding fire | nothing in 14 minutes | nothing |
| Su-17 DEAD, the campaign's laser weapons, Hawks holding fire | 4 Kh-25MLs from under 2 nm, no Kh-29L | 2 radars, a launcher |

Open: why the Su-24s and Su-17s behind SEAD never fired. Perhaps they don't find a site whose radars are dead; AttackGroup, which
names the target, might do it. The summary's "destroyed" counts the SEAD pair's and guns' kills too, and it closed the JSOW lanes
before the late ones.

**In the campaign since (2026-12-23), for AI flights:** SEAD and JSOW flights get their task 40 nm before the site, other DEAD
flights 16 nm; SEAD and DEAD may not dump their load; AI Vipers' DEAD load is GBU-12s (players keep JSOWs) and the Su-24's
Kh-29Ts. Players' steerpoints are as before.

**Nine pairs, all DEAD behind SEAD (2026-12-23):** no SA-6 fired: each site's radar was hit by a HARM from 40 nm. The Hawks fired 11
times, at the Su-17s flying SEAD, and hit three.

| Flight | Fired | Killed itself |
|---|---|---|
| F-16C SEAD, as the campaign | 1 HARM | radars off for the rest of the run |
| F-16C DEAD, GBU-12s: searching the area, and AttackGroup | 4 each | 3 each |
| F/A-18C DEAD, GBU-38s and GBU-12s | 4 GBU-38s, 7-8 nm out | 4 |
| Su-24 DEAD, Kh-29Ts, searching the area from 16 and from 40 nm | nothing, both | nothing |
| Su-24 DEAD, Kh-29Ts, AttackGroup | 4 | 4 |
| Su-17 DEAD, AttackGroup: Kh-29Ts | 4 | 4 |
| Su-17 DEAD, AttackGroup: Kh-25MLs and Kh-29Ls | 1 Kh-25ML | 1 |

So red's jets don't find a site whose radars are dead. **In the campaign since:** where a DEAD flight's attack starts, the mission script
makes its site's group its target (`CampaignBridge.attack_group`; a Script task on the route, as the site often isn't in DCS when the
flight spawns), and it searches the area if the site isn't there. AI Hornets' DEAD load is GBU-38s and GBU-12s (players
keep JSOWs), the Su-17's Kh-29Ts. The test now sends each type that
flies DEAD just as the campaign does, behind SEAD.

**Six types, as the campaign sends them (2026-12-23): confirmed.** All six found their site by name at the attack point ("attacking
SAM test site ..." in dcs.log), and every weapon fired killed something. Nobody dumped. An SA-6 fired once and the Hawks 3 times, no hits.

| DEAD flight | Fired | Killed itself | Site's vehicles gone |
|---|---|---|---|
| F-16C | 3 GBU-12s | 3 | 3 of 5 |
| F/A-18C | 5 GBU-38s | 5 | 5 of 5 |
| F-15E | 4 GBU-12s | 4 | 4 of 5 |
| A-10C | 4 AGM-65Ds, 8.6-9.5 nm out | 4 | 5 of 5 |
| Su-24 | 4 Kh-29Ts | 4 | 6 of 6 |
| Su-17 | 4 Kh-29Ts | 4 | 6 of 6 |

**To see:** the same in the real campaign.

## The debrief (backlog item 16)

The window opens in the briefing room since client script 50 (asked 2026-12-28); before that, out of the jet or on the ride back. Nothing to fly: copy
`lua/client/campaign_client.lua` to `Saved Games/DCS/Scripts/Hooks`, restart DCS, stop the usual server, have any mission running in DCS as the host, then:

```bash
uv run python -m tools.debrief_test
```

1. Pick blue once its mission has loaded: you're put in the briefing room, back from two sorties (a BAI and a runway strike).
2. **Look for:** the Debrief window opening by itself about 2 s after you're in. Does it sit well over the room, does the mouse work in it, can you drag it?
   "Later" shuts it; the war map's (Ctrl+Shift+F8) Debrief tab opens it again.
3. Choose an answer and file it: the second sortie's form follows; file that and the window goes. Do the whiteboard's clicks work again?
4. F10 > Other > Debrief test > Two more debriefs: the same again.

The screen says OK or FAILED; the log is `build/debrief_test.log` (`DEBRIEF` and `DAMAGE-TEST` lines).

Seen (2026-12-28): the window opened in the room and both debriefs were filed, but it came 38 s late: the form waited for the server's tick, held up while
DCS spawned the war at the mission's start. It's sent at once now; to be seen: the window about 2 s after you're in.
Client script 53 (asked then; seen in DCS, only the File button's text was cut off, fixed since): a clipboard at the bottom right, the answer you pick circled in pencil (again: none); where you drag it is where the next one opens. **Look for:** its
top edge (the title bar) as brown as the board, the clip over the paper, the circle round the answer you click (an X instead: its picture couldn't be written).

## War news held back (backlog item 16)

With the usual server and god view off, fly a strike on an enemy bridge or runway and hit it. The log has `DAMAGE ...` and
`NEWS held back (the enemy's): ...`, but the war news and Traffic say nothing of the result, and a bridge is `bridge ?`
on the map. File the debrief: Traffic has `BDA ...: down (pilot report, ...)` and the map says `bridge down`.

## Pilot records (backlog item 16)

With client script 43 and the usual server: war map, **War** tab, **Pilot records** (beside Campaign history). Do both
buttons' labels fit? Before you've flown it says so. Then fly a sortie: take off, shoot something down if you can, land,
leave the jet, file the debrief. Are the hours, the landing, the kill and your report right? The log has it on its `PILOT` lines.

## The campaign history (backlog item 16)

With client script 43 and the usual server: open the war map, **War** tab, **Campaign history**. Does the window open over
the map, with all its lines and buttons showing? Do Earlier, Later and Latest page through the days, the ones with
nowhere to go greyed out? The log has what's kept on its `HISTORY` lines.

## The briefing room probe (backlog item 41)

Can the server move a pilot from a VNAO Ready Room seat into a jet and back, and do changed slides show within one
mission? Standalone (`lua/devtools/room_probe.lua`); needs the mod, hosted from your DCS, about 5 minutes. No engine.

```bash
python3 -m tools.room_probe
cp build/campaign-room.miz "$SG/Missions/campaign-dev/"
cp lua/devtools/room_probe.lua "$SG/Scripts/Hooks/aa_room_probe.lua"
```

1. Restart DCS (Hooks load at its start). MULTIPLAYER > New server, `campaign-dev/campaign-room.miz`.
2. Pick blue, unpause if it's paused, and type `-go` in chat. It puts you in the room.
3. Follow the messages. When asked, look at the screen and type `-logo` or `-photos`. The moves are automatic.
   If a move leaves you outside the cockpit for 20 s, it asks you to press Fly (and logs that it had to).
4. At "Done" the slides are in their normal order. Then `rm "$SG/Scripts/Hooks/aa_room_probe.lua"`.

Results: the `ROOM-PROBE` lines in dcs.log, `RESULT` for each answer. `-stop` ends it early and puts the slides back. It
only tests the host; a player who joins from another PC is a later check.

**Result (2026-12-24, hosted):** room to Hornet and back: OK, straight there, no clicks. Slides changed on disk: still the
old picture, both while seated and after coming back. Second seat: failed, the room was destroyed as seat 1 emptied and the
player landed in spectators; the run was ended there, so "jet from the second seat" is untested. That was a move by the
server; changing seats yourself is fine. What it means: item 41.

### The filename test (`-names`)

DCS keeps a slide it has loaded for the whole mission. Does it load one whose *name* it hasn't seen, on coming back to the
room? Uses a changed copy of the mod's `slide_page.lua`, made from the installed one (no license: keep it in `build/`).

```bash
python3 -m tools.slide_name_probe
RR="$SG/Mods/aircraft/VNAO_Ready_Room"; PG="$RR/Cockpit/Scripts/SlideScreen/Indicator/slide_page.lua"
cp -n "$PG" "$PG.orig"
cp -r build/room-slides/. "$SG/"
```

1. Restart DCS, host `campaign-dev/campaign-room.miz`, pick blue, **stay in spectators**, type `-names`.
2. Three visits to the room: read the big code on slide 1, press Right, read slide 2, type `-see F0 N0` (what you see; X
   for blank). It moves you to the Hornet and back between visits.
3. Slide 1 is a file that was there when DCS started, overwritten just before the visit (Fn: works; Pn: old content).
   Slide 2 didn't exist when DCS started (Nn: works). An old number: the screen page didn't run again, or read an old
   number (its own `ROOM-PROBE screen page loaded` line in dcs.log, if the cockpit can log, says which).
   Visit 1 also says whether pictures written after the mission loads, but before the first visit, still show.

Undo:

```bash
mv "$PG.orig" "$PG"
rm -r "$SG/room-probe" "$RR/Cockpit/Scripts/room_probe_next.lua" "$RR"/DROP_SLIDES_HERE/brief_* "$SG/Scripts/Hooks/aa_room_probe.lua"
```

**Result (2026-12-24, hosted):** F0, F1, F2 on slide 1: overwritten files work, at every visit, also before the first one. Slide 2
broken each time (`texture 'brief_new_0.tga' not found`): files made after DCS starts aren't found. The cockpit script can
log, and read the new number each time.

### The seated test (`-live`)

Can the screen change while you sit there, with the mod **unmodified**? DCS reads a slide at some point before or as it's
shown, then keeps it for the mission. One it hasn't read yet can be overwritten and stepped to: no changed copy of the mod
to ask VNAO about. This finds out how far ahead it reads. About 5 minutes, hosted from your DCS.

```bash
python3 -m tools.room_probe && python3 -m tools.slide_live_probe
RR="$SG/Mods/aircraft/VNAO_Ready_Room"
cp -rnT "$RR/DROP_SLIDES_HERE" "$RR/slides.orig"     # skip if slides.orig is there from an earlier try
cp build/campaign-room.miz "$SG/Missions/campaign-dev/"
cp -r build/room-live/. "$SG/"
```

1. Restart DCS, host `campaign-dev/campaign-room.miz`, pick blue, **take no seat**, type `-live`. It puts you in the room.
2. Follow the messages. Each slide has a big code and its round's colour: A red, B green, C blue, D brown. It asks for the first
   slide of the new colour (`-see B2`; X for none). Going a slide too far does no harm: the log has which one is showing.
3. B2 and C9: slides are read as they're shown, so every update can be seen at once. B4, say: DCS reads two slides ahead, so
   an update has to skip those. X for both: no updates while seated. D15: updates between visits work too.

Results: the `RESULT` and `slide showing` lines of `ROOM-PROBE` in dcs.log. Undo:

```bash
cp "$RR/slides.orig/"* "$RR/DROP_SLIDES_HERE/" && rm -r "$RR/slides.orig" "$SG/room-probe" "$SG/Scripts/Hooks/aa_room_probe.lua"
```

**Result (2026-12-25, hosted):** A1, B2, C9, D15, all as hoped: slides are read as they're first shown, none ahead. The screen
can change while seated, and between visits, with the mod unmodified. Coming back to the room starts at slide 1 again.

**First try (2026-12-24, hosted), spoiled:** the player was in the room for 25 s before `-live`, so slides 1 to about 4 were the
mod's own, already loaded. The only codes seen were C5 and C6, on the last visit: written while seated, and read before leaving
for the jet (D had replaced them on disk by the next visit). So DCS does pick up files written while someone's seated; how far
ahead it reads is open. The test now refuses to start after an earlier visit, and logs the slide showing.

### The live screen test (`-screen`)

Can the screen be a live map instead of slides: a map picture with text and symbols on it that change while you sit there?
Adds a few lines to two of the mod's scripts (copies made from the installed ones; no license: keep them in `build/`), which
load ours (`lua/devtools/room_live_device.lua`, `room_live_page.lua`). About 5 minutes, hosted from your DCS.

```bash
python3 -m tools.room_live_probe
RR="$SG/Mods/aircraft/VNAO_Ready_Room"; SS="$RR/Cockpit/Scripts/SlideScreen"
cp -n "$SS/device/SlideScreen.lua" "$SS/device/SlideScreen.lua.orig"
cp -n "$SS/Indicator/init.lua" "$SS/Indicator/init.lua.orig"
cp -r build/room-screen/. "$SG/"
```

1. Restart DCS, host `campaign-dev/campaign-room.miz`, pick blue, **stay in spectators**, type `-screen`.
2. Five questions, each answered with two words after `-see` (X for anything missing). All well: `K7 A`, `M3 D`, `4 yes`,
   `yes yes`, `P9 B`. The fourth turns the map off and presses the mod's "next slide" from a script (the fallback that needs
   no change to the mod).

Results: the `RESULT` lines of `ROOM-PROBE` in dcs.log; the cockpit's own lines start with `screen:`. No `screen: device loaded`
line: the changed scripts didn't run. Undo:

```bash
mv "$SS/device/SlideScreen.lua.orig" "$SS/device/SlideScreen.lua"
mv "$SS/Indicator/init.lua.orig" "$SS/Indicator/init.lua"
rm "$RR"/Cockpit/Scripts/room_live_*.lua "$RR/DROP_SLIDES_HERE/room_live_map.tga" "$SG/Scripts/Hooks/aa_room_probe.lua"
```

**Result (2026-12-25, hosted):** `K7 A`, `M3 D`, `4 no`, `yes` (second word missing or X), `P9 B`. So the live map works, on entering, while
seated and on coming back. Open: how smooth the glide was (it did move there), and whether the picture changed when the slides were
stepped from the script (the slide number did: 1, 2, 3).

## The briefing room, first version (item 41)

The real war on the room's screen, in the real campaign. Hosted from your DCS, about 10 minutes. DCS closed, the server stopped:

```bash
python3 -m tools.room_install                      # also clears the probe away
cp lua/client/campaign_client.lua "$SG/Scripts/Hooks/"     # version 46
sed -i 's/^briefing_room = false/briefing_room = true/' config/campaign.toml
```

Start the server (`python3 -m campaign.server --scenario southern_syria`) and host its mission as usual. The mission loaded has no room yet: the next one the server builds has it, so join a flight
on the war map and commit it (or, for a new campaign, `--new` builds one with the room).

1. Pick blue, take no slot, close the slot screen. Do you end up in the room without typing anything (else `-room`), in the middle of the front row, facing the screen?
2. The map: are the ground colours, front, water, roads, names and symbols there? Compare with `python3 -m tools.room_preview`
   (`build/room.png`). **A screenshot please**: the text's size and width are guesses.
3. The text on the right: your flight's briefing, readable from the chair, nothing cut off or running into the map?
4. Stay a minute: do the time and the flights move? Any stutter?
5. Ctrl+Shift+F8: does the war map open over the room, and close again?
6. When it says FLY IS OPEN: Fly on the war map. Straight into your jet?

Results: `ROOM` in the server's log; `CAMPAIGN-ROOM` and `CAMPAIGN-CLIENT` lines in dcs.log. Undo: `python3 -m tools.room_install --undo`,
and `briefing_room = false`.

**First try (2026-12-26, hosted):** the room wasn't reached: `-room` answered "Leave your jet first" twice, going by the slot from the mission before
(fixed: it asks DCS). The ride for Enfield 1 stopped 20 m from its stand (King Abdullah II, spot 47), but DCS put both jets 1.8 km away. Cause not known
yet. The room stands 44 m from the wingman's stand and 9 m from the Humvee's way, but nobody was in it. Now the server asks DCS whether the
flight's stands are free before the player goes in (waits, then clears the ground crews there), and says where the jet ended up. **Look for:** `RIDE ... stands
... free` or `aren't free`, then `is on its stand` or `DCS put it at`.

**Second try (2026-12-26, client script 45):** joining blue went into the room by itself, and the screen loaded; DCS then crashed as it first drew it.
The dump: "%s" given the number 140.0. DCS keeps a text parameter that reads as a number as a number, and one of the wrapped lines was only
"140" ("Syria 140"). Fixed in `campaign_room_device.lua` (never such a text) and `campaign/room.py`; the simulated DCS in
`tests/lua/test_room.lua` now does the same. Install again: `python3 -m tools.room_install`.

**Third try (2026-12-26, client script 45):** in the room, no crash. It seemed to be in the air, and the seats couldn't be changed, though they
could in the user's own (single player) mission. Tacview: it stands at 700 m but topples, 44 degrees nose up and 77 of roll after 80 s, with its
inside drawn 120 m behind it. Now (client script 46, and `room_install` again) it should stand still, on grass away from the ramp, with
seat 1 facing the screen. **Look for:** is the floor level, and still level after two minutes? Outside, is the ground at floor height?
The server's log says how the ground lies (`ROOM stands at`), and Tacview has the room's angles.

**Fourth try (2026-12-26, client script 46, in VR):** the room stands still on level ground, but the pilot and the map were outside it. From the
screenshot: turning seat 1 turned the eye and the map about the room's origin and left the room as it was. Both are now given the other
way round. The letters were 2.5 times too wide (so text was cut off and names ran together): narrowed. Install again
(`room_install`); nothing else changed. **Look for:** middle of the front row, the map on the projector screen, all the text on it. Do the
number keys move you in VR?

**Fifth try (2026-12-26, in VR):** in a front-row chair, facing away from the screen. It was only the view of seat 1, and the user wants the real slot.
Now the server forces slot `<unit>_6` with the mod's own seats untouched. **Look for** in the server's log: `seat 6, and 6 s later in slot`:
`1_6` is the real chair, `none` means DCS threw the player out (then they're put in seat 1). Needs `room_install`, and a server and DCS restart.

**Sixth try (2026-12-26):** put in `1_6`, thrown out the same second, then in seat 1 as the fallback. Now the module's first seat is the chair
(the slot list's first entry says "Pilot 5"), with the room's model turned round. `room_install`, then restart the server and DCS.
**Look for:** in the front row, facing the projector screen with the map on it, and the room itself whole (fans, clock, lights in place).

**Sixth try's result:** in the right chair, facing the screen. But the map didn't seem to update. New data was written every 6 s
(it should be 3 s; fixed), and the reader works outside DCS, but its log didn't say whether it went on reading. At real time and 140 nm from
bottom to top, a jet moves about 7% of the map's height a minute, so it may only have been slow to see.

**Seventh try:** the screen's clock now has seconds, and the reader logs its updates. Restart the server, `room_install`, start DCS.
The mission to host should be the campaign's already: wait for `BASE ... is up to date` in the server's log, then host
`campaign-dev/campaign-southern_syria.miz`. **Look for:** no second mission load; in the room, the clock at the top right of the map moving
every 3 s. In `dcs.log`: `CAMPAIGN-ROOM ... update 1`, `update 2`, `update 3 on the screen`, then every 20th; or `update failed`. If the log's updates
go on and the clock on the screen stands still, DCS isn't redrawing it.

**Seventh try's result (2026-12-26):** one mission load, straight into the room, and the times tick (updates 3 s apart in `dcs.log`, no error).
In the sixth try they really had stood still, and the cause isn't known: the error guard caught nothing this time. One difference left: the sixth
try's room was in a mission the server had loaded over another. **Look for** after a Commit (which reloads): do the times still tick? If not,
the last `CAMPAIGN-ROOM` lines in `dcs.log` say where it stopped.

**Eighth try:** the briefing moved to the whiteboard left of the screen (over its picture of the carrier circuit), in larger letters, and the map
fills the projector screen. `room_install` with DCS closed, and restart the server (both, or the text lines don't match). **Look for:**
the whole picture covered, no flicker between it and the text, no line running off the board, the clock there ticking. `dcs.log`: `board drawn`.

**Eighth try's result (2026-12-26):** works: the briefing on the whiteboard, the map over the whole screen.

**Ninth try (client script 47):** the board's yellow lines can be clicked. DCS closed, server stopped; then `room_install`, copy
`lua/client/campaign_client.lua` to `Scripts/Hooks`, start the server and DCS. **Look for:** the hand cursor and a hint on the flights only; a click joins, the
answer on the board within a second or two; then Commit and Leave; the war map stays shut. After Commit's restart: back in the room, and do the
times still tick (the sixth try's freeze)? If a click does nothing: `dcs.log` has `CAMPAIGN-ROOM ... clicked line` if DCS passed it on
(`Wrong connector name` if it didn't find the points), and the server's log `ROOM player 1 clicks join`.

**Ninth try's result (2026-12-26):** the flights are yellow, but no hand cursor and no clicks. DCS's pointer reaches 2 m unless the cockpit's
clickabledata.lua sets `arm_length` (found in CockpitBase.dll; no Lua of DCS's mentions it), and the board is 3.7 m from the chair. Now 8 m
(`campaign_room_clicks.lua`). Also seen: after a second mission load the times kept ticking.

**Tenth try's result (2026-12-26):** joining and leaving by clicking works (server log: Dodge 8, Uzi 5, Colt 2). The package's other flights
weren't on the room's map; now their routes are, in yellow, with callsign, task and time on target. **To do:** `python3 -m tools.room_install`
with DCS closed, restart the server. **Look for:** after joining, a yellow dotted route next to the white one if the package has other flights.
Also new, to match the war map: scale bar, SAM rings (more of them once you've joined), callsigns and heading dots on aircraft, tanker and
AWACS tracks, depots and factories, waypoint times. Do aircraft creep along (about 6 cm a minute at 450 kt with 140 nm on the screen), and is the frame rate as before
(about 1,000 elements on the page, twice as many)?

**Eleventh try's result (2026-12-26):** tracks of tankers and AWACS all the time weren't wanted; "no other flights of the package" was two flights (Dodge 1,
Dodge 9) that are alone in theirs, which nothing said, and escorts had no label. Now: routes and tracks only for the aircraft clicked, zoom and move buttons
(shared), the package named on the whiteboard. **To do:** `python3 -m tools.room_install` with DCS closed, restart the server. **Look for:**
the hand cursor on our aircraft and on the six buttons, and nowhere else on the map; a click on a tanker shows its track in green; zoom within a second; **nothing of the
map past the screen's edges, on the wall** (the mod's own page should cut it off; not seen in DCS yet); loading time and frame rate
(600 more points to click, about 1,400 elements, most of them hidden). A `+ SEAD + ESCORT` flight shows yellow routes once joined.

**Twelfth try's result (2026-12-26):** only the moving symbols, the scale bar and the buttons; no ground, roads or names. `dcs.log`: `map failed ... attempt to
index field 'controllers' (a string value)`: what's set on a screen element can't be read back in DCS. Fixed, and the test's elements can't be either now.
**To do:** as for the eleventh try's changes, which weren't seen yet; `dcs.log` should say `map drawn`.

**Thirteenth try's result (2026-12-26):** the map's back and working ("I think"). New: the whiteboard's tabs, Flights and News. **To do:**
`python3 -m tools.room_install` with DCS closed, restart the server. **Look for:** the hand cursor on the tab that's shut; a click changes the text
within a second; the yellow lines still answer to the pointer where they're drawn (they've moved down 9 cm); `NEWS (n new)` when something happens.

**Fourteenth try (to do):** News (open first), Packages, Details and Weather tabs, the clock over them. `python3 -m tools.room_install` with DCS
closed, restart the server. **Look for:** the clock not cut off at the top; a click on a package opens it and draws all its flights' routes in
yellow; a click on a flight goes to the Details tab by itself, its route white with times and the others yellow; that tab's own tabs (Overview
and Your flight) answer to the pointer and are gone on the other tabs; join (which goes to Your flight by itself; does its target match what you find there?), Loadout (are the jet's and the stores' pictures there, the right way up, readable from the chair, and do they match the jet's rearm window? as the first player in the flight, does right-clicking a station list what fits, loading one change its picture, and the jet carry it after Commit, its wingman too, with the kneeboard saying the same? does left-click work too? (Changing the loadout: confirmed by the user, 2026-12-27.) Look for `campaign_store` or `campaign_jet` in dcs.log if a picture is missing) and leave under Overview, the flight you're in green; Commit at the
bottom centre; AI flights and those without the module grey; the runway in use agreeing with ATC's.

## The ride from the briefing room, and DCS crashing in flight (items 41, 18; to do)

Only the server changed: restart it (`uv run python -m campaign.server --scenario southern_syria`); no mod reinstall. One sortie does both.

1. In the briefing room, join a flight as its lead and commit. After the reload, get back into the room (`-room`) if the Humvee hasn't taken
   you, and press **Fly** on the whiteboard once it's open. **Expect:** out of the room, then into the Humvee. **Look for:** the war map or
   DCS's slot screen coming up in between. Server log: `ROOM player ... leaves for their ride`.
2. Take off, climb, fly a few minutes away from the base. Note height, heading and fuel. End DCS from the task manager (not Esc > Quit: that may
   count as leaving the jet). Leave the server running. **Expect** in its log: `DISCONNECT mission`.
3. Start DCS, host `campaign-southern_syria.miz` again. **Expect:** `DCS stopped with players in it: waiting for them in the air`, then the
   mission replaced once by itself, then `goes back in the air where DCS stopped`.
4. Pick blue; a message says your jet is waiting. Press **Fly**. **Expect:** in the air where you were, same heading and about the same height and
   fuel, engines running, full loadout. Land: the debrief and the pilot record show one sortie, not two.
5. Another time: the same, stopping DCS while taxiing. **Expect:** back at a stand, the ride comes, still your flight.

## Shared strike packages and air goals (to do)

Only the server changed; start a new war to have it from the opening (`uv run python -m campaign.server --scenario southern_syria --new`).

1. War map, and the briefing room's News tab: `Air goal: shut down ... airbase (still open)`; the news and the history say `New air goal: ...`.
2. Open the opening's strike package: 2 or 3 STRIKE flights, one SEAD and (if it could be spared) one ESCORT. **Look for:** each flight's own target on the
   map and in its details; `Part of: ...`.
3. Fly one with the AI in the others. **Look for:** room on the ramp and taxiways for 6 F-15Es with everyone else; the flights two minutes
   apart over the target; the debrief asking about your flight's target, not the package's.

## Other airframes in the players' squadrons (to do)

Only the server and its settings changed. In `config/campaign.toml` set one squadron to a jet you own that isn't in the scenario (for example
`squadron_1 = "JF-17"`), and start a new war: `uv run python -m campaign.server --scenario southern_syria --new`. The log lists the four squadrons.

1. Join one of its flights in the briefing room. **Expect:** not grey, no picture of the jet, no changing of its loadout.
2. Commit, and ride to the jet. **Look for:** the right jet at a stand it fits in, others of its squadron parked there; its fuel and stores matching the kneeboard;
   its route in the jet; the radio presets. Fly it.
3. Start the server again without `--new` and with another airframe set. **Expect:** the same squadrons as before, and a warning in the log.

## Diverts (item 24; confirmed 2026-12-28, but for the supply column and declining)

**Confirmed by the user 2026-12-28:** troops in contact, asked, accepted and given back (steps 1 and 2), and an AI flight sent elsewhere in
DCS (step 4). Steps 3 and 5 are to do.

No sortie needed. Stop the campaign server; have any mission running in DCS as the host. Then `uv run python -m tools.divert_test` (`--jet F-16C_50`, `FA-18C_hornet`
or `F-15ESE` for another jet than the A-10C). It loads its own mission on a war of its own; your campaign isn't touched. The first mission
is replaced by one with your jet: wait for that second load, then pick blue: you're put in a jet in the air. (First try, 2026-12-28: it wasn't replaced, so there was no jet and no
menu; fixed.)

1. **F10 > Other > Divert test > Troops in contact.** **Look for:** OPS's text, long enough on screen to read and write down; the Divert menu under F10 > Other;
   a bearing and distance that agree with the F10 map; coordinates the jet takes.
2. **Divert > Accept.** **Look for:** the mark on the F10 map at the place it said; enemy vehicles there once you're near. Then **Say again** (the distance is less now)
   and **Give it back** (the menu and the mark go).
3. **Supply column**, the same. **Look for:** trucks on the road where the mark is; Say again moves the mark along the road.
4. **Divert an AI flight.** Two F-16s appear 3 nm to your right, and 30 s later turn across your nose. **Look for:** a clean turn, not a turn back to where they came
   from first, nor going home. The screen says OK or FAILED after 2.5 minutes.
5. Decline one, and leave one unanswered for 3 minutes: the menu goes, with a short text.

**By voice (2026-12-30, to do).** The same test with `srs` set and SRS connected. The radios start on your flight's frequency (channel 1); the test says which it is.

1. **Troops in contact.** **Look for:** OPS's voice, not Ground's, with the bearing and distance of the text, then "Can you take it?". You're far from any airfield here: if
   there's only the text, look for `RADIO OPS` in `build/divert_test.log`; if it's there, the SRS server limits range or line of sight.
2. Say "Ops, say coordinates", then "copy" (it asks again), then "Ops, accept". **Look for:** "it's yours", the mark and the menu as before.
3. "Ops, say again", then "Ops, cancel tasking". **Look for:** the menu and the mark go, and "OPS Tester ..." leaves SRS's client list.
4. **Supply column**, and answer without a callsign, "negative". **Look for:** it's taken as a no; now and then a remark about your radio manners.
5. Once more, answered in the F10 menu. **Look for:** OPS confirms that by voice too.

In a real war: `DIVERT` lines in `build/logs/server.log` say who was asked and sent, and why.

## Packages push together (item 46; to do)

No sortie needed. Stop the campaign server; have any mission running in DCS as the host. Then `uv run python -m tools.push_test` (`--jet` as for the divert
test). It loads its own mission on a war of its own; your campaign isn't touched. Pick blue once the second mission has loaded: you're put in a jet in the air.

1. **F10 > Other > Push test > A package on time** (about 8 minutes). Two pairs of F-16s meet 15 nm to your left. **Look for** (F2, or fly over): both pairs
   circling the same place, 2,000 ft apart; at the push the first leaves west with a clean turn, the second a minute later. You get the text "push".
2. **One of them is late** (about 12 minutes). **Look for:** a text that the package waits, with a new time, long enough on screen to read; the first
   pair still circling at the old time; then both leaving.

The screen says OK or FAILED after each step; the log is `build/push_test.log`.

In a real war, join a strike with SEAD: `PUSH` lines in `build/logs/server.log` say who pushed, waited or was left behind. **Look for:** the push time on the kneeboard;
the AI flights circling at the RV when you get there; SEAD going first; no HARMs fired from the hold.

## The Humvee's way (rewritten 2026-12-29; the drive out works)

It drives on tarmac and roads only, round buildings, parked aircraft, crew kit and whatever else is there (`campaign/drive.py`). Stop the campaign server; have any mission running in DCS as the host. Then `uv run python -m tools.road_test` (`--jet` as for the other tests). Pick blue once its mission has loaded and stay a spectator: your view goes into the Humvee. Nobody's put in the jet, so it can go again from the chat: `-out`, `-back` (from the nose to the start), `-block` (a fuel truck is left in its way first).

The planned way is an orange line on the F10 map (F10 while you ride; it goes when the run ends).

Watch for: anything it drives through or touches; jerks or wandering on narrow roads; the way it comes up to the nose; whether the start looks like somewhere pilots would come out. It says how each run ended and how near it came to anything (`build/road_test.log`). To draw a run: `uv run python -m tools.ride_check --draw build/rides build/rides/road_test_out.json`.

Without DCS: `uv run python -m tools.ride_check` plans a ride to every stand near each saved ride's jets, and checks each.

First run (2026-12-29): it got there, but through a concrete wall (several times), two parked cars and a van, all on the tarmac: DCS's object search doesn't return them. It also left its line by up to 22 m on the first straight, and held it to 2.5 m where the points were closer together. Since then they're read from the terrain's scene file (`campaign/scene.py`), and DCS gets a point at least every 25 m. Laid over that run's track, the file's walls and cars are where the video shows them, to the second. The same stand now starts from another building, 263 m across the open apron. To be seen.

Second run (2026-12-29, the user): the drive was right, but it started at the wall of a shed. That stand's compound at King Abdullah II is fenced off from the briefing buildings (about 3 km round by the taxiways). Now a ride starts close to its building with nothing built between them, sheds don't count, and the test takes a stand a briefing building has a clean way to Third run (2026-12-29): right, says the user. The campaign now picks players' stands that way too (`RIDE ... of ... stands have a ride from a proper building` in the log, once per base; kept in `build/cache/ride_stands.json`): to be seen in a real campaign.

Tried first (2026-12-29): leaving the way to DCS, "On Road" between the start and the nose. It never moved: DCS has no road route between them, and the nearest road spot was 270 m from the jet.

## Home again (item 70; works, 2026-12-28)

No sortie needed. Stop the campaign server; have any mission running in DCS as the host. Then `uv run python -m tools.home_test --fly` (without `--fly` it's only the debrief in the briefing room, as `tools.debrief_test`; `--jet` as for the divert
test). Pick blue once the second mission has loaded: you're 3 nm out on final, at 1,000 ft and 195 kt.

First try (2026-12-28): the jet started facing 175°, not the field. The mission's jet kept `psi` from the template's, and a client starting
in the air flies that, not `heading`. Fixed in `tools/miz/patch_mission.lua` (it also put jets back after a DCS crash facing the wrong way); to be
confirmed: **the field should be straight ahead**, about 307 magnetic with the wind of that day.

1. **Land and slow down.** **Look for:** GROUND's text with a stand; the mark on the F10 map; a crew at the stand.
2. **Leave the runway.** **Look for:** the way in words, a few turns at a time, and the line on the F10 map agreeing with it. Take a wrong turn once: a new
   way after about 20 s.
3. **Taxi in.** **Look for:** nobody and nothing where the wings go; the crewman beyond the stand; room to turn. (Into a shelter: the crew is outside.)
4. **Shut down.** **Look for:** the crew chief's text; the crew that waited (fuel truck, bombs, lift) staying put; the marks gone; the Humvee
   waiting beside the stand as you taxi in, then coming up to the nose once you've stopped.
5. **The ride**: about 8 s after shutdown, if the Humvee's there (`-room`: at once). **Look for:** your view in the Humvee's front seat; the debrief window once
   you're in the briefing room (client script 50; this test's flight has no target, so nothing to debrief); one of the squadron's aircraft where you left yours, with the same crew; the briefing room at the end.
6. **F10 > Other > Home test > An AI pair comes home.** **Look for:** the two staying where they stopped, after a short gap.

The log is `build/home_test.log` (`HOME`, `RIDE HOME` and `DRESS` lines).

Second try (2026-12-28): the start, the stand, the way and the shutdown worked (5 m from the stand's middle; "another way" given once). The
user: the crew that waits should be the refuelling and arming crew, not swapped at shutdown; and where's the ride back? Both built since; steps 4 and 5
are new.

Third try (2026-12-28): facing the field (309 true, wanted 312), landed, parked 0 m from the stand's middle, and the crew that waited stayed. The Humvee
was put down but never moved: most likely it got its route in the same moment (the rides out wait 16 s first). It now waits 3 s, and gets the route
again if it hasn't set off (`its route again` in the log). The test's own FAILED came from looking a moment too early. To be seen: the Humvee, the ride.

Fourth try (2026-12-28): `-room` 14 s after shutting down. The Humvee drove, but the view went to a Hornet 21 km off. Out of the jet the camera was still at
the stand, 116 m from the Humvee, which the client script took for being on it, so it never pressed F7; DCS then moved the view elsewhere. Client script
49 waits for DCS to move the view (4 s at most), presses F7 as the rides out do, and does it again if DCS takes the view away. To be seen: the view.
Also asked for: the jet should stay till the player's in the briefing room. With client script 49 they keep its slot and only their view rides. **Look
for:** the view going from the cockpit to the Humvee's seat; your jet still on its stand as you drive off; at the end the
briefing room, by way of a moment as a spectator. To be seen: all of it.
Then asked for: the Humvee sent at landing, the player taken into it at shutdown, and a start 3 nm out (it was 10). **Look for:** the Humvee never in
your way (`RIDE HOME` lines say where it waits). If you stray from the way GROUND gives, you could still meet it.

Fifth try (2026-12-28, client script 49): all of it worked, by the user's word and the log.

## A battle that reacts, and flak at the front (items 68 and 8; to do)

As above, with `uv run python -m tools.battle_test`: you're 10 nm from a town of ours at the front, at 10,000 ft. F10 > Other > Battle test, in order:

1. **Our troops are attacked.** **Look for:** the text from the troops; the enemy where it says.
2. **Hit the attackers** (or do it yourself). **Look for:** white smoke, vehicles scattering, the attack stopping, and a text.
3. **Break the attack.** **Look for:** what's left turning round and driving back.
4. **What's at the front**, then fly to that town, low. **Look for:** tracers and a missile or two: is it a fair risk, or too much?
   Is 12,000 ft (what the kneeboard says) really clear of them?

The log is `build/battle_test.log` (`REACT` and `WAR` lines). In a real war, watch that columns hit from the air drive on after scattering.

## Out to the runway (item 66; to do)

In a real campaign, commit a flight and get in its jet.

1. F10 > Other > Ground > **Ready to taxi**. **Look for:** the runway the kneeboard's taxi page has; a first turn that's right from where the jet faces.
2. Taxi as told. **Look for:** each next turn told before you're at it; distances that fit; no way across grass or round a hairpin.
3. **Say again** halfway, then take a wrong turn. **Look for:** what's left of the way; then a new way from there.
4. At the hold short point. **Look for:** the runway given once, just before the painted line; a backtrack where there is one.
5. Another time, don't ask. **Look for:** GROUND calling 10 minutes before take-off.
6. Coming home: the way to the stand, and the Humvee's drives. Both read the taxiways afresh since 2026-12-29 (below), so watch them once more.

The log has `GROUND` lines. **Changed underneath (2026-12-29):** each taxiway piece in DCS's file starts and ends with a point that isn't on the taxiway, and
we had drawn through them: routes doubled back at junctions. Crossing runways (Hatzor, Ramat David) were read as one that isn't there. Checked
against every airfield of the three maps installed, not yet in DCS.

**First try (2026-12-29, Ramat David, A-10C):** not reached. The Humvee drove, but the view stayed on the player's own jet: it was 169 m from
where the Humvee started, which the client script took for DCS's object camera having come to it, so it never pressed F7 and F4. And DCS parked the flight 420 m from its stands, though it had
called both free. Client script 54, installed since: F7 and F4 at once, without the camera request that had never worked.

**Second try (2026-12-29, Ramat David, A-10C):** the view worked. The rest didn't, and is changed (server only, to be seen in DCS):

- **The wrong stand again,** 53 m off. The recordings: five jets of five with two or more pieces of the ground crew's kit by their stand were put elsewhere, the one
  with a single piece wasn't. (Not proven: on 2026-12-26 a wingman with one piece was put a mile off too, but its lead had three.) So the kit goes just before the player gets in, and is back once the jets are there. **Look for:** `is on its stand` in the log.
- **The Humvee went through a wall and a hangar.** Its way was clean, but it took a 90 degree junction at 36 km/h, ran 15 m wide and never got back. Now it slows
  for corners (18 km/h for that one), and is told its way again when it's 5 m off it. **Look for:** `off its line` in the log, and how it looks at the junctions.
- **"RWY 26" is painted 27.** The names now come from DCS's taxiway file, not from today's magnetic heading; DCS's own script calls that runway "11". The
  board and the flight page have them too.
- **The hold short point** was on the piece in line with the runway, past the painted line. It's now before the turn onto it.

**Third try (2026-12-29):** not flown: the flight was 45 minutes off, and the room had no way to speed the war up. It has now, on the whiteboard's
**Utility** tab (run `tools.room_install` again and restart DCS). **Look for:** five tabs that fit and can be clicked; `WAR 16x` by the clock and the clock running
that fast; back to real time by itself when Fly opens for the flight you've joined; god view on and off changing the map.

**Fast time, first try (2026-12-29):** the tab worked, but 16x fell back at once ("players are at their jets"): the player had committed 45 minutes early, and
waiting for the ride counted as being there. It doesn't now until Fly opens. **Look for:** 16x holding after Commit; `WAR 16x` till 2 min before
Fly opens; then the mission loading again by itself, with the clock in the jet as on the kneeboard.

**Fourth try (2026-12-29, King Hussein, A-10C):** fast time held, the ride was clean, the jet was on its stand (first time with the crew's kit
taken away before getting in) and its clock right. Then the Humvee, going on to the wingman, had to turn round, and being told its way again every 4 s it crept
through the player's jet. It pushed the jet, which counted as taxiing, so the crew left. Now it turns in a circle planned clear of everything, is told its way
again 3 times a leg at most, and is taken away if it comes within 12 m of a jet with someone in it. **Look for:** it turning away from the nose and
driving off; the fuel truck and cart staying till you taxi; no `too near` in the log.

**The taxi itself, first try (2026-12-29, King Hussein, RWY 31):** the runway and the way were right, but five turns were told for one fork: every bend
counted. Now only the places a jet could go wrong are told: there it's "keep left after 2,000 ft, then 1.5 nm to the hold". Home from the runway the same.
**Look for:** nothing told where there's nowhere else to go, and nothing missing where there is.

**The taxi itself, second try (2026-12-29, Muwaffaq Salti, RWY 26, F/A-18C):** worked well, the user said, but at the painted hold line GROUND still had
900 ft to go, and the way went over the end of 13/31 without a word. DCS's file has a runway's first few hundred metres as a taxiway along its
centreline at about half of all runway ends (up to 925 m, Beirut). That's runway now: for the hold, crossings, where a way comes onto it, the length
and the taxi page. The hold comes out 4 m from where the jet stood. **Look for:** the runway given at the painted line; "Cross runway 13/31" from the
same stands. Before the ride it waited a minute as a spectator with nothing said: the ride now comes before the parked aircraft, and the player's told.

**Fifth try (2026-12-29, Ramat David, A-10C):** the view never got to the Humvee (F7 goes through the ground units, newest first): the base's garrison was put
back on its posts in the second the Humvee came, 49 units newer than it. No ground unit comes into DCS now for 15 s from just before the
Humvee; they come after it. **Look for:** `watching the Humvee after` 1 or 2 F7 in the log, and the garrison turning up on its posts a little later.

**The board, from the same tries (2026-12-29):** after Commit there's one message at a time ("Building the mission ...", then "The mission will restart in 15
seconds with player flights in it"), and the loadout tab's pictures say how many are on the station ("3x") when it's more than one. The second needs
`tools.room_install` again and a DCS restart. **Look for:** the tag in the corner of the picture, readable, and gone from a station that's emptied.

**Sixth try (2026-12-29, Ramat David, A-10C):** again not on the Humvee, with nothing newer in DCS than it. The logs of five rides agree: newest first, DCS's F7 starts
at the *second* newest unit, and goes round from the oldest to it too. The newest comes one step forward from there. When the first press did nothing
(just out of the room), the script went off from the oldest unit and passed the Humvee by. Client script 55 sees which unit it's on and goes the
shorter way to the Humvee. Copy `lua/client/campaign_client.lua` to DCS's `Scripts/Hooks` and restart DCS. **Look for:** `the Humvee's 1 forward` in
the log, then `watching the Humvee`, within about 3 s.

**The taxi itself, third try (2026-12-29, Ramat David, RWY 27, A-10C):** the crossing was told and the map was right, but not the left turn from the stand onto the
taxiway: the stand's line bends that way only, so it counted as a bend with nowhere else to go. That turn is told now where the taxiway goes both ways ("left, then 3,800 ft
to the hold"). **Look for:** the first turn, from stands of all kinds, and nothing more than before after it.

**Confirmed by the user (2026-12-29):** "that fixed everything", asked whether the runway came at the painted line, after the fixes above.

## GROUND's voice over SRS (backlog item 66)

Setup: [GROUND's voice](server.md#grounds-voice). Tried without DCS (2026-12-29) against the real SRS server: heard on both tower frequencies and no other.

1. Start the SRS server, set `srs` and start the campaign server. **Look for:** `RADIO the voice is ready`.
2. Start your SRS client, connect, commit to a flight, Fly. **Look for:** in the log `RADIO <airfield> Ground is on ...` once you're in the jet, and it in SRS's
   client list.
3. Tune the tower (the jet's TOWER preset). F10 > Other > Ground > Ready to taxi. **Look for:** the same words as the text, soon after it, and understandable:
   the callsign, runway, wind, distances. Is it too fast, too quiet, the wrong voice?
4. Ask again while you hold your own push-to-talk. **Look for:** it speaks only when you've let go.
5. Taxi. **Look for:** the turns told early enough to act on: they take longer to say than to read.
6. Stop the SRS server for a minute and ask something. **Look for:** the text as before, one `RADIO` warning, and the voice back within 30 s of SRS's return.

**First try (2026-12-29, Ramat David, A-10C):** GROUND transmitted, but the jet had DCS's own presets: only types in the base mission (Viper, Hornet) got the campaign's.
Every type gets them now (`data/radios.json`). **Look for:** in a mission built after a Commit, the kneeboard's COMMS channels in the A-10C's ARC-210 and ARC-164 (there
with FLIGHT and PACKAGE swapped), the ARC-186 as DCS has it; then the same in the other types.

### Asking by voice

GROUND's voice was heard in DCS (2026-12-29). Listening was tried without DCS: 52 of 52 calls right in four made-up voices, and one through the real SRS server.

1. Restart the campaign server. **Look for:** `RADIO the ears: ready` (40 MB the first time).
2. On the tower's frequency: "Ground, <callsign>, radio check". **Look for:** "loud and clear"; in the log `GROUND hears <you> (<your jet>)` and the words.
3. "Ground, <callsign>, ready to taxi"; then without "Ground": "<callsign>, say again"; "<callsign>, which runway".
   Then "Ground, say again" without the callsign. **Look for:** "who's calling?"; answer with only the callsign, and it says again.
4. Read back a wrong runway, with your callsign. **Look for:** "negative, runway ...". The right one, or "copy": nothing.
5. Talk about something else without "Ground", a minute after it last spoke. **Look for:** no answer, and `not to it` in the log.

Send the `GROUND hears` lines: they show what it makes of a real voice.

### The way home on the radio

`uv run python -m tools.home_test --fly --jet A-10C_2` starts on a 3 nm final (stop the usual server first; it uses the same `srs` setting). The jet's UHF radios have GROUND's frequency on channels 1 and 2 there, and the group's own is it too (the kneeboard still lists the usual channels).

1. Check that the radio is on GROUND's frequency (said on screen; channel 1 if not), land and slow down. **Look for:** GROUND welcoming you back by voice, with the right side to
   leave the runway ("exit right when able") and to stop then and request taxi. No stand number yet.
2. Off the runway, stop. **Look for:** nothing more by itself. "Ground, <callsign>, request taxi" (or F10 > Other > Ground > Request taxi).
   **Look for:** your stand's number and the way there, then the next turns by themselves, early enough for each.
   Another time ask while still on the runway. **Look for:** the way by itself once you're clear.
3. "Ground, <callsign>, say again", and "I'm lost" after a wrong turn. The same from F10 > Other > Ground.
4. Shut down. **Look for:** the crew chief as text only.

### The Humvee and the parked jet, after 2026-12-30

2026-12-30 (user, King Abdullah II): the way to the stand was "behind you" (it was ahead and left), the Humvee turned round through the jet, and the ride back
hit a wall. The same test again (`tools.home_test --fly --jet A-10C_2`):

1. Exit, stop, request taxi. **Look for:** about 1,600 ft along the apron, not over the runway; the F10 line agrees.
2. Park nose in. **Look for:** the Humvee waits on your nose's side, well clear, and comes up slowly without touching anything.
3. Ride back. **Look for:** no walls, lamp posts or fences. It cuts the corner between the apron and the road over a little dirt.
4. Another time, turn the jet round on the stand before you stop. **Look for:** it comes round to the nose, or stays where it is.

Where it really drove is kept in `build/rides/last_ride_home.json`; to draw it: `uv run python -m tools.ride_check --draw build/rides build/rides/last_ride_home.json`.

### The AWACS's voice (72; confirmed 2026-12-30)

First, once: `awacs_voice = true` ([server](server.md#the-awacss-voice)). Then stop the campaign server; have any mission running in
DCS as the host; `uv run python -m tools.awacs_test`. Its mission replaces yours; pick blue: you're in the air by King Abdullah II.

1. Tune the AWACS preset. The test says whom to call, on what, and your callsign (F10 > Other > AWACS test > Who to call). **Listen for:** "sunrise".
2. "Magic, (your callsign), radio check". **Listen for:** loud and clear, and no word of not seeing you.
3. **MiGs from the front**, wait 15 s, "Magic, (your callsign), bogey dope". **Listen for:** two Fulcrums, the bearing and range agreeing with the F10 map.
4. Fly on. **Listen for:** a threat call by itself inside 25 nm, for you and not for AI flights.
5. "Magic, (your callsign), picture". 6. Out of the jet for 5 minutes: it leaves SRS's client list.

7. DCS's own AWACS says nothing: no calls but SkyEye's, and its contacts are still on the datalink. 8. Channel 2 of both the A-10C's UHF radios is the AWACS's frequency.

`SKYEYE` lines in `build/awacs_test.log`; what it heard and said in `build/logs/skyeye.log`.

### AI flights on the radio

The same test (`tools.home_test --fly`), once you're down and off the runway: F10 > Other > Home test > An AI pair comes home.

1. **Look for:** in SRS a client with the pair's callsign; by voice, in a voice that isn't Ground's: "inbound" and Ground's answer, "final" with the runway they
   really land on, "clear of the runway".
2. Ask Ground something as they come in. **Look for:** your answer first.
3. In a campaign, on your stand near a base with AI flights leaving. **Look for:** "ready to taxi" as they start to move, "rolling" on the take-off run.

The log has `TRAFFIC` for each call due, and `RADIO` for each said.

## Without the war map: everything from the briefing room (backlog item 41)
Client script 56: copy `lua/client/campaign_client.lua` into `Saved Games/DCS/Scripts/Hooks` and restart DCS. Then the usual server and host.
1. Join blue. **Expect:** straight into the briefing room. Ctrl+Shift+F8 does nothing.
2. **News** tab: the war's news, with messages to you marked `OPS:`. Its tab counts what came while another was open.
3. **Utility** tab: History, Pilot records and Debriefs filed each open a window over the room; its buttons page through; Close, or Ctrl+Shift+F9.
4. Join a flight, Commit; after the restart, back in the room. Fly once it's open: the ride, then the jet.
5. Fly, land, and leave the jet. **Expect:** the debrief window in the briefing room. "Later", then "File your debrief" on the Utility tab opens it again; file it: the answer is on the whiteboard, and it's under Debriefs filed.
6. Pick spectators, then blue again without a slot. **Expect:** a notice that `-room` takes you back, and it does.

**Confirmed in DCS by the user (2026-12-30).**

## Push calls, our troops and the package by voice (backlog item 66)
SRS running and connected, `srs` set in `config/campaign.toml`; the usual server stopped, any mission running in DCS as the host.
1. `uv run python -m tools.push_test --jet F-16C_50`, pick blue. **Expect:** COMM 1 starts on the package (UHF), COMM 2 on the flight (138-152 MHz), as on the
   kneeboard's COMMS page. SRS shows both. The other jets are as before: channel 1 the flight, 2 the package.
2. F10 > Other > Push test > One of them is late. **Expect** on the package's frequency: OPS says who the package waits for and your new push time; the first
   pair says it's holding, later each says it's pushing. Two voices. "Ops, say again" within a minute of its call: the same again.
   (Confirmed 2026-12-30, but channel 2 of the second UHF radio was the flight's: now the package's, as on the kneeboard.)
3. Stop it, `uv run python -m tools.battle_test`, pick blue. **Expect:** the kneeboard's COMMS page ends with "Troops at ...", and the jet has it as the last
   of our channels (confirmed 2026-12-30).
4. Tune that channel, then Battle test > Our troops are attacked. Say nothing. **Expect:** silence from them, no offer of a divert; within 4 nm, "Aircraft
   overhead, ... are you here for us?", and as text.
5. "<Callsign>, on station" there, or F10 > Other > Troops > Check in. **Expect:** where the enemy is, by voice and as text, beginning with your callsign.
6. Hit the attackers, then Break the attack. **Expect:** your callsign first, then theirs, "they've stopped"; then "they're turning back". "Say again" in between.
7. "Checking out". **Expect:** "Thanks for the help", and nothing more from them.
8. With guard (243.0) on, hit our own battalion. **Expect:** "cease fire" there, on their channel and as text.

**Confirmed in DCS by the user (2026-12-30)** with the A-10C II, the check-in with the troops and the package's channel too. Left: the Viper's flight on COMM 2 (step 1).

## The package in a fight, by voice (backlog item 66)
SRS running and connected, the usual server stopped, any mission running in DCS as the host. `uv run python -m tools.push_test --jet A-10C_2`, pick blue, and
listen on the package's frequency (channel 2). F10 > Other > Push test, one at a time:
1. A loss and missiles at you (only said). **Expect** within about 10 s of the pair beside you coming into DCS: "... two is down, one chute"; 15 s or so later a warning
   of a SAM launch that begins with your callsign, with a bearing and distance; 20 s later one of a Fulcrum's missile 12 miles off; 20 s later a short one
   ("..., go defensive!"). Nothing is really fired.
2. SEAD at a SAM site: the pair starts 2 nm to your left, the site 22 nm ahead of you. **Expect:** "magnum" as it fires (watch with F2 or F6), once for each jet; often "SAM launch, SA six, defending" when the site shoots.
3. Escorts meet fighters. **Expect:** "engaging Fulcrum, bullseye ... for ... miles, ... feet, fox three" with the first missile
   (compare it with the F10 map; only "engaging, fox three" after two messages or more in the last 20 s), "fox two" close in, and about 10 s after one of ours goes down, who and whether
   there was a chute. Never a kill.
4. With `ai_missile_warnings = true`, the third again: "..., missile launch, Fulcrum, ..., go defensive!" as the MiGs fire, about 7 times in 10. `build/push_test.log`
   has the others: "isn't called", and why.

## The early warning radar set up
Any test or the campaign itself: come within 20 nm of Busra and look at the radar with F7. **Expect** its antenna up, not folded for the road.

## The dedicated server in the room's front seat (audit M2)
Standalone (`lua/devtools/seat_probe.lua`), on the dedicated server, about 5 minutes. It may crash DCS there. The campaign server stopped, the campaign's mission loaded.
1. Copy it into the server's `Scripts/Hooks/`, restart DCS there, join, pick blue and stay in spectators.
2. `!sit`, then `!in`. **Look:** are you in the room, in the chair beside the middle one or so, or only on the map?
3. Only the map: back to blue spectators, `!spawn`, then `!in` again.
4. In the room: `!out`. **Look:** does the room go?
5. Send the `SEAT-PROBE` lines of the server's `dcs.log`; delete the script and restart DCS there.

**Result (2027-01-01).** Step 2 gave only the map; `!spawn` crashed DCS on the server each time:
- as installed: in `CockpitBase.dll`, setting up a screen's text (the server has no fonts);
- with `indicators = {}` at the end of the server's `device_init.lua`: the room loaded, then a crash in `webrtc_plugin.dll`, called by the voice chat;
- with `creators = {}` there too (no radio): the same crash, at the same address; also with `voice_chat_server` and the option `voice_chat` off.

**Cause of the second crash** (read in DCS 2.9.34.31370's files): when a player spawns, `CockpitBase.dll` sets up the aircraft's radios
(`HumanRadiosKeeper::initializeAll`) and tells its listeners, whatever radios the aircraft has. The plug-in `CoreMods/services/VoiceChat` is one. It calls
`webrtc_plugin.dll`, whose audio was never started there; that wants to log "Audio data observer not initialized !!!" through a logger that isn't there
either, and crashes. Not in the room, so nothing in the mod avoids it; without that plug-in there'd be no listener.

**It works (2027-01-01)** with that plug-in off too (`Config/pluginsEnabled.lua`, DCS's own switch): the server spawned, a player in seat 3 had the room with
its screens and clicks, and at `!out` the room went. Holding the slot without spawning, or a seat with the role "airboss" (which keeps DCS from putting
the crew out), leaves the others with only the map. Built in: `tools.room_install --server`, `front_seat` in the Hooks, `front` in `campaign/room.py`.
In the campaign: in the seat at the first join, and DCS loaded the next mission after a commit.
Both voice chat settings were off in all of that; whether they have to be hasn't been tried.

**If a DCS update brings the crash back:** look in the server's `dcs.log` for the `.dll` under `ACCESS_VIOLATION`, and try the probe's steps again.
