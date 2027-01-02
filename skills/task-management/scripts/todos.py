#!/usr/bin/env python3
"""Command-line entry point for managing a YAML todos file."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

# Run as a script, this directory is not on the import path, so add it for todos_lib.
if not __package__:
    sys.path.insert(0, str(Path(__file__).parent))

from todos_lib import cli_tolerance, text_search
from todos_lib.errors import TodosError
from todos_lib.advanced_commands import clean_todos, meta_command, move_todo
from todos_lib.basic_commands import add_todo, init_file, remove_todo
from todos_lib.cli_parser import setup_arg_parser
from todos_lib.io_ops import get_default_path
from todos_lib.list_show import list_todos, show_todo
from todos_lib.mutations import check_date, wanted_status
from todos_lib.ref_commands import config_command, refs_command
from todos_lib.ref_config import check_flags
from todos_lib.update_command import update_todo

# Commands that only set a status, mapped to the status they set.
_STATUS_SHORTCUTS = {"done": "done", "start": "in_progress"}


def check_arguments(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Report the argument errors the parser cannot express as usage errors keeping exit code 1."""
    if args.command == "move" and args.root == bool(args.parent):
        parser.error("Cannot specify both --parent and --root" if args.root else "Must specify --parent or --root", 1)
    if args.command in ("add", "update"):
        if args.blocked_reason and args.status and args.status != "blocked":
            parser.error(f"--blocked-reason sets status to blocked; it cannot be combined with --status {args.status}",
                         1)
        if args.description is not None and (
                getattr(args, "append_description", None) is not None
                or getattr(args, "prepend_description", None) is not None):
            parser.error("--append-description and --prepend-description cannot be combined with --description", 1)
        try:
            if args.due:
                args.due = check_date(args.due, "--due")
        except ValueError as e:
            parser.error(str(e), 1)
    if getattr(args, "at", None) is not None:
        _check_past_time(parser, args)
    if args.command in ("update", "meta") and args.created:
        cli_tolerance.normalise_timestamp(parser, args, "--created")
    if args.command == "config":
        check_flags(parser, args)


def _check_past_time(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """Normalise --at, and report an update that gives it no status change to date."""
    cli_tolerance.normalise_past_timestamp(parser, args, "--at", datetime.now(timezone.utc))
    if args.command == "update":
        if wanted_status(args) is None:
            parser.error("--at dates a status change; give it with --status or --blocked-reason", 1)
        if args.created is not None:
            parser.error("--at cannot be combined with --created", 1)


def _matcher(args: argparse.Namespace) -> text_search.Matcher | None:
    """Return the matcher the search switches ask for, or None; an invalid pattern is a TodosError."""
    try:
        return text_search.from_args(args)
    except text_search.PatternError as error:
        raise TodosError(str(error)) from error


def run_command(args: argparse.Namespace) -> int:
    """Run the parsed command on its todos file; each mutating command holds the file's lock from load to write."""
    path = args.file or get_default_path()
    if args.command in _STATUS_SHORTCUTS:
        status_args = argparse.Namespace(status=_STATUS_SHORTCUTS[args.command], at=args.at)
        return update_todo(path, args.task_id, status_args, args.dry_run)
    handlers = {
        "init": lambda: init_file(path, args.title),
        "list": lambda: list_todos(path, args.kind, status_filter=args.status, priority_filter=args.priority,
                                   tag_filter=args.tag, repo_filter=args.repo, ref_filter=args.ref,
                                   any_ref=args.any, search=_matcher(args), show_all=args.all),
        "show": lambda: show_todo(path, args.task_id),
        "add": lambda: add_todo(path, args, args.dry_run),
        "update": lambda: update_todo(path, args.task_id, args, args.dry_run),
        "remove": lambda: remove_todo(path, args.task_id, args.recursive, args.dry_run),
        "move": lambda: move_todo(path, args.task_id, args.parent, args.root, args.dry_run),
        "clean": lambda: clean_todos(path, args.dry_run),
        "meta": lambda: meta_command(path, args),
        "refs": lambda: refs_command(path, args.spec, args.all),
        "config": lambda: config_command(path, args),
    }
    return handlers[args.command]()


def main(argv: list[str] | None = None) -> int:
    """Parse argv, by default the command line, run the command, and return its exit code."""
    parser = setup_arg_parser()
    args = cli_tolerance.parse(parser, sys.argv[1:] if argv is None else argv)
    check_arguments(parser, args)
    cli_tolerance.arguments_checked()
    try:
        return run_command(args)
    except cli_tolerance.ToolError as error:
        return cli_tolerance.report_tool_error(parser, error)


if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(main, sys.argv[1:]))
