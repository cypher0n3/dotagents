"""Reload each loaded launchd job from its moved plist (config-paths.md, Installed Units).

Bootstrap may start work for an originally idle job; the existing bound must observe it return to idle. Disabled
states are never changed. A failed restoration keeps recovery state rather than claiming success. Systemd units name
no path in a fleet folder, so a move needs no systemctl call (R-FLEET-160).
"""

from __future__ import annotations

import json
import os
import platform
import plistlib
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from xml.parsers.expat import ExpatError

from . import config_paths, launchd, units
from .bounded import Completed

LAUNCHD_FOLDER = "launchd"
# The script a mover starts to load its own job again once the mover is gone.
HELPER = Path(__file__).resolve().parents[1] / "fleet_unit_move.py"
# How long the helper waits for the mover to release the move lock, and how long a record handed to a helper is left
# to it before the next read finishes it instead.
HELPER_LOCK_SECONDS = 120
HELPER_SECONDS = 600
# How many times readers start a new helper for one stale handover before they name the manual fallback instead.
MAX_HANDOVERS = 3
# The record of a move in progress, beside its new path: what to reload if the move is killed.
STATE_SUFFIX = ".unit-move.json"
NOT_FOUND = 113
Runner = Callable[[list[str]], Completed]
Mover = Callable[[Path, Path], None]


class UnitMoveError(OSError):
    """A step of the move failed; the folder and the jobs are back as they were."""


@dataclass(frozen=True)
class Job:
    """One plist in the fleet's launchd folder and its job's state before the move."""

    label: str
    plist: str
    loaded: bool
    running: bool
    disabled: bool


@dataclass(frozen=True)
class Launchd:
    """The launchctl runner, the user's GUI domain, and how long to wait for an unloaded job to go."""

    run: Runner
    uid: int
    sleep: Callable[[float], None]
    tries: int

    def domain(self) -> str:
        return f"gui/{self.uid}"

    def call(self, *argv: str) -> Completed:
        code, out, err = self.run(["launchctl", *argv])
        if code:
            raise UnitMoveError(f"launchctl {argv[0]} failed: {(err or out).strip() or f'exit {code}'}")
        return code, out, err


def default_mover(note: Callable[[str], object] = lambda _text: None) -> Mover | None:
    """Return the launchd-aware move on macOS, where a fleet's folder holds its plists; elsewhere None, a plain
    rename. A process launchd started knows its own job from XPC_SERVICE_NAME, which launchd sets."""
    if platform.system() != "Darwin":
        return None
    return launchd_mover(units.real_runner, os.getuid(), note, own=os.environ.get("XPC_SERVICE_NAME"))


def launchd_mover(run: Runner, uid: int, note: Callable[[str], object], *, own: str | None = None,
                  spawn: Callable[[Path], object] | None = None, sleep: Callable[[float], None] = time.sleep,
                  tries: int = 30) -> Mover:
    """Return a move of a fleet folder that keeps each job's state.

    own is the label of the job running this process: unloading it inline would stop the move, so it is handed to a
    detached helper, started by spawn, that loads it again once this process is gone.
    """
    scheduler = Launchd(run, uid, sleep, tries)

    def move(old: Path, new: Path) -> None:
        unfinished = state_path(new)
        if unfinished.is_file() and not _recover(unfinished, scheduler, note, own=own, spawn=spawn):
            raise UnitMoveError(f"an interrupted move recorded in {unfinished} is not finished")
        jobs = _jobs(scheduler, old / LAUNCHD_FOLDER)
        _check_rebind(jobs, old / LAUNCHD_FOLDER)
        reload = [job for job in jobs if job.loaded]
        inline = [job for job in reload if job.label != own]
        handed = [job for job in reload if job.label == own]
        record = _write_record(old, new, reload, own if handed else None)
        step = _Move(scheduler, old, new, inline)
        try:
            step.run(record)
        except BaseException:
            if step.undone and not step.problems:
                _clear(record)
            raise
        if handed:
            _hand_over(step, record, spawn or spawn_helper)
        else:
            _clear(record)
        for job in inline:
            note(f"reloaded {job.label} from {new / LAUNCHD_FOLDER / job.plist}")
        for job in handed:
            note(f"handed {job.label} to a helper that loads it again from {new / LAUNCHD_FOLDER / job.plist}")
    return move


