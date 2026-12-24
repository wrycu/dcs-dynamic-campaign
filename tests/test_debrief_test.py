"""The debrief test tool (tools/debrief_test.py): its flight ends in a debrief with a target."""
import unittest

from tools.damage_test import make
from tools.debrief_test import DebriefTest


class DebriefTestTests(unittest.IsolatedAsyncioTestCase):
    async def test_leaving_the_jet_asks_for_a_debrief(self):
        async def mission(op, data, timeout=None):
            return {}

        async def hooks(op, data):
            return {"list": [{"id": 1, "ucid": "u1", "name": "Tim", "side": 2}]} if op == "players" else {}
        t = make("A-10C_2", None, test=DebriefTest, mission_call=mission, hooks_call=hooks)
        await t.new_flight()
        f, t.up = t.flight, True
        f.client_group = f"{f.callsign} {f.mission}"
        unit = {"name": f"{f.callsign}-1", "group": f.client_group, "player": "Tim"}
        t.e.on_event({"kind": "birth", "unit": unit})
        self.assertIsNone(t.e.debriefs.form("u1"))
        t.e.on_event({"kind": "player_leave_unit", "unit": unit})
        form = t.e.debriefs.form("u1")
        self.assertEqual((form["id"], len(form["targets"])), (f.id, 1))
        ok, _ = t.e.debriefs.file("u1", {"id": f.id, "marks": [{"state": "destroyed"}]})
        target = t.st.packages[f.package_id].target_id
        self.assertTrue(ok)
        self.assertEqual(t.e.warmap.intel.believed(f_side(t), target)["vehicles"], 0)


def f_side(t):
    return t.squadron.side


if __name__ == "__main__":
    unittest.main()
