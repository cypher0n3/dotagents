"""Read fleet-config.yaml and resolve the fleet file layout, standard library only.

docs/specs/fleet-config.md is the contract; the agent-fleet and decision-log skills both read through here.
"""

from __future__ import annotations

from .layout import FleetConfigError
from .loader import CONFIG_NAME, FleetConfig, load

__all__ = ["CONFIG_NAME", "FleetConfig", "FleetConfigError", "load"]
