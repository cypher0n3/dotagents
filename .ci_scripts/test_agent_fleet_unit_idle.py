"""A loaded idle watchdog must follow its plist after bootstrap work completes (R-FLEET-159)."""

from __future__ import annotations

import json
import plistlib
import unittest
from pathlib import Path

import fleet_unit_test_support as moves
from agent_fleet_test_support import SKILL
from test_agent_fleet_unit_transient import sigtermed


class RunAtLoadLaunchctl(moves.Launchctl):
    """Model the watchdog's RunAtLoad trigger instead of assuming bootstrap preserves idle."""

    def __init__(self, jobs, watchdog):
        super().__init__(jobs, env={})
        self.watchdog = watchdog
        self.watchdog_runs = []
        self.completes = True
        self.pending = set()

    def answer(self, argv):
        result = super().answer(argv)
        if argv[1] == "bootstrap" and not result[0] and Path(argv[-1]).stem == self.watchdog:
            definition = plistlib.loads(Path(argv[-1]).read_bytes())
            run_at_load = definition.get("RunAtLoad", False)
            if "SuccessfulExit" in (definition.get("KeepAlive") or {}):
                run_at_load = True
            self.jobs[self.watchdog].running = run_at_load
            if run_at_load:
                self.watchdog_runs.append(self.watchdog)
                self.pending.add(self.watchdog)
        return result

    def print(self, target, label, job):
        answer = super().print(target, label, job)
        if label in self.pending and self.completes:
            self.pending.remove(label)
            job.running = False
        return answer


class TerminatingIdleLaunchctl(RunAtLoadLaunchctl):
    """An idle-job bootout remains visible while launchd finishes removing the job."""

    def __init__(self, jobs, watchdog):
        super().__init__(jobs, watchdog)
        self.terminating = 0

    def answer(self, argv):
        answer = super().answer(argv)
        if argv[1] == "bootout" and argv[-1].endswith("/" + self.watchdog) and not answer[0]:
            self.terminating = 2
            self.jobs[self.watchdog].loaded = True
        return answer

    def print(self, target, label, job):
        if label == self.watchdog and self.terminating:
            self.terminating -= 1
            if not self.terminating:
                job.loaded = job.running = False
            return sigtermed(target)
        return super().print(target, label, job)


