"""Work-root and fleet-configuration resolution shared by every fleet tool (spec: fleet-config.md, Q14)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from . import fleet_config
from .errors import FleetError


def config_for(env: Mapping[str, str], cwd: Path, flag: str | None = None,
               work_root: Path | None = None) -> fleet_config.FleetConfig:
    """Return the fleet configuration, as fleet_config.load finds it, with errors as FleetError."""
    try:
        return fleet_config.load(env, cwd, flag, work_root)
    except fleet_config.FleetConfigError as error:
        raise FleetError(str(error)) from error


def resolve_config(env: Mapping[str, str], cwd: Path, flag: str | None = None) -> fleet_config.FleetConfig:
    """Return the fleet configuration of the work root: AGENT_WORK_ROOT when set, else found walking up from cwd."""
    config = config_for(env, cwd, flag)
    if config.work_root is None:
        raise FleetError(f"no work root: AGENT_WORK_ROOT is not set and no {fleet_config.CONFIG_NAME} or "
                         f"{config.root}/ found above {cwd}")
    return config


def resolve_work_root(env: Mapping[str, str], cwd: Path) -> Path:
    """Return the work root that resolve_config finds."""
    return resolve_config(env, cwd).require_work_root()
