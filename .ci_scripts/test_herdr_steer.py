#!/usr/bin/env python3
"""Tests for steering a delivered message per the TUI profile's steer method."""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from herdr_test_support import FakeHerdr
from test_herdr_queue import HerdrSendTestCase

from herdr_lib import checks, steer

WAKE_BODY = "WAKE inbox/w1.md: report ready from coder"
DAEMON_HEADER = "[agent fleet-monitor@test@ext, not operator] "
TEXT = DAEMON_HEADER + WAKE_BODY
HEADER = "[agent coder@test@w1:p9, not operator] "
BODY = "review the parser change and report back before the next commit lands on the branch"
LONG = HEADER + BODY
FOOTER = ["", "", "  [repo] {Auto} | ctx ━━━━━━━━╌╌ 89% | models 85% used | api 95% used"]
PROMPT = "  → Add a follow-up" + " " * 40 + "ctrl+c to stop"


def cursor_screen(*rows: str, prompt: str = PROMPT) -> str:
    """A working Cursor screen with the given rows directly above the prompt row."""
    return "\n".join([" ⠠⠛ Thinking  86.28k tokens", "", *rows, prompt, *FOOTER])


WORKING = cursor_screen()
QUEUED = cursor_screen(f"  {TEXT}")
STEERING = cursor_screen(f"  {TEXT} · steering")
TYPED = cursor_screen(f"  {TEXT}", prompt="  → someone typing")
CURSOR_AGENT = [{"pane_id": "w1:p1", "name": "coder", "agent": "cursor", "agent_session": {"kind": "id"}}]
SECOND_ENTER = ["pane", "send-keys", "w1:p1", "enter"]


class SteerBase(HerdrSendTestCase):
    """Helpers to run prompt end to end against one Cursor agent."""

    def send_wake(self, herdr: FakeHerdr, *extra: str, text: str = WAKE_BODY) -> tuple[dict, int]:
        """Send text with the daemon's fleet-monitor header from outside herdr; return (report, code)."""
        outside = {k: v for k, v in os.environ.items() if k not in ("HERDR_ENV", "HERDR_PANE_ID")}
        with mock.patch.dict(os.environ, outside, clear=True):
            return self.run_cmd(herdr, "prompt", "coder", "--text", text, "--external-caller",
                                "--from", "fleet-monitor", *extra)

    def send(self, herdr: FakeHerdr, *extra: str) -> dict:
        """Send TEXT to coder and return the report."""
        report, code = self.send_wake(herdr, *extra)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["result"], "sent")
        return report

    def cursor(self, screens: list[str], status: str = "working") -> FakeHerdr:
        """A fake herdr with one Cursor agent; the first screen is read by the check."""
        return FakeHerdr(agents=CURSOR_AGENT, screens=screens, statuses=[status])


class SteerSendTest(SteerBase):
    """Check the keys sent and the report's steer block for each method."""

    def test_enter_kinds_send_no_extra_key(self) -> None:
        for kind, method in (("pi", "enter"), ("claude", "none_verified")):
            with self.subTest(kind=kind):
                agents = [{"pane_id": "w1:p1", "name": "coder", "agent": kind, "agent_session": {"kind": "id"}}]
                herdr = FakeHerdr(agents=agents, statuses=["working"])
                report = self.send(herdr, "--tui", kind)
                self.assertEqual(report["steer"], {"method": method, "result": "agent_handles"})
                self.assertEqual(len(herdr.sent), 1)

    def test_cursor_second_enter_after_queued_row(self) -> None:
        herdr = self.cursor([WORKING, WORKING, QUEUED])
        report = self.send(herdr)
        self.assertEqual(report["steer"], {"method": "enter_then_enter", "result": "steered"})
        self.assertEqual(herdr.sent[0][:2], ["agent", "prompt"])
        self.assertEqual(herdr.sent[1:], [SECOND_ENTER])

    def test_cursor_never_presses_a_third_enter(self) -> None:
        herdr = self.cursor([WORKING, QUEUED])
        self.send(herdr)
        self.assertEqual(sum(1 for argv in herdr.sent if argv[:2] == ["pane", "send-keys"]), 1)
        self.assertEqual(len(herdr.sent), 2)

    def test_cursor_already_steering_presses_nothing(self) -> None:
        herdr = self.cursor([WORKING, STEERING])
        report = self.send(herdr)
        self.assertEqual(report["steer"]["result"], "steered")
        self.assertEqual(len(herdr.sent), 1)

    def test_cursor_unconfirmed_is_sent_not_steered(self) -> None:
        for name, after in (("no queued row", WORKING), ("typed text", TYPED)):
            with self.subTest(name):
                herdr = self.cursor([WORKING, after])
                report = self.send(herdr)
                self.assertEqual(report["steer"]["result"], "sent_not_steered")
                self.assertIn("detail", report["steer"])
                self.assertEqual(len(herdr.sent), 1)
                self.assertEqual(len(self.clock.sleeps), steer.CONFIRM_READS - 1)
                self.clock.sleeps.clear()

    def test_cursor_failed_second_enter_is_not_resent(self) -> None:
        herdr = self.cursor([WORKING, QUEUED])
        original = herdr.send

        def fail_keys(argv: list[str]) -> None:
            if argv[:2] == ["pane", "send-keys"]:
                raise checks.HerdrError("socket closed")
            original(argv)

        herdr.send = fail_keys  # type: ignore[method-assign]
        report = self.send(herdr)
        self.assertEqual(report["steer"]["result"], "sent_not_steered")
        self.assertIn("socket closed", report["steer"]["detail"])
        self.assertEqual(len(herdr.sent), 1)
        self.assertEqual(self.store().waiting(), [])

    def test_cursor_idle_target_needs_no_steer(self) -> None:
        herdr = self.cursor([WORKING], status="idle")
        report = self.send(herdr)
        self.assertEqual(report["steer"]["result"], "not_needed")
        self.assertEqual(len(herdr.sent), 1)

    def test_dry_run_names_the_method(self) -> None:
        herdr = self.cursor([WORKING])
        report, _ = self.send_wake(herdr, "--dry-run")
        self.assertEqual(report["steer_method"], "enter_then_enter")