def _hand_over(step: _Move, record: Path | None, spawn: Callable[[Path], object]) -> None:
    """Start the helper; when it cannot start, undo the whole move, so the folder and every job are as they were."""
    try:
        spawn(record)
    except BaseException as error:
        step.problems = _rollback_step(record, step, _why(error))
        if step.undone and not step.problems:
            _clear(record)
        if not isinstance(error, Exception):
            raise
        undo = f"; putting it back also failed: {'; '.join(step.problems)}" if step.problems else ""
        raise UnitMoveError(f"could not start the helper: {error}{undo}") from error


def spawn_helper(record: Path) -> None:
    """Start the helper that loads the mover's own job again, in a new session with no terminal, so it outlives the
    mover when launchd stops the mover's job."""
    null = os.open(os.devnull, os.O_RDWR)
    try:
        pid = os.posix_spawn(sys.executable, [sys.executable, str(HELPER), str(record)], dict(os.environ), setsid=True,
                             file_actions=[(os.POSIX_SPAWN_DUP2, null, stream) for stream in (0, 1, 2)])
    finally:
        os.close(null)
    threading.Thread(target=_reap, args=(pid,), daemon=True).start()


def _reap(pid: int) -> None:
    """Wait for the helper, so it is never left a zombie while the mover lives on."""
    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        pass


def run_helper(record: Path, run: Runner, uid: int, *, sleep: Callable[[float], None] = time.sleep,
               tries: int = 30) -> int:
    """Finish or undo a handed move under its lock; a lock timeout leaves recovery to a later reader."""
    new = record.parent / record.name.removeprefix(".").removesuffix(STATE_SUFFIX)
    try:
        with config_paths.locked_file.locked(config_paths.move_lock(new), timeout=HELPER_LOCK_SECONDS):
            return _run_helper_locked(record, Launchd(run, uid, sleep, tries))
    except config_paths.locked_file.LockTimeout as error:
        raise UnitMoveError(str(error)) from error


def _run_helper_locked(record: Path, scheduler: Launchd) -> int:
    """Revalidate the record after locking, then keep completion, undo, and record writes under that lock."""
    if not record.is_file():
        return 0
    data = json.loads(record.read_text(encoding="utf-8"))
    if state_path(Path(data["new"])).resolve() != record.resolve() or not data.get("own"):
        raise UnitMoveError(f"invalid handover record {record}")
    handover = _Handover(data, scheduler)
    if data.get("failed"):
        _undo_record(record, data, handover.rollback_step(), data["failed"])
        if not data["undo_complete"]:
            raise UnitMoveError("; ".join(data["undo_pending"]))
        return 0
    try:
        handover.complete()
    except BaseException as error:
        _undo_record(record, data, handover.rollback_step(), _why(error))
        if not isinstance(error, Exception):
            raise
        raise UnitMoveError(data["failed"]) from error
    record.unlink()
    return 0


class _Handover:
    """The job a mover handed over, with the move it belongs to, as its record describes them."""

    def __init__(self, data: dict, scheduler: Launchd) -> None:
        self.old, self.new, self.scheduler = Path(data["old"]), Path(data["new"]), scheduler
        self.jobs = [_recorded_job(job) for job in data["jobs"]]
        self.own = next(job for job in self.jobs if job.label == data["own"])
        self.step = _Move(scheduler, self.old, self.new, [self.own])
        self.step.moved, self.step.link = self.new.exists() or self.new.is_symlink(), data.get("link")
        self.step.loading_new = [job for job in self.jobs if job is not self.own]

    def plist(self) -> Path:
        return self.new / LAUNCHD_FOLDER / self.own.plist

    def complete(self) -> None:
        """Reconcile the folder, plists, and every recorded job before finishing the handed job."""
        if not self.new.is_dir():
            raise UnitMoveError(f"the fleet folder has not reached {self.new}")
        _rewrite(self.new / LAUNCHD_FOLDER, self.old, self.new)
        for job in self.jobs:
            if job is not self.own:
                _restore(self.scheduler, job, self.new / LAUNCHD_FOLDER / job.plist, lambda _text: None)
        self.step.unloading.append(self.own)
        if _state(self.scheduler, self.own.label)[0]:
            self.step.bootout(self.own)
        self.step.loading_new.append(self.own)
        self.scheduler.call("bootstrap", self.scheduler.domain(), str(self.plist()))

    def rollback_step(self) -> _Move:
        """Include every recorded job in the existing durable undo mechanism."""
        self.step.unloading = self.jobs
        self.step.loading_new = self.jobs
        return self.step


