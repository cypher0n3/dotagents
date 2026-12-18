#!/usr/bin/env python3
"""Wake Section, No Idleness Within Limits, and Minimum Working Agents acceptance."""

import copy
import unittest
from pathlib import Path

from agent_fleet_test_support import agent, lib
from fleet_daemon_test_support import PENDING_TASK, DaemonCase
from test_backend_capacity_gate_wake import REGISTRY

backends = lib("backends")
policy = lib("policy")
yamlio = lib("yamlio")
REMINDER = ("Backends: do not dispatch past a limit. Count your subagents. "
            "With no spare thread, leave ready work queued; that is not idleness.")


class BackendSectionTests(unittest.TestCase):
    def test_no_idle_short_form_and_kickoff_respect_limits(self):
        self.assertIn("within backend limits", lib("wakefile").NO_IDLE)
        self.assertIn(lib("wakefile").NO_IDLE, lib("kickoff").CAPTAIN_PROCEDURE)

    def test_unused_limited_backends_and_exact_reminder(self):
        reading = backends.Reading({}, "alpha", REGISTRY, [], {})
        lines = backends.section(reading, lambda *_: b"", self.fail)
        self.assertEqual(lines[0], REMINDER)
        self.assertEqual(len(lines), 4)
        self.assertIn("agents 0 (0 working), limit 4, spare 4", lines[-1])

    def test_spare_status_over_limit_and_unknown(self):
        backend = REGISTRY[-1]
        seat = backends.SeatView("coder", "pi", "working")
        cases = [
            (backend, [seat], 4, "limit 4, spare 3"),
            (backend, [seat], 1, "limit 1, spare 0"),
            (backend, [seat], 0, "limit 0 OVER LIMIT"),
            (backend, [seat], None, "no limit"),
            ({**backend, "status": "unavailable"}, [seat], 4, "limit 4"),
            (backend, [backends.SeatView("coder", "pi", "unknown")], 4,
             "agents 1 (unknown working), limit 4, spare unknown"),
        ]
        for item, seats, limit, ending in cases:
            with self.subTest(ending=ending):
                self.assertTrue(backends.backend_line(item, None, seats, limit).endswith(ending))

    def test_no_backend_line_means_no_heading(self):
        self.assertEqual(backends.section(backends.Reading({}, "alpha", [], []), lambda *_: b"", self.fail), [])

    def test_unassigned_unknown_state_is_not_reported_as_zero_working(self):
        seats = [backends.SeatView("coder", "pi", "unknown")]
        self.assertEqual(backends.unassigned_line(seats), "  unassigned: agents 1 (unknown working)")

    def test_minimum_default_and_explicit_policy_value(self):
        self.assertEqual(policy.DEFAULT_POLICY["gates"]["min_other_agents_working"], 1)
        data = copy.deepcopy(policy.DEFAULT_POLICY)
        data["gates"]["min_other_agents_working"] = 5
        data["captains"] = [policy.new_captain("work_area", str(Path.cwd()), {})]
        self.assertEqual(policy.require_valid(data, "test")["gates"]["min_other_agents_working"], 5)


class DispatchWakeTests(DaemonCase):
    def setUp(self):
        super().setUp()
        self.policy["gates"]["min_other_agents_working"] = 2
        self.write_policy()
        (self.root / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml({"agents": {
            "captain": {"purpose": "captain", "kind": "pi"},
            "coder": {"purpose": "code", "kind": "pi", "backend": "example-cloud"}}}), encoding="utf-8")
        self.registry_file.write_text(yamlio.dump_yaml({"backends": REGISTRY}), encoding="utf-8")

    def test_each_dispatch_reason_includes_minimum_and_backends(self):
        for tasks, state, reason in (([PENDING_TASK], "idle", "work-pending"),
                                     ([], "idle", "backlog-review"),
                                     ([], "working", "hourly-duties")):
            with self.subTest(reason=reason):
                self.board(tasks)
                self.world.agents[0] = agent("w1:p1", "captain", status=state)
                self.world.advance(4000)
                self.run_ticks()
                text = self.wake_text()
                self.assertIn(reason, self.last()["reasons"])
                self.assertIn("Working agents: 0, minimum 2 while ready work remains", text)
                self.assertIn(REMINDER, text)
                self.assertIn("limit 4, spare 4", text)

    def test_minimum_survives_no_lines_and_unreadable_registry(self):
        self.world.agents = self.world.agents[:1]
        (self.root / "agents" / "fleet-config.yaml").write_text("agents: {}\n", encoding="utf-8")
        self.run_ticks()
        self.assertIn("Working agents: 0, minimum 2", self.wake_text())
        self.assertIn("spare 4", self.wake_text())
        self.registry_file.write_text("backends: []\n", encoding="utf-8")
        self.world.advance(4000)
        self.run_ticks()
        self.assertIn("Working agents: 0, minimum 2", self.wake_text())
        self.assertNotIn("Backends:", self.wake_text())
        self.registry_file.unlink()
        self.world.advance(4000)
        self.run_ticks()
        self.assertIn("Working agents: 0, minimum 2", self.wake_text())
        self.assertIn("degraded: fleet-monitor: backend registry unreadable", self.wake_text())

    def test_hang_only_wake_has_no_dispatch_section(self):
        daemon = self.live_daemon()
        daemon.tick()
        self.world.agents[0] = agent("w1:p1", "captain", status="working")
        self.world.agents[1] = agent("w1:p2", "coder", status="blocked")
        self.world.advance(600)
        daemon.tick()
        self.assertEqual(self.last()["reasons"], ["blocked:coder"])
        self.assertNotIn("Backends:", self.wake_text())
        self.assertNotIn("Working agents:", self.wake_text())


if __name__ == "__main__":
    unittest.main()
