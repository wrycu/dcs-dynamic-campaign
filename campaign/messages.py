"""Message traffic (backlog item 52): what the campaign tells players, and where it goes.

Every message is traffic from someone in the world (its ``Station``: OPS, CREW, INTEL, WING or
SERVER), with a military ``Precedence`` that says where it goes:

- FLASH, do something now: a notice on screen for ``NOTICE_S`` (client script ``campaignNotice``);
- IMMEDIATE, about you, now: updated in place, by its ``key``: ``STRIP`` is the ride's strip
  (``campaignStrip``), any other key a war map button's result line (``results_for``, in the map's
  spec); without a key, a notice;
- PRIORITY, your flight or package: the traffic log, and the MSG light (``campaignMsgLight``) lit
  while there's some the pilot hasn't seen (opening the war map: ``mark_read``);
- ROUTINE, the war: the traffic log.

That's for players whose client script has it (``MESSAGES_VERSION``). Without it (or with an
older one), a message to one player goes to the chat (``> OPS: ...``), as before item 52. A
message to a side or everyone goes, if FLASH or PRIORITY, to DCS's own message area (``outText``)
for everyone, script or not: it can't leave anyone out, so a FLASH for everyone is that, not a
notice. ``[server] messages_to_chat`` also copies every message to the chat.

The traffic log (FLASH, PRIORITY and ROUTINE; IMMEDIATE is only ever the latest) is kept for each
side and pilot (by ucid, so it outlives a reconnect) and saved; ``traffic_for`` is a player's view
of it, newest first. A keyed entry replaces the one before it with the same key and audience.
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Iterable

from .bridge import BridgeError
from .model import Side

log = logging.getLogger(__name__)

MESSAGES_VERSION = 33    # the client script's first version with notices, the strip and the MSG light
NOTICE_S = 6             # a notice's seconds on screen
NATIVE_S = 15            # a message's seconds in DCS's message area
LOG_KEPT = 200           # traffic log entries kept (all sides and pilots)
TRAFFIC_SHOWN = 8        # a player's traffic in the war map's panel
STRIP = "strip"          # the key of the ride's strip


class Precedence(Enum):
    FLASH = "flash"
    IMMEDIATE = "immediate"
    PRIORITY = "priority"
    ROUTINE = "routine"


class Station(Enum):
    OPS = "OPS"          # joins, commits, takeoff times, rides coming
    CREW = "CREW"        # the ride's driver
    INTEL = "INTEL"      # the enemy
    WING = "WING"        # campaign news
    SERVER = "SERVER"    # outside the war: restarts, the war map's hints


@dataclass
class Message:
    precedence: Precedence
    station: Station
    text: str
    players: tuple[int, ...] = ()    # to these players (DCS player ids); none: to ``side``
    side: Side | None = None         # to a side; None (and no players): everyone
    key: str = ""                    # updated in place: a newer one with this key replaces it
    ok: bool = True                  # a button's result: False shows as a failure
    duration: int = NATIVE_S         # in DCS's message area


@dataclass
class Entry:
    """A line of the traffic log."""
    seq: int
    t: float                         # campaign clock
    precedence: Precedence
    station: Station
    text: str
    side: str = ""                   # Side name; "" with no ucid: everyone
    ucid: str = ""                   # one pilot's
    key: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"seq": self.seq, "t": self.t, "precedence": self.precedence.value, "station": self.station.value,
                "text": self.text, "side": self.side, "ucid": self.ucid, "key": self.key}

    @staticmethod
    def from_dict(d: dict[str, Any]) -> "Entry":
        return Entry(int(d["seq"]), float(d["t"]), Precedence(d["precedence"]), Station(d["station"]), str(d["text"]),
                     str(d.get("side") or ""), str(d.get("ucid") or ""), str(d.get("key") or ""))

    def for_(self, ucid: str | None, side: Side | None) -> bool:
        if self.ucid:
            return self.ucid == ucid
        return not self.side or (side is not None and self.side == side.name)


HookCall = Callable[[str, dict[str, Any]], Awaitable[Any]]


@dataclass
class Messenger:
    """Routes ``Message``\\ s (see the module docstring). An Engine system: its log is saved."""
    hooks_call: HookCall
    mission_call: HookCall
    clock: Callable[[], float]                              # the campaign clock
    tod: Callable[[float], str] = lambda t: f"{int(t) // 3600 % 24:02d}:{int(t) // 60 % 60:02d}"
    version_of: Callable[[int], int | None] = lambda pid: None    # the player's client script version
    ucid_of: Callable[[int], str | None] = lambda pid: None
    side_of: Callable[[int], Side | None] = lambda pid: None
    viewers: Callable[[], Iterable[int]] = lambda: ()       # players with the client script, this mission
    to_chat: bool = False                                   # [server] messages_to_chat
    background: Callable[[Awaitable[Any]], None] | None = None
    name: str = "messages"
    entries: deque[Entry] = field(default_factory=lambda: deque(maxlen=LOG_KEPT))
    seq: int = 0
    read: dict[str, int] = field(default_factory=dict)     # ucid -> the last seq they've seen
    results: dict[int, dict[str, Message]] = field(default_factory=dict)   # player -> key -> result

    # ---------- System ----------

    def export(self) -> dict[str, Any]:
        return {"seq": self.seq, "entries": [e.to_dict() for e in self.entries], "read": dict(self.read)}

    def restore(self, data: dict[str, Any]) -> None:
        self.seq = int(data.get("seq") or 0)
        self.entries = deque((Entry.from_dict(d) for d in data.get("entries") or []), maxlen=LOG_KEPT)
        self.read = {str(k): int(v) for k, v in (data.get("read") or {}).items()}

    def on_hello(self, hello, new_run: bool) -> None:
        if new_run:
            self.results.clear()   # a new mission: new player ids

    def on_event(self, data: dict[str, Any]) -> None:
        pass

    def advance(self, t0: float, t1: float) -> None:
        pass

    async def tick(self) -> None:
        pass

    # ---------- sending ----------

    def has_script(self, pid: int) -> bool:
        v = self.version_of(pid)
        return v is not None and int(v) >= MESSAGES_VERSION

    def header(self, m: Message | Entry, t: float | None = None) -> str:
        """``FLASH · OPS · 08:03L``."""
        return f"{m.precedence.name} · {m.station.value} · {self.tod(self.clock() if t is None else t)}L"

    @staticmethod
    def tagged(m: Message) -> str:
        """For the chat and DCS's message area: ``OPS: ...``."""
        return f"{m.station.value}: {m.text}"

    def post(self, m: Message) -> None:
        """``send`` in the background (the Engine's): for callers that don't wait. With no event loop
        running (the war offline, campaign/war.py), a broadcast is only logged."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            if not m.players:
                self._log(m)
            return
        if self.background is not None:
            self.background(self.send(m))
        else:
            asyncio.get_running_loop().create_task(self.send(m))

    async def send(self, m: Message) -> None:
        """Log it and deliver it. Never raises: a failed delivery is logged."""
        log.info("MSG %s %s%s: %s", m.precedence.name, m.station.value,
                 f" to {', '.join(map(str, m.players))}" if m.players else
                 f" to {m.side.name.lower()}" if m.side else "", m.text.replace("\n", " | "))
        if m.players:
            for pid in m.players:
                await self._to_player(pid, m)
        else:
            await self._broadcast(m)

    def _log(self, m: Message, ucid: str = "") -> Entry | None:
        if m.precedence is Precedence.IMMEDIATE:
            return None
        side = m.side.name if (m.side and not ucid) else ""
        if m.key:
            for old in [e for e in self.entries if e.key == m.key and e.ucid == ucid and e.side == side]:
                self.entries.remove(old)
        self.seq += 1
        e = Entry(self.seq, self.clock(), m.precedence, m.station, m.text, side, ucid, m.key)
        self.entries.append(e)
        return e

    async def _to_player(self, pid: int, m: Message) -> None:
        script = self.has_script(pid)
        ucid = self.ucid_of(pid) or ""
        if ucid:
            self._log(m, ucid)
        if m.precedence is Precedence.IMMEDIATE and m.key and m.key != STRIP:
            self.results.setdefault(pid, {})[m.key] = m
        if not script:
            await self._chat(m, pid)
            return
        if self.to_chat:
            await self._chat(m, pid)
        if m.precedence is Precedence.FLASH or (m.precedence is Precedence.IMMEDIATE and not m.key):
            await self._rpc(pid, "campaignNotice", self.notice(m))
        elif m.precedence is Precedence.IMMEDIATE and m.key == STRIP:
            await self._rpc(pid, "campaignStrip", {"station": m.station.value, "header": self.header(m),
                                                    "text": m.text})
        elif m.precedence is Precedence.PRIORITY:
            await self._light(pid)

    async def _broadcast(self, m: Message) -> None:
        self._log(m)
        if m.precedence in (Precedence.FLASH, Precedence.PRIORITY):
            audience = f"coalition:{m.side.name.lower()}" if m.side else "all"
            try:
                await self.mission_call("message", {"audience": audience, "text": self.tagged(m),
                                                    "duration": m.duration})
            except (BridgeError, asyncio.TimeoutError) as e:
                log.warning("message failed: %s", e)
        if self.to_chat:
            await self._chat(m, None)
        if m.precedence is Precedence.PRIORITY:
            for pid in list(self.viewers()):
                if self.has_script(pid) and (m.side is None or self.side_of(pid) in (m.side, None)):
                    await self._light(pid)

    def notice(self, m: Message) -> dict[str, Any]:
        return {"precedence": m.precedence.value, "station": m.station.value, "header": self.header(m),
                "text": m.text, "duration": NOTICE_S}

    async def light(self, pid: int) -> None:
        """The player's MSG light: their unread PRIORITY traffic."""
        await self._light(pid)

    async def _light(self, pid: int) -> None:
        await self._rpc(pid, "campaignMsgLight", {"unread": self.unread(pid)})

    async def _chat(self, m: Message, pid: int | None) -> None:
        data: dict[str, Any] = {"text": "> " + self.tagged(m)}
        if pid is not None:
            data["player_id"] = pid
        try:
            await self.hooks_call("chat_to", data)
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("chat to %s failed: %s", "everyone" if pid is None else f"player {pid}", e)

    async def _rpc(self, pid: int, method: str, arg: Any) -> None:
        try:
            await self.hooks_call("client_rpc", {"player_id": pid, "method": method, "args": [arg]})
        except (BridgeError, asyncio.TimeoutError) as e:
            log.warning("%s to player %s failed: %s", method, pid, e)

    async def clear_strip(self, pid: int) -> None:
        """The ride's strip goes (in the jet, or the ride stopped)."""
        if self.has_script(pid):
            await self._rpc(pid, "campaignStrip", None)

    # ---------- a player's view (the war map's spec) ----------

    def traffic(self, pid: int) -> list[Entry]:
        ucid, side = self.ucid_of(pid), self.side_of(pid)
        return [e for e in self.entries if e.for_(ucid, side)]

    def traffic_for(self, pid: int, n: int = TRAFFIC_SHOWN) -> list[dict[str, Any]]:
        """The player's traffic, newest first: ``{precedence, station, time, header, text, unread}``."""
        seen = self.read.get(self.ucid_of(pid) or "", 0)
        return [{"precedence": e.precedence.value, "station": e.station.value, "time": self.tod(e.t),
                 "header": self.header(e, e.t), "text": e.text, "unread": e.seq > seen}
                for e in reversed(self.traffic(pid)[-n:])]

    def panel_lines(self, pid: int, n: int = TRAFFIC_SHOWN, chars: int = 60) -> list[str]:
        """The war map panel's TRAFFIC block: ``* 08:03L OPS: ...`` (``*``: not seen yet), newest first."""
        out = []
        for t in self.traffic_for(pid, n):
            flash = "FLASH " if t["precedence"] == Precedence.FLASH.value else ""
            line = f"{'*' if t['unread'] else ' '} {t['time']}L {flash}{t['station']}: {t['text']}"
            out.append(line if len(line) <= chars else line[:chars - 3] + "...")
        return out

    def results_for(self, pid: int) -> dict[str, dict[str, Any]]:
        """The war map's button results for the player: key -> ``{text, ok}``."""
        return {k: {"text": m.text, "ok": m.ok} for k, m in self.results.get(pid, {}).items()}

    def unread(self, pid: int) -> int:
        seen = self.read.get(self.ucid_of(pid) or "", 0)
        return sum(1 for e in self.traffic(pid) if e.precedence is Precedence.PRIORITY and e.seq > seen)

    async def mark_read(self, pid: int) -> None:
        """The player opened the war map: their traffic is seen, the MSG light goes out."""
        ucid = self.ucid_of(pid)
        if not ucid:
            return
        self.read[ucid] = self.seq
        if self.has_script(pid):
            await self._light(pid)