def _rollback_step(record: Path | None, step: _Move, reason: str) -> list[str]:
    """Persist inline and helper-start rollback intent through the same checkpointed undo protocol."""
    if record is None:
        return step.undo()
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
    except _UNDO_ERRORS as error:
        return step.undo() + [f"could not read recovery record {record}: {error}"]
    try:
        _undo_record(record, data, step, reason)
    except _UNDO_ERRORS as error:
        return step.problems + [str(error)]
    return data["undo_pending"]


def _undo_record(record: Path, data: dict, step: _Move, reason: str) -> None:
    """Persist undo intent before trying it, then record completion and any steps still to restore."""
    data.update(failed=reason, undo_complete=False,
                undo_pending=["restore folder and plists", *[job["label"] for job in data["jobs"]]])
    data.setdefault("undo_jobs", {
        job["label"]: {"unload": any(item.label == job["label"] for item in step.loading_new),
                       "reload": any(item.label == job["label"] for item in step.unloading)}
        for job in data["jobs"]})

    def checkpoint() -> None:
        _save_record(record, data)
    intent_error = _try(checkpoint)
    problems = step.undo(data["undo_jobs"], checkpoint)
    step.problems = problems
    if intent_error:
        problems.append(f"could not save undo intent: {intent_error}")
    data.update(undo_complete=step.undone and not problems, undo_pending=problems)
    try:
        checkpoint()
    except OSError as error:
        raise UnitMoveError(f"could not save recovery record {record}: {error}; restoration was attempted") from error


def _recover_undo(record: Path, data: dict, scheduler: Launchd, note: Callable[[str], object], *,
                  own: str | None, spawn: Callable[[Path], object] | None) -> bool:
    if not data.get("undo_complete"):
        jobs = [_recorded_job(job) for job in data["jobs"]]
        if own in {job.label for job in jobs} and _state(scheduler, own)[0]:
            if not data.get("own"):
                data["own"] = own
                _save_record(record, data)
            _hand_again(record, data, _Handover(data, scheduler), note, spawn or spawn_helper)
            return False
        step = _Move(scheduler, Path(data["old"]), Path(data["new"]), jobs)
        step.moved, step.link = step.new.exists() or step.new.is_symlink(), data.get("link")
        step.unloading, step.loading_new = jobs, jobs
        _undo_record(record, data, step, data["failed"])
    return _report_undo(record, data, note)


def _report_undo(record: Path, data: dict, note: Callable[[str], object]) -> bool:
    result = f"could not finish moving {data['old']} to {data['new']}: {data['failed']}"
    if not data["undo_complete"]:
        note(f"{result}; restoration unfinished: {'; '.join(data['undo_pending'])}")
        return False
    note(f"{result}; the jobs are back on {data['old']}")
    record.unlink()
    return True


def _why(error: BaseException) -> str:
    return str(error) or type(error).__name__


def state_path(new: Path) -> Path:
    """Return the record of a move to new, beside it under the agent-fleet folder: what to reload if it is killed."""
    return new.parent / f".{new.name}{STATE_SUFFIX}"


def _write_record(old: Path, new: Path, jobs: list[Job], own: str | None) -> Path | None:
    """Record the jobs to reload before any is unloaded, so a later read finishes a killed move, with the job handed
    to the helper and the folder's symlink target; None when no job needs it."""
    if not jobs:
        return None
    record = state_path(new)
    if record.exists():
        raise UnitMoveError(f"{record} already records a move; it is never overwritten")
    _save_record(record, {
        "old": str(old), "new": str(new), "own": own, "link": os.readlink(old) if old.is_symlink() else None,
        "jobs": [{"label": job.label, "plist": job.plist, "running": job.running, "disabled": job.disabled}
                 for job in jobs]})
    return record


def _save_record(record: Path, data: dict) -> None:
    """Replace recovery state durably without truncating the last valid record; the caller holds the move lock."""
    config_paths.locked_file.write_text_atomic(record, json.dumps(data) + "\n")


def _clear(record: Path | None) -> None:
    if record is not None:
        record.unlink(missing_ok=True)


def recover_default(fleets: Path, fleet: str, note: Callable[[str], object]) -> None:
    """Finish a killed move of fleet's folder on macOS; elsewhere no move is ever recorded."""
    if platform.system() == "Darwin":
        recover(fleets, fleet, units.real_runner, os.getuid(), note)


