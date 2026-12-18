#!/usr/bin/env python3
"""A fleet folder move keeps each launchd job's state, with a stubbed launchctl only
(docs/specs/config-paths.md, Installed Units; R-FLEET-159 and R-FLEET-160)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import SKILL, lib
from yaml_lite_test_support import import_lib

paths = lib("paths")
unit_move = lib("unit_move")
config_paths = import_lib("config_paths")
locked_file = import_lib("locked_file")
UID = 501
FLEET = "alpha"


@dataclass
class Job:
    loaded: bool
    running: bool
    disabled: bool = False
    plist: str = ""


class CallerKilled(BaseException):
    """launchd stopped the process that asked it to boot out its own job; nothing after the call runs."""


class Launchctl:
    """A fake launchctl: print, print-disabled, bootout, and bootstrap over a table of jobs; never the real one.

    As real launchd does, a bootout of the job running the caller, named by XPC_SERVICE_NAME in the fake's environment
    (the live environment by default), kills the caller.
    """

    def __init__(self, jobs: dict[str, Job], env: dict[str, str] | None = None) -> None:
        self.jobs = jobs
        self.env = os.environ if env is None else env
        self.calls: list[list[str]] = []
        self.fail: set[tuple[str, str]] = set()
        self.sticky: set[str] = set()
        self.garbled = False
        self.refuse_under: Path | None = None
        # (verb, label or "new") -> an error raised after the call took effect, as a timeout or interrupt would.
        self.raise_after: dict[tuple[str, str], BaseException] = {}
        self.idle_labels: set[str] = set()
        self.completing: set[str] = set()

    def __call__(self, argv: list[str]) -> tuple[int, str, str]:
        result = self.answer(argv)
        key = (argv[1], argv[-1].rsplit("/", 1)[-1] if argv[1] == "bootout" else Path(argv[-1]).stem)
        if self.refuse_under is None and argv[1] == "bootstrap" and ("bootstrap", "new") in self.raise_after \
                and FLEET in argv[-1] and "agent-fleet" in argv[-1]:
            raise self.raise_after.pop(("bootstrap", "new"))
        if key in self.raise_after:
            raise self.raise_after.pop(key)
        return result

    def answer(self, argv: list[str]) -> tuple[int, str, str]:
        self.calls.append(list(argv))
        if argv[0] != "launchctl":
            raise AssertionError(f"only launchctl is stubbed: {argv}")
        verb = argv[1]
        if verb == "print-disabled":
            lines = "".join(f'\t"{label}" => disabled\n' for label, job in self.jobs.items() if job.disabled)
            return 0, f"disabled services = {{\n{lines}}}\n", ""
        label = argv[-1].rsplit("/", 1)[-1] if verb in ("print", "bootout") else Path(argv[-1]).stem
        if verb == "bootout" and label == self.env.get("XPC_SERVICE_NAME"):
            raise CallerKilled(label)
        job = self.jobs.setdefault(label, Job(False, False))
        if (verb, label) in self.fail:
            return 5, "", f"{verb} failed: 5: Input/output error"
        if verb == "print":
            return self.print(argv[-1], label, job)
        if verb == "bootout":
            if label not in self.sticky:
                job.loaded = job.running = False
            return 0, "", ""
        if verb != "bootstrap" or not Path(argv[-1]).is_file():
            raise AssertionError(f"unexpected launchctl call: {argv}")
        if self.refuse_under is not None and Path(argv[-1]).is_relative_to(self.refuse_under):
            return 5, "", "bootstrap failed: 5: Input/output error"
        job.loaded, job.running, job.plist = True, True, argv[-1]
        if label in self.idle_labels:
            self.completing.add(label)
        return 0, "", ""

    def print(self, target: str, label: str, job: Job) -> tuple[int, str, str]:
        if not job.loaded:
            return 113, "", f'Could not find service "{label}" in domain for user gui: {UID}\n'
        if self.garbled:
            return 0, "unrecognized output\n", ""
        state = "running" if job.running else "not running"
        if label in self.completing:
            self.completing.remove(label)
            job.running = False
        return 0, f"{target} = {{\n\tpath = {job.plist}\n\tstate = {state}\n}}\n", ""

    def verbs(self, *verbs: str) -> list[list[str]]:
        return [call for call in self.calls if call[1] in verbs]

    def states(self) -> dict[str, tuple[bool, bool, bool]]:
        return {label: (job.loaded, job.running, job.disabled) for label, job in self.jobs.items()}


class UnitMoveCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = Path(tmp.name)
        self.old = self.cfg / "fleet-monitor" / FLEET
        self.new = self.cfg / "agent-fleet" / "fleets" / FLEET
        (self.old / "launchd").mkdir(parents=True)
        (self.old / "policy.yaml").write_text("captains: []\n", encoding="utf-8")
        self.launchctl = Launchctl({})
        for job, state in (("fleet-monitor", Job(True, True)), ("fleet-monitor-watchdog", Job(False, False, True)),
                           ("quartermaster-hygiene", Job(False, False)), ("quartermaster-seat-watch",
                                                                          Job(False, False))):
            label = f"{job}.{FLEET}"
            plist = self.old / "launchd" / f"{label}.plist"
            plist.write_text(f"<plist><string>{self.old}/logs</string><string>{label}</string></plist>\n",
                             encoding="utf-8")
            if state.loaded:
                state.plist = str(plist)
            self.launchctl.jobs[label] = state
        self.before = self.launchctl.states()

    def move(self, **kwargs: object) -> tuple[Path, list[str]]:
        notes: list[str] = []
        mover = unit_move.launchd_mover(self.launchctl, UID, notes.append, sleep=lambda _seconds: None, **kwargs)
        return config_paths.adopt(self.old, self.new, notes.append, mover), notes


class RollbackTests(UnitMoveCase):
    def assert_rolled_back(self, path: Path, notes: list[str], reason: str) -> None:
        self.assertEqual(path, self.old)
        self.assertTrue((self.old / "launchd" / f"fleet-monitor.{FLEET}.plist").is_file())
        self.assertFalse(self.new.exists())
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.launchctl.jobs[f"fleet-monitor.{FLEET}"].plist,
                         str(self.old / "launchd" / f"fleet-monitor.{FLEET}.plist"))
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith(f"could not move {self.old} to {self.new}: "), notes)
        self.assertIn(reason, notes[0])
        self.assertTrue(notes[0].endswith(f"; reading {self.old}"))

    def test_a_failed_load_puts_everything_back_and_reloads_from_the_old_path(self) -> None:
        self.launchctl.refuse_under = self.new
        path, notes = self.move()
        self.assert_rolled_back(path, notes, "bootstrap failed")

    def test_a_failed_unload_moves_nothing(self) -> None:
        self.launchctl.fail.add(("bootout", f"fleet-monitor.{FLEET}"))
        path, notes = self.move()
        self.assert_rolled_back(path, notes, "bootout failed")
        self.assertEqual(self.launchctl.verbs("bootstrap"), [])

    def test_a_job_that_stays_loaded_after_unloading_stops_the_move(self) -> None:
        self.launchctl.sticky.add(f"fleet-monitor.{FLEET}")
        path, notes = self.move(tries=3)
        self.assert_rolled_back(path, notes, f"fleet-monitor.{FLEET} stayed loaded")

    def test_unreadable_state_stops_before_anything_changes(self) -> None:
        self.launchctl.garbled = True
        path, notes = self.move()
        self.assert_rolled_back(path, notes, "cannot read the launchd state")
        self.assertEqual(self.launchctl.verbs("bootout", "bootstrap"), [])


class AnyFailureTests(UnitMoveCase):
    """The undo runs on any failure, a timeout or an interrupt included, from each job's recorded state."""

    def assert_back_as_before(self) -> None:
        self.assertTrue((self.old / "launchd" / f"fleet-monitor.{FLEET}.plist").is_file())
        self.assertFalse(self.new.exists())
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.launchctl.jobs[f"fleet-monitor.{FLEET}"].plist,
                         str(self.old / "launchd" / f"fleet-monitor.{FLEET}.plist"))

    def test_a_timeout_while_loading_is_undone(self) -> None:
        self.launchctl.raise_after[("bootstrap", "new")] = subprocess.TimeoutExpired(["launchctl"], 10)
        path, notes = self.move()
        self.assertEqual(path, self.old)
        self.assert_back_as_before()
        self.assertIn("timed out", notes[-1])

    def test_an_interrupt_is_undone_and_then_raised(self) -> None:
        self.launchctl.raise_after[("bootstrap", "new")] = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.move()
        self.assert_back_as_before()

    def test_a_second_interrupt_during_the_undo_keeps_the_record(self) -> None:
        self.launchctl.raise_after[("bootstrap", "new")] = KeyboardInterrupt()
        self.launchctl.raise_after[("bootstrap", f"fleet-monitor.{FLEET}")] = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.move()
        self.assertTrue(unit_move.state_path(self.new).is_file())

    def test_a_job_whose_unload_was_started_but_not_confirmed_is_loaded_again(self) -> None:
        self.launchctl.raise_after[("bootout", f"fleet-monitor.{FLEET}")] = subprocess.TimeoutExpired(["launchctl"], 10)
        path, _ = self.move()
        self.assertEqual(path, self.old)
        self.assert_back_as_before()

    def test_a_binary_plist_moves_untouched(self) -> None:
        binary = self.old / "launchd" / f"extra.{FLEET}.plist"
        body = b"bplist00\xd1\x01\x02" + str(self.old).encode() + b"\xff\xfe"
        binary.write_bytes(body)
        path, _ = self.move()
        self.assertEqual(path, self.new)
        self.assertEqual((self.new / "launchd" / binary.name).read_bytes(), body)
        self.assertEqual(self.launchctl.states(), {**self.before, f"extra.{FLEET}": (False, False, False)})


