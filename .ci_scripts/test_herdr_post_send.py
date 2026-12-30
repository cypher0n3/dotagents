#!/usr/bin/env python3
"""Tests for the post-send check: a prompt open right after a send reports unconfirmed, never sent."""

from __future__ import annotations

import unittest
from pathlib import Path

from herdr_test_support import FakeHerdr, HerdrSendTestCase
from test_herdr_steer import CURSOR_AGENT, QUEUED, SECOND_ENTER, WORKING, SteerBase

from herdr_lib import commands, deliverer
from herdr_lib.exit_codes import EXIT_BLOCKED, EXIT_SUCCESS

# Two state reads pass the checks; the third, right after the send, shows a prompt.
BLOCKED_AFTER_SEND = ["idle", "idle", "blocked"]
XORC = [{"pane_id": "w1:p1", "name": "coder", "agent": "xorc"}]


class FailingThirdRead(FakeHerdr):
    """Fails the state read right after the send; the checks before it pass."""

    def run(self, argv: list[str]) -> dict:
        if argv[:2] == ["agent", "get"]:
            self.get_error = "socket closed" if self.sent else None
        return super().run(argv)


class PostSendCheckTest(HerdrSendTestCase):
    """prompt: one re-read after the one-step send."""

    def send(self, herdr: FakeHerdr, *extra: str) -> tuple[dict, int]:
        return self.run_cmd(herdr, "prompt", "coder", "--text", "hello", "--from", "lead", *extra)

    def test_prompt_after_send_is_unconfirmed(self) -> None:
        herdr = FakeHerdr(statuses=BLOCKED_AFTER_SEND)
        result, code = self.send(herdr)
        self.assertEqual(code, EXIT_BLOCKED)
        self.assertEqual(result["result"], "unconfirmed")
        self.assertTrue(result["may_have_been_entered"])
        self.assertIn("unconfirmed", result["next_step"])
        self.assertIn("not resent", result["next_step"])
        self.assertIn("─", result["blocked_screen"])

    def test_unconfirmed_sends_one_message_and_no_more_keys(self) -> None:
        herdr = FakeHerdr(agents=XORC, statuses=BLOCKED_AFTER_SEND)
        self.send(herdr, "--tui", "xorc")
        self.assertEqual([argv[:2] for argv in herdr.sent], [["pane", "run"]])
        self.assertEqual(len(herdr.sent), 1)

    def test_unconfirmed_is_dead_not_sent_and_not_waiting(self) -> None:
        result, _ = self.send(FakeHerdr(statuses=BLOCKED_AFTER_SEND))
        self.assertEqual(self.store().waiting(), [])
        self.assertEqual(list(Path(self.state).rglob("sent/*.json")), [])
        self.assertEqual(self.store().dead(result["message_id"])["dead_reason"], commands.UNCONFIRMED)

    def test_one_step_send_is_unchanged(self) -> None:
        herdr = FakeHerdr(agents=XORC)
        result, code = self.send(herdr, "--tui", "xorc")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(result["result"], "sent")
        self.assertEqual(len(herdr.sent), 1)
        self.assertEqual(herdr.sent[0][:3], ["pane", "run", "w1:p1"])

    def test_clear_pane_after_send_is_sent(self) -> None:
        result, code = self.send(FakeHerdr(statuses=["idle", "idle", "idle"]))
        self.assertEqual((result["result"], code), ("sent", EXIT_SUCCESS))

    def test_state_read_failure_after_send_is_recorded_not_a_prompt(self) -> None:
        herdr = FailingThirdRead()
        result, code = self.send(herdr)
        self.assertEqual((result["result"], code), ("sent", EXIT_SUCCESS))
        self.assertEqual(result["status_at_return"]["post_send_error"], "Failed to get agent state: socket closed")

    def test_next_prompt_to_a_blocked_pane_sends_nothing_and_keeps_the_dead_record(self) -> None:
        first, _ = self.send(FakeHerdr(statuses=BLOCKED_AFTER_SEND))
        herdr = FakeHerdr(statuses=["blocked"])
        again, _ = self.run_cmd(herdr, "prompt", "coder", "--text", "next", "--from", "lead", "--wait", "0")
        self.assertEqual(again["result"], "queued")
        self.assertEqual(herdr.sent, [])
        self.assertEqual(self.store().dead(first["message_id"])["dead_reason"], commands.UNCONFIRMED)


