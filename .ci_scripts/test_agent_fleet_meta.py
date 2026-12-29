#!/usr/bin/env python3
"""Tests for fleet_meta.py inventory, hygiene, wt-add, and check (spec: docs/specs/meta-repos.md)."""

from __future__ import annotations

import contextlib
import io
import shutil
import unittest

from agent_fleet_test_support import run_script
from meta_test_support import MetaCase, git


class InventoryTests(MetaCase):
    def test_children_come_from_gitmodules(self) -> None:
        code, document, _, err = self.world.run("inventory")
        self.assertEqual(code, 0, err)
        self.assertEqual(document["children"], [
            {"name": "app", "path": "app", "initialized": True, "branch": "main"},
            {"name": "lib", "path": "lib", "initialized": True, "branch": "main"}])

    def test_uninitialized_child_and_branch_key(self) -> None:
        git(self.world.meta, "config", "-f", ".gitmodules", "submodule.lib.branch", "trunk")
        git(self.world.meta, "submodule", "deinit", "-q", "-f", "app")
        _, document, _, _ = self.world.run("inventory")
        self.assertEqual([(c["name"], c["initialized"], c["branch"]) for c in document["children"]],
                         [("app", False, "main"), ("lib", True, "trunk")])

    def test_two_children_of_one_name_are_an_error(self) -> None:
        git(self.world.meta, "config", "-f", ".gitmodules", "submodule.lib.path", "vendor/app")
        code, _, _, err = self.world.run("inventory")
        self.assertEqual(code, 1)
        self.assertIn("share the name app", err)

    def test_fleet_without_meta_block(self) -> None:
        self.world.write_config("agents: {}\n")
        code, _, _, err = self.world.run("inventory")
        self.assertEqual(code, 1)
        self.assertIn("no meta block", err)

    def test_usage_error_exits_one(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.world.run("pin")[0], 1)


class WorktreeAddTests(MetaCase):
    def test_creates_in_the_child_folder(self) -> None:
        path = self.wt_add("app", "builder-u12", "feat/u12")
        self.assertEqual(path, self.world.meta / "app_worktrees" / "builder-u12")
        self.assertEqual(git(path, "branch", "--show-current"), "feat/u12")
        code, _, _, err = self.world.run("wt-add", "app", "builder2-u12", "feat/u12x")
        self.assertEqual(code, 0, err)

    def test_existing_branch_is_checked_out(self) -> None:
        git(self.world.meta / "app", "branch", "feat/old")
        self.assertEqual(git(self.wt_add("app", "builder-u1", "feat/old"), "branch", "--show-current"), "feat/old")

    def test_refusals(self) -> None:
        self.wt_add("app", "builder-u12", "feat/u12")
        for argv, fragment in ((("app", "Builder_u12", "b"), "must be <agent>-<unit>"),
                               (("app", "builder-u12", "b2"), "already exists"),
                               (("nope", "builder-u12", "b3"), "no child nope")):
            with self.subTest(argv=argv):
                code, _, _, err = self.world.run("wt-add", *argv)
                self.assertEqual(code, 3)
                self.assertIn(fragment, err)

    def test_unignored_folder_is_refused(self) -> None:
        (self.world.meta / ".gitignore").write_text("local/\n", encoding="utf-8")
        code, _, _, err = self.world.run("wt-add", "lib", "builder-u12", "feat/u12")
        self.assertEqual(code, 3)
        self.assertIn("does not list lib_worktrees/", err)


class SiblingWorktreeTests(MetaCase):
    layout = "siblings"

    def test_sibling_path_is_allowed(self) -> None:
        path = self.wt_add("lib", "builder-u12", "feat/u12")
        self.assertEqual(path, self.world.meta.parent / "lib_wt-builder-u12")
        code, document, _, _ = self.world.run("hygiene")
        self.assertEqual((code, document["findings"]), (0, []))

    def test_worktree_inside_meta_is_flagged(self) -> None:
        git(self.world.meta / "lib", "worktree", "add", "-q", "-b", "x", str(self.world.meta / "lib_worktrees" / "a"))
        code, document, _, _ = self.world.run("hygiene")
        self.assertEqual(code, 3)
        self.assertIn("misplaced-worktree", [finding["rule"] for finding in document["findings"]])


