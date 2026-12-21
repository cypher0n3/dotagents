"""The resolved fleet configuration model and its layout checks (spec: Fleet Configuration and Agent File Layout)."""

from __future__ import annotations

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

    def ensure_inbox(self, name: str, notes: TextIO | None = None, dry_run: bool = False) -> Path:
        """Complete a known agent's home and inbox, validating every path before any creation."""
        name = self.message_agent(name)
        home = self.home(name)
        inbox = self.inbox_dir(name)
        for path in (home, inbox, inbox / "read", inbox / ".gitignore"):
            self._contained(path)
        inboxes.complete(home, inbox, notes, dry_run)
        return inbox

    def ensure_agents(self, notes: TextIO | None = None, dry_run: bool = False) -> None:
        """Complete paths for every configured agent before a tool checks their homes."""
        for name in self.entries:
            self.ensure_inbox(name, notes, dry_run)

    def agents_file_path(self, name: str) -> Path:
        """Return the resolved AGENTS.md path of an agent."""
        names.require_name(name.lower())
        found = names.unique_named(self.agents(), name, lambda row: row[0])
        if found is not None:
            return self._contained(found[1] / Path(self.agents_file).name)
        template = self._lane_template(self.agents_file, name)
        return self._contained(layout.resolve(self.require_work_root(), layout.expand(template, self.root, name)))

    def home(self, name: str) -> Path:
        """Return the agent's home: the directory part of its resolved agents file."""
        return self.agents_file_path(name).parent

    def inbox_dir(self, name: str) -> Path:
        """Return the resolved inbox directory of an agent."""
        names.require_name(name.lower())
        if self.inbox == DEFAULTS["inbox"]:
            return self._contained(layout.resolve(self.home(name), "_inbox"))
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
        """Return the lane folder captured at the template's name component, or None."""
        row = names.unique_named(layout.discover(self.require_work_root(), self.agents_file, self.root), name,
                                 lambda item: item[0])
        return self._contained(row[2]) if row is not None and row[2] is not None else None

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
        paths.append(self.agents_file_path(name))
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
