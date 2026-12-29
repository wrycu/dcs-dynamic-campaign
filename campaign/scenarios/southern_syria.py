"""The first scenario: a coalition against Syria, in the south (data/scenarios/southern_syria.toml).

The starting state comes from the scenario file on the Syria map layer (campaign/scenario_file.py):
who holds which objective, the squadrons, and the ground order of battle. The ground war
(campaign/ground_war.py) runs from the start: the coalition attacks towards Damascus, Syria holds
and counterattacks. Both sides' planners (campaign/planner.py) plan flights from it, and the air war
(campaign/air_war.py) resolves those not in DCS. On the campaign server, formations and flights
spawn around players like any others, and Status shows the front, the battles and the next flights.
Players with the client script also get the war map (campaign/warmap.py).
"""
from __future__ import annotations

import copy
import logging

from campaign import airframes, base_mission
from campaign.air_war import AirWar
from campaign.diverts import Diverts
from campaign.push import Pushes
from campaign.reactions import Reactions
from campaign.ground_war import GroundWar, sides_from
from campaign.intel import Intel
from campaign.model import CampaignState, Side
from campaign.planner import Planner
from campaign.scenario_file import build_state, load_scenario_def, scenario_path, summary
from campaign.server import Engine, Scenario, System
from campaign.victory import Start, Victory

NAME = "southern_syria"
log = logging.getLogger(__name__)


