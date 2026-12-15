#!/usr/bin/env python3
"""Claude resumes from the /exit line, and a rejected start does not replace the last good session.

Spec: docs/specs/fleet-config.md, Agent Tool.
"""

from __future__ import annotations

import json
from pathlib import Path

from agent_fleet_test_support import git, lib
from test_fleet_agent_run import FLEET, NOW, RunCase, flag
from test_fleet_agent_trust import TrustWorld, _config

eventlog = lib("eventlog")
herdr = lib("herdr")
trust = lib("trust")

QUIT_UUID = "551621dd-7cba-4094-8894-0ae0adc7c7fa"
HERDR_UUID = "9d3a9b8e-9a9b-4ac7-8a8d-2f6f1d7f463a"
GOOD_UUID = "960273c2-49c0-4e42-9b22-da8362921208"
OLD_UUID = "005b9866-3342-4877-b3f0-cf1446230aa8"
PANE_UUID = "f571a668-7cef-43c9-835b-35e264f518bb"
SHELL = "$ \n"
RULE = "─" * 30
CLAUDE_IDLE = f"{RULE}\n❯\n{RULE}\n"
QUIT_LINE = f"claude --model haiku --resume {QUIT_UUID}\n"
REJECT = f"No conversation found with session ID: {HERDR_UUID}\n"


class SecondListIdle(TrustWorld):
    """The seat is working on the first list and idle on every list after that."""

    def __init__(self) -> None:
        super().__init__()
        self.lists = 0

    def __call__(self, argv: list[str]) -> str:
        if argv[:2] == ["agent", "list"]:
            self.lists += 1
            if self.lists >= 2:
                for agent in self.agents:
                    if agent["agent_status"] == "working":
                        agent["agent_status"] = "idle"
                        break
        return super().__call__(argv)


class HoldWorld(TrustWorld):
    """Herdr says the new agent is idle while the pane still shows the shell."""

    def __init__(self) -> None:
        super().__init__()
        self.hold = 0

    def __call__(self, argv: list[str]) -> str:
        if argv[:2] == ["pane", "read"] and self.hold:
            self.hold -= 1
            return SHELL
        return super().__call__(argv)


class RejectWorld(TrustWorld):
    """A start the agent rejects prints the pane text and raises the herdr timeout."""

    def __init__(self) -> None:
        super().__init__()
        self.reject = ""

    def __call__(self, argv: list[str]) -> str:
        if argv[:2] == ["agent", "start"] and "--help" not in argv and self.reject:
            self.screens[flag(argv, "--pane")] = self.reject
            self.foreground[flag(argv, "--pane")] = (100, 100)
            raise herdr.HerdrUnavailable("herdr agent start timed out after 30 s")
        return super().__call__(argv)


