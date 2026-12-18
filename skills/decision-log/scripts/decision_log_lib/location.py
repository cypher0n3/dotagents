"""Where the log lives, what it is called, and who is recording: resolved from flags, environment, and cwd."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from . import fleet_config
from .errors import ArgumentError, DecisionLogError

LOG_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
USER_LOG_ID = "quartermaster"
OUTSIDE_HERDR = "outside herdr"


@dataclass(frozen=True)
class Context:
    """The environment and working directory a command runs in."""

    env: Mapping[str, str]
    cwd: Path
    strict: bool = False
    config_file: str | None = None

    @cached_property
    def fleet(self) -> fleet_config.FleetConfig:
        """Return the fleet configuration's root and layout, found as kickoff finds it; kinds are not used."""
        try:
            return fleet_config.load(self.env, self.cwd, self.config_file)
        except fleet_config.FleetConfigError as error:
            raise DecisionLogError(str(error)) from error

    def log_path(self, file_arg: Path | None) -> Path:
        """Return the log path: --file, $DECISION_LOG_FILE, the fleet log, or the per-user XDG log."""
        if file_arg is not None:
            return file_arg
        if self.env.get("DECISION_LOG_FILE"):
            return Path(self.env["DECISION_LOG_FILE"])
        config = self.fleet
        if config.work_root is not None:
            return config.data_dir() / "decisions.yaml"
        if self.strict:
            raise DecisionLogError(f"strict fleet mode: AGENT_WORK_ROOT is not set and no {fleet_config.CONFIG_NAME} "
                                   f"or {config.root}/ found above {self.cwd}")
        return self.data_home() / "decision-log" / "decisions.yaml"

    def data_home(self) -> Path:
        """Return $XDG_DATA_HOME, or ~/.local/share when it is unset or empty."""
        if self.env.get("XDG_DATA_HOME"):
            return Path(self.env["XDG_DATA_HOME"])
        return Path(self.env.get("HOME") or Path.home()) / ".local" / "share"

    def default_log_id(self, path: Path) -> str:
        """Return the identifier init gives a log at path when --log-id is not passed."""
        if path.resolve() == (self.data_home() / "decision-log" / "decisions.yaml").resolve():
            return USER_LOG_ID
        if self.env.get("FLEET_MONITOR_FLEET"):
            return derive_log_id(self.env["FLEET_MONITOR_FLEET"])
        root = self.fleet.work_root
        return derive_log_id(root.name if root is not None else path.resolve().parent.name)

    def recorded_by(self) -> dict[str, str]:
        """Return who is recording an answer: the herdr pane, and the agent whose home cwd is in."""
        recorder = {"pane": self.env.get("HERDR_PANE_ID") or OUTSIDE_HERDR}
        agent = self.fleet.infer_agent(self.cwd) if self.fleet.work_root is not None else None
        if agent is not None:
            known = next((name for name in self.fleet.entries if name.casefold() == agent.casefold()), None)
            if known is not None:
                recorder["agent"] = known
        return recorder


def derive_log_id(name: str) -> str:
    """Return name as a log identifier: lowercased, with each run of other characters made `-`."""
    derived = re.sub(r"[^a-z0-9._-]+", "-", name.lower()).strip("-._")
    if not derived:
        raise DecisionLogError(f"cannot derive a log id from {name!r}; pass --log-id")
    return derived


def check_log_id(log_id: str) -> str:
    """Return log_id, or raise ArgumentError when it is not a valid identifier."""
    if not LOG_ID_PATTERN.match(log_id):
        raise ArgumentError(f"invalid log id {log_id!r}: use lowercase letters, digits, '.', '_', and '-'")
    return log_id
