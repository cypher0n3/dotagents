#!/usr/bin/env python3
"""Tests for the fleet-monitor daemon's policy hot reload, its wake log, and lead state resets."""

from __future__ import annotations

import unittest
from pathlib import Path

from agent_fleet_test_support import make_work_root
from test_agent_fleet_daemon import PENDING_TASK, DaemonCase, fleet_monitor


class ReloadTests(DaemonCase):
    def test_bad_reload_keeps_last_good_and_logs_once(self) -> None:
        streams = self.io()
        daemon = fleet_monitor.build_daemon("alpha", streams)
        daemon.start()
        daemon.reload()
        (self.config / "policy.yaml").write_text("tick_seconds: 1\n", encoding="utf-8")
        daemon.tick()
        daemon.tick()
        errors = [e for e in self.log() if e["decision"] == "error"]
        self.assertEqual(len(errors), 1)
        self.assertIn("keeping the last good policy", errors[0]["skip_reason"])
        self.assertEqual(daemon.policy["tick_seconds"], 600)
        self.write_policy()
        daemon.reload()
        self.assertEqual(daemon.reload_error, "")

    def test_broken_policy_mid_run_keeps_the_last_good_hang_watch_path(self) -> None:
        daemon = self.live_daemon()
        daemon.reload()
        (self.config / "policy.yaml").write_text("leads: [unclosed\n", encoding="utf-8")
        daemon.tick()
        self.assertEqual(self.last()["decision"], "wake")
        self.assertEqual(daemon._context([], {}).watch_path, self.config / "hang_watch.yaml")

    def test_work_area_change_resets_lead_state(self) -> None:
        self.run_ticks()
        other = make_work_root(Path(self.tmp.name) / "other")
        self.policy["leads"][0]["work_area"] = str(other)
        self.policy["leads"][0]["inbox"] = str(other / "agent_files" / "_inbox" / "lead")
        self.write_policy()
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "wake")

    def test_board_and_kinds_errors_are_logged(self) -> None:
        (self.root / "agent_files" / "_todos" / "todos.yaml").unlink()
        self.run_ticks()
        self.assertIn("todo board unreadable", self.last()["skip_reason"])
        (self.root / "agent_files" / "agent-kinds.yaml").write_text("agent_kinds:\n  pi: x\n", encoding="utf-8")
        self.run_ticks()
        self.assertEqual(self.last()["decision"], "error")

    def test_unreadable_log_is_moved_aside_and_a_new_one_started(self) -> None:
        self.state.mkdir(parents=True)
        (self.state / "wake_log.yaml").write_text("- [unclosed\n", encoding="utf-8")
        code, _ = self.run_ticks()
        self.assertEqual(code, 0)
        bad = sorted(self.state.glob("wake_log.bad-*.yaml"))
        self.assertEqual(len(bad), 1)
        self.assertEqual(bad[0].read_text(encoding="utf-8"), "- [unclosed\n")
        log = self.log()
        self.assertEqual(log[0]["decision"], "error")
        self.assertIn(f"unreadable wake log moved to {bad[0].name}", log[0]["skip_reason"])
        self.assertEqual(self.last()["decision"], "wake")

    def test_log_rotates_at_max_entries(self) -> None:
        self.policy["log"]["max_entries"] = 100
        self.policy["tick_seconds"] = 10
        self.board([{**PENDING_TASK, "status": "in_progress"}])
        self.write_policy()
        self.run_ticks(101)
        self.assertTrue((self.state / "wake_log.1.yaml").is_file())
        self.assertEqual(len(self.log()), 1)


if __name__ == "__main__":
    unittest.main()
