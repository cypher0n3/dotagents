#!/usr/bin/env python3
"""Tests for the meta block of fleet-config.yaml (spec: docs/specs/meta-repos.md, Fleet Configuration Key)."""

from __future__ import annotations

import unittest

from fleet_config_test_support import ReaderCase
from yaml_lite_test_support import import_lib

fleet_config = import_lib("fleet_config")
FleetConfigError = fleet_config.FleetConfigError


class MetaKeyTests(ReaderCase):
    def tracked(self, text: str) -> None:
        self.write(self.work / "agents" / "fleet-config.yaml", text)

    def test_no_meta_key_is_not_a_meta_fleet(self) -> None:
        self.tracked("root: agents\n")
        self.assertIsNone(self.load().meta)

    def test_defaults_fill_the_optional_keys(self) -> None:
        self.tracked("meta:\n  path: repos/example-meta\n")
        meta = self.load().meta
        self.assertEqual((meta.path, meta.worktree_layout, meta.pin_owner, meta.owner_questions, meta.gates),
                         ("repos/example-meta", "child-worktrees-in-meta", "captain", None, {}))
        self.assertEqual(meta.checkout(self.work), self.work / "repos" / "example-meta")

    def test_legacy_role_inputs_use_canonical_captain_names(self) -> None:
        self.tracked("meta:\n  path: repos/example-meta\n  pin_owner: lead\nagents:\n"
                     "  Commander:\n    role: lead\n    purpose: Dispatches.\n    kind: claude\n"
                     "  Builder:\n    lead: Commander\n    purpose: Builds.\n    kind: codex\n")
        config = self.load()
        self.assertEqual(config.entries["Commander"]["role"], "captain")
        self.assertEqual(config.entries["Builder"]["captain"], "Commander")
        self.assertNotIn("lead", config.entries["Builder"])
        self.assertEqual(config.meta.pin_owner, "captain")

    def test_every_key_is_read(self) -> None:
        self.tracked("meta:\n  path: m\n  worktree_layout: siblings\n  pin_owner: Envoy\n"
                     "  owner_questions: docs/q\n  gates:\n    app: just ci\n")
        meta = self.load().meta
        self.assertEqual((meta.worktree_layout, meta.pin_owner, meta.owner_questions, meta.gates),
                         ("siblings", "Envoy", "docs/q", {"app": "just ci"}))

    def test_user_file_meta_is_read(self) -> None:
        (self.work / "agents").mkdir()
        self.user("meta:\n  path: m\n")
        self.assertEqual(self.load().meta.path, "m")

    def test_errors_name_the_key(self) -> None:
        cases = {
            "meta:\n  path: m\n  colour: red\n": "meta.colour",
            "meta:\n  path: m\n  worktree_layout: nested\n": "worktree_layout",
            "meta:\n  path: /abs/meta\n": "meta.path",
            "meta:\n  path: ../outside\n": "meta.path",
            "meta:\n  worktree_layout: siblings\n": "path",
            "meta:\n  path: m\n  gates:\n    app: ''\n": "gates",
        }
        for text, fragment in cases.items():
            with self.subTest(text=text):
                self.tracked(text)
                self.assert_error(fragment)


if __name__ == "__main__":
    unittest.main()
