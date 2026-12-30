# Campaign server

`campaign/server.py` is the engine process for a whole session: one process, one save, every
part of the war (backlog item 6). It replaces running the demos one at a time.

```bash
uv run python -m campaign.server --scenario khalkhalah        # first time, or to carry on
uv run python -m campaign.server --new --scenario khalkhalah  # start over (the old save is kept as .1)
```

The log goes to the console and is appended to `build/logs/server.log`. Don't pipe it into
`tee`: Ctrl-C stops `tee` too, and the rest of the log is lost.

| Flag | Meaning |
|---|---|
| `--scenario NAME` | `campaign/scenarios/NAME.py`. Optional once a save exists, and must match it. |
| `--config PATH` | Settings TOML. Default `config/campaign.toml`. |
| `--save PATH` | Save file. Default `[server] save`. |
| `--new` | Start the scenario over. |
| `--port N` | Bridge port. Default `[server] port`. |
| `--air-start WHERE[@FT]` | Test aid: players' flights start in the air at an objective (its name, e.g. `"Et Turra@4000"`) or `BRG/NM` (magnetic, from their base), at FT (default 6000), about 300 kt, heading away from their base (as `[server] air_start`). |
| `--see-all` | Test aid: the F10 map shows every unit and static of both sides, labelled, and external views of any unit, from the next mission (as `[server] see_all`). |
| `--ghost BRG/NM\|AIRBASE` | Test aid: a ghost player the bubbles treat as real, at a magnetic bearing and range from the scenario's home airbase, or on an airbase. Repeat for more. Drawn as `GHOST n`; Status ignores it. |
| `--log PATH` | Also append the log here. Default `build/logs/server.log`. |
| `-v` | Debug logging. |

Stop it with Ctrl-C (or SIGTERM): it lets a running tick finish, saves, and closes the bridge. A
second Ctrl-C quits at once.

## What it runs

- **The bridge:** the mission (events, telemetry, spawning) and the Hooks (players, slots). On
  Hooks connect it sends the slot rules (`[server] slot_sides`, default spectators and blue).
