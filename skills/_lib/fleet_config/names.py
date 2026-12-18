"""Agent and lane names shared by configuration and fleet tools."""

import re

from .layout import FleetConfigError

NAME_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,31}")


def require_name(name: str) -> None:
    """Refuse a config name that cannot be one agent or lane directory component."""
    if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name.lower()):
        raise FleetConfigError(f"name {name!r} must match {NAME_PATTERN.pattern}")


def require_agent_name(name: str) -> None:
    """Refuse names reserved for the monitor or the operator, in any fleet."""
    if name.casefold() == "fleet-monitor" or name.casefold().startswith("operator"):
        raise FleetConfigError(f"agent name {name!r} is reserved")
