#!/usr/bin/env python3
"""Incomplete handover rollback retains its recovery record (R-FLEET-159)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

import test_agent_fleet_unit_move as move_tests

unit_move = move_tests.unit_move
FLEET, UID = move_tests.FLEET, move_tests.UID


class UndoTests(move_tests.HandoverCase):
    """Restoration retries every unfinished step without unloading its reader."""

    def test_a_failed_helper_undo_keeps_its_record_until_every_job_is_restored(self) -> None:
        label = f"fleet-monitor.{FLEET}"
        _, _, spawned = self.hand_over(label)
        self.launchctl.fail.add(("bootstrap", label))
        with self.assertRaises(unit_move.UnitMoveError):
            self.run_helper(spawned[0])
        self.assertTrue(spawned[0].exists())
        self.assertFalse(self.launchctl.jobs[label].loaded)
        notes: list[str] = []
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, notes.append)
        self.assertTrue(spawned[0].exists())
        self.assertFalse(any("the jobs are back" in note for note in notes))
        self.launchctl.fail.clear()
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, notes.append)
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertFalse(spawned[0].exists())
        self.assertTrue(self.old.exists())
        self.assertEqual(self.launchctl.jobs[label].plist, str(self.old / "launchd" / f"{label}.plist"))

    def test_a_replacement_helper_retries_undo_instead_of_completing_the_move(self) -> None:
        label = f"fleet-monitor.{FLEET}"
        _, _, spawned = self.hand_over(label)
        self.launchctl.fail.add(("bootstrap", label))
        for _ in range(2):
            with self.assertRaises(unit_move.UnitMoveError):
                self.run_helper(spawned[0])
            data = json.loads(spawned[0].read_text())
            self.assertFalse(data["undo_complete"])
            self.assertTrue(data["undo_pending"])
        self.launchctl.fail.clear()
        self.assertEqual(self.run_helper(spawned[0]), 0)
        self.assertTrue(json.loads(spawned[0].read_text())["undo_complete"])
        self.assertEqual(self.launchctl.states(), self.before)
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, lambda _text: None)
        self.assertFalse(spawned[0].exists())

    def test_unfinished_undo_never_unloads_the_reader_itself(self) -> None:
        own, record = self.stale_watchdog_handover()
        self.launchctl.fail.add(("bootstrap", own))
        with self.assertRaises(unit_move.UnitMoveError):
            self.run_helper(record)
        calls = self.launchctl.verbs("bootout", "bootstrap")
        spawned: list[Path] = []
        with mock.patch.object(unit_move, "spawn_helper", side_effect=spawned.append):
            unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, lambda _text: None,
                              own=f"fleet-monitor.{FLEET}")
        self.assertEqual(spawned, [record])
        self.assertEqual(self.launchctl.verbs("bootout", "bootstrap"), calls)
        self.launchctl.fail.clear()
        self.run_helper(record)
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, lambda _text: None)
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertFalse(record.exists())

    def test_retry_unloads_a_new_definition_even_after_the_folder_was_restored(self) -> None:
        own, record = self.stale_watchdog_handover()
        daemon = f"fleet-monitor.{FLEET}"
        self.launchctl.fail.update({("bootstrap", own), ("bootout", daemon)})
        with self.assertRaises(unit_move.UnitMoveError):
            self.run_helper(record)
        self.assertTrue(self.old.exists())
        self.assertFalse(self.new.exists())
        self.assertEqual(self.launchctl.jobs[daemon].plist, str(self.new / "launchd" / f"{daemon}.plist"))
        pending = json.loads(record.read_text())["undo_jobs"]
        self.assertEqual(pending[daemon], {"unload": True, "reload": True})
        self.assertEqual(pending[own], {"unload": False, "reload": True})
        calls = self.launchctl.verbs("bootout", "bootstrap")
        spawned: list[Path] = []
        with mock.patch.object(unit_move, "spawn_helper", side_effect=spawned.append):
            unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, lambda _text: None, own=daemon)
        self.assertEqual(spawned, [record])
        self.assertEqual(self.launchctl.verbs("bootout", "bootstrap"), calls)
        self.launchctl.fail.clear()
        notes: list[str] = []
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, notes.append)
        self.assertEqual(self.launchctl.states(), self.before)
        for label in (own, daemon):
            plist = self.old / "launchd" / f"{label}.plist"
            self.assertEqual(self.launchctl.jobs[label].plist, str(plist))
            self.assertTrue(plist.is_file())
        self.assertFalse(record.exists())
        self.assertIn("the jobs are back", notes[-1])

    def test_a_plist_rewrite_is_retried_even_when_the_folder_was_already_put_back(self) -> None:
        label = f"fleet-monitor.{FLEET}"
        _, _, spawned = self.hand_over(label)
        self.launchctl.refuse_under = self.new
        original = unit_move._rewrite

        def refuse(folder: Path, old: Path, new: Path) -> None:
            if old == self.new:
                raise PermissionError("cannot rewrite plist yet")
            original(folder, old, new)
        with mock.patch.object(unit_move, "_rewrite", side_effect=refuse), \
                self.assertRaises(unit_move.UnitMoveError):
            self.run_helper(spawned[0])
        plist = self.old / "launchd" / f"{label}.plist"
        self.assertIn(str(self.new), plist.read_text())
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, lambda _text: None)
        self.assertIn(str(self.old), plist.read_text())
        self.assertNotIn(str(self.new), plist.read_text())
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertFalse(spawned[0].exists())


if __name__ == "__main__":
    unittest.main()
