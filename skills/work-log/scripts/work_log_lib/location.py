"""Where the work log root is and who is writing: resolved from flags, environment, and cwd.

Spec: docs/specs/work-log.md, Storage.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from . import fleet_config
from .errors import WorkLogError


@dataclass(frozen=True)
class Context:
    """The environment and working directory a command runs in."""

    env: Mapping[str, str]
    cwd: Path
    strict: bool = False
    config_file: str | None = None

    @cached_property
    def fleet(self) -> fleet_config.FleetConfig:
        """Return the fleet configuration's root and layout; kinds are not used."""
        try:
            return fleet_config.load(self.env, self.cwd, self.config_file)
        except fleet_config.FleetConfigError as error:
            raise WorkLogError(str(error)) from error

    def root(self, root_arg: Path | None) -> Path:
        """Return the work log root: --root, $WORK_LOG_ROOT, the fleet's worklog folder, or the per-user folder."""
        if root_arg is not None:
            return root_arg
        if self.env.get("WORK_LOG_ROOT"):
            return Path(self.env["WORK_LOG_ROOT"])
        config = self.fleet
        if config.work_root is not None:
            try:
                return config.worklog_dir()
            except fleet_config.FleetConfigError as error:
                raise WorkLogError(str(error)) from error
        if self.strict:
            raise WorkLogError(f"strict fleet mode: AGENT_WORK_ROOT is not set and no {fleet_config.CONFIG_NAME} "
                               f"or {config.root}/ found above {self.cwd}; pass --root PATH")
        return self.data_home() / "work-log"

    def data_home(self) -> Path:
        """Return $XDG_DATA_HOME, or ~/.local/share when it is unset or empty."""
        if self.env.get("XDG_DATA_HOME"):
            return Path(self.env["XDG_DATA_HOME"])
        return Path(self.env.get("HOME") or Path.home()) / ".local" / "share"

    def agent(self) -> str | None:
        """Return the known agent whose home holds cwd, or None."""
        config = self.fleet
        if config.work_root is None:
            return None
        found = config.infer_agent(self.cwd)
        if found is None:
            return None
        return next((name for name in config.entries if name.casefold() == found.casefold()), None)
