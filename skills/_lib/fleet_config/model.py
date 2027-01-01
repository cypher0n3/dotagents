"""The resolved fleet configuration model and its layout checks (spec: Fleet Configuration and Agent File Layout)."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

from . import inboxes, lanes, layout, names
from .captain import ROUTINE_WORK
from .meta import MetaSettings
from .layout import FleetConfigError

DEFAULTS = {"root": "agents", "agents_file": "{root}/{name}/AGENTS.md", "inbox": "{root}/{name}/_inbox/"}
KEY_NAMES = {"root": "root", "agents_file": "layout.agents_file", "inbox": "layout.inbox"}


@dataclass(frozen=True)
class FleetConfig:
    """The effective fleet configuration for one work root."""

    work_root: Path | None
    root: str = DEFAULTS["root"]
    agents_file: str = DEFAULTS["agents_file"]
    inbox: str = DEFAULTS["inbox"]
    kinds: dict = field(default_factory=dict)
    entries: dict = field(default_factory=dict)
    project_path: Path | None = None
    fleet_name: str | None = None
    fleet: str | None = None
    roles: dict = field(default_factory=dict)
    setup: dict = field(default_factory=dict)
    meta: MetaSettings | None = None
    mail: dict = field(default_factory=dict)
    work_log: dict = field(default_factory=dict)
    relays: list = field(default_factory=list)
    routine_work: tuple = ROUTINE_WORK
    workspaces: tuple = ()

    def validate_layout(self, source: Path) -> None:
        """Apply the shared loader's root and template checks before using these paths."""
        validate_layout({key: getattr(self, key) for key in DEFAULTS}, dict.fromkeys(DEFAULTS, str(source)))

    def require_work_root(self) -> Path:
        """Return the work root, or raise FleetConfigError when none was found."""
        if self.work_root is None:
            raise FleetConfigError("no work root")
        return self.work_root

    def root_dir(self) -> Path:
        """Return the agent root under the work root, matching an existing directory in any case."""
        return self._contained(layout.resolve(self.require_work_root(), self.root))

    def _contained(self, path: Path) -> Path:
        """Refuse paths, including symlinks, outside the work root's agents directory."""
        boundary = layout.resolve(self.require_work_root(), "agents")
        if not boundary.resolve().is_relative_to(self.require_work_root().resolve()):
            raise FleetConfigError(f"{boundary} resolves outside the work root's agents directory")
        if not path.resolve().is_relative_to(boundary.resolve()):
            raise FleetConfigError(f"{path} resolves outside {boundary}")
        return path

    def data_dir(self) -> Path:
        """Return the fleet's shared records directory."""
        return self._contained(layout.resolve(self.root_dir(), "_data"))

    def worklog_dir(self) -> Path:
        """Return the directory holding the fleet's work log."""
        return self._contained(layout.resolve(self.data_dir(), "worklog"))

    def ensure_inbox(self, name: str, notes: TextIO | None = None, dry_run: bool = False,
                     create_home: bool = False) -> Path:
        """Complete a known agent's inbox, validating every path before any creation.

        The home must already exist unless create_home is set, which only a command that creates or moves an agent
        passes; a missing home is otherwise the error home() raises.
        """
        name = self.message_agent(name)
        home = self.planned_home(name) if create_home else self.home(name)
        inbox = self.planned_inbox_dir(name) if create_home else self.inbox_dir(name)
        for path in (home, inbox, inbox / "read", inbox / ".gitignore"):
            self._contained(path)
        inboxes.complete(home, inbox, notes, dry_run)
        return inbox

    def ensure_agents(self, notes: TextIO | None = None, dry_run: bool = False) -> None:
        """Complete the inbox of every configured agent that has a home; note, never create, a missing home."""
        for name in self.entries:
            if self._one_home(name) is None:
                print(f"Note: no folder for agent {name}; create the agent with `fleet_agents.py add`",
                      file=notes if notes is not None else sys.stderr)
                continue
            self.ensure_inbox(name, notes, dry_run)

    def find_homes(self, name: str) -> list[tuple[Path, Path | None]]:
        """Return (home, lane folder) for every existing home of the agent, found by name, agents file or not."""
        found = layout.homes_named(self.require_work_root(), self.agents_file, self.root, name)
        return [(self._contained(home), lane) for home, lane in found]

    def _one_home(self, name: str) -> tuple[Path, Path | None] | None:
        """Return the agent's one existing (home, lane folder), None when it has none, or raise when it has several."""
        found = self.find_homes(name)
        if len(found) > 1:
            raise FleetConfigError(f"agent {name!r} has several folders: {', '.join(str(home) for home, _ in found)}; "
                                   "keep one and move or remove the others")
        return found[0] if found else None

    def home(self, name: str) -> Path:
        """Return the agent's existing home, or raise: a tool never invents one."""
        found = self._one_home(name)
        if found is None:
            raise FleetConfigError(f"no folder for agent {name!r} under {self.root_dir()}; "
                                   "create the agent with `fleet_agents.py add`, or fix the folder")
        return found[0]

    def agents_file_path(self, name: str) -> Path:
        """Return the resolved AGENTS.md path of an existing agent's home."""
        return self._contained(self.home(name) / Path(self.agents_file).name)

    def inbox_dir(self, name: str) -> Path:
        """Return the resolved inbox directory of an existing agent."""
        return self._inbox(name, self.home(name))

    def planned_home(self, name: str) -> Path:
        """Return the existing home, or where the template would put a new one, for a command that creates it."""
        found = self._one_home(name)
        if found is not None:
            return found[0]
        template = self._lane_template(self.agents_file, name)
        file = layout.resolve(self.require_work_root(), layout.expand(template, self.root, name))
        return self._contained(file).parent

    def planned_agents_file_path(self, name: str) -> Path:
        """Return the AGENTS.md path in the planned home."""
        return self.planned_home(name) / Path(self.agents_file).name

    def planned_inbox_dir(self, name: str) -> Path:
        """Return the inbox directory in the planned home."""
        return self._inbox(name, self.planned_home(name))

    def _inbox(self, name: str, home: Path) -> Path:
        """Return the inbox directory of an agent whose home is known."""
        names.require_name(name.lower())
        if self.inbox == DEFAULTS["inbox"]:
            return self._contained(layout.resolve(home, "_inbox"))
        template = self._lane_template(self.inbox, name)
        return self._contained(layout.resolve(self.require_work_root(), layout.expand(template, self.root, name)))

    def _lane_template(self, template: str, name: str) -> str:
        """Insert the discovered lane, or a configured missing home's lane, before the name component."""
        folder = self.lane_dir(name)
        key = self.entry_key(name)
        declared = self.entries[key].get("lane") if key else None
        lane = folder.name if folder else f"+{declared.lower()}" if declared else None
        if lane is None:
            return template
        parts = template.split("/")
        index = next((index for index, part in enumerate(parts)
                      if any(token in part for token in layout.NAME_TOKENS)), None)
        if index is not None:
            parts.insert(index, lane)
        return "/".join(parts)

    def entry_key(self, name: str) -> str | None:
        """Return the configured agent key equal to name ignoring case, or None."""
        return names.unique_named(self.entries, name)

    def agent_at(self, cwd: Path) -> str | None:
        """Return the configured agent key whose home holds cwd, or None outside a fleet or any configured home."""
        if self.work_root is None:
            return None
        found = self.infer_agent(cwd)
        return self.entry_key(found) if found is not None else None

    def infer_agent(self, cwd: Path) -> str | None:
        """Return the agent whose home holds cwd, or None."""
        return layout.infer_name(self.require_work_root(), cwd, self.agents_file, self.root)

    def agents(self) -> list[tuple[str, Path]]:
        """Return (name, home) for every agent the layout finds."""
        return [(name, self._contained(home)) for name, home, _ in
                layout.discover(self.require_work_root(), self.agents_file, self.root)]

    def lane_dir(self, name: str) -> Path | None:
        """Return the lane folder holding the agent's existing home, or None when it has no lane or no folder."""
        found = self._one_home(name)
        return self._contained(found[1]) if found is not None and found[1] is not None else None

    def lane_problems(self, entries: dict | None = None, check_folders: bool = True,
                      missing_ok: bool = False, unmapped_ok: bool = False) -> list[str]:
        """Return mismatches between configured agents and the folders on disk."""
        return lanes.problems(self, self.entries if entries is None else entries, check_folders,
                              missing_ok=missing_ok, unmapped_ok=unmapped_ok)

    def message_agent(self, name: str) -> str:
        """Return the canonical agent address; a lane is never an address."""
        return lanes.message_agent(self, name)

    def instruction_paths(self, name: str, user: Path) -> list[Path]:
        """Return existing instruction files from least to most specific."""
        lane = self.lane_dir(name)
        paths = [user, self.require_work_root() / "AGENTS.md", self.root_dir() / "AGENTS.md"]
        if lane:
            paths.append(lane / "AGENTS.md")
        paths.append(self.planned_agents_file_path(name))
        return list(dict.fromkeys(path for path in paths if path.is_file()))


def validate_layout(settings: dict, sources: dict) -> None:
    """Raise FleetConfigError naming the key and its file when an effective setting breaks the rules."""
    for key in DEFAULTS:
        try:
            relative = settings["root"]
            if key != "root":
                layout.check_template(KEY_NAMES[key], settings[key], agents_file=key == "agents_file")
                relative = layout.expand(settings[key], settings["root"], "agent")
            layout.check_inside(KEY_NAMES[key], relative)
        except FleetConfigError as error:
            raise FleetConfigError(f"fleet configuration ({sources[key]}): {error}") from error
