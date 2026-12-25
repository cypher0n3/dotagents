"""Shared helpers for the agent-fleet tests: the library on sys.path, temporary trees, and fakes."""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import os
import runpy
import sys
import tempfile
import unittest
from datetime import time
from pathlib import Path
from unittest import mock

import scratch_env
from git_test_support import git


def _case_sensitive_filesystem() -> bool:
    """Return whether the temporary directory's file system tells names apart by case."""
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / "a").mkdir()
        return not (Path(folder) / "A").exists()


CASE_SENSITIVE = _case_sensitive_filesystem()
NEEDS_CASE_SENSITIVE = unittest.skipUnless(CASE_SENSITIVE, "needs a case-sensitive file system for two folders "
                                                           "that differ only in case")

scratch_env.isolate()

SKILL = Path(__file__).resolve().parent.parent / "skills" / "agent-fleet"
# An XDG_CONFIG_HOME that never exists, so no test reads a real user-wide fleet-config.yaml.
NO_XDG_ENV = {"XDG_CONFIG_HOME": str(Path(__file__).resolve().parent / "fixtures" / "no-xdg-config")}
SCRIPTS = SKILL / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def lib(name: str):
    """Import and return agent_fleet_lib.<name>."""
    return importlib.import_module(f"agent_fleet_lib.{name}")


def script(name: str):
    """Import and return a thin entry-point script from the skill's scripts directory."""
    return importlib.import_module(name)


def make_work_root(base: Path, agents: tuple[str, ...] = ("captain", "coder")) -> Path:
    """Create a work root with agent homes, inboxes, and an empty board under base."""
    root = base / "work"
    for name in agents:
        (root / "agents" / name).mkdir(parents=True)
        (root / "agents" / name / "_inbox" / "read").mkdir(parents=True)
        (root / "agents" / name / "_inbox" / ".gitignore").write_text("*\n", encoding="utf-8")
    (root / "agents" / "_data").mkdir(parents=True)
    (root / "agents" / "_data" / "todos.yaml").write_text("todos: []\n", encoding="utf-8")
    (root / "repos").mkdir()
    return root


class FakeHerdrRun:
    """A herdr runner that answers by argv prefix; a value that is an Exception is raised."""

    def __init__(self, answers: dict[tuple[str, ...], object] | None = None) -> None:
        self.answers: dict[tuple[str, ...], object] = dict(answers or {})
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> str:
        self.calls.append(list(argv))
        for size in range(len(argv), 0, -1):
            answer = self.answers.get(tuple(argv[:size]))
            if answer is None:
                continue
            if isinstance(answer, Exception):
                raise answer
            if callable(answer):
                return str(answer(argv))
            return str(answer)
        raise lib("herdr").HerdrUnavailable(f"no fake answer for {argv}")


def agent_list_json(*agents: dict) -> str:
    """Return `herdr agent list` JSON for the given agent records."""
    return json.dumps({"result": {"agents": list(agents)}})


def agent(pane: str, name: str, kind: str = "pi", status: str = "idle", **extra: object) -> dict:
    """Return one herdr agent record."""
    return {"pane_id": pane, "name": name, "agent": kind, "agent_status": status, **extra}


def make_repo(path: Path, branches: int = 1) -> Path:
    """Create a git repository with one commit and extra branches."""
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "commit", "-q", "--allow-empty", "-m", "init")
    for index in range(1, branches):
        git(path, "branch", f"b{index}")
    return path


def run_script(name: str, argv: list[str], env: dict[str, str], cwd: Path) -> tuple[int, str, str]:
    """Run a skill script as __main__ in-process; return its exit code, stdout, and stderr."""
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "argv", [name, *argv]), mock.patch.dict(os.environ, env, clear=True), \
            contextlib.chdir(cwd), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            runpy.run_path(str(SCRIPTS / name), run_name="__main__")
            code = 0
        except SystemExit as stop:
            code = int(stop.code or 0)
    return code, out.getvalue(), err.getvalue()