class HygieneTests(MetaCase):
    def rules(self) -> list[tuple[str, str]]:
        _, document, _, _ = self.world.run("hygiene")
        return sorted((finding["rule"], finding["path"]) for finding in document["findings"])

    def test_clean_layout(self) -> None:
        self.wt_add("app", "builder-u12", "feat/u12")
        code, document, _, _ = self.world.run("hygiene")
        self.assertEqual((code, document["findings"]), (0, []))

    def test_every_rule(self) -> None:
        meta, app = self.world.meta, self.world.meta / "app"
        git(app, "worktree", "add", "-q", "-b", "a", str(app / ".claude" / "worktrees" / "x"))
        git(app, "worktree", "add", "-q", "-b", "b", str(meta / "app_worktrees" / "deep" / "y"))
        git(app, "worktree", "add", "-q", "-b", "c", str(meta / "elsewhere"))
        git(app, "worktree", "add", "-q", "-b", "d", str(meta.parent / "app_wt-z"))
        git(app, "worktree", "add", "-q", "-b", "e", str(meta / "app_worktrees" / "gone"))
        shutil.rmtree(meta / "app_worktrees" / "gone")
        git(meta, "worktree", "add", "-q", "-b", "side", str(meta.parent / "example-meta_wt-x"))
        (meta / "lib_worktrees" / "orphan").mkdir(parents=True)
        (meta / "tools" / "old_wt1").mkdir(parents=True)
        self.assertEqual(self.rules(), sorted([
            ("worktree-in-child", "app/.claude/worktrees/x"),
            ("stray-worktree-folder", "app/.claude/worktrees"),
            ("misplaced-worktree", "app_worktrees/deep/y"),
            ("misplaced-worktree", "elsewhere"),
            ("misplaced-worktree", "../app_wt-z"),
            ("missing-worktree-folder", "app_worktrees/gone"),
            ("meta-worktree", "../example-meta_wt-x"),
            ("meta-branch", "."),
            ("unknown-worktree-folder", "app_worktrees/deep"),
            ("unknown-worktree-folder", "lib_worktrees/orphan"),
            ("stray-worktree-folder", "tools/old_wt1"),
        ]))

    def test_unignored_container_is_flagged(self) -> None:
        self.wt_add("app", "builder-u12", "feat/u12")
        (self.world.meta / ".gitignore").write_text("local/\n", encoding="utf-8")
        self.assertIn(("worktrees-folder-not-ignored", "app_worktrees"), self.rules())


