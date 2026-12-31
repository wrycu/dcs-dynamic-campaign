"""Operator settings, read from a TOML file such as ``config/campaign.toml``.

Distances are in nautical miles and times in seconds, the units a server operator thinks in;
they are converted to the engine's metres here. Unknown keys are an error, so a typo doesn't
silently fall back to a default.
"""
from __future__ import annotations

import logging
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import airframes
from .bubble import NM, BubbleConfig

log = logging.getLogger("campaign")

# TOML key in [bubble] -> (BubbleConfig field, multiplier to engine units)
BUBBLE_KEYS: dict[str, tuple[str, float]] = {
    "ground_spawn_nm": ("ground_spawn", NM),
    "ground_despawn_nm": ("ground_despawn", NM),
    "garrison_spawn_nm": ("garrison_spawn", NM),
    "garrison_despawn_nm": ("garrison_despawn", NM),
    "sam_spawn_margin_nm": ("threat_spawn_margin", NM),
    "sam_despawn_margin_nm": ("threat_despawn_margin", NM),
    "min_dwell_s": ("min_dwell", 1.0),
    "max_units": ("max_units", 1),
    "max_spawns_per_tick": ("max_spawns_per_tick", 1),
    "lookahead_s": ("lookahead_s", 1.0),
    "air_spawn_nm": ("air_spawn", NM),
    "air_despawn_nm": ("air_despawn", NM),
    "air_min_dwell_s": ("air_min_dwell", 1.0),
    "max_flights": ("max_flights", 1),
    "air_early_s": ("air_early_s", 1.0),
    "air_early_nm": ("air_early", NM),
    "air_start_lead_s": ("air_start_lead", 1.0),
}


class SettingsError(ValueError):
    pass


