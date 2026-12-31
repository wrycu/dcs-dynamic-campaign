"""The players in the campaign: who's connected, what their DCS has, the seats they take, and what their
buttons come to.

The buttons are on the briefing room's whiteboard (campaign/room.py), or in the windows it opens (the
client script's): the campaign's history, the pilot records, the debriefs. A click's answer goes on the
whiteboard, or, for a player who isn't in the room, on screen as a notice.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from . import messages as msg
from .catalog import flyable_types, module_for
from .debrief import DEBRIEF_VERSION
from .model import CampaignState, FlightState, Side, SpawnState, Theater
from .picture import Territory, hhmm, t_minus, territory, weather_text
from .seats import FLY_OPEN_S, MAX_FLIGHT, free_seats, grow, grow_block, leave_seat, seat_name, seat_of

log = logging.getLogger("campaign")

# A button's answer that says it worked; the rest are why not.
ANSWER_OK = ("You've left", "You're ", "Committing ", "Into ", "To ", "Fly is open")
RIDING = ("To ", "You're on the ride")   # Fly's answer when the ride takes them

NEWS = 30     # of a player's message traffic, for the whiteboard (which shows as much as fits)

HookCall = Callable[[str, dict[str, Any]], Awaitable[Any]]


@dataclass
class Viewer:
    player_id: int
    version: int | None = None
    modules: list[str] | None = None   # their DCS's Mods/aircraft folders (client script 31), if said


class Roster:
    """See the module docstring."""

    def __init__(self, state: CampaignState, theater: Theater, hooks_call: HookCall, *, side: Side = Side.BLUE,
                 magvar: float = 0.0, side_names: dict[Side, str] | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 max_flight: int = MAX_FLIGHT) -> None:
        self.st, self.th, self.hooks_call = state, theater, hooks_call
        self.max_flight = max_flight   # player flights grow to this many jets for their players
        self.side, self.magvar = side, magvar
        self.side_names = side_names or {}
        self.clock = clock
        self.viewers: dict[int, Viewer] = {}    # those with the client script
        self._terrain: tuple[tuple, Territory] | None = None
        self.tod_offset = 0.0     # campaign clock -> DCS time of day (set_mission)
        self.weather = ""
        self.ucids: dict[int, str] = {}     # player id -> ucid (player_connect, clicks)
        self.pilots: dict[str, str] = {}    # ucid -> name
        # Commit and Fly (campaign/session.py); set by the server. Without it they answer "not here".
        self.session: Any = None
        # Fast time (the server's Engine: speeds, speed, speed_block, set_speed); without it the war stays at real time.
        self.time_control: Any = None
        # Message traffic (campaign/messages.py, item 52); set by the server.
        self.messages: Any = None
        # Item 28: the side's beliefs (campaign/intel.py), drawn instead of the truth; set by the
        # server. god_view ([server] god_view): the truth, the beliefs only in the info; everyone's
        # to start with. god_toggle ([server] god_view_toggle): each player can switch theirs on the
        # whiteboard's utility tab, kept by ucid in ``gods``.
        self.intel: Any = None
        self.god_view = False
        self.god_toggle = False
        self.gods: dict[str, bool] = {}
        # Item 16: the players' debriefs (campaign/debrief.py); set by the server.
        self.debriefs: Any = None
        # Item 16: the war day by day (campaign/history.py); set by the server.
        self.history: Any = None
        # Item 16: what each player has flown (campaign/pilots.py); set by the server.
        self.records: Any = None
        # Item 19: how the war ends (campaign/victory.py ``Victory``); set by the server. Once it's
        # over, the whiteboard shows its summary and nobody can join a flight.
        self.victory: Any = None
        # Item 12: the campaign's weather (campaign/weather.py); set by the server. The whiteboard
        # shows it (what a mission built now gets) and its forecast; without it, the loaded mission's.
        self.wx: Any = None

    def wire(self, m: Any) -> None:
        """Message traffic (a ``messages.Messenger``) for these players: their client script
        versions, ucids and side come from here."""
        m.tod = lambda t: hhmm(t + self.tod_offset)
        m.version_of = lambda pid: v.version if (v := self.viewers.get(pid)) else None
        m.ucid_of = self.ucids.get
        m.side_of = lambda pid: self.side
        m.viewers = lambda: list(self.viewers)
        self.messages = m

    def set_mission(self, info: dict[str, Any], clock_now: float) -> None:
        """The loaded mission's time and weather (the mission bridge's ``query mission``), on each
        mission connect: players get times of day as DCS has them, and the weather."""
        abs_t = info.get("abs")
        if isinstance(abs_t, (int, float)):
            self.tod_offset = float(abs_t) - clock_now
        self.weather = weather_text(info.get("weather") if isinstance(info.get("weather"), dict) else None)
        log.info("MISSION time of day %s, weather: %s", hhmm(clock_now + self.tod_offset), self.weather or "?")

    def wx_text(self) -> str:
        """The campaign's weather now, if it has one and knows the date."""
        if self.wx is None or self.wx.epoch is None or self.wx.step < 0:
            return ""
        return self.wx.text(self.wx.calendar(self.st.clock))

    def forecast_text(self) -> str:
        """The next changes in the campaign's weather: "Later: broken clouds from 15:00, ..."."""
        if self.wx is None or self.wx.epoch is None or self.wx.step < 0:
            return ""
        changes = self.wx.forecast(self.st.clock, hours=12)[:2]
        if not changes:
            return "Later: no change in the next 12 h"
        return "Later: " + ", then ".join(f"{words} from {hhmm(t + self.tod_offset)}" for t, words in changes)

    def news(self, player_id: int) -> list[str]:
        """The player's message traffic, the oldest first: "09:30 Coalition takes East Town", with who it's
        from unless it's the war's news."""
        if self.messages is None:
            return []
        return [f"{t['time']} " + ("" if t["station"] == msg.Station.WING.value else f"{t['station']}: ") + " ".join(t["text"].split("\n"))
                for t in reversed(self.messages.traffic_for(player_id, NEWS))]

    def terrain(self) -> Territory:
        """Recomputed only when an objective changes hands."""
        key = tuple(sorted((oid, o.owner.name) for oid, o in self.st.objectives.items()))
        if self._terrain is None or self._terrain[0] != key:
            pos = self.th.objectives
            self._terrain = (key, territory(
                [pos[o].pos for o, s in self.st.objectives.items() if s.owner is Side.BLUE and o in pos],
                [pos[o].pos for o, s in self.st.objectives.items() if s.owner is Side.RED and o in pos]))
        return self._terrain[1]

    def has_debriefs(self, player_id: int | None) -> bool:
        """The player's client script has the debrief window."""
        v = self.viewers.get(player_id) if player_id is not None else None
        return v is not None and (v.version or 0) >= DEBRIEF_VERSION

    async def _debrief(self, player_id: int, text: str) -> None:
        """The debrief window's File button: the player's report, as JSON."""
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        ok, answer = self.debriefs.file(self.ucids.get(player_id), data) if self.debriefs is not None \
            else (False, "Debriefs aren't kept on this server")
        await self.result(player_id, answer, ok=ok)
        await self.send_debrief(player_id)

    async def send_debrief(self, player_id: int, show: bool = False) -> None:
        """Their debrief form as it is now ({}: nothing to file), for the client script's window; ``show``: open it."""
        if self.debriefs is None or not self.has_debriefs(player_id):
            return
        form = self.debriefs.form(self.ucids.get(player_id)) or {}
        await self.hooks_call("client_rpc", {"player_id": player_id, "method": "campaignDebrief",
                                             "args": [{"debrief": form, "show": show}]})

    async def open_debrief(self, player_id: int) -> None:
        """The utility tab's debrief button: the window with the form."""
        if self.debriefs is None or not self.debriefs.waiting(self.ucids.get(player_id)):
            await self.result(player_id, "You have no debrief to file", ok=False)
        elif not self.has_debriefs(player_id):
            await self.result(player_id, f"The debrief needs client script {DEBRIEF_VERSION}: update campaign_client.lua", ok=False)
        else:
            await self.send_debrief(player_id, show=True)

    async def _reports(self, player_id: int, where: str) -> None:
        """The window with the side's filed debriefs, at page ``where``."""
        if self.debriefs is None:
            return
        page = self.debriefs.page(self.side, int(where) if where.isdigit() else 0)
        await self.hooks_call("client_rpc", {"player_id": player_id, "method": "campaignWindow", "args": [page]})

    async def _history(self, player_id: int, where: str) -> None:
        """The history window, at ``<day>:<part>`` (its buttons) or the latest day ("")."""
        if self.history is None:
            return
        day, _, part = where.partition(":")
        page = self.history.page(self.side, int(day) if day.isdigit() else None, int(part) if part.isdigit() else 0,
                                 truth=self.god_for(player_id))
        await self.hooks_call("client_rpc", {"player_id": player_id, "method": "campaignWindow", "args": [page]})

    async def _records(self, player_id: int, where: str) -> None:
        """The pilot records' window, at ``where`` (campaign/pilots.py ``page``)."""
        if self.records is None:
            return
        page = self.records.page(self.side, self.ucids.get(player_id), where)
        await self.hooks_call("client_rpc", {"player_id": player_id, "method": "campaignWindow", "args": [page]})

    def god_key(self, player_id: int) -> str:
        return self.ucids.get(player_id) or f"#{player_id}"

    def god_for(self, player_id: int | None) -> bool:
        """Whether this player sees the truth (god view)."""
        if player_id is None or not self.god_toggle:
            return self.god_view
        return self.gods.get(self.god_key(player_id), self.god_view)

    def god_for_ucid(self, ucid: str | None) -> bool:
        """The same for a seated player (their flight's kneeboards)."""
        if not ucid or not self.god_toggle:
            return self.god_view
        return self.gods.get(ucid, self.god_view)

    async def _god(self, player_id: int) -> None:
        """The god view button: what this player sees switches between the truth and the side's beliefs."""
        if not self.god_toggle:
            self._on_board(player_id, "God view can't be switched on this server")
            return
        on = not self.god_for(player_id)
        self.gods[self.god_key(player_id)] = on
        log.info("PLAYER %s: god view %s", player_id, "on" if on else "off")
        self._on_board(player_id, "God view on: the map shows the truth" if on else "God view off: the map shows what we believe")

    def flyable(self, player_id: int | None) -> set[str] | None:
        """The unit types a player's DCS can fly, from their client script's hello (None: not known)."""
        v = self.viewers.get(player_id) if player_id is not None else None
        return flyable_types(v.modules) if v is not None and v.modules is not None else None

    async def reply(self, player_id: int, text: str, precedence: msg.Precedence = msg.Precedence.IMMEDIATE,
                    station: msg.Station = msg.Station.SERVER, key: str = "") -> None:
        """To one player: message traffic (item 52; as it comes a notice on screen), or the chat without it."""
        if self.messages is None:
            await self.hooks_call("chat_to", {"player_id": player_id, "text": "> " + text})
            return
        await self.messages.send(msg.Message(precedence, station, text, players=(player_id,), key=key))

    async def result(self, player_id: int, text: str, ok: bool) -> None:
        """A button's result: on the whiteboard, now; for a player who isn't in the briefing room, on screen."""
        room = getattr(self.session, "room", None)
        if room is not None and player_id in room.inside:
            room.answer(player_id, text)
            if room.has_script(player_id):
                await room.send(player_id)
            return
        await self.reply(player_id, text, msg.Precedence.IMMEDIATE if ok else msg.Precedence.FLASH, msg.Station.OPS)

    def _on_board(self, player_id: int, text: str) -> None:
        """A click's answer, on the whiteboard (campaign/room.py sends it)."""
        room = getattr(self.session, "room", None)
        if room is not None:
            room.answer(player_id, text)

    # ----- events from the Hooks (``player`` messages) -----

    def _is(self, pid: int, ucid: str) -> None:
        """Player ``pid`` is ``ucid``, and nobody else is: a dedicated server is a player too, with the account it's logged in with, which can
        be one of its players' (2026-12-31: the ride back was looked up for the server)."""
        for other in [p for p, u in self.ucids.items() if u == ucid and p != pid]:
            del self.ucids[other]
        self.ucids[pid] = ucid

    def on_player(self, data: dict[str, Any], background: Callable[[Awaitable[Any]], None]) -> bool:
        """Who's here, and the clicks in the campaign's windows; True if it was one of those."""
        kind = data.get("kind")
        pid = data.get("player_id")
        if not isinstance(pid, int):
            return False
        if kind == "client_hello":
            mods = data.get("modules")
            mods = [m for m in str(mods).split(",") if m] if isinstance(mods, str) else None
            self.viewers[pid] = Viewer(pid, version=data.get("version"), modules=mods)
            log.info("PLAYER %s has the client script (version %s)%s", pid, data.get("version"),
                     f"; modules: {', '.join(mods) or 'none'}" if mods is not None else "")
            background(self._safe(self.send_debrief(pid)))
            return True
        if kind == "client_web" and data.get("stage") == "debrief":
            log.info("DEBRIEF player %s: %s", pid, data.get("detail"))
            return True
        if kind == "player_connect" and data.get("ucid"):
            self._is(pid, str(data["ucid"]))
            if data.get("name"):
                self.pilots[str(data["ucid"])] = str(data["name"])
            return False
        if kind == "player_disconnect":
            self.viewers.pop(pid, None)
            self.ucids.pop(pid, None)   # only connected players (Rides.waiting_players counts on it)
            return False
        if kind != "client_click":
            return False
        what, _, arg = str(data.get("key") or "").partition(":")
        window = {"debrief": self._debrief, "reports": self._reports, "history": self._history, "pilots": self._records}.get(what)
        if window is None:
            return False
        self.known(pid, data)
        background(self._safe(window(pid, arg)))
        return True

    def known(self, pid: int, data: dict[str, Any]) -> None:
        """Who a click is from."""
        if data.get("ucid"):
            self._is(pid, str(data["ucid"]))
            if data.get("name"):
                self.pilots[str(data["ucid"])] = str(data["name"])

    def join(self, player_id: int, what: str, flight_id: str) -> str:
        """A player takes a seat in a player flight ("join") or gives it up ("leave"). Returns the
        reply. The seat is theirs (Flight.player_seats); its lead's Commit and their own Fly get
        them into the jet (campaign/session.py). Once committed, only its Client seats can be joined."""
        ucid = self.ucids.get(player_id)
        f = self.st.flights.get(flight_id)
        sq = self.st.squadrons.get(f.squadron_id) if f else None
        if ucid is None:
            return "Can't tell who you are yet: try again in a moment"
        if f is None or sq is None or sq.side is not self.side or not f.player_preferred:
            return "That flight isn't one players can fly"
        if what != "leave" and self.victory is not None and self.victory.over:
            return "The war is over: no more flights"
        if what == "leave":
            seat = seat_of(f, ucid)
            if seat is None:
                return f"You aren't in {f.callsign}"
            if f.spawn is SpawnState.SPAWNED and f.committed:
                return f"{f.callsign} is in DCS: leave your jet instead"
            size = f.aircraft
            leave_seat(f, seat)
            log.info("PLAYER %s (%s) leaves %s-%d%s", player_id, self.pilots.get(ucid, ucid), f.callsign, seat,
                     f" (back to {f.aircraft} jets)" if f.aircraft < size else "")
            return f"You've left {f.callsign}" + (f": it's back to {f.aircraft} jets" if f.aircraft < size else "")
        if seat_of(f, ucid) is not None:
            return f"You're already {f.callsign}-{seat_of(f, ucid)}"
        can = self.flyable(player_id)
        if can is not None and sq.aircraft_type not in can:
            return f"{f.callsign} flies the {sq.aircraft_type}: your DCS doesn't have the {module_for(sq.aircraft_type)} module"
        if f.state is not FlightState.PLANNED:
            return f"{f.callsign} has taken off"
        free = free_seats(f)
        if not free:
            why = grow_block(self.st, f, self.max_flight)
            if why:
                return why
        left = []
        for other in self.st.flights.values():   # one flight at a time
            s_ = seat_of(other, ucid)
            if s_ is not None:
                leave_seat(other, s_)
                left.append(other.callsign)
        added = not free
        if added:
            free = [grow(f)]
        f.player_seats[free[0]] = ucid
        log.info("PLAYER %s (%s) joins %s-%d%s%s", player_id, self.pilots.get(ucid, ucid), f.callsign, free[0],
                 f" (a jet added: {f.aircraft} now)" if added else "", f" (left {', '.join(left)})" if left else "")
        if f.committed:
            nxt = f"Fly opens at {hhmm(f.takeoff_time - FLY_OPEN_S + self.tod_offset)}"
        elif free[0] == 1:
            nxt = "You lead it: press Commit once everyone's in (it restarts the mission with your jets)"
        else:
            nxt = f"{seat_name(f, 1)} commits once everyone's in"
        return (f"You're {seat_name(f, free[0])}: {f.mission}, take-off {hhmm(f.takeoff_time + self.tod_offset)} "
                f"({t_minus(f.takeoff_time - self.st.clock)})" + (f", a {f.aircraft}-ship now" if added else "") +
                (f". You've left {', '.join(left)}" if left else "") +
                f". {nxt}")

    async def click(self, player_id: int, what: str, flight_id: str) -> None:
        """A Join, Leave, Commit or Fly click on the whiteboard."""
        f = self.st.flights.get(flight_id)
        sq = self.st.squadrons.get(f.squadron_id) if f else None
        can = self.flyable(player_id)
        if what in ("commit", "fly") and sq is not None and can is not None and sq.aircraft_type not in can:
            self._on_board(player_id, f"{f.callsign} flies the {sq.aircraft_type}: your DCS doesn't have the "
                                      f"{module_for(sq.aircraft_type)} module. Leave it and join another flight")
            return
        if what in ("commit", "fly"):
            if self.session is None:
                text = "Getting into the jet isn't available on this server"
            elif what == "commit":
                text = self.session.commit(player_id, self.ucids.get(player_id), flight_id)
            else:
                text = await self.session.fly(player_id, self.ucids.get(player_id), flight_id)
        else:
            text = self.join(player_id, what, flight_id)
            if self.session is not None:
                await self.session.seats_changed()
        await self._answer(player_id, what, text)

    async def _answer(self, player_id: int, what: str, text: str) -> None:
        """A click's answer, on the whiteboard; Fly's, as the room goes, also the ride's strip (the ride took
        them) or a notice."""
        self._on_board(player_id, text)
        if what != "fly":
            return
        if text.startswith(RIDING):
            await self.reply(player_id, text, msg.Precedence.IMMEDIATE, msg.Station.CREW, key=msg.STRIP)
        else:
            await self.reply(player_id, text, msg.Precedence.IMMEDIATE if text.startswith(ANSWER_OK) else msg.Precedence.FLASH)

    async def _speed(self, player_id: int, n: str) -> None:
        """A time button: the war at that speed (Engine.set_speed announces it to everyone)."""
        if self.time_control is None or not n.isdigit():
            return
        self._on_board(player_id, self.time_control.set_speed(int(n), who=self.pilots.get(self.ucids.get(player_id, ""), "")))

    async def _safe(self, coro: Awaitable[Any]) -> None:
        try:
            await coro
        except Exception as e:  # noqa: BLE001 - one player's answer that fails must not stop the server
            log.warning("PLAYER %s: %s", type(e).__name__, e)
