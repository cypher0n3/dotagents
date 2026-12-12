"""Live reads from the herdr CLI; nothing here is cached (R-FLEET-002, R-FLEET-019)."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass

from .bounded import run_bounded
from .errors import FleetError

Runner = Callable[[list[str]], str]
DEFAULT_STATE_FIELD = "agent_status"
# A herdr CLI call that runs this long is killed and read as herdr unreachable.
HERDR_TIMEOUT_SECONDS = 30.0


class HerdrUnavailable(FleetError):
    """The herdr CLI is missing, failed, timed out, or printed something that is not the expected JSON."""


def subprocess_runner(argv: list[str], timeout: float = HERDR_TIMEOUT_SECONDS) -> str:
    """Run `herdr <argv>` without a shell and return its stdout; a hang past timeout is killed."""
    herdr = shutil.which("herdr")
    if not herdr:
        raise HerdrUnavailable("herdr not found in PATH")
    try:
        code, stdout, stderr = run_bounded([herdr, *argv], None, timeout)
    except subprocess.TimeoutExpired as error:
        raise HerdrUnavailable(f"herdr {' '.join(argv[:2])} timed out after {timeout:g} s") from error
    except OSError as error:
        raise HerdrUnavailable(f"cannot run herdr: {error}") from error
    if code:
        raise HerdrUnavailable(f"herdr {' '.join(argv[:2])} failed: {(stderr or stdout).strip()}")
    return stdout


@dataclass(frozen=True)
class Seat:
    """One agent as herdr reports it right now."""

    pane: str
    name: str
    kind: str
    state: str
    workspace: str
    session: str


def workspace_of(agent: dict) -> str:
    """Return the agent's workspace: its workspace_id field, else the pane ID's prefix before ':'."""
    return str(agent.get("workspace_id") or str(agent.get("pane_id", "")).split(":", 1)[0])


class Herdr:
    """Reads agents, panes, and pane text through an injected runner."""

    def __init__(self, run: Runner) -> None:
        self._run = run

    def _json(self, argv: list[str]) -> dict:
        text = self._run(argv)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise HerdrUnavailable(f"herdr {' '.join(argv[:2])} printed invalid JSON: {error}") from error
        result = data.get("result") if isinstance(data, dict) else None
        if not isinstance(result, dict):
            raise HerdrUnavailable(f"herdr {' '.join(argv[:2])} printed no result object")
        return result

    def agents(self) -> list[dict]:
        """Return `herdr agent list` entries that carry a pane ID."""
        return [agent for agent in self._json(["agent", "list"]).get("agents") or [] if agent.get("pane_id")]

    def agent(self, pane: str) -> dict:
        """Return the `herdr agent get` record for one pane."""
        return self._json(["agent", "get", pane]).get("agent") or {}

    def panes(self) -> set[str]:
        """Return the pane IDs in `herdr pane list`."""
        return {str(pane["pane_id"]) for pane in self._json(["pane", "list"]).get("panes") or []
                if pane.get("pane_id")}

    def tail(self, pane: str, lines: int) -> list[str]:
        """Return the last lines of a pane's recent output."""
        text = self._run(["pane", "read", pane, "--source", "recent", "--lines", str(lines)])
        return text.splitlines()[-lines:]

    def visible(self, pane: str) -> list[str]:
        """Return the pane's visible screen."""
        return self._run(["pane", "read", pane, "--source", "visible"]).splitlines()


def seats(agents: list[dict], kinds: dict[str, dict]) -> list[Seat]:
    """Normalize `herdr agent list` entries, reading each state from its kind's state_field."""
    result = []
    for agent in agents:
        session = agent.get("agent_session") or {}
        kind = str(agent.get("agent") or session.get("agent") or "")
        field = kinds.get(kind, {}).get("state_field", DEFAULT_STATE_FIELD)
        result.append(Seat(pane=str(agent["pane_id"]), name=str(agent.get("name") or ""), kind=kind,
                           state=str(agent.get(field) or "unknown"), workspace=workspace_of(agent),
                           session=str(session.get("value") or "")))
    return result