class CheckTests(MetaCase):
    def test_clean_meta_repository(self) -> None:
        code, document, text, err = self.world.run("check")
        self.assertEqual(code, 0, text + err)
        self.assertEqual(document["findings"], [])
        self.assertEqual(text.splitlines()[-1], "Summary: 0 errors in 0 checks; 0 error lines above")
        self.assertEqual(document["roots"], ["example-meta . (main)", "app app (main)", "lib lib (main)"])

    def test_every_need_is_reported(self) -> None:
        meta = self.world.meta
        for name in ("justfile", "meta.md", "AGENTS.override.md"):
            (meta / name).unlink()
        (meta / ".gitignore").write_text("app_worktrees/\n", encoding="utf-8")
        shutil.rmtree(meta / "docs")
        git(meta, "submodule", "deinit", "-q", "-f", "lib")
        self.world.write_config((self.world.agents / "fleet-config.yaml").read_text(encoding="utf-8")
                                .replace("    lib: just ci\n", ""))
        code, document, text, _ = self.world.run("check")
        self.assertEqual(code, 3)
        self.assertEqual(sorted(finding["id"] for finding in document["findings"]),
                         ["child-lib", "file-meta.md", "gitignore-lib_worktrees", "gitignore-local", "justfile",
                          "owner-questions"])
        self.assertIn("warning: the meta root has no AGENTS.override.md", text)
        self.assertIn("warning: child lib has no meta.gates entry; a pin that needs its gate stops", text)
        self.assertEqual(text.splitlines()[-1], "Summary: 6 errors in 1 checks; 6 error lines above")

    def test_missing_recipe_and_unset_owner_questions(self) -> None:
        (self.world.meta / "justfile").write_text("lint:\n    true\n", encoding="utf-8")
        self.world.write_config((self.world.agents / "fleet-config.yaml").read_text(encoding="utf-8")
                                .replace("  owner_questions: docs/owner/open_questions\n", ""))
        _, document, _, _ = self.world.run("check")
        self.assertEqual(sorted(finding["id"] for finding in document["findings"]),
                         ["owner-questions", "recipe-commit", "recipe-setup", "recipe-status", "recipe-sync",
                          "recipe-wt-add"])

    def test_commands_run_on_every_root_and_worktree(self) -> None:
        tree = self.wt_add("app", "builder-u12", "feat/u12")
        (tree / "BAD").write_text("x", encoding="utf-8")
        code, document, text, _ = self.world.run("check", "--command", "test ! -e {root}/BAD", "--command", "true")
        self.assertEqual(code, 3)
        self.assertIn("app app_worktrees/builder-u12 (feat/u12)", document["roots"])
        errors = [line for line in text.splitlines() if line.startswith("error:")]
        self.assertEqual(len(errors), 1)
        self.assertIn("[app app_worktrees/builder-u12 (feat/u12)]", errors[0])

    def test_missing_inbox_is_created_and_dry_run_creates_nothing(self) -> None:
        inbox = self.world.agents / "builder" / "_inbox"
        shutil.rmtree(inbox)
        expected = [str(inbox), str(inbox / "read"), str(inbox / ".gitignore")]
        code, document, _, err = self.world.run("check", "--dry-run")
        self.assertEqual((code, document["would_create"]), (0, expected))
        self.assertFalse(inbox.exists())
        self.assertIn(f"Note: would create {inbox / 'read'}", err)
        code, document, _, err = self.world.run("check")
        self.assertEqual((code, document["created"]), (0, expected))
        self.assertTrue((inbox / "read").is_dir())
        self.assertIn(f"Note: created {inbox / 'read'}", err)

    def test_missing_agent_folder_is_a_finding_and_is_not_created(self) -> None:
        home = self.world.agents / "builder"
        shutil.rmtree(home)
        code, document, _, _ = self.world.run("check")
        self.assertEqual((code, [finding["id"] for finding in document["findings"]]), (3, ["inbox-Builder"]))
        self.assertIn("no folder for agent", document["findings"][0]["detail"])
        self.assertFalse(home.exists())

    def test_file_where_the_inbox_belongs_is_a_finding(self) -> None:
        inbox = self.world.agents / "builder" / "_inbox"
        shutil.rmtree(inbox)
        inbox.write_text("not a folder\n", encoding="utf-8")
        code, document, _, _ = self.world.run("check")
        self.assertEqual((code, [finding["id"] for finding in document["findings"]]), (3, ["inbox-Builder"]))

    def test_broken_child_is_one_finding_and_the_check_goes_on(self) -> None:
        (self.world.meta / "app" / ".git").write_text("gitdir: /nonexistent/modules/app\n", encoding="utf-8")
        (self.world.meta / "meta.md").unlink()
        code, document, _, _ = self.world.run("check")
        self.assertEqual(code, 3)
        found = {finding["id"]: finding["status"] for finding in document["findings"]}
        self.assertEqual(found.get("child-app"), "wrong")
        self.assertIn("file-meta.md", found)
        code, document, _, _ = self.world.run("hygiene")
        self.assertEqual(code, 3)
        self.assertIn("child-app", [finding["rule"] for finding in document["findings"]])

    def test_missing_meta_checkout(self) -> None:
        shutil.rmtree(self.world.meta)
        code, document, _, _ = self.world.run("check")
        self.assertEqual((code, [finding["id"] for finding in document["findings"]]), (3, ["meta-checkout"]))

    def test_entry_script_prints_help(self) -> None:
        code, out, _ = run_script("fleet_meta.py", ["--help"], self.world.env, self.world.root)
        self.assertEqual(code, 0)
        self.assertIn("wt-add", out)


if __name__ == "__main__":
    unittest.main()
