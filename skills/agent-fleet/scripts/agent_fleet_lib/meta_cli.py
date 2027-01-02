"""The fleet_meta.py command line: inventory, hygiene, wt-add, evidence, landing, pin, and check.

Spec: docs/specs/meta-repos.md. Exit status: 0 success, 1 a usage or other error, 3 a refusal or any finding.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from . import cli_tolerance, fleet_config, meta_board, meta_check
from .errors import EXIT_ERROR, FleetError
from .herdr import Herdr, Runner
from .meta_hygiene import IN_META, allowed_path, scan_hygiene
from .meta_pin import check_caller, pin, pin_owner
from .meta_repo import (EXIT_REFUSED, Git, MetaRefusal, Run, inventory, require_initialized, resolve, target_tip,
                        worktrees)
from .names import FLEET_SYNONYMS
from .yamlio import dump_yaml

EXIT_USAGE = 1
WORKTREE_NAME = re.compile(r"[a-z][a-z0-9_]*(?:-[a-z0-9_]+)+")
INPUT_EXAMPLE = 'pin:\n  unit: "u12"\n  dry-run: true\n'


@dataclass
class Io:
    """Process inputs and outputs, injected so tests run offline."""

    env: Mapping[str, str]
    cwd: Path
    git_run: Run
    herdr_run: Runner
    now: Callable[[], datetime]
    out: TextIO
    err: TextIO


@dataclass(frozen=True)
class Context:
    """The configuration and meta checkout every subcommand works on."""

    config: fleet_config.FleetConfig
    settings: fleet_config.MetaSettings
    meta: Path
    git: Git

    def children(self) -> list:
        """Return the inventory, read live."""
        return inventory(self.git, self.meta)

    def child(self, name: str):
        """Return one initialized child by name, or refuse."""
        children = {child.name: child for child in self.children()}
        if name not in children:
            raise MetaRefusal(f"no child {name}; children: {', '.join(children) or 'none'}")
        require_initialized(children[name])
        return children[name]


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the fleet_meta.py parser."""
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE, prog="fleet_meta.py", synonyms={**FLEET_SYNONYMS, "--dryrun": "--dry-run"},
        description="Meta repository tools: inventory, hygiene, worktrees, gate evidence, landing, pins, checks.",
        epilog="Exit status: 0 success, 1 a usage or other error, 3 a refusal or any finding.")
    commands = parser.add_subparsers(dest="subcommand", required=True)

    def sub(name: str, text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=text, description=text)
        command.add_argument("--config", help="Fleet configuration file (default: $AGENT_FLEET_CONFIG, else found)")
        command.add_argument("--fleet", help="Fleet name in a fleets.yaml (default: $FLEET_MONITOR_FLEET)")
        return command

    sub("inventory", "List the children from .gitmodules")
    sub("hygiene", "Flag every worktree or worktree folder the layout does not allow")
    add = sub("wt-add", "Create a child worktree where the layout allows it")
    for name, text in (("child", "Child name"), ("name", "Worktree name, <agent>-<unit>"), ("branch", "Branch")):
        add.add_argument(name, help=text)
    evidence = sub("evidence", "Record gate evidence for one child commit on the unit's task")
    evidence.add_argument("--unit", required=True, help="Task ID")
    evidence.add_argument("--child", required=True, help="Child name")
    evidence.add_argument("--commit", required=True, help="Child commit")
    form = evidence.add_mutually_exclusive_group(required=True)
    form.add_argument("--gate-command", help="The gate command that ran")
    form.add_argument("--request", help="Address of the passing pull or merge request")
    evidence.add_argument("--exit-status", type=int, help="Exit status of the gate command")
    sub("landing", "Say which child lands next, or why every child is held").add_argument(
        "--unit", required=True, help="Task ID")
    pinning = sub("pin", "Make the pin commit for a unit")
    pinning.add_argument("--unit", required=True, help="Task ID")
    pinning.add_argument("--child", action="append", default=[], help="NAME=SHA; default: the target branch tip")
    pinning.add_argument("--dry-run", action="store_true", help="Print the pin without committing")
    checking = sub("check", "Check what the meta repository needs, and run commands on every root")
    checking.add_argument("--command", action="append", default=[], help="Run in every root; {root} is its path")
    checking.add_argument("--dry-run", action="store_true", help="Create no inbox; list what would be created")
    return parser


