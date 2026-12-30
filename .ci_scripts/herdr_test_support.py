"""Test support for herdr_send tests."""

from __future__ import annotations

import importlib
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import scratch_env

scratch_env.isolate()

SCRIPTS = Path(__file__).parent.parent / "skills" / "herdr" / "scripts"
sys.path.insert(0, str(SCRIPTS))

runner = importlib.import_module("herdr_lib.runner")
message = importlib.import_module("herdr_lib.message")
checks = importlib.import_module("herdr_lib.checks")
commands = importlib.import_module("herdr_lib.commands")
delivery = importlib.import_module("herdr_lib.delivery")
handoff = importlib.import_module("herdr_lib.handoff")
pending = importlib.import_module("herdr_lib.pending")
SendError = importlib.import_module("herdr_lib.errors").SendError
herdr_send = importlib.import_module("herdr_send")


class FakeRunner:
    """Fake HerdrRunner for offline tests."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.responses: list[dict[str, Any] | str] = []
        self.errors: list[str | None] = []

    def add_response(self, result: dict[str, Any] | str) -> None:
        """Add a successful response."""
        self.responses.append(result)
        self.errors.append(None)

    def add_error(self, msg: str) -> None:
        """Add an error response."""
        self.responses.append({})
        self.errors.append(msg)

    def run(self, argv: list[str]) -> dict[str, Any]:
        """Record call and return next response or raise error."""
        self.calls.append((argv, {}))
        if not self.responses:
            raise RuntimeError("No response configured")
        result = self.responses.pop(0)
        error = self.errors.pop(0)
        if error:
            raise runner.HerdrError(error)
        if isinstance(result, str):
            raise RuntimeError("Expected dict for run(), got str")
        return result

    def read_text(self, argv: list[str]) -> str:
        """Record call and return next text response or raise error."""
        self.calls.append((argv, {}))
        if not self.responses:
            raise RuntimeError("No response configured")
        result = self.responses.pop(0)
        error = self.errors.pop(0)
        if error:
            raise runner.HerdrError(error)
        if isinstance(result, dict):
            raise RuntimeError("Expected str for read_text(), got dict")
        return result

    def send(self, argv: list[str]) -> None:
        """Record call and check only return code."""
        self.calls.append((argv, {}))
        if not self.responses:
            raise RuntimeError("No response configured")
        self.responses.pop(0)
        error = self.errors.pop(0)
        if error:
            raise runner.HerdrError(error)


def check_screen(screen: str, kind: str) -> None:
    """Run the empty-input check of kind's profile on one visible screen, as a send's check does."""
    checks.check_lines_empty(screen.splitlines(), checks.load_tui_profile(kind, None))


EMPTY_SCREEN = "─" * 30 + "\n> \n" + "─" * 30 + "\n"
TYPED_SCREEN = "─" * 30 + "\n> half-typed draft\n" + "─" * 30 + "\n"


class FakeHerdr:
    """Stateful fake herdr: each read sees the screen and state the test set up.

    `screens` is consumed one per pane read and `statuses` one per agent get; the last entry repeats.
    """

    def __init__(self, agents: list[dict[str, Any]] | None = None, screens: list[str] | None = None,
                 statuses: list[str] | None = None) -> None:
        self.agents = agents if agents is not None else [
            {"pane_id": "w1:p1", "name": "coder", "agent": "claude", "agent_session": {"kind": "id"}},
        ]
        self.screens = list(screens or [EMPTY_SCREEN])
        self.statuses = list(statuses or ["idle"])
        self.seq = 10
        self.sent: list[list[str]] = []
        self.calls: list[list[str]] = []
        self.send_error: str | None = None
        self.get_error: str | None = None

    @staticmethod
    def _next(items: list[str]) -> str:
        return items.pop(0) if len(items) > 1 else items[0]

    def run(self, argv: list[str]) -> dict[str, Any]:
        """Answer agent list and agent get."""
        self.calls.append(argv)
        if argv[:2] == ["workspace", "list"]:
            return {"result": {"workspaces": getattr(self, "workspaces", [{"workspace_id": "w1", "label": "Test"}])}}
        if argv[:2] == ["agent", "list"]:
            return {"result": {"agents": self.agents}}
        if argv[:2] == ["agent", "get"]:
            if self.get_error:
                raise runner.HerdrError(self.get_error)
            status = self._next(self.statuses)
            return {"result": {"agent": {"agent_status": status, "interactive_ready": True,
                                         "state_change_seq": self.seq}}}
        raise RuntimeError(f"unexpected herdr call {argv}")

    def read_text(self, argv: list[str]) -> str:
        """Answer pane read (next screen) and agent read (dialog text)."""
        self.calls.append(argv)
        if argv[:2] == ["agent", "read"]:
            return "Allow this command?"
        return self._next(self.screens)

    def send(self, argv: list[str]) -> None:
        """Record a send; the send itself changes the agent state."""
        self.calls.append(argv)
        if self.send_error:
            raise runner.HerdrError(self.send_error)
        self.sent.append(argv)
        self.seq += 1


class FakeClock:
    """Stand-in for the time module: sleep advances the clock instantly."""

    def __init__(self) -> None:
        # Start at the real time so file mtimes and the fake clock agree.
        self.now = time.time()
        self.sleeps: list[float] = []

    def time(self) -> float:
        """Return the fake current time."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Advance the fake clock."""
        self.sleeps.append(seconds)
        self.now += seconds


