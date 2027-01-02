"""Argument parsing and command dispatch for decision_log.py."""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import (answers, cards, cli_tolerance, export, file_repair, repair, rulings, store, text_search, timefilter,
               yaml_lite)
from .errors import ArgumentError, DecisionLogError
from .location import Context, check_log_id

TolerantParser = cli_tolerance.TolerantParser
fold_letter = cli_tolerance.fold_letter

# The synonym tables of docs/specs/cli-tolerance.md, decision_log.py section.
_CHOICE_SYNONYMS = {"--choice": "--option", "--why": "--reason", "--recommendation": "--recommend",
                    "--silent-default": "--default", "--due": "--deadline"}
_ANSWER_SYNONYMS = {"--choice": "--option", "--chosen": "--option", "--quote": "--evidence", "--words": "--evidence",
                    "--where": "--evidence-where", "--when": "--evidence-when", "--comment": "--note",
                    "--answered-by": "--by", "--ref": "--record"}
_UTC_FORM = "YYYY-MM-DDTHH:MM:SSZ"


INPUT_EXAMPLE = """add:
  question: "Which build should ship?"
  option:
    - "Stable build"
    - "Latest build"
  recommend: "A"
  reason: "The stable build passed the checks."
  default: "Wait for the operator."
"""


def _free_text(switch: str) -> Callable[[str], str]:
    """Return the type of a free-text switch, which reads an escaped line break as a line break."""
    return lambda value: cli_tolerance.read_escaped_breaks(switch, value, sys.stderr)


