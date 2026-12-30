"""The comms plan: blue's radio frequencies (asked for 2026-12-15).

Every blue flight gets its own frequency, every package one, and every support track (AWACS,
the tankers) one that each jet flying it uses, so reliefs keep it. Our troops in a battle have one too, by the place
it's for: while there's a battle, or a CAS flight on its way there. All UHF AM, 225-400 MHz in
25 kHz steps, which every jet's UHF radio takes; but a flight of jets with one UHF radio and a VHF one (``VHF_FLIGHT``: the
Viper) has its own on VHF AM, so that its pilots can listen to the package on the other. Drawn at random from the campaign's seed (each
campaign's differ) and never one in use: no other live flight or package, no support track (red's
included), no airfield's tower on the map and not guard (243.0). A finished flight's (and a
package with none still flying) is free again.

The frequencies live on the model (``Flight.freq_mhz``, ``Package.freq_mhz``,
``SideState.support_freqs`` and ``battle_freqs``); a support flight's also on its station (the ORBIT's ``freq_mhz``,
which its spawn and the kneeboard read). ``Comms`` (an Engine system) hands them out as flights
are planned; ``presets`` is a player flight's channels, which the session mission loads into its
jets' UHF radios and the kneeboard's COMMS page lists.
"""
from __future__ import annotations

import functools
import json
import logging
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from .catalog import SUPPORT_COMMS
from .model import FlightState, CampaignState, Flight, Side

log = logging.getLogger("campaign")

SIDE = Side.BLUE
LOW_KHZ, HIGH_KHZ, STEP_KHZ = 225_000, 399_975, 25
VHF_LOW_KHZ, VHF_HIGH_KHZ = 138_000, 151_975     # above the airfields' towers and DCS's own VHF
VHF_FLIGHT = ("F-16C_50",)
GUARD_MHZ = 243.0
OVER_S = 600.0
DONE = (FlightState.LANDED, FlightState.LOST)
SUPPORT_TRACKS = tuple(key for side, key in SUPPORT_COMMS if side is SIDE)


@functools.lru_cache(maxsize=None)
def map_towers(theatre: str) -> tuple[float, ...]:
    """The map's airfield towers' frequencies (MHz), from DCS's radio.lua (campaign/navaids.py)."""
    from . import navaids
    from tools.extract_theater import DCS_DIR
    return tuple(m for a in navaids.load(DCS_DIR, theatre).values() for m in (a.uhf_mhz, a.vhf_mhz) if m)


def khz(mhz: float) -> int:
    return int(round(mhz * 1000))


def mhz_text(mhz: float) -> str:
    return f"{mhz:.3f}"


def live(state: CampaignState, f: Flight) -> bool:
    return f.state not in DONE


def in_use(state: CampaignState, also: Iterable[float] = ()) -> set[int]:
    """Every frequency taken (kHz): live flights and packages, support tracks, ``also``."""
    used = {khz(m) for m in also}
    used.add(khz(GUARD_MHZ))
    for (side, key), c in SUPPORT_COMMS.items():
        if side is not SIDE and c.get("freq_mhz"):
            used.add(khz(c["freq_mhz"]))
    used |= {khz(m) for m in state.sides[SIDE].support_freqs.values()} if SIDE in state.sides else set()
    used |= {khz(m) for m in state.sides[SIDE].battle_freqs.values()} if SIDE in state.sides else set()
    for f in state.flights.values():
        if f.freq_mhz and live(state, f):
            used.add(khz(f.freq_mhz))
    for p in state.packages.values():
        if p.freq_mhz and any(live(state, f) for fid in p.flight_ids if (f := state.flights.get(fid))):
            used.add(khz(p.freq_mhz))
    return used


def is_vhf(mhz: float) -> bool:
    return 0 < khz(mhz) < LOW_KHZ


def draw(seed: str, key: str, used: set[int], vhf: bool = False) -> float:
    """A free frequency (MHz) for ``key``: its own random sequence in the campaign's ``seed``."""
    rng = random.Random(f"comms:{seed}:{key}")
    low, high = (VHF_LOW_KHZ, VHF_HIGH_KHZ) if vhf else (LOW_KHZ, HIGH_KHZ)
    n = (high - low) // STEP_KHZ + 1
    for _ in range(4 * n):
        k = low + rng.randrange(n) * STEP_KHZ
        if k not in used:
            used.add(k)
            return k / 1000
    raise RuntimeError(f"comms: no free {'VHF' if vhf else 'UHF'} frequency")


