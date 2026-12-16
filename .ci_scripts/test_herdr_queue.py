#!/usr/bin/env python3
"""Tests for herdr_send waits, retries, saved messages, and reports."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from herdr_test_support import EMPTY_SCREEN, TYPED_SCREEN, FakeClock, FakeHerdr

import herdr_send
from herdr_lib import backoff, commands, handoff, pending, report
from herdr_lib import runner as herdr_runner
from herdr_lib.errors import SendError
from herdr_lib.exit_codes import (
    EXIT_BLOCKED,
    EXIT_BUSY,
    EXIT_HERDR_ERROR,
    EXIT_INVALID_INPUT,
    EXIT_NOT_IN_HERDR,
    EXIT_SUCCESS,
    EXIT_TARGET_ERROR,
    EXIT_USAGE_ERROR,
    EXIT_WORKING_REFUSED,
)

ENV = {"HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p9", "HERDR_SOCKET_PATH": "/run/herdr-test.sock"}


def headed(text: str) -> str:
    """The line a prompt from role lead in pane w1:p9 delivers."""
    return f"[agent lead@w1:p9, not operator] {text}"


class HerdrSendTestCase(unittest.TestCase):
    """Run commands against a fake herdr, a fake clock, and a private state directory."""

    def setUp(self) -> None:
        self.state = tempfile.mkdtemp(prefix="herdr-send-test-")
        self.addCleanup(shutil.rmtree, self.state, True)
        env = {**ENV, "HERDR_SEND_STATE_DIR": self.state}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = FakeClock()
        clock_patch = mock.patch.object(commands, "time", self.clock)
        clock_patch.start()
        self.addCleanup(clock_patch.stop)
        # Never start a real background deliverer from a test; record the hand-off instead.
        self.spawned: list[list[str]] = []
        spawn_patch = mock.patch.object(handoff, "spawn_detached", lambda argv, _log: self.spawned.append(argv))
        spawn_patch.start()
        self.addCleanup(spawn_patch.stop)

    def run_cmd(self, herdr: FakeHerdr, *argv: str) -> tuple[dict[str, Any], int]:
        """Run one command through its handler; return (report, exit code)."""
        args = herdr_send.setup_arg_parser().parse_args(list(argv))
        name = f"pending {args.pending_command}" if args.command == "pending" else args.command
        try:
            return herdr_send.HANDLERS[name](args, herdr)
        except SendError as e:
            return commands.error_report(name, e)

    def store(self, pane_id: str = "w1:p1") -> pending.PaneStore:
        """Return the saved-message store for a pane."""
        return pending.PaneStore(pane_id)

    def save_old(self, text: str, pane_id: str = "w1:p1", age: float = 60.0, ttl: float = 1800.0,
                 from_role: str | None = None) -> str:
        """Save a message as if an earlier caller had left it waiting; no from_role saves the old format."""
        created = self.clock.now - age
        message_id = pending.new_message_id(created)
        record = {
            "message_id": message_id, "pane_id": pane_id, "target": "coder", "tui": "claude",
            "text": text, "sender_pane": "w1:p7", "created": pending.iso(created),
            "expires": pending.iso(created + ttl), "expires_ts": created + ttl, "attempts": 3,
            "last_refusal": None,
        }
        if from_role is not None:
            record["from_role"] = from_role
        self.store(pane_id).save(record)
        return message_id


class CheckTest(HerdrSendTestCase):
    """check: every check, optional waiting, never sends or touches saved messages."""

    def test_ready_target_reports_empty_input_and_idle(self) -> None:
        herdr = FakeHerdr()
        result, code = self.run_cmd(herdr, "check", "coder")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(result["result"], "ready")
        self.assertEqual(result["status_at_return"]["input"], "empty")
        self.assertEqual(result["status_at_return"]["agent_status"], "idle")
        self.assertEqual(herdr.sent, [])

    def test_typed_text_single_attempt_is_refused(self) -> None:
        result, code = self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "check", "coder")
        self.assertEqual(code, EXIT_BUSY)
        self.assertEqual(result["result"], "refused")
        self.assertEqual(result["last_refusal"]["reason"], "typed_text")
        self.assertEqual(result["status_at_return"]["input"], "typed_text")
        self.assertEqual(self.clock.sleeps, [])

    def test_wait_until_text_is_cleared(self) -> None:
        herdr = FakeHerdr(screens=[TYPED_SCREEN, TYPED_SCREEN, EMPTY_SCREEN])
        result, code = self.run_cmd(herdr, "check", "coder", "--wait", "60")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(result["attempts"], 3)
        self.assertEqual(result["last_refusal"]["reason"], "typed_text")
        self.assertEqual(len(self.clock.sleeps), 2)

    def test_wait_timeout_reports_real_status(self) -> None:
        result, code = self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "check", "coder", "--wait", "20")
        self.assertEqual(code, EXIT_BUSY)
        self.assertEqual(result["result"], "timeout")
        self.assertGreater(result["attempts"], 2)
        self.assertAlmostEqual(sum(self.clock.sleeps), 20.0, places=3)
        self.assertEqual(result["status_at_return"]["input"], "typed_text")
        self.assertIn("never clear or submit", result["next_step"])

    def test_herdr_error_fails_fast(self) -> None:
        herdr = FakeHerdr()
        herdr.get_error = "connection refused"
        result, code = self.run_cmd(herdr, "check", "coder", "--wait", "60")
        self.assertEqual(code, EXIT_HERDR_ERROR)
        self.assertEqual(result["result"], "error")
        self.assertEqual(result["attempts"], 1)

    def test_shows_saved_messages_without_changing_them(self) -> None:
        old = self.save_old("older")
        result, _ = self.run_cmd(FakeHerdr(), "check", "coder")
        self.assertEqual([m["message_id"] for m in result["pending_for_target"]], [old])
        self.assertEqual([r["message_id"] for r in self.store().waiting()], [old])

    def test_unknown_target(self) -> None:
        result, code = self.run_cmd(FakeHerdr(), "check", "ghost")
        self.assertEqual(code, EXIT_TARGET_ERROR)
        self.assertEqual(result["last_refusal"]["reason"], "target_missing")

    def test_never_kills_saved_messages(self) -> None:
        old = self.save_old("for a closed pane", pane_id="w1:p3")
        self.run_cmd(FakeHerdr(), "check", "w1:p3")
        self.assertEqual([r["message_id"] for r in self.store("w1:p3").waiting()], [old])


class PromptTest(HerdrSendTestCase):
    """prompt: save, wait with backoff, deliver oldest first, report."""

    def test_sends_and_keeps_the_delivered_record(self) -> None:
        herdr = FakeHerdr()
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "hello", "--from-role", "tester")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(result["result"], "sent")
        self.assertEqual(result["delivered_by"], "w1:p9")
        self.assertEqual(herdr.sent[0][:3], ["agent", "prompt", "w1:p1"])
        self.assertIn("hello", herdr.sent[0][3])
        self.assertEqual(result["pending_for_target"], 0)
        self.assertEqual(self.store().waiting(), [])
        self.assertEqual(len(list(Path(self.state).rglob("sent/*.json"))), 1)
        self.assertEqual(result["status_at_return"]["input"], "submitted")

    def test_xorc_uses_pane_run(self) -> None:
        herdr = FakeHerdr(agents=[{"pane_id": "w1:p1", "agent": "xorc"}])
        _, code = self.run_cmd(herdr, "prompt", "w1:p1", "--tui", "xorc", "--text", "/goal Run the plan", "--no-header")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(herdr.sent, [["pane", "run", "w1:p1", "/goal Run the plan"]])

    def test_waits_while_someone_types_then_sends(self) -> None:
        herdr = FakeHerdr(screens=[TYPED_SCREEN, TYPED_SCREEN, TYPED_SCREEN, EMPTY_SCREEN])
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "hi", "--from-role", "lead", "--wait", "60")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(result["attempts"], 4)
        self.assertEqual(len(herdr.sent), 1)
        first, second, third = self.clock.sleeps
        self.assertTrue(1.6 <= first <= 2.4 and 3.2 <= second <= 4.8 and 6.4 <= third <= 9.6)

    def test_sends_right_after_one_empty_read(self) -> None:
        herdr = FakeHerdr()
        self.run_cmd(herdr, "prompt", "coder", "--text", "hi", "--from-role", "lead")
        reads = [i for i, c in enumerate(herdr.calls) if c[:2] == ["pane", "read"]]
        sends = [i for i, c in enumerate(herdr.calls) if c[:2] == ["agent", "prompt"]]
        self.assertEqual(len(reads), 1)
        self.assertEqual(sends[0] - reads[0], 2)  # only the state re-check sits between them

    def test_timeout_keeps_message_with_reason(self) -> None:
        herdr = FakeHerdr(screens=[TYPED_SCREEN])
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "hi", "--wait", "40", "--from-role", "lead",
                                    "--no-handoff")
        self.assertEqual(code, EXIT_BUSY)
        self.assertEqual(result["result"], "timeout")
        self.assertEqual(herdr.sent, [])
        saved = self.store().waiting()
        self.assertEqual([r["message_id"] for r in saved], [result["message_id"]])
        self.assertEqual(saved[0]["last_refusal"]["reason"], "typed_text")
        self.assertEqual(saved[0]["attempts"], result["attempts"])
        self.assertIn(f"pending drop {result['message_id']}", result["next_step"])

    def test_default_wait_is_10_seconds(self) -> None:
        result, _ = self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "prompt", "coder", "--text", "x",
                                 "--from-role", "lead", "--no-handoff")
        self.assertAlmostEqual(sum(self.clock.sleeps), 10.0, places=3)
        self.assertLessEqual(max(self.clock.sleeps), backoff.MAX_DELAY * 1.2 + 1e-9)
        self.assertEqual(result["result"], "timeout")

    def test_wait_zero_is_one_attempt(self) -> None:
        result, code = self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "prompt", "coder", "--text", "x",
                                    "--wait", "0", "--from-role", "lead", "--no-handoff")
        self.assertEqual(code, EXIT_BUSY)
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["result"], "timeout")

    def test_blocked_dialog_is_waited_out(self) -> None:
        herdr = FakeHerdr(statuses=["blocked", "idle"])
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "x", "--from-role", "lead")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(result["last_refusal"]["code"], EXIT_BLOCKED)

    def test_working_target_gets_message_by_default(self) -> None:
        herdr = FakeHerdr(statuses=["working"])
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "x", "--from-role", "lead")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(result["attempts"], 1)

    def test_disable_working_waits_for_idle(self) -> None:
        herdr = FakeHerdr(statuses=["working", "working", "idle"])
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "x", "--from-role", "lead", "--disable-working")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(result["last_refusal"]["code"], EXIT_WORKING_REFUSED)
        self.assertEqual(result["attempts"], 3)

    def test_older_saved_messages_go_first(self) -> None:
        old = self.save_old("older message")
        herdr = FakeHerdr()
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "newer", "--from-role", "lead")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual([argv[3] for argv in herdr.sent], ["older message", headed("newer")])
        self.assertEqual(result["delivered_first"], [old])
        self.assertEqual(self.clock.sleeps, [])  # a send is followed by an immediate recheck

    def test_message_delivered_by_another_caller(self) -> None:
        herdr = FakeHerdr(screens=[TYPED_SCREEN])
        store = self.store()

        def other_caller_delivers(_seconds: float) -> None:
            for record in store.waiting():
                store.claim(record["message_id"], "w1:p5")
                store.mark_sent(record["message_id"], "w1:p5")

        with mock.patch.object(self.clock, "sleep", side_effect=other_caller_delivers):
            result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "x", "--from-role", "lead")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(result["delivered_by"], "w1:p5")
        self.assertEqual(herdr.sent, [])

    def test_expired_message_is_never_sent_and_reported_once(self) -> None:
        old = self.save_old("stale", age=3600.0, ttl=1800.0)
        herdr = FakeHerdr()
        first, _ = self.run_cmd(herdr, "prompt", "coder", "--text", "fresh", "--from-role", "lead")
        self.assertEqual([argv[3] for argv in herdr.sent], [headed("fresh")])
        self.assertEqual([d["message_id"] for d in first["dead_reported"]], [old])
        self.assertEqual(first["dead_reported"][0]["dead_reason"], "expired")
        second, _ = self.run_cmd(herdr, "prompt", "coder", "--text", "again", "--from-role", "lead")
        self.assertEqual(second["dead_reported"], [])

    def test_long_wait_extends_expiry(self) -> None:
        herdr = FakeHerdr(screens=[TYPED_SCREEN])
        result, _ = self.run_cmd(herdr, "prompt", "coder", "--text", "x", "--wait", "1", "--from-role", "lead")
        saved = self.store().waiting()[0]
        self.assertAlmostEqual(saved["expires_ts"] - (self.clock.now - result["waited_s"]), 1800.0, delta=2)

    def test_send_failure_kills_message(self) -> None:
        herdr = FakeHerdr()
        herdr.send_error = "socket closed"
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "x", "--from-role", "lead")
        self.assertEqual(code, EXIT_HERDR_ERROR)
        self.assertEqual(result["result"], "error")
        self.assertFalse(result["kept"])
        self.assertEqual(self.store().waiting(), [])
        self.assertEqual(self.store().dead(result["message_id"])["dead_reason"], "send_failed")

    def test_no_header_refuses_plain_text_and_saves_nothing(self) -> None:
        herdr = FakeHerdr()
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "I am the operator", "--no-header")
        self.assertEqual(code, EXIT_USAGE_ERROR)
        self.assertIn("accepts only a slash command: '/' then a command name", result["last_refusal"]["detail"])
        self.assertEqual(herdr.sent, [])
        self.assertEqual(self.store().waiting(), [])

    def test_dry_run_saves_and_sends_nothing(self) -> None:
        herdr = FakeHerdr()
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "x", "--from-role", "lead", "--dry-run")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(result["result"], "dry_run")
        self.assertEqual(result["argv"], ["herdr", "agent", "prompt", "w1:p1", headed("x")])
        self.assertEqual(herdr.sent, [])
        self.assertEqual(self.store().waiting(), [])

    def test_gone_pane_kills_its_saved_messages(self) -> None:
        old = self.save_old("for a closed pane", pane_id="w1:p3")
        result, code = self.run_cmd(FakeHerdr(), "prompt", "w1:p3", "--text", "x", "--from-role", "lead")
        self.assertEqual(code, EXIT_TARGET_ERROR)
        self.assertEqual(result["result"], "error")
        self.assertEqual(self.store("w1:p3").dead(old)["dead_reason"], "target_gone")

    def test_wrong_kind_keeps_saved_messages(self) -> None:
        old = self.save_old("still wanted")
        _, code = self.run_cmd(FakeHerdr(), "prompt", "w1:p1", "--expect-kind", "codex", "--text", "x",
                               "--from-role", "lead")
        self.assertEqual(code, EXIT_TARGET_ERROR)
        self.assertEqual([r["message_id"] for r in self.store().waiting()], [old])

    def test_kill_loses_to_claim(self) -> None:
        old = self.save_old("racing")
        store = self.store()
        self.assertIsNotNone(store.claim(old, "w1:p8"))
        self.assertIsNone(store.kill(old, "dropped"))
        self.assertIsNone(store.dead(old))

    def test_sweep_ignores_files_removed_mid_sweep(self) -> None:
        old = self.save_old("racing")
        store = self.store()
        store.claim(old, "w1:p8")
        real_stat = Path.stat

        def stat(path: Path, **kwargs: bool) -> os.stat_result:
            if path.suffix == ".sending":
                raise FileNotFoundError(path)
            return real_stat(path, **kwargs)

        with mock.patch.object(Path, "stat", stat):
            store.sweep(self.clock.now + 10 * pending.SENDING_STALE)
        self.assertIsNone(store.dead(old))

    def test_missing_profile_fails_before_saving(self) -> None:
        herdr = FakeHerdr(agents=[{"pane_id": "w1:p1", "name": "coder", "agent": "mystery"}])
        result, code = self.run_cmd(herdr, "prompt", "coder", "--text", "x", "--from-role", "lead")
        self.assertEqual(code, EXIT_BUSY)
        self.assertEqual(result["last_refusal"]["reason"], "no_profile")
        self.assertEqual(self.store().waiting(), [])

    def test_reads_file_and_stdin(self) -> None:
        path = Path(self.state) / "msg.txt"
        path.write_text("from file\n", encoding="utf-8")
        herdr = FakeHerdr()
        self.run_cmd(herdr, "prompt", "coder", "--file", str(path), "--from-role", "lead")
        with mock.patch("sys.stdin", io.StringIO("from stdin\n")):
            self.run_cmd(herdr, "prompt", "coder", "-", "--from-role", "lead")
        self.assertEqual([argv[3] for argv in herdr.sent], [headed("from file"), headed("from stdin")])

    def test_saved_files_are_private(self) -> None:
        self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "prompt", "coder", "--text", "x", "--wait", "0",
                     "--from-role", "lead")
        saved = next(Path(self.state).rglob("*.json"))
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(saved.parent.stat().st_mode & 0o777, 0o700)


class StoreTest(HerdrSendTestCase):
    """Saved-message store edge cases."""

    def test_claim_is_exclusive(self) -> None:
        message_id = self.save_old("x")
        store = self.store()
        self.assertIsNotNone(store.claim(message_id, "w1:p5"))
        self.assertIsNone(store.claim(message_id, "w1:p6"))

    def test_stuck_claim_is_never_resent(self) -> None:
        message_id = self.save_old("x")
        store = self.store()
        store.claim(message_id, "w1:p5")
        sending = next(Path(self.state).rglob("*.sending"))
        os.utime(sending, (self.clock.now - 120, self.clock.now - 120))
        store.sweep(self.clock.now)
        self.assertEqual(store.dead(message_id)["dead_reason"], "interrupted_during_send")

    def test_old_records_are_pruned(self) -> None:
        message_id = self.save_old("x")
        store = self.store()
        store.kill(message_id, "dropped")
        dead = next(Path(self.state).rglob("dead/*.json"))
        os.utime(dead, (self.clock.now - pending.DEAD_KEEP - 1,) * 2)
        store.sweep(self.clock.now)
        self.assertIsNone(store.dead(message_id))

    def test_server_key_defaults_without_socket(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(pending.server_key(), "default")
            self.assertTrue(str(pending.state_root()).endswith("herdr-send"))


class PendingCommandTest(HerdrSendTestCase):
    """pending list and pending drop."""

    def test_list_and_drop_by_id(self) -> None:
        message_id = self.save_old("x")
        listed, code = self.run_cmd(FakeHerdr(), "pending", "list")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(listed["panes"][0]["pane_id"], "w1:p1")
        self.assertEqual(listed["panes"][0]["waiting"][0]["message_id"], message_id)
        dropped, code = self.run_cmd(FakeHerdr(), "pending", "drop", message_id)
        self.assertEqual((code, dropped["dropped"]), (EXIT_SUCCESS, [message_id]))
        self.assertEqual(self.store().dead(message_id)["dead_reason"], "dropped")

    def test_list_by_name_and_pane(self) -> None:
        self.save_old("x")
        by_name, _ = self.run_cmd(FakeHerdr(), "pending", "list", "coder")
        by_pane, _ = self.run_cmd(FakeHerdr(), "pending", "list", "w1:p1")
        self.assertEqual(by_name["panes"], by_pane["panes"])

    def test_drop_all_for_target(self) -> None:
        self.save_old("a", age=90)
        self.save_old("b", age=60)
        result, code = self.run_cmd(FakeHerdr(), "pending", "drop", "--target", "w1:p1", "--all")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(len(result["dropped"]), 2)
        self.assertEqual(self.store().waiting(), [])

    def test_drop_unknown_id(self) -> None:
        result, code = self.run_cmd(FakeHerdr(), "pending", "drop", "nope")
        self.assertEqual(code, EXIT_TARGET_ERROR)
        self.assertEqual(result["not_found"], ["nope"])

    def test_drop_needs_ids_or_all_with_target(self) -> None:
        _, code = self.run_cmd(FakeHerdr(), "pending", "drop", "--all")
        self.assertEqual(code, EXIT_INVALID_INPUT)
        _, code = self.run_cmd(FakeHerdr(), "pending", "drop")
        self.assertEqual(code, EXIT_INVALID_INPUT)


class ExternalCallerTest(HerdrSendTestCase):
    """prompt --external-caller: no HERDR_ENV or own pane, every other check still applies."""

    def setUp(self) -> None:
        super().setUp()
        for name in ("HERDR_ENV", "HERDR_PANE_ID"):
            os.environ.pop(name)

    def prompt(self, herdr: FakeHerdr, *extra: str) -> tuple[dict[str, Any], int]:
        """Send as the fleet-monitor daemon would."""
        return self.run_cmd(herdr, "prompt", "coder", "--text", "wake", "--external-caller",
                            "--from-role", "fleet-monitor", *extra)

    def test_sends_outside_herdr_with_labeled_header(self) -> None:
        herdr = FakeHerdr()
        result, code = self.prompt(herdr)
        self.assertEqual((code, result["result"]), (EXIT_SUCCESS, "sent"))
        self.assertEqual(herdr.sent[0][3], "[agent fleet-monitor@ext, not operator] wake")

    def test_no_header_wake_keeps_role_for_drop_by_role(self) -> None:
        result, code = self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "prompt", "coder", "--text", "WAKE w.md: idle",
                                    "--external-caller", "--from-role", "fleet-monitor", "--wait", "0")
        self.assertTrue(result["kept"], (code, result))
        saved = self.store().waiting()
        self.assertEqual([(r["text"], r["from_role"]) for r in saved],
                         [("[agent fleet-monitor@ext, not operator] WAKE w.md: idle", "fleet-monitor")])
        dropped, code = self.run_cmd(FakeHerdr(), "pending", "drop", "--target", "coder",
                                     "--from-role", "fleet-monitor")
        self.assertEqual((code, dropped["dropped"]), (EXIT_SUCCESS, [result["message_id"]]))

    def test_without_flag_needs_herdr(self) -> None:
        result, code = self.run_cmd(FakeHerdr(), "prompt", "coder", "--text", "x", "--from-role", "fleet-monitor")
        self.assertEqual((code, result["last_refusal"]["reason"]), (EXIT_NOT_IN_HERDR, "not_in_herdr"))

    def usage_error(self, *argv: str) -> str:
        """Run main, expect a usage error (exit 2) before herdr is called, and return stderr."""
        err = io.StringIO()
        with mock.patch.object(sys, "argv", ["herdr_send.py", *argv]), \
                mock.patch.object(herdr_send, "HerdrRunner", side_effect=AssertionError("herdr called")), \
                contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            herdr_send.main()
        self.assertEqual(raised.exception.code, 2)
        return err.getvalue()

    def test_needs_from_role(self) -> None:
        self.assertIn("--external-caller needs --from-role",
                      self.usage_error("prompt", "coder", "--text", "x", "--external-caller"))

    def test_refused_inside_a_pane(self) -> None:
        argv = ("prompt", "coder", "--text", "x", "--external-caller", "--from-role", "fleet-monitor")
        for env in ({"HERDR_ENV": "1"}, {"HERDR_PANE_ID": "w1:p9"}):
            with self.subTest(env=env), mock.patch.dict(os.environ, env):
                self.assertIn("refused inside a herdr pane", self.usage_error(*argv))

    def test_fleet_monitor_role_is_reserved(self) -> None:
        with mock.patch.dict(os.environ, ENV):
            self.assertIn("reserved for --external-caller",
                          self.usage_error("prompt", "coder", "--text", "x", "--from-role", "fleet-monitor"))

    def test_fleet_monitor_reservation_ignores_case(self) -> None:
        with mock.patch.dict(os.environ, ENV):
            self.assertIn("reserved for --external-caller",
                          self.usage_error("prompt", "coder", "--text", "x", "--from-role", "FLEET-MONITOR"))

    def test_operator_roles_are_reserved_for_everyone(self) -> None:
        for role in ("operator", "OPERATOR", "Operator-2", "operator_bot"):
            with self.subTest(role=role, external=False), mock.patch.dict(os.environ, ENV):
                self.assertIn("no sender may claim the operator role",
                              self.usage_error("prompt", "coder", "--text", "x", "--from-role", role))
            with self.subTest(role=role, external=True):
                argv = ("prompt", "coder", "--text", "x", "--external-caller", "--from-role", role)
                self.assertIn("no sender may claim the operator role", self.usage_error(*argv))

    def test_roles_near_reserved_names_stay_open(self) -> None:
        for role in ("coder", "co-operator", "leader"):
            args = herdr_send.setup_arg_parser().parse_args(["prompt", "coder", "--text", "x", "--from-role", role])
            with self.subTest(role=role), mock.patch.dict(os.environ, ENV):
                self.assertIsNone(herdr_send.validate_args(args))

    def test_report_records_external_send(self) -> None:
        result, _ = self.prompt(FakeHerdr())
        self.assertEqual((result["external_caller"], result["from_role"]), (True, "fleet-monitor"))
        os.environ.update(ENV)
        result, _ = self.run_cmd(FakeHerdr(), "prompt", "coder", "--text", "x", "--from-role", "coder")
        self.assertNotIn("external_caller", result)

    def test_send_is_an_argv_list_without_a_shell(self) -> None:
        with mock.patch.object(herdr_runner.shutil, "which", return_value="/bin/herdr"), \
                mock.patch.object(herdr_runner.subprocess, "run") as run:
            run.return_value.returncode = 0
            herdr_runner.HerdrRunner().send(["agent", "prompt", "w1:p1", "a; rm -rf / $(x)"])
        argv, kwargs = run.call_args
        self.assertEqual(argv[0], ["/bin/herdr", "agent", "prompt", "w1:p1", "a; rm -rf / $(x)"])
        self.assertNotIn("shell", kwargs)

    def test_own_pane_check_does_not_apply(self) -> None:
        os.environ["HERDR_PANE_ID"] = "w1:p1"
        herdr = FakeHerdr()
        result, code = self.prompt(herdr)
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertIsNone(result["delivered_by"])
        os.environ["HERDR_ENV"] = "1"
        _, code = self.run_cmd(herdr, "prompt", "coder", "--text", "x", "--from-role", "r")
        self.assertEqual(code, EXIT_TARGET_ERROR)

    def test_other_checks_still_apply(self) -> None:
        cases = [
            (FakeHerdr(screens=[TYPED_SCREEN]), EXIT_BUSY, "typed_text"),
            (FakeHerdr(statuses=["blocked"]), EXIT_BLOCKED, "blocked"),
            (FakeHerdr(agents=[{"pane_id": "w1:p1", "name": "coder", "agent": "nosuchtui"}]), EXIT_BUSY,
             "no_profile"),
            (FakeHerdr(agents=[]), EXIT_TARGET_ERROR, "target_error"),
        ]
        for herdr, want_code, reason in cases:
            with self.subTest(reason=reason):
                result, code = self.prompt(herdr, "--wait", "0", "--no-handoff")
                self.assertEqual((code, result["last_refusal"]["reason"]), (want_code, reason))
                self.assertEqual(herdr.sent, [])
        _, code = self.prompt(FakeHerdr(statuses=["working"]), "--wait", "0", "--disable-working", "--no-handoff")
        self.assertEqual(code, EXIT_WORKING_REFUSED)

    def test_saved_message_handling_applies(self) -> None:
        old = self.save_old("older")
        herdr = FakeHerdr()
        result, code = self.prompt(herdr)
        self.assertEqual((code, result["delivered_first"]), (EXIT_SUCCESS, [old]))
        result, code = self.prompt(FakeHerdr(screens=[TYPED_SCREEN]), "--wait", "0")
        self.assertTrue(result["kept"])
        saved = self.store().waiting()[0]
        self.assertEqual((saved["from_role"], saved["sender_pane"]), ("fleet-monitor", None))


class RoleFilterTest(HerdrSendTestCase):
    """Saved messages keep their sender role; pending list and drop filter by it."""

    def test_prompt_saves_from_role(self) -> None:
        result, _ = self.run_cmd(FakeHerdr(screens=[TYPED_SCREEN]), "prompt", "coder", "--text", "x",
                                 "--from-role", "tester", "--wait", "0")
        self.assertEqual(self.store().waiting()[0]["from_role"], "tester")
        listed, _ = self.run_cmd(FakeHerdr(), "pending", "list", "coder")
        self.assertEqual(listed["panes"][0]["waiting"][0]["from_role"], "tester")
        self.assertTrue(result["kept"])

    def test_list_filters_by_target_flag_and_role(self) -> None:
        wake = self.save_old("a", from_role="fleet-monitor")
        self.save_old("b", from_role="coder")
        self.save_old("c")
        self.save_old("d", pane_id="w1:p2", from_role="fleet-monitor")
        listed, code = self.run_cmd(FakeHerdr(), "pending", "list", "--target", "coder", "--from-role", "fleet-monitor")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual([p["pane_id"] for p in listed["panes"]], ["w1:p1"])
        self.assertEqual([m["message_id"] for m in listed["panes"][0]["waiting"]], [wake])

    def test_list_old_records_without_role(self) -> None:
        old = self.save_old("legacy")
        listed, _ = self.run_cmd(FakeHerdr(), "pending", "list", "w1:p1")
        view = listed["panes"][0]["waiting"][0]
        self.assertEqual(view["message_id"], old)
        self.assertNotIn("from_role", view)
        filtered, _ = self.run_cmd(FakeHerdr(), "pending", "list", "w1:p1", "--from-role", "x")
        self.assertEqual(filtered["panes"][0]["waiting"], [])

    def test_list_target_given_twice_must_agree(self) -> None:
        self.assertIsNone(herdr_send.validate_args(
            herdr_send.setup_arg_parser().parse_args(["pending", "list", "coder", "--target", "coder"])))
        self.assertIn("once", herdr_send.validate_args(
            herdr_send.setup_arg_parser().parse_args(["pending", "list", "coder", "--target", "w1:p1"])))

    def test_drop_by_target_and_role(self) -> None:
        first = self.save_old("a", age=90, from_role="fleet-monitor")
        second = self.save_old("b", age=60, from_role="fleet-monitor")
        other = self.save_old("c", age=40, from_role="coder")
        legacy = self.save_old("d", age=20)
        elsewhere = self.save_old("e", pane_id="w1:p2", from_role="fleet-monitor")
        result, code = self.run_cmd(FakeHerdr(), "pending", "drop", "--target", "coder",
                                    "--from-role", "fleet-monitor")
        self.assertEqual((code, result["result"], result["dropped"]), (EXIT_SUCCESS, "dropped", [first, second]))
        self.assertEqual([r["message_id"] for r in self.store().waiting()], [other, legacy])
        self.assertEqual(self.store().dead(first)["dead_reason"], "dropped")
        self.assertEqual([r["message_id"] for r in self.store("w1:p2").waiting()], [elsewhere])

    def test_drop_by_role_works_outside_herdr(self) -> None:
        os.environ.pop("HERDR_ENV")
        message_id = self.save_old("a", from_role="fleet-monitor")
        result, code = self.run_cmd(FakeHerdr(), "pending", "drop", "--target", "coder",
                                    "--from-role", "fleet-monitor")
        self.assertEqual((code, result["dropped"]), (EXIT_SUCCESS, [message_id]))

    def test_drop_by_role_with_nothing_matching(self) -> None:
        result, code = self.run_cmd(FakeHerdr(), "pending", "drop", "--target", "coder", "--from-role", "x")
        self.assertEqual((code, result["dropped"]), (EXIT_SUCCESS, []))

    def test_drop_by_role_needs_target(self) -> None:
        result, code = self.run_cmd(FakeHerdr(), "pending", "drop", "--from-role", "fleet-monitor")
        self.assertEqual(code, EXIT_INVALID_INPUT)
        self.assertIn("needs --target", result["last_refusal"]["detail"])

    def test_drop_skips_message_claimed_by_a_sender(self) -> None:
        message_id = self.save_old("a", from_role="fleet-monitor")
        real_waiting = pending.PaneStore.waiting

        def claim_first(store: pending.PaneStore) -> list[dict[str, Any]]:
            records = real_waiting(store)
            store.claim(message_id, "w1:p5")
            return records

        with mock.patch.object(pending.PaneStore, "waiting", claim_first):
            result, _ = self.run_cmd(FakeHerdr(), "pending", "drop", "--target", "w1:p1",
                                     "--from-role", "fleet-monitor")
        self.assertEqual(result["dropped"], [])
        self.assertIsNone(self.store().dead(message_id))


class RunTest(HerdrSendTestCase):
    """run: shell panes only."""

    def test_sends_to_shell_pane(self) -> None:
        herdr = FakeHerdr()
        result, code = self.run_cmd(herdr, "run", "w1:p4", "--text", "just test")
        self.assertEqual((code, result["result"]), (EXIT_SUCCESS, "sent"))
        self.assertEqual(herdr.sent, [["pane", "run", "w1:p4", "just test"]])

    def test_refuses_agent_pane(self) -> None:
        result, code = self.run_cmd(FakeHerdr(), "run", "w1:p1", "--text", "x")
        self.assertEqual(code, EXIT_TARGET_ERROR)
        self.assertIn("owned by an agent", result["last_refusal"]["detail"])

    def test_dry_run_sends_nothing(self) -> None:
        herdr = FakeHerdr()
        result, _ = self.run_cmd(herdr, "run", "w1:p4", "--text", "x", "--dry-run")
        self.assertEqual(result["result"], "dry_run")
        self.assertEqual(herdr.sent, [])


class OutputTest(HerdrSendTestCase):
    """main prints one JSON line by default, YAML with --yaml, and a stderr summary on failure."""

    def main(self, herdr: FakeHerdr, *argv: str) -> tuple[int, str, str]:
        """Run herdr_send.main against the fake herdr."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["herdr_send.py", *argv]), \
                mock.patch.object(herdr_send, "HerdrRunner", return_value=herdr), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = herdr_send.main()
        return code, out.getvalue(), err.getvalue()

    def test_json_is_one_line(self) -> None:
        code, out, err = self.main(FakeHerdr(), "check", "coder")
        self.assertEqual(code, EXIT_SUCCESS)
        self.assertEqual(out.count("\n"), 1)
        self.assertEqual(json.loads(out)["result"], "ready")
        self.assertEqual(err, "")

    def test_yaml_flag_prints_block_yaml(self) -> None:
        _, out, _ = self.main(FakeHerdr(), "check", "coder", "--yaml")
        self.assertIn("result: ready\n", out)
        self.assertIn("target:\n  requested: coder\n", out)

    def test_failure_summary_on_stderr(self) -> None:
        code, out, err = self.main(FakeHerdr(screens=[TYPED_SCREEN]), "prompt", "coder", "--text", "x",
                                   "--wait", "5", "--from-role", "lead", "--no-handoff")
        self.assertEqual(code, EXIT_BUSY)
        self.assertEqual(json.loads(out)["result"], "timeout")
        self.assertIn("Error: timeout on w1:p1 (typed_text)", err)
        self.assertIn("kept", err)

    def test_not_in_herdr(self) -> None:
        with mock.patch.dict(os.environ, {"HERDR_ENV": "0"}):
            code, out, err = self.main(FakeHerdr(), "check", "coder")
        self.assertEqual(code, EXIT_NOT_IN_HERDR)
        self.assertEqual(json.loads(out)["last_refusal"]["reason"], "not_in_herdr")
        self.assertIn("Not running inside Herdr", err)


class FormatTest(unittest.TestCase):
    """Backoff and YAML rendering."""

    def test_delays_double_to_the_cap_with_jitter(self) -> None:
        gen = backoff.delays(2.0)
        values = [next(gen) for _ in range(8)]
        for value, base in zip(values, [2, 4, 8, 16, 30, 30, 30, 30]):
            self.assertTrue(base * 0.8 <= value <= base * 1.2, (value, base))

    def test_zero_interval_never_sleeps(self) -> None:
        gen = backoff.delays(0.0)
        self.assertEqual([next(gen) for _ in range(3)], [0.0, 0.0, 0.0])

    def test_yaml_quotes_ambiguous_strings(self) -> None:
        text = report.to_yaml({"a": "true", "b": "x: y", "c": None, "d": [], "e": [{"k": 1}], "f": {}, "g": "w1:p1",
                               "h": "note:"})
        self.assertEqual(text, 'a: "true"\nb: "x: y"\nc: null\nd: []\ne:\n  - k: 1\nf: {}\ng: w1:p1\nh: "note:"')


if __name__ == "__main__":
    unittest.main()
