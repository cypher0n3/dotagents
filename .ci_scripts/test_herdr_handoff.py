#!/usr/bin/env python3
"""Tests for the hand-off of a refused prompt to the pane's background deliverer."""

from __future__ import annotations

import os
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

from herdr_test_support import EMPTY_SCREEN, TYPED_SCREEN, FakeHerdr
from test_herdr_queue import HerdrSendTestCase

from herdr_lib import commands, deliverer, handoff, pending
from herdr_lib.exit_codes import EXIT_BUSY, EXIT_SUCCESS


class HandoffTest(HerdrSendTestCase):
    """prompt hands a kept message to the deliverer, and the deliverer sends it with every check."""

    def queue(self, text: str = "hi", *extra: str) -> dict:
        """Send to a pane with typed text so the message is queued; return the report."""
        report, code = self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "prompt", "coder", "--text", text,
                                    "--from-role", "lead", "--wait", "0", *extra)
        self.assertEqual((code, report["result"]), (EXIT_SUCCESS, "queued"), report)
        return report

    def deliver(self, herdr: FakeHerdr) -> dict:
        """Run the deliverer for w1:p1 in this process."""
        report, code = deliverer.run_deliver(Namespace(pane="w1:p1", interval=2.0), herdr)
        self.assertEqual(code, EXIT_SUCCESS)
        return report

    def test_refused_prompt_is_queued_and_handed_off(self) -> None:
        report = self.queue()
        self.assertTrue(report["kept"])
        self.assertEqual(report["deliverer"], "started")
        self.assertIn(report["message_id"], report["next_step"])
        self.assertEqual(self.spawned[0][-2:], ["deliver", "w1:p1"])
        self.assertEqual([r["message_id"] for r in self.store().waiting()], [report["message_id"]])

    def test_default_wait_retries_before_hand_off(self) -> None:
        report, _ = self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "prompt", "coder", "--text", "x",
                                 "--from-role", "lead")
        self.assertEqual(report["result"], "queued")
        self.assertGreater(report["attempts"], 1)
        self.assertAlmostEqual(sum(self.clock.sleeps), 10.0, places=3)

    def test_no_handoff_keeps_the_old_timeout(self) -> None:
        report, code = self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "prompt", "coder", "--text", "x",
                                    "--from-role", "lead", "--wait", "0", "--no-handoff")
        self.assertEqual((code, report["result"]), (EXIT_BUSY, "timeout"))
        self.assertEqual(self.spawned, [])

    def test_spawn_failure_is_reported_not_silent(self) -> None:
        with mock.patch.object(handoff, "spawn_detached", side_effect=OSError("no python")):
            report, code = self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "prompt", "coder", "--text", "x",
                                        "--from-role", "lead", "--wait", "0")
        self.assertEqual((code, report["result"]), (EXIT_BUSY, "timeout"))
        self.assertIn("no python", report["handoff_error"])
        self.assertTrue(report["kept"])

    def test_without_flock_the_message_is_kept_and_the_caller_told(self) -> None:
        with mock.patch.object(handoff, "fcntl", None):
            report, code = self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "prompt", "coder", "--text", "x",
                                        "--from-role", "lead", "--wait", "0")
        self.assertEqual((code, report["result"], report["kept"]), (EXIT_BUSY, "timeout", True))
        self.assertIn("Unix-like", report["handoff_error"])
        self.assertEqual(self.spawned, [])

    def test_no_duplicate_deliverer(self) -> None:
        lock = handoff.PaneLock(self.store())
        self.assertTrue(lock.acquire())
        self.addCleanup(lock.release)
        report = self.queue()
        self.assertEqual(report["deliverer"], "running")
        self.assertEqual(self.spawned, [])
        herdr = FakeHerdr()
        self.assertEqual(self.deliver(herdr)["events"], [])
        self.assertEqual(herdr.sent, [])
        self.assertFalse(handoff.PaneLock(self.store()).acquire())

    def test_delivers_after_the_busy_state_clears(self) -> None:
        report = self.queue("later")
        herdr = FakeHerdr(screens=[TYPED_SCREEN, TYPED_SCREEN, EMPTY_SCREEN])
        events = self.deliver(herdr)["events"]
        self.assertEqual(herdr.sent, [["agent", "prompt", "w1:p1", "[agent lead@w1:p9, not operator] later"]])
        self.assertTrue(events[0].startswith(f"sent {report['message_id']}"))
        self.assertEqual(self.store().waiting(), [])
        listed, _ = self.run_cmd(FakeHerdr(), "pending", "list")
        sent = listed["panes"][0]["sent"]
        self.assertEqual((sent[0]["message_id"], sent[0]["delivered_by"]), (report["message_id"], "deliverer"))
        log = handoff.log_path().read_text(encoding="utf-8")
        self.assertIn(f"w1:p1 sent {report['message_id']}", log)
        self.assertIn("w1:p1 exit 1 events", log)

    def test_deliverer_never_types_over_text(self) -> None:
        message_id = self.save_old("never over text", ttl=1800.0, age=1790.0)
        herdr = FakeHerdr(screens=[TYPED_SCREEN])
        events = self.deliver(herdr)["events"]
        self.assertEqual(herdr.sent, [])
        self.assertEqual(events, [f"dead {message_id}: expired"])

    def test_expiry_is_reported_as_dead_to_the_next_prompt(self) -> None:
        message_id = self.save_old("stale", ttl=1800.0, age=1790.0)
        self.deliver(FakeHerdr(screens=[TYPED_SCREEN]))
        report, code = self.run_cmd(FakeHerdr(), "prompt", "coder", "--text", "new", "--from-role", "lead")
        self.assertEqual(code, EXIT_SUCCESS)
        dead = report["dead_reported"]
        self.assertEqual([(d["message_id"], d["dead_reason"]) for d in dead], [(message_id, "expired")])

    def test_dropped_message_is_never_delivered(self) -> None:
        report = self.queue("WAKE stale", "--external-caller", "--from-role", "fleet-monitor")
        dropped, code = self.run_cmd(FakeHerdr(), "pending", "drop", report["message_id"])
        self.assertEqual((code, dropped["dropped"]), (EXIT_SUCCESS, [report["message_id"]]))
        herdr = FakeHerdr()
        self.assertEqual(self.deliver(herdr)["events"], [])
        self.assertEqual(herdr.sent, [])

    def test_gone_target_kills_its_messages(self) -> None:
        message_id = self.save_old("for a closed pane")
        other_pane = [{"pane_id": "w1:p2", "name": "other", "agent": "claude"}]
        events = self.deliver(FakeHerdr(agents=other_pane))["events"]
        self.assertTrue(events[0].startswith(f"target_gone {message_id}"))
        self.assertEqual(self.store().dead(message_id)["dead_reason"], "target_gone")

    def test_herdr_error_is_retried_and_other_errors_kill(self) -> None:
        message_id = self.save_old("retry me")
        herdr = FakeHerdr()
        herdr.get_error = "server restarting"
        calls = {"n": 0}
        original = herdr.run

        def flaky(argv: list[str]) -> dict:
            calls["n"] += 1
            if calls["n"] > 2:
                herdr.get_error = None
            return original(argv)

        herdr.run = flaky  # type: ignore[method-assign]
        events = self.deliver(herdr)["events"]
        self.assertTrue(events[0].startswith(f"error {message_id}: herdr_error"))
        self.assertTrue(events[-1].startswith(f"sent {message_id}"))
        other = self.save_old("wrong kind")
        agents = [{"pane_id": "w1:p1", "name": "coder", "agent": "nosuchtui"}]
        events = self.deliver(FakeHerdr(agents=agents))["events"]
        self.assertTrue(events[0].startswith(f"error {other}: no_profile"))
        self.assertEqual(self.store().dead(other)["dead_reason"], "failed_no_profile")

    def test_stale_claim_from_a_crashed_caller_does_not_stall(self) -> None:
        stuck = self.save_old("claimed then crashed")
        behind = self.save_old("behind it", age=30.0)
        os.rename(self.store().dir / f"{stuck}.json", self.store().dir / f"{stuck}.sending")
        old = self.clock.now - pending.SENDING_STALE - 5
        os.utime(self.store().dir / f"{stuck}.sending", (old, old))
        herdr = FakeHerdr()
        events = self.deliver(herdr)["events"]
        self.assertEqual(herdr.sent, [["agent", "prompt", "w1:p1", "behind it"]])
        self.assertEqual(self.store().dead(stuck)["dead_reason"], "interrupted_during_send")
        self.assertTrue(events[-1].startswith(f"sent {behind}"))
        self.assertEqual(self.clock.sleeps, [])

    def test_expiry_logged_only_when_the_kill_moved_it(self) -> None:
        message_id = self.save_old("taken")
        herdr = FakeHerdr(screens=[TYPED_SCREEN])
        original = commands.Delivery.attempt

        def claim_then_refuse(delivery: commands.Delivery) -> None:
            self.store().claim(message_id, "someone")
            self.clock.now += 4000
            original(delivery)

        with mock.patch.object(commands.Delivery, "attempt", claim_then_refuse), \
                mock.patch.object(pending.PaneStore, "sweep"):
            event = deliverer.deliver_one(herdr, self.store(), self.store().waiting()[0], 2.0)
        self.assertTrue(event.startswith(f"unsettled {message_id}"), event)

    def test_claim_of_an_old_message_survives_a_sweep_mid_claim(self) -> None:
        message_id = self.save_old("old but live", age=600.0)
        path = self.store().dir / f"{message_id}.json"
        old = self.clock.now - 600
        os.utime(path, (old, old))
        real_rename = os.rename

        def rename_then_sweep(src: object, dst: object) -> None:
            real_rename(src, dst)
            self.store().sweep(self.clock.now)

        with mock.patch.object(pending.os, "rename", rename_then_sweep):
            record = self.store().claim(message_id, "me")
        self.assertIsNotNone(record)
        self.assertEqual(record["text"], "old but live")
        self.assertIsNone(self.store().dead(message_id))

    def test_claim_lost_under_the_claimer_returns_none(self) -> None:
        message_id = self.save_old("killed mid-claim")
        real_rename = os.rename

        def rename_then_kill(src: object, dst: object) -> None:
            real_rename(src, dst)
            self.store().kill(message_id, "dropped", ".sending")

        with mock.patch.object(pending.os, "rename", rename_then_kill):
            self.assertIsNone(self.store().claim(message_id, "me"))

    def test_log_failure_goes_to_stderr(self) -> None:
        with mock.patch.object(handoff, "log_path", return_value=self.store().dir / "missing" / "x" / "log"), \
                mock.patch("builtins.open", side_effect=OSError("read-only")), \
                mock.patch("sys.stderr") as err:
            handoff.log("w1:p1", "started")
        self.assertIn("read-only", "".join(str(c) for c in err.write.call_args_list))