def _context(args: argparse.Namespace, io: Io) -> Context:
    """Load the configuration and require a meta block."""
    env = {**io.env, **({"FLEET_MONITOR_FLEET": args.fleet} if args.fleet else {})}
    config = fleet_config.load(env, io.cwd, args.config)
    if config.work_root is None:
        raise FleetError(f"no work root found at or above {io.cwd}")
    if config.meta is None:
        raise FleetError("the fleet configuration has no meta block, so this is not a meta fleet")
    return Context(config, config.meta, config.meta.checkout(config.work_root), Git(io.git_run))


def _inventory(ctx: Context, _args: argparse.Namespace, _io: Io) -> tuple[dict, int]:
    return {"meta": str(ctx.meta), "children": [child.entry() for child in ctx.children()]}, 0


def _hygiene(ctx: Context, _args: argparse.Namespace, _io: Io) -> tuple[dict, int]:
    scan = scan_hygiene(ctx.git, ctx.meta, ctx.children(), ctx.settings.worktree_layout)
    document = {"meta": str(ctx.meta), "worktree_layout": ctx.settings.worktree_layout, "findings": scan.findings}
    return document, EXIT_REFUSED if scan.findings else 0


def _wt_add(ctx: Context, args: argparse.Namespace, io: Io) -> tuple[dict, int]:
    child = ctx.child(args.child)
    name = args.name.strip().lower()
    if name != args.name:
        cli_tolerance.note_fix(io.err, f"read {args.name} as {name}")
    if not WORKTREE_NAME.fullmatch(name) or len(name) > 64:
        raise MetaRefusal(f"worktree name {args.name!r} must be <agent>-<unit> in lower case, such as builder2-u12")
    path = allowed_path(ctx.meta, child, ctx.settings.worktree_layout, name)
    if path.exists():
        return _existing_worktree(ctx, child, path, args.branch, io)
    if ctx.settings.worktree_layout == IN_META and not ctx.git.ok(
            ctx.meta, "check-ignore", "-q", "--no-index", f"{child.name}_worktrees/probe"):
        raise MetaRefusal(f".gitignore of {ctx.meta} does not list {child.name}_worktrees/")
    exists = ctx.git.ok(child.checkout, "rev-parse", "--verify", "--quiet", f"refs/heads/{args.branch}")
    path.parent.mkdir(parents=True, exist_ok=True)
    argv = [str(path), args.branch] if exists else ["-b", args.branch, str(path)]
    ctx.git.out(child.checkout, "worktree", "add", "--quiet", *argv)
    return {"child": child.name, "path": str(path), "branch": args.branch, "result": "created"}, 0


def _existing_worktree(ctx: Context, child, path: Path, branch: str, io: Io) -> tuple[dict, int]:
    """Return the no-op result for a worktree of the child already on branch; refuse any other existing path."""
    found = next((tree for tree in worktrees(ctx.git, child.checkout) if tree.path.resolve() == path.resolve()), None)
    if found is None:
        raise MetaRefusal(f"{path} already exists and is not a worktree of {child.name}; "
                          "remove it or pick another name")
    if found.branch != branch:
        raise MetaRefusal(f"{path} already exists on branch {found.branch}; "
                          f"use that branch, or pick another name for {branch}")
    cli_tolerance.note_fix(io.err, f"{path} already is a worktree of {child.name} on {branch}; nothing to do")
    return {"child": child.name, "path": str(path), "branch": branch, "result": "exists"}, 0


