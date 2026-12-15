#!/usr/bin/env python3
"""A launch records unknown before the start, then herdr's id once the seat is ready.

Spec: docs/specs/fleet-config.md, Agent Tool.
"""

from __future__ import annotations

from agent_fleet_test_support import EMPTY_PI_SCREEN, lib
from test_fleet_agent_run import FLEET, NOW, RunCase
from test_fleet_agent_trust import CODEX_UUID, SCREENS, TrustWorld, _config

eventlog = lib("eventlog")


class LaunchSessionTests(RunCase):
    def setUp(self) -> None:
        super().setUp()
        self.world = TrustWorld()

    def _codex_up(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str((self.work / "agent_files" / "Coder").resolve())
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self.world.scrollback["w1:p1"] = "codex\n"
        self.on_quit((SCREENS / "codex_quit.txt").read_text(encoding="utf-8"))

    def apply_session(self, filename: str) -> None:
        from test_fleet_agent_trust import TrustTests
        TrustTests.apply_session(self, filename)

    def on_quit(self, screen: str) -> None:
        from test_fleet_agent_trust import TrustTests
        TrustTests.on_quit(self, screen)

    def _idle_seat(self) -> None:
        """Stop refuses an open dialog. Leave the launched seat idle, with herdr's session still empty."""
        agent = self.world.agents[-1]
        agent["agent_status"] = "idle"
        self.world.screens[agent["pane_id"]] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")

    def _stopped_relaunch_has_no_session(self) -> None:
        self._idle_seat()
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        started = len(self.starts())
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertNotIn(CODEX_UUID, err)
        self.assertEqual(len(self.starts()), started)

    def test_a_needs_trust_launch_replaces_the_quit_line_id(self) -> None:
        self._codex_up()
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.world.launch_screen = (SCREENS / "codex_trust_dialog.txt").read_text(encoding="utf-8")
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (3, ""))
        self.assertEqual(self.shown(out)["status"], "needs_trust")
        self._stopped_relaunch_has_no_session()

    def test_a_ready_timeout_replaces_the_quit_line_id(self) -> None:
        self._codex_up()
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.world.launch_screen = EMPTY_PI_SCREEN
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("timed out", err)
        self._stopped_relaunch_has_no_session()

    def test_a_ready_launch_logs_the_herdr_session_after_unknown(self) -> None:
        self.write_config(_config("Coder", "codex"))
        self.world.launch_screen = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (0, ""))
        lines = self.log_lines()
        self.assertTrue(any(line.endswith("session=unknown") for line in lines))
        self.assertTrue(lines[-1].endswith("session=sess-new"))
        unknown_at = max(index for index, line in enumerate(lines) if line.endswith("session=unknown"))
        self.assertLess(unknown_at, len(lines) - 1)

    def test_fresh_needs_trust_then_stop_has_no_session(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str((self.work / "agent_files" / "Coder").resolve())
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, f"agents stop Coder pane=w1:p1 session={CODEX_UUID}", NOW, eventlog.limits(None))
        self.world.not_ready = True
        self.world.launch_screen = (SCREENS / "codex_trust_dialog.txt").read_text(encoding="utf-8")
        code, _out, err = self.command("agent", "relaunch", "Coder", "--fresh")
        self.assertEqual((code, err), (3, ""))
        sessions = [line for line in self.log_lines() if "session=" in line]
        self.assertTrue(sessions[-1].endswith("session=unknown"))
        self.assertNotIn(CODEX_UUID, sessions[-1])
        self.world.not_ready = False
        self._idle_seat()
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        self.assertNotIn(CODEX_UUID, self.log_lines()[-1])
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertNotIn(CODEX_UUID, err)


if __name__ == "__main__":
    import unittest
    unittest.main()
