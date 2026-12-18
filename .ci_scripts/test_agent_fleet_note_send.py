#!/usr/bin/env python3
"""Tests for showing agent notes through the fleet notifier (R-FLEET-165, R-FLEET-166, R-FLEET-167)."""

from __future__ import annotations

import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

from agent_fleet_test_support import FakeNotifyHost, lib

note_send = lib("note_send")
notes = lib("notes")
notify = lib("notify")
degraded = lib("degraded")
eventlog = lib("eventlog")
yaml_lite = lib("yamlio").yaml_lite

NOW = 1_797_429_900.0  # 2026-12-16T14:05:00Z
QUIET = {"start": "22:00", "end": "07:00"}


class SendCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / "decisions.yaml"
        self.event_log = self.root / "event_log.yaml"
        self.cards: list[dict] = []
        self.host = FakeNotifyHost(commands=("notify-send",), bus=True)
        self.policy: dict = {"notify": {"quiet_hours": QUIET}}

    def fleet(self) -> object:
        self.log.write_text(yaml_lite.dumps({"meta": {"id": "x"}, "open": self.cards, "answered": []}),
                            encoding="utf-8")

        def event(text: str) -> None:
            eventlog.append(self.event_log, text, NOW, eventlog.Limits())

        notifier = notify.Notifier(self.policy, self.host.host(), event,
                                   degraded.DegradedStates(self.event_log, event))
        return note_send.Fleet("alpha", self.policy, [self.log, self.log], self.event_log, notifier)

    def add(self, at: float, level: str = "fyi", sender: str = "captain", outcome: str = "", *, body: str = "body",
            link: str = "", captain_line: str = "", key_at: float | None = None) -> object:
        key = notes.note_key("alpha", sender, at if key_at is None else key_at)
        self.cards.append({"letter": "A", "type": "question", "key": key, "question": f"alpha: {key}",
                           "context": notes.card_context(body, level, link, captain_line), "owner": "operator",
                           "status": "open", "requester": sender, "created": eventlog.stamp(at)})
        if outcome:
            eventlog.append(self.event_log, f"NOTIFY {key} {outcome}", at, eventlog.Limits())
        return notes.Recorded(key, at, level, sender, f"alpha: {key}", body, link, captain_line, outcome)

    def lines(self) -> list[str]:
        return [line.split(" ", 1)[1] for line in eventlog.entries(self.event_log.read_text(encoding="utf-8"))]


class DeliverTests(SendCase):
    def test_an_urgent_note_is_critical_with_the_link_last(self) -> None:
        note = self.add(NOW, "urgent", body="CI fails.\nApprove?", link="https://ci.example/1",
                        captain_line="Captain: captain is hung")
        self.assertEqual(note_send.deliver(self.fleet(), note, NOW), "sent")
        self.assertEqual(self.host.runs, [["notify-send", "--urgency", "critical", "--", note.title,
                                           "CI fails.\nApprove?\nCaptain: captain is hung\nhttps://ci.example/1"]])
        self.assertEqual(self.lines()[-1], f"NOTIFY {note.key} sent")

    def test_an_fyi_note_is_normal(self) -> None:
        note = self.add(NOW)
        note_send.deliver(self.fleet(), note, NOW)
        self.assertEqual(self.host.runs[0][:3], ["notify-send", "--urgency", "normal"])

    def test_over_its_rate_limit_the_card_stays_and_nothing_is_shown(self) -> None:
        self.add(NOW - 600, "urgent", outcome="sent")
        note = self.add(NOW, "urgent")
        self.assertEqual(note_send.deliver(self.fleet(), note, NOW), "skipped: rate limit")
        self.assertEqual(self.host.runs, [])
        self.assertEqual(self.lines()[-1], f"NOTIFY {note.key} skipped: rate limit")
        self.assertIn(note.key, self.log.read_text(encoding="utf-8"))

    def test_quiet_hours_hold_fyi_and_send_urgent(self) -> None:
        self.host.minutes = 23 * 60
        fyi = self.add(NOW, "fyi")
        urgent = self.add(NOW + 1, "urgent")
        self.assertEqual(note_send.deliver(self.fleet(), fyi, NOW), "skipped: quiet hours")
        self.assertEqual(note_send.deliver(self.fleet(), urgent, NOW), "sent")
        self.assertEqual(len(self.host.runs), 1)

    def test_a_dropped_note_says_so(self) -> None:
        self.host.minutes = 23 * 60
        self.policy["notify"]["notes"] = {"fyi": {"quiet_hours": "drop"}}
        self.assertEqual(note_send.deliver(self.fleet(), self.add(NOW), NOW), "skipped: quiet hours, dropped")

    def test_the_next_note_shown_counts_the_held_ones(self) -> None:
        self.add(NOW - 7200, outcome="sent")
        self.add(NOW - 3000, outcome="skipped: rate limit")
        self.add(NOW - 2000, "urgent", "coord", outcome="skipped: quiet hours")
        self.add(NOW - 1000, outcome="skipped: quiet hours, dropped")
        note = self.add(NOW, link="https://x.example")
        self.assertEqual(note_send.deliver(self.fleet(), note, NOW), "sent")
        clock = notes.local_clock(NOW - 7200)
        self.assertEqual(self.host.runs[0][-1], f"body\n+2 more since {clock}; see the decision log\nhttps://x.example")

    def test_a_failed_notification_is_reported_and_the_card_stays(self) -> None:
        self.host.commands = set()
        self.policy["notify"]["desktop"] = "on"
        note = self.add(NOW)
        self.assertEqual(note_send.deliver(self.fleet(), note, NOW), "failed: notify-send not found")
        self.assertIn(note.key, self.log.read_text(encoding="utf-8"))


