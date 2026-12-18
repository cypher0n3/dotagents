"""The todos.py argument parser: every command and its flags."""

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from . import cli_tolerance
from .models import ASSIGNEE_KINDS, FILE_OPS, PRIORITIES, STATUSES

# (flag, help label, singular alias or None) for each list field.
_LIST_FIELDS = (
    ("depends-on", "dependency task IDs", None),
    ("tags", "tags", "tag"),
    ("repos", "repository names", "repo"),
    ("acceptance-criteria", "acceptance criteria", None),
)
_FILE_SPEC = f"'PATH:OP', OP one of {'/'.join(FILE_OPS)}"
# The command synonym table of docs/specs/cli-tolerance.md, todos.py section.
_STATE = {"--state": "--status"}


INPUT_EXAMPLE = """- add:
    title: "Fix the build"
    priority: "high"
- add:
    title: "Update the README"
"""


def _free_text(switch: str) -> Callable[[str], str]:
    """Return the type of a free-text switch, which reads an escaped line break as a line break."""
    return lambda value: cli_tolerance.read_escaped_breaks(switch, value, sys.stderr)


def setup_arg_parser() -> cli_tolerance.TolerantParser:
    """Return the parser for every todos.py command."""
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE,
        synonyms={"--path": "--file"},
        checks_after_parse=True,
        description="YAML todos management CLI",
        epilog="Run 'todos.py COMMAND --help' for detailed command usage.",
    )
    sub = parser.add_subparsers(dest="command", required=True, help="Command to execute")

    init = _command(sub, "init", "Create a new todos file", dry_run=False)
    init.add_argument("--title", help="Meta title")

    lst = _command(sub, "list", "List tasks (open tasks unless --status is given)", dry_run=False,
                   synonyms=_STATE)
    lst.add_argument("kind", nargs="?", default="all", choices=["all", "human", "agent", "unassigned"],
                     help="Filter by assignee kind")
    lst.add_argument("--status", choices=STATUSES, help="Filter by status, including done or cancelled")
    lst.add_argument("--priority", choices=PRIORITIES, help="Filter by priority")
    lst.add_argument("--tag", help="Filter by tag, e.g. pool for evergreen pool tasks")
    lst.add_argument("--repo", help="Filter by a repository the task touches")

    _command(sub, "show", "Show a task with all fields and subtasks", task_id=True, dry_run=False)

    add = _command(sub, "add", "Add a new task", synonyms=_STATE)
    add.add_argument("title", type=_free_text("TITLE"), help="Task title")
    add.add_argument("--id", help="Custom task ID (generated from the title if omitted)")
    add.add_argument("--parent", help="Parent task ID (creates a subtask)")
    _add_field_args(add, update=False)

    upd = _command(sub, "update", "Update a task's fields", task_id=True, synonyms=_STATE)
    upd.add_argument("--new-id", help="Rename the task ID (rewrites depends_on references)")
    upd.add_argument("--title", type=_free_text("--title"), help="New task title")
    upd.add_argument("--created", help="Created timestamp, ISO 8601 with time zone (empty string to clear)")
    _add_field_args(upd, update=True)

    _command(sub, "done", "Mark a task done and stamp its completion time", task_id=True)
    _command(sub, "start", "Mark a task in_progress", task_id=True)

    rem = _command(sub, "remove", "Remove a task", task_id=True)
    rem.add_argument("--recursive", action="store_true", help="Also remove its subtasks")

    mov = _command(sub, "move", "Move a task to a new parent or to root", task_id=True)
    mov.add_argument("--parent", help="New parent task ID")
    mov.add_argument("--root", action="store_true", help="Move the task to root level")

    _command(sub, "clean", "Remove completed tasks and prune dependencies")

    meta = _command(sub, "meta", "Show or update the meta section", dry_run=False)
    meta.add_argument("--show", action="store_true", help="Show the meta section")
    meta.add_argument("--title", type=_free_text("--title"), help="Set meta title (empty string to clear)")
    meta.add_argument("--created", help="Set meta created timestamp (empty string to clear)")
    return parser


