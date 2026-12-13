#!/usr/bin/env python3
"""PowerShell installer tests for skills/ links that another tool manages."""

from __future__ import annotations

import shutil
import subprocess
import unittest

from git_test_support import clean_git_env, scrubbed_os_environ
from powershell_test_support import INSTALLER, PowerShellTestCase, make_temp_dir

LEGACY_BEGIN = "# >>> dotagents external skill links"
LEGACY_END = "# <<< dotagents external skill links"
FLAGS = ("-NoStatusline", "-NoAttribution", "-NoHermes", "-NoXorc")
GIT = shutil.which("git")


class PowerShellExternalSkillLinksTest(PowerShellTestCase):
    """External or dangling skills/ links are skipped with a warning and listed in the exclude block."""

    def setUp(self):
        super().setUp()
        patcher = scrubbed_os_environ()
        patcher.start()
        self.addCleanup(patcher.stop)
        root = make_temp_dir(self, prefix="dotagents-pwsh-repo-")
        self.repo = root / "repo"
        (self.repo / "scripts").mkdir(parents=True)
        shutil.copy(INSTALLER, self.repo / "scripts" / "install.ps1")
        (self.repo / "AGENTS.md").write_text("Global\n", encoding="utf-8")
        self.skills = self.repo / "skills"
        (self.skills / "alpha").mkdir(parents=True)
        (self.skills / "alpha" / "SKILL.md").write_text("Skill\n", encoding="utf-8")
        self.outside = root / "outside"
        (self.outside / "empty").mkdir(parents=True)
        (self.outside / "tool").mkdir()
        (self.outside / "tool" / "SKILL.md").write_text("Skill\n", encoding="utf-8")
        (self.skills / "aa-gone").symlink_to(self.outside / "gone", target_is_directory=True)
        (self.skills / "bb-empty").symlink_to(self.outside / "empty", target_is_directory=True)
        (self.skills / "cc-tool").symlink_to(self.outside / "tool", target_is_directory=True)

    def install(self, *flags, checkout=None):
        installer = (checkout or self.repo) / "scripts/install.ps1"
        return self.run_installer(*FLAGS, *flags, copy=False, extra_env={"DOTAGENTS_TEST_INSTALLER": str(installer)})

    def git(self, *argv):
        subprocess.run(["git", *argv], env=clean_git_env(), check=True, capture_output=True)

    def test_external_and_dangling_links_are_skipped_with_one_warning_each(self):
        result = self.install()
        for line in ("skipping skills/aa-gone: dangling link", "skipping skills/bb-empty: external link without",
                     "skipping skills/cc-tool: external link ->"):
            self.assertEqual(result.stderr.count(line), 1, result.stderr)
        self.assertNotIn("non-skill directory left in place: bb-empty", result.stdout)
        claude = self.home / ".claude/skills"
        self.assertTrue((claude / "alpha").exists())
        for name in ("aa-gone", "bb-empty", "cc-tool"):
            self.assertFalse((claude / name).exists(), name)

    def test_clone_reached_through_a_symlink_classifies_links_by_real_path(self):
        (self.skills / "alias").symlink_to(self.skills / "alpha", target_is_directory=True)
        (self.repo / "inner").symlink_to(self.outside / "tool", target_is_directory=True)
        (self.skills / "sneaky").symlink_to(self.repo / "inner", target_is_directory=True)
        via = self.outside / "via"
        via.symlink_to(self.repo, target_is_directory=True)
        result = self.install(checkout=via)
        self.assertNotIn("skipping skills/alias", result.stderr)
        self.assertEqual(result.stderr.count("skipping skills/sneaky: external link ->"), 1, result.stderr)
        self.assertTrue((self.home / ".claude/skills/alias").exists())
        self.assertFalse((self.home / ".claude/skills/sneaky").exists())

    def test_looping_links_are_skipped_as_dangling(self):
        (self.skills / "loop-self").symlink_to(self.skills / "loop-self")
        (self.skills / "loop-a").symlink_to(self.skills / "loop-b")
        (self.skills / "loop-b").symlink_to(self.skills / "loop-a")
        result = self.install()
        for name in ("loop-a", "loop-b", "loop-self"):
            self.assertEqual(result.stderr.count(f"skipping skills/{name}: dangling link"), 1, result.stderr)
        self.assertTrue((self.home / ".claude/skills/alpha").exists())

    @unittest.skipUnless(GIT, "git is not installed")
    def test_exclude_block_tracks_links_keeps_other_lines_and_drops_the_legacy_block(self):
        self.git("init", "-q", str(self.repo))
        exclude = self.repo / ".git/info/exclude"
        exclude.write_text(f"mine\n{LEGACY_BEGIN}\n/skills/stale\n{LEGACY_END}\n", encoding="utf-8")
        dry = self.install("-DryRun")
        self.assertIn("would update the external skill link block", dry.stdout)
        self.assertIn("/skills/stale", exclude.read_text(encoding="utf-8"))
        self.install()
        begin, end = f"{LEGACY_BEGIN}: {self.repo}", f"{LEGACY_END}: {self.repo}"
        expected = f"mine\n{begin}\n/skills/aa-gone\n/skills/bb-empty\n/skills/cc-tool\n{end}\n"
        self.assertEqual(exclude.read_text(encoding="utf-8"), expected)
        again = self.install()
        self.assertNotIn("updated the external skill link block", again.stdout)
        self.assertEqual(exclude.read_text(encoding="utf-8"), expected)
        for name in ("aa-gone", "bb-empty", "cc-tool"):
            (self.skills / name).unlink()
        self.install()
        self.assertEqual(exclude.read_text(encoding="utf-8"), "mine\n")

    @unittest.skipUnless(GIT, "git is not installed")
    def test_begin_marker_without_end_keeps_every_later_line(self):
        self.git("init", "-q", str(self.repo))
        exclude = self.repo / ".git/info/exclude"
        for name in ("aa-gone", "bb-empty", "cc-tool"):
            (self.skills / name).unlink()
        for opener in (f"{LEGACY_BEGIN}: {self.repo}", LEGACY_BEGIN):
            with self.subTest(opener=opener):
                exclude.write_text(f"before\n{opener}\n/skills/old\nuser-line\n", encoding="utf-8")
                result = self.install()
                self.assertIn("no end marker", result.stderr)
                self.assertEqual(exclude.read_text(encoding="utf-8"), "before\n/skills/old\nuser-line\n")

    @unittest.skipUnless(GIT, "git is not installed")
    def test_blocks_of_missing_checkouts_are_removed_and_others_kept(self):
        self.git("init", "-q", str(self.repo))
        for name in ("aa-gone", "bb-empty", "cc-tool"):
            (self.skills / name).unlink()
        exclude = self.repo / ".git/info/exclude"
        gone = (f"{LEGACY_BEGIN}: {self.outside / 'moved-away'}", f"{LEGACY_END}: {self.outside / 'moved-away'}")
        live = (f"{LEGACY_BEGIN}: {self.outside}", f"{LEGACY_END}: {self.outside}")
        exclude.write_text(f"top\n{gone[0]}\n/skills/old\n{gone[1]}\nmiddle\n"
                           f"{live[0]}\n/skills/other\n{live[1]}\nbottom\n", encoding="utf-8")
        self.install()
        self.assertEqual(exclude.read_text(encoding="utf-8"),
                         f"top\nmiddle\n{live[0]}\n/skills/other\n{live[1]}\nbottom\n")

    @unittest.skipUnless(GIT, "git is not installed")
    def test_worktrees_keep_separate_blocks_in_the_shared_exclude_file(self):
        self.git("init", "-q", str(self.repo))
        self.git("-C", str(self.repo), "-c", "user.email=t@t", "-c", "user.name=t",
                 "commit", "-q", "--allow-empty", "-m", "s")
        self.install()
        worktree = self.outside / "wt"
        self.git("-C", str(self.repo), "worktree", "add", "-q", str(worktree))
        shutil.copytree(self.repo / "scripts", worktree / "scripts")
        shutil.copy(self.repo / "AGENTS.md", worktree / "AGENTS.md")
        (worktree / "skills/alpha").mkdir(parents=True)
        (worktree / "skills/alpha/SKILL.md").write_text("Skill\n", encoding="utf-8")
        self.install(checkout=worktree)
        text = (self.repo / ".git/info/exclude").read_text(encoding="utf-8")
        self.assertIn(f"{LEGACY_BEGIN}: {self.repo}\n/skills/aa-gone\n", text)
        self.assertNotIn(f"{LEGACY_BEGIN}: {worktree}", text)


if __name__ == "__main__":
    unittest.main()
