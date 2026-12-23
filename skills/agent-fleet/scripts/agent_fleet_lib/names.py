"""Name rules shared by the fleet tools (spec: Fleet Monitor Daemon, typed line)."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

from . import cli_tolerance, fleet_config, workroot
from .errors import FleetError

# The tool-wide synonym every fleet tool accepts (docs/specs/cli-tolerance.md).
FLEET_SYNONYMS = {"--fleet-name": "--fleet"}

NAME_PATTERN = fleet_config.names.NAME_PATTERN


def is_safe_name(name: str) -> bool:
    """Return whether name matches [a-z][a-z0-9_-]{0,31} exactly."""
    return bool(NAME_PATTERN.fullmatch(name))


def require_name(label: str, name: str) -> str:
    """Return name, or raise FleetError when it breaks the name rule."""
    if not is_safe_name(name):
        raise FleetError(f"{label} {name!r} must match [a-z][a-z0-9_-]{{0,31}}")
    return name


class NoFleetName(FleetError):
    """No --fleet, no $FLEET_MONITOR_FLEET, and no fleet key in the work root's configuration."""


def require_fleet(flag: str | None, env: Mapping[str, str], cwd: Path | None = None) -> str:
    """Return the fleet name as fleet_name finds it, or raise FleetError naming --fleet and the variable."""
    return fleet_name(flag, env, cwd)[0]


def fleet_name(flag: str | None, env: Mapping[str, str], cwd: Path | None = None) -> tuple[str, Path | None]:
    """Return the fleet name and the configuration file it came from (spec: fleet-config.md, Fleet Name).

    The order is --fleet, $FLEET_MONITOR_FLEET, then the fleet key of the configuration found from cwd.
    """
    name, source = flag or env.get("FLEET_MONITOR_FLEET", ""), None
    if not name:
        name, source = _work_root_fleet(env, cwd)
    if not name:
        raise NoFleetName("no fleet name: pass --fleet or set FLEET_MONITOR_FLEET")
    return require_name("fleet", name), source


def _work_root_fleet(env: Mapping[str, str], cwd: Path | None) -> tuple[str, Path | None]:
    """Return the fleet key of the configuration found from cwd and its file, or ("", None) when it names none.

    cwd None means the process's folder; a folder that cannot be read, such as a deleted one, names none.
    """
    try:
        cwd = Path.cwd() if cwd is None else cwd
    except OSError:
        return "", None
    try:
        config = workroot.config_for(env, cwd)
    except FleetError as error:
        if isinstance(error.__cause__, fleet_config.FleetSelectionError):
            return "", None
        raise
    return config.fleet or "", config.project_path


def default_fleet(parser: cli_tolerance.TolerantParser, args: argparse.Namespace, env: Mapping[str, str],
                  err: TextIO, exit_code: int, *, cwd: Path | None = None) -> None:
    """Fill a missing --fleet as fleet_name finds it and report it; with none, a usage error with exit_code."""
    if args.fleet:
        return
    fleet, source = env.get("FLEET_MONITOR_FLEET", ""), None
    if not fleet:
        try:
            fleet, source = _work_root_fleet(env, cwd)
        except FleetError as error:
            parser.error(str(error), exit_code)
    if not fleet:
        parser.error("the following arguments are required: --fleet", exit_code)
    args.fleet = fleet
    cli_tolerance.note_default(err, "--fleet", fleet if source is None else f"{fleet} from the fleet key of {source}")