def recover(fleets: Path, fleet: str, run: Runner, uid: int, note: Callable[[str], object], *,
            sleep: Callable[[float], None] = time.sleep, own: str | None = None) -> None:
    """Load again each recorded job that is not loaded, from wherever the folder is now; a move in progress, which
    holds the move lock, is left alone. own is the reader's own job, XPC_SERVICE_NAME by default, which a stale
    handover never unloads inline."""
    own = os.environ.get("XPC_SERVICE_NAME") if own is None else own
    record = fleets / f".{fleet}{STATE_SUFFIX}"
    if not record.is_file():
        return
    try:
        with config_paths.locked_file.locked(config_paths.move_lock(fleets / fleet), timeout=0):
            _recover(record, Launchd(run, uid, sleep, 30), note, own=own)
    except config_paths.locked_file.LockTimeout:
        return


def _recover(record: Path, scheduler: Launchd, note: Callable[[str], object], *, own: str | None,
             spawn: Callable[[Path], object] | None = None) -> bool:
    """Finish the move record names, holding its lock; return whether the record is gone."""
    data = json.loads(record.read_text(encoding="utf-8"))
    old, new = Path(data["old"]), Path(data["new"])
    if data.get("failed"):
        return _recover_undo(record, data, scheduler, note, own=own, spawn=spawn)
    if data.get("own"):
        return _finish_handover(record, data, scheduler, note, own=own, spawn=spawn)
    folder = new if new.exists() else old
    problems: list[str] = []
    for job in data["jobs"]:
        plist = folder / LAUNCHD_FOLDER / job["plist"]
        problem = _try(lambda job=job, plist=plist: _restore(scheduler, _recorded_job(job), plist, note))
        if problem:
            note(f"could not reload {job['label']} from {plist} after an interrupted move: {problem}")
            problems.append(problem)
    if problems:
        return False
    record.unlink()
    return True


def _finish_handover(record: Path, data: dict, scheduler: Launchd, note: Callable[[str], object], *,
                     own: str | None, spawn: Callable[[Path], object] | None) -> bool:
    """Finish a handover whose helper has had its time: load the handed job from its new plist, or put the move back;
    return whether the record is gone. A record still within the helper's time is left to the helper.

    When the reader is any loaded job in the record, finishing or undoing the handover here could unload the reader, so
    a new helper takes the record over instead.
    """
    if time.time() - record.stat().st_mtime < HELPER_SECONDS:
        return False
    handover = _Handover(data, scheduler)
    if own in {job.label for job in handover.jobs} and _state(scheduler, own)[0]:
        _hand_again(record, data, handover, note, spawn or spawn_helper)
        return False
    try:
        handover.complete()
    except _UNDO_ERRORS as error:
        _undo_record(record, data, handover.rollback_step(), _why(error))
        return _report_undo(record, data, note)
    note(f"loaded {handover.own.label} from {handover.plist()}, which its helper did not finish")
    record.unlink()
    return True


def _hand_again(record: Path, data: dict, handover: _Handover, note: Callable[[str], object],
                spawn: Callable[[Path], object]) -> None:
    """Start a new helper for a stale handover, at most MAX_HANDOVERS times; then name the manual fallback and leave
    the record for a reader outside it to finish or undo."""
    count = int(data.get("handovers", 0))
    if count >= MAX_HANDOVERS:
        note(f"could not finish moving {handover.old} to {handover.new}: its helper was started {count} times without "
             f"finishing {handover.own.label}; finish the move by hand as fleet-monitor-setup.md describes")
        return
    try:
        spawn(record)
    except OSError as error:
        note(f"could not start a helper for {handover.own.label}: {error}")
        return
    data["handovers"] = count + 1
    _save_record(record, data)
    note(f"handed {handover.own.label} to a helper that loads it again from {handover.plist()}")


def _check_rebind(jobs: list[Job], folder: Path) -> None:
    """Refuse known unsupported restoration before mutating any job or folder."""
    for job in jobs:
        if job.loaded and job.disabled:
            raise UnitMoveError(f"{job.label} is loaded and disabled; cannot safely bootstrap its replacement")
        if not job.loaded or job.running:
            continue
        try:
            definition = plistlib.loads((folder / job.plist).read_bytes())
        except (OSError, ValueError, plistlib.InvalidFileException, ExpatError) as error:
            raise UnitMoveError(f"cannot verify idle completion for {job.label}: {error}") from error
        if not isinstance(definition, dict) or definition.get("KeepAlive"):
            raise UnitMoveError(f"{job.label} cannot safely return to idle: unsupported KeepAlive or plist definition")


