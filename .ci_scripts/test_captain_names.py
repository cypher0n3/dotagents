#!/usr/bin/env python3
"""Tests for policy captain names, and for a fleet with an admiral and no captain (R-FLEET-222, R-FLEET-223)."""

from __future__ import annotations

import io
import unittest
from datetime import datetime, timezone

from agent_fleet_setup_support import CONFIG, World, findings, item
from agent_fleet_test_support import agent, agent_list_json, call_main, lib
from scratch_env import make_temp_dir

notice = lib("skills_sync_notice")
policy = lib("policy")
policy_cli = lib("policy_cli")
yamlio = lib("yamlio")

NOW = datetime(2026, 12, 25, tzinfo=timezone.utc)
ADMIRAL = {"name": "flagship", "inbox": "/srv/inbox", "operator_inbox": "/srv/operator"}


class NamesCase(unittest.TestCase):
    """The setup check's temporary work root, with a policy for its fleet."""

    def setUp(self) -> None:
        self.base = make_temp_dir(self)
        self.world = World(self.base)

    def write_policy(self, *names: str, **changes: object) -> None:
        """Store a policy with one captain per name, all working in the world's work root."""
        captains = []
        for index, name in enumerate(names):
            captain = policy.new_captain("work_area", str(self.world.root), self.world.env)
            captains.append({**captain, "name": name, "worker_workspace_id": f"w{index}"})
        directory = self.base / "cfg" / "agent-fleet" / "fleets" / "demo"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "policy.yaml").write_text(
            yamlio.dump_yaml({**policy.DEFAULT_POLICY, "captains": captains, **changes}), encoding="utf-8")

    def write_admiral_fleet(self) -> None:
        """Turn the world into a fleet led by the admiral flagship, with no captain."""
        self.world.write_config(CONFIG.replace("  captain:\n    role: captain\n", "  flagship:\n    role: admiral\n")
                                .replace("captain: captain", "captain: flagship"))
        (self.world.agents / "captain").rename(self.world.agents / "flagship")
        self.world.herdr.answers[("agent", "list")] = agent_list_json(agent("w:1", "flagship", "claude"))

    def check(self) -> tuple[int, str, str]:
        """Run `fleet_monitor_policy.py check` for the fleet."""
        return call_main(policy_cli.main, ["--fleet", "demo", "check"], lambda out, err: policy_cli.Io(
            env=self.world.env, home=self.base / "home", now=lambda: NOW, out=out, err=err, cwd=self.world.root))


class PolicyCaptainNameTests(NamesCase):
    def test_a_captain_in_the_map_passes_in_any_case_even_with_the_default_name(self) -> None:
        self.write_policy("Captain")
        code, out, err = self.check()
        self.assertEqual(code, 0, err)
        self.assertNotIn("Warning", out)
        code, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual((code, findings(document)), (0, []))
        self.assertEqual(item(document, "names", "policy-captains.0.name")["status"], "present")

    def test_a_placeholder_with_no_entry_names_the_real_captain_in_the_fix(self) -> None:
        self.world.write_config(CONFIG.replace("  captain:\n", "  Rook:\n")
                                .replace("captain: captain", "captain: Rook"))
        (self.world.agents / "captain").rename(self.world.agents / "Rook")
        self.write_policy("captain")
        fix = "fleet_monitor_policy.py --fleet demo set captains.0.name Rook"
        code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("placeholder", err)
        self.assertIn(fix, err)
        code, document, _, _ = self.world.run("--fleet", "demo")
        entry = item(document, "names", "policy-captains.0.name")
        self.assertEqual((code, entry["status"]), (3, "wrong"))
        self.assertIn(fix, entry["detail"])

    def test_the_index_of_the_unmatched_captain_is_named(self) -> None:
        self.write_policy("captain", "ghost")
        code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("captains.1.name 'ghost' has no entry", err)
        self.assertNotIn("captains.0.name", err)

    def test_with_no_map_a_placeholder_warns_and_another_name_passes(self) -> None:
        (self.world.agents / "fleet-config.yaml").unlink()
        for name, warned in (("captain2", True), ("rook", False)):
            with self.subTest(name=name):
                self.write_policy(name)
                code, out, err = self.check()
                self.assertEqual(code, 0, err)
                self.assertEqual("Warning: captains.0.name" in out, warned, out)

    def test_an_unreadable_configuration_is_a_warning(self) -> None:
        self.write_policy("captain")
        self.world.write_config("agents: 3\n")
        code, out, _ = self.check()
        self.assertEqual(code, 0)
        self.assertIn("is not checked", out)


class AdmiralWithNoCaptainTests(NamesCase):
    def test_an_admiral_with_no_crew_settings_passes_both_checks_with_a_note(self) -> None:
        self.write_admiral_fleet()
        self.write_policy(admiral=ADMIRAL)
        code, out, err = self.check()
        self.assertEqual(code, 0, err)
        self.assertIn("Note: no captains, and admiral flagship", out)
        code, document, _, _ = self.world.run("--fleet", "demo")
        self.assertEqual((code, findings(document)), (0, []))

    def test_an_acting_captain_is_matched_by_the_admiral_name(self) -> None:
        self.write_admiral_fleet()
        acting = {**ADMIRAL, "work_area": str(self.world.root), "workspace_id": "w", "worker_workspace_id": "w2"}
        self.write_policy(admiral=acting)
        code, out, err = self.check()
        self.assertEqual(code, 0, err)
        self.assertNotIn("Note:", out)
        self.write_policy(admiral={**acting, "name": "ghost"})
        code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("set admiral.name", err)

    def test_partial_acting_settings_are_refused_naming_the_missing_ones(self) -> None:
        errors = policy.policy_errors({**policy.DEFAULT_POLICY, "admiral": {**ADMIRAL, "work_area": "/srv/work"}})
        self.assertIn("$.admiral: acting as captain also requires workspace_id, worker_workspace_id", errors)

    def test_a_sync_notice_warns_that_the_crewless_admiral_cannot_be_reached(self) -> None:
        self.write_policy(admiral=ADMIRAL)
        err = io.StringIO()
        self.assertEqual(notice.recipients(self.world.env, self.base / "home", True, err), [])
        self.assertIn("Warning: cannot notify admiral flagship", err.getvalue())


if __name__ == "__main__":
    unittest.main()