class ClockTests(SendCase):
    """A rate limit runs from when this host showed a note, never from the time in a sender's key."""

    def test_held_notes_hours_apart_still_go_out_one_per_hour(self) -> None:
        first = self.add(NOW - 7200, outcome="skipped: quiet hours")
        second = self.add(NOW - 3600, "fyi", "coord", outcome="skipped: quiet hours")
        self.assertEqual(note_send.deliver_held(self.fleet(), NOW),
                         [f"{first.key} sent", f"{second.key} skipped: rate limit"])
        self.assertEqual(len(self.host.runs), 1)

    def test_a_new_note_right_after_a_held_one_is_shown_is_rate_limited(self) -> None:
        held = self.add(NOW - 7200, outcome="skipped: quiet hours")
        self.assertEqual(note_send.deliver_held(self.fleet(), NOW), [f"{held.key} sent"])
        note = self.add(NOW + 60)
        self.assertEqual(note_send.deliver(self.fleet(), note, NOW + 60), "skipped: rate limit")

    def test_the_key_s_stamp_is_never_read_as_a_time(self) -> None:
        self.add(NOW - 600, "urgent", outcome="sent", key_at=NOW - 86_400)
        note = self.add(NOW, "urgent", key_at=NOW + 86_400)
        self.assertEqual(note_send.deliver(self.fleet(), note, NOW), "skipped: rate limit")

    def test_held_notes_go_out_in_the_order_their_cards_were_made(self) -> None:
        later = self.add(NOW - 300, "urgent", outcome="skipped: quiet hours", key_at=NOW - 9000)
        earlier = self.add(NOW - 600, "urgent", "coord", outcome="skipped: quiet hours", key_at=NOW)
        self.assertEqual(note_send.deliver_held(self.fleet(), NOW), [f"{earlier.key} sent", f"{later.key} sent"])


class DeliverHeldTests(SendCase):
    def test_nothing_is_sent_during_quiet_hours(self) -> None:
        self.host.minutes = 23 * 60
        self.add(NOW - 60, outcome="skipped: quiet hours")
        self.assertEqual(note_send.deliver_held(self.fleet(), NOW), [])
        self.assertEqual(self.host.runs, [])

    def test_after_quiet_hours_the_oldest_held_note_is_shown_and_the_rest_rate_limited(self) -> None:
        first = self.add(NOW - 600, outcome="skipped: quiet hours")
        second = self.add(NOW - 300, "fyi", "coord", outcome="skipped: quiet hours")
        self.add(NOW - 200, outcome="skipped: quiet hours, dropped")
        self.add(NOW - 100, outcome="sent")
        self.assertEqual(note_send.deliver_held(self.fleet(), NOW),
                         [f"{first.key} skipped: rate limit", f"{second.key} skipped: rate limit"])

    def test_held_notes_go_out_oldest_first_within_their_limits(self) -> None:
        first = self.add(NOW - 600, outcome="skipped: quiet hours")
        second = self.add(NOW - 300, "fyi", "coord", outcome="skipped: quiet hours")
        third = self.add(NOW - 200, "urgent", "coord", outcome="skipped: quiet hours")
        self.assertEqual(note_send.deliver_held(self.fleet(), NOW),
                         [f"{first.key} sent", f"{second.key} skipped: rate limit", f"{third.key} sent"])
        self.assertEqual([run[-2] for run in self.host.runs], [first.title, third.title])
        self.assertIn("+1 more since", self.host.runs[1][-1])


