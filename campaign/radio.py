"""The campaign's voices on the radio, over SRS (backlog item 66).

Optional ([server] srs): the same things are always said as text too. A **station** is somebody on a frequency or two, such as an
airfield's GROUND on its tower's UHF and VHF: a client of its own in SRS (campaign/srs/client.py), which players hear with a radio on
either. Each says one thing at a time, urgent ones first, and waits for a gap when somebody's talking. What's been waiting for
``STALE_S`` isn't said any more, nor what a newer one about the same jet replaces.

Others talk there too: AI flights (campaign/traffic.py), as **chatter**, which waits for a quiet moment and goes behind everything else.
Each speaks through a client of its own, a **guest** of the station's, so SRS shows its callsign.

OPS (campaign/diverts.py) is a station on the frequency of each players' flight it has something for, till that's over.

It hears what players say on its frequencies too: each transmission is made into text, of the few words there can be there, and handed to
``CampaignRadio.on_heard``, or to the station's own listener (``open``).

The words come from campaign/srs/speaker.py and go to campaign/srs/listener.py, programs of their own on this PC (Piper, Vosk); no sound
leaves it but over SRS, and none is kept. Without SRS, or without the voice, the war goes on with the text; both are tried again every ``RETRY_S``.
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
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .srs import DEFAULT_PORT, Radio, SrsClient, VoicePacket

log = logging.getLogger("campaign")

SCRIPTS = Path(__file__).parent / "srs"
MODEL = "vosk-model-small-en-us-0.15"
CROWD_VOICE = "en_US-libritts_r-medium"       # one with many speakers: the pilots'
CROWD = (414, 270, 342, 153, 594, 720, 81, 333, 756, 45)   # those of them easiest to make out, high and low
OPS_SPEAKER = 632          # of CROWD_VOICE too: OPS, none of the pilots
CHATTER_GAP_S = 4.0        # quiet this long, theirs and ours: nobody's in the middle of something
CHATTER_STALE_S = 15.0
BUSY_N, BUSY_S = 2, 20.0   # this many messages in this long, anybody's: the frequency's busy, and chatter is kept short
PART_GAP_S = 0.6           # between a call and its answer
GUEST_IDLE_S = 600.0       # a guest that hasn't spoken for this long leaves
RETRY_S = 30.0             # between tries at what isn't there
STALE_S = 25.0             # directions older than this could be wrong by now
GAP_S = 0.7                # nobody's talking after this long without a word...
GAP_MAX_S = 12.0           # ...and it's said over them after this long
READY_S = 900.0            # the voice's first time: uv fetches Python and Piper, and the voice is 60 MB
ANSWER_S = 20.0
END_GAP_S = 0.4            # a transmission's over after this long without a word
SHORTEST, LONGEST = 8, 500  # its 40 ms packets: less is a click, and a stuck microphone's is cut there
SAME_HZ = 1000.0
BLUE = 2

DIGITS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "niner")
SAY_AS = {"Uzi": "Oozie",   # what the voice gets wrong (DCS's other callsigns are right)
          "SAM": "Sam", "the F10 map": "your map"}
LETTERS = ("alpha bravo charlie delta echo foxtrot golf hotel india juliett kilo lima mike november oscar papa quebec romeo sierra tango "
           "uniform victor whiskey x-ray yankee zulu").split()
SIDES = {"L": "left", "R": "right", "C": "center"}


# ---------- how it's said ----------

def digits(text: str) -> str:
    """Digit by digit: "27" is "two seven"."""
    return " ".join(DIGITS[int(c)] for c in text if c.isdigit())


ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")


def counted(n: int) -> str:
    """How many of something: 22 is "twenty-two". Digit by digit from 100."""
    if n < 20:
        return ONES[n]
    return digits(str(n)) if n > 99 else TENS[n // 10] + (f"-{ONES[n % 10]}" if n % 10 else "")


def spelled(text: str) -> str:
    """Coordinates, letter by letter: "37S BT" is "three seven sierra, bravo tango"."""
    return ", ".join(" ".join(DIGITS[int(c)] if c.isdigit() else "point" if c == "." else LETTERS[ord(c) - 65] for c in word) for word in text.split())


def _thousands(m: re.Match[str]) -> str:
    n = int(m[1].replace(",", ""))
    if n % 100:
        return f"{digits(str(n))} feet"
    parts = ([f"{digits(str(n // 1000))} thousand"] if n >= 1000 else []) + ([f"{digits(str(n % 1000 // 100))} hundred"] if n % 1000 else [])
    return f"{' '.join(parts) or 'zero'} feet"


def _sam_type(n: str) -> str:
    """"SA-6": the voice reads "SA" as a word, and "S.A. six" sounds like "say six" (33 of 40 to the ears; this way none). "eight" and
    "eleven" are a phrase of their own, or they run into the A."""
    return f"S, A. - {n}" if n[0] == "e" else f"S, A, {n}"


def _unit(word: str, n: int) -> str:
    word = "miles" if word == "nm" else word
    return word.rstrip("s") if n == 1 and word != "enemy" else word


def spoken(text: str) -> str:
    """The text as it's read on the radio: "runway 26L" is "runway two six left", "3,800 ft" "three thousand eight hundred feet"."""
    text = re.sub(rf"\b({'|'.join(SAY_AS)})\b", lambda m: SAY_AS[m[1]], text)
    text = re.sub(r"\bSA-(\d+)\b", lambda m: _sam_type(counted(int(m[1]))), text)
    text = re.sub(r"([\d,]*\d) ft\b", _thousands, text)
    text = re.sub(r"(\d+)\.(\d+)(?: nm\b)?", lambda m: f"{digits(m[1])} point {digits(m[2])}{' miles' if m[0].endswith('nm') else ''}", text)
    text = re.sub(r"\b(\d+) min\b", lambda m: f"{m[1]} minute{'' if m[1] == '1' else 's'}", text)
    text = re.sub(r"\b(\d+) (nm|miles?|minutes?|vehicles|enemy)\b", lambda m: f"{counted(int(m[1]))} {_unit(m[2], int(m[1]))}", text)
    text = re.sub(r"(?<=runway )[\dLRC/]+", lambda m: re.sub("[LRC]", lambda s: f" {SIDES[s[0]]} ", m[0]), text)
    text = re.sub(r"\b[A-Z](?=-?\d)|(?<=\d)[A-Z]\b", lambda m: f" {LETTERS[ord(m[0]) - 65]} ", text)      # stand B12
    text = re.sub(r"(?<=[\w ])[-/:](?=\d)", " ", text)            # Uzi 4-1, runway 15/33, 13:45
    text = re.sub(r"\d+", lambda m: f" {digits(m[0])} ", text)
    text = re.sub(r"\.?\s*[:\n]\s*(\w)", lambda m: f". {m[1].upper()}", text)
    return re.sub(r"\s+([.,?!])", r"\1", re.sub(r"\s+", " ", text)).replace("Take-off", "Takeoff").strip()


