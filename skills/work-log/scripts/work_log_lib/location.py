"""Where the work log root is and who is writing: resolved from flags, environment, and cwd.

Spec: docs/specs/work-log.md, Storage.
"""

from __future__ import annotations

from pathlib import Path

from . import fleet_config
from .errors import WorkLogError


class Context(fleet_config.ToolContext):
    """The environment and working directory a command runs in."""

    error = WorkLogError

    def root(self, root_arg: Path | None) -> Path:
        """Return the root: --root, $WORK_LOG_ROOT, work_log.root, the fleet's worklog folder, or the user folder."""
        if root_arg is None and not self.env.get("WORK_LOG_ROOT") and "root" in self.fleet.work_log:
            root_arg = Path(self.fleet.work_log["root"])
        return self.locate(root_arg, "WORK_LOG_ROOT", lambda config: config.worklog_dir(), "work-log",
                           "; pass --root PATH")

    def agent(self) -> str | None:
        """Return the known agent whose home holds cwd, or None."""
        return self.fleet.agent_at(self.cwd)
