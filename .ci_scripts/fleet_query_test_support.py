"""Isolated fleet query inputs, filesystem snapshots and service guards (config-paths.md, Old Paths)."""

from __future__ import annotations

import copy
import io
import json
import tempfile
from contextlib import ExitStack
from datetime import datetime, time, timezone
from pathlib import Path
from unittest import mock

from agent_fleet_test_support import NO_XDG_ENV, call_main, lib, make_work_root

NOW = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
LAYOUTS = ("legacy", "mixed", "new")


# grok is verified in the shipped kinds; this override keeps it unverified for the preview-only tests.
UNVERIFIED_GROK = "kinds:\n  grok:\n    verified: false\n"


class QueryFiles:
    """Two fleet policies and pending move records; every external operation is injected."""

    def __init__(self, layout, *, pending=True, kind="pi", extra=""):
        self.resources = ExitStack()
        self.home = Path(self.resources.enter_context(tempfile.TemporaryDirectory()))
        self.work = make_work_root(self.home, ("captain", "worker"))
        (self.work / "agents" / "_data" / "decisions.yaml").write_text("")
        self.cfg = self.home / "cfg"
        self.new = self.cfg / "agent-fleet" / "fleets"
        self.old = self.cfg / "fleet-monitor"
        self.env = {"HOME": str(self.home), "XDG_CONFIG_HOME": str(self.cfg),
                    "XDG_STATE_HOME": str(self.home / "state"), "FLEET_MONITOR_FLEET": "alpha",
                    "HERDR_WORKSPACE_ID": "w1"}
        self.project = self.work / "agents" / "fleet-config.yaml"
        self.project.write_text(
            "root: agents\nagents:\n  captain:\n    purpose: Captains work.\n    kind: pi\n"
            f"  worker:\n    purpose: Checks work.\n    kind: {kind}\n    backend: cloud\n    captain: captain\n"
            + extra)
        self.registry = self.cfg / "agent-fleet" / "backends.yaml"
        registry = ("# shared cloud only; no network request\nbackends:\n  - name: cloud\n    type: cloud\n"
                    "    lanes: 2\n    status: available\n    lane_limits:\n"
                    "      - holder: alpha\n        lanes: 1\n        ruling: example-log:1\n"
                    "      - holder: beta\n        lanes: 1\n        ruling: example-log:1\n")
        self.registry.parent.mkdir(parents=True)
        self.registry.write_text(registry)
        self.directories = {}
        for fleet in ("alpha", "beta"):
            current = layout == "new" or (layout == "mixed" and fleet == "alpha")
            directory = (self.new if current else self.old) / fleet
            (directory / "launchd").mkdir(parents=True)
            (directory / "launchd" / f"fleet-monitor.{fleet}.plist").write_text(
                f"<plist><string>{directory}/logs</string></plist>\n")
            data = copy.deepcopy(lib("policy").DEFAULT_POLICY)
            captain = lib("policy").new_captain("work_area", str(self.work), NO_XDG_ENV)
            captain["name"] = "captain"
            data["captains"] = [captain]
            data.setdefault("backends", {})["registry"] = str(directory / "backends.yaml")
            (directory / "backends.yaml").write_text(registry)
            (directory / "policy.yaml").write_bytes(
                ("# operator formatting\r\n" + lib("yamlio").dump_yaml(data).replace("\n", "\r\n")).encode())
            self.directories[fleet] = directory
            if pending:
                record = lib("unit_move").state_path(self.new / fleet)
                record.parent.mkdir(parents=True, exist_ok=True)
                record.write_text(json.dumps({"old": str(self.old / fleet), "new": str(self.new / fleet),
                                              "own": None, "link": None,
                                              "jobs": [{"label": f"fleet-monitor.{fleet}",
                                                        "plist": f"fleet-monitor.{fleet}.plist"}]}) + "\n")
        self.calls = []
        self.caller = False

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.resources.close()

    def snapshot(self):
        """Include bytes, inode and modification time, plus all paths and lock-sidecar presence."""
        result = {}
        for path in self.home.rglob("*"):
            info = path.lstat()
            value = path.read_bytes() if path.is_file() else None
            result[str(path.relative_to(self.home))] = (path.is_dir(), value, info.st_ino, info.st_mtime_ns)
        return result

    def guards(self):
        """Prevent a regression from touching real scheduler/helper edges, and record every recovery attempt."""
        stack = ExitStack()
        edges = {}
        for name in ("recover_default", "recover", "default_mover", "spawn_helper"):
            edges[name] = stack.enter_context(mock.patch.object(lib("unit_move"), name, return_value=None))
        stack.enter_context(mock.patch.object(lib("units"), "real_runner", side_effect=self.unexpected))
        return stack, edges

    @staticmethod
    def unexpected(*_args):
        """Fail before any external sender, scheduler, fetch or git command can execute."""
        raise AssertionError("query attempted an external mutation or unexpected operation")

    def herdr(self, argv):
        """Only query replies and capability help; a mutating command is an immediate test failure."""
        self.calls.append(list(argv))
        replies = {
            ("agent", "list"): {"agents": []},
            ("workspace", "list"): {"workspaces": [{"workspace_id": "w1", "label": "alpha"}]},
            ("pane", "list"): {"panes": [{"pane_id": "%1", "tab_id": "t1"}]},
            ("tab", "list"): {"tabs": [{"tab_id": "t1", "label": "worker"}]},
        }
        if self.caller:
            captain = {"pane_id": "%captain", "name": "captain", "agent": "pi", "agent_status": "idle",
                       "cwd": str(self.work / "agents" / "captain")}
            replies[("agent", "list")] = {"agents": [captain]}
            replies[("pane", "list")]["panes"].append({"pane_id": "%captain", "tab_id": "t-captain"})
        if argv == ["agent", "start", "--help"]:
            return "[possible values: pi, grok]\n"
        if argv[:2] == ["pane", "process-info"]:
            group = 43 if argv[-1] == "%captain" else 42
            return json.dumps({"result": {"process_info": {"shell_pid": 42, "foreground_process_group_id": group}}})
        if tuple(argv) not in replies:
            return self.unexpected(argv)
        return json.dumps({"result": replies[tuple(argv)]})

    def backends(self, argv):
        module = lib("fleet_backends")
        return call_main(module.main, list(argv), lambda out, err: module.Io(
            env=self.env, home=self.home, cwd=self.work, now=lambda: NOW,
            out=out, err=err, herdr_run=self.herdr, fetch=self.unexpected))

    def agents(self, argv):
        module = lib("fleet_agents")
        return call_main(module.main, list(argv), lambda out, err: module.Io(
            env=self.env, cwd=self.work, home=self.home, now=NOW.timestamp,
            out=out, err=err, herdr_run=self.herdr, send_run=self.unexpected, sleep=self.unexpected))

    def policy(self, argv):
        module = lib("policy_cli")
        return call_main(module.main, list(argv), lambda out, err: module.Io(
            env=self.env, home=self.home, now=lambda: NOW, out=out, err=err))

    def status(self, argv):
        module, notify = lib("fleet_monitor"), lib("notify")
        host = notify.Host(system="Unsupported", env={}, which=lambda _name: None,
                           exists=lambda _path: False, osrelease="", run=self.unexpected,
                           local_time=lambda _now: time(0, 0))
        return call_main(module.main, list(argv), lambda out, err: module.Io(
            env=self.env, home=self.home, now=NOW.timestamp, sleep=self.unexpected,
            herdr_run=self.unexpected, proc=self.unexpected, units=self.unexpected,
            notify_host=host, system="Unsupported", out=out, err=err))

    def kickoff(self, argv):
        module = lib("kickoff")
        return call_main(module.main, list(argv), lambda out, err: module.Io(
            env=self.env, cwd=self.work / "agents" / "worker", herdr=lib("herdr").Herdr(self.herdr),
            git=self.unexpected,
            now=lambda: NOW, out=out, err=err))

    def hygiene(self, argv):
        out, err = io.StringIO(), io.StringIO()
        code = lib("repo_hygiene").main(
            list(argv), env=self.env, cwd=self.work, git=self.unexpected, out=out, err=err)
        return code, out.getvalue(), err.getvalue()