class SouthernSyria(Scenario):
    name = NAME
    theater_map = "Syria"
    home = "Khalkhalah"

    def __init__(self) -> None:
        self.sd = load_scenario_def(scenario_path(NAME))
        self.built = build_state(self.sd)
        self.theater = self.built.theater
        self.magvar = self.sd.magvar
        self.title = self.sd.title
        self.side_names = {side: v["name"] for side, v in self.sd.sides.items() if v.get("name")}
        self.start = self.sd.start
        # The starting armies and objectives, for how the war ends (item 19): taken before the
        # campaign changes the state (a new campaign plays on this one).
        self.armies = Start.of(self.built.state)

    def base_mission(self, engine: Engine) -> dict:
        center = self.theater.objectives.get(self.sd.center)
        return base_mission.params(
            engine.state, self.theater, {side: list(v.get("countries") or []) for side, v in self.sd.sides.items()},
            airdromes=base_mission.airdrome_ids(engine.airbases, self.theater_map),
            bullseye=center.pos if center else None, title=self.title,
            description=" ".join(self.sd.description.split()))

    def new_state(self, seed: str = "") -> CampaignState:
        # Each campaign its own staging areas, bases and deployments (data/scenarios/*.toml lists the options).
        return build_state(self.sd, self.theater, seed=seed).state if seed else self.built.state

    def choose_airframes(self, picks: dict[int, str]) -> None:
        before = self.sd.squadrons
        self.sd.squadrons = airframes.choose(before, picks)
        self.built = build_state(self.sd, self.theater)
        for n, q in enumerate(airframes.player_squadrons(self.sd.squadrons), 1):
            log.info("Squadron %d: %s, %d aircraft, flies %s", n, q["name"], q["aircraft"], ", ".join(q["roles"]))
        for job in airframes.missing_jobs(before, self.sd.squadrons, "blue"):
            log.warning("No squadron left for %s: the coalition won't fly any (settings, [squadrons])", job)

    def squadrons_kept(self, state: CampaignState, picks: dict[int, str]) -> list[str]:
        kept = []
        for n, q in enumerate(airframes.player_squadrons(self.sd.squadrons), 1):
            sq = state.squadrons.get(q["id"])
            if n in picks and sq is not None and airframes.find(picks[n]).type != sq.aircraft_type:
                kept.append(f"squadron {n}, {sq.name}")
        return kept

    def systems(self, engine: Engine) -> list[System]:
        def news(text: str) -> None:
            log.info("WAR %s %s", engine.clock_text(), text)
            engine.say(text, duration=10, log_it=False)
            engine.news(text)
        def air_news(text: str) -> None:   # far from players: the log only
            log.info("AIR %s %s", engine.clock_text(), text)

        # The scenario's replacement rates and full strengths, a loaded save's too (campaign/replacements.py).
        for side, v in self.sd.sides.items():
            if side in engine.state.sides:
                engine.state.sides[side].aircraft_per_day = float(v.get("replacements_per_day", 0.0))
                engine.state.sides[side].vehicles_per_day = float(v.get("vehicles_per_day", 0.0))
        for q in self.sd.squadrons:
            if q["id"] in engine.state.squadrons:
                engine.state.squadrons[q["id"]].strength = int(q["aircraft"])
        # Squadrons added to the scenario since the save began (e.g. support, backlog item 14) join
        # it, at full strength, if their side still holds their base.
        added = []
        for sid, sq in self.built.state.squadrons.items():
            os_ = engine.state.objectives.get(sq.base_id)
            if sid not in engine.state.squadrons and os_ is not None and os_.owner is sq.side:
                new = copy.deepcopy(sq)
                new.tail_prefix = ""
                engine.state.squadrons[sid] = new
                added.append(sid)
        if added:
            engine.state.number_squadrons()
            log.info("New squadrons from the scenario: %s", ", ".join(added))
        sides = sides_from(self.sd)
        postures = {s: o.air_posture() for s, o in sides.items()}
        seed = engine.state.seed or 1   # the war's dice and leanings: each campaign its own
        ground = GroundWar(engine.state, self.theater, sides, seed=seed, notify=news, call=engine.mission_call,
                           in_play=self.built.in_play,
                           convoys=bool(getattr(engine.settings.server, "supply_convoys", True)))
        air = AirWar(engine.state, self.theater, postures, seed=seed, notify=air_news)
        engine.air_bubble.on_waypoint = air.on_waypoint
        air.wrecked = lambda sq, a: engine.session.wrecks.struck(sq, a) if engine.session is not None else None
        engine.air.on_passed = air.on_dcs_waypoint   # a RECON flight in DCS over its target (item 28)
        air.intel = Intel(engine.state, self.theater, report=engine.intel_report)
        victory = Victory(engine.state, self.theater, self.sd.victory, start=self.armies,
                          side_names=self.side_names, on_end=engine.war_over)
        # Victory last: it looks at the war after this step of it.
        planner = Planner(engine.state, self.theater, postures, ground, air, seed=seed)
        self.basing = planner.basing
        self.basing.notify = news

        async def stock(sq) -> None:   # ramp starts take their aircraft from the warehouse
            try:
                await engine.mission_call("warehouse_set", {"airbase": engine.dcs_airbase(sq.base_id),
                                                            "aircraft": {sq.aircraft_type: sq.on_base()}})
            except Exception as e:  # noqa: BLE001 - no mission now: the next one's stocked as it starts
                log.info("%s's new base not stocked: %s", sq.name, e)
        self.basing.moved = lambda sq: engine.background(stock(sq))
        return [ground, air, air.intel, planner, Diverts(engine.state, planner, ground, air),
                Pushes(engine.state, planner.base_pos),
                Reactions(engine.state, ground, engine.mission_call, magvar=self.magvar, seed=seed), victory]

    async def setup(self, engine: Engine) -> None:
        for line in summary(self.sd, self.built).splitlines():
            log.info(line)

    async def on_mission(self, engine: Engine, new_run: bool) -> None:
        self.basing.learn(engine.airbases)
        if not new_run:
            return
        # Ramp starts take their aircraft from the airbase warehouse (P2): stock each squadron's base.
        stock: dict[str, dict[str, int]] = {}
        for sq in engine.state.squadrons.values():
            ab = engine.dcs_airbase(sq.base_id)
            if ab in engine.airbases:
                stock.setdefault(ab, {})[sq.aircraft_type] = sq.aircraft_ready
        for ab, aircraft in stock.items():
            await engine.mission_call("warehouse_set", {"airbase": ab, "aircraft": aircraft})
        st = engine.state
        held = {s: sum(1 for o in st.objectives.values() if o.owner is s) for s in (Side.BLUE, Side.RED)}
        engine.say(f"Campaign: {self.sd.title}. Coalition holds {held[Side.BLUE]} objectives, Syria "
                   f"{held[Side.RED]}. F10 > Other > Campaign > Status for the order of battle.", duration=20)


def make() -> Scenario:
    return SouthernSyria()
