"""Workspace-scoped registration for tools that already read Herdr's live agent list."""

from collections.abc import Iterable, Mapping
from typing import TextIO

from fleet_config.registration import register

from . import fleet_config
from .errors import FleetError
from .herdr import Herdr


def sync(config: fleet_config.FleetConfig, rows: Iterable[Mapping], *, env: Mapping[str, str], fleet: str | None,
         herdr: Herdr, notes: TextIO | None = None, dry_run: bool = False) -> fleet_config.FleetConfig:
    """Resolve the fleet workspace without guessing from the live agents, then register its persistent seats."""
    if config.project_path is None:
        return config
    selected = config.fleet_name or fleet
    if selected:
        try:
            workspace = herdr.workspace_ids().get(selected.casefold(), "")
        except FleetError:
            return config
    else:
        workspace = env.get("HERDR_WORKSPACE_ID", "")
    return register(config, rows, {workspace} if workspace else set(), notes, dry_run=dry_run)