class RecoveryTests(UnitMoveCase):
    """A move killed between unloading and loading again is finished by the next read (F2)."""

    def record(self) -> Path:
        state = unit_move.state_path(self.new)
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"old": str(self.old), "new": str(self.new), "link": None, "jobs": [
            {"label": f"fleet-monitor.{FLEET}", "plist": f"fleet-monitor.{FLEET}.plist"}]}), encoding="utf-8")
        self.launchctl.jobs[f"fleet-monitor.{FLEET}"] = Job(False, False)
        return state

    def recover(self) -> list[str]:
        notes: list[str] = []
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, notes.append)
        return notes

    def test_the_jobs_to_reload_are_recorded_before_any_unload_and_cleared_after(self) -> None:
        seen: list[object] = []
        answer = self.launchctl.answer

        def watch(argv: list[str]) -> tuple[int, str, str]:
            if argv[1] == "bootout":
                state = unit_move.state_path(self.new)
                seen.append([job["label"] for job in json.loads(state.read_text(encoding="utf-8"))["jobs"]])
            return answer(argv)
        self.launchctl.answer = watch  # type: ignore[method-assign]
        self.move()
        self.assertEqual(seen, [[f"fleet-monitor.{FLEET}"]])
        self.assertFalse(unit_move.state_path(self.new).exists())

    def test_a_move_killed_after_moving_reloads_from_the_new_path(self) -> None:
        state = self.record()
        os.rename(self.old, self.new)
        notes = self.recover()
        plist = self.new / "launchd" / f"fleet-monitor.{FLEET}.plist"
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.launchctl.jobs[f"fleet-monitor.{FLEET}"].plist, str(plist))
        self.assertEqual(notes, [f"reloaded fleet-monitor.{FLEET} from {plist} after an interrupted move"])
        self.assertFalse(state.exists())

    def test_a_move_killed_before_moving_reloads_from_the_old_path(self) -> None:
        self.record()
        self.recover()
        self.assertEqual(self.launchctl.jobs[f"fleet-monitor.{FLEET}"].plist,
                         str(self.old / "launchd" / f"fleet-monitor.{FLEET}.plist"))
        self.assertEqual(self.launchctl.states(), self.before)

    def test_a_job_recovery_cannot_reload_is_noted_with_why(self) -> None:
        state = self.record()
        self.launchctl.fail.add(("bootstrap", f"fleet-monitor.{FLEET}"))
        notes = self.recover()
        plist = self.old / "launchd" / f"fleet-monitor.{FLEET}.plist"
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith(
            f"could not reload fleet-monitor.{FLEET} from {plist} after an interrupted move: "), notes)
        self.assertIn("bootstrap failed", notes[0])
        self.assertTrue(state.exists())

    def test_recovery_waits_for_a_move_in_progress(self) -> None:
        state = self.record()
        with locked_file.locked(config_paths.move_lock(self.new), timeout=1):
            self.assertEqual(self.recover(), [])
        self.assertTrue(state.exists())
        self.assertEqual(self.launchctl.verbs("bootstrap"), [])

    def test_a_move_first_finishes_an_interrupted_one(self) -> None:
        self.record()
        path, _ = self.move()
        plist = self.new / "launchd" / f"fleet-monitor.{FLEET}.plist"
        self.assertEqual(path, self.new)
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.launchctl.jobs[f"fleet-monitor.{FLEET}"].plist, str(plist))
        self.assertFalse(unit_move.state_path(self.new).exists())

    def test_a_move_that_cannot_finish_an_interrupted_one_moves_nothing_and_keeps_its_record(self) -> None:
        state = self.record()
        kept = state.read_text(encoding="utf-8")
        self.launchctl.fail.add(("bootstrap", f"fleet-monitor.{FLEET}"))
        path, _ = self.move()
        self.assertEqual(path, self.old)
        self.assertFalse(self.new.exists())
        self.assertEqual(state.read_text(encoding="utf-8"), kept)

    def test_without_a_record_launchd_is_not_asked(self) -> None:
        self.assertEqual(self.recover(), [])
        self.assertEqual(self.launchctl.calls, [])


