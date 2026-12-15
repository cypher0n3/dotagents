#!/usr/bin/env python3
"""Codex relaunch reads the quit line after this start's echo.

Spec: docs/specs/fleet-config.md, Agent Tool.
"""

from __future__ import annotations

import json
from pathlib import Path

from agent_fleet_test_support import lib
from test_fleet_agent_run import CLI, FLEET, NOW, RunCase, flag
from test_fleet_agent_trust import CODEX_UUID, EXIT_LINE, OLD_UUID, SCREENS, TrustWorld, _config

eventlog = lib("eventlog")


class CodexQuitTests(RunCase):
    def setUp(self) -> None:
        super().setUp()
        self.world = TrustWorld()

    def home_of(self, name: str) -> Path:
        return (self.work / "agent_files" / name).resolve()

    def apply_session(self, filename: str) -> None:
        data = json.loads((CLI / filename).read_text(encoding="utf-8"))
        agent = data["result"]["agent"]
        self.world.session_shape = "null" if agent.get("agent_session", "missing") is None else "missing"

    def on_quit(self, screen: str) -> None:
        original = self.send

        def sending(argv: list[str]) -> tuple[int, str, str]:
            if flag(argv, "--text") == "/quit":
                self.world.screens["w1:p1"] = screen
                self.world.scrollback["w1:p1"] = screen
            return original(argv)

        self.send = sending

    def scroll(self, *uuids: str) -> str:
        """Idle codex screen with resume lines in the scrollback, above the input row."""
        idle = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        lines = idle.splitlines()
        prompt = next(index for index, line in enumerate(lines) if "Ask Codex" in line)
        inserted = ["codex", *[f"codex resume {uuid}" for uuid in uuids]]
        body = [*lines[:prompt], *inserted, *lines[prompt:]]
        return "\n".join(body) + ("\n" if idle.endswith("\n") else "")

    def test_codex_relaunch_resumes_the_uuid_from_the_quit_line(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self.world.scrollback["w1:p1"] = "codex\n"
        self.on_quit((SCREENS / "codex_quit.txt").read_text(encoding="utf-8"))
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], CODEX_UUID)
        self.assertIn(CODEX_UUID, self.starts()[-1])
        self.assertNotIn(f"session={EXIT_LINE}", "\n".join(self.log_lines()))
        self.assertTrue(self.log_lines()[-1].endswith(f"session={CODEX_UUID}"))

    def test_dry_run_says_the_session_comes_from_the_exit_line(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        code, out, err = self.command("agent", "relaunch", "Coder", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["checks"]["session"], EXIT_LINE)
        self.assertEqual(self.sends, [])
        self.assertEqual(self.starts(), [])

    def test_session_flag_beats_the_quit_line(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self.on_quit((SCREENS / "codex_quit.txt").read_text(encoding="utf-8"))
        code, out, err = self.command("agent", "relaunch", "Coder", "--session", "explicit-session")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], "explicit-session")
        self.assertIn("explicit-session", self.starts()[-1])
        self.assertNotIn(CODEX_UUID, self.starts()[-1])

    def test_herdr_session_beats_the_quit_line(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home, session="sess-1")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self.on_quit((SCREENS / "codex_quit.txt").read_text(encoding="utf-8"))
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], "sess-1")
        self.assertIn("sess-1", self.starts()[-1])
        self.assertNotIn(CODEX_UUID, self.starts()[-1])
        self.assertFalse(any(EXIT_LINE in line for line in self.log_lines()))

    def test_codex_relaunch_uses_only_the_resume_line_printed_after_the_exit(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        self.world.screens["w1:p1"] = self.scroll(OLD_UUID)
        self.on_quit(self.scroll(OLD_UUID, CODEX_UUID))
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], CODEX_UUID)
        started = self.starts()[-1]
        self.assertIn(CODEX_UUID, started)
        self.assertNotIn(OLD_UUID, started)

    def test_an_older_resume_line_alone_stops_without_starting(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        self.world.screens["w1:p1"] = self.scroll(OLD_UUID)
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("down", err)
        shown = self.shown(out)
        self.assertEqual(shown["agent"], "down")
        self.assertEqual(shown["pane"], "w1:p1")
        self.assertEqual(shown["command"], "agent relaunch Coder --session ID")
        self.assertTrue(any(OLD_UUID in line for line in shown["last_lines"]))
        self.assertEqual(self.starts(), [])
        self.assertTrue(any(flag(send, "--text") == "/quit" for send in self.sends))

    def test_codex_relaunch_without_a_quit_line_does_not_start(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        self.world.screens["w1:p1"] = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("down", err)
        shown = self.shown(out)
        self.assertEqual(shown["agent"], "down")
        self.assertEqual(shown["pane"], "w1:p1")
        self.assertEqual(shown["command"], "agent relaunch Coder --session ID")
        self.assertEqual(shown["remedies"][1], "agent relaunch Coder --fresh")
        self.assertTrue(any("Ask Codex" in line for line in shown["last_lines"]))
        self.assertIn("agent relaunch Coder --fresh", err)
        self.assertEqual(self.starts(), [])
        self.assertTrue(any(flag(send, "--text") == "/quit" for send in self.sends))

    def _note(self, session: str) -> None:
        """Record the start this tool already ran in the pane."""
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, f"agents relaunch Coder pane=w1:p1 session={session}", NOW, eventlog.limits(None))

    def _reveal(self, history: str) -> None:
        """The before snapshot is the idle screen. The exit then shows history."""
        self.write_config(_config("Coder", "codex"))
        home = str(self.home_of("Coder"))
        self.world.add("w1:p1", "Coder", kind="codex", cwd=home)
        self.apply_session("agent-get-session-null.json")
        idle = (SCREENS / "c_codex_57cols_idle.txt").read_text(encoding="utf-8")
        self.world.screens["w1:p1"] = idle
        self.world.scrollback["w1:p1"] = idle
        original = self.send

        def sending(argv: list[str]) -> tuple[int, str, str]:
            if flag(argv, "--text") == "/quit":
                self.world.scrollback["w1:p1"] = history
            return original(argv)

        self.send = sending

    def test_an_idle_screen_keeps_the_logged_resume_when_the_quit_line_matches_it(self) -> None:
        self._note(CODEX_UUID)
        history = f"codex resume {OLD_UUID}\ncodex resume {CODEX_UUID}\ncodex resume {CODEX_UUID}\n"
        self._reveal(history)
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], CODEX_UUID)
        self.assertIn(CODEX_UUID, self.starts()[-1])
        self.assertNotIn(OLD_UUID, self.starts()[-1])

    def test_a_second_run_keeps_the_logged_resume_when_the_before_snapshot_is_idle(self) -> None:
        self._note(CODEX_UUID)
        history = (f"codex\ncodex resume {OLD_UUID}\ncodex\ncodex resume {OLD_UUID}\n"
                   f"codex resume {CODEX_UUID}\n")
        self._reveal(history)
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], CODEX_UUID)
        self.assertIn(CODEX_UUID, self.starts()[-1])
        self.assertNotIn(OLD_UUID, self.starts()[-1])

    def test_a_quit_line_after_the_logged_resume_echo_names_the_new_id(self) -> None:
        self._note(OLD_UUID)
        history = f"codex resume {OLD_UUID}\ncodex resume {CODEX_UUID}\n"
        self._reveal(history)
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], CODEX_UUID)
        self.assertNotIn(OLD_UUID, self.starts()[-1])

    def test_a_fresh_start_reads_the_quit_line_after_the_fresh_echo(self) -> None:
        self._note("unknown")
        self._reveal(f"codex\ncodex resume {CODEX_UUID}\n")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], CODEX_UUID)
        self.assertIn(CODEX_UUID, self.starts()[-1])

    def test_a_fresh_start_with_no_quit_line_after_the_echo_has_no_session(self) -> None:
        self._note("unknown")
        self._reveal(f"codex resume {OLD_UUID}\ncodex\n")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("down", err)
        self.assertEqual(self.starts(), [])
        self.assertNotIn(OLD_UUID, self.shown(out)["command"])

    def test_stop_logs_the_quit_line_when_herdr_has_no_session(self) -> None:
        self._note("unknown")
        self._reveal(f"codex\ncodex resume {CODEX_UUID}\n")
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith(f"session={CODEX_UUID}"))
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertIn(CODEX_UUID, self.starts()[-1])


if __name__ == "__main__":
    import unittest
    unittest.main()
