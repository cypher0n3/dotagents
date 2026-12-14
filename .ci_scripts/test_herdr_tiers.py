#!/usr/bin/env python3
"""Tests for the three send tiers, the Dec 2026 profile samples, and pending pane-key normalization."""

from __future__ import annotations

import unittest
from pathlib import Path

from herdr_test_support import EMPTY_SCREEN, TYPED_SCREEN, FakeHerdr, FakeRunner
from test_herdr_queue import HerdrSendTestCase, headed

from herdr_lib import pending
from herdr_lib.checks import check_input_empty, check_raw_screen
from herdr_lib.errors import SendError
from herdr_lib.exit_codes import EXIT_BUSY, EXIT_SUCCESS, EXIT_TARGET_ERROR, EXIT_WORKING_REFUSED

# Live samples from the Q3 fleet check (2026-12-11).
CURSOR_STATUS_NO_API = "[q3-fleet-check] (master) {Auto} | ctx ━╌╌╌╌╌╌╌╌╌ 6% | models 10% used"
CODEX_STATUS = "GPT-6.1-Sol medium · q3-fleet-check · master · Context 2% used · weekly 63% left"
CURSOR_SCREEN = "\n".join(["  done", "", "  → Add a follow-up", "", "", "  " + CURSOR_STATUS_NO_API])
CURSOR_ODD_BAR = CURSOR_SCREEN.replace(CURSOR_STATUS_NO_API, "[repo] {Auto} | a status bar from a newer cursor")
CODEX_SCREEN = "\n".join(["› Ask Codex to do anything", "", "  " + CODEX_STATUS,
                          "  ← for agents · ? for shortcuts"])
CURSOR_AGENT = [{"pane_id": "w1:p1", "name": "coder", "agent": "cursor"}]
CODEX_AGENT = [{"pane_id": "w1:p1", "name": "coder", "agent": "codex"}]
CODEX_CONTINUATION = ["history", "› ", "  rm -rf build please", "", "gpt-5 high · Context 10% used",
                      "← for agents · ? for shortcuts"]


def check(screen: str, kind: str) -> None:
    """Run check_input_empty on one screen."""
    runner = FakeRunner()
    runner.add_response(screen)
    check_input_empty(runner, "w1:p1", kind, None)


class LiveSampleProfileTest(unittest.TestCase):
    """The Q3 status-bar samples read as empty; the profiles still refuse typed text."""

    def test_cursor_status_bar_without_api_part_is_empty(self) -> None:
        check(CURSOR_SCREEN, "cursor")

    def test_cursor_status_bar_with_api_part_is_still_empty(self) -> None:
        check(CURSOR_SCREEN.replace("10% used", "10% used | api 95% used"), "cursor")

    def test_cursor_typed_text_is_still_typed_text(self) -> None:
        with self.assertRaises(SendError) as ctx:
            check(CURSOR_SCREEN.replace("Add a follow-up", "half typed"), "cursor")
        self.assertEqual(ctx.exception.reason, "typed_text")

    def test_codex_sample_is_empty(self) -> None:
        check(CODEX_SCREEN, "codex")

    def test_unknown_line_below_an_empty_prompt_row_is_unrecognized_chrome(self) -> None:
        with self.assertRaises(SendError) as ctx:
            check(CURSOR_ODD_BAR, "cursor")
        self.assertEqual((ctx.exception.exit_code, ctx.exception.reason), (EXIT_BUSY, "unrecognized_chrome"))

    def test_continuation_line_below_an_empty_prompt_row_is_typed_text(self) -> None:
        with self.assertRaises(SendError) as ctx:
            check("\n".join(CODEX_CONTINUATION), "codex")
        self.assertEqual((ctx.exception.exit_code, ctx.exception.reason), (EXIT_BUSY, "typed_text"))

    def test_framed_profile_never_reports_unrecognized_chrome(self) -> None:
        with self.assertRaises(SendError) as ctx:
            check(TYPED_SCREEN, "claude")
        self.assertEqual(ctx.exception.reason, "typed_text")


