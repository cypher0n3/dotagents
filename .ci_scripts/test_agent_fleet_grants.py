#!/usr/bin/env python3
"""Tests for fleet-monitor-policy grant add, list, and remove, and the quartermaster guard (docs/specs/agent-fleet.md,
Budget Allowance Policy)."""

from __future__ import annotations

import unittest

from agent_fleet_test_support import call_main
from fleet_budget_test_support import NOW, FakeHerdr, GrantCase, policy_cli, yamlio

REFUSED = "Error: budget decisions belong to the admiral or configured quartermaster (boss)\n"


class GrantCliTests(GrantCase):
    def test_operator_adds_lists_and_removes_a_grant(self) -> None:
        code, out, err = self.run_cli("add", "pro", "10", "--expires", "24h", "--models", "big, fast")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, f"added grant pro-20261212T120000Z in {self.policy_path}\n")
        self.assertEqual(self.grants(), [{
            "id": "pro-20261212T120000Z", "pool": "pro", "amount": 10, "until": "2026-12-13T12:00:00Z",
            "models": ["big", "fast"], "granted_by": {"role": "operator", "name": "operator", "pane": "outside herdr"},
            "granted_at": "2026-12-12T12:00:00Z"}])
        self.assertEqual(self.herdr.calls, [])
        code, out, _ = self.run_cli("list", pane="w1:p5")
        self.assertEqual(code, 0)
        self.assertIn("  expired: false\n", out)
        self.assertEqual(self.run_cli("remove", "pro-20261212T120000Z")[0], 0)
        self.assertEqual(self.grants(), [])
        self.assertEqual(self.events(), [
            "2026-12-12T12:00:00Z GRANT-ADD pro-20261212T120000Z pro 10 2026-12-13T12:00:00Z by operator",
            "2026-12-12T12:00:00Z GRANT-REMOVE pro-20261212T120000Z by operator"])
        self.assertEqual(self.run_cli("list")[1], "[]\n")

    def test_until_takes_a_timestamp_and_the_quartermaster_pane_may_grant(self) -> None:
        code, _, err = self.run_cli("add", "pro", "5", "--until", "2026-12-12 13:00-05:00", pane="w9:p1")
        self.assertEqual(code, 0, err)
        grant = self.grants()[0]
        self.assertEqual((grant["until"], grant["granted_by"]),
                         ("2026-12-12T18:00:00Z", {"role": "quartermaster", "name": "boss", "pane": "w9:p1"}))
        self.assertEqual(self.herdr.calls, [["agent", "list"]])
        self.assertIn("by boss", self.events()[0])

    def test_guard_refuses_other_panes_unreachable_herdr_and_pane_callers_on_money(self) -> None:
        cases = (("pro", "w1:p5", FakeHerdr()), ("pro", "w9:p1", FakeHerdr(reachable=False)),
                 ("pro", "w9:p1", FakeHerdr(pane=None)), ("cash", "w9:p1", FakeHerdr()))
        for pool, pane, fake in cases:
            with self.subTest(pool=pool, pane=pane):
                self.herdr = fake
                self.assertEqual(self.run_cli("add", pool, "5", "--until", "1h", pane=pane), (1, "", REFUSED))
        self.assertEqual((self.grants(), self.events()), ([], []))
        self.herdr = FakeHerdr()
        self.assertEqual(self.run_cli("add", "cash", "5", "--until", "1h", pane="")[0], 0)

    def test_without_one_quartermaster_name_no_pane_caller_is_allowed(self) -> None:
        data = yamlio.load_yaml(self.policy_path)
        del data["captains"][0]["quartermaster"], data["captains"][0]["quartermaster_inbox"]
        self.policy_path.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        # Add a second configured fleet so the single-fleet quartermaster rule (R-FLEET-146) does not apply.
        beta_policy = self.home / "cfg" / "agent-fleet" / "fleets" / "beta" / "policy.yaml"
        beta_policy.parent.mkdir(parents=True)
        beta_policy.write_text(yamlio.dump_yaml(data), encoding="utf-8")
        self.assertEqual(self.run_cli("add", "pro", "5", "--until", "1h", pane="w9:p1"),
                         (1, "", "Error: budget decisions belong to the admiral or configured quartermaster"
                          " (the operator)\n"))

    def test_remove_is_guarded_and_names_an_unknown_id(self) -> None:
        self.run_cli("add", "cash", "5", "--until", "1h")
        self.assertEqual(self.run_cli("remove", "cash-20261212T120000Z", pane="w9:p1"), (1, "", REFUSED))
        code, _, err = self.run_cli("remove", "nope")
        self.assertEqual((code, err), (1, "Error: no grant 'nope'; see: grant list\n"))

    def test_add_argument_errors_are_usage_errors(self) -> None:
        for argv, message in ((("pro", "0", "--until", "1h"), "argument amount: 0 must be 1 to 100"),
                              (("pro", "101", "--until", "1h"), "argument amount: 101 must be 1 to 100"),
                              (("zz", "5", "--until", "1h"), "argument pool: unknown pool 'zz'"),
                              (("pro", "5", "--until", "2026-12-12T11:00:00Z"),
                               "must be a timestamp or duration in the future"),
                              (("pro", "5", "--until", "soon"), "must be a timestamp or duration in the future")):
            with self.subTest(argv=argv):
                code, _, err = self.run_cli("add", *argv)
                self.assertEqual(code, 1)
                self.assertIn(message, err)
                self.assertIn("Example: fleet_monitor_policy.py", err)
        self.assertEqual(self.grants(), [])

    def test_set_refuses_budget_grants(self) -> None:
        argv = ["--fleet", "alpha", "set", "budget.grants.0.amount", "5"]
        code, _, err = call_main(policy_cli.main, argv, lambda out, e: policy_cli.Io(
            env=self.env, home=self.home, now=lambda: NOW, out=out, err=e, cwd=self.home))
        self.assertEqual((code, err), (1, "Error: budget.grants is written only by: grant add and grant remove\n"))


if __name__ == "__main__":
    unittest.main()
