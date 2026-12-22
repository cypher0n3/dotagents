#!/usr/bin/env python3
"""Grok live-screen regressions for R-FLEET-005, R-FLEET-013, and R-FLEET-042."""

from __future__ import annotations

import unittest

from herdr_test_support import FakeHerdr, HerdrSendTestCase, check_screen
from test_herdr_profiles import fixture

from herdr_lib.checks import check_raw_screen
from herdr_lib.errors import SendError
from herdr_lib.exit_codes import EXIT_BLOCKED, EXIT_BUSY, EXIT_SUCCESS

EMPTY = ("idle", "working", "welcome", "narrow_welcome", "narrow_working")
# Captured live on grok 2.0.25, 2026-12-22: a --trust launch, a resume, and a seat named with /rename.
LIVE_EMPTY = ("launch_ready", "resume_ready", "named_idle", "named_working", "named_done")
DRAFTS = ("typed", "multiline", "narrow_typed")
MODES = ("normal", "plan", "ask", "auto-review", "always-approve")
EFFORTS = ("low", "medium", "high", "xhigh")
AGENTS = [{"pane_id": "w1:p1", "name": "coder", "agent": "grok"}]


class GrokProfileTests(unittest.TestCase):
    """Only captured empty framed inputs pass; drafts and dialogs fail closed."""

    def test_captured_empty_boxes_pass(self) -> None:
        for state in EMPTY:
            with self.subTest(state=state):
                check_screen(fixture(f"grok_{state}"), "grok")

    def test_captured_modes_and_efforts_accept_empty_and_refuse_drafts(self) -> None:
        for group, names in (("mode", MODES), ("effort", EFFORTS)):
            for name in names:
                with self.subTest(group=group, name=name):
                    check_screen(fixture(f"grok_{group}_{name}_empty"), "grok")
                    with self.assertRaises(SendError) as caught:
                        check_screen(fixture(f"grok_{group}_{name}_draft"), "grok")
                    self.assertEqual(caught.exception.reason, "typed_text")

    def test_all_supported_mode_effort_combinations_are_safe_only_when_empty(self) -> None:
        for mode in MODES:
            for effort in EFFORTS:
                with self.subTest(mode=mode, effort=effort):
                    for state in ("empty", "draft"):
                        screen = fixture(f"grok_mode_{mode}_{state}").replace("(high)", f"({effort})")
                        if state == "empty":
                            check_screen(screen, "grok")
                        else:
                            with self.assertRaises(SendError) as caught:
                                check_screen(screen, "grok")
                            self.assertEqual(caught.exception.reason, "typed_text")

    def test_undocumented_efforts_remain_unrecognized(self) -> None:
        for effort in ("none", "minimal", "max", "ultra"):
            with self.subTest(effort=effort), self.assertRaises(SendError) as caught:
                check_screen(fixture("grok_idle").replace("(high)", f"({effort})"), "grok")
            self.assertEqual(caught.exception.reason, "no_input_frame")

    def test_queued_input_and_send_now_hint_refuse(self) -> None:
        screen = fixture("grok_queued")
        for marker in (None, "▾ Queued", "Enter:send now"):
            cropped = "\n".join(line for line in screen.splitlines() if marker is None or marker not in line)
            with self.subTest(marker=marker):
                with self.assertRaises(SendError) as caught:
                    check_screen(cropped, "grok")
                self.assertEqual((caught.exception.exit_code, caught.exception.reason), (EXIT_BUSY, "unsafe_submit"))

    def test_raw_screen_check_also_refuses_the_queued_capture(self) -> None:
        with self.assertRaises(SendError) as caught:
            check_raw_screen(fixture("grok_queued").splitlines(), "grok")
        self.assertEqual(caught.exception.reason, "unsafe_submit")

    def test_captured_drafts_refuse_as_typed_text(self) -> None:
        for state in DRAFTS:
            with self.subTest(state=state), self.assertRaises(SendError) as caught:
                check_screen(fixture(f"grok_{state}"), "grok")
            self.assertEqual((caught.exception.exit_code, caught.exception.reason), (EXIT_BUSY, "typed_text"))

    def test_dialog_and_unknown_frame_refuse(self) -> None:
        screens = [fixture("grok_dialog"), fixture("grok_idle").replace("auto-review", "unknown-mode")]
        for screen in screens:
            with self.subTest(screen=screen), self.assertRaises(SendError) as caught:
                check_screen(screen, "grok")
            self.assertEqual(caught.exception.exit_code, EXIT_BUSY)

    def test_live_launch_resume_and_named_boxes_pass(self) -> None:
        for state in LIVE_EMPTY:
            with self.subTest(state=state):
                check_screen(fixture(f"grok_{state}"), "grok")

    def test_live_named_draft_refuses_as_typed_text(self) -> None:
        with self.assertRaises(SendError) as caught:
            check_screen(fixture("grok_named_typed"), "grok")
        self.assertEqual(caught.exception.reason, "typed_text")

    def test_box_characters_that_are_not_a_full_top_border_are_not_a_frame(self) -> None:
        screen = fixture("grok_named_idle")
        top = next(line for line in screen.splitlines() if "GrokSmoke ─╮" in line)
        for replacement in ("  ❯ " + top.strip(), "  ╭── GrokSmoke ─╮", top.replace(" GrokSmoke ─╮", " ─╮")):
            with self.subTest(replacement=replacement), self.assertRaises(SendError) as caught:
                check_screen(screen.replace(top, replacement), "grok")
            self.assertEqual(caught.exception.reason, "no_input_frame")

    def test_unknown_placeholder_and_blank_first_line_with_continuation_refuse(self) -> None:
        screen = fixture("grok_idle")
        row = next(line for line in screen.splitlines() if "│ ❯" in line)
        for replacement in (row.replace("❯", "❯ unknown placeholder"), row + "\n  │ continuation draft │"):
            with self.subTest(replacement=replacement), self.assertRaises(SendError) as caught:
                check_screen(screen.replace(row, replacement), "grok")
            self.assertEqual(caught.exception.reason, "typed_text")


