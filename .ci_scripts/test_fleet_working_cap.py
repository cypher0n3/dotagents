#!/usr/bin/env python3
"""Working cap acceptance: gates.max_agents_working holds the low-work wake as fleet full."""

import unittest

from agent_fleet_test_support import agent
from fleet_daemon_test_support import PENDING_TASK, DaemonCase


class WorkingCapTests(DaemonCase):
    def setUp(self):
        super().setUp()
        self.policy["gates"]["min_other_agents_working"] = 3
        self.policy["stall"]["seconds"] = 100000
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.world.agents.append(agent("w1:p3", "tester", status="working"))
        self.board([PENDING_TASK])

    def tick(self, cap):
        if cap is not None:
            self.policy["gates"]["max_agents_working"] = cap
        self.write_policy()
        self.world.advance(4000)
        self.run_ticks()
        return self.last()

    def test_unset_cap_changes_nothing(self):
        entry = self.tick(None)
        self.assertIn("work-pending", entry["reasons"])
        self.assertFalse([w for w in entry.get("warnings", []) if "fleet full" in w])

    def test_below_cap_sends_the_wake(self):
        entry = self.tick(3)
        self.assertIn("work-pending", entry["reasons"])
        self.assertFalse([w for w in entry.get("warnings", []) if "fleet full" in w])
        self.assertIn("limit 3", self.wake_text())

    def test_at_cap_holds_the_wake_and_logs_count_and_limit(self):
        entry = self.tick(2)
        self.assertNotIn("work-pending", entry["reasons"])
        self.assertIn("work-pending: fleet full (2 working, limit 2)", entry["warnings"])
        self.assertNotIn("alarm", entry)

    def test_cap_held_wake_releases_without_cooldown_when_a_seat_finishes(self):
        self.tick(2)
        self.world.agents[2] = agent("w1:p3", "tester", status="idle")
        self.world.advance(1)
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "wake")
        self.assertIn("work-pending", self.last()["reasons"])

    def test_backlog_review_is_held_at_the_cap_with_no_ready_work(self):
        self.board([])
        entry = self.tick(2)
        self.assertNotIn("backlog-review", entry["reasons"])
        self.assertIn("backlog-review: fleet full (2 working, limit 2)", entry["warnings"])

    def test_no_outcome_miss_counts_while_cap_held(self):
        self.world.agents[1] = agent("w1:p2", "coder", status="idle")
        self.world.agents[2] = agent("w1:p3", "tester", status="idle")
        self.policy["gates"]["max_agents_working"] = 2
        self.write_policy()
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("captain", daemon.state["outcome_checks"])
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.world.agents[2] = agent("w1:p3", "tester", status="working")
        self.world.advance(601)
        daemon.tick()
        self.assertNotIn("captain", daemon.state["outcome_checks"])
        self.assertNotIn("MISS ", (self.state / "event_log.yaml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
