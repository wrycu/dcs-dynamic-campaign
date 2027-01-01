"""The campaign server: one engine process for a whole session (backlog item 6).

    python3 -m campaign.server --scenario khalkhalah [--config config/campaign.toml] [--save PATH] [--new]

It owns the campaign state and everything that changes it:
- the bridge, with the mission (events, telemetry, spawning) and the Hooks (players, slots);
- the ground bubble (``GroundSpawner``), the AI flights in DCS (``AirSpawner``) and the flight
  bubble (``AirBubble``, which also flies the flights that aren't in DCS);
- systems that plug in: the war simulation and the planner, when they exist (items 8 and 2);
- the scenario, which builds the starting state and may add its own displays;
- saving: loaded at startup, written while running and on stop (see docs/saves.md).

Each telemetry report (every 3 s) runs one tick, always in this order:
1. inputs: telemetry updates positions and players (events are applied as they arrive);
2. clock: the campaign clock advances by the DCS model time since the last tick, so a paused
   mission stops the war and time acceleration speeds it up (D1);
3. war: each system's ``advance(t0, t1)``, and the flights that aren't in DCS fly their routes
   (not once the war is over, item 19: the clock holds and nothing moves);
4. planning: each system's ``tick()``;
5. bubbles: flights recovered or aborted, flights and formations put into or taken out of DCS;
6. scenario: its ``tick()`` (displays and the like);
7. save, when ``autosave_s`` has passed and something changed.
A tick that is still running when the next report arrives makes that report skip its tick;
the clock catches up on the next one, up to ``MAX_STEP_S`` at once.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib
import importlib.util
import json
import logging
import math
import os
import signal
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

from .air import AirSpawner
from .air_bubble import AIRBORNE, MAX_STEP_S, AirBubble
from .seats import FLY_OPEN_S, LATE_S
from .bridge import Bridge, BridgeError, Connection
from .bubble import NM, attack_targets, strength
from .darkroom import HOST_ID
from .debrief import DEBRIEF_VERSION, Debriefs
from .diverts import Desk, Diverts
from .history import History
from .pilots import PilotRecords
from .flight_spawn import Takeoff
from .ghosts import Ghosts
from .parts import PARTS_VERSION, parts
from .parking import FIGHTER_SPOTS, Size, Stand, pick_together, size_from, stands_from, usable_spots
from .messages import Message, Messenger, Precedence, Station
from .model import CampaignState, Flight, FlightState, GroundRole, GroundUnit, Pos, Side, SpawnState, Squadron, Theater
from .persist import Autosave, SaveError, Snapshot, load
from .protocol import Envelope, Hello, Src, as_list
from .package_calls import PackageCalls
from .push import Pushes
from .radio import CampaignRadio
from .skyeye import SkyEye
from .reactions import Reactions
from .session import Session
from .settings import Settings, SettingsError, dcs_dir, load_settings
from .wrecks import clear_of
from .spawner import GroundSpawner
from .victory import Result
from . import comms as comms_mod
from .weather import CampaignWeather, climate_for
from .room import BriefingRoom
from .picture import Picture
from .roster import Roster

log = logging.getLogger("campaign")

DEFAULT_CONFIG = Path("config/campaign.toml")
DEFAULT_LOG = Path("build/logs/server.log")
VOICES = Path("build/voices")         # downloaded (campaign/radio.py)
SKYEYE = Path("build/skyeye")         # downloaded too (campaign/skyeye.py)
SKYEYE_LOG = Path("build/logs/skyeye.log")
STOP_WAIT_S = 3.0        # for a running tick, when the server's stopped
FIRST_WAIT_S = 6         # DCS's scripts reconnect every 5 s: by then it's known whether it has a mission open
FIRST_TRIES = 20         # how often it's asked again, FIRST_WAIT_S apart, while it has
AIRBASES_CACHE = Path("build/cache/airbases")   # DCS's airbases, per map, for previews (tools/kneeboard_preview.py)


class System:
    """Something that runs the war each tick: the ground war, the planner. All methods optional.

    ``name`` keys its saved bookkeeping in the save file's ``extra``."""
    name = "system"

    def export(self) -> dict[str, Any]:
        return {}

    def restore(self, data: dict[str, Any]) -> None:
        pass

    def on_hello(self, hello: Hello, new_run: bool) -> None:
        pass

    def on_event(self, data: dict[str, Any]) -> None:
        pass

    def advance(self, t0: float, t1: float) -> None:
        """Run this part of the war from campaign time ``t0`` to ``t1`` (seconds)."""

    async def tick(self) -> None:
        pass


class Scenario:
    """A campaign's starting state, and anything it adds on top (displays, menus, test aids).

    A scenario module in ``campaign/scenarios/`` defines ``make() -> Scenario``."""
    name = "empty"
    theater_map = ""
    magvar = 0.0       # magnetic variation on the map, degrees east: bearings shown to pilots are magnetic
    home = ""          # the airbase ghost bearings (--ghost BRG/NM) are measured from
    theater: Theater | None = None   # the map layer, if the scenario uses one (squadron bases are objective ids)
    title = ""         # the campaign's name
    side_names: dict = {}   # Side -> what players call it, e.g. "Coalition"
    announce = False   # also show flight and formation changes as DCS messages (test scenarios)
    start = None       # the war's first date and time (a datetime): the campaign's calendar; None: the first mission's

    def base_mission(self, engine: Engine) -> dict[str, Any]:
        """The patcher's parameters for the campaign's base (campaign/base_mission.py), for every
        mission the server builds; none: the skeleton as it is."""
        return {}

    def new_state(self, seed: str = "") -> CampaignState:
        """A new campaign's state; ``seed`` (its id) makes it unlike other campaigns (campaign/variety.py)."""
        return CampaignState(theater_map=self.theater_map, clock=0.0, sides={}, seed=seed)

    def choose_airframes(self, picks: dict[int, str]) -> None:
        """Before ``new_state``: the airframes the settings give its player squadrons (number from 1 -> name)."""
        log.warning("[squadrons] settings not used: scenario %s has no squadrons to choose for", self.name)

    def squadrons_kept(self, state: CampaignState, picks: dict[int, str]) -> list[str]:
        """A loaded campaign's player squadrons that fly something else than the settings say, in words."""
        return []

    def systems(self, engine: Engine) -> list[System]:
        return []

    async def setup(self, engine: Engine) -> None:
        """Once per campaign, on the first mission connection (DCS can be queried): fill the state."""

    async def on_mission(self, engine: Engine, new_run: bool) -> None:
        """On every mission connection, after ``setup``: e.g. warehouse stock, drawings, menus."""

    def on_event(self, engine: Engine, data: dict[str, Any]) -> None:
        pass

    async def tick(self, engine: Engine) -> None:
        pass


def load_scenario(name: str) -> Scenario:
    try:
        module = importlib.import_module(f"campaign.scenarios.{name}")
    except ModuleNotFoundError as e:
        if e.name != f"campaign.scenarios.{name}":
            raise
        raise SystemExit(f"no scenario {name!r} (looked for campaign/scenarios/{name}.py)") from None
    return module.make()


FAST_STEP_S = 300.0   # the most campaign time one tick moves in fast time (64x: about 3 s of DCS's)
FLY_RELOAD_S = 120.0  # fast time stops this long before Fly opens for a committed flight, for the mission to load at that time
FLY_SLACK_S = 60.0    # not for less than this: its pilots' clocks are near enough
TIME_SLACK_S = 15 * 60   # a mission whose clock is further than this from the campaign's is reloaded at the campaign's


