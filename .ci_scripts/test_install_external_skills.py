#!/usr/bin/env python3
"""Bash installer tests for skills/ links that another tool manages."""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

from git_test_support import clean_git_env
from install_test_support import SKILL_TARGETS, LinkTestCase, make_temp_dir

LEGACY_BEGIN = "# >>> dotagents external skill links"
LEGACY_END = "# <<< dotagents external skill links"


def markers(toplevel: Path) -> tuple[str, str]:
    """Return the begin and end markers of the block keyed by one checkout's real top level."""
    return f"{LEGACY_BEGIN}: {toplevel}", f"{LEGACY_END}: {toplevel}"


class ExternalSkillLinksTest(LinkTestCase):
    """External or dangling skills/ links are skipped with a warning and kept out of git status."""

    def setUp(self) -> None:
        super().setUp()
        self.env = clean_git_env(self.env)
        subprocess.run(["git", "init", "-q", str(self.repo)], env=self.env, check=True, capture_output=True)
        self.exclude = self.repo / ".git/info/exclude"
        self.outside = make_temp_dir(self)

    def external_skill(self, name: str, with_skill_file: bool = True) -> None:
        target = self.outside / name
        target.mkdir()
        if with_skill_file:
            (target / "SKILL.md").write_text("Skill\n", encoding="utf-8")
        (self.skills / name).symlink_to(target, target_is_directory=True)

    def block(self, toplevel: Path | None = None) -> list[str]:
        begin, end = markers(toplevel or self.repo)
        lines = self.exclude.read_text(encoding="utf-8").splitlines()
        if begin not in lines:
            return []
        return lines[lines.index(begin) + 1:lines.index(end)]

    def untracked(self) -> str:
        argv = ["git", "-C", str(self.repo), "status", "--porcelain", "--untracked-files=all", "--", "skills"]
        return subprocess.run(argv, env=self.env, check=True, capture_output=True, text=True).stdout

    def test_external_link_is_skipped_with_a_warning(self) -> None:
        self.external_skill("omarchy-tool")
        result = self.install()
        self.assertIn("warning: skipping skills/omarchy-tool: external link ->", result.stderr)
        for target in SKILL_TARGETS:
            self.assertFalse((self.home / target / "omarchy-tool").exists(), target)
            self.assertTrue((self.home / target / "alpha").is_symlink(), target)

    def test_dangling_link_is_skipped_with_a_warning_and_not_reported_as_extra(self) -> None:
        (self.skills / "diagnose-crash").symlink_to(self.outside / "gone", target_is_directory=True)
        result = self.install()
        self.assertIn("warning: skipping skills/diagnose-crash: dangling link ->", result.stderr)
        self.assertNotIn("extra: diagnose-crash", result.stderr)

    def test_external_link_without_skill_file_is_skipped_and_not_reported_as_extra(self) -> None:
        self.external_skill("diagnose-crash", with_skill_file=False)
        result = self.install()
        self.assertIn("warning: skipping skills/diagnose-crash: external link without SKILL.md", result.stderr)
        self.assertNotIn("extra: diagnose-crash", result.stderr)

    def test_link_inside_the_repository_is_still_linked(self) -> None:
        (self.skills / "alias").symlink_to(self.skills / "alpha", target_is_directory=True)
        result = self.install()
        self.assertNotIn("skipping skills/alias", result.stderr)
        self.assertTrue((self.home / ".claude/skills/alias").is_symlink())
        self.assertEqual(self.block(), [])

    def test_exclude_block_lists_external_links_and_hides_them_from_git(self) -> None:
        self.external_skill("omarchy-tool")
        (self.skills / "diagnose-crash").symlink_to(self.outside / "gone", target_is_directory=True)
        self.install()
        self.assertEqual(self.block(), ["/skills/diagnose-crash", "/skills/omarchy-tool"])
        untracked = self.untracked()
        self.assertIn("?? skills/alpha/SKILL.md", untracked)
        self.assertNotIn("omarchy", untracked)
        self.assertNotIn("diagnose-crash", untracked)

    def test_exclude_block_drops_stale_entries_and_is_removed_when_empty(self) -> None:
        self.external_skill("omarchy-tool")
        self.install()
        (self.skills / "omarchy-tool").unlink()
        self.external_skill("omarchy-renamed")
        self.install()
        self.assertEqual(self.block(), ["/skills/omarchy-renamed"])
        (self.skills / "omarchy-renamed").unlink()
        self.install()
        self.assertNotIn(LEGACY_BEGIN, self.exclude.read_text(encoding="utf-8"))

    def test_exclude_sync_is_idempotent_keeps_other_lines_and_drops_the_legacy_block(self) -> None:
        self.exclude.write_text(f"# mine\n*.local\n{LEGACY_BEGIN}\n/skills/stale\n{LEGACY_END}\nafter\n",
                                encoding="utf-8")
        self.external_skill("omarchy-tool")
        self.install()
        first = self.exclude.read_text(encoding="utf-8")
        begin, end = markers(self.repo)
        self.assertEqual(first, f"# mine\n*.local\nafter\n{begin}\n/skills/omarchy-tool\n{end}\n")
        result = self.install()
        self.assertEqual(self.exclude.read_text(encoding="utf-8"), first)
        self.assertNotIn("updated the external skill link block", result.stdout)

    def test_begin_marker_without_end_keeps_every_later_line(self) -> None:
        begin, _ = markers(self.repo)
        for opener in (begin, LEGACY_BEGIN):
            with self.subTest(opener=opener):
                self.exclude.write_text(f"before\n{opener}\n/skills/old\nuser-line\n", encoding="utf-8")
                result = self.install()
                self.assertIn("no end marker", result.stderr)
                self.assertEqual(self.exclude.read_text(encoding="utf-8"), "before\n/skills/old\nuser-line\n")

    def test_dry_run_leaves_the_exclude_file_alone(self) -> None:
        before = self.exclude.read_text(encoding="utf-8")
        self.external_skill("omarchy-tool")
        result = self.install("--dry-run")
        self.assertIn("would update the external skill link block", result.stdout)
        self.assertEqual(self.exclude.read_text(encoding="utf-8"), before)

    def test_worktrees_keep_separate_blocks_in_the_shared_exclude_file(self) -> None:
        identity = ["-c", "user.email=t@t", "-c", "user.name=t"]
        subprocess.run(["git", "-C", str(self.repo), *identity, "commit", "-q", "--allow-empty", "-m", "s"],
                       env=self.env, check=True, capture_output=True)
        self.external_skill("omarchy-main")
        self.install()
        worktree = self.outside / "wt"
        subprocess.run(["git", "-C", str(self.repo), "worktree", "add", "-q", str(worktree)],
                       env=self.env, check=True, capture_output=True)
        for path in ("scripts", ".ci_scripts", "agent_sources", "AGENTS.md"):
            subprocess.run(["cp", "-a", str(self.repo / path), str(worktree / path)], check=True)
        (worktree / "skills/alpha").mkdir(parents=True)
        (worktree / "skills/alpha/SKILL.md").write_text("Skill\n", encoding="utf-8")
        (worktree / "skills/omarchy-wt").symlink_to(self.outside / "gone", target_is_directory=True)
        self.run_installer(worktree)
        self.assertEqual(self.block(worktree), ["/skills/omarchy-wt"])
        self.assertEqual(self.block(), ["/skills/omarchy-main"])
        (worktree / "skills/omarchy-wt").unlink()
        self.run_installer(worktree)
        self.assertEqual(self.block(worktree), [])
        self.assertEqual(self.block(), ["/skills/omarchy-main"])

    def test_clone_reached_through_a_symlink_classifies_links_by_real_path(self) -> None:
        via = self.outside / "via"
        via.symlink_to(self.repo.parent, target_is_directory=True)
        (self.skills / "alias").symlink_to(self.skills / "alpha", target_is_directory=True)
        self.external_skill("tool")
        (self.skills / "tool").rename(self.repo / "inner")
        (self.skills / "sneaky").symlink_to(self.repo / "inner", target_is_directory=True)
        result = self.run_installer(via / "repo")
        self.assertNotIn("skipping skills/alias", result.stderr)
        self.assertIn("skipping skills/sneaky: external link ->", result.stderr)
        self.assertTrue((self.home / ".claude/skills/alias").is_symlink())
        self.assertFalse((self.home / ".claude/skills/sneaky").exists())
        self.assertEqual(self.block(), ["/skills/sneaky"])

    def test_looping_links_are_skipped_as_dangling(self) -> None:
        (self.skills / "loop-self").symlink_to(self.skills / "loop-self")
        (self.skills / "loop-a").symlink_to(self.skills / "loop-b")
        (self.skills / "loop-b").symlink_to(self.skills / "loop-a")
        result = self.install()
        for name in ("loop-a", "loop-b", "loop-self"):
            self.assertIn(f"warning: skipping skills/{name}: dangling link ->", result.stderr)
        self.assertEqual(self.block(), ["/skills/loop-a", "/skills/loop-b", "/skills/loop-self"])

    def test_repository_path_with_a_backslash_keeps_one_block(self) -> None:
        moved = self.repo.with_name("re\\po")
        self.repo.rename(moved)
        self.repo, self.skills, self.exclude = moved, moved / "skills", moved / ".git/info/exclude"
        self.external_skill("omarchy-tool")
        self.install()
        self.install()
        self.assertEqual(self.exclude.read_text(encoding="utf-8").count("/skills/omarchy-tool"), 1)
        self.assertEqual(self.block(), ["/skills/omarchy-tool"])

    def test_blocks_of_missing_checkouts_are_removed_and_others_kept(self) -> None:
        gone_begin, gone_end = markers(self.outside / "moved-away")
        live_begin, live_end = markers(self.outside)
        self.exclude.write_text(f"top\n{gone_begin}\n/skills/old\n{gone_end}\nmiddle\n"
                                f"{live_begin}\n/skills/other\n{live_end}\nbottom\n", encoding="utf-8")
        self.install()
        self.assertEqual(self.exclude.read_text(encoding="utf-8"),
                         f"top\nmiddle\n{live_begin}\n/skills/other\n{live_end}\nbottom\n")

    def run_installer(self, checkout: Path) -> subprocess.CompletedProcess:
        result = subprocess.run(["bash", str(checkout / "scripts/install.sh"), "--no-statusline",
                                 "--no-attribution", "--no-hermes"], env=self.env, cwd=checkout,
                                text=True, capture_output=True, timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_without_a_git_checkout_links_are_still_skipped(self) -> None:
        subprocess.run(["rm", "-rf", str(self.repo / ".git")], check=True)
        self.external_skill("omarchy-tool")
        result = self.install()
        self.assertIn("skipping skills/omarchy-tool", result.stderr)
        self.assertFalse(Path(self.repo / ".git").exists())


if __name__ == "__main__":
    unittest.main()
