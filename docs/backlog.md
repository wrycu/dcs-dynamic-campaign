# Backlog

The big items. Items 1–5 were asked for; 6–13 are needed for a working campaign; 14–19 are
worth having; 20–38 are further features, many from BMS; 39 (kneeboards) is needed; 40 deepens the P7 combat model; 41 is the briefing-room idea; 42 speeds up the war while pilots pick a flight; 43 makes players' airfields look alive; 47 is a taxi briefing during the ride to the jet; 48 puts waiting players at their jets for the bubble; 49 (done) makes the player's own airfield look busy around the ride; 50 puts target pictures on the kneeboard. The order
they're done in, and which need proving first, is in the [roadmap](roadmap.md). Smaller known
gaps live in each area's "Not done yet" section ([air](air.md#not-done-yet),
[bubble](bubble.md#not-done-yet)).

## Open items (2026-12-24)

What's left, in short; the details are in each item below. Doubtful entries were checked against the
code on that date. Update this list when an item is built, seen in DCS or added.

**Dedicated servers and more than one player (audit, 2026-12-30):** findings, what's fixed and what to check in DCS are in [the audit](audit-multiplayer.md). Open and
blocking: a second player can't get into the briefing room, and everyone in it is put out when seat 1 leaves.

**Next (2026-12-28):** the flight itself. Built: diverts (24), packages that push together (46), an ending on the ground (70), MANPADS and light
flak at the front (8), a battle that reacts to the players (68). Suggested next: a JTAC for CAS (67), air defences that react as a network (23).

**What would make a flight more complete (suggested 2026-12-28; the user wants flights more enjoyable, not new kinds of operation such as carriers).** Best first in each:
- Over the target: a JTAC (67). (68 is built.)
- Being hunted: networked air defence with SAMs that stay dark (23). (MANPADS and light flak at the front are built, 8.)
- The way home: help when a jet is hurt or short of fuel (69), CSAR (30). (An ending on the ground is built, 70.)
- Between flights: squadron life (34). On the radio: SRS (66), perhaps with the JTAC's voice.

**Asked for, not started**
- A JTAC for CAS first (67), then a JTAC on diverts, on a frequency of their own, with OPS handing the flight over to them (67; the user, 2026-12-30).

**Built, to be seen in DCS**
- The war map window (Ctrl+Shift+F8) is gone and the briefing room is required (41; the user, 2026-12-30): confirmed in DCS 2026-12-30. Entries below that say "the war map" are from before: what it showed is in
  the briefing room, its history, pilot records and debriefs on the Utility tab. Its code is now `campaign/picture.py` and `campaign/roster.py`. Steps in [testing](testing-in-dcs.md), the last section.
- SEAD flights list the site's radars, not its launchers, and DEAD flights both (71; 2026-12-30), in the briefing room and on the Hornet's GPS weapons page.
- DCS's own AWACS keeps quiet while SkyEye is its voice (72): confirmed in DCS 2026-12-30, its datalink too.
- The A-10C II's channels, written as the Mission Editor does (72): confirmed in DCS 2026-12-30.
- GROUND's way out to the runway, as text (66): confirmed in DCS 2026-12-29. Its voice over SRS: heard in DCS. Listening: understood the user's voice in DCS (2026-12-29; not yet with several players). The way home on the radio too: confirmed 2026-12-30.
- SkyEye as our AWACS's voice (72): confirmed in DCS 2026-12-30 (`tools/awacs_test.py`). Left: terrain that hides low flyers, put off by the user the same day.
- Diverts by voice (24, 66): confirmed in DCS 2026-12-30 (`tools/divert_test.py`).
- AI flights on Ground's frequency (66), confirmed 2026-12-30: taxi, rolling, inbound, final, clear of the runway, each flight an SRS client with its callsign (2026-12-29). Their calls in the air, on the package's frequency: holding and pushing built 2026-12-30, below.
- Our troops by voice on a frequency of their battle's own, once a flight has checked in with them (the user, 2026-12-30), which a JTAC (67) can take over; push
  calls and AI flights holding and pushing on the package's frequency (66): confirmed in DCS 2026-12-30 (`tools/push_test.py`, `tools/battle_test.py`).
- A Viper flight's own frequency on VHF, COMM 2 (the user, 2026-12-30): `tools/push_test.py --jet F-16C_50`, steps in [testing](testing-in-dcs.md), the last section.
- The package's AI flights in a fight, on its frequency (66; 2026-12-30, `campaign/package_calls.py`): magnum, engaging and fox, SAM launches with a chance (the
  user's idea), losses: confirmed in DCS 2026-12-30, with the engaging call's details, warnings of enemy aircraft's missiles, and wingmen warning each other (settings). `tools/push_test.py`, steps in [testing](testing-in-dcs.md), the last section.
- The Phantom's and the JF-17's radios, put off by the user 2026-12-30: the
  Phantom has one UHF radio and a receiver (AUX, 265-284.9 MHz); the JF-17's two radios share one list of channels.
- Crash recovery (18) and the Humvee ride from the briefing room (41): steps in [testing](testing-in-dcs.md) (put off by the user 2026-12-27).
- Shares of the sorties, shared strike packages and air goals (2026-12-28, [planner](planner.md)): steps in [testing](testing-in-dcs.md).
- Airframes picked for the players' squadrons (2026-12-28, [server](server.md#players-squadrons)): steps in [testing](testing-in-dcs.md) (put off by the user 2026-12-28).
  Not for the new ones: loadout changes (their stations aren't in `data/stations.json`), pictures of the jets, cartridges.
- Diverts (24): being asked, accepting, giving it back, and an AI flight in DCS turning onto its new route confirmed 2026-12-28. Left, low risk: the supply column, declining. `tools/divert_test.py`, steps in [testing](testing-in-dcs.md), the section on diverts.
- The debrief window in the briefing room (16, 70): `tools/debrief_test.py`. A battle that reacts (68) and flak at the front (8): `tools/battle_test.py`. Steps in [testing](testing-in-dcs.md), last two sections.
- The Humvee's way on tarmac and roads only, round everything known (41, 70; 2026-12-29): `tools/road_test.py`, steps in [testing](testing-in-dcs.md). Seen and right in DCS (2026-12-29): the drive and its start. Left: `-back`, `-block`, and the ride in a real campaign.
  Moving traffic isn't avoided.
  Players' flights get stands a briefing or administrative building has a clean way to (`Rides.with_a_start`; 2026-12-29), if there are enough.
- Packages that hold at the RV and push together (46): `tools/push_test.py`, steps in [testing](testing-in-dcs.md), the section on packages.
- Campaign history, war news held back, pilot records (16); SEAD and DEAD in a real campaign session (51).
- Depot yards in full, their stock destroyed, supply columns (44); ground crew at other bases, stores hit, the blow-up (64).
- Recon and its BDA (28); the Viper's threat rings and front (58, needs the module); each campaign's own start (63).
- AWACS and tankers answering on their new frequencies (62); messages in VR (52).
- A 4-ship alone; growing flights and two Humvees with 3-4 players (54).

**Left over from built items**
- Planner: urgent recon (28);
  road interdiction (44); TARCAP/BARCAP (46); terrain masking, SHORAD and AAA in routes (45).
- Weather: its effect on the war; climates for other maps (12).
- Ground war (8): march order, smaller mixed groups, several roads, off-road at the end, delaying
  forces, real town outlines, a watchdog for stuck groups, a captured airbase changing sides during a mission,
  smarter commanders (reserves, a front line to hold, the victory goal).
- Supply (9): limited weapon stocks, repairs that need supply. Convoys from ports and factories (44). Dams (15).
- Support (14): ELINT. (JTAC: 67.)
- Players: late joiners, a commit while others ride or wait (54); a pilot roster (11).
- The kneeboard's route page (39) runs out of room on long routes: the landing point and the totals are cut off; the package page may too, with weather and five flights.
- Taxi page (47): stand numbers on an airfield chart, as GROUND gives them after landing (the user, 2026-12-29: eventually); take-off order, departure, frequencies, AI wingmen following it.
- The briefing room (41): first version built 2026-12-25 for the host ([server](server.md#the-briefing-room)), changing a flight's loadout on its board confirmed in DCS 2026-12-27. Then: a loadout for each jet (TODO:
  the Loadout tab changes the whole flight's; buttons to pick the jet, `Flight.pylons` by seat, and the session mission and kneeboard by jet), players on
  other PCs, several in one room, other maps.
- Cartridges for other jets (58); a GPS weapons page for the Viper (51).
- Target photos: zoom, status bar and chat hidden (50); SAM sites out of action for
  days after a DEAD (51); whether players really looked at their target (57).
- Fast time by itself, a cap per session (42); the next campaign without `--new`, area control for COIN (19).
- Theater (7): rail and sea links, ports, FARPs.
- AI flights ([air](air.md#not-done-yet)): rules of engagement, an attack floor, parking choice, weapons kept over a respawn, fuel.

**Not started**
- A JTAC for CAS (67), help when things go wrong (69).
- Better SRS integration (66): started, voice still to do.
- Knowledge and air defence: what each side detects (10; beliefs about struck targets are done, 28), networked air
  defence (23; abstract scrambles are done), SAM emission control, SAMs that move (25), targets in one of several places (65).
- Players' say in the war: commander priorities (20), mission requests (21), editing the plan and
  loadout (26), building a package (27), flyable recon (56).
- War: planned offensives (22), carriers (13), CSAR (30), helicopters (31), naval war (32), electronic warfare (33),
  deeper abstract combat (40).
- Content and progress: peer and COIN scenarios (1), difficulty settings (38), squadron life (34), stats page,
  time-lapse replay, scenario editor (37).
- Server (18): scheduled restarts, admin commands, recovery when a player's own DCS crashes.
- SAM sites on the map's own revetments.

**Dropped:** AWACS calls of our own (36; SkyEye instead, 72), Discord notifications, live kneeboard updates (39, by the user 2026-12-27); for the briefing room (41, by the user 2026-12-27): news and the strike's effect on coming back
to it after a sortie (the ride back itself was asked for 2026-12-28 and is built, 70), background sound, walking to the jet (the Humvee does it), and looking for why its map
once froze (test it if it's seen again).

## 1. Scenarios

Different kinds of war from the same engine. A scenario is a data file (sides, orders of battle,
doctrine, goals); the engine reads it to start a new campaign instead of the hand-built demo state.

- **Peer conflict.** Both sides have a modern air force, a layered IADS and a front line. Air
  superiority is contested; both sides plan offensive and defensive packages.
- **Superpower vs minor country.** Blue has many aircraft and stand-off weapons; red has few, older
  fighters and relies on SAMs, AAA and MANPADS, dispersed and hidden. Red air shows up rarely
  but can still hurt.
- **COIN.** No enemy air force. The enemy is small, mobile ground groups (technicals, mortars,
  MANPADS) that move, hide among civilians and attack bases and convoys. Missions are CAS, armed
  reconnaissance and convoy escort; the threat is low-level fire. Success is control of areas over
  time, not destroying a list of targets.

To decide:
- the scenario file format and what it covers (theater, sides, squadrons and bases, ground order
  of battle, IADS, doctrine knobs, victory conditions);
- how the planner's priorities change per scenario (e.g. COIN has no DCA/OCA, needs ISR and
  quick-reaction CAS);
- what COIN needs from the ground war that doesn't exist yet: insurgent groups that move and
  hide, attacks that happen without players, an area-control score.

## 2. Mission planning (ATO) and choosing a flight

**Design note: [planner](planner.md).** The air war for flights not in DCS and both sides' planners
are built (2026-11-25): offline with `python3 -m campaign.war`, and in the campaign server for
Southern Syria (first DCS run is Run 24). Players can't claim flights yet. Needed:

- **Planner.** Each side looks at the war (front line, threats, targets, its own aircraft) and
  builds an ATO each cycle: packages (strike, SEAD, escort, CAP, CAS…) with flights, routes,
  times on target and loadouts. Packages go where the fighting is, so players' choices are where
  it matters.
- **Choosing a flight.** Players see the flights their side has planned and pick one to fly,
  BMS-style: by mission, target, takeoff time and base. Started (after Run 27): the war map's join
  button gives the player a seat in the selected flight (`Flight.player_seats`). Then (client
  version 15, Run 28): the lead's Commit builds and loads the session mission with the flight's
  Client group, the AI waits for them, Fly puts each player in their jet, and the AI takes it if
  nobody comes ([planner](planner.md) section 5, "As built"). The flight is held for them; if nobody
  takes it before its deadline, the AI flies it or it is cancelled (`Flight.player_preferred`
  is already in the model).
- **Getting to the jet (proof P22, Run 29).** Instead of Fly putting the player straight in the
  cockpit, they start at a "briefing room" spot at the base and ride to their jet: the server
  drives an AI Humvee there and the client script keeps the player's camera in its passenger
  seat (`Export.LoSetCameraPosition`), then the server slots them in. Walking can't do it (the
  server can't see a player on foot, Run 14), and driving it yourself needs Combined Arms (Run
  14h). `tools.ride_probe` (client version 24) tries the pieces; the campaign uses it only once
  that works. Run 29: the camera can be placed only in some views (F4 yes; not the view following
  an aircraft), and F5 mid-ride crashed DCS, so players would press F4 or F11 for the ride.
  Second try: the ride to the jet and the hand-off into the cockpit worked with F4; looking
  around during the ride by keeping DCS's view direction drifted (version 19); version 20 asks
  DCS for its own object camera on the Humvee instead (`LoForceCamera`, if this DCS has it).
  Fourth try: that request isn't enabled (`LoCreateCameraRequest` gives nil); the script presses
  F4 itself, and the chase view (behind the Humvee) held all the way to the jet. Wanted: the
  inside view (the passenger seat), chase only as a fallback. Version 22 presses F7 to make the
  Humvee the watched object, then F4, so DCS's own camera can sit in the seat.
  Fifth try: that works: F7 found the Humvee, and DCS kept the camera in the seat by itself to
  the jet, looking around included. Version 23 levels the seat view on slopes. Sixth try: level;
  the camera sits in the Humvee's passenger figure. Version 24 tunes the seat live and tries
  other vehicles (`-car`). For the campaign
  version (asked 2026-11-27):
  1. Several drops: one ride for a flight, dropping each player at their jet in turn.
  2. The jets visible as the Humvee drives up: a Client jet isn't in the world until its player
     takes the slot, so something has to stand in for it (a static of the type, removed as the
     player gets in, or the slot's own AI until then).
  3. The Humvee drives off after the last drop (and is removed out of sight).
  4. It follows the base's roads and taxiways instead of driving straight across the ground: a
     route from the airbase's road network (the Hooks' roadnet, as `stands` reads) or DCS's own
     "On Road" driving, if the base's roads connect.
  5. It starts somewhere sensible: by the base's buildings (a briefing-room point per base), not
     a random parking spot.
  Run 30 (`tools.ride_probe`, all five in the probe): `campaign/taxinet.py` reads the base's taxiway
  network from DCS's own file (`AirfieldsTaxiways/<base>.rn5`, format decoded 2026-11-27) and
  routes on it; `campaign/ride.py` plans the ride (start beside the tower or a building, the jets
  nearest-first, a stop 14 m out along each stand's lead-in, then back); static Hornets stand in
  for the empty Client jets. Third try: right. Into the campaign (campaign/rides.py, Run 31): Fly
  is the ride for the whole flight, with stand-ins for every seat until it's in DCS; `ride_to_jet`
  in `[server]` turns it off. Still to do: a check for buildings in the way of the drive-off, and
  the stand-in coming back when a player leaves their jet on the ramp.
- **Where to join.** Join a flight on the ramp before takeoff, or one that is already airborne.
  To decide: joining in the air needs a spawn at the flight's position, i.e. a player slot that
  exists there; with one .miz and no client mods, the realistic options are fixed slots per
  base (ramp starts) and moving the AI flight to meet the player. Needs a short design note.
- Players get the route as a `.dtc` cartridge (as in the demos), since the server can't push
  waypoints into their jet. To find out: which modules can load a cartridge (the FA-18C can);
  other modules need the route on the kneeboard instead (item 39).
- **Waypoints as a real sequence.** The cartridges we write today hold the flight's points only as
  loose waypoints (WYPT), in no route sequence, like points made in the DTC editor. The pilot has
  to step through them by hand. Write them as a route sequence instead (sequence 1, with the
  `NAV_ROUTE` planning data), so the jet shows the line between them and auto-sequences.
  `hornet_dtc(..., route=1)` in `campaign/dtc.py` already writes it, but it hasn't been tried in
  DCS. To check in DCS with the FA-18C: the sequence appears on the HSI after the MUMI transfer,
  AUTO sequencing works, and the import doesn't break the DTC window. Then make it the default
  (`khalkhalah.py` and the planner). Other modules' formats when they're added.

## 3. War overview UI

A BMS-style view of the war: map with the front line, bases, squadrons, known threats, packages
and flights (planned, airborne, in DCS or not), losses and objective status, with time
controls hidden for multiplayer.

- A local web page served by the engine (it already holds the state), updated live over a
  WebSocket. Works on a second monitor, a laptop or a phone on the same network, and for the
  server operator.
- Read-only first; later the place where players pick flights (item 2) and download cartridges.
- To decide: the map (an offline tile set per theater vs. a plain projected outline), and how
  much of the enemy's state each side sees (fog of war: only what has been detected).

## 4. The overview inside DCS

Explore what can be shown in the sim. Options to try:

- **DCS's built-in browser (CEF).** DCS ships Chromium Embedded (`bin/libcef.dll`) and a GUI
  widget for it (`dxgui/bind/WebViewWidget.lua`). The Mission Editor's "Start here" dialog uses it
  (`MissionEditor/modules/me_start_here_missions_dialog.lua`). It loads a local HTML page and
  talks to Lua both ways: the page sends requests (`edQueryCallback`) and Lua answers them
  (`edQuerySuccess`). A window holding the overview page from item 3 could be opened in-game.
  - **Catch:** the widget exists only in the GUI Lua environment (Hooks), not in the mission
    script. Each player would need a small Hooks script in their Saved Games. That's a client
    install, though not one that touches the DCS install or breaks integrity checks (like SRS
    or Tacview). It would be opt-in; players without it still get the F10 options below.
  - To find out: does it render under Proton/Wine (does the "Start here" dialog work?), can an
    in-game window be toggled with a key, does it work in VR, and can it load
    `http://<server>:<port>` or only local files.

- **F10 map drawings** from the mission script: text, lines, circles and polygons
  (`trigger.action.textToAll`, `lineToAll`, `circleToAll`, `markupToAll`), per coalition. Already
  used for the flight markers in Run 7. Could show the front line, threat rings, package routes
  and objective status, refreshed periodically.
- **F10 radio menu** (`missionCommands`) for lists and actions: available flights, join a flight,
  ask for a status summary as a message.
- **Kneeboard:** images in the .miz reach clients, but only as they were when the mission
  started, so they can't follow the war. Possibly useful for a daily briefing if the engine
  rebuilds the .miz between sessions.
- **OpenKneeboard** (a separate app many players already use, VR-friendly): it has web page
  tabs, so it might show the overview page from item 3 in the cockpit with no DCS changes at
  all. To find out.
- **The F-4E's Virtual Browser** (RCtrl+V; `Mods/aircraft/F-4E/UI/VirtualBrowser`): a real web
  browser in the cockpit, with a start page linking to live websites, so it could show the
  engine's own overview page to F-4E crews with nothing installed. `tools/browser_probe.py`
  serves a test page (JavaScript clock, live polling, a mock flight card) to check it. **Doesn't
  open under Linux/Proton** (2026-11-19), which suggests DCS's built-in Chromium doesn't work
  there at all; that also counts against the Hooks-script option above (P14) for Linux players.
  Still worth trying from Windows: can you type an address, does the page run scripts?
- **Live kneeboard pages** (item 39): existing pages update when their files are rewritten.
- To find out: how many drawings DCS handles before the F10 map gets slow, and whether drawings
  can be shown to one group or player instead of a whole coalition.

## 5. Per-type cruise speed for simulated flights

Flights outside DCS fly at one fixed speed (`CRUISE_MS`, 220 m/s), and DCS routes use the
same value. Instead:

- a cruise speed (and maybe a cruise altitude) per aircraft type in the catalog, with a default
  for types not listed;
- optionally a speed per waypoint/leg, set by the planner (e.g. slow for a CAS stack, fast for a
  strike ingress), used both by `fly()` and in the DCS route;
- a package moves at the speed of its slowest flight, so its flights still meet their times on
  target.
- **Done (2026-11-23)**, except cruise altitude, which is left to whoever writes the waypoints
  (the planner): `CRUISE_KT` and `flight_cruise_ms` in `campaign/catalog.py`, `Waypoint.speed_ms`
  for a leg, used by `fly()` and the DCS route alike ([air](air.md)).

## 6. One campaign server

Before this, each part ran in its own demo (`bubble_demo`, `air_demo`, `flight_bubble_demo`). A real
session needs one engine process that runs everything together: bridge and Hooks connections,
ground and flight bubbles, the planner, the war clock, autosave, and later the overview UI.
Everything below plugs into it, so it comes first.

- One entry point (e.g. `python -m campaign.server --scenario … --save …`) using
  `config/campaign.toml`.
- A clear order for each tick: telemetry and events in, clock advance, war simulation, planning,
  bubbles, save.
- The demos become thin scripts that set up a scenario on top of it, or get retired.
- **Built (2026-11-20):** `campaign/server.py` ([server](server.md)), with `[server]` settings, plug-in
  points for the war simulation and the planner, scenarios in `campaign/scenarios/` (the first,
  `khalkhalah`, is the bubble and flight demos together), save on stop and a status line and
  F10 status. Run 15 passed in DCS (2026-11-23): clean stops, engine and mission restarts,
  AI targets kept in DCS. The demos are retired (2026-11-23); ghost players moved into the
  server (`--ghost`).

## 7. Theater data

Objectives, airbases, links (roads, rail, front sectors) and the starting order of battle per
map, starting with Syria. The model has `Theater`, `ObjectiveDef` and `Link`, but no real data;
the demos place a few things by hand. Scenarios (item 1) are built on top of this.

- Decided (roadmap D3): a map layer generated from DCS once per map (airbases, towns, roads
  and links, bridges), cleaned up by hand, and a scenario layer authored on top (ownership,
  front line, order of battle), with rules filling in routine placements. The map layer starts
  with what the first scenario needs and is filled in over time.
- **Done (2026-11-24):** the whole Syria map layer (81 airbases, 283 towns, 30 military sites,
  345 bridges, 217 infrastructure sites, 446 road links, country borders, rivers and water;
  [theater](theater.md)), and the scenario layer format with the first scenario, Southern Syria
  ([scenarios](scenarios.md)). Item 1 still has to decide doctrine, victory conditions and the
  other kinds of war.

## 8. Ground war

**First version done (2026-11-24): [ground war](ground-war.md).** Movement along links (in the
engine and in DCS), hourly abstract fights with garrisons, captures, the front line, and simple
commanders per side. Still to do: the DCS side of airbase captures, a stuck-group watchdog,
bridges, and better commanders (see that page's "Not done yet"). Garrisons in DCS, defence on
the edge of an objective, limits on reserves and hourly battle reports: done after Run 22.

**Run 22 (2026-11-24): groups spawned and drove along the road. To do, from watching it:**

- **March order.** A brigade's battalions move as unrelated groups, so the artillery led the
  charge. Recon and armour should lead, mech follow, and artillery and air defence stay behind
  and stop in range of the objective (artillery about 10-15 km back), not drive up to it.
- **Smaller, mixed groups.** A whole battalion is one 15-vehicle DCS group, i.e. one long
  column. Split it into company or platoon groups (4-6 vehicles) and mix them (tanks with
  Bradleys, an Avenger with each company), with a short gap between groups on the road.
- **More than one path.** Every battalion takes the same link road. Spread an attack over
  parallel roads where there are some, and approach from more than one side.
- **MANPADS in garrisons and formations.** Taken out of the garrison mix for now: an Igla or
  two at every town makes all low flying near towns lethal and hides where the real air
  defence is. To decide: which places get them (airbases, big towns, the front line, formations
  rather than garrisons), how many, whether they're hidden until they fire, and how players
  learn about them (intel, item 10). In DCS: `SA-18 Igla manpad` / `Soldier stinger` (and the
  `comm` command units); the threat ranges are in `campaign/catalog.py`, and the abstract
  SHORAD chance in `campaign/combat.py`. **Wanted for the flying (2026-12-28):** without them, and light flak (ZU-23s,
  S-60s) with them, flying low near the front has little risk. Start with the front line and formations, not every town.
  **Built (2026-12-28), to be seen in DCS:** `campaign/front_ad.py`, [ground war](ground-war.md). Left: the front is only about three red
  towns at a time, so widen it if low flying still feels safe; no missile teams with moving formations.
- **Real town outlines.** Town edges are estimated from size (500–1,000 m). Measuring each
  town's built-up area in the map extraction would put garrisons and defence lines on the
  real edge, and give long towns the right shape.
- **Defence further out.** Defenders now hold the edge of their objective, facing the threat.
  Later: send a small force (a company) out along the road the enemy is coming on to delay and
  harass it, and pick better ground (a ridge, a town edge, a river line) within a few km.
- **Off-road at the end.** Today they stay on the road to the stop point. For the last few km,
  leave the road, deploy into a line (DCS "Off Road" waypoints with a formation such as
  "Rank" or "Vee") and move up to the objective across country, then fight from there.

Originally:

- Movement along links, from each formation's `GroundOrder` (attack, defend, move, retreat), both
  in the engine and in DCS (a spawned formation gets a route).
- Fights resolved without DCS when no player is near (strength, type, posture, terrain, supply),
  and real DCS fights when one is.
- Objectives and airbases change hands. A captured airbase changes its squadrons, warehouse and
  player slots.
- The front line follows from who holds what.
- A ground commander per side that sets orders from the scenario's goals.

## 9. Supply and replacements

**Turnaround built (2026-12-01):** aircraft back from a sortie (landed, left the map, or players
who left their jets in the air) are on the base but not ready for `TURNAROUND_S` (2 h,
campaign/model.py `Squadron.aircraft_turning`); a flight that never took off is ready at once.
They count towards the squadron's size (its sortie budget), are parked with the rest, and are lost
with the base or in strikes on it (ready ones first). Offline, 72 h of Southern Syria: blue's sorties
barely change (its rate is the limit), red flies about 15% fewer (its few fighters are kept back).

**Airframes (asked for 2026-12-01): each aircraft is the same one from sortie to sortie.** The goal:
if squadron A's tail 1 is damaged, that aircraft sits at its base being repaired. In four steps:

- **a. Airframes, and flights carrying them. Built (2026-12-01).** A squadron's aircraft are
  `Squadron.airframes` (campaign/model.py `Airframe`: its number, state READY, TURNING, DAMAGED,
  FLYING or LOST, when it's ready again, its damage); the counts (`aircraft_ready` and the rest)
  are views of them. Tails are the squadron's prefix (its number on its side, given by
  `CampaignState.number_squadrons`) and two digits: "107" is squadron 1's airframe 7, and it's the
  jet's board number in DCS. A flight carries its airframes (`Flight.airframes`, seat order): held
  for it when its jets go in the session mission, taken when it takes off (DCS's units map to them
  by seat, `_Live.frames`); the one shot down is lost, the others come home and are turned round. A
  flight that never took off keeps its airframes, ready. Lost airframes stay, for the record. Older
  saves get airframes from their counts (`Squadron.from_save`), and flights out on a sortie new ones.
  Checked offline: 72 h of Southern Syria, every flight's jets are its airframes, none in two flights.
- **b. Damage and repairs. Built (2026-12-01; not yet tried in DCS).** An airframe's damage (0 to 1)
  is taken on its sortie: in DCS, its health when it lands or is despawned (the bridge's `land`
  event and `despawn_group` reply now carry it: life against full life); out of DCS, a third of
  the hits in the air war (`DAMAGE_SHARE`) damage rather than destroy (25% to 75%), and fly on.
  Home: under 5% (`MINOR_DAMAGE`) it's only turned round; from 75% (`WRITE_OFF`) written off;
  between, DAMAGED and repaired for 48 h x its damage after the turnaround (half damaged: a day).
  A strike on a base damages a third of the parked aircraft it hits rather than destroying them.
  A squadron whose base falls leaves its damaged aircraft behind, lost. Not modelled: repairs
  needing supply, or a damaged jet aborting its mission.
- **c. On the airfield. Built (2026-12-01; not yet tried in DCS).** Each parked static is an
  airframe (campaign/dressing.py, `Spot.airframe`): its tail as the static's board number
  (`onboard_num`); parking is kept but not owned: one that stays on the ground keeps its spot
  from mission to mission (`Airframe.stand`), and once it leaves, the spot is anyone's; the damaged
  shown first and parked in shelters (or on the farthest spots), and never offered to a flight; a
  static destroyed is that airframe lost; a flight starting from parked spots flies those spots'
  airframes (`Dressing.airframes_at`, in `Engine.takeoff_for`). The war map and the server status
  list the damaged by tail and time to ready ("2 damaged: 104 (5 h), 107 (1 d)").
  **Hangars and crews (asked for 2026-12-02; not yet tried in DCS).** The damaged go in the
  airfield's maintenance hangars (campaign/bays.py: open hangars, hangar covers, airport hangars,
  not hardened shelters or wrecks; jet-sized bays inside each, up to three abreast, nose to the
  nearest taxiway), then shelters, then the farthest spots; repaired, one leaves its bay for the
  line. Each parked jet's ground crew is its airframe's state (`Dressing.crew_for`): a turnaround
  is fuelling for 40 min, arming for 60, then checks; a repair crew, light or heavy (from 25%
  damage: a generator, lights, a ring of cones, more crew, sometimes a crash truck); about 60% of
  the ready ones a "parked" set. Inside a hangar or shelter, each set's inside version
  (campaign/ground_crew.py `INSIDE`); in a hangar items keep 1.5 m off its walls. The crew changes
  as the state does. A player's jet shut down after its sortie gets a fuelling crew, gone when the
  jet moves or the player leaves (DCS then takes the jet away, and it's parked as a static, turning
  round). Not known: whether a hangar's doors are open (a jet in a closed one isn't seen); the props
  are Run 50's gallery (a probe for better repair props: a crane, a tent, an engine stand).
  **Run 60 (2026-12-02):** the damaged went in (one bay in a HANGAR_TYPE_1, one in a shelter) with
  repair crews, and the turnaround's crews by step; but at Prince Hassan nearly every spot is a
  hardened shelter, and the inside sets were too thin to tell apart (the lift and truck didn't fit).
  Now: fuller inside sets (arming: the lift and pallets; checks; repair: generator, lights, ladders,
  three crew), all within 6 m of the centreline, and fuelling's truck parked outside the mouth.
  Tails don't show on statics (DCS ignores `onboard_num` there; the editor doesn't save one for a
  static either): only flights' jets carry them. And a toolbox cart stood where 202's wing would
  sweep as it taxied: a flight's jets (and a held AI flight's) now keep a lane as wide as their
  wings clear, from just ahead of the wing on out. A parked jet that isn't leaving keeps no lane (the user: blocking
  its own way out is fine), so bigger kit stands in front of it: fuelling's truck nosed into the
  shelter mouth (27 of Prince Hassan's 35 shelters have room). Every crew keeps 9 m off the taxiways
  aircraft use (taxinet `through`: not runways, not a stand's dead-end lead-in up to 150 m).
  Only one bay was found at Prince Hassan, so the other damaged jet went in a shelter (and, its
  spot remembered, stayed there): the search for hangars was cut off by its 1,500-object limit (now
  hangars only, 3 km round), and a bay wanted 3 m round the jet (now 1 m to the walls, 2 m between
  jets, the nose up to 2 m out of an open front). Prince Hassan's hangars: about 54 bays (9 airport
  hangars x 3, 13 hangar covers, 3 open hangars x 2, 2 HANGAR_TYPE_1 x 3, an Akrotiri hangar). A
  damaged jet now takes a bay before its spot from last time. Run 62: they went into the airport hangars (nearest),
  closed buildings, and couldn't be seen; only open hangars are used now (open hangars, hangar
  covers, HANGAR_TYPE_1: about 25 bays at Prince Hassan). Run 63: the crews' soldiers stood on the hangars' roofs
  (DCS stands a static soldier on whatever is above its spot): no soldiers inside buildings now.
  **Parked jets as aircraft (2026-12-02):** so their tails show, each parked jet on a parking spot is
  now an uncontrolled AI aircraft, engines off, clean (a one-aircraft group `st:<squadron>_parked<n>`,
  its unit `st:<squadron>#<n>` as the static was, so a kill is still that airframe lost); a damaged
  one in a hangar bay (not a parking spot) stays a static, and so does any DCS won't make (the
  warehouse, say). Taken by a flight or gone home: despawned. Run 64: they work (tails show).
  Damaged ones in hangar bays were still statics (a bay isn't a parking spot); the user: put them on
  parking spots instead, so they're aircraft too. Hangar bays are gone (campaign/bays.py removed):
  the damaged go in a free shelter first, else the open tarmac's farthest spot.
- **d. Replacements. Built (2026-12-01).** campaign/replacements.py: each side's
  `replacements_per_day` (scenario; Southern Syria: blue 4, red 1), built up hour by hour, each a
  new airframe (new number, new tail) to the squadron furthest below its starting strength
  (`Squadron.strength`) whose base is held with a working runway; never over strength; at most 3
  wait when none can take one. The scenario's rates and strengths are applied again at each server
  start (a save's too). Offline, 7 days of Southern Syria: blue holds 64 aircraft (without: down to
  42), red falls from 37 to 13 (without: 16) as blue keeps flying 150-160 sorties a day. Not done:
  pilots (item 11), per-squadron rates, ferry flights bringing them in.

Not done: tails go past 99 by wrapping round (a squadron with more than 99 airframes in its history
repeats a tail); pilots aren't airframes' (item 11).

- Squadrons get replacement aircraft and pilots at a rate set by the scenario. Damaged aircraft
  (`Squadron.aircraft_damaged`) are repaired over time.
- Ground units use and receive supply over links from depots. Cut links (bridges, rail, convoys)
  and destroyed depots weaken the front, which is what makes interdiction worth flying.
- Munitions logistics: limited weapon stocks per base (see [air](air.md#not-done-yet)).

## 10. What each side knows

Each side sees only what it has detected: recon flights, AWACS and ground radar, players
flying over, contact with the enemy. Detections age and lose accuracy.

- The planner (item 2) targets only what its side knows.
- The overview UI (items 3 and 4) shows each side only its own knowledge.

## 11. Players in the campaign

- Slots open and close as bases are captured and aircraft run out. The slot gate in
  `lua/hooks/campaign_hooks.lua` already exists; it needs rules from the engine.
- A player's lost aircraft is taken off its squadron, like an AI loss.
- A pilot roster: killed, ejected, captured, rescued, with the effect on that player (a new pilot,
  a wait, or nothing) set by the scenario.
- Players joining and leaving mid-mission, and what happens to a flight when its player leaves.

## 12. Date, time and weather between sessions

DCS can't change a mission's date, time of day or weather once it is running. Without action,
the campaign clock and the sky drift apart.

- Before each session the engine rebuilds the .miz (via `tools/miz`) with the campaign's date,
  time and weather, plus whatever else must be in the mission file (e.g. slots, carrier positions).
  **Done** for date and time (the session mission, item 2: `session.mission_now`).
- A weather model for the campaign, so weather changes between sessions and the planner can
  account for it.
- Scheduled mission restarts to go with it (see item 6).

**Weather done (2026-12-13), seen in DCS:** campaign/weather.py, an Engine system, saved;
docs/server.md ("The weather"). Skies (clear, few, scattered, broken, overcast, rain) follow a
Markov chain in 3 h steps for the wet season (November-April) and the dry one, from Syria's
climate; the wind veers, backs and freshens with fronts, the pressure follows the sky, fog comes
on some calm wet-season dawns, and the temperature follows the month and the time of day. Each
step's dice come from the campaign and the step, so a loaded save goes on the same way. Each
session mission gets it as static weather (the patcher now replaces `clouds` whole: a clear sky
has no preset), and its kneeboard and taxi pages are made with it. The war map's panel shows it
and its next changes ("Later: overcast from 15:00"). Two weeks of January (seeds 1-2): rain and
overcast on a quarter to a third of the steps, fronts passing in a day or two; July: clear or few
on four in five, no rain. Seen in DCS (2026-12-13): the session mission had the panel's weather.

Still to do:
- The war in the weather: no laser or visual strikes under low overcast or in fog, CAS limited
  under low cloud, fewer sorties in rain (the planner and the air war); asked for after this.
- Scheduled mission restarts (each restart is a new session mission with the weather then).
- Climates for other maps (they get Syria's for now).

**The calendar: done (2026-12-13), seen in DCS:** the session mission's date and time come from
the campaign's calendar (``Engine.calendar``: the first mission's, kept with the weather), not
from the loaded mission's clock; before, a server restarted on the template put the next session
mission, and the war map's times, back at the template's date and time. A mission that connects
more than 15 min off the campaign's clock is replaced by one at the campaign's time (once; not
while a player is in a jet). Seen in DCS (2026-12-13): a campaign run ahead in fast time, then
the mission restarted: the server loaded one at the campaign's time, once, and the F10 clock and
the war map's agreed.

## 13. Carriers

Players fly the Hornet, so carrier groups are needed.

- Carrier groups as campaign units that move, with their own squadrons and stock.
- Carrier operations in DCS: the group exists while players or its flights need it, sailing into
  the wind for recoveries. Carrier slots move with the ship (another reason for item 12).
- AI flights launching from and recovering to the carrier, and planned cycles.

## 14. Support aircraft: tankers, AWACS, ELINT and others (asked for again 2026-12-01)

**Steps 1-3 built (2026-12-02; engine only, not yet in DCS):** campaign/support.py. Roles AWACS
and TANKER; catalog.TANKER_KIND / RECEIVER_KIND (boom or basket) and AWACS_RANGE_NM. Southern
Syria: blue E-3A x3 (Marka), KC-135 x4 and KC-135MPRS x3 (Muwaffaq Salti); red A-50 x2 (Shayrat),
no tankers (no red receivers). Each side's planner keeps its tracks manned around the clock before
it plans packages, outside the sortie budget: one AWACS racetrack 60 nm behind the front, one
tanker track per kind with receivers 35 nm behind, all clear of known SAM rings. A flight passing a
tanker of its kind gets 1.4x the range and notes it (`Flight.tanker`). The flat AWACS bonus is
gone: only within radar range of a side's AWACS that's up, or GCI over its own ground. A defensive
side intercepts AWACS and tankers anywhere its fighter bases reach, unless guarded: a 2-hour cover
CAP 10 nm ahead of the tracks, first in every other hour's plan, guards out to 40 nm. Offline 72 h:
blue lost no support jets, red's A-50s were damaged twice.

**Step 4 built (2026-12-03; confirmed in DCS: Overlord on 251.0 with its picture on the Hornet's datalink, Texaco 253.0 / 42Y and Arco 252.0 / 41Y on radio and TACAN, all at their orbit speeds):** in DCS, an AWACS is spawned whenever any player
is in the mission, a tanker while a player is within 100 nm of it or its track (out beyond 120 nm);
they're first under max_flights (campaign/air_bubble.py). Group task AWACS (AWACS task, EPLRS on)
or Refueling (Tanker task), weapons hold, a race-track Orbit, the track's radio (group frequency and
SetFrequency) and, on blue, DCS's own callsigns (Overlord, Magic...; Texaco, Arco, Shell). Comms
plan per track (catalog.SUPPORT_COMMS): blue AWACS 251.0, boom tanker 252.0 / TACAN 41Y, basket
253.0 / 42Y. A tanker's TACAN is an ActivateBeacon `set_command` after the spawn, the bridge filling
in its lead's unit id. Test save: build/saves/support_test.json.

**Step 5 built (2026-12-03; confirmed in DCS):** a SUPPORT kneeboard page (campaign/kneeboard.py
``support_page``): our AWACS and tankers on station while the flight is out, AWACS first, each with
callsign, type, radio and TACAN, basket or boom and whether it fits the flight's jets, the track
(near what, from the base, from the nearest steerpoint, its flight level) and its time on station;
the tanker the planner counted on (``Flight.tanker``) on top and on the package page. The kneeboard
map and the war map draw the tracks as dashed ovals labelled with callsign and radio (the
kneeboard's own tanker always in the frame); the war map's panel has a SUPPORT section, and the
server's status (F10 > Campaign > Status) lists each side's support on station. Shared:
``support.stations`` / ``Station``.

**AWACS escorts (2026-12-03; confirmed in DCS, Runs 70-72):** each side's AWACS that enemy fighters can reach
gets a two-ship escort on its track, ``ESCORT_S`` (2 h) at a time, the next timed to arrive
``ESCORT_OVERLAP_S`` before the last leaves (``Support.escort_tasks``). Escorts come out of the
fighter budget and compete at ``ESCORT_SCORE`` (8): after battles, the front CAP and counterattacks,
before interdiction, strikes and most SEAD, so a slot short of jets skips them (`PLAN ...: Overlord
1's escort skipped`). The tankers keep the cover CAP. In DCS the escort gets DCS's Escort task on the
AWACS's group (the bridge fills in its id at the spawn), or orbits the track if the AWACS isn't
there. The SUPPORT kneeboard page, the war map and the status say who's escorting. Offline, 72 h:
blue flew 86 escort sorties (about 14 two-ships a day) and about 70 fewer attack sorties (CAS, BAI,
strike, SEAD: 242 to 172); red, defensive and short of jets, skipped nearly all its A-50 escorts.
Without escorts, red scrambled once at Overlord and blue's package escorts damaged two A-50s; with
them, neither AWACS was touched. Not yet: ELINT, JTAC, a fuel model in the
abstract air war.

Today there are none. The planner only plans combat missions (campaign/planner.py's `ROLE`), and
AWACS is a flat bonus: blue always has it (campaign/air_war.py `awacs`, "a superpower"), and a
defender has GCI over its own ground. The war map already has symbols for AWACS and tanker
flights (campaign/warmap.py), and the catalog has tanker speeds (campaign/catalog.py). Wanted:
support flights as real campaign flights, from real squadrons, that can be lost.

- **Squadrons and roles:** support squadrons in the scenario (e.g. E-3A, E-2D, KC-135,
  KC-135MPRS, KC-130, S-3B Tanker; the other side's A-50, IL-78M) with roles AWACS, TANKER, ELINT,
  and others as they're worth it (JSTARS-like ground surveillance, EW jamming, recon). Check what
  DCS has as AI for each. Where DCS has nothing (e.g. ELINT), the campaign models the role and
  the flight is a stand-in type in DCS, or isn't spawned at all.
- **Planned on the ATO** like other flights, in orbits (racetracks) where the packages need them:
  - **AWACS:** a standoff orbit behind the front, covering the packages' routes; it replaces the
    flat bonus, so there's no AWACS bonus where it isn't, or after it's shot down.
  - **Tankers:** the right kind for the receivers (basket for the Hornet and the Harrier, boom
    for the F-16 and the F-15), on the packages' routes for longer missions; fuel in the
    abstract air war (item 17) for AI flights that refuel.
  - **ELINT:** finds the enemy's radars (SAM sites, EWRs) over time, feeding what its side knows
    (item 10): a SAM appears on the map and kneeboard when ELINT has heard it, not before.
  - Each with its own escort or CAP when the threat calls for it (item 46), and a target for
    the enemy's fighters: a high-value airborne asset that's a real loss.
- **In DCS:** spawned in their orbit while players or AI flights are near enough to use them
  (the bubble), with their frequencies and TACAN set (tankers), and the right DCS tasks (AWACS,
  Tanker, Orbit) so players can join up, refuel and get pictures from them.
- **For players:** their callsigns, frequencies, TACAN and orbits on the kneeboard (item 39:
  the package page, or a comms page) and in the cartridge, and drawn on the war map.
- **JTAC** for CAS: now item 67.

## 15. Lasting damage

- Destroyed buildings, bridges, depots and runway cuts stay destroyed across respawns and
  sessions, until repaired (item 9).
- In DCS: scenery objects destroyed again at mission start (by position), destroyed statics put
  back as wrecks, runway damage from the campaign state.
- Damage feeds the war: a cut bridge breaks a link (item 8), a damaged runway stops takeoffs.

**Built (2026-12-19; a bridge (its road cut) and a fuel depot's tanks destroyed in DCS, and put back down in the next mission: seen 2026-12-22):** campaign/damage.py.
- Bridges and industrial sites' buildings (factories, refineries, power plants, substations,
  fuel depots, dams) destroyed in DCS are kept (`ObjectiveState.feature_damage`) and repaired by
  the hour (bridges and substations 2 days, the rest 4, dams 10). Put back down in DCS when a
  player first comes within 20 nm, once a mission: blasts, smallest first, until they're down
  (buildings 25-500 kg, as the airfields' stores; bridges 250-4000 kg: the crater
  probe dropped a two-lane one with 250). A player's kill there is a strike on it for intel ("bridge: down", "site: 30% destroyed").
- A bridge down cuts its roads (the ground war goes round, or turns back), shows on the war map
  ("bridge down"; an enemy one we hit, as we believe it), and is in the news if it's ours. The planner strikes the enemy's bridges (see
  docs/ground-war.md); AI strikes drop a span (30% a jet) or a site's buildings out of DCS.
- **Runway craters** (seen in DCS 2026-12-22; then moved closer to the centre line): an airbase's runway damage shows as up to six 250 kg
  craters, set off when a player first comes within 20 nm, once a mission: the first four on one side of the
  centre line, the last two (over 67% down) on it. None near an aircraft, vehicle or static.
- **Cratered runways and squadrons** (built 2026-12-22; Run 83: DCS closes a cratered runway to the AI, so
  AI flights in DCS there are stranded on the ramp; left so on purpose): campaign/basing.py. A squadron
  whose aircraft need more runway than the longest stretch without a crater flies nothing. Closed for 4 h or
  more, it ferries to the nearest safe airbase of its side (real FERRY flights) and comes home once its runway
  is whole; with nowhere to go, or too little runway to get off empty, it waits for the repair.
- **Bombs on runways in DCS** (built and seen in DCS 2026-12-22): a player's or an AI jet's bombs are
  followed by the mission bridge to where they land (`impact`), and one on a runway damages it by its explosive
  (Mk-82 10%, Mk-84 about 25%, runway bombs twice that: `damage.bomb_damage`). A strike for the side's intel; in
  the news once per attack if the base is ours. The next mission's craters are in the usual places, not where the bombs fell.
- **Vehicle wrecks** (asked for, built and seen in DCS 2026-12-22, airfields' own trucks too): campaign/wrecks.py. A campaign vehicle
  destroyed in DCS leaves its wreck, a dead static where it died (on roads and runways too), in later missions:
  always for 24 h near an airfield, industrial site or depot; half of them for 120 h elsewhere. Vehicles lost in
  fights outside DCS leave none. **Aircraft** destroyed on the ground at an airfield too, for 24 h: on their spot, or
  for one lost in a strike outside DCS, its last spot or a free one it fits. Nobody parks there until it's cleared.
- **Destroyed statics as wrecks:** done for the works, depots and camps (items 43, 44).
- **Still to do:** dams do nothing.
- **AI strikes in DCS** (2026-12-23): bombers get their task on the way in, and each type its height, bombs and number a pass
  (docs/testing-in-dcs.md, Run 86; `python3 -m tools.damage_test` shows them). SEAD and DEAD flights
  get theirs 40 or 16 nm before the site, may not dump their load, and AI Vipers and Su-24s have new DEAD loads
  (2026-12-23, by `python3 -m tools.sam_test`). DEAD flights attack their site's group by name.
- **What industrial sites do** (built 2026-12-22; a factory's and a power plant's damage seen in DCS): campaign/industry.py. Factories make the side's new vehicles (all
  gone: 40% still come, from abroad); refineries and fuel depots restock its airfields' fuel (all gone: a quarter of
  the rate); power plants and substations feed factories and runway repairs within 60 km (all gone: half). The
  planner strikes them by what they're worth, the war map says what each does, and shows an enemy one's damage as
  last seen. Only sites a side holds count: one captured is neither's loss.

## 16. Briefings and debriefs

- Per-flight briefing: mission, target, threats known to the side, package and support
  frequencies, TACAN, times, weather. Delivered with the cartridge and in the overview UI.
- **Debriefs: built and seen in DCS (2026-12-23)** (campaign/debrief.py; docs/server.md, "Debriefs"). As asked: the
  player says what state their targets are in; the campaign neither tells
  nor guesses. In a small window of its own (client script 40). It opens in the briefing room (client script 50, asked
  2026-12-28; to be seen). To see: `uv run python -m tools.debrief_test`.
  **War news held back** (built 2026-12-24, DCS check to come): damage done in DCS to the enemy's (bridges, runways,
  sites, stores, parked aircraft) isn't news; a debrief or recon tells. The map shows an enemy bridge as
  believed ("bridge ?"). DCS doesn't always say whose hit it was, so this goes by whose the target is, AI strikes' too.
- **Campaign history: built (2026-12-23), DCS check to come** (campaign/history.py; docs/server.md, "Campaign
  history"): the war day by day, in a window from the war map's War tab (client script 42).
- **Pilot records: built (2026-12-24), DCS check to come** (campaign/pilots.py; docs/server.md, "Pilot records"): each
  player's sorties, hours, landings, jets lost, air-to-air kills and targets, in a window from the War tab (client
  script 43).

## 17. Running the war without DCS

The whole campaign runs with no DCS connected, as fast as the computer allows: every flight and
ground fight resolved in the engine.

- For balancing scenarios: run weeks of war in minutes and look at the outcome.
- As a regression test: a fixed seed must give the same war.
- Needs the abstract fights from items 8 and "Air combat and fuel" below; most of the engine
  already works without DCS.

## 18. Server operation

- Admin commands (from the Hooks chat or a CLI): pause, save, skip time, force a new plan,
  give or remove aircraft, show status.
- Scheduled mission restarts that rebuild the .miz (item 12) and bring players back.
- Recovery when either side crashes: the engine restarting against a running mission is done
  (see [saves](saves.md)). DCS crashing under players: built 2026-12-27, DCS check next (their flights wait for
  them where they were). Left: a player's own DCS crashing while the server's runs.
- Server settings for a campaign: pause when no players are connected (the campaign clock only
  runs while people play, D1), and F10 showing only your own side (already the case for
  coalition slots on the Run 8 server). Document them, and check them at connect.
- After a mission load the engine asked for, unpause if the server starts missions paused
  (`Sim.setPause(false)` in the Hooks), so scheduled restarts run unattended.

## 19. Victory and defeat

**Done (2026-12-13), seen in DCS:** campaign/victory.py; docs/scenarios.md ("How the war
ends"), docs/server.md ("The end of the war"). A scenario's `[victory.blue]`/`[victory.red]` give
each side's ways to win: `hold` (objectives), `enemy_army_below` (the enemy's manoeuvre vehicles
below a share of their start), `after_days` (held out). Southern Syria: the coalition by taking
Damascus; Syria by holding out 30 days, or if the coalition's army falls below 40%. At the end
the war stops (the clock holds; no joins, commits or fast time), everyone gets a FLASH message,
and the war map's panel and Status show the summary; the result is saved. The next campaign is
`--new`. Seen in DCS (2026-12-13, `after_days = 0.01`): the FLASH, the panel's summary,
the stopped clock and the refusals.

Still to do:
- For COIN scenarios: area control over time.
- Starting the next campaign from the war map or by itself, instead of `--new`.

## 20. Commander priorities (BMS)

Players set what their side's planner favours: air superiority, SEAD, interdiction, CAS, strike
by target type, or areas of the map. One player can be the theater commander; otherwise the
scenario's defaults apply. Shown and set in the overview UI (item 3).

## 21. Mission requests (BMS)

A player asks for a mission on a target ("strike that bridge", "CAS at that town"). The planner
builds a package around it at the next planning cycle, or sooner if the request is urgent.

## 22. Ground offensives (BMS)

Planned operations: an objective, a start time and a buildup of ground forces. Before the push,
the air plan prepares the battlefield (interdiction, SEAD, strikes on defences); during it, the
air plan provides CAS and CAP over the front. Depends on the ground war (item 8).

## 23. Air defence that fights back (BMS: GCI)

- Early-warning radars and AWACS detect aircraft, including players, and feed a per-side air
  picture (item 10).
- A GCI/sector controller scrambles alert aircraft (QRA flights held on the ground) or redirects
  airborne CAP to intercept, by threat and priority.
- SAM sites are cued by the network: they can stay dark until the network says a target is coming
  (ties into SAM emission control under "Also queued").
- Losing radars or command posts degrades the network.
- **For the players (2026-12-28):** what they do should matter: a radar that sees them brings fighters up, flying low or round it
  doesn't; SAMs light up late, so SEAD has something to wait for. The abstract scrambles (campaign/air_war.py) stay for what's out of DCS.

## 24. Diverts (BMS)

Airborne flights get new tasks when something important comes up: a SAM site that just showed
itself, troops in contact needing CAS, a moving convoy, an intercept (item 23).

**Built 2026-12-28** (`campaign/diverts.py`, [server](server.md#diverts)), confirmed in DCS the same day (asking, accepting, giving back, an AI flight's new route): troops in contact, supply columns, and
enemy fighters going for a flight with no cover. AI flights get a new route, in DCS or in the engine; players are
asked, in text and the F10 radio menu. Not yet: a SAM site that shows itself (with item 23), SEAD or STRIKE flights, a
divert to another airfield, a new cartridge (the server can't push one in the air).

## 25. Mobile SAMs that move

Mobile systems (SA-6, SA-8, SA-11, SA-15 and similar) relocate after firing, after being
detected, or on a schedule, so an old intel picture goes stale and SEAD needs fresh information.

## 26. Editing the flight plan and loadout (BMS)

Before takeoff, players edit their flight's waypoints, times and weapons in the overview UI.
Loadouts are limited by the base's stocks (item 9). The cartridge and briefing are built from the
edited plan, and the DCS slot gets the chosen loadout where DCS allows it.

## 27. Building your own package (BMS)

Players put together a package themselves (e.g. strike + escort + SEAD) from available
squadrons, with AI filling the flights players don't take. The planner checks it against what's
available and fits it into the ATO.

## 28. Battle damage assessment (BMS: recon)

A strike's result is unknown to its side until someone checks: a recon flight, a player flying
over, ground reports. Until then the target shows as "struck, result unknown". The planner
schedules recon and re-strikes targets that are still working. Part of what each side knows
(item 10).

**Design (2026-12-07): beliefs instead of the truth.** Until now both sides knew everything at
once: the planner read real SAM sites, runway damage and formation strength, and never wasted a
sortie on a dead target. Now each side keeps what it believes about the enemy targets it has
struck (campaign/intel.py, ``Intel``, an Engine system, saved): the first part of item 10, without
detection in general (enemy positions stay known, as now).

- **A struck target is "struck, result unknown"** from the strike on, until it's assessed. The
  side believes what it last saw (before the strike). Kinds: SAM sites (launchers, radars, can it
  fire), airbases (runway, aircraft on the ground), formations (strength).
- **Assessments:** a RECON flight over it, reported **when it's back** (it lands: the film comes
  home), exact as of the overflight; ground contact (our formations within 8 nm), rough
  ("about 25"); a SAM that fires is alive (at once).
- **Claims:** a strike flight reports what it thinks it hit when it's back: rough and biased
  high (pilots overclaim). A claim isn't an assessment. A flight that doesn't come back reports
  nothing.
- **Recon is planned:** a RECON task per struck target worth checking, one flight routed round
  the air defence like the others, scored from the target's worth. A target isn't re-struck till
  it's assessed; with no recon there in ``BDA_BLIND_H`` the side re-strikes blind. Players can't
  fly recon yet (item 56) or assess their own strikes (item 57).
- **Beliefs drive the threat rings:** the planner's routing and the war map draw the air defence
  the side believes in. A SAM believed destroyed that isn't will shoot (and so give itself away).
- **Ageing:** a belief goes ``INTEL_CATCHUP_H`` after its last strike or look: general intel
  catches up (a stand-in until item 10).
- **What players see:** INTEL traffic (item 52): claims as ROUTINE WING ("Colt 4 back: claims
  hits on ..."), BDA as PRIORITY INTEL (the traffic log). The war map marks struck targets
  ("struck 14:20L, result unknown", or the last BDA and its age) and draws a site believed
  destroyed dashed; the kneeboard's target page gets the last BDA.
- **God view:** ``[server] god_view`` (off by default) shows players the true state on the war
  map instead of their side's beliefs (testing, or a server that wants it).

Steps:
1. **Done (2026-12-08):** campaign/intel.py ``Intel`` (an Engine system and in the offline
   war): a belief per side and struck target (``seen``: what the side last knew; ``strikes``
   since its last look: unknown), recorded by the air war out of DCS (``_hit``, SEAD, DEAD, a
   bomb on an airbase: before its damage) and DCS ``kill`` events (``fl:`` killing ``gu:``: one
   strike per flight, its kills adding up). Claims when the flight lands (truth times 0.8 to 1.8;
   a strike that killed nothing claims hits 30% of the time; a flight lost says nothing) go to the
   players' side as ROUTINE WING ("Colt 4 back: claims 6 vehicles destroyed at ... BDA
   pending"). Assessments: ground contact (8 nm, to the nearest 5) and a SAM that shoots at the
   side's flight; ``looked`` is the recon's (step 2). Beliefs go 12 h after the last strike or
   look. Nothing reads them yet: the offline war is the same war with it as without (72 h of
   Southern Syria, checked).
2. **Done (2026-12-08):** the planner on beliefs (campaign/planner.py): ``enemy_sites`` (the
   SAM sites the side believes can fire: the threat rings, DEAD, SEAD, CAP stations), bases
   struck by what was last seen of them, and a struck target (``Intel.held``) not struck again
   for ``BDA_BLIND_H`` (10 h) unless assessed. ``recon_tasks``: a RECON package per unknown target
   (score SAM 7, airbase 6, formation 5; SEAD on a site it looks at, as DEAD's; escort if enemy
   fighters), by squadrons with the RECON role (Southern Syria: the Vipers and Hornets with their
   pods, red's Su-24s); not for players yet (item 56). Its RECON waypoint (out of DCS:
   ``AirWar.on_waypoint``) takes the film (``Intel.overflown``), reported when it lands, as of
   the overflight; lost, nothing. BDA from recon and from a site firing goes to the side's
   players as PRIORITY INTEL ("BDA Shayrat: runway open, 7 aircraft on the ground (recon, Pontiac
   3)"); ground contact only updates the belief (it's the battle, every CAS pass). In DCS, a
   RECON flight is a "Reconnaissance" group, weapons hold; its overflight isn't read there yet
   (step 4).

   **Measured** (Southern Syria, 120 h, seeds 1-3, against the planner that knows everything):
   the all-knowing planner wasted almost nothing (0-1 strikes on dead targets), so BDA can't save
   sorties: it costs them, as it should. With ``BDA_BLIND_H`` 6 h half the targets were re-struck
   blind before the film was back (strike to BDA: median 6-10 h) and blue killed 64 vehicles from
   the air on average against 83; at 10 h, 80 against 83, re-strikes within 6 h 14-20 against
   34-40, 21-25 RECON sorties (one lost in 360 h), 0-1 strikes on dead targets, the ground war's
   outcome the same (objectives held within two). Strike to BDA is mostly the planning horizon (a
   slot is planned up to 3 h ahead) and the flight home. ``INTEL_CATCHUP_H`` (12 h) and the
   claims' noise left as they were (the claims are only news so far).
3. **Done (2026-12-08):** what players see (campaign/warmap.py, kneeboard.py; docs/server.md,
   "What blue struck"). The war map draws the enemy's struck SAM sites, airbases and formations
   as the side believes them: a "?" on the label while the result is unknown ("Struck 14:20 (Colt
   4): result unknown" in the details), then the last BDA and its age ("BDA 15:40, 2 h old
   (recon): ..."); a site believed unable to fire keeps its icon with a grey dotted ring and is no
   threat on routes or kneeboards (so is a site whose radar we model, known to be down: before,
   it was drawn as a threat); one believed working is a threat though it may be dead; a formation
   struck out of contact is drawn where it is at its last known strength, grey once believed
   destroyed. A flight's details and its kneeboard's target page add its package target's BDA.
   ``[server] god_view`` (off): the truth on the map and kneeboards, "GOD VIEW" on the panel, the
   beliefs in the details ("Blue believes: ..."), and the whole enemy (every formation, air
   defence site, flight in the air and squadron, exactly); ``god_view_toggle`` (off): a God view button on
   the war map (client script 34) switches it per player (by ucid; a flight's kneeboards show the
   truth if any of its players has it on). INTEL traffic was step 2. Checked on Southern
   Syria offline (20, 30, 44 h): 250-330 objects, about 85 ms to build, as before.
4. **Built (2026-12-08), DCS check to come:** in DCS. A RECON flight there takes its film when
   telemetry has it within ``wp_reached_m`` (9 km) of its RECON waypoint, which is never skipped
   (as attacks): ``AirSpawner.on_passed`` -> ``AirWar.on_dcs_waypoint`` -> ``Intel.overflown``;
   the BDA when it lands, as offline. DCS kills were already strikes, and claims when the flight
   lands; a loss reported before its kill (``unit_killed`` first) is put back when the side's
   "before" is measured. The mission bridge sends ``shot`` (a ground unit firing a missile at an
   aircraft, one per unit per 10 s): a campaign SAM site shooting at a campaign flight is alive
   (``Intel.fired``), as offline. Not done: a runway bombed in DCS isn't a strike (DCS has no
   runway damage the campaign reads), nor a hit that doesn't kill.
   **The DCS run:** a strike in DCS -> "?" on the map and the claim on landing ("Colt 4 back:
   claims ..."); a RECON flight over it in DCS (log: ``INTEL blue: <callsign> over <target> (BDA
   when it's back)``) -> it lands -> PRIORITY INTEL BDA in the Traffic tab, the map's "?" gone; a
   struck SAM site that shoots at a flight -> "fired on our aircraft: working". Needs a save whose
   squadrons have the RECON role (a new one).
5. **Backlog (asked for 2026-12-09): urgent recon when a decision waits on it.** Today a RECON
   task scores 6-7 and loses out to CAP and CAS whenever jets are short: in the first DCS
   campaign (day 1, Vipers all out) the first recon was planned about 8 h after its strike, and
   Al-Dumayr's belief went (12 h) without one. Keep that as the default: a result nobody needs
   can wait. But when further action depends on the outcome, plan an urgent recon, scored with
   the task it unblocks. For example:
   - a package's way in crosses the ring of a SAM site struck with the result unknown (its route
     or its SEAD hangs on whether the site still fires);
   - a re-strike or DEAD on the target is wanted but ``held`` (``BDA_BLIND_H``);
   - an offensive's next objective, or a CAS/BAI task, is behind a struck formation or site;
   - a struck airbase whose aircraft would be the next strike's threat.
   The planner would note these as it scores its tasks (the task that's held or blocked by an
   unknown result) and raise the RECON task for that target to the blocked task's score. To
   measure: strike to BDA for the targets that mattered, against today's 6-10 h, with the
   ground war's outcome the same.

## 29. Target imagery (BMS: recon)

Recon results become pictures or descriptions in the briefing (item 16): target layout, defences,
damage. To find out: whether images can be made automatically (e.g. map renders with the target
marked) or only descriptions.

## 30. CSAR

Downed pilots, AI or player, are on the ground at their ejection point. They can be rescued by a
CSAR mission (helicopter, with escort) or captured by nearby enemy ground units over time.
Outcomes feed the pilot roster (item 11).

**For the players (2026-12-28):** a player who ejects is somebody on the ground, not only a respawn: where they came down is marked for
their flight, a rescue is launched if it can get there, others can cover it (a divert, item 24, could ask them), and the news and their
pilot record say how it ended. A first version needn't be flyable: AI helicopters only (item 31 is the rest).

## 31. Helicopters

Transport, air assault (moving troops to objectives), attack helicopters at the front, CSAR
(item 30), and moving supplies by helicopter (item 9, using DCS cargo where possible). Planned
on the ATO like other flights, with players able to fly them.

## 32. Naval war beyond carriers

Surface groups and ports as campaign units: ships that move, anti-ship strikes, naval SAMs as
threats, ports as supply points (item 9). Carriers are item 13.

## 33. Electronic warfare

Stand-off jamming and escort jammers in packages, against the enemy's radars. DCS models
jamming only partly, so first find out what's possible in DCS; the engine side could still
reduce detection ranges in the air picture (item 23) while jammers are present.

## 34. Squadron life (BMS)

- Players join a squadron and appear on its roster.
- AI pilots gain skill over a campaign (DCS skill levels from experience); new replacements are
  green.
- Logbook per pilot (sorties, hours, kills, losses), ranks and awards. Players' pilot records (16) are the start of it.
- AI wingmen with names, who are the same people from one flight to the next, gain experience and can be lost.

## 35. Campaign news (BMS)

Daily headlines and intel summaries from the campaign's events log: "Red armour massing near X",
"Bridge at Y destroyed", "Airbase Z captured". Shown in the overview UI and as messages at
mission start.

## 36. AWACS calls (dropped 2026-12-07; SkyEye instead, item 72)

**Dropped from the plan (2026-12-07).** Was: threat and picture calls from the side's air picture (item 23): bullseye and BRAA to nearby
threats, "picture" on request through the F10 menu. As text messages first; optionally spoken
radio through SRS text-to-speech for players who use SRS.

## 37. Scenario editor (BMS: Tactical Engagement editor)

Build and edit scenarios (item 1) in a UI instead of by hand: place units and bases on the map,
set sides, doctrine, goals and starting time. Writes the scenario file.

## 38. Difficulty settings

Per campaign: AI skill, how much intel players get (fog of war strictness), how forgiving losses
are (pilot deaths, replacements), and each side's relative strength.

## 39. Kneeboard pages per flight (needed)

**Built (2026-11-30, first DCS run is Run 56):** campaign/kneeboard.py. Each committed flight's
session mission carries its pages, in `KNEEBOARD/<type>/IMAGES` (every jet of the type has them;
file names start with the flight's callsign, the pages only carry their title), in this order:
**package** (the mission's weather: clouds, visibility, temperature, QNH, winds at the surface,
6,500 and 26,000 ft; the flight's expected departure runway, the end most into the surface wind,
with its head and cross wind; the flight's payload per jet, counted from its pylons (campaign/payloads.py stores(), names from
data/stores.json: tools/extract_stores.py, with DCS's own names from lua/devtools/stores_probe.lua;
the stock loadouts' names can be wrong, "AGM-88C*2" for four), and each flight of the package: aircraft, take-off and
base, IP, target or station, and egress times, and its target, so pilots see where and when they
meet), **map** (campaign/kneeboard_map.py: the route and the package's other flights' on a plain
map of the area: sea, lakes, rivers, borders, roads, enemy ground and the front, towns, airbases,
air defence rings near the routes; legs flights share are dashed in each one's colour), **route**
(take-off, each steerpoint: what it is, magnetic bearing/nm from the last, altitude (an attack's
is the ground's elevation, asked of DCS when the mission is built), time, lat/long, and remarks:
where it is from the nearest town or airbase, lakes, rivers, the sea, borders crossed, the front,
landmarks), **target and threats** (target, coordinates, elevation, time on target, the enemy air
defence along the route as the war map knows it: long range first, grouped by place; and enemy
air: the enemy's fighters planned or flying near the route while the flight is on it, and the
fighter squadrons, by type and base, within 150 nm that could come up), and **airfields**
(departure, landing, nearest friendly divert: elevation, runways, tower UHF/VHF, TACAN/VOR, ILS,
read from the terrain's `radio.lua` and `beacons.lua` by campaign/navaids.py). `python3 -m tools.kneeboard_preview` draws them from
the save without DCS (build/kneeboards/). Not yet: target pictures (item 50), comms (no
frequencies are planned yet: support and package frequencies come with item 14), live updates
during the mission (would need the opt-in client script writing Saved Games/DCS/Kneeboard, Run
12), and pages for flights that aren't committed (only committed flights are in the session
mission). Two committed flights of one type share the folder: their pages are told apart by file
name and take-off time only.

Players need their flight's details in the cockpit, and not every module can load a `.dtc`
cartridge (only the Hornet is known to work so far). The engine generates kneeboard images per
flight:

- route card (waypoints with bearings, distances, altitudes and times; nm, ft, magnetic),
- comms card (package, support, tanker and AWACS frequencies, TACAN),
- threats and target page (known SAMs and their ranges, target description, imagery from item
  29 when available),
- airfield page for takeoff, landing and divert bases.

Players get them like cartridges: download from the overview UI (item 3) or the engine's folder
and put them in their Saved Games kneeboard folder (`Saved Games/DCS/Kneeboard/`, per aircraft
or shared). Kneeboard images embedded in the .miz are fixed when the mission starts, so they
can only carry session-wide pages (e.g. a theater overview from the .miz rebuild, item 12).

Run 12 (P5): DCS collects the folder's pages when a cockpit is created, so a new page shows on
the next spawn; but a page already on the kneeboard **updates live** when its file is
overwritten. So a fixed set of campaign pages (flight, target, threats, package) that already
exist in the folder could follow the war during the mission, if something on the player's PC
rewrites them: an opt-in helper that fetches them from the engine, or a fresh download.
Goes with briefings (item 16) and is needed as soon as players pick real flights (item 2).

## 40. Deeper abstract combat

P7 showed the fight model in `campaign/combat.py` is believable but simple ([combat](combat.md)).
Deepen it once the playable campaign runs on it:

- **Settings:** move the type tables and constants (power, toughness, SAM chances, CAS rates)
  into scenario settings, and give `tools/combat_tables.py` a way to check a scenario's values.
- **Ground:** defenders in a town break later (2:1 at even quality wins 91% now; the 3:1 rule
  says about 50%); damaged vs destroyed vehicles (the war sim's repairs, made part of the model);
  artillery counter-battery; infantry that matters in towns; rivers and bridges as obstacles
  (P6 found the bridges); night and weather.
- **A much deeper ground fight (asked for after Run 23).** Today one hour is: total firepower x
  0.022 = hits, spread evenly over every enemy vehicle and soldier, and one roll each against
  its toughness. To replace that with a simulation that has real structure:
  - **Weapons against targets:** what each type can kill and at what range (a rifleman can't
    hurt an M1, an RPG can at 300 m, a tank gun at 3 km, an ATGM at 4 km). Fire goes to the
    targets a weapon is good against, not spread evenly.
  - **Phases and range:** approach under artillery, a long-range firefight, the assault, and
    house-to-house fighting in a town, each with its own weapons and losses.
  - **Position and terrain:** where the defenders are (the edge posts, the strongpoints),
    line of sight, cover by terrain type, attacking from more than one side, flanking.
  - **Detection and surprise:** who sees whom first; ambushes; recon; smoke; night and weather.
  - **Units as more than a sum:** damaged and destroyed vehicles, crews bailing out, suppression,
    ammunition running out, command and cohesion, retreat under fire and pursuit.
  - **Support:** artillery fire missions with counter-battery, engineers and mines, air defence
    covering the fight, CAS and players' strikes in the same model.
  - **Still to keep:** results that are reproducible from the seed; fast enough to run a week of
    war in seconds; values checked against history and DCS (the 3:1 rule, `tools/combat_tables.py`);
    and DCS losses for anything spawned, so the two agree when a player arrives mid-fight.
- **Air:** missiles and fuel limit a fight; escorts screen strikers; GCI for the side without
  AWACS; a flight that is jumped jettisons and aborts; helicopters (item 31).
- **Air defence:** SAM sites as formations that can be hit by strikes, not only SEAD; radar
  repairs that use supply; MANPADS with ground units.
- **Balance:** blue air losses run 0.5-1.2% per sortie (1973 rather than 1991). Decide what the
  game wants, maybe per difficulty (item 38).
- Not in this item: the ground commander that keeps a front line and secures its rear (item 8),
  red's air commander keeping its air force back (item 2/20), replacements (item 9).

## 41. Briefing room in DCS

The idea (not settled yet): players join the server, look at the war on a map inside DCS, pick a
flight there, and end up in its aircraft. Maybe even walk out to the jet. Overlaps items 2
(choosing a flight), 3 (overview) and 4 (overview inside DCS). Proof P19 finds out how much works.

What DCS offers (checked in the 2.9 install, 2026-11-19):
- **Getting to the jet, decided after P19 (2026-11-19):** three ways, all viable, offered side by
  side:
  1. **Drive with Combined Arms** (players who own it): drive a vehicle to the flight's parked jet;
     the server follows it and moves the player into the jet's slot. Proven in Run 14h.
  2. **Walk, with the opt-in client script:** eject from a ready-room jet and walk; the client
     script reports the player's position (the server can't see it otherwise). Not built yet.
  3. **A unit the engine moves:** no mods; a soldier or vehicle stands in for the player and the
     engine moves it on their commands.
  `-join` (teleport into the jet) stays for anyone who just wants to fly.
- **Walking:** three ways to try, roughest last.
  - **As the pilot after ejecting.** An ejected pilot can walk in first person, and on the ground
    that may be as simple as leaving a parked jet (LCtrl+E three times). The player would start in
    a "ready room" jet at the briefing area, climb out, and walk to the jet of the flight they want.
    Unknowns: does the server see the walking pilot's position (other players reportedly don't see
    it move), and does a player who walked up to a parked jet get moved into it?
    **Runs 14d to 14f:** in a parked Hornet, LCtrl+E ×3 fires the ejection seat; after the
    parachute landing the player walks in first person. But the walk is local to their PC: the
    server's pilot object walks its own fixed straight line, so the server can't tell where the
    player is. Only the player's own DCS knows (e.g. the client script reading the camera position
    and reporting it over RPC). A walking player can be moved back into a jet (spectators, slot,
    `-enter`).
  - **Runs 14g/14h, Combined Arms: works.** A vehicle the player drives is a mission unit, so the
    server follows it and `getPlayerName()` names the driver; driving an armed Humvee to a parked
    Hornet moved the player straight from the Combined Arms slot into the jet's slot, and the
    client script spawned them. Needs the Combined Arms module and blue Combined Arms slots.
  - **Run 14i, Combined Arms infantry:** of ten soldier types, only `Soldier stinger` can be
    occupied (the rest: "wrong vehicle type"). The server follows it as it walks, but the player
    is stuck looking down the Stinger's sight (F1/F2 don't change it), so it's not usable for walking.
    Combined Arms means driving.
  - **A unit the engine moves.** A soldier or vehicle stands in for the player, moved by the engine
    from F10 menu or chat commands ("walk to Hornet 2"), watched from outside. Janky, but needs
    nothing.
  - **Driving with Combined Arms,** for players who own it: they control a soldier or vehicle
    themselves.
- **No-mod route:**
  - **Spectators** can open the F10 map. In PvE every player is blue, so the campaign's
    drawings can go to everyone.
  - **Chat** reaches the server Hooks (`onPlayerTrySendChat`) from spectators, so `-flights` and
    `-join 2` could work with nothing installed. The server answers with `net.send_chat_to`.
  - **Server-side join:** the slot dialog spawns a dynamic-slot aircraft with
    `DCS.create_client_aircraft(spawn)`. The spawn data has the type, base, fuel, pylons, livery,
    hot or cold, and an `isInAir` flag the dialog always sets to false. If the server can call it
    for another player, a flight pick could put that player straight into the flight's jet with
    the planned loadout and fuel. `isInAir` might even allow joining a flight in the air (P2's
    open question). `net.force_player_slot` moves a player into a fixed slot.
- **Opt-in client script** (a Hooks file on the player's PC, like SRS or the Scratchpad mod;
  nothing in the DCS install changes):
  - **A real in-game window.** DCS's own UI toolkit (dxgui: windows, lists, buttons, hotkeys) is
    available to Hooks scripts and isn't Chromium, so it may work on Linux where the browser
    didn't. DCS even has a map widget (`NewMapView`, used by the slot screen), possibly reusable
    for a war map.
  - **Data both ways with no network setup:** DCS ships an `RPC` module that its own multi-crew
    Hooks use to call functions between the server's GUI and a client's
    (`RPC.sendEvent(player_id, method, ...)`).
  - **One-click join:** the script could call `create_client_aircraft` itself, exactly as the
    slot dialog does, with the flight's loadout.

**A basis for the room itself: VNAO Ready Room.** The user picked this (2026-11-19) as a strong
starting point for the actual briefing room, since it already does much of what we want. Read from
the v0.181 download (readme and Lua only; nothing run):
- **What it is:** a squadron ready room by VNAO Simulations (Particleman), v0.18 from June 2020.
  It's a flyable aircraft mod (`Saved Games\DCS\Mods\aircraft`), built as a helicopter with its own
  small flight model DLL (`bin/VNAO_RR.dll`, closed source). It's a 25-seat multicrew aircraft
  (`crew_size = 25`, roles "seat 01"...), so pilots slot into its seats like any multicrew jet.
  It's placed in the mission like a helicopter, on land or on a carrier, for red or blue.
- **What it does:** VR, TrackIR and 2D; seat 1 runs the slideshow and a dimmable light, and has
  the comms menu (audio, mission triggers). Ambient sound, squadron liveries for posters and
  chairs, and the number keys move you between seats.
- **How the slides work:** 20 fixed images, `DROP_SLIDES_HERE/VNAORR_slide_01..20.tga`, drawn on
  the screen by the cockpit scripts. Only the slide *number* is shared in multiplayer (an
  animation argument, 399, which seat 1 steps). So **every player shows their own local copy** of
  the images: the server can't send pictures. A campaign briefing (war map, the flight's route and
  loadout) would need the images on each player's PC before they look, e.g. written there by the
  opt-in client script, and DCS may only load them when the cockpit loads.
- **Fits with what Run 14 found:** the room is a real slot, so pilots sit in a 3D room instead of
  on the spectator F10 map, and the engine could move them on to their flight's mission-built
  Client slot with `net.force_player_slot`.
- **To check before building on it:**
  - ~~Does it still load in DCS 2.9 (its plugin version string says 0.16; built for 2.5)?~~ **Yes
    (2026-12-24):** v0.181 works in the user's DCS, under Proton, in a mission made in the editor.
    It goes in `Saved Games/DCS/Mods/aircraft/VNAO_Ready_Room` (its readme's place, the root of
    Saved Games, is wrong for this zip), and is placed as a helicopter, "Takeoff from ground". Keys: 1 the
    podium, the other number keys the seats, Left/Right the slides, L the lights.
  - Every player needs the mod installed, and so does the dedicated server (it's an aircraft
    type). So it's opt-in, and the spectator F10 map stays as the no-mod fallback.
  - ~~Does `force_player_slot` move a pilot from a ready-room seat straight into a flight's slot,
    or only from spectators?~~ **Yes, straight there (2026-12-24, the room probe, as the host):**
    room to a hot Hornet in 8 s and back in 1 s, no clicks, not by way of spectators. Not checked:
    a player who joins from another PC.
  - **Changing seats (cleared up 2026-12-26):** it works in single player only. The user's own test mission was single player
    (Tacview's file names say `Host` for hosted ones); hosted, the number keys and `LoSetCommand` do nothing. DCS's
    `multislot.lua` sends everyone in an aircraft without a pilot in seat 1 to spectators, which fits the loss below. Making
    seat 1 face the screen with the view settings failed twice: its azimuth turns the room as well. Forcing a real chair (seat 6)
    failed too: DCS had the player in slot `1_6`, then out within the second, also with the desk's role "airboss" (which
    `multislot.lua` lets through; the slot list has the seats' display names, so it may not have seen it). So the first
    seat is now a front-row chair, and the room's 3D model is turned round to match. To be checked in DCS.
  - **It topples (2026-12-26):** Tacview shows the room on the ground at 700 m but turning 0.7 degrees a second in every
    mission, the user's too: 44 degrees nose up and 77 of roll after 80 s, and the inside is drawn 120 m behind it. The flight
    model has no landing gear. Changed to a huge moment of inertia and an inside 40 m behind: **it stands level, on the ground
    (2026-12-26, Tacview and the user's screenshot).**
  - **The earlier note:** the user has left seat 1 for other seats with the room staying fine. The one time
    the *server* moved the only player from seat 1 to seat 2 (`force_player_slot`, slot `4` to `4_2`,
    2026-12-24) the room was destroyed (`pilot dead`, `crash`) and they landed in spectators. So don't move
    pilots between seats from the server; it doesn't show that a room dies whenever seat 1 empties. Not
    checked: others staying in the room when the server moves seat 1's pilot to a jet; a jet from another seat.
  - ~~Does DCS reload the `.tga` files for each mission, or only when it starts?~~ **For each
    mission (2026-12-24):** two slides swapped between two flights of the same mission, in one DCS
    run (checked in `dcs.log`), showed up swapped. So new briefing images need no DCS restart.
  - ~~Do changed slides also show within one mission?~~ **No (2026-12-24):** neither while seated
    nor after going to the jet and back. The pictures are fixed for the mission once the room has
    been shown. But see the next point.
  - **A picture whose name DCS hasn't loaded yet does show, mid-mission (2026-12-24, `-names`):**
    with a changed `slide_page.lua` that takes a number from a file, three visits in one mission
    showed three fresh pictures. The files must exist when DCS starts (placeholders, overwritten
    later): a file made during the mission is `texture ... not found`. Pictures written after the
    mission had loaded, 2 s before entering the room, showed. So the screen can have the war as it
    is at each visit, from a pool of numbered files, one used up per update until the next mission.
  - ~~Can it change while seated, and without changing the mod?~~ **Yes (2026-12-25, `-live`):** DCS
    reads each slide when it's first shown, not ahead, then keeps it for the mission. A slide nobody
    has looked at yet can be overwritten, while seated or between visits, and shows when stepped to.
    So the unmodified mod's 20 slides are a pool of up to 20 pictures a mission, and no changed copy
    of the mod is needed. Two limits: the pilot has to press Right to see an update, and each visit
    starts at slide 1 again, which then shows its old picture. A script can step the
    slides (below). Not checked: getting the pictures to players on other PCs (the files are read from each
    player's own disk).
  - **A live screen without slides works (2026-12-25, `-screen`, hosted):** with a few lines added to two of
    the mod's scripts, the screen drew our map picture with text and symbols on it. Text, places and the number of
    symbols changed while seated (read from a local file within 0.25 s), and were up to date after a trip to
    the jet. No pool to use up, but it needs a changed copy of the mod. The symbol
    did move to its new place (the user), though they'd answered "no" to smoothly. The cockpit's Lua has `io`, `lfs` and
    `require`, so it might fetch data itself (LuaSocket; not tried).
  - **The fallback:** the server's Hooks can press the mod's "next slide" (device 2, command 10002): the slide number went
    from 1 to 3 by itself. The user's answer on whether the picture changed too was unclear. Host only so far.
  - The readme has no license. **Decided (2026-12-25):** we don't distribute the mod or a changed copy; its files
    stay out of the repository, our tools change the installed copy, and `README.md` credits it and lists the changes.
- **Links:** [the mod](https://www.digitalcombatsimulator.com/en/files/3310351),
  [the VR ready room thread](https://forum.dcs.world/topic/186044-vnao-vr-ready-room-mod).

## 42. Faster war while pilots pick a flight (BMS: time compression)

Like the BMS campaign UI: while the players on the server are looking at the war (the overview,
item 3/4/41) and choosing a flight, the war runs at a multiple of real time. Once a pilot
commits to a flight, it drops to real time. Asked for 2026-11-20.

- **Fast:** players are connected but nobody has committed (spectators, the war UI, the
  briefing room). The clock runs at `[server] pick_speed` (e.g. 10x; 1 turns it off). Flights
  move, takeoff times come up, the ATO turns over, so there is always something about to launch.
- **Real time:** from the moment anyone commits to a flight (picks it in the UI, item 2), before
  their jet spawns, so the bubble around them fills at real time. One war for everyone: one
  committed pilot slows it for all. It goes fast again when nobody is committed or flying
  (after a short hold, so it doesn't flap).
- **Fits D1:** the war still only moves while people are on the server. Nobody connected
  still pauses it.
- **Committing to a flight far in the future:** at 1x a pilot could wait an hour for takeoff.
  Either only offer flights taking off soon (BMS lists those and the pilot waits in the UI), or
  keep fast time until the committed flight's takeoff is a few minutes away, then drop to 1x.
- **Safe because of the bubbles:** before anyone commits, nothing is near a player, so every
  flight and formation is engine-only and nothing in DCS has to keep up. Until the abstract
  fights exist (item 8, "Air combat and fuel" below), fast time only moves flights and the
  clock.
- `WarClock` multiplies the model-time step, and its 120 s cap scales with it.
- **DCS time of day stays at 1x,** so the sun falls behind the campaign clock during a session.
  The next mission restart (item 12) catches it up. Show it in Status, and maybe cap the
  speed-up per session.
- **Show the speed** in Status and on the war map, and announce changes ("War at 10x" / "Viper 1
  committed: real time").

**Built as a button (2026-12-05, confirmed in DCS in Run 76):** asked for as "a button which speeds
up the simulation in the map" rather than automatic. Time buttons on the war map (1x-16x,
`[server] max_speed`); fast only while nothing of the war is in DCS (no bubble observer), back to
1x when someone is or Fly opens for a flight with players in it. DCS's sun catches up at the next
Commit (the session mission starts at the campaign's time: `Engine.ahead_s`). See
[server](server.md#fast-time). Not done: automatic fast time while nobody's committed (the
above, if the button isn't enough), and a cap per session.

## 43. Living airfields

Now part of item 44 (a living battlefield, every airbase near players); the player's own airfield first, in item 49.

An airfield that a human flight departs from or recovers to (including diverts, item 24) should
look in use while players are there: parked aircraft, ground crew and vehicles, fuel trucks, and
air defence. Not for AI flights: too much to spawn for nobody to see. Asked for 2026-11-23.

- Ideally the real assets: the squadrons based there (item 7's theater data, item 34) parked in
  their own spots, their losses showing as empty spots or wrecks (item 15), and the base's
  defences from the campaign state.
- Static objects where possible (cheap), live units only for what has to act (air defence).
- In DCS while a player is at or near the base (taking off, landing, or diverting there), gone
  when they've left. The parking that flights need stays free.

**Next part (asked for 2026-12-15):** at every airbase near players, either side: the works of a
base at war (a camp behind HESCO walls, guard towers, sandbagged positions, a fuel farm, an
ammunition dump, a fire station, a motor pool, soldiers; "not just a bunch of tarmac with some
planes parked on it"), ground crew round every base's parked jets, the fuel and ammunition stores
counting (destroyed: the base's stock and sortie rate), traffic in and out, and recon of
airfields (counting parked aircraft and wrecks).
- **Built and seen in DCS (2026-12-16):** campaign/airfield_works.py, the works and where they
  go (beside the taxiways, 250 m clear of the runway and 800 m past its ends, clear of the
  parking and the buildings; each kind its place; per campaign and base). Each work built from
  the pieces' measured sizes (the gallery); looked over one by one in a row in DCS (the ring of
  small sandbag stacks and most big sandbag shapes dropped: they didn't look right).
  `python3 -m tools.works_preview <airbase>` draws them without DCS; `python3 -m
  tools.works_mockup` lays them at the scenario's airbases in DCS (Next airbase), in a row, or
  a gallery of the types (measured).
- **In the campaign (2026-12-16), not yet seen there:** campaign/base_works.py, `[server]
  base_works` (on). Every airbase a side holds gets its works while a player is within
  `parked_nm`, the same bubble as the parked aircraft; they go once everyone is 10 nm beyond.
  One base at a time, nearest first, in the background. A base that changes hands gets its new
  owner's. Its buildings asked of DCS once, then cached (build/cache/airfield_buildings).
- **The stores count (2026-12-16), not yet seen in DCS:** the fuel farm's tanks or fuel pens
  and the ammunition dump's dumps or bunkers are the base's stores. One destroyed is its share
  gone, and the base's squadrons fly fewer sorties: x0.4 with no fuel, x0.16 with neither.
  The airfield's own fuel tanks and ammunition bunkers on DCS's map count too (asked
  2026-12-16): those within 800 m of its taxiways and runways, by their model names
  (`airfield_works.SCENERY_STOCK`, from Syria's names: checked in DCS at Khalkhalah). They come
  back whole in the next mission, so one destroyed before is blown up again before the base's
  works are laid (25 kg, then 75 kg: seen in DCS 2026-12-17), and DCS shows its own wreck, the
  mound of a bunker. A script can't spawn the map's models, and a DCS static in their place
  looked nothing like them. The blasts also hit what's near: stores destroyed by them don't count.
  Restocked over two days. Destroyed works stay wrecks, laid again as wrecks, until the base is
  restocked. Only the players' hits count: the AI's abstract airfield strikes still hit the
  runway and the parked aircraft only.
- **The rest (2026-12-17), not yet seen in DCS:**
  - *The stores in intel and on the war map:* an airbase's measure (campaign/intel.py) has its
    fuel and ammunition left when short, so recon and BDA report them ("fuel stores 60% gone")
    in their messages. The war map leaves the stores out (the user: not worth showing,
    2026-12-17), except in god view ("Stores left", the truth). A player's hit on a base's
    works or stores is a strike on it for their side (struck, result unknown, until recon).
  - *The AI's abstract airfield strikes hit the stores too* (``air_war.STRIKE_STORES``, about 5%
    of each per aircraft). The works show as many of their stock wrecked as the stores are
    short, picked by the base, whatever destroyed them; a player's hit is its share on top.
  - *The garrison in the works:* each work has posts (``airfield_works.Post``): the gun pits and
    the stores a gun's, the motor pool and the camps' gates an armoured car's, the camps, towers
    and pits soldiers'. The base's garrison (campaign/ground_war.py: 40 soldiers, 4 armoured
    cars and its air defence) stands on them
    (``GroundUnit.posts``); a loss leaves its post empty. Big bases post all the guns and
    vehicles and 32 of the soldiers, small ones about half; the rest keep their ring 1.5 km out.
    A garrison already in DCS is put back on its posts (``GroundSpawner.respawn``).
    `python3 -m tools.works_mockup` spawns it on its posts (on the player's side).
  - *Ground crew at every base:* round the parked aircraft of every base within ``[server]
    crew_nm`` (10) of a player, the same crew by each airframe's state; gone 5 nm further off.
  - *Each airbase's air defence its own* (asked 2026-12-17; new campaigns: a saved one keeps its
    garrisons): ``ground_war.airbase_ad``, by the campaign's seed and the base. Red 4-9 of one to
    three kinds: ZU-23s (open, closed, on a Ural), the ZSU-23-4, the ZSU-57-2, the S-60, and a
    pair of Strela-1s or Strela-10s at most; blue 2-6: Vulcan, Avenger, Gepard, Chaparral,
    Bofors, M45 Quadmount (blue had none before). The first kind is always a gun.
- **Still to see:** the stores and blow-up in a campaign mission, item 64 (the garrison and
  traffic in seen 2026-12-17). Players flying recon is item 56.

## 44. A living battlefield

Asked for 2026-11-24 after Run 21: Southern Syria in DCS is air defence and parked armour, which
doesn't feel like a real war. Everything near players should look lived in: aircraft on the
ramps and in the shelters, support vehicles, depots with stock, camps. Item 43 (living airfields
for human flights) becomes one part of this.

What shows comes from the campaign state, so it is also worth hitting: a target that counts.

- **Airbases** (every airbase in the bubble, either side): each squadron's aircraft that aren't
  flying, as statics on the base's parking (hardened shelters first, then the ramp). Ground crew
  near them: fuel trucks, power carts, tugs, a tower and crew vehicles, fuel and ammunition
  stores. A static aircraft destroyed costs its squadron that aircraft; a fuel or ammunition
  store destroyed costs the base stock (item 9). Parking that flights need stays free. Red bases
  become worth striking (OCA) before the planner exists.
- **Army sites and formations:** a camp with each formation: tents or barracks, a command post,
  supply trucks, fuel bladders, ammunition crates and parked support vehicles (repair, medical,
  radio). Kept small, mostly statics, at clear spots (siting). Destroying the supplies costs the
  formation supply (item 8's abstract fights use it).
- **Depots, fuel depots, factories, ports:** stock you can see: crate stacks, containers, fuel
  tanks, trucks at the gates, sized by the stock (item 9). Destroying them costs that stock.
- **Movement:** supply convoys on the roads between depots and the front, and aircraft taking
  off and landing at busy bases. These are the ground war and supply (items 8, 9) and the
  planner (item 2): this item only makes what they move visible.
- **Cost:** statics are cheap compared with live units. Their own cap and bubble (as for
  formations), live units only for what has to act (air defence, convoys). Dressing spawns
  after the formations that can shoot, so it never crowds them out of the vehicle cap.

**Built (2026-12-17; not yet seen in DCS):** the rest of it, after the airbases (items 43, 53, 64).
- **Formation camps** (campaign/camps.py, `[server] field_camps`): behind each manoeuvre
  formation and SAM battery standing in DCS near a player, its stock its supply.
- **Depots** (campaign/depots.py, `[server] depot_yards`): each army depot's yard near players.
  Depots matter to the war now: their stock (`ObjectiveState.stores["supply"]`) feeds the
  formations round them (the best source by stock and distance), strikes destroy some of it
  (AI ones out of DCS too), it restocks in about two days, the planner strikes the enemy's
  depots that feed its formations (`Planner.depot_tasks`), and intel tracks what's believed
  ("stock 20%").
- **Supply columns** (campaign/ground_war.py `_convoys`, `[server] supply_convoys`): supply by
  road to formations more than 10 km from their source, every 6 h; in DCS near players; trucks
  lost are supply lost; the AI strikes those still on the road at the time on target.
- Seen offline (72-96 h of Southern Syria): the war goes much as before; about 50 columns, most
  delivered; one depot struck by the AI in 96 h. **The planner rarely gets to STRIKE at all
  after day 1** (blue's sortie budget goes to CAP, escort, BAI and SEAD; its F-15Es sit idle):
  older than this item, and it keeps depot strikes rare.
- Factories, fuel depots and refineries: what they do is built since (item 15, campaign/industry.py).
- Not done: ports; convoys from ports or factories to depots; the planner planning road interdiction (armed
  reconnaissance along a supply road) rather than a column it has to catch.

## 45. Routes that avoid the air defence (asked for after Run 27)

**Built (2026-12-01):** campaign/routing.py: the enemy's SAM sites as rings (range, pk); a route's
exposure is the share of each ring flown through times its pk. Routes are the cheapest way on a
5 km grid where inside a ring costs 1 + 400 x pk per metre, straightened into a few turn points.
The planner (campaign/planner.py) routes every package so (item 46), screens tasks by the routed
way in, not the straight line, and doesn't fly a package with no way in clear enough
(``ROUTE_MAX``). Southern Syria, the first strike on Al Dumayr: straight there and back crossed
SAM cover worth 0.47 (about half an aircraft); routed, 0.035. Not yet: terrain masking, SHORAD
and AAA along the way, and only known sites (item 10: all are known today).

The planner flies every flight in straight lines: base, a climb point, the IP, the target, an
egress point and home (`Planner._flight` in `campaign/planner.py`). Run 27's war map showed what
that means: a STRIKE and its SEAD from Ramat David to a target north-east of Damascus went
straight through the whole Damascus air defence (SA-2s, SA-3s, SA-6s, an SA-11, SHORAD), both ways,
past a dozen sites the SEAD flight wasn't tasked against. No pilot would fly it, and it's an
insane mission to plan. Today the planner only scores a target by the SAMs near it and along the
straight line (`Planner.risk`), and picks one site for the SEAD to hit.

Needed:
- **Route around known threats.** Plan each leg as a path (A* on a grid, or around the threat
  rings as obstacles) that costs exposure to the air defence the side knows of (war map: what
  blue knows), not distance alone: around the rings where it can, through the thinnest part
  where it must, with a sensible detour limit (fuel). Ingress and egress on different paths.
- **Altitude by threat.** Low under the long range SAMs' radar where the terrain allows, high
  over the short range air defence and guns; the waypoints carry the altitude.
- **SEAD and escort along the route.** SEAD tasked against the sites the route can't avoid, timed
  to arrive first; the risk score (`Planner.risk`) taken along the planned path.
- **Say no.** A target behind an IADS the side can't suppress isn't worth the package: skip it,
  or plan the DEAD that opens the way first (BMS does this with its target priorities).
- **The air war follows.** Flights outside DCS lose aircraft by the route's exposure
  (`campaign/air_war.py`), so a good route matters even when nobody flies it.
- The war map already shows the route, its times and every site along it when a flight is
  selected, so the difference will be easy to see.

## 46. Packages that fly together: escort, CAP and a rendezvous (asked for after Run 27)

**Built in part (2026-12-01):** a package's flights meet at a rendezvous (RV, tagged on the
kneeboard and in the jet) 40 km back from the IP, clear of the rings (and, since item 55, on our
side of the front), and fly one way from there:
RV, IP (whichever of 8 round the target has the least exposed way in), the target, an egress point,
back to the RV; each flight's way between its base and the RV is its own, round the rings, from
the squadron best for the job whose way there is clear and whose whole sortie is within twice its
type's combat radius (catalog.COMBAT_RADIUS_NM; a closer, lesser squadron only when the best can't
make it; the cheapest way first among equals). SEAD goes after the sites covering that way
in or the target. **Holds and the push (2026-12-28, campaign/push.py):** they're there 5 minutes early, circle, and push at
set times; the package waits up to 10 minutes for a late flight ([planner](planner.md), section 3). To be seen in DCS. Not yet:
TARCAP/BARCAP cover; giving up a package that lost its SEAD before the push. The abstract air war counts an escort only when it's close by (`air_war.ENGAGE_M`).

A package today is a main flight plus SEAD (if its route crosses a known SAM) and an escort (if
red fighters can reach it), each flying its own straight route from its own base, timed only to
the TOT (SEAD 2 minutes early). Needed:

- **Escort or CAP for every package that needs it.** Assign air cover by the threat to the whole
  route, not only whether fighters can reach the target: an escort that flies with the strikers
  (same route, same times), or a TARCAP/BARCAP that holds a station over the target or across the
  enemy's fighter bases' approach for the package's time in the area. Use a CAP already in the air
  when one covers it. Say no to the package (or wait) when no cover is available.
- **A rendezvous before the push.** When it helps (flights from different bases, or SEAD and
  escort that must lead the strikers in), the package meets at a rendezvous point on its side of
  the front, at a set time and altitude, and pushes from there together: each flight's route goes
  base → rendezvous (with a hold if early) → push point → its task. The rendezvous and push times
  are in each flight's plan, on the war map (selected flight: its waypoint times), in the
  `.dtc`/kneeboard, and in DCS (AI flights hold there until the push time).
- **Timing from the push:** SEAD ahead of the strikers by a set lead, the escort with them, CAP
  on station before the first arrives and until the last leaves.
- **Abstract air war:** an escorted package fares better against interceptors only when the
  escort is really with it (same place and time), so the air war uses the routes.
- Goes with routes that avoid the air defence (item 45): the rendezvous is where the planned
  route through the threats starts.

## 47. Taxi briefing during the ride to the jet (asked for after Run 33)

**Built (2026-12-01, Run 57): a kneeboard page.** campaign/taxi_brief.py plans it at commit: the
runway in use (the end most into the mission's surface wind, its number from its direction on the
ground; DCS's taxiway file's segment type names say which segments are runways,
campaign/taxinet.py), each jet's taxi route to it along the taxiways, and the hold short point. The
kneeboard's second page (after the package) draws it: the runway, take-off time, taxi length and
wind; the airfield with the routes, the hold short bar, the take-off arrow and each jet numbered
by seat; and under it who's in each seat. The kneeboard is shared by every
jet of the type, so it names seats rather than marking "you". Tried first and dropped: a picture
in the mission shown during the ride (clients don't unpack the .miz's `l10n` folder, so it never
showed), then the war map's window during the ride (it worked, full screen and then small, but
the user preferred the kneeboard and nothing over the drive). `python3 -m tools.taxi_preview`
draws the page from the last ride without DCS. Not yet: the take-off order and times per element,
the departure, frequencies, and the AI wingmen's taxi following it.

While the Humvee drives a flight to its jets (item 2, "Getting to the jet"), the pilots have a
minute or two with nothing to do. Use it for a **taxi briefing** they can look at during the ride
and again in the cockpit:

- **Contents:** the flight's parking spots, the taxi route from them to the runway in use (DCS's
  taxiway network, campaign/taxinet.py, the same routing the ride uses), the runway and its
  heading, the hold short point, and the take-off order and time for each element. Then the
  departure: first waypoint, climb, and frequencies (tower, the package's), in nm, ft and
  magnetic headings.
- **A picture:** the airfield diagram with the taxi route drawn on it, the flight's spots marked,
  and the runway end. Built from the taxiway file and the scenery footprints (campaign/ride.py,
  campaign/model_boxes.py).
- **Where players see it during the ride:** a page in the client script's native map window
  (item 4, P21), opened by itself when the ride starts (the map is kept closed for the ride today),
  or a smaller panel over the view so the ride stays visible. Closable and reopenable with the map
  hotkey.
- **And in the cockpit:** the same page as a kneeboard page for the flight (item 39).
- To decide: which runway is in use (wind from the mission's weather), and whether the AI
  wingmen's take-off order follows the briefing.

## 48. Waiting players count as at their jets (asked for after Run 45; after the ride works)

**Built (2026-11-29, first DCS run is Run 47):** `Rides.waiting_players` adds each such player to
the telemetry's players at their jet's spot, as the ghosts are (`Rides.inject`, from
`Engine.on_telemetry`), so the ground and air bubbles both see them; the status doesn't. Only with
the ride on (`ride_to_jet`: the jets' spots come from the session mission). Browsing players
(no seat) don't count. The log says `RIDE waiting at their jets, for the bubbles: <jets>` when it
changes.

While a player waits for their ride (a blue spectator with a seat in a committed flight, Fly not
yet open) or rides in the Humvee, they aren't in a unit, so the bubble doesn't see them: its
observers come only from the telemetry of players' units (`observer_from_telemetry`,
campaign/spawner.py). The ground war round their airfield (friendly air defence and garrison, any
enemy near the base) only spawns when they're in the jet, in front of them.

- Count each such player as an observer at their own jet's spot (the flight's Client group
  position, `Rides.jets`), stationary, from the moment the session mission with their flight
  loads until they're in the jet (then their unit's telemetry takes over) or the flight goes to
  the AI.
- So the base's surroundings are already in DCS during the briefing and the ride, and nothing
  pops in as the player gets in.
- To decide: whether players merely browsing flights (no seat) count too (probably not), and
  whether a waiting player's observer should use a smaller radius than a flying one.

## 49. The player's airfield, busy around the ride (asked for after Run 49)

**Done (2026-11-30, Runs 50-55):** the squadron's parked line, ground crew round the jets
(campaign/ground_crew.py, campaign/dressing.py), AI flights held on the ramp before take-off
(campaign/air_bubble.py), and armed stand-ins (campaign/rides.py). Details under each part below.

Item 44's airbase part, done first and in more detail where players are: the airfield a human
flight rides out to and starts from (item 2, "Getting to the jet"). In DCS from the session
mission's load (with the stand-ins) until the flight has taken off; the parking that flights need
stays free.

- **The rest of the squadron:** its aircraft that aren't flying, as statics on the base's
  parking near the flight (shelters first, then the ramp), so the player rides past their own
  squadron. From the campaign state, so losses show as empty spots (item 44: a static destroyed
  costs the squadron that aircraft).
  **Built (2026-11-29, first DCS run is Run 50):** campaign/dressing.py. When the session mission
  loads, each committed flight's squadron parks its aircraft on the base (ready, turning round, damaged), less the
  committed flights' own jets, as statics `st:<squadron>#<n>`, at most `[server]
  squadron_statics` (12): shelters within 1 km of the jets first, then the nearest spots, never
  the jets' own. Kept in step every tick: an AI flight of the squadron starting on the ramp takes
  its parked aircraft's spots (their statics go just before it spawns, `Engine.takeoff_for`), other
  flights get the free spots first and a dressing spot only when short; aircraft home are parked
  again. A static destroyed costs the squadron the aircraft (ready first) and its wreck keeps the
  spot. They stay for the whole mission, not only until take-off (cheap, and the line is still
  there on recovery). Only with the ride on (it needs `Rides.jets`).
- **Other flights getting ready:** AI flights from the same base whose takeoff is near (say within
  the ride plus the player's start-up, ~20 min) in DCS early, on their spots with engines running
  ("From Parking Area Hot"), holding until their takeoff time, so the ramp is alive as the Humvee
  drives by. Needs the air bubble to spawn them before their takeoff and hold them (a start
  delay, or uncontrolled until their time); their parking stays theirs.
  **Built (2026-11-30, first DCS run is Run 54), uncontrolled rather than hot** (the user's call:
  DCS can't hold a hot AI group on its spot, it taxis at once, Run 25; an uncontrolled one is a
  real jet with its weapons on, Run 50): a flight due off within `[bubble] air_early_s` (11 min)
  from a base with a player within `air_early_nm` (5; waiting players count) goes into DCS early,
  parked cold and uncontrolled on its squadron's spots, with a "ready" crew round each jet, and
  is told to start `air_start_lead_s` (600; Run 54) before its take-off. Held flights come after due and
  airborne ones for `max_flights`. The taxi watchdog counts from the start.
- **The stand-in with the player's loadout:** the jet the Humvee drives up to shows the weapons
  the player will find in it. To prove (a small probe): DCS's static aircraft take no payload, as
  far as known. If not, the stand-in is an uncontrolled AI aircraft of the type with the seat's
  payload and livery (`uncontrolled = true`, engines off), removed as the player gets in, as the
  static is today (`Rides.stand_in`, `getting_in`). Check that its spot is then free for the
  Client slot, and what it costs. **Built (2026-11-30, first DCS run is Run 55):** `[server] armed_stand_ins`
  (on): each seat's stand-in is an uncontrolled AI jet of the type with the flight's loadout on
  the seat's own spot (the .miz parking, from the `client_groups` query), despawned as the player
  gets in (the AI seats' with the first player), a static if DCS won't make it. **Probe built (2026-11-29, Run 50):** a standalone Hooks script,
  lua/devtools/item49_probe.lua (`probe49` in chat; deleted once item 49 was done): a static with the jet's payload, and its
  stand-in as an uncontrolled AI jet on its spot, removed as the engine takes the stand-in down.
- **Ground crew round the jets starting up:** statics by the stand-ins and the flights getting
  ready: crew figures, a fuel truck, a power cart or tug, weapon trolleys and racks, chocks or
  ladders if DCS has them. To find out: which static types DCS offers for this (a probe that
  lists the static and cargo types, as `tools/extract_payloads.py` lists payloads) and which
  look right at a jet. **Probe built (Run 50):** a gallery of 47 candidate types from the install
  (Massun92 asset pack ground power, tugs, bomb lifts, ladders; carrier tugs and deck crew; fuel and
  fire trucks; soldiers), numbered on the F10 map. **Run 50's results:** 43 of 47 made; not the
  SD-10 trolley and not the carrier deck crew (so soldiers stand in for crew); a static aircraft
  shows no weapons, but an uncontrolled AI jet does (its payload loaded: gun, AIM-9X, AGM-88C,
  AIM-120C). **Sets chosen (campaign/ground_crew.py):** "before start", "arming", "fuelling",
  "parked" and a small "shelter" set, mixed per jet (weighted pick, mirrored, optional items,
  jitter), spaced by DCS's boxes so they clear the jet and its neighbours. Seen in a mockup
  first: `python3 -m tools.crew_mockup` (Runs 51, 52: shelters kept to the shelter set, off its
  walls). **Built in the campaign (2026-11-29; confirmed in Run 53):** campaign/dressing.py
  with `[server] ground_crew`: the flight's jets get a "ready" set, ~60% of the parked line a
  "parked" set, nothing in a lane ahead of any nose (the ride's stops and the taxi-out); a seat's
  crew goes as its jet moves, the flight's once it's gone. Placed round each jet's footprint, clear of its taxi-out path
  (campaign/ride.py's footprints and taxiways), and removed as it starts to taxi.
- **Order and cost:** statics are cheap; the live AI flights count against the air bubble's
  flight cap. All of it after the waiting players' bubble (item 48), so it's there before the
  ride starts.

## 50. Target pictures on the kneeboard (asked for after the kneeboard previews)

The kneeboard's target page (item 39) has the target's name, coordinates and elevation, but no
picture of it. A pilot finding a target by eye wants to see it: the buildings or vehicles from
above and from the attack heading, with the aim points marked. Goes with target imagery (item 29).
To find out:

- **Where the pictures come from:** DCS can't render offline. Options: a camera in a running
  mission (a server-side pass that points the camera at each planned target and saves a
  screenshot, e.g. at the war map's mission or a dedicated recon mission), the F10 map's satellite
  view, or a top-down drawing from the terrain's scene objects (building footprints, as
  campaign/ground_crew.py reads shelters) and the campaign's ground units.
- **When:** pictures taken ahead of the flight (the target is planned well before take-off), and
  for moving targets (a ground formation) only where it was last seen.
- **What's marked:** the aim points, north, the attack heading and a scale.

**Proof P17, Run 77 (2026-12-17): DCS's own graphics work two ways** (`tools.target_photo_probe`,
lua/devtools/photo_probe.lua):
- **The war map's satellite view** zoomed on the target, our drawing over it: sharp well past
  0.25 nm, our footprints in the right places, no new client code. The imagery is the editor's,
  plainer than the 3D scene, and shows no units (we draw them).
- **Photos from a DCS that renders** (the host's): the free camera placed with
  `LoSetCameraPosition` holds, `LoSetCommand(iCommandScreenShot)` saves the picture, and with the
  camera known and the field of view 80° (after `iCommandViewAngleDefault`) the vehicles, run-in,
  north and scale drawn by projection sit on the real ones. Still to do: hide the status bar and
  chat, a narrower view for the run-in (zoom), screenshots without the multiplayer announcement
  (a single-player "darkroom" mission), and the time of day and weather at the time on target.

**Built and seen in DCS (Run 78, 2026-12-17):** the darkroom after a commit (campaign/darkroom.py,
client script 37, `[server] darkroom`). Committing a strike, BAI, SEAD or DEAD flight builds the
session mission, then loads a darkroom mission on the host's DCS (the target's vehicles placed as
the spawner will, at the time on target with its weather, labels off, no campaign bridge), takes an
overhead and a run-in picture, draws on them and adds a TARGET PHOTOS kneeboard page, then loads the
session mission; about 30 s on a commit. The host's slot screen goes by itself (the script moves it to
spectators). After Run 78: the run-in picture has one ring round the target, the numbers only overhead (18 had
piled up), and the commit's message goes before the darkroom loads. A target the side only believes is there (item 10) is photographed
where it really is, as the target page places it.

## 51. DEAD apart from SEAD (asked for 2026-12-01)

Today one mission, SEAD, does both jobs:
- **Package support:** a strike's SEAD pair goes 2 minutes ahead of it to the SAM site covering the
  target or the way there (campaign/planner.py).
- **Hunting:** standalone "SEAD" tasks go after the most dangerous sites near the front.

Both are resolved the same way (campaign/air_war.py `_sead`): the package is covered for
`SUPPRESS_S`, with a chance to take out one radar. DCS's task table already maps a "DEAD" mission
to DCS's SEAD task (campaign/flight_spawn.py), but nothing plans one. Separate them:

- **SEAD** (suppression): with a package, timed to its strike. It keeps the SAMs' heads down while
  the package passes: radars shut down or engaged, HARMs at whatever lights up. Success is the
  package getting through. Kills are a bonus.
- **DEAD** (destruction): its own package, against a known site (its position from what the side
  knows, item 10). The site is the target: bombs or missiles on the launchers and radars, usually
  with its own SEAD and escort. Success is the site destroyed, or out of action for days, like other
  lasting damage (item 15).
- **Planner:** the front's dangerous sites get DEAD tasks, not SEAD ones. A strike's package keeps
  its SEAD. A site too dangerous to get past (today: no package without SEAD) is a reason to plan
  its DEAD first and the strike after (item 45's "plan the DEAD that opens the way first").
- **Loadouts and squadrons:** SEAD wants anti-radiation missiles (HARM, ALARM, Kh-58/Kh-31P); DEAD
  wants guided bombs or standoff weapons (and a targeting pod). Pick loadouts by mission, and which
  squadrons can do each (`combat.atype(...).sead` is used for both now).
- **Abstract air war:** separate resolution. SEAD gives suppression plus a small chance at a radar;
  DEAD gives the chance to destroy launchers and radars, exposed to the site and its SHORAD while
  it attacks.
- **In DCS:** SEAD flights get DCS's SEAD task with HARMs; DEAD flights a ground attack task on the
  site's units. Both are shown so on the war map, the kneeboard and the package page.

**Built (2026-12-04, first DCS run is Run 75):**
- Planner: no standalone SEAD. Up to 2 DEAD packages an hour (``DEAD_PER_SLOT``): sites that
  stopped a package first (``Planner.blocked``: too dangerous without SEAD, over ``MAX_RISK``, or
  no way in; scored one above what they stopped), then the front's most dangerous. A DEAD package
  has its own SEAD on its site (whose ring then doesn't count against its way in) and an escort.
- Squadrons: DEAD flies from STRIKE squadrons whose type has ``AirType.dead`` > 0 (F-15E best,
  F-16C, F/A-18C, A-10C, Su-24, Su-17); SEAD from SEAD squadrons with ``sead`` > 0, with
  anti-radiation missiles. DEAD loads per type (planner ``DEAD_LOADOUT``, researched 2026-12-04):
  F-16C 2 AGM-154A JSOW; F/A-18C 4 AGM-154A; F-15E 4 GBU-12 and 3 CBU-103; A-10C Mavericks and
  cluster bombs; Su-24M 2 Kh-29L and 2 KAB-500L; Su-17M4 Kh-29L and Kh-25ML. DCS has no stock load
  like these for the F-16C, F/A-18C, F-15E and Su-24M, so data/custom_payloads.json makes them from stock ones,
  changing only pylons to stores the type's station lists allow there (tests/test_payloads.py).
- Abstract air war: ``_dead``: the site's and its guards' SHORAD first, then ``combat.dead_kills``
  destroys launchers and radars (lasting until replaced). SEAD unchanged.
- DCS: a DEAD waypoint is EngageTargetsInZone (Air Defence, 3 km) with group task Ground Attack;
  the war map and kneeboard show DEAD flights' site as their target.
- campaign.war over 72 h of Southern Syria: the same sorties as before for two days (standalone
  SEAD rarely won the budget either), then two DEAD packages on day 3 after an SA-11 stopped a
  BAI; one put an SA-6 out of action.

**Later:** "out of action for days" as lasting damage (item 15) rather than until replaced, and
what each side knows of a site's position (item 10).

**Built: pre-planned targets for the JSOWs (asked for 2026-12-05; DCS check in Run 75).** No
mission can preload a Hornet's PP missions in DCS 2.9.31, as far as the install shows: the
mission editor's per-unit `dataCartridge` has a `PP` group, but no code in the install fills it and
no shipped mission uses it (the Hornet guide's "may be pre-programmed in the Mission Editor" seems
to mean it); the cartridge's GPS WYPT partition (200 points) only transfers to the jet's
waypoints 0-59 (HSI DATA>GPS), not to a weapon; and DCS's own JSOW/JDAM lessons (23-25) have the
pilot type them in on the UFC. So the session mission carries what it can, and the pilot types
the rest from a kneeboard page:
- A **GPS WEAPONS** page, after the target page, for a player Hornet carrying JSOWs or JDAMs
  (payloads `gps_stations`): each station's PP1 as the UFC takes it (`N32 41 53.36`,
  `E36 24 09.11`: degrees, minutes, seconds and hundredths, no leading zero on longitude) with
  its elevation in feet (asked of DCS like the TGT's). A DEAD or SEAD flight's go one to each of
  the site's radars and launchers, where they stand in DCS (ground_spawn: its sited spots), the
  radar first, and the wingman carries on down the list where lead stops (an SA-6 pair: radar
  and 4 launchers, then radar and 3 launchers again). Any other attack's all go to its target.
- TOO as the quick way: WPDSG on the TGT waypoint (the session mission's route has it on the
  site at ground level), all JSOWs on the site's middle.
- **Later:** if ED makes `dataCartridge.PP` (or a DTC weapons partition) work, the session mission
  fills it from the same aim points and the page becomes a check. The Viper's JSOWs (stations 3
  and 7) take a steerpoint as their target instead: its own page when someone flies one.

## 52. Campaign messages out of the chat (asked for 2026-12-01)

The campaign tells players what's going on in DCS's chat (the Hooks' ``chat_to``), where it scrolls
away, mixes with what players say, and covers part of the view during the ride. What goes there now:

- **The ride, for everyone in it:** waiting for pilots to embark, ferrying N pilots (the stops, the
  distance, about how long), en route to the next jet, at a jet (waiting for its pilot to get out,
  or dropping off the AI pilot), all dropped off (campaign/rides.py ``announce``).
- **The ride, to one player:** "To Colt 4-1 by Humvee: front passenger seat...", when the ride comes
  ("Your ride to ... comes at 08:00"), and what went wrong (no jet in this mission, someone else in
  it, DCS didn't move you in: pick blue first).
- **Joining and committing** (the war map's buttons): "You're Colt 4-1: SEAD, take-off 08:03...",
  "Committing Colt 4...", "Commit failed: ..." (campaign/session.py, campaign/warmap.py).
- **The war map's own hints:** "War map ready: Ctrl+Shift+F8 shows or hides it".
- **Campaign news to everyone** (``MSG Campaign``: a flight committed, the mission restarting in 15 s,
  the order of battle).

Wanted: each where it belongs, with the chat only as the fallback for players without the client
script, and for what's said between players.

- **During the ride:** a small strip on screen from the client script (a dxgui window, as the war
  map's), out of the way of the view: the next stop and who's for it, about how long, who's aboard.
  It updates in place instead of adding lines, and goes when you're in the jet.
- **On the war map:** the result of a button where the button is (Join, Commit, Fly: its label and
  a line under it), and a short list of recent events in the panel (flights committed, rides
  coming, the mission about to restart, with the time). The hints in the panel, not the chat.
- **Things that need doing now:** a short notice on screen for a few seconds, e.g. "The mission
  restarts in 15 s" or "DCS didn't move you in: pick blue first".
- **In the cockpit:** what's worth keeping goes on the kneeboard (the flight's pages already do),
  not the chat.
- **Settings:** a server option to still copy all of it to the chat, for servers whose players
  don't use the client script.

**Design (2026-12-07): message traffic.** Every message is traffic from someone in the world, with
a military precedence that says where it goes (campaign/messages.py):

| Precedence | Means | With the client script |
|---|---|---|
| FLASH | do something now | a notice on screen for a few seconds |
| IMMEDIATE | about you, happening now | updated in place: the ride strip, a war map button's result line |
| PRIORITY | your flight or package | the war map's traffic log, starred until the map is opened (the MSG light: dropped 2026-12-08) |
| ROUTINE | the war | the war map's traffic log |

Each has a station, who's talking: OPS (joins, commits, takeoff times, rides coming), CREW (the
ride's driver), INTEL (enemy news; later BDA, item 28), WING (campaign
news) and SERVER (outside the war: restarts, the war map's hints). A header reads like a signal,
``FLASH · OPS · 08:03L`` (local time, as the campaign gives times), then a line or two.

- **The look:** DCS's message font (PTM75F) on its dark translucent panels, with a bar in the
  precedence's colour (FLASH red, IMMEDIATE amber, PRIORITY cyan, ROUTINE grey).
- **Notices (FLASH):** top centre, at most two stacked, gone after about 6 s; no cursor, so the
  cockpit and the ride's camera keep the mouse. Clear of DCS's own messages (top right).
- **Ride strip (IMMEDIATE):** a thin strip bottom left during the ride, updated in place:
  ``CREW · Colt 4's ride → Colt 4-2 (Smith) 0.6 nm, ~1 min · aboard: Smith, Jones``; gone once
  you're in the jet.
- **MSG light:** a small annunciator in a corner, lit while there's unread PRIORITY traffic for
  you; opening the war map clears it. **Dropped (2026-12-08, client script 34):** unread traffic
  is starred in the war map's traffic log instead.
- **War map:** the NEWS block becomes TRAFFIC (newest first, precedence and time); Join, Commit
  and Fly get a result line under the button (red for a failure); the hints go in the panel.
- **Kneeboard:** the flight's pages stay as they are (they change only at a mission rebuild): the
  traffic log is the record in the cockpit.
- **Without the client script** (or an older one): what's for everyone or a side goes to DCS's
  own message area (``outText``, top right) as now; what's for one player to the chat, as now;
  both tagged with the station (``> OPS: ...``). DCS has no other way to reach one spectator.
  Broadcasts go to DCS's message area for everyone, script or not (it can't leave anyone out), so
  a FLASH for everyone is that, not a notice; per-player FLASH is the notice.
- **Setting:** ``[server] messages_to_chat`` also copies everything to the chat.

Steps:
1. **Done (2026-12-07):** campaign/messages.py, the ``Messenger`` (an Engine system): routes by
   precedence and the player's client script version (``MESSAGES_VERSION``, 33), keeps the traffic
   log (saved) and each pilot's unread count, falls back to the chat and DCS's message area;
   ``messages_to_chat``. Nothing posts through it yet.
2. **Done (2026-12-07):** client script version 33: ``campaignNotice`` (top centre, above the war
   map, two at most), ``campaignStrip`` (bottom left; gone on getting in a jet), ``campaignMsgLight``
   (top left, ``MSG n   Ctrl+Shift+F8``); all without a cursor. The war map's panel shows TRAFFIC
   (``Messenger.panel_lines``: ``* 08:03L OPS: ...``, ``*`` not seen yet) instead of NEWS, and a
   result line under Join and Commit/Fly from the spec's ``results`` (the selected flight's, or
   ``"*"``; red for a failure). The map coming on screen sends ``map_read`` (the light goes out);
   loading in lights it for traffic from before. War news (``Engine.news``) goes into the traffic
   as ROUTINE WING. Older scripts keep NEWS and the chat.
3. **Done (2026-12-07):** the call sites over to it:
   - **The ride:** its progress (waiting, ferrying, en route, at a jet) to its riders' strip,
     IMMEDIATE CREW (no longer a chat for everyone: the riders are who it's for), cleared at their
     jet and on getting into any jet; the boarding answer to the strip too; the camera's troubles
     FLASH CREW; "your ride comes at" PRIORITY OPS (logged, the light); no jet, someone else in it,
     DCS didn't move you in: FLASH OPS. The strip grows to three lines for the longer ones.
   - **The war map's buttons:** Join, Leave and Commit answer on the result line (IMMEDIATE OPS,
     keyed by the flight; red unless it worked); Fly's answer the strip (the ride took them) or a
     notice; a time button that can't: the result line (``*``). A commit that fails after the
     click (the build) puts its line there and refreshes the map. The "War map ready" hints:
     ROUTINE SERVER traffic, once (keyed), not the chat.
   - **For everyone:** the commit's "the mission restarts in 15 s" FLASH SERVER, the war's speed
     PRIORITY SERVER, a ride start mark's answer FLASH SERVER: DCS's message area, as before,
     tagged, and logged. ``Engine.say`` is left for the F10 Status page and the test scenarios'
     ``announce`` lines.
   - Older client scripts and none: the chat, tagged (``> OPS: ...``), as before.
   - **First DCS look (2026-12-07):** the strip at the bottom left cut off its second line (the
     font is wider than guessed). Asked for one place for all of it: the light, the strip and the
     notices are now one column at the top centre (``show_traffic``), each card as tall as its
     text wrapped (10 px a character, four lines at most). Also found: the map no longer opened
     on loading in. Not item 52: the save still had the flight's slots from the last session
     mission, so its hello said a ride was coming (``campaignRideSoon``); the campaign's own
     mission didn't have its jets, the flight went to the AI, and nothing lifted the hold. Now
     ``Rides.unhold`` sends ``campaignRideSoon(0)`` then, and the client opens the map it held back.
4. A DCS run: notices and the strip don't take the mouse in the cockpit or on the ride's camera;
   they show for the host of a server hosted from DCS; what they do in VR (if dxgui windows don't
   show there, VR falls back to DCS's message area).

## 53. Parked aircraft at every airfield (asked for 2026-12-03)

Today only the committed players' squadron is parked (campaign/dressing.py, item 49): every other
squadron's aircraft at home, including the AWACS and tankers (item 14), aren't anywhere in DCS.

- Park every squadron's aircraft at home, at every airfield near players (not only the players'
  base), as the players' squadron is now: one uncontrolled AI aircraft per airframe, its tail on
  it, on parking spots that fit it (E-3s and KC-135s need big ones), keeping its stand, with its
  crew by state. Further out, statics or nothing, to keep the object count down.
- Flights from those bases take their parked airframes' spots, as the players' squadron's do.
- Support flights depart from their base for real: while players are in the mission, an AWACS
  due off starts on the ramp in DCS wherever its base is (it'll be wanted in DCS anyway), a
  tanker when its base is within ``SUPPORT_SPAWN_M`` of a player (item 14).
- Watch the cost: object counts and the ride's camera (Run 65: with the support jets in, F7 never
  reached the Humvee).

**Built (2026-12-04, first DCS run is Run 74):**
- Every squadron with aircraft at home is parked at its airfield (uncontrolled AI aircraft, its
  tails, up to `squadron_statics`, on spots its type fits) while a player or one waiting at their
  jet is within `[server] parked_nm` (40) of it, and loads when one comes into range. Once
  everyone's 10 nm further off its aircraft go; the line's wrecks and stands are kept for when a
  player comes back. The players' own base never empties while their jets are there.
  campaign/dressing.py ``near``.
- Flights from those bases take their parked airframes' spots (the existing ``takeoff_for``).
- Due off, an AWACS starts on its ramp in DCS whenever a player's in, a tanker with one within
  ``SUPPORT_SPAWN_M`` of its base (campaign/air_bubble.py ``departs_in_dcs``). A flight DCS can't
  start (no parking it fits) takes off without DCS instead of retrying forever.
- Ground crew only at bases with the players' jets. Beyond `parked_nm`: nothing (not statics).

## 54. Flights that grow to fit their players (asked for 2026-12-03)

Every flight was a 2-ship: a third player had nowhere to go but another flight.

**Built (2026-12-03, first DCS run is Run 73):**
- Joining a full player flight that isn't committed adds a jet for the new player ("Join Colt 4 as
  Colt 4-3 (adds a jet)"), up to `[server] max_flight_size` (4), from its squadron's ready jets
  that no planned flight has (campaign/seats.py). Leaving gives back the empty jets at its end,
  down to the size it was planned at; a seat in the middle stays, the AI's. A grown flight that
  goes to the AI goes back to its planned size.
- The session mission, kneeboards, taxi page and Hornet cartridges were per seat already.
- The ride: one Humvee (three chairs) for up to three players' jets, stopping at all the
  flight's jets; with four, one per element (seats 1-2, 3-4), the second spawning 15 s after
  the first has left the start.

**Later:** late joiners (a player joining a committed flight: needs a rebuild and restart while
others may be riding or waiting), and a commit refused while anyone's riding or waiting for their
jets (a second flight's commit restarts the mission under them). Growing and the two Humvees need
three or four players in DCS: unit tests only so far.

**To test (deferred 2026-12-04):** Run 73 in [testing in DCS](testing-in-dcs.md) (the solo 4-ship
from build/saves/four_ship_test.json), then growing and the two Humvees with three or four players.
The save's builder script was lost with its scratchpad: write one in tools/ if the save goes stale.

## 56. Flyable recon (asked for 2026-12-07)

Players flying the RECON flights of item 28: e.g. the F-14 with the TARPS pod. To find out: what
DCS can tell the server (a TARPS photo, a pod's look direction, or only an overflight under some
height), which modules can carry a recon pod, and how the RECON task becomes a player flight
(the planner's player-preferred flights, item 2).

## 57. Players assess their own strikes (asked for 2026-12-07)

**Mostly built with the debriefs (2026-12-23, item 16):** the state a player reports is what the side believes. Whether
they really looked isn't checked.

A player flight's report on its own target counts as BDA (item 28), not only as a claim: they
looked at what they hit (a targeting pod, a pass over it) and say so. To find out: what shows
they looked (time near the target after their attack, under some height; the pod's look can't be
read), how the player reports it (the war map, the F10 menu, or on landing by itself), and how
exact it is (their DCS kills are exact; what about what they missed?). Delivered when they're
back, as recon (item 28).

## 58. Known threats in the jet (asked for 2026-12-09)

The enemy's air defence and the front on the jet's own displays at spawn, loaded by themselves
(no cartridge to import). DCS reads them only from the cartridge: the Hornet's SA page draws
``SA.MEZ_THRTS`` (40 rings) and ``SA.FAOR_FLOT`` (3 lines of 7 points); the cartridge's "mirror"
flag is the editor's "Do not upload tab data", not a way to take them from the mission. The
Viper's is ``THREAT_PTS`` (HSD). The session mission already loads each Hornet player's cartridge
by itself, so they go in that.

Steps:
1. **Done (2026-12-09), checked in DCS:** the Hornet (campaign/sa_page.py, dtc.py
   ``MezThreat``, session.py ``Session.sa_picture``): the side's believed air defence
   (``Picture.enemy_ad``) as MEZ rings, closest rings to the route first; the front near the
   route as the FLOT. Southern Syria, day 1: 40 rings and one 7-point line for each Hornet
   flight, about 85 ms. The cartridge also sets ``SA.Default_MEZ_THRTS_Level`` and
   ``SA.Default_FLOT_Line`` to 1: left out, the jet takes the template's NONE and the SA page
   shows neither (the first DCS try). With them, the rings and the front line show on the SA
   page as it comes up.
2. **Built (2026-12-09), untested in DCS:** the Viper (dtc.py ``viper_dtc``, sa_page.py
   ``viper``): the first 15 of the Hornet's threats (closest rings to the route first) as
   ``MPD.THREAT_PTS`` (steerpoints 56-70, THREAT_PTS_defs' type and number, our range in
   metres, ``elev`` 0 as the server doesn't know the ground there), and the front as
   ``MPD.GEO_LINES`` (steerpoints 31-55, each run its own L1..L3, up to 8 points each). Nothing
   else: ``mirror_NAV_PTS`` and ``mirror_DEST`` stay on ("Do not upload tab data"), so the
   steerpoints are the mission's. The format was read from F-16C_50_DTC.lua and the MPD/*.lua
   files only: no Viper cartridge has been loaded in DCS yet, and the Hornet needed two settings
   it didn't document (step 1). Unlike the Hornet's, the Viper's importer resets every partition
   to its default before taking the cartridge's, and takes ``MPD`` only if its ``terrain`` is the
   map's. **To check in DCS:** Commit a Viper flight; in the jet the HSD shows the threat rings
   (and steerpoints 56+ on the DED) and the front's lines; the DTC window (in the cockpit) lists
   them under MPD, THREAT PTS and GEO LINES; the steerpoints are still the flight's route and
   the radios the mission's. If the rings or lines don't show, first suspect: an HSD declutter
   or "show" setting the template leaves off, as on the Hornet.
3. Others with a cartridge (F-14, AH-64D, ...) as they're flown.

## 59. The opening plan ready at the start (asked for 2026-12-09)

**Done (2026-12-09), seen in DCS.** The start is where everything begins (nothing is airborne
at 0), but the side's leaders have planned the opening for a long time (campaign/planner.py,
support.py ``all_on_station``; docs/planner.md, "The opening"):

- **Planned at 0:** the planner's first call plans its first ``HORIZON_S`` from now, with no
  ``LEAD_S``: the first take-offs within minutes, on the war map and joinable from the start.
- **Support first, H-hour:** the AWACS and tankers take off at 0; the side's ``h_hour`` is when the
  last of them is on station, and no package reaches its target before it (CAPs aren't held:
  they go out ahead). Saved with the plan.
- **The opening strike:** the first hour flies ``OPENING_EXTRA_H`` more hours' sorties by
  posture (offensive 2, defensive 1, cautious 0); then the usual rhythm.
- **Not:** flights airborne at 0, a warm-up run, or the ground war moved before it starts.

Southern Syria, seed 1, at 0: blue's support up at T+0:01 (H-hour T+0:06; its tracks are close
to its bases), CAPs and the first strike off at T+0:06, strikes with SEAD and escort on Al-Dumayr
and Sayqal at T+0:31 and T+0:40, CAS at El Taebah at T+0:49; red two CAPs and its AWACS's escort.
Without the extra hours the first hour was CAPs only (blue's ~7 aircraft an hour), its first
strike at T+1:34. The 120 h war, seeds 1-3, against the old start: blue 6-12 more sorties, the
objectives held within 3, vehicles killed from the air noisy either way (86/69, 52/59, 48/75).
Seen in DCS: a new campaign's war map at 0 lists the opening's flights, Overlord and the
tankers first.

## 60. Balance Southern Syria (asked for 2026-12-13)

**Dropped 2026-12-27, by the user:** the war isn't tuned to need the players; they're a cog in it, not its main player. Kept for the numbers:

With the ground replacements and the 4:1 rule for worn formations
([ground war](ground-war.md)), the 30-day war with no players (seeds 1-12) goes to the coalition
every time, on days 7-12 (median 8): it takes Damascus with 172-208 of its 212 vehicles left,
Syria with 245-369 of its 605. Players would have little left to win. Before those two changes
it was 8 of 12 on days 9-21, and the other four stalled for good (a bug, not balance).

What to decide: how hard the war should be without players, and how much players should change
it (e.g. without them Syria holds out more often than not; with a few good sessions a week, the
coalition wins in two or three weeks). The levers, each one number in
`data/scenarios/southern_syria.toml` (a 12-seed check, `python3 -m campaign.war southern_syria
--hours 744 --quiet --seed N`, takes about 3 minutes):
- Syria's `vehicles_per_day` (6 now): rebuilding what the air war kills.
- The coalition's `vehicles_per_day` (6 now).
- `[victory.red] after_days` (30 now): a shorter war that players have to speed up.
- Deeper: Syria's air defence and air force, the ground combat tables, `ATTACK_ODDS` and
  `OVERWHELM_ODDS` (campaign/ground_war.py).

## 61. The campaign's base mission (asked for 2026-12-13)

Every mission the server builds starts from a base mission saved once per map in the Mission
Editor (`data/missions/campaign-base-<map>.miz`), not the old a2a.miz test mission. The rest comes
from the scenario and the campaign (docs/server.md, "The base mission").

**Done (phase 1, 2026-12-13):**
- The skeleton: one `Client template` Hornet group, which every built mission drops.
- Set on every build:
  - date and time from the scenario's `start` (June);
  - the weather;
  - the sides' countries and each airbase's coalition from the campaign's owners;
  - the bullseye and the briefing;
  - forced options: no labels, F10 map allies only;
  - a campaign marker.
- A new campaign (`--new`, or no save) builds its first mission at start-up, before DCS is up, to
  host. Connected to any mission that isn't its own, it replaces it.
- A campaign from a save replaces a mission that isn't its own too (2026-12-13). Test missions
  are marked for any campaign (`CAMPAIGN_ID = "any"`) and left alone.
- The bridge is in the .miz too (2026-12-13), for a server without the repo: the start trigger
  runs the repo's copy if it's there, the mission's otherwise.
- Per-type Client templates (2026-12-13): the base mission holds a Client group per type, with
  its radios and settings; a flight is cloned from its type's (a type with none: the first, its
  radios dropped).

**Seen in DCS (2026-12-13):** the date, weather, forced options, briefing and airbase sides. The embedded
bridge (2026-12-14, a probe mission with no repo path: the server connected). Per-type templates
checked offline on the real base mission (F-16C and F/A-18C templates; a Viper flight gets the
Viper's radios); not flown (no F-16C module here). The save replacing other missions
(2026-12-14: an old session mission without a marker was replaced by campaign-session-a.miz; the
first try had built over the file DCS was running, so the build now skips the loaded file, from the
Hooks' mission_load). The embedded bridge skipping itself when the repo's copy ran (dcs.log:
"bridge already loaded; skipping").

## 62. Comms plan (asked for 2026-12-15)

Each flight its own frequency (not used by any other aircraft, not in the same order every
campaign), each package one, each support track one; in the jets' radio presets and on the
kneeboard. docs/server.md, "Comms".

**Done (2026-12-15):**
- `campaign/comms.py`: blue's frequencies, UHF AM in 25 kHz steps, drawn from the campaign's id,
  none in use (other live flights and packages, support, red's support, guard, the map's towers);
  freed when the flight is done.
- Support tracks: the campaign's instead of the fixed 251/252/253, on their stations (their
  spawns' SetFrequency, the support page, the war map).
- The session mission: presets 1-6/7 (flight, package, AWACS, boom, basket, towers) in every UHF
  radio, named, the jets starting on the flight's.
- The kneeboard: a COMMS page; frequencies on the package page.
- Blue AI flights talk on their package's frequency; a jet's second UHF radio (Hornet, F-15E,
  A-10C II) has the package first, so it starts there (2026-12-15). Seen in DCS
  (2026-12-15); the kneeboard lists only the first radio's numbers.
- Checked offline on the real save and base mission: 38 frequencies, all different, 162 tower
  frequencies kept clear; a Hornet's two radios programmed.

**Seen in DCS (2026-12-15):** the presets in a Hornet (Pontiac 5), with its cartridge loaded:
the cartridge leaves the mission's presets alone. Not yet: the AWACS and tankers answering on
their new frequencies.

**Dropped (2026-12-15):** frequencies on the war map.

## 63. Each campaign its own start (asked for 2026-12-15)

Units always started in the same places and the war opened on the same targets. Asked: units
stage at one of a few places each at the start (not random); squadrons may share airfields; the
first targets differ where it makes sense, the goal and strategy staying. docs/scenarios.md,
"Each campaign its own".

**Done (2026-12-15):**
- `campaign/variety.py`, from the campaign's id (`CampaignState.seed`, set by the server for a new
  campaign and for an old save): `pick`, `sample`, `lean`.
- Scenario files: `at` and `base` may be lists; `[[deployments]]`. Southern Syria: the BCTs, the
  IDF brigade and the southern SA-6s stage at one of two or three places; every squadron but the
  A-50s at one of two or three bases (sharing as it falls: there was nothing against sharing
  before, two squadrons already shared Ramat David and three Muwaffaq Salti); four of Syria's
  battalions sent south.
- The planner's task scores and the ground commanders' choice of objective lean per campaign;
  the ground war, air war and planner roll their dice from the seed instead of 1.
- Checked offline: four seeds open with different first packages (DEAD on a different site or
  none, strikes on Al-Dumayr, An Nasiriyah, Sayqal or none, BAI on different battalions), and
  with the 3rd BCT at Et Turra the coalition also attacks Khirbet Ghazaleh on the first hour.

**Not yet:** seen in DCS (a new campaign: `--new`). Red's air defence round Damascus and its
military sites stay where the map puts them.

## 64. Living airfields in a campaign mission (asked for 2026-12-17)

Item 43 is seen in `tools.works_mockup` (2026-12-17); some of its campaign side is not yet seen
in DCS.

**Seen in a campaign mission (2026-12-17):** each base's air defence, varied, on its own posts
with the rest of the garrison; the bubble; AI traffic landing and taking off near players.

**Still to check** in a campaign mission:
- **Ground crew at other bases:** crew appear round the parked aircraft of a base when a player
  comes within `crew_nm` (10 nm), and go about 15 nm out.
- **Stores hit by players:** bombing fuel or ammunition counts as a strike for the player's
  side (struck, result unknown). After landing, the BDA message says "fuel stores N% gone".
  The war map leaves the stores out except in god view.
- **Stores hit by the AI:** after an AI strike on a base, its works show wrecks for the share
  that's short.
- **Blow-up:** a base whose stores are short when the works are laid shows the map's own
  wrecks. Neighbours killed by the blasts don't count as losses.

## 65. Targets that could be in one of several places (asked for 2026-12-17)

Some targets aren't at one known spot. In the Gulf War, SCUD launchers had several surveyed launch
sites (hides, pre-surveyed pads, culverts), and strike flights searched them to find where the
launchers were that day. The campaign should support this where it fits: the side knows a **set
of candidate sites**, and the target is at one of them (or moving between them).

- **What it applies to:** ballistic missile launchers (SCUD TELs) first. Also mobile SAMs (item
  25: relocated batteries with a few likely sites), headquarters and command posts, and perhaps
  supply dumps or reserves. A scenario or unit type says whether its targets are "known" or
  "one of several sites".
- **The truth and the belief:** the engine knows where the launcher is and moves it between its
  sites on its own schedule: after firing, after being seen, or at random. The enemy side holds
  a belief per site (likely, searched empty, seen there at a given time), which ages like the
  other beliefs (items 10, 28). A recent launch, a recon pass or a sighting by another flight
  makes a site more likely.
- **The planner:** for these targets it plans a search: a route through the likeliest sites, in
  order, with time on each. It might hand the sites to several flights, or tell a flight to
  divert onto the next site when the first is empty (item 24). Package size matches the target
  as now; the search adds fuel and time.
- **The players:** the kneeboard target page lists the candidate sites in order, with their
  coordinates, what's known about each and when it was last searched. Each site gets its own
  darkroom photo (item 29). The war map shows the set (one ring per site, the likeliest
  strongest). The flight's waypoints run through the sites.
- **Found and lost:** when a flight (AI or player) finds the launcher, the side's belief moves
  there and other flights are told, as PRIORITY INTEL. A site searched and found empty is marked
  "empty at HH:MM". Any SCUD launch shows where it came from, roughly.
- **AI flights:** in DCS they fly the search route. Outside DCS, the abstract model rolls for
  each site they pass.
- **Why it matters:** a launcher that isn't found keeps firing: SCUD launches at bases or cities
  in the scenario (damage, a hit to morale or victory points, item 19). That makes the hunt worth
  the sorties.

To find out:
- **What counts as "found":** a player hitting the launcher is exact (hit events). Seeing it
  without attacking isn't readable: time spent within some distance of the site, under some
  height? An F10 mark the player drops? Reports on landing (item 57)?
- **What DCS's launchers can do:** can a SCUD launcher in a spawned group fire at a point
  (`fireAtPoint`) reliably? What does the launch look like to players, and to the other side's
  sensors?
- **Hides:** can a launcher be hidden in DCS, under a bridge, in a building or under nets
  (statics)? Otherwise a site needs some cover so the search isn't trivial from altitude.

## 66. Better SRS integration (asked for 2026-12-28)

SRS (DCS-SimpleRadio Standalone) is the voice radio players run beside DCS: who hears whom depends on the frequency tuned in the jet. The
campaign does nothing for it today, but the comms plan (62) already gives every flight, package and support track
its own frequency, set as presets in the jets and listed on the kneeboard, which is what SRS players would tune.

Ideas, to be chosen from with the user when it's started:
- **Check first:** two players in SRS on the plan's presets hear each other, in each jet, with the right radio and modulation.
- **Setup:** SRS in the README's instructions, for the server operator and for players (Windows first); the server's
  address given to players when they join (SRS may be able to connect by itself: to be looked up).
- **Server side:** whether the campaign can hand SRS its frequency plan (named channels, a lobby frequency for the briefing room).
- **Who's on:** the briefing room or war map showing which players are connected to SRS and on what frequency, if SRS can export that.
- **The campaign's messages spoken** on the right frequency through SRS (text-to-speech), such as a divert's call. Optional, the
  text stays: AWACS voice calls were dropped by the user (2026-12), so ask before building any of this. The JTAC (67) would gain
  most from it. Worth asking again about AWACS picture calls then too: an escort or a CAP is quiet without them.

SRS stays optional: nobody should need it to play.

**Started (2026-12-29): GROUND talks a flight out to the runway,** by voice in the end, and players can answer. In order:
1. The routes: the ends at the runways, taxiway pieces read right, crossing runways told apart (`campaign/taxinet.py`, `taxi_brief.py`). Built.
2. GROUND as text and an F10 menu (`campaign/departures.py`, [server](server.md#out-to-the-runway)). Confirmed in DCS.
3. The SRS client (built, `campaign/srs/`), and what's in the listener (built, `campaign/srs/listener.py`), of the user's Burble (`../dcs-burble`, GPL-3 as this is), copied in: its Vosk with a short word list, about 40 ms a call.
4. A radio module: stations, their frequencies, a queue for each. GROUND on the airfield's tower frequency. Built (`campaign/radio.py`).
5. Speaking (Piper, live: the directions are never the same twice): heard in DCS. Listening (`campaign/calls.py`): built, to be tried in DCS. Then then the way home (70) on the radio too.

## 67. A JTAC for CAS (suggested 2026-12-28)

A CAS flight, or one diverted to troops in contact (24), is sent to a place and finds the enemy by itself. A controller with our troops
there would talk it on:
- **Check-in** in the radio menu (as a divert's): who they are, what they carry, how long they can stay.
- **A short nine-line:** the target and where it is (a grid for the A-10, latitude and longitude for the rest, with elevation, as a
  divert's), what marks it, where our own are, which way to leave. Say again; the next target when it's done.
- **The mark:** smoke, or a laser with the code the jet's bombs have; at night illumination or an IR pointer.
- **Cleared hot**, or an abort when our own are too close to it; then what was hit, as somebody there would see it.
- **Limits:** only where we have troops who can see the target, and they can be lost. Text first; voice through SRS (66) if wanted.

To find out: which of it the mission scripts can do in every jet (laser spots, codes, smoke are in the scripting API; DCS's own FAC tasks
are an alternative), and that the targets named are the vehicles DCS has there. What's said mustn't break item 57: players still
judge their own strikes, so decide what the JTAC may report.

**Asked for (the user, 2026-12-30): a JTAC on diverts,** after the one for CAS (the user, the same day), by voice over SRS, as OPS's (24, 66):
- **A frequency of their own,** given out like the flights' (`campaign/comms.py`), and a voice of their own.
- **The handoff is part of the divert:** once the flight accepts, OPS says whom to call and on what ("contact Axeman one one on two six five decimal five"), also in the
  text. The flight checks in with the JTAC there; OPS leaves the flight's frequency.
- **To settle:** which diverts get one (troops in contact have our own there to talk; a supply column has nobody near, unless a drone or a spotter), what happens if
  nobody checks in, and who's told when the tasking is given back or over.
- A jet's presets can't be changed in the air: the frequency is tuned by hand, or one's kept on a preset for JTACs from take-off.

## 68. A battle that reacts to the players (suggested 2026-12-28)

**Built (2026-12-28), to be seen in DCS:** `campaign/reactions.py`, and formations in DCS judged as they take losses ([ground war](ground-war.md)).
Left: a garrison still gives up on the hour and vanishes; voices (66); the JTAC (67).

Attacking a fight should be felt there, while the players are over it:
- vehicles under attack scatter, stop, or pop smoke, and shoot back;
- an attack that's been hit hard stalls or turns back while they watch, by the ground war's own rules (8), not a script;
- our troops say so: thanks, call for another pass, or that they're being overrun (the JTAC's radio, 67, if there's one).

## 69. When things go wrong in the air (suggested 2026-12-28)

A jet that's hurt or short of fuel is on its own today. OPS would offer help, through the diverts' texts and radio menu (24):
- the nearest friendly field that's usable (not cratered, long enough), with bearing, distance, runway, tower and navaids; or a tanker, if it fits the jet;
- asked for by the player in the menu, and offered when DCS shows damage or low fuel;
- fire trucks and an ambulance out by the runway when they land (the fire station's vehicles are there already, 43);
- the jet stays where it landed and comes home later, and the sortie counts as flown (campaign/basing.py ferries, 11, 16).

## 70. An ending on the ground (suggested 2026-12-28)

**Built (2026-12-28):** `campaign/arrivals.py`, [server](server.md#home-again); all of it seen working in DCS, the Humvee back to
the briefing room (`campaign/ride_home.py`) included. To be seen: the debrief window opening there (`tools/debrief_test.py`). Left: DCS's AI may take a stand that's been
given out; taxiway names (DCS's file has none that we read).

A flight just stops at shutdown. After landing: which stand to taxi to, given on the radio or marked; the ground crew there to meet the
jet (the crews exist, 49 and 64), and the squadron's other jets coming and going. Coming back to the briefing room for the debrief was
dropped by the user (41), then asked for after all (2026-12-28).

## 71. SEAD flights list the radars (asked for 2026-12-29)

A SEAD flight's target lists the site's radars, not its launchers: the radars are what it's there to shoot at. **Built 2026-12-30, to be seen in DCS:**

- **The briefing room's Your flight tab** (`_site` in campaign/room.py): each radar by name, the tracking radar first ("SA-2 tracking radar", "P-19 search radar"), then
  "Radar active" or "Radar down". An SA-8's and SA-11's launchers have their own: "Radar on each launcher". As with the launchers, only what the side believes; god view
  has the truth.
- **The kneeboard's GPS weapons page** (Hornet with JSOWs or JDAMs): a SEAD flight's go to the radars only.
- **DEAD,** whose target is the whole site, lists both: the radars, then roughly how many launchers (the user, 2026-12-30). Its GPS weapons page had both already.
- **As before:** the war map's site details, which aren't any one flight's.

## 72. SkyEye as our AWACS (asked for 2026-12-29)

**Built and confirmed in DCS 2026-12-30** (`campaign/skyeye.py`, [server](server.md#the-awacss-voice)): [SkyEye](https://github.com/dharmab/skyeye) v1.10.2, run while blue's AWACS is
on station and somebody's flying, on a Tacview stream of our own with only what that AWACS sees. Tried outside DCS with the real program and a real SRS server: it answers
in under a second on the graphics card, warns the player and not the AI, and says "faded" (fine with the user, 2026-12-29).

Found out:
- It must look at the feed less often than it's told: an aircraft seen twice in the same place has no speed, and it leaves out what's under 50 kt.
- `--threat-monitoring-requires-srs=false` warns nobody in v1.10.2, though its help says everybody. So players' callsigns are on its frequency as silent SRS clients.
- It needs neither External AWACS Mode nor a password, unless the SRS server has coalition security on (the user wants no password, 2026-12-30).

Left: terrain hides nothing (low flyers should be; put off by the user, 2026-12-30); running it on another PC than the server's.

First try in DCS (2026-12-30): SkyEye never started. An AWACS put in DCS near its own airfield was taken for one going home (`_track_route`, `campaign/air.py`), so none
was on station; that went for anything with an orbit. Fixed, and confirmed the same day. From the same test, for later:
- **DCS's own AWACS talked too,** on the same frequency. Now DCS's AI option "Silence" (7) is on for every AWACS of blue's in DCS while SkyEye runs, and off when it
  doesn't (`SkyEye._hush`). Confirmed in DCS 2026-12-30, with the datalink still there.
- **The channels in the jet (A-10C II) weren't the plan's frequencies** (channel 2, the AWACS's). The mission file had them right. One thing in it differed from
  what the Mission Editor writes: the ARC-210 had names for our 5 channels of 25, the ARC-164 had some and should have none. Now as the editor's (2026-12-30), for every
  jet; confirmed in DCS the same day.

## Minor improvements

Small additions that make the campaign easier to use; each can be done once the parts it
depends on exist.

### SAM sites on the map's own revetments

The map has real SAM sites: on Syria, for example, the SyADF 159th Regiment's ring of launcher
pads with berms. Today siting only avoids buildings, so a battery placed there stands next to
its pads rather than on them (Run 20). Find the pads (they aren't in the scenery survey:
probably part of the ground texture, so perhaps from an airfield-style layout or hand-entered
in the map edits) and put launchers on them and radars in the middle. The same goes for
revetments at airbases and army bases. Also: siting can't see trees (no scripting query) or
fences and walls (Run 21: an SA-13 overlapping a roadside fence), so a vehicle can end up in an
orchard or through a fence.

### Time-lapse replay

Play the war back on the overview map (item 3): the front line, bases changing hands, losses and
major strikes over days, at a chosen speed. Built from saved snapshots or the events log
(item 16's campaign history).

### Stats page

Per pilot and per squadron: sorties, hours, kills by type, losses, mission success, and
leaderboards. Built on squadron life (item 34) and the debriefs (item 16); shown in the overview
UI, optionally on a public page.

## 55. Join the package over friendly ground (asked for 2026-12-06)

Seen on the war map: a SEAD flight from Ramat David (Springfield 1) to a package from Prince
Hassan on a target near Al Qusayr flew north up the Lebanese coast and threaded a narrow gap
between the Damascus rings, deep in enemy territory, to reach the RV north of Damascus; then
the same way home. A pilot would fly south-east over Israel and Jordan, meet the package near
Prince Hassan on our side of the front, and go in together (the user's sketch: along the front's
friendly side, past King Hussein Air College, to where the package's line crosses the front).

**Built (2026-12-07):** the RV is walked back along the package's way in (``Planner._rv``) to
the first point clear of the rings and ``RV_DEPTH_M`` (5 nm) behind the front on our side; a way
in that never gets that deep (an enclave) keeps the first point clear of the rings. Whose ground
is where is ``routing.Ground``: the side holding the nearest objective, as the war map shades it
(``Planner.ground``, worked out again when an objective changes hands). Each flight's way to the
RV and home (the RV field, and the egress back to the RV) costs ``routing.ENEMY_COST`` (0.5) more
per metre over the enemy's ground, so it goes round through our side when that's up to about
1.5 times as long, and the straightening doesn't cut back across. The package's way in to the IP
is chosen as before. Flights from far apart need nothing more: the RV is now just behind the
front on the package's line, and each base's way there stays on our side.
Southern Syria, the first 24 h planned with and without (seed 1): flying over enemy ground on the
way to the RVs, 271 nm in all before, 3 nm after; RVs over enemy ground, 5 before, none after;
SAM exposure of whole routes no higher (mean 0.028 before, 0.026 after); the cost is distance
(the Ramat David strike on Shayrat, 379 nm before, 464 nm after, round through our side) and
about 10% more planning time. A narrow enemy salient (about 40 km across) is still flown across:
the route grid's 8 directions overcharge a gentle detour by up to 8%, which eats most of the
penalty. Tests: tests/test_routing.py, tests/test_air_war.py (``test_the_package_meets_on_our_side``,
``test_an_enclave_keeps_the_rv_clear_of_the_rings``). Confirmed in DCS on the war map (2026-12-07):
RVs on our side, flights reaching them over our ground.

Why it happened (planner.py ``ingress``, ``_flight``): the RV is ``RV_BACK_M`` (40 km) back from
the IP along the package's way in, moved back only until it's clear of the SAM rings, so it can
be far over enemy ground. Each flight's own way to the RV (``rv_field``, routing.py) costs only
SAM exposure: enemy territory, the front and the length of the leg there count for nothing, so
a gap between rings is as good as home airspace.

To do:
- **The RV on our side:** walk it back along the package's way in until it's over friendly
  ground (the war map's territory: warmap.territory, or nearest objective's owner), a few nm
  behind the front; only if the way in never crosses ours (a target behind our lines, an
  enclave) keep today's rule.
- **Flights' own legs prefer friendly ground:** a cost per km over enemy territory in the route
  field (on top of the SAM exposure), so the way to the RV and home goes round through our side
  when that's not much longer (a factor, e.g. up to 1.5x the distance). The package's shared leg
  RV-IP-target-egress stays as now.
- **Flights from far apart:** if the bases' ways to one RV differ a lot (Ramat David and Prince
  Hassan), the RV is where their friendly-side ways meet the package's line, not the point on the
  package's line nearest one base. Rendezvous times still worked out as now (items 45/46).
- Show it: the RV on the war map and kneeboard is then over our ground; check Springfield 1's
  case (``python3 -m campaign.war southern_syria`` or a save with that package) and that no
  package gets a longer exposed leg than before (tests: routing and planner).

## Also queued
- SAM emission control: radars on a schedule or in ambush mode ([bubble](bubble.md#not-done-yet)).
- Fuel for flights outside DCS ([air](air.md#not-done-yet)); their air combat is built (campaign/air_war.py).
