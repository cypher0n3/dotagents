#!/usr/bin/env python3
"""Tests for the daemon sending agent notes held for quiet hours once they end (R-FLEET-165)."""

from __future__ import annotations

import unittest
import unittest.mock

from agent_fleet_test_support import lib
from fleet_daemon_test_support import DaemonCase

errors = lib("errors")
eventlog = lib("eventlog")
note_send = lib("note_send")
notes = lib("notes")
yamlio = lib("yamlio")


class HeldNoteTests(DaemonCase):
    def setUp(self) -> None:
        super().setUp()
        self.notify.commands = {"notify-send"}
        self.notify.bus = True
        self.policy["notify"] = {"quiet_hours": {"start": "22:00", "end": "07:00"}}
        self.write_policy()

    def hold(self, at: float, sender: str = "captain", outcome: str = "skipped: quiet hours") -> str:
        key = notes.note_key("alpha", sender, at)
        log = self.root / "agents" / "_data" / "decisions.yaml"
        log.parent.mkdir(parents=True, exist_ok=True)
        data = yamlio.plain(yamlio.load_yaml(log)) if log.is_file() else {"meta": {"id": "x"}, "open": []}
        data["open"].append({"letter": "A", "type": "question", "key": key, "question": f"alpha: held {sender}",
                             "context": notes.card_context("CI fails.", "fyi", "", ""), "owner": "operator",
                             "status": "open", "requester": sender, "created": eventlog.stamp(at)})
        log.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        eventlog.append(self.state / eventlog.EVENT_LOG, f"NOTIFY {key} {outcome}", at, eventlog.Limits())
        return key

    def note_runs(self) -> list[list[str]]:
        return [run for run in self.notify.runs if run[-2].startswith("alpha: held")]

    def notify_lines(self) -> list[str]:
        lines = eventlog.entries((self.state / eventlog.EVENT_LOG).read_text(encoding="utf-8"))
        return [line.split(" ", 1)[1] for line in lines if " NOTIFY note:" in line]

    def test_a_held_note_waits_out_quiet_hours_then_is_shown_once(self) -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        key = self.hold(self.world.now() - 60)
        self.notify.minutes = 23 * 60
        self.run_ticks()
        self.assertEqual(self.note_runs(), [])
        self.notify.minutes = 8 * 60
        self.run_ticks(2)
        [run] = self.note_runs()
        self.assertEqual(run[:3], ["notify-send", "--urgency", "normal"])
        self.assertEqual(run[-1], "CI fails.")
        self.assertEqual(self.notify_lines()[-1], f"NOTIFY {key} sent")
        self.assertTrue(any(entry.get("skip_reason") == f"held-note: {key} sent" for entry in self.log()))

    def test_only_one_fyi_goes_out_per_hour_and_the_rest_are_counted_later(self) -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        first = self.hold(self.world.now() - 120)
        second = self.hold(self.world.now() - 60, "coord")
        dropped = self.hold(self.world.now() - 30, outcome="skipped: quiet hours, dropped")
        self.notify.minutes = 8 * 60
        self.run_ticks()
        self.assertEqual(len(self.note_runs()), 1)
        self.assertEqual(self.notify_lines()[-2:], [f"NOTIFY {first} sent", f"NOTIFY {second} skipped: rate limit"])
        self.assertNotIn(f"NOTIFY {dropped} sent", self.notify_lines())

    def card_at(self, key: str, context: str) -> None:
        log = self.root / "agents" / "_data" / "decisions.yaml"
        data = yamlio.plain(yamlio.load_yaml(log))
        data["open"].append({"letter": "B", "type": "question", "key": key, "question": "alpha: damaged",
                             "context": context, "owner": "operator", "status": "open", "requester": "captain",
                             "created": eventlog.stamp(self.world.now())})
        log.write_text(yamlio.dump_yaml(data), encoding="utf-8")

    def heartbeat(self) -> str:
        return yamlio.plain(yamlio.load_yaml(self.state / "state.yaml")).get("heartbeat", "")

    def test_damaged_note_cards_are_skipped_and_the_tick_goes_on(self) -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        key = self.hold(self.world.now() - 60)
        self.card_at("note:alpha:manual", notes.card_context("b", "fyi", "", ""))
        self.card_at(notes.note_key("alpha", "captain", self.world.now() - 30), "no level here")
        self.card_at(notes.note_key("alpha", "captain", self.world.now() - 20), notes.card_context("b", "loud", "", ""))
        eventlog.append(self.state / eventlog.EVENT_LOG, "NOTIFY note:alpha:manual skipped: quiet hours",
                        self.world.now(), eventlog.Limits())
        self.notify.minutes = 8 * 60
        self.run_ticks()
        self.assertEqual(self.notify_lines()[-1], f"NOTIFY {key} sent")
        self.assertEqual(len(self.note_runs()), 1)
        self.assertTrue(self.heartbeat())

    def test_a_failure_in_held_note_delivery_is_an_error_entry_never_a_stop(self) -> None:
        for error in (KeyError("level"), ValueError("bad time"), OSError("disk"), errors.FleetError("log")):
            with self.subTest(error=type(error).__name__), \
                    unittest.mock.patch.object(note_send, "deliver_held", side_effect=error):
                for name in ("state.yaml", "wake_log.yaml"):
                    (self.state / name).unlink(missing_ok=True)
                self.run_ticks()
                self.assertTrue(any(entry.get("decision") == "error"
                                    and entry.get("skip_reason", "").startswith("held notes not sent: ")
                                    for entry in self.log()))
                self.assertTrue(self.heartbeat())


if __name__ == "__main__":
    unittest.main()
