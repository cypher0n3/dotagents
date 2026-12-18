#!/usr/bin/env python3
"""Tests for the backend section the fleet-monitor daemon writes into review wakes (No-Idle Protocol)."""

from __future__ import annotations

import inspect
import unittest
from unittest import mock

from agent_fleet_test_support import agent, lib
from fleet_daemon_test_support import DaemonCase

yamlio = lib("yamlio")

REGISTRY = {"backends": [{"name": "gpu-a", "type": "local", "endpoint": "http://gpu-server-a.example:8080",
                          "models": ["m1"], "lanes": 2, "status": "available",
                          "lane_limits": [{"holder": "alpha", "lanes": 1, "ruling": "example-log:1"}]}]}


def _entry(backend: str | None = None) -> dict:
    item = {"purpose": "writes code", "kind": "pi"}
    if backend:
        item["backend"] = backend
    return item


class BackendWakeTests(DaemonCase):
    def setUp(self) -> None:
        super().setUp()
        self.registry_file.unlink()
        self.board([])
        self.policy["prompting"]["cooldown_seconds"] = 0
        self.write_policy()
        self.write_entries({"coder": _entry("gpu-a")})

    def write_entries(self, agents: dict) -> None:
        (self.root / "agents" / "fleet-config.yaml").write_text(yamlio.dump_yaml({"agents": agents}),
                                                                encoding="utf-8")

    def write_registry(self) -> None:
        self.registry_file.write_text(yamlio.dump_yaml(REGISTRY), encoding="utf-8")

    def wake_text(self) -> str:
        return super().wake_text()

    def test_a_tick_reads_each_fleet_config_once_for_its_own_decisions(self) -> None:
        self.write_registry()
        fleet_config = lib("daemon").fleet_config
        real = fleet_config.load
        callers: list[str] = []

        def load(*args, **kwargs):
            names = (frame.frame.f_globals.get("__name__", "") for frame in inspect.stack())
            callers.append(next(name for name in names if name.startswith("agent_fleet_lib.")))
            return real(*args, **kwargs)

        with mock.patch.object(fleet_config, "load", side_effect=load):
            self.run_ticks()
        self.assertIn("backlog-review", self.last()["reasons"])
        # The decision log's own path lookup (workroot, through sender) is outside the tick's decisions.
        self.assertEqual([name for name in callers if name != "agent_fleet_lib.workroot"], ["agent_fleet_lib.daemon"])

    def test_review_wake_carries_one_line_per_backend(self) -> None:
        self.write_registry()
        self.run_ticks()
        self.assertIn("backlog-review", self.last()["reasons"])
        text = self.wake_text()
        self.assertIn("  gpu-a: status available, load unknown, agents 1 (0 working), limit 1, spare 1\n", text)
        self.assertNotIn("gpu-server-a", text)

    def test_over_limit_is_marked_and_the_wake_still_goes_out(self) -> None:
        self.write_registry()
        self.write_entries({"coder": _entry("gpu-a"), "coder2": _entry("gpu-a"), "coder3": _entry("gpu-a")})
        self.world.agents += [agent("w1:p3", "coder2", status="working"),
                              agent("w1:p4", "coder3", status="working")]
        self.world.tails.update({"w1:p3": "a\n", "w1:p4": "b\n"})
        self.policy["gates"]["running_review_max_agents"] = 5
        self.write_policy()
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "wake")
        self.assertIn("agents 3 (2 working), limit 1 OVER LIMIT", self.wake_text())

    def test_unreadable_registry_is_a_degraded_warning(self) -> None:
        self.run_ticks()
        text = self.wake_text()
        self.assertNotIn("Backends:", text)
        self.assertIn("degraded: fleet-monitor: backend registry unreadable", text)
        events = (self.state / "event_log.yaml").read_text(encoding="utf-8")
        self.assertIn("DEGRADED fleet-monitor: backend registry unreadable", events)
        self.write_registry()
        self.world.advance(30000)
        self.run_ticks()
        self.assertIn("RECOVERED fleet-monitor: backend registry unreadable",
                      (self.state / "event_log.yaml").read_text(encoding="utf-8"))

    def test_unassigned_section_without_a_backend_on_the_entry(self) -> None:
        self.write_entries({"coder": _entry()})
        self.write_registry()
        self.run_ticks()
        self.assertIn("  unassigned: agents 1 (0 working)\n", self.wake_text())
        self.assertNotIn("backend registry", self.wake_text())

    def test_missing_file_names_the_error_and_counts_cloud(self) -> None:
        (self.root / "agents" / "fleet-config.yaml").unlink()
        self.run_ticks()
        text = self.wake_text()
        self.assertIn("no fleet-config.yaml", text)
        self.assertNotIn("Backends:", text)
        self.assertIn("degraded: fleet-monitor: backend registry unreadable", text)

    def test_invalid_file_names_the_error_and_counts_cloud(self) -> None:
        (self.root / "agents" / "fleet-config.yaml").write_text("agents: []\n", encoding="utf-8")
        self.run_ticks()
        text = self.wake_text()
        self.assertIn("agents must be a mapping", text)
        self.assertNotIn("Backends:", text)
        self.assertIn("degraded: fleet-monitor: backend registry unreadable", text)


class AllUnassignedWakeTests(DaemonCase):
    def test_an_all_unassigned_fleet_still_gets_the_backends_section(self) -> None:
        self.board([])
        self.policy["prompting"]["cooldown_seconds"] = 0
        self.write_policy()
        (self.root / "agents").mkdir(parents=True, exist_ok=True)
        (self.root / "agents" / "fleet-config.yaml").write_text(
            yamlio.dump_yaml({"agents": {"coder": {"purpose": "code", "kind": "pi"}}}),
            encoding="utf-8",
        )
        self.world.agents = [agent("w1:p1", "captain", status="idle"), agent("w1:p2", "coder", status="working")]
        self.world.tails["w1:p2"] = "busy\n"
        self.run_ticks()
        text = self.wake_text()
        self.assertIn("  unassigned: agents 1 (1 working)\n", text)
        self.assertIn(lib("backends").WAKE_HEADING, text)
        self.assertNotIn("backend registry unreadable", text)


if __name__ == "__main__":
    unittest.main()