def _recorded_job(data: dict) -> Job:
    """Old records contain running enabled jobs; new records preserve idle and disabled states too."""
    for key in ("running", "disabled"):
        if key in data and not isinstance(data[key], bool):
            raise UnitMoveError(f"invalid recovery record: {key} must be a boolean")
    return Job(data["label"], data["plist"], True, data.get("running", True), data.get("disabled", False))


def _idle_at(scheduler: Launchd, label: str, plist: Path) -> bool:
    """Require an explicit idle state and the expected outer plist path; transient states do not prove completion."""
    target = f"{scheduler.domain()}/{label}"
    code, out, _err = scheduler.run(["launchctl", "print", target])
    if code or launchd.service_state(out, target) != "not running":
        return False
    depth, paths = 1, []
    for line in out.strip().splitlines()[1:-1]:
        field = line.strip()
        if depth == 1 and field.startswith("path = "):
            paths.append(field.removeprefix("path = "))
        depth += field.count("{") - field.count("}")
    return paths == [str(plist)]


def _wait_idle(scheduler: Launchd, label: str, plist: Path) -> None:
    """Observe natural completion within the existing bound; never invent a no-respawn stop operation."""
    for _ in range(scheduler.tries):
        if _idle_at(scheduler, label, plist):
            return
        scheduler.sleep(1)
    raise UnitMoveError(f"{label} did not return to loaded idle within the existing bound")


def _restore(scheduler: Launchd, job: Job, plist: Path, note: Callable[[str], object]) -> None:
    """Restore the observed original state; a job that never becomes idle leaves recovery unfinished."""
    if job.running:
        _reload(scheduler, job.label, plist, note)
        return
    for _ in range(scheduler.tries):
        if not _state(scheduler, job.label)[0]:
            scheduler.call("bootstrap", scheduler.domain(), str(plist))
        if _idle_at(scheduler, job.label, plist):
            note(f"reloaded {job.label} from {plist} after an interrupted move")
            return
        scheduler.sleep(1)
    raise UnitMoveError(f"{job.label} did not return to loaded idle within the existing bound")


def _reload(scheduler: Launchd, label: str, plist: Path, note: Callable[[str], object]) -> None:
    """Wait out an unfinished unload, then restore the missing job within the existing bound."""
    for _ in range(scheduler.tries):
        loaded, running = _state(scheduler, label)
        if running:
            return
        if not loaded:
            scheduler.call("bootstrap", scheduler.domain(), str(plist))
            note(f"reloaded {label} from {plist} after an interrupted move")
            return
        scheduler.sleep(1)
    raise UnitMoveError(f"{label} stayed loaded without running before reload")


def _jobs(scheduler: Launchd, folder: Path) -> list[Job]:
    """Return each plist's job and its state; an unreadable state stops the move before anything changes."""
    plists = sorted(folder.glob("*.plist")) if folder.is_dir() else []
    if not plists:
        return []
    disabled = _disabled(scheduler)
    return [Job(plist.stem, plist.name, *_state(scheduler, plist.stem), plist.stem in disabled) for plist in plists]


def _disabled(scheduler: Launchd) -> set[str]:
    out = scheduler.call("print-disabled", scheduler.domain())[1]
    return set(re.findall(r'"([^"]+)"\s*=>\s*(?:disabled|true)', out))


def _state(scheduler: Launchd, label: str) -> tuple[bool, bool]:
    """Return (loaded, running) from a read-only launchctl print."""
    target = f"{scheduler.domain()}/{label}"
    code, out, err = scheduler.run(["launchctl", "print", target])
    if code == NOT_FOUND and "Could not find service" in err:
        return False, False
    state = launchd.service_state(out, target) if not code else ""
    if state:
        return True, state == "running"
    raise UnitMoveError(f"cannot read the launchd state of {label} (exit {code})")