def call_main(main, argv: list[str], make_io) -> tuple[int, str, str]:
    """Call a fleet tool's main with make_io(out, err); a usage error's exit code and stderr are returned too."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            code = main(argv, make_io(out, err))
        except SystemExit as stop:
            code = int(stop.code or 0)
    return code, out.getvalue(), err.getvalue()


RULE = "─" * 30
EMPTY_PI_SCREEN = f"working output\n{RULE}\n> \n{RULE}\n"


class FleetWorld:
    """An offline herdr server, herdr_send gate, decision log, and clock for the fleet-monitor daemon tests."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.home = base / "home"
        self.clock = 1_800_000_000.0
        self.agents: list[dict] = []
        self.tabs: list[dict] | None = []
        self.workspaces: list[dict] | None = []
        self.rename_ok = True
        self.rename_error = ""
        self.herdr_calls: list[list[str]] = []
        self.tails: dict[str, str] = {}
        self.screens: dict[str, str] = {}
        self.panes: set[str] = set()
        self.shells: set[str] = set()
        self.dead_screens: set[str] = set()
        self.herdr_down = False
        self.send_results: list[tuple[int, dict]] = []
        self.calls: list[list[str]] = []
        self.payloads: dict[str, str] = {}
        self.missing_targets: set[str] = set()
        self.saved_messages: dict[str, str] = {}
        self.stale_prompts: list[str] = []
        self.envs: list[dict | None] = []
        self.proc_codes: dict[str, int] = {}
        self.slept: list[float] = []
        self.env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(base / "cfg"),
                    "XDG_STATE_HOME": str(base / "state"), "AGENTS_HOME": str(self.home / ".agents")}
        for skill, tool in (("herdr", "herdr_send.py"), ("decision-log", "decision_log.py")):
            path = self.home / ".agents" / "skills" / skill / "scripts" / tool
            path.parent.mkdir(parents=True)
            path.write_text("", encoding="utf-8")
        assets = self.home / ".agents" / "skills" / "herdr" / "assets"
        assets.mkdir()
        real = Path(__file__).resolve().parent.parent / "skills" / "herdr" / "assets" / "tui-profiles.json"
        (assets / "tui-profiles.json").write_text(real.read_text(encoding="utf-8"), encoding="utf-8")

    def now(self) -> float:
        return self.clock

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.clock += seconds

    def herdr_run(self, argv: list[str]) -> str:
        herdr = lib("herdr")
        self.herdr_calls.append(list(argv))
        if self.herdr_down:
            raise herdr.HerdrUnavailable("connection refused")
        if argv[:2] == ["agent", "rename"]:
            return self.rename(argv[2:])
        if argv[:2] == ["status", "--json"]:
            return json.dumps({"server": {"socket": str(self.base / "herdr.sock")}})
        if argv[:2] == ["workspace", "list"] and self.workspaces is None:
            raise herdr.HerdrUnavailable("workspace list refused")
        if argv[:2] == ["workspace", "list"]:
            return json.dumps({"result": {"workspaces": self.workspaces}})
        if argv[:2] == ["agent", "list"]:
            return agent_list_json(*self.agents)
        if argv[:2] == ["tab", "list"] and self.tabs is None:
            raise herdr.HerdrUnavailable("tab list refused")
        if argv[:2] == ["tab", "list"]:
            return json.dumps({"result": {"tabs": self.tabs}})
        if argv[:2] == ["pane", "list"]:
            return json.dumps({"result": {"panes": [{"pane_id": pane} for pane in sorted(self.panes)]}})
        if argv[:3] == ["pane", "process-info", "--pane"] and argv[3] in self.shells:
            return json.dumps({"result": {"process_info": {"shell_pid": 42, "foreground_process_group_id": 42}}})
        if argv[:2] == ["pane", "read"] and argv[3:5] == ["--source", "visible"]:
            if argv[2] in self.dead_screens:
                raise herdr.HerdrUnavailable(f"cannot read {argv[2]}")
            return self.screens.get(argv[2], EMPTY_PI_SCREEN)
        if argv[:2] == ["pane", "read"]:
            if argv[2] not in self.tails:
                raise herdr.HerdrUnavailable(f"no pane {argv[2]}")
            return self.tails[argv[2]]
        raise herdr.HerdrUnavailable(f"unexpected herdr call {argv}")

    def rename(self, args: list[str]) -> str:
        """Answer `herdr agent rename --help`, or give the agent on a pane a new name, failing with rename_error."""
        herdr = lib("herdr")
        if not self.rename_ok:
            raise herdr.HerdrUnavailable("unknown command rename")
        if args == ["--help"]:
            return "usage\n"
        if self.rename_error or len(args) != 2:
            raise herdr.HerdrUnavailable(self.rename_error or f"unexpected herdr call {args}")
        pane, name = args
        for record in self.agents:
            if record["pane_id"] == pane:
                record["name"] = name
        return "{}\n"

    def proc(self, argv: list[str], env: dict | None) -> tuple[int, str, str]:
        self.calls.append(list(argv))
        self.envs.append(dict(env) if env is not None else None)
        command = argv[2] if len(argv) > 2 else ""
        if command == "prompt":
            if "--file" in argv:
                payload = argv[argv.index("--file") + 1]
                self.payloads[payload] = Path(payload).read_text(encoding="utf-8")
            target = argv[3] if len(argv) > 3 else ""
            if target in self.saved_messages:
                self.stale_prompts.append(target)
            code, report = self.send_results.pop(0) if self.send_results else (0, {"result": "sent", "tier": "1"})
            return code, json.dumps(report) + "\n", "Error: refused\n" if code else ""
        if command == "pending":
            target = argv[argv.index("--target") + 1] if "--target" in argv else ""
            if target and target in self.missing_targets:
                detail = f"Target '{target}' not found"
                report = {"result": "error", "last_refusal": {"reason": "target_missing", "detail": detail}}
                return 13, json.dumps(report) + "\n", f"Error: error (target_missing): {detail}\n"
            if target and not self.proc_codes.get(command, 0):
                self.saved_messages.pop(target, None)
            ids = argv[4:] if len(argv) == 5 and not argv[4].startswith("--") else []
            return self.proc_codes.get(command, 0), json.dumps({"result": "dropped", "dropped": ids}), ""
        return self.proc_codes.get(command, 0), "letter: A\n", ""

    def prompt_text(self, argv: list[str]) -> str:
        """Return the body captured while the transport file existed; keep recorded argv unchanged."""
        return self.payloads[argv[argv.index("--file") + 1]] if "--file" in argv else argv[argv.index("--text") + 1]

    def prompts(self) -> list[list[str]]:
        return [call for call in self.calls if call[2:3] == ["prompt"]]

    def advance(self, seconds: float) -> None:
        self.clock += seconds


