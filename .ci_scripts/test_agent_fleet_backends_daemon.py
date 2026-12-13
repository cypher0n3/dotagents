#!/usr/bin/env python3
"""Tests for the backend section the leader-wake daemon writes into review wakes (No-Idle Protocol)."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import agent, lib
from test_agent_fleet_daemon import DaemonCase

yamlio = lib("yamlio")

REGISTRY = {"backends": [{"name": "gpu-a", "endpoint": "http://gpu-server-a.example:8080", "models": ["m1"],
                          "lanes": 2, "status": "available",
                          "lane_limits": [{"holder": "alpha", "lanes": 1, "ruling": "example-log:1"}]}]}


class BackendWakeTests(DaemonCase):
    def setUp(self) -> None:
        super().setUp()
        self.board([])
        self.policy["prompting"]["cooldown_seconds"] = 0
        self.policy["seats"] = {"local": [{"backend": "gpu-a", "name_pattern": "coder*"}]}
        self.write_policy()

    def write_registry(self) -> None:
        (self.config / "backends.yaml").write_text(yamlio.dump_yaml(REGISTRY), encoding="utf-8")

    def wake_text(self) -> str:
        return self.wake_files()[-1].read_text(encoding="utf-8")

    def test_review_wake_carries_one_line_per_backend(self) -> None:
        self.write_registry()
        self.run_ticks()
        self.assertIn("backlog-review", self.last()["reasons"])
        text = self.wake_text()
        self.assertIn("Backends:\n  gpu-a: status available, load unknown, seats 1 (0 working), limit 1\n", text)
        self.assertNotIn("gpu-server-a", text)

    def test_over_limit_is_marked_and_the_wake_still_goes_out(self) -> None:
        self.write_registry()
        self.world.agents += [agent("w1:p3", "coder2", status="working"),
                              agent("w1:p4", "coder3", status="working")]
        self.world.tails.update({"w1:p3": "a\n", "w1:p4": "b\n"})
        self.policy["gates"]["running_review_max_agents"] = 5
        self.write_policy()
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "wake")
        self.assertIn("seats 3 (2 working), limit 1 OVER LIMIT", self.wake_text())

    def test_unreadable_registry_is_a_degraded_warning(self) -> None:
        self.run_ticks()
        text = self.wake_text()
        self.assertNotIn("Backends:", text)
        self.assertIn("degraded: leader-wake: backend registry unreadable", text)
        events = (self.state / "event_log.yaml").read_text(encoding="utf-8")
        self.assertIn("DEGRADED leader-wake: backend registry unreadable", events)
        self.write_registry()
        self.world.advance(30000)
        self.run_ticks()
        self.assertIn("RECOVERED leader-wake: backend registry unreadable",
                      (self.state / "event_log.yaml").read_text(encoding="utf-8"))

    def test_no_section_without_local_seats(self) -> None:
        del self.policy["seats"]
        self.write_policy()
        self.run_ticks()
        self.assertNotIn("Backends:", self.wake_text())
        self.assertNotIn("backend registry", self.wake_text())


if __name__ == "__main__":
    unittest.main()