class _Move:
    """One folder move with its unload, rewrite, and load, undone from each job's recorded state when any step fails,
    an interrupt or a timeout included."""

    def __init__(self, scheduler: Launchd, old: Path, new: Path, jobs: list[Job]) -> None:
        self.scheduler, self.old, self.new, self.jobs = scheduler, old, new, jobs
        # Each job is recorded before its call, since a call that times out may still have taken effect.
        self.unloading: list[Job] = []
        self.loading_new: list[Job] = []
        self.moved = False
        self.link: str | None = None
        # What the undo could not put back, and whether it ran to its end; the move's record is kept for the next read
        # to finish unless the undo ran to its end with nothing left over.
        self.problems: list[str] = []
        self.undone = False

    def run(self, record: Path | None = None) -> None:
        try:
            for job in self.jobs:
                self.unloading.append(job)
                self.bootout(job)
            self.link = os.readlink(self.old) if self.old.is_symlink() else None
            config_paths.relocate(self.old, self.new)
            self.moved = True
            _rewrite(self.new / LAUNCHD_FOLDER, self.old, self.new)
            for job in self.jobs:
                self.loading_new.append(job)
                self.scheduler.call("bootstrap", self.scheduler.domain(), str(self.new / LAUNCHD_FOLDER / job.plist))
                if not job.running:
                    _wait_idle(self.scheduler, job.label, self.new / LAUNCHD_FOLDER / job.plist)
        except BaseException as error:
            self.problems = _rollback_step(record, self, _why(error))
            if not isinstance(error, Exception):
                raise
            undo = f"; putting it back also failed: {'; '.join(self.problems)}" if self.problems else ""
            raise UnitMoveError(f"{error}{undo}") from error

    def _move_back(self) -> None:
        """Put the folder back where it was, a symlink with its original target."""
        if self.link is None:
            os.rename(self.new, self.old)
            return
        self.new.unlink()
        self.old.symlink_to(self.link, target_is_directory=True)

    def bootout(self, job: Job) -> None:
        self.scheduler.call("bootout", f"{self.scheduler.domain()}/{job.label}")
        self._wait_gone(job)

    def _wait_gone(self, job: Job) -> None:
        """Wait until launchd no longer finds the job, allowing for its exit timeout."""
        for _ in range(self.scheduler.tries):
            if not _state(self.scheduler, job.label)[0]:
                return
            self.scheduler.sleep(1)
        raise UnitMoveError(f"{job.label} stayed loaded after launchctl bootout")

    def _unload_new(self, job: Job) -> None:
        if _state(self.scheduler, job.label)[0]:
            self.bootout(job)

    def _load_old(self, job: Job) -> None:
        _restore(self.scheduler, job, self.old / LAUNCHD_FOLDER / job.plist, lambda _text: None)

    def undo(self, pending: dict | None = None, checkpoint: Callable[[], None] = lambda: None) -> list[str]:
        """Restore jobs from their pending actions, then retain failures for the next attempt."""
        if pending is None:
            pending = {job.label: {"unload": job in self.loading_new, "reload": job in self.unloading}
                       for job in self.loading_new + self.unloading}
        problems = self._undo_jobs(pending, "unload", checkpoint)
        if self.moved:
            for step in (lambda: _rewrite(self.new / LAUNCHD_FOLDER, self.new, self.old), self._move_back):
                if problem := _try(step):
                    problems.append(problem)
        else:
            if problem := _try(lambda: _rewrite(self.old / LAUNCHD_FOLDER, self.new, self.old)):
                problems.append(problem)
        problems += self._undo_jobs(pending, "reload", checkpoint)
        self.undone = True
        return problems

    def _undo_jobs(self, pending: dict, phase: str, checkpoint: Callable[[], None]) -> list[str]:
        jobs = {job.label: job for job in self.loading_new + self.unloading}
        problems: list[str] = []
        action = self._unload_new if phase == "unload" else self._load_old
        for label, state in pending.items():
            if not state[phase]:
                continue
            if phase == "reload" and state["unload"]:
                problems.append(f"{label}: unload is still pending")
                continue
            problem = _try(lambda job=jobs[label]: action(job))
            if not problem:
                state[phase] = False
                problem = _try(checkpoint)
            if problem:
                problems.append(f"{label} {phase}: {problem}")
        return problems


# The failures an undo step reports and goes past, so every later step is still tried.
_UNDO_ERRORS = (OSError, ValueError, subprocess.SubprocessError)


def _try(step: Callable[[], object]) -> str:
    """Run one undo step; return its failure, or "" when it worked."""
    try:
        step()
    except _UNDO_ERRORS as error:
        return str(error)
    return ""


def _rewrite(folder: Path, old: Path, new: Path) -> None:
    """Make each text plist in folder name new wherever it named old; a binary or non-UTF-8 plist is left as it is,
    since replacing bytes in it would break it."""
    for plist in sorted(folder.glob("*.plist")) if folder.is_dir() else []:
        data = plist.read_bytes()
        if data.startswith(b"bplist"):
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if str(old) in text:
            plist.write_text(text.replace(str(old), str(new)), encoding="utf-8")