class DelivererLogTest(unittest.TestCase):
    """The deliverer log holds one readable line per event."""

    def test_outcome_lines(self) -> None:
        cases = (
            ({"result": "sent", "delivered_by": "deliverer", "steer": {"method": "enter", "result": "agent_handles"}},
             "sent m1 steer=enter:agent_handles"),
            ({"result": "sent", "delivered_by": "deliverer",
              "steer": {"method": "enter_then_enter", "result": "sent_not_steered", "detail": "why"}},
             "sent m1 steer=enter_then_enter:sent_not_steered (why)"),
            ({"result": "sent", "delivered_by": "foreground"}, "skipped m1 (delivered by foreground)"),
            ({"result": "sent", "delivered_by": None}, "skipped m1 (delivered by another sender)"),
            ({"result": "dead", "dead_reason": "expired"}, "dead m1: expired"),
        )
        for outcome, line in cases:
            with self.subTest(line):
                self.assertEqual(deliverer.outcome_event("m1", outcome), line)

    def test_detached_report_stays_out_of_the_log(self) -> None:
        with mock.patch.object(handoff.os, "posix_spawn") as spawn:
            handoff.spawn_detached(["python3", "x"], Path("/nonexistent/deliverer.log"))
        actions = spawn.call_args.kwargs["file_actions"]
        self.assertIn((os.POSIX_SPAWN_OPEN, 1, os.devnull, os.O_WRONLY, 0), actions)
        self.assertEqual([a[1:3] for a in actions if a[1] == 2], [(2, "/nonexistent/deliverer.log")])
