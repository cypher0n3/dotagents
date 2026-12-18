"""Where a fleet-aware tool's file lives, resolved from its flag, its variable, the fleet, and the user's folder.

docs/specs/fleet-config.md, Tool Context, is the contract.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import ClassVar

from .layout import FleetConfigError
from .loader import CONFIG_NAME, FleetConfig, load

config_paths = importlib.import_module("config_paths")


@dataclass(frozen=True)
class ToolContext:
    """The environment and working directory a command runs in.

    A tool subclasses it and sets error to the class it reports failures as.
    """

    error: ClassVar[type[Exception]] = FleetConfigError

    env: Mapping[str, str]
    cwd: Path
    strict: bool = False
    config_file: str | None = None

    @cached_property
    def fleet(self) -> FleetConfig:
        """Return the fleet configuration found from cwd, as kickoff finds it."""
        try:
            return load(self.env, self.cwd, self.config_file)
        except FleetConfigError as error:
            raise self.error(str(error)) from error

    def data_home(self) -> Path:
        """Return $XDG_DATA_HOME, or ~/.local/share when it is unset or blank."""
        return config_paths.xdg_home(self.env, "DATA")

    def locate(self, given: Path | None, variable: str, in_fleet: Callable[[FleetConfig], Path], user: str,
               hint: str = "") -> Path:
        """Return given, else $variable, else in_fleet's path inside a fleet, else user under the data home.

        Strict fleet mode refuses the user path; hint ends that refusal.
        """
        if given is not None:
            return given
        if self.env.get(variable):
            return Path(self.env[variable])
        config = self.fleet
        if config.work_root is not None:
            try:
                return in_fleet(config)
            except FleetConfigError as error:
                raise self.error(str(error)) from error
        if self.strict:
            raise self.error(f"strict fleet mode: AGENT_WORK_ROOT is not set and no {CONFIG_NAME} or {config.root}/ "
                             f"found above {self.cwd}{hint}")
        return self.data_home() / user
