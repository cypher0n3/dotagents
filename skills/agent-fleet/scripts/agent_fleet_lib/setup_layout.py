"""Paths of the agents/ layout and the configuration places, as the drafts define them.

Specs: docs/draft_specs/agents-folder-layout.md and docs/draft_specs/peer-agents.md (Layout).
The shared reader fleet_config does not read this layout yet; layout_for and config_places are the functions it
replaces once it does.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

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
    folders: dict[str, Folder] = field(default_factory=dict)
    lanes: dict[str, Path] = field(default_factory=dict)

    @property
    def agents_dir(self) -> Path:
        """Return agents/ under the work root."""
        return self.work_root / AGENTS

    @property
    def data_dir(self) -> Path:
        """Return agents/_data/."""
        return self.agents_dir / DATA

    def agent_folder(self, name: str, lane: str | None) -> Path:
        """Return the folder an agent has on disk, else where it belongs: agents/+<lane>/<name>/ or agents/<name>/."""
        found = self.folders.get(name.lower())
        if found is not None:
            return found.path
        parent = self.agents_dir / f"{LANE_MARK}{lane.lower()}" if lane else self.agents_dir
        return parent / name.lower()

    def relative(self, path: Path) -> str:
        """Return path relative to the work root, with a trailing slash."""
        return path.relative_to(self.work_root).as_posix() + "/"


def _subfolders(directory: Path) -> list[Path]:
    """Return the folders directly in directory, sorted; none when it cannot be read."""
    try:
        return sorted(entry for entry in directory.iterdir() if entry.is_dir())
    except OSError:
        return []


def layout_for(work_root: Path) -> Layout:
    """Walk agents/: one level for agent folders, and one level inside each + folder for peers."""
    layout = Layout(work_root)
    for entry in _subfolders(layout.agents_dir):
        if entry.name.startswith(DATA_MARK):
            continue
        if not entry.name.startswith(LANE_MARK):
            layout.folders[entry.name.lower()] = Folder(entry, None)
            continue
        lane = entry.name[1:].lower()
        layout.lanes[lane] = entry
        for peer in _subfolders(entry):
            if not peer.name.startswith((DATA_MARK, LANE_MARK)):
                layout.folders[peer.name.lower()] = Folder(peer, lane)
    return layout


def find_work_root(env: Mapping[str, str], cwd: Path) -> Path | None:
    """Return AGENT_WORK_ROOT, else the nearest folder at or above cwd that holds agents/."""
    if env.get("AGENT_WORK_ROOT"):
        return Path(env["AGENT_WORK_ROOT"]).expanduser().resolve()
    return next((folder.resolve() for folder in (cwd, *cwd.parents) if (folder / AGENTS).is_dir()), None)


def user_config_dir(env: Mapping[str, str]) -> Path:
    """Return ${XDG_CONFIG_HOME:-~/.config}/agent-fleet/."""
    if env.get("XDG_CONFIG_HOME"):
        return Path(env["XDG_CONFIG_HOME"]) / "agent-fleet"
    return Path(env.get("HOME") or Path.home()) / ".config" / "agent-fleet"


@dataclass(frozen=True)
class ConfigPlaces:
    """The configuration files that exist: per-user, tracked under agents/, and at old places."""

    user: tuple[Path, ...]
    tracked: tuple[Path, ...]
    old: tuple[Path, ...]


def config_places(env: Mapping[str, str], work_root: Path) -> ConfigPlaces:
    """Return each configuration file that exists, fleet-config.yaml before fleets.yaml in each place."""
    def existing(folder: Path) -> tuple[Path, ...]:
        return tuple(folder / name for name in (CONFIG_NAME, FLEETS_NAME) if (folder / name).is_file())
    return ConfigPlaces(existing(user_config_dir(env)), existing(work_root / AGENTS),
                        tuple(work_root / place for place in OLD_PLACES if (work_root / place).is_file()))