class HandoverCase(UnitMoveCase):
    """A mover that is itself one of the jobs to reload hands that job to a detached helper (R3, F1)."""

    def hand_over(self, own: str) -> tuple[Path, list[str], list[Path]]:
        spawned: list[Path] = []
        notes: list[str] = []
        mover = unit_move.launchd_mover(self.launchctl, UID, notes.append, own=own, spawn=spawned.append,
                                        sleep=lambda _seconds: None)
        return config_paths.adopt(self.old, self.new, notes.append, mover), notes, spawned

    def run_helper(self, record: Path) -> int:
        return unit_move.run_helper(record, self.launchctl, UID, sleep=lambda _seconds: None)

    def age(self, record: Path) -> None:
        then = record.stat().st_mtime - unit_move.HELPER_SECONDS - 1
        os.utime(record, (then, then))

    def stale_watchdog_handover(self) -> tuple[str, Path]:
        own = f"fleet-monitor-watchdog.{FLEET}"
        self.launchctl.jobs[own] = Job(True, True, plist=str(self.old / "launchd" / f"{own}.plist"))
        self.before = self.launchctl.states()
        _, _, spawned = self.hand_over(own)
        self.age(spawned[0])
        return own, spawned[0]


class OwnJobTests(HandoverCase):
    """The mover hands its own job to a detached helper."""

    def test_the_movers_own_job_is_handed_to_a_helper_and_not_unloaded_inline(self) -> None:
        path, notes, spawned = self.hand_over(f"fleet-monitor.{FLEET}")
        plist = self.new / "launchd" / f"fleet-monitor.{FLEET}.plist"
        self.assertEqual((path, spawned), (self.new, [unit_move.state_path(self.new)]))
        self.assertEqual(self.launchctl.verbs("bootout", "bootstrap"), [])
        self.assertIn(f"handed fleet-monitor.{FLEET} to a helper that loads it again from {plist}", notes)

    def test_the_helper_loads_the_job_again_from_its_new_path(self) -> None:
        _, _, spawned = self.hand_over(f"fleet-monitor.{FLEET}")
        self.assertEqual(self.run_helper(spawned[0]), 0)
        plist = self.new / "launchd" / f"fleet-monitor.{FLEET}.plist"
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(self.launchctl.jobs[f"fleet-monitor.{FLEET}"].plist, str(plist))
        self.assertFalse(spawned[0].exists())

    def test_a_failed_helper_puts_everything_back_and_the_next_read_reports_it(self) -> None:
        _, _, spawned = self.hand_over(f"fleet-monitor.{FLEET}")
        self.launchctl.refuse_under = self.new
        with self.assertRaises(unit_move.UnitMoveError):
            self.run_helper(spawned[0])
        self.assertTrue((self.old / "launchd" / f"fleet-monitor.{FLEET}.plist").is_file())
        self.assertFalse(self.new.exists())
        self.assertEqual(self.launchctl.states(), self.before)
        notes: list[str] = []
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, notes.append)
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith(f"could not finish moving {self.old} to {self.new}: "), notes)
        self.assertFalse(spawned[0].exists())

    def test_a_helper_that_never_gets_the_lock_changes_nothing(self) -> None:
        _, _, spawned = self.hand_over(f"fleet-monitor.{FLEET}")
        before = spawned[0].read_bytes()
        calls = list(self.launchctl.calls)
        with locked_file.locked(config_paths.move_lock(self.new), timeout=1), \
                mock.patch.object(unit_move, "HELPER_LOCK_SECONDS", 0):
            with self.assertRaises(unit_move.UnitMoveError):
                self.run_helper(spawned[0])
            self.assertTrue(self.new.exists())
            self.assertFalse(self.old.exists())
            self.assertEqual(spawned[0].read_bytes(), before)
            self.assertEqual(self.launchctl.calls, calls)
        self.assertEqual(self.launchctl.states(), self.before)

    def test_helper_rollback_keeps_the_move_lock(self) -> None:
        _, _, spawned = self.hand_over(f"fleet-monitor.{FLEET}")
        self.launchctl.refuse_under = self.new
        answer = self.launchctl.answer

        def watch(argv: list[str]) -> tuple[int, str, str]:
            if argv[1] in ("bootout", "bootstrap"):
                with self.assertRaises(locked_file.LockTimeout), \
                        locked_file.locked(config_paths.move_lock(self.new), timeout=0):
                    pass
            return answer(argv)
        self.launchctl.answer = watch
        with self.assertRaises(unit_move.UnitMoveError):
            self.run_helper(spawned[0])
        self.assertEqual(self.launchctl.states(), self.before)

    def test_a_record_finished_while_waiting_for_the_lock_is_left_alone(self) -> None:
        _, _, spawned = self.hand_over(f"fleet-monitor.{FLEET}")
        original = locked_file.locked
        calls = list(self.launchctl.calls)

        @contextlib.contextmanager
        def finished(path: Path, **kwargs: object):
            with original(path, **kwargs):
                spawned[0].unlink()
                yield path
        with mock.patch.object(locked_file, "locked", finished):
            self.assertEqual(self.run_helper(spawned[0]), 0)
        self.assertEqual(self.launchctl.calls, calls)

    def test_a_handed_job_a_helper_never_finished_is_loaded_from_its_new_path(self) -> None:
        _, _, spawned = self.hand_over(f"fleet-monitor.{FLEET}")
        self.age(spawned[0])
        notes: list[str] = []
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, notes.append, sleep=lambda _seconds: None)
        plist = self.new / "launchd" / f"fleet-monitor.{FLEET}.plist"
        self.assertEqual(self.launchctl.jobs[f"fleet-monitor.{FLEET}"].plist, str(plist))
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(notes, [f"loaded fleet-monitor.{FLEET} from {plist}, which its helper did not finish"])
        self.assertFalse(spawned[0].exists())

    def test_a_stale_handover_read_by_the_handed_job_itself_hands_it_to_a_new_helper(self) -> None:
        own = f"fleet-monitor-watchdog.{FLEET}"
        self.launchctl.jobs[own] = Job(True, True, plist=str(self.old / "launchd" / f"{own}.plist"))
        self.before = self.launchctl.states()
        _, _, spawned = self.hand_over(own)
        self.age(spawned[0])
        again: list[Path] = []
        notes: list[str] = []
        with mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": own}), \
                mock.patch.object(unit_move, "spawn_helper", side_effect=again.append):
            unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, notes.append, sleep=lambda _seconds: None)
        plist = self.new / "launchd" / f"{own}.plist"
        self.assertEqual(again, [spawned[0]])
        self.assertTrue(spawned[0].exists())
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(notes, [f"handed {own} to a helper that loads it again from {plist}"])

    def test_a_stale_handover_read_by_another_job_in_its_record_is_handed_to_a_helper(self) -> None:
        own, record = self.stale_watchdog_handover()
        self.launchctl.refuse_under = self.new
        again: list[Path] = []
        notes: list[str] = []
        with mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": f"fleet-monitor.{FLEET}"}), \
                mock.patch.object(unit_move, "spawn_helper", side_effect=again.append):
            unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, notes.append, sleep=lambda _seconds: None)
        self.assertEqual(again, [record])
        self.assertEqual(self.launchctl.states(), self.before)
        plist = self.new / "launchd" / f"{own}.plist"
        self.assertEqual(notes, [f"handed {own} to a helper that loads it again from {plist}"])

    def test_a_helper_that_cannot_start_for_a_stale_handover_is_a_note_and_the_record_stays_stale(self) -> None:
        own, record = self.stale_watchdog_handover()
        before = record.stat().st_mtime
        notes: list[str] = []
        with mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": own}), \
                mock.patch.object(unit_move, "spawn_helper", side_effect=PermissionError(1, "Operation not permitted")):
            unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, notes.append, sleep=lambda _seconds: None)
        self.assertEqual(record.stat().st_mtime, before)
        self.assertEqual(notes, [f"could not start a helper for {own}: [Errno 1] Operation not permitted"])
        self.assertEqual(self.launchctl.states(), self.before)

    def test_after_three_handovers_no_more_helpers_start_and_the_fallback_is_named(self) -> None:
        own, record = self.stale_watchdog_handover()
        spawned: list[Path] = []
        notes: list[str] = []
        with mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": own}), \
                mock.patch.object(unit_move, "spawn_helper", side_effect=spawned.append):
            for _ in range(4):
                self.age(record)
                unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, notes.append,
                                  sleep=lambda _seconds: None)
        self.assertEqual(len(spawned), 3)
        self.assertTrue(notes[-1].startswith(f"could not finish moving {self.old} to {self.new}: "), notes[-1])
        self.assertIn("fleet-monitor-setup.md", notes[-1])
        self.assertTrue(record.exists())
        self.assertEqual(self.launchctl.states(), self.before)

    def test_a_handed_job_that_cannot_be_finished_puts_the_move_back_with_a_note(self) -> None:
        _, _, spawned = self.hand_over(f"fleet-monitor.{FLEET}")
        self.age(spawned[0])
        self.launchctl.refuse_under = self.new
        notes: list[str] = []
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, notes.append, sleep=lambda _seconds: None)
        self.assertFalse(self.new.exists())
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertEqual(len(notes), 1)
        self.assertTrue(notes[0].startswith(f"could not finish moving {self.old} to {self.new}: "), notes)
        self.assertFalse(spawned[0].exists())

    def test_a_periodic_job_doing_the_move_hands_only_itself_to_the_helper(self) -> None:
        hygiene = f"quartermaster-hygiene.{FLEET}"
        self.launchctl.jobs[hygiene].loaded = self.launchctl.jobs[hygiene].running = True
        self.before = self.launchctl.states()
        _, _, spawned = self.hand_over(hygiene)
        self.assertEqual([call[-1].rsplit("/", 1)[-1] for call in self.launchctl.verbs("bootout")],
                         [f"fleet-monitor.{FLEET}"])
        self.run_helper(spawned[0])
        self.assertEqual(self.launchctl.states(), self.before)

    def test_a_helper_that_cannot_start_leaves_everything_as_it_was(self) -> None:
        self.launchctl.jobs[f"quartermaster-hygiene.{FLEET}"].loaded = True
        self.launchctl.jobs[f"quartermaster-hygiene.{FLEET}"].running = True
        self.before = self.launchctl.states()
        notes: list[str] = []

        def refuse(_record: Path) -> None:
            raise PermissionError(1, "Operation not permitted")
        mover = unit_move.launchd_mover(self.launchctl, UID, notes.append, own=f"fleet-monitor.{FLEET}",
                                        spawn=refuse, sleep=lambda _seconds: None)
        path = config_paths.adopt(self.old, self.new, notes.append, mover)
        self.assertEqual(path, self.old)
        self.assertFalse(self.new.exists())
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertIn("could not start the helper", notes[-1])
        self.assertFalse(unit_move.state_path(self.new).exists())

    def test_a_record_handed_to_a_live_helper_is_left_to_it(self) -> None:
        _, _, spawned = self.hand_over(f"fleet-monitor.{FLEET}")
        unit_move.recover(self.new.parent, FLEET, self.launchctl, UID, lambda _text: None)
        self.assertTrue(spawned[0].exists())

    def test_the_helper_is_reaped_when_it_exits(self) -> None:
        reaped: list[int] = []

        class Now:
            """A thread that runs its target at once."""

            def __init__(self, target, args, daemon):
                self.target, self.args = target, args
                self.daemon = daemon

            def start(self) -> None:
                self.target(*self.args)
        with mock.patch.object(unit_move.os, "posix_spawn", return_value=4242), \
                mock.patch.object(unit_move.os, "waitpid", side_effect=lambda pid, _flags: reaped.append(pid)), \
                mock.patch.object(unit_move.threading, "Thread", Now):
            unit_move.spawn_helper(Path("/x/.alpha.unit-move.json"))
        self.assertEqual(reaped, [4242])

    def test_the_helper_is_started_detached_from_the_mover(self) -> None:
        with mock.patch.object(unit_move.os, "posix_spawn") as spawn:
            unit_move.spawn_helper(Path("/x/.alpha.unit-move.json"))
        argv = spawn.call_args.args[1]
        self.assertEqual((Path(argv[1]).name, argv[2]), ("fleet_unit_move.py", "/x/.alpha.unit-move.json"))
        self.assertTrue(spawn.call_args.kwargs["setsid"])
        self.assertTrue(Path(argv[1]).is_file())


