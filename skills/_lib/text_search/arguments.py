"""The command-line switches of the matcher, shared by every tool that searches."""

from __future__ import annotations

import argparse

from .matcher import Matcher, Options

SEARCH_HELP = ("Regular expression (Python re) to find, ignoring case when it has no capital letter; repeat it for "
               "any of several")


def add_arguments(parser: argparse.ArgumentParser, names: tuple[str, ...] = ("--search", "-e", "--regexp"),
                  help_text: str = SEARCH_HELP) -> None:
    """Add the pattern switch under names, stored as `search`, and the rg matching switches to parser."""
    parser.add_argument(*names, dest="search", action="append", metavar="PATTERN", help=help_text)
    parser.add_argument("-F", "--fixed-strings", action="store_true", help="Read each pattern as plain text")
    parser.add_argument("-i", "--ignore-case", dest="case", action="store_const", const="ignore",
                        help="Ignore case")
    parser.add_argument("-s", "--case-sensitive", dest="case", action="store_const", const="sensitive",
                        help="Match case")
    parser.add_argument("-S", "--smart-case", dest="case", action="store_const", const="smart",
                        help="Ignore case unless a pattern has a capital letter (the default)")
    parser.add_argument("-w", "--word-regexp", action="store_true", help="Match only whole words")
    parser.add_argument("-x", "--line-regexp", action="store_true", help="Match only whole lines")
    parser.add_argument("-v", "--invert-match", action="store_true", help="Select the items that match no pattern")
    parser.add_argument("-U", "--multiline", action="store_true", help="Let a match span lines")


def from_args(args: argparse.Namespace, extra: tuple[str, ...] = ()) -> Matcher | None:
    """Return the matcher the parsed switches ask for, or None when no pattern was given.

    extra holds patterns the tool took some other way, such as a positional one.
    Raises PatternError for an invalid pattern.
    """
    patterns = (*extra, *(args.search or ()))
    if not patterns:
        return None
    return Matcher(Options(patterns, args.fixed_strings, args.case or "smart", args.word_regexp, args.line_regexp,
                           args.invert_match, args.multiline))