class ClaudeSessionTests(RunCase):
    def setUp(self) -> None:
        super().setUp()
        self.world = RejectWorld()

    def home_of(self, name: str) -> Path:
        return (self.work / "agent_files" / name).resolve()

    def write_claude_trust(self, folder: Path) -> None:
        path = self.home / ".claude.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        body = {"projects": {folder.resolve().as_posix(): {"hasTrustDialogAccepted": True}}}
        path.write_text(json.dumps(body), encoding="utf-8")

    def on_exit(self, screen: str) -> None:
        original = self.send

        def sending(argv: list[str]) -> tuple[int, str, str]:
            if flag(argv, "--text") == "/exit":
                self.world.screens["w1:p1"] = screen
            return original(argv)

        self.send = sending

    def keep_title(self) -> None:
        """The naming send reports sent and leaves the title at Claude Code."""
        original = self.send

        def sending(argv: list[str]) -> tuple[int, str, str]:
            code, out, err = original(argv)
            if flag(argv, "--text").startswith("/rename"):
                for agent in self.world.agents:
                    agent["terminal_title_stripped"] = "Claude Code"
            return code, out, err

        self.send = sending

    def test_claude_relaunch_resumes_the_exit_line_not_herdr(self) -> None:
        self.write_config(_config("Coder", "claude"))
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home), session=HERDR_UUID)
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        self.on_exit(f"claude\n{QUIT_LINE}")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], QUIT_UUID)
        started = self.starts()[-1]
        self.assertIn(QUIT_UUID, started)
        self.assertNotIn(HERDR_UUID, started)
        self.assertTrue(self.log_lines()[-1].endswith(f"session={QUIT_UUID}"))

    def test_a_missing_exit_line_stops_and_logs_unknown(self) -> None:
        self.write_config(_config("Coder", "claude"))
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home), session=HERDR_UUID)
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        self.on_exit(CLAUDE_IDLE)
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("down", err)
        self.assertIn("agent relaunch Coder --session ID", err)
        self.assertIn("agent relaunch Coder --fresh", err)
        shown = self.shown(out)
        self.assertEqual(shown["agent"], "down")
        self.assertEqual(shown["pane"], "w1:p1")
        self.assertEqual(shown["remedies"],
                         ["agent relaunch Coder --session ID", "agent relaunch Coder --fresh"])
        self.assertTrue(any("❯" in line for line in shown["last_lines"]))
        self.assertEqual(self.starts(), [])
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertEqual(self.starts(), [])

    def test_a_rejected_start_fails_with_the_pane_text_and_keeps_the_last_good_session(self) -> None:
        self.write_config(_config("Coder", "claude"))
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home), session=HERDR_UUID)
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, f"agents relaunch Coder pane=w1:p1 session={GOOD_UUID}", NOW, eventlog.limits(None))
        self.on_exit(f"claude\nclaude --model haiku --resume {HERDR_UUID}\n")
        self.world.reject = REJECT
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("No conversation found", err)
        self.assertNotIn("timed out after 30", err)
        self.assertLess(self.clock.now, 30)
        sessions = [line for line in self.log_lines() if "session=" in line]
        self.assertTrue(sessions[-1].endswith(f"session={GOOD_UUID}"))
        self.assertTrue(any(line.endswith("failed") for line in self.log_lines()))

    def test_a_naming_send_that_does_not_take_is_a_failed_step(self) -> None:
        self.write_config(_config("Coder", "claude"))
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        self.keep_title()
        self.world.panes.append({"pane_id": "w1:p9", "tab_id": "t9", "cwd": ""})
        code, out, err = self.command("agent", "launch", "Coder", "w1:p9")
        self.assertEqual(code, 1)
        self.assertIn("naming did not take", err)
        self.assertTrue(any("/rename" in line for line in self.shown(out)["remaining"]))
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home))
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        code, out, err = self.command("agent", "relaunch", "Coder", "--fresh")
        self.assertEqual(code, 1)
        self.assertIn("naming did not take", err)
        self.assertTrue(any("/rename" in line for line in self.shown(out)["remaining"]))

    def test_wait_relaunch_resumes_the_exit_line_not_herdr(self) -> None:
        self.write_config(_config("Coder", "claude"))
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        self.world = SecondListIdle()
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home), session=HERDR_UUID, status="working")
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        self.on_exit(f"claude\n{QUIT_LINE}")
        code, _out, err = self.command("agent", "relaunch", "Coder", "--wait", "60")
        self.assertEqual((code, err), (0, ""))
        started = self.starts()[-1]
        self.assertIn(QUIT_UUID, started)
        self.assertNotIn(HERDR_UUID, started)

    def test_fresh_needs_trust_then_stop_has_no_session(self) -> None:
        self.write_config(_config("Coder", "claude"))
        home = self.home_of("Coder")
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home), session=HERDR_UUID)
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, f"agents stop Coder pane=w1:p1 session={OLD_UUID}", NOW, eventlog.limits(None))
        self.world.not_ready = True
        self.world.launch_screen = "Yes, I trust this folder\n"
        code, _out, err = self.command("agent", "relaunch", "Coder", "--fresh")
        self.assertEqual((code, err), (3, ""))
        sessions = [line for line in self.log_lines() if "session=" in line]
        self.assertTrue(sessions[-1].endswith("session=unknown"))
        self.assertNotIn(OLD_UUID, sessions[-1])
        self.world.not_ready = False
        self.world.agents[-1]["agent_status"] = "idle"
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        self.assertNotIn(OLD_UUID, self.log_lines()[-1])
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertNotIn(OLD_UUID, err)

    def test_an_old_renamed_line_does_not_count(self) -> None:
        self.write_config(_config("Coder", "claude"))
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        self.keep_title()
        self.world.panes.append({"pane_id": "w1:p9", "tab_id": "t9", "cwd": ""})
        self.world.screens["w1:p9"] = f"Session renamed to: Coder\n{CLAUDE_IDLE}"
        code, out, err = self.command("agent", "launch", "Coder", "w1:p9")
        self.assertEqual(code, 1)
        self.assertIn("naming did not take", err)
        self.assertTrue(any("/rename" in line for line in self.shown(out)["remaining"]))

    def test_an_old_resume_line_behind_the_alt_screen_is_not_this_exit(self) -> None:
        self.write_config(_config("Coder", "claude"))
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home), session=HERDR_UUID)
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        self.world.scrollback["w1:p1"] = f"claude --model haiku --resume {OLD_UUID}\n"
        self.on_exit(f"{self.world.scrollback['w1:p1']}{SHELL}")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("down", err)
        self.assertIn("agent relaunch Coder --session ID", self.shown(out)["remedies"][0])
        self.assertEqual(self.starts(), [])
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home), session=HERDR_UUID)
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        self.assertNotIn(OLD_UUID, self.log_lines()[-1])

    def claude_model(self) -> None:
        text = _config("Coder", "claude").replace("kind: claude\n", "kind: claude\n    model: haiku\n")
        self.write_config(text)

    def reveal(self, text: str) -> None:
        """On /exit, recent-unwrapped changes from the TUI to the main buffer."""
        original = self.send

        def sending(argv: list[str]) -> tuple[int, str, str]:
            if flag(argv, "--text") == "/exit":
                self.world.scrollback["w1:p1"] = text
            return original(argv)

        self.send = sending

    def test_a_resume_line_revealed_with_the_start_echo_is_not_this_exit(self) -> None:
        self.claude_model()
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home), session=HERDR_UUID)
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        self.world.scrollback["w1:p1"] = CLAUDE_IDLE
        old = f"claude --model haiku --resume {PANE_UUID}\n"
        self.reveal(f"{old}claude --model haiku\n{SHELL}")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("down", err)
        self.assertEqual(self.shown(out)["remedies"],
                         ["agent relaunch Coder --session ID", "agent relaunch Coder --fresh"])
        self.assertEqual(self.starts(), [])
        self.assertNotIn(PANE_UUID, err)
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home), session=HERDR_UUID)
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        self.world.scrollback["w1:p1"] = CLAUDE_IDLE
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        self.assertNotIn(PANE_UUID, self.log_lines()[-1])

    def test_a_resume_line_after_the_start_echo_is_the_one_resumed(self) -> None:
        self.claude_model()
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home), session=HERDR_UUID)
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        self.world.scrollback["w1:p1"] = CLAUDE_IDLE
        new = f"claude --model haiku --resume {QUIT_UUID}\n"
        old = f"claude --model haiku --resume {OLD_UUID}\n"
        self.reveal(f"{new}{old}claude --model haiku\n{new}{SHELL}")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], QUIT_UUID)
        self.assertIn(QUIT_UUID, self.starts()[-1])
        self.assertNotIn(OLD_UUID, self.starts()[-1])

    def test_a_history_with_no_start_echo_has_no_resume_line(self) -> None:
        self.claude_model()
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home), session=HERDR_UUID)
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        self.world.scrollback["w1:p1"] = CLAUDE_IDLE
        self.reveal(f"claude --model haiku --resume {OLD_UUID}\n{SHELL}")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("down", err)
        self.assertEqual(self.starts(), [])
        self.assertNotIn(OLD_UUID, self.shown(out)["command"])

    def title_as(self, title: str) -> None:
        original = self.send

        def sending(argv: list[str]) -> tuple[int, str, str]:
            code, out, err = original(argv)
            if flag(argv, "--text").startswith("/rename"):
                for agent in self.world.agents:
                    agent["terminal_title_stripped"] = title
            return code, out, err

        self.send = sending

    def test_a_codex_title_with_the_repo_suffix_passes(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = self.home_of("Coder")
        path = self.home / ".codex" / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'[projects."{home.as_posix()}"]\ntrust_level = "trusted"\n', encoding="utf-8")
        self.title_as("Coder | grok-faretest-clone")
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertLess(self.clock.now, 30)

    def test_a_codex_title_without_the_name_fails(self) -> None:
        self.write_config(_config("Coder", "codex"))
        home = self.home_of("Coder")
        path = self.home / ".codex" / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'[projects."{home.as_posix()}"]\ntrust_level = "trusted"\n', encoding="utf-8")
        self.title_as("Coder")
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("naming did not take", err)

    def test_a_quoted_resume_echo_is_the_anchor(self) -> None:
        text = _config("Coder", "claude").replace(
            "kind: claude\n", "kind: claude\n    args:\n      - --config\n      - my file.toml\n")
        self.write_config(text)
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        quoted = "4aa87815-c896-4f7b-bcb3-7edc7cda77dc"
        self.world.add("w1:p1", "Coder", kind="claude", cwd=str(home), session=HERDR_UUID)
        self.world.screens["w1:p1"] = CLAUDE_IDLE
        self.world.scrollback["w1:p1"] = CLAUDE_IDLE
        fresh = "claude --config 'my file.toml'\n"
        older = f"claude --model haiku --resume {quoted}\n"
        echo = f"claude --resume {quoted} --config 'my file.toml'\n"
        self.reveal(f"{fresh}{older}{echo}")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("down", err)
        self.assertEqual(self.starts(), [])
        self.assertNotIn(quoted, self.shown(out)["command"])

    def test_a_refused_naming_send_fails_at_once(self) -> None:
        self.write_config(_config("Coder", "claude"))
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        original = self.send

        def sending(argv: list[str]) -> tuple[int, str, str]:
            self.sends.append(list(argv))
            if flag(argv, "--text").startswith("/rename"):
                return 0, json.dumps({"result": "queued"}), ""
            return original(argv)

        self.send = sending
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("herdr_send.py result queued", err)
        self.assertNotIn("naming did not take", err)
        self.assertNotIn("repeated", err)
        self.assertLess(self.clock.now, 30)
        self.assertTrue(any("--again" in item for item in self.sends))

    def test_agy_model_is_passed_on_the_start(self) -> None:
        text = _config("Reader", "agy").replace("kind: agy\n", "kind: agy\n    model: gemini-4-neon-low\n")
        self.write_config(text)
        home = self.home_of("Reader")
        path = self.home / ".gemini" / "antigravity-cli" / "settings.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"trustedWorkspaces": [home.as_posix()]}), encoding="utf-8")
        code, _out, err = self.command("agent", "launch", "Reader")
        self.assertEqual((code, err), (0, ""))
        started = self.starts()[-1]
        self.assertIn("--model", started)
        self.assertIn("gemini-4-neon-low", started)

    def test_a_reused_pane_is_not_ready_while_it_still_shows_the_shell(self) -> None:
        self.write_config(_config("Coder", "claude"))
        home = self.home_of("Coder")
        self.write_claude_trust(home)
        self.world = HoldWorld()
        self.world.hold = 3
        self.world.panes.append({"pane_id": "w1:p9", "tab_id": "t9", "cwd": ""})
        self.world.screens["w1:p9"] = CLAUDE_IDLE
        original = self.send
        early = {"sent": False}

        def sending(argv: list[str]) -> tuple[int, str, str]:
            if flag(argv, "--text").startswith("/rename") and self.world.hold:
                early["sent"] = True
                return 0, json.dumps({"result": "sent"}), ""
            return original(argv)

        self.send = sending
        code, _out, err = self.command("agent", "launch", "Coder", "w1:p9")
        self.assertEqual((code, err), (0, ""))
        self.assertFalse(early["sent"])
        self.assertEqual(self.world.agents[-1]["terminal_title_stripped"], "Coder")

    def test_claude_trust_on_the_git_root_above_the_home_is_enough(self) -> None:
        self.write_config(_config("Coder", "claude"))
        git("init", "-q", "-b", "main", cwd=self.work)
        home = self.home_of("Coder")
        self.write_claude_trust(self.work)
        self.world.launch_screen = CLAUDE_IDLE
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["action"], "launch")
        self.assertEqual(self.clock.now, 0.0)
        self.assertNotEqual(home.resolve(), self.work.resolve())
        spec = lib("kinds").load_kinds(None)["claude"]
        from agent_fleet_lib.agent_target import Target
        target = Target(None, {}, "Coder", {}, spec, home)
        self.assertFalse(trust.awaits_dialog(self._io(), target))

    def _io(self):
        from agent_fleet_lib.fleet_agents import Io
        return Io(env=self.env, cwd=self.work, home=self.home, now=lambda: NOW, out=None, err=None,
                  herdr_run=self.world)


if __name__ == "__main__":
    import unittest
    unittest.main()