class RawScreenTest(unittest.TestCase):
    """Tier 3 screen check: refuses identified typed text and danger signs, ignores profile mismatch."""

    def assert_refused(self, screen: str, tui: str, reason: str) -> None:
        """Assert the raw screen check refuses with reason."""
        with self.assertRaises(SendError) as ctx:
            check_raw_screen(screen.splitlines(), tui)
        self.assertEqual(ctx.exception.reason, reason)

    def test_profile_mismatch_passes(self) -> None:
        check_raw_screen(CURSOR_ODD_BAR.splitlines(), "cursor")
        check_raw_screen(["no prompt row here"], "cursor")
        check_raw_screen(["anything"], "no-such-profile")

    def test_identified_typed_text_refuses(self) -> None:
        self.assert_refused(CURSOR_ODD_BAR.replace("Add a follow-up", "draft"), "cursor", "typed_text")

    def test_continuation_line_refuses(self) -> None:
        self.assert_refused("\n".join(CODEX_CONTINUATION), "codex", "typed_text")

    def test_danger_signs_refuse(self) -> None:
        for line in ("• Working (11s • esc to interrupt)", "→ Add a follow-up        ctrl+c to stop",
                     "• Messages to be submitted after next tool call", "Press up to edit queued messages",
                     "I'll start [⠹ Working...]", "Do you want to proceed?", "Overwrite (y/n)",
                     "Workspace Trust Required"):
            self.assert_refused("x\n" + line, "no-such-profile", "raw_unsafe")


