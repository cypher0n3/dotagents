"""TolerantParser and parse: the parser class and the argument rewrite of the tolerant CLI."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from typing import Any, NoReturn

from .example import build_example
from .rewrite import rewrite, scan
from .values import fold_choice


class TolerantParser(argparse.ArgumentParser):
    """An ArgumentParser that folds choices and reports usage errors with a corrected example."""

    def __init__(self, *args: Any, synonyms: Mapping[str, str] | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **{**kwargs, "allow_abbrev": False})
        self.synonyms = dict(synonyms or {})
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
    for level in levels:
        level.root = parser
        level.fold_choices()
    end = tokens.index("--") if "--" in tokens else len(tokens)
    parser.vector = rewrite(parser, levels, tokens[:end]) + tokens[end:]
    return parser.parse_args(parser.vector)
