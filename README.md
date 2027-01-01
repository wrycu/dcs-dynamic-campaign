# DCS dynamic campaign

A dynamic campaign for DCS World in the style of Falcon BMS: co-op players on blue against an AI red side, in a war
that carries on between missions. The engine is Python; thin Lua scripts connect it to DCS.

**Contents:** [Players](#for-players) · [Server operators](#for-server-operators) · [The 3D briefing room](#the-3d-briefing-room) ·
[More documentation](#more-documentation) · [Credits](#credits)

The project is still in development.

## For players

**Set up (once)**

1. Download [`campaign_client.lua`](lua/client/campaign_client.lua) (on GitHub: open it, then "Download raw file")
2. Put it in `Saved Games\DCS\Scripts\Hooks`, in your Windows user folder. Make the `Scripts` and `Hooks` folders if they aren't there
3. Set up [the 3D briefing room](#the-3d-briefing-room), which you play from
4. Restart DCS

The script does nothing in single player. To remove it, delete the file.

## For server operators

The campaign server is a Python program that runs **on the same PC as the DCS that hosts the mission**. DCS connects to it on port 7341,
only inside that PC, so don't open that port to the internet.

**You need**

- DCS World with the Syria map
- [The 3D briefing room](#the-3d-briefing-room)'s mod, set up on this PC
- [uv](https://docs.astral.sh/uv/getting-started/installation/), which manages Python and dependencies

**Set up (once)**

1. **Get this project:** with `git clone https://github.com/wrycu/dcs-dynamic-campaign.git`, or on GitHub Code > Download ZIP and unpack it
    * Run every command below in PowerShell or Bash in the project's folder
2. **Install Dependencies** `uv sync`
    * You may need to open a new PowerShell/Bash window for `uv` to be usable
3. **Make your settings file:** `copy config\campaign.example.toml config\campaign.toml`
    * It's yours to change: updates to this project leave it alone
4. **Copy the script** into DCS's Hooks folder. If you'll play from this device, you'll need to run through the player setup as well
    * `copy lua\hooks\campaign_hooks.lua "$HOME\Saved Games\DCS\Scripts\Hooks"`
    * On a dedicated server, leave `campaign_client.lua` out: it's for PCs that somebody plays on. Its briefing room is set up differently too:
      [On a dedicated server](#on-a-dedicated-server)
    * If DCS or its Saved Games folder isn't in the usual place (a dedicated server's is often `DCS.dcs_serverrelease`), set `dcs_dir` and
      `saved_games` in `config\campaign.toml`
5. **Let missions connect to the campaign server.** Open `Scripts\MissionScripting.lua` in DCS's own folder (usually
   `C:\Program Files\Eagle Dynamics\DCS World`) with a text editor run as administrator, and keep a copy of it. Put `--` in front of these two lines, and leave the others:
   ```lua
   --_G['require'] = nil
   --_G['package'] = nil
   ```
   * **This weakens a DCS safety measure:** any mission you run on this PC, including ones from servers you join, could then run programs
   on your PC
   * This will need to be done after every DCS update

**Run it**

1. Start the campaign server, and leave its window open:
   ```powershell
   uv run python -m campaign.server --scenario southern_syria
   ```
2. In DCS: **Multiplayer > New server**, and host `Missions\campaign-dev\campaign-southern_syria.miz` from your Saved Games folder
3. The campaign server's window should show `HELLO mission` and `HELLO hooks`. Players can now join, and it loads each next mission by itself

**Pick the players' squadrons:** before you start a campaign, open `config\campaign.toml` in a text editor and give any of `squadron_1` to
`squadron_4` another airframe, such as `squadron_1 = "JF-17"`. The choices are listed there. A campaign that's under way keeps its
squadrons: add `--new` to the command above to start over (the old save is kept).

All settings and options can be found here: [docs/server.md](docs/server.md).

## Ground on the radio (optional)

Ground gives players the way to the runway as text. To hear it, and ask it by voice, over [SRS](http://dcssimpleradio.com), on the airfield's tower frequency: run an SRS
server, open `config\campaign.toml`, set `srs = "127.0.0.1"` (or its address, if it's on another PC), and start the campaign server again. What players can
say: [docs/comms.md](docs/comms.md). More: [docs/server.md](docs/server.md#grounds-voice).

## The 3D briefing room

Everyone plays from a ready room inside DCS, with the war on its projector screen and a whiteboard to pick flights and loadouts on. It needs the
[VNAO Ready Room](https://www.digitalcombatsimulator.com/en/files/3310351) mod, **with our changes, on the server's PC and on every player's**. A player
without the mod can't join. It works for the
hosting player and for a player on a dedicated server; several players at once haven't been tested yet.

**On each PC that somebody plays on**

1. Install the mod from the link above into `Saved Games\DCS\Mods\aircraft`, so that there's a `VNAO_Ready_Room` folder in it
2. Players: install uv and get this project, as in the operators' steps 1 and 2. You also need `campaign_client.lua`, as above
3. Close DCS, then in the project's folder:
   ```powershell
   uv run python -m tools.room_install
   ```
   * It uses `saved_games` and `dcs_dir` from `config\campaign.toml`, if that's there and has them, or else DCS's usual folders. For others add
     `--saved-games "D:\Saved Games\DCS"` or `--dcs "D:\DCS World"`
   * Do this again after an update of this project, and **restart DCS**: it only reads the mod as it starts

### On a dedicated server

The room only exists while somebody's in its first seat. So that it doesn't vanish whenever that player goes to their jet, a dedicated server sits
there itself. DCS crashes doing that unless two things are off on the server, which `--server` takes care of:

1. Install the mod into the server's Saved Games folder, as above
2. Set `saved_games` and `dcs_dir` in `config\campaign.toml` to the server's folders, if you haven't yet. Stop DCS, then in the project's folder:
   ```powershell
   uv run python -m tools.room_install --server
   ```
   * The room has no screens, radio or sounds on the server. Players' PCs aren't affected: each draws its own
   * **DCS's built-in voice chat is switched off** on this server, for everybody, in `Config\pluginsEnabled.lua` in its Saved Games. SRS isn't affected
   * Don't use `--server` on a PC that somebody plays on: they'd see no map and no whiteboard. `--undo` takes it all back
3. Start DCS, and look in the server's `Logs\dcs.log` for both of these:
   ```
   plugin: SKIPPED 'VoiceChat': disabled by user
   set up to sit in the briefing room
   ```
4. Join. The first player waits about 6 seconds longer for the room, and the campaign server's log says `the server has the first seat`

If the second line isn't there, the server leaves the seat to a player. The room works then too, but whenever that player leaves it, the others are put
out and back in. If DCS crashes as the server sits down (after a DCS update, say), the campaign server doesn't try again until it's restarted.

## More documentation

- [Talking on the radio](docs/comms.md): what players can say, and when
- [The server](docs/server.md): settings, options and how it all works
- [Dedicated servers and more than one player](docs/audit-multiplayer.md): what's known to work, and what isn't yet
- [Roadmap](docs/roadmap.md) and [backlog](docs/backlog.md): what's planned and what's done

**Working on the code:** `uv run --group dev pytest -n auto` runs all the tests, several at a time. Those that run our DCS scripts
need the [LuaJIT](https://luajit.org) program (`luajit`) and are skipped without it. So do some of the tools that read data out of DCS (`tools/extract_*.py`).
The packages are in `pyproject.toml`: `uv add NAME`, or `uv add --group dev NAME` for one only developers need.

## Credits

### VNAO Ready Room

The 3D briefing room (in development) is **not our work**. It's the
[VNAO Ready Room](https://www.digitalcombatsimulator.com/en/files/3310351) mod by **Particleman, VNAO Simulations**
([forum thread](https://forum.dcs.world/topic/186044-vnao-vr-ready-room-mod)), which we took and modified. The room, its
3D model, textures, sounds, seats, flight model and slide screen are all theirs.

What we changed, starting from v0.181:

| File | Change |
|---|---|
| `Cockpit/Scripts/SlideScreen/device/SlideScreen.lua` | A line at the end that loads our script, which reads what the screen should show |
| `Cockpit/Scripts/SlideScreen/Indicator/init.lua` | Lines at the end that add our page, a live map drawn over the slides |
| `Views.lua` | Lines at the end: the first and the sixth seat are the same front-row chair, the briefer's podium is the last, all seats turned with the room, and the inside drawn 40 m behind the unit at ground level, instead of 120 m behind and 6 m below |
| `VNAO_Ready_Room.lua` | The same change of seats, so the pilot's is a chair |
| `Cockpit/Scripts/device_init.lua` | The slide screen's place, turned with the room; lines at the end that add a second screen over the whiteboard's picture. On a dedicated server: lines that leave out all screens and devices |
| `Cockpit/Scripts/clickabledata.lua` | A line at the end that loads our script, which makes the whiteboard and the map clickable |
| `Shapes/Cockpit_VNAO_Ready_Room.EDM` | The room turned 180 degrees about its middle, so the chairs face the way DCS faces the pilot; 644 invisible points added on the whiteboard and the slide screen, to click on |
| `entry.lua` | A far larger moment of inertia, so the room doesn't slowly topple over |

The scripts those lines load are ours and in this repository ([lua/room](lua/room)); `tools/room_install.py` makes the changes
and undoes them. An earlier test also changed the picture names in `Indicator/slide_page.lua`; that change isn't used any more.

The mod came without a license, so its rights stay with its authors, and this project's license doesn't cover it. None of its
files, original or modified, are in this repository: our tools make the changes to a copy of the mod you installed yourself.
Please get the mod from the link above, and don't pass on the modified files. VNAO Simulations isn't involved in this project
and doesn't endorse it, so please don't take problems with the modified version to them.

## License

This project's own code is under the [GNU General Public License v3](LICENSE).
