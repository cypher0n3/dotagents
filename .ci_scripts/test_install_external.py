#!/usr/bin/env python3
"""Bash installer tests for external skills from an untracked configuration file."""

from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path

from git_test_support import STRAY_NAMES, scrubbed_os_environ, write_strays
from install_test_support import SKILL_TARGETS, LinkTestCase, tools_without_python
from scratch_env import make_temp_dir
from external_skills_test_support import Upstream

START = "# >>> dotagents external skills (managed by the installer; do not edit)"
END = "# <<< dotagents external skills"


@unittest.skipUnless(shutil.which("git"), "requires git")
class InstallExternalTest(LinkTestCase):
    """External skills are linked or copied into skills/ and recorded in .git/info/exclude."""

    def setUp(self) -> None:
        patcher = scrubbed_os_environ()
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "add", "skills"], check=True)
        self.team = make_temp_dir(self) / "team"
        for name in ("review", "alpha", "scratch"):
            (self.team / name).mkdir(parents=True)
            (self.team / name / "SKILL.md").write_text(f"---\nname: {name}\n---\n# {name}\n", encoding="utf-8")
        self.config = self.home / ".config/dotagents/external-skills.yaml"
        self.exclude = self.repo / ".git/info/exclude"

    def configure(self, sources: str) -> None:
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text("schema: 1\nsources:\n" + sources, encoding="utf-8")

    def team_source(self, extra: str = "") -> str:
        return f"  - name: team\n    path: {self.team}\n    exclude: [scratch]\n{extra}"

    def block(self) -> list[str]:
        lines = self.exclude.read_text(encoding="utf-8").splitlines()
        if START not in lines:
            return []
        return [line for line in lines[lines.index(START) + 1:lines.index(END)] if line.startswith("/skills/")]

    def untracked(self) -> list[str]:
        status = subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain", "--untracked-files=all",
                                 "--", "skills"], check=True, capture_output=True, text=True)
        return [line for line in status.stdout.splitlines() if line.startswith("??")]

    def test_skills_are_linked_into_every_tool_and_kept_out_of_git(self) -> None:
        self.configure(self.team_source())
        result = self.install()
        self.assertIn("External skills:", result.stdout)
        self.assertIn(f"linked: {self.skills / 'review'} -> {self.team / 'review'}", result.stdout)
        self.assertIn("the name alpha is taken by", result.stderr)
        self.assertTrue((self.skills / "review").is_symlink())
        self.assertFalse((self.skills / "scratch").exists())
        for target in SKILL_TARGETS:
            with self.subTest(target=target):
                self.assertEqual((self.home / target / "review").resolve(), (self.team / "review").resolve())
        self.assertEqual(self.block(), ["/skills/review"])
        self.assertEqual(self.untracked(), [])

        result = self.install()
        self.assertIn(f"ok: {self.skills / 'review'} (already linked)", result.stdout)
        self.assertEqual(self.block(), ["/skills/review"])

    def test_prefix_installs_a_renamed_copy(self) -> None:
        self.configure(self.team_source("    prefix: team-\n"))
        result = self.install()
        self.assertIn("copied: ", result.stdout)
        copy = self.skills / "team-alpha"
        self.assertTrue(copy.is_dir() and not copy.is_symlink())
        self.assertEqual((copy / "SKILL.md").read_text(encoding="utf-8"), "---\nname: team-alpha\n---\n# alpha\n")
        self.assertEqual(self.block(), ["/skills/review", "/skills/team-alpha"])
        self.assertEqual((self.home / ".claude/skills/team-alpha").resolve(), copy.resolve())

        # A second install refreshes the copy from its source.
        (self.team / "alpha/extra.md").write_text("new\n", encoding="utf-8")
        self.install()
        self.assertTrue((copy / "extra.md").is_file())

    def test_a_failed_copy_warns_and_the_install_continues(self) -> None:
        self.configure(self.team_source("    prefix: team-\n"))
        self.install()
        (self.team / "alpha/SKILL.md").write_text("# no front matter\n", encoding="utf-8")
        (self.team / "beta").mkdir()
        (self.team / "beta/SKILL.md").write_text("# no front matter\n", encoding="utf-8")
        result = self.install()
        self.assertIn("has no front matter", result.stderr)
        self.assertIn(f"could not copy {self.skills / 'team-beta'}; continuing", result.stderr)
        # The earlier copy of alpha stays, still recorded; beta was never installed.
        self.assertIn("name: team-alpha", (self.skills / "team-alpha/SKILL.md").read_text(encoding="utf-8"))
        self.assertFalse(os.path.lexists(self.skills / "team-beta"))
        self.assertEqual(self.block(), ["/skills/review", "/skills/team-alpha"])
        self.assertEqual((self.home / ".claude/skills/review").resolve(), (self.team / "review").resolve())

    def test_links_and_copies_no_longer_configured_are_removed(self) -> None:
        self.configure(self.team_source("    prefix: team-\n"))
        self.install()
        self.config.unlink()
        paths = [self.skills / "review", self.skills / "team-alpha"]
        result = self.install("--dry-run")
        for path in paths:
            self.assertIn(f"would remove: {path}", result.stdout)
            self.assertTrue(path.is_dir())
        result = self.install()
        for path in paths:
            self.assertIn(f"removed: {path}", result.stdout)
            self.assertFalse(os.path.lexists(path))
        self.assertTrue((self.team / "review/SKILL.md").is_file())
        self.assertEqual(self.block(), [])

    def test_dry_run_changes_nothing(self) -> None:
        self.configure(self.team_source("    prefix: team-\n"))
        result = self.install("--dry-run")
        self.assertIn(f"would link: {self.skills / 'review'} -> {self.team / 'review'}", result.stdout)
        self.assertIn(f"would copy: {self.team / 'alpha'} -> {self.skills / 'team-alpha'}", result.stdout)
        self.assertFalse((self.skills / "review").exists())
        self.assertFalse((self.skills / "team-alpha").exists())
        self.assertNotIn(START, self.exclude.read_text(encoding="utf-8"))

    def test_configuration_error_changes_nothing(self) -> None:
        self.configure(self.team_source())
        self.install()
        self.configure("  - name: vendor\n    url: ftp://example.com/vendor.git\n")
        result = self.install()
        self.assertIn("'url' must start with", result.stderr)
        self.assertIn("external skills were not changed", result.stderr)
        self.assertTrue((self.skills / "review").is_symlink())
        self.assertEqual(self.block(), ["/skills/review"])

    def test_a_failed_record_warns_and_the_install_continues(self) -> None:
        self.configure(self.team_source())
        shutil.rmtree(self.exclude.parent)
        self.exclude.parent.write_text("not a folder\n", encoding="utf-8")
        result = self.install()
        self.assertIn("warning: could not record", result.stderr)
        self.assertEqual((self.home / ".claude/skills/review").resolve(), (self.team / "review").resolve())
        self.assertIn("Global instruction file:", result.stdout)

    def test_a_moved_clone_and_an_interrupted_install_stay_the_installers(self) -> None:
        self.configure(self.team_source())
        self.install()
        moved = self.repo.parent / "moved"
        self.repo.rename(moved)
        self.repo, self.skills, self.exclude = moved, moved / "skills", moved / ".git/info/exclude"
        self.install()
        self.assertEqual(self.block(), ["/skills/review"])
        self.assertEqual(self.untracked(), [])
        self.config.unlink()
        self.install()
        self.assertFalse(os.path.lexists(self.skills / "review"))

    def test_files_that_systems_drop_are_left_out_kept_and_ignored(self) -> None:
        self.configure(self.team_source("    prefix: team-\n"))
        copy, tool = self.skills / "team-alpha", self.home / ".claude/skills/team-alpha"
        private = self.repo / "private-skills/alpha"
        for folder in (self.skills / "gone", self.skills / "review", private):
            folder.mkdir(parents=True)
        write_strays(self.team / "alpha", self.skills / "review")
        result = self.install()
        # A link takes the place of a folder with only stray files, which are kept.
        self.assertTrue((self.skills / "review").is_symlink())
        kept = next((self.repo / ".cache/kept-files").iterdir())
        self.assertIn(str(kept), result.stdout + result.stderr)
        self.assertEqual(sorted(path.name for path in (kept / "review").iterdir()), sorted(STRAY_NAMES))
        self.assertEqual((result.stdout + result.stderr).count("not copied from"), 1)
        self.assertEqual(sorted(path.name for path in copy.iterdir()), [".dotagents-external-copy", "SKILL.md"])
        for name in STRAY_NAMES:
            (self.team / "alpha" / name).unlink()

        write_strays(copy, self.skills, self.skills / "gone", private, private.parent, self.team)
        (self.team / "alpha/new.md").write_text("new\n", encoding="utf-8")
        result = self.install()
        self.assertTrue((copy / "new.md").is_file())
        for word in (*STRAY_NAMES, "gone", "warning", "note:", "private-skills"):
            self.assertNotIn(word, result.stdout + result.stderr)

        config = self.config.read_bytes()
        self.config.unlink()
        result = self.install()
        self.assertIn("broken link", result.stdout + result.stderr)
        tool.unlink()
        for _ in range(2):
            result = self.install()
            self.assertEqual(sorted(path.name for path in copy.iterdir()), sorted(STRAY_NAMES))
            self.assertFalse(tool.is_symlink())
            self.assertNotIn("non-skill", result.stdout + result.stderr)
            self.assertNotIn("warning", result.stdout + result.stderr)
            self.assertEqual(self.block(), [])
        self.config.write_bytes(config)
        self.install()
        self.assertEqual(len(list(copy.iterdir())), len(STRAY_NAMES) + 3)
        self.assertEqual(tool.resolve(), copy.resolve())

    def test_a_git_source_is_cloned_updated_and_linked(self) -> None:
        upstream = Upstream(make_temp_dir(self))
        upstream.commit("first", "gamma")
        data = self.home / "data"
        self.env["XDG_DATA_HOME"] = str(data)
        self.configure(f"  - name: vendor\n    url: {upstream.url}\n    subdir: skills\n")
        clone = data / "dotagents/external/vendor"

        result = self.install("--dry-run")
        self.assertIn(f"would be cloned to {clone}", result.stderr)
        self.assertFalse(clone.exists())

        result = self.install()
        self.assertIn(f"linked: {self.skills / 'gamma'} -> {clone / 'skills/gamma'}", result.stdout)
        self.assertEqual(self.block(), ["/skills/gamma"])
        self.assertNotIn("note: source vendor", result.stdout)
        upstream.commit("second", "delta")
        result = self.install()
        self.assertRegex(result.stdout, r"  note: source vendor: updated \w+ -> \w+: 1 commit, newest: second")
        self.assertNotIn("source vendor: updated", result.stderr)
        self.assertIn(f"linked: {self.skills / 'delta'}", result.stdout)
        self.assertEqual((self.home / ".claude/skills/delta").resolve(), (clone / "skills/delta").resolve())

        upstream.bare.rename(upstream.bare.parent / "gone.git")
        result = self.install()
        self.assertIn("the earlier clone stays in use", result.stderr)
        self.assertTrue((self.skills / "gamma").is_symlink())

    def test_without_python_external_skills_are_skipped(self) -> None:
        self.configure(self.team_source())
        self.env["PATH"] = str(tools_without_python(self.home))
        result = self.install()
        self.assertIn("skip: python3 not found; install Python 3 to install external skills", result.stdout)
        self.assertFalse(Path(self.skills / "review").exists())


if __name__ == "__main__":
    unittest.main()
