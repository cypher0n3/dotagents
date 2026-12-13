"""Argument parsing and command dispatch for decision_log.py."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import answers, cards, export, store, yaml_lite
from .errors import DecisionLogError
from .location import Context, check_log_id


def build_parser() -> argparse.ArgumentParser:
    """Return the parser for every decision-log command."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--file", type=Path, help="Decision log path (default: see SKILL.md)")
    common.add_argument("--config", help="Fleet configuration file (default: $AGENT_FLEET_CONFIG, else discovered)")
    common.add_argument("--fleet", action="store_true", help="Fail instead of using the per-user log outside a fleet")
    parser = argparse.ArgumentParser(prog="decision_log.py",
                                     description="Keep a YAML log of lettered operator decisions.")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", parents=[common], help="Create the decision log")
    init.add_argument("--title")
    init.add_argument("--log-id", help="The log's identifier (default: the fleet or folder name, or coordinator)")

    add = sub.add_parser("add", parents=[common], help="Open a decision or question card")
    add.add_argument("question")
    add.add_argument("--type", choices=cards.TYPES, default="decision", help="Default: decision")
    _add_choice_flags(add)
    add.add_argument("--owner", help="Who answers a question: operator, an agent name, or research")
    add.add_argument("--context", help="What the answerer needs to know; required for a question")
    add.add_argument("--session", help="The grill-me session the card belongs to")
    add.add_argument("--parent", help="Letter of the session card this sub-question belongs to")
    add.add_argument("--follows", help="Letter of the card this one follows up")
    add.add_argument("--requester")
    add.add_argument("--blocks", nargs="+", default=[], help="IDs of the work this card blocks")
    add.add_argument("--key", help="Idempotency key: an open card with this key is reported, not duplicated")

    listing = sub.add_parser("list", parents=[common], help="List card summaries")
    listing.add_argument("--status", action="append", choices=[*cards.STATUSES, "all"],
                         help="Default: open, or every status with --ruling, --session, or --key")
    listing.add_argument("--overdue", action="store_true", help="Only open cards past their deadline")
    listing.add_argument("--key")
    listing.add_argument("--search", help="Case-insensitive text in question, options, key, or answer note")
    listing.add_argument("--ruling", help="A ruling number or <log-id>:<number>")
    listing.add_argument("--type", choices=cards.TYPES)
    listing.add_argument("--session", help="Only this session's cards, in ask order")

    show = sub.add_parser("show", parents=[common], help="Show one card")
    target = show.add_mutually_exclusive_group(required=True)
    target.add_argument("citation", nargs="?", help="A letter, <log-id>:<letter>, or <log-id>:<ruling>")
    target.add_argument("--ruling", help="A ruling number or <log-id>:<number>")

    answer = sub.add_parser("answer", parents=[common], help="Record the operator's answer")
    answer.add_argument("letter")
    answer.add_argument("--evidence", required=True, help="The operator's words, quoted verbatim")
    answer.add_argument("--evidence-where", required=True, help="Where the words were given, such as a session")
    answer.add_argument("--evidence-when", required=True, help="When they were given, YYYY-MM-DDTHH:MM:SSZ")
    answer.add_argument("--option")
    answer.add_argument("--note")
    answer.add_argument("--by")
    answer.add_argument("--record", help="Reference to the ruling in an external record repository")
    answer.add_argument("--operator", action="store_true",
                        help="The evidence quotes the operator, so a question's answer is a numbered ruling")
    answer.add_argument("--revise", action="store_true", help="Replace an answer, keeping the old one in history")

    promote = sub.add_parser("promote", parents=[common], help="Turn an open question into a decision")
    promote.add_argument("letter")
    _add_choice_flags(promote)

    exporting = sub.add_parser("export", parents=[common], help="Print a session as a Resolved Questions section")
    exporting.add_argument("--session", required=True)
    exporting.add_argument("--format", choices=["markdown"], default="markdown")

    close = sub.add_parser("close", parents=[common], help="Withdraw or supersede open cards")
    which = close.add_mutually_exclusive_group(required=True)
    which.add_argument("letter", nargs="?")
    which.add_argument("--key")
    close.add_argument("--reason", required=True)
    close.add_argument("--superseded-by")

    archive = sub.add_parser("archive", parents=[common], help="Move resolved cards to the answered section")
    archive.add_argument("letters", nargs="*")

    check = sub.add_parser("check", parents=[common], help="Exit 0 if open, 3 if resolved, 4 if missing")
    check.add_argument("letter")
    return parser


def _add_choice_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--option", action="append", default=[], help="A choice; repeat for each, at least twice")
    parser.add_argument("--recommend", help="Recommended option ID, such as A")
    parser.add_argument("--reason", help="One sentence on why")
    parser.add_argument("--default", help="What happens if no answer arrives; decisions only")
    parser.add_argument("--deadline", help="When the silent default applies: a timestamp or a duration such as 24h")


def _choices(args: argparse.Namespace) -> cards.Choices:
    return cards.Choices(options=args.option, recommend=args.recommend, reason=args.reason, default=args.default,
                         deadline=args.deadline)