class FakeNotifyHost:
    """A notifier platform: which commands exist, the session bus socket, and a recorder of every argv run."""

    def __init__(self, *, system: str = "Linux", commands: tuple[str, ...] = (), bus: bool = False,
                 env: dict[str, str] | None = None, osrelease: str = "6.0-arch", minutes: int = 12 * 60) -> None:
        self.system = system
        self.commands = set(commands)
        self.bus_path = "/run/user/1000/bus"
        self.bus = bus
        self.env = {"DBUS_SESSION_BUS_ADDRESS": f"unix:path={self.bus_path}", **(env or {})}
        self.osrelease = osrelease
        self.minutes = minutes
        self.runs: list[list[str]] = []
        self.code = 0
        self.error: BaseException | None = None

    def run(self, argv: list[str]) -> tuple[int, str, str]:
        self.runs.append(list(argv))
        if self.error is not None:
            raise self.error
        return self.code, "", "boom\nline" if self.code else ""

    def host(self):
        return lib("notify").Host(system=self.system, env=self.env,
                                  which=lambda name: f"/usr/bin/{name}" if name in self.commands else None,
                                  exists=lambda path: self.bus and path == self.bus_path, osrelease=self.osrelease,
                                  run=self.run,
                                  local_time=lambda _now: time(self.minutes // 60, self.minutes % 60))
