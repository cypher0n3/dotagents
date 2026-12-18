"""Agent and lane names shared by configuration and fleet tools."""

import re
from collections.abc import Callable, Iterable
from typing import TypeVar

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


def require_name(name: str) -> None:
    """Refuse a config name that cannot be one agent or lane directory component."""
    if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name.lower()):
        raise FleetConfigError(f"name {name!r} must match {NAME_PATTERN.pattern}")


def require_agent_name(name: str) -> None:
    """Refuse names reserved for the monitor or the operator, in any fleet."""
    if name.casefold() == "fleet-monitor" or name.casefold().startswith("operator"):
        raise FleetConfigError(f"agent name {name!r} is reserved")
