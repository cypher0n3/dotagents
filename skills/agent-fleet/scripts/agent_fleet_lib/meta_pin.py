"""The pin commit: one meta commit that moves only the unit's submodule pointers.

Spec: docs/specs/meta-repos.md (Pin Tool, Meta Writes).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from . import fleet_config, locked_file
from .errors import FleetError
from .herdr import Herdr, HerdrUnavailable
from .meta_board import evidence_problem, latest, load_task, unit_children
from .meta_repo import Child, Git, MetaRefusal, reachable, require_initialized, resolve, target_tip

META_BRANCH = "main"
LOCK_SECONDS = 30.0


def pin_owner(owner: str, entries: Mapping[str, dict]) -> str | None:
    """Resolve the captain role sentinel, with the admiral acting when the fleet has no captain."""
    if fleet_config.meta.pin_owner_role(owner) != "captain":
        return owner
    by_role = next((name for name, entry in entries.items() if entry.get("role") == "captain"), None)
    by_name = next((name for name in entries if name.casefold() == "captain"), None)
    admiral = next((name for name, entry in entries.items() if entry.get("role") == "admiral"), None)
    return by_role or by_name or admiral


def check_caller(env: Mapping[str, str], herdr: Herdr, owner: str | None, fleet: str | None) -> str:
    """Return the caller; outside herdr it is the operator, inside it must be the pin owner's live seat.

    A seat named <agent>@<fleet> must name this fleet.
    """
    pane = env.get("HERDR_PANE_ID") or ""
    if not pane:
        return "operator"
    try:
        seat = next((agent for agent in herdr.agents() if agent.get("pane_id") == pane), None)
    except HerdrUnavailable as error:
        raise MetaRefusal(f"cannot identify the caller on pane {pane}: {error}") from error
    name, at, suffix = str((seat or {}).get("name") or "").partition("@")
    if at and (fleet is None or suffix.casefold() != fleet.casefold()):
        raise MetaRefusal(f"the caller on pane {pane} is {name}@{suffix}, not an agent of fleet "
                          f"{fleet or '(unnamed; set the fleet key)'}")
    if owner is None or name.casefold() != owner.casefold():
        raise MetaRefusal(f"only the pin owner ({owner or 'no captain in the agents map'}) may pin; the caller on "
                          f"pane {pane} is {name or 'not a live agent'}")
    return name


@dataclass(frozen=True)
class Pin:
    """One child and the commit the pin points it at."""

    child: Child
    commit: str


def _given(values: list[str]) -> dict[str, str]:
    """Parse --child NAME=SHA values."""
    result = {}
    for value in values:
        name, sep, sha = value.partition("=")
        if not sep or not name or not sha:
            raise MetaRefusal(f"--child takes NAME=SHA, not {value}")
        result[name] = sha
    return result


def plan_pins(git: Git, task: dict, children: list[Child], *, meta_name: str, given: list[str],
              gates: dict) -> list[Pin]:
    """Return the pins of the unit in landing order, after the reachability and evidence checks of step 3."""
    shas = _given(given)
    ordered = unit_children(task, children, meta_name)
    extra = sorted(set(shas) - {child.name for child in ordered})
    if extra:
        raise MetaRefusal(f"--child names {', '.join(extra)}, which the unit's repos do not list")
    if not ordered:
        raise MetaRefusal(f"task {task.get('id')} names no child, so there is nothing to pin")
    pins, problems = [], []
    for child in ordered:
        require_initialized(child)
        tip = target_tip(git, child)
        commit = resolve(git, child.checkout, shas.get(child.name, tip))
        if not reachable(git, child, commit, tip):
            problems.append(f"child {child.name}: {commit} is not reachable from {tip}")
        problem = evidence_problem(latest(task, child.name), child.name, commit, gates)
        if problem:
            problems.append(problem)
        pins.append(Pin(child, commit))
    if problems:
        raise MetaRefusal("; ".join(problems))
    return pins


def check_meta_clean(git: Git, meta: Path) -> None:
    """Step 4: the meta checkout is on main, with no staged change and no other change outside the children."""
    branch = git.out(meta, "branch", "--show-current").strip()
    if branch != META_BRANCH:
        raise MetaRefusal(f"the meta checkout {meta} is on {branch or 'a detached HEAD'}, not {META_BRANCH}")
    if not git.ok(meta, "diff", "--cached", "--quiet", "--ignore-submodules=none"):
        raise MetaRefusal(f"the meta checkout {meta} holds staged changes")
    if git.out(meta, "status", "--porcelain", "--ignore-submodules=all").strip():
        raise MetaRefusal(f"the meta checkout {meta} is not clean")


def _recorded(git: Git, meta: Path, child: Child) -> str:
    """Return the commit the meta repository's HEAD records for the child."""
    fields = git.out(meta, "ls-tree", "HEAD", "--", child.path).split()
    return fields[2] if len(fields) >= 3 else ""


