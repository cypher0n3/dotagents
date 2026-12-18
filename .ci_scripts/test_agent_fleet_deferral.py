#!/usr/bin/env python3
"""Tests for input-box deferral, the informational focused flag, and approval dialogs (R-FLEET-048, R-FLEET-049)."""

from __future__ import annotations

import unittest

import test_agent_fleet_noidle as noidle_tests
from agent_fleet_test_support import RULE, agent

WINDOW = noidle_tests.WINDOW

APPROVAL_DIALOG = "Allow this command to run?\n> 1. Yes\n  2. No\n"


class CaptainLadderTests(noidle_tests.LadderCase):
    def setUp(self) -> None:
        super().setUp()
        self.board([])

    def cards(self, command: str) -> list[list[str]]:
        return [call for call in self.world.calls if call[2:3] == [command] and "no-idle:captain" in call]


class FocusedTests(CaptainLadderTests):
    def test_focused_is_logged_on_a_deferral_and_never_defers_alone(self) -> None:
        self.world.agents[0] = agent("w1:p1", "captain", status="idle", focused=True)
        self.world.screens["w1:p1"] = f"{RULE}\n> half typed\n{RULE}\n"
        self.tick()
        self.assertEqual((self.last()["skip_reason"], self.last()["focused"]), ("input-not-empty", True))
        del self.world.screens["w1:p1"]
        self.tick(1)
        self.assertEqual((self.last()["decision"], self.last()["focused"]), ("wake", True))

    def test_an_unfocused_pane_logs_focused_false(self) -> None:
        self.tick()
        self.assertIs(self.last()["focused"], False)


class DeferralIsNeverAMissTests(CaptainLadderTests):
    def test_a_captain_deferred_for_windows_takes_no_miss(self) -> None:
        self.world.screens["w1:p1"] = f"{RULE}\n> half typed\n{RULE}\n"
        for _ in range(3):
            self.tick(WINDOW)
        self.assertEqual(self.events("captain"), [])
        self.assertEqual(self.world.prompts(), [])
        self.assertTrue(all(entry.get("skip_reason") != "no-idle" for entry in self.decisions()))


class ApprovalDialogTests(CaptainLadderTests):
    def herdr_writes(self) -> list[list[str]]:
        return [call for call in self.world.herdr_calls if call[:2] in (["pane", "send"], ["pane", "keys"])
                or "send-keys" in call]

    def test_an_approval_dialog_is_skipped_as_blocked_and_never_answered(self) -> None:
        self.world.agents[0] = agent("w1:p1", "captain", status="blocked")
        self.world.screens["w1:p1"] = APPROVAL_DIALOG
        for _ in range(3):
            self.tick(WINDOW)
        reasons = {entry["skip_reason"] for entry in self.decisions() if entry["decision"] == "skip"}
        self.assertIn("captain-blocked", reasons)
        self.assertEqual(len(self.cards("add")), 1)
        self.assertEqual(self.world.prompts(), [])
        self.assertEqual(self.herdr_writes(), [])

    def test_a_dialog_held_through_a_window_goes_to_the_operator_by_card(self) -> None:
        self.tick()
        self.world.agents[0] = agent("w1:p1", "captain", status="blocked")
        self.world.screens["w1:p1"] = APPROVAL_DIALOG
        self.tick(1)
        self.tick(WINDOW)
        self.assertEqual(self.events("captain")[-1], "MISS 1 captain backlog-review: operator")
        self.assertEqual(len(self.cards("add")), 1)
        self.assertEqual(len(self.world.prompts()), 1)
        self.assertEqual(self.herdr_writes(), [])


if __name__ == "__main__":
    unittest.main()