# ---------- the voice, and the ears ----------

class Helper:
    """A program of its own in campaign/srs, running: a line of JSON for each question, and one for its answer."""

    def __init__(self, script: str, what: str, *args: str) -> None:
        self.script, self.what, self.args = SCRIPTS / script, what, args
        self.proc: asyncio.subprocess.Process | None = None
        self.lock = asyncio.Lock()
        self.asked = 0
        self.failed_at: float | None = None

    async def start(self) -> None:
        """Get it ready, which takes a while the first time."""
        async with self.lock:
            await self._up()

    async def ask(self, question: dict[str, Any]) -> dict[str, Any] | None:
        async with self.lock:
            if not await self._up():
                return None
            self.asked += 1
            try:
                self.proc.stdin.write((json.dumps({"id": self.asked, **question}) + "\n").encode())
                await self.proc.stdin.drain()
                a = await self._answer(ANSWER_S)
            except (OSError, ValueError, asyncio.TimeoutError) as e:
                await self._failed(e)
                return None
            if "error" in a:
                log.warning("RADIO %s: %s", self.what, a["error"])
                return None
            return a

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
            log.info("RADIO getting %s ready (the first time it's downloaded)", self.what)
            self.proc = await asyncio.create_subprocess_exec(uv, "run", "--script", str(self.script), *self.args, stdin=subprocess.PIPE,
                                                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, limit=1 << 24, **apart)
            a = await self._answer(READY_S)
            if not a.get("ready"):
                raise OSError(a.get("error") or "no answer")
        except (OSError, ValueError, asyncio.TimeoutError) as e:
            await self._failed(e)
            return False
        self.failed_at = None
        log.info("RADIO %s: ready", self.what)
        return True

    async def _answer(self, seconds: float) -> dict[str, Any]:
        line = await asyncio.wait_for(self.proc.stdout.readline(), seconds)
        if not line:
            raise OSError(f"it stopped (to see why: uv run --script campaign/srs/{self.script.name} {' '.join(self.args)})")
        return json.loads(line)

    async def _failed(self, why: Exception) -> None:
        if self.failed_at is None:
            log.warning("RADIO %s isn't there; trying again as it's needed: %s", self.what, str(why) or type(why).__name__)
        self.failed_at = time.monotonic()
        await self.close()

    async def close(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None or proc.returncode is not None:
            return
        proc.stdin.close()             # it ends with its input
        try:
            await asyncio.wait_for(proc.wait(), 3)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()


class Speaker(Helper):
    def __init__(self, voice: str, folder: Path) -> None:
        super().__init__("speaker.py", f"the voice {voice}", "--voice", voice, "--dir", str(folder.resolve()))

    async def frames(self, text: str, speaker: int | None = None) -> list[bytes] | None:
        """The text as 40 ms Opus frames; None if it can't be. ``speaker``: which, of a voice with many."""
        a = await self.ask({"text": text} if speaker is None else {"text": text, "speaker": speaker})
        return [base64.b64decode(f) for f in a["frames"]] if a else None


class Ears(Helper):
    def __init__(self, folder: Path) -> None:
        super().__init__("listener.py", "the ears", "--model", MODEL, "--dir", str(folder.resolve()))

    async def text(self, frames: list[bytes], words: Sequence[str]) -> str | None:
        """What's said in 40 ms Opus frames, of these words; None if it can't be heard."""
        a = await self.ask({"words": list(words), "frames": [base64.b64encode(f).decode() for f in frames]})
        return a["text"] if a else None


# ---------- the stations ----------

@dataclass
class Heard:
    """A transmission, till it's over."""
    who: str                           # its speaker's id in SRS
    frames: list[bytes] = field(default_factory=list)
    at: float = 0.0                    # its last packet


@dataclass(frozen=True)
class Part:
    """What one of them says."""
    text: str
    name: str = ""                     # who, in SRS: a guest; "": the station itself
    speaker: int | None = None         # of CROWD_VOICE; None: the station's voice
    short: str = ""                 # said instead while the frequency's busy (BUSY_N)


@dataclass
class Line:
    parts: tuple[Part, ...]            # one after the other, such as a call and its answer
    about: str
    urgent: bool
    chatter: bool = False
    good_for: float = STALE_S
    at: float = field(default_factory=time.monotonic)


class Station:
    """Somebody on the radio."""

    def __init__(self, name: str, mhz: Sequence[float], host: str, port: int, words: Callable[[str, int | None], Awaitable[list[bytes] | None]],
                 on_heard: Callable[[str, str, list[bytes]], Awaitable[None]] | None = None, ours: set[str] | None = None,
                 speaker: int | None = None) -> None:
        self.speaker = speaker         # of CROWD_VOICE; None: the campaign's voice
        self.busy = False              # it's saying something, or about to
        self.leaving: asyncio.Task | None = None
        self.ours = ours if ours is not None else set()    # the SRS ids of every station and guest: not players
        self.guests: dict[str, tuple[SrsClient, float]] = {}       # name -> it, and when it last spoke (time.monotonic)
        self.spoke_at = -1e9           # the station's or a guest's last word (time.perf_counter)
        self.name, self.words, self.on_heard = name, words, on_heard    # on_heard: (this one's name, the speaker's, the frames)
        self.hearing: dict[str, Heard] = {}
        self.host, self.port = host, port
        self.radios = tuple(Radio(m) for m in mhz)
        self.lines: deque[Line] = deque()
        self.wake = asyncio.Event()
        self.talks: deque[float] = deque(maxlen=BUSY_N)    # when the last messages were, theirs and ours (time.perf_counter)
        self.run = 0                   # packets so far of what's being heard
        self.heard_at = -1e9           # somebody else's last word (time.perf_counter)
        self.client: SrsClient | None = None
        self.failed_at: float | None = None
        self.task = asyncio.create_task(self._run(), name=f"radio {name}")
        self.ears = asyncio.create_task(self._listen(), name=f"radio {name} hears")

    def say(self, text: str, about: str = "", urgent: bool = False, who: str = "", speaker: int | None = None,
            short: str = "", good_for: float = STALE_S) -> None:
        """``who``: somebody else on its frequency says it, with ``speaker``'s voice. ``short``: said instead while it's busy.
        ``good_for``: not said later than this (seconds)."""
        if about:
            self.lines = deque(l for l in self.lines if l.about != about)
        line = Line((Part(text, who, speaker if who else self.speaker, short),), about, urgent, good_for=good_for)
        self.lines.insert(sum(l.urgent if urgent else not l.chatter for l in self.lines), line)
        self.wake.set()

    def chatter(self, parts: Sequence[Part], about: str = "") -> None:
        if about:
            self.lines = deque(l for l in self.lines if l.about != about)
        self.lines.append(Line(tuple(parts), about, False, chatter=True))
        self.wake.set()

    async def close(self) -> None:
        self.task.cancel()
        self.ears.cancel()
        await asyncio.gather(self.task, self.ears, return_exceptions=True)
        for c, _ in self.guests.values():
            await c.close()
        self.guests.clear()
        if self.client is not None:
            await self.client.close()

    async def _run(self) -> None:
        while True:
            try:
                if await self._connected() and self.lines:
                    self.busy = True
                    try:
                        await self._next()
                    finally:
                        self.busy = False
                    continue
                for name in [n for n, (_, at) in self.guests.items() if time.monotonic() - at > GUEST_IDLE_S]:
                    await self.guests.pop(name)[0].close()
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
        self.ours.add(self.client.guid)
        log.info("RADIO %s is on %s", self.name, " and ".join(f"{r.frequency_mhz:.3f}" for r in self.radios))
        return True

    def _heard(self, packet: VoicePacket, at: float) -> None:
        if packet.client_guid != self.client.guid and any(abs(f - r.frequency_hz) < SAME_HZ for f in packet.frequencies for r in self.radios):
            if packet.client_guid not in self.ours:        # ours are counted as they're said
                self.run = 1 if at - self.heard_at >= END_GAP_S else self.run + 1
                if self.run == SHORTEST:       # not a click
                    self.talks.append(at)
            self.heard_at = at
            if packet.audio and self.on_heard is not None and packet.client_guid not in self.ours:
                h = self.hearing.setdefault(packet.client_guid, Heard(packet.client_guid))
                h.at = at
                if len(h.frames) < LONGEST:
                    h.frames.append(packet.audio)

    async def _listen(self) -> None:
        """Hand over each transmission as it ends."""
        while True:
            await asyncio.sleep(0.1)
            for h in [h for h in self.hearing.values() if time.perf_counter() - h.at >= END_GAP_S]:
                del self.hearing[h.who]
                if len(h.frames) < SHORTEST:
                    continue
                name = str(((self.client.clients if self.client is not None else {}).get(h.who) or {}).get("Name") or "")
                try:
                    await self.on_heard(self.name, name, h.frames)
                except Exception:  # noqa: BLE001 - the next one may do
                    log.exception("RADIO %s couldn't take what %s said", self.name, name)

    async def _next(self) -> None:
        line = self.lines.popleft()
        said = [(p, await self.words(p.text, p.speaker)) for p in line.parts]
        short = [await self.words(p.short, p.speaker) if p.short else None for p in line.parts]
        if not all(frames for _, frames in said):
            return
        for p in line.parts:
            if p.name:
                await self._guest(p.name)      # joining takes a while: before it listens for quiet, not after
        if line.chatter:
            if await self._quiet(line):
                if self._busy():
                    said = [(p, brief or frames) for (p, frames), brief in zip(said, short)]
                for i, (p, frames) in enumerate(said):
                    if i:
                        await asyncio.sleep(PART_GAP_S)
                        if not await self._gap():
                            return                 # chatter's never said over anybody
                    await self._speak(p, frames)
            return
        await self._gap()
        newer = line.about and any(l.about == line.about for l in self.lines)
        if newer or time.monotonic() - line.at > line.good_for:
            return
        part, frames = said[0]
        await self._speak(part, short[0] if short[0] and self._busy() else frames)

    async def _gap(self) -> bool:
        """Waits till nobody's talking; False if somebody still is after GAP_MAX_S."""
        until = time.monotonic() + GAP_MAX_S
        while (wait := self.heard_at + GAP_S - time.perf_counter()) > 0:
            if time.monotonic() >= until:
                return False
            await asyncio.sleep(max(0.02, wait))
        return True

    def _busy(self) -> bool:
        return len(self.talks) == BUSY_N and time.perf_counter() - self.talks[0] < BUSY_S

    async def _quiet(self, line: Line) -> bool:
        """Waits for a quiet moment to say it; False if it isn't said now, for something that matters more, or not at all any more."""
        while True:
            if time.monotonic() - line.at > CHATTER_STALE_S or line.about and any(l.about == line.about for l in self.lines):
                return False
            if any(not l.chatter for l in self.lines):
                self.lines.insert(sum(not l.chatter for l in self.lines), line)      # first again of its kind
                return False
            wait = max(self.heard_at, self.spoke_at) + CHATTER_GAP_S - time.perf_counter()
            if wait <= 0:
                return True
            await asyncio.sleep(min(0.2, max(0.02, wait)))

    async def _speak(self, part: Part, frames: list[bytes]) -> None:
        client = await self._guest(part.name) if part.name else self.client
        log.info("RADIO %s: %s", part.name or self.name, part.text)
        await client.transmit(frames)
        self.spoke_at = time.perf_counter()
        self.talks.append(self.spoke_at)

    async def _guest(self, name: str) -> SrsClient:
        client = self.guests[name][0] if name in self.guests else None
        if client is None or not client.connected:
            if client is not None:
                await client.close()
            client = SrsClient(self.host, self.port, name=name, coalition=BLUE, radios=self.radios, on_voice=None)
            self.ours.add(client.guid)
            try:
                await client.connect(5)
            except BaseException:
                await client.close()
                raise
        self.guests[name] = (client, time.monotonic())
        return client


class CampaignRadio:
    """Owned by the Engine. ``address``: the SRS server's, "host" or "host:port"; "": no radio."""

    def __init__(self, address: str, voice: str, folder: Path) -> None:
        self.host, _, port = address.partition(":")
        self.port = int(port or DEFAULT_PORT)
        self.speaker, self.ears = Speaker(voice, folder), Ears(folder)
        self.crowd = Speaker(CROWD_VOICE, folder)
        self.ours: set[str] = set()          # the stations' and their guests' ids in SRS
        self.words: Sequence[str] = ()       # that players may say
        self.on_heard: Callable[[str, str, str], Awaitable[None]] | None = None    # (the station's name, the speaker's in SRS, the text)
        self.hears: dict[str, tuple[Sequence[str], Callable[[str, str, str], Awaitable[None]]]] = {}    # a station's own words and listener
        self.stations: dict[str, Station] = {}
        self.starting: asyncio.Future | None = None

    @property
    def on(self) -> bool:
        return bool(self.host)

    def start(self) -> None:
        """The voice and the ears, ahead of the first who needs them."""
        if self.on:
            self.starting = asyncio.gather(self.speaker.start(), self.ears.start(), self.crowd.start())

    def open(self, name: str, mhz: Sequence[float], speaker: int | None = None, words: Sequence[str] = (),
             on_heard: Callable[[str, str, str], Awaitable[None]] | None = None, deaf: bool = False) -> Station | None:
        """The station, on the air from now on. ``speaker``: its voice, if not the campaign's; ``words``, ``on_heard``: what may be said to it
        and who takes it, if not the campaign's either. ``deaf``: nobody's listening there. They're as they were when it was opened."""
        if not self.on or not mhz:
            return None
        if name not in self.stations:
            if on_heard is not None:
                self.hears[name] = (words, on_heard)
            self.stations[name] = Station(name, mhz, self.host, self.port, self._frames, None if deaf else self._heard, self.ours, speaker)
        station = self.stations[name]
        if station.leaving is not None:
            station.leaving.cancel()
            station.leaving = None
        return station

    def leave(self, name: str) -> None:
        """The station goes off the air, once it has said what it had to; unless it's opened again first."""
        station = self.stations.get(name)
        if station is not None and station.leaving is None:
            station.leaving = asyncio.create_task(self._leave(station), name=f"radio {name} leaves")

    async def _leave(self, station: Station) -> None:
        while station.lines or station.busy:
            await asyncio.sleep(0.1)
        del self.stations[station.name]        # from here on it's a new one that's opened
        self.hears.pop(station.name, None)
        station.leaving = None
        await station.close()

    def talked(self, name: str, seconds: float) -> bool:
        """The station's talking, or has been in the last ``seconds``."""
        s = self.stations.get(name)
        return s is not None and (s.busy or time.perf_counter() - s.spoke_at < seconds)

    def say(self, name: str, mhz: Sequence[float], text: str, about: str = "", urgent: bool = False, who: str = "", speaker: int | None = None,
            short: str = "", good_for: float = STALE_S) -> None:
        """``about``: whom or what it's about; what's still waiting about the same is dropped."""
        station = self.open(name, mhz)
        if station is not None:
            station.say(spoken(text), about, urgent, who, speaker, spoken(short), good_for)

    def chatter(self, name: str, mhz: Sequence[float], parts: Sequence[Part], about: str = "") -> None:
        """What others say on the station's frequency, and its answers: only in a quiet moment."""
        station = self.open(name, mhz)
        if station is not None:
            station.chatter([replace(p, text=spoken(p.text), short=spoken(p.short)) for p in parts], about)

    async def _frames(self, text: str, speaker: int | None) -> list[bytes] | None:
        return await (self.speaker.frames(text) if speaker is None else self.crowd.frames(text, speaker))

    async def _heard(self, station: str, who: str, frames: list[bytes]) -> None:
        words, on_heard = self.hears.get(station, (self.words, self.on_heard))
        text = await self.ears.text(frames, words) if on_heard is not None else None
        if text:
            await on_heard(station, who, text)

    async def close(self) -> None:
        if self.starting is not None:
            self.starting.cancel()
            await asyncio.gather(self.starting, return_exceptions=True)
        for s in self.stations.values():
            if s.leaving is not None:
                s.leaving.cancel()
        await asyncio.gather(*(s.close() for s in self.stations.values()))
        self.stations.clear()
        self.hears.clear()
        await asyncio.gather(self.speaker.close(), self.ears.close(), self.crowd.close())
