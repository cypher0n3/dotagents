"""THETA launchd exit states must be polled through during moves and restoration (R-FLEET-159)."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import test_agent_fleet_unit_move as moves

unit_move = moves.unit_move
FIXTURES = Path(__file__).resolve().parent / "launchctl-fixtures"


def sigtermed(target):
    """Wrap THETA's genuine captured state excerpt; the outer service block is test normalization."""
    field = (FIXTURES / "print_sigtermed.excerpt.txt").read_text().strip()
    code = int((FIXTURES / "print_sigtermed.exit.txt").read_text().split("=", 1)[1])
    return code, f"{target} = {{\n\t{field}\n}}\n", ""


class TransientLaunchctl(moves.Launchctl):
    """A successful bootout can leave the service visible while its process exits."""

    def __init__(self, jobs):
        super().__init__(jobs, env={})
        self.pending = {}
        self.delay = 2

    def answer(self, argv):
        result = super().answer(argv)
        if argv[1] == "bootout" and not result[0]:
            label = argv[-1].rsplit("/", 1)[-1]
            self.pending[label] = self.delay
            self.jobs[label].loaded, self.jobs[label].running = True, False
        return result

    def print(self, target, label, job):
        if label in self.pending:
            if self.pending[label]:
                self.pending[label] -= 1
                return sigtermed(target)
            del self.pending[label]
            job.loaded, job.running = False, False
        return super().print(target, label, job)


class TransientMoveTests(moves.UnitMoveCase):
    """Every terminating job is awaited; a transient does not strand an originally running job."""

    def setUp(self):
        super().setUp()
        self.launchctl = TransientLaunchctl(self.launchctl.jobs)
        self.label = f"fleet-monitor.{moves.FLEET}"
        self.sleeps = []

    def moving(self, tries=3):
        notes = []
        mover = unit_move.launchd_mover(
            self.launchctl, moves.UID, notes.append, sleep=self.sleeps.append, tries=tries)
        return moves.config_paths.adopt(self.old, self.new, notes.append, mover), notes

    def test_forward_wait_accepts_sigtermed_until_the_job_is_gone(self):
        path, _notes = self.moving()
        self.assertEqual(path, self.new)
        self.assertEqual(self.sleeps, [1, 1])
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.launchctl.jobs[self.label].plist,
                         str(self.new / "launchd" / f"{self.label}.plist"))
        self.assertFalse(unit_move.state_path(self.new).exists())

    def test_undo_waits_for_the_transient_before_reloading_the_original_job(self):
        self.launchctl.raise_after[("bootout", self.label)] = OSError("bootout response lost")
        path, notes = self.moving()
        self.assertEqual(path, self.old)
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.sleeps, [1, 1])
        self.assertEqual(self.launchctl.jobs[self.label].plist,
                         str(self.old / "launchd" / f"{self.label}.plist"))
        self.assertIn("bootout response lost", notes[-1])
        self.assertNotIn("also failed", notes[-1])
        self.assertFalse(self.new.exists())
        self.assertFalse(unit_move.state_path(self.new).exists())

    def test_recovery_waits_for_a_transient_before_bootstrapping(self):
        record = unit_move.state_path(self.new)
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({"old": str(self.old), "new": str(self.new), "jobs": [
            {"label": self.label, "plist": f"{self.label}.plist"}]}))
        self.launchctl.jobs[self.label].running = False
        self.launchctl.pending[self.label] = 2
        notes = []
        unit_move.recover(self.new.parent, moves.FLEET, self.launchctl, moves.UID, notes.append,
                          sleep=self.sleeps.append, own="")
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.sleeps, [1, 1])
        self.assertEqual(self.launchctl.jobs[self.label].plist,
                         str(self.old / "launchd" / f"{self.label}.plist"))
        self.assertFalse(record.exists())
        self.assertEqual(len(notes), 1)
        self.assertIn("after an interrupted move", notes[0])

    def test_only_the_exhausted_forward_bound_fails_and_undo_restores_every_job(self):
        self.launchctl.delay = 1
        path, notes = self.moving(tries=1)
        self.assertEqual(path, self.old)
        self.assertIn("stayed loaded after launchctl bootout", notes[-1])
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertFalse(self.new.exists())
        self.assertFalse(unit_move.state_path(self.new).exists())


class FoundStateTests(unittest.TestCase):
    def test_move_and_watchdog_readers_accept_every_valid_found_state(self):
        launchd = moves.unit_move.launchd
        target = f"gui/{moves.UID}/fleet-monitor.{moves.FLEET}"
        for state in ("SIGTERMed", "xpcproxy", "new state"):
            with self.subTest(state=state):
                captured = sigtermed(target)
                result = captured[0], captured[1].replace("SIGTERMed", state), captured[2]

                def run(_argv, answer=result):
                    return answer
                scheduler = unit_move.Launchd(run, moves.UID, lambda _delay: None, 3)
                self.assertEqual(unit_move._state(scheduler, f"fleet-monitor.{moves.FLEET}"), (True, False))
                loaded, running, _detail, note = launchd.daemon_state(run, moves.FLEET, moves.UID)
                self.assertEqual((loaded, running, note), (True, False, ""))
