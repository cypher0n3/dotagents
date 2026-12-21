"""Shared budget fixtures for the agent-fleet tests: policy pools and the grant CLI against a fake herdr."""

from __future__ import annotations

import copy
import json
import os
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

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
    if entry.get("money"):
        entry.setdefault("unit", "amount")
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
        data = base_policy(pool_entry(), pool_entry(name="cash", money=True))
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


def fixed_timezone(test: unittest.TestCase, zone: str = "UTC") -> None:
    """Fix the process timezone at the real local-time boundary and restore it after the test."""
    patch = mock.patch.dict(os.environ, {"TZ": zone})
    patch.start()
    time.tzset()
    test.addCleanup(time.tzset)
    test.addCleanup(patch.stop)


def record_entry(kind="target", value=101, **extra):
    """Return a sourced record payload for append and carry tests."""
    result = {"pool": "pro", "kind": kind, "scope": {}, "source": {"text": "use it", "date": "2026-12-12"},
              "set_by": {"role": "operator", "name": "operator", "pane": "outside herdr"}}
    if kind != "hold":
        result["value"] = value
    result.update(extra)
    return result


class CheckinCase(GrantCase):
    """Offline resource policy and fixed-clock budget reporting commands."""

    def setUp(self):
        super().setUp()
        fixed_timezone(self)
        data = yamlio.load_yaml(self.policy_path)
        data["quartermaster"] = {"name": "boss", "inbox": "/w/q", "operator_inbox": "/w/o", "urgent_push": [],
                                 "hygiene": {"branch_cap": 3, "worktree_cap": 3}}
        self.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        self.state = self.home / "state" / "quartermaster"

    def command(self, *argv):
        cli = lib("budget_cli")
        return call_main(cli.main, ["--fleet", "alpha", *argv], lambda out, err: cli.Io(
            env=self.env, home=self.home, now=lambda: NOW, out=out, err=err, herdr_run=self.herdr))

    def history(self, *lines):
        """Write event history in the temporary resource log."""
        self.log.parent.mkdir(parents=True, exist_ok=True)
        self.log.write_text(yamlio.dump_yaml(list(lines)), encoding="utf-8")

    def sample(self, used=50, at=NOW, pool="pro", **times):
        """Return a timestamped meter event with explicit test windows."""
        reading = meter.Reading(at, used, times.get("start", NOW - timedelta(days=2)),
                                times.get("resets", NOW + timedelta(days=5)),
                                value_kind=times.get("kind", "used_percent"))
        return meter.fmt(at) + " " + meter.meter_text(pool, reading)


meter = lib("meter")
sender = lib("sender")


class WatchCase(GrantCase):
    """Offline watch process boundaries and fixed clock; inherited by watch acceptance tests."""
    def setUp(self):
        super().setUp()
        fixed_timezone(self)
        self.now = NOW
        self.used = 40
        self.start = NOW - timedelta(days=1, hours=12)
        self.reset = NOW + timedelta(hours=12)
        self.rows = [{"name": name, "pane_id": f"w1:p{index}", "workspace_id": "w1",
                      "agent": "codex", "agent_status": "working"}
                     for index, name in enumerate(("worker", "captain", "boss", "coord"), 1)]
        self.sent = []
        self.send_argv = []
        self.outcomes = {}
        self.pushes = []
        self.push_code = 0
        data = yamlio.load_yaml(self.policy_path)
        data["captains"][0]["work_area"] = str(self.home / "work")
        data["budget"]["pools"] = [{"name": "pro", "meter": {"command": ["fake-meter"]},
                                    "allowance": {"cheap_models": [{"model": "small", "effort": "low"}]},
                                    "members": [{"agent_kind": "codex"}], "coordinators": ["coord"]}]
        data["quartermaster"] = {"name": "boss", "inbox": str(self.home / "q"),
                                 "operator_inbox": str(self.home / "operator"), "urgent_push": [],
                                 "hygiene": {"branch_cap": 3, "worktree_cap": 3}}
        self.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        self.state_path = self.home / "state" / "quartermaster" / "budget-watch.yaml"
        self.reading_error = ""
        self.kind = "used_percent"
        self.add_record("day-target", "50")
        self.add_record("target", "100")

    def add_record(self, kind, value):
        code, _, err = self.command("add", kind, "pro", value)
        self.assertEqual(code, 0, err)

    def command(self, *words):
        return call_main(lib("budget_cli").main, ["--fleet", "alpha", *words], lambda out, err: lib("budget_cli").Io(
            env=self.env, home=self.home, now=lambda: self.now, out=out, err=err, herdr_run=self.herdr))

    def fake_send(self, argv, _env, timeout=None):
        if "prompt" not in argv:
            self.assertEqual(timeout, 30)
            self.pushes.append(argv)
            return self.push_code, "", ""
        self.send_argv.append(argv)
        target = argv[argv.index("prompt") + 1]
        body = Path(argv[argv.index("--file") + 1]).read_text(encoding="utf-8")
        self.sent.append((target, body))
        return self.outcomes.get(target, 0), "", ""

    def tick(self, dry=False):
        reading = meter.Reading(self.now, self.used, self.start, self.reset,
                                error=self.reading_error, value_kind=self.kind)
        rows = json.dumps({"result": {"agents": self.rows}})
        with mock.patch.object(meter, "read", return_value=reading), \
                mock.patch.object(sender, "proc_runner", side_effect=self.fake_send), \
                mock.patch.object(self, "herdr", return_value=rows):
            return self.command("watch", *(["--dry-run"] if dry else []))

    def advance(self, used):
        self.now += timedelta(minutes=5)
        self.used = used

    def change_policy(self, edit):
        data = yamlio.load_yaml(self.policy_path)
        edit(data)
        self.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")

    def names(self, kind="STOP"):
        return [name for name, text in self.sent if text.startswith(kind + " ")]
