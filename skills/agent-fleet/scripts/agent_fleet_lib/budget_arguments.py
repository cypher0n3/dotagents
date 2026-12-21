"""Record command arguments and examples (Fleet Budget: Writing Records)."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping

from . import cli_tolerance
from .budget_record_rules import KINDS
from .names import FLEET_SYNONYMS

EXAMPLES = """Worked examples (the operator runs outside herdr):
  fleet-budget add target pro 100.5 --due start+95h --source 'use the window'
  fleet-budget add day-target pro 83 --day 2026-12-13 --source '83 that day'
  fleet-budget add cap cash 25 --source 'spend at most 25'
  fleet-budget add cap extra 30 --warn 25 --stop-scope all --until reset:pro --source '30 until the reset'
  fleet-budget add ceiling pro 90 --source 'no need to reach it'
  fleet-budget add grant pro 5 --until 2h --quartermaster-call
  fleet-budget add hold pro --until 1h --quartermaster-call
  fleet-budget add cost-hint pro 2 --model small --effort low --quartermaster-call
  fleet-budget end pro target
  fleet-budget end pro-grant-20261212T120000Z
  fleet-budget list --all
  fleet-budget check-in
  fleet-budget window pro
  fleet-budget hints pro
"""


def build_parser(handlers: Mapping[str, Callable[..., int]]) -> cli_tolerance.TolerantParser:
    """Return an extensible command tree; later budget units register further subcommands here."""
    parser = cli_tolerance.TolerantParser(
        prog="fleet-budget", description="Record and read shared pool budgets.",
        synonyms=FLEET_SYNONYMS, epilog=EXAMPLES, checks_after_parse=True,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        input_example='watch:\n  fleet: "example"\n  dry-run: true\n')
    parser.add_argument("--fleet", help="Quartermaster fleet (default: $FLEET_MONITOR_FLEET)")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="Append a budget record", epilog=EXAMPLES,
                              formatter_class=argparse.RawDescriptionHelpFormatter)
    add.add_argument("kind", choices=KINDS)
    add.add_argument("pool")
    add.add_argument("value", nargs="?")
    source = add.add_mutually_exclusive_group()
    source.add_argument("--source", help="Operator's words, verbatim")
    source.add_argument("--quartermaster-call", action="store_true", help="A bounded quartermaster decision")
    for switch in ("source-date", "until", "due", "day", "scope-fleet", "agent", "effort"):
        add.add_argument(f"--{switch}")
    add.add_argument("--model", action="append", help="Model name (repeatable)")
    add.add_argument("--warn", help="On a cap of an amount pool: also record a warn at this amount")
    add.add_argument("--stop-scope", choices=["all"], help="On a cap: quiet every seat, coordinators included")
    end = commands.add_parser("end", help="End ID or exactly one POOL KIND", epilog=EXAMPLES,
                              formatter_class=argparse.RawDescriptionHelpFormatter)
    end.add_argument("id", metavar="ID_OR_POOL")
    end.add_argument("kind", nargs="?", choices=KINDS)
    listing = commands.add_parser("list", help="Print active records", epilog=EXAMPLES,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    listing.add_argument("--all", action="store_true", help="Include ended, expired, and superseded records")
    for name in ("check-in", "window", "hints"):
        command = commands.add_parser(name, help=f"Print budget {name}", epilog=EXAMPLES,
                                      formatter_class=argparse.RawDescriptionHelpFormatter)
        if name != "check-in":
            command.add_argument("pool")
    watch = commands.add_parser("watch", help="Run one budget watch tick or preview its alerts")
    watch.add_argument("--dry-run", action="store_true", help="Show alerts without sending or changing watch state")
    for name, command in parser.subcommands().items():
        command.set_defaults(handler=handlers[name])
    return parser