def _command(
    sub: argparse._SubParsersAction, name: str, help_text: str,  # type: ignore
    task_id: bool = False, dry_run: bool = True, *, synonyms: dict[str, str] | None = None,
) -> argparse.ArgumentParser:
    """Add a subcommand with the options every command shares."""
    cmd = sub.add_parser(name, help=help_text, description=help_text, synonyms=synonyms)
    if task_id:
        cmd.add_argument("task_id", help="Task ID")
    cmd.add_argument("--file", type=Path, help="Path to the todos YAML file (default: $TODOS_FILE or todos.yaml)")
    if dry_run:
        cmd.add_argument("--dry-run", action="store_true", help="Show what would change without writing")
    return cmd


def _add_field_args(cmd: argparse.ArgumentParser, update: bool) -> None:
    """Add the task field flags shared by add and update.

    Both commands store list values under add_<field>, so they share one mutation path.
    """
    clear = " (empty string to clear)" if update else ""
    cmd.add_argument("--status", choices=STATUSES, help="Task status")
    cmd.add_argument("--priority", choices=PRIORITIES, help="Task priority")
    cmd.add_argument("--description", type=_free_text("--description"), help=f"Task description{clear}")
    cmd.add_argument("--blocked-reason", type=_free_text("--blocked-reason"),
                     help=f"Reason the task is blocked; sets status to blocked{clear}")
    cmd.add_argument("--due", help=f"Due date, YYYY-MM-DD{clear}")
    cmd.add_argument("--assignee", help="Fleet agent or lane name")
    cmd.add_argument("--assignee-kind", choices=ASSIGNEE_KINDS,
                     help="Assignee kind" + ("; omit to edit the current assignee" if update else ""))
    cmd.add_argument("--assignee-name", help=f"Human assignee name{clear}")
    cmd.add_argument("--agent-type", help="Agent type (required for an agent assignee)")
    cmd.add_argument("--requires-human-review", action=argparse.BooleanOptionalAction,
                     help="Whether an agent task requires human review")
    cmd.add_argument("--lands-together", action=argparse.BooleanOptionalAction,
                     help="Whether a multi-repo task's changes land together under one gate")

    for flag, label, alias in _LIST_FIELDS:
        dest = "add_" + flag.replace("-", "_")
        if update:
            cmd.add_argument(*_names("add", flag, alias), dest=dest, nargs="+", help=f"Add {label}")
            cmd.add_argument(*_names("remove", flag, alias), dest="remove_" + flag.replace("-", "_"),
                             nargs="+", help=f"Remove {label}")
            cmd.add_argument(f"--clear-{flag}", action="store_true", help=f"Clear all {label}")
        else:
            cmd.add_argument(*_names("", flag, alias), dest=dest, nargs="+", help=f"List of {label}")

    if update:
        cmd.add_argument("--clear-priority", action="store_true", help="Remove the priority")
        cmd.add_argument("--clear-assignee", action="store_true", help="Remove the assignee")
        cmd.add_argument("--add-file", nargs="+", help=f"Add file entries, each {_FILE_SPEC}")
        cmd.add_argument("--remove-file", nargs="+", help="Remove file entries by path")
        cmd.add_argument("--clear-files", action="store_true", help="Remove all file entries")
    else:
        cmd.add_argument("--files", dest="add_file", nargs="+", help=f"File entries, each {_FILE_SPEC}")
    cmd.add_argument("--file-op", action="append", metavar="PATH=OP", help="Change a file entry's op")
    cmd.add_argument("--file-reason", action="append", metavar="PATH=TEXT",
                     help="Set a file entry's reason (empty TEXT clears)")
    cmd.add_argument("--file-renamed-to", action="append", metavar="PATH=NEW",
                     help="Set a file entry's renamed_to path (empty NEW clears)")


def _names(verb: str, flag: str, alias: str | None) -> list[str]:
    """Return the option strings for a list-field flag, e.g. --add-tags and --add-tag."""
    prefix = f"--{verb}-" if verb else "--"
    return [prefix + flag] + ([prefix + alias] if alias else [])
