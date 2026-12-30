"""The campaign's voices on the radio, over SRS (backlog item 66).

Optional ([server] srs): the same things are always said as text too. A **station** is somebody on a frequency or two, such as an
airfield's GROUND on its tower's UHF and VHF: a client of its own in SRS (campaign/srs/client.py), which players hear with a radio on
either. Each says one thing at a time, urgent ones first, and waits for a gap when somebody's talking. What's been waiting for
``STALE_S`` isn't said any more, nor what a newer one about the same jet replaces.

The words come from campaign/srs/speaker.py, a program of its own on this PC (Piper); no sound leaves it but over SRS, and none is
kept. Without SRS, or without the voice, the war goes on with the text; both are tried again every ``RETRY_S``.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .srs import DEFAULT_PORT, Radio, SrsClient, VoicePacket

log = logging.getLogger("campaign")

SPEAKER = Path(__file__).parent / "srs" / "speaker.py"
RETRY_S = 30.0             # between tries at what isn't there
STALE_S = 25.0             # directions older than this could be wrong by now
GAP_S = 0.7                # nobody's talking after this long without a word...
GAP_MAX_S = 12.0           # ...and it's said over them after this long
READY_S = 900.0            # the voice's first time: uv fetches Python and Piper, and the voice is 60 MB
SPEAK_S = 20.0
SAME_HZ = 1000.0
BLUE = 2

DIGITS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "niner")
SAY_AS = {"Uzi": "Oozie"}   # what the voice gets wrong (DCS's other callsigns are right)
SIDES = {"L": "left", "R": "right", "C": "center"}


# ---------- how it's said ----------

def digits(text: str) -> str:
    """Digit by digit: "27" is "two seven"."""
    return " ".join(DIGITS[int(c)] for c in text if c.isdigit())


def _thousands(m: re.Match[str]) -> str:
    n = int(m[1].replace(",", ""))
    if n % 100:
        return f"{digits(str(n))} feet"
    parts = ([f"{digits(str(n // 1000))} thousand"] if n >= 1000 else []) + ([f"{digits(str(n % 1000 // 100))} hundred"] if n % 1000 else [])
    return f"{' '.join(parts) or 'zero'} feet"


def spoken(text: str) -> str:
    """The text as it's read on the radio: "runway 26L" is "runway two six left", "3,800 ft" "three thousand eight hundred feet"."""
    text = re.sub(rf"\b({'|'.join(SAY_AS)})\b", lambda m: SAY_AS[m[1]], text)
    text = re.sub(r"([\d,]*\d) ft\b", _thousands, text)
    text = re.sub(r"(\d+)\.(\d+)(?: nm\b)?", lambda m: f"{digits(m[1])} point {digits(m[2])}{' miles' if m[0].endswith('nm') else ''}", text)
    text = re.sub(r"\b(\d\d?)([LRC])\b", lambda m: f"{digits(m[1])} {SIDES[m[2]]}", text)
    text = re.sub(r"(?<=\w)[-/:](?=\d)", " ", text)            # Uzi 4-1, runway 15/33, 13:45
    text = re.sub(r"\d+", lambda m: f" {digits(m[0])} ", text)
    text = re.sub(r"\s*[:\n]\s*(\w)", lambda m: f". {m[1].upper()}", text)
    return re.sub(r"\s+([.,?!])", r"\1", re.sub(r"\s+", " ", text)).replace("Take-off", "Takeoff").strip()


# ---------- the voice ----------

class Speaker:
    """campaign/srs/speaker.py, running."""

    def __init__(self, voice: str, folder: Path) -> None:
        self.voice, self.folder = voice, folder
        self.proc: asyncio.subprocess.Process | None = None
        self.lock = asyncio.Lock()
        self.asked = 0
        self.failed_at: float | None = None

    async def start(self) -> None:
        """Get it ready, which takes a while the first time."""
        async with self.lock:
            await self._up()

    async def frames(self, text: str) -> list[bytes] | None:
        """The text as 40 ms Opus frames; None if it can't be."""
        async with self.lock:
            if not await self._up():
                return None
            self.asked += 1
            try:
                self.proc.stdin.write((json.dumps({"id": self.asked, "text": text}) + "\n").encode())
                await self.proc.stdin.drain()
                a = await self._answer(SPEAK_S)
            except (OSError, ValueError, asyncio.TimeoutError) as e:
                await self._failed(e)
                return None
            if "frames" not in a:
                log.warning("RADIO can't say %r: %s", text, a.get("error"))
                return None
            log.debug("RADIO %s ms to make %r", a.get("ms"), text)
            return [base64.b64decode(f) for f in a["frames"]]

    async def _up(self) -> bool:
        if self.proc is not None and self.proc.returncode is None:
            return True
        if self.failed_at is not None and time.monotonic() - self.failed_at < RETRY_S:
            return False
        uv = os.environ.get("UV") or shutil.which("uv")
        try:
            if uv is None:
                raise OSError("uv isn't on this PC's PATH")
            apart = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32" else {"start_new_session": True}
            log.info("RADIO getting the voice %s ready (the first time it's downloaded)", self.voice)
            self.proc = await asyncio.create_subprocess_exec(
                uv, "run", "--script", str(SPEAKER), "--voice", self.voice, "--dir", str(self.folder.resolve()),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, limit=1 << 24, **apart)
            a = await self._answer(READY_S)
            if not a.get("ready"):
                raise OSError(a.get("error") or "no answer")
        except (OSError, ValueError, asyncio.TimeoutError) as e:
            await self._failed(e)
            return False
        self.failed_at = None
        log.info("RADIO the voice is ready")
        return True

    async def _answer(self, seconds: float) -> dict:
        line = await asyncio.wait_for(self.proc.stdout.readline(), seconds)
        if not line:
            raise OSError("it stopped (to see why: uv run --script campaign/srs/speaker.py --voice "
                          f"{self.voice} --dir {self.folder})")
        return json.loads(line)

    async def _failed(self, why: Exception) -> None:
        if self.failed_at is None:
            log.warning("RADIO no voice, only text; trying again as it's needed: %s", str(why) or type(why).__name__)
        self.failed_at = time.monotonic()
        await self._stop()

    async def _stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None or proc.returncode is not None:
            return
        proc.stdin.close()             # it ends with its input
        try:
            await asyncio.wait_for(proc.wait(), 3)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()

    close = _stop