class SymlinkTests(UnitMoveCase):
    def link_old_folder(self) -> Path:
        real = self.cfg / "real" / FLEET
        real.parent.mkdir()
        self.old.rename(real)
        self.old.symlink_to(Path("..") / "real" / FLEET, target_is_directory=True)
        return real

    def test_a_symlinked_folder_moves_as_a_link_and_its_jobs_follow(self) -> None:
        real = self.link_old_folder()
        path, _ = self.move()
        self.assertEqual((path, self.new.resolve()), (self.new, real.resolve()))
        self.assertEqual(self.launchctl.states(), self.before)
        self.assertTrue(self.launchctl.jobs[f"fleet-monitor.{FLEET}"].plist.startswith(str(self.new)))

    def test_a_failed_move_puts_the_original_relative_link_back(self) -> None:
        self.link_old_folder()
        self.launchctl.refuse_under = self.new
        path, _ = self.move()
        self.assertEqual(path, self.old)
        self.assertEqual(os.readlink(self.old), str(Path("..") / "real" / FLEET))
        self.assertFalse(self.new.exists() or self.new.is_symlink())
        self.assertEqual(self.launchctl.states(), self.before)


class PlatformTests(unittest.TestCase):
    def test_on_macos_config_dir_moves_with_the_launchd_jobs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_CONFIG_HOME": tmp}
            old = Path(tmp) / "fleet-monitor" / FLEET / "launchd"
            old.mkdir(parents=True)
            (old / f"fleet-monitor.{FLEET}.plist").write_text("<plist/>\n", encoding="utf-8")
            launchctl = Launchctl({f"fleet-monitor.{FLEET}": Job(True, True, plist=str(old))})
            with mock.patch.object(unit_move.platform, "system", return_value="Darwin"), \
                    mock.patch.object(unit_move.units, "real_runner", launchctl), \
                    mock.patch.object(unit_move.time, "sleep"), contextlib.redirect_stderr(io.StringIO()) as err:
                directory = paths.config_dir(env, Path(tmp), FLEET, adopt=True)
            self.assertEqual(directory, Path(tmp) / "agent-fleet" / "fleets" / FLEET)
            self.assertIn(f"Note: reloaded fleet-monitor.{FLEET} from", err.getvalue())

    def test_elsewhere_no_scheduler_is_asked(self) -> None:
        with mock.patch.object(unit_move.platform, "system", return_value="Linux"):
            self.assertIsNone(unit_move.default_mover())

    def test_the_systemd_templates_name_no_fleet_configuration_folder(self) -> None:
        for template in (SKILL / "references" / "systemd").iterdir():
            body = "\n".join(line for line in template.read_text(encoding="utf-8").splitlines()
                             if not line.startswith("#"))
            with self.subTest(template=template.name):
                self.assertNotIn(".config", body)
                self.assertNotIn("agent-fleet/fleets", body)
                self.assertNotRegex(body, r"CONFIG_HOME")


if __name__ == "__main__":
    unittest.main()
