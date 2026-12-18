#!/usr/bin/env python3
"""Real launches replace old sessions before readiness and record a newly reported id."""

from __future__ import annotations

import unittest
from unittest import mock

from agent_fleet_test_support import EMPTY_PI_SCREEN, lib
from fleet_agent_real_support import FLEET, NOW, RealRunCase
from test_fleet_agent_trust import CODEX_UUID, SCREENS, _config

eventlog = lib("eventlog")
agent_live = lib("agent_live")


class LaunchSessionTests(RealRunCase):
    def codex_up(self) -> None:
        self.write_config(_config("Coder", "codex"))
        self.configure_stub("codex", session="", quit_output=f"codex resume {CODEX_UUID}\n")
        self.start(kind="codex", name="Coder", session="")

    def stopped_relaunch_has_no_session(self) -> None:
        idle = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self.configure_stub("codex", screen=idle, startup_screen=idle, session="", quit_output="")
        self.refresh_stub("codex")
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        started = len(self.starts())
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertNotIn(CODEX_UUID, err)
        self.assertEqual(len(self.starts()), started)

    def old_session_then_stop(self) -> None:
        self.codex_up()
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))

    def test_a_needs_trust_launch_replaces_the_quit_line_id(self) -> None:
        self.old_session_then_stop()
        screen = (SCREENS / "codex_trust_dialog.txt").read_text(encoding="utf-8")
        self.configure_stub("codex", screen=screen, session="", quit_output="")
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (3, ""))
        self.assertEqual(self.shown(out)["status"], "needs_trust")
        self.stopped_relaunch_has_no_session()

    def test_a_ready_timeout_replaces_the_quit_line_id(self) -> None:
        self.old_session_then_stop()
        self.configure_stub("codex", screen=EMPTY_PI_SCREEN, session="", quit_output="")
        with mock.patch.object(agent_live, "BOUND_SECONDS", 3):
            code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("timed out", err)
        self.stopped_relaunch_has_no_session()

    def test_a_ready_launch_logs_the_herdr_session_after_unknown(self) -> None:
        self.write_config(_config("Coder", "codex"))
        self.configure_stub("codex", session="sess-new")
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (0, ""))
        lines = self.log_lines()
        self.assertTrue(any(line.endswith("session=unknown") for line in lines))
        self.assertTrue(lines[-1].endswith("session=sess-new"))
        unknown_at = max(index for index, line in enumerate(lines) if line.endswith("session=unknown"))
        self.assertLess(unknown_at, len(lines) - 1)

    def test_fresh_needs_trust_then_stop_has_no_session(self) -> None:
        self.codex_up()
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, f"agents stop Coder pane={self.pane} session={CODEX_UUID}", NOW,
                        eventlog.limits(None))
        screen = (SCREENS / "codex_trust_dialog.txt").read_text(encoding="utf-8")
        self.configure_stub("codex", startup_screen=screen, session="", quit_output="")
        code, _out, err = self.command("agent", "relaunch", "Coder", "--fresh")
        self.assertEqual((code, err), (3, ""))
        sessions = [line for line in self.log_lines() if "session=" in line]
        self.assertTrue(sessions[-1].endswith("session=unknown"))
        self.assertNotIn(CODEX_UUID, sessions[-1])
        self.stopped_relaunch_has_no_session()
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))


if __name__ == "__main__":
    unittest.main()
