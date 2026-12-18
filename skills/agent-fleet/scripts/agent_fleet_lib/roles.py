"""Fleet-tool error handling for the shared role catalog."""

from __future__ import annotations

from pathlib import Path

from . import fleet_config
from .errors import FleetError


def load_roles(override: dict | None, project: Path | None = None) -> dict[str, dict]:
    """Read the shared validated role list, reporting a fleet-tool error on invalid data."""
    try:
        return fleet_config.load_roles(override, project)
    except fleet_config.FleetConfigError as error:
        raise FleetError(str(error)) from error
