"""Static facts about DCS unit types that the engine needs and DCS can't tell it cheaply.

Ranges are approximate maximum engagement ranges against aircraft, in metres. They only need
to be good enough to decide how early a site must exist in DCS before a player reaches it.
"""
from __future__ import annotations

from typing import Iterable, TYPE_CHECKING

from .model import Side

if TYPE_CHECKING:
    from .model import CampaignState, Flight

KT = 1852 / 3600   # m/s per knot

# Air-defence engagement range by DCS unit type (launchers and self-contained systems).
THREAT_RANGE_M: dict[str, float] = {
    # long range
    "S-300PS 5P85C ln": 75_000,
    "S-300PS 5P85D ln": 75_000,
    "Patriot ln": 100_000,
    "S_75M_Volhov": 40_000,          # SA-2
    "Hawk ln": 45_000,
    # medium range
    "SA-11 Buk LN 9A310M1": 35_000,
    "Kub 2P25 ln": 22_000,           # SA-6
    "5p73 s-125 ln": 15_000,         # SA-3
    "NASAMS_LN_C": 25_000,
    "NASAMS_LN_B": 20_000,
    # short range
    "Tor 9A331": 12_000,
    "Osa 9A33 ln": 10_000,
    "2S6 Tunguska": 8_000,
    "Roland ADS": 8_000,
    "Strela-10M3": 5_000,
    "Strela-1 9P31": 4_200,
    "M1097 Avenger": 5_000,
    "M48 Chaparral": 6_000,
    "SA-18 Igla manpad": 5_000,
    "Soldier stinger": 4_500,
    # guns
    "ZSU-23-4 Shilka": 2_500,
    "ZSU_57_2": 4_000,
    "ZU-23 Emplacement": 2_500,
    "Gepard": 4_000,
    "Vulcan": 2_000,
    "ZU-23 Emplacement Closed": 2_500,
    "Ural-375 ZU-23": 2_500,
    "S-60_Type59_Artillery": 5_000,
    "bofors40": 3_000,
    "M45_Quadmount": 1_500,
}

# Radars and command posts that belong in the middle of a SAM site rather than on its ring.
SAM_CORE: set[str] = {
    "S-300PS 40B6M tr", "S-300PS 40B6MD sr", "S-300PS 64H6E sr", "S-300PS 54K6 cp",
    "SA-11 Buk SR 9S18M1", "SA-11 Buk CC 9S470M1",
    "Kub 1S91 str",
    "snr s-125 tr", "p-19 s-125 sr",
    "SNR_75V",
    "Patriot str", "Patriot cp", "Patriot ECS", "Patriot AMG", "Patriot EPP",
    "Hawk sr", "Hawk tr", "Hawk pcp", "Hawk cwar",
    "NASAMS_Radar_MPQ64F1", "NASAMS_Command_Post",
    "55G6 EWR", "1L13 EWR",
}

# Radars with nothing to fire: on DCS's own alarm state (auto) they stay packed up, their antennas folded.
EARLY_WARNING: frozenset[str] = frozenset({"55G6 EWR", "1L13 EWR"})

# DCS country ids used for campaign spawns. CJTF Blue/Red exist in every modern mission's
# coalition lists, so they avoid depending on which real countries the .miz assigns.
COUNTRY_FOR_SIDE: dict[Side, int] = {
    Side.BLUE: 80,  # CJTF_BLUE
    Side.RED: 81,   # CJTF_RED
}


# Cruise true airspeed by DCS aircraft type, in knots: what the engine flies a flight at when it
# isn't in DCS, and what DCS routes ask for. Typical medium-altitude cruise, not maximum speed.
CRUISE_KT: dict[str, float] = {
    # fighters and attack
    "FA-18C_hornet": 450, "F-16C_50": 480, "F-15C": 480, "F-15ESE": 480, "F-14A-135-GR": 450, "F-14B": 450,
    "F-4E-45MC": 450, "F-5E-3": 420, "M-2000C": 470, "Mirage-F1CE": 450, "Mirage-F1EE": 450, "JF-17": 450,
    "AV8BNA": 420, "A-10C": 300, "A-10C_2": 300, "A-4E-C": 400,
    "MiG-29A": 480, "MiG-29S": 480, "MiG-29G": 480, "MiG-31": 500, "MiG-25PD": 500, "MiG-23MLD": 480,
    "MiG-21Bis": 450, "Su-27": 480, "Su-33": 480, "J-11A": 480, "Su-30": 480, "Su-34": 460, "Su-24M": 450,
    "Su-25": 380, "Su-25T": 380, "Su-17M4": 430, "L-39ZA": 300, "Tornado IDS": 450,
    # bombers
    "B-52H": 450, "B-1B": 480, "Tu-22M3": 470, "Tu-95MS": 400, "Tu-160": 480,
    # support
    "KC-135": 450, "KC135MPRS": 450, "KC130": 290, "IL-78M": 420, "S-3B Tanker": 350,
    "E-3A": 430, "A-50": 430, "E-2C": 290, "KJ-2000": 430,
    "C-130": 290, "C-17A": 450, "IL-76MD": 430, "An-26B": 230, "An-30M": 230, "Yak-40": 300,
    # drones and helicopters
    "MQ-9 Reaper": 170, "MQ-1A Predator": 70,
    "AH-64D_BLK_II": 120, "Ka-50": 140, "Ka-50_3": 140, "Mi-24P": 140, "Mi-8MT": 120, "UH-1H": 100,
    "SA342M": 120, "CH-47Fbl1": 140, "UH-60A": 130,
}
DEFAULT_CRUISE_KT = 430