def message(git: Git, pins: list[Pin], task: dict) -> tuple[str, str]:
    """Return the subject and body of the pin commit."""
    names = ", ".join(pin.child.name for pin in pins)
    subject = f"pin: {names} for {task.get('title') or task.get('id')}"
    lines = [f"{pin.child.name} {pin.commit[:12]} "
             f"{git.out(pin.child.checkout, 'log', '-1', '--format=%s', pin.commit).strip()}" for pin in pins]
    return subject, "\n".join([*lines, f"unit: {task.get('id')}"])


def pin(git: Git, meta: Path, board: Path, unit: str, *, children: list[Child], given: list[str], gates: dict,
        dry_run: bool) -> dict:
    """Run steps 2 to 7 of the pin tool and return the YAML document; a refusal raises MetaRefusal."""
    task = load_task(board, unit)
    pins = plan_pins(git, task, children, meta_name=meta.name, given=given, gates=gates)
    if dry_run:
        # A dry run writes nothing, so it takes no lock.
        return _commit(git, meta, task, pins, dry_run)
    lock = git.out(meta, "rev-parse", "--absolute-git-dir").strip()
    try:
        with locked_file.locked(Path(lock) / "fleet-meta", timeout=LOCK_SECONDS):
            return _commit(git, meta, task, pins, dry_run)
    except locked_file.LockTimeout as error:
        raise MetaRefusal(f"the meta lock {Path(lock) / 'fleet-meta.lock'} stayed held: {error}") from error


def _commit(git: Git, meta: Path, task: dict, pins: list[Pin], dry_run: bool) -> dict:
    """Check the meta checkout, stage the changed pointers, and commit them, all under the meta lock."""
    check_meta_clean(git, meta)
    changed = [pin_ for pin_ in pins if _recorded(git, meta, pin_.child) != pin_.commit]
    if not changed:
        raise MetaRefusal("every child already points at its commit; there is nothing to pin")
    subject, body = message(git, changed, task)
    document = {"unit": str(task.get("id")), "children": [{"name": pin_.child.name, "commit": pin_.commit}
                                                          for pin_ in changed], "message": f"{subject}\n\n{body}"}
    if dry_run:
        return {**document, "result": "dry-run"}
    paths = [pin_.child.path for pin_ in changed]
    try:
        for pin_ in changed:
            git.out(meta, "update-index", "--cacheinfo", f"160000,{pin_.commit},{pin_.child.path}")
        listed = git.out(meta, "diff", "--cached", "--name-only", "-z", "--ignore-submodules=none")
        staged = [path for path in listed.split("\0") if path]
        if sorted(staged) != sorted(paths):
            raise MetaRefusal(f"the meta index holds {', '.join(staged)}, not only the pinned {', '.join(paths)}")
        git.out(meta, "commit", "--quiet", "-m", subject, "-m", body)
    except FleetError as error:
        # Unstage the pointers so a failed commit leaves the meta checkout as it found it.
        code, stdout, stderr = git.call(meta, "reset", "--quiet", "HEAD", "--", *paths)
        if code:
            raise type(error)(f"{error}; unstaging {', '.join(paths)} also failed: "
                              f"{stderr.strip() or stdout.strip()}") from error
        raise
    return {"commit": git.out(meta, "rev-parse", "HEAD").strip(), **document, "result": "pinned"}
