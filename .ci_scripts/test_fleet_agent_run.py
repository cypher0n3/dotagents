#!/usr/bin/env python3
"""Tests for fleet_agents.py agent commands (spec: docs/specs/fleet-config.md, Agent Tool)."""

from __future__ import annotations

import copy
import importlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import NoReturn
from unittest import mock

from agent_fleet_test_support import EMPTY_PI_SCREEN, call_main, lib, make_work_root

fleet_agents = lib("fleet_agents")
command_gen = lib("command_gen")
eventlog = lib("eventlog")
errors = lib("errors")
herdr = lib("herdr")
yaml_lite = importlib.import_module("yaml_lite")

NOW = 1_800_000_000.0
FLEET = "alpha"
KINDS = """\
kinds:
  pi:
    session_args: ["--resume", "{session_uuid}"]
    setting_args:
      model: ["--model", "{model}"]
      effort: ["--thinking", "{effort}"]
"""
MAP = f"""\
# fleet agents
root: agent_files
{KINDS}
agents:
  FleetLead:
    purpose: Dispatches the fleet.
    kind: pi
  Implementer:
    purpose: Writes code.
    kind: pi
    model: example model
    effort: high
    lead: FleetLead
    args: ["--flag", "two words"]
"""


def flag(argv: list[str], name: str) -> str:
    """Return the value after name, or empty when the flag is absent."""
    return argv[argv.index(name) + 1] if name in argv else ""


