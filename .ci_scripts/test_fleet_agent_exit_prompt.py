#!/usr/bin/env python3
"""A prompt Claude opens in answer to /exit stops a relaunch and a stop, and nothing answers it (R-FLEET-226)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from agent_fleet_test_support import lib
from fleet_agent_real_support import RealRunCase, config_text

agent_live = lib("agent_live")
kinds = lib("kinds")
Target = lib("agent_target").Target
QUIT_UUID = "551621dd-7cba-4094-8894-0ae0adc7c7fa"
# Made up around the words of the operator's report in issue 157; it is not a captured screen.
PROMPT = "Background work is running\n\n❯ 1. Exit anyway\n  2. Stay\n"


class ExitPromptTests(RealRunCase):
    """Real herdr and an inert Claude program that opens the prompt instead of exiting."""

    def claude_up(self, **stub) -> None:
        self.write_config(config_text("Coder", "claude"))
        self.configure_stub("claude", quit_output=f"claude\nclaude --model haiku --resume {QUIT_UUID}\n", **stub)
        self.start(kind="claude", name="Coder", session="")
        store = self.home / ".claude" / "projects" / lib("session_move").folder_slug(self.work / "agents" / "Coder")
        store.mkdir(parents=True)
        (store / f"{QUIT_UUID}.jsonl").write_text("transcript\n", encoding="utf-8")

    def assert_stopped_at_the_prompt(self, *argv: str) -> None:
        began = len(self.starts())
        code, out, err = self.command("agent", *argv)
        self.assertEqual(code, 1)
        for part in ("Coder is still running", self.pane, "Background work is running", "keep the session open",
                     "run this command again"):
            self.assertIn(part, err)
        self.assertEqual(self.shown(out)["last_step"], "exit sent")
        self.assertEqual([item["text"] for item in self.sends], ["/exit"])
        self.assertEqual(len(self.starts()), began)
        self.assertTrue([row for row in self.rows("agent") if row.get("agent") == "claude"])

    def test_a_relaunch_names_the_prompt_and_types_nothing_into_it(self) -> None:
        self.claude_up(exit_prompt=PROMPT)
        self.assert_stopped_at_the_prompt("relaunch", "Coder")

    def test_a_prompt_that_opens_after_the_exit_text_landed_is_still_seen(self) -> None:
        self.claude_up(exit_prompt=PROMPT, prompt_delay=1)
        self.assert_stopped_at_the_prompt("relaunch", "Coder", "--fresh")

    def test_a_stop_at_the_prompt_is_not_reported_as_stopped(self) -> None:
        self.claude_up(exit_prompt=PROMPT)
        self.assert_stopped_at_the_prompt("stop", "Coder")

    def test_a_transcript_that_quotes_the_prompt_does_not_stop_the_exit(self) -> None:
        rule = "─" * 30
        self.claude_up(screen=f"  Background work is running\n{rule}\n❯\n{rule}")
        code, out, err = self.command("agent", "relaunch", "Coder")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["session"], QUIT_UUID)


class ExitPromptDetectionTests(unittest.TestCase):
    """The blocked state is faked, because the inert program cannot open a real Claude dialog."""

    def shown(self, kind: str, state: str) -> str:
        loaded = kinds.load_kinds(None)
        target = Target(None, loaded, "Coder", {"kind": kind}, loaded[kind], None)
        live = SimpleNamespace(name="coder", kind=kind, pane="w1:p1", state=state)
        with mock.patch.object(agent_live, "visible", return_value=["reworded prompt"]), \
                mock.patch.object(agent_live, "seats", return_value=[live]):
            return agent_live.exit_prompt(None, target, live, [])

    def test_a_blocked_claude_seat_counts_when_the_words_do_not_match(self) -> None:
        self.assertIn("blocked", self.shown("claude", "blocked"))
        self.assertEqual(self.shown("claude", "idle"), "")

    def test_a_kind_without_the_field_is_never_at_a_prompt(self) -> None:
        self.assertEqual(self.shown("codex", "blocked"), "")


if __name__ == "__main__":
    unittest.main()
