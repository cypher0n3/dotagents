"""Where the log lives, what it is called, and who is recording: resolved from flags, environment, and cwd."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import TextIO

from . import fleet_config
from .errors import ArgumentError, DecisionLogError

LOG_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
USER_LOG_ID = "quartermaster"
OUTSIDE_HERDR = "outside herdr"


class Context(fleet_config.ToolContext):
    """The environment and working directory a command runs in."""

    error = DecisionLogError

    def log_path(self, file_arg: Path | None) -> Path:
        """Return the log path: --file, $DECISION_LOG_FILE, the fleet log, or the per-user XDG log."""
        return self.locate(file_arg, "DECISION_LOG_FILE", lambda config: config.data_dir() / "decisions.yaml",
                           "decision-log/decisions.yaml")

    def default_log_id(self, path: Path) -> str:
        """Return the identifier init gives a log at path when --log-id is not passed."""
        if path.resolve() == (self.data_home() / "decision-log" / "decisions.yaml").resolve():
            return USER_LOG_ID
        if self.env.get("FLEET_MONITOR_FLEET"):
            return derive_log_id(self.env["FLEET_MONITOR_FLEET"])
        root = self.fleet.work_root
        return derive_log_id(root.name if root is not None else path.resolve().parent.name)

    def recorded_by(self) -> dict[str, str]:
        """Return who is recording an answer: the herdr pane, and the agent the caller sources name.

        Sources that disagree are an error naming them; a source that cannot answer is skipped with a note.
        """
        recorder = {"pane": self.env.get("HERDR_PANE_ID") or OUTSIDE_HERDR}
        try:
            caller = fleet_config.resolve_caller(self.fleet, self.env, self.cwd)
        except fleet_config.FleetConfigError as error:
            raise self.error(str(error)) from error
        for note in caller.notes:
            print(note, file=sys.stderr)
        if caller.name is not None:
            recorder["agent"] = caller.name
        return recorder

    def applied_by(self, stderr: TextIO) -> str:
        """Return who applies an interim ruling: the resolved agent, else the herdr pane, else `outside herdr`.

        The resolver's notes on skipped sources go to stderr.
        """
        try:
            caller = fleet_config.resolve_caller(self.fleet, self.env, self.cwd)
        except fleet_config.FleetConfigError as error:
            raise self.error(str(error)) from error
        for note in caller.notes:
            print(note, file=stderr)
        return caller.name or self.env.get("HERDR_PANE_ID") or OUTSIDE_HERDR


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