def _evidence(ctx: Context, args: argparse.Namespace, io: Io) -> tuple[dict, int]:
    if (args.gate_command is None) != (args.exit_status is None):
        raise MetaRefusal("--gate-command needs --exit-status, and --request takes no --exit-status")
    child = ctx.child(args.child)
    entry = {"child": child.name, "commit": resolve(ctx.git, child.checkout, args.commit)}
    if args.request:
        entry.update(request=args.request, passed=True)
    else:
        entry.update(command=args.gate_command, exit_status=args.exit_status)
    entry["time"] = io.now().astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta_board.record_evidence(meta_board.board_path(ctx.config), args.unit, entry)
    return {"unit": args.unit, "evidence": entry, "result": "recorded"}, 0


def _landing(ctx: Context, args: argparse.Namespace, _io: Io) -> tuple[dict, int]:
    task = meta_board.load_task(meta_board.board_path(ctx.config), args.unit)
    ordered = meta_board.unit_children(task, ctx.children(), ctx.meta.name)
    for child in ordered:
        require_initialized(child)
    states = [meta_board.child_state(ctx.git, child, task, target_tip(ctx.git, child), ctx.settings.gates)
              for child in ordered]
    document = {"unit": args.unit, "lands_together": task.get("lands_together") is True,
                **meta_board.landing_result(states)}
    return document, EXIT_REFUSED if document["result"] in ("hold", "blocked") else 0


def _pin(ctx: Context, args: argparse.Namespace, io: Io) -> tuple[dict, int]:
    check_caller(io.env, Herdr(io.herdr_run), pin_owner(ctx.settings.pin_owner, ctx.config.entries),
                 ctx.config.fleet_name or ctx.config.fleet)
    return pin(ctx.git, ctx.meta, meta_board.board_path(ctx.config), args.unit, children=ctx.children(),
               given=args.child, gates=ctx.settings.gates, dry_run=args.dry_run), 0


def _check(ctx: Context, args: argparse.Namespace, io: Io) -> tuple[dict, int]:
    result, children, scan = meta_check.needs(ctx.git, ctx.config, inboxes=True, dry_run=args.dry_run)
    for path in result.created:
        print(f"Note: created {path}", file=io.err)
    for path in result.would_create:
        print(f"Note: would create {path}", file=io.err)
    checked = meta_check.roots(ctx.git, ctx.meta, children, scan) if (ctx.meta / ".git").exists() else []
    result.roots = [label for _, label in checked]
    collector = meta_check.check_report.Collector()
    meta_check.run_commands(collector, args.command, checked)
    for warning in result.warnings:
        collector.warning(warning)
    for finding in result.findings:
        collector.error(f"{finding['id']}: {finding['path']}: {finding['detail']}", check="meta")
    io.out.write(dump_yaml(result.document(ctx.meta, ctx.settings.worktree_layout)))
    status = collector.finish(io.out)
    return {}, EXIT_REFUSED if status else 0


COMMANDS = {"inventory": _inventory, "hygiene": _hygiene, "wt-add": _wt_add, "evidence": _evidence,
            "landing": _landing, "pin": _pin, "check": _check}


def main(argv: list[str], io: Io) -> int:
    """Parse the command line and run one subcommand; a usage error exits 1."""
    try:
        args = cli_tolerance.parse(build_parser(), argv)
    except SystemExit as stop:
        return EXIT_USAGE if stop.code == 2 else int(stop.code or 0)
    cli_tolerance.arguments_checked()
    try:
        document, status = COMMANDS[args.subcommand](_context(args, io), args, io)
    except cli_tolerance.ToolError as error:
        print(f"Error: {error}", file=io.err)
        return getattr(error, "exit_code", EXIT_ERROR) or EXIT_ERROR
    if document:
        io.out.write(dump_yaml(document))
    return status
