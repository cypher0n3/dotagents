"""Fleet Budget: Seat Start honors standing holds and allowed models, with the operator's override."""

import io
from types import SimpleNamespace
import unittest

from agent_fleet_test_support import lib
from fleet_budget_test_support import NOW, WatchCase, yamlio

budget_start = lib("budget_start")
fleet_agents = lib("fleet_agents")
errors = lib("errors")


class SeatStartTests(WatchCase):
    def setUp(self):
        super().setUp()
        self.entry = {"purpose": "builds", "kind": "codex", "model": "big", "effort": "high"}
        self.err = io.StringIO()

    def check(self, override=False, pane=None, name="worker"):
        env = {**self.env, **({"HERDR_PANE_ID": pane} if pane else {})}
        agents_io = fleet_agents.Io(env, self.home, self.home, NOW.timestamp, io.StringIO(), self.err)
        args = SimpleNamespace(name=name, dry_run=False, budget_override=override)
        api = SimpleNamespace(loaded=lambda _io: (None, None, {"agents": {name: self.entry}}),
                              entries=lambda doc: doc["agents"], find=lambda entries, wanted: wanted)
        budget_start.check(agents_io, args, "alpha", api)

    def test_a_standing_hold_refuses_the_start(self):
        code, out, err = self.command("add", "hold", "pro")
        self.assertEqual(code, 0, err)
        record = yamlio.yaml_lite.loads(out)
        self.assertNotIn("until", record)
        with self.assertRaises(errors.FleetError) as raised:
            self.check()
        self.assertIn(record["id"], str(raised.exception))
        self.assertIn("standing", str(raised.exception))
        self.check(name="coord")
        self.assertEqual(self.command("end", "pro", "hold")[0], 0)
        self.check()

    def test_a_hold_scoped_to_another_model_lets_the_seat_start(self):
        self.assertEqual(self.command("add", "hold", "pro", "--model", "small")[0], 0)
        self.check()

    def test_a_disallowed_effort_refuses_the_start(self):
        self.change_policy(lambda data: data["budget"]["pools"][0].update(
            allowed_models=[{"model": "big", "efforts": ["low"]}, {"model": "small"}]))
        with self.assertRaises(errors.FleetError) as raised:
            self.check()
        self.assertIn("effort high", str(raised.exception))
        self.entry["effort"] = "low"
        self.check()
        self.entry.update(model="small", effort="max")
        self.check()
        del self.entry["model"]
        with self.assertRaises(errors.FleetError):
            self.check()

    def test_the_operator_override_warns_and_is_logged(self):
        self.assertEqual(self.command("add", "hold", "pro")[0], 0)
        self.check(override=True)
        self.assertIn("Warning:", self.err.getvalue())
        self.assertTrue(any(" BUDGET-OVERRIDE alpha worker pro hold " in line for line in self.events()))
        with self.assertRaises(errors.FleetError) as raised:
            self.check(override=True, pane="w1:p1")
        self.assertIn("--budget-override", str(raised.exception))

    def test_a_fleet_with_no_quartermaster_checks_nothing(self):
        self.change_policy(lambda data: data.pop("quartermaster"))
        keys = ("quartermaster", "quartermaster_inbox")
        self.change_policy(lambda data: [data["captains"][0].pop(key) for key in keys])
        self.check()


if __name__ == "__main__":
    unittest.main()
