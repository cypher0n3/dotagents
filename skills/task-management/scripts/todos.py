#!/usr/bin/env python3
"""Command-line entry point for managing a YAML todos file."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

# Run as a script, this directory is not on the import path, so add it for todos_lib.
if not __package__:
    sys.path.insert(0, str(Path(__file__).parent))

from todos_lib import cli_tolerance, file_repair, fleet_config, locked_file
from todos_lib.advanced_commands import clean_todos, meta_command, move_todo
from todos_lib.basic_commands import add_todo, init_file, remove_todo
from todos_lib.cli_parser import setup_arg_parser
from todos_lib.io_ops import get_default_path
from todos_lib.list_show import list_todos, show_todo
from todos_lib.mutations import check_date
from todos_lib.repair import KIND
from todos_lib.update_command import update_todo

# Commands that only set a status, mapped to the status they set.
_STATUS_SHORTCUTS = {"done": "done", "start": "in_progress"}
# Commands that only read; every other command holds the file's lock from load to write.
_READ_ONLY = ("list", "show")


def run_locked(path: Path, handler: Callable[[], int]) -> int:
    """Run handler while holding the todos file's lock, so concurrent writers never lose updates."""
    try:
        with locked_file.locked(path):
            return handler()
    except OSError as e:
        print(f"Error: cannot lock {path}: {e}", file=sys.stderr)
        return 1


def _normalise_created(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Replace --created with its canonical UTC form, reporting the change, or report a usage error (exit 1)."""
    moment = cli_tolerance.parse_timestamp(args.created)
    if moment is None:
        parser.error(f"argument --created: invalid timestamp {args.created!r}: use a timestamp such as "
                     "YYYY-MM-DDTHH:MM:SSZ", 1)
    value = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    if value != args.created:
        cli_tolerance.note_default(sys.stderr, "--created", value)
        args.created = value


def check_arguments(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Report the argument errors the parser cannot express as usage errors keeping exit code 1."""
    if args.command == "move" and args.root == bool(args.parent):
        parser.error("Cannot specify both --parent and --root" if args.root else "Must specify --parent or --root", 1)
    if args.command in ("add", "update"):
        if args.blocked_reason and args.status and args.status != "blocked":
            parser.error(f"--blocked-reason sets status to blocked; it cannot be combined with --status {args.status}",
                         1)
        try:
            if args.due:
                check_date(args.due, "--due")
        except ValueError as e:
            parser.error(str(e), 1)
    if args.command in ("update", "meta") and args.created:
        _normalise_created(parser, args)


def _is_read_only(args: argparse.Namespace) -> bool:
    """Return whether the command only displays tasks or metadata."""
    if args.command in _READ_ONLY:
        return True
    return args.command == "meta" and (args.show or (args.title is None and args.created is None))


def main(argv: list[str] | None = None) -> int:
    """Parse argv, by default the command line, run the command, and return its exit code."""
    parser = setup_arg_parser()
    args = cli_tolerance.parse(parser, sys.argv[1:] if argv is None else argv)
    check_arguments(parser, args)
    cli_tolerance.arguments_checked()
    try:
        path = args.file or get_default_path()
    except fleet_config.FleetConfigError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    command = args.command
    if command not in ("init", "update", *_STATUS_SHORTCUTS) and not _is_read_only(args) and path.is_file():
        try:
            file_repair.load_repaired(path, KIND, "todos", sys.stderr, bool(getattr(args, "dry_run", False)))
        except file_repair.RepairError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

    if command in _STATUS_SHORTCUTS:
        status_args = argparse.Namespace(status=_STATUS_SHORTCUTS[command])
        return run_locked(path, lambda: update_todo(path, args.task_id, status_args, args.dry_run))
    handlers = {
        "init": lambda: init_file(path, args.title),
        "list": lambda: list_todos(path, args.kind, status_filter=args.status, priority_filter=args.priority,
                                   tag_filter=args.tag, repo_filter=args.repo),
        "show": lambda: show_todo(path, args.task_id),
        "add": lambda: add_todo(path, args, args.dry_run),
        "update": lambda: update_todo(path, args.task_id, args, args.dry_run),
        "remove": lambda: remove_todo(path, args.task_id, args.recursive, args.dry_run),
        "move": lambda: move_todo(path, args.task_id, args.parent, args.root, args.dry_run),
        "clean": lambda: clean_todos(path, args.dry_run),
        "meta": lambda: meta_command(path, args),
    }
    if _is_read_only(args):
        return handlers[command]()
    return run_locked(path, handlers[command])


if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(main, sys.argv[1:]))
