#!/usr/bin/env python3
"""Offline tests of the TUI profiles against screen shapes seen on live herdr 0.9.5 panes."""

from __future__ import annotations

import unittest
from pathlib import Path

from herdr_test_support import FakeRunner

from herdr_lib.checks import (
    check_input_empty,
    input_region,
    is_reflow_tail,
    load_profiles,
    resolve_target,
    unknown_lines,
)
from herdr_lib.errors import SendError
from herdr_lib.exit_codes import EXIT_BUSY

RULE = "─" * 60

# Raw herdr captures (the last 15 lines of `herdr pane read --source visible`, live E2E run, Dec 2026).
FIXTURES = Path(__file__).parent / "fixtures" / "herdr_screens"


# Live Cursor captures while working (round 9, Dec 2026): a task row above the status bar, and a wrapped status bar.
CURSOR_R9 = ("cursor_working_task_row_113cols", "cursor_working_task_row_56cols", "cursor_working_no_task_row_56cols")


def fixture(name: str) -> str:
    """Return one captured screen."""
    return (FIXTURES / f"{name}.txt").read_text(encoding="utf-8")


CLAUDE_TITLED = "\n".join([
    "✻ Worked for 30s",
    "",
    RULE + " CONTROL ─",
    "❯ ",
    RULE,
    "  [projects] {Opus · medium} | ctx ━━╌╌╌╌╌╌╌╌ 15% | 7d 30%",
    "  ⏵⏵ auto mode on · 1 shell · ↓ to manage",
])

CURSOR_IDLE = "\n".join([
    "  REVIEW DONE",
    "",
    "  → Add a follow-up",
    "",
    "",
    "  [repo] (main) {Auto} | ctx ━━━━╌╌╌╌╌╌ 40% | models 85% used | api 95% used",
])

CURSOR_WORKING = "\n".join([
    " ⠠⠛ Thinking  86.28k tokens",
    "",
    "  → Add a follow-up" + " " * 60 + "ctrl+c to stop",
    "",
    "",
    "  [repo] {Auto} | ctx ━━━━━━━━╌╌ 89% | models 85% used | api 95% used",
])

CODEX_IDLE = "\n".join([
    "• Working (4h 00m 38s • esc to interrupt)",
    "",
    "",
    "› Ask Codex to do anything",
    "",
    "  GPT-6 medium · repo · main · Context 10% used · weekly 87% left · Main [default]",
    "  ← for agents · ? for shortcuts" + " " * 40 + "⚠ 2 warnings · f2 to view",
])


AGY_HINTS = [
    "Auto mode: edits & safe commands auto-approved (shift+tab to cycle)",
    "Plan mode: research & plan only (shift+tab to cycle)",
    "Accept-edits mode: file edits auto-approved (shift+tab to cycle)",
]


def agy_screen(input_row: str) -> str:
    """Build an agy screen whose framed input box holds one row."""
    return "\n".join([RULE, "> " + input_row, RULE, "? for shortcuts" + " " * 40 + "auto · Gemini 4 Neon · low"])


def check(screen: str, kind: str) -> None:
    """Run check_input_empty on one synthetic screen."""
    runner = FakeRunner()
    runner.add_response(screen)
    check_input_empty(runner, "w1:p1", kind, None)


class ResolveRealAgentShapeTest(unittest.TestCase):
    """herdr reports the TUI in "agent"; agent_session.kind is "id"."""

    def test_reads_kind_from_agent_field(self) -> None:
        runner = FakeRunner()
        runner.add_response({"result": {"agents": [{
            "pane_id": "w1:p1",
            "name": "reviewer",
            "agent": "cursor",
            "agent_session": {"agent": "cursor", "kind": "id", "source": "herdr:cursor"},
        }]}})
        self.assertEqual(resolve_target(runner, "reviewer", None, None)[2], "cursor")


class ProfileTest(unittest.TestCase):
    """Each profile accepts its real empty screen and refuses typed text."""

    def assert_busy(self, screen: str, kind: str) -> None:
        """Assert the screen is refused as busy."""
        with self.assertRaises(SendError) as ctx:
            check(screen, kind)
        self.assertEqual(ctx.exception.exit_code, EXIT_BUSY)

    def test_claude_titled_rule_is_a_frame(self) -> None:
        check(CLAUDE_TITLED, "claude")

    def test_claude_titled_rule_with_text_is_busy(self) -> None:
        self.assert_busy(CLAUDE_TITLED.replace("❯ ", "❯ /comp"), "claude")

    def test_cursor_idle_and_working_are_empty(self) -> None:
        check(CURSOR_IDLE, "cursor")
        check(CURSOR_WORKING, "cursor")

    def test_cursor_typed_text_is_busy(self) -> None:
        self.assert_busy(CURSOR_IDLE.replace("Add a follow-up", "fix the gate"), "cursor")

    def test_cursor_wrapped_text_below_prompt_is_busy(self) -> None:
        self.assert_busy(CURSOR_IDLE.replace("  → Add a follow-up\n", "  → first line\n  second line\n"), "cursor")

    def test_cursor_without_prompt_row_is_busy(self) -> None:
        self.assert_busy(CURSOR_IDLE.replace("  → Add a follow-up", ""), "cursor")

    def test_codex_placeholder_is_empty(self) -> None:
        check(CODEX_IDLE, "codex")

    def test_fresh_session_placeholders_are_empty(self) -> None:
        check(CLAUDE_TITLED.replace("❯ ", '❯ Try "write a test for <filepath>"'), "claude")
        check(CURSOR_IDLE.replace("Add a follow-up", "Plan, search, build anything"), "cursor")
        check(CODEX_IDLE.replace(" · repo · main · Context", " · Context"), "codex")

    def test_agy_mode_hints_are_empty(self) -> None:
        for hint in AGY_HINTS:
            check(agy_screen(hint), "agy")

    def test_agy_typed_text_is_busy(self) -> None:
        self.assert_busy(agy_screen("typed draft"), "agy")
        self.assert_busy(agy_screen(AGY_HINTS[0] + " and more"), "agy")

    def test_cursor_trust_dialog_is_busy(self) -> None:
        # herdr reported this pane idle; only the screen check stops the send.
        dialog = "\n".join([
            "  ╭" + "─" * 40 + "╮",
            "  │  ▶ [a] Trust this workspace" + " " * 12 + "│",
            "  │    [q] Quit" + " " * 28 + "│",
            "  ╰" + "─" * 40 + "╯",
        ])
        self.assert_busy(dialog, "cursor")

    def test_codex_typed_text_is_busy(self) -> None:
        self.assert_busy(CODEX_IDLE.replace("Ask Codex to do anything", "run the tests"), "codex")

    def test_codex_unverified_placeholder_is_busy(self) -> None:
        self.assert_busy(CODEX_IDLE.replace("Ask Codex to do anything", "Explain this codebase"), "codex")

    def test_codex_transcript_prompt_above_uses_last_row(self) -> None:
        self.assert_busy("› earlier message\n" + CODEX_IDLE.replace("› Ask Codex to do anything", "› typed"), "codex")
        check("› earlier message\nreply text\n" + CODEX_IDLE, "codex")