class SteerDataTest(unittest.TestCase):
    """The profile data and the queued-row reading."""

    def test_every_profile_names_a_known_method(self) -> None:
        for name, profile in checks.load_profiles().items():
            with self.subTest(name):
                self.assertIn(profile.get("steer"), steer.STEER_METHODS)

    def test_unknown_tui_is_none_verified(self) -> None:
        self.assertEqual(steer.steer_method("nope"), "none_verified")
        self.assertEqual(steer.steer_method(None), "none_verified")

    def state(self, screen: str, text: str = TEXT, before: str = WORKING) -> str:
        """Classify the queued block on screen for text, given the screen before the send."""
        profile = checks.load_profiles()["cursor"]
        return steer.queued_row_state(screen.splitlines(), profile, text, before.splitlines())

    def test_queued_row_far_above_prompt_is_transcript(self) -> None:
        far = cursor_screen(f"  {TEXT}", *[f"  line {i}" for i in range(steer.QUEUED_ROW_WINDOW)])
        self.assertEqual(self.state(far), "absent")
        self.assertEqual(self.state(QUEUED), "queued")

    def test_header_is_not_the_key(self) -> None:
        self.assertEqual(steer.message_key(LONG),
                         ("[agentcoder@test@w1:p9,notoperator]reviewtheparserchangeand", False))
        self.assertEqual(steer.message_key(TEXT),
                         ("[agentfleet-monitor@test@ext,notoperator]WAKEinbox/w1.md:reportre", False))
        self.assertEqual(steer.message_key("[agent a@test@w1:p2, not operator] ok"),
                         ("[agenta@test@w1:p2,notoperator]ok", True))


WRAPPED = [f"  {LONG[:40]}", f"  {LONG[40:80]}", f"  {LONG[80:]}"]
EARLIER = "[agent coder@test@w1:p9, not operator] check the lint output first"


