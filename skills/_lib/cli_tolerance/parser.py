"""TolerantParser and parse: the parser class and the argument rewrite of the tolerant CLI."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from typing import Any, NoReturn

from .example import build_example
from .mode import MODE
from .input_help import add_input_help
from .rewrite import rewrite, scan
from .values import fold_choice


INPUT_SWITCH = "--input"


class ParserCaptured(BaseException):
    """Raised by parse in capture mode, carrying the tool's root parser; never seen by the tool."""

    def __init__(self, parser: TolerantParser) -> None:
        super().__init__("parser captured")
        self.parser = parser


class ParseChecked(BaseException):
    """Raised by parse in check mode once the vector parsed, so the tool runs nothing."""


class TolerantParser(argparse.ArgumentParser):
    """An ArgumentParser that folds choices and reports usage errors with a corrected example."""

    def __init__(self, *args: Any, synonyms: Mapping[str, str] | None = None, checks_after_parse: bool = False,
                 input_example: str = "", stray_switch: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **{**kwargs, "allow_abbrev": False})
        self.synonyms = dict(synonyms or {})
        self.input_example = input_example
        # The switch a usage error's example moves this command's unrecognised positional words behind.
        self.stray_switch = stray_switch
        # The tool checks its arguments after parse and then calls arguments_checked, which a batch check stops at.
        self.checks_after_parse = checks_after_parse
        # Set by parse: the root parser, and on it the rewritten vector that usage errors quote.
        self.root: TolerantParser = self
        self.vector: list[str] = []
        self._folded = False

    def subcommands(self) -> dict[str, TolerantParser]:
        """Return this parser's command names mapped to their parsers."""
        for action in self._actions:
            if action.nargs == argparse.PARSER:
                return dict(action.choices)
        return {}

    def positionals(self) -> list[argparse.Action]:
        """Return this parser's positional arguments in declaration order, without the command action."""
        return [action for action in self._actions if not action.option_strings and action.nargs != argparse.PARSER]

    def declares(self, switch: str) -> bool:
        """Return whether this parser itself declares switch."""
        return switch in self._option_string_actions

    def action_for(self, switch: str) -> argparse.Action:
        """Return the action of a switch this parser declares."""
        return self._option_string_actions[switch]

    def arity(self, switch: str) -> tuple[int, int]:
        """Return the least and most values the declared switch takes."""
        nargs = self._option_string_actions[switch].nargs
        if nargs is None:
            return 1, 1
        if isinstance(nargs, int):
            return nargs, nargs
        return {"?": (0, 1), "*": (0, sys.maxsize)}.get(nargs, (1, sys.maxsize))

    def action_named(self, name: str) -> argparse.Action | None:
        """Return the action argparse names name in its messages."""
        for action in self._actions:
            if _action_name(action) == name:
                return action
        return None

    def fold_choices(self) -> None:
        """Wrap the type of every action with choices, apart from the command action, in fold_choice."""
        if self._folded:
            return
        self._folded = True
        for action in self._actions:
            if action.choices is None or action.nargs == argparse.PARSER:
                continue
            fold, original = fold_choice(action.choices), action.type
            action.type = fold if original is None else _compose(original, fold)

    def error(self, message: str, exit_code: int = 2) -> NoReturn:
        """Write the located command's usage line, the message, and a corrected example to stderr, then exit."""
        path = scan(self.root, tree(self.root), self.root.vector)[0]
        path[-1].print_usage(sys.stderr)
        sys.stderr.write(f"{path[-1].prog}: error: {message}\n")
        sys.stderr.write(f"Example: {build_example(path, message)}\n")
        self.exit(exit_code)


def _compose(original: Any, fold: Any) -> Any:
    """Return a type callable that folds the case first, then applies the action's own type."""
    return lambda value: original(fold(value))


def _action_name(action: argparse.Action) -> str:
    """Return the name argparse gives action in its error messages."""
    if action.option_strings:
        return "/".join(action.option_strings)
    if action.metavar not in (None, argparse.SUPPRESS):
        return str(action.metavar)
    return action.dest


def tree(parser: TolerantParser) -> list[TolerantParser]:
    """Return parser and every parser below it, each once."""
    found: dict[int, TolerantParser] = {}
    stack = [parser]
    while stack:
        current = stack.pop()
        if id(current) not in found:
            found[id(current)] = current
            stack.extend(current.subcommands().values())
    return list(found.values())


def parse(parser: TolerantParser, argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Rewrite argv as docs/specs/cli-tolerance.md orders, keep the result, and parse it."""
    tokens = list(sys.argv[1:] if argv is None else argv)
    levels = tree(parser)
    add_input_help(parser)
    if not parser.declares(INPUT_SWITCH):
        # run_with_input reads it before parsing (cli-tolerance.md, Giving Input); declared so --help lists it.
        parser.add_argument(INPUT_SWITCH, metavar="FILE",
                            help="Read subcommands and options from a YAML or JSON file, or - for standard input")
    for level in levels:
        level.root = parser
        level.fold_choices()
    if MODE.get() == "capture":
        raise ParserCaptured(parser)
    end = tokens.index("--") if "--" in tokens else len(tokens)
    parser.vector = rewrite(parser, levels, tokens[:end]) + tokens[end:]
    args = parser.parse_args(parser.vector)
    if MODE.get() == "check" and not parser.checks_after_parse:
        raise ParseChecked()
    return args


def arguments_checked() -> None:
    """Mark the end of a tool's own argument checks; a batch's check pass stops the tool here, before it acts."""
    if MODE.get() == "check":
        raise ParseChecked()
