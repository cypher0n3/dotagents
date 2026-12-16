"""Installed-path and XDG locations used by the fleet tools (spec: Safe-Send Integration, Fleet Monitor Daemon)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from .errors import ConfigFatal

SKILL_ROOT = Path(__file__).resolve().parents[2]
REFERENCES = SKILL_ROOT / "references"

# Every skill tool is invoked by its installed path, never a relative skills/ path (R-FLEET-024).
HERDR_SEND = ("herdr", "herdr_send.py")
DECISION_LOG = ("decision-log", "decision_log.py")
FLEET_MONITOR_POLICY = ("agent-fleet", "fleet_monitor_policy.py")

# The daemon's state file in the per-fleet state directory; only the daemon writes it.
STATE_FILE = "state.yaml"

# The checkout this skill runs from, so a worktree finds its own sibling skills. It is found through the
# real _lib, because a private copy of this skill is outside skills/, beside a link to _lib.
OWN_ROOT = (SKILL_ROOT.parent / "_lib").resolve().parents[1]


def agents_root(env: Mapping[str, str], home: Path, override: Path | None = None) -> Path:
    """Return the root whose skills/ holds the tools.

    The order is: the override (--agents-root), then $AGENTS_HOME, then the checkout this skill runs from when it
    holds the herdr and decision-log skills, then ~/.agents.
    """
    if override is not None:
        return override
    if env.get("AGENTS_HOME"):
        return Path(env["AGENTS_HOME"])
    if all(installed_tool(OWN_ROOT, *tool).is_file() for tool in (HERDR_SEND, DECISION_LOG)):
        return OWN_ROOT
    return home / ".agents"


def installed_tool(root: Path, skill: str, tool: str) -> Path:
    """Return <root>/skills/<skill>/scripts/<tool>."""
    return root / "skills" / skill / "scripts" / tool


def resolve_tool(root: Path, skill: str, tool: str) -> Path:
    """Return the absolute path of a tool under root, or stop as configuration-fatal when it is missing."""
    path = installed_tool(root, skill, tool)
    if not path.is_file():
        raise ConfigFatal(f"required tool is missing: {path}")
    return path.resolve()


def config_dir(env: Mapping[str, str], home: Path, fleet: str) -> Path:
    """Return the per-fleet policy directory, ~/.config/fleet-monitor/<fleet>/ by default."""
    base = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else home / ".config"
    return base / "fleet-monitor" / fleet


def state_home(env: Mapping[str, str], home: Path) -> Path:
    """Return $XDG_STATE_HOME, or ~/.local/state."""
    return Path(env["XDG_STATE_HOME"]) if env.get("XDG_STATE_HOME") else home / ".local" / "state"


def state_dir(env: Mapping[str, str], home: Path, fleet: str) -> Path:
    """Return the per-fleet state directory, ~/.local/state/fleet-monitor/<fleet>/ by default."""
    return state_home(env, home) / "fleet-monitor" / fleet