class SteerAmbiguityTest(SteerBase):
    """Real headers, wrapped messages, and older rows from the same sender never cause a wrong Enter."""

    def send_long(self, screens: list[str]) -> tuple[dict, FakeHerdr]:
        """Send LONG's body with the real header; return the report and the fake herdr."""
        herdr = self.cursor(screens)
        report, code = self.run_cmd(herdr, "prompt", "coder", "--text", BODY, "--from", "coder")
        self.assertEqual((code, report["result"]), (0, "sent"), report)
        return report, herdr

    def assert_no_enter(self, herdr: FakeHerdr, report: dict) -> None:
        """Only the text went out, and the report does not claim a steer."""
        self.assertEqual(len(herdr.sent), 1)
        self.assertEqual(report["steer"]["result"], "sent_not_steered")

    def test_wrapped_long_message_is_steered_once(self) -> None:
        report, herdr = self.send_long([WORKING, cursor_screen(*WRAPPED)])
        self.assertEqual(report["steer"]["result"], "steered")
        self.assertEqual(herdr.sent[1:], [SECOND_ENTER])

    def test_wrapped_message_marked_steering_on_its_last_row(self) -> None:
        rows = [*WRAPPED[:-1], WRAPPED[-1] + " · steering"]
        report, herdr = self.send_long([WORKING, cursor_screen(*rows)])
        self.assertEqual((report["steer"]["result"], len(herdr.sent)), ("steered", 1))

    def test_earlier_queued_message_from_same_sender_is_not_ours(self) -> None:
        screen = cursor_screen(f"  {EARLIER}")
        report, herdr = self.send_long([screen, screen])
        self.assert_no_enter(herdr, report)

    def test_earlier_steering_row_blocks_the_enter(self) -> None:
        before = cursor_screen(f"  {EARLIER} · steering")
        report, herdr = self.send_long([before, cursor_screen(f"  {EARLIER} · steering", *WRAPPED)])
        self.assert_no_enter(herdr, report)

    def test_message_not_drawn_yet_presses_nothing(self) -> None:
        report, herdr = self.send_long([WORKING, cursor_screen(f"  {EARLIER}")])
        self.assert_no_enter(herdr, report)

    def test_same_body_already_on_screen_before_is_ambiguous(self) -> None:
        screen = cursor_screen(*WRAPPED)
        report, herdr = self.send_long([screen, screen])
        self.assert_no_enter(herdr, report)

    def test_body_matching_twice_is_ambiguous(self) -> None:
        report, herdr = self.send_long([WORKING, cursor_screen(*WRAPPED, *WRAPPED)])
        self.assert_no_enter(herdr, report)


class SteerShortBodyTest(SteerBase):
    """A short body must fill a queued row whole; a substring inside agent output never counts."""

    def send_ok(self, after: str) -> tuple[dict, FakeHerdr]:
        """Send the short body 'ok' with coder's header to a working Cursor; return the report and the fake herdr."""
        herdr = self.cursor([WORKING, after])
        report, code = self.run_cmd(herdr, "prompt", "coder", "--text", "ok", "--from", "coder")
        self.assertEqual((code, report["result"]), (0, "sent"), report)
        return report, herdr

    def send_report(self, after: str) -> tuple[dict, FakeHerdr]:
        """Send the headed fleet-monitor ping 'REPORT: a.md', under the key length; return report and herdr."""
        herdr = self.cursor([WORKING, after])
        report, code = self.send_wake(herdr, text="REPORT: a.md")
        self.assertEqual((code, report["result"]), (0, "sent"), report)
        return report, herdr

    def test_headerless_short_ping_is_an_exact_key(self) -> None:
        self.assertEqual(steer.message_key("REPORT: a.md"), ("REPORT:a.md", True))

    def test_headerless_short_ping_whole_row_is_steered_once(self) -> None:
        report, herdr = self.send_report(cursor_screen("  • " + DAEMON_HEADER + "REPORT: a.md"))
        self.assertEqual(report["steer"]["result"], "steered")
        self.assertEqual(herdr.sent[1:], [SECOND_ENTER])

    def test_headerless_short_ping_elsewhere_presses_nothing(self) -> None:
        for name, rows in (("mid-row", [f"  see {DAEMON_HEADER}REPORT: a.md for details"]),
                           ("straddle", [f"  the last line was {DAEMON_HEADER}REPORT: a", ".md and then it stopped"]),
                           ("longer row", [f"  {DAEMON_HEADER}REPORT: a.md.bak was written"])):
            with self.subTest(name):
                report, herdr = self.send_report(cursor_screen(*rows))
                self.assertEqual((report["steer"]["result"], len(herdr.sent)), ("sent_not_steered", 1))
                self.clock.sleeps.clear()

    def test_short_body_inside_output_words_presses_nothing(self) -> None:
        report, herdr = self.send_ok(cursor_screen(f"  ...look at {HEADER}okens before you go"))
        self.assertEqual((report["steer"]["result"], len(herdr.sent)), ("sent_not_steered", 1))

    def test_key_straddling_two_output_rows_presses_nothing(self) -> None:
        report, herdr = self.send_ok(cursor_screen(f"  the result was {HEADER}o", "k then it stopped"))
        self.assertEqual((report["steer"]["result"], len(herdr.sent)), ("sent_not_steered", 1))

    def test_short_body_starting_a_longer_row_presses_nothing(self) -> None:
        report, herdr = self.send_ok(cursor_screen(f"  {HEADER}okay, moving on"))
        self.assertEqual((report["steer"]["result"], len(herdr.sent)), ("sent_not_steered", 1))

    def test_exact_short_queued_row_is_steered_once(self) -> None:
        report, herdr = self.send_ok(cursor_screen(f"  • {HEADER}ok"))
        self.assertEqual(report["steer"]["result"], "steered")
        self.assertEqual(herdr.sent[1:], [SECOND_ENTER])

    def test_long_key_in_the_middle_of_a_row_presses_nothing(self) -> None:
        herdr = self.cursor([WORKING, cursor_screen(*[""] * 5, f"  quoted: {TEXT}")])
        report, code = self.send_wake(herdr)
        self.assertEqual((code, report["result"]), (0, "sent"), report)
        self.assertEqual(len(herdr.sent), 1)
        self.assertEqual(report["steer"]["result"], "sent_not_steered")

    def test_short_body_starting_with_punctuation_still_matches(self) -> None:
        herdr = self.cursor([WORKING, cursor_screen(f"  {HEADER}(y)")])
        report, _ = self.run_cmd(herdr, "prompt", "coder", "--text", "(y)", "--from", "coder")
        self.assertEqual(report["steer"]["result"], "steered")
        self.assertEqual(herdr.sent[1:], [SECOND_ENTER])