def build_parser() -> TolerantParser:
    """Return the parser for every decision-log command."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--file", type=Path, help="Decision log path (default: see SKILL.md)")
    common.add_argument("--config", help="Fleet configuration file (default: $AGENT_FLEET_CONFIG, else discovered)")
    common.add_argument("--fleet", action="store_true", help="Fail instead of using the per-user log outside a fleet")
    parser = TolerantParser(
        input_example=INPUT_EXAMPLE, prog="decision_log.py",
        description="Keep a YAML log of lettered operator decisions.",
        synonyms={"--path": "--file", "--log-file": "--file"}, checks_after_parse=True)
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", parents=[common], help="Create the decision log")
    init.add_argument("--title")
    init.add_argument("--log-id", help="The log's identifier (default: the fleet or folder name, or quartermaster)")

    add = sub.add_parser("add", parents=[common], help="Open a decision or question card, or record a ruling card",
                         synonyms={**_CHOICE_SYNONYMS, "--asker": "--requester"})
    add.add_argument("question", type=_free_text("QUESTION"), help="The question, or the statement of a ruling card")
    add.add_argument("--type", choices=cards.TYPES, default="decision", help="Default: decision")
    _add_choice_flags(add)
    add.add_argument("--owner", help="Who answers a question: operator, an agent name, or research")
    add.add_argument("--context", type=_free_text("--context"),
                     help="What the answerer needs to know; required for a question")
    add.add_argument("--session", help="The grill-me session the card belongs to")
    add.add_argument("--parent", type=fold_letter, help="Letter of the session card this sub-question belongs to")
    add.add_argument("--follows", type=fold_letter, help="Letter of the card this one follows up")
    add.add_argument("--requester")
    add.add_argument("--blocks", nargs="+", default=[], help="IDs of the work this card blocks")
    add.add_argument("--key", help="Idempotency key: an open card with this key is reported, not duplicated")
    add.add_argument("--supersedes", nargs="+", action="extend", default=[], type=fold_letter,
                     help="Letters of the open, interim, or ruling cards this card replaces")
    ruling = add.add_argument_group("ruling cards", "Only with --type ruling, which needs --evidence")
    ruling.add_argument("--evidence", type=_free_text("--evidence"), help="The operator's words, quoted verbatim")
    ruling.add_argument("--evidence-where", help="Where the words were given (default: herdr pane $HERDR_PANE_ID)")
    ruling.add_argument("--evidence-when", metavar="TIMESTAMP",
                        help=f"When they were given, normalised to {_UTC_FORM} (default: now)")
    ruling.add_argument("--scope", type=_free_text("--scope"), help="What the ruling covers")
    ruling.add_argument("--tag", nargs="+", action="extend", default=[], help="A tag; repeat for each")
    add.add_argument("--at", metavar="TIMESTAMP",
                     help="Backfill only: when the card was really opened, a past timestamp or UTC date; the card is "
                          "marked historical: true with recorded_at, the time it was written")

    listing = sub.add_parser("list", parents=[common], help="List card summaries",
                             synonyms={"--query": "--search", "--state": "--status"})
    listing.add_argument("--status", action="append", choices=[*cards.STATUSES, "all"],
                         help="Default: open, or every status with --ruling, --session, or --key")
    listing.add_argument("--overdue", action="store_true", help="Only open cards past their deadline")
    listing.add_argument("--key")
    text_search.add_arguments(
        listing, help_text="Regular expression found in the question, context, options, key, or answer note; ignores "
                           "case unless it has a capital letter")
    listing.add_argument("--ruling", help="A ruling number or <log-id>:<number>")
    listing.add_argument("--type", choices=cards.TYPES)
    listing.add_argument("--session", help="Only this session's cards, in ask order")
    cli_tolerance.output.add_output_switches(listing)

    for bound in ("since", "until"):
        listing.add_argument(f"--{bound}", metavar="WHEN",
                             help="Inclusive latest-change bound: timestamp, UTC date, or duration ago such as 24h")

    show = sub.add_parser("show", parents=[common], help="Show one card")
    target = show.add_mutually_exclusive_group(required=True)
    target.add_argument("citation", nargs="?", type=fold_letter,
                        help="A letter, <log-id>:<letter>, or <log-id>:<ruling>")
    target.add_argument("--ruling", help="A ruling number or <log-id>:<number>")

    answer = sub.add_parser("answer", parents=[common], help="Record the operator's answer",
                            synonyms=_ANSWER_SYNONYMS, stray_switch="--option")
    answer.add_argument("letter", type=fold_letter)
    answer.add_argument("--evidence", type=_free_text("--evidence"),
                        help="The operator's words, quoted verbatim; required unless --append")
    answer.add_argument("--evidence-where", help="Where the words were given, such as a session "
                        "(default: herdr pane $HERDR_PANE_ID)")
    answer.add_argument("--evidence-when", metavar="TIMESTAMP",
                        help=f"When they were given, normalised to {_UTC_FORM} (default: now)")
    answer.add_argument("--option", help=("The chosen option's letter or text; text that matches no option "
                                          "adds one, and a letter the card lacks is an error"))
    answer.add_argument("--option-text", type=_free_text("--option-text"), help="The text of an option the answer adds")
    answer.add_argument("--note", type=_free_text("--note"))
    answer.add_argument("--by")
    answer.add_argument("--record", help="Reference to the ruling in an external record repository")
    answer.add_argument("--operator", action="store_true",
                        help="The evidence quotes the operator, so a question's answer is a numbered ruling")
    answer.add_argument("--revise", action="store_true", help="Replace an answer, keeping the old one in history")
    answer.add_argument("--append", type=_free_text("--append"), metavar="TEXT",
                        help="The operator's follow-on message, verbatim: adds it to the answer's note and as "
                        "evidence, and revises the answer (implies --revise)")

    interim = sub.add_parser("interim", parents=[common], help="Act on an option before the operator answers",
                             synonyms={"--choice": "--option", "--why": "--reason"})
    interim.add_argument("letter", type=fold_letter)
    interim.add_argument("--option", required=True, help="The option the agent acts on: its letter or text")
    interim.add_argument("--reason", required=True, type=_free_text("--reason"), help="One sentence on why")

    promote = sub.add_parser("promote", parents=[common], help="Turn an open question into a decision",
                             synonyms=_CHOICE_SYNONYMS)
    promote.add_argument("letter", type=fold_letter)
    _add_choice_flags(promote)

    exporting = sub.add_parser("export", parents=[common],
                               help="Print a session as a Resolved Questions section, or every ruling")
    what = exporting.add_mutually_exclusive_group(required=True)
    what.add_argument("--session")
    what.add_argument("--rulings", action="store_true", help="Every standing ruling, in ruling-number order")
    exporting.add_argument("--format", choices=["markdown"], default="markdown")

    close = sub.add_parser("close", parents=[common], help="Withdraw or supersede open cards",
                           synonyms={"--why": "--reason", "--replaced-by": "--superseded-by"})
    which = close.add_mutually_exclusive_group(required=True)
    which.add_argument("letter", nargs="?", type=fold_letter)
    which.add_argument("--key")
    close.add_argument("--reason", required=True, type=_free_text("--reason"))
    close.add_argument("--superseded-by", type=fold_letter)

    archive = sub.add_parser("archive", parents=[common], help="Move resolved cards to the answered section")
    archive.add_argument("letters", nargs="*", type=fold_letter)

    check = sub.add_parser("check", parents=[common], help="Exit 0 if open, 3 if resolved, 4 if missing")
    check.add_argument("letter", type=fold_letter)
    return parser


def _add_choice_flags(parser: TolerantParser) -> None:
    """Add the option, recommendation, and silent-default flags that add and promote share."""
    parser.add_argument("--option", action="append", default=[], help="A choice; repeat for each, at least twice")
    parser.add_argument("--recommend", help="The recommended option's letter or text, such as A")
    parser.add_argument("--reason", type=_free_text("--reason"), help="One sentence on why")
    parser.add_argument("--default", help="What happens if no answer arrives; decisions only")
    parser.add_argument("--deadline", metavar="TIMESTAMP",
                        help="When the silent default applies: a timestamp or a duration such as 24h")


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
    notes: list[str] = field(default_factory=list)

    def emit(self, data: dict[str, Any], body: dict[str, Any], line: str = "") -> None:
        """Print body after the resolved file path and the log id, then the summary line through the output helper."""
        text = yaml_lite.dumps({"file": str(self.path.resolve()), "log": data["meta"]["id"], **body})
        if not line:
            print(text, end="")
            return
        cli_tolerance.output.emit(f"{text}{line}\n", sys.stdout, sys.stderr, "decision_log.py", os.environ)

    def read(self) -> dict[str, Any]:
        """Load the normalised read-only view, keeping the source file unchanged."""
        if not self.path.is_file():
            return store.load(self.path)
        data = file_repair.load_repaired(self.path, repair.KIND, "decision_log", sys.stderr, dry_run=True)
        store.validate(data)
        return data

    def mutate(self, change: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        """Load the log under the lock, apply change, write it, and print change's result."""
        with contextlib.ExitStack() as stack:
            try:
                data = stack.enter_context(file_repair.editing(self.path, repair.KIND, "decision_log", sys.stderr))
            except FileNotFoundError as e:
                raise store.not_found(self.path) from e
            store.validate(data)
            body = change(data)
            if body.get("created") is not False:
                store.write(data, self.path)
        for note in self.notes:
            cli_tolerance.note_fix(sys.stderr, note)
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


