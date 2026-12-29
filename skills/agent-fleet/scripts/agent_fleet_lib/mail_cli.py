"""agent_mail.py: send, list, read, and delete the message files in an agent's inbox.

Spec: docs/specs/agent-mail.md; the command line follows the tolerant CLI (docs/specs/cli-tolerance.md, agent_mail.py).
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TextIO

from . import cli_tolerance, fleet_config, mail, mail_notice, yaml_lite
from .errors import EXIT_ERROR
from .herdr import Herdr, HerdrUnavailable, Runner, caller_pane, inside, workspace_of

INPUT_EXAMPLE = """- send:
    agent: "coder"
    from: "coder"
    subject: "Review needed"
    text: "The build passed; please review the change."
- drain:
    agent: "coder"
    limit: 5
"""
# How many messages drain prints when neither --limit nor mail.drain_limit says.
DEFAULT_DRAIN_LIMIT = 10
SEND_SYNONYMS = {"--body": "--text", "--message": "--text", "--msg": "--text", "--text-file": "--file",
                 "--title": "--subject"}


@dataclass
class Io:
    """Process edges, injected for tests."""

    env: Mapping[str, str]
    cwd: Path
    now: Callable[[], float]
    out: TextIO
    err: TextIO
    herdr_run: Runner
    notifier: mail_notice.Notifier = mail_notice.send_through_gate


@dataclass
class Call:
    """One parsed command with its parser, configuration, and edges."""

    parser: cli_tolerance.TolerantParser
    args: argparse.Namespace
    config: fleet_config.FleetConfig
    io: Io

    def usage(self, message: str) -> None:
        """Stop with a usage error, exit 2, and a corrected example."""
        self.parser.error(message)

    def key(self, given: str) -> str:
        """Return the agents map key for given, refusing an unknown name or a lane; note a case fix."""
        try:
            key = self.config.message_agent(given)
        except fleet_config.FleetConfigError as error:
            raise mail.MailError(str(error)) from error
        if key != given:
            cli_tolerance.note_fix(self.io.err, f"read {given} as {key}")
        return key

    def current_agent(self) -> str | None:
        """Return the agent every caller source names, or None when no source answers.

        Sources that disagree are a usage error; a source that cannot answer is skipped with a note.
        """
        try:
            caller = fleet_config.resolve_caller(self.config, self.io.env, self.io.cwd)
        except fleet_config.FleetConfigError as error:
            self.usage(str(error))
            return None
        for note in caller.notes:
            print(note, file=self.io.err)
        return mail.match_key(self.config, caller.name) if caller.name else None


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the agent_mail.py parser."""
    parser = cli_tolerance.TolerantParser(prog="agent_mail.py", input_example=INPUT_EXAMPLE, checks_after_parse=True,
                                          description="Send, list, read, and delete the messages in agent inboxes.")
    commands = parser.add_subparsers(dest="command", required=True)
    send = commands.add_parser("send", synonyms=SEND_SYNONYMS, help="Write a message in an agent's inbox")
    send.add_argument("agent", nargs="?", metavar="AGENT", help="The recipient's agents map key")
    send.add_argument("--to", help="Same as AGENT")
    text = send.add_mutually_exclusive_group()
    text.add_argument("--text", help="The message; \\n is read as a line break")
    text.add_argument("--file", type=Path, help="Send this file's text")
    send.add_argument("--subject", help="A short subject line")
    send.add_argument("--from", dest="sender", metavar="NAME[@FLEET]",
                      help="The sender (default: the agent folder you are in, else your herdr pane's name)")
    send.add_argument("--no-notify", action="store_true",
                      help="Do not tell the recipient about the new item (default: send a notice)")
    send.add_argument("--notify-envoy", action="store_true",
                      help="Send the notice even when the recipient is an envoy, which is skipped by default")
    listing = commands.add_parser("list", help="List an inbox's unread items, oldest first; --all adds read/")
    listing.add_argument("agent", nargs="?", metavar="AGENT", help="Whose inbox (default: the agent folder you are in)")
    cli_tolerance.output.add_output_switches(listing)
    read = commands.add_parser("read", help="Print a message, then move it to read/")
    read.add_argument("id", metavar="ID", help="The message id, or a unique leading part of it")
    read.add_argument("--keep", action="store_true", help="Leave the message unread")
    delete = commands.add_parser("delete", help="Move a message to read/")
    delete.add_argument("id", metavar="ID", help="The message id, or a unique leading part of it")
    delete.add_argument("--force", action="store_true",
                        help="Remove the file instead; only with the user's explicit approval")
    drain = commands.add_parser("drain", help="Print unread messages oldest first, moving each to read/ once printed")
    drain.add_argument("agent", nargs="?", metavar="AGENT", help="Whose inbox (default: the agent folder you are in)")
    drain.add_argument("--limit", type=int, metavar="N",
                       help=f"Most messages to drain (default: mail.drain_limit, else {DEFAULT_DRAIN_LIMIT})")
    for command in (read, delete):
        command.add_argument("--agent", help="Whose inbox (default: the agent folder you are in)")
    for command in (send, listing, read, delete, drain):
        command.add_argument("--dry-run", action="store_true", help="Print what would happen and change nothing")
    return parser


