"""Command-line parser for the backend registry tool (R-FLEET-142)."""

from pathlib import Path

from . import cli_tolerance


INPUT_EXAMPLE = """list:
  type: "cloud"
"""


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the tolerant argument parser for fleet_backends.py."""
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE,
        prog="fleet_backends.py",
        checks_after_parse=True,
        description="Manage the host-wide backend registry for local and cloud backends.",
    )
    parser.add_argument("--registry", type=Path, help="Override path to backends.yaml")
    parser.add_argument("--fleet", help="Optional fleet name for registry override and event log")
    sub = parser.add_subparsers(dest="command", required=True)

    ls = sub.add_parser("list", help="List backend registry entries")
    ls.add_argument("--type", dest="backend_type", choices=("local", "cloud"), help="Filter by backend type")
    cli_tolerance.output.add_output_switches(ls)

    show = sub.add_parser("show", help="Show one backend entry with limits and notes")
    show.add_argument("name")

    add = sub.add_parser("add", help="Add a new backend entry")
    add.add_argument("name")
    add.add_argument("--type", dest="backend_type", required=True, choices=("local", "cloud"))
    add.add_argument("--lanes", type=int, required=True)
    add.add_argument("--ruling", help="Operator ruling citation <log-id>:<number>")
    add.add_argument("--status", default="available")
    add.add_argument("--notes")
    add.add_argument("--endpoint")
    add.add_argument("--model", action="append", dest="models")
    add.add_argument("--kind", action="append", dest="kinds", help="Agent kind a cloud entry serves; repeatable")

    setter = sub.add_parser("set", help="Change one setting on a backend entry")
    setter.add_argument("name")
    setter.add_argument("key")
    setter.add_argument("value", nargs="?")
    setter.add_argument("--model", action="append", dest="models")
    setter.add_argument("--kind", action="append", dest="kinds",
                        help="One load kind for `load`, or each agent kind for `kinds`")
    setter.add_argument("--path")
    setter.add_argument("--metric")
    setter.add_argument("--ruling")

    unset = sub.add_parser("unset", help="Clear an optional setting (notes or load)")
    unset.add_argument("name")
    unset.add_argument("key")
    unset.add_argument("--ruling")

    limit = sub.add_parser("limit", help="Set, remove, or move per-fleet lane limits")
    limit.add_argument("name")
    limit.add_argument("fleet_holder", nargs="?")
    limit.add_argument("lanes", nargs="?", type=int)
    limit.add_argument("--remove", action="store_true")
    limit.add_argument("--move", type=int)
    limit.add_argument("--from", dest="from_fleet")
    limit.add_argument("--to", dest="to_fleet")
    limit.add_argument("--ruling")

    remove = sub.add_parser("remove", help="Delete a backend entry not referenced by any agent")
    remove.add_argument("name")
    remove.add_argument("--ruling")

    sub.add_parser("validate", help="Validate the registry and cross-check all configured fleets")
    usage = sub.add_parser("usage", help="Show cross-fleet backend limits, working agents, spare threads, and work")
    usage.add_argument("--fleet", dest="usage_fleet", help="Show capacity for one fleet only")
    return parser