class TierTest(HerdrSendTestCase):
    """prompt reports the tier that delivered, and tier 3 needs the opt-in and a profile refusal."""

    def send(self, herdr: FakeHerdr, target: str, *flags: str) -> tuple[dict, int]:
        """Run prompt with a fixed headed text."""
        return self.run_cmd(herdr, "prompt", target, *flags, "--text", "hi", "--from-role", "lead")

    def test_tier_1_uses_agent_prompt(self) -> None:
        herdr = FakeHerdr()
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "hi", "--from-role", "lead")
        self.assertEqual((code, result["tier"], result["raw_fallback_reason"]), (EXIT_SUCCESS, 1, None))
        self.assertEqual(herdr.sent[0][:2], ["agent", "prompt"])

    def test_tier_2_uses_pane_run_with_the_given_profile(self) -> None:
        herdr = FakeHerdr()
        result, code = self.run_cmd(herdr, "prompt", "coder", "--tui", "claude", "--text", "hi", "--from-role", "lead")
        self.assertEqual((code, result["tier"]), (EXIT_SUCCESS, 2))
        self.assertEqual(herdr.sent, [["pane", "run", "w1:p1", headed("hi")]])

    def test_unrecognized_chrome_without_opt_in_is_refused(self) -> None:
        herdr = FakeHerdr(agents=CURSOR_AGENT, screens=[CURSOR_ODD_BAR])
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "hi", "--from-role", "lead", "--wait", "0",
                                    "--no-handoff")
        self.assertEqual((code, result["last_refusal"]["reason"]), (EXIT_BUSY, "unrecognized_chrome"))
        self.assertEqual(herdr.sent, [])

    def test_tier_3_sends_on_unrecognized_chrome(self) -> None:
        herdr = FakeHerdr(agents=CURSOR_AGENT, screens=[CURSOR_ODD_BAR])
        result, code = self.run_cmd(herdr, "prompt", "coder", "--tui", "cursor", "--raw-fallback",
                                    "--text", "hi", "--from-role", "lead", "--wait", "0")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual((result["tier"], result["raw_fallback_reason"]), (3, "unrecognized_chrome"))
        self.assertEqual(herdr.sent, [["pane", "run", "w1:p1", headed("hi")]])

    def test_tier_3_never_sends_over_typed_text(self) -> None:
        herdr = FakeHerdr(screens=[TYPED_SCREEN])
        result, code = self.send(herdr, "coder", "--raw-fallback", "--wait", "0", "--no-handoff")
        self.assertEqual((code, result["last_refusal"]["reason"]), (EXIT_BUSY, "typed_text"))
        self.assertEqual(herdr.sent, [])

    def test_tier_3_never_sends_over_a_continuation_line(self) -> None:
        herdr = FakeHerdr(agents=CODEX_AGENT, screens=["\n".join(CODEX_CONTINUATION)])
        result, code = self.send(herdr, "coder", "--tui", "codex", "--raw-fallback", "--wait", "0", "--no-handoff")
        self.assertEqual((code, result["last_refusal"]["reason"]), (EXIT_BUSY, "typed_text"))
        self.assertEqual(herdr.sent, [])

    def test_tier_3_refuses_a_working_agent(self) -> None:
        herdr = FakeHerdr(agents=CURSOR_AGENT, screens=[CURSOR_ODD_BAR], statuses=["working"])
        result, code = self.send(herdr, "coder", "--raw-fallback", "--wait", "0", "--no-handoff")
        self.assertEqual((code, result["last_refusal"]["reason"]), (EXIT_WORKING_REFUSED, "working"))
        self.assertEqual(herdr.sent, [])

    def test_tier_3_refuses_a_danger_sign(self) -> None:
        busy = CURSOR_ODD_BAR.replace("Add a follow-up", "Add a follow-up        ctrl+c to stop")
        herdr = FakeHerdr(agents=CURSOR_AGENT, screens=[busy])
        result, code = self.send(herdr, "coder", "--raw-fallback", "--wait", "0", "--no-handoff")
        self.assertEqual((code, result["last_refusal"]["reason"]), (EXIT_BUSY, "raw_unsafe"))
        self.assertEqual(herdr.sent, [])

    def test_tier_3_sends_to_a_kind_without_profile(self) -> None:
        herdr = FakeHerdr(agents=[{"pane_id": "w1:p1", "agent": "mystery"}], screens=["$ mystery-tui\n> "])
        result, code = self.run_cmd(herdr, "prompt", "w1:p1", "--raw-fallback", "--text", "hi", "--from-role", "lead")
        self.assertEqual((code, result["tier"], result["raw_fallback_reason"]), (EXIT_SUCCESS, 3, "no_profile"))
        self.assertEqual(herdr.sent, [["pane", "run", "w1:p1", headed("hi")]])

    def test_tier_3_reaches_an_undetected_pane_by_id_only(self) -> None:
        herdr = FakeHerdr(screens=[EMPTY_SCREEN])
        result, code = self.run_cmd(herdr, "prompt", "w1:p5", "--tui", "xorc", "--raw-fallback",
                                    "--text", "hi", "--from-role", "lead")
        self.assertEqual((code, result["raw_fallback_reason"]), (EXIT_SUCCESS, "target_missing"))
        self.assertEqual(herdr.sent, [["pane", "run", "w1:p5", headed("hi")]])
        self.assertNotIn(["agent", "get", "w1:p5"], herdr.calls)
        _, code = self.run_cmd(FakeHerdr(), "prompt", "ghost", "--raw-fallback", "--text", "hi", "--from-role", "lead")
        self.assertEqual(code, EXIT_TARGET_ERROR)

    def test_tier_3_still_refuses_a_blocked_dialog_and_hard_errors(self) -> None:
        herdr = FakeHerdr(agents=CURSOR_AGENT, screens=[CURSOR_ODD_BAR], statuses=["blocked"])
        result, _ = self.send(herdr, "coder", "--raw-fallback", "--wait", "0")
        self.assertEqual(result["last_refusal"]["reason"], "blocked")
        _, code = self.send(FakeHerdr(), "coder", "--expect-kind", "codex", "--raw-fallback")
        self.assertEqual(code, EXIT_TARGET_ERROR)
        self.assertEqual(herdr.sent, [])

    def test_check_reports_tier(self) -> None:
        result, code = self.run_cmd(FakeHerdr(), "check", "coder", "--tui", "claude")
        self.assertEqual((code, result["tier"]), (EXIT_SUCCESS, 2))


class PaneKeyTest(HerdrSendTestCase):
    """pending list shows every pane as w1:p2, including old directories with no readable record."""

    def test_directory_without_records_lists_colon_form(self) -> None:
        old_dir = Path(self.state) / pending.server_key() / "w2-pJ"
        (old_dir / "sent").mkdir(parents=True)
        self.save_old("x", pane_id="w2:pM")
        listed, _ = self.run_cmd(FakeHerdr(), "pending", "list")
        self.assertEqual([p["pane_id"] for p in listed["panes"]], ["w2:pJ", "w2:pM"])

    def test_old_saved_files_are_still_read(self) -> None:
        message_id = self.save_old("x", pane_id="w2:pM")
        self.assertTrue((Path(self.state) / pending.server_key() / "w2-pM" / f"{message_id}.json").is_file())
        self.assertEqual(pending.PaneStore("w2-pM").pane_id, "w2:pM")
        self.assertEqual([r["message_id"] for r in pending.PaneStore("w2:pM").waiting()], [message_id])

    def test_non_pane_directory_names_are_kept(self) -> None:
        self.assertEqual(pending.pane_id_from_dir("odd-name-x"), "odd-name-x")


if __name__ == "__main__":
    unittest.main()
