"""Configuration places shared by the loader and the setup report."""

import importlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

config_paths = importlib.import_module("config_paths")
CONFIG_NAME = "fleet-config.yaml"
FLEETS_NAME = "fleets.yaml"


@dataclass(frozen=True)
class ConfigPlaces:
    """Existing user, tracked, and obsolete configuration files; obsolete files are never read."""

    user: tuple[Path, ...]
    tracked: tuple[Path, ...]
    old: tuple[Path, ...]


def config_places(env: Mapping[str, str], work_root: Path) -> ConfigPlaces:
    """List files for diagnostics without selecting or reading their contents."""
    def existing(folder: Path) -> tuple[Path, ...]:
        return tuple(folder / name for name in (CONFIG_NAME, FLEETS_NAME) if (folder / name).is_file())
    old = (work_root / CONFIG_NAME, work_root / "agent_files" / CONFIG_NAME)
    return ConfigPlaces(existing(config_paths.folder(env)), existing(work_root / "agents"),
                        tuple(path for path in old if path.is_file()))
