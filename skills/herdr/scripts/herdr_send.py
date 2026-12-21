#!/usr/bin/env python3
"""Fail-closed safe-send gate for herdr agent messaging."""

from __future__ import annotations

import os
import sys
from argparse import Namespace

from herdr_lib import cli_tolerance, pending
from herdr_lib.cli_parser import setup_arg_parser
from herdr_lib.commands import (
    error_report,
    pending_list_yaml,
    run_check,
    run_pending_drop,
    run_pending_list,
    run_prompt,
    run_run,
)
from herdr_lib.deliverer import run_deliver
from herdr_lib.errors import SendError
from herdr_lib.report import render
from herdr_lib.runner import HerdrRunner

# Names only an external caller may claim, so a pane agent cannot pose as the fleet-monitor daemon.
EXTERNAL_NAMES = {"fleet-monitor"}
# Name prefix no sender may claim, so no agent message can pose as the operator.
OPERATOR_PREFIX = "operator"

HANDLERS = {
    "check": run_check,
    "prompt": run_prompt,
    "run": run_run,
    "deliver": run_deliver,
    "pending list": run_pending_list,
    "pending drop": run_pending_drop,
}


def summary_line(report: dict) -> str:
    """One human-readable line for stderr when a command did not succeed."""
    refusal = report.get("last_refusal") or {}
    detail = (refusal.get("detail") or "").splitlines()
    where = (report.get("target") or {}).get("pane_id") or report.get("pane_id") or ""
    parts = [f"Error: {report.get('result')}"]
    if where:
        parts.append(f"on {where}")
    if refusal:
        parts.append(f"({refusal.get('reason')}): {detail[0] if detail else ''}")
    if report.get("kept"):
        parts.append(f"; message {report['message_id']} kept")
    return " ".join(parts)


def reserved_name_error(name: str | None, external: bool) -> str | None:
    """Refuse a reserved --from, compared case-insensitively: operator* always, fleet-monitor from a pane."""
    folded = (name or "").split("@", 1)[0].casefold()
    if folded.startswith(OPERATOR_PREFIX):
        return f"--from {name} is reserved: no sender may claim the operator name"
    if folded in EXTERNAL_NAMES and not external:
        return f"--from {name} is reserved for --external-caller"
    return None


def validate_args(args: Namespace) -> str | None:
    """Return a usage error the parser cannot express, or None."""
    external = getattr(args, "external_caller", False)
    if external and not args.from_name:
        return "--external-caller needs --from"
    if external and (os.environ.get("HERDR_ENV") == "1" or os.environ.get("HERDR_PANE_ID")):
        return "--external-caller is refused inside a herdr pane (HERDR_ENV=1 or HERDR_PANE_ID set)"
    name_error = reserved_name_error(args.from_name, external) if args.command == "prompt" else None
    if name_error:
        return name_error
    target_flag = getattr(args, "target_flag", None)
    if args.command == "pending" and args.target and target_flag and args.target != target_flag:
        return "give the target once, as TARGET or --target"
    return None


# The message switches the shared helper reads standard input for (docs/specs/cli-tolerance.md, Command Input).
MESSAGE = cli_tolerance.MessageSwitches(text="--text", stdin="-", others=("--file",))


def main(argv: list[str] | None = None) -> int:
    """Parse argv, by default the command line, run the command, print its report, and return its exit code."""
    parser = setup_arg_parser()
    args = cli_tolerance.parse(parser, sys.argv[1:] if argv is None else argv)
    usage_error = validate_args(args)
    if usage_error:
        parser.error(usage_error)
    cli_tolerance.arguments_checked()
    command = f"pending {args.pending_command}" if args.command == "pending" else args.command

    if not getattr(args, "dry_run", False):
        pending.drop_role_records(pending.state_root(), sys.stderr)
    try:
        report, code = HANDLERS[command](args, HerdrRunner())
    except SendError as e:
        report, code = error_report(command, e)

    if command == "pending list" and args.yaml and not code:
        cli_tolerance.output.emit(pending_list_yaml(report, args.all), sys.stdout, sys.stderr, "herdr_send.py",
                                  os.environ)
    else:
        print(render(report, args.yaml))
    if code:
        print(summary_line(report), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(cli_tolerance.run_with_input(main, sys.argv[1:], message=MESSAGE))