class RotationTests(SendCase):
    """A window that reaches back past the start of the event log reads its newest rotated backup too."""

    def backup(self, rotated: float, *lines: str) -> Path:
        name = f"{self.event_log.name}.bak-{datetime.fromtimestamp(rotated, timezone.utc):%Y%m%dT%H%M%S}-000000-rotate"
        path = self.event_log.with_name(name)
        path.write_text("".join(eventlog.quoted_line(line) for line in lines), encoding="utf-8")
        return path

    def test_read_since_adds_the_newest_backup_only_when_the_log_started_after_the_window(self) -> None:
        self.assertEqual(eventlog.read_since(self.event_log, NOW - 3600), [])
        self.backup(NOW - 7200, "old")
        self.backup(NOW - 600, "newest")
        eventlog.append(self.event_log, "current", NOW, eventlog.Limits())
        lines = [line.split(" ", 1)[-1] for line in eventlog.read_since(self.event_log, NOW - 3600)]
        self.assertEqual(lines, ["newest", "current"])
        lines = [line.split(" ", 1)[-1] for line in eventlog.read_since(self.event_log, NOW - 300)]
        self.assertEqual(lines, ["current"])

    def test_a_hold_survives_rotations_older_than_the_rate_window(self) -> None:
        held = self.add(NOW - 8 * 3600)
        self.backup(NOW - 4 * 3600, f"{eventlog.stamp(NOW - 8 * 3600)} NOTIFY {held.key} skipped: quiet hours")
        self.backup(NOW - 2 * 3600, f"{eventlog.stamp(NOW - 2 * 3600)} unrelated")
        self.assertEqual(note_send.deliver_held(self.fleet(), NOW), [f"{held.key} sent"])
        self.assertEqual(note_send.deliver_held(self.fleet(), NOW), [])
        self.assertEqual(len(self.host.runs), 1)

    def test_a_later_outcome_in_a_backup_resolves_an_old_hold(self) -> None:
        held = self.add(NOW - 8 * 3600)
        self.backup(NOW - 4 * 3600, f"{eventlog.stamp(NOW - 8 * 3600)} NOTIFY {held.key} skipped: quiet hours")
        self.backup(NOW - 2 * 3600, f"{eventlog.stamp(NOW - 3 * 3600)} NOTIFY {held.key} sent")
        self.assertEqual(note_send.deliver_held(self.fleet(), NOW), [])
        self.assertEqual(self.host.runs, [])

    def test_rotation_between_backup_discovery_and_reading_keeps_the_rate_limit(self) -> None:
        self.add(NOW - 600, "urgent", outcome="sent")
        note = self.add(NOW, "urgent")
        locked_file = lib("lockfile").locked_file
        original_lock, original_backups = locked_file.locked, eventlog.backups
        deferred: list[bool] = []

        def rotate(path: Path) -> list[Path]:
            kept = original_backups(path)
            try:
                eventlog.append(path, "unrelated", NOW, eventlog.Limits(max_entries=1))
            except lib("errors").FleetError as error:
                self.assertIn("cannot lock", str(error))
                deferred.append(True)
            return kept
        # Schedule a writer exactly after discovery. A snapshot lock must defer its rotation until after reading.
        with mock.patch.object(eventlog, "backups", side_effect=rotate), \
                mock.patch.object(locked_file, "locked", side_effect=lambda path: original_lock(path, timeout=0)):
            outcome = note_send.deliver(self.fleet(), note, NOW)
        if deferred:
            eventlog.append(self.event_log, "unrelated", NOW, eventlog.Limits(max_entries=1))
        self.assertTrue(original_backups(self.event_log))
        self.assertEqual(outcome, "skipped: rate limit")
        self.assertEqual(self.host.runs, [])

    def test_a_note_shown_before_the_last_rotation_still_counts_against_the_limit(self) -> None:
        shown = self.add(NOW - 600, "urgent")
        self.backup(NOW - 300, f"{eventlog.stamp(NOW - 600)} NOTIFY {shown.key} sent")
        note = self.add(NOW, "urgent")
        self.assertEqual(note_send.deliver(self.fleet(), note, NOW), "skipped: rate limit")


if __name__ == "__main__":
    unittest.main()
