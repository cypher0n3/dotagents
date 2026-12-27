"""fleet_search.py: search the decision logs, work logs, task boards, and inboxes of a fleet together.

Spec: docs/specs/fleet-search.md; the command line follows the tolerant CLI (docs/specs/cli-tolerance.md).
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from . import cli_tolerance, mail, search_items, search_places, search_rank, text_search, yaml_lite
from .errors import EXIT_ERROR, FleetError

INPUT_EXAMPLE = """- pattern: "retry|timeout"
  source: "decision,worklog"
  context: 1
- regexp:
    - "deploy"
    - "rollback"
  all_fleets: true
  limit: 20
- pattern: "flaky"
  files_with_matches: true
- pattern: "flaky"
  count: true
"""
SYNONYMS = {"--search": "--regexp", "--query": "--regexp", "--sources": "--source", "--fleet-name": "--fleet"}


@dataclass
class Io:
    """Process edges, injected for tests."""

    env: Mapping[str, str]
    cwd: Path
    out: TextIO
    err: TextIO


def _positive(text: str) -> int:
    """Return text as an integer of at least 1, or fail as a bad argument value."""
    try:
        number = int(text)
    except ValueError:
        number = 0
    if number < 1:
        raise argparse.ArgumentTypeError(f"invalid positive integer: {text!r}")
    return number


def _context(text: str) -> int:
    """Return text as an integer of at least 0, or fail as a bad argument value."""
    try:
        number = int(text)
    except ValueError:
        number = -1
    if number < 0:
        raise argparse.ArgumentTypeError(f"invalid line count: {text!r}")
    return number


def build_parser() -> cli_tolerance.TolerantParser:
    """Return the fleet_search.py parser."""
    parser = cli_tolerance.TolerantParser(
        prog="fleet_search.py", input_example=INPUT_EXAMPLE, synonyms=SYNONYMS, checks_after_parse=True,
        description="Search the decision logs, work logs, task boards, and inboxes of a fleet together.")
    parser.add_argument("pattern", nargs="?", metavar="PATTERN", help="A pattern to find; -e adds more")
    text_search.add_arguments(parser, names=("-e", "--regexp"),
                              help_text="A pattern to find, a regular expression (Python re) unless -F; repeat it "
                                        "to find any of several")
    parser.add_argument("-C", "--context", type=_context, default=0, metavar="N",
                        help="Show N lines of context around each matched line (default: 0)")
    parser.add_argument("--limit", type=_positive, metavar="N",
                        help="Print at most this many hits, best first, and say how many were left out "
                             "(default: every hit)")
    parser.add_argument("--source", action="append", metavar="NAME[,NAME]",
                        help=f"Search only these sources: {', '.join(search_items.SOURCES)} (default: all of them)")
    parser.add_argument("--fleet", action="append", metavar="NAME",
                        help="Search this fleet instead of the current one; repeat for more")
    parser.add_argument("--all-fleets", action="store_true", help="Search every fleet on this host")
    parser.add_argument("--config", help="Fleet configuration file (default: $AGENT_FLEET_CONFIG, else discovered)")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("-l", "--files-with-matches", action="store_true",
                        help="Print only the source:id of each hit, best first")
    output.add_argument("-c", "--count", action="store_true", help="Print the number of hits for each source")
    return parser


def _sources(parser: cli_tolerance.TolerantParser, given: list[str] | None) -> list[str]:
    """Return the sources named by --source, in the order of SOURCES; no --source names them all."""
    words = [word.strip().casefold() for value in given or [] for word in value.split(",") if word.strip()]
    for word in words:
        if word not in search_items.SOURCES:
            parser.error(f"argument --source: invalid choice: {word!r} (choose from {', '.join(search_items.SOURCES)})")
    return [name for name in search_items.SOURCES if name in words] if words else list(search_items.SOURCES)


def _matcher(parser: cli_tolerance.TolerantParser, args: argparse.Namespace) -> text_search.Matcher:
    """Return the matcher the patterns and switches ask for; no pattern is a usage error."""
    try:
        matcher = text_search.from_args(args, (args.pattern,) if args.pattern else ())
    except text_search.PatternError as error:
        parser.error(str(error))
    if matcher is None:
        parser.error("give a PATTERN, or one or more -e PATTERN")
    return matcher


def _load(path: Path, read: Callable[[Path], list[search_items.Item]], problems: list[str]) -> list[search_items.Item]:
    """Return the items read from path; a missing file has none, and an unreadable one is a problem."""
    if not path.is_file():
        return []
    try:
        return read(path)
    except (FleetError, OSError) as error:
        problems.append(str(error))
        return []


def _items(place: search_places.Place, source: str, problems: list[str]) -> list[search_items.Item]:
    """Return every item of one source in one place."""
    if source == "decision":
        return _load(place.decisions, search_items.decisions, problems)
    if source == "todos":
        return _load(place.board, search_items.tasks, problems)
    if source == "worklog":
        return [item for path in search_items.worklog_files(place.worklog)
                for item in _load(path, search_items.day, problems)]
    senders = [*place.inboxes, mail.DAEMON]
    found = []
    for agent, inbox in place.inboxes.items():
        try:
            found.extend(search_items.messages(inbox, agent, senders))
        except (FleetError, OSError) as error:
            problems.append(str(error))
    return found


def _search(scope: search_places.Scope, sources: list[str], matcher: text_search.Matcher,
            context: int) -> tuple[list[search_rank.Hit], list[str]]:
    """Return every hit of the sources in the places of scope, in rank order, and the problems met reading them."""
    problems = list(scope.problems)
    hits = []
    for place in scope.places:
        for source in sources:
            hits.extend(hit for item in _items(place, source, problems)
                        if (hit := search_rank.examine(matcher, place.fleet, item, context)) is not None)
    return search_rank.ranked(hits), problems


def _document(args: argparse.Namespace, scope: search_places.Scope, sources: list[str], matcher: text_search.Matcher,
              hits: list[search_rank.Hit]) -> tuple[dict, str]:
    """Return what to print and its summary text, for -c, -l, or the full listing."""
    if args.count:
        counts = {source: sum(hit.item.source == source for hit in hits) for source in sources}
        return {"counts": counts}, f"{len(hits)} hits"
    if args.files_with_matches:
        many = len(scope.places) > 1
        return ({"hits": [f"{hit.fleet}/{hit.item.source}:{hit.item.ref}" if many
                          else f"{hit.item.source}:{hit.item.ref}" for hit in hits]}, f"{len(hits)} hits")
    shown = hits[:args.limit]
    omitted = len(hits) - len(shown)
    document: dict = {"fleets": [place.fleet for place in scope.places], "sources": sources,
                      "patterns": list(matcher.options.patterns), "hits": [search_rank.card(hit) for hit in shown]}
    if omitted:
        document["omitted"] = omitted
    text = f"{len(hits)} hits" + (f"; {omitted} left out by --limit; rerun without it" if omitted else "")
    return document, text if hits else "no hits"


def main(argv: list[str], io: Io) -> int:
    """Run one search; exit 0 on success, 1 when a fleet or file could not be read, 2 on a usage error."""
    parser = build_parser()
    args = cli_tolerance.parse(parser, argv)
    try:
        matcher = _matcher(parser, args)
        sources = _sources(parser, args.source)
        cli_tolerance.arguments_checked()
        scope = search_places.resolve(io.env, io.cwd, config_flag=args.config, fleets=args.fleet or [],
                                      all_fleets=args.all_fleets)
        hits, problems = _search(scope, sources, matcher, args.context)
        document, text = _document(args, scope, sources, matcher, hits)
    except (cli_tolerance.ToolError, OSError) as error:
        print(f"Error: {error}", file=io.err)
        return EXIT_ERROR
    document = {**({"problems": problems} if problems else {}), **document}
    line = cli_tolerance.output.summary(text + (f"; {len(problems)} problems" if problems else ""))
    cli_tolerance.output.emit(f"{yaml_lite.dumps(document)}{line}\n", io.out, io.err, "fleet_search.py", io.env)
    return EXIT_ERROR if problems else 0
