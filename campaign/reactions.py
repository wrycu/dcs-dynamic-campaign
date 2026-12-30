"""A battle that reacts to the aircraft over it (backlog item 68).

What the ground war decides, it decides by its own rules, as formations in DCS take their losses
(ground_war.py ``_live``): an attack that's hit hard stops for a while, a formation that's lost too much turns back. This is
what players see and hear of it:

- **Under fire:** moving columns stop and scatter by themselves (DCS's own "disperse under fire", on for every formation). One
  that's hit goes to alarm state red, with those of its side near it, so it's ready to shoot back; tanks and mechanised infantry
  mostly pop white smoke as well (not again for ``SMOKE_AGAIN_S``).
- **Our troops**, if any are in the battle, are on a frequency of its own (campaign/comms.py). They talk to the flights that have checked in with
  them ("on station", or F10 > Other > Troops), within ``NEAR_M``: who they are and where the enemy is from them; that they saw an attack go in, and could
  do with another; that the enemy has stopped, or is pulling back; that they're losing, or can't hold. One that comes within ``CLOSE_M`` without checking in is
  asked, once, whether it's there for them. Anybody who hits them is told at once: on guard as well.

They say what the enemy does, never what an attack destroyed: players judge that themselves (item 57).
"""
from __future__ import annotations

import logging
import math
import random
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Iterable

from .bubble import strength
from .ground_war import FRONTLINE, MANEUVER, GroundWar
from .model import CampaignState, Flight, GroundRole, GroundUnit, Pos, Side, SpawnState
from .protocol import PREFIX_FLIGHT, PREFIX_GROUND, as_list, parse_dcs_name

log = logging.getLogger("campaign")

NM = 1852.0
NEAR_M = 20 * NM               # their radio's reach
CLOSE_M = 4 * NM
DISPERSE, ALARM = 8, 9         # AI.Option.Ground.id
DISPERSE_S, ALARM_RED = 300, 2
ALARM_M = 5_000.0
SMOKE_CHANCE, SMOKE_AGAIN_S, PLUMES = 0.7, 600.0, 3
SMOKE_OFF_M = 20.0             # beside the vehicle
SEEN_S = 15.0                  # an attack going in is talked about this long after
SEEN_AGAIN_S = 240.0
QUIET_S = 25.0                 # between two calls to a flight
LOSING = 0.7                   # our side's strength in the battle, of full
FRIENDLY_AGAIN_S = 30.0
URGENT = ("friendly", "out", "hello", "again", "bye")   # these don't wait for a quiet moment


@dataclass
class Call:
    flight: str     # whom it's for; "": all who have checked in
    battle: str     # "": none, on guard only
    who: str
    kind: str
    text: str
    at: float       # not before


def _d(a: Pos, b: Pos) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


