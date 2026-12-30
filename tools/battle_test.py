"""Test aid: a battle that reacts to you, and the flak at the front (backlog items 68 and 8), without waiting for a war to have one.

    uv run python -m tools.battle_test [--jet A-10C_2|F-16C_50|FA-18C_hornet|F-15ESE]

As tools/divert_test.py: a server on a war of its own (build/saves/battle_test.json; your campaign's isn't touched), so
stop the usual one first and have any mission running in DCS as the host. Pick blue: you're put in a jet in the air,
10 nm from a town of ours at the front. Then F10 > Other > Battle test, in this order:

    Our troops are attacked    a tank battalion of theirs comes at the town, with one of ours in it: check in with the troops
    Hit the attackers          blows up a few of them, as if you had: smoke, scattering, and the attack stops
    Break the attack           blows up more: what's left turns round
    What's at the front        the flak and missiles in the nearest town of theirs: fly there, low if you dare

With SRS on (``srs`` in config/campaign.toml), the troops talk on the battle's own
frequency too: the last channel (TROOPS), also in their text and on the kneeboard's COMMS page. Tune it before you get there.
Or attack them yourself instead of the second and third. What the campaign made of it is said on screen and in the log
(DAMAGE-TEST): OK or FAILED.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from campaign.bubble import strength
from campaign.front_ad import MANPADS
from campaign.ground_war import STANDOFF_M
from campaign.model import Battle, FlightState, GroundOrder, GroundUnit, Pos, Side, SpawnState
from campaign.protocol import PREFIX_GROUND, as_list, unit_name
from campaign.seats import seat_name
from campaign.templates import TEMPLATES
from tools.damage_test import FT, NM, DamageTest, dist, off, serve, toward

SAVE = Path("build/saves/battle_test.json")
START_FT, START_NM = 10_000, 10
HIT, BREAK = 3, 6              # vehicles blown up: stops an 18 vehicle battalion, then breaks it


class BattleTest(DamageTest):
    TITLE = "Battle test"
    MENU = [("bt_attack", "Our troops are attacked"), ("bt_hit", "Hit the attackers"), ("bt_break", "Break the attack"),
            ("bt_front", "What's at the front")]
    red: GroundUnit | None = None

    def steps(self) -> dict[str, Any]:
        return {"bt_attack": self.attack, "bt_hit": self.hit, "bt_break": self.rout, "bt_front": self.front}

    @property
    def gw(self) -> Any:
        return self.e.diverts.gw

    def link(self) -> tuple[str, str]:
        """Our town at the front nearest the jets' base, and theirs next to it."""
        ways = [(a, b) if self.gw.owner(a) is Side.BLUE else (b, a) for a, b in self.gw.front_links()]
        ways = [(a, b) for a, b in ways if self.gw.g.length(a, b) > 2 * STANDOFF_M and self.gw.garrison(a) is not None
                and self.gw.garrison(b) is not None]
        return min(ways, key=lambda w: (dist(self.objs[w[0]].pos, self.base.pos), w))

    def start(self) -> tuple[Pos, float, float]:
        town = self.objs[self.link()[0]].pos
        way = toward(self.base.pos, town)
        return off(town, way + math.pi, START_NM * NM), START_FT * FT, way % (2 * math.pi)

    async def new_flight(self) -> None:
        await super().new_flight()
        if self.flight is not None:
            self.flight.target_id = self.link()[0]      # sent there: the troops' texts, and their frequency as a preset

    def route(self) -> list[Pos]:
        return [self.objs[self.link()[0]].pos]

    def add(self, name: str, side: Side, template: str, pos: Pos, at: str | None) -> GroundUnit:
        t = TEMPLATES[template]
        self.n += 1
        u = GroundUnit(f"battle_test_{self.serial + self.n}", side, name, t.role, dict(t.composition), pos, at, GroundOrder.DEFEND,
                       full=sum(t.composition.values()), full_composition=dict(t.composition))
        self.st.ground_units[u.id] = u
        return u

    async def attack(self) -> None:
        f = self.flight
        if f is None or f.spawn is not SpawnState.SPAWNED:
            return self.say("get into your jet first", ok=False)
        f.state = FlightState.ENROUTE      # an air start has no take-off
        if self.red is not None and strength(self.red) and self.red.battle:
            return self.say("it's going on already: over to you", ok=False)
        ours, theirs = self.link()
        length = self.gw.g.length(theirs, ours)
        at = self.gw.g.point_along(theirs, ours, length - STANDOFF_M)
        blue = self.add("Test Battalion", Side.BLUE, "blue_mech_bn", self.objs[ours].pos, ours)
        red = self.red = self.add("Test attackers", Side.RED, "red_mech_bn", at, None)
        red.leg_from, red.leg_m, red.battle, red.order = theirs, length - STANDOFF_M, ours, GroundOrder.ATTACK
        blue.battle = ours
        b = self.st.battles.setdefault(ours, Battle(ours, Side.RED, self.st.clock))
        b.origin[red.id] = theirs
        self.say(f"a battalion of theirs attacks {self.objs[ours].name}, from {self.objs[theirs].name}. Check in with our troops: F10 > Other > Troops"
                 + (f", or say \"on station\" on {mhz:.3f}, your last channel" if (mhz := self.st.sides[Side.BLUE].battle_freqs.get(ours)) and self.e.radio.on else ""))
        there = await self.until(lambda: red.spawn is SpawnState.SPAWNED and blue.spawn is SpawnState.SPAWNED, 120)
        self.say("both battalions are in DCS" if there else "they didn't come into DCS: are you near enough?", there)
        told = self.e.reactions.told
        said = await self.until(lambda: (f.id, ours, "hello") in told, 900)
        self.say("the troops have answered: a text with where the enemy is" if said else "you never checked in with the troops", said)

    async def shoot(self, n: int) -> int:
        """Blows up ``n`` of the attackers, told to the campaign as this flight's hits."""
        red, f = self.red, self.flight
        res = await self.call("query", {"what": "group", "group": red.dcs_group})
        at = [Pos(x["pos"]["x"], x["pos"]["y"]) for x in as_list(res.get("units")) if isinstance(x, dict) and isinstance(x.get("pos"), dict)]
        self.e.reactions.on_event(self.e.air.campaign_names({
            "kind": "struck", "target": {"name": unit_name(PREFIX_GROUND, red.id, 1)}, "shooter": {"name": seat_name(f, 1)}}))
        before = strength(red)
        await self.blast(at[:n], 500, smoke=False)
        await self.until(lambda: strength(red) <= before - n, 15)
        return before - strength(red)

    def fighting(self) -> bool:
        if self.red is None or self.red.spawn is not SpawnState.SPAWNED or not self.red.battle:
            self.say("start the attack first, and wait till it's in DCS (or it has turned back already)", ok=False)
            return False
        return True

    async def hit(self) -> None:
        if not self.fighting():
            return
        red = self.red
        n = await self.shoot(HIT)
        self.say(f"{n} of them gone. Look for white smoke, the rest scattering, and a text")
        ok = await self.until(lambda: red.id in self.gw.halted or not red.battle, 30)
        self.say("the attack has stopped (10 minutes)" if red.id in self.gw.halted else "the attack turned back at once" if ok
                 else "the attack goes on", ok)

    async def rout(self) -> None:
        if not self.fighting():
            return
        red = self.red
        n = 0
        while n < 2 * BREAK and red.battle and strength(red):
            got = await self.shoot(BREAK)
            n += got
            if not got or await self.until(lambda: not red.battle, 10):
                break
        ok = red.order is GroundOrder.RETREAT and strength(red) > 0
        self.say(f"{n} more gone. The {strength(red)} left turn round: look for them driving back the way they came, and a text" if ok
                 else "they don't turn back", ok)

    async def front(self) -> None:
        f = self.flight
        if f is not None and f.spawn is SpawnState.SPAWNED:
            f.state = FlightState.ENROUTE
        oid = self.link()[1]
        g = self.gw.garrison(oid)
        if g is None:
            return self.say(f"nobody left in {self.objs[oid].name}", ok=False)
        missiles = MANPADS[Side.RED]
        if missiles not in g.composition and g.spawn is SpawnState.AGGREGATED:   # a third of the places have none
            g.composition[missiles], g.kit[missiles], g.sited, g.spots = 2, 2, False, []
            g.full += 2
        guns = sum(n for t, n in g.kit.items() if t != missiles)
        self.say(f"{self.objs[oid].name}: {guns} light guns and {g.composition.get(missiles, 0)} missile teams at its edge, besides its own. Flares ready")
        if not await self.until(lambda: g.spawn is SpawnState.SPAWNED, 600):
            return self.say("you never came within 8 nm of it", ok=False)
        seen = await self.until(lambda: oid in self.gw.front_ad.reported, 600)
        self.say("a missile was fired at you, and it's in the news" if seen else "no missile fired (were you below 10,000 ft and within 2 nm?)", seen)


def main() -> None:
    serve(__doc__ or "", SAVE, "build/battle_test.log", test=BattleTest)


if __name__ == "__main__":
    main()