class SteerStatusTest(SteerBase):
    """The post-send re-read must not change the status steering reads: the one the passing check saw."""

    def run_steer(self, statuses: list[str], screens: list[str]) -> tuple[dict, FakeHerdr]:
        herdr = FakeHerdr(agents=CURSOR_AGENT, screens=screens, statuses=statuses)
        return self.send(herdr), herdr

    def test_idle_at_check_then_working_gets_no_extra_enter(self) -> None:
        report, herdr = self.run_steer(["idle", "idle", "working"], [WORKING, WORKING, QUEUED])
        self.assertEqual(report["steer"]["result"], "not_needed")
        self.assertEqual(len(herdr.sent), 1)
        self.assertEqual(report["status_at_return"]["post_send_status"], "working")

    def test_working_at_check_then_idle_is_still_steered(self) -> None:
        report, herdr = self.run_steer(["working", "working", "idle"], [WORKING, WORKING, QUEUED])
        self.assertEqual(report["steer"]["result"], "steered")
        self.assertEqual(herdr.sent[1:], [SECOND_ENTER])


class EarlierUnconfirmedTest(HerdrSendTestCase):
    """An unconfirmed older message stops everything behind it."""

    def test_prompt_behind_an_unconfirmed_older_message_is_not_sent(self) -> None:
        older = self.save_old("older", age=120.0)
        third = self.save_old("third", age=60.0, from_name="other")
        herdr = FakeHerdr(statuses=BLOCKED_AFTER_SEND)
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "mine", "--from", "lead")
        self.assertEqual((result["result"], code), ("unconfirmed", EXIT_BLOCKED))
        self.assertEqual(result["unconfirmed_message_id"], older)
        self.assertTrue(result["may_have_been_entered"])
        self.assertFalse(result["sent"])
        self.assertIn("your message was not sent", result["next_step"])
        self.assertEqual(len(herdr.sent), 1)
        self.assertEqual(self.store().waiting(), [])
        self.assertEqual(self.store().dead(older)["dead_reason"], commands.UNCONFIRMED)
        self.assertEqual(self.store().dead(result["message_id"])["dead_reason"], commands.EARLIER_UNCONFIRMED)
        self.assertEqual(result["kept"], False)
        self.assertEqual(result["not_sent_count"], 2)
        self.assertEqual(self.store().dead(third)["dead_reason"], commands.EARLIER_UNCONFIRMED)

    def test_deliverer_kills_every_waiting_message_after_an_unconfirmed_send(self) -> None:
        first = self.save_old("first", age=120.0)
        second = self.save_old("second", age=60.0)
        herdr = FakeHerdr(statuses=BLOCKED_AFTER_SEND)
        event = deliverer.deliver_one(herdr, self.store(), self.store().waiting()[0], 2.0)
        self.assertTrue(event.startswith(f"unconfirmed {first}"), event)
        self.assertTrue(event.endswith("1 waiting not sent (not_sent_earlier_unconfirmed)"), event)
        self.assertEqual(len(herdr.sent), 1)
        self.assertEqual(self.store().waiting(), [])
        self.assertEqual(self.store().dead(second)["dead_reason"], commands.EARLIER_UNCONFIRMED)


class DelivererPostSendTest(HerdrSendTestCase):
    """The background deliverer applies the same check."""

    def test_deliverer_logs_unconfirmed_and_never_resends(self) -> None:
        message_id = self.save_old("hello")
        herdr = FakeHerdr(statuses=BLOCKED_AFTER_SEND)
        event = deliverer.deliver_one(herdr, self.store(), self.store().waiting()[0], 2.0)
        self.assertTrue(event.startswith(f"unconfirmed {message_id}"))
        self.assertIn("may have been entered", event)
        self.assertEqual(len(herdr.sent), 1)
        self.assertEqual(self.store().dead(message_id)["dead_reason"], commands.UNCONFIRMED)
        self.assertEqual(self.store().waiting(), [])


if __name__ == "__main__":
    unittest.main()
