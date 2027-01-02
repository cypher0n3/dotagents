"""Agent and lane names shared by configuration and fleet tools."""

import difflib
import re
import sys
from collections.abc import Callable, Iterable, Sequence
from typing import TextIO, TypeVar

from cli_tolerance import correct_choice, note_fix

from .layout import FleetConfigError

NAME_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,31}")
T = TypeVar("T")


def unique_named(items: Iterable[T], name: str, name_of: Callable[[T], str] = str,
                 error: type[Exception] = FleetConfigError) -> T | None:
    """Return the one item whose name equals name ignoring case, or None.

    Several matches differ only in case, so the name is ambiguous: raise error naming every spelling. A tool passes
    its own error type so its callers catch the refusal as they catch its other errors.
    """
    matches = [item for item in items if name_of(item).casefold() == name.casefold()]
    if len(matches) > 1:
        raise error(f"ambiguous agent names: {', '.join(name_of(item) for item in matches)}")
    return matches[0] if matches else None


def tidy_name(name: str, stream: TextIO | None = None) -> str:
    """Return name without surrounding whitespace, reporting the fix with `note_fix` (spec: cli-tolerance.md, Names)."""
    stripped = name.strip()
    if stripped != name:
        note_fix(stream or sys.stderr, f"read name {name!r} as {stripped!r}")
    return stripped


def resolve_agent(name: str, candidates: Sequence[str], error: type[Exception] = FleetConfigError,
                  stream: TextIO | None = None) -> str:
    """Return the one candidate name is a slip of, reporting the fix; else raise error naming the nearest candidates.

    The refusal never lists the whole roster (spec: cli-tolerance.md, Choice Slips).
    """
    try:
        found = correct_choice(name, candidates, stream or sys.stderr, "agent")
    except ValueError as tie:
        raise error(str(tie)) from tie
    if found is not None:
        return found
    near = difflib.get_close_matches(name.casefold(), [c.casefold() for c in candidates], n=3, cutoff=0.5)
    shown = [c for c in candidates if c.casefold() in near]
    hint = f"nearest: {', '.join(shown)}" if shown else "no agent is close; list agents with fleet_agents.py entry list"
    raise error(f"unknown agent {name!r}; {hint}")


def require_name(name: str) -> None:
    """Refuse a config name that cannot be one agent or lane directory component."""
    if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name.lower()):
        raise FleetConfigError(f"name {name!r} must match {NAME_PATTERN.pattern}")


def require_agent_name(name: str) -> None:
    """Refuse names reserved for the monitor or the operator, in any fleet."""
    if name.casefold() == "fleet-monitor" or name.casefold().startswith("operator"):
        raise FleetConfigError(f"agent name {name!r} is reserved")
