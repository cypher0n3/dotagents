"""The one caller resolver every fleet tool uses to learn which agent is acting.

Sources, strongest first: AGENT_FLEET_AGENT, the caller's herdr pane name, then the agent home the working
directory is in. Sources that disagree are refused; a source that cannot answer is skipped with a note.
"""

from __future__ import annotations

import json
import shutil
import subprocess  # nosec B404 - runs only the herdr binary, without a shell
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .layout import FleetConfigError

HERDR_TIMEOUT_SECONDS = 5.0
PaneName = Callable[[str], str | None]


@dataclass
class Caller:
    """The resolved agent key, the sources that named it, and notes on skipped sources."""

    name: str | None
    sources: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def herdr_pane_name(pane: str) -> str | None:
    """Return the herdr agent name on pane, or None when herdr cannot say."""
    herdr = shutil.which("herdr")
    if not herdr:
        return None
    try:
        done = subprocess.run([herdr, "agent", "get", pane], capture_output=True, text=True,  # nosec B603
                              timeout=HERDR_TIMEOUT_SECONDS, check=False)
        result = json.loads(done.stdout).get("result") if not done.returncode else None
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, AttributeError):
        return None
    agent = result.get("agent") if isinstance(result, dict) else None
    name = agent.get("name") if isinstance(agent, dict) else None
    return str(name) if name else None


def inside_herdr(env: Mapping[str, str]) -> bool:
    """Return whether the caller runs inside a herdr pane: a pane ID is set or HERDR_ENV is 1."""
    return bool(env.get("HERDR_PANE_ID", "").strip()) or env.get("HERDR_ENV") == "1"


def _key(config, given: str, source: str, notes: list[str]) -> str | None:
    """Map a name to its agents map key, noting a name the map does not hold."""
    key = config.entry_key(given)
    if key is None:
        notes.append(f"Note: {source} names {given!r}, which is not in the agents map; skipped")
    return key


def resolve(config, env: Mapping[str, str], cwd: Path, pane_name: PaneName = herdr_pane_name) -> Caller:
    """Return the acting agent from every source that answers; refuse when two of them disagree."""
    notes: list[str] = []
    sources: dict[str, str] = {}
    named = env.get("AGENT_FLEET_AGENT", "").strip()
    if named:
        key = _key(config, named, "AGENT_FLEET_AGENT", notes)
        if key:
            sources["AGENT_FLEET_AGENT"] = key
    pane = env.get("HERDR_PANE_ID", "").strip()
    if pane:
        seat = pane_name(pane)
        key = _key(config, seat, f"herdr pane {pane}", notes) if seat else None
        if seat is None:
            notes.append(f"Note: herdr could not name pane {pane}; skipped")
        if key:
            sources[f"herdr pane {pane}"] = key
    home = config.agent_at(cwd) if config.work_root is not None else None
    if home:
        sources["agent folder"] = home
    agents = {key.casefold() for key in sources.values()}
    if len(agents) > 1:
        found = ", ".join(f"{source}: {key}" for source, key in sources.items())
        raise FleetConfigError(f"the caller sources disagree ({found}); fix the one that is wrong")
    return Caller(next(iter(sources.values()), None), sources, notes)
