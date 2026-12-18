#!/usr/bin/env python3
"""A stale handover reconciles every recorded job before clearing its record (R-FLEET-159)."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

import test_agent_fleet_unit_move as move_tests

unit_move = move_tests.unit_move
FLEET, UID = move_tests.FLEET, move_tests.UID


class InterruptedHandoverTests(move_tests.HandoverCase):
    def interrupted(self, moved: bool) -> Path:
        own = f"fleet-monitor-watchdog.{FLEET}"
        self.launchctl.jobs[own] = move_tests.Job(True, True, plist=str(self.old / "launchd" / f"{own}.plist"))
        self.before = self.launchctl.states()
        record = unit_move.state_path(self.new)
        record.parent.mkdir(parents=True, exist_ok=True)
        jobs = [{"label": label, "plist": f"{label}.plist"} for label in (own, f"fleet-monitor.{FLEET}")]
        record.write_text(json.dumps({"old": str(self.old), "new": str(self.new), "own": own,
                                      "link": None, "jobs": jobs}))
        daemon = self.launchctl.jobs[f"fleet-monitor.{FLEET}"]
        daemon.loaded = daemon.running = False
        if moved:
            os.rename(self.old, self.new)
        self.age(record)
        return record

    def test_stale_recovery_restores_every_job_and_rewrites_plists_before_clearing(self) -> None:
        record = self.interrupted(moved=True)
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, lambda _text: None)
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertFalse(record.exists())
        daemon = f"fleet-monitor.{FLEET}"
        self.assertEqual(self.launchctl.jobs[daemon].plist, str(self.new / "launchd" / f"{daemon}.plist"))
        for plist in (self.new / "launchd").glob("*.plist"):
            self.assertNotIn(str(self.old), plist.read_text())

    def test_a_helper_also_restores_other_jobs_missing_at_handover(self) -> None:
        record = self.interrupted(moved=True)
        self.assertEqual(self.run_helper(record), 0)
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertFalse(record.exists())

    def test_a_record_written_before_the_move_restores_jobs_from_the_old_folder(self) -> None:
        record = self.interrupted(moved=False)
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, lambda _text: None)
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertTrue(self.old.exists())
        self.assertFalse(self.new.exists())
        self.assertFalse(record.exists())


if __name__ == "__main__":
    unittest.main()
