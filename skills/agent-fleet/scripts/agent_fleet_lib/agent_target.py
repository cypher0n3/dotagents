"""Types shared by the agent tool (spec: docs/specs/fleet-config.md, Agent Tool)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Api:
    """Entry-file operations owned by fleet_agents."""

    loaded: Callable
    find: Callable
    entries: Callable
    append: Callable
    emit: Callable
    kind: Callable
    problems: Callable
    usage: Callable


@dataclass
class Target:
    """One named entry and the kinds it was checked against."""

    config: object
    kinds: dict
    name: str
    entry: dict
    spec: dict
    home: Path
    backend_is_local: bool = True


@dataclass
class Plan:
    """The commands a launch or relaunch would run, in order."""

    pane: str
    exiting: str
    prelude: tuple[str, ...]
    start: tuple[str, ...]
    naming: tuple[str, ...]

    def lines(self) -> list[str]:
        """Return every command, including the exit send when there is one."""
        head = [self.exiting] if self.exiting else []
        return head + [*self.prelude, *self.start, *self.naming]
