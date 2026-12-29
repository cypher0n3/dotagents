#!/usr/bin/env python3
"""Real-herdr Claude sessions, start failures, naming, and terminal-history parsing."""

from __future__ import annotations

import json
import time
import unittest
from pathlib import Path
from unittest import mock

from git_test_support import git
from agent_fleet_test_support import lib
from fleet_agent_real_support import FLEET, NOW, RealRunCase, config_text

eventlog = lib("eventlog")
trust = lib("trust")
kinds = lib("kinds")
agent_live = lib("agent_live")
REAL_CONFIRM_NAMED = agent_live.confirm_named
QUIT_UUID = "551621dd-7cba-4094-8894-0ae0adc7c7fa"
HERDR_UUID = "9d3a9b8e-9a9b-4ac7-8a8d-2f6f1d7f463a"
GOOD_UUID = "960273c2-49c0-4e42-9b22-da8362921208"
OLD_UUID = "005b9866-3342-4877-b3f0-cf1446230aa8"
PANE_UUID = "f571a668-7cef-43c9-835b-35e264f518bb"
RULE = "─" * 30
CLAUDE_IDLE = f"{RULE}\n❯\n{RULE}\n"
QUIT_LINE = f"claude --model haiku --resume {QUIT_UUID}\n"
REJECT = f"No conversation found with session ID: {HERDR_UUID}\n"


def short_naming_wait(io, target, *, before) -> bool:
    """Shorten only a negative naming confirmation, keeping real startup bounds."""
    with mock.patch.object(agent_live, "BOUND_SECONDS", 3):
        return REAL_CONFIRM_NAMED(io, target, before=before)


class ClaudeHistoryTests(unittest.TestCase):
    """Exercise terminal-history boundaries without simulating a herdr server."""

    def session(self, text: str, *, before: str = CLAUDE_IDLE, entry: dict | None = None) -> str:
        spec = kinds.load_kinds(None)["claude"]
        configured = entry or {"kind": "claude", "model": "haiku"}
        return trust.session_after_exit(spec, configured, text.splitlines(), before.splitlines(), started=None)

    def test_the_claude_quit_line_overrules_herdr_identity(self) -> None:
        spec = kinds.load_kinds(None)["claude"]
        self.assertFalse(trust.trusts_herdr_session(spec))
        self.assertEqual(self.session(f"claude --model haiku\n{QUIT_LINE}"), QUIT_UUID)

    def test_an_old_resume_line_behind_the_alt_screen_is_not_this_exit(self) -> None:
        history = f"claude --model haiku --resume {OLD_UUID}\n"
        self.assertEqual(self.session(history + "$ \n", before=history), "")

    def test_a_resume_line_revealed_with_the_fresh_echo_is_not_this_exit(self) -> None:
        old = f"claude --model haiku --resume {PANE_UUID}\n"
        self.assertEqual(self.session(old + "claude --model haiku\n$ \n"), "")

    def test_a_resume_line_after_the_start_echo_is_the_one_resumed(self) -> None:
        new = f"claude --model haiku --resume {QUIT_UUID}\n"
        old = f"claude --model haiku --resume {OLD_UUID}\n"
        self.assertEqual(self.session(f"{new}{old}claude --model haiku\n{new}$ \n"), QUIT_UUID)

    def test_a_history_with_no_fresh_start_echo_has_no_resume_line(self) -> None:
        self.assertEqual(self.session(f"claude --model haiku --resume {OLD_UUID}\n$ \n"), "")

    def test_a_quoted_resume_echo_is_the_anchor(self) -> None:
        entry = {"kind": "claude", "args": ["--config", "my file.toml"]}
        fresh = "claude --config 'my file.toml'\n"
        old = f"claude --model haiku --resume {PANE_UUID}\n"
        echo = f"claude --resume {PANE_UUID} --config 'my file.toml'\n"
        self.assertEqual(self.session(fresh + old + echo, entry=entry), "")