class GrokDeliveryTests(HerdrSendTestCase):
    """Both tiers send once and refuse drafts or blocked state without pressing any extra key."""

    def test_both_tiers_deliver_idle_and_working_without_extra_enter(self) -> None:
        for tier, flags in ((1, ()), (2, ("--tui", "grok"))):
            for state in ("idle", "working"):
                with self.subTest(tier=tier, state=state):
                    herdr = FakeHerdr(agents=AGENTS, screens=[fixture(f"grok_{state}")], statuses=[state])
                    result, code = self.run_cmd(herdr, "prompt", "coder", "--from", "lead",
                                                "--text", f"probe {tier} {state}", *flags)
                    self.assertEqual((code, result["tier"]), (EXIT_SUCCESS, tier))
                    self.assertEqual(len(herdr.sent), 1)
                    self.assertEqual(herdr.sent[0][:2], ["agent", "prompt"] if tier == 1 else ["pane", "run"])
                    self.assertEqual(result["steer"]["method"], "none_verified")

    def test_queued_screen_refuses_both_tiers_without_sending(self) -> None:
        for flags in ((), ("--tui", "grok"), ("--tui", "grok", "--raw-fallback")):
            for state in ("idle", "working"):
                with self.subTest(flags=flags, state=state):
                    herdr = FakeHerdr(agents=AGENTS, screens=[fixture("grok_queued")], statuses=[state])
                    result, code = self.run_cmd(herdr, "prompt", "coder", "--from", "lead", "--text", "probe",
                                                "--wait", "0", "--no-handoff", *flags)
                    self.assertEqual(code, EXIT_BUSY)
                    self.assertEqual(result["last_refusal"]["reason"], "unsafe_submit")
                    self.assertEqual(herdr.sent, [])

    def test_both_tiers_refuse_drafts_and_blocked_state_without_sending(self) -> None:
        for flags in ((), ("--tui", "grok")):
            for state, screen, expected in (("idle", "typed", EXIT_BUSY), ("idle", "multiline", EXIT_BUSY),
                                            ("blocked", "dialog", EXIT_BLOCKED)):
                with self.subTest(flags=flags, state=state, screen=screen):
                    herdr = FakeHerdr(agents=AGENTS, screens=[fixture(f"grok_{screen}")], statuses=[state])
                    _, code = self.run_cmd(herdr, "prompt", "coder", "--from", "lead", "--text", "probe",
                                           "--wait", "0", "--no-handoff", *flags)
                    self.assertEqual(code, expected)
                    self.assertEqual(herdr.sent, [])


if __name__ == "__main__":
    unittest.main()
