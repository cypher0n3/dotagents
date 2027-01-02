"""Value rules of the tolerant CLI: case folding, timestamps, and the derived-default note."""

from __future__ import annotations

import argparse
import difflib
import re
import sys
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, TextIO

from .mode import in_check_pass

_TIMESTAMP = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,9})?)?"
    r"(?:(?P<utc>[Zz])|(?P<sign>[+-])(?P<hours>\d{2}):?(?P<minutes>\d{2})|\+(?P<plus_hours>\d{2}))?")

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def fold_choice(choices: Sequence[Any]) -> Callable[[str], Any]:
    """Return a type callable that maps a value to the one choice equal to it ignoring case."""
    def fold(value: str) -> Any:
        if value in choices:
            return value
        matches = [choice for choice in choices if isinstance(choice, str) and choice.casefold() == value.casefold()]
        if len(matches) > 1:
            raise argparse.ArgumentTypeError(
                f"ambiguous choice: {value!r} could match {', '.join(repr(match) for match in matches)}")
        if not matches:
            return value
        note_fix(sys.stderr, f"read {value} as {matches[0]}")
        return matches[0]
    return fold


def fold_letter(value: str) -> str:
    """Upper-case a value of ASCII letters, or the letters after the last `:` of `<prefix>:<letters>`."""
    prefix, separator, letters = value.rpartition(":")
    if not (letters.isascii() and letters.isalpha()):
        return value
    folded = prefix + separator + letters.upper()
    if folded != value:
        note_fix(sys.stderr, f"read {value} as {folded}")
    return folded


def parse_timestamp(text: str) -> datetime | None:
    """Return the moment text names, in UTC, or None when text is not an accepted timestamp form."""
    text = text.strip()
    match = _TIMESTAMP.fullmatch(text)
    try:
        if match is None:
            return _iso_timestamp(text)
        year, month, day, hour, minute, second = (int(part or 0) for part in match.groups()[:6])
        zone = timezone(_offset(match))
        return datetime(year, month, day, hour, minute, second, tzinfo=zone).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _iso_timestamp(text: str) -> datetime | None:
    """Return a moment datetime.fromisoformat accepts, so no form valid before is refused; a time part is required."""
    if not any(separator in text[8:] for separator in "Tt "):
        return None
    if re.search(r"[.,](?!\d)", text):  # Python 3.13 and older accept a fraction mark with no digits.
        return None
    moment = datetime.fromisoformat(text)
    return moment.replace(microsecond=0, tzinfo=moment.tzinfo or timezone.utc).astimezone(timezone.utc)


def _offset(match: re.Match[str]) -> timedelta:
    """Return the UTC offset the timestamp match names; no zone is UTC."""
    if match["plus_hours"]:
        return timedelta(hours=int(match["plus_hours"]))
    if not match["sign"]:
        return timedelta(0)
    minutes = int(match["minutes"])
    if minutes > 59:
        raise ValueError("offset minutes out of range")
    offset = timedelta(hours=int(match["hours"]), minutes=minutes)
    return -offset if match["sign"] == "-" else offset


def normalise_timestamp(parser: Any, args: argparse.Namespace, switch: str) -> None:
    """Replace a timestamp switch's value with its UTC form, noting the change, or report a usage error (exit 1).

    A date alone is the start of that UTC day.
    """
    dest = switch[2:].replace("-", "_")
    text = getattr(args, dest)
    moment = parse_timestamp(f"{text.strip()}T00:00:00Z" if _DATE.fullmatch(text.strip()) else text)
    if moment is None:
        parser.error(f"argument {switch}: invalid timestamp {text!r}: use a timestamp such as YYYY-MM-DDTHH:MM:SSZ", 1)
    value = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    if value != text:
        note_default(sys.stderr, switch, value)
        setattr(args, dest, value)


def normalise_past_timestamp(parser: Any, args: argparse.Namespace, switch: str, now: datetime) -> None:
    """Normalise a switch that dates a backdated record: a timestamp, or a date for the start of that UTC day.

    A time after now is a usage error (exit 1).
    """
    dest = switch[2:].replace("-", "_")
    text = getattr(args, dest)
    normalise_timestamp(parser, args, switch)
    if parse_timestamp(getattr(args, dest)) > now:
        parser.error(f"argument {switch}: invalid timestamp {text!r}: it is in the future", 1)


def note_default(stream: TextIO, switch: str, value: object) -> bool:
    """Write the one line that reports a defaulted or normalised switch value; return whether it was written."""
    return note_fix(stream, f"defaulted {switch} to {value}")


def note_fix(stream: TextIO, text: str) -> bool:
    """Write the one line that reports any other fix of the caller's input, except in a batch's check pass, whose
    notes the real run writes; return whether it was written."""
    if in_check_pass():
        return False
    print(f"Note: {text}", file=stream)
    return True


# The least difflib ratio at which a value counts as a slip of a choice (spec: cli-tolerance.md, Choice Slips).
SLIP_RATIO = 0.75


def correct_choice(value: str, choices: Sequence[str], stream: TextIO, what: str) -> str | None:
    """Return the choice value names, noting a fix; None when no choice is close; ValueError for a tie."""
    if value in choices:
        return value
    folded = value.casefold()
    found = next((choice for choice in choices if choice.casefold() == folded), None)
    if found is None:
        found = _closest(folded, choices, what, value)
    if found is not None:
        note_fix(stream, f"read {value} as {found}")
    return found


def _closest(folded: str, choices: Sequence[str], what: str, value: str) -> str | None:
    """Return the one choice with the highest ratio of at least SLIP_RATIO; raise ValueError for a tie."""
    ratios = {choice: difflib.SequenceMatcher(a=folded, b=choice.casefold()).ratio() for choice in choices}
    best = max(ratios.values(), default=0.0)
    if best < SLIP_RATIO:
        return None
    tied = [choice for choice, ratio in ratios.items() if ratio == best]
    if len(tied) > 1:
        raise ValueError(f"ambiguous {what} '{value}': could be {' or '.join(tied)}")
    return tied[0]


def takes_mapping(parse: Callable[[str], Any]) -> Callable[[str], Any]:
    """Mark a switch type as taking a mapping, which command input passes to it as JSON text (spec: Document Shape)."""
    def wrapped(value: str) -> Any:
        return parse(value)
    wrapped.takes_mapping = True  # type: ignore[attr-defined]
    wrapped.__name__ = getattr(parse, "__name__", "value")
    return wrapped


_ESCAPED_BREAK = re.compile(r"(?<!\\)\\n")
_BREAK_RUN = re.compile(r"[ \t]*[\r\n][\r\n \t]*")


def read_escaped_breaks(switch: str, value: str, stream: TextIO) -> str:
    """Return value with each unescaped backslash-n read as a line feed, reporting the fix once."""
    converted = _ESCAPED_BREAK.sub("\n", value)
    if converted != value:
        note_fix(stream, f"read \\n in {switch} as a line break")
    return converted


def fold_breaks(value: str) -> str:
    """Return value with each run of line breaks, and the spaces and tabs beside it, replaced by ` / `."""
    def separator(match: re.Match[str]) -> str:
        # A run at either end of the value is dropped rather than turned into a separator.
        return "" if not match.start() or match.end() == len(value) else " / "
    return _BREAK_RUN.sub(separator, value)