FIXTURES = Path(__file__).parent / "fixtures" / "herdr_screens"
BOX_QUEUED = (FIXTURES / "cursor_followups_queued_113cols.txt").read_text().replace("tester@w2", "tester@test@w2")
BOX_STEERING = (FIXTURES / "cursor_followups_steering_113cols.txt").read_text().replace("tester@w2", "tester@test@w2")
BOX_HEADER = "[agent tester@test@w2:p1, not operator] "
BOX_ONE = BOX_HEADER + "steer test one: reply ack"
BOX_TWO = BOX_HEADER + "steer test two: reply ack"


class SteerFollowupsBoxTest(SteerBase):
    """Current Cursor builds draw queued messages in a framed follow-ups box above the spinner."""

    def send_box(self, text: str, screens: list[str]) -> tuple[dict, FakeHerdr]:
        """Send text, header included, as tester from pane w2:p1 to a working Cursor; return the report and herdr."""
        herdr = self.cursor(screens)
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": "w2:p1"}):
            report, code = self.run_cmd(herdr, "prompt", "coder", "--text", text.removeprefix(BOX_HEADER),
                                        "--from", "tester@test")
        self.assertEqual((code, report["result"]), (0, "sent"), report)
        return report, herdr

    def test_queued_box_row_gets_the_second_enter(self) -> None:
        report, herdr = self.send_box(BOX_ONE, [WORKING, BOX_QUEUED])
        self.assertEqual(report["steer"]["result"], "steered")
        self.assertEqual(herdr.sent[1:], [SECOND_ENTER])

    def test_steering_box_row_gets_no_enter(self) -> None:
        report, herdr = self.send_box(BOX_TWO, [WORKING, BOX_STEERING])
        self.assertEqual(report["steer"], {"method": "enter_then_enter", "result": "steered",
                                           "detail": steer.ALREADY_STEERING})
        self.assertEqual(len(herdr.sent), 1)

    def test_interrupt_hint_alone_counts_as_steering(self) -> None:
        screen = BOX_STEERING.replace(" · steering", "           ")
        report, herdr = self.send_box(BOX_TWO, [WORKING, screen])
        self.assertEqual((report["steer"]["result"], len(herdr.sent)), ("steered", 1))

    def test_two_identical_box_rows_are_ambiguous(self) -> None:
        lines = BOX_QUEUED.splitlines()
        screen = "\n".join([*lines[:3], lines[2], *lines[3:]])
        report, herdr = self.send_box(BOX_ONE, [WORKING, screen])
        self.assertEqual((report["steer"]["result"], len(herdr.sent)), ("sent_not_steered", 1))

    def test_box_absent_presses_nothing(self) -> None:
        lines = BOX_QUEUED.splitlines()
        screen = "\n".join([lines[0], *lines[5:]])
        report, herdr = self.send_box(BOX_ONE, [WORKING, screen])
        self.assertEqual((report["steer"]["result"], len(herdr.sent)), ("sent_not_steered", 1))

    def test_box_too_far_above_the_prompt_presses_nothing(self) -> None:
        lines = BOX_QUEUED.splitlines()
        screen = "\n".join([*lines[:5], *[f"output {i}" for i in range(steer.FOLLOWUPS_WINDOW)], *lines[5:]])
        report, herdr = self.send_box(BOX_ONE, [WORKING, screen])
        self.assertEqual((report["steer"]["result"], len(herdr.sent)), ("sent_not_steered", 1))

    def test_box_without_bottom_border_presses_nothing(self) -> None:
        screen = "\n".join(line for line in BOX_QUEUED.splitlines() if not line.startswith("└"))
        report, herdr = self.send_box(BOX_ONE, [WORKING, screen])
        self.assertEqual((report["steer"]["result"], len(herdr.sent)), ("sent_not_steered", 1))


if __name__ == "__main__":
    unittest.main()
