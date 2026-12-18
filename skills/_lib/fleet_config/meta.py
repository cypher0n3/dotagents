"""The meta block of fleet-config.yaml (spec: docs/specs/meta-repos.md, Fleet Configuration Key).

The schema checks key names, types, and the layout values; this module adds the defaults and the path rule.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath

from fleet_terms import pin_owner_role

from .layout import FleetConfigError

LAYOUTS = ("child-worktrees-in-meta", "siblings")
IN_META, SIBLINGS = LAYOUTS


@dataclass(frozen=True)
class MetaSettings:
    """The meta repository settings of one fleet."""

    path: str
    worktree_layout: str = IN_META
    pin_owner: str = "captain"
    owner_questions: str | None = None
    gates: dict = field(default_factory=dict)

    def checkout(self, work_root: Path) -> Path:
        """Return the meta checkout under the work root."""
        return work_root / self.path


def _escapes(path: str) -> bool:
    """Return whether path is absolute in either path style, or climbs out with `..`."""
    return (PurePosixPath(path).is_absolute() or PureWindowsPath(path).is_absolute()
            or bool(PureWindowsPath(path).drive) or ".." in PurePosixPath(path.replace("\\", "/")).parts)


def parse(source: Path, value: object) -> MetaSettings | None:
    """Return the settings of a schema-checked meta block, or None when there is none."""
    if not isinstance(value, dict):
        return None
    path = str(value["path"])
    if _escapes(path):
        raise FleetConfigError(f"{source}: meta.path must be relative to the work root and stay inside it, "
                               f"not {path}")
    return MetaSettings(path, str(value.get("worktree_layout", IN_META)),
                        pin_owner_role(str(value.get("pin_owner", "captain"))),
                        value.get("owner_questions"), {str(k): str(v) for k, v in (value.get("gates") or {}).items()})
