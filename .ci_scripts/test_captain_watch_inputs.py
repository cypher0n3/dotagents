#!/usr/bin/env python3
"""Permanent watch input aliases retain canonical help, output, and persisted names."""

import unittest

from test_cli_input_tools import FLEET, ScriptCase, yaml_lite

POLICY = FLEET / "fleet_monitor_policy.py"


class CaptainWatchInputTests(ScriptCase):
    def test_watch_add_and_remove_accept_both_structured_names(self):
        seeded = self.run_script(POLICY, "--fleet", "alpha", "set", "captains.0.work_area", str(self.root))
        self.assertEqual(seeded.returncode, 0, seeded.stderr)
        watch = self.root / "config/agent-fleet/fleets/alpha/hang_watch.yaml"
        for add_key in ("lead", "captain"):
            for remove_key in ("lead", "captain"):
                with self.subTest(add_key=add_key, remove_key=remove_key):
                    add = self.run_script(POLICY, "--input", self.document(
                        f"watch:\n  add:\n    fleet: alpha\n    {add_key}: captain\n    name: coder\n"))
                    self.assertEqual(add.returncode, 0, add.stderr)
                    operation = yaml_lite.loads(add.stdout)["operations"][0]
                    self.assertEqual(operation["output"], "captain:\n  - coder\n")
                    self.assertEqual(yaml_lite.load(watch), {"captain": ["coder"]})
                    remove = self.run_script(POLICY, "--input", self.document(
                        f"watch:\n  remove:\n    fleet: alpha\n    {remove_key}: captain\n    name: coder\n"))
                    self.assertEqual(remove.returncode, 0, remove.stderr)
                    self.assertEqual(yaml_lite.loads(remove.stdout)["operations"][0]["output"], "{}\n")
                    self.assertEqual(watch.read_text(encoding="utf-8"), "")

    def test_watch_help_and_positional_commands_keep_canonical_names(self):
        for action in ("add", "remove"):
            help_text = self.run_script(POLICY, "watch", action, "--help")
            self.assertEqual(help_text.returncode, 0, help_text.stderr)
            self.assertIn("captain name", help_text.stdout)
            self.assertNotIn("lead", help_text.stdout)
        added = self.run_script(POLICY, "--fleet", "alpha", "watch", "add", "captain", "coder")
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertEqual(added.stdout, "captain:\n  - coder\n")
        removed = self.run_script(POLICY, "--fleet", "alpha", "watch", "remove", "captain", "coder")
        self.assertEqual(removed.returncode, 0, removed.stderr)
        self.assertEqual(removed.stdout, "{}\n")

    def test_conflicting_alias_keys_are_rejected_before_a_watch_is_written(self):
        for first, second in (("lead", "captain"), ("captain", "lead")):
            with self.subTest(first=first):
                result = self.run_script(POLICY, "--input", self.document(
                    f"watch: {{add: {{fleet: alpha, {first}: captain, {second}: stranger, name: coder}}}}\n"))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"key {second}: captain is already given", result.stderr)
                self.assertFalse((self.root / "config").exists())

    def test_unknown_structured_watch_key_is_rejected_without_writing(self):
        result = self.run_script(POLICY, "--input", self.document(
            "watch: {add: {fleet: alpha, leader: captain, name: coder}}\n"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("key leader: unknown option", result.stderr)
        self.assertFalse((self.root / "config").exists())


if __name__ == "__main__":
    unittest.main()
