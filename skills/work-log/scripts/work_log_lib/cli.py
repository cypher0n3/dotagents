"""Argument parsing and dispatch for work_log.py (spec: docs/specs/work-log.md, Commands)."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from . import cli_tolerance, text_search
from .commands import HANDLERS, Run
from .entries import APPEND_KINDS, KINDS
from .location import Context
from .zones import load_codes

TolerantParser = cli_tolerance.TolerantParser

# The synonym tables of docs/specs/cli-tolerance.md, work_log.py section.
_KIND_SYNONYMS = {"--type": "--kind"}
_FILTER_SYNONYMS = {"--query": "--search", "--since": "--from", "--until": "--to", "--day": "--date"}

INPUT_EXAMPLE = """add:
  title: "Fixed the flaky build test"
  kind: "done"
  body: "The test waited on a fixed sleep; it now polls."
  task: "T12"
"""

HISTORY_HELP = ("Add an entry to the file of a past day, marked historical: true with recorded_at, the UTC time "
                "it was written. Use add-history only to backfill history from older records, never in place "
                "of add.")


def _free_text(switch: str) -> Callable[[str], str]:
    """Return the type of a free-text switch, which reads an escaped line break as a line break."""
    return lambda value: cli_tolerance.read_escaped_breaks(switch, value, sys.stderr)


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise ValueError(value)
    return number


def build_parser() -> TolerantParser:
    """Return the parser for every work-log command."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", type=Path, help="Work log root folder (default: see SKILL.md)")
    common.add_argument("--config", help="Fleet configuration file (default: $AGENT_FLEET_CONFIG, else discovered)")
    common.add_argument("--fleet", action="store_true", help="Fail instead of using the per-user root outside a fleet")
    parser = TolerantParser(input_example=INPUT_EXAMPLE, prog="work_log.py",
                            description="Keep an append-only work log, one YAML file per day.",
                            synonyms={"--dir": "--root"}, checks_after_parse=True)
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", parents=[common], help="Add an entry to today's file", synonyms=_KIND_SYNONYMS)
    _add_entry_switches(add, "today's file")

    history = sub.add_parser("add-history", parents=[common], help="Backfill a marked historical entry to a past day",
                             description=HISTORY_HELP, synonyms=_KIND_SYNONYMS)
    history.add_argument("date", help="The day it happened: YYYY-MM-DD, today, or yesterday; not after today; "
                         "a @code suffix is dropped")
    history.add_argument("--time", metavar="HH:MM", help="When on that day it happened, 24-hour in the root's "
                         "zone; H:MM and HHMM are read as HH:MM (default: 00:00)")
    _add_entry_switches(history, "that day's file")

    adding = sub.add_parser("append", parents=[common], help="Add a timestamped item to an entry",
                            synonyms={**_KIND_SYNONYMS, "--message": "--text", "--note": "--text"})
    adding.add_argument("citation", help="A number in today's file, <date>:<number>, or <date>@<code>:<number>")
    adding.add_argument("--text", required=True, type=_free_text("--text"))
    adding.add_argument("--kind", choices=APPEND_KINDS)
    adding.add_argument("--agent", help="Who appends (default: the agent whose home holds the working directory, "
                        "else the entry's agent)")

    listing = sub.add_parser("list", parents=[common], help="List entry summaries", synonyms=_FILTER_SYNONYMS)
    _add_filters(listing)
    cli_tolerance.output.add_output_switches(listing)

    show = sub.add_parser("show", parents=[common], help="Show one entry with its appends",
                          synonyms={"--day": "--date"})
    show.add_argument("citation", help="A number, <date>:<number>, or <date>@<code>:<number>")
    show.add_argument("--date", help="The day a bare number is in (default: today)")

    exporting = sub.add_parser("export", parents=[common], help="Print entries as a Markdown section",
                               synonyms=_FILTER_SYNONYMS)
    exporting.add_argument("--format", choices=["markdown"], default="markdown")
    _add_filters(exporting)

    delete = sub.add_parser("delete", parents=[common], help="Delete entries or a day's file; needs --force",
                            synonyms={"--day": "--date"})
    delete.add_argument("citations", nargs="*", help="Entries to delete")
    delete.add_argument("--log", action="store_true", help="Delete one day's whole file")
    delete.add_argument("--date", help="The day for --log or for bare numbers (default: today)")
    delete.add_argument("--force", action="store_true", help="Required: a delete is permanent")

    zone = sub.add_parser("timezone", parents=[common], help="Print the root's time zone, or change it with --force")
    zone.add_argument("name", nargs="?", help="An IANA time zone name such as America/New_York")
    zone.add_argument("--force", action="store_true", help="Required to change an existing root's zone")
    return parser


