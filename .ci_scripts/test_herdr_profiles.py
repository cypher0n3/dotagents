#!/usr/bin/env python3
"""Offline tests of the TUI profiles against screen shapes seen on live herdr 0.9.5 panes."""

from __future__ import annotations

import unittest
from pathlib import Path

from herdr_test_support import FakeRunner, check_screen

from herdr_lib.checks import (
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


def relabel(screen: str, old: str, new: str) -> str:
    """Swap a label on the box borders, as a TUI redraws it: the dash run before the label shrinks or grows so the
    border keeps its width. Other lines get a plain replace."""
    lines = []
    for line in screen.split("\n"):
        at = line.find(old)
        if at < 0 or line.lstrip()[:1] not in "╭╰─━":
            lines.append(line.replace(old, new))
            continue
        cut = line.rfind("─", 0, at) + 1
        grow = len(old) - len(new)
        head = line[:cut] + "─" * grow if grow >= 0 else line[:cut + grow]
        lines.append(head + line[cut:].replace(old, new, 1))
    return "\n".join(lines)


def fixture(name: str) -> str:
    """Return one captured screen."""
    return (FIXTURES / f"{name}.txt").read_text(encoding="utf-8")


CLAUDE_TITLED = "\n".join([
    "✻ Worked for 30s",
    "",
    RULE[:-10] + " worker ─",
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
            check_screen(screen, kind)
        self.assertEqual(ctx.exception.exit_code, EXIT_BUSY)

    def test_claude_titled_rule_is_a_frame(self) -> None:
        check_screen(CLAUDE_TITLED, "claude")

    def test_claude_titled_rule_with_text_is_busy(self) -> None:
        self.assert_busy(CLAUDE_TITLED.replace("❯ ", "❯ /comp"), "claude")

    def test_cursor_idle_and_working_are_empty(self) -> None:
        check_screen(CURSOR_IDLE, "cursor")
        check_screen(CURSOR_WORKING, "cursor")

    def test_cursor_typed_text_is_busy(self) -> None:
        self.assert_busy(CURSOR_IDLE.replace("Add a follow-up", "fix the gate"), "cursor")

    def test_cursor_wrapped_text_below_prompt_is_busy(self) -> None:
        self.assert_busy(CURSOR_IDLE.replace("  → Add a follow-up\n", "  → first line\n  second line\n"), "cursor")

    def test_cursor_without_prompt_row_is_busy(self) -> None:
        self.assert_busy(CURSOR_IDLE.replace("  → Add a follow-up", ""), "cursor")

    def test_codex_placeholder_is_empty(self) -> None:
        check_screen(CODEX_IDLE, "codex")

    def test_fresh_session_placeholders_are_empty(self) -> None:
        check_screen(CLAUDE_TITLED.replace("❯ ", '❯ Try "write a test for <filepath>"'), "claude")
        check_screen(CURSOR_IDLE.replace("Add a follow-up", "Plan, search, build anything"), "cursor")
        check_screen(CODEX_IDLE.replace(" · repo · main · Context", " · Context"), "codex")

    def test_agy_mode_hints_are_empty(self) -> None:
        for hint in AGY_HINTS:
            check_screen(agy_screen(hint), "agy")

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
        check_screen("› earlier message\nreply text\n" + CODEX_IDLE, "codex")


class CapturedScreenTest(unittest.TestCase):
    """Live captures the profiles once misread (R8)."""

    assert_busy = ProfileTest.assert_busy

    def test_pi_working_with_empty_box_is_empty(self) -> None:
        check_screen(fixture("a_pi_working"), "pi")

    def test_pi_working_with_text_in_the_real_box_is_busy(self) -> None:
        screen = fixture("a_pi_working")
        working = next(line for line in screen.splitlines() if " Working " in line)
        self.assert_busy(screen.replace(working + "\n\n", working + "\n> half typed\n"), "pi")

    def test_pi_idle_is_empty(self) -> None:
        check_screen(fixture("b_pi_idle"), "pi")

    def test_codex_wrapped_footer_is_empty(self) -> None:
        check_screen(fixture("c_codex_57cols_idle"), "codex")
        check_screen(fixture("c2_codex_57cols_working"), "codex")

    def assert_typed(self, screen: str, kind: str, reason: str = "typed_text") -> None:
        """Assert the screen is refused as busy for the given reason, typed text by default."""
        with self.assertRaises(SendError) as ctx:
            check_screen(screen, kind)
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
            check_screen(fixture(name), "cursor")

    def test_cursor_reflow_frames_refuse_and_steady_frame_is_empty(self) -> None:
        profile = load_profiles()["cursor"]
        for name in ("cursor_reflow_a", "cursor_reflow_b"):
            with self.subTest(name):
                self.assert_typed(fixture(name), "cursor")
                lines = fixture(name).splitlines()
                unknown = unknown_lines(input_region(lines, profile), profile)
                self.assertTrue(is_reflow_tail(unknown, profile))
        check_screen(fixture("cursor_steady_57cols"), "cursor")
        self.assertFalse(is_reflow_tail(["  ctrl+c to stop"], profile))
        self.assertFalse(is_reflow_tail(["ctrl+c to st", "opx"], profile))
        self.assertFalse(is_reflow_tail(["ctrl", "c"], load_profiles()["codex"]))

    def test_cursor_footer_shapes_away_from_the_trailing_block_are_typed(self) -> None:
        footer = "  [work] {Auto} | ctx ━╌╌╌ 8% | models 16% used"
        self.assert_typed("  →\n  2 tasks\n", "cursor")
        self.assert_typed("\n".join(["  →", "  1 task", footer, "", footer]), "cursor")
        self.assert_typed("\n".join(["  →", footer.removesuffix(" used"), "  used"]), "cursor")


def framed(kind: str, top: str, row: str) -> str:
    """Build a screen whose input box sits between the given top rule and a plain rule, as kind draws it."""
    prompt = {"agy": "> ", "xorc": "> "}.get(kind, "❯ ")
    return "\n".join(["reply text", "", top, prompt + row, "─" * len(top), "status line"])


class ShapeNotWordingTest(unittest.TestCase):
    """Rules and footers match by shape, so reworded chrome still reads empty; typed text still refuses."""

    assert_typed = CapturedScreenTest.assert_typed

    TOPS = (RULE, "── ⠼ Compacting history (2/5) " + RULE, RULE + " new-session ─", "━" * 30 + " any label · 3s ━━")

    def test_any_labelled_rule_frames_the_box_for_every_rule_kind(self) -> None:
        for kind in ("claude", "agy", "pi", "xorc"):
            for top in self.TOPS:
                with self.subTest(kind=kind, top=top):
                    check_screen(framed(kind, top, ""), kind)
                    self.assert_typed(framed(kind, top, "half typed"), kind)

    def test_text_with_a_rule_run_inside_is_not_a_rule(self) -> None:
        screen = "\n".join([RULE, "❯ draft " + "─" * 30 + " more", RULE])
        self.assert_typed(screen, "claude")
        self.assert_typed("\n".join(["note " + "=" * 30 + " end", "❯ ", "status"]), "claude", "no_input_frame")

    def test_grok_bottom_border_takes_any_label(self) -> None:
        for label in ("Grok 9 (max)", "Grok X.X (high) · new-mode", "Nova 1 [fast]"):
            with self.subTest(label=label):
                screen = relabel(fixture("grok_idle"), "Grok X.X (high) · auto-review", label)
                check_screen(screen, "grok")
                self.assert_typed(screen.replace("│ ❯ ", "│ ❯ draft", 1).replace("draft    ", "draft", 1), "grok")

    def test_codex_reworded_footer_is_chrome_but_typed_text_refuses(self) -> None:
        reworded = CODEX_IDLE.replace("repo · main", "new piece · 4k tokens").replace(
            "← for agents · ? for shortcuts", "← for agents · ? help · tab to queue")
        check_screen(reworded, "codex")
        self.assert_typed(reworded.replace("Ask Codex to do anything", "run the tests"), "codex")
        narrow = fixture("c2_codex_57cols_working").replace("weekly 87%", "budget 3% spent ·")
        check_screen(narrow, "codex")
        self.assert_typed(narrow.replace("Ask Codex to do anything", "run the tests"), "codex")

    def test_cursor_reworded_status_bar_is_chrome_but_typed_text_refuses(self) -> None:
        reworded = CURSOR_IDLE.replace("api 95% used", "quota 85% | tokens 12k")
        check_screen(reworded, "cursor")
        self.assert_typed(reworded.replace("Add a follow-up", "fix the gate"), "cursor")
        narrow = fixture("cursor_working_task_row_56cols").replace("{Auto}", "{Auto} | quota 4%").replace(
            "  1 task\n", "  2 tasks\n")
        check_screen(narrow, "cursor")
        self.assert_typed(narrow.replace("Add a follow-up", "fix the gate"), "cursor")

    def test_probe_drafts_refuse(self) -> None:
        """Typed text shaped like a rule, a status line, or a footer piece never reads as empty."""
        rule = "─" * 80
        probes = [
            ("claude", [rule, "❯ Title", "  ====================", "  ", rule, "  ? for shortcuts"]),
            ("claude", [rule, "❯ notes", "  ──────────────────── end", "", rule]),
            ("pi", [rule, "Context: 90% of the time it fails", rule]),
            ("pi", [rule, "see below", rule, "==================== x", "", " ", rule]),
            ("codex", ["› ", "", "a · b", "word"]),
            ("cursor", ["→ ", "", "x | y", "used"]),
            ("codex", ["› ", "", "← my note", ""]),
            ("cursor", ["→ ", "", "3 bugs", ""]),
        ]
        for kind, lines in probes:
            with self.subTest(kind=kind, lines=lines), self.assertRaises(SendError) as ctx:
                check_screen("\n".join(lines), kind)
            self.assertIn(ctx.exception.reason, ("typed_text", "unrecognized_chrome", "no_input_frame"))

    def test_agy_reworded_mode_hint_is_empty_but_typed_text_refuses(self) -> None:
        hint = "Review mode: every edit needs approval (shift+tab to cycle)"
        check_screen(agy_screen(hint), "agy")
        self.assert_typed(agy_screen(hint + " and more"), "agy")
        self.assert_typed(agy_screen("fix mode: please"), "agy")


if __name__ == "__main__":
    unittest.main()
