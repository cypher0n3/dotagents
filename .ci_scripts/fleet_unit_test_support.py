"""Shared fixtures for the fleet-monitor unit move tests: a fake launchctl over a job table and an old config tree."""

from __future__ import annotations

import os
import unittest
from dataclasses import dataclass
from pathlib import Path

from agent_fleet_test_support import lib
from scratch_env import make_temp_dir
from yaml_lite_test_support import import_lib

unit_move = lib("unit_move")
config_paths = import_lib("config_paths")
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
    """An old fleet-monitor config tree with its launchd jobs; holds no tests of its own."""

    def setUp(self) -> None:
        self.cfg = make_temp_dir(self)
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
