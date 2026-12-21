"""CLI argument parser for herdr_send.py."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import cli_tolerance
from .backoff import DEFAULT_PROMPT_WAIT
from .checks import load_profiles

TolerantParser = cli_tolerance.TolerantParser


INPUT_EXAMPLE = """prompt:
  target: "coder"
  text: "Review the build"
  from: "lead"
  external-caller: true
"""


def _free_text(value: str) -> str:
    """Read an escaped line break in --text as a line break."""
    return cli_tolerance.read_escaped_breaks("--text", value, sys.stderr)


def setup_arg_parser() -> TolerantParser:
    """Set up argument parser with all subcommands."""
    parser = TolerantParser(
        input_example=INPUT_EXAMPLE,
        checks_after_parse=True,
        description="Fail-closed safe-send gate for herdr agent messaging",
        epilog="Run 'herdr_send.py COMMAND --help' for detailed command usage.",
    )
    sub: argparse._SubParsersAction[argparse.ArgumentParser] = parser.add_subparsers(
        dest="command", required=True, help="Command to execute"
    )

    _command(sub, "check", "Run every check and send nothing", target=True, text=False)
    _command(
        sub, "prompt", "Save the message, then send it via herdr agent prompt (pane run with --tui) once the "
        "input box is empty; older saved messages for the target go first", target=True, text=True,
    )
    run = _command(sub, "run", "Send to a shell pane via herdr pane run", target=False, text=True)
    run.add_argument("pane", help="Target pane ID")

    deliver = sub.add_parser(
        "deliver", help="Background deliverer for one pane; prompt starts it, so do not run it by hand",
        description="Deliver a pane's saved messages with every check until none wait; one runs per pane")
    deliver.add_argument("pane", help="Target pane ID")
    deliver.add_argument("--interval", type=float, default=2.0, help="First retry delay (default: 2)")
    _output_flag(deliver)

    _pending(sub)
    return parser


def _output_flag(cmd: argparse.ArgumentParser) -> None:
    cmd.add_argument("--yaml", action="store_true", help="Print the report as YAML instead of one JSON line")


def _pending(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Add the pending command group for saved messages."""
    group = sub.add_parser("pending", help="List or drop saved messages", description="List or drop saved messages")
    actions = group.add_subparsers(dest="pending_command", required=True, help="Pending action")

    names = {"--sender": "--from", "--name": "--from"}
    listing = actions.add_parser("list", synonyms=names, help="List waiting, sent, and dead messages",
                                 description="List waiting (queued), recently sent, and dead messages; expired "
                                 "ones move to dead first")
    listing.add_argument("target", nargs="?", help="Agent name or pane ID (default: every target)")
    listing.add_argument("--target", dest="target_flag", help="Same as TARGET")
    _from_name_filter(listing)
    _output_flag(listing)
    cli_tolerance.output.add_output_switches(listing)

    drop = actions.add_parser("drop", synonyms=names, help="Drop waiting messages so they are never sent",
                              description="Drop waiting messages so they are never sent")
    drop.add_argument("message_ids", nargs="*", help="Message IDs to drop")
    drop.add_argument("--target", help="Agent name or pane ID")
    drop.add_argument("--all", action="store_true", help="Drop every waiting message for --target")
    _from_name_filter(drop)
    _output_flag(drop)


def _from_name_filter(cmd: argparse.ArgumentParser) -> None:
    cmd.add_argument("--from", dest="from_name", help="Only messages saved with this sender name (drop needs --target)")


def _synonyms(name: str, target: bool, text: bool) -> dict[str, str]:
    """Return the command's synonym table from docs/specs/cli-tolerance.md, herdr_send.py section."""
    synonyms = {"--profile": "--tui"}
    if text:
        synonyms.update({"--message": "--text", "--msg": "--text", "--text-file": "--file"})
    if target:
        synonyms.update({"--timeout": "--wait", "--kind": "--expect-kind"})
    if name == "prompt":
        synonyms.update({"--sender": "--from", "--name": "--from"})
    return synonyms


def _command(
    sub: argparse._SubParsersAction[argparse.ArgumentParser],
    name: str,
    help_text: str,
    target: bool,
    text: bool,
) -> argparse.ArgumentParser:
    """Add a subcommand with shared options."""
    cmd = sub.add_parser(name, help=help_text, description=help_text, synonyms=_synonyms(name, target, text))

    tui_choices = list(load_profiles().keys())

    if target:
        cmd.add_argument("target", help="Target agent name or pane ID")
        cmd.add_argument("--expect-kind", help="Require specific agent kind")

    cmd.add_argument("--tui", choices=tui_choices, help="Override TUI profile")

    if target:
        cmd.add_argument(
            "--disable-working",
            action="store_true",
            help="Rare opt-in: refuse a working target (exit 12). Not for routine use; by default a working "
                 "target is sent to and the agent queues or steers the message itself",
        )

    if text:
        group = cmd.add_mutually_exclusive_group(required=True)
        group.add_argument("--text", type=_free_text, help="Message text; \\n is read as a line break")
        group.add_argument("--file", type=Path, help="Read message from file")
        group.add_argument("-", dest="stdin", action="store_true", help="Read from stdin")

    if name == "prompt":
        cmd.add_argument("--from", dest="from_name", help="Sender name for header")
        cmd.add_argument(
            "--reply",
            action=argparse.BooleanOptionalAction,
            help="Whether to expect a reply (default: no)",
        )
        cmd.add_argument(
            "--no-header",
            action="store_true",
            help="Suppress header (for slash commands that must be first)",
        )
        cmd.add_argument(
            "--external-caller",
            action="store_true",
            help="Run outside any herdr pane (skips the HERDR_ENV check); needs --from",
        )
        cmd.add_argument(
            "--no-handoff",
            action="store_true",
            help="Keep a message still refused after --wait saved without starting the background deliverer "
                 "(result timeout or refused, as before); for a caller that drops stale messages itself",
        )
        cmd.add_argument(
            "--again",
            action="store_true",
            help="Send even when the same text and sender were delivered within 60 seconds",
        )
        cmd.add_argument(
            "--raw-fallback",
            action="store_true",
            help="Tier 3: when the checks refuse only for a profile or detection reason (no_profile, "
            "unrecognized_chrome, target_missing for a pane ID), send via pane run after the raw checks; "
            "use only after tiers 1 and 2 refused",
        )

    if target:
        default = f"{DEFAULT_PROMPT_WAIT:g} for prompt, 0 for check" if name == "prompt" else "0"
        cmd.add_argument(
            "--wait", type=float,
            help=f"Seconds to keep retrying while the target refuses; 0 is one attempt (default: {default}). "
                 "A prompt still refused then is queued for the pane's background deliverer",
        )
        cmd.add_argument(
            "--interval", type=float, default=2.0,
            help="First retry delay; each later delay doubles, up to 30 s, with +/-20%% jitter (default: 2)",
        )

    cmd.add_argument("--dry-run", action="store_true", help="Run the checks and show what would be sent; "
                     "never sends or saves")
    _output_flag(cmd)

    return cmd
