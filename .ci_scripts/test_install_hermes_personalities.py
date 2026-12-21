#!/usr/bin/env python3
"""Bash installer tests for setting the generated personalities in Hermes."""

from __future__ import annotations

import json
import unittest

from hermes_test_support import config_text
from install_test_support import REPO, InstallerTestCase


class HermesPersonalitiesTest(InstallerTestCase):
    """Personalities are added, updated only when owned, and replaced only with --force."""

    def test_hermes_personalities_are_added_with_one_shared_backup(self):
        config = self.seed_hermes()
        original = config.read_bytes()
        result = self.install(personalities=True)
        names = sorted(p.stem for p in (REPO / "generated/hermes/personalities").glob("*.yaml"))
        self.assertEqual(sorted(self.personalities(config)), names)
        self.assertEqual(self.personalities(config)["reviewer"], self.generated_personality("reviewer"))
        self.assertIn("added: personality reviewer", result.stdout)
        backups = self.backups(config)
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)
        owned = self.state()["hermes_personalities"][str(config.resolve())]
        self.assertEqual(sorted(owned), names)
        after = config.read_bytes()
        result = self.install(personalities=True)
        self.assertIn("ok: personality reviewer is current", result.stdout)
        self.assertEqual(config.read_bytes(), after)
        self.assertEqual(self.backups(config), backups)

    def test_hermes_owned_personality_is_updated_without_force(self):
        config = self.seed_hermes()
        self.install(personalities=True)
        # An older render this installer set, and recorded as its own.
        older = {"description": "old", "system_prompt": "old prompt"}
        self.hermes.set(config.parent, "personalities.reviewer", older)
        state_path = self.home / ".local/state/dotagents/install-state.json"
        state = self.state()
        digest = "sha256:" + __import__("hashlib").sha256(b"old\0old prompt").hexdigest()
        state["hermes_personalities"][str(config.resolve())]["reviewer"] = digest
        state_path.write_text(json.dumps(state))
        result = self.install(personalities=True)
        self.assertIn("updated: personality reviewer", result.stdout)
        self.assertEqual(self.personalities(config)["reviewer"], self.generated_personality("reviewer"))

    def test_hermes_foreign_or_edited_personality_needs_force(self):
        config = self.seed_hermes()
        mine = {"description": "mine", "system_prompt": "my own reviewer"}
        data = json.loads(config.read_text())
        data["agent"] = {"personalities": {"reviewer": mine, "pirate": "Talk like a pirate."}}
        config.write_text(json.dumps(data))
        result = self.install(personalities=True)
        self.assertIn("skip: personality reviewer exists and was not set by this installer", result.stdout)
        self.assertNotIn("reviewer", self.personalities(config))
        self.assertEqual(self.legacy_personalities(config), {"reviewer": mine, "pirate": "Talk like a pirate."})
        self.assertNotIn("reviewer", self.state()["hermes_personalities"][str(config.resolve())])
        # A personality this installer set and the user then edited is theirs too.
        edited = dict(self.personalities(config)["coder"], tone="terse")
        self.hermes.set(config.parent, "personalities.coder", edited)
        result = self.install(personalities=True)
        self.assertIn("skip: personality coder exists", result.stdout)
        self.assertEqual(self.personalities(config)["coder"], edited)
        result = self.install("--force", personalities=True)
        self.assertIn("replaced (--force", result.stdout)
        self.assertEqual(self.personalities(config)["reviewer"], self.generated_personality("reviewer"))
        self.assertEqual(self.personalities(config)["coder"], self.generated_personality("coder"))
        # The replaced entry leaves agent.personalities, where it would win; the user's other one stays.
        self.assertEqual(self.legacy_personalities(config), {"pirate": "Talk like a pirate."})
        self.assertTrue(any(b"my own reviewer" in backup.read_bytes() for backup in self.backups(config)))

    def test_hermes_personality_from_an_earlier_install_moves_to_the_top_level(self):
        config = self.seed_hermes()
        current = self.generated_personality("reviewer")
        data = json.loads(config.read_text())
        data["agent"] = {"personalities": {"reviewer": current, "pirate": "Talk like a pirate."}}
        config.write_text(json.dumps(data))
        result = self.install(personalities=True)
        self.assertIn("moved: personality reviewer", result.stdout)
        self.assertEqual(self.personalities(config)["reviewer"], current)
        self.assertEqual(self.legacy_personalities(config), {"pirate": "Talk like a pirate."})
        result = self.install(personalities=True)
        self.assertIn("ok: personality reviewer is current", result.stdout)

    def test_hermes_user_top_level_personality_beside_an_owned_legacy_one_needs_force(self):
        config = self.seed_hermes()
        self.install()  # Generates the personalities without setting them.
        older = {"description": "old", "system_prompt": "old prompt"}
        theirs = {"description": "theirs", "system_prompt": "the user's reviewer"}
        for legacy in (older, self.generated_personality("reviewer")):
            with self.subTest(legacy=legacy["description"]):
                config.write_text(config_text(
                    {"agent": {"personalities": {"reviewer": legacy}}, "personalities": {"reviewer": theirs}}))
                state_path = self.home / ".local/state/dotagents/install-state.json"
                state_path.parent.mkdir(parents=True, exist_ok=True)
                digest = "sha256:" + __import__("hashlib").sha256(b"old\0old prompt").hexdigest()
                owned = {str(config.resolve()): {"reviewer": digest}}
                state_path.write_text(json.dumps({"hermes_personalities": owned}))
                result = self.install(personalities=True)
                self.assertIn("skip: personality reviewer exists and was not set by this installer", result.stdout)
                self.assertEqual(self.personalities(config)["reviewer"], theirs)
                result = self.install("--force", personalities=True)
                self.assertIn("replaced (--force", result.stdout)
                self.assertEqual(self.personalities(config)["reviewer"], self.generated_personality("reviewer"))

    def test_hermes_personality_for_removed_role_is_reported_not_removed(self):
        config = self.seed_hermes()
        self.install(personalities=True)
        state_path = self.home / ".local/state/dotagents/install-state.json"
        state = self.state()
        state["hermes_personalities"][str(config.resolve())]["retired"] = "sha256:0"
        state_path.write_text(json.dumps(state))
        self.hermes.set(config.parent, "personalities.retired", {"description": "x", "system_prompt": "y"})
        result = self.install(personalities=True)
        self.assertIn("note: personality retired was set by this installer, but its role no longer exists",
                      result.stdout)
        self.assertIn("retired", self.personalities(config))

    def test_hermes_personalities_dry_run_and_switches_never_write(self):
        config = self.seed_hermes()
        original = config.read_bytes()
        result = self.install("--dry-run", personalities=True)
        self.assertIn("would set personalities.reviewer", result.stdout)
        self.assertEqual(self.hermes_calls(), [])
        self.assertEqual(config.read_bytes(), original)
        result = self.install("--no-hermes-personalities", personalities=True)
        self.assertIn("skipped (--no-hermes-personalities).", result.stdout)
        self.assertEqual(self.personalities(config), {})
        result = self.install("--no-hermes", personalities=True)
        self.assertEqual(result.stdout.count("skipped (--no-hermes)."), 2)
        self.assertEqual(self.personalities(config), {})
        self.assertIsNone(self.state())

    def test_hermes_personality_failures_keep_config_and_state(self):
        config = self.seed_hermes(offline=True)
        config.write_text(config_text({"personalities": ["not", "a", "mapping"]}))
        result = self.install(check=False, personalities=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.personalities(config), ["not", "a", "mapping"])
        self.assertIsNone(self.state())
        config.write_text(config_text({}))
        result = self.install(extra_env={"DOTAGENTS_HERMES_TEST_MODE": "personality-no-write"}, check=False,
                              personalities=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.personalities(config), {})
        self.assertIsNone(self.state())


if __name__ == "__main__":
    unittest.main()
