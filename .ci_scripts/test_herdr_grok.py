#!/usr/bin/env python3
"""Grok live-screen regressions for R-FLEET-005, R-FLEET-013, and R-FLEET-042."""

from __future__ import annotations

import unittest

from herdr_test_support import FakeHerdr
from test_herdr_profiles import check, fixture
from test_herdr_queue import HerdrSendTestCase

from herdr_lib.errors import SendError
from herdr_lib.exit_codes import EXIT_BLOCKED, EXIT_BUSY, EXIT_SUCCESS

EMPTY = ("idle", "working", "welcome", "queued", "narrow_welcome", "narrow_working")
DRAFTS = ("typed", "multiline", "narrow_typed")
AGENTS = [{"pane_id": "w1:p1", "name": "coder", "agent": "grok"}]


class GrokProfileTests(unittest.TestCase):
    """Only captured empty framed inputs pass; drafts and dialogs fail closed."""

    def test_captured_empty_boxes_pass(self) -> None:
        for state in EMPTY:
            with self.subTest(state=state):
                check(fixture(f"grok_{state}"), "grok")

    def test_captured_drafts_refuse_as_typed_text(self) -> None:
        for state in DRAFTS:
            with self.subTest(state=state), self.assertRaises(SendError) as caught:
                check(fixture(f"grok_{state}"), "grok")
            self.assertEqual((caught.exception.exit_code, caught.exception.reason), (EXIT_BUSY, "typed_text"))

    def test_dialog_and_unknown_frame_refuse(self) -> None:
        screens = [fixture("grok_dialog"), fixture("grok_idle").replace("auto-review", "unknown-mode")]
        for screen in screens:
            with self.subTest(screen=screen), self.assertRaises(SendError) as caught:
                check(screen, "grok")
            self.assertEqual(caught.exception.exit_code, EXIT_BUSY)

    def test_unknown_placeholder_and_blank_first_line_with_continuation_refuse(self) -> None:
        screen = fixture("grok_idle")
        row = next(line for line in screen.splitlines() if "│ ❯" in line)
        for replacement in (row.replace("❯", "❯ unknown placeholder"), row + "\n  │ continuation draft │"):
            with self.subTest(replacement=replacement), self.assertRaises(SendError) as caught:
                check(screen.replace(row, replacement), "grok")
            self.assertEqual(caught.exception.reason, "typed_text")


class GrokDeliveryTests(HerdrSendTestCase):
    """Both tiers send once and refuse drafts or blocked state without pressing any extra key."""

    def test_both_tiers_deliver_idle_and_working_without_extra_enter(self) -> None:
        for tier, flags in ((1, ()), (2, ("--tui", "grok"))):
            for state in ("idle", "working"):
                with self.subTest(tier=tier, state=state):
                    herdr = FakeHerdr(agents=AGENTS, screens=[fixture(f"grok_{state}")], statuses=[state])
                    result, code = self.run_cmd(herdr, "prompt", "coder", "--from-role", "lead",
                                                "--text", f"probe {tier} {state}", *flags)
                    self.assertEqual((code, result["tier"]), (EXIT_SUCCESS, tier))
                    self.assertEqual(len(herdr.sent), 1)
                    self.assertEqual(herdr.sent[0][:2], ["agent", "prompt"] if tier == 1 else ["pane", "run"])
                    self.assertEqual(result["steer"]["method"], "none_verified")

    def test_both_tiers_refuse_drafts_and_blocked_state_without_sending(self) -> None:
        for flags in ((), ("--tui", "grok")):
            for state, screen, expected in (("idle", "typed", EXIT_BUSY), ("idle", "multiline", EXIT_BUSY),
                                            ("blocked", "dialog", EXIT_BLOCKED)):
                with self.subTest(flags=flags, state=state, screen=screen):
                    herdr = FakeHerdr(agents=AGENTS, screens=[fixture(f"grok_{screen}")], statuses=[state])
                    _, code = self.run_cmd(herdr, "prompt", "coder", "--from-role", "lead", "--text", "probe",
                                           "--wait", "0", "--no-handoff", *flags)
                    self.assertEqual(code, expected)
                    self.assertEqual(herdr.sent, [])


if __name__ == "__main__":
    unittest.main()
