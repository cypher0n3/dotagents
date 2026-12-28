#!/usr/bin/env python3
"""PowerShell installer tests for skills/ links that another tool manages."""

from __future__ import annotations

import shutil
import unittest

from git_test_support import scrubbed_os_environ
from powershell_test_support import INSTALLER, REPO, PowerShellTestCase
from scratch_env import make_temp_dir

# The helper and the modules it and the agent generator import.
COPIED = ("scripts/external_skills.py", "scripts/private_skills.py", "scripts/exclude_block.py",
          "scripts/skill_copies.py", "scripts/git_sources.py", ".ci_scripts/generate_agents.py",
          ".ci_scripts/agent_front_matter.py", ".ci_scripts/tracked_skills.py",
          ".ci_scripts/agent_source.py", ".ci_scripts/agent_render.py")
FLAGS = ("-NoStatusline", "-NoAttribution", "-NoHermes", "-NoXorc")


class PowerShellExternalSkillLinksTest(PowerShellTestCase):
    """External or dangling skills/ links are skipped with a warning and linked into no tool."""

    def setUp(self):
        super().setUp()
        patcher = scrubbed_os_environ()
        patcher.start()
        self.addCleanup(patcher.stop)
        root = make_temp_dir(self, prefix="dotagents-pwsh-repo-")
        self.repo = root / "repo"
        (self.repo / "scripts").mkdir(parents=True)
        shutil.copy(INSTALLER, self.repo / "scripts" / "install.ps1")
        (self.repo / ".ci_scripts").mkdir()
        for path in COPIED:
            shutil.copy(REPO / path, self.repo / path)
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

    def test_external_and_dangling_links_are_skipped_with_one_warning_each(self):
        installer = {"DOTAGENTS_TEST_INSTALLER": str(self.repo / "scripts/install.ps1")}
        result = self.run_installer(*FLAGS, copy=False, extra_env=installer)
        for line in ("skipping skills/aa-gone: dangling link", "skipping skills/bb-empty: external link without",
                     "skipping skills/cc-tool: external link ->"):
            self.assertEqual(result.stderr.count(line), 1, result.stderr)
        self.assertNotIn("non-skill directory left in place: bb-empty", result.stdout)
        claude = self.home / ".claude/skills"
        self.assertTrue((claude / "alpha").exists())
        for name in ("aa-gone", "bb-empty", "cc-tool"):
            self.assertFalse((claude / name).exists(), name)


if __name__ == "__main__":
    unittest.main()
