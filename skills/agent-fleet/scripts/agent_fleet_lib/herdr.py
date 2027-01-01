"""Live reads from the herdr CLI; nothing here is cached (R-FLEET-002, R-FLEET-019)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from fleet_config import unique_named

from . import server_instance as instances
from .bounded import run_bounded
from .errors import FleetError

Runner = Callable[[list[str]], str]
DEFAULT_STATE_FIELD = "agent_status"
# A herdr CLI call that runs this long is killed and read as herdr unreachable.
HERDR_TIMEOUT_SECONDS = 30.0
_START_KINDS = re.compile(r"\[possible values: ([^\]]+)\]")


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
    tab: str = ""
    title: str = ""
    terminal: str = ""
    cwd: str = ""
    focused: bool = False


def unique_named_seat(candidates: list[Seat], name: str) -> Seat | None:
    """Return the sole seat named name ignoring case, or None; a case-only clash is a FleetError."""
    return unique_named(candidates, name, lambda seat: seat.name, FleetError)


def caller_pane(env: Mapping[str, str]) -> str:
    """Return the caller's herdr pane ID; "" means the operator outside herdr (Caller Guard and Rulings)."""
    return env.get("HERDR_PANE_ID") or ""


def inside(env: Mapping[str, str]) -> bool:
    """Return whether the caller runs inside a herdr pane: a pane ID is set or HERDR_ENV is 1 (Agent Mail)."""
    return bool(caller_pane(env)) or env.get("HERDR_ENV") == "1"


def seat_on(found: list[Seat], pane: str) -> Seat | None:
    """Return the live seat on pane, or None."""
    return next((seat for seat in found if seat.pane == pane), None)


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

    def tab_labels(self) -> dict[str, str]:
        """Return each tab's label from `herdr tab list`, keyed by tab_id."""
        return {str(tab["tab_id"]): str(tab.get("label") or "") for tab in self._json(["tab", "list"]).get("tabs") or []
                if tab.get("tab_id")}

    def workspaces(self) -> list[dict]:
        """Return the rows of `herdr workspace list`."""
        return list(self._json(["workspace", "list"]).get("workspaces") or [])

    def workspace_ids(self) -> dict[str, str]:
        """Return each workspace's ID from `herdr workspace list`, keyed by its label folded to lower case."""
        return {str(space.get("label") or "").casefold(): str(space["workspace_id"])
                for space in self._json(["workspace", "list"]).get("workspaces") or [] if space.get("workspace_id")}

    def server_instance(self) -> instances.Instance:
        """Return the herdr server instance, `<pid>:<start time>`, empty with a note when it cannot be read."""
        try:
            status = json.loads(self._run(["status", "--json"]))
        except (HerdrUnavailable, json.JSONDecodeError) as error:
            return instances.Instance("", f"herdr status unreadable: {error}")
        server = status.get("server") if isinstance(status, dict) else None
        return instances.instance(str(server.get("socket") or "") if isinstance(server, dict) else "")

    def process_info(self, pane: str) -> dict:
        """Return the inner process_info object from `herdr pane process-info` for one pane."""
        info = self._json(["pane", "process-info", "--pane", pane]).get("process_info")
        if not isinstance(info, dict):
            raise HerdrUnavailable("herdr pane process-info printed no process_info object")
        return info

    def at_shell(self, pane: str) -> bool:
        """Return whether the pane's foreground process group is its shell, so its agent has exited.

        An unreadable process-info reads as not at the shell, so a pane is never dropped on a failed read.
        """
        try:
            info = self.process_info(pane)
        except HerdrUnavailable:
            return False
        shell = info.get("shell_pid")
        return shell is not None and shell == info.get("foreground_process_group_id")

    def start_kinds(self) -> set[str]:
        """Return the kind names `herdr agent start --help` lists."""
        text = self._run(["agent", "start", "--help"])
        match = _START_KINDS.search(text)
        if not match:
            raise HerdrUnavailable("herdr agent start --help listed no kinds")
        return {part.strip() for part in match.group(1).split(",") if part.strip()}

    def rename_available(self) -> bool:
        """Return whether the installed herdr has `herdr agent rename`, by its --help exiting 0."""
        try:
            self._run(["agent", "rename", "--help"])
        except HerdrUnavailable:
            return False
        return True

    def command(self, argv: list[str]) -> str:
        """Run one herdr argv and return its stdout."""
        return self._run(argv)

    def panes(self) -> set[str]:
        """Return the pane IDs in `herdr pane list`."""
        return {str(row["pane_id"]) for row in self.pane_rows()}

    def pane_rows(self) -> list[dict]:
        """Return `herdr pane list` entries that carry a pane ID."""
        return [row for row in self._json(["pane", "list"]).get("panes") or [] if row.get("pane_id")]

    def tail(self, pane: str, lines: int) -> list[str]:
        """Return the last lines of a pane's recent output."""
        text = self._run(["pane", "read", pane, "--source", "recent", "--lines", str(lines)])
        return text.splitlines()[-lines:]

    def history(self, pane: str, lines: int) -> list[str]:
        """Return the last lines of a pane's unwrapped scrollback."""
        text = self._run(["pane", "read", pane, "--source", "recent-unwrapped", "--lines", str(lines)])
        return text.splitlines()[-lines:]

    def visible(self, pane: str, ansi: bool = False) -> list[str]:
        """Return the pane's visible screen, with its terminal styles when ansi is set."""
        argv = ["pane", "read", pane, "--source", "visible"]
        return self._run([*argv, "--ansi"] if ansi else argv).splitlines()


def seats(agents: list[dict], kinds: dict[str, dict]) -> list[Seat]:
    """Normalize `herdr agent list` entries, reading each state from its kind's state_field."""
    result = []
    for agent in agents:
        session = agent.get("agent_session") or {}
        kind = str(agent.get("agent") or session.get("agent") or "")
        field = kinds.get(kind, {}).get("state_field", DEFAULT_STATE_FIELD)
        result.append(Seat(pane=str(agent["pane_id"]), name=str(agent.get("name") or ""), kind=kind,
                           state=str(agent.get(field) or "unknown"), workspace=workspace_of(agent),
                           session=str(session.get("value") or ""), tab=str(agent.get("tab_id") or ""),
                           title=str(agent.get("terminal_title_stripped") or ""),
                           terminal=str(agent.get("terminal_id") or ""), cwd=str(agent.get("cwd") or ""),
                           focused=agent.get("focused") is True))
    return result