class IdleDefinitionTests(moves.UnitMoveCase):
    """Use THETA's supplied before-state, with its fleet name normalized."""

    def setUp(self):
        super().setUp()
        self.watchdog = f"fleet-monitor-watchdog.{moves.FLEET}"
        self.launchctl.jobs[self.watchdog] = moves.Job(
            loaded=True, running=False, disabled=False,
            plist=str(self.old / "launchd" / f"{self.watchdog}.plist"))
        self.launchctl.jobs[f"quartermaster-hygiene.{moves.FLEET}"] = moves.Job(False, False, True)
        self.before = self.launchctl.states()
        self.launchctl = RunAtLoadLaunchctl(self.launchctl.jobs, self.watchdog)
        source = SKILL / "references" / "launchd" / "fleet-monitor-watchdog.plist"
        body = source.read_text().replace("@FLEET@", moves.FLEET)
        for token in ("HOME", "AGENTS_ROOT", "CONFIG_HOME", "STATE_HOME", "DATA_HOME", "CACHE_HOME", "PATH"):
            body = body.replace("@" + token + "@", str(self.cfg / token.lower()))
        (self.old / "launchd" / f"{self.watchdog}.plist").write_text(body)

    def test_a_loaded_idle_watchdog_rebinds_after_bootstrap_work_finishes(self):
        original = self.old / "launchd" / f"{self.watchdog}.plist"
        self.assertTrue(plistlib.loads(original.read_bytes())["RunAtLoad"])
        path, _notes = self.move()
        self.assertEqual(path, self.new)
        self.assertEqual(self.launchctl.jobs[self.watchdog].plist,
                         str(self.new / "launchd" / f"{self.watchdog}.plist"))
        self.assertEqual(self.launchctl.watchdog_runs, [self.watchdog])
        self.assertEqual(self.launchctl.states(), self.before)

    def test_failed_new_bootstrap_restores_original_idle_and_enabled_state(self):
        self.launchctl.refuse_under = self.new
        path, notes = self.move(tries=3)
        self.assertEqual(path, self.old)
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.launchctl.jobs[self.watchdog].plist,
                         str(self.old / "launchd" / f"{self.watchdog}.plist"))
        self.assertIn("bootstrap failed", " ".join(notes))
        self.assertFalse(moves.unit_move.state_path(self.new).exists())

    def test_unproven_idle_restoration_keeps_original_state_in_recovery_record(self):
        self.launchctl.completes = False
        path, notes = self.move(tries=2)
        self.assertEqual(path, self.old)
        record = moves.unit_move.state_path(self.new)
        self.assertTrue(record.exists())
        data = json.loads(record.read_text())
        job = next(job for job in data["jobs"] if job["label"] == self.watchdog)
        self.assertFalse(job["running"])
        self.assertFalse(job["disabled"])
        self.assertIn("idle", " ".join(notes))
        self.assertIn("also failed", " ".join(notes))
        self.assertEqual(self.launchctl.verbs("enable", "disable"), [])
        self.launchctl.completes = True
        moves.unit_move.recover(self.new.parent, moves.FLEET, self.launchctl, moves.UID,
                                lambda _text: None, sleep=lambda _seconds: None, own="")
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.launchctl.jobs[self.watchdog].plist,
                         str(self.old / "launchd" / f"{self.watchdog}.plist"))
        self.assertFalse(record.exists())

    def test_unexpected_bootstrap_rejection_keeps_unfinished_recovery(self):
        self.launchctl.fail.add(("bootstrap", self.watchdog))
        path, notes = self.move(tries=2)
        self.assertEqual(path, self.old)
        self.assertFalse(self.launchctl.jobs[self.watchdog].disabled)
        self.assertFalse(self.launchctl.jobs[self.watchdog].loaded)
        record = moves.unit_move.state_path(self.new)
        self.assertTrue(record.exists())
        data = json.loads(record.read_text())
        job = next(job for job in data["jobs"] if job["label"] == self.watchdog)
        self.assertFalse(job["running"])
        self.assertFalse(job["disabled"])
        self.assertIn("also failed", " ".join(notes))
        self.assertEqual(self.launchctl.verbs("enable", "disable"), [])

    def test_known_unsupported_states_refuse_before_changing_anything(self):
        for disabled, keepalive, unreadable in ((True, False, False), (False, True, False), (False, False, True)):
            with self.subTest(disabled=disabled, keepalive=keepalive, unreadable=unreadable):
                probe = type(self)(self._testMethodName)
                probe.setUp()
                self.addCleanup(probe.doCleanups)
                original = probe.old / "launchd" / f"{probe.watchdog}.plist"
                definition = plistlib.loads(original.read_bytes())
                probe.launchctl.jobs[probe.watchdog].disabled = disabled
                definition["KeepAlive"] = keepalive
                original.write_bytes(b"not a plist" if unreadable else plistlib.dumps(definition))
                before = probe.launchctl.states()
                contents = original.read_bytes()
                path, notes = probe.move(tries=2)
                self.assertEqual(path, probe.old)
                self.assertEqual(probe.launchctl.states(), before)
                self.assertEqual(original.read_bytes(), contents)
                self.assertFalse(probe.new.exists())
                self.assertFalse(moves.unit_move.state_path(probe.new).exists())
                self.assertEqual(probe.launchctl.verbs("bootout", "bootstrap", "enable", "disable"), [])
                self.assertIn("cannot verify" if unreadable else "cannot safely", " ".join(notes))

    def test_truncated_xml_refuses_with_an_old_path_fallback_before_mutation(self):
        original = self.old / "launchd" / f"{self.watchdog}.plist"
        malformed = b'<?xml version="1.0"?><plist><dict><key>Label</key>'
        original.write_bytes(malformed)
        path, notes = self.move(tries=2)
        self.assertEqual(path, self.old)
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(original.read_bytes(), malformed)
        self.assertFalse(self.new.exists())
        self.assertFalse(moves.unit_move.state_path(self.new).exists())
        self.assertEqual(self.launchctl.verbs("bootout", "bootstrap", "enable", "disable"), [])
        self.assertIn("cannot verify idle completion", " ".join(notes))

    def test_idle_undo_waits_for_sigtermed_then_bootstraps_the_original_plist(self):
        self.launchctl = TerminatingIdleLaunchctl(self.launchctl.jobs, self.watchdog)
        self.launchctl.raise_after[("bootout", self.watchdog)] = OSError("bootout response lost")
        path, notes = self.move(tries=3)
        self.assertEqual(path, self.old)
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.launchctl.jobs[self.watchdog].plist,
                         str(self.old / "launchd" / f"{self.watchdog}.plist"))
        self.assertIn("bootout response lost", " ".join(notes))
        self.assertNotIn("also failed", " ".join(notes))
        self.assertFalse(moves.unit_move.state_path(self.new).exists())

    def test_idle_recovery_waits_for_sigtermed_then_bootstraps_the_original_plist(self):
        self.launchctl = TerminatingIdleLaunchctl(self.launchctl.jobs, self.watchdog)
        self.launchctl.terminating = 2
        job = moves.unit_move.Job(self.watchdog, f"{self.watchdog}.plist", True, False, False)
        self.new.parent.mkdir(parents=True, exist_ok=True)
        record = moves.unit_move._write_record(self.old, self.new, [job], None)
        moves.unit_move.recover(self.new.parent, moves.FLEET, self.launchctl, moves.UID,
                                lambda _text: None, sleep=lambda _seconds: None, own="")
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.launchctl.jobs[self.watchdog].plist,
                         str(self.old / "launchd" / f"{self.watchdog}.plist"))
        self.assertFalse(record.exists())


