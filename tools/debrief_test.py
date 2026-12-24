"""Test aid: the debrief (backlog item 16) without flying a sortie.

    python3 -m tools.debrief_test [--jet A-10C_2|F-16C_50|FA-18C_hornet|F-15ESE]

As tools/damage_test.py: a server on a war of its own (build/saves/debrief_test.json), so stop the usual one
first and have any mission running in DCS as the host. It needs the client script, version 40 or later. Pick
blue: you're put in a jet in the air near King Abdullah II, on a BAI against an enemy formation you needn't
attack. Leave the jet (or eject, or land): the debrief window opens. Choose an answer and file it. The log
(build/debrief_test.log) has it on its DEBRIEF lines. F10 > Other > Debrief test puts you in another jet.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from campaign.bubble import strength
from campaign.ground_war import MANEUVER
from campaign.model import Package, Side, Waypoint
from tools.damage_test import FT, START_FT, DamageTest, dist, serve

SAVE = Path("build/saves/debrief_test.json")


class DebriefTest(DamageTest):
    TITLE, MENU = "Debrief test", [("bt_next", "Another jet (a new mission)")]

    def steps(self) -> dict[str, Any]:
        return {"bt_next": self.next}

    async def new_flight(self) -> None:
        """Theirs has a target, as the planner's flights do: the nearest enemy formation."""
        await super().new_flight()
        f = self.flight
        if f is None or f.package_id:
            return
        u = min((u for u in self.st.ground_units.values() if u.side is Side.RED and u.role in MANEUVER and strength(u) > 0),
                key=lambda u: dist(u.pos, self.base.pos))
        f.mission, f.package_id = "BAI", f"pkg_{f.id}"
        self.st.packages[f.package_id] = Package(f.package_id, Side.BLUE, u.id, self.st.clock, [f.id])
        f.waypoints.insert(0, Waypoint(u.pos, START_FT * FT, action="CAS"))


def main() -> None:
    serve(__doc__.split("\n\n")[0], SAVE, "build/debrief_test.log", test=DebriefTest)


if __name__ == "__main__":
    main()