def _add_ruling(run: Run) -> int:
    args = run.args
    new = rulings.NewRuling(
        statement=args.question, evidence={"quote": args.evidence, "where": args.evidence_where,
                                           "when": args.evidence_when},
        scope=args.scope, tags=args.tag, supersedes=[], key=args.key, at=args.at)

    def change(data: dict[str, Any]) -> dict[str, Any]:
        new.supersedes = [cards.cited_letter(data, letter) for letter in args.supersedes]
        return rulings.add_ruling(data, new, run.now)

    run.mutate(change)
    return 0


def _add(run: Run) -> int:
    args = run.args
    if args.type == "ruling":
        return _add_ruling(run)
    new = cards.NewCard(
        question=args.question, choices=_choices(args), type=args.type, owner=args.owner, context=args.context,
        placement=cards.Placement(session=args.session, parent=args.parent, follows=args.follows),
        requester=args.requester, blocks=args.blocks, key=args.key, at=args.at,
    )

    def change(data: dict[str, Any]) -> dict[str, Any]:
        new.supersedes = [cards.cited_letter(data, letter) for letter in args.supersedes]
        new.placement.parent = cards.cited_letter(data, args.parent) if args.parent else None
        new.placement.follows = cards.cited_letter(data, args.follows) if args.follows else None
        return cards.add_card(data, new, run.now, run.notes)

    run.mutate(change)
    return 0


