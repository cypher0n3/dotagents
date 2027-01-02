"""Gate evidence on the unit's task, and the lands-together landing order.

Spec: docs/specs/meta-repos.md (Gate Evidence, Landing and Pin Order, Lands-Together Failure).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import fleet_config, locked_file
from .errors import FleetError
from .meta_repo import Child, Git, MetaRefusal, reachable
from .tools import BOARD
from .yamlio import load_mapping, plain, write_checked

EVIDENCE_KEY = "gate_evidence"
LANDED, GREEN, RED, PENDING = "landed", "green", "red", "pending"


def board_path(config: fleet_config.FleetConfig) -> Path:
    """Return the fleet's task board."""
    return config.data_dir() / "todos.yaml"


def _find(tasks: object, unit: str) -> dict | None:
    """Return the task with id unit, searching subtasks too."""
    for task in tasks if isinstance(tasks, list) else []:
        if not isinstance(task, dict):
            continue
        if str(task.get("id")) == unit:
            return task
        found = _find(task.get("subtasks"), unit)
        if found is not None:
            return found
    return None


def find_task(data: dict, unit: str, path: Path) -> dict:
    """Return the unit's task from loaded board data, or stop naming the board."""
    task = _find(data.get("todos"), unit)
    if task is None:
        raise MetaRefusal(f"no task {unit} on the board {path}")
    return task


def load_task(path: Path, unit: str) -> dict:
    """Return a plain copy of the unit's task from the board."""
    if not path.is_file():
        raise MetaRefusal(f"the board {path} does not exist")
    return plain(find_task(load_mapping(path), unit, path))


def record_evidence(path: Path, unit: str, entry: dict) -> None:
    """Append one evidence entry to the unit's task, under the board lock and through the checked writer."""
    if not path.is_file():
        raise MetaRefusal(f"the board {path} does not exist")
    try:
        with locked_file.locked(path):
            data = load_mapping(path)
            task = find_task(data, unit, path)
            evidence = task.get(EVIDENCE_KEY)
            if not isinstance(evidence, list):
                task[EVIDENCE_KEY] = evidence = []
            evidence.append(entry)
            write_checked(path, data, BOARD)
    except locked_file.LockTimeout as error:
        raise FleetError(f"the board {path} stayed locked: {error}") from error


def unit_children(task: dict, children: list[Child], meta_name: str) -> list[Child]:
    """Return the unit's children in landing order: its repos list without the meta repository's own name."""
    by_name = {child.name: child for child in children}
    repos = [str(name) for name in task.get("repos") or [] if str(name) != meta_name]
    unknown = [name for name in repos if name not in by_name]
    if unknown:
        raise MetaRefusal(f"task {task.get('id')} names {', '.join(unknown)}, which are not children; children: "
                          f"{', '.join(by_name) or 'none'}")
    return [by_name[name] for name in repos]


def latest(task: dict, child: str) -> dict | None:
    """Return the newest evidence entry for child, or None."""
    entries = [entry for entry in task.get(EVIDENCE_KEY) or [] if isinstance(entry, dict)
               and str(entry.get("child")) == child]
    return entries[-1] if entries else None


def passing(entry: dict) -> bool:
    """Return whether an evidence entry says the commit passed."""
    if "request" in entry:
        return entry.get("passed") is True
    status = entry.get("exit_status")
    return isinstance(status, int) and not isinstance(status, bool) and not status


def evidence_problem(entry: dict | None, child: str, commit: str, gates: dict) -> str | None:
    """Return why entry is not gate evidence for commit of child, or None when it is."""
    if entry is None:
        return f"child {child}: no gate evidence on the task; record it with `fleet_meta.py evidence`"
    if str(entry.get("commit")) != commit:
        return f"child {child}: the evidence is for {entry.get('commit')}, not the pinned {commit}"
    if not passing(entry):
        return f"child {child}: the evidence for {commit} did not pass"
    if "request" in entry:
        return None
    if child not in gates:
        return f"child {child}: meta.gates has no entry, so its gate is unknown"
    if entry.get("command") != gates[child]:
        return f"child {child}: the evidence ran `{entry.get('command')}`, not the gate `{gates[child]}`"
    return None


@dataclass(frozen=True)
class ChildState:
    """One child's place in the landing order."""

    child: Child
    state: str
    commit: str | None
    problem: str | None = None

    def entry(self) -> dict:
        """Return the YAML entry of the child; a red child says why when it has passing but unusable evidence."""
        found = {"name": self.child.name, "state": self.state, "commit": self.commit}
        return {**found, "problem": self.problem} if self.problem else found


def child_state(git: Git, child: Child, task: dict, tip: str, gates: dict) -> ChildState:
    """Return whether the child has landed, is green, red, or has no evidence yet.

    Evidence the pin would refuse, apart from where its commit is, is red, so landing never says land for it.
    """
    entry = latest(task, child.name)
    if entry is None:
        return ChildState(child, PENDING, None)
    commit = str(entry.get("commit"))
    problem = evidence_problem(entry, child.name, commit, gates)
    if problem:
        return ChildState(child, RED, commit, None if not passing(entry) else problem)
    return ChildState(child, LANDED if reachable(git, child, commit, tip) else GREEN, commit)


def landing_result(states: list[ChildState]) -> dict:
    """Return the landing decision: hold, land the next child, blocked, or ready to pin."""
    landed = [state.child.name for state in states if state.state == LANDED]
    waiting = [state.child.name for state in states if state.state in (RED, PENDING)]
    document: dict = {"children": [state.entry() for state in states]}
    if not states:
        return {**document, "result": "no-children"}
    if not waiting:
        following = next((state.child.name for state in states if state.state == GREEN), None)
        if following is None:
            return {**document, "result": "ready-to-pin"}
        return {**document, "result": "land", "next": following}
    if landed:
        note = f"landed {', '.join(landed)}; failed {', '.join(waiting)}; fix forward, then one pin"
        return {**document, "result": "blocked", "note": note}
    return {**document, "result": "hold", "note": f"hold every child until {', '.join(waiting)} is green"}
