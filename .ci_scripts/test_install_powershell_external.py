#!/usr/bin/env python3
"""PowerShell installer tests for external skills from an untracked configuration file."""

import os
import shutil
import subprocess

from powershell_test_support import REPO, PowerShellTestCase, make_temp_dir

QUIET = ("-NoStatusline", "-NoAttribution", "-NoHermes")
START = "# >>> dotagents external skills (managed by the installer; do not edit)"
END = "# <<< dotagents external skills"
# The installer, the helper, and the modules they and the agent generator import.
COPIED = ("scripts/install.ps1", "scripts/install_settings.py", "scripts/external_skills.py",
          ".ci_scripts/generate_agents.py", ".ci_scripts/agent_front_matter.py", ".ci_scripts/tracked_skills.py",
          ".ci_scripts/agent_source.py", ".ci_scripts/agent_render.py")


class PowerShellExternalTest(PowerShellTestCase):
    """External skills are linked or copied into skills/ and recorded in .git/info/exclude."""

    def setUp(self):
        super().setUp()
        # A fake clone keeps the real skills/ and .git untouched.
        self.repo = make_temp_dir(self).resolve() / "repo"
        for path in COPIED:
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / path, self.repo / path)
        (self.repo / "agent_sources").mkdir()
        (self.repo / "AGENTS.md").write_text("Global\n", encoding="utf-8")
        self.skills = self.repo / "skills"
        self.team = make_temp_dir(self).resolve() / "team"
        for folder, name in ((self.skills, "alpha"), (self.team, "alpha"), (self.team, "review")):
            (folder / name).mkdir(parents=True)
            (folder / name / "SKILL.md").write_text(f"---\nname: {name}\n---\n# {name}\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(["git", "-C", str(self.repo), "add", "skills"], check=True)
        self.config = self.home / ".config/dotagents/external-skills.yaml"
        self.exclude = self.repo / ".git/info/exclude"

    def install(self, *flags, setup="", check=True):
        installer = {"DOTAGENTS_TEST_INSTALLER": str(self.repo / "scripts/install.ps1")}
        return self.run_installer(*QUIET, *flags, setup=setup, check=check, extra_env=installer)

    def configure(self, sources):
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text("schema: 1\nsources:\n" + sources, encoding="utf-8")

    def team_source(self):
        return f"  - name: team\n    path: '{self.team}'\n    prefix: team-\n"

    def block(self):
        lines = self.exclude.read_text(encoding="utf-8").splitlines()
        return lines[lines.index(START) + 1:lines.index(END)]

    def test_skills_are_linked_or_copied_and_recorded(self):
        self.configure(self.team_source())
        result = self.install()
        self.assertIn("linked: " + str(self.skills / "review"), result.stdout)
        self.assertIn("copied: ", result.stdout)
        self.assertEqual((self.skills / "review").resolve(), (self.team / "review").resolve())
        copy = self.skills / "team-alpha"
        self.assertTrue(copy.is_dir() and not copy.is_symlink())
        self.assertEqual((copy / "SKILL.md").read_text(encoding="utf-8"), "---\nname: team-alpha\n---\n# alpha\n")
        self.assertEqual(self.block(), ["/skills/review", "/skills/team-alpha"])
        self.assertEqual((self.home / ".claude/skills/review").resolve(), (self.team / "review").resolve())

        result = self.install()
        self.assertIn("ok: " + str(self.skills / "review") + " (already linked)", result.stdout)

    def test_a_failed_copy_warns_and_the_install_continues(self):
        self.configure(self.team_source())
        self.install()
        (self.team / "alpha/SKILL.md").write_text("# no front matter\n", encoding="utf-8")
        result = self.install()
        self.assertIn("could not copy " + str(self.skills / "team-alpha") + "; continuing", result.stdout)
        self.assertIn("name: team-alpha", (self.skills / "team-alpha/SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual(self.block(), ["/skills/review", "/skills/team-alpha"])
        self.assertEqual((self.home / ".claude/skills/review").resolve(), (self.team / "review").resolve())

    def test_a_copy_is_removed_without_following_links_inside_it(self):
        outside = make_temp_dir(self).resolve() / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("k", encoding="utf-8")
        (self.team / "alpha/data").symlink_to(outside, target_is_directory=True)
        self.configure(self.team_source())
        self.install()
        self.assertTrue((self.skills / "team-alpha/data").is_symlink())
        self.config.unlink()
        result = self.install()
        self.assertIn("removed: " + str(self.skills / "team-alpha"), result.stdout)
        self.assertFalse(os.path.lexists(self.skills / "team-alpha"))
        self.assertTrue((outside / "keep.txt").is_file())
        self.assertEqual(self.block(), [])

    def test_dry_run_changes_nothing(self):
        self.configure(self.team_source())
        result = self.install("-DryRun")
        self.assertIn("would link: " + str(self.skills / "review"), result.stdout)
        self.assertIn("would copy: " + str(self.team / "alpha"), result.stdout)
        self.assertFalse((self.skills / "review").exists())
        self.assertNotIn(START, self.exclude.read_text(encoding="utf-8"))

    def test_stale_entries_are_removed_and_replaced_ones_are_kept(self):
        self.configure(self.team_source())
        self.install()
        self.config.unlink()
        shutil.rmtree(self.skills / "team-alpha")
        (self.skills / "team-alpha").mkdir()
        result = self.install()
        self.assertIn("removed: " + str(self.skills / "review"), result.stdout)
        self.assertIn("is no longer an installer-made link or copy", result.stdout)
        self.assertFalse((self.skills / "review").exists())
        self.assertTrue((self.team / "review/SKILL.md").is_file())
        self.assertTrue((self.skills / "team-alpha").is_dir())
        self.assertEqual(self.block(), [])

    def test_configuration_error_changes_nothing(self):
        self.configure("  - name: vendor\n    url: https://example.com/vendor.git\n")
        result = self.install()
        self.assertIn("'url' sources are not supported yet", result.stdout)
        self.assertIn("external skills were not changed", result.stdout)
        self.assertNotIn(START, self.exclude.read_text(encoding="utf-8"))

    def test_without_python_external_skills_are_skipped(self):
        self.configure(self.team_source())
        result = self.install(setup="$env:PATH = ''")
        self.assertIn("skip: Python 3.9 or newer not found; install it to install external skills", result.stdout)
        self.assertFalse((self.skills / "review").exists())