ENV = {"HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p9", "HERDR_SOCKET_PATH": "/run/herdr-test.sock"}


def headed(text: str) -> str:
    """The line a prompt from role lead in pane w1:p9 delivers."""
    return f"[agent lead@test@w1:p9, not operator] {text}"


class HerdrSendTestCase(unittest.TestCase):
    """Run commands against a fake herdr, a fake clock, and a private state directory."""

    def setUp(self) -> None:
        self.state = tempfile.mkdtemp(prefix="herdr-send-test-")
        self.addCleanup(shutil.rmtree, self.state, True)
        env = {**ENV, "HERDR_SEND_STATE_DIR": self.state}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = FakeClock()
        for module in (commands, delivery):
            clock_patch = mock.patch.object(module, "time", self.clock)
            clock_patch.start()
            self.addCleanup(clock_patch.stop)
        # Never start a real background deliverer from a test; record the hand-off instead.
        self.spawned: list[list[str]] = []
        spawn_patch = mock.patch.object(handoff, "spawn_detached", lambda argv, _log: self.spawned.append(argv))
        spawn_patch.start()
        self.addCleanup(spawn_patch.stop)

    def run_cmd(self, herdr: FakeHerdr, *argv: str) -> tuple[dict[str, Any], int]:
        """Run one command through its handler; return (report, exit code)."""
        args = herdr_send.setup_arg_parser().parse_args(list(argv))
        name = f"pending {args.pending_command}" if args.command == "pending" else args.command
        try:
            return herdr_send.HANDLERS[name](args, herdr)
        except SendError as e:
            return commands.error_report(name, e)

    def store(self, pane_id: str = "w1:p1") -> pending.PaneStore:
        """Return the saved-message store for a pane."""
        return pending.PaneStore(pane_id)

    def save_old(self, text: str, pane_id: str = "w1:p1", age: float = 60.0, ttl: float = 1800.0,
                 from_name: str | None = None) -> str:
        """Save a message as if an earlier caller had left it waiting; no from_name saves the old format."""
        created = self.clock.now - age
        message_id = pending.new_message_id(created)
        record = {
            "message_id": message_id, "pane_id": pane_id, "target": "coder", "tui": "claude",
            "text": text, "sender_pane": "w1:p7", "created": pending.iso(created),
            "expires": pending.iso(created + ttl), "expires_ts": created + ttl, "attempts": 3,
            "last_refusal": None,
        }
        if from_name is not None:
            record["from_name"] = from_name if "@" in from_name else f"{from_name}@test"
        self.store(pane_id).save(record)
        return message_id