# ---------- the stations ----------

@dataclass
class Line:
    text: str
    about: str
    urgent: bool
    at: float = field(default_factory=time.monotonic)


class Station:
    """Somebody on the radio."""

    def __init__(self, name: str, mhz: Sequence[float], host: str, port: int, words: Callable[[str], Awaitable[list[bytes] | None]]) -> None:
        self.name, self.words = name, words
        self.host, self.port = host, port
        self.radios = tuple(Radio(m) for m in mhz)
        self.lines: deque[Line] = deque()
        self.wake = asyncio.Event()
        self.heard_at = -1e9           # somebody else's last word (time.perf_counter)
        self.client: SrsClient | None = None
        self.failed_at: float | None = None
        self.task = asyncio.create_task(self._run(), name=f"radio {name}")

    def say(self, text: str, about: str = "", urgent: bool = False) -> None:
        if about:
            self.lines = deque(l for l in self.lines if l.about != about)
        line = Line(text, about, urgent)
        self.lines.insert(sum(l.urgent for l in self.lines) if urgent else len(self.lines), line)
        self.wake.set()

    async def close(self) -> None:
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        if self.client is not None:
            await self.client.close()

    async def _run(self) -> None:
        while True:
            try:
                if await self._connected() and self.lines:
                    await self._next()
                    continue
            except Exception as e:  # noqa: BLE001 - the next one may work
                log.warning("RADIO %s: %s: %s", self.name, type(e).__name__, e)
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), 5)
            except asyncio.TimeoutError:
                pass

    async def _connected(self) -> bool:
        if self.client is not None and self.client.connected:
            return True
        if self.failed_at is not None and time.monotonic() - self.failed_at < RETRY_S:
            self.lines.clear()         # it's been said as text
            return False
        if self.client is not None:
            await self.client.close()
        self.client = SrsClient(self.host, self.port, name=self.name, coalition=BLUE, radios=self.radios, on_voice=self._heard)
        try:
            await self.client.connect(5)
        except (OSError, asyncio.TimeoutError) as e:
            if self.failed_at is None:
                log.warning("RADIO %s: no SRS server at %s:%d, only text; trying again every %.0f s: %s", self.name, self.host, self.port,
                            RETRY_S, str(e) or type(e).__name__)
            self.failed_at = time.monotonic()
            await self.client.close()
            self.client = None
            return False
        self.failed_at = None
        log.info("RADIO %s is on %s", self.name, " and ".join(f"{r.frequency_mhz:.3f}" for r in self.radios))
        return True

    def _heard(self, packet: VoicePacket, at: float) -> None:
        if packet.client_guid != self.client.guid and any(abs(f - r.frequency_hz) < SAME_HZ for f in packet.frequencies for r in self.radios):
            self.heard_at = at

    async def _next(self) -> None:
        line = self.lines.popleft()
        frames = await self.words(line.text)
        if not frames:
            return
        until = time.monotonic() + GAP_MAX_S
        while (wait := self.heard_at + GAP_S - time.perf_counter()) > 0 and time.monotonic() < until:
            await asyncio.sleep(max(0.02, wait))
        newer = line.about and any(l.about == line.about for l in self.lines)
        if newer or time.monotonic() - line.at > STALE_S:
            return
        log.info("RADIO %s: %s", self.name, line.text)
        await self.client.transmit(frames)


class CampaignRadio:
    """Owned by the Engine. ``address``: the SRS server's, "host" or "host:port"; "": no radio."""

    def __init__(self, address: str, voice: str, folder: Path) -> None:
        self.host, _, port = address.partition(":")
        self.port = int(port or DEFAULT_PORT)
        self.speaker = Speaker(voice, folder)
        self.stations: dict[str, Station] = {}
        self.starting: asyncio.Task | None = None

    @property
    def on(self) -> bool:
        return bool(self.host)

    def start(self) -> None:
        """The voice, ahead of the first who needs it."""
        if self.on:
            self.starting = asyncio.create_task(self.speaker.start())

    def open(self, name: str, mhz: Sequence[float]) -> Station | None:
        """The station, on the air from now on."""
        if not self.on or not mhz:
            return None
        if name not in self.stations:
            self.stations[name] = Station(name, mhz, self.host, self.port, self.speaker.frames)
        return self.stations[name]

    def say(self, name: str, mhz: Sequence[float], text: str, about: str = "", urgent: bool = False) -> None:
        """``about``: whom or what it's about; what's still waiting about the same is dropped."""
        station = self.open(name, mhz)
        if station is not None:
            station.say(spoken(text), about, urgent)

    async def close(self) -> None:
        if self.starting is not None:
            self.starting.cancel()
            await asyncio.gather(self.starting, return_exceptions=True)
        await asyncio.gather(*(s.close() for s in self.stations.values()))
        self.stations.clear()
        await self.speaker.close()
