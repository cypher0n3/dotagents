#!/usr/bin/env python3
"""A captain's worker workspace labels in the setup seat scope and the fleet rename lines (R-FLEET-256)."""

from __future__ import annotations

import json
import unittest
from types import SimpleNamespace

from agent_fleet_test_support import agent, agent_list_json, lib

rename_checks = lib("fleet_rename_checks")
setup_agents = lib("setup_agents")
settings_mod = lib("setup_config")
report_mod = lib("setup_report")


class SetupAndRenameTests(unittest.TestCase):
    def test_setup_scope_takes_the_workers_labels_that_resolve_and_notes_the_rest(self) -> None:
        def run(argv: list[str]) -> str:
            if argv[:2] == ["workspace", "list"]:
                return json.dumps({"result": {"workspaces": [{"workspace_id": "w5", "label": "Crew"}]}})
            return agent_list_json(agent("w5:p1", "helper"), agent("w9:p1", "stranger"))

        report = report_mod.Report()
        setup_agents.check_herdr(run, lambda _command: "/bin/herdr", settings_mod.Settings("demo"), report,
                                 workers={"w1"}, worker_labels={"crew", "gone"})
        listed = {item["id"] for item in report.items if item["id"].startswith("seat-")}
        self.assertEqual(listed, {"seat-helper"})
        self.assertIn("Note: herdr workspace gone not found", report.notes)

    def test_rename_lines_replace_the_old_label_inside_each_list(self) -> None:
        policy = {"captains": [{"worker_workspace_label": ["Other", "Old"], "workspace_label": ["old"]}],
                  "admiral": {"workspace_label": ["Alpha"]}}
        world = SimpleNamespace(own=SimpleNamespace(policy=policy), old="old", new="new")
        lines = rename_checks._workspace_lines(world)
        self.assertEqual(lines[0], "rename the herdr workspace labeled old to new, if there is one")
        self.assertEqual(lines[1:], [
            "after that, fleet_monitor_policy.py --fleet new set captains.0.workspace_label new",
            "after that, fleet_monitor_policy.py --fleet new set captains.0.worker_workspace_label Other,new"])


if __name__ == "__main__":
    unittest.main()
