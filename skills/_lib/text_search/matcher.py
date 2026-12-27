"""The matcher: Options in, a compiled Matcher out, answering whether a text holds a match and where."""

from __future__ import annotations

import re
from dataclasses import dataclass

from cli_tolerance import ToolError

CASE_MODES = ("smart", "ignore", "sensitive")
_ESCAPE = re.compile(r"\\.", re.DOTALL)


class PatternError(ToolError):
    """A pattern that is not valid, or a search with no pattern."""


@dataclass(frozen=True)
class Options:
    """What a search asks for; every field is one rg option (-e, -F, -i/-s/-S, -w, -x, -v, -U)."""

    patterns: tuple[str, ...] = ()
    fixed: bool = False
    case: str = "smart"
    word: bool = False
    line: bool = False
    invert: bool = False
    multiline: bool = False


@dataclass(frozen=True)
class Match:
    """One match, as the 1-based first and last line it covers."""

    first: int
    last: int


@dataclass(frozen=True)
class Line:
    """One line of a text, numbered from 1, and whether a match covers it (else it is context)."""

    number: int
    text: str
    matched: bool


def ignores_case(options: Options) -> bool:
    """Return whether options match without regard to case: -i, or smart case with no uppercase letter.

    Smart case reads the patterns as typed, leaving out each regex escape such as `\\W`, which is no capital.
    """
    if options.case != "smart":
        return options.case == "ignore"
    shown = options.patterns if options.fixed else [_ESCAPE.sub("", pattern) for pattern in options.patterns]
    return not any(char.isupper() for pattern in shown for char in pattern)


def _compile(options: Options) -> re.Pattern[str]:
    """Return the one expression that matches when any pattern does, with -w and -x wrapped around them all."""
    if not options.patterns:
        raise PatternError("no pattern given")
    if options.case not in CASE_MODES:
        raise PatternError(f"unknown case mode {options.case!r}; use one of {', '.join(CASE_MODES)}")
    parts = [re.escape(pattern) if options.fixed else pattern for pattern in options.patterns]
    flags = re.MULTILINE | (re.IGNORECASE if ignores_case(options) else 0)
    for pattern, part in zip(options.patterns, parts):
        try:
            re.compile(part, flags)
        except re.error as error:
            raise PatternError(f"invalid pattern {pattern!r}: {error}") from error
    body = "|".join(f"(?:{part})" for part in parts)
    if options.word:
        body = rf"(?<!\w)(?:{body})(?!\w)"
    if options.line:
        body = rf"^(?:{body})$"
    return re.compile(body, flags)


class Matcher:
    """Matches texts against Options; it holds no state beyond the compiled expression."""

    def __init__(self, options: Options) -> None:
        self.options = options
        self._regex = _compile(options)

    def find(self, text: str) -> list[Match]:
        """Return every match in text, in order, ignoring -v; without -U each line is searched alone."""
        if self.options.multiline:
            return [Match(text.count("\n", 0, hit.start()) + 1,
                          text.count("\n", 0, max(hit.start(), hit.end() - 1)) + 1)
                    for hit in self._regex.finditer(text)]
        return [Match(number, number) for number, line in enumerate(text.split("\n"), 1)
                for _ in self._regex.finditer(line)]

    def accepts(self, text: str) -> bool:
        """Return whether text is wanted: it holds a match, or with -v it holds none."""
        return bool(self.find(text)) != self.options.invert

    def lines(self, text: str, context: int = 0) -> list[Line]:
        """Return the matched lines of text, each with context lines before and after; none under -v."""
        matched = {number for hit in self.find(text) for number in range(hit.first, hit.last + 1)}
        if self.options.invert:
            return []
        shown = {number for found in matched for number in range(found - context, found + context + 1)}
        rows = text.split("\n")
        return [Line(number, rows[number - 1], number in matched) for number in sorted(shown)
                if 1 <= number <= len(rows)]
