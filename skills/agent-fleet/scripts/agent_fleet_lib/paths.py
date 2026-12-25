"""Installed-path and XDG locations used by the fleet tools (spec: Safe-Send Integration, Fleet Monitor Daemon)."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path

from . import cli_tolerance, config_paths, rename_record, unit_move
from .errors import ConfigFatal

# The fleet-monitor configuration folder under ~/.config before One Configuration Folder; read and moved from until a
# later change removes it (docs/specs/config-paths.md, R-FLEET-161).
OLD_CONFIG_FOLDER = "fleet-monitor"
FLEETS_FOLDER = "fleets"

SKILL_ROOT = Path(__file__).resolve().parents[2]
REFERENCES = SKILL_ROOT / "references"

# Every skill tool is invoked by its installed path, never a relative skills/ path (R-FLEET-024).
HERDR_SEND = ("herdr", "herdr_send.py")
DECISION_LOG = ("decision-log", "decision_log.py")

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


def old_config_root(env: Mapping[str, str], home: Path | None = None) -> Path:
    """Return the old fleet-monitor configuration root, ~/.config/fleet-monitor/, which files move out of."""
    return config_paths.config_home(env, home) / OLD_CONFIG_FOLDER


def note_moved(text: str) -> bool:
    """Write a move's Note: line to standard error; return whether it was written."""
    return cli_tolerance.note_fix(sys.stderr, text)


def config_root(env: Mapping[str, str], home: Path | None = None) -> Path:
    """Return the fleets folder, ~/.config/agent-fleet/fleets/ (docs/specs/config-paths.md, Layout)."""
    return config_paths.folder(env, home) / FLEETS_FOLDER


def config_dir(env: Mapping[str, str], home: Path | None, fleet: str, *, adopt: bool = False) -> Path:
    """Resolve the fleet folder without changing files or recovering pending moves.

    Explicit operational adoption moves the old folder and preserves macOS launchd job state. A failed move
    leaves the old folder available. An unfinished fleet rename is noted, and refuses adoption
    (docs/specs/fleet-rename.md, Interrupted Rename).
    """
    rename_record.guard(config_root(env, home), fleet, refuse=adopt, note=note_moved)
    if not adopt:
        return find_config_dir(env, home, fleet)
    unit_move.recover_default(config_root(env, home), fleet, note_moved)
    return config_paths.adopt(old_config_root(env, home) / fleet, config_root(env, home) / fleet, note_moved,
                              unit_move.default_mover(note_moved))


def new_place(path: Path, env: Mapping[str, str], home: Path | None = None) -> Path | None:
    """Return where a path inside an old fleet folder belongs in the new layout, or None for any other path; nothing is
    moved or looked at."""
    old_root = old_config_root(env, home)
    if not path.is_relative_to(old_root) or len(path.relative_to(old_root).parts) < 2:
        return None
    fleet, *rest = path.relative_to(old_root).parts
    return config_root(env, home).joinpath(fleet, *rest)


def find_config_dir(env: Mapping[str, str], home: Path | None, fleet: str) -> Path:
    """Return the fleet's folder where it is now, without moving anything, as a running daemon looks it up."""
    return config_paths.locate(old_config_root(env, home) / fleet, config_root(env, home) / fleet)


def state_root(env: Mapping[str, str], home: Path) -> Path:
    """Return the fleet-monitor state root, ~/.local/state/fleet-monitor/ by default."""
    return state_home(env, home) / "fleet-monitor"


def user_home(env: Mapping[str, str]) -> Path:
    """Return $HOME, else the user's home directory; an empty HOME is no home."""
    return Path(env.get("HOME") or Path.home())


def state_home(env: Mapping[str, str], home: Path) -> Path:
    """Return $XDG_STATE_HOME, or ~/.local/state."""
    return config_paths.xdg_home(env, "STATE", home)


def state_dir(env: Mapping[str, str], home: Path, fleet: str) -> Path:
    """Return the per-fleet state directory, ~/.local/state/fleet-monitor/<fleet>/ by default."""
    return state_root(env, home) / fleet


def configured_fleets(env: Mapping[str, str], home: Path, *, adopt: bool = False) -> list[tuple[str, Path]]:
    """Return sorted (fleet_name, fleet_dir) for every configured fleet policy on this host, at either path; a fleet
    found only at the old path is moved when adopt is true."""
    names = {child.name for root in (config_root(env, home), old_config_root(env, home)) if root.is_dir()
             for child in root.iterdir() if child.is_dir() and (child / "policy.yaml").is_file()}
    fleets = [(name, config_dir(env, home, name, adopt=adopt)) for name in sorted(names)]
    return [(name, directory) for name, directory in fleets if (directory / "policy.yaml").is_file()]
