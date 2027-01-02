"""Read fleet-config.yaml and resolve the fleet file layout, standard library only.

docs/specs/fleet-config.md is the contract; the agent-fleet and decision-log skills both read through here.
"""

from __future__ import annotations

from .caller import Caller, inside_herdr, resolve as resolve_caller
from .discovery import ConfigPlaces, config_places
from .identity import Identity, fleet_name, resolve as resolve_identity, role_of
from .layout import FleetConfigError, FleetSelectionError
from .meta import MetaSettings
from .roles import load_roles
from .workspaces import DuplicateSeatError, refuse_duplicate, resolve_labels, workspace_id, workspace_of
from .name_repair import rename_key, repair_names
from .names import unique_named
from .tool import BOARD_TOOL, CONFIG_TOOL
from .context import ToolContext
from .captain import ROUTINE_WORK, captain_name, standalone_captain
from .loader import (CONFIG_NAME, FleetConfig, check_config_path, check_document, check_legacy, load,
                     prepare_inbox, workspace_labels, writable_path)

__all__ = ["BOARD_TOOL", "CONFIG_TOOL", "FleetSelectionError",
           "check_legacy", "CONFIG_NAME", "FleetConfig", "FleetConfigError", "check_config_path",
           "check_document", "load",
           "writable_path", "prepare_inbox", "workspace_labels", "DuplicateSeatError", "refuse_duplicate",
           "resolve_labels", "workspace_id", "workspace_of", "ConfigPlaces", "config_places",
           "MetaSettings", "load_roles", "fleet_name", "Identity", "resolve_identity", "role_of", "rename_key",
           "repair_names",
           "ToolContext",
           "unique_named", "ROUTINE_WORK", "captain_name", "standalone_captain", "Caller", "resolve_caller",
           "inside_herdr"]