def _promote(run: Run) -> int:
    def change(data: dict[str, Any]) -> dict[str, Any]:
        card = cards.promote_card(data, cards.cited_letter(data, run.args.letter), _choices(run.args), run.now,
                                  run.notes)
        return {"letter": card["letter"], "type": card["type"]}

    run.mutate(change)
    return 0


def _interim(run: Run) -> int:
    def change(data: dict[str, Any]) -> dict[str, Any]:
        interim = rulings.Interim(run.args.option, run.args.reason, run.context.applied_by(sys.stderr))
        card = rulings.interim_card(data, cards.cited_letter(data, run.args.letter), interim, run.now, run.notes)
        return {"letter": card["letter"], "status": card["status"]}

    run.mutate(change)
    return 0


def _ruling_number(data: dict[str, Any], text: str | None) -> int | None:
    if text is None:
        return None
    kind, value = cards.parse_citation(text, data["meta"]["id"])
    if kind != "ruling":
        raise ArgumentError(f"{text} is not a ruling number")
    return int(value)


def _matcher(args: argparse.Namespace) -> text_search.Matcher | None:
    """Return the matcher the search switches ask for, or None; an invalid pattern is an argument error."""
    try:
        return text_search.from_args(args)
    except text_search.PatternError as error:
        raise ArgumentError(str(error)) from error


def _list(run: Run) -> int:
    args = run.args
    data = run.read()
    filters = {"statuses": args.status, "overdue": args.overdue, "key": args.key,
               "search": _matcher(args), "ruling": _ruling_number(data, args.ruling), "type": args.type,
               "session": args.session, "since": args.since, "until": args.until}
    listed = cards.list_cards(data, filters, run.now)
    line = cli_tolerance.output.summary(f"{len(listed)} cards listed" if listed else "no cards match")
    run.emit(data, {"cards": cli_tolerance.output.cap(listed, args.all, str(run.path))}, line)
    return 0


def _show(run: Run) -> int:
    data = run.read()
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
        recorded_by=run.context.recorded_by(), option=args.option, option_text=args.option_text, note=args.note,
        by=args.by, record=args.record, operator=args.operator, revise=args.revise, append=args.append is not None)

    def change(data: dict[str, Any]) -> dict[str, Any]:
        card = answers.answer_card(data, cards.cited_letter(data, args.letter), answer, run.now, run.notes)
        result = {"letter": card["letter"], "status": card["status"]}
        ruled = card.get("answer", card)
        if "ruling" in ruled:
            result["ruling"] = ruled["ruling"]
        if args.revise:
            result["revisions"] = len(card["revisions"])
        return result

    run.mutate(change)
    return 0


def _close(run: Run) -> int:
    args = run.args
    if args.key is not None:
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
    data = run.read()
    report, code = cards.check_card(data, cards.cited_letter(data, run.args.letter))
    run.emit(data, report)
    return code


def _export(run: Run) -> int:
    if run.args.rulings:
        print(rulings.export_rulings(run.read()), end="")
        return 0
    print(export.export_session(run.read(), run.args.session), end="")
    return 0


_HANDLERS = {
    "init": _init, "add": _add, "list": _list, "show": _show, "answer": _answer,
    "close": _close, "archive": _archive, "check": _check, "promote": _promote, "export": _export,
    "interim": _interim,
}


def _default_evidence(parser: TolerantParser, args: argparse.Namespace, now: datetime) -> None:
    """Fill --evidence-when from the clock and --evidence-where from $HERDR_PANE_ID when they were omitted."""
    if args.evidence_where is None:
        pane = os.environ.get("HERDR_PANE_ID")
        if not pane:
            parser.error("the following arguments are required: --evidence-where")
        args.evidence_where = f"herdr pane {pane}"
        cli_tolerance.note_default(sys.stderr, "--evidence-where", args.evidence_where)
    if args.evidence_when is None:
        args.evidence_when = cards.timestamp(now)
        cli_tolerance.note_default(sys.stderr, "--evidence-when", args.evidence_when)
    else:
        cli_tolerance.normalise_timestamp(parser, args, "--evidence-when")