@dataclass
class Comms:
    """Hands out blue's frequencies: an Engine system (see the module docstring). Each tick it
    gives the flights planned since theirs."""
    state: CampaignState
    seed: str = "campaign"
    # Frequencies no one gets (MHz): the map's airfield towers. Called once, when first needed.
    towers: Callable[[], Iterable[float]] = field(default=lambda: ())
    name = "comms"
    over: dict[str, float] = field(default_factory=dict)      # battles' ends (campaign time): their frequency stays a while
    _towers: list[float] | None = field(default=None, repr=False)

    def export(self) -> dict[str, Any]:
        return {}

    def restore(self, data: dict[str, Any]) -> None:
        pass

    def on_hello(self, hello: Any, new_run: bool) -> None:
        pass

    def on_event(self, data: dict[str, Any]) -> None:
        pass

    def advance(self, t0: float, t1: float) -> None:
        self.assign(self.state)

    async def tick(self) -> None:
        pass

    def tower_freqs(self) -> list[float]:
        if self._towers is None:
            try:
                self._towers = [float(m) for m in self.towers() if m]
            except Exception as e:  # noqa: BLE001 - the plan goes ahead without them
                log.warning("COMMS the airfields' frequencies unknown (%s): they may be given out", e)
                self._towers = []
        return self._towers

    def assign(self, state: CampaignState) -> int:
        """Give every live blue flight, package and support track without one its frequency;
        how many it gave. A support flight's station takes its track's."""
        if SIDE not in state.sides:
            return 0
        used = None
        n = 0
        ss = state.sides[SIDE]
        for key in SUPPORT_TRACKS:
            if key not in ss.support_freqs:
                used = used if used is not None else in_use(state, self.tower_freqs())
                ss.support_freqs[key] = draw(self.seed, f"support:{key}", used)
                n += 1
        fought = set(state.battles) | {t for f in state.flights.values() if f.mission == "CAS" and live(state, f) and (t := state.target_id(f))
                                       and (sq := state.squadrons.get(f.squadron_id)) is not None and sq.side is SIDE}
        self.over = {a: self.over.get(a, state.clock) for a in ss.battle_freqs if a not in fought}
        for at in [a for a, t in self.over.items() if state.clock - t >= OVER_S]:      # its troops may have a last word
            del ss.battle_freqs[at]
        for at in sorted(fought - set(ss.battle_freqs)):
            used = used if used is not None else in_use(state, self.tower_freqs())
            ss.battle_freqs[at] = draw(self.seed, f"battle:{at}", used)
            n += 1
        for p in state.packages.values():
            if p.side is not SIDE or p.freq_mhz:
                continue
            flights = [f for fid in p.flight_ids if (f := state.flights.get(fid))]
            if not any(live(state, f) for f in flights):
                continue
            track = support_track(flights)
            if track:   # a support package: its track's
                p.freq_mhz = ss.support_freqs[track]
                continue
            used = used if used is not None else in_use(state, self.tower_freqs())
            p.freq_mhz = draw(self.seed, f"package:{p.id}", used)
            n += 1
        for f in state.flights.values():
            if not live(state, f) or state.squadrons.get(f.squadron_id) is None \
                    or state.squadrons[f.squadron_id].side is not SIDE:
                continue
            track = support_track([f])
            if track:
                freq = ss.support_freqs[track]
                for w in f.waypoints:
                    if w.action == "ORBIT" and "support" in w.params:
                        w.params["freq_mhz"] = freq
                if f.freq_mhz != freq:
                    f.freq_mhz = freq
                continue
            vhf = state.squadrons[f.squadron_id].aircraft_type in VHF_FLIGHT
            if f.freq_mhz and (f.committed or is_vhf(f.freq_mhz) == vhf):     # one from before Vipers had theirs on VHF gets another
                continue
            used = used if used is not None else in_use(state, self.tower_freqs())
            f.freq_mhz = draw(self.seed, f"flight:{f.id}", used, vhf)
            n += 1
        return n


def ai_radio(state: CampaignState, f: Flight) -> float | None:
    """What a blue AI flight talks on (its DCS group's frequency): its package's, so players in the
    package hear it on their second radio; its own if the package has none. Support flies its
    track's (flight_spawn.comms_of); red: DCS's default."""
    sq = state.squadrons.get(f.squadron_id)
    if sq is None or sq.side is not SIDE or support_track([f]):
        return None
    p = state.packages.get(f.package_id)
    return (p.freq_mhz if p is not None and p.freq_mhz else f.freq_mhz) or None


def support_track(flights: list[Flight]) -> str:
    """The support track (``Track.key``) the flights fly, if any."""
    for f in flights:
        for w in f.waypoints:
            if w.action == "ORBIT" and w.params.get("support") in SUPPORT_TRACKS:
                return w.params["support"]
    return ""


