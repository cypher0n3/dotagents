#!/usr/bin/env python3
"""Bash installer tests for skills/ links that another tool manages."""

from __future__ import annotations

import shutil
import subprocess
import unittest

from git_test_support import clean_git_env
from install_test_support import SKILL_TARGETS, LinkTestCase, make_temp_dir


class ExternalSkillLinksTest(LinkTestCase):
    """External or dangling skills/ links are skipped with a warning and linked into no tool."""

    def setUp(self) -> None:
        super().setUp()
        self.env = clean_git_env(self.env)
        subprocess.run(["git", "init", "-q", str(self.repo)], env=self.env, check=True, capture_output=True)
        self.outside = make_temp_dir(self)

    def external_skill(self, name: str, with_skill_file: bool = True) -> None:
        target = self.outside / name
        target.mkdir()
        if with_skill_file:
            (target / "SKILL.md").write_text("Skill\n", encoding="utf-8")
        (self.skills / name).symlink_to(target, target_is_directory=True)

    def test_external_link_is_skipped_with_a_warning(self) -> None:
        self.external_skill("omarchy-tool")
        result = self.install()
        self.assertEqual(result.stderr.count("warning: skipping skills/omarchy-tool: external link ->"), 1)
        for target in SKILL_TARGETS:
            self.assertFalse((self.home / target / "omarchy-tool").exists(), target)
            self.assertTrue((self.home / target / "alpha").is_symlink(), target)

    def test_external_link_without_skill_file_is_skipped_and_not_reported_as_extra(self) -> None:
        self.external_skill("diagnose-crash", with_skill_file=False)
        result = self.install()
        self.assertIn("warning: skipping skills/diagnose-crash: external link without SKILL.md", result.stderr)
        self.assertNotIn("extra: diagnose-crash", result.stderr)

    def test_without_python_every_link_is_skipped(self) -> None:
        self.external_skill("omarchy-tool")
        tools = self.home / "no-python-bin"
        tools.mkdir()
        for command in ("bash", "dirname", "basename", "readlink", "mkdir", "ln", "rm", "git"):
            (tools / command).symlink_to(str(shutil.which(command)))
        self.env["PATH"] = str(tools)
        result = self.install()
        self.assertEqual(result.stderr.count("skipping skills/omarchy-tool"), 1)
        self.assertFalse((self.home / ".claude/skills/omarchy-tool").exists())
        self.assertTrue((self.home / ".claude/skills/alpha").is_symlink())


if __name__ == "__main__":
    unittest.main()