def _list_bounds(parser: TolerantParser, args: argparse.Namespace, now: datetime) -> None:
    """Replace --since and --until with UTC timestamps, or report a usage error (exit 1)."""
    for name in ("since", "until"):
        value = getattr(args, name)
        if value is not None:
            try:
                setattr(args, name, timefilter.parse_bound(value, now, until=name == "until"))
            except ArgumentError as error:
                parser.error(f"argument --{name}: {error}", 1)


def _check_ruling_arguments(parser: TolerantParser, args: argparse.Namespace, now: datetime) -> None:
    """Refuse the ruling-card flags on another type and the other types' flags on a ruling card, and fill the
    ruling card's evidence defaults."""
    given = {"--evidence": args.evidence, "--evidence-where": args.evidence_where,
             "--evidence-when": args.evidence_when, "--scope": args.scope, "--tag": args.tag}
    if args.type != "ruling":
        for switch, value in given.items():
            if value:
                parser.error(f"{switch} needs --type ruling", 1)
        return
    if not args.evidence or not args.evidence.strip():
        parser.error("the following arguments are required: --evidence", 1)
    others = {"--option": args.option, "--recommend": args.recommend, "--reason": args.reason,
              "--owner": args.owner, "--context": args.context, "--default": args.default,
              "--deadline": args.deadline}
    others.update({"--session": args.session, "--parent": args.parent, "--follows": args.follows,
                   "--blocks": args.blocks, "--requester": args.requester})
    for switch, value in others.items():
        if value:
            parser.error(f"{switch} is not allowed with --type ruling", 1)
    _default_evidence(parser, args, now)


def _check_answer_arguments(parser: TolerantParser, args: argparse.Namespace) -> None:
    """Require --evidence unless --append, which supplies the quote and the note and implies --revise."""
    if args.append is None:
        if args.evidence is None:
            parser.error("the following arguments are required: --evidence")
        return
    if not args.append.strip():
        parser.error("argument --append: the follow-on message is empty", 1)
    given = {"--evidence": args.evidence, "--note": args.note, "--option-text": args.option_text,
             "--operator": args.operator}
    for switch, value in given.items():
        if value is not None and value is not False:
            parser.error(f"{switch} is not allowed with --append", 1)
    args.evidence, args.note, args.revise = args.append, args.append, True


def _check_arguments(parser: TolerantParser, args: argparse.Namespace, now: datetime) -> None:
    """Report the argument errors the parser cannot express, keeping their exit code 1, and fill defaults."""
    if args.command == "list":
        _list_bounds(parser, args, now)
    if args.command == "answer":
        _check_answer_arguments(parser, args)
        _default_evidence(parser, args, now)
    if args.command == "add":
        _check_ruling_arguments(parser, args, now)
    if args.command in ("add", "promote") and args.deadline is not None and not cards.is_duration(args.deadline):
        cli_tolerance.normalise_timestamp(parser, args, "--deadline")
    if args.command == "add" and args.at is not None:
        cli_tolerance.normalise_past_timestamp(parser, args, "--at", now)
    if args.command == "add" and args.type == "question":
        missing = [switch for switch, value in (("--owner", args.owner), ("--context", args.context)) if not value]
        if missing:
            parser.error(f"the following arguments are required: {', '.join(missing)}", 1)
    if args.command == "close" and args.key is not None and args.superseded_by is not None:
        parser.error("--superseded-by needs a letter, not --key", 1)


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    """Run one command and return its exit code."""
    parser = build_parser()
    args = cli_tolerance.parse(parser, argv)
    now = now or datetime.now(timezone.utc)
    _check_arguments(parser, args, now)
    cli_tolerance.arguments_checked()
    context = Context(os.environ, Path.cwd(), strict=args.fleet or bool(os.environ.get("DECISION_LOG_FLEET")),
                      config_file=args.config)
    try:
        return _HANDLERS[args.command](Run(args, context.log_path(args.file), context, now))
    except cli_tolerance.ToolError as error:
        return cli_tolerance.report_tool_error(parser, error)
