# DCS dynamic campaign

A dynamic campaign for DCS World in the style of Falcon BMS: co-op players on blue against an AI red side, in a war
that carries on between missions. The engine is Python; thin Lua scripts connect it to DCS.

- Running it: [docs/server.md](docs/server.md)
- What's planned and what's done: [docs/roadmap.md](docs/roadmap.md) and [docs/backlog.md](docs/backlog.md)

## Credits

### VNAO Ready Room

The 3D briefing room (in development, optional) is **not our work**. It's the
[VNAO Ready Room](https://www.digitalcombatsimulator.com/en/files/3310351) mod by **Particleman, VNAO Simulations**
([forum thread](https://forum.dcs.world/topic/186044-vnao-vr-ready-room-mod)), which we took and modified. The room, its
3D model, textures, sounds, seats, flight model and slide screen are all theirs.

What we changed, starting from v0.181:

| File, under `Cockpit/Scripts/SlideScreen` | Change |
|---|---|
| `device/SlideScreen.lua` | A line at the end that loads our script, which reads what the screen should show |
| `Indicator/init.lua` | Lines at the end that add our page, a live map drawn over the slides |

Those two scripts of ours are in this repository ([room_live_device.lua](lua/devtools/room_live_device.lua) and
[room_live_page.lua](lua/devtools/room_live_page.lua)). An earlier test also changed the picture names in
`Indicator/slide_page.lua`; that change isn't used any more.

The mod came without a license, so its rights stay with its authors, and this project's license doesn't cover it. None of its
files, original or modified, are in this repository: our tools make the changes to a copy of the mod you installed yourself.
Please get the mod from the link above, and don't pass on the modified files. VNAO Simulations isn't involved in this project
and doesn't endorse it, so please don't take problems with the modified version to them.

## License

This project's own code is under the [GNU General Public License v3](LICENSE).
