#!/usr/bin/env python3
"""Tests for the host-scoped single-fleet quartermaster role (R-FLEET-030, 051, 098, 143, 146)."""

from __future__ import annotations

import argparse
import copy
import tempfile
import unittest
from pathlib import Path

from agent_fleet_test_support import NO_XDG_ENV, lib
from backends_test_support import BackendsCase
from fleet_budget_test_support import base_policy, pool_entry

agent_live = lib("agent_live")
fleet_agents = lib("fleet_agents")
herdr = lib("herdr")
policy = lib("policy")
wakefile = lib("wakefile")
yamlio = lib("yamlio")


class SingleFleetRoleTests(BackendsCase):
    def setUp(self) -> None:
        super().setUp()
        self.panes.update({"captain-a": "w1:p1", "captain-b": "w1:p2", "worker": "w1:p3"})
        self.default_reg.parent.mkdir(parents=True, exist_ok=True)
        self.default_reg.write_text(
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

    def agents(self) -> list[dict]:
        return [{"name": name, "pane_id": pane} for name, pane in self.panes.items()]

    def _write_fleet(self, fleet: str, captains: list[str], quartermaster_captain: str | None = None) -> Path:
        data = base_policy(pool_entry(), pool_entry(name="cash", money=True))
        captain_entries = []
        for idx, name in enumerate(captains):
            entry = policy.new_captain("work_area", str(self.home / f"{fleet}_{name}"), NO_XDG_ENV)
            entry["name"] = name
            entry["worker_workspace_id"] = f"ws-{fleet}-{idx}"
            captain_entries.append(entry)
        data["captains"] = captain_entries
        if quartermaster_captain is not None:
            data["quartermaster_captain"] = quartermaster_captain
        path = self.cfg / "agent-fleet" / "fleets" / fleet / "policy.yaml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        return path

    def grant_caller(self, fleet: str, pool: str, pane: str) -> dict:
        """Exercise the shared record-writer guard independently of resource-policy lookup."""
        data = policy.PolicyStore(self.cfg / "agent-fleet" / "fleets" / fleet).load_valid()
        return lib("grant_cli").guard(data, pool, {**self.env, "HERDR_PANE_ID": pane},
                                      herdr.Herdr(self.herdr_run), self.home)

    def test_single_fleet_requires_explicit_resource_authority_except_money(self) -> None:
        self._write_fleet("alpha", ["captain-a"], quartermaster_captain="captain-a")
        # Explicit legacy authority permits grants; no implicit role is assigned.
        # Captain-a can grant on non-money pool, cannot grant on money pool; worker cannot grant.
        self.assertEqual(self.grant_caller("alpha", "pro", "w1:p1")["name"], "captain-a")
        for pool, pane in (("cash", "w1:p1"), ("pro", "w1:p3")):
            with self.assertRaisesRegex(lib("errors").FleetError, "captain-a"):
                self.grant_caller("alpha", pool, pane)

        # Captain-a can mutate registry status/notes without --ruling; worker cannot.
        code, _, err = self.backends_cli("set", "example-cloud", "status", "reserved", pane="w1:p1")
        self.assertEqual(code, 0, err)
        code, _, err = self.backends_cli("set", "example-cloud", "status", "away", pane="w1:p3")
        self.assertEqual(code, 1)

        # Check passes cleanly with no quartermaster warning.
        code, out, err = self.policy_cli("alpha", "check")
        self.assertEqual(code, 0, err)
        self.assertNotIn("quartermaster", out.lower())

        # Wake body includes quartermaster role line when rendered with quartermaster_role.
        text = wakefile.render(wakefile.WakeBody(reasons=["backlog-review"], quartermaster_role="captain-a"), {})
        self.assertIn("Quartermaster role: captain-a", text)

    def test_single_fleet_multi_captain_requires_quartermaster_captain(self) -> None:
        self._write_fleet("alpha", ["captain-a", "captain-b"])
        # No quartermaster_captain -> neither captain can grant or mutate registry, and check reports it.
        with self.assertRaisesRegex(lib("errors").FleetError, "the operator"):
            self.grant_caller("alpha", "pro", "w1:p1")
        code, _, _ = self.backends_cli("set", "example-cloud", "status", "reserved", pane="w1:p1")
        self.assertEqual(code, 1)
        code, out, _ = self.policy_cli("alpha", "check")
        self.assertEqual(code, 0)
        self.assertIn("quartermaster_captain", out)

        # Designate captain-a -> captain-a can grant and mutate registry, captain-b cannot.
        self._write_fleet("alpha", ["captain-a", "captain-b"], quartermaster_captain="captain-a")
        self.assertEqual(self.grant_caller("alpha", "pro", "w1:p1")["name"], "captain-a")
        with self.assertRaisesRegex(lib("errors").FleetError, "captain-a"):
            self.grant_caller("alpha", "pro", "w1:p2")
        self.assertEqual(
            self.backends_cli("set", "example-cloud", "status", "reserved", pane="w1:p1")[0],
            0,
        )
        self.assertEqual(
            self.backends_cli("set", "example-cloud", "status", "away", pane="w1:p2")[0],
            1,
        )
        code, out, _ = self.policy_cli("alpha", "check")
        self.assertEqual(code, 0)
        self.assertNotIn("quartermaster_captain", out)

        # Invalid quartermaster_captain naming non-existent captain is rejected by policy validation.
        bad = copy.deepcopy(policy.DEFAULT_POLICY)
        bad["captains"] = [policy.new_captain("work_area", str(self.home / "x"), NO_XDG_ENV)]
        bad["quartermaster_captain"] = "nobody"
        self.assertTrue(policy.policy_errors(bad))

    def test_two_fleets_without_quartermaster_ends_single_fleet_rule(self) -> None:
        self._write_fleet("alpha", ["captain-a"])
        self._write_fleet("beta", ["captain-b"])
        with self.assertRaisesRegex(lib("errors").FleetError, "the operator"):
            self.grant_caller("alpha", "pro", "w1:p1")
        code, _, _ = self.backends_cli("set", "example-cloud", "status", "reserved", pane="w1:p1")
        self.assertEqual(code, 1)
        code, out, _ = self.policy_cli("alpha", "check")
        self.assertEqual(code, 0)
        self.assertIn("quartermaster is needed", out)

    def test_a_budget_only_policy_is_not_a_second_fleet(self) -> None:
        """Fleet Budget, Budget-Only Policies: it counts in no one-fleet rule, so alpha keeps that rule."""
        path = self.cfg / "agent-fleet" / "fleets" / "qm" / "policy.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(yamlio.dump_yaml({"quartermaster": {
            "name": "qm", "inbox": "/q", "operator_inbox": "/o", "hygiene": {"branch_cap": 3, "worktree_cap": 3}},
            "budget": {"pools": []}}), encoding="utf-8")
        self.assertEqual([name for name, _ in policy.crew_fleets(self.env, self.home)], [])
        self._write_fleet("alpha", ["captain-a", "captain-b"])
        code, out, _ = self.policy_cli("alpha", "check")
        self.assertEqual(code, 0)
        self.assertIn("quartermaster_captain", out)
        self.assertNotIn("quartermaster is needed", out)
        self._write_fleet("alpha", ["captain-a", "captain-b"], quartermaster_captain="captain-a")
        self.assertEqual([name for name, _ in policy.crew_fleets(self.env, self.home)], ["alpha"])
        self.assertEqual(self.grant_caller("alpha", "pro", "w1:p1")["name"], "captain-a")
        # The host has two role holders, qm and captain-a, so neither is the host's registry writer.
        self.assertEqual(self.backends_cli("set", "example-cloud", "status", "reserved", pane="w1:p1")[0], 1)
        io = argparse.Namespace(env=self.env, home=self.home)
        log, _ = lib("fleet_backends")._event_log_target(argparse.Namespace(fleet=None), io)
        # Registry events go to the host's quartermaster, found before any one-fleet fallback.
        self.assertEqual(log, self.state / "fleet-monitor" / "qm" / "event_log.yaml")