def _add_entry_switches(parser: TolerantParser, file: str) -> None:
    """Add the entry switches add and add-history share; file names the day file --key looks in."""
    parser.add_argument("title", type=_free_text("TITLE"), help="One line saying what happened")
    parser.add_argument("--kind", required=True, choices=KINDS)
    parser.add_argument("--body", type=_free_text("--body"), help="The detail and the evidence for it")
    parser.add_argument("--task", help="A task-management task ID")
    parser.add_argument("--repo", action="append", default=[], help="A repository name; repeat for each")
    parser.add_argument("--ref", action="append", default=[], help="A commit, task, or card it cites; repeat for each")
    parser.add_argument("--key", help=f"Idempotency key: an entry in {file} with this key is reported, not added")
    parser.add_argument("--agent", help="Who writes it (default: the agent whose home holds the working directory)")


def _add_filters(parser: TolerantParser) -> None:
    """Add the day and filter switches list and export share."""
    parser.add_argument("--date", help="One day: YYYY-MM-DD, today, or yesterday (default: today)")
    parser.add_argument("--from", dest="first", metavar="DATE",
                        help="First day of a range, inclusive (default with --to: that day)")
    parser.add_argument("--to", dest="last", metavar="DATE",
                        help="Last day of a range, inclusive (default: today); alone, reads that day")
    parser.add_argument("--agent")
    parser.add_argument("--task")
    parser.add_argument("--repo")
    parser.add_argument("--kind", choices=KINDS, help="The entry's kind")
    parser.add_argument("--append-kind", choices=APPEND_KINDS, help="Entries with an append of this kind")
    text_search.add_arguments(parser, help_text="Regular expression found in the title, body, and appends; ignores "
                                                "case unless it has a capital letter")
    parser.add_argument("--limit", type=_positive, metavar="N", help="Only the newest N")


def _hold(notes: list[Callable[[], object]], fix: Callable[..., object], *words: str) -> None:
    """Hold the Note that fix(stream, *words) prints until the command has succeeded."""
    notes.append(partial(fix, sys.stderr, *words))


def _fold_day_switches(args: argparse.Namespace, notes: list[Callable[[], object]]) -> None:
    """Read --date, --from, and --to as one day or one range, holding a Note for each fix."""
    note = partial(_hold, notes)
    if args.date is not None and args.first is not None and args.last is not None:
        note(cli_tolerance.note_fix, f"ignored --date {args.date}, since --from and --to give the range")
    elif args.date is not None and args.first is not None:
        args.last = args.date
        note(cli_tolerance.note_default, "--to", args.date)
    elif args.date is not None and args.last is not None:
        args.first = args.date
        note(cli_tolerance.note_default, "--from", args.date)
    elif args.last is not None and args.first is None:
        args.first = args.last
        note(cli_tolerance.note_default, "--from", args.last)
    if args.first is not None:
        args.date = None


def _check_arguments(parser: TolerantParser, args: argparse.Namespace, notes: list[Callable[[], object]]) -> None:
    """Report the argument errors the parser cannot express, keeping their exit code 1."""
    if args.command in ("list", "export"):
        _fold_day_switches(args, notes)
    if args.command == "delete":
        if args.log and args.citations:
            parser.error("give entries to delete, or --log for the whole file, not both", 1)
        if not args.log and not args.citations:
            parser.error("the following arguments are required: citations", 1)


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    """Run one command and return its exit code."""
    parser = build_parser()
    args = cli_tolerance.parse(parser, argv)
    notes: list[Callable[[], object]] = []
    _check_arguments(parser, args, notes)
    cli_tolerance.arguments_checked()
    context = Context(os.environ, Path.cwd(), strict=args.fleet or bool(os.environ.get("WORK_LOG_FLEET")),
                      config_file=args.config)
    try:
        run = Run(args, context, now or datetime.now(timezone.utc), load_codes(), context.root(args.root),
                  list(parser.vector), notes)
        code = HANDLERS[args.command](run)
        if not code:
            run.print_notes()
        return code
    except cli_tolerance.ToolError as error:
        return cli_tolerance.report_tool_error(parser, error)