def bubble_config(section: dict[str, Any], base: BubbleConfig | None = None) -> BubbleConfig:
    """Apply a ``[bubble]`` table (nm/seconds) on top of ``base`` (default: BubbleConfig())."""
    unknown = set(section) - set(BUBBLE_KEYS)
    if unknown:
        raise SettingsError(f"unknown [bubble] settings: {', '.join(sorted(unknown))}; "
                            f"known: {', '.join(BUBBLE_KEYS)}")
    changes: dict[str, Any] = {}
    for key, value in section.items():
        field_name, scale = BUBBLE_KEYS[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SettingsError(f"[bubble] {key} must be a number, got {value!r}")
        changes[field_name] = int(value) if scale == 1 else float(value) * scale
    try:
        return replace(base or BubbleConfig(), **changes)
    except ValueError as e:
        raise SettingsError(f"[bubble]: {e}") from e


def _read(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise SettingsError(f"{path}: {e}") from e


def load_bubble_config(path: Path, base: BubbleConfig | None = None) -> BubbleConfig:
    return bubble_config(_read(path).get("bubble", {}), base)


# ---------- [server] ----------

PLAYER_STARTS = ("hot", "cold")


@dataclass
class ServerConfig:
    """How the campaign server runs (campaign/server.py)."""
    host: str = "127.0.0.1"         # the bridge listens here; DCS runs on the same machine
    port: int = 7341
    save: str = "build/saves/campaign.json"
    autosave_s: float = 30.0        # real seconds between saves while something changes
    status_s: float = 60.0          # real seconds between status lines on the console
    slot_sides: list[int] = field(default_factory=lambda: [0, 2])   # spectators and blue (PvE)
    player_start: str = "hot"       # players' flights start on the ramp "hot" (engines running) or "cold"
    # DCS's Saved Games folder on this PC (the one with Logs and Missions). "": the usual place (tools/build_test_missions.py).
    saved_games: str = ""
    # DCS's own folder on this PC, with the map in it: taxiways, scenery and radio frequencies are read from there. "": the usual place.
    dcs_dir: str = ""
    # The session mission (campaign/session.py), built when a flight lead commits: from this
    # template .miz (it needs a player aircraft to copy), written to this folder (where DCS loads it
    # from). "": the test missions' a2a.miz, and Saved Games/DCS/Missions/campaign-dev.
    mission_template: str = ""
    missions_dir: str = ""
    # Fly as a ride in a Humvee to the jets (campaign/rides.py), for players whose client script has
    # it (version 24); at this speed.
    ride_to_jet: bool = True
    ride_kmh: float = 50.0
    # Target photos (campaign/darkroom.py, backlog item 50): after a strike, BAI, SEAD or DEAD flight is
    # committed, the host's DCS (client script 37) loads a darkroom mission and photographs the
    # target for the kneeboard. Its camera's field of view across the screen (degrees; Run 77: 80
    # after DCS's zoom reset, on a 3440x1440 screen).
    darkroom: bool = True
    darkroom_fov: float = 80.0
    # The rest of a committed flight's squadron parked round its jets as statics, at most this many
    # (campaign/dressing.py; with the ride). 0: none.
    squadron_statics: int = 12
    # Every squadron's aircraft at home are parked at its airfield while a player is within this many
    # nm of it, gone again once they're all 10 nm further off (dressing.PARKED_OUT_M). 0: only the
    # committed flights' squadrons, round their jets.
    parked_nm: float = 40.0
    # The time buttons (the whiteboard's utility tab) go up to this many times real time (1: no fast time). The war runs
    # fast only while nobody's in DCS; it drops to real time when someone is, or when Fly opens for a
    # flight with players in it (server.py: speed_block).
    max_speed: int = 16
    # Ground crew round the committed flights' jets and the squadron's parked ones (campaign/ground_crew.py).
    ground_crew: bool = True
    # ...and round the parked aircraft at every other airbase while a player is within this many nm of
    # it, gone again once they're all 5 nm further off (dressing.CREW_OUT_M). 0: only the players' own.
    crew_nm: float = 10.0
    # Every airbase within parked_nm of a player has its works (camps, guard towers, gun pits, fuel,
    # ammunition, a fire station, a motor pool: campaign/base_works.py), as the parked aircraft do.
    base_works: bool = True
    # Each formation standing in DCS near players has its camp behind it: tents, a command post,
    # its supply trucks, fuel and ammunition, as much as its supply (campaign/camps.py, item 44).
    field_camps: bool = True
    # Each army depot near players has its yard: containers, fuel, ammunition, trucks, guard posts;
    # its stock destroyed shows as wrecks and costs the depot's stock (campaign/depots.py, item 44).
    depot_yards: bool = True
    # Vehicles destroyed in DCS leave their wrecks in the missions after: about a day near airfields and
    # other major sites, longer (but not all of them) elsewhere; so do aircraft on the ground at an
    # airfield (campaign/wrecks.py, item 15).
    vehicle_wrecks: bool = True
    # Formations away from their supply depot get it by road, in supply columns of trucks (in DCS
    # near players, and targets): one destroyed is that supply lost (campaign/ground_war.py, item 44).
    supply_convoys: bool = True
    # The players' jets' stand-ins as uncontrolled AI jets with the flight's loadout (campaign/rides.py);
    # off: statics, which show no weapons.
    armed_stand_ins: bool = True
    # A player flight grows by a jet for each player past its planned size, up to this many (campaign/seats.py).
    max_flight_size: int = 4
    # Every campaign message also goes to the chat (campaign/messages.py), for servers whose players
    # don't use the client script; otherwise only for those without it.
    messages_to_chat: bool = False
    # The briefing room and the kneeboards show the true state of the enemy's struck targets instead of
    # what the players' side believes (item 28, campaign/intel.py): testing, or a server that wants it.
    god_view: bool = False
    # Each player can switch god view on and off for themselves (the whiteboard's
    # utility tab); god_view is where everyone starts.
    god_view_toggle: bool = False
    # Not in the file: the campaign's played from its briefing room (campaign/room.py). Only a staged test
    # that puts its pilot straight into a jet builds missions without it.
    briefing_room: bool = True
    # GROUND's voice on the airfield's tower frequency (campaign/radio.py, item 66): the SRS server's address,
    # "127.0.0.1" or with a port, "127.0.0.1:5002". "": no radio, only the text. And the voice, one of Piper's.
    srs: str = ""
    srs_voice: str = "en_US-joe-medium"
    # SkyEye as the voice of blue's AWACS (campaign/skyeye.py, item 72). The password is only for an SRS server with coalition security
    # on: its External AWACS Mode's, for blue.
    awacs_voice: bool = False
    srs_awacs_password: str = ""
    # The AI flights of a player's package warn the players of missiles (campaign/package_calls.py). Each other too?
    ai_sam_warnings: bool = False
    ai_missile_warnings: bool = False
    # Test aid: the F10 map shows every unit and static of both sides, labelled, and external views
    # of any unit (campaign/base_mission.py SEE_ALL_OPTIONS), from the next mission. Also --see-all.
    see_all: bool = False
    # Test aid: players' flights start in the air at an objective (its name) or BRG/NM (magnetic, from
    # their base), at @FT (default 6000), e.g. "Et Turra@4000". Also --air-start.
    air_start: str = ""

    def __post_init__(self) -> None:
        if not 0 < self.port < 65536:
            raise ValueError("port must be 1-65535")
        if self.autosave_s <= 0 or self.status_s <= 0:
            raise ValueError("autosave_s and status_s must be positive")
        if not self.slot_sides or any(s not in (0, 1, 2) for s in self.slot_sides):
            raise ValueError("slot_sides must list sides 0 (spectators), 1 (red) or 2 (blue)")
        if not 5 <= self.ride_kmh <= 80:
            raise ValueError("ride_kmh must be 5-80")
        if not 0 <= self.squadron_statics <= 40:
            raise ValueError("squadron_statics must be 0-40")
        if not 0 <= self.parked_nm <= 200:
            raise ValueError("parked_nm must be 0-200")
        if not 0 <= self.crew_nm <= 200:
            raise ValueError("crew_nm must be 0-200")
        if not 1 <= self.max_speed <= 64:
            raise ValueError("max_speed must be 1-64")
        if not 1 <= self.max_flight_size <= 4:
            raise ValueError("max_flight_size must be 1-4")
        if not re.fullmatch(r"([^\s:]+(:\d{1,5})?)?", self.srs):
            raise ValueError('srs must be the SRS server\'s address, such as "127.0.0.1" or "127.0.0.1:5002", or ""')
        if not re.fullmatch(r"[a-z]{2}_[A-Z]{2}-\w+-(x_low|low|medium|high)", self.srs_voice):
            raise ValueError('srs_voice must be the name of a Piper voice, such as "en_US-joe-medium"')
        if self.player_start not in PLAYER_STARTS:
            raise ValueError(f"player_start must be one of {', '.join(PLAYER_STARTS)}")


# Gone since the briefing room took the war map window's place: still allowed in a file, and ignored.
RETIRED = {"map_refresh_s", "map_live_s", "briefing_room"}

SERVER_TYPES: dict[str, type | tuple[type, ...]] = {
    "host": str, "port": int, "save": str, "autosave_s": (int, float), "status_s": (int, float), "slot_sides": list,
    "player_start": str, "saved_games": str, "dcs_dir": str, "mission_template": str, "missions_dir": str,
    "ride_to_jet": bool, "ride_kmh": (int, float), "darkroom": bool, "darkroom_fov": (int, float), "squadron_statics": int, "ground_crew": bool, "crew_nm": (int, float), "base_works": bool, "field_camps": bool, "depot_yards": bool, "vehicle_wrecks": bool, "supply_convoys": bool, "armed_stand_ins": bool,
    "max_flight_size": int, "parked_nm": (int, float), "max_speed": int, "messages_to_chat": bool,
    "god_view": bool, "god_view_toggle": bool, "see_all": bool, "air_start": str, "srs": str, "srs_voice": str, "awacs_voice": bool, "srs_awacs_password": str,
    "ai_sam_warnings": bool, "ai_missile_warnings": bool,
}


def saved_games(cfg: Any) -> Path:
    """DCS's Saved Games folder: the setting's, or the usual place."""
    from tools.build_test_missions import SAVED_GAMES
    return Path(cfg.saved_games).expanduser() if getattr(cfg, "saved_games", "") else SAVED_GAMES


def dcs_dir(cfg: Any) -> Path:
    """DCS's own folder: the setting's, or the usual place."""
    from tools.extract_theater import DCS_DIR
    return Path(cfg.dcs_dir).expanduser() if getattr(cfg, "dcs_dir", "") else DCS_DIR


def server_config(section: dict[str, Any], base: ServerConfig | None = None) -> ServerConfig:
    """Apply a ``[server]`` table on top of ``base`` (default: ServerConfig())."""
    if old := RETIRED & set(section):
        log.warning("[server] %s: not a setting any more, take it out of the file", ", ".join(sorted(old)))
        section = {k: v for k, v in section.items() if k not in RETIRED}
    unknown = set(section) - set(SERVER_TYPES)
    if unknown:
        raise SettingsError(f"unknown [server] settings: {', '.join(sorted(unknown))}; "
                            f"known: {', '.join(SERVER_TYPES)}")
    for key, value in section.items():
        want = SERVER_TYPES[key]
        if (isinstance(value, bool) and want is not bool) or not isinstance(value, want):
            raise SettingsError(f"[server] {key} has the wrong type: {value!r}")
    try:
        return replace(base or ServerConfig(), **section)
    except ValueError as e:
        raise SettingsError(f"[server]: {e}") from e


# ---------- [squadrons] ----------

def squadron_picks(section: dict[str, Any]) -> dict[int, str]:
    """A ``[squadrons]`` table: player squadron number -> airframe. "" leaves the scenario's."""
    out: dict[int, str] = {}
    for key, value in section.items():
        m = re.fullmatch(r"squadron_([1-9]\d*)", key)
        if m is None:
            raise SettingsError(f"unknown [squadrons] setting: {key}; they're squadron_1, squadron_2...")
        if not isinstance(value, str):
            raise SettingsError(f"[squadrons] {key} must be an airframe in quotes, got {value!r}")
        if value.strip():
            try:
                airframes.find(value)
            except ValueError as e:
                raise SettingsError(f"[squadrons] {key}: {e}") from e
            out[int(m[1])] = value
    return out


@dataclass
class Settings:
    server: ServerConfig
    bubble: BubbleConfig
    squadrons: dict[int, str] = field(default_factory=dict)   # airframes for a new campaign's player squadrons


def load_settings(path: Path | None) -> Settings:
    """The whole settings file; without one, the defaults. Unknown sections are an error too."""
    doc = _read(path) if path else {}
    unknown = set(doc) - {"server", "bubble", "squadrons"}
    if unknown:
        raise SettingsError(f"unknown sections: {', '.join(sorted(unknown))}; known: server, bubble, squadrons")
    return Settings(server=server_config(doc.get("server", {})), bubble=bubble_config(doc.get("bubble", {})),
                    squadrons=squadron_picks(doc.get("squadrons", {})))
