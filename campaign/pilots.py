"""Pilot records (backlog item 16): what each player has flown in this campaign.

``PilotRecords`` is an Engine system (saved). It keeps every sortie of every player, one per jet they took
off in: its hours, landings, how it ended, and

- their air-to-air kills, at once, as DCS says;
- the targets they were given, with what *they* reported of them (campaign/debrief.py), and what recon has
  seen there since. Never what really happened: a jet destroyed on the ground isn't a kill here, it's only
  in the log. Recon says what's there, not who did it.

The totals are added up from the sorties each time, so they can't disagree with them. ``page`` is the war
map's window of it: a pilot's record, or a line for every pilot.
"""
from __future__ import annotations

import logging
import textwrap
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

from .debrief import BOUNCE_S
from .history import PAGE_CHARS, PAGE_LINES
from .intel import INTEL_CATCHUP_H, Intel, plural
from .model import OUT, CampaignState, Flight, FlightState, Side
from .protocol import PREFIX_FLIGHT, parse_dcs_name
from .seats import seat_name
from .victory import DAY_S

log = logging.getLogger(__name__)

HOW = {"landed": "landed", "lost": "jet lost", "left": "left the jet in the air", "": "flying now"}
INDENT = " " * 7


@dataclass
class Sortie:
    ucid: str
    side: str
    flight_id: str
    seat: int
    unit: str                    # the jet's name in DCS: "Colt 4-1"
    mission: str
    type: str
    born: float
    began: float | None = None   # airborne for the first time; None: hasn't been
    up: float | None = None      # airborne since; None: on the ground
    flown: float = 0.0           # seconds in the air, up to ``up``
    rolled: bool = False         # it took off (not an air start)
    landings: int = 0
    down: float | None = None    # when it last landed
    out: float | None = None     # when it ended; None: still in the jet
    how: str = ""                # "landed", "lost", "left"
    kills: list[str] = field(default_factory=list)     # aircraft types
    victims: list[str] = field(default_factory=list)   # and their names in DCS: each counts once
    # {"name", "id", "kind", "before", "state": None (not filed) or the answer, "recon": what it saw, "worse"}
    targets: list[dict[str, Any]] = field(default_factory=list)


def worse(before: dict[str, Any], seen: dict[str, Any]) -> bool:
    """A target was seen in a worse state than it was known in before."""
    return any(k in before and k in seen and seen[k] < before[k] for k in ("vehicles", "launchers", "radars", "runway", "stock")) \
        or any(seen.get(k, 0) > before.get(k, 0) for k in ("down", "damage"))


