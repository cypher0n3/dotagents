#!/usr/bin/env python3
"""Bash installer tests for external skills from an untracked configuration file."""

from __future__ import annotations

import os
import shutil
import subprocess
import unittest
from pathlib import Path

from install_test_support import SKILL_TARGETS, LinkTestCase, make_temp_dir

START = "# >>> dotagents external skills (managed by the installer; do not edit)"
END = "# <<< dotagents external skills"


@unittest.skipUnless(shutil.which("git"), "requires git")
class InstallExternalTest(LinkTestCase):
    """External skills are linked or copied into skills/ and recorded in .git/info/exclude."""

    def setUp(self) -> None:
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
        return lines[lines.index(START) + 1:lines.index(END)]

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

    def test_a_copy_is_removed_without_following_links_inside_it(self) -> None:
        outside = make_temp_dir(self) / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("k", encoding="utf-8")
        (self.team / "alpha/data").symlink_to(outside, target_is_directory=True)
        self.configure(self.team_source("    prefix: team-\n"))
        self.install()
        self.assertTrue((self.skills / "team-alpha/data").is_symlink())
        self.config.unlink()
        result = self.install()
        self.assertIn(f"removed: {self.skills / 'team-alpha'}", result.stdout)
        self.assertFalse(os.path.lexists(self.skills / "team-alpha"))
        self.assertTrue((outside / "keep.txt").is_file())
        self.assertEqual(self.block(), [])

    def test_dry_run_changes_nothing(self) -> None:
        self.configure(self.team_source("    prefix: team-\n"))
        result = self.install("--dry-run")
        self.assertIn(f"would link: {self.skills / 'review'} -> {self.team / 'review'}", result.stdout)
        self.assertIn(f"would copy: {self.team / 'alpha'} -> {self.skills / 'team-alpha'}", result.stdout)
        self.assertFalse((self.skills / "review").exists())
        self.assertFalse((self.skills / "team-alpha").exists())
        self.assertNotIn(START, self.exclude.read_text(encoding="utf-8"))

    def test_stale_entries_are_removed_and_replaced_ones_are_kept(self) -> None:
        self.configure(self.team_source("    prefix: team-\n"))
        self.install()
        self.config.unlink()
        result = self.install("--dry-run")
        self.assertIn(f"would remove: {self.skills / 'review'}", result.stdout)
        self.assertTrue((self.skills / "review").is_symlink())

        # The user replaced the copy by hand, so it is no longer the installer's.
        shutil.rmtree(self.skills / "team-alpha")
        (self.skills / "team-alpha").mkdir()
        result = self.install()
        self.assertIn(f"removed: {self.skills / 'review'}", result.stdout)
        self.assertIn("is no longer an installer-made link or copy", result.stderr)
        self.assertFalse((self.skills / "review").exists())
        self.assertTrue(self.team.joinpath("review/SKILL.md").is_file())
        self.assertTrue((self.skills / "team-alpha").is_dir())
        self.assertEqual(self.block(), [])

    def test_configuration_error_changes_nothing(self) -> None:
        self.configure(self.team_source())
        self.install()
        self.configure("  - name: vendor\n    url: https://example.com/vendor.git\n")
        result = self.install()
        self.assertIn("'url' sources are not supported yet", result.stderr)
        self.assertIn("external skills were not changed", result.stderr)
        self.assertTrue((self.skills / "review").is_symlink())
        self.assertEqual(self.block(), ["/skills/review"])

    def test_repository_root_file_is_ignored_when_the_xdg_file_exists(self) -> None:
        self.configure(self.team_source())
        local = self.repo / "external-skills.yaml"
        local.write_text("schema: 1\nsources: []\n", encoding="utf-8")
        result = self.install()
        self.assertIn(f"{local} is ignored because {self.config} exists", result.stderr)
        self.assertTrue((self.skills / "review").is_symlink())

    def test_without_python_external_skills_are_skipped(self) -> None:
        self.configure(self.team_source())
        tools = self.home / "no-python-bin"
        tools.mkdir()
        for command in ("bash", "dirname", "basename", "readlink", "mkdir", "ln", "rm", "find", "sort", "sed"):
            executable = shutil.which(command)
            if executable:
                (tools / command).symlink_to(executable)
        self.env["PATH"] = str(tools)
        result = self.install()
        self.assertIn("skip: python3 not found; install Python 3 to install external skills", result.stdout)
        self.assertFalse(Path(self.skills / "review").exists())


if __name__ == "__main__":
    unittest.main()
