"""Workspace-scoped registration for tools that already read Herdr's live agent list."""

import sys
from collections.abc import Iterable, Mapping
from typing import TextIO

from fleet_config.registration import register

from . import fleet_config
from .errors import FleetError
from .herdr import Herdr


def fleet_workspaces(config: fleet_config.FleetConfig, *, env: Mapping[str, str], fleet: str | None,
                     herdr: Herdr, notes: TextIO) -> dict[str, str]:
    """Return each resolved fleet workspace's ID mapped to its label, without guessing from the live agents.

    A selected fleet resolves the labels of its `workspaces` key, else its own name, case-insensitively; a listed
    label no herdr workspace carries is noted by name and skipped, and the default name is skipped silently.
    Only with no fleet selected and no list does HERDR_WORKSPACE_ID count, as its own label.
    """
    if config.project_path is None:
        return {}
    labels = config.workspaces or tuple(filter(None, (config.fleet_name or fleet,)))
    if not labels:
        caller = env.get("HERDR_WORKSPACE_ID", "")
        return {caller: caller} if caller else {}
    try:
        found, missing = fleet_config.resolve_labels(labels, herdr.workspaces())
    except FleetError:
        return {}
    for label in missing if config.workspaces else ():
        print(f"Note: herdr workspace {label} not found", file=notes)
    return found


def register_in(config: fleet_config.FleetConfig, rows: Iterable[Mapping], workspaces: Mapping[str, str],
                notes: TextIO, *, dry_run: bool = False) -> fleet_config.FleetConfig:
    """Register the persistent seats of the resolved workspaces, refusing a name found in two of them."""
    rows = list(rows)
    fleet_config.refuse_duplicate(rows, workspaces)
    return register(config, rows, set(workspaces), notes, dry_run=dry_run)


def sync(config: fleet_config.FleetConfig, rows: Iterable[Mapping], *, env: Mapping[str, str], fleet: str | None,
         herdr: Herdr, notes: TextIO | None = None, dry_run: bool = False) -> fleet_config.FleetConfig:
    """Resolve the fleet workspaces, then register their persistent seats."""
    notes = notes if notes is not None else sys.stderr
    workspaces = fleet_workspaces(config, env=env, fleet=fleet, herdr=herdr, notes=notes)
    return register_in(config, rows, workspaces, notes, dry_run=dry_run)
