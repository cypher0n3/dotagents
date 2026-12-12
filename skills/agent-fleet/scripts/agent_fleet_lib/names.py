"""Name rules shared by the fleet tools (spec: Leader-Wake Daemon, typed line)."""

from __future__ import annotations

import re
from collections.abc import Mapping

from .errors import FleetError

NAME_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,31}")


def is_safe_name(name: str) -> bool:
    """Return whether name matches [a-z][a-z0-9_-]{0,31} exactly."""
    return bool(NAME_PATTERN.fullmatch(name))


def require_name(label: str, name: str) -> str:
    """Return name, or raise FleetError when it breaks the name rule."""
    if not is_safe_name(name):
        raise FleetError(f"{label} {name!r} must match [a-z][a-z0-9_-]{{0,31}}")
    return name


def require_fleet(flag: str | None, env: Mapping[str, str]) -> str:
    """Return the fleet name from --fleet or $LEADER_WAKE_FLEET, or raise FleetError naming both when neither is set."""
    name = flag or env.get("LEADER_WAKE_FLEET", "")
    if not name:
        raise FleetError("no fleet name: pass --fleet or set LEADER_WAKE_FLEET")
    return require_name("fleet", name)