class SingleFleetQuartermasterSeatTests(unittest.TestCase):
    def test_fleet_agents_lets_a_single_fleet_quartermaster_captain_act_on_any_seat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "cfg"
            data = copy.deepcopy(policy.DEFAULT_POLICY)
            captain_a = policy.new_captain("work_area", str(root), NO_XDG_ENV)
            captain_a["name"] = "captain-a"
            captain_a["worker_workspace_id"] = "ws-a"
            captain_b = policy.new_captain("work_area", str(root), NO_XDG_ENV)
            captain_b["name"] = "captain-b"
            captain_b["worker_workspace_id"] = "ws-b"
            data["captains"] = [captain_a, captain_b]
            data["quartermaster_captain"] = "captain-a"
            pol_path = cfg / "agent-fleet" / "fleets" / "alpha" / "policy.yaml"
            pol_path.parent.mkdir(parents=True)
            pol_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")

            env = {"XDG_CONFIG_HOME": str(cfg), "HOME": str(root), "HERDR_PANE_ID": "ws-a:p0"}
            io = fleet_agents.Io(env=env, cwd=root, home=root, now=lambda: 1.0, out=None, err=None)
            entries = {
                "captain-a": {"purpose": "captain a", "kind": "pi"},
                "captain-b": {"purpose": "captain b", "kind": "pi"},
                "coder": {"purpose": "code", "kind": "pi", "captain": "captain-b"},
            }
            live = [
                herdr.Seat(pane="ws-a:p0", name="captain-a", kind="pi", state="idle", workspace="ws-a", session=""),
                herdr.Seat(pane="ws-b:p0", name="captain-b", kind="pi", state="idle", workspace="ws-b", session=""),
                herdr.Seat(pane="ws-b:p1", name="coder", kind="pi", state="idle", workspace="ws-b", session=""),
            ]
            target_coder = agent_live.Target(None, {}, "coder", entries["coder"], {}, root / "coder")
            target_captain_b = agent_live.Target(None, {}, "captain-b", entries["captain-b"], {}, root / "captain-b")
            # captain-a (single-fleet quartermaster) may act on coder (captain-b's worker) and on captain-b.
            permit = lib("agent_permit")
            self.assertEqual(permit.caller(io, target_coder, live, "alpha", action="stop"), "captain-a")
            self.assertEqual(permit.caller(io, target_captain_b, live, "alpha", action="stop"), "captain-a")


if __name__ == "__main__":
    unittest.main()
