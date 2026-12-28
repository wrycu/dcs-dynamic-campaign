# Scenarios

The scenario layer (roadmap D3): a campaign's starting state, authored on top of a map layer
([theater](theater.md)). A scenario is `data/scenarios/<name>.toml`; `campaign/scenario_file.py`
reads it and builds the starting `CampaignState`.

```bash
python3 -m campaign.scenario_file southern_syria          # check it; picture: build/scenarios/southern_syria.png
python3 -m campaign.server --new --scenario southern_syria   # play it
```

## The file

| Key | |
|---|---|
| `name`, `title`, `description` | |
| `map` | The DCS terrain; its map layer is `data/theaters/<map>/map.json`. |
| `magvar` | Magnetic variation (degrees east), for the bearings below. |
| `[area]` | `center` (an objective id) and `radius_nm`: objectives within are in play; the rest of the map is outside the war. |
| `[sides.blue]`, `[sides.red]` | `name`, and `countries`: each side holds the objectives in its countries (from the map layer). Objectives in any other country are neutral. `posture`: `"attack"` or `"defend"` (the ground commander, [ground war](ground-war.md)); `goal`: the objective an attacker drives towards. `air`: the air posture, `"offensive"`, `"defensive"` or `"cautious"` (the planner, [planner](planner.md)); by default offensive for an attacker and defensive for a defender. `replacements_per_day`: new aircraft a day for the side's squadrons, each to the one furthest below its starting strength (campaign/replacements.py; default 0). `vehicles_per_day`: new vehicles a day for its worn ground formations ([ground war](ground-war.md); default 0). Both read again each time the server starts, so it can be changed for a campaign under way. |
| `[owners]` | Hand overrides: objective id = `"blue"` or `"red"`. |
| `[[squadrons]]` | `id`, `name`, `side`, `type` (DCS aircraft type), `base` (an airbase objective id the side holds, or a list of them: one per campaign; squadrons may share one), `aircraft`, `pilots` (default: aircraft), `roles` (CAP, CAS, STRIKE, SEAD, RECON; AWACS or TANKER for support squadrons, campaign/support.py), `player` (players can fly it; the operator can [give it another airframe](server.md#players-squadrons)). A squadron added to the scenario later joins a running campaign at its next start, if its side still holds its base. |
| `[[formations]]` | Hand-placed ground forces: `side`, `at` (an objective id, or a list of the side's objectives: where it stages, one per campaign), optionally `brg_nm = [magnetic bearing, nm]` from it, `templates` (one formation each, `campaign/templates.py`), `name`, `order` (default `DEFEND`). |
| `[[deployments]]` | Some of a side's army out of its military sites before the war: `side`, `count` (how many formations), `to` (objectives the side holds: one each, different ones while there are enough), `roles` (default `["armor", "mech"]`). Which formations and which places, per campaign. |
| `[rules]` | Routine placements, below. |
| `[victory.blue]`, `[victory.red]` | How the war ends (below). Without them it never ends. |

Several formations at one place are spread out (1.5 km, 2.1 km, 2.6 km... from it, at even
angles), and never on water. The map layer doesn't know where buildings stand, so in DCS each
vehicle moves before its first spawn to the nearest clear ground (up to 1 km away;
`campaign/spawner.py`, siting): the picture shows where the scenario puts the formations, not
those final spots.

## Each campaign its own

A new campaign's id is its seed (`CampaignState.seed`, `campaign/variety.py`), so two campaigns
of one scenario don't start or open the same way:

- **Where things start:** each list in `at` or `base` gives one option per campaign (a side's
  formations take different staging areas while they can), and `[[deployments]]` pick their
  formations and places. Not random placement: only the places the scenario lists. Checked or
  drawn on its own (`python3 -m campaign.scenario_file`), a scenario takes the first of each.
- **Which targets first:** the goal and the kind of work stay; among similar targets, each
  campaign leans its own way, the same all campaign: the planner's task scores by up to 20%
  either way (`planner.LEAN`: which SAM site, airbase or column first), the ground commander's
  choice of objective by up to a priority point (`ground_war.LEAN`).
- **The war's dice:** the ground fights, air combat and routes' sides roll from the seed too.

A save from before seeds takes its campaign's id as its seed when it next starts (its units
stay where they are).

## Rules

- `military_sites = true` (default): every red military site in play gets formations by what its
  name says: air defence regiments (SyADF) an SA-3 and an SA-6; artillery two artillery
  battalions; an armoured division two tank and a mechanised battalion; another division, a
  brigade or a regiment a tank and a mechanised battalion; a training ground an old (T-55) tank
  battalion. (`SITE_RULES` in `campaign/scenario_file.py`.)
- `airbase_defence = { red = [...], blue = [...] }`: templates at every airbase a side holds.
- `city_defence = { red = { min_priority = 3, templates = [...] } }`: templates at every town of at
  least that priority.
- `garrisons = true` (default): every town and airbase starts with local troops, more in bigger
  towns ([ground war](ground-war.md)).

## How the war ends

`[victory.<side>]` lists the side's ways to win; the first met by either side ends the campaign
(`campaign/victory.py`, backlog item 19):

| Key | The side wins when... |
|---|---|
| `hold` | it holds every one of these objectives (ids in play). |
| `enemy_army_below` | the enemy's manoeuvre vehicles (tanks, mechanised, infantry, artillery; not SAMs, AAA or garrisons) fall below this share of its start, e.g. `0.4`: its army is broken. |
| `after_days` | the war has run this many campaign days: it held out. |

The starting armies and objectives are kept in the save on its first run, so editing the scenario
later doesn't move them. What happens at the end is in [server](server.md#the-end-of-the-war).

## Templates

`campaign/templates.py`: what a battalion of each kind is, in DCS types. Red: `red_tank_bn`
(T-72), `red_old_tank_bn` (T-55), `red_mech_bn`, `red_art_bn`, `red_sa2`, `red_sa3`, `red_sa6`,
`red_sa11`, `red_sa8`, `red_aaa`, `red_ewr`. Blue: `blue_tank_bn`, `blue_mech_bn`, `blue_art_bn`,
`blue_hawk`, `blue_avenger`.

## Southern Syria

The first scenario (D2: superpower vs minor country), decided 2026-11-24: a US-led coalition
flying from Jordan and Israel against Syria, with the front at the borders.

- 90 nm around Khalkhalah: southern Syria up to the Homs gap, northern Jordan, northern Israel,
  and Lebanon (neutral). 308 objectives in play: blue 120, red 140, neutral 48.
- Blue: F-16C, F/A-18C, A-10C and F-15E for players, F-15C; 64 aircraft; each squadron at one of
  two or three Jordanian and Israeli bases per campaign (by default Muwaffaq Salti, Prince
  Hassan, King Hussein Air College, Ramat David, Ramat David). Three US brigade combat teams on
  the Jordanian border (each at one of Ramtha, Et Turra, Irbid, King Hussein Air College) and the
  IDF 7th Armoured Brigade (Merkavas) below the Golan (Qiryat Shemona or Hatzor HaGlilit); 12 manoeuvre and 4 artillery battalions. Hawks at
  the forward bases, Avengers at every airbase. 31 formations, 250 vehicles. It attacks towards
  Damascus.
- Red: MiG-29, MiG-23, MiG-21, Su-22, Su-24 (by default Sayqal, Al-Dumayr, Khalkhalah,
  Tha'lah, Shayrat; each one of three per campaign); 42 aircraft. Around Damascus three SA-2s,
  three SA-3s and an SA-11; three SA-6s in the south, each at one of three towns; early warning
  on Mount Hermon, at Ad Dumayr and Busra; brigades at every SAA site, four of their battalions
  sent south before the war (to four of eight towns behind the front). 103 formations, 856 vehicles. It defends.
- The end: the coalition wins by taking Damascus; Syria wins by holding out 30 days, or if the
  coalition's army falls below 40% of its start (asked for 2026-12-13).
- The front: 4 links (the Ramtha–Daraa crossings and Kiryat Shmona). The Golan has few towns big
  enough to be objectives; edits to the map layer can add some.

The ground war runs from the start ([ground war](ground-war.md)); nothing plans air missions yet:
that's the planner (item 2).
