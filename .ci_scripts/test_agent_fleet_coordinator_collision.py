"""Separate-workspace quartermaster name collisions must fail before any duty or outcome decision (R-PEER-012)."""

import copy

from agent_fleet_test_support import agent, lib
from test_agent_fleet_noidle import QuartermasterCase

quartermaster_tick = lib("quartermaster_tick")
noidle_quartermaster = lib("noidle_quartermaster")
errors = lib("errors")


class QuartermasterCollisionTests(QuartermasterCase):
    def colliding_seats(self, reverse=False):
        """Keep the captain and workers in w1, with colliding quartermasters in w0."""
        collisions = [agent("w0:p2", "COORD", status="blocked"), agent("w0:p1", "coord", status="idle")]
        self.world.agents = [row for row in self.world.agents if not row["pane_id"].startswith("w0:")]
        self.world.agents += list(reversed(collisions)) if reverse else collisions
        self.world.tails["w0:p2"] = "blocked"

    def test_daemon_reports_both_spellings_in_either_order_without_duty_or_outcome_changes(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                self.colliding_seats(reverse)
                code, err = self.run_ticks()
                self.assertEqual(code, 0, err)
                entry = self.last("coord")
                self.assertEqual(entry["decision"], "error", entry)
                self.assertIn("COORD", entry["skip_reason"])
                self.assertIn("coord", entry["skip_reason"])
                self.assertFalse([call for call in self.world.prompts() if call[3].casefold() == "coord"])
                self.assertFalse(self.events("coord"))
                state = lib("yamlio").load_mapping(self.state / "state.yaml")
                self.assertFalse(state.get("outcome_checks", {}).get("coord"))
                self.assertFalse(state.get("quartermaster", {}).get("duties"))

    def test_ambiguous_duty_delivery_is_refused(self):
        self.colliding_seats()
        daemon = self.live_daemon()
        ctx = daemon._context(self.world.agents, {})
        with self.assertRaisesRegex(errors.FleetError, "COORD.*coord"):
            quartermaster_tick._wake(ctx, {}, self.policy["schedule"]["duties"], [], [])
        self.assertFalse(self.world.prompts())

    def test_ambiguous_violation_retry_preserves_the_open_check(self):
        self.colliding_seats()
        daemon = self.live_daemon()
        ctx = daemon._context(self.world.agents, {})
        ctx.outcome_checks["coord"] = {"violation": True, "ids": ["duty-1"]}
        before = copy.deepcopy(ctx.outcome_checks)
        with self.assertRaisesRegex(errors.FleetError, "COORD.*coord"):
            noidle_quartermaster.retry_violation(ctx, {})
        self.assertEqual(ctx.outcome_checks, before)
        self.assertFalse(self.world.prompts())
