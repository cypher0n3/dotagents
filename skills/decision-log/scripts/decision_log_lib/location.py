"""Where the log lives, what it is called, and who is recording: resolved from flags, environment, and cwd."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .errors import DecisionLogError

LOG_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
USER_LOG_ID = "coordinator"
OUTSIDE_HERDR = "outside herdr"


@dataclass(frozen=True)
class Context:
    """The environment and working directory a command runs in."""

    env: Mapping[str, str]
    cwd: Path
    strict: bool = False

    def work_root(self) -> Path | None:
        """Return the fleet work root as kickoff resolves it, or None outside a fleet.

        AGENT_WORK_ROOT must hold agent_files/; otherwise the nearest directory at or
        above cwd holding agent_files/ is the root.
        """
        if self.env.get("AGENT_WORK_ROOT"):
            root = Path(self.env["AGENT_WORK_ROOT"]).expanduser()
            if not (root / "agent_files").is_dir():
                raise DecisionLogError(f"AGENT_WORK_ROOT={root} holds no agent_files/ directory")
            return root.resolve()
        for directory in (self.cwd, *self.cwd.parents):
            if (directory / "agent_files").is_dir():
                return directory
        return None

    def log_path(self, file_arg: Path | None) -> Path:
        """Return the log path: --file, $DECISION_LOG_FILE, the fleet log, or the per-user XDG log."""
        if file_arg is not None:
            return file_arg
        if self.env.get("DECISION_LOG_FILE"):
            return Path(self.env["DECISION_LOG_FILE"])
        root = self.work_root()
        if root is not None:
            return root / "agent_files" / "lead" / "decisions.yaml"
        if self.strict:
            raise DecisionLogError("strict fleet mode: AGENT_WORK_ROOT is not set and no agent_files/ found above "
                                   f"{self.cwd}")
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
        if self.env.get("LEADER_WAKE_FLEET"):
            return derive_log_id(self.env["LEADER_WAKE_FLEET"])
        root = self.work_root()
        return derive_log_id(root.name if root is not None else path.resolve().parent.name)

    def recorded_by(self) -> dict[str, str]:
        """Return who is recording an answer: the herdr pane, and the agent whose home cwd is in."""
        recorder = {"pane": self.env.get("HERDR_PANE_ID") or OUTSIDE_HERDR}
        root = self.work_root()
        if root is None:
            return recorder
        try:
            relative = self.cwd.resolve().relative_to((root / "agent_files").resolve())
        except ValueError:
            return recorder
        if relative.parts and not relative.parts[0].startswith("_"):
            recorder["agent"] = relative.parts[0]
        return recorder


def derive_log_id(name: str) -> str:
    """Return name as a log identifier: lowercased, with each run of other characters made `-`."""
    derived = re.sub(r"[^a-z0-9._-]+", "-", name.lower()).strip("-._")
    if not derived:
        raise DecisionLogError(f"cannot derive a log id from {name!r}; pass --log-id")
    return derived


def check_log_id(log_id: str) -> str:
    """Return log_id, or raise DecisionLogError when it is not a valid identifier."""
    if not LOG_ID_PATTERN.match(log_id):
        raise DecisionLogError(f"invalid log id {log_id!r}: use lowercase letters, digits, '.', '_', and '-'")
    return log_id