class Clock:
    """A test clock. Sleep advances it and can change the world."""

    def __init__(self) -> None:
        self.now = 0.0
        self.on_sleep = None

    def mono(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        if self.on_sleep:
            self.on_sleep()


CLI = Path(__file__).resolve().parent / "fixtures" / "herdr_cli"


def _fixture(name: str) -> dict:
    """Return one redacted herdr CLI envelope."""
    return json.loads((CLI / name).read_text(encoding="utf-8"))


def _stamp(template: dict, row: dict, nested: str = "") -> dict:
    """Copy a real record and overlay the fields this test sets."""
    stamped = copy.deepcopy(template)
    stamped.update(row)
    if nested:
        merged = dict(template.get(nested) or {})
        merged.update(row.get(nested) or {})
        stamped[nested] = merged
    return stamped


def _rows(filename: str, key: str, rows: list[dict], nested: str = "") -> str:
    """Return a fixture envelope whose list is the stamped test rows."""
    data = _fixture(filename)
    template = (data["result"].get(key) or [{}])[0]
    data["result"][key] = [_stamp(template, row, nested) for row in rows]
    return json.dumps(data)


class World:
    """A herdr CLI fake. Reads return the lists; start, rename, and tab create update them."""

    def __init__(self) -> None:
        self.agents: list[dict] = []
        self.panes: list[dict] = []
        self.tabs: list[dict] = []
        self.screens: dict[str, str] = {}
        self.scrollback: dict[str, str] = {}
        self.calls: list[list[str]] = []
        self.rename = True
        self.stay_working = False
        self.keep_agent = False
        self.fail_tab = False
        self.fail_start = False
        self.foreground: dict[str, tuple[int, int]] = {}
        self.clear_after: int | None = None
        self.trace: list[str] = []
        self.new_session = "sess-new"
        self.next_id = 3

    def add(self, pane: str, name: str, kind: str = "pi", status: str = "idle", cwd: str = "",
            session: str = "sess-1", tab: str = "", label: str = "") -> None:
        self.agents.append({"pane_id": pane, "name": name, "agent": kind, "agent_status": status, "cwd": cwd,
                            "agent_session": {"value": session}})
        if not any(row["pane_id"] == pane for row in self.panes):
            self.panes.append({"pane_id": pane, "tab_id": tab, "cwd": cwd})
        if tab and not any(row["tab_id"] == tab for row in self.tabs):
            self.tabs.append({"tab_id": tab, "label": label})
        self.screens.setdefault(pane, EMPTY_PI_SCREEN)

    def drop(self, name: str) -> None:
        self.agents = [agent for agent in self.agents if agent["name"].casefold() != name.casefold()]

    def __call__(self, argv: list[str]) -> str:
        self.calls.append(list(argv))
        if argv[:3] == ["agent", "rename", "--help"]:
            if not self.rename:
                raise herdr.HerdrUnavailable("no rename")
            return ""
        if argv[:2] == ["agent", "list"]:
            return _rows("agent-list.json", "agents", self.agents, "agent_session")
        if argv[:2] == ["pane", "list"]:
            return _rows("pane-list.json", "panes", self.panes)
        if argv[:2] == ["tab", "list"]:
            return _rows("tab-list.json", "tabs", self.tabs)
        if argv[:2] == ["workspace", "list"]:
            return json.dumps({"result": {"workspaces": [{"workspace_id": "w1", "label": "fleet"}]}})
        if argv[:2] == ["pane", "read"]:
            source = argv[argv.index("--source") + 1] if "--source" in argv else "recent"
            pane = argv[2]
            if source == "recent-unwrapped" and pane in self.scrollback:
                return self.scrollback[pane]
            return self.screens.get(pane, EMPTY_PI_SCREEN)
        if argv[:2] == ["tab", "create"]:
            return self._tab(argv)
        if argv[:3] == ["agent", "start", "--help"]:
            return (CLI / "agent-start-help.txt").read_text(encoding="utf-8")
        if argv[:2] == ["pane", "process-info"]:
            return self._process(flag(argv, "--pane"))
        if argv[:2] == ["agent", "get"]:
            return self._get(argv[2])
        if argv[:2] == ["agent", "start"]:
            if self.fail_start:
                raise herdr.HerdrUnavailable("herdr agent start failed: refused")
            self.trace.append("start")
            if self._named(argv[2]):
                raise herdr.HerdrUnavailable((CLI / "agent-name-taken.json").read_text(encoding="utf-8"))
            self._start(argv[2], flag(argv, "--pane"), flag(argv, "--kind"))
            return json.dumps({"result": {}})
        if argv[:2] == ["pane", "run"]:
            return json.dumps({"result": {}})
        if argv[:2] == ["agent", "rename"]:
            self._start(argv[3], argv[2], "xorc")
            return json.dumps({"result": {}})
        raise herdr.HerdrUnavailable(f"unexpected {argv}")

    def _tab(self, argv: list[str]) -> str:
        if self.fail_tab:
            return json.dumps({"result": {}})
        pane = f"w1:p{self.next_id}"
        self.next_id += 1
        tab = f"t{self.next_id}"
        self.panes.append({"pane_id": pane, "tab_id": tab, "cwd": flag(argv, "--cwd")})
        self.tabs.append({"tab_id": tab, "label": flag(argv, "--label")})
        self.screens[pane] = EMPTY_PI_SCREEN
        return json.dumps({"result": {}})

    def _process(self, pane: str) -> str:
        if pane in self.foreground:
            shell, group = self.foreground[pane]
        elif any(agent.get("pane_id") == pane for agent in self.agents):
            shell, group = 100, 200
        else:
            shell, group = 100, 100
        data = _fixture("process-info-shell.json" if shell == group else "process-info-busy.json")
        info = data["result"]["process_info"]
        info["pane_id"] = pane
        info["shell_pid"] = shell
        info["foreground_process_group_id"] = group
        processes = info.get("foreground_processes") or []
        if processes:
            processes[0]["pid"] = group
        return json.dumps(data)

    def _named(self, target: str) -> dict | None:
        folded = target.casefold()
        return next((agent for agent in self.agents
                     if agent["name"].casefold() == folded or agent.get("pane_id") == target), None)

    def _absent(self) -> NoReturn:
        self.trace.append("gone")
        raise herdr.HerdrUnavailable((CLI / "agent-not-found.json").read_text(encoding="utf-8"))

    def _get(self, target: str) -> str:
        match = self._named(target)
        if match is None:
            self._absent()
        if self.clear_after is not None:
            if self.clear_after <= 0:
                self.drop(str(match["name"]))
                self._absent()
            self.clear_after -= 1
        self.trace.append("listed")
        listed = _fixture("agent-list.json")
        agent = _stamp(listed["result"]["agents"][0], match, "agent_session")
        return json.dumps({"id": "cli:agent:get", "result": {"type": "agent_info", "agent": agent}})

    def _start(self, name: str, pane: str, kind: str) -> None:
        status = "working" if self.stay_working else "idle"
        self.agents = [agent for agent in self.agents if agent["name"].casefold() != name.casefold()]
        self.agents.append({"pane_id": pane, "name": name, "agent": kind, "agent_status": status, "cwd": "",
                            "agent_session": {"value": self.new_session},
                            "terminal_title_stripped": "Claude Code"})


class RunCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.work = make_work_root(self.base, ("Implementer", "FleetLead"))
        self.home = self.base / "home"
        self.config_home = self.base / "cfg"
        self.state = self.base / "state"
        self.env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.config_home),
                    "XDG_STATE_HOME": str(self.state), "FLEET_MONITOR_FLEET": FLEET, "HERDR_WORKSPACE_ID": "w1"}
        self.path = self.work / "fleet-config.yaml"
        self.world = World()
        self.clock = Clock()
        self.sends: list[list[str]] = []
        self.home_path = str(self.work / "agent_files" / "Implementer")

    def write_config(self, text: str = MAP) -> None:
        self.path.write_text(text, encoding="utf-8")

    def send(self, argv: list[str]) -> tuple[int, str, str]:
        self.sends.append(list(argv))
        if "--text" in argv:
            text = flag(argv, "--text")
            if text.startswith("/rename ") or text.startswith("/name "):
                renamed = text.split()[-1]
                target = argv[argv.index("prompt") + 1] if "prompt" in argv else ""
                for agent in self.world.agents:
                    if agent["name"].casefold() == target.casefold():
                        title = f"{renamed} | repo" if agent.get("agent") == "codex" else renamed
                        agent["terminal_title_stripped"] = title
        if not self.world.keep_agent and "--text" in argv:
            text = flag(argv, "--text")
            if text in {"/quit", "/exit"}:
                self.world.drop(flag(argv, "prompt") if "prompt" in argv else flag(argv, argv[2]))
                target = argv[argv.index("prompt") + 1] if "prompt" in argv else ""
                self.world.drop(target)
        return 0, json.dumps({"result": "sent"}), ""

    def command(self, *argv: str, env: dict | None = None) -> tuple[int, str, str]:
        chosen = env or self.env

        def make_io(out, err):
            return fleet_agents.Io(env=chosen, cwd=self.work, home=self.home, now=lambda: NOW, out=out, err=err,
                                   herdr_run=self.world, send_run=self.send, mono=self.clock.mono,
                                   sleep=self.clock.sleep)

        with mock.patch.dict(os.environ, chosen, clear=False):
            return call_main(fleet_agents.main, list(argv), make_io)

    def shown(self, out: str) -> dict:
        loaded = yaml_lite.loads(out)
        self.assertIsInstance(loaded, dict)
        return loaded

    def log_lines(self) -> list[str]:
        path = self.state / "fleet-monitor" / FLEET / eventlog.EVENT_LOG
        return eventlog.entries(path.read_text(encoding="utf-8")) if path.is_file() else []

    def starts(self) -> list[list[str]]:
        return [call for call in self.world.calls if call[:2] == ["agent", "start"] and "--help" not in call]


