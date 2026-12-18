"""Failed inline idle rollback resumes durable unload/reload work (R-FLEET-159, U3-r4)."""

import json
import unittest
from unittest import mock

import test_agent_fleet_unit_idle as idle
import test_agent_fleet_unit_move as moves


class IdleRecoveryTests(unittest.TestCase):
    """A real shipped periodic plist, isolated files and an injected scheduler; never live launchctl."""

    def setUp(self):
        self.case = idle.IdleDefinitionTests("test_a_loaded_idle_watchdog_rebinds_after_bootstrap_work_finishes")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.parent = idle.TerminatingIdleLaunchctl(self.case.launchctl.jobs, self.case.watchdog)
        self.case.launchctl = self.parent
        self.notes = []
        self.armed = False
        self.observed = []

    def interrupted(self):
        """The new bootstrap takes effect; its lost reply arms a failed rollback unload."""
        def run(argv):
            if self.armed and argv[1] in ("bootout", "bootstrap"):
                record = moves.unit_move.state_path(self.case.new)
                self.observed.append((list(argv), json.loads(record.read_text())))
            result = self.parent(argv)
            expected = str(self.case.new / "launchd" / f"{self.case.watchdog}.plist")
            if argv[1] == "bootstrap" and argv[-1] == expected and not self.armed:
                self.armed = True
                self.parent.fail.add(("bootout", self.case.watchdog))
                raise OSError("bootstrap reply lost")
            return result
        mover = moves.unit_move.launchd_mover(run, moves.UID, self.notes.append, sleep=lambda _seconds: None, tries=3)
        path = moves.config_paths.adopt(self.case.old, self.case.new, self.notes.append, mover)
        self.assertEqual(path, self.case.old)
        record = moves.unit_move.state_path(self.case.new)
        self.assertTrue(record.exists())
        self.assertFalse(self.case.new.exists())
        self.assertEqual(self.parent.jobs[self.case.watchdog].plist,
                         str(self.case.new / "launchd" / f"{self.case.watchdog}.plist"))
        return run, mover, record

    def test_recovery_retries_failed_unload_after_folder_rollback_then_adoption_can_retry(self):
        run, mover, record = self.interrupted()
        data = json.loads(record.read_text())
        initial = self.observed[0][1]
        self.assertEqual(initial.get("undo_jobs", {}).get(self.case.watchdog), {"unload": True, "reload": True})
        self.assertIn("failed", initial)
        self.assertFalse(initial["undo_complete"])
        self.assertIn("undo_jobs", data)
        self.assertEqual(data["undo_jobs"][self.case.watchdog], {"unload": True, "reload": True})
        job = next(job for job in data["jobs"] if job["label"] == self.case.watchdog)
        self.assertEqual((job["running"], job["disabled"]), (False, False))
        daemon = f"fleet-monitor.{moves.FLEET}"
        self.assertEqual(data["undo_jobs"][daemon], {"unload": False, "reload": False})
        self.parent.fail.clear()
        offset = len(self.parent.calls)
        moves.unit_move.recover(self.case.new.parent, moves.FLEET, run, moves.UID, self.notes.append,
                                sleep=lambda _seconds: None, own="")
        self.assertFalse(record.exists(), " | ".join(self.notes))
        self.assertEqual(self.parent.states(), self.case.before)
        self.assertEqual(self.parent.jobs[self.case.watchdog].plist,
                         str(self.case.old / "launchd" / f"{self.case.watchdog}.plist"))
        calls = self.parent.calls[offset:]
        self.assertIn(["launchctl", "bootout", f"gui/{moves.UID}/{self.case.watchdog}"], calls)
        expected_bootstrap = ["launchctl", "bootstrap", f"gui/{moves.UID}",
                              str(self.case.old / "launchd" / f"{self.case.watchdog}.plist")]
        self.assertIn(expected_bootstrap, calls)
        before_reload = next(data for argv, data in self.observed if argv == expected_bootstrap)
        self.assertEqual(before_reload["undo_jobs"][self.case.watchdog], {"unload": False, "reload": True})
        self.assertEqual(self.parent.watchdog_runs, [self.case.watchdog] * 2)
        path = moves.config_paths.adopt(self.case.old, self.case.new, self.notes.append, mover)
        self.assertEqual(path, self.case.new)
        self.assertFalse(record.exists())
        self.assertEqual(self.parent.states(), self.case.before)
        self.assertEqual(self.parent.jobs[self.case.watchdog].plist,
                         str(self.case.new / "launchd" / f"{self.case.watchdog}.plist"))
        self.assertEqual(self.parent.watchdog_runs, [self.case.watchdog] * 3)

    def test_repeated_host_failure_keeps_pending_unload_and_original_idle_flags(self):
        run, _mover, record = self.interrupted()
        moves.unit_move.recover(self.case.new.parent, moves.FLEET, run, moves.UID, self.notes.append,
                                sleep=lambda _seconds: None, own="")
        data = json.loads(record.read_text())
        self.assertIn("undo_complete", data)
        self.assertFalse(data["undo_complete"])
        self.assertIn("undo_jobs", data)
        self.assertEqual(data["undo_jobs"][self.case.watchdog], {"unload": True, "reload": True})
        job = next(job for job in data["jobs"] if job["label"] == self.case.watchdog)
        self.assertEqual((job["running"], job["disabled"]), (False, False))
        self.assertTrue(any("restoration unfinished" in note for note in self.notes))

    def test_inline_undo_reader_hands_recovery_to_a_helper_without_unloading_itself(self):
        run, _mover, record = self.interrupted()
        self.parent.fail.clear()
        calls = self.parent.verbs("bootout", "bootstrap")
        spawned = []
        with mock.patch.object(moves.unit_move, "spawn_helper", side_effect=spawned.append):
            moves.unit_move.recover(self.case.new.parent, moves.FLEET, run, moves.UID, self.notes.append,
                                    sleep=lambda _seconds: None, own=self.case.watchdog)
        self.assertEqual(spawned, [record])
        self.assertEqual(self.parent.verbs("bootout", "bootstrap"), calls)
        self.assertEqual(moves.unit_move.run_helper(record, run, moves.UID, sleep=lambda _seconds: None), 0)
        moves.unit_move.recover(self.case.new.parent, moves.FLEET, run, moves.UID, self.notes.append,
                                sleep=lambda _seconds: None, own="")
        self.assertFalse(record.exists())
        self.assertEqual(self.parent.states(), self.case.before)
        self.assertEqual(self.parent.jobs[self.case.watchdog].plist,
                         str(self.case.old / "launchd" / f"{self.case.watchdog}.plist"))

    def test_helper_start_failure_persists_and_recovers_inline_siblings(self):
        daemon = f"fleet-monitor.{moves.FLEET}"

        def refuse(_record):
            self.parent.fail.add(("bootout", self.case.watchdog))
            raise OSError("cannot start helper")
        mover = moves.unit_move.launchd_mover(self.parent, moves.UID, self.notes.append, own=daemon,
                                              spawn=refuse, sleep=lambda _seconds: None, tries=3)
        path = moves.config_paths.adopt(self.case.old, self.case.new, self.notes.append, mover)
        self.assertEqual(path, self.case.old)
        record = moves.unit_move.state_path(self.case.new)
        data = json.loads(record.read_text())
        self.assertIn("also failed", " ".join(self.notes))
        self.assertEqual(data.get("undo_jobs", {}).get(self.case.watchdog), {"unload": True, "reload": True})
        self.assertEqual(data["undo_jobs"][daemon], {"unload": False, "reload": False})
        self.parent.fail.clear()
        moves.unit_move.recover(self.case.new.parent, moves.FLEET, self.parent, moves.UID, self.notes.append,
                                sleep=lambda _seconds: None, own="")
        self.assertFalse(record.exists())
        self.assertEqual(self.parent.states(), self.case.before)
        self.assertEqual(self.parent.jobs[self.case.watchdog].plist,
                         str(self.case.old / "launchd" / f"{self.case.watchdog}.plist"))

    def test_failed_record_without_owner_or_state_flags_restores_legacy_running_job(self):
        daemon = f"fleet-monitor.{moves.FLEET}"
        self.parent.jobs[daemon].loaded = self.parent.jobs[daemon].running = False
        record = moves.unit_move.state_path(self.case.new)
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps({
            "old": str(self.case.old), "new": str(self.case.new), "own": None, "link": None,
            "jobs": [{"label": daemon, "plist": f"{daemon}.plist"}], "failed": "interrupted rollback",
            "undo_complete": False, "undo_pending": [daemon],
            "undo_jobs": {daemon: {"unload": False, "reload": True}}}))
        moves.unit_move.recover(self.case.new.parent, moves.FLEET, self.parent, moves.UID, self.notes.append,
                                sleep=lambda _seconds: None, own="")
        self.assertFalse(record.exists())
        self.assertEqual(self.parent.states(), self.case.before)
        self.assertEqual(self.parent.jobs[daemon].plist,
                         str(self.case.old / "launchd" / f"{daemon}.plist"))


class RecordedStateTests(unittest.TestCase):
    """Legacy records default to running/enabled; supplied state flags must remain booleans."""

    def test_old_records_and_explicit_idle_disabled_flags_decode_without_coercion(self):
        old = {"label": "periodic.alpha", "plist": "periodic.alpha.plist"}
        self.assertEqual(moves.unit_move._recorded_job(old),
                         moves.unit_move.Job(old["label"], old["plist"], True, True, False))
        explicit = {**old, "running": False, "disabled": True}
        self.assertEqual(moves.unit_move._recorded_job(explicit),
                         moves.unit_move.Job(old["label"], old["plist"], True, False, True))
        for key in ("running", "disabled"):
            for value in ("false", 0, None):
                with self.subTest(key=key, value=value):
                    with self.assertRaises(moves.unit_move.UnitMoveError):
                        moves.unit_move._recorded_job({**old, key: value})