# Combat radius by DCS aircraft type, in nautical miles: how far out a loaded sortie can fly and still
# get home with a reserve (typical tanks, medium altitude, no tanker). The planner keeps each flight's
# whole route (out to the package's RV, in, off target, and home) under twice this.
COMBAT_RADIUS_NM: dict[str, float] = {
    # fighters and attack
    "FA-18C_hornet": 330, "F-16C_50": 340, "F-15C": 500, "F-15ESE": 600, "F-14A-135-GR": 450, "F-14B": 450,
    "F-4E-45MC": 350, "F-5E-3": 200, "M-2000C": 350, "Mirage-F1CE": 300, "Mirage-F1EE": 300, "JF-17": 350,
    "AV8BNA": 250, "A-10C": 250, "A-10C_2": 250, "A-4E-C": 300,
    "MiG-29A": 300, "MiG-29S": 330, "MiG-29G": 300, "MiG-31": 400, "MiG-25PD": 350, "MiG-23MLD": 350,
    "MiG-21Bis": 200, "Su-27": 600, "Su-33": 550, "J-11A": 600, "Su-30": 650, "Su-34": 600, "Su-24M": 330,
    "Su-25": 220, "Su-25T": 220, "Su-17M4": 300, "L-39ZA": 200, "Tornado IDS": 450,
    # bombers
    "B-52H": 3500, "B-1B": 2500, "Tu-22M3": 1200, "Tu-95MS": 3500, "Tu-160": 3000,
    # helicopters
    "AH-64D_BLK_II": 120, "Ka-50": 120, "Ka-50_3": 120, "Mi-24P": 110, "Mi-8MT": 150, "UH-1H": 100,
    "SA342M": 100, "CH-47Fbl1": 200, "UH-60A": 150,
    # support: out to an orbit and back, with hours on station (campaign/support.py)
    "E-3A": 1000, "A-50": 1000, "E-2C": 500, "KJ-2000": 1000,
    "KC-135": 1500, "KC135MPRS": 1500, "KC130": 1000, "IL-78M": 1500, "S-3B Tanker": 600,
}
DEFAULT_RADIUS_NM = 300

# Support aircraft (campaign/support.py). A tanker's refuelling kind, and each receiver's: a boom
# tanker only refuels boom receivers (receptacle), a basket (drogue) tanker probe-equipped ones.
TANKER_KIND: dict[str, str] = {
    "KC-135": "boom", "KC135MPRS": "basket", "KC130": "basket", "S-3B Tanker": "basket", "IL-78M": "basket",
}
RECEIVER_KIND: dict[str, str] = {
    "F-16C_50": "boom", "F-15C": "boom", "F-15ESE": "boom", "A-10C": "boom", "A-10C_2": "boom", "F-4E-45MC": "boom",
    "B-52H": "boom", "B-1B": "boom",
    "FA-18C_hornet": "basket", "AV8BNA": "basket", "F-14A-135-GR": "basket", "F-14B": "basket",
    "M-2000C": "basket", "Mirage-F1CE": "basket", "Mirage-F1EE": "basket", "JF-17": "basket", "Tornado IDS": "basket",
    "Su-24M": "basket", "Su-30": "basket", "Su-33": "basket", "Su-34": "basket", "MiG-31": "basket",
    "Tu-22M3": "basket", "Tu-95MS": "basket", "Tu-160": "basket",
}
# Support aircraft's speed on station, knots true airspeed (campaign/flight_spawn.py: instead of the
# usual ORBIT_SPEED share of cruise, which left an E-3 at 30,000 ft near 180 KIAS). Tankers at their
# track's altitude (support.ALT_M), at a speed their receivers refuel at: boom about 290 KIAS at
# 25,000 ft, basket (Hornets, Harriers) about 270 KIAS at 21,000 ft; AWACS about 285 KIAS at 30,000 ft.
ORBIT_KT: dict[str, float] = {
    "E-3A": 450, "A-50": 440, "KJ-2000": 450, "E-2C": 300,
    "KC-135": 420, "KC135MPRS": 380, "KC130": 300, "IL-78M": 400, "S-3B Tanker": 330,
}

# AWACS radar: how far out it sees aircraft, nautical miles.
AWACS_RANGE_NM: dict[str, float] = {"E-3A": 200, "KJ-2000": 200, "A-50": 150, "E-2C": 150}

