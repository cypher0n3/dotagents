#!/usr/bin/env python3
"""The admiral holds the quartermaster duties when no quartermaster is configured (R-ARMADA-007, R-FLEET-146)."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import lib
from backends_test_support import BackendsCase, policy, yamlio

paths = lib("paths")
eventlog = lib("eventlog")
admiral_role = lib("admiral_role")
quartermaster_role = lib("quartermaster_role")


class AdmiralResourceDutiesTests(BackendsCase):
    """One agent is the admiral with no quartermaster block and carries hygiene and event_log."""

    def setUp(self) -> None:
        super().setUp()
        for fleet in ("alpha", "beta"):
            (self.home / fleet).mkdir()
            self.write_fleet(fleet, self.home / fleet, f"ws-{fleet}")
        self.beta = self.cfg / "agent-fleet" / "fleets" / "beta" / "policy.yaml"
        data = yamlio.plain(yamlio.load_yaml(self.beta))
        data.pop("quartermaster", None)
        data["admiral"] = {
            "name": "strategy", "inbox": str(self.home / "strategy-inbox"),
            "operator_inbox": str(self.home / "operator-inbox"), "urgent_push": [],
            "hygiene": {"branch_cap": 7, "worktree_cap": 3},
            "event_log": {"max_entries": 150},
        }
        self.beta.write_text(yamlio.dump_yaml(data), encoding="utf-8")

    def loaded(self) -> dict:
        """Return beta's validated policy."""
        return policy.PolicyStore(self.beta.parent).load_valid()

    def test_admiral_only_policy_is_valid_and_holds_the_resource_settings(self) -> None:
        loaded = self.loaded()
        self.assertNotIn("quartermaster", loaded)
        self.assertEqual(admiral_role.infrastructure(loaded)["hygiene"], {"branch_cap": 7, "worktree_cap": 3})
        self.assertEqual(eventlog.limits(loaded).max_entries, 150)
        self.assertEqual(quartermaster_role.resolve_role_holder(loaded, self.env, self.home), "strategy")

    def test_naming_one_agent_for_both_roles_says_to_omit_the_quartermaster(self) -> None:
        data = yamlio.plain(yamlio.load_yaml(self.beta))
        data["quartermaster"] = {**data["admiral"], "name": "STRATEGY"}
        self.assertIn("$.admiral.name: omit quartermaster; the admiral covers its duties",
                      policy.policy_errors(data))

    def test_registry_change_logs_to_the_admiral_fleet_event_log(self) -> None:
        code, _, err = self.backends_cli("add", "new-cloud", "--type", "cloud", "--lanes", "2")
        self.assertEqual(code, 0, err)
        beta_log = paths.state_dir(self.env, self.home, "beta") / eventlog.EVENT_LOG
        self.assertIn("BACKEND-ADD new-cloud", beta_log.read_text(encoding="utf-8"))
        self.assertFalse((paths.state_root(self.env, self.home) / eventlog.EVENT_LOG).exists())

    def test_admiral_pane_may_change_the_registry_and_others_are_told_who_decides(self) -> None:
        self.live_agents += [{"name": "strategy", "pane_id": "ws-beta:p1"},
                             {"name": "captain-alpha", "pane_id": "ws-alpha:p0"}]
        code, _, err = self.backends_cli("add", "x-cloud", "--type", "cloud", "--lanes", "1",
                                         "--ruling", "log:1", pane="ws-beta:p1")
        self.assertEqual(code, 0, err)
        code, _, err = self.backends_cli("set", "x-cloud", "notes", "hi", pane="ws-alpha:p0")
        self.assertEqual(code, 1)
        self.assertIn("backend registry changes belong to the admiral or configured quartermaster (strategy)", err)

    def test_grant_refusal_names_the_admiral_or_configured_quartermaster(self) -> None:
        self.live_agents.append({"name": "captain-beta", "pane_id": "ws-beta:p0"})
        pool = self.loaded()["budget"]["pools"][0]["name"]
        with self.assertRaisesRegex(lib("errors").FleetError,
                                    "budget decisions belong to the admiral or configured quartermaster ") as error:
            lib("grant_cli").guard(self.loaded(), pool, {**self.env, "HERDR_PANE_ID": "ws-beta:p0"},
                                   lib("herdr").Herdr(self.herdr_run), self.home)
        self.assertIn("(strategy)", str(error.exception))


if __name__ == "__main__":
    unittest.main()
