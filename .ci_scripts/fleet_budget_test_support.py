"""Shared budget fixtures for the agent-fleet tests: policy pools and the grant CLI against a fake herdr."""

from __future__ import annotations

import copy
import json
import unittest
from datetime import datetime, timezone

from agent_fleet_test_support import call_main, lib
from scratch_env import make_temp_dir

herdr = lib("herdr")
policy = lib("policy")
policy_cli = lib("policy_cli")
yamlio = lib("yamlio")
file_repair = policy.file_repair

NOW = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
CHEAP = [{"model": "small", "effort": "low"}]


def pool_entry(**extra: object) -> dict:
    entry = {"name": "pro", "meter": {"command": ["meter"]}, "allowance": {"cheap_models": list(CHEAP)}}
    entry.update(extra)
    return entry


def base_policy(*pools: dict, **budget_keys: object) -> dict:
    data = copy.deepcopy(policy.DEFAULT_POLICY)
    data["captains"] = [{"name": "captain", "work_area": "/w", "inbox": "/w/i", "workspace_id": "w1",
                         "worker_workspace_id": "w1"}]
    data["work"]["todos"] = "t.yaml"
    data["budget"] = {"pools": list(pools or [pool_entry()]), **budget_keys}
    return policy.with_defaults(data)


class FakeHerdr:
    """Lists the quartermaster's live agent row, or fails like an unreachable server."""

    def __init__(self, pane: str | None = "w9:p1", reachable: bool = True) -> None:
        self.pane = pane
        self.reachable = reachable
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str]) -> str:
        self.calls.append(argv)
        if not self.reachable:
            raise herdr.HerdrUnavailable("herdr not found in PATH")
        return json.dumps({"result": {"agents": [{"name": "boss", "pane_id": self.pane}] if self.pane else []}})


class GrantCase(unittest.TestCase):
    """A fleet policy with two budget pools and a quartermaster, and the grant CLI; holds no tests of its own."""

    def setUp(self) -> None:
        self.home = make_temp_dir(self)
        data = base_policy(pool_entry(), {**pool_entry(), "name": "cash", "money": True})
        data["captains"][0]["quartermaster"] = "boss"
        data["captains"][0]["quartermaster_inbox"] = "/w/coord"
        self.policy_path = self.home / "cfg" / "agent-fleet" / "fleets" / "alpha" / "policy.yaml"
        self.policy_path.parent.mkdir(parents=True)
        self.policy_path.write_text(yamlio.dump_yaml(file_repair.schema_order(data, policy.policy_schema())),
                                    encoding="utf-8")
        self.log = self.home / "state" / "fleet-monitor" / "alpha" / "event_log.yaml"
        self.env = {"XDG_CONFIG_HOME": str(self.home / "cfg"), "XDG_STATE_HOME": str(self.home / "state"),
                    "HOME": str(self.home)}
        self.herdr = FakeHerdr()

    def run_cli(self, *argv: str, pane: str | None = None) -> tuple[int, str, str]:
        env = {**self.env, **({"HERDR_PANE_ID": pane} if pane is not None else {})}
        return call_main(policy_cli.main, ["--fleet", "alpha", "grant", *argv], lambda out, err: policy_cli.Io(
            env=env, home=self.home, now=lambda: NOW, out=out, err=err, cwd=self.home, herdr_run=self.herdr))

    def grants(self) -> list[dict]:
        return (yamlio.load_yaml(self.policy_path).get("budget") or {}).get("grants") or []

    def events(self) -> list[str]:
        return yamlio.load_yaml(self.log) if self.log.is_file() else []