class Reactions:
    """A ``server.System``; after the ground war."""
    name = "reactions"

    def __init__(self, state: CampaignState, ground: GroundWar, call: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None,
                 *, magvar: float = 0.0, seed: int = 1) -> None:
        self.state, self.gw, self.call, self.magvar = state, ground, call, magvar
        self.rng = random.Random(seed)
        self.flights: Callable[[], Iterable[Flight]] = lambda: ()                # the players' in the air
        self.sent: Callable[[Flight, str], bool] = lambda f, at: True            # it's been sent to that battle
        # (the battle, who speaks, text, the flights it's for, its kind)
        self.say: Callable[[str, str, str, list[Flight], str], Awaitable[None]] | None = None
        ground.on_turn = self._turned
        self._clear()

    def _clear(self) -> None:
        self.ready: set[str] = set()                  # DCS groups told to scatter under fire
        self.alarmed: set[str] = set()
        self.struck: list[str] = []                   # formations hit since the last tick
        self.smoked: dict[str, float] = {}
        self.told: dict[tuple[str, str, str], float] = {}   # (flight, battle, what) -> when
        self.spoke: dict[str, float] = {}             # battle -> when its troops last talked
        self.calls: list[Call] = []
        self.on: set[tuple[str, str]] = set()         # (flight, battle): it has checked in there
        self.last: dict[str, Call] = {}               # battle -> its troops' last call about it
        self.menus: dict[str, tuple[str, bool]] = {}  # flight -> its menu: the battle, and whether it has checked in

    # ---------- System ----------

    def export(self) -> dict[str, Any]:
        return {}

    def restore(self, data: dict[str, Any]) -> None:
        pass

    def on_hello(self, hello: Any, new_run: bool) -> None:
        if new_run:
            self._clear()

    def advance(self, t0: float, t1: float) -> None:
        pass

    def status_lines(self) -> list[str]:
        return []

    def on_event(self, data: dict[str, Any]) -> None:
        kind = data.get("kind")
        if kind == "menu_select" and str(data.get("key") or "").startswith("troops:"):
            _, what, at = str(data["key"]).split(":", 2)
            f = next((f for f in self.flights() if data.get("group") and f.client_group == data["group"]), None)
            if f is not None and at in self.gw.objs:
                {"in": self.check_in, "out": self.check_out, "again": self.again}.get(what, self.again)(f, at)
            return
        if kind not in ("struck", "kill"):
            return
        hit = parse_dcs_name((data.get("target" if kind == "struck" else "victim") or {}).get("name"))
        by = parse_dcs_name((data.get("shooter" if kind == "struck" else "killer") or {}).get("name"))
        if hit is None or hit.prefix != PREFIX_GROUND or by is None or by.prefix != PREFIX_FLIGHT:
            return
        u, f = self.state.ground_units.get(hit.model_id), self.state.flights.get(by.model_id)
        if u is None or f is None:
            return
        if u.id not in self.struck:
            self.struck.append(u.id)
        mine = next((x for x in self.flights() if x.id == f.id), None)
        sq = self.state.squadrons.get(f.squadron_id)
        if mine is None or sq is None:
            return
        if sq.side is u.side:
            at = next((x for x in (u.battle, u.location_id) if x in self.state.battles), "")
            self._tell(mine, u.name, at, "friendly", "cease fire, cease fire! You're hitting us!", FRIENDLY_AGAIN_S)
            return
        at = u.battle or u.location_id or ""
        us = self.ours(at, sq.side) if at in self.state.battles else None
        if us is not None and (mine.id, at) in self.on:
            self._tell(mine, us.name, at, "seen", "we saw that go in. Another pass if you can, we'll take all you have.",
                       SEEN_AGAIN_S, SEEN_S)

    # ---------- who's in it ----------

    def ours(self, at: str, side: Side) -> GroundUnit | None:
        """Who talks for our side in a battle: its biggest formation there, else the garrison."""
        gw = self.gw
        here = [u for u in gw.units(side) if u.role in FRONTLINE and (u.battle == at or (u.location_id == at and not u.route))]
        return max(here, key=lambda u: (strength(u), u.id), default=None) or (gw.garrison(at) if gw.owner(at) is side else None)

    def theirs(self, at: str, side: Side) -> list[GroundUnit]:
        gw = self.gw
        them = [u for u in gw.units() if u.side is not side and u.side is not Side.NEUTRAL and strength(u)]
        return [u for u in them if u.role in FRONTLINE and (u.battle == at or (u.location_id == at and not u.route))] \
            or [u for u in them if u.role is GroundRole.GARRISON and u.location_id == at]

    def near(self, at: str) -> list[Flight]:
        """The players' flights that can hear its troops."""
        pos = self.gw.objs[at].pos
        return [f for f in self.flights() if f.pos is not None and _d(f.pos, pos) <= NEAR_M]

    def here(self, at: str) -> list[Flight]:
        """Those of them that have checked in."""
        return [f for f in self.near(at) if (f.id, at) in self.on]

    def busy(self, f: Flight) -> bool:
        """It's working with troops somewhere."""
        return any(fid == f.id for fid, _ in self.on)

    def speaker(self, at: str, f: Flight) -> str:
        us = self.ours(at, self.state.squadrons[f.squadron_id].side)
        return us.name if us is not None else ""

    # ---------- the players to them ----------

    def check_in(self, f: Flight, at: str) -> None:
        side = self.state.squadrons[f.squadron_id].side
        us, them, b = self.ours(at, side), self.theirs(at, side), self.state.battles.get(at)
        if us is None:
            return
        self.on.add((f.id, at))
        self.calls = [c for c in self.calls if (c.flight, c.kind) != (f.id, "ask")]
        town = self.gw.oname(at)
        if b is None or not them:
            text = f"good to have you. It's quiet at {town} just now."
        elif b.attacker is side:
            text = f"good to have you. We're attacking {town}. They're {self.where(us, them)}. Mind us, we're close."
        else:
            text = f"good to have you. We're holding {town} and they're coming at us: {self.where(us, them)}. Mind us, we're close."
        self._tell(f, us.name, at, "hello", text, 0.0)

    def check_out(self, f: Flight, at: str) -> None:
        if (f.id, at) in self.on:
            self.on.discard((f.id, at))
            self.calls = [c for c in self.calls if c.flight != f.id]
            self._tell(f, self.speaker(at, f), at, "bye", "copy. Thanks for the help.", 0.0)

    def again(self, f: Flight, at: str) -> None:
        last = self.last.get(at)
        if (f.id, at) not in self.on:
            self.told.pop((f.id, at, "ask"), None)       # asked again, if it's still near
            self._battles()
        elif last is None or last.kind == "hello":
            self.check_in(f, at)        # where they are now
        else:
            self._tell(f, last.who, at, "again", last.text, 0.0)

    # ---------- what's said ----------

    def _tell(self, f: Flight | None, who: str, at: str, kind: str, text: str, again_s: float = math.inf, wait_s: float = 0.0) -> None:
        """To ``f``, or to all who have checked in (None)."""
        now, fid = self.state.clock, f.id if f is not None else ""
        key = (fid, at, kind)
        if now - self.told.get(key, -math.inf) < again_s:
            return
        self.told[key] = now
        if kind in ("back", "in", "out"):       # what was waiting to be said is out of date
            self.calls = [c for c in self.calls if c.battle != at or c.kind not in ("seen", "stalled", "losing")]
        self.calls.append(Call(fid, at, who, kind, text, now + wait_s))

    def _turned(self, u: GroundUnit, at: str, how: str) -> None:
        """The ground war has a formation stop, or break (``GroundWar.on_turn``); it's still where it was."""
        here = self.here(at)
        if not here:
            return
        side = self.state.squadrons[here[0].squadron_id].side       # the players' is one side
        if u.side is side:
            if how == "broken":
                self._tell(None, u.name, at, "out", "we can't hold, we're pulling out. Cover us if you can!", QUIET_S)
            return
        us = self.ours(at, side)
        if us is None:
            return
        if how == "stalled":
            self._tell(None, us.name, at, "stalled", "they've stopped. Keep at them!", 600.0, 5.0)
        elif self.gw.owner(at) is side:
            rest = any(v is not u for v in self.theirs(at, side))
            self._tell(None, us.name, at, "back", "some of them are turning back! Keep at the rest." if rest else
                       "they're turning back! Thank you, that was what we needed.", 0.0, 5.0)
        else:
            self._tell(None, us.name, at, "in", f"they're pulling back from {self.gw.oname(at)}. Thank you!", 0.0, 5.0)

    def where(self, us: GroundUnit, them: list[GroundUnit]) -> str:
        """The enemy from our troops: "220 magnetic from us, 1.5 nm"."""
        n = sum(strength(u) for u in them)
        p = Pos(sum(u.pos.x * strength(u) for u in them) / n, sum(u.pos.y * strength(u) for u in them) / n)
        d = _d(us.pos, p) / NM
        if d < 0.3:
            return "right on top of us"
        brg = round((math.degrees(math.atan2(p.y - us.pos.y, p.x - us.pos.x)) - self.magvar) % 360 / 10) * 10 % 360
        return f"{brg or 360:03d} magnetic from us, {round(d * 2) / 2 or 0.5:g} nm"

    def _battles(self) -> None:
        """Flights that haven't checked in are asked, and those that have told how it's going for our side."""
        for at, b in self.state.battles.items():
            near = self.near(at)
            if not near:
                continue
            side = self.state.squadrons[near[0].squadron_id].side
            us, them = self.ours(at, side), self.theirs(at, side)
            if us is None or not them:
                continue
            for f in near:
                if (f.id, at) not in self.on and _d(f.pos, self.gw.objs[at].pos) <= CLOSE_M:
                    self._tell(f, us.name, at, "ask", "are you here for us? Check in if you are.")
            if not self.here(at):
                continue
            a, d = self.gw.strengths(b)
            if (a if b.attacker is side else d) < LOSING and any(u.spawn is SpawnState.SPAWNED for u in them):
                self._tell(None, us.name, at, "losing", "we're losing a lot here. Whatever you have, now!", 900.0)

    # ---------- to DCS ----------

    async def _do(self, op: str, data: dict[str, Any]) -> Any:
        try:
            return await self.call(op, data) if self.call is not None else None
        except Exception as e:  # noqa: BLE001 - it's gone, or DCS has stopped: only an extra
            log.warning("REACT %s failed: %s", op, e)
            return None

    async def tick(self) -> None:
        there = {u.dcs_group: u for u in self.state.ground_units.values() if u.spawn is SpawnState.SPAWNED and u.dcs_group}
        self.ready &= set(there)
        self.alarmed &= set(there)
        for g, u in there.items():
            if g not in self.ready and (u.role in MANEUVER or u.role is GroundRole.SUPPLY):
                self.ready.add(g)
                await self._do("set_option", {"group": g, "id": DISPERSE, "value": DISPERSE_S})
        todo, self.struck = self.struck, []
        for uid in todo:
            u = self.state.ground_units.get(uid)
            if u is not None and u.spawn is SpawnState.SPAWNED and u.dcs_group:
                await self._under_fire(u, there)
        self.on = {(f.id, at) for f in self.flights() for at in self.gw.objs if (f.id, at) in self.on and f in self.near(at)}
        if any(True for _ in self.flights()):
            self._battles()
        await self._menus()
        await self.talk()

    async def _menus(self) -> None:
        """F10 > Other > Troops, for flights sent to a battle, or checked in there: SRS isn't needed for any of it."""
        want: dict[str, tuple[str, bool]] = {}
        for f in self.flights():
            for at in sorted(self.state.battles, key=lambda at: (f.id, at) not in self.on):
                if f.id not in want and ((f.id, at) in self.on or self.sent(f, at) and f in self.near(at)):
                    want[f.id] = (at, (f.id, at) in self.on)
        for fid in [x for x in {*want, *self.menus} if want.get(x) != self.menus.get(x)]:
            f = self.state.flights.get(fid)
            if f is not None and getattr(f, "client_group", ""):
                at, on = want.get(fid, ("", False))
                asks = [("Say again", "again"), ("Checking out", "out")] if on else [("Check in", "in")]
                await self._do("menu", {"audience": f"group:{f.client_group}", "root": "Troops",
                                        "items": [{"label": label, "key": f"troops:{key}:{at}"} for label, key in asks] if at else []})
        self.menus = want

    async def _under_fire(self, u: GroundUnit, there: dict[str, GroundUnit]) -> None:
        for g, v in there.items():
            if g not in self.alarmed and v.side is u.side and v.role is not GroundRole.SAM and _d(v.pos, u.pos) <= ALARM_M:
                self.alarmed.add(g)      # not the SAM sites: when their radars go on is their own business
                await self._do("set_option", {"group": g, "id": ALARM, "value": ALARM_RED})
        now = self.state.clock
        if u.role not in (GroundRole.ARMOR, GroundRole.MECH) or now - self.smoked.get(u.id, -math.inf) < SMOKE_AGAIN_S:
            return
        self.smoked[u.id] = now
        if self.rng.random() >= SMOKE_CHANCE:
            return
        res = await self._do("query", {"what": "group", "group": u.dcs_group})
        at = [x["pos"] for x in as_list((res or {}).get("units")) if isinstance(x, dict) and isinstance(x.get("pos"), dict)]
        for p in self.rng.sample(at, min(PLUMES, len(at))):
            a = self.rng.uniform(0, 2 * math.pi)
            await self._do("smoke", {"color": "white", "pos": {"x": float(p["x"]) + SMOKE_OFF_M * math.cos(a),
                                                               "y": float(p["y"]) + SMOKE_OFF_M * math.sin(a)}})
        if at:
            log.info("REACT %s pops smoke", u.name)

    async def talk(self) -> None:
        """One call at a time in a battle, with time to hear it; the urgent ones at once."""
        now, here = self.state.clock, {f.id: f for f in self.flights()}
        self.calls = [c for c in self.calls if now - c.at < 120 and (c.flight in here if c.flight else self.here(c.battle))]
        for c in sorted(self.calls, key=lambda c: (c.kind not in URGENT, c.at)):
            if c.at > now or (c.kind not in URGENT and now - self.spoke.get(c.battle, -math.inf) < QUIET_S):
                continue
            self.calls.remove(c)
            self.spoke[c.battle] = now
            to = [here[c.flight]] if c.flight else self.here(c.battle)
            if c.battle and c.kind not in ("ask", "bye", "again", "friendly"):
                self.last[c.battle] = c
            log.info("REACT %s to %s: %s", c.who, ", ".join(f.callsign for f in to), c.text)
            if self.say is not None:
                await self.say(c.battle, c.who, c.text, to, c.kind)
