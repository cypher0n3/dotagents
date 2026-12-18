"""Layout-aware worktree hygiene of a meta repository; it reads and never removes.

Spec: docs/specs/meta-repos.md (Worktree Layout, Hygiene Checks).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import fleet_config
from .errors import FleetError
from .meta_repo import Child, Git, Worktree, worktrees

IN_META = fleet_config.meta.IN_META
META_BRANCH = "main"


def is_worktree_folder_name(name: str) -> bool:
    """Return whether a folder name looks like a worktree folder: *_wt*, *_worktrees, or worktrees."""
    return "_wt" in name or name.endswith("_worktrees") or name == "worktrees"


def container(meta: Path, child: Child) -> Path:
    """Return the folder that holds the child's worktrees under child-worktrees-in-meta."""
    return meta / f"{child.name}_worktrees"


def allowed_path(meta: Path, child: Child, layout: str, name: str) -> Path:
    """Return where the layout puts a worktree of child named name."""
    if layout == IN_META:
        return container(meta, child) / name
    return meta.parent / f"{child.name}_wt-{name}"


@dataclass
class Scan:
    """The hygiene findings and the allowed child worktrees, which the checks on worktrees run on."""

    findings: list[dict] = field(default_factory=list)
    allowed: list[tuple[Child, Worktree]] = field(default_factory=list)
    registered: set[Path] = field(default_factory=set)
    broken: set[str] = field(default_factory=set)

    def flag(self, meta: Path, path: Path, repository: str, rule: str, detail: str) -> None:
        """Record one finding with the path relative to the meta checkout."""
        self.findings.append({"path": os.path.relpath(path, meta), "repository": repository, "rule": rule,
                              "detail": detail})


def _misplaced(meta: Path, child: Child, path: Path, children: list[Child], layout: str) -> str | None:
    """Return why a child worktree is not where the layout allows it, or None when it is."""
    real = path.resolve()
    owner = next((other for other in children if real.is_relative_to(other.checkout.resolve())), None)
    if owner is not None:
        return f"worktree-in-child: it sits inside child {owner.name}"
    if layout == IN_META:
        if real.parent == container(meta, child).resolve():
            return None
        where = "inside the meta checkout" if real.is_relative_to(meta.resolve()) else "outside the meta checkout"
        return f"misplaced-worktree: {where}, not directly in {child.name}_worktrees/"
    if real.parent == meta.parent.resolve() and real.name.startswith(f"{child.name}_wt-"):
        return None
    if real.is_relative_to(meta.resolve()):
        return "misplaced-worktree: the siblings layout allows no worktree inside the meta checkout"
    return f"misplaced-worktree: not a sibling named {child.name}_wt-<agent>-<unit>"


def _scan_meta(git: Git, meta: Path, scan: Scan) -> None:
    """Flag every worktree of the meta repository and every branch besides main."""
    for tree in worktrees(git, meta)[1:]:
        scan.registered.add(tree.path.resolve())
        scan.flag(meta, tree.path, meta.name, "meta-worktree", "the meta repository has no worktrees")
    for branch in git.out(meta, "for-each-ref", "--format=%(refname:short)", "refs/heads").split():
        if branch != META_BRANCH:
            scan.flag(meta, meta, meta.name, "meta-branch", f"branch {branch}: the meta repository has only main")


def _scan_child(git: Git, meta: Path, child: Child, *, children: list[Child], layout: str, scan: Scan) -> None:
    """Sort each worktree of one child into allowed or flagged."""
    for tree in worktrees(git, child.checkout)[1:]:
        scan.registered.add(tree.path.resolve())
        if not tree.path.exists():
            scan.flag(meta, tree.path, child.name, "missing-worktree-folder", "registered, but the folder is missing")
            continue
        why = _misplaced(meta, child, tree.path, children, layout)
        if why is None:
            scan.allowed.append((child, tree))
            continue
        rule, _, detail = why.partition(": ")
        scan.flag(meta, tree.path, child.name, rule, detail)


def _container_folder(git: Git, meta: Path, child: Child, scan: Scan) -> None:
    """Flag an unignored <child>_worktrees/ folder and each folder in it that no repository lists as a worktree."""
    folder = container(meta, child)
    if not git.ok(meta, "check-ignore", "-q", f"{folder.name}/"):
        scan.flag(meta, folder, meta.name, "worktrees-folder-not-ignored", ".gitignore does not list it")
    for entry in sorted(path for path in folder.iterdir() if path.is_dir()):
        if entry.resolve() not in scan.registered:
            scan.flag(meta, entry, child.name, "unknown-worktree-folder", "no repository lists it as a worktree")


def _scan_folders(git: Git, meta: Path, children: list[Child], layout: str, scan: Scan) -> None:
    """Walk the meta checkout, outside .git data, for worktree-like folders."""
    containers = {container(meta, child).resolve(): child for child in children} if layout == IN_META else {}
    for folder, names, _ in os.walk(meta):
        keep = []
        for name in sorted(names):
            path = Path(folder, name)
            real = path.resolve()
            if name == ".git" or real in scan.registered:
                continue
            if real in containers:
                _container_folder(git, meta, containers[real], scan)
            elif is_worktree_folder_name(name):
                scan.flag(meta, path, meta.name, "stray-worktree-folder", f"no {layout} rule allows it")
            else:
                keep.append(name)
        names[:] = keep


def scan_hygiene(git: Git, meta: Path, children: list[Child], layout: str) -> Scan:
    """Return every hygiene finding of the meta checkout and its initialized children."""
    scan = Scan()
    _scan_meta(git, meta, scan)
    present = [child for child in children if child.initialized]
    for child in present:
        try:
            _scan_child(git, meta, child, children=present, layout=layout, scan=scan)
        except FleetError as error:
            # One broken child is one finding; the scan of the others goes on.
            scan.broken.add(child.name)
            scan.flag(meta, child.checkout, child.name, f"child-{child.name}", str(error))
    _scan_folders(git, meta, present, layout, scan)
    return scan
