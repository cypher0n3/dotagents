#!/usr/bin/env python3
"""Full Fleets acceptance, including the standing operator ruling for both low-work reasons."""

import copy
import unittest
from unittest import mock

from agent_fleet_test_support import agent, lib
from fleet_daemon_test_support import PENDING_TASK, DaemonCase

backends = lib("backends")
yamlio = lib("yamlio")

REGISTRY = {"backends": [{"name": "cloud", "type": "cloud", "lanes": 2, "status": "available",
                          "lane_limits": [{"holder": "alpha", "lanes": 1, "ruling": "log:1"}]}]}


class FullFleetTests(DaemonCase):
    def test_fullness_wake_and_outcome_share_one_registry_read(self):
        daemon = self.live_daemon()
        with mock.patch.object(backends, "load_registry", wraps=backends.load_registry) as read:
            daemon.tick()
        self.assertEqual(read.call_count, 1)

    def setUp(self):
        super().setUp()
        self.registry = copy.deepcopy(REGISTRY)
        self.entries = {"captain": {"purpose": "captain", "kind": "pi"},
                        "coder": {"purpose": "code", "kind": "pi", "backend": "cloud"}}
        self.policy["gates"]["min_other_agents_working"] = 2
        self.policy["stall"]["seconds"] = 100000
        self.write_policy()
        self.write_capacity()
        self.world.agents[1] = agent("w1:p2", "coder", status="working")

    def write_capacity(self):
        (self.root / "agents" / "fleet-config.yaml").write_text(
            yamlio.dump_yaml({"agents": self.entries}), encoding="utf-8")
        self.registry_file.write_text(yamlio.dump_yaml(self.registry), encoding="utf-8")

    def test_each_held_reason_releases_first_tick_without_cooldown_and_backlog_once(self):
        for tasks, reason in (([PENDING_TASK], "work-pending"), ([], "backlog-review")):
            with self.subTest(reason=reason):
                self.board(tasks)
                self.world.agents[1] = agent("w1:p2", "coder", status="working")
                daemon = self.live_daemon()
                self.world.advance(4000)
                daemon.tick()
                self.assertEqual(self.last()["reasons"], ["hourly-duties"])
                self.assertIn(f"{reason}: fleet full", self.last()["warnings"])
                self.assertNotIn("alarm", self.last())
                self.assertNotIn("captain", daemon.state["outcome_checks"])
                if not tasks:
                    self.assertIn("Backlog review:", self.wake_text())
                    self.assertIn("Board: no ready work", self.wake_text())
                self.world.advance(1)
                self.world.agents[1] = agent("w1:p2", "coder", status="idle")
                daemon.tick()
                self.assertEqual(self.last()["decision"], "wake")
                self.assertIn(reason, self.last()["reasons"])
                self.assertIn("captain", daemon.state["outcome_checks"])
                if not tasks:
                    self.world.advance(301)
                    daemon.tick()
                    self.assertNotIn("backlog-review", self.last().get("reasons", []))

    def test_fullness_must_be_shown_for_every_usable_backend(self):
        self.policy["no_idle"] = {"outcome_window_minutes": 100000}
        self.write_policy()
        cases = ("unassigned", "unlimited", "unreadable registry", "unknown backend", "unknown state",
                 "unreadable entries", "spare unused backend", "unassigned offline worker", "invalid limit")
        for case in cases:
            with self.subTest(case=case):
                self.entries = {"coder": {"purpose": "code", "kind": "pi", "backend": "cloud"}}
                self.registry = copy.deepcopy(REGISTRY)
                self.world.agents[1] = agent("w1:p2", "coder", status="working")
                if case == "unassigned":
                    self.entries["coder"].pop("backend")
                elif case == "unlimited":
                    self.registry["backends"][0].pop("lane_limits")
                elif case == "unknown backend":
                    self.entries["coder"]["backend"] = "missing"
                elif case == "unknown state":
                    self.world.agents[1] = agent("w1:p2", "coder", status="unknown")
                elif case == "spare unused backend":
                    self.registry["backends"].append({**REGISTRY["backends"][0], "name": "spare"})
                elif case == "unassigned offline worker":
                    self.entries["tester"] = {"purpose": "test", "kind": "pi"}
                elif case == "invalid limit":
                    self.registry["backends"][0]["lane_limits"][0]["lanes"] = "bad"
                self.write_capacity()
                if case == "unreadable registry":
                    self.registry_file.write_text("backends: [\n", encoding="utf-8")
                elif case == "unreadable entries":
                    (self.root / "agents" / "fleet-config.yaml").write_text("agents: [\n", encoding="utf-8")
                self.world.advance(4000)
                self.run_ticks()
                self.assertIn("work-pending", self.last()["reasons"])
                self.assertNotIn("work-pending: fleet full", self.last().get("warnings", []))
                if case == "unreadable entries":
                    self.assertIn("agents unknown (unknown working), limit 1, spare unknown", self.wake_text())

    def test_unavailable_backend_and_zero_limit_are_full_even_with_no_live_worker(self):
        self.world.agents = self.world.agents[:1]
        for status, limit in (("away", 1), ("available", 0)):
            with self.subTest(status=status):
                self.registry["backends"][0]["status"] = status
                self.registry["backends"][0]["lane_limits"][0]["lanes"] = limit
                self.write_capacity()
                self.world.advance(4000)
                self.run_ticks()
                self.assertNotIn("work-pending", self.last()["reasons"])
                self.assertIn("work-pending: fleet full", self.last()["warnings"])

    def test_no_entries_and_no_limits_is_not_proof_of_fullness(self):
        self.entries = {}
        self.registry = {"backends": []}
        self.world.agents = self.world.agents[:1]
        self.write_capacity()
        self.run_ticks()
        self.assertIn("work-pending", self.last()["reasons"])

    def test_hang_reason_and_hourly_duties_still_fire_when_full(self):
        self.world.agents.append(agent("w1:p3", "tester", status="blocked"))
        self.entries["tester"] = {"purpose": "test", "kind": "pi", "backend": "cloud"}
        self.write_capacity()
        self.run_ticks()
        self.assertEqual(self.last()["reasons"], ["blocked:tester", "hourly-duties"])

    def test_full_fleet_clears_an_open_outcome_without_a_miss(self):
        self.world.agents[1] = agent("w1:p2", "coder", status="idle")
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("captain", daemon.state["outcome_checks"])
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.world.advance(601)
        daemon.tick()
        self.assertNotIn("captain", daemon.state["outcome_checks"])
        self.assertNotIn("MISS ", (self.state / "event_log.yaml").read_text(encoding="utf-8"))

    def test_backlog_state_reenters_after_a_delivered_review_then_a_full_period(self):
        self.board([])
        self.world.agents[1] = agent("w1:p2", "coder", status="idle")
        daemon = self.live_daemon()
        daemon.tick()
        self.assertIn("backlog-review", self.last()["reasons"])
        self.world.agents[1] = agent("w1:p2", "coder", status="working")
        self.world.advance(1)
        daemon.tick()
        self.assertIn("backlog-review: fleet full", self.last()["warnings"])
        self.world.agents[1] = agent("w1:p2", "coder", status="idle")
        self.world.advance(1)
        daemon.tick()
        self.assertEqual(self.last()["reasons"], ["backlog-review"])

    def test_busy_captain_receives_held_backlog_when_idle_and_capacity_returns(self):
        self.board([])
        self.world.agents[0] = agent("w1:p1", "captain", status="working")
        daemon = self.live_daemon()
        daemon.tick()
        self.assertEqual(self.last()["reasons"], ["hourly-duties"])
        self.world.agents[0] = agent("w1:p1", "captain", status="idle")
        self.world.agents[1] = agent("w1:p2", "coder", status="idle")
        self.world.advance(1)
        daemon.tick()
        self.assertEqual(self.last()["reasons"], ["backlog-review"])


if __name__ == "__main__":
    unittest.main()