class WarClock:
    """Turns DCS model time (telemetry ``t``) into campaign time steps."""

    def __init__(self) -> None:
        self.last_t: float | None = None

    def reset(self) -> None:
        """A new mission run: its model time starts again from 0."""
        self.last_t = None

    def step(self, t: float) -> float:
        """DCS model time since the last step (at most MAX_STEP_S); the engine multiplies it by the
        war's speed."""
        if self.last_t is None or t < self.last_t:
            self.last_t = t
            return 0.0
        dt = min(t - self.last_t, MAX_STEP_S)
        self.last_t = t
        return dt


class Engine:
    def __init__(self, settings: Settings, scenario: Scenario, snap: Snapshot | None = None, *,
                 save_path: Path | None = None, mission_call=None, hooks_call=None,
                 ghosts: list[str] | None = None) -> None:
        self.settings = settings
        self.scenario = scenario
        self.ghosts = Ghosts(ghosts or [])   # test aid: fixed points the bubbles treat as players
        # This campaign, in every mission built for it (campaign/base_mission.py ``marker``), so its
        # missions can be told from others'; a new campaign (no save) replaces any mission that isn't
        # its. Also its seed (campaign/variety.py): where units start, which targets go first.
        extra = snap.extra if snap else {}
        self.campaign_id = str(extra.get("campaign_id") or uuid.uuid4().hex[:12])
        picks = getattr(settings, "squadrons", None) or {}
        if picks and snap is None:
            scenario.choose_airframes(picks)
        self.state: CampaignState = snap.state if snap else scenario.new_state(seed=self.campaign_id)
        if picks and snap is not None and (kept := scenario.squadrons_kept(self.state, picks)):
            log.warning("[squadrons] settings are for new campaigns; this one keeps %s (--new starts over)", ", ".join(kept))
        if not self.state.seed:   # a save from before seeds
            self.state.seed = self.campaign_id
        self.bridge: Bridge | None = None
        self._mission_call = mission_call
        self._hooks_call = hooks_call
        cfg = settings.bubble
        self.ground = GroundSpawner(self.state, self.mission_call, cfg, clock=self.now, on_change=self._ground_changed,
                                    targets=self.flight_targets)
        self.mission_run = ""   # the DCS mission running (its bridge's run id)
        self.air = AirSpawner(self.state, self.mission_call, clock=self.now, notify=self._flight_note)
        self.air_bubble = AirBubble(self.state, self.air, cfg, base_pos=self.base_pos, takeoff_for=self.takeoff_for)
        self.air_bubble.prepare = self.prepare_flight
        self.air_bubble.on_held = self.held_flight
        self.systems: list[System] = scenario.systems(self)
        # Message traffic (campaign/messages.py, backlog item 52): the players wired in below.
        self.messages = Messenger(self.hooks_call, self.mission_call, self.now, to_chat=settings.server.messages_to_chat,
                                  background=self.background)
        self.systems.append(self.messages)
        # The campaign's weather (campaign/weather.py, item 12): each session mission is built with it.
        self.wx = CampaignWeather(climate_for(scenario.theater_map or "Syria"))
        self.systems.append(self.wx)
        # Blue's radio frequencies (campaign/comms.py): each flight, package and support track its own.
        theatre = scenario.theater_map or "Syria"
        self.comms = comms_mod.Comms(self.state, towers=lambda: comms_mod.map_towers(theatre, dcs_dir(settings.server)))
        self.systems.append(self.comms)
        # What the players say they saw (campaign/debrief.py, item 16), in the briefing room.
        self.debriefs = Debriefs(self.state, intel=next((s for s in self.systems if s.name == "intel"), None),
                                 tell=self.tell_pilot, name_of=self.target_name, tod=self.messages.tod_now,
                                 air_start=lambda: bool(settings.server.air_start))
        self.systems.append(self.debriefs)
        # How the war ends (campaign/victory.py, item 19), if the scenario says.
        self.victory = next((s for s in self.systems if s.name == "victory"), None)
        # What each player has flown (campaign/pilots.py, item 16): after the debriefs, which it reads.
        self.pilots = PilotRecords(self.state, debriefs=self.debriefs, intel=self.debriefs.intel, tod=self.messages.tod_now,
                                   air_start=lambda: bool(settings.server.air_start))
        self.systems.append(self.pilots)
        # The war day by day (campaign/history.py, item 16): last, it looks at the state after each step.
        self.history = History(self.state, scenario.theater, intel=self.debriefs.intel, victory=self.victory,
                               side_names=dict(scenario.side_names), tod=self.messages.tod_now)
        self.systems.append(self.history)
        planner = next((s for s in self.systems if s.name == "planner"), None)
        if planner is not None:
            planner.goals.told = self.air_goal
        # Flights sent to something urgent in the air (campaign/diverts.py, item 24): players are asked.
        self.diverts: Diverts | None = next((s for s in self.systems if s.name == "diverts"), None)
        if self.diverts is not None:
            self.diverts.flown = lambda f: f.id in self.air.client and f.spawn is SpawnState.SPAWNED
            self.diverts.desk = Desk(self)
            self.diverts.reroute = self.reroute
        # Packages holding at the rendezvous and pushing together (campaign/push.py, item 46).
        self.pushes: Pushes | None = next((s for s in self.systems if s.name == "pushes"), None)
        if self.pushes is not None:
            self.pushes.flown = lambda f: f.id in self.air.client and f.spawn is SpawnState.SPAWNED
            self.pushes.reroute, self.pushes.tod = self.reroute, self.messages.tod_now
            desk = self.diverts.desk if self.diverts is not None else Desk(self)
            self.pushes.say, self.pushes.chat, self.pushes.announce = desk.push, desk.package, desk.to_package
        self.package_calls = PackageCalls(self)       # its AI flights in a fight (campaign/package_calls.py, item 66)
        # Our troops talking to the players over their battle, and vehicles reacting to fire (campaign/reactions.py, item 68).
        self.reactions: Reactions | None = next((s for s in self.systems if s.name == "reactions"), None)
        if self.reactions is not None:
            self.reactions.flights = lambda: [f for f in self.state.flights.values() if f.id in self.air.client
                                              and f.spawn is SpawnState.SPAWNED and f.pos is not None
                                              and f.state in (FlightState.ENROUTE, FlightState.ON_STATION, FlightState.EGRESS)]
            self.reactions.sent = self._sent_to
            if self.diverts is not None:
                self.diverts.busy = self.reactions.busy
            self.reactions.say = (self.diverts.desk if self.diverts is not None else Desk(self)).troops
        self.clock = WarClock()
        # DCS stopped under players: the next mission is built with their jets (interrupted).
        self.lost_jets = any(f.resume is not None for f in self.state.flights.values())
        self.ready = bool(extra.get("scenario_ready"))
        self.ground.restore(extra.get("ground") or {})
        self.air.restore(extra.get("air") or {})
        self.air_bubble.restore(extra.get("air_bubble") or {})
        for s in self.systems:
            s.restore((extra.get("systems") or {}).get(s.name) or {})
        self.runs = snap.runs if snap else {}
        self.airbases: dict[str, dict] = {}     # DCS airbase name -> {name, id, pos, alt, ...}
        self.weather: dict | None = None        # the loaded mission's weather (bridge ``query mission``; the war's is ``wx``)
        self._stands: dict[int, list[Stand]] = {}   # airdrome id -> its parking stands with sizes
        self._sizes: dict[str, Size] = {}           # aircraft type -> its size
        self._no_stands: set[int] = set()           # airdromes whose stands couldn't be read (warned once)
        self.players: list[dict] = []           # telemetry "players" entries
        self.model_t: float | None = None       # DCS model time of the latest telemetry
        self.exits: dict[str, Flight] = {}      # flights that reached an EXIT waypoint, for the next tick
        self.tick_lock = asyncio.Lock()
        # Fast time (the whiteboard's time buttons): the speed asked for, and how far the campaign clock
        # has run ahead of DCS's since this mission run started (the next session mission starts that
        # much later, catching DCS's sun up: session.mission_now).
        self.speed = 1
        self.early = 0                    # observers whose Fly isn't open yet (on_telemetry)
        self.reloaded: set[str] = set()   # flights the mission was loaded again for (reload_for_fly)
        self.ahead_s = float((snap.extra if snap else {}).get("ahead_s") or 0.0)
        # The last mission loaded to catch DCS's clock up to the campaign's, if it's this run's.
        self.caught_up = False
        self.first_lacks_jets = False   # the file to host was built with flights committed: without their jets
        self.refreshing = False
        self.comms.seed = self.campaign_id   # each campaign's frequencies its own
        self.fresh = snap is None
        if self.fresh and scenario.start is not None:
            self.wx.epoch = scenario.start   # the calendar: the scenario's first date and time
        if self.fresh:
            self.wx.advance(0.0, 0.0)          # the war's first weather, for its first mission
        self.tasks: set[asyncio.Task[Any]] = set()
        self.autosave = Autosave(save_path, self.snapshot) if save_path else None
        self.last_save = time.monotonic()
        # The players, their seats and what they see: needs the scenario's map layer.
        self.roster = Roster(self.state, scenario.theater, self.hooks_call, magvar=scenario.magvar,
                             side_names=dict(scenario.side_names),
                             max_flight=settings.server.max_flight_size) if scenario.theater else None
        # Players into their jets (Commit and Fly in the briefing room): the session mission.
        self.radio = CampaignRadio(settings.server.srs, settings.server.srs_voice, VOICES)
        self.skyeye = SkyEye(self, SKYEYE, SKYEYE_LOG)      # the voice of blue's AWACS
        self.session = Session(self) if self.roster is not None else None
        terrain = dcs_dir(settings.server) / "Mods" / "terrains" / (getattr(scenario, "theater_map", "") or "Syria")
        if not terrain.is_dir():
            log.warning("no %s: set [server] dcs_dir to DCS's own folder. Without it there are no taxi routes, no Ground, and no "
                        "towers' or navaids' frequencies", terrain)
        self.told_players = False       # who was on the server already when the engine started (``recall_players``)
        if self.roster is not None:
            self.roster.session = self.session
            self.roster.time_control = self
            self.roster.wire(self.messages)
            # Item 28: players see the side's beliefs (or, god_view, the truth).
            self.roster.intel = next((s for s in self.systems if s.name == "intel"), None)
            self.roster.god_view = settings.server.god_view
            self.roster.god_toggle = settings.server.god_view_toggle
            self.roster.debriefs = self.debriefs
            self.roster.history = self.history
            self.roster.records = self.pilots
            self.roster.victory = self.victory
            self.roster.wx = self.wx

    def news(self, text: str) -> None:
        """War news (battles, captures): in the players' message traffic, the whiteboard's News tab."""
        self.messages.post(Message(Precedence.ROUTINE, Station.WING, text[:1].upper() + text[1:]))

    def tell_pilot(self, ucid: str, text: str) -> None:
        """PRIORITY OPS to one player, if they're connected (their debrief is waiting)."""
        pids = tuple(pid for pid, u in self.roster.ucids.items() if u == ucid) if self.roster is not None else ()
        if not pids:
            return
        if not any(self.roster.has_debriefs(pid) for pid in pids):
            text += f" (it needs the campaign client script, version {DEBRIEF_VERSION})"
        for pid in pids:
            self.background(self.roster._safe(self.roster.send_debrief(pid)))
        self.messages.post(Message(Precedence.PRIORITY, Station.OPS, text, players=pids))

    def target_name(self, f: Flight) -> str:
        """A blue flight's target as the briefing room calls it."""
        if self.roster is None:
            return ""
        pkg = self.state.packages.get(f.package_id)
        own = Picture(self.state, self.roster.th, self.roster.side).own_target(f, pkg)
        return own[1] if own else ""

    def intel_report(self, side: Side, kind: str, text: str) -> None:
        """Intel for the side's players (campaign/intel.py): a strike flight back with its claims
        (ROUTINE WING), a BDA (PRIORITY INTEL: the traffic log, and DCS's message area)."""
        if self.roster is not None and side is self.roster.side:
            bda = kind == "bda"
            self.messages.post(Message(Precedence.PRIORITY if bda else Precedence.ROUTINE,
                                       Station.INTEL if bda else Station.WING, text, side=side))

    def air_goal(self, side: Side, text: str) -> None:
        """A side's air goal set or over (campaign/air_goals.py): in its history, and its players' news."""
        self.history.goal(side, text)
        if self.roster is not None and side is self.roster.side:
            self.messages.post(Message(Precedence.PRIORITY, Station.OPS, text, side=side))

    @property
    def over(self) -> bool:
        """The war has ended (item 19): the clock holds, and nothing more is planned or flown."""
        return self.victory is not None and self.victory.over

    def war_over(self, result: Result) -> None:
        """A side has won (the ``Victory`` system's ``on_end``): back to real time, everyone told,
        the summary up on the whiteboard, and saved."""
        self.speed = 1
        lines = self.victory.summary() if self.victory is not None else [result.why]
        log.info("CAMPAIGN OVER %s: %s", self.clock_text(), " | ".join(lines))
        log.info("The next campaign: restart the server with --new (this save is kept as <save>.1)")
        self.messages.post(Message(Precedence.FLASH, Station.SERVER, ". ".join(lines[:2]), duration=60))
        self.save_if_due(force=True)

    # ---------- time and DCS ----------

    def now(self) -> float:
        """The campaign clock: what dwell times, pins and watchdogs are measured on."""
        return self.state.clock

    async def mission_call(self, op: str, data: dict[str, Any], timeout: float = 10.0) -> Any:
        """``timeout``: seconds to wait for the answer (long surveys, e.g. a base's works, ask for more)."""
        if self._mission_call:
            return await self._mission_call(op, data)
        if self.bridge is None:
            raise BridgeError("no bridge")
        return await self.bridge.call(Src.MISSION, op, data, timeout=timeout)

    async def hooks_call(self, op: str, data: dict[str, Any]) -> Any:
        if op == "client_rpc":   # a big one in pieces (campaign/parts.py)
            v = self.roster.viewers.get(data.get("player_id")) if self.roster is not None else None
            cut = parts(data) if v is not None and int(v.version or 0) >= PARTS_VERSION else [data]
            if len(cut) > 1:
                await asyncio.gather(*(self._hooks(op, d) for d in cut))
                return None
        return await self._hooks(op, data)

    async def _hooks(self, op: str, data: dict[str, Any]) -> Any:
        if self._hooks_call:
            return await self._hooks_call(op, data)
        if self.bridge is None:
            raise BridgeError("no bridge")
        return await self.bridge.call(Src.HOOKS, op, data)

    def background(self, coro) -> None:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def say(self, text: str, duration: int = 15, audience: str = "all", log_it: bool = True) -> None:
        """A message in DCS (and on the console). Never raises; a failure is logged."""
        if log_it:
            log.info("MSG %s", text.replace("\n", " | "))

        async def send() -> None:
            try:
                await self.mission_call("message", {"audience": audience, "text": text, "duration": duration})
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("message failed: %s", e)

        self.background(send())

    # ---------- airbases ----------

    def airbase_pos(self, name: str) -> Pos | None:
        ab = self.airbases.get(name)
        return Pos(ab["pos"]["x"], ab["pos"]["y"]) if ab else None

    def dcs_airbase(self, base_id: str) -> str:
        """The DCS airbase name for a squadron's base: an objective id of the scenario's map layer, or
        (scenarios without one) the DCS name itself. Anything else (e.g. "offmap") has no airbase."""
        th = self.scenario.theater
        o = th.objectives.get(base_id) if th else None
        return o.dcs_airbase if o and o.dcs_airbase else base_id

    def base_pos(self, sq: Squadron) -> Pos | None:
        return self.airbase_pos(self.dcs_airbase(sq.base_id))

    async def held_flight(self, f: Flight) -> None:
        """An AI flight is held on the ramp before its take-off: ground crew round it (item 49)."""
        if self.session is not None:
            await self.session.dressing.dress_flight(f)

    async def reroute(self, f: Flight) -> None:
        """An AI flight in the air in DCS has new waypoints (campaign/diverts.py), or its package pushes (campaign/push.py)."""
        self.prepare_flight(f)
        await self.air.reroute(f)

    def prepare_flight(self, f: Flight) -> None:
        """Before a flight goes into DCS: its LAND waypoint needs DCS's id for its base (planned
        flights name the base's objective, ``params["base"]``). A base DCS doesn't know: fly there."""
        for wp in f.waypoints:
            if wp.action == "LAND" and "airdrome_id" not in wp.params:
                ab = self.airbases.get(self.dcs_airbase(str(wp.params.get("base", ""))))
                if ab is not None and "id" in ab:
                    wp.params["airdrome_id"] = int(ab["id"])
                else:
                    log.warning("%s: no DCS airbase for %s; it flies there instead of landing", f.id,
                                wp.params.get("base"))
                    wp.action = None

    async def stands_at(self, airdrome_id: int) -> list[Stand] | None:
        """The airdrome's parking stands with their sizes (Hooks), or None if they can't be read."""
        if airdrome_id not in self._stands:
            try:
                self._stands[airdrome_id] = stands_from(await self.hooks_call("stands", {"airdrome_id": airdrome_id}))
            except (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as e:
                if airdrome_id not in self._no_stands:
                    self._no_stands.add(airdrome_id)
                    log.warning("parking sizes at airdrome %s unknown (%s): not using its shelters", airdrome_id, e)
                return None
        return self._stands[airdrome_id]

    async def type_size(self, aircraft_type: str) -> Size | None:
        if aircraft_type not in self._sizes:
            try:
                self._sizes[aircraft_type] = size_from(
                    await self.mission_call("query", {"what": "type_size", "type": aircraft_type}))
            except (BridgeError, asyncio.TimeoutError, KeyError, TypeError, ValueError) as e:
                log.warning("size of %s unknown (%s): not using shelters for it", aircraft_type, e)
                return None
        return self._sizes[aircraft_type]

    async def takeoff_for(self, f: Flight, skip: Iterable[int] = (), take_dressing: bool = True,
                          anywhere: bool = False) -> Takeoff:
        """Where ``f`` starts: its airbase and a free parking spot per aircraft that it fits (``skip``:
        spots already given to another flight). A flight starting now (``take_dressing``) takes its
        squadron's parked statics' spots, and their statics go (campaign/dressing.py). Either way,
        and for a player flight (``anywhere``), not the same jets every time: the lead's spot at
        random among the squadron's parked aircraft (the dressing's, in the mission now), the
        wingmen's beside it (parking.pick_together). With too few parked: an AI flight takes those
        first, then the best free spots; a player flight takes the free spots of the best kind at
        random (the shelters, where the squadron is parked once the session mission loads)."""
        sq = self.state.squadrons[f.squadron_id]
        name = self.dcs_airbase(sq.base_id)
        ab = self.airbases.get(name)
        if ab is None:
            raise ValueError(f"no airbase {name!r} in DCS")
        res = await self.mission_call("query", {"what": "parking", "airbase": name, "free_only": True})
        skip = set(skip) | (self.session.arrivals.given(name) if self.session is not None else set())   # a jet's on its way there
        spots = usable_spots([s for s in clear_of(self.state.vehicle_wrecks, as_list(res.get("spots")))
                              if s.get("term") not in skip],
                             await self.stands_at(int(ab["id"])), await self.type_size(sq.aircraft_type))
        spots.sort(key=lambda s: (FIGHTER_SPOTS.index(s["type"]), s.get("dist_rw") or 0))
        dressing = self.session.dressing if self.session is not None and take_dressing else None
        if dressing is not None:   # the squadron's parked aircraft's spots first (item 49)
            spots = [s for s in dressing.offer(name, sq.id, spots) if s.get("term") not in skip]
        parked = [s for s in self.session.dressing.parked(name, sq.id) if s.get("term") not in skip] \
            if (anywhere or dressing is not None) and self.session is not None else []
        if anywhere and not f.mid_air and getattr(self.settings.server, "ride_to_jet", False) and self.session is not None:
            parked, spots = await self.session.rides.with_a_start(name, f.aircraft, parked, spots)   # some are fenced off from them all
        if len(parked) >= f.aircraft:   # from its squadron's parked aircraft, not the same ones every time
            spots = pick_together(parked, f.aircraft)
        elif len(spots) < f.aircraft:
            raise ValueError(f"only {len(spots)} free parking spots at {name} that {sq.aircraft_type} fits")
        elif anywhere:   # none parked yet: the best kind of spot, where the squadron will be
            best = [s for s in spots if s["type"] == spots[0]["type"]]
            spots = pick_together(best if len(best) >= f.aircraft else spots, f.aircraft)
        terms = [int(s["term"]) for s in spots[:f.aircraft]]
        if self.session is not None and f.state is FlightState.PLANNED:   # the airframes parked there fly
            frames = self.session.dressing.airframes_at(name, sq.id, terms)
            if frames:
                f.airframes = (frames + [n for n in f.airframes if n not in frames])[:f.aircraft]
        if dressing is not None:
            await dressing.take(name, terms)
        return Takeoff(airdrome_id=int(ab["id"]), pos=Pos(ab["pos"]["x"], ab["pos"]["y"]),
                       elev_m=float(ab.get("alt") or 0.0),
                       parking=[(int(s["term"]), Pos(s["pos"]["x"], s["pos"]["y"])) for s in spots[:f.aircraft]])

    # ---------- bridge callbacks ----------

    async def on_hello(self, conn: Connection, hello: Hello, new_run: bool) -> None:
        log.info("HELLO %s run=%s new_run=%s map=%s", conn.src, hello.run_id, new_run, hello.map)
        if conn.src == Src.MISSION:
            await self.mission_connected(hello, new_run)
        elif conn.src == Src.HOOKS:
            if new_run and self.bridge is not None and not self.bridge.connected(Src.MISSION):
                self.interrupted()   # DCS started again: before its players' slots say they've left their jets
            if self.session is not None:   # the sides, and the committed flights' seats
                self.session._rules_sent = None
                await self.session.push_rules()
                await self.recall_players()
                return
            try:
                await self.hooks_call("slot_rules", {"allowed_sides": self.settings.server.slot_sides})
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("slot rules failed: %s", e)

    async def mission_connected(self, hello: Hello, new_run: bool) -> None:
        self.mission_run = hello.run_id
        if new_run:
            self.interrupted()
            self.players = []   # the last mission's: nobody is flying in this one yet (Session.rebuild_block)
        self.ground.on_hello(hello, new_run)
        self.air.on_hello(hello, new_run)
        self.package_calls.on_hello(new_run)
        for s in self.systems:
            s.on_hello(hello, new_run)
        if new_run:
            self.air_bubble.on_new_run()
            self.clock.reset()
            self.ahead_s = 0.0   # a new mission: its clock starts where the campaign's is (session.mission_now)
        try:
            res = await self.mission_call("query", {"what": "airbases"})
            self.airbases = {ab["name"]: ab for ab in as_list(res.get("airbases")) if isinstance(ab, dict)
                             and ab.get("name") and isinstance(ab.get("pos"), dict)}
            if not self.ready:
                await self.scenario.setup(self)
                self.ready = True
                log.info("scenario %s set up: %s", self.scenario.name, self.summary())
            await self.scenario.on_mission(self, new_run)
            off_by = None
            try:   # time of day and weather for the players; an older mission bridge may not answer
                info = await self.mission_call("query", {"what": "mission"})
                if isinstance(info, dict):
                    if self.roster is not None:
                        self.roster.set_mission(info, self.state.clock - self.ahead_s)
                    self.weather = info.get("weather") if isinstance(info.get("weather"), dict) else None
                    if self.wx.epoch is None and isinstance(info.get("abs"), (int, float)):
                        # The campaign's calendar: the first mission's date and time at campaign time 0.
                        self.wx.set_epoch(info.get("date") or {}, float(info["abs"]) - (self.state.clock - self.ahead_s))
                    if self.roster is not None and self.wx.tod_offset() is not None:
                        self.roster.tod_offset = self.wx.tod_offset()   # times of day are the campaign's
                    off_by = self.time_off(info) if new_run else None
                    other = self.not_ours(info)
                    if not other and new_run and self.first_lacks_jets and self.session is not None \
                            and self.session.loaded_file.lower() == self.session.base_name().lower() and self.session.waiting():
                        other = "without the committed flights' jets"
                    if self.lost_jets and new_run:
                        self.lost_jets = False
                        other = other or "without the jets players were flying when DCS stopped"
                    if other:
                        off_by = math.inf if off_by is None else off_by
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("MAP no mission time and weather: %s", e)
            self.cache_airbases()
            if off_by is not None and await self.catch_up(off_by, other):
                return   # the mission at the campaign's time loads in a moment: set up for that one
            if new_run:
                self.caught_up = False
            if self.session is not None:
                await self.session.on_mission()
                if not new_run or not self.told_players:   # their slots mean something once the mission's seats are known
                    await self.recall_players()
            if self.ghosts:
                for line in self.ghosts.place(self.airbase_pos, self.scenario.home, self.scenario.magvar):
                    log.info(line)
                await self.ghosts.draw(self.mission_call)
            if new_run:
                await self.mission_call("menu", {"audience": "all", "items": [{"label": "Status", "key": "status"}]})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.error("mission setup failed: %s", e)
        self.save_if_due(force=True)

    async def recall_players(self) -> None:
        """Who's on the server, with which client script and in which slot, as if they'd just come: the engine (started again
        mid-mission, or reconnected) missed it, and the client script only says hello as a mission loads."""
        if self.bridge is None or not self.bridge.connected(Src.HOOKS):
            return
        try:
            found = as_list(await self.hooks_call("players", {}))
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("PLAYERS can't be listed: %s", e)
            return
        self.told_players = self.told_players or self.bridge.connected(Src.MISSION)
        for p in found:
            if not isinstance(p, dict) or not isinstance(p.get("id"), int) or not p.get("ucid"):
                continue
            if p["id"] == HOST_ID and (not p.get("side") and p.get("script") is None
                                       or any(q.get("ucid") == p["ucid"] for q in found if isinstance(q, dict) and q is not p)):
                continue   # a dedicated server itself: nobody's there, and its account can be a player's
            who = {"player_id": p["id"], "ucid": p["ucid"], "name": p.get("name")}
            if self.roster is not None and self.roster.ucids.get(p["id"]) != p["ucid"]:
                self.on_player({"kind": "player_connect", **who})
            if p.get("script") is not None and self.roster is not None and p["id"] not in self.roster.viewers:
                self.on_player({"kind": "client_hello", "player_id": p["id"], "version": p["script"], "modules": p.get("modules")})
            if p.get("slot") and self.session is not None and self.bridge.connected(Src.MISSION):
                self.session.on_player({"kind": "player_slot", **who, "side": p.get("side"), "slot": p["slot"]})

    def interrupted(self) -> None:
        """DCS stopped (a crash, say) with players in their jets: nobody told us they got out. Their flights wait for them
        in the next mission (Flight.resume), in the air where they were."""
        if self.session is None or self.over:
            return
        # Not those who had landed: they're home.
        flying = {s.flight_id for s in self.pilots.flying() if s.up is not None or s.began is None}
        for f in list(self.state.flights.values()):
            if f.id in flying and f.committed and self.air.interrupt(f, self.state.clock + LATE_S):
                self.lost_jets = True
                f.slots = {}
        if self.lost_jets:
            self.save_if_due(force=True)

    # ---------- the calendar ----------

    def calendar(self, t: float | None = None):
        """Campaign time ``t`` (default: now) as a date and time, once the campaign has a calendar
        (the first mission's date and time at campaign time 0, kept with the weather)."""
        return self.wx.calendar(self.state.clock if t is None else t)

    def time_off(self, info: dict[str, Any]) -> float | None:
        """How far the loaded mission's clock is from the campaign's (seconds; None if unknown)."""
        import datetime as dt
        now = self.calendar()
        d, abs_t = info.get("date"), info.get("abs")
        if now is None or not isinstance(d, dict) or not isinstance(abs_t, (int, float)):
            return None
        try:
            dcs = dt.datetime(int(d["Year"]), int(d["Month"]), int(d["Day"])) + dt.timedelta(seconds=float(abs_t))
        except (KeyError, TypeError, ValueError):
            return None
        return (now - dcs).total_seconds()

    def not_ours(self, info: dict[str, Any]) -> str:
        """Why the loaded mission isn't this campaign's ("" if it is): another campaign's (its
        marker), or one no campaign built. Test missions (tools/build_test_missions.py) are for
        any campaign; scenarios with no base mission (no ``start``) take what's loaded."""
        mark = info.get("campaign")
        if self.scenario.start is None or mark in (self.campaign_id, "any"):
            return ""
        return "another campaign's mission" if mark else "not the campaign's mission"

    async def catch_up(self, off_by: float, other: str = "") -> bool:
        """A new mission whose clock isn't the campaign's (the template after a server restart, say),
        or that isn't the campaign's at all (``other``): build one at the campaign's date, time and
        weather, with the committed flights' jets, and load it. Once only: if the one it loaded is
        off too, it says so and carries on. True if it's loading one."""
        if (not other and abs(off_by) <= TIME_SLACK_S) or self.session is None or self.over:
            self.caught_up = False
            return False
        when = self.calendar()
        h = abs(off_by) / 3600
        gap = other or (f"{h / 24:.0f} days" if h >= 36 else f"{h:.1f} h") + \
            (" behind" if off_by > 0 else " ahead of") + " the campaign"
        if self.caught_up:
            log.warning("TIME the mission loaded for the campaign is %s: carrying on with it", gap)
            self.caught_up = False
            return False
        why = self.session.rebuild_block()
        if why:
            log.warning("TIME the mission is %s, but not reloading it: %s", gap, why)
            return False
        log.info("TIME the mission is %s (%s): loading one at the campaign's time",
                 gap, f"{when:%Y-%m-%d %H:%M}" if when else "?")
        self.caught_up = True
        return await self.session.catch_up(when)

    async def refresh_first(self) -> None:
        """Bring the file to host (campaign-<scenario>.miz) up to the campaign's time, weather, bases and
        briefing room, so the first mission loaded needn't be replaced (catch_up). Never while DCS has a
        mission open: that could be the one."""
        if self.session is None or self.scenario.start is None or self.calendar() is None or self.over or self.refreshing:
            return
        self.refreshing = True
        try:
            for _ in range(FIRST_TRIES):
                await asyncio.sleep(FIRST_WAIT_S)
                if self.bridge is None or self.bridge.connected(Src.MISSION) or self.session.building:
                    return
                if self.bridge.connected(Src.HOOKS):
                    try:
                        if as_list(await self.hooks_call("players", {})):   # hosting: loading one, or paused in it
                            continue
                    except (BridgeError, asyncio.TimeoutError):
                        continue
                path = await self.session.build_first()
                self.first_lacks_jets = bool(self.session.waiting())
                log.info("BASE %s is up to date: host it in DCS%s", path,
                         " (it's replaced once: a flight is committed, and its jets need DCS)" if self.first_lacks_jets else "")
                return
        except (Exception, SystemExit) as e:  # noqa: BLE001 - the first mission is replaced then, as before
            log.warning("BASE the mission to host couldn't be brought up to date: %s", e)
        finally:
            self.refreshing = False

    def cache_airbases(self) -> None:
        """DCS's airbases (ids, runways, elevation), the weather and the mission clock's offset, for previews made
        without DCS (tools/kneeboard_preview.py). Never raises."""
        path = AIRBASES_CACHE / f"{(self.state.theater_map or 'map').lower()}.json"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"airbases": self.airbases, "weather": self.weather,
                                        "tod_offset": self.roster.tod_offset if self.roster is not None else 0.0}))
        except (OSError, TypeError, ValueError) as e:
            log.warning("airbases not cached (%s): %s", path, e)

    def on_disconnect(self, conn: Connection) -> None:
        log.info("DISCONNECT %s", conn.src)
        if conn.src == Src.MISSION:
            self.save_if_due(force=True)
            self.background(self.refresh_first())   # if that was the end of it: ready for the next time
        elif conn.src == Src.HOOKS and self.session is not None:
            self.session.room.dcs_gone()

    def on_message(self, conn: Connection, env: Envelope) -> None:
        if env.type == "telemetry":
            self.on_telemetry(env.t, env.data)
            self.background(self.tick())
        elif env.type == "event":
            self.on_event(env.data)
        elif env.type == "player":
            self.on_player(env.data)

    def on_telemetry(self, t: float | None, data: dict[str, Any]) -> None:
        data = BriefingRoom.strip(data)   # players in the briefing room aren't in the war
        self.players = [p for p in as_list(data.get("players")) if isinstance(p, dict)]
        if t is not None:
            self.model_t = float(t)
        data = self.ghosts.inject(data)   # the bubbles see ghosts as players; status doesn't
        if self.session is not None:      # and players waiting for their ride, at their jets (item 48)
            data = self.session.rides.inject(data)
            early = [p for p in as_list(data.get("players")) if isinstance(p, dict) and p.get("early")]
            if self.speed > 1 and early:      # nothing round them in DCS: it couldn't keep up
                data = {**data, "players": [p for p in as_list(data.get("players")) if p not in early]}
                early = []
            self.early = len(early)
        self.ground.on_telemetry(data)
        for f in self.air.on_telemetry(data):
            self.exits[f.id] = f
        self.air_bubble.observe(data)

    def on_event(self, data: dict[str, Any]) -> None:
        if BriefingRoom.is_ours(data):
            return
        kind = data.get("kind")
        if kind in ("unit_killed", "kill", "birth", "takeoff", "land", "ejection", "unit_removed"):
            u = data.get("unit") or data.get("victim") or {}
            log.info("EVENT %s %s (%s)%s", kind, u.get("name"), u.get("type"),
                     f" player {u['player']}" if u.get("player") else "")
        self.package_calls.on_event(data)
        if kind in ("kill", "shot", "hit", "impact", "struck"):
            data = self.air.campaign_names(data)   # whose strike, whose kill: players' jets too
        self.ground.on_event(data)
        if self.session is not None:
            self.session.on_event(data)   # a players' jet born: the flight is in DCS
        self.air.on_event(data)
        self.air_bubble.on_event(data)
        for s in self.systems:
            s.on_event(data)
        self.scenario.on_event(self, data)
        if kind == "menu_select" and data.get("key") == "status":
            self.say(self.status_text(), duration=30)

    def on_player(self, data: dict[str, Any]) -> None:
        kind = data.get("kind")
        if kind in ("player_connect", "player_disconnect", "player_slot", "slot_denied"):
            log.info("PLAYER %s %s side=%s slot=%s%s", kind, data.get("name") or data.get("player_id"),
                     data.get("side"), data.get("slot"), f" ({data['reason']})" if data.get("reason") else "")
        if self.session is not None:
            self.session.on_player(data)
        self.debriefs.on_player(data)
        self.pilots.on_player(data)
        if self.roster is not None:
            self.roster.on_player(data, self.background)

    # ---------- the tick ----------

    async def tick(self) -> None:
        if self.tick_lock.locked():
            return
        async with self.tick_lock:
            # 2-3: clock and war
            raw = self.clock.step(self.model_t) if self.model_t is not None else 0.0
            if self.over:   # the war has ended: its clock holds
                raw = 0.0
            if self.speed > 1 and (why := self.speed_block()):
                self.set_speed(1, why=why)
            self.air_bubble.fast = self.speed > 1
            self.reload_for_fly()
            dt = min(raw * self.speed, max(raw, FAST_STEP_S))   # after a stall, not half an hour at once
            self.ahead_s += dt - raw
            if dt > 0:
                t0 = self.state.clock
                self.air_bubble.advance(dt)  # the clock, and the flights that aren't in DCS
                for s in self.systems:
                    s.advance(t0, self.state.clock)
            # 4: planning
            for s in self.systems:
                await self._guard(s.tick(), s.name)
            if self.session is not None:   # the players' deadline, and their seats' rules
                await self._guard(self.session.tick(), "session")
            # 5: bubbles
            exits, self.exits = list(self.exits.values()), {}
            await self._guard(self.air.tick(exits), "air")
            await self._guard(self.air_bubble.tick(), "air bubble")
            await self._guard(self.ground.tick(), "ground bubble")
            # 6-7
            await self._guard(self.scenario.tick(self), "scenario")
            await self._guard(self.skyeye.tick(), "skyeye")
            await self._guard(self.package_calls.tick(), "package calls")
            self.save_if_due()

    # ---------- fast time ----------

    def speeds(self) -> list[int]:
        """The time buttons: 1x and doublings up to ``[server] max_speed``."""
        out, n = [1], 2
        while n <= self.settings.server.max_speed:
            out.append(n)
            n *= 2
        return out

    def speed_block(self) -> str:
        """Why the war can't run fast now ("" if it can). Only while nothing of the war is in DCS: no
        observer for the bubbles (a player in a unit, on the ride, a ghost) but players whose Fly isn't
        open yet, so every flight and formation is the engine's; and never past Fly opening for a flight
        with players in it, so the war stops for them ("skip to my flight"): a bit before, if it's
        committed (reload_for_fly)."""
        if self.over:
            return "the war is over"
        if len(self.speeds()) == 1:
            return "fast time is off on this server"
        if len(self.air_bubble.observers) > self.early:
            name = next((str(p["name"]) for p in self.players if p.get("name")), "")
            return f"{name} is in DCS" if name else "players are at their jets"
        for f in sorted(self.state.flights.values(), key=lambda f: f.takeoff_time):
            if (f.state is FlightState.PLANNED and any(f.player_seats.values())
                    and self.state.clock >= f.takeoff_time - FLY_OPEN_S - (FLY_RELOAD_S if f.committed else 0)):
                opened = self.state.clock >= f.takeoff_time - FLY_OPEN_S
                return f"Fly {'is open' if opened else 'opens in a moment'} for {f.callsign}"
        return ""

    def reload_for_fly(self) -> None:
        """Fast time ran the campaign ahead of the mission a committed flight's jets are in, so the clocks in them (and
        the sun) are behind their kneeboards': just before Fly opens for it, the mission's loaded again at the campaign's
        time. Once for each flight, and not with anyone in a jet or on the ride."""
        if self.speed > 1 or self.ahead_s <= FLY_SLACK_S or self.session is None or self.over or self.calendar() is None:
            return
        f = next((f for f in self.session.waiting() if not f.mid_air and any(f.player_seats.values()) and f.id not in self.reloaded
                  and self.state.clock >= f.takeoff_time - FLY_OPEN_S - FLY_RELOAD_S), None)
        if f is None or self.session.rebuild_block() or any(r.riders for r in self.session.rides.rides.values()):
            return
        self.reloaded.add(f.id)
        log.info("TIME DCS's clock is %.0f min behind the campaign's: loading the mission again for %s",
                 self.ahead_s / 60, f.callsign)
        self.background(self.session.catch_up(self.calendar()))

    def set_speed(self, n: int, who: str = "", why: str = "") -> str:
        """The war at ``n`` times real time (a button on the whiteboard), or back to 1 (``why``). The reply."""
        if n not in self.speeds():
            return f"The war runs at {', '.join(f'{s}x' for s in self.speeds())}"
        if n > 1 and (block := self.speed_block()):
            return f"The war stays at real time: {block}"
        if n == self.speed:
            return f"The war is at {n}x already"
        self.speed = n
        text = (f"War at {n}x" + (f" ({who})" if who else "") if n > 1 else
                "War at real time" + (f": {why}" if why else f" ({who})" if who else ""))
        log.info("TIME %s", text)
        self.messages.post(Message(Precedence.PRIORITY, Station.SERVER, text, duration=10))
        return text

    def _sent_to(self, f: Flight, battle: str) -> bool:
        """The flight's target is that battle, or a formation in it."""
        target = self.state.target_id(f)
        u = self.state.ground_units.get(target)
        return target == battle or u is not None and battle in (u.battle, u.location_id)

    async def _guard(self, coro, what: str) -> None:
        """One part failing must not stop the rest of the tick."""
        try:
            await coro
        except Exception:  # noqa: BLE001
            log.exception("%s failed this tick", what)

    # ---------- saving ----------

    def snapshot(self) -> Snapshot:
        runs = dict(self.runs)
        if self.bridge is not None:
            runs.update({src: run for src in (Src.MISSION, Src.HOOKS) if (run := self.bridge.run_state(src))})
        extra = {"scenario": self.scenario.name, "scenario_ready": self.ready,
                 "ground": self.ground.export(), "air": self.air.export(), "air_bubble": self.air_bubble.export(),
                 "systems": {s.name: s.export() for s in self.systems}, "ahead_s": self.ahead_s,
                 "campaign_id": self.campaign_id}
        return Snapshot(self.state, runs=runs, extra=extra)

    def save_if_due(self, force: bool = False) -> None:
        if self.autosave is None:
            return
        if not force and time.monotonic() - self.last_save < self.settings.server.autosave_s:
            return
        self.last_save = time.monotonic()
        try:
            if self.autosave.maybe_save():
                log.info("saved %s", self.autosave.path)
        except (SaveError, OSError) as e:
            log.error("save failed: %s", e)

    def save_now(self) -> None:
        if self.autosave is None:
            return
        try:
            if self.autosave.maybe_save():  # unchanged since the last save: nothing to write
                log.info("saved %s", self.autosave.path)
        except (SaveError, OSError) as e:
            log.error("final save failed: %s", e)

    # ---------- reporting ----------

    def _flight_note(self, f: Flight, what: str) -> None:
        log.info("FLIGHT %s %s: %s", self.clock_text(), f.callsign, what)
        if self.scenario.announce:
            self.say(f"{f.callsign}: {what}", log_it=False)

    def _ground_changed(self, u: GroundUnit) -> None:
        text = f"{u.name}: {u.spawn.name.lower()}, {strength(u)} vehicles"
        log.info("GROUND %s %s", self.clock_text(), text)
        if self.scenario.announce:
            self.say(text, log_it=False)

    def flight_targets(self) -> tuple[set[str], set[str]]:
        st = self.state
        sides = {f.id: st.squadrons[f.squadron_id].side for f in st.flights.values() if f.squadron_id in st.squadrons}
        return attack_targets(st.flights.values(), st.ground_units.values(), sides, self.settings.bubble)

    def bra(self, pos: Pos | None) -> str:
        """Magnetic bearing and range from the first player, e.g. '355M 12 nm'."""
        me = (self.players[0].get("pos") or {}) if self.players else {}
        if pos is None or "x" not in me:
            return "?"
        dx, dy = pos.x - me["x"], pos.y - me["y"]
        return f"{(math.degrees(math.atan2(dy, dx)) - self.scenario.magvar) % 360:03.0f}M {math.hypot(dx, dy) / NM:.0f} nm"

    def clock_text(self) -> str:
        s = int(self.state.clock)
        return f"T+{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"

    def summary(self) -> str:
        st = self.state
        flights = st.flights.values()
        live_veh = sum(strength(u) for u in st.ground_units.values() if u.spawn is SpawnState.SPAWNED)
        return (f"{self.clock_text()}, {len(self.players)} player(s); "
                f"flights: {sum(f.state in AIRBORNE for f in flights)} airborne "
                f"({sum(f.spawn is SpawnState.SPAWNED for f in flights)} in DCS), "
                f"{sum(f.state is FlightState.PLANNED for f in flights)} planned, "
                f"{sum(f.state in (FlightState.LANDED, FlightState.LOST) for f in flights)} done; "
                f"ground: {sum(u.spawn is SpawnState.SPAWNED for u in st.ground_units.values())}"
                f"/{len(st.ground_units)} formations in DCS ({live_veh} vehicles)")

    def status_text(self) -> str:
        """Bearings and ranges are from the first player (magnetic, nm)."""
        st, cfg = self.state, self.settings.bubble
        lines = [f"CAMPAIGN {self.scenario.name}: {self.summary()}",
                 f"Flights spawn within {cfg.air_spawn / NM:.0f} nm, leave DCS beyond {cfg.air_despawn / NM:.0f} nm; "
                 f"formations spawn within {cfg.ground_spawn / NM:.0f} nm (SAMs further)."]
        flights = list(st.flights.values())
        if len(flights) > 12:
            # Many (the planner): those in DCS, and the next few to take off.
            soon = sorted((f for f in flights if f.state is FlightState.PLANNED), key=lambda f: f.takeoff_time)[:6]
            shown_f = [f for f in flights if f.spawn is SpawnState.SPAWNED] + soon
        else:
            shown_f = flights
        for f in shown_f:
            where = "[DCS]" if f.spawn is SpawnState.SPAWNED else "[engine]"
            if f.state is FlightState.PLANNED:
                sq = st.squadrons.get(f.squadron_id)
                base = self.scenario.theater.objectives.get(sq.base_id) if sq and self.scenario.theater else None
                what = f" {sq.aircraft_type} from {base.name if base else sq.base_id}" if sq else ""
                t = int(f.takeoff_time)
                lines.append(f"{f.callsign}: {f.aircraft}x {f.mission}{what}, takeoff T+{t // 3600}:{t // 60 % 60:02d}")
                continue
            alt = f" {f.alt_m / 0.3048:,.0f} ft" if f.alt_m is not None and f.state in AIRBORNE else ""
            orbit = (f", orbiting {int(f.hold_until - st.clock) // 60} min more"
                     if f.hold_until is not None and f.state in AIRBORNE else "")
            pos = f" {self.bra(f.pos)}{alt}" if f.state in AIRBORNE or f.spawn is SpawnState.SPAWNED else ""
            lines.append(f"{f.callsign}: {f.aircraft}x {f.mission} {f.state.name.lower()} {where}{pos}{orbit}")
        if len(shown_f) < len(flights):
            lines.append(f"(and {len(flights) - len(shown_f)} more flights not in DCS)")
        alive = [u for u in st.ground_units.values() if strength(u) > 0]
        units = [u for u in alive if u.role is not GroundRole.GARRISON]
        shown = units if len(units) <= 15 else [u for u in units if u.spawn is SpawnState.SPAWNED]
        for u in shown:
            lines.append(f"{u.name}: {strength(u)} veh {'[DCS]' if u.spawn is SpawnState.SPAWNED else '[engine]'} "
                         f"{self.bra(u.pos)}")
        if len(shown) < len(units):
            lines.append(f"(and {len(units) - len(shown)} formations not in DCS)")
        gar = [u for u in alive if u.role is GroundRole.GARRISON]
        if gar:
            live = [u for u in gar if u.spawn is SpawnState.SPAWNED]
            lines.append(f"Garrisons: {len(gar)}, {len(live)} in DCS ({sum(strength(u) for u in live)} veh)")
        for sq in st.squadrons.values():
            lines.append(f"{sq.name}: {sq.aircraft_ready} ready"
                         + (f", {len(sq.aircraft_turning)} turning round" if sq.aircraft_turning else "")
                         + (f", {sq.aircraft_damaged} damaged: {sq.in_repair(self.state.clock)}" if sq.aircraft_damaged else ""))
        for sys_ in self.systems:
            lines += getattr(sys_, "status_lines", lambda: [])()
        return "\n".join(lines)

    async def report_loop(self) -> None:
        while True:
            await asyncio.sleep(self.settings.server.status_s)
            log.info("STATUS %s", self.summary())

    # ---------- running ----------

    async def run(self, stop: asyncio.Event) -> None:
        cfg = self.settings.server
        self.bridge = Bridge(self.on_message, self.on_hello, self.on_disconnect, host=cfg.host, port=cfg.port)
        for src, (run_id, seq) in self.runs.items():
            self.bridge.restore_run(src, run_id, seq)
        await self.bridge.start()
        log.info("scenario %s; listening on %s:%d; waiting for DCS", self.scenario.name, cfg.host, self.bridge.port)
        if self.fresh and self.session is not None and self.scenario.start is not None:   # its first mission, to host
            try:
                path = await self.session.build(self.session.base_name())
                log.info("BASE the campaign's mission: %s. Host it in DCS (MULTIPLAYER > New server), or the "
                         "server loads it in place of whatever mission is running", path)
            except (Exception, SystemExit) as e:  # noqa: BLE001 - the server runs without it
                log.error("BASE the campaign's mission couldn't be built: %s", e)
        else:
            self.background(self.refresh_first())
        self.radio.start()
        self.skyeye.start()
        reporter = asyncio.create_task(self.report_loop())
        try:
            await stop.wait()
        finally:
            reporter.cancel()
            log.info("saving and closing")
            try:       # let a running tick finish, so the save is consistent
                await asyncio.wait_for(self.tick_lock.acquire(), STOP_WAIT_S)
            except asyncio.TimeoutError:     # 2026-12-31: DCS didn't answer, 10 s for each of a base's hundreds of things
                log.info("DCS isn't answering: not waiting for it")
                self.bridge.give_up()
                await self.tick_lock.acquire()
            try:
                self.save_now()
                log.info("saved")
            finally:
                self.tick_lock.release()
            await self.skyeye.close()
            await self.radio.close()
            await self.bridge.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the campaign server.")
    ap.add_argument("--scenario", help="scenario name (campaign/scenarios/NAME.py); "
                                       "with an existing save, it must match the save's")
    ap.add_argument("--config", type=Path,
                    help=f"settings TOML (default {DEFAULT_CONFIG}, if it exists)")
    ap.add_argument("--save", type=Path, help="save file (default: [server] save in the settings)")
    ap.add_argument("--new", action="store_true",
                    help="start the scenario over; the old save is kept as <save>.1 once this one saves")
    ap.add_argument("--port", type=int, help="bridge port (default: [server] port)")
    ap.add_argument("--ghost", action="append", default=[], metavar="BRG/NM|AIRBASE",
                    help="test aid: a ghost player the bubbles treat as real, at a magnetic bearing/range (nm) from "
                         "the scenario's home airbase (e.g. 090/100) or on an airbase by name; repeat for more")
    ap.add_argument("--see-all", action="store_true",
                    help="test aid: the F10 map shows every unit of both sides, labelled (as [server] see_all)")
    ap.add_argument("--air-start", metavar="WHERE[@FT]",
                    help="test aid: players' flights start in the air at an objective (by name) or BRG/NM from "
                         "their base, at FT (default 6000) (as [server] air_start)")
    ap.add_argument("--log", type=Path, default=DEFAULT_LOG,
                    help=f"also append the log to this file (default {DEFAULT_LOG}); no need for tee")
    ap.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    args = ap.parse_args()
    if missing := [m for m in ("lupa", "PIL") if importlib.util.find_spec(m) is None]:
        ap.error(f"missing Python packages ({', '.join(missing)}): start it with \"uv run python -m campaign.server\" (README.md)")
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if str(args.log):
        args.log.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(args.log, encoding="utf-8"))
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname).1s %(message)s", datefmt="%H:%M:%S")
    config = args.config or (DEFAULT_CONFIG if DEFAULT_CONFIG.exists() else None)
    try:
        settings = load_settings(config)
        if args.port is not None:
            settings.server.port = args.port
        if args.see_all:
            settings.server.see_all = True
        if args.air_start:
            settings.server.air_start = args.air_start
    except (SettingsError, OSError) as e:
        raise SystemExit(f"bad settings: {e}")
    save_path = args.save or Path(settings.server.save)

    snap = None
    if not args.new and save_path.exists():
        try:
            snap = load(save_path)
        except SaveError as e:
            raise SystemExit(f"can't load the save: {e}\n(fix it, pick an older {save_path.name}.N with "
                             f"--save, or start over with --new)")
    saved = snap.extra.get("scenario") if snap else None
    name = args.scenario or saved
    if not name:
        raise SystemExit("no scenario: pass --scenario NAME (e.g. khalkhalah)")
    if saved and name != saved:
        raise SystemExit(f"{save_path} is a {saved!r} campaign, not {name!r}; use --new to start {name!r} over "
                         f"(the old save is kept), or --save to pick another file")
    scenario = load_scenario(name)
    log.info("%s %s (scenario %s)", "loaded" if snap else "new campaign:", save_path, name)
    try:
        engine = Engine(settings, scenario, snap, save_path=save_path, ghosts=args.ghost)
    except ValueError as e:
        raise SystemExit(str(e))

    async def run() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        def on_signal() -> None:
            if stop.is_set():   # a second Ctrl-C: give up on a clean stop
                log.warning("stopping now, without waiting")
                os._exit(1)
            log.info("stopping (Ctrl-C again to quit at once)")
            stop.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, on_signal)
            except NotImplementedError:  # Windows: Ctrl-C raises KeyboardInterrupt instead
                pass
        await engine.run(stop)

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