class ClaudeSessionTests(RealRunCase):
    def home_of(self, name: str) -> Path:
        """Return the configured on-disk agent home."""
        return lib("workroot").config_for(self.env, self.work, work_root=self.work).planned_home(name).resolve()

    def write_claude_trust(self, folder: Path) -> None:
        """Trust only this temporary folder in the temporary Claude record."""
        path = self.home / ".claude.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"projects": {str(folder): {"hasTrustDialogAccepted": True}}}),
                        encoding="utf-8")

    def claude_up(self, *, quit_output: str = "claude\n" + QUIT_LINE, state: str = "idle") -> None:
        """Start the inert Claude program through the real server."""
        self.write_config(config_text("Coder", "claude"))
        self.write_claude_trust(self.home_of("Coder"))
        self.configure_stub("claude", quit_output=quit_output, state="idle")
        self.start(kind="claude", name="Coder", session=HERDR_UUID)
        if state != "idle":
            self.configure_stub("claude", state=state)
            self.refresh_stub("claude")

    def test_claude_relaunch_resumes_the_exit_line_not_herdr(self) -> None:
        self.claude_up()
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], QUIT_UUID)
        self.assertIn(QUIT_UUID, self.starts()[-1])
        self.assertNotIn(HERDR_UUID, self.starts()[-1])
        self.assertTrue(self.log_lines()[-1].endswith(f"session={QUIT_UUID}"))

    def test_a_missing_exit_line_stops_and_logs_unknown(self) -> None:
        self.claude_up(quit_output="")
        began = len(self.starts())
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        for text in ("down", "agent relaunch Coder --session ID", "agent relaunch Coder --fresh"):
            self.assertIn(text, err)
        shown = self.shown(out)
        self.assertEqual(shown["agent"], "down")
        self.assertEqual(shown["pane"], self.pane)
        self.assertEqual(shown["remedies"],
                         ["agent relaunch Coder --session ID", "agent relaunch Coder --fresh"])
        self.assertTrue(any("❯" in line for line in shown["last_lines"]))
        self.assertEqual(len(self.starts()), began)
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertEqual(len(self.starts()), began)

    def test_a_rejected_start_keeps_the_last_good_session_and_reports_the_pane(self) -> None:
        self.claude_up(quit_output=f"claude\nclaude --model haiku --resume {HERDR_UUID}\n")
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, f"agents relaunch Coder pane={self.pane} session={GOOD_UUID}", NOW,
                        eventlog.limits(None))
        self.configure_stub("claude", reject=REJECT)
        began = time.monotonic()
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("No conversation found", err)
        self.assertNotIn("timed out after 30", err)
        self.assertLess(time.monotonic() - began, 30)
        sessions = [line for line in self.log_lines() if "session=" in line]
        self.assertTrue(sessions[-1].endswith(f"session={GOOD_UUID}"))
        self.assertTrue(any(line.endswith("failed") for line in self.log_lines()))

    def test_a_naming_send_that_does_not_take_fails_launch_and_relaunch(self) -> None:
        self.write_config(config_text("Coder", "claude"))
        self.write_claude_trust(self.home_of("Coder"))
        self.configure_stub("claude", ignore_names=True, title="Claude Code")
        for operation, flags in [("launch", ()), ("relaunch", ("--fresh",))]:
            with mock.patch.object(agent_live, "confirm_named", short_naming_wait):
                code, out, err = self.command("agent", operation, "Coder", *flags)
            self.assertEqual(code, 1)
            self.assertIn("naming did not take", err)
            self.assertTrue(any("/rename" in line for line in self.shown(out)["remaining"]))

    def test_wait_relaunch_resumes_the_exit_line_not_herdr(self) -> None:
        self.claude_up(state="working")
        slept = []

        def finish(seconds: float) -> None:
            if not slept:
                self.configure_stub("claude", state="idle")
                self.refresh_stub("claude")
            slept.append(seconds)
            time.sleep(seconds)

        self.sleep = finish
        code, _out, err = self.command("agent", "relaunch", "Coder", "--wait", "60")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(slept, "the actual working turn must reach the production wait")
        self.assertIn(QUIT_UUID, self.starts()[-1])
        self.assertNotIn(HERDR_UUID, self.starts()[-1])

    def test_fresh_needs_trust_then_stop_has_no_session(self) -> None:
        self.claude_up()
        (self.home / ".claude.json").unlink()
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        eventlog.append(path, f"agents stop Coder pane={self.pane} session={OLD_UUID}", NOW,
                        eventlog.limits(None))
        self.configure_stub("claude", startup_screen=f"{RULE}\nYes, I trust this folder\nNo, exit\n"
                            "Enter to confirm · Esc to cancel\n", quit_output="", session="")
        code, _out, err = self.command("agent", "relaunch", "Coder", "--fresh")
        self.assertEqual((code, err), (3, ""))
        sessions = [line for line in self.log_lines() if "session=" in line]
        self.assertTrue(sessions[-1].endswith("session=unknown"))
        self.assertNotIn(OLD_UUID, sessions[-1])
        self.configure_stub("claude", screen=CLAUDE_IDLE, startup_screen=CLAUDE_IDLE)
        self.refresh_stub("claude")
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        code, _out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("no session to resume", err)
        self.assertNotIn(OLD_UUID, err)

    def test_an_old_renamed_line_does_not_count(self) -> None:
        self.write_config(config_text("Coder", "claude"))
        self.write_claude_trust(self.home_of("Coder"))
        self.configure_stub("claude", startup_output="Session renamed to: Coder\n", ignore_names=True)
        with mock.patch.object(agent_live, "confirm_named", short_naming_wait):
            code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("naming did not take", err)
        self.assertTrue(any("/rename" in line for line in self.shown(out)["remaining"]))

    def test_a_pi_name_set_line_confirms_naming(self) -> None:
        self.write_config(config_text("Coder", "pi"))
        self.configure_stub("pi", title="\u03c0 - Coder - repo", rename_output="Session name set: {name}")
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (0, ""))

    def test_a_pi_title_alone_confirms_naming(self) -> None:
        self.write_config(config_text("Coder", "pi"))
        self.configure_stub("pi", title="\u03c0 - Coder - repo", rename_output="")
        code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (0, ""))

    def test_a_name_set_line_for_another_name_does_not_count(self) -> None:
        self.write_config(config_text("Coder", "pi"))
        self.configure_stub("pi", title="\u03c0 - Other - repo", rename_output="Session name set: Other")
        with mock.patch.object(agent_live, "confirm_named", short_naming_wait):
            code, _out, err = self.command("agent", "launch", "Coder")
        self.assertEqual(code, 1)
        self.assertIn("naming did not take", err)

    def codex_title(self, title: str) -> tuple[int, str, str]:
        """Run real naming confirmation against a title emitted by the stub."""
        self.write_config(config_text("Coder", "codex"))
        path = self.home / ".codex/config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'[projects."{self.home_of("Coder").as_posix()}"]\ntrust_level = "trusted"\n',
                        encoding="utf-8")
        self.configure_stub("codex", title=title, rename_output="")
        return self.command("agent", "launch", "Coder")

    def test_a_codex_title_with_the_repo_suffix_passes(self) -> None:
        began = time.monotonic()
        code, _out, err = self.codex_title("Coder | grok-faretest-clone")
        self.assertEqual((code, err), (0, ""))
        self.assertLess(time.monotonic() - began, 30)

    def test_a_codex_title_without_the_required_repo_suffix_fails(self) -> None:
        with mock.patch.object(agent_live, "confirm_named", short_naming_wait):
            code, _out, err = self.codex_title("Coder")
        self.assertEqual(code, 1)
        self.assertIn("naming did not take", err)

    def test_agy_model_is_passed_on_the_start(self) -> None:
        text = config_text("Reader", "agy").replace("kind: agy\n", "kind: agy\n    model: gemini-4-neon-low\n")
        self.write_config(text)
        path = self.home / ".gemini/antigravity-cli/settings.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"trustedWorkspaces": [str(self.home_of("Reader"))]}), encoding="utf-8")
        code, _out, err = self.command("agent", "launch", "Reader")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("--model", self.starts()[-1])
        self.assertIn("gemini-4-neon-low", self.starts()[-1])

    def test_claude_trust_on_the_git_root_above_the_home_is_enough(self) -> None:
        self.write_config(config_text("Coder", "claude"))
        git(self.work, "init", "-q", "-b", "main")
        self.write_claude_trust(self.work)
        code, out, err = self.command("agent", "launch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["action"], "launch")
        self.assertNotEqual(self.home_of("Coder"), self.work)

    def test_stop_without_a_new_quit_line_logs_unknown(self) -> None:
        self.configure_stub("claude", startup_output=f"claude --model haiku --resume {OLD_UUID}\n")
        self.claude_up(quit_output="")
        code, _out, err = self.command("agent", "stop", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(self.log_lines()[-1].endswith("session=unknown"))
        self.assertNotIn(OLD_UUID, self.log_lines()[-1])


if __name__ == "__main__":
    unittest.main()