- **The ground bubble:** formations spawn near players ([bubble](bubble.md)), and near AI flights
  in DCS that are attacking them: the target spawns when the flight is as close as a player
  would need to be, and stays until the flight has left its attack waypoint behind. A formation
  standing in DCS near a player has its camp behind it, its stock its supply
  ([bubble](bubble.md#field-camps)); an army depot near a player has its yard
  ([bubble](bubble.md#depot-yards)); supply columns drive the roads
  ([ground war](ground-war.md)).
- **AI flights:** in DCS near players, flown by the engine everywhere else ([air](air.md)).
- **Systems:** the war simulation and the planner plug in here (items 8 and 2), as
  `campaign.server.System` subclasses that a scenario returns from `systems()`.
- **The scenario:** builds the starting state on the first mission connection, when DCS can be
  queried (airbases, parking), and can add its own displays.
- **Saving:** loaded at startup; written every `autosave_s` while anything changes, on mission
  connect and disconnect, and on stop ([saves](saves.md)).
- **Status:** a line on the console every `status_s`. In DCS: F10 > Other > Campaign > Status.

## The tick

Each telemetry report (every 3 s) runs one tick, in this order:

1. **Inputs:** telemetry updates positions and players. Events are applied as they arrive.
2. **Clock:** the campaign clock advances by the DCS model time since the last tick, times the
   war map's speed (fast time, below). A paused mission stops the war; time acceleration speeds
   it up (D1). After a stall, at most 120 s of DCS time is applied at once (and 300 s of campaign
   time in fast time).
3. **War:** each system's `advance(t0, t1)`. Flights that aren't in DCS fly their routes. Not
   once the war is over (below): the clock holds.
4. **Planning:** each system's `tick()`.
5. **Bubbles:** flights recovered or aborted, then flights and formations put into or taken out
   of DCS.
6. **Scenario:** its `tick()`.
7. **Save,** if `autosave_s` has passed and something changed.

A part that fails is logged, and the rest of the tick still runs. A report that arrives while a
tick is running doesn't start another; the clock catches up on the next one.

Dwell times, combat pins and the taxi/shutdown watchdogs run on the campaign clock, so they
pause with the mission.

## The base mission

Every mission the server builds (a new campaign's first one, the session missions Commit builds,
the catch-up to the campaign's time) starts from the map's **base mission**,
`data/missions/campaign-base-<map>.miz` (`[server] mission_template` to use another), and
`campaign/base_mission.py` sets the rest from the scenario and the campaign:

- the date and time (the campaign's calendar: a new campaign starts at the scenario's `start`)
  and the weather ([the weather](#the-weather));
- the sides' countries: blue CJTF Blue, the USA and the scenario's blue countries; red CJTF Red
  and its red countries; the rest neutral;
- each airbase's coalition: who holds it in the campaign (a captured base changes side in DCS at
  the next mission). Airbase ids from DCS, or before DCS is up from the cache the server keeps
  (`build/cache/airbases`);
- the bullseye at the scenario's area centre; the briefing (title and description);
- forced options: no labels, the F10 map shows only allies;
- a marker (`CAMPAIGN_ID`, in the bridge loader) saying which campaign it's for;
- the bridge itself (`l10n/DEFAULT/campaign_bridge.lua`): the start trigger runs the repo's copy
  when the repo is there (edits take effect at the next mission start, without a rebuild), or else
  the mission's own (a server on another machine).

**Making the base mission** (once per map): in the Mission Editor, a new mission on the map, with
a one-ship group per aircraft type players fly, skill Client, parked at any airbase, named as you
like (e.g. `Client template F-16`): set each one's radios and settings as the flights should have
them. A flight's Client group is cloned from its type's template; a type with none is cloned from
the first template, with its radios and type-specific settings dropped (DCS's defaults). Every
built mission drops the templates. Nothing else: no other units, no triggers. Save it in Saved Games (the Mission Editor saves only under
`Missions`) and copy it into the repo as `data/missions/campaign-base-syria.miz`. (Per-type
templates, with each type's radios and settings, are to come.)

**A new campaign** (`--new`, or no save yet) builds its first mission before DCS is up,
`Missions/campaign-dev/campaign-<scenario>.miz`, and says so in the log (`BASE ...`): host it. If
DCS is running another mission with the bridge (one no campaign built, or another campaign's),
the server replaces it with the campaign's as it connects, as for the time (below), whether the
campaign is new or from a save. Test missions (`tools/build_test_missions.py`, marked
`CAMPAIGN_ID = "any"`) are left alone: rebuild ones made before the marker.

## The weather

The war has its own weather (`campaign/weather.py`, backlog item 12), an engine system saved with
the campaign: DCS can't change a running mission's, so each session mission (Commit) is built
with the campaign's weather at that moment, as static weather (clouds and base, wind at the
surface, 2,000 m and 8,000 m, temperature, QNH, visibility, fog). The kneeboard and taxi pages
built with it use it too (the runway in use is from its wind). It moves on every 3 h of campaign
time, from the map's climate (Syria: fronts and rain from November to April, clear summers); its
calendar is the first mission's date and time. The war map's panel shows it, and its next
changes in the coming 12 h. It doesn't touch the AI war yet.

**The calendar.** The campaign has one calendar: the first mission's date and time of day at
campaign time 0, saved (with the weather). Session missions start at it (so fast time's lead is
in them by itself), and the war map's and kneeboards' times of day are its. **A mission that
comes up at another time** (the template after a server restart, or any mission more than
15 min off the campaign's clock) is replaced as it connects: the server builds a session mission
at the campaign's date, time and weather, with the committed flights' jets, announces it (FLASH)
and loads it in 15 s, as Commit does. Not while a player is in a jet (it says so in the log and
carries on), and once only: if the mission it loaded is off too, it warns (`TIME ...`) and
carries on. **The file to host is kept up to date** so that isn't needed: with a saved campaign, about 6 s after the
server starts, and after a mission ends, it rebuilds `campaign-<scenario>.miz` at the campaign's time, with its weather, bases
and briefing room (`BASE ... is up to date` in the log). Start the server, wait for that line, then host. It leaves the file alone while DCS has a
mission open. With a flight committed there's still one more load: its jets are placed with DCS running. A save from before the calendar takes it from the first mission it sees.

## Comms

Blue's radio plan (`campaign/comms.py`): every blue flight gets its own frequency, every package
one, and every support track (AWACS, the boom and basket tankers) one, which each jet flying the
track uses, so reliefs keep it. All UHF AM, 225-400 MHz in 25 kHz steps. They're drawn at random
from the campaign's id, so each campaign's differ, as the flights are planned (each tick). None is
ever one in use: not another live flight's or package's, not a support track's (red's included),
not guard (243.000) and not any airfield tower on the map (DCS's `radio.lua`). A finished flight's
frequency, and a package's once none of its flights is still flying, is free again. Red has none
(its support keeps `catalog.SUPPORT_COMMS`).

A committed flight's jets get them as presets in every radio that takes UHF (both of the
Hornet's, the Viper's UHF, the A-10C II's ARC-210 and ARC-164), and start on the first:

| Preset | |
|---|---|
| 1 | the flight |
| 2 | its package |
| 3 | AWACS |
| 4 | the boom tanker |
| 5 | the basket tanker |
| 6, 7 | the departure field's tower, the recovery field's (if another), their UHF |

A jet's second radio that takes UHF (the Hornet's, F-15E's, A-10C II's) has the same presets there with 1 and 2 swapped, so it starts on the package's while the first radio
starts on the flight's. Blue AI flights (but support, which keeps its track's) talk on their
package's frequency (their DCS group's), so players in the package hear them on their second
radio; on the Viper, its UHF preset 2.

The rest keep the base mission's presets, so set those in it as you like. A type the base mission doesn't have gets DCS's own for the
rest, from `data/radios.json` (`uv run python -m tools.extract_radios`). The F-15C has no presets. The kneeboard's COMMS page
(after the package page, and the taxi page) lists the presets (the first radio's numbers), the other flights of the package and guard; the package page gives the package's and each flight's frequency, and the support page each
AWACS's and tanker's.

## The end of the war

A scenario's `[victory]` ([scenarios](scenarios.md#how-the-war-ends)) says how its war ends; the
`victory` system checks after each step of the war (backlog item 19). Once a side has won:

- **The war stops:** the campaign clock holds, so nothing moves, fights or gets planned. Fast
  time is off ("the war is over"); nobody can join a flight or commit one. Anything already in
  DCS stays there, and players can fly on, but nothing they do counts for a war that's over.
- **Everyone's told:** a FLASH message (DCS's message area too), and the log's `CAMPAIGN OVER`
  line with the summary.
- **The summary:** at the top of the war map's panel ("CAMPAIGN OVER: SYRIA WINS ON DAY 31") and
  its War tab (why, objectives held against the start, armies left, aircraft lost), and in Status.
  Until then Status says what ends the war and how close it is.
- **Saved:** the result is in the save (`systems.victory`), so a restarted server stays at the
  end. The next campaign: restart the server with `--new` (the old save is kept as `<save>.1`).

`python3 -m campaign.war <scenario>` stops at the end too and prints the summary.

## Scenarios

A scenario module defines `make()` returning a `campaign.server.Scenario`:

| Method | When |
|---|---|
| `new_state()` | A new campaign: the empty `CampaignState`. |
| `systems(engine)` | At startup: the systems to run. |
| `setup(engine)` | Once per campaign, on the first mission connection: fill the state. |
| `on_mission(engine, new_run)` | Every mission connection: warehouse stock, drawings, menus. |
| `on_event(engine, data)`, `tick(engine)` | Every event and tick. |

Until the theater (item 7) maps objectives to airbases, a squadron's `base_id` is the DCS
airbase name. Anything else (e.g. `offmap`) has no position, so its flights start in the air.

**`khalkhalah`** is the test scenario: the bubble demo's five formations and the flight demo's
three flights (Red Ferry, Blue CAS, Blue Ferry), with every formation and flight labelled on the
F10 map (`[DCS]` or `[engine]`), and every change announced on screen. Status gives magnetic
bearing and range from the player to each. Use `build/campaign-smoke.miz`;
`python3 -m campaign.scenarios.khalkhalah DTC_DIR` writes a test cartridge. Steps: Run 15 in
[testing in DCS](testing-in-dcs.md).

## The war map

Players with the opt-in client script (`lua/client/campaign_client.lua`, version 16; 32 for the time buttons, 34 for the god view button, 35 for the panel's tabs, 36 for live refresh, 40 for debriefs, 42 for the campaign history) get the war
in a full-screen native DCS window with the Mission Editor's map (proof P21), built by `campaign/warmap.py`
for scenarios with a map layer (`southern_syria`). On loading in, a player's script says hello
and the server sends the map hidden: **Ctrl+Shift+F8** shows or hides it; `-map` in chat sends it
and opens it. It's refreshed every `map_refresh_s` for everyone who has it: in place if it's
open (the view stays where the player left it), and kept for the hotkey if it isn't. While it's
on a player's screen it's refreshed every `map_live_s` (3 s: the war moves once per telemetry report, every 3 s) instead, so flights move on it
(client script 36, which tells the server when the map is shut). The `MAP`
lines in the log say what was sent (objects, size, build time) and how each client got on.

The panel beside the map (client script 35): the day, time, war speed and weather at the top,
then four tabs: **Flights** (the players' flights taking off in the next 3 h, as buttons, with
Join and Commit/Fly under them), **War** (objectives held, battles, contacts), **Support** (AWACS
and tankers: frequencies, TACAN, levels) and **Traffic** (the message log, newest first; the tab
counts what's not been seen). The client wraps the text and shows what fits. Below the tabs: the
last button's result, then what was clicked on the map. Selecting a flight players can join or
fly switches to Flights. Older scripts get the panel as one text.

### The briefing room

A 3D room in DCS with the war on its screen (item 41, `campaign/room.py`): the map (who holds what, the front, water, roads,
airbases) with units, flights and air defence moving on it, as your side believes them, and on the whiteboard left of it your
flight's briefing, or the flights to join. On in `config/campaign.example.toml`; without the mod on the server's PC, missions have no room. It needs the VNAO Ready Room mod ([credits](../README.md#credits)) **on the server and on every
player's PC**; a player without it can't join a mission that has the room. So far it's only been built for the host, on Syria.

1. Install the mod in `Saved Games/DCS/Mods/aircraft`, then `python3 -m tools.room_install` (with DCS closed; `--undo` puts the mod back).
   Client script 47. After an update of ours, run it again and restart DCS.
2. `briefing_room = true` in `[server]`, as it comes. The room is in the missions the server builds from then on.
3. Join blue. The first time in each mission you go straight into the room, where the war map would have opened by itself (unless your
   flight's Fly is open: then the ride comes). If that fails, the map opens after 20 s. Back in spectators, `-room` or the "Briefing room"
   slot takes you in again. You sit in the middle of the front row, facing
   the screen: it's the room's pilot seat.
4. The whiteboard has the campaign's day and time at the top and five tabs to click, each player's own. **News**, open to start with: the war so far, and what's happened since the
   server started, the latest first; while it's shut its tab counts what's new. **Packages**: those with flights to join, each with what it's for; click one to
   see its flights (the AI's too) and all their routes on the map. **Details**: click a flight, on the board or on the map, and this tab opens
   with three tabs of its own: **Overview** (what the package is for, when the flight departs, the package's flights with who's in each,
   and the AWACS and tankers up at the time; `(AI)`: a seat without a player, which the AI flies. Click one to join it, which takes you to Your flight; yours is green, and a click on it leaves it) and **Your flight** (its seats and who's in them, and its target, as well as the war map tells it: roughly how many vehicles or launchers and which types, and what's known of a strike on it; in god view exactly how many of each; it also
   takes you back to your own after looking at another). **Loadout** shows what each jet of the flight is to carry, with the jet from the front, laid out as DCS's rearm window (seen from the front, station 1 on the right)
   with its own pictures, which the installer converts from your DCS; what you change in DCS's rearm window isn't shown. Until the flight is committed, the first player in it can
   change the loadout, for all its jets: right-click a station (left works too), then pick from what DCS lets on it (`data/stations.json`),
   or Empty; stores DCS doesn't allow with what's on the other stations are left out, and counted. "> Planned loadout" puts
   it back. It goes into the session mission and the kneeboard; a flight the AI ends up flying carries the planned one. The button to commit or fly is at the bottom centre, with the time to take-off; its route is the main one on the map. The Packages tab takes you back.
   Opened by hand it shows the package that's open, else your own flight, else it asks you to select a package. **Weather**: now (the campaign's, as the next mission is built with), the runways in use where
   you'd take off, and the next 12 hours. **Utility**: the war's speed, for everyone ([fast time](#fast-time)), and your own god view, if the
   server lets you switch it (`god_view_toggle`).
   Grey flights are the AI's and ones your DCS doesn't have the module for (a package is grey if that goes for all its players' flights): you can look
   at them, not join.
   Yellow lines on the whiteboard can be clicked. Join, Commit (its lead), Fly once it's open, and Leave do what
   the war map's buttons do, and the answer shows at the bottom of the board for 30 s (not after joining: Your flight shows that). Ctrl+Shift+F8 still opens the war map there. Fly goes straight
   to the jet, without the ride.

The map shows what the war map does: a scale bar (bottom left), aircraft with their callsign and two dots ahead of them
the way they're heading, battles, bridges down, depots (small boxes), factories and power plants (crosses), and the
reach of long range SAMs. Once you're in a flight: its route in white with a time at each waypoint, its target, the reach of every site along
it, and the other flights of its package in yellow with their time on target. The whiteboard names the package, or says there's no
other flight in it.

- **Click an aircraft of ours** to see its route in white (a tanker's or AWACS's track, with its radio), its package in yellow, and its details on the
  Details tab. Your own flight's route is green meanwhile. Only you see that. Click it again to go back; with several in one place each click goes on to the next.
- **The buttons at the bottom right** zoom in and out (four steps) and move the map, **for everyone in the room**. Zooming in centres on the aircraft
  you've clicked. Closest in, every known air defence site's reach shows, as on the war map.
- A site found after you entered gets its ring the next time you enter. Ground units and bases can't be clicked: for their details there's still the war map.

What moves is refreshed every `map_live_s`. The clock on the whiteboard has seconds, so you can see that it is; the units move at the war's pace, so slowly in real time. The ground, the front and the airbases are drawn as you enter: after a capture, leave
and come back to see them. Which part of the map it shows is chosen as a mission loads: the committed flights' routes and
the fighting. Being in the room doesn't count as being in the war: nothing spawns for you, and fast time works.
`python3 -m tools.room_preview ["Enfield 7"]` draws the whiteboard and the screen from the save to `build/room.png`, without DCS.

### Packages push together

A package of more than one flight meets at its rendezvous (RV) and leaves it together (`campaign/push.py`, backlog item 46; the
rules are in the [planner](planner.md)'s section 3). The push time and the flight's height in the hold are on the kneeboard (package and route pages; the package page has the others' heights too), the time also on the war map and
the whiteboard (`PUSH 14:35` at the RV), and in the flight's details. AI flights circle at the RV until theirs. Players hold as they like:
OPS says "push" when it's time, and tells them when the package waits for somebody (them included), with the new time, or
goes without them. The kneeboard keeps the first times. `tools/push_test.py` shows it in DCS: [testing](testing-in-dcs.md), last section.

### Out to the runway

GROUND talks a players' jet from its stand to the runway (`campaign/departures.py`, backlog item 66), as text for its group. On its stand:
F10 > Other > Ground.

- **Ready to taxi**: the runway in use, the wind, the next few turns along DCS's own taxiways, the runways to cross, and to hold short. If nobody in the
  flight asks, GROUND calls them 10 minutes before take-off, but not in their first 2 minutes in the jet.
- On the way it gives the next turns as the jet gets to them, and the way from there if it goes astray. **Say again** gives what's left of the way.
- At the hold: the runway is theirs when it's clear, how far to backtrack if they have to, and the take-off time.

The runway is the one on the kneeboard's taxi page. A jet joins it where a taxiway meets it, as near its end as is worth the taxiing; with less than
7,900 ft ahead from there it backtracks. DCS's files don't have the taxiways' letters. DCS's own tower and its AI know nothing of this.

#### GROUND's voice

With `srs` set, GROUND also says it on the airfield's **tower frequency** (UHF and VHF, on the kneeboard, and the jet's TOWER preset), over
[SRS](http://dcssimpleradio.com). The text and the F10 menu stay, so nobody needs SRS.

1. Run an SRS server, as for any DCS server. The campaign is one more client of it, with the protocol of SRS 2.3.8.2.
2. In `config/campaign.toml`: `srs = "127.0.0.1"` if it's on this PC, else its address; `:5003` after it if it isn't on port 5002.
3. Start the campaign server. The first time, `uv` downloads a Python 3.14 or older, [Piper](https://github.com/OHF-Voice/piper1-gpl) the voice (60 MB) and [Vosk](https://alphacephei.com/vosk)
   with its model (40 MB). They're ready when the log says `RADIO the voice ...: ready` and `RADIO the ears: ready`.

"Ramat David Ground" is in SRS's client list from when the first player gets into a jet there. It waits for a gap when somebody's talking (12 s at most), says
urgent things first (a jet that's astray), and leaves out what's out of date. If SRS or the voice isn't there, the log says so once (`RADIO`), and it's tried again
every 30 s. The words are made on this PC, about 0.3 s for a long clearance on two processor threads (`campaign/srs/speaker.py`, a program of its own: Piper
doesn't run on the campaign's Python yet). No sound is kept.

**Asking by voice** (for players: [comms](comms.md)), on the same frequency, with "Ground" and your callsign in every call: there can be many players on it, and the callsign says whose jet
it's about ("Pontiac six" is enough while only one of that flight is there). Without one Ground asks who's calling (in one of a few ways); your
callsign alone is enough of an answer, and it does what you first asked.

| Say | Ground |
|---|---|
| "Ground, Pontiac six one, ready to taxi" / "request taxi" | the clearance |
| "Ground, Pontiac six one, say again" / "repeat taxi instructions" | what's left of it |
| "Ground, Pontiac six one, which runway?" | the runway and the wind |
| "Ground, Pontiac six one, I'm lost" / "where am I going?" | the way from where you are |
| "Ground, Pontiac six one, radio check" | "loud and clear" |
| "Copy", "wilco", or a readback, with your callsign | nothing, unless you read back a runway that isn't yours: then the right one |

Once you've landed it's the same frequency (that airfield's tower): GROUND says which side to leave the runway, and to stop once you're clear and
request taxi. "Request taxi" or "clear of the runway" gets your stand and the way there (asked while you're still on the runway: once you're clear);
"say again", "I'm lost" or "where am I going?" what's left of it, or the way from where you are. The crew chief isn't on the radio, only text.

For 40 s after Ground has spoken to you, you can leave out "Ground", but not your callsign. Without it, anything else on the frequency is ignored; with it, what it can't make
out gets "say again?". The log has each call as `GROUND hears`. Players' speech is made into text on the server's PC (`campaign/srs/listener.py`,
about 50 ms a call, only the words in `campaign/calls.py`); neither the sound nor anything else leaves it, but the text of it is in the log.

**AI flights** call there too (`campaign/traffic.py`), by voice only, while a player is within 15 nm of the airfield: ready to taxi, rolling, inbound (12 nm),
final (5 nm) and clear of the runway, each once for a flight; Ground answers some. The runway in "rolling" and "final" is the one they're really lined up
with. Each flight is a client of its own in SRS, with its callsign, from its first call until 10 minutes after its last, and has one of ten voices (one more
Piper model, 78 MB). They wait for 4 s of quiet, never talk over anybody (nor does GROUND's answer to them), let anything for a player go first, and drop what would be 15 s late. Not in fast time. The log has them as `TRAFFIC`
(what a flight had to say) and `RADIO` (what was said).

DCS's own tower is on the same frequency, but only in DCS's own radio, when somebody calls it.

#### The AWACS's voice

[SkyEye](https://github.com/dharmab/skyeye) can be the voice of blue's AWACS on its own frequency: pictures, bogey dopes, threat warnings
([what to say](comms.md#the-awacs)). `campaign/skyeye.py` runs it.

1. In `config/campaign.toml`: `srs` as for GROUND, and `awacs_voice = true`. The SRS server needs no change and no password.
2. Start the campaign server. The first time it downloads SkyEye (180 MB) and its speech model (490 MB) to `build/skyeye`, and checks both. It's ready when the log
   says `SKYEYE is ready`.

- **It's there** while an AWACS is on station and somebody's in a jet (and 5 minutes after). Shot down, it's gone; the next one has another callsign.
- **It knows** only what that AWACS would: aircraft in the air within its radar's range (200 nm for an E-3), in DCS or not. Terrain hides nothing yet. No Tacview is needed.
- **It listens on the graphics card** of the server's PC, with about 750 MB of its memory; an answer takes under a second, the first about 4. Windows and Linux.
- **In SRS's client list** each player's jet is there with its callsign while SkyEye is: that's how it knows whom to warn. They say nothing.
- **DCS's own AWACS** keeps quiet on the radio while SkyEye runs, and talks again when it doesn't.
- Its own log is `build/logs/skyeye.log`: what it heard and said is in there.
- **Only with coalition security on** in the SRS server (`COALITION_AUDIO_SECURITY`), nobody hears it like that. Turn its External AWACS Mode on, give blue a password
  there, and put the same in `srs_awacs_password`.
- AWACS are called Magic, Wizard, Focus or Darkstar: SkyEye's author asks not to use Overlord. In a campaign from before, an AWACS that's still Overlord answers to Magic.

### Home again

A players' jet that lands is looked after until its player leaves it (`campaign/arrivals.py`, backlog item 70):

- Once it's slow, GROUND says how to leave the runway ("exit right when able": the exit ahead with the least taxiing to its stand), and to stop then and
  request taxi. It has a stand by then: the one it left from if that's free, else one near its flight or its squadron. It's marked on the
  F10 map for its group, and its ground crew comes out to it, clear of the wings: a fuel truck on one side, bombs and a lift on the other, and one of them beyond the stand to wave the jet in.
- Off the runway and asked (F10 > Other > Ground > Request taxi, or by voice), GROUND gives the stand's number and the way there along DCS's own taxiways (joined up where DCS's file leaves a gap that it says is paved), the next few turns at a time, and draws it on the F10 map (the whole
  side sees the line: DCS can't draw one for a group). Taken another way, the jet gets the way from there.
- On the way: Say again there, or Where do I go from here?; or by voice, [on the radio](#grounds-voice).
- Shut down, the crew chief takes it: how long its turnaround or repair will be. The crew that waited is the one that works on it. Nothing about how the sortie went.
- **The ride back** (`campaign/ride_home.py`; `ride_to_jet` on, the briefing room in the mission, the client script): a Humvee sets off when the
  jet has landed and got its stand. It waits beside the stand, off the jet's way in (if the jet could meet it on the way there, it stops short, clear of
  the jet's way), and comes up to the nose at walking pace once the jet has stopped on its stand, whichever way it faces; with no clear way there, it stays
  where it waits. Shut down for 8 s and the Humvee there: the player's put in its front
  seat. Not waiting for it: F10 > Other > Briefing room, `-room` in the chat, or picking spectators. It drives to where the field's rides start; then
  they're in the briefing room. `-room` on the way skips the rest. With client script 49 only their view rides: DCS removes a player's jet when they leave
  its slot, so they keep the slot, and the jet its stand, till the briefing room (not when they pick spectators themselves). The debrief
  window opens once they're in the briefing room (client script 50).
- When the player leaves the jet's slot, the squadron's own aircraft of that number stands on the same spot, being turned round by the same crew. AI jets are
  parked where they stopped too.

Nothing of the campaign's parks on a stand that's been given out, or that a players' flight in the air left from. DCS's AI picks its own parking, so it may
still take one. `tools/home_test.py --fly` shows it from a 3 nm final.

### Over a battle

Our troops talk to players' flights within 10 nm of a battle they're in (`campaign/reactions.py`, backlog item 68; the rules are in
[ground war](ground-war.md)): where the enemy is from them, that they saw an attack go in, that the enemy has stopped or is turning back, that they're losing.
Hit them and they say so at once. They never say what an attack destroyed. `tools/battle_test.py` stages one.

### Diverts

Something urgent can come up while a flight is in the air (`campaign/diverts.py`, backlog item 24). Once a minute the campaign looks for:

| | What | Who can go |
|---|---|---|
| Troops in contact | A battle where blue's troops are attacked, or their attack is losing, and no CAS is due within 25 minutes | CAS and BAI flights |
| Supply column | An enemy column on the road nobody's going for, with 5 minutes or more left on the road when the flight gets there | CAS and BAI flights |
| Enemy fighters | Interceptors that AWACS (or GCI) sees, within 54 nm of a flight of ours that has no fighters near it | CAP flights |

The nearest flight that can is sent: within 60 nm (50 for fighters), 10 nm or more from its base, with the range for it, armed for it, and a way there clear of
the SAM sites blue knows. AI flights go by themselves, but only from something worth less; the CAP guarding the tankers stays. The war has as many of these as
it has: many sorties see none.

**Players are asked.** OPS says on their screens what it is, the bearing (magnetic) and distance from the jet, the coordinates (a grid for the A-10C) with
the elevation, and whether known SAM sites reach the way there. Anyone in the flight answers in the radio menu, **F10 > Other > Divert**: Accept, Decline or Say
again. Declining, or no answer in 3 minutes, sends the next best flight, and costs nothing. After accepting, Say again gives where it is
now, and Give it back returns the flight to its plan. The new target is on the war map, marked on the F10 map for the flight, and what the
debrief asks about. The jet's own waypoints and the kneeboard stay as they were: DCS can't change them in the air. No client script is needed.

With [SRS](#grounds-voice) on, OPS asks by voice too, on the flight's own frequency (its FLIGHT preset), and takes the answer there
([comms](comms.md)): the same choices as the menu's, so either will do. It's shorter than the text: the coordinates are only read out when asked for. "OPS Pontiac 6" is in SRS's
client list from when it asks till the tasking's over. `OPS hears` in the log says what it made of each call.

`tools/divert_test.py` tries it without waiting for the war: [testing](testing-in-dcs.md), last section.

### Debriefs

When your sortie is over (you've landed, been shot down or left the jet), a PRIORITY message says your debrief is
waiting. A small **Debrief** window (client script 40; since 52 a clipboard at the bottom right, the answers circled in pencil) opens by itself once you're back in the briefing room (client script 50), not on the ride there, or
once you're out of the jet if you're a spectator; "Later" shuts it, and
the war map's Debrief tab (it counts what you have to file) opens it again. It asks about each target your flight was
given. For vehicles, SAM sites, depots and industry: how much did you destroy (all,
some, none)? For a runway: closed, damaged or open; for a bridge: down, damaged or standing. Or "can't tell". A flight
given no target (a CAP) has no debrief. It fills in your flight, its times and its losses, and never says how the attack went. Anything can be
left blank; it waits until you file it, in a later mission too. The tab shows your side's filed reports.

- **The side believes the state you report,** right or wrong ("BDA ...: all destroyed (pilot report, Colt 4)"), until recon,
  ground contact or the target itself says otherwise. "Some" and "Damaged" count as still working. "Can't tell" or nothing
  leaves the result unknown, so recon can go. Of two reports from one flight, the last filed counts.
- **Player flights make no automatic claims** ("Colt 4 back: claims 6 vehicles destroyed"); AI flights still do.
- The last 50 flights' debriefs are kept in the save (campaign/debrief.py).

### Campaign history

The war map's War tab has a **Campaign history** button (client script 42): a window with the war day by day,
"Earlier", "Later" and "Latest" to page through it. Days are campaign days, as the map's status has them. Each has the
objectives held and how that changed, your side's losses and vehicles left, and what happened:

- objectives changing hands and attacks that failed;
- your side's own losses: formations destroyed, runways, bridges, sites and depots knocked out (under half working);
- your side's results on the enemy's SAM sites, airbases, bridges, depots and industry, **as it believes them** (recon,
  players' debriefs, right or wrong): the day's latest word on each.

The enemy's losses show only once the war is over, or in god view. It's kept in the save (campaign/history.py); a
campaign from before this has its history from the day it's next loaded.

### Pilot records

Beside the history button, **Pilot records** (client script 43) opens your own record: sorties, hours in the air, landings,
jets lost, air-to-air kills by type and targets given, then each sortie, newest first. "Next pilot" goes through the
others who have flown, "Everyone" has a line for each.

- **A sortie** is one jet you took off in (or were air-started in), however often you land to rearm. A jet left in the
  air isn't lost. A landing within a minute of the last is a bounce, not another one.
- **Air-to-air kills** count at once, as DCS gives them. An aircraft destroyed on the ground isn't one: that's a strike's
  result, so it's only in the server log (`PILOT ... not an air-to-air kill`).
- **Targets** say what you reported of them in your debrief, and what the first recon since saw there (within a day).
  Recon says what's there, not whose hit it was.

They're kept in the save (campaign/pilots.py), so a new campaign (`--new`) starts them again. A campaign from before this
has them from the next sortie on.

### Fast time

On the briefing room's **Utility** tab, and as a row of buttons on the war map, above the map modes (client script version 32): **1x, 2x,
4x, 8x, 16x** (up to `[server] max_speed`; 1 hides them). Anyone on the map can press one; it's
one war, so it's announced to everyone ("War at 8x (Tim)") and every map refreshes. The panel's
clock line shows `WAR 8x`, and the take-off and Fly countdowns run that much faster.
- **Only while nothing of the war is in DCS:** no bubble observer, i.e. no player in a unit, none
  on the ride, no ghost. Players whose Fly isn't open yet don't count, committed or not: the war round their base leaves DCS meanwhile. Then every flight and formation is the engine's, so
  nothing in DCS has to keep up. Otherwise the faster buttons are greyed out and the panel says
  why ("Real time: Tim is in DCS").
- **Back to 1x by itself** when someone gets into DCS, or when Fly opens (20 min before take-off)
  for a flight with players seated in it: "skip to my flight". For a committed one it's 2 min earlier, and the mission is loaded again at
  the campaign's time, so the clocks in its jets are right. Announced
  ("War at real time: Fly is open for Ford 8").
- **DCS's own clock stays at 1x**, so its sun falls behind. The engine counts how far the war ran
  ahead (`ahead_s`, saved with the campaign) and the next session mission (Commit) starts that much
  later, catching DCS up; the map's times of day are the campaign's meanwhile.
- The speed itself isn't saved: a restarted server is at 1x.

What blue sees ("plausible intel": what a real side would know, not all the engine knows):
- **Ground:** each side's shaded, the front line where they meet. A point belongs to the side
  holding the nearest objective. Neutral objectives (Lebanon) don't count, so they're shaded as
  whoever is nearest. An enclave is drawn over its surroundings, as a ring.
- **Own forces:** every formation (click: order, strength, morale, supply, battle), airbase
  (squadrons, aircraft ready and damaged), depot, factory and power plant (damage), and battle.
- **Air defence,** in three layers, each site with its ring (the ring takes no clicks):
  - **always:** long range SAMs only (SA-2, SA-5, SA-10, SA-20, Patriot), both sides';
  - **zoomed in** to 40 nm across or closer (the view's width, measured on the map): every site blue knows of: all its own (Hawks,
    Avengers), the enemy's SAMs reaching 15 km or more (they radiate), and the enemy's short
    range air defence within 8 nm of blue ground or forces, or in a battle;
  - **a flight selected** (its symbol, route or panel button): every enemy site, of any size, that reaches
    within 3 nm of its route or target (its threat brief), also listed in the flight's details.
    A click on empty map clears the selection.
  Click a site: ours give launchers and vehicles; the enemy's a rough count ("3 or 4
  launchers"), whether it's reported damaged, and its radar.
- **Flights:** own flights in the air (players' flights in yellow). No routes by default. Select
  a flight (the panel's **Upcoming flights** buttons, the first 6 player flights in the next 3 hours,
  each with its time to take-off as BMS shows it, `T-0:19:32`, counted down live on mission time,
  and marked `>` when selected and `+` when in the selected flight's package;
  or a flight's symbol in the air) to see its plan: its route in white with each waypoint's time
  and time from take-off (`WP1 00:42 +0:12`, `TGT`, `STN` for a station, `LAND`), its own target
  (a SEAD flight's SAM site, a moving target where it is now, else its attack point; not the
  package's), the other flights of its package as yellow dashed routes with their time on target, and every enemy
  air defence site along the way. The view moves to the plan, zooming out only if it doesn't fit.
  Times are planned: take-off, then each leg at the flight's cruise speed (the package's slowest)
  unless the waypoint has its own time, plus any time on station.
- **The enemy:** airbases with the aircraft types reported there; depots, factories and power
  as targets, with their damage; formations only within 8 nm of blue ground or forces, with a
  rough strength ("about 25 vehicles") and no names; flights only while airborne within 80 nm
  of a blue airbase or 150 nm of a blue AWACS, with their kind (fighters, attack) but not type.
- **What blue struck (BDA, item 28; campaign/intel.py):** an enemy SAM site, airbase or formation
  blue struck lately is drawn as blue believes it, not as it is. Until it's assessed it's as it was
  before the strike, labelled with a `?` ("SA-6 ?", "Shayrat ?"; a formation out of contact is
  drawn where it is, with its last known strength), and its details say `Struck 14:20 (Colt 4):
  result unknown`. Once recon, ground contact or the site firing tells, the details give the BDA
  and its age (`BDA 15:40, 2 h old (recon): can't fire: 4 launchers, 0 radars left`). A site blue
  believes can't fire keeps its icon and its old reach as a grey dotted ring, and isn't a threat on
  routes or kneeboards; a site believed working is drawn as a threat even if it's dead. A
  formation believed destroyed is grey. A flight's details add its package target's BDA
  (`Target: struck ...`), and so does its kneeboard's target page. With god view the map and
  kneeboards show the truth, the panel says `GOD VIEW`, and the beliefs are in the details
  (`Blue believes: ...`). God view shows the whole enemy too: every formation (name, order,
  strength, morale, supply), every air defence site (zoomed in, exact), every flight in the air
  (callsign, type, mission, target) and its squadrons at their airbases. `god_view` is where everyone starts; with `god_view_toggle` a **God
  view** button beside "Back to the front" (client script version 34) switches it for that player
  alone (kept by ucid until the server restarts), on their map and on the kneeboards of a flight
  they're seated in (if any of its players has it on).
- **Results aren't news:** damage done in DCS to something of the enemy's (a bridge, runway, site, stores, parked
  aircraft) is only in the server log (`NEWS held back`), whoever did it. Players learn it from the BDA: a debrief, or
  recon. An enemy bridge that was hit is `bridge ?` until then; an enemy formation turning back at a cut road isn't
  news either. Damage to blue's own is news at once, and with `god_view` on so is the enemy's (each player's own God
  view button doesn't change the news).
- **Panel:** the campaign's day and the time of day as DCS has it, the campaign's weather in a line
  (clouds, visibility, wind speed, temperature: what a mission built now gets, [the weather](#the-weather);
  the loaded mission's if the campaign's isn't known yet) and its next changes, objectives held, battles, the latest war news, and the **Upcoming flights**
  buttons. A scale bar on the map's bottom-left corner (a round distance in nm) follows the zoom. All the map's times are times
  of day. No summary of threats: the map shows them.
- **Joining a flight:** with a player flight selected, a button under the list says
  `Join Uzi 4 (2 of 2 seats free)`, `Leave Uzi 4 (you're Uzi 4-1)`, or why not (full, taken off).
  Joining gives the player the first free seat (`Flight.player_seats`, saved; one flight at a time:
  joining another leaves the first), answers in chat and sends the map again. The flight's details
  list who has which seat; its button shows `1/2 seats`. Players are known by ucid, learnt from
  `player_connect` and from the click itself.
- **Into the jet** (`campaign/session.py`): a second button, for players seated in the flight.
  - **Commit** (the lead, seat 1, once everyone is in): the server builds the *session mission*
    and has the Hooks load it 15 s later, so everyone goes back to the slot screen. It has a
    Client group for every committed flight still on the ground (`Uzi 4 BAI`, units `Uzi 4-1`...):
    the players' seats are Client slots, the others AI in the same group. Each group has the
    flight's type, loadout, fuel, route, callsigns, parking (stands it fits) and, for a Hornet
    or a Viper, each player's cartridge (it loads itself; with the SA page's threat rings and front
    line, or the HSD's threats and lines: see below). The mission starts at the campaign's time now; the
    template's own player slots are left out. Built from `mission_template` into `missions_dir`
    as `campaign-session-a.miz` / `-b.miz` in turn. Refused while any player is in a jet (the
    reload would take it away). Once committed, only its Client seats can be joined.
  - **The Hornet's SA page** (campaign/sa_page.py): each player's cartridge also carries the
    enemy's air defence as their side believes it (as on the war map: a site believed unable to
    fire is left out; god view, the truth) as MEZ threat rings, the 40 whose rings come closest
    to the flight's route first, each with DCS's type and label ("6", "SAM SA-6 'Gainful'") and
    our range for it; and the front within 100 nm of the route as the FLOT (up to 3 lines of 7
    points). Fixed at Commit: what's learnt after doesn't reach the jet. The SA page shows them
    as it comes up (the cartridge sets the default MEZ level and FLOT line to 1).
  - **The Viper's HSD** (**untested in DCS**): a Viper player gets a cartridge too, set to load
    itself, with only this: the first 15 of the same threats as preplanned threat steerpoints
    (56-70, with DCS's type, our range for it), and the front as HSD lines (up to 3 lines of 8
    points, steerpoints 31-55). Its steerpoints, DEST points and radios stay the mission's ("Do not
    upload tab data" on for those). Nothing known and no front near the route: no cartridge.
  - **Target photos** (`darkroom`, campaign/darkroom.py): committing a strike, BAI, SEAD or DEAD
    flight on a server hosted from DCS (the host's client script version 37 or later) first loads
    a **darkroom** mission on the host's DCS: the target's vehicles where the spawner will put
    them, at the time on target with its weather, no labels, no campaign bridge (the war holds
    still). The host's camera takes two pictures (from overhead with the run-in up, and on the
    run-in 1 nm out) with DCS's own screenshot; the server draws the vehicles' numbers, the
    run-in, north and a scale on them and adds a **TARGET PHOTOS** kneeboard page after the
    target page. Then the session mission loads as usual. About a minute or two longer than a
    plain commit. The host has to be out of the slot screen: if the script can't leave it, the
    chat asks the host to pick Spectators. The screenshots end up in the save's `darkroom/` folder.
  - **Fly** (`Fly Uzi 4-1 from 08:00`, greyed out until 20 min before take-off): the server moves
    the player into their slot (`force_player_slot`; they must be blue, spectators are fine) and
    the client script puts them in the cockpit, closing the map. Without the client script, take
    the slot from the slot list: the Hooks refuse a seat before it opens and a seat held for
    someone else; a free seat is anyone's, and taking it makes it theirs.
  - **The ride to the jet** (`ride_to_jet`, client script version 24 or later; campaign/rides.py):
    Fly doesn't put the player straight in. A static of the flight's type stands on each of its
    spots from the mission's load (Client jets aren't in the world until their player takes the
    slot). The Humvee drives **only on tarmac and roads** (`campaign/drive.py`, since 2026-12-29): DCS says where those are
    (`surface_grid`). Walls, fences, containers and parked cars, which its object search leaves out, are read from the
    terrain's own scene file (`campaign/scene.py`; needs the terrain installed where the server runs). It keeps 3 m
    (2 m if there's no other way) from every building (sizes from the models' own boxes in the terrain's files,
    `data/theaters/<map>/model_boxes.json`, `python3 -m tools.extract_model_boxes`) and from everything parked or placed there
    at that moment: aircraft, crews and their kit, camps, vehicles, wrecks. Never along or across a runway. It looks again
    before each leg, and plans anew if something's in the way. If only our own kit or a parked aircraft is in the only way, that
    goes. No clean way: no ride, straight into the jet. Moving traffic isn't looked out for.
    The ride starts at the base's **mapped start** nearest the jets that has a clean way (below); else by a building with one:
    a known briefing building, an administrative one (`ADMIN_MODELS` in campaign/ride.py), then any other but a shelter, the
    nearer the better but at least 300 m if it can; else somewhere on the tarmac.
    It starts close to the building's wall, with no other wall, fence or building between. Sheds don't count.
    A player flight is parked where such a building has a clean way to it, if there are enough such stands: some are fenced off from
    them all. Worked out once per base (`build/cache/ride_stands.json`; delete it to have it done again).
    The planned way is on its side's F10 map while it drives: orange to the jets, purple once it's empty.
    `uv run python -m tools.ride_check` checks this without DCS, `tools.road_test` in it.
  - **Mapping where rides start:** on the F10 map, put a mark with the text `ride start` where the
    Humvee should wait, and the server saves it for the nearest airbase (within about 3 nm).
    Chat confirms it, and the saved starts show on the F10 map as read-only marks reading
    `Ride start (<base>, saved)`. A base can have several, one per ramp; each ride uses the one
    nearest its jets. A `ride start delete` mark removes the saved start nearest it (within
    500 ft), and changing a saved mark's text to anything else removes that one. You can delete
    your own marks afterwards: the saved starts stay. They're kept in `data/ride_starts.json`
    (theatre, then airbase), which is meant to be committed with the rest of the data.
    The map doesn't open by itself for a player whose ride is coming (client script 25: the server
    says so as they connect). Nobody has to press anything: after the reload, a committed player who picks blue
    spectators waits on the map (the "briefing room"; chat says when the ride comes) and is
    boarded by themselves when Fly opens, 20 min before take-off; Fly does the same by hand, from the 3D briefing room
    too (since 2026-12-27: they're moved to spectators, then into the Humvee; nobody is taken out of the room unasked). The
    first of a flight starts its ride: a Humvee at the start, the player's view in its passenger seat. It waits 15 s for the
    rest of the flight (each Fly boards too, up to three), then drives to the row of jets. It stops beside each nose, nearest first,
    putting each rider into their own jet and stopping a moment at the others, then drives
    straight on and is removed 250 m later. A Fly after it has left goes straight in. A seat's
    stand-in goes just before its player is put in; the AI seats' go with the first player (they
    spawn with them), all of them when the flight takes off or goes to the AI.
  - **In the jet:** the Client group is the flight from its first birth: take-off, landing and
    losses count as for any flight. It's never despawned while players are in it; landed and shut
    down, it's recovered and the players leave when they like. Players leaving on the ground give
    the jets back (the flight waits for them again); leaving in the air counts as coming home.
  - **Deadline:** nobody in by 10 min after take-off, or a loaded mission without the flight's
    group: it goes to the AI (its slots close, its seats empty) and flies as any other flight.
- **Opens by itself** when the player becomes a blue spectator, about a second after the slot
  screen has gone (or as soon as the first map arrives); for the host, once the slot screen is
  closed (its game is paused until then). Never in a jet (version 16, after Run 28: Fly's move into
  the cockpit opened it there), and getting into one cancels an opening on its way.
  `AUTO_OPEN_MAP` in the client script.

## Settings

Your settings go in `config/campaign.toml`, a copy of `config/campaign.example.toml` that git leaves alone. A setting it
doesn't have gets the default below (all of them, without the file), so after an update look in the example for new ones.

`[server]`:

| Key | Default | |
|---|---|---|
| `host`, `port` | `127.0.0.1`, `7341` | Where the bridge listens. |
| `save` | `build/saves/campaign.json` | |
| `autosave_s` | `30` | Real seconds between saves. |
| `status_s` | `60` | Real seconds between console status lines. |
| `slot_sides` | `[0, 2]` | Sides players may take: 0 spectators, 1 red, 2 blue. |
| `map_refresh_s` | `30` | Real seconds between war map refreshes (at least 5). |
| `map_live_s` | `3` | Real seconds between war map refreshes while it's open on a player's screen (client script 36); 2 to `map_refresh_s`. |
| `saved_games` | `""` | DCS's Saved Games folder on this PC, the one with `Logs` and `Missions` in it. `""`: on Windows `Saved Games\DCS` in your user folder. |
| `mission_template` | `""` | The .miz the session mission is built from (it needs a player aircraft to copy). `""`: `a2a.miz` in Saved Games' Missions, as the test missions. |
| `missions_dir` | `""` | Where the session mission is written; must be under Saved Games' Missions, where the Hooks load it from. `""`: `Missions/campaign-dev`. |

| `ride_to_jet` | `true` | Fly as a ride in a Humvee to the jets, for players with client script 24 or later. |
| `ride_kmh` | `50` | The Humvee's speed (5 to 80). |
| `field_camps` | `true` | Each formation standing in DCS near players has its camp behind it: tents, a command post, trucks, fuel and ammunition, as much as its supply (item 44). |
| `vehicle_wrecks` | `true` | Vehicles destroyed in DCS leave their wrecks in later missions: all of them for a day near airfields, industrial sites and depots, half of them for five days elsewhere; and aircraft destroyed on the ground at an airfield, for a day, on their parking spots (item 15). |
| `depot_yards` | `true` | Each army depot near players has its yard: containers, fuel, ammunition, trucks, guard posts. Stock it's short of shows as wrecks; destroying more costs it stock (item 44). |
| `supply_convoys` | `true` | Formations more than 10 km from their supply get it by road in supply columns of trucks, every 6 h: in DCS near players, and targets (item 44). |
| `darkroom` | `true` | After a strike, BAI, SEAD or DEAD flight is committed, the host's DCS photographs its target in a darkroom mission for a kneeboard page (item 50; client script 37 on the host). |
| `darkroom_fov` | `80` | The darkroom camera's field of view across the screen, in degrees, for drawing on the photos (Run 77: 80 after DCS's zoom reset). |
| `briefing_room` | `true` in `config/campaign.example.toml` (`false` if your file doesn't have it) | A 3D briefing room in every mission: see [the briefing room](#the-briefing-room). Every player needs the mod. |
| `srs` | `""` | The SRS server's address, `127.0.0.1` or with a port, `127.0.0.1:5002`: [GROUND's voice](#grounds-voice). `""`: only the text. |
| `srs_voice` | `en_US-joe-medium` | The voice, one of [Piper's](https://rhasspy.github.io/piper-samples); downloaded to `build/voices`. |
| `awacs_voice` | `false` | [The AWACS's voice](#the-awacss-voice) over SRS. |
| `srs_awacs_password` | `""` | For it, only if the SRS server has coalition security on: its External AWACS Mode password for blue. |
| `god_view` | `false` | The war map and kneeboards show the enemy's struck targets as they are, not as blue believes them (item 28). With `god_view_toggle`, where each player starts. |
| `god_view_toggle` | `false` | A God view button on the war map (client script 34) and on the briefing room's Utility tab switches god view for each player. |

### Players' squadrons

`[squadrons]` picks the airframe of each squadron players can fly, for a **new** campaign: `squadron_1 = "JF-17"`. A campaign that's
under way keeps its squadrons, and the server's log says so if the settings differ; start over with `--new`. `""` leaves the scenario's.

In `southern_syria`: squadron 1 is F-16Cs (16 aircraft), 2 F/A-18Cs (12), 3 A-10Cs (12) and 4 F-15Es (12). A squadron with another
airframe keeps its bases and its number of aircraft; its name and missions follow the airframe. Several may have the same one.

| Airframe | Flies |
|---|---|
| `F-16C`, `F/A-18C`, `JF-17` | CAP and escort, strikes and DEAD, CAS and BAI, SEAD, recon |
| `F-4E` | CAP and escort, strikes and DEAD, CAS and BAI, SEAD (Shrikes) |
| `F-14B` | CAP and escort, strikes and DEAD, recon (TARPS) |
| `M-2000C` | CAP and escort, strikes (plain bombs) |
| `AV-8B` | CAS and BAI, strikes and DEAD |
| `A-10C` (the A-10C II) | CAS and BAI |
| `F-15E` | Strikes and DEAD |
| `F-15C` | CAP and escort |

Nothing makes up for a job no squadron can do: without any of the SEAD airframes there's no SEAD, and strikes into SAM cover mostly
aren't flown. The log warns of it when the campaign starts. The AI's own squadrons (F-15Cs, AWACS, tankers) stay.

What only some airframes have: changing the loadout on the whiteboard, and the jet's picture there (F-16C, F/A-18C, A-10C, F-15E); waypoints
and threats in a data cartridge (F/A-18C; the F-16C threats only). The others take the mission's route and their stock loadout. Of these,
only the scenario's own four are set up in DCS so far; the rest are untested there. How they're tabled: `campaign/airframes.py`.

`[bubble]` is in [bubble](bubble.md). Unknown keys and sections are an error.

## Checked locally (2026-11-20)

Against a fake mission and Hooks over TCP (no DCS):
- The scenario was set up on the first connection, and the Hooks got their slot rules.
- The formations within 20 nm of the player spawned.
- Each flight launched: Red Ferry from its air start, Blue CAS on the ramp at +5 min, and Blue
  Ferry in the engine first, then in DCS as it came near.
- Over 240 ticks (12 min of model time), the save was written on connect, disconnect and stop.
- A restart with a new mission run took everything back into the engine and respawned it.
- A save from another scenario was refused.
