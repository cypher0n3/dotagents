#!/usr/bin/env python3
"""Goal-mode Codex sends accept verified empty inputs and keep the safety gates closed."""

from __future__ import annotations

import unittest

from herdr_test_support import FakeHerdr, HerdrSendTestCase, headed
from test_herdr_profiles import fixture

from herdr_lib.exit_codes import EXIT_BLOCKED, EXIT_BUSY, EXIT_SUCCESS, EXIT_WORKING_REFUSED

CAPTURES = ("codex-goal-working", "codex-goal-achieved")
AGENTS = [{"pane_id": "w1:p1", "name": "coder", "agent": "codex"}]


class CodexGoalTest(HerdrSendTestCase):
    """Exercise actual prompt delivery with captured goal footers, never a live seat."""

    def prompt(self, screen: str, *extra: str, status: str = "working") -> tuple:
        """Send once with handoff disabled, exposing refusals without starting any process."""
        herdr = FakeHerdr(agents=AGENTS, screens=[screen], statuses=[status])
        report, code = self.run_cmd(herdr, "prompt", "coder", "--text", "goal update", "--from", "lead",
                                    "--wait", "0", "--no-handoff", *extra)
        return herdr, report, code

    def test_working_goal_captures_receive_tier_one_send(self) -> None:
        for name in CAPTURES:
            with self.subTest(name=name):
                herdr, report, code = self.prompt(fixture(name))
                self.assertEqual((code, report["result"], report["tier"]), (EXIT_SUCCESS, "sent", 1), report)
                self.assertEqual(herdr.sent, [["agent", "prompt", "w1:p1", headed("goal update")]])
                self.assertEqual(report["status_at_return"]["agent_status"], "working")

    def test_goal_footer_durations_and_optional_warnings_receive_tier_two_send(self) -> None:
        for name, goal in zip(CAPTURES, ("Pursuing goal", "Goal achieved")):
            for duration in ("7m", "14m", "1h 5m", "1h", "30s", "1h 5m 30s"):
                for warnings in ("", " · ⚠ 2 warnings · f2 to view"):
                    with self.subTest(name=name, duration=duration, warnings=warnings):
                        screen = fixture(name).splitlines()
                        screen[-1] = f"  ← for agents · ? for shortcuts    {goal} ({duration}){warnings}"
                        herdr, report, code = self.prompt("\n".join(screen), "--tui", "codex")
                        self.assertEqual((code, report["result"], report["tier"]), (EXIT_SUCCESS, "sent", 2), report)
                        self.assertEqual(herdr.sent, [["pane", "run", "w1:p1", headed("goal update")]])

    def test_reworded_goal_footer_receives_send(self) -> None:
        for name in CAPTURES:
            original = fixture(name)
            for screen in (original.rstrip() + " extra text", original.replace(" (", " unknown ("),
                           original.replace("m)", "minutes)")):
                with self.subTest(name=name, screen=screen):
                    herdr, report, code = self.prompt(screen)
                    self.assertEqual((code, report["result"]), (EXIT_SUCCESS, "sent"), report)

    def test_typed_text_and_unknown_footer_refuse(self) -> None:
        for name in CAPTURES:
            original = fixture(name)
            cases = [
                (original.replace("Ask Codex to do anything", "unfinished draft"), "typed_text"),
                (original.replace("› Ask Codex to do anything", "›\n  continuation"), "typed_text"),
                (original.rstrip() + "\n  a new status row", "unrecognized_chrome"),
            ]
            for screen, reason in cases:
                with self.subTest(name=name, reason=reason, screen=screen):
                    herdr, report, code = self.prompt(screen)
                    self.assertEqual(code, EXIT_BUSY, report)
                    self.assertEqual(report["last_refusal"]["reason"], reason)
                    self.assertEqual(herdr.sent, [])

    def test_blocked_goal_dialog_refuses(self) -> None:
        herdr, report, code = self.prompt(fixture(CAPTURES[0]), status="blocked")
        self.assertEqual(code, EXIT_BLOCKED, report)
        self.assertEqual(herdr.sent, [])

    def test_unknown_footer_raw_fallback_still_refuses_working_seat(self) -> None:
        screen = fixture(CAPTURES[0]).rstrip() + "\n  unknown footer"
        herdr, report, code = self.prompt(screen, "--tui", "codex", "--raw-fallback")
        self.assertEqual(code, EXIT_WORKING_REFUSED, report)
        self.assertEqual(herdr.sent, [])


if __name__ == "__main__":
    unittest.main()
