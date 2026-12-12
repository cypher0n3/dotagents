"""Work-root resolution shared by every fleet tool (spec: Directory Layout, Q14)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from .errors import FleetError

AGENT_FILES = "agent_files"


def resolve_work_root(env: Mapping[str, str], cwd: Path) -> Path:
    """Return AGENT_WORK_ROOT when set, else the nearest parent of cwd holding agent_files/."""
    explicit = env.get("AGENT_WORK_ROOT", "")
    if explicit:
        root = Path(explicit).expanduser()
        if not (root / AGENT_FILES).is_dir():
            raise FleetError(f"AGENT_WORK_ROOT={explicit} has no {AGENT_FILES}/ directory")
        return root.resolve()
    for candidate in (cwd, *cwd.parents):
        if (candidate / AGENT_FILES).is_dir():
            return candidate.resolve()
    raise FleetError(f"no work root: AGENT_WORK_ROOT is not set and no {AGENT_FILES}/ found above {cwd}")
