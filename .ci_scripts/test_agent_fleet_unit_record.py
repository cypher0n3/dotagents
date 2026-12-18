#!/usr/bin/env python3
"""Interrupted recovery-record writes retain usable state and permit restoration (R-FLEET-159)."""

from __future__ import annotations

import errno
import io
import json
import unittest
from unittest import mock

import test_agent_fleet_unit_move as move_tests

unit_move = move_tests.unit_move
FLEET, UID = move_tests.FLEET, move_tests.UID


class PartialWriter:
    """A file that takes a partial write before a simulated disk-full error or process interruption."""

    def __init__(self, stream, complete: bool, error: BaseException) -> None:
        self.stream, self.complete, self.error = stream, complete, error
        self.failures = 0

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def __enter__(self):
        self.stream.__enter__()
        return self

    def __exit__(self, *args):
        return self.stream.__exit__(*args)

    def write(self, text):
        if isinstance(text, str) and text.startswith('{') and '"undo_complete"' in text:
            if json.loads(text)['undo_complete'] == self.complete:
                self.failures += 1
                self.stream.write(text[:12])
                self.stream.flush()
                raise self.error
        return self.stream.write(text)


class RecordWriteTests(move_tests.HandoverCase):
    def check_interrupted_write(self, complete: bool, error: BaseException) -> None:
        label = f"fleet-monitor.{FLEET}"
        _, _, spawned = self.hand_over(label)
        record = spawned[0]
        self.age(record)
        original = record.read_bytes()
        self.launchctl.refuse_under = self.new
        original_open = io.open
        streams: list[PartialWriter] = []

        def failing_open(*args, **kwargs):
            stream = PartialWriter(original_open(*args, **kwargs), complete, error)
            streams.append(stream)
            return stream
        with mock.patch.object(io, "open", side_effect=failing_open), self.assertRaises(type(error)):
            self.run_helper(record)
        self.assertTrue(any(stream.failures for stream in streams))
        self.assertEqual(json.loads(record.read_text())["jobs"][0]["label"], label)
        if not complete:
            self.assertEqual(record.read_bytes(), original)
            if isinstance(error, OSError):
                self.assertEqual(self.launchctl.states(), self.before)
                self.assertTrue(self.old.exists())
        self.assertFalse(list(record.parent.glob(f".{record.name}.*.tmp")))
        self.launchctl.refuse_under = None
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, lambda _text: None)
        self.assertEqual(self.launchctl.states(), self.before)
        # An interruption before durable undo intent leaves the original move for the reader to finish.
        folder = self.new if self.new.exists() else self.old
        plist = folder / "launchd" / f"{label}.plist"
        self.assertEqual(self.launchctl.jobs[label].plist, str(plist))
        self.assertTrue(plist.is_file())
        self.assertFalse(record.exists())

    def test_disk_full_during_intent_preserves_the_record_and_still_attempts_restoration(self) -> None:
        self.check_interrupted_write(False, OSError(errno.ENOSPC, "simulated disk full"))

    def test_disk_full_during_completion_preserves_the_record(self) -> None:
        self.check_interrupted_write(True, OSError(errno.ENOSPC, "simulated disk full"))

    def test_process_interruption_during_intent_preserves_the_record(self) -> None:
        self.check_interrupted_write(False, KeyboardInterrupt())

    def test_process_interruption_during_completion_preserves_the_record(self) -> None:
        self.check_interrupted_write(True, KeyboardInterrupt())


if __name__ == "__main__":
    unittest.main()
