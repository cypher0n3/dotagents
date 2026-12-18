#!/usr/bin/env python3
"""Tests for Step 5: host-scoped single-fleet coordinator role (R-FLEET-030, 051, 098, 143, 146)."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, call_main, lib
from test_agent_fleet_budget import base_policy, pool_entry

coordinator_role = lib("coordinator_role")
fleet_backends = lib("fleet_backends")
herdr = lib("herdr")
policy = lib("policy")
policy_cli = lib("policy_cli")
wakefile = lib("wakefile")
yamlio = lib("yamlio")

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


class SingleFleetRoleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.cfg = self.home / "cfg"
        self.state = self.home / "state"
        self.env = {
            "XDG_CONFIG_HOME": str(self.cfg),
            "XDG_STATE_HOME": str(self.state),
            "HOME": str(self.home),
        }
        self.panes: dict[str, str] = {"lead-a": "w1:p1", "lead-b": "w1:p2", "worker": "w1:p3"}
        self.reg_path = self.cfg / "agent-fleet" / "backends.yaml"
        self.reg_path.parent.mkdir(parents=True, exist_ok=True)
        self.reg_path.write_text(
            yamlio.dump_yaml({
                "backends": [{
                    "name": "example-cloud",
                    "type": "cloud",
                    "lanes": 4,
                    "status": "available",
                }]
            }),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _herdr_run(self, argv: list[str]) -> str:
        if argv[:2] == ["agent", "get"]:
            name = argv[2]
            if name in self.panes:
                return json.dumps({"result": {"agent": {"name": name, "pane_id": self.panes[name]}}})
            raise herdr.HerdrUnavailable("not found")
        raise herdr.HerdrUnavailable("unexpected")

    def _write_fleet(self, fleet: str, leads: list[str], coordinator_lead: str | None = None) -> Path:
        data = base_policy(pool_entry(), {**pool_entry(), "name": "cash", "money": True})
        lead_entries = []
        for idx, name in enumerate(leads):
            entry = policy.new_lead("work_area", str(self.home / f"{fleet}_{name}"), NO_XDG_ENV)
            entry["name"] = name
            entry["worker_workspace_id"] = f"ws-{fleet}-{idx}"
            lead_entries.append(entry)
        data["leads"] = lead_entries
        if coordinator_lead is not None:
            data["coordinator_lead"] = coordinator_lead
        path = self.cfg / "agent-fleet" / "fleets" / fleet / "policy.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        return path

    def _policy_cli(self, fleet: str, *argv: str, pane: str | None = None) -> tuple[int, str, str]:
        env = {**self.env, **({"HERDR_PANE_ID": pane} if pane is not None else {})}
        return call_main(
            policy_cli.main,
            ["--fleet", fleet, *argv],
            lambda out, err: policy_cli.Io(
                env=env, home=self.home, now=lambda: NOW, out=out, err=err,
                cwd=self.home, herdr_run=self._herdr_run,
            ),
        )

    def _backends_cli(self, *argv: str, pane: str | None = None) -> tuple[int, str, str]:
        env = {**self.env, **({"HERDR_PANE_ID": pane} if pane is not None else {})}
        return call_main(
            fleet_backends.main,
            list(argv),
            lambda out, err: fleet_backends.Io(
                env=env, home=self.home, now=lambda: NOW, out=out, err=err,
                herdr_run=self._herdr_run,
            ),
        )

    def test_single_fleet_single_lead_holds_coordinator_role_except_money(self) -> None:
        self._write_fleet("alpha", ["lead-a"])
        # Lead-a can grant on non-money pool, cannot grant on money pool; worker cannot grant.
        code, _, err = self._policy_cli("alpha", "grant", "add", "pro", "10", "--until", "1h", pane="w1:p1")
        self.assertEqual(code, 0, err)
        code, _, err = self._policy_cli("alpha", "grant", "add", "cash", "10", "--until", "1h", pane="w1:p1")
        self.assertEqual(code, 1)
        self.assertIn("lead-a", err)
        code, _, err = self._policy_cli("alpha", "grant", "add", "pro", "10", "--until", "1h", pane="w1:p3")
        self.assertEqual(code, 1)
        self.assertIn("lead-a", err)

        # Lead-a can mutate registry status/notes without --ruling; worker cannot.
        code, _, err = self._backends_cli("set", "example-cloud", "status", "reserved", pane="w1:p1")
        self.assertEqual(code, 0, err)
        code, _, err = self._backends_cli("set", "example-cloud", "status", "away", pane="w1:p3")
        self.assertEqual(code, 1)

        # Check passes cleanly with no coordinator warning.
        code, out, err = self._policy_cli("alpha", "check")
        self.assertEqual(code, 0, err)
        self.assertNotIn("coordinator", out.lower())

        # Wake body includes coordinator role line when rendered with coordinator_role.
        text = wakefile.render(wakefile.WakeBody(reasons=["backlog-review"], coordinator_role="lead-a"), {})
        self.assertIn("Coordinator role: lead-a", text)

    def test_single_fleet_multi_lead_requires_coordinator_lead(self) -> None:
        self._write_fleet("alpha", ["lead-a", "lead-b"])
        # No coordinator_lead -> neither lead can grant or mutate registry, and check reports it.
        code, _, err = self._policy_cli("alpha", "grant", "add", "pro", "10", "--until", "1h", pane="w1:p1")
        self.assertEqual(code, 1)
        self.assertIn("the operator", err)
        code, _, _ = self._backends_cli("set", "example-cloud", "status", "reserved", pane="w1:p1")
        self.assertEqual(code, 1)
        code, out, _ = self._policy_cli("alpha", "check")
        self.assertEqual(code, 0)
        self.assertIn("coordinator_lead", out)

        # Designate lead-a -> lead-a can grant and mutate registry, lead-b cannot.
        self._write_fleet("alpha", ["lead-a", "lead-b"], coordinator_lead="lead-a")
        self.assertEqual(
            self._policy_cli("alpha", "grant", "add", "pro", "10", "--until", "1h", pane="w1:p1")[0],
            0,
        )
        self.assertEqual(
            self._policy_cli("alpha", "grant", "add", "pro", "10", "--until", "1h", pane="w1:p2")[0],
            1,
        )
        self.assertEqual(
            self._backends_cli("set", "example-cloud", "status", "reserved", pane="w1:p1")[0],
            0,
        )
        self.assertEqual(
            self._backends_cli("set", "example-cloud", "status", "away", pane="w1:p2")[0],
            1,
        )
        code, out, _ = self._policy_cli("alpha", "check")
        self.assertEqual(code, 0)
        self.assertNotIn("coordinator_lead", out)

        # Invalid coordinator_lead naming non-existent lead is rejected by policy validation.
        bad = copy.deepcopy(policy.DEFAULT_POLICY)
        bad["leads"] = [policy.new_lead("work_area", str(self.home / "x"), NO_XDG_ENV)]
        bad["coordinator_lead"] = "nobody"
        self.assertTrue(policy.policy_errors(bad))

    def test_two_fleets_without_coordinator_ends_single_fleet_rule(self) -> None:
        self._write_fleet("alpha", ["lead-a"])
        self._write_fleet("beta", ["lead-b"])
        code, _, err = self._policy_cli("alpha", "grant", "add", "pro", "10", "--until", "1h", pane="w1:p1")
        self.assertEqual(code, 1)
        self.assertIn("the operator", err)
        code, _, _ = self._backends_cli("set", "example-cloud", "status", "reserved", pane="w1:p1")
        self.assertEqual(code, 1)
        code, out, _ = self._policy_cli("alpha", "check")
        self.assertEqual(code, 0)
        self.assertIn("coordinator is needed", out)


if __name__ == "__main__":
    unittest.main()
