"""Paths of the agents/ layout and the configuration places, as the drafts define them.

Specs: docs/draft_specs/agents-folder-layout.md and docs/draft_specs/peer-agents.md (Layout).
The shared reader owns folder discovery and configuration places.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import config_paths, fleet_config

AGENTS = "agents"
DATA = "_data"
LANE_MARK = "+"
DATA_MARK = "_"
CONFIG_NAME = "fleet-config.yaml"
FLEETS_NAME = "fleets.yaml"
# Where a fleet-config.yaml lived before the agents/ layout; nothing reads a file there now.
OLD_PLACES = (CONFIG_NAME, f"agent_files/{CONFIG_NAME}")


@dataclass(frozen=True)
class Folder:
    """One agent folder on disk, with its lane when it sits in a lane folder."""

    path: Path
    lane: str | None


@dataclass
class Layout:
    """The agents/ folders of one work root."""

    work_root: Path
    config: fleet_config.FleetConfig
    folders: dict[str, Folder] = field(default_factory=dict)
    lanes: dict[str, Path] = field(default_factory=dict)

    @property
    def agents_dir(self) -> Path:
        """Return agents/ under the work root."""
        return self.config.root_dir()

    @property
    def data_dir(self) -> Path:
        """Return agents/_data/."""
        return self.config.data_dir()

    def agent_folder(self, name: str, lane: str | None) -> Path:
        """Return the folder an agent has on disk, else where it belongs: agents/+<lane>/<name>/ or agents/<name>/."""
        found = self.folders.get(name.lower())
        if found is not None:
            return found.path
        home = self.config.home(name)
        return home.parent / f"{LANE_MARK}{lane.lower()}" / home.name if lane else home

    def relative(self, path: Path) -> str:
        """Return path relative to the work root, with a trailing slash."""
        return path.relative_to(self.work_root).as_posix() + "/"


def _subfolders(directory: Path) -> list[Path]:
    """Return the folders directly in directory, sorted; none when it cannot be read."""
    try:
        return sorted(entry for entry in directory.iterdir() if entry.is_dir())
    except OSError:
        return []


def layout_for(work_root: Path, config: fleet_config.FleetConfig | None = None) -> Layout:
    """Walk agents/: one level for agent folders, and one level inside each + folder for peers."""
    config = config or fleet_config.FleetConfig(work_root)
    layout = Layout(work_root, config)
    for name, home in config.agents():
        lane = fleet_config.lanes.lane_for(config, name)
        layout.folders[name.lower()] = Folder(home, lane)
        if lane:
            layout.lanes[lane] = config.lane_dir(name)
    for folder in _subfolders(config.root_dir()):
        if folder.name.startswith(LANE_MARK):
            lane = folder.name[1:].casefold()
            fleet_config.names.require_name(lane)
            layout.lanes[lane] = folder
    return layout


def find_work_root(env: Mapping[str, str], cwd: Path) -> Path | None:
    """Return AGENT_WORK_ROOT, else the nearest folder at or above cwd that holds agents/."""
    if env.get("AGENT_WORK_ROOT"):
        return Path(env["AGENT_WORK_ROOT"]).expanduser().resolve()
    return next((folder.resolve() for folder in (cwd, *cwd.parents) if (folder / AGENTS).is_dir()), None)


def user_config_dir(env: Mapping[str, str]) -> Path:
    """Return ${XDG_CONFIG_HOME:-~/.config}/agent-fleet/."""
    return config_paths.folder(env)


ConfigPlaces = fleet_config.ConfigPlaces
config_places = fleet_config.config_places