class CapturedScreenTest(unittest.TestCase):
    """Live captures the profiles once misread (R8)."""

    assert_busy = ProfileTest.assert_busy

    def test_pi_working_with_empty_box_is_empty(self) -> None:
        check(fixture("a_pi_working"), "pi")

    def test_pi_working_with_text_in_the_real_box_is_busy(self) -> None:
        screen = fixture("a_pi_working")
        working = next(line for line in screen.splitlines() if " Working " in line)
        self.assert_busy(screen.replace(working + "\n\n", working + "\n> half typed\n"), "pi")

    def test_pi_idle_is_empty(self) -> None:
        check(fixture("b_pi_idle"), "pi")

    def test_codex_wrapped_footer_is_empty(self) -> None:
        check(fixture("c_codex_57cols_idle"), "codex")
        check(fixture("c2_codex_57cols_working"), "codex")

    def assert_typed(self, screen: str, kind: str, reason: str = "typed_text") -> None:
        """Assert the screen is refused as busy for the given reason, typed text by default."""
        with self.assertRaises(SendError) as ctx:
            check(screen, kind)
        self.assertEqual(ctx.exception.exit_code, EXIT_BUSY)
        self.assertEqual(ctx.exception.reason, reason)

    def test_codex_narrow_typed_text_is_busy(self) -> None:
        for name in ("c_codex_57cols_idle", "c2_codex_57cols_working"):
            self.assert_typed(fixture(name).replace("Ask Codex to do anything", "run the tests"), "codex")
            # Below the footer with an empty prompt row, an unknown wrap line is chrome the profile does not know.
            self.assert_typed(fixture(name).replace("  left\n", "  left alone\n"), "codex", "unrecognized_chrome")

    def test_codex_wrap_tail_directly_under_the_prompt_row_is_typed(self) -> None:
        for tail in ("left", "5% left"):
            screen = fixture("c_codex_57cols_idle").replace("› Ask Codex to do anything\n", f"›\n  {tail}\n")
            self.assert_typed(screen, "codex")

    def test_codex_footer_shapes_away_from_the_trailing_block_are_typed(self) -> None:
        under_prompt = ["›", "  gpt-5 high · Context 5% used", "  left"]
        stacked = ["› ", "  gpt-5.1 high · Context 9% used · ~/x", "  5% left", "",
                   "  gpt-5 high · Context 5% used", "  left"]
        for screen in (under_prompt, stacked):
            self.assert_typed("\n".join(screen), "codex")

    def test_cursor_working_task_row_and_wrapped_footer_are_empty(self) -> None:
        for name in CURSOR_R9:
            check(fixture(name), "cursor")

    def test_cursor_reflow_frames_refuse_and_steady_frame_is_empty(self) -> None:
        profile = load_profiles()["cursor"]
        for name in ("cursor_reflow_a", "cursor_reflow_b"):
            with self.subTest(name):
                self.assert_typed(fixture(name), "cursor")
                lines = fixture(name).splitlines()
                unknown = unknown_lines(input_region(lines, profile), profile)
                self.assertTrue(is_reflow_tail(unknown, profile))
        check(fixture("cursor_steady_57cols"), "cursor")
        self.assertFalse(is_reflow_tail(["  ctrl+c to stop"], profile))
        self.assertFalse(is_reflow_tail(["ctrl+c to st", "opx"], profile))
        self.assertFalse(is_reflow_tail(["ctrl", "c"], load_profiles()["codex"]))

    def test_cursor_footer_shapes_away_from_the_trailing_block_are_typed(self) -> None:
        footer = "  [work] {Auto} | ctx ━╌╌╌ 8% | models 16% used"
        self.assert_typed("  →\n  2 tasks\n", "cursor")
        self.assert_typed("\n".join(["  →", "  1 task", footer, "", footer]), "cursor")
        self.assert_typed("\n".join(["  →", footer.removesuffix(" used"), "  used"]), "cursor")


if __name__ == "__main__":
    unittest.main()