class LaunchTests(RunCase):
    def test_launch_quotes_settings_omits_session_and_names_the_thread(self) -> None:
        self.write_config()
        code, out, err = self.command("agent", "launch", "implementer", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        shown = self.shown(out)
        start = next(line for line in shown["commands"] if "agent start" in line)
        self.assertNotIn("--resume", start)
        self.assertIn("'example model'", start)
        self.assertIn("'two words'", start)
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.sends, [])
        code, out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.shown(out)["action"], "launch")
        started = self.starts()[-1]
        self.assertEqual(started[2], "implementer")
        self.assertIn("example model", started)
        self.assertIn("two words", started)
        self.assertNotIn("--resume", started)
        self.assertIn("--thinking", started)
        texts = [flag(send, "--text") for send in self.sends]
        self.assertIn("/name Implementer", texts)
        self.assertNotIn("/quit", texts)
        self.assertTrue(any(call[:2] == ["tab", "create"] and "--no-focus" in call and self.home_path in call
                            and "Implementer" in call for call in self.world.calls))

    def test_a_given_shell_pane_is_used_and_a_busy_pane_is_refused(self) -> None:
        self.write_config()
        self.world.add("w1:p8", "other", cwd=self.home_path)
        code, _out, err = self.command("agent", "launch", "Implementer", "w1:p8")
        self.assertEqual(code, 1)
        self.assertIn("not at a shell prompt", err)
        self.world.panes.append({"pane_id": "w1:p9", "tab_id": "t9", "cwd": ""})
        code, _out, err = self.command("agent", "launch", "Implementer", "w1:p9")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(flag(self.starts()[-1], "--pane"), "w1:p9")
        self.assertFalse(any(call[:2] == ["tab", "create"] for call in self.world.calls))

    def test_an_existing_tab_is_reused_and_a_running_agent_is_refused(self) -> None:
        self.write_config()
        self.world.panes.append({"pane_id": "w1:p7", "tab_id": "t7", "cwd": ""})
        self.world.tabs.append({"tab_id": "t7", "label": "Implementer"})
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(flag(self.starts()[-1], "--pane"), "w1:p7")
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("already running", err)

    def test_verified_false_is_a_dry_run_without_the_flag(self) -> None:
        self.write_config("root: agent_files\nagents:\n  GrokSeat:\n    purpose: Tries grok.\n    kind: grok\n")
        code, out, err = self.command("agent", "launch", "GrokSeat")
        self.assertEqual((code, err), (0, ""))
        shown = self.shown(out)
        self.assertEqual((shown["dry_run"], shown["verified"]), (True, False))
        self.assertTrue(any("agent start" in line for line in shown["commands"]))
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.sends, [])

    def test_a_missing_template_an_unknown_placeholder_and_a_missing_seat_dir_are_errors(self) -> None:
        self.write_config("root: agent_files\nagents:\n  Painter:\n    purpose: Draws.\n    kind: cursor\n"
                          "    effort: high\n")
        code, _out, err = self.command("agent", "launch", "Painter")
        self.assertEqual(code, 1)
        self.assertIn("cursor", err)
        self.assertIn("no template for effort", err)
        self.write_config(MAP.replace('["--model", "{model}"]', '["--model", "{nope}"]'))
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("setting_args.model", err)
        self.assertIn("{nope}", err)
        text = XORC.replace("    seat_dir: /work/seat\n", "").replace("    backend: example-backend\n", "")
        self.write_config(text)
        code, _out, err = self.command("agent", "launch", "Worker")
        self.assertEqual(code, 1)
        self.assertIn("seat_dir", err)
        self.assertEqual(self.starts(), [])

    def test_a_launch_template_runs_in_the_pane_and_renames(self) -> None:
        self.write_config(XORC)
        self.write_registry()
        code, _out, err = self.command("agent", "launch", "Worker")
        self.assertEqual(code, 1)
        self.assertIn("ready wait is unverified", err)
        self.assertLess(self.clock.now, 30)
        runs = [call for call in self.world.calls if call[:2] == ["pane", "run"] and "xorc" in call[-1]]
        self.assertEqual(len(runs), 1)
        inner = runs[0][-1]
        self.assertIn("XDG_DATA_HOME=", inner)
        self.assertIn("xorc", inner)
        self.assertIn("--approval-mode", inner)
        self.assertIn(str(self.work / "agent_files" / "Worker"), inner)
        self.assertTrue(any(call[:2] == ["agent", "rename"] for call in self.world.calls))
        self.assertEqual(self.starts(), [])
        self.world.rename = False
        self.world.agents.clear()
        code, _out, err = self.command("agent", "launch", "Worker")
        self.assertEqual(code, 1)
        self.assertIn("herdr agent rename is not available", err)

    def test_tab_create_that_yields_no_pane_stops(self) -> None:
        self.write_config()
        self.world.fail_tab = True
        code, _out, err = self.command("agent", "launch", "Implementer")
        self.assertEqual(code, 1)
        self.assertIn("did not yield one new pane", err)
        self.assertEqual(self.starts(), [])


XORC = """\
root: agent_files
kinds:
  xorc:
    session_args: ["-r", "{session_uuid}"]
    setting_args:
      backend: ["--backend", "{backend}"]
    launch:
      env:
        XDG_DATA_HOME: "{seat_dir}/data"
        XDG_STATE_HOME: "{seat_dir}/state"
      command: ["xorc", "--approval-mode", "approve-for-me"]
      final_args: ["{home}"]
agents:
  FleetLead:
    purpose: Dispatches the fleet.
    kind: pi
  Worker:
    purpose: Runs xorc.
    kind: xorc
    backend: example-backend
    seat_dir: /work/seat
    lead: FleetLead
"""


class RunCaseRegistry(RunCase):
    def write_registry(self) -> None:
        directory = self.config_home / "fleet-monitor" / FLEET
        directory.mkdir(parents=True)
        directory.joinpath("backends.yaml").write_text(
            "backends:\n- name: example-backend\n  endpoint: http://gpu.example:8080\n"
            "  models: [example-model]\n  lanes: 1\n  status: available\n", encoding="utf-8")


LaunchTests.write_registry = RunCaseRegistry.write_registry


if __name__ == "__main__":
    unittest.main()
