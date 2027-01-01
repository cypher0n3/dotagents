"""fleet_notify.py note: write a note card for the operator, then show it through the fleet notifier.

Spec: Desktop Notifications, Agent Notes (R-FLEET-162 through R-FLEET-171); the command line follows the tolerant CLI
and takes its input only through the shared helper (docs/specs/cli-tolerance.md, fleet_notify.py).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from . import (captain_spaces, cli_tolerance, eventlog, note_send, note_sender, notes, notify, quartermaster_role,
               sender, yaml_lite)
from .degraded import DegradedStates
from .errors import EXIT_ERROR, FleetError
from .herdr import Herdr, HerdrUnavailable, Runner, caller_pane, seats
from .names import FLEET_SYNONYMS, default_fleet, require_fleet
from .paths import DECISION_LOG, agents_root, config_dir, resolve_tool, state_dir
from .policy import PolicyStore

NOT_SHOWN = 4
# The message switches the shared helper reads standard input for (docs/specs/cli-tolerance.md, Command Input).
MESSAGE = cli_tolerance.MessageSwitches(text="--body", stdin="-")


@dataclass
class Io:
    """Process edges, injected for tests."""

    env: Mapping[str, str]
    home: Path
    now: Callable[[], float]
    out: TextIO
    err: TextIO
    herdr_run: Runner
    proc: sender.ProcRunner
    notify_host: notify.Host | None = None


INPUT_EXAMPLE = """note:
  fleet: "alpha"
  level: "urgent"
  title: "Build blocked"
  body: "The build failed; please check the log."
"""


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the fleet_notify.py parser."""
    parser = cli_tolerance.TolerantParser(
        input_example=INPUT_EXAMPLE, prog="fleet_notify.py", synonyms=FLEET_SYNONYMS, checks_after_parse=True,
                                          description="Send the operator a desktop note through the fleet notifier.")
    commands = parser.add_subparsers(dest="command", required=True)
    note = commands.add_parser("note", help="Write a note card in the fleet decision log, then notify the operator")
    note.add_argument("--fleet", help="Fleet name (default: $FLEET_MONITOR_FLEET)")
    note.add_argument("--level", required=True, choices=notes.LEVELS,
                      help="urgent stays on screen and is sent in quiet hours; fyi closes on its own")
    note.add_argument("--title", required=True, help="What happened, at most notify.notes.title_max characters")
    body = note.add_mutually_exclusive_group(required=True)
    body.add_argument("--body", help="What is wrong and what you need from the operator; \\n is read as a line break")
    body.add_argument("-", dest="body_stdin", action="store_true", help="Read the body from standard input")
    note.add_argument("--link", default="", help="A local path, sent as a file:// URL, or an https:// URL")
    return parser


def main(argv: list[str], io: Io) -> int:
    """Write the note's card, then show it; exit 0 when shown, 4 when not, 1 when refused, 2 on a usage error."""
    parser = build_parser()
    args = cli_tolerance.parse(parser, argv)
    default_fleet(parser, args, io.env, io.err, EXIT_ERROR)
    cli_tolerance.arguments_checked()
    body = cli_tolerance.stdin_message() if args.body_stdin else \
        cli_tolerance.read_escaped_breaks("--body", args.body, io.err)
    try:
        fleet = require_fleet(args.fleet, io.env)
        policy = PolicyStore(config_dir(io.env, io.home, fleet)).load_valid()
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR
    try:
        content = notes.content(args.title, body, args.link, notes.settings(policy))
    except notes.NoteError as error:
        parser.error(str(error), EXIT_ERROR)
    try:
        return _send(io, fleet, policy, args.level, content)
    except FleetError as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR


def _send(io: Io, fleet: str, policy: dict, level: str, content: notes.Content) -> int:
    """Identify the sender, write the card, then show the note and print the result."""
    now = io.now()
    decisions = sender.DecisionLog(resolve_tool(agents_root(io.env, io.home), *DECISION_LOG), io.proc, io.env)
    who = _sender(io, policy, decisions)
    if not notes.sender_slug(who.name):
        raise FleetError(f"the sender name {who.name!r} has no letter, digit, '.', '_', or '-' to key its note by")
    config_dir(io.env, io.home, fleet, adopt=True)
    key = notes.note_key(fleet, who.name, now)
    _write_card(decisions, who, key, notes.card_context(content.body, level, content.link, who.captain_line),
                content.title)
    note = notes.Recorded(key, now, level, who.name, content.title, content.body, content.link, who.captain_line, "")
    outcome = note_send.deliver(_fleet(io, fleet, policy, decisions), note, now)
    shown = outcome == "sent"
    io.out.write(yaml_lite.dumps({"key": key, "level": level, "outcome": outcome, "shown": shown}))
    if shown:
        return 0
    print(f"Error: the note was not shown: {not_shown_reason(outcome)}", file=io.err)
    return NOT_SHOWN


def _sender(io: Io, policy: dict, decisions: sender.DecisionLog) -> note_sender.Sender:
    """Return the caller as a sender, from its herdr pane, or raise FleetError when it may not send."""
    try:
        found = seats(Herdr(io.herdr_run).agents(), {})
    except HerdrUnavailable as error:
        raise FleetError(f"{note_sender.REFUSED}; herdr cannot list its seats: {error}") from error

    def open_keys(captain: dict) -> set[str]:
        cards = notes.log_cards(decisions.fleet_log(captain["work_area"]))
        return {str(card.get("key")) for card in cards if card.get("status") == "open"}

    quartermaster = quartermaster_role.resolve_role_holder(policy, io.env, io.home)
    return note_sender.identify(caller_pane(io.env), found, policy, quartermaster, open_keys,
                                rows=captain_spaces.Rows(Herdr(io.herdr_run).workspaces))


def _write_card(decisions: sender.DecisionLog, who: note_sender.Sender, key: str, context: str, title: str) -> None:
    """Write the note's card in its captain's fleet log, creating the log when it is missing; raise when it fails."""
    work_area = who.captain["work_area"]
    if not decisions.fleet_log(work_area).is_file():
        code, _, err = decisions.init_log(work_area)
        if code:
            raise FleetError(f"decision-log init --fleet exited {code}: {err.strip()}; no card was written")
    code, _, err = decisions.open_note_card(work_area, key, title, context, who.name)
    if code:
        raise FleetError(f"decision-log add exited {code}: {err.strip()}; no card was written")


def _fleet(io: Io, fleet: str, policy: dict, decisions: sender.DecisionLog) -> note_send.Fleet:
    event_log = state_dir(io.env, io.home, fleet) / eventlog.EVENT_LOG

    def event(text: str) -> None:
        eventlog.append(event_log, text, io.now(), eventlog.limits(policy))

    notifier = notify.Notifier(policy, io.notify_host or notify.real_host(io.env), event,
                               DegradedStates(event_log, event))
    logs = [decisions.fleet_log(captain["work_area"]) for captain in policy["captains"]]
    return note_send.Fleet(fleet, policy, logs, event_log, notifier)


def not_shown_reason(outcome: str) -> str:
    """Return why a note was not shown, from its outcome: skipped: off reads as desktop off."""
    reason = outcome.removeprefix("skipped: ").removeprefix("failed: ")
    return "desktop off" if reason == "off" else reason