class StatePreservedTests(moves.UnitMoveCase):
    def test_only_a_loaded_running_job_is_unloaded_and_loaded_again_from_its_new_path(self) -> None:
        path, notes = self.move()
        self.assertEqual(path, self.new)
        plist = self.new / "launchd" / f"fleet-monitor.{moves.FLEET}.plist"
        self.assertEqual(self.launchctl.verbs("bootout", "bootstrap"), [
            ["launchctl", "bootout", f"gui/{moves.UID}/fleet-monitor.{moves.FLEET}"],
            ["launchctl", "bootstrap", f"gui/{moves.UID}", str(plist)]])
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.launchctl.jobs[f"fleet-monitor.{moves.FLEET}"].plist, str(plist))
        self.assertEqual(notes, [f"reloaded fleet-monitor.{moves.FLEET} from {plist}",
                                 f"moved {self.old} to {self.new}"])

    def test_a_disabled_job_and_a_loaded_stopped_job_stay_as_they_were(self) -> None:
        hygiene = self.launchctl.jobs[f"quartermaster-hygiene.{moves.FLEET}"]
        hygiene.loaded = True
        hygiene.plist = str(self.old / "launchd" / f"quartermaster-hygiene.{moves.FLEET}.plist")
        self.before = self.launchctl.states()
        Path(hygiene.plist).write_bytes(plistlib.dumps({"Label": f"quartermaster-hygiene.{moves.FLEET}",
                                                       "RunAtLoad": True, "StartInterval": 300}))
        self.launchctl.idle_labels.add(f"quartermaster-hygiene.{moves.FLEET}")
        path, _notes = self.move()
        self.assertEqual(path, self.new)
        self.assertEqual(hygiene.plist, str(self.new / "launchd" / f"quartermaster-hygiene.{moves.FLEET}.plist"))
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.launchctl.states()[f"fleet-monitor-watchdog.{moves.FLEET}"], (False, False, True))
        self.assertEqual(self.launchctl.states()[f"quartermaster-hygiene.{moves.FLEET}"], (True, False, False))
        self.assertFalse(any(moves.FLEET in call[-1] and "watchdog" in call[-1] for call in self.launchctl.verbs(
            "bootout", "bootstrap")))
        self.assertFalse(any("enable" in call for call in self.launchctl.calls))

    def test_plists_move_and_their_old_folder_text_is_rewritten(self) -> None:
        self.move()
        text = (self.new / "launchd" / f"quartermaster-hygiene.{moves.FLEET}.plist").read_text(encoding="utf-8")
        self.assertIn(f"{self.new}/logs", text)
        self.assertNotIn(str(self.old), text)

    def test_a_second_run_asks_launchd_nothing(self) -> None:
        self.move()
        calls = len(self.launchctl.calls)
        self.assertEqual(self.move(), (self.new, []))
        self.assertEqual(len(self.launchctl.calls), calls)

    def test_a_folder_without_plists_asks_launchd_nothing(self) -> None:
        for plist in (self.old / "launchd").iterdir():
            plist.unlink()
        (self.old / "launchd").rmdir()
        self.assertEqual(self.move()[0], self.new)
        self.assertEqual(self.launchctl.calls, [])


class IdleProofTests(unittest.TestCase):
    """Completion is stricter than the general loaded/not-running classification."""

    def test_transient_or_wrong_path_does_not_prove_idle_completion(self):
        target = f"gui/{moves.UID}/periodic"
        expected = Path("/new/periodic.plist")
        for state, path, proved in (("SIGTERMed", str(expected), False),
                                    ("xpcproxy", str(expected), False),
                                    ("not running", "/old/periodic.plist", False),
                                    ("not running", str(expected), True)):
            with self.subTest(state=state, path=path):
                output = f"{target} = {{\n\tpath = {path}\n\tstate = {state}\n}}\n"
                scheduler = moves.unit_move.Launchd(lambda _argv: (0, output, ""), moves.UID,
                                                    lambda _seconds: None, 2)
                self.assertEqual(moves.unit_move._idle_at(scheduler, "periodic", expected), proved)
