# Bubble: aggregated vs spawned ground forces

The campaign state is the truth. A DCS group is a temporary projection of a `GroundUnit`, and it exists only while a player could see it, shoot it, or be shot by it.

| Module | Role |
|---|---|
| `campaign/bubble.py` | Pure planner: which formations should be spawned now |
| `campaign/ground_spawn.py` | `GroundUnit` → `spawn_group` payload (formation layout, names, country) |
| `campaign/spawner.py` | `GroundSpawner`: runs the plan through the bridge and folds DCS results back into the state |
| `campaign/catalog.py` | Air-defence ranges, SAM core types, side → country |

## Rules

- **Observers:** every player aircraft from telemetry. Each observer also has a look-ahead point (`lookahead_s`, 60 s along its velocity), so fast jets don't outrun the bubble.
- **Spawn and despawn distances** are set in `config/campaign.toml` (`[bubble]`, in nm). A formation spawns when a player comes within its spawn distance, and despawns only once every player is beyond its despawn distance. The despawn distance must be at least the spawn distance; the gap stops flicker at the edge.
  - **Ordinary formations:** `ground_spawn_nm` (20) and `ground_despawn_nm` (25).
  - **Garrisons** of towns and airbases (see [ground war](ground-war.md)): `garrison_spawn_nm` (8) and `garrison_despawn_nm` (10). There is one per town, mostly infantry, so at 20 nm they would fill the budget.
  - **Anything with air defences:** its missile range plus `sam_spawn_margin_nm` (10) or `sam_despawn_margin_nm` (15), or the ground distances if those are larger. An SA-11 (18.9 nm) spawns at 28.9 nm, so it's up and searching before a player enters its envelope.
- **Dwell:** a fresh spawn stays at least `min_dwell` (90 s).
- **Combat pin:** a formation that kills or loses a unit stays spawned for 180 s.
- **Budget:** `max_units` (300) live vehicles.
  - Candidates are ranked by distance ÷ spawn distance.
  - At most `max_spawns_per_tick` (4) spawn per tick, to spread out frame hitches.
  - When over budget, the least relevant formation that is neither pinned nor young is shed first.
- **No players:** everything despawns once its dwell has passed, so an empty server runs the whole war aggregated.

## Losses

- `unit_killed` for `gu:<id>#<n>` decrements the composition, once per DCS unit name per spawn.
- On despawn, DCS's `survivors` replace the composition. Every unit name not in `alive` counts as already dead, so a kill event queued behind the despawn ack is ignored rather than counted twice.
- A formation with no vehicles left is destroyed. DCS removes the group itself.

## Field camps

`campaign/camps.py` (backlog item 44, `[server] field_camps`). Each manoeuvre formation (armour,
mechanised, infantry, artillery) and SAM battery that's in DCS and standing still, with a player
within its ground spawn distance, has its camp behind it as statics (`st:camp_<id>#<n>`). For
the army it's tents, a command post, a generator, supply trucks, a fuel truck, fuel pens and an
ammunition dump, in one of two layouts. A SAM battery gets a tent, a generator, a fuel truck and
a supply truck.

- **Where:** beyond the formation's outermost vehicle, away from the objective it's attacking;
  for a formation deployed on its objective's edge, back towards the objective's middle; else a
  way picked by the campaign's seed. DCS checks the ground (`clear_spots`). If there's none
  clear, it tries half right, half left, right and left, then leaves the camp out.
- **Goes** when the formation leaves DCS, moves off (a route, or its middle 300 m away), or every
  player is past the ground despawn distance. Laid one at a time, nearest a player first.
- **Its stock is the formation's supply** (`GroundUnit.supply`): only that share of the fuel
  pens, ammunition dump and trucks is laid. Each one destroyed costs the formation 1/N of its
  supply (N: the full stock), with a news line. A campaign flight's kill there is a strike on
  the formation for its side's intel (struck, result unknown).

## Depot yards

`campaign/depots.py` (item 44, `[server] depot_yards`). Each army depot (a `DEPOT` objective: the
map's military bases) with a player within the ground spawn distance has its yard laid round it
as statics of the side holding it (`st:depot_<id>_<n>#<k>`): a fuel farm, two container yards,
an ammunition dump, crate stacks, a truck park and two guard posts. Each piece is put on clear
ground (`clear_spots`, at most 12 checks, two a ring), on rings out to 560 m round the depot's middle;
one that finds none is left out. The yard goes once every player is past the despawn distance,
or when the depot changes hands.

- **Its stock** (the containers, fuel tanks and pens, ammunition dumps and bunkers, trucks) is
  the depot's: as much of it as the depot is short of is laid as wrecks, those destroyed in DCS
  first. Each one destroyed costs the depot 1/N of its stock, with a news line; a campaign
  flight's kill there is a strike on the depot for its side's intel.

Supply columns (`SUPPLY` formations, [ground war](ground-war.md)) spawn and drive like any
formation. A delivered one goes from DCS at its destination.

## Reconciliation

- **New run** (mission restarted): every SPAWNED formation becomes AGGREGATED. The next tick respawns what's in range, with its losses.
- **Same run, reconnect:**
  - SPAWNED formations missing from `hello.spawned` become AGGREGATED; replayed kill events still apply.
  - `gu:` groups that DCS has but the engine doesn't know about are despawned as orphans.
- **Missing from telemetry** two reports in a row: aggregated.
- **Failed spawn:** retried after 60 s. If the failure was "already exists", that group is removed as an orphan first.

## Verified in DCS (2.9.31, 2026-11-16)

Everything in Run 3 of `testing-in-dcs.md` passed:
- spawn and despawn by distance, with hysteresis;
- loss counting, with no double counts, and losses persisting through a respawn and a mission restart;
- the combat pin;
- the SA-6 spawning outside its envelope.

The Hornet data cartridge loads its waypoints after the MUMI transfer.

## Not done yet

- **Movement.** Spawned formations hold position; nothing gives them a route from their `GroundOrder`. Aggregated movement belongs to the ground-war simulation.
- **Terrain checks.** Layouts are not checked for water or buildings. A `query` for `land.getSurfaceType` would let the engine nudge positions.
- **AI-only fights.** Only players are observers. Two AI forces meeting far from players need abstract resolution, or the AI flight involved could be added as an observer.
- **Flights.** AI flights are always spawned by the ATO for now. A flight bubble (aggregating AI flights far from players) is a later step.
- **Shots.** The bridge doesn't forward `S_EVENT_SHOT`, so a SAM that fires without killing anything isn't pinned. Its despawn radius is far outside its envelope, so this should be harmless.
- **SAM emission control.** A SAM spawns radiating: its search radar comes up as soon as it's spawned, 5 nm or more outside its missile range. In the 2026-11-16 test, the SA-6 locked the player almost immediately at about 16.9 nm. Real sites, and BMS, keep radars dark or radiate on a schedule, so a pilot can't count on the RWR to tell them where a SAM is. To do:
  - Give each air-defence site a doctrine in the campaign model: always on, on a schedule (on/off windows, randomized per site), or ambush (dark until a target is within a fraction of its range).
  - Apply it after the spawn: set the group's alarm state to GREEN (dark) or RED (radiating) from a timer, or set emissions directly where the unit supports it.
  - The site keeps its on/off state across spawns, so its timetable doesn't restart every time it spawns.
  - Despawning a radiating site resets nothing in the campaign model.
  - A HARM shot (needs `S_EVENT_SHOT`, see **Shots**) can make a site shut down for a while.