def main(argv: list[str], io: Io) -> int:
    """Run one command; exit 0 on success, 1 on a refused name or a missing id, 2 on a usage error."""
    parser = build_parser()
    args = cli_tolerance.parse(parser, argv)
    try:
        config = fleet_config.load(io.env, io.cwd)
        config.require_work_root()
        call = Call(parser, args, config, io)
        act = PREPARE[args.command](call)
        cli_tolerance.arguments_checked()
        result = act()
        if result is not None:
            io.out.write(yaml_lite.dumps(result))
    except (cli_tolerance.ToolError, OSError) as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR
    return 0


def _prepare_send(call: Call) -> Callable[[], dict]:
    """Check a send's names and text, then return the write."""
    args = call.args
    if args.agent and args.to and args.agent.casefold() != args.to.casefold():
        call.usage(f"AGENT {args.agent} and --to {args.to} name different agents; give one")
    given = args.agent or args.to
    if not given:
        call.usage("the following arguments are required: AGENT")
    if args.text is None and args.file is None:
        call.usage("one of the arguments --text --file is required")
    if args.no_notify and args.notify_envoy:
        call.usage("--notify-envoy and --no-notify contradict each other; give one")
    recipient = call.key(given)
    sender = _sender(call)
    text = _text(call)

    def write() -> dict:
        path = mail.deliver(call.config, recipient, sender, text, subject=args.subject, now=call.io.now(),
                            notes=call.io.err, dry_run=args.dry_run)
        shown = {"id": path.stem, "path": str(path)}
        return {**shown, "dry_run": True} if args.dry_run else {**shown, **_notice(call, recipient, sender, path)}
    return write


def _notice(call: Call, recipient: str, sender: str, path: Path) -> dict:
    """Tell the recipient about the delivered item, unless skipped; the item stays delivered whatever happens."""
    args = call.args
    reason = mail_notice.skip_reason(call.config, recipient, no_notify=args.no_notify, notify_envoy=args.notify_envoy)
    if reason is not None:
        return {"notified": False, "notify_reason": reason}
    text = mail_notice.notice_text(sender, args.subject, path)
    return mail_notice.result(call.io.notifier, recipient, sender, text, not inside(call.io.env))


def _text(call: Call) -> str:
    """Return the message text from --text or --file; empty text is a usage error."""
    args = call.args
    if args.file is not None:
        try:
            text = args.file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            call.usage(f"cannot read --file {args.file}: {error}")
    else:
        text = cli_tolerance.read_escaped_breaks("--text", args.text, call.io.err)
    if not text.strip():
        call.usage("the message text is empty")
    return text


def _sender(call: Call) -> str:
    """Return the sender as name@fleet: --from, else the agent folder, else the herdr pane's name."""
    given = call.args.sender
    if given:
        name, _, fleet = given.partition("@")
        return _identity(call, _sender_key(call, name), fleet)
    found = call.current_agent()
    pane = caller_pane(call.io.env)
    if found is None and pane:
        found = _pane_agent(call, pane)
    if found is None:
        call.usage("no sender: pass --from NAME, or run from an agent folder or a herdr pane")
    identity = _identity(call, _sender_key(call, found), "")
    cli_tolerance.note_default(call.io.err, "--from", identity)
    return identity


def _sender_key(call: Call, name: str) -> str:
    """Return the sender's map key; the reserved names are refused, fleet-monitor allowed outside a pane."""
    folded = name.casefold()
    if folded == mail.DAEMON and not inside(call.io.env):
        return mail.DAEMON
    if folded == mail.DAEMON or folded.startswith("operator"):
        raise mail.MailError(f"{name!r} is a reserved name and cannot send")
    return call.key(name)


def _pane_agent(call: Call, pane: str) -> str | None:
    """Return the map key the caller's herdr pane is named, or stop with a usage error asking for --from."""
    try:
        name = str(Herdr(call.io.herdr_run).agent(pane).get("name") or "")
    except HerdrUnavailable as error:
        call.usage(f"herdr cannot name pane {pane}: {error}; pass --from")
    key = mail.match_key(call.config, name) if name else ""
    if key not in call.config.entries:
        call.usage(f"pane {pane} is named {name!r}, which is no agents map key; pass --from")
    return key


def _identity(call: Call, name: str, fleet: str) -> str:
    """Return name@fleet; the fleet is the given one, the fleet key, FLEET_MONITOR_FLEET, or the pane's workspace."""
    fleet = fleet or call.config.fleet or call.io.env.get("FLEET_MONITOR_FLEET", "") or _workspace(call)
    if not fleet:
        cli_tolerance.note_fix(call.io.err, f"no fleet name found, so the sender is written {name}")
        return name
    return f"{name}@{fleet}"


