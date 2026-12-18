"""Shared fixtures for the backend registry tests: a private config tree, fleet policies, a fake herdr, and the
fleet_backends and policy CLIs."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, FakeHerdrRun, agent_list_json, call_main, lib
from fleet_budget_test_support import base_policy, pool_entry
from scratch_env import make_temp_dir

fleet_backends = lib("fleet_backends")
herdr = lib("herdr")
policy = lib("policy")
policy_cli = lib("policy_cli")
yamlio = lib("yamlio")

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


class BackendsCase(unittest.TestCase):
    """A private home with config and state roots, a fake herdr, and the two CLIs; holds no tests of its own.

    `agent list` answers with agents(), live_agents by default; `agent get` answers from panes.
    """

    def setUp(self) -> None:
        self.home = make_temp_dir(self)
        self.cfg = self.home / "cfg"
        self.state = self.home / "state"
        self.env = {"XDG_CONFIG_HOME": str(self.cfg), "XDG_STATE_HOME": str(self.state), "HOME": str(self.home)}
        self.default_reg = self.cfg / "agent-fleet" / "backends.yaml"
        self.live_agents: list[dict] = []
        self.panes: dict[str, str] = {}
        self.fetched = b""
        self.herdr_run = FakeHerdrRun({("agent", "list"): lambda _argv: agent_list_json(*self.agents()),
                                       ("agent", "get"): self.agent_get})

    def agents(self) -> list[dict]:
        """Return the agents `herdr agent list` reports."""
        return self.live_agents

    def agent_get(self, argv: list[str]) -> str:
        """Answer `herdr agent get NAME` from panes, or fail as herdr does for an unknown name."""
        name = argv[2]
        if name in self.panes:
            return json.dumps({"result": {"agent": {"name": name, "pane_id": self.panes[name]}}})
        raise herdr.HerdrUnavailable("not found")

    def write_fleet(self, fleet: str, work_area: Path, workspace: str, registry: str | None = None) -> Path:
        """Write a one-captain fleet policy, naming a registry path when one is given; return its path."""
        data = base_policy(pool_entry())
        data["work"].pop("todos", None)
        captain = policy.new_captain("work_area", str(work_area), NO_XDG_ENV)
        captain["name"] = f"captain-{fleet}"
        captain["workspace_id"] = workspace
        captain["worker_workspace_id"] = workspace
        data["captains"] = [captain]
        if registry is not None:
            data["backends"] = {"registry": registry}
        path = self.cfg / "agent-fleet" / "fleets" / fleet / "policy.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        return path

    def backends_cli(self, *argv: str, pane: str | None = None) -> tuple[int, str, str]:
        """Run fleet_backends.py, from inside herdr pane PANE when one is given."""
        env = {**self.env, **({"HERDR_PANE_ID": pane} if pane is not None else {})}
        return call_main(fleet_backends.main, list(argv), lambda out, err: fleet_backends.Io(
            env=env, home=self.home, now=lambda: NOW, out=out, err=err, herdr_run=self.herdr_run,
            fetch=lambda _url, _timeout: self.fetched))

    def policy_cli(self, fleet: str, *argv: str, pane: str | None = None) -> tuple[int, str, str]:
        """Run fleet_monitor_policy.py for FLEET, from inside herdr pane PANE when one is given."""
        env = {**self.env, **({"HERDR_PANE_ID": pane} if pane is not None else {})}
        return call_main(policy_cli.main, ["--fleet", fleet, *argv], lambda out, err: policy_cli.Io(
            env=env, home=self.home, now=lambda: NOW, out=out, err=err, cwd=self.home, herdr_run=self.herdr_run))

    def parse(self, text: str) -> dict:
        """Parse YAML command output."""
        path = self.home / "out.yaml"
        path.write_text(text, encoding="utf-8")
        return yamlio.plain(yamlio.load_yaml(path))


class CustomRegistryCase(BackendsCase):
    """Fleet alpha names a registry outside the default path, with one local and one cloud backend, a board, and one
    working agent; holds no tests of its own."""

    def setUp(self) -> None:
        super().setUp()
        self.alpha_work = self.home / "alpha"
        self.alpha_work.mkdir()
        self.custom_reg = self.home / "custom" / "backends.yaml"
        self.custom_reg.parent.mkdir(parents=True)
        self.custom_reg.write_text(
            yamlio.dump_yaml({
                "backends": [
                    {
                        "name": "gpu-a",
                        "type": "local",
                        "endpoint": "http://gpu-a.example:8080",
                        "models": ["m1"],
                        "lanes": 4,
                        "status": "available",
                        "load": {"kind": "prometheus", "path": "/metrics", "metric": "req"},
                        "lane_limits": [{"holder": "alpha", "lanes": 3, "ruling": "log:1"}],
                    },
                    {
                        "name": "example-cloud",
                        "type": "cloud",
                        "lanes": 6,
                        "status": "available",
                        "lane_limits": [{"holder": "alpha", "lanes": 4, "ruling": "log:1"}],
                    },
                ]
            }),
            encoding="utf-8",
        )
        self.write_fleet("alpha", self.alpha_work, "ws-a", registry=str(self.custom_reg))
        (self.alpha_work / "agents").mkdir(parents=True, exist_ok=True)
        (self.alpha_work / "agents" / "fleet-config.yaml").write_text(
            yamlio.dump_yaml({
                "agents": {
                    "coder": {"purpose": "code", "kind": "claude", "backend": "example-cloud"},
                }
            }),
            encoding="utf-8",
        )
        todos_path = self.alpha_work / "agents" / "_data" / "todos.yaml"
        todos_path.parent.mkdir(parents=True, exist_ok=True)
        todos_path.write_text(
            yamlio.dump_yaml({
                "todos": [
                    {"id": "t1", "status": "pending", "assignee": {"kind": "agent", "name": "coder"}},
                    {"id": "t2", "status": "pending"},  # unassigned pool card -> NOT actionable
                    {"id": "t3", "status": "pending", "assignee": {"kind": "human", "name": "op"}},
                    {"id": "t4", "status": "in_progress", "assignee": {"kind": "agent", "name": "coder"}},
                ]
            }),
            encoding="utf-8",
        )
        self.panes["captain-alpha"] = "ws-a:p0"
        self.fetched = b"req 1\n"
        # Real herdr agent list payload uses `agent` and `agent_status` (NOT `kind`/`status`).
        self.live_agents = [
            {
                "name": "coder",
                "pane_id": "ws-a:p1",
                "workspace_id": "ws-a",
                "agent": "claude",
                "agent_status": "working",
            },
        ]
