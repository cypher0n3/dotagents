"""Workspace-scoped registration for tools that already read Herdr's live agent list."""

from collections.abc import Iterable, Mapping
from typing import TextIO

from fleet_config.registration import register

from . import fleet_config
from .errors import FleetError
from .herdr import Herdr


def fleet_workspace(config: fleet_config.FleetConfig, *, env: Mapping[str, str], fleet: str | None,
                    herdr: Herdr) -> str:
    """Return the fleet's workspace ID without guessing from the live agents, empty when none resolves.

    A selected fleet resolves by its workspace label; only with none selected does HERDR_WORKSPACE_ID count.
    """
    if config.project_path is None:
        return ""
    selected = config.fleet_name or fleet
    if not selected:
        return env.get("HERDR_WORKSPACE_ID", "")
    try:
        return herdr.workspace_ids().get(selected.casefold(), "")
    except FleetError:
        return ""


def sync(config: fleet_config.FleetConfig, rows: Iterable[Mapping], *, env: Mapping[str, str], fleet: str | None,
         herdr: Herdr, notes: TextIO | None = None, dry_run: bool = False) -> fleet_config.FleetConfig:
    """Resolve the fleet workspace, then register its persistent seats."""
    workspace = fleet_workspace(config, env=env, fleet=fleet, herdr=herdr)
    return register(config, rows, {workspace} if workspace else set(), notes, dry_run=dry_run)
