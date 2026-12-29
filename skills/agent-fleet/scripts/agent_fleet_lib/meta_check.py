"""`fleet_meta.py check`: what a meta repository needs for a fleet, and the meta checks run on every worktree.

Spec: docs/specs/meta-repos.md (Meta Repository Needs, Missing Inboxes, Checks on Worktrees, Reporting Every Error).
"""

from __future__ import annotations

import importlib
import io
import os
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from . import fleet_config
from .errors import FleetError
from .meta_hygiene import IN_META, Scan, scan_hygiene
from .meta_repo import Child, Git, branch_of, inventory

# The package import put skills/_lib on sys.path.
check_report = importlib.import_module("check_report")

RECIPES = ("setup", "sync", "status", "wt-add", "commit", "lint")
REQUIRED_FILES = ("meta.md", "AGENTS.md")
OPTIONAL_FILES = ("AGENTS.override.md",)
MISSING, WRONG = "missing", "wrong"
CREATED, WOULD_CREATE = "Note: created ", "Note: would create "
_RECIPE = re.compile(r"^@?([A-Za-z_][A-Za-z0-9_-]*)(?:\s+[^:=]*)?:(?!=)")


@dataclass
class CheckResult:
    """Every finding, warning, and inbox the check created or would create, and the roots it checked."""

    findings: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    created: list[str] = field(default_factory=list)
    would_create: list[str] = field(default_factory=list)
    roots: list[str] = field(default_factory=list)

    def add(self, item_id: str, status: str, path: Path | str, detail: str) -> None:
        """Record one finding."""
        self.findings.append({"id": item_id, "status": status, "path": str(path), "detail": detail})

    def document(self, meta: Path, layout: str) -> dict:
        """Return the YAML document of the check."""
        document: dict = {"meta": str(meta), "worktree_layout": layout, "findings": self.findings}
        for key in ("warnings", "created", "would_create", "roots"):
            if getattr(self, key):
                document[key] = getattr(self, key)
        return document


def recipes(justfile: Path) -> set[str]:
    """Return the recipe names a justfile defines."""
    names = set()
    for line in justfile.read_text(encoding="utf-8", errors="replace").splitlines():
        match = _RECIPE.match(line)
        if match:
            names.add(match.group(1))
    return names


def _check_files(meta: Path, settings: fleet_config.MetaSettings, result: CheckResult) -> None:
    """Report the owner question folder, the justfile recipes, and the instruction files at the meta root."""
    if settings.owner_questions is None:
        result.add("owner-questions", MISSING, "meta.owner_questions", "no owner question folder is configured")
    elif not (meta / settings.owner_questions).is_dir():
        result.add("owner-questions", MISSING, settings.owner_questions, "the owner question folder is missing")
    justfile = meta / "justfile"
    if not justfile.is_file():
        result.add("justfile", MISSING, "justfile", f"no justfile; it needs {', '.join(RECIPES)}")
    else:
        found = recipes(justfile)
        for name in RECIPES:
            if name not in found:
                result.add(f"recipe-{name}", MISSING, "justfile", f"the justfile has no {name} recipe")
    for name in REQUIRED_FILES:
        if not (meta / name).is_file():
            result.add(f"file-{name}", MISSING, name, f"the meta root has no {name}")
    for name in OPTIONAL_FILES:
        if not (meta / name).is_file():
            result.warnings.append(f"the meta root has no {name}")


def _check_ignores(git: Git, meta: Path, children: list[Child], layout: str, result: CheckResult) -> None:
    """Report each .gitignore entry the layout needs: <child>_worktrees/ per child, and local/."""
    folders = [f"{child.name}_worktrees" for child in children] if layout == IN_META else []
    for folder in [*folders, "local"]:
        if not git.ok(meta, "check-ignore", "-q", "--no-index", f"{folder}/probe"):
            result.add(f"gitignore-{folder}", MISSING, ".gitignore", f".gitignore does not list {folder}/")


def _check_children(children: list[Child], settings: fleet_config.MetaSettings, result: CheckResult) -> None:
    """Report uninitialized children, and warn about children with no gate."""
    for child in children:
        if not child.initialized:
            result.add(f"child-{child.name}", MISSING, child.path, "not initialized; run `just sync`")
        if child.name not in settings.gates:
            result.warnings.append(f"child {child.name} has no meta.gates entry; a pin that needs its gate stops")


def check_inboxes(config: fleet_config.FleetConfig, dry_run: bool, result: CheckResult) -> None:
    """Create each known agent's missing inbox through the shared reader (spec: Missing Inboxes); a missing home is
    reported as wrong, never created."""
    for name in config.entries:
        notes = io.StringIO()
        try:
            inbox = config.ensure_inbox(name, notes, dry_run=dry_run)
        except fleet_config.FleetConfigError as error:
            result.add(f"inbox-{name}", WRONG, name, str(error))
            continue
        for line in notes.getvalue().splitlines():
            if line.startswith(CREATED):
                result.created.append(line.removeprefix(CREATED))
            elif line.startswith(WOULD_CREATE):
                result.would_create.append(line.removeprefix(WOULD_CREATE))
        if not dry_run and not (inbox / "read").is_dir():
            result.add(f"inbox-{name}", WRONG, inbox, "a file sits where the inbox or its read/ folder belongs")


Needs = tuple[CheckResult, list[Child], Scan]


def needs(git: Git, config: fleet_config.FleetConfig, *, inboxes: bool, dry_run: bool) -> Needs:
    """Return every finding of the meta checkout, its children, and its hygiene, with the children and the scan."""
    settings = config.meta
    meta = settings.checkout(config.require_work_root())
    result = CheckResult()
    if inboxes:
        check_inboxes(config, dry_run, result)
    if not (meta / ".git").exists():
        result.add("meta-checkout", MISSING, meta, "the meta checkout is missing or is not a git checkout")
        return result, [], Scan()
    try:
        children = inventory(git, meta)
    except FleetError as error:
        result.add("inventory", WRONG, ".gitmodules", str(error))
        children = []
    _check_children(children, settings, result)
    _check_files(meta, settings, result)
    _check_ignores(git, meta, children, settings.worktree_layout, result)
    scan = scan_hygiene(git, meta, children, settings.worktree_layout)
    for finding in scan.findings:
        result.add(finding["rule"], WRONG, finding["path"], f"{finding['repository']}: {finding['detail']}")
    return result, children, scan


def roots(git: Git, meta: Path, children: list[Child], scan: Scan) -> list[tuple[Path, str]]:
    """Return the meta checkout, each initialized child, and each allowed worktree, with a label naming its branch."""
    found = [(meta, f"{meta.name} . ({branch_of(git, meta)})")]
    for child in children:
        if child.initialized and child.name not in scan.broken:
            found.append((child.checkout, f"{child.name} {child.path} ({branch_of(git, child.checkout)})"))
            found += [(tree.path, f"{child.name} {os.path.relpath(tree.path, meta)} ({tree.branch})")
                      for owner, tree in scan.allowed if owner is child]
    return found


def run_commands(collector: object, commands: list[str], checked: list[tuple[Path, str]]) -> None:
    """Run each command once per root, in that root, with {root} replaced; a failure never stops the others."""
    for root, label in checked:
        for command in commands:
            check_report.run_command(collector, label, command.replace("{root}", shlex.quote(str(root))),
                                     cwd=str(root))
