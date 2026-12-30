"""SkyEye as the voice of blue's AWACS (backlog item 72).

`SkyEye <https://github.com/dharmab/skyeye>`_ is a GCI bot on SRS: players ask it for a picture or a bogey dope, and it warns them of
threats. It's a program of its own, run here as long as the campaign's own AWACS is on station and somebody's in a jet; it leaves with the
AWACS, or when that's shot down. The next one on station has another callsign, so it's started again as that one.

SkyEye takes what it sees from Tacview's real-time telemetry. It gets it from here instead (``Feed``), so nobody needs Tacview and it only
knows what the AWACS would: aircraft in the air within its radar's range (``catalog.AWACS_RANGE_NM``), in DCS or not. Terrain hides nothing
yet. Names in the feed are how it finds who's calling and whom to warn:

- players' jets have their callsigns (Pontiac 6-1), which is what they say, whatever they're called in DCS and SRS;
- AI flights of ours are in brackets, which it takes for a clan's tag with no callsign: it knows they're friends and doesn't warn them;
- tankers have theirs, for "vector to tanker".

It warns only those whose name in the feed is also somebody's on its frequency in SRS. A player's name there is their own, so each of their
jets has a client of ours there with its callsign, which says nothing (``_tune``). (Its option to warn everybody,
``--threat-monitoring-requires-srs=false``, warns nobody in v1.10.2: ``radar.Threats`` takes "no SRS" for "not on the frequency".)

Optional: on with ``srs`` and ``awacs_voice``. The SRS server needs nothing for it, unless it has coalition security on: then nobody hears it
without External AWACS Mode, whose password for blue is ``srs_awacs_password``. The program and its speech model are downloaded the first time (``FILES``); it listens on the graphics card, with about 750 MB of its memory.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import itertools
import logging
import math
import os
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import geo
from .air_war import AIRBORNE
from .bridge import BridgeError
from .catalog import AWACS_RANGE_NM
from .model import Flight, Pos, Side, SpawnState
from .radio import BLUE
from .srs import DEFAULT_PORT, Radio, SrsClient
from .support import orbit_of, support_flights

log = logging.getLogger("campaign")

NM = 1852.0
VERSION = "v1.10.2"
RELEASE = f"https://github.com/dharmab/skyeye/releases/download/{VERSION}"
MODEL = "ggml-small.en.bin"
# What's downloaded, by sys.platform: (address, SHA-256). Another version needs its own.
PROGRAMS = {
    "linux": (f"{RELEASE}/skyeye-linux-amd64-vulkan.tar.gz", "adf4cc7a8d99631dac8335f3735809260c268a72234d10a1490b84be65de7a89"),
    "win32": (f"{RELEASE}/skyeye-windows-amd64-vulkan.zip", "cefd95bf9fef969f5cbc2baabd63a06e5c128bc4da8d3dd2da1fa54ca0484c25"),
}
MODEL_FROM = (f"https://huggingface.co/ggerganov/whisper.cpp/resolve/main/{MODEL}",
              "c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d")
LOOK_EVERY = "5s"            # it looks at the feed: less often than that's told (the bridge's telemetry, every 3 s). Seen twice in the
                             # same place an aircraft stands still, and it leaves out what doesn't fly
PICTURE_EVERY = "5m"         # its unasked picture
LINGER_S = 300.0             # it stays this long after the last player's out of their jet
RETRY_S = 60.0               # before it's started again, or downloaded again, after a failure
STOP_S = 5.0
DCS_SILENCE = 7              # DCS's AI option "Silence"
APART_M = 900.0              # wingmen that aren't in DCS are put this far from each other
COALITION = {Side.BLUE: "Enemies", Side.RED: "Allies"}      # as Tacview has them
NOT_OVERLORD = "Magic"       # SkyEye's author asks not to use "Overlord" with it: that's another bot's


@dataclass(frozen=True)
class Contact:
    id: int
    type: str
    side: Side
    name: str                # "": none, as the enemy's
    lat: float
    lon: float
    alt_m: float
    hdg: float


class Feed:
    """Tacview's real-time telemetry, for one or more SkyEyes on this PC."""

    def __init__(self) -> None:
        self.server: asyncio.Server | None = None
        self.told: dict[asyncio.StreamWriter, set[int]] = {}       # who's listening -> the contacts they know
        self.start_date = dt.datetime(2026, 6, 1, 12)
        self.bullseye: tuple[float, float] | None = None           # latitude, longitude
        self.t, self.contacts = 0.0, list[Contact]()

    @property
    def port(self) -> int:
        return self.server.sockets[0].getsockname()[1]

    async def open(self) -> None:
        if self.server is None:
            self.server = await asyncio.start_server(self._client, "127.0.0.1", 0)

    async def close(self) -> None:
        for w in list(self.told):
            w.close()
        self.told.clear()
        if self.server is not None:
            self.server.close()
            self.server = None

    async def _client(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            w.write(b"XtraLib.Stream.0\nTacview.RealTimeTelemetry.0\nCampaign\n\0")
            await asyncio.wait_for(r.readuntil(b"\0"), 10)
            head = ["FileType=text/acmi/tacview", "FileVersion=2.2", f"0,ReferenceTime={self.start_date:%Y-%m-%dT%H:%M:%SZ}",
                    "0,ReferenceLongitude=0", "0,ReferenceLatitude=0", f"#{self.t:.2f}"]
            if self.bullseye is not None:
                lat, lon = self.bullseye
                head += [f"{n:x},T={lon:.6f}|{lat:.6f}|0,Type=Navaid+Static+Bullseye,Coalition={c}" for n, c in enumerate(COALITION.values(), 1)]
            w.write(("\n".join(head) + "\n").encode())
            self.told[w] = set()
            self._send(w)
            await r.read()              # it says nothing more: till it goes
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
            pass
        finally:
            self.told.pop(w, None)
            w.close()

    def publish(self, t: float, contacts: list[Contact]) -> None:
        """What's seen at ``t`` (seconds since ``start_date``). Those not in it any more have faded."""
        self.t, self.contacts = t, contacts
        for w in list(self.told):
            self._send(w)

    def _send(self, w: asyncio.StreamWriter) -> None:
        known = self.told[w]
        out = [f"#{self.t:.2f}"]
        for c in self.contacts:
            line = f"{c.id:x},T={c.lon:.6f}|{c.lat:.6f}|{c.alt_m:.0f}|0|0|{c.hdg:.1f}|||{c.hdg:.1f}"
            if c.id not in known:
                line += f",Type=Air+FixedWing,Name={c.type},Coalition={COALITION[c.side]}" + (f",Pilot={c.name}" if c.name else "")
            out.append(line)
        now = {c.id for c in self.contacts}
        out += [f"-{i:x}" for i in sorted(known - now)]
        self.told[w] = now
        w.write(("\n".join(out) + "\n").encode())


# ---------- the program ----------

def fetch(address: str, sha256: str, to: Path) -> None:
    """Download a file, whole or not at all."""
    part = to.with_name(to.name + ".part")
    to.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(address, timeout=60) as r, part.open("wb") as f:
            while block := r.read(1 << 20):
                digest.update(block)
                f.write(block)
        if digest.hexdigest() != sha256:
            raise OSError(f"{address} isn't the file it was (its SHA-256 is {digest.hexdigest()})")
        part.replace(to)
    finally:
        part.unlink(missing_ok=True)


def install(folder: Path) -> tuple[Path, Path]:
    """The program and its model, downloaded if they aren't there."""
    if sys.platform not in PROGRAMS:
        raise OSError(f"SkyEye isn't set up for {sys.platform}")
    exe = "skyeye.exe" if sys.platform == "win32" else "skyeye"
    program, model = folder / VERSION / exe, folder / MODEL
    if not program.exists():
        log.info("SKYEYE downloading it (about 180 MB)")
        address, sha = PROGRAMS[sys.platform]
        archive = folder / address.rpartition("/")[2]
        fetch(address, sha, archive)
        program.parent.mkdir(parents=True, exist_ok=True)
        part = program.with_name(exe + ".part")
        with (zipfile.ZipFile(archive) if archive.suffix == ".zip" else tarfile.open(archive)) as a:
            names = a.namelist() if isinstance(a, zipfile.ZipFile) else a.getnames()
            name = next(n for n in names if n.rpartition("/")[2] == exe)
            with (a.open(name) if isinstance(a, zipfile.ZipFile) else a.extractfile(name)) as src, part.open("wb") as f:
                while block := src.read(1 << 20):
                    f.write(block)
        part.chmod(0o755)
        part.replace(program)
        archive.unlink()
    if not model.exists():
        log.info("SKYEYE downloading its speech model (about 490 MB)")
        fetch(*MODEL_FROM, model)
    return program, model


class SkyEye:
    """Owned by the Engine; ticks with it."""

    def __init__(self, engine: Any, folder: Path, log_file: Path) -> None:
        self.e, self.folder, self.log_file = engine, folder, log_file
        cfg = engine.settings.server
        self.on = bool(cfg.srs and cfg.awacs_voice)
        self.feed = Feed()
        self.files: tuple[Path, Path] | None = None
        self.fetching: asyncio.Task | None = None
        self.proc: asyncio.subprocess.Process | None = None
        self.flight = ""                                   # the AWACS it's the voice of
        self.seen_player = -math.inf                       # when a player was last in a jet (time.monotonic)
        self.failed_at = -math.inf
        self.ids: dict[tuple[str, int], int] = {}          # (flight, its jet) -> its id in the feed
        self.count = itertools.count(0x100)
        self.t0 = engine.state.clock
        self.callers: set[str] = set()                     # players' jets in the feed
        self.tuned: dict[str, SrsClient] = {}              # those with a client on the AWACS's frequency
        self.tuning: asyncio.Task | None = None
        self.quiet: dict[str, tuple[Any, bool]] = {}       # an AWACS in DCS -> (that spawn of it, whether DCS's own voice is off)

    def start(self) -> None:
        """Get it ready, ahead of the first AWACS."""
        if not self.on:
            return
        if self.e.scenario.theater_map not in geo.TERRAINS:
            log.warning("SKYEYE doesn't know where %s is on the globe: no AWACS voice", self.e.scenario.theater_map)
            self.on = False
            return
        self.fetching = asyncio.create_task(self._fetch(), name="skyeye files")

    async def _fetch(self) -> None:
        try:
            self.files = await asyncio.to_thread(install, self.folder)
            log.info("SKYEYE is ready: it's on the radio when an AWACS is on station and somebody's flying")
        except Exception as e:  # noqa: BLE001 - the war goes on without it
            log.warning("SKYEYE couldn't be downloaded; trying again in %.0f s: %s", RETRY_S, e)
            self.failed_at = time.monotonic()

    async def close(self) -> None:
        if self.fetching is not None:
            self.fetching.cancel()
            await asyncio.gather(self.fetching, return_exceptions=True)
        await self._stop("the campaign server is closing")
        try:
            await asyncio.wait_for(self._hush(), STOP_S)
        except asyncio.TimeoutError:
            pass
        if self.tuning is not None:
            await asyncio.gather(self.tuning, return_exceptions=True)
        await self._tune(set(), 0.0)
        await self.feed.close()

    async def tick(self) -> None:
        if not self.on:
            return
        now = time.monotonic()
        if self.files is None:
            if (self.fetching is None or self.fetching.done()) and now - self.failed_at >= RETRY_S:
                self.start()
            return
        if self.e.players:
            self.seen_player = now
        awacs = self.awacs()
        if self.proc is not None and self.proc.returncode is not None:
            log.warning("SKYEYE stopped by itself (%s); its log: %s", self.proc.returncode, self.log_file)
            self.proc, self.failed_at = None, now
        if awacs is None or now - self.seen_player > LINGER_S:
            await self._stop("no AWACS on station" if awacs is None else "nobody's flying")
            self._keep_tuned(set(), 0.0)
            await self._hush()
            return
        self.feed.publish(self.e.state.clock - self.t0, self.contacts(awacs))
        if self.proc is not None and self.flight != awacs.id:
            await self._stop(f"{awacs.callsign} takes over")
        if self.proc is None and now - self.failed_at >= RETRY_S:
            await self._run(awacs)
        self._keep_tuned(self.callers if self.proc is not None else set(), self._mhz(awacs))
        await self._hush()

    async def _hush(self) -> None:
        """DCS's own AWACS talk on the same frequency: none of blue's does while SkyEye runs, each does again when it doesn't."""
        there, off = {}, self.proc is not None
        for f in list(self.e.state.flights.values()):
            live, sq = self.e.air.live.get(f.id), self.e.state.squadrons.get(f.squadron_id)
            if f.mission != "AWACS" or f.spawn is not SpawnState.SPAWNED or live is None or sq is None or sq.side is not Side.BLUE:
                continue
            was = self.quiet.get(f.id)
            if was is None or was[0] is not live:       # as DCS has it: talking
                was = (live, False)
            if was[1] != off:
                try:
                    await self.e.mission_call("set_option", {"group": f.dcs_group, "id": DCS_SILENCE, "value": off})
                    was = (live, off)
                    log.info("SKYEYE DCS's own voice of %s: %s", f.callsign, "off" if off else "on")
                except (BridgeError, asyncio.TimeoutError) as e:      # again next tick
                    log.warning("SKYEYE DCS's own voice of %s couldn't be turned %s: %s", f.callsign, "off" if off else "on", e or type(e).__name__)
            there[f.id] = was
        self.quiet = there

    # ---------- what the AWACS sees ----------

    def awacs(self) -> Flight | None:
        """Blue's AWACS on station: the one it's the voice of, as long as that's there."""
        st = self.e.state
        there = []
        for f in support_flights(st, Side.BLUE, "AWACS"):
            w = orbit_of(f)[1].params
            if f.state in AIRBORNE and f.aircraft > 0 and f.pos is not None and float(w.get("from", 0.0)) <= st.clock <= float(w.get("until", 0.0)):
                there.append(f)
        return next((f for f in there if f.id == self.flight), there[0] if there else None)

    def contacts(self, awacs: Flight) -> list[Contact]:
        st, out = self.e.state, []
        self.callers = set()
        reach = AWACS_RANGE_NM.get(st.squadrons[awacs.squadron_id].aircraft_type, 150) * NM
        for f in st.flights.values():
            sq = st.squadrons.get(f.squadron_id)
            if sq is None or f.state not in AIRBORNE or f.aircraft <= 0 or f.pos is None:
                continue
            for n, name, pos, alt, hdg in self._jets(f):
                if math.hypot(pos.x - awacs.pos.x, pos.y - awacs.pos.y) > reach:
                    continue
                if sq.side is Side.RED:
                    name = ""
                elif f.mission != "TANKER" and f.id not in self.e.air.client:
                    name = f"[{name}]"
                elif f.id in self.e.air.client:
                    self.callers.add(name)
                if (f.id, n) not in self.ids:
                    self.ids[(f.id, n)] = next(self.count)
                lat, lon = geo.xy_to_ll(self.e.scenario.theater_map, pos)
                out.append(Contact(self.ids[(f.id, n)], sq.aircraft_type, sq.side, name, lat, lon, alt, hdg))
        return out

    def _jets(self, f: Flight) -> list[tuple[int, str, Pos, float, float]]:
        """Each of its aircraft: (which, its callsign, where, how high, its heading)."""
        air, there = self.e.air, f.spawn is SpawnState.SPAWNED
        if there and f.id in air.client:
            out = []
            for p in self.e.players:
                who, at = air.ident(p.get("name")), p.get("pos")
                if who is not None and who[0] == f.id and isinstance(at, dict):
                    out.append((who[1] or 1, str(p["name"]), Pos(float(at["x"]), float(at["y"])), float(p.get("alt") or 0.0), float(p.get("hdg") or 0.0)))
            return out
        alt, hdg = f.alt_m or 0.0, f.hdg or 0.0
        live = air.live.get(f.id)
        if there and live is not None and live.jets:
            return [(n, f"{f.callsign}-{n}", Pos(x, y), a, h) for n, x, y, a, h in live.jets]
        # Not in DCS: one beside the other, a little behind the lead.
        back, right = math.radians(hdg + 180), math.radians(hdg + 90)
        return [(n + 1, f"{f.callsign}-{n + 1}", Pos(f.pos.x + n * APART_M * (math.cos(back) + math.cos(right)) / 2,
                                                    f.pos.y + n * APART_M * (math.sin(back) + math.sin(right)) / 2), alt, hdg)
                for n in range(f.aircraft)]

    # ---------- the players' names on its frequency ----------

    def _mhz(self, awacs: Flight) -> float:
        return awacs.freq_mhz or self.e.state.sides[Side.BLUE].support_freqs["AWACS"]

    def _keep_tuned(self, names: set[str], mhz: float) -> None:
        if (self.tuning is None or self.tuning.done()) and (names != set(self.tuned) or any(not c.connected for c in self.tuned.values())):
            self.tuning = asyncio.create_task(self._tune(set(names), mhz), name="skyeye names")

    async def _tune(self, names: set[str], mhz: float) -> None:
        for name in [n for n, c in self.tuned.items() if n not in names or not c.connected]:
            await self.tuned.pop(name).close()
        host, _, port = self.e.settings.server.srs.partition(":")
        for name in sorted(names - set(self.tuned)):
            client = SrsClient(host, int(port or DEFAULT_PORT), name=name, coalition=BLUE, radios=(Radio(mhz),), on_voice=None)
            try:
                await client.connect(5)
            except (OSError, asyncio.TimeoutError) as e:
                await client.close()
                log.info("SKYEYE %s isn't on SRS, so it isn't warned yet: %s", name, str(e) or type(e).__name__)
                return
            self.tuned[name] = client

    # ---------- the program ----------

    async def _run(self, awacs: Flight) -> None:
        cfg, sd = self.e.settings.server, getattr(self.e.scenario, "sd", None)
        center = self.e.scenario.theater.objectives.get(sd.center) if sd is not None else None
        self.feed.bullseye = geo.xy_to_ll(self.e.scenario.theater_map, center.pos) if center is not None else None
        self.feed.start_date = self.e.calendar(self.t0) or self.feed.start_date
        await self.feed.open()
        name = awacs.callsign.split()[0]
        name = NOT_OVERLORD if name == "Overlord" else name
        mhz = self._mhz(awacs)
        host, _, port = cfg.srs.partition(":")
        program, model = self.files
        args = ["--telemetry-address", f"127.0.0.1:{self.feed.port}", "--srs-server-address", f"{host}:{port or DEFAULT_PORT}",
                "--srs-frequencies", f"{mhz:.3f}AM", "--callsign", name, "--coalition", "blue", "--recognizer", "openai-whisper-local",
                "--whisper-model", str(model.resolve()), "--auto-picture-interval", PICTURE_EVERY,
                "--telemetry-update-interval", LOOK_EVERY, "--log-format", "json"]
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        apart = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32" else {"start_new_session": True}
        try:
            with self.log_file.open("wb") as out:
                self.proc = await asyncio.create_subprocess_exec(str(program.resolve()), *args, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                                                 env={**os.environ, "SKYEYE_SRS_EAM_PASSWORD": cfg.srs_awacs_password}, **apart)
        except OSError as e:
            log.warning("SKYEYE can't be started; trying again in %.0f s: %s", RETRY_S, e)
            self.failed_at = time.monotonic()
            return
        self.flight = awacs.id
        log.info("SKYEYE is %s's voice: %s on %.3f", awacs.callsign, name, mhz)

    async def _stop(self, why: str) -> None:
        proc, self.proc = self.proc, None
        self.flight = ""
        if proc is None:
            return
        log.info("SKYEYE leaves: %s", why)
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), STOP_S)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