class PilotRecords:
    """An Engine system, after the debriefs and intel. ``tod(t)``: a campaign time as a time of day."""
    name = "pilots"

    def __init__(self, state: CampaignState, *, debriefs: Any = None, intel: Any = None,
                 tod: Callable[[float], str] = lambda t: f"{int(t) // 3600 % 24:02d}:{int(t) // 60 % 60:02d}",
                 air_start: Callable[[], bool] = lambda: False) -> None:
        self.state, self.debriefs, self.intel, self.tod, self.air_start = state, debriefs, intel, tod, air_start
        self.names: dict[str, str] = {}      # ucid -> name, in the order they first flew
        self.sorties: list[Sortie] = []      # oldest first
        self.paused: set[str] = set()        # flights DCS stopped under, their sorties to go on
        self.grounded: set[str] = set()      # flights not in the air at the last step

    # ---------- System ----------

    def export(self) -> dict[str, Any]:
        return {"names": self.names, "paused": sorted(self.paused), "sorties": [vars(s) for s in self.sorties]}

    def restore(self, data: dict[str, Any]) -> None:
        self.names = dict(data.get("names") or {})
        self.paused = set(data.get("paused") or [])
        self.sorties = [Sortie(**s) for s in data.get("sorties") or []]

    def on_hello(self, hello: Any, new_run: bool) -> None:
        if new_run:   # another mission: whoever was flying in the last one isn't
            for s in self.flying():
                if self.waits(s):    # DCS stopped under it: the same sortie goes on
                    self.paused.add(s.flight_id)
                else:
                    self.end(s, "left")

    def waits(self, s: Sortie) -> bool:
        """Its flight waits in the air for its players, after a crash (Flight.resume)."""
        f = self.state.flights.get(s.flight_id)
        return f is not None and f.mid_air

    async def tick(self) -> None:
        """Jets whose flight is over without DCS saying so."""
        for s in self.flying():
            f = self.state.flights.get(s.flight_id)
            if f is None or not f.committed or f.state is FlightState.LOST:
                self.end(s, "lost" if f is not None and f.state is FlightState.LOST else "left")

    def advance(self, t0: float, t1: float) -> None:
        self.grounded = {f.id for f in self.state.flights.values() if f.state not in OUT}
        self.reports()
        self.recon()

    def on_event(self, data: dict[str, Any]) -> None:
        kind, unit = data.get("kind"), data.get("unit") or {}
        if kind == "kill":
            self.kill(data)
            return
        if kind == "birth":
            if unit.get("player"):
                self.birth(unit)
            return
        s = next((s for s in self.flying() if s.unit == unit.get("name")), None)
        if s is None:
            return
        now = self.state.clock
        if kind == "takeoff":
            s.rolled = True
            if s.up is None:
                s.up = now
                s.began = now if s.began is None else s.began
        elif kind == "land":
            if s.up is None or not (s.rolled or now - s.born > BOUNCE_S):
                return
            if s.down is None or now - s.down > BOUNCE_S:   # else it bounced: the same landing
                s.landings += 1
            s.flown, s.up, s.down = s.flown + now - s.up, None, now
        elif kind in ("unit_killed", "ejection", "pilot_dead"):
            self.end(s, "lost")
        elif kind == "player_leave_unit":
            self.end(s, "left")

    def on_player(self, data: dict[str, Any]) -> None:
        """A player gone from the server, or to another slot: out of their jet."""
        kind, ucid = data.get("kind"), str(data.get("ucid") or "")
        if ucid in self.names and data.get("name"):
            self.names[ucid] = str(data["name"])
        if kind not in ("player_disconnect", "player_slot") or not ucid:
            return
        for s in self.flying():
            f = self.state.flights.get(s.flight_id)
            own = kind == "player_slot" and f is not None and str(data.get("slot") or "") == f.slots.get(s.seat)
            if s.ucid == ucid and not own and not self.waits(s):
                self.end(s, "left")

    # ---------- a sortie ----------

    def flying(self) -> list[Sortie]:
        """Those still in their jets."""
        return [s for s in self.sorties if s.out is None]

    def birth(self, unit: dict[str, Any]) -> None:
        f: Flight | None = next((f for f in self.state.flights.values()
                                 if f.committed and f.client_group and f.client_group == unit.get("group")), None)
        if f is None:
            return
        name, now = str(unit.get("name")), self.state.clock
        seat = next((n for n in range(1, f.aircraft + 1) if seat_name(f, n) == name), None)
        ucid, sq = f.player_seats.get(seat) if seat is not None else None, self.state.squadrons.get(f.squadron_id)
        if not ucid or sq is None:
            return
        if f.id in self.paused:   # back in after a crash: the same sortie goes on
            s = next((s for s in reversed(self.sorties) if s.ucid == ucid and s.flight_id == f.id), None)
            if s is not None and (s.out is None or s.how == "left"):
                if s.out is not None:   # ended when another of the flight got back in first
                    s.out, s.how, s.up = None, "", now
                s.unit, s.seat, s.born = name, seat, now
                return
        for s in self.flying():
            if s.ucid == ucid and s.unit == name and now - s.born < BOUNCE_S and s.began in (None, s.born):
                return   # told twice
            if s.ucid == ucid or s.unit == name:
                self.end(s, "left")
        self.names[ucid] = str(unit.get("player"))
        s = Sortie(ucid, sq.side.name, f.id, seat, name, f.mission, sq.aircraft_type, now)
        if self.air_start():
            s.began = s.up = now
        self.sorties.append(s)

    def end(self, s: Sortie, how: str) -> None:
        now = self.state.clock
        if s.up is not None:
            s.flown, s.up = s.flown + now - s.up, None
        elif how == "left" and s.began is not None:
            how = "landed"
        s.out, s.how = now, how
        if s.began is None and how != "lost":   # never flew
            self.sorties.remove(s)
            return
        log.info("PILOT %s (%s): %s, %.1f h, %s", self.names.get(s.ucid), s.unit, s.mission, s.flown / 3600, HOW[how])

    def kill(self, data: dict[str, Any]) -> None:
        """An aircraft shot down. The names are the campaign's (``AirSpawner.campaign_names``)."""
        victim = data.get("victim") or {}
        by, hit = parse_dcs_name((data.get("killer") or {}).get("name")), parse_dcs_name(victim.get("name"))
        if by is None or hit is None or by.prefix != PREFIX_FLIGHT or hit.prefix != PREFIX_FLIGHT:
            return
        # The latest in that seat, out of the jet or not: a missile can outlive who fired it.
        s = next((s for s in reversed(self.sorties) if s.flight_id == by.model_id and s.seat == by.unit_index), None)
        f = self.state.flights.get(hit.model_id)
        sq = self.state.squadrons.get(f.squadron_id) if f is not None else None
        if s is None or sq is None or victim["name"] in s.victims:
            return
        if sq.side.name == s.side or hit.model_id in self.grounded:
            log.info("PILOT %s (%s) destroyed %s (%s): not an air-to-air kill", self.names.get(s.ucid), s.unit,
                     victim["name"], "their own side's" if sq.side.name == s.side else "on the ground")
            return
        s.victims.append(victim["name"])
        s.kills.append(str(victim.get("type") or sq.aircraft_type))
        log.info("PILOT %s (%s) shot down a %s", self.names.get(s.ucid), s.unit, s.kills[-1])

    # ---------- what they did to their targets ----------

    def reports(self) -> None:
        """The targets they were given, and their debriefs on them."""
        for d in self.debriefs.all if self.debriefs is not None else ():
            for p in d.pilots.values():
                # The same flight can be flown again (a mission restarted): the sortie this debrief is of.
                s = next((s for s in reversed(self.sorties) if (s.flight_id, s.ucid) == (d.flight_id, p.ucid)
                          and (p.out is None or s.born <= p.out)), None)
                if s is None or not d.targets:
                    continue
                if p.filed is None and [t["id"] or t["name"] for t in s.targets] != [t.id or t.name for t in d.targets]:   # or sent elsewhere since
                    s.targets = [{"name": t.name, "id": t.id, "kind": t.kind, "before": dict(t.before), "state": None,
                                  "recon": "", "worse": False} for t in d.targets]
                if p.filed is not None:
                    for t, m in zip(s.targets, p.marks):
                        t["state"] = m.get("state") or "unknown"

    def recon(self) -> None:
        """The first recon of each target since."""
        if self.intel is None:
            return
        for s in reversed(self.sorties):
            if s.out is None:
                continue
            if self.state.clock - s.out > 2 * INTEL_CATCHUP_H * 3600:
                break
            for t in s.targets:
                b = self.intel.belief(Side[s.side], t["id"]) if t["id"] and not t["recon"] else None
                if b is not None and b.look is not None and b.look.source == "recon" and b.look.t >= s.out:
                    t["recon"], t["worse"] = Intel.seen_text(b, stores=False), worse(t["before"], b.look.values)

    # ---------- reading it ----------

    def hours(self, sorties: list[Sortie]) -> str:
        return f"{sum(s.flown + (self.state.clock - s.up if s.up is not None else 0) for s in sorties) / 3600:.1f} h"

    def lines(self, s: Sortie) -> list[str]:
        """A sortie, wrapped to the window."""
        began = s.born if s.began is None else s.began
        out = [f"Day {int(began // DAY_S) + 1}, {self.tod(began)}  {s.unit} {s.mission}, {s.type}: {self.hours([s])}, "
               + (HOW[s.how] if s.out is not None or s.up is not None else "on the ground")]
        if s.kills:
            out.append("Shot down: " + ", ".join(s.kills))
        for t in s.targets:
            said = "not reported yet" if t["state"] is None else Intel.report_text(t["kind"], t["state"]) + " (reported)"
            out.append(f"{t['name']}: {said}" + (f". Recon since: {t['recon']}" if t["recon"] else ""))
        return [x for i, text in enumerate(out) for x in textwrap.wrap(
            text, PAGE_CHARS, initial_indent=INDENT if i else "", subsequent_indent=INDENT)]

    def totals(self, sorties: list[Sortie]) -> list[str]:
        flown = [s for s in sorties if s.began is not None]
        kills = Counter(k for s in sorties for k in s.kills)
        given = [t for s in sorties for t in s.targets]
        hit = [t for t in given if t["state"] in ("destroyed", "damaged")]
        n = sum(kills.values())
        out = [f"{plural(len(flown), 'sortie')}, {self.hours(sorties)}, {plural(sum(s.landings for s in sorties), 'landing')}, "
               f"{plural(sum(s.how == 'lost' for s in sorties), 'jet')} lost",
               f"Air-to-air kills: {n}" + (f" ({', '.join(f'{c} {k}' for k, c in kills.most_common())})" if n else ""),
               f"Targets: {len(given)} given, {len(hit)} reported hit, {sum(t['worse'] for t in hit)} of those seen hit by recon"]
        return [x for text in out for x in textwrap.wrap(text, PAGE_CHARS, subsequent_indent=INDENT)]

    def page(self, side: Side, ucid: str | None, where: str = "") -> dict[str, Any]:
        """The window's page (``campaignWindow``'s spec) at ``where``: "" (the player's own record),
        "<pilot number>:<page>" or "all:<page>". Always as many lines, so its buttons stay where they are."""
        order = list(self.names)     # a pilot's number is their place in it: ucids aren't for other players
        flew = [i for i, u in enumerate(order) if any(s.ucid == u and s.side == side.name for s in self.sorties)]
        me = order.index(ucid) if ucid in order and order.index(ucid) in flew else None
        who, _, part = where.partition(":")
        at = int(who) if who.isdigit() and int(who) in flew else None if who else me
        head: list[str] = []
        if who == "all" or (at is None and who):
            who, title = "all", "Pilot records: everyone"
            blocks = [textwrap.wrap(f"{self.names[order[i]]}: {', '.join(self.totals([s for s in self.sorties if s.ucid == order[i]])[:1])}, "
                                    f"{plural(sum(len(s.kills) for s in self.sorties if s.ucid == order[i]), 'air-to-air kill')}",
                                    PAGE_CHARS, subsequent_indent=INDENT) for i in flew] or [["Nobody has flown yet"]]
        elif at is None:
            title, blocks = "Pilot record", [["You haven't flown in this campaign yet"]]
        else:
            who, title = str(at), f"Pilot record: {self.names[order[at]]}"
            mine = [s for s in self.sorties if s.ucid == order[at] and s.side == side.name]
            head, blocks = self.totals(mine) + [""], [self.lines(s) for s in reversed(mine)]
        room = PAGE_LINES - len(head)
        pages: list[list[str]] = [[]]
        for b in blocks:
            if pages[-1] and len(pages[-1]) + len(b) > room:
                pages.append([])
            pages[-1] += b[:room]
        k = min(int(part) if part.isdigit() else 0, len(pages) - 1)
        lines = head + pages[k]

        def button(label: str, key: str | None) -> dict[str, Any]:
            return {"label": label, "key": f"pilots:{key}" if key else "", "ok": key is not None}
        after = next((i for i in flew if at is not None and i > at), flew[0] if flew else None)
        return {"title": title + (f", page {k + 1} of {len(pages)}" if len(pages) > 1 else ""),
                "lines": lines + [""] * (PAGE_LINES - len(lines)), "width": 600, "line_h": 18,
                "buttons": [button("Back", f"{who}:{k - 1}" if k > 0 else None),
                            button("More", f"{who}:{k + 1}" if k + 1 < len(pages) else None),
                            button("Next pilot", f"{after}:0" if after is not None and after != at else None),
                            button("Everyone", "all:0" if who != "all" else None)]}
