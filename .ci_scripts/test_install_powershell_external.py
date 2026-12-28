#!/usr/bin/env python3
"""PowerShell installer tests for external skills from an untracked configuration file."""

import os
import shutil
import subprocess

from git_test_support import STRAY_NAMES, scrubbed_os_environ, write_strays
from powershell_test_support import REPO, PowerShellTestCase
from scratch_env import make_temp_dir
from external_skills_test_support import Upstream

QUIET = ("-NoStatusline", "-NoAttribution", "-NoHermes")
START = "# >>> dotagents external skills (managed by the installer; do not edit)"
END = "# <<< dotagents external skills"
# The installer, the helper, and the modules they and the agent generator import.
COPIED = ("scripts/install.ps1", "scripts/install_settings.py", "scripts/external_skills.py",
          "scripts/exclude_block.py", "scripts/skill_copies.py", "scripts/git_sources.py",
          "scripts/private_skills.py", ".ci_scripts/generate_agents.py", ".ci_scripts/agent_front_matter.py",
          ".ci_scripts/tracked_skills.py", ".ci_scripts/agent_source.py", ".ci_scripts/agent_render.py")


class PowerShellExternalTest(PowerShellTestCase):
    """External skills are linked or copied into skills/ and recorded in .git/info/exclude."""

    def setUp(self):
        patcher = scrubbed_os_environ()
        patcher.start()
        self.addCleanup(patcher.stop)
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
        if START not in lines:
            return []
        return [line for line in lines[lines.index(START) + 1:lines.index(END)] if line.startswith("/skills/")]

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

    def test_links_and_copies_no_longer_configured_are_removed(self):
        self.configure(self.team_source())
        self.install()
        self.config.unlink()
        paths = [self.skills / "review", self.skills / "team-alpha"]
        result = self.install("-DryRun")
        for path in paths:
            self.assertIn(f"would remove: {path}", result.stdout)
            self.assertTrue(path.is_dir())
        result = self.install()
        for path in paths:
            self.assertIn(f"removed: {path}", result.stdout)
            self.assertFalse(os.path.lexists(path))
        self.assertTrue((self.team / "review/SKILL.md").is_file())
        self.assertEqual(self.block(), [])

    def test_a_git_source_is_cloned_and_linked_but_not_in_a_dry_run(self):
        upstream = Upstream(make_temp_dir(self).resolve())
        upstream.commit("first", "gamma")
        clone = self.home / ".local/share/dotagents/external/vendor"
        self.configure(f"  - name: vendor\n    url: '{upstream.url}'\n    subdir: skills\n")
        result = self.install("-DryRun")
        self.assertIn("would be cloned to", result.stdout)
        self.assertFalse(clone.exists())
        result = self.install()
        self.assertIn("linked: " + str(self.skills / "gamma"), result.stdout)
        self.assertEqual((self.skills / "gamma").resolve(), (clone / "skills/gamma").resolve())
        self.assertEqual(self.block(), ["/skills/gamma"])
        self.assertNotIn("note: source vendor", result.stdout)
        upstream.commit("second", "delta")
        result = self.install()
        self.assertRegex(result.stdout, r"note: source vendor: updated \w+ -> \w+: 1 commit, newest: second")

    def test_dry_run_changes_nothing(self):
        self.configure(self.team_source())
        result = self.install("-DryRun")
        self.assertIn("would link: " + str(self.skills / "review"), result.stdout)
        self.assertIn("would copy: " + str(self.team / "alpha"), result.stdout)
        self.assertFalse((self.skills / "review").exists())
        self.assertNotIn(START, self.exclude.read_text(encoding="utf-8"))

    def test_configuration_error_changes_nothing(self):
        self.configure("  - name: vendor\n    url: ftp://example.com/vendor.git\n")
        result = self.install()
        self.assertIn("'url' must start with", result.stdout)
        self.assertIn("external skills were not changed", result.stdout)
        self.assertNotIn(START, self.exclude.read_text(encoding="utf-8"))

    def test_a_failed_record_warns_and_the_install_continues(self):
        self.configure(self.team_source())
        shutil.rmtree(self.exclude.parent)
        self.exclude.parent.write_text("not a folder\n", encoding="utf-8")
        result = self.install()
        self.assertIn("warning: could not record", result.stdout)
        self.assertTrue((self.skills / "review").is_symlink())
        self.assertIn("Global instruction file:", result.stdout)

    def test_a_moved_clone_keeps_its_entries(self):
        self.configure(self.team_source())
        self.install()
        moved = self.repo.parent / "moved"
        self.repo.rename(moved)
        self.repo, self.skills, self.exclude = moved, moved / "skills", moved / ".git/info/exclude"
        self.config.unlink()
        self.install()
        self.assertFalse((self.skills / "review").is_symlink())
        self.assertFalse((self.skills / "team-alpha").exists())
        self.assertEqual(self.block(), [])

    def test_files_that_systems_drop_are_left_out_kept_and_ignored(self):
        self.configure(self.team_source())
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

    def test_without_python_external_skills_are_skipped(self):
        self.configure(self.team_source())
        result = self.install(setup="$env:PATH = ''")
        self.assertIn("skip: Python 3.9 or newer not found; install it to install external skills", result.stdout)
        self.assertFalse((self.skills / "review").exists())