# Support tracks' radios (MHz, AM) and tankers' air-to-air TACAN (channel, mode), by side and
# track (campaign/support.py ``Track.key``): the same for every jet that flies the track, so
# players' presets and the kneeboard stay right through reliefs.
SUPPORT_COMMS: dict[tuple[Side, str], dict] = {
    (Side.BLUE, "AWACS"): {"freq_mhz": 251.0},
    (Side.BLUE, "TANKER boom"): {"freq_mhz": 252.0, "tacan": [41, "Y"]},
    (Side.BLUE, "TANKER basket"): {"freq_mhz": 253.0, "tacan": [42, "Y"]},
    (Side.RED, "AWACS"): {"freq_mhz": 124.0},
    (Side.RED, "TANKER boom"): {"freq_mhz": 125.0, "tacan": [43, "Y"]},
    (Side.RED, "TANKER basket"): {"freq_mhz": 126.0, "tacan": [44, "Y"]},
}


# A module's folder in DCS's Mods/aircraft (what the client script reports: what this PC can fly)
# -> the unit types it flies. A folder not listed flies the type of its own name, if there is one.
MODULE_TYPES: dict[str, tuple[str, ...]] = {
    "FA-18C": ("FA-18C_hornet",), "F-16C": ("F-16C_50",), "F-15E": ("F-15ESE",), "F-14": ("F-14A-135-GR", "F-14B"),
    "A-10C": ("A-10C",), "A-10C_2": ("A-10C_2",), "AV8BNA": ("AV8BNA",), "M-2000C": ("M-2000C",),
    "F-5E": ("F-5E-3",), "MiG-21bis": ("MiG-21Bis",), "Mirage-F1": ("Mirage-F1CE", "Mirage-F1EE", "Mirage-F1BE"),
    "F-4E": ("F-4E-45MC",), "AH-64D": ("AH-64D_BLK_II",), "Ka-50": ("Ka-50", "Ka-50_3"),
    "SA342": ("SA342M", "SA342L", "SA342Mistral", "SA342Minigun"), "UH-1H": ("UH-1H",), "Mi-8MTV2": ("Mi-8MT",),
    # Flaming Cliffs: one folder, several jets
    "Flaming Cliffs": ("F-15C", "Su-27", "Su-33", "MiG-29A", "MiG-29S", "MiG-29G", "A-10A", "Su-25", "J-11A"),
    "F-15C": ("F-15C",), "MiG-29 Fulcrum": ("MiG-29A", "MiG-29S", "MiG-29G"), "Su-27": ("Su-27",),
}


def flyable_types(modules: Iterable[str]) -> set[str]:
    """The unit types the module folders (Mods/aircraft) fly."""
    out: set[str] = set()
    for m in modules:
        out.update(MODULE_TYPES.get(m, (m,)))
    return out


def module_for(aircraft_type: str) -> str:
    """The module a type needs, for a message: "F-16C"; the type itself if not known."""
    return next((m for m, types in MODULE_TYPES.items() if aircraft_type in types), aircraft_type)


def support_comms(side: Side, key: str) -> dict:
    """A support track's radio and TACAN (``SUPPORT_COMMS``); {} if it has none."""
    return dict(SUPPORT_COMMS.get((side, key), {}))


def tacan_hz(channel: int, mode: str) -> int:
    """The frequency DCS's ActivateBeacon wants for a TACAN channel (1-126, X or Y), Hz."""
    if not 1 <= channel <= 126 or mode not in ("X", "Y"):
        raise ValueError(f"no TACAN channel {channel}{mode}")
    if mode == "Y":
        base = 1088 if channel < 64 else 1025
    else:
        base = 962 if channel < 64 else 1151
    return (base + channel - (1 if channel < 64 else 64)) * 1_000_000


def combat_radius_m(aircraft_type: str) -> float:
    """A DCS aircraft type's combat radius, metres (DEFAULT_RADIUS_NM if not listed)."""
    return COMBAT_RADIUS_NM.get(aircraft_type, DEFAULT_RADIUS_NM) * 1852


def cruise_ms(aircraft_type: str) -> float:
    """Cruise true airspeed for a DCS aircraft type, m/s (DEFAULT_CRUISE_KT if not listed)."""
    return CRUISE_KT.get(aircraft_type, DEFAULT_CRUISE_KT) * KT


def flight_cruise_ms(state: CampaignState, flight: Flight) -> float:
    """A flight's cruise speed: its type's, or, in a package, the slowest of the package's flights,
    so the package stays together and meets its times on target."""
    def own(f: Flight) -> float:
        sq = state.squadrons.get(f.squadron_id)
        return cruise_ms(sq.aircraft_type) if sq else DEFAULT_CRUISE_KT * KT

    pkg = state.packages.get(flight.package_id)
    members = [state.flights[i] for i in pkg.flight_ids if i in state.flights] if pkg else []
    return min([own(f) for f in members] + [own(flight)])


def threat_range(composition: dict[str, int]) -> float:
    """Largest air-defence engagement range among the types present (0 if none)."""
    return max((THREAT_RANGE_M.get(t, 0.0) for t, n in composition.items() if n > 0), default=0.0)