def _workspace(call: Call) -> str:
    """Return the caller's herdr workspace label, lowercased, or "" when it cannot be read."""
    pane = caller_pane(call.io.env)
    if not pane:
        return ""
    client = Herdr(call.io.herdr_run)
    try:
        workspace = workspace_of(client.agent(pane))
        labels = {space: label for label, space in client.workspace_ids().items()}
    except HerdrUnavailable:
        return ""
    return labels.get(workspace, "")


def _prepare_list(call: Call) -> Callable[[], None]:
    """Check the inbox owner, then return the listing: unread items, or with --all every item, and a summary."""
    key = _owner(call, "AGENT")

    def listing() -> None:
        inbox = call.config.ensure_inbox(key, call.io.err, call.args.dry_run)
        shown = [item.listing() for item in mail.items(inbox, call.args.all, _senders(call))]
        document = {"items": cli_tolerance.output.cap(shown, call.args.all, str(inbox))}
        line = cli_tolerance.output.summary(f"{len(shown)} items listed" if shown else "no items match")
        cli_tolerance.output.emit(f"{yaml_lite.dumps(document)}{line}\n", call.io.out, call.io.err, "agent_mail.py",
                                  call.io.env)
    return listing


def _senders(call: Call) -> list[str]:
    return [*call.config.entries, mail.DAEMON]


def _owner(call: Call, option: str) -> str:
    """Return the inbox owner: the agent option, AGENT for list and drain or --agent for read and delete, else the
    agent whose folder the current directory is in."""
    if call.args.agent:
        return call.key(call.args.agent)
    given = option if option == "AGENT" else f"{option} AGENT"
    key = call.current_agent() or call.usage(f"no inbox: pass {given}, or run from an agent folder")
    cli_tolerance.note_default(call.io.err, option, key)
    return key


def _find(call: Call, key: str) -> tuple[Path, mail.Item]:
    """Return the inbox and the item the id names, reading a file name as its id."""
    inbox = call.config.ensure_inbox(key, call.io.err, call.args.dry_run)
    given = call.args.id
    stem = given.removesuffix(mail.WAKE_SUFFIX).removesuffix(".md")
    if stem != given:
        cli_tolerance.note_fix(call.io.err, f"read {given} as {stem}")
    return inbox, mail.find(inbox, stem, _senders(call))


def _prepare_read(call: Call) -> Callable[[], dict]:
    key = _owner(call, "--agent")

    def read() -> dict:
        inbox, item = _find(call, key)
        text = mail.body(item)
        if item.state == "unread" and not call.args.keep:
            item = _moved(call, inbox, item)
        return {**item.listing(), "text": text}
    return read


def _moved(call: Call, inbox: Path, item: mail.Item) -> mail.Item:
    """Move an unread item to read/ and return it as moved; a dry run only reports the move."""
    target = mail.move_to_read(inbox, item, call.args.dry_run)
    if call.args.dry_run:
        cli_tolerance.note_fix(call.io.err, f"would move {item.path} to {target}")
        return item
    return replace(item, state="read", path=target)


def _prepare_delete(call: Call) -> Callable[[], dict]:
    key = _owner(call, "--agent")

    def delete() -> dict:
        inbox, item = _find(call, key)
        would = "would " if call.args.dry_run else ""
        if call.args.force:
            mail.remove(item, call.args.dry_run)
            return {"id": item.id, "path": str(item.path), "result": f"{would}remove" if would else "removed"}
        if item.state == "read":
            return {"id": item.id, "path": str(item.path), "result": "already read"}
        moved = _moved(call, inbox, item)
        return {"id": item.id, "path": str(moved.path), "result": f"{would}move" if would else "moved"}
    return delete


def _prepare_drain(call: Call) -> Callable[[], None]:
    """Check the owner and limit, then return the drain, which prints each message before it moves it."""
    key = _owner(call, "AGENT")
    limit = call.args.limit
    if limit is not None and limit < 1:
        call.usage(f"argument --limit: {limit} is less than 1")
    limit = limit or call.config.mail.get("drain_limit") or DEFAULT_DRAIN_LIMIT

    def drain() -> None:
        inbox = call.config.ensure_inbox(key, call.io.err, call.args.dry_run)
        unread = mail.items(inbox, False, _senders(call))
        if not unread:
            call.io.out.write(yaml_lite.dumps([]))
        for item in unread[:limit]:
            _drain_one(call, inbox, item)
        if len(unread) > limit:
            cli_tolerance.note_fix(call.io.err, f"{len(unread) - limit} more unread messages; run drain again")
    return drain


def _drain_one(call: Call, inbox: Path, item: mail.Item) -> None:
    """Print one item as a YAML list entry and flush it, then move it, so a failure leaves the rest unread."""
    text = mail.body(item)
    target = mail.read_target(inbox, item)
    shown = item if call.args.dry_run else replace(item, state="read", path=target)
    call.io.out.write(yaml_lite.dumps([{**shown.listing(), "text": text}]))
    call.io.out.flush()
    if not call.args.dry_run:
        mail.move_to_read(inbox, item, False, target)


PREPARE = {"send": _prepare_send, "list": _prepare_list, "read": _prepare_read, "delete": _prepare_delete,
           "drain": _prepare_drain}