# ---------- a player flight's presets ----------

RADIOS = Path(__file__).parent.parent / "data" / "radios.json"


@functools.lru_cache(maxsize=1)
def _radios() -> dict[str, list[dict[str, Any]]]:
    return json.loads(RADIOS.read_text(encoding="utf-8"))


def jet_radios(aircraft_type: str) -> list[dict[str, Any]]:
    """The jet's radios with DCS's own presets, and which take UHF (tools/extract_radios.py); none if it's not known."""
    return _radios().get(aircraft_type, [])


def second_radio(pre: list["Preset"]) -> list["Preset"]:
    """The second UHF radio's channels: the package on the first two, so that it starts on it and channel 2 is what it is on the first radio.
    (They were swapped: channel 2 of the kneeboard was the flight's there, and the package wasn't heard, 2026-12-30.)"""
    if len(pre) < 2 or (pre[0].name, pre[1].name) != ("FLIGHT", "PACKAGE"):
        return list(pre)
    b = pre[1]
    return [Preset(1, b.name, b.who, b.mhz), b] + list(pre[2:])


@dataclass(frozen=True)
class Preset:
    channel: int
    name: str       # short, for the jet's channel name: "FLIGHT", "PACKAGE", "AWACS"...
    who: str        # for the kneeboard: "Uzi 4", "Package (Damascus)", "Overlord"...
    mhz: float
    radio: int = 1  # 2: the VHF radio's, for a flight whose own is on VHF


def presets(state: CampaignState, f: Flight, towers: list[tuple[str, float]] = (),
            support_names: dict[str, str] | None = None, troops: str = "") -> list[Preset]:
    """The flight's radio channels, in order: its own, its package's, the support tracks', then
    ``towers`` ((name, MHz): its departure and recovery airfields), and for a CAS flight our troops' where it's going (``troops``: who
    they are, for the kneeboard), last so that it moves none of the others. Missing ones are left out."""
    out: list[tuple[str, str, float]] = []
    if f.freq_mhz:
        out.append(("FLIGHT", f.callsign, f.freq_mhz))
    p = state.packages.get(f.package_id)
    if p is not None and p.freq_mhz:
        out.append(("PACKAGE", "Package", p.freq_mhz))
    ss = state.sides.get(SIDE)
    for key in SUPPORT_TRACKS:
        m = ss.support_freqs.get(key) if ss else None
        if m:
            name = "AWACS" if key == "AWACS" else ("BOOM" if "boom" in key else "BASKET")
            label = (support_names or {}).get(key) or ("AWACS" if key == "AWACS" else
                                                        f"Tanker ({key.split()[-1]})")
            out.append((name, label, m))
    seen = set()
    for name, m in towers:
        if m and khz(m) not in seen:
            seen.add(khz(m))
            out.append(("TOWER", name, m))
    m = ss.battle_freqs.get(state.target_id(f)) if ss and f.mission == "CAS" else None
    if m:
        out.append(("TROOPS", troops or "Our troops", m))
    vhf = [x for x in out if is_vhf(x[2])]
    return [Preset(i, n, w, m, 2) for i, (n, w, m) in enumerate(vhf, 1)] + \
        [Preset(i, n, w, m) for i, (n, w, m) in enumerate((x for x in out if x not in vhf), 1)]


def flight_presets(state: CampaignState, theater: Any, f: Flight, airfields: dict[int, Any] | None = None,
                   airbases: dict[str, dict] | None = None) -> list[Preset]:
    """``presets`` with the towers of the flight's departure and recovery airfields (their UHF,
    from ``airfields``: campaign/navaids.py's, by DCS airdrome id; ``airbases``: DCS's, for the ids)."""
    from . import navaids
    sq = state.squadrons[f.squadron_id]
    land = next((w.params.get("base") for w in f.waypoints if w.action == "LAND"), None) or sq.base_id
    towers = []
    for oid in dict.fromkeys((sq.base_id, land)):
        o = theater.objectives.get(oid) if theater is not None else None
        if o is None or not o.dcs_airbase or not airfields:
            continue
        ab = (airbases or {}).get(o.dcs_airbase) or {}
        info = airfields.get(int(ab["id"])) if "id" in ab else navaids.by_name(airfields, o.dcs_airbase)
        if info is not None and info.uhf_mhz:
            towers.append((f"{o.name} tower", info.uhf_mhz))
    o = theater.objectives.get(state.target_id(f)) if theater is not None else None
    return presets(state, f, towers, troops=f"Troops at {o.name}" if o is not None else "")
