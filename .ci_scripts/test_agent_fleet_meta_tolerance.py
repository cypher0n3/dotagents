#!/usr/bin/env python3
"""Tests for the tolerant wt-add (spec: docs/specs/meta-repos.md, Worktree Layout)."""

from __future__ import annotations

import unittest

from meta_test_support import MetaCase, git


class WorktreeAddToleranceTests(MetaCase):
    def test_upper_case_name_is_lowered_with_a_note(self) -> None:
        code, document, _, err = self.world.run("wt-add", "app", "Builder-U12", "feat/u12")
        self.assertEqual(code, 0, err)
        self.assertEqual(document["path"], str(self.world.meta / "app_worktrees" / "builder-u12"))
        self.assertIn("Note: read Builder-U12 as builder-u12", err)

    def test_existing_path_on_the_same_branch_is_a_no_op(self) -> None:
        path = self.wt_add("app", "builder-u12", "feat/u12")
        code, document, _, err = self.world.run("wt-add", "app", "builder-u12", "feat/u12")
        self.assertEqual(code, 0, err)
        self.assertEqual((document["result"], document["path"]), ("exists", str(path)))
        self.assertIn("Note:", err)

    def test_existing_path_on_another_branch_still_refuses(self) -> None:
        self.wt_add("app", "builder-u12", "feat/u12")
        code, _, _, err = self.world.run("wt-add", "app", "builder-u12", "feat/other")
        self.assertEqual(code, 3)
        self.assertIn("already exists", err)
        self.assertIn("feat/u12", err)

    def test_existing_plain_folder_still_refuses(self) -> None:
        (self.world.meta / "app_worktrees" / "builder-u13").mkdir(parents=True)
        code, _, _, err = self.world.run("wt-add", "app", "builder-u13", "feat/u13")
        self.assertEqual(code, 3)
        self.assertIn("is not a worktree", err)
        self.assertEqual(git(self.world.meta / "app", "branch", "--list", "feat/u13"), "")


if __name__ == "__main__":
    unittest.main()