@dataclass
class Run:
    """One command's parsed arguments, log path, context, and clock."""

    args: argparse.Namespace
    path: Path
    context: Context
    now: datetime

    def emit(self, data: dict[str, Any], body: dict[str, Any]) -> None:
        """Print body after the resolved file path and the log id."""
        print(yaml_lite.dumps({"file": str(self.path.resolve()), "log": data["meta"]["id"], **body}), end="")

    def mutate(self, change: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        """Load the log under the lock, apply change, write it, and print change's result."""
        with store.locked(self.path):
            data = store.load(self.path)
            body = change(data)
            store.write(data, self.path)
        self.emit(data, body)


def _init(run: Run) -> int:
    log_id = check_log_id(run.args.log_id) if run.args.log_id else run.context.default_log_id(run.path)
    try:
        run.path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise DecisionLogError(f"Cannot create {run.path.parent}: {e}") from e
    meta: dict[str, Any] = {"id": log_id}
    if run.args.title is not None:
        meta["title"] = run.args.title
    meta["created"] = cards.timestamp(run.now)
    meta["last_ruling"] = 0
    data = {"meta": meta, "open": [], "answered": []}
    with store.locked(run.path):
        if run.path.exists():
            raise DecisionLogError(f"File already exists: {run.path}")
        store.write(data, run.path)
    run.emit(data, {"created": True})
    return 0


def _add(run: Run) -> int:
    args = run.args
    if args.type == "question" and not (args.owner and args.context):
        raise DecisionLogError("A question needs --owner and --context")
    new = cards.NewCard(
        question=args.question, choices=_choices(args), type=args.type, owner=args.owner, context=args.context,
        placement=cards.Placement(session=args.session, parent=args.parent, follows=args.follows),
        requester=args.requester, blocks=args.blocks, key=args.key,
    )

    def change(data: dict[str, Any]) -> dict[str, Any]:
        new.placement.parent = cards.cited_letter(data, args.parent) if args.parent else None
        new.placement.follows = cards.cited_letter(data, args.follows) if args.follows else None
        return cards.add_card(data, new, run.now)

    run.mutate(change)
    return 0


def _promote(run: Run) -> int:
    def change(data: dict[str, Any]) -> dict[str, Any]:
        card = cards.promote_card(data, cards.cited_letter(data, run.args.letter), _choices(run.args), run.now)
        return {"letter": card["letter"], "type": card["type"]}

    run.mutate(change)
    return 0


def _ruling_number(data: dict[str, Any], text: str | None) -> int | None:
    if text is None:
        return None
    kind, value = cards.parse_citation(text, data["meta"]["id"])
    if kind != "ruling":
        raise DecisionLogError(f"{text} is not a ruling number")
    return int(value)


def _list(run: Run) -> int:
    args = run.args
    data = store.load(run.path)
    filters = {"statuses": args.status, "overdue": args.overdue, "key": args.key,
               "search": args.search, "ruling": _ruling_number(data, args.ruling), "type": args.type,
               "session": args.session}
    run.emit(data, {"cards": cards.list_cards(data, filters, run.now)})
    return 0


def _show(run: Run) -> int:
    data = store.load(run.path)
    if run.args.ruling is not None:
        section, card = cards.find_ruling(data, _ruling_number(data, run.args.ruling))
    else:
        section, card = cards.find_cited(data, run.args.citation)
    run.emit(data, {"section": section, "card": card})
    return 0


def _answer(run: Run) -> int:
    args = run.args
    answer = answers.Answer(
        evidence={"quote": args.evidence, "where": args.evidence_where, "when": args.evidence_when},
        recorded_by=run.context.recorded_by(), option=args.option, note=args.note, by=args.by, record=args.record,
        operator=args.operator, revise=args.revise)

    def change(data: dict[str, Any]) -> dict[str, Any]:
        card = answers.answer_card(data, cards.cited_letter(data, args.letter), answer, run.now)
        result = {"letter": card["letter"], "status": card["status"]}
        if "ruling" in card["answer"]:
            result["ruling"] = card["answer"]["ruling"]
        if args.revise:
            result["revisions"] = len(card["revisions"])
        return result

    run.mutate(change)
    return 0


def _close(run: Run) -> int:
    args = run.args
    if args.key is not None:
        if args.superseded_by is not None:
            raise DecisionLogError("--superseded-by needs a letter, not --key")
        run.mutate(lambda data: {"closed": cards.close_by_key(data, args.key, args.reason, run.now)})
        return 0

    def change(data: dict[str, Any]) -> dict[str, Any]:
        replacement = cards.cited_letter(data, args.superseded_by) if args.superseded_by else None
        card = cards.close_card(data, cards.cited_letter(data, args.letter), args.reason, replacement, run.now)
        return {"closed": [card["letter"]], "status": card["status"]}

    run.mutate(change)
    return 0


def _archive(run: Run) -> int:
    def change(data: dict[str, Any]) -> dict[str, Any]:
        letters = [cards.cited_letter(data, letter) for letter in run.args.letters]
        return {"archived": cards.archive_cards(data, letters)}

    run.mutate(change)
    return 0


def _check(run: Run) -> int:
    data = store.load(run.path)
    report, code = cards.check_card(data, cards.cited_letter(data, run.args.letter))
    run.emit(data, report)
    return code


def _export(run: Run) -> int:
    print(export.export_session(store.load(run.path), run.args.session), end="")
    return 0


_HANDLERS = {
    "init": _init, "add": _add, "list": _list, "show": _show, "answer": _answer,
    "close": _close, "archive": _archive, "check": _check, "promote": _promote, "export": _export,
}


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    """Run one command and return its exit code."""
    args = build_parser().parse_args(argv)
    context = Context(os.environ, Path.cwd(), strict=args.fleet or bool(os.environ.get("DECISION_LOG_FLEET")),
                      config_file=args.config)
    try:
        run = Run(args, context.log_path(args.file), context, now or datetime.now(timezone.utc))
        return _HANDLERS[args.command](run)
    except DecisionLogError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
